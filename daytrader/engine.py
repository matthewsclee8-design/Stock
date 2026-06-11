"""Live trading engine.

Loop: pull fresh intraday bars from yfinance -> run strategies -> on a signal,
pick an option contract from Alpaca's chain, size it, and buy. Open positions
are managed against the underlying's stop/target levels and force-flattened
before the close.

Run with dry_run=True (the CLI default) to log every decision without
placing orders. yfinance free data is delayed ~15 minutes, so for real-time
fills you'd want to swap in Alpaca's stock data feed — the strategy code
doesn't care where the bars come from.
"""
from __future__ import annotations

import logging
import time as time_mod
from dataclasses import dataclass
from datetime import datetime, time
from zoneinfo import ZoneInfo

from .broker.alpaca_client import AlpacaBroker, OptionQuote
from .config import Settings
from .data import yahoo
from .options.selector import select_contract
from .risk import RiskManager
from .strategies.base import EOD_FLAT, Direction, Signal, Strategy

log = logging.getLogger(__name__)
EASTERN = ZoneInfo("America/New_York")
MARKET_OPEN, MARKET_CLOSE = time(9, 30), time(16, 0)


@dataclass
class OpenPosition:
    signal: Signal
    contract: OptionQuote
    qty: int
    entry_premium: float


class TradingEngine:
    def __init__(
        self,
        symbols: list[str],
        strategies: list[Strategy],
        settings: Settings,
        dry_run: bool = True,
        interval: str = "5m",
        poll_seconds: int = 60,
    ):
        self.symbols = symbols
        self.strategies = strategies
        self.settings = settings
        self.dry_run = dry_run
        self.interval = interval
        self.poll_seconds = poll_seconds
        self.positions: dict[str, OpenPosition] = {}  # keyed by underlying
        self.broker: AlpacaBroker | None = None
        self.risk: RiskManager | None = None

        if not dry_run:
            self.broker = AlpacaBroker(settings)
            self.risk = RiskManager(settings, self.broker.equity())
        else:
            log.info("DRY RUN — signals will be logged, no orders placed")

    # ---------- main loop ----------

    def run(self) -> None:
        log.info("Engine started: %s | strategies: %s | %s",
                 ", ".join(self.symbols),
                 ", ".join(s.name for s in self.strategies),
                 "dry-run" if self.dry_run else
                 ("PAPER" if self.settings.paper else "LIVE"))
        while True:
            now = datetime.now(EASTERN)
            if not _market_hours(now):
                log.debug("Market closed (%s ET); sleeping", now.time())
                time_mod.sleep(300)
                continue
            try:
                self.tick(now)
            except Exception:
                log.exception("Tick failed; continuing")
            time_mod.sleep(self.poll_seconds)

    def tick(self, now: datetime) -> None:
        # 1. Manage exits before looking for entries.
        for symbol in list(self.positions):
            self._manage_position(symbol, now)

        # 2. Force-flat near the close.
        if now.time() >= EOD_FLAT:
            self._flatten_all("end of day")
            return

        # 3. Scan for new entries.
        for symbol in self.symbols:
            if symbol in self.positions:
                continue
            try:
                df = yahoo.fetch_intraday(symbol, interval=self.interval, period="5d")
            except RuntimeError as e:
                log.warning("Data fetch failed for %s: %s", symbol, e)
                continue
            for strategy in self.strategies:
                signal = strategy.evaluate(symbol, df)
                if signal:
                    self._enter(signal)
                    break  # one position per underlying

    # ---------- entries / exits ----------

    def _enter(self, signal: Signal) -> None:
        log.info("SIGNAL %s %s @ %.2f (stop %.2f / target %.2f) [%s]",
                 signal.direction.name, signal.symbol, signal.price,
                 signal.stop, signal.target, signal.strategy)
        if self.dry_run:
            side = "call" if signal.direction is Direction.LONG else "put"
            log.info("DRY RUN: would buy a ~%.2f-delta %s on %s expiring within %d days",
                     self.settings.target_delta, side, signal.symbol, self.settings.max_dte)
            return

        assert self.broker and self.risk
        equity = self.broker.equity()
        if not self.risk.can_open(len(self.positions), equity):
            return
        contract = select_contract(self.broker, signal, self.settings)
        if contract is None:
            return
        qty = self.risk.contracts_for(contract.ask, equity)
        if qty == 0:
            log.warning("Risk budget too small for even 1 contract of %s (ask %.2f)",
                        contract.symbol, contract.ask)
            return
        # Marketable limit at the ask: caps slippage vs a raw market order.
        self.broker.buy_option(contract.symbol, qty, limit_price=contract.ask)
        self.positions[signal.symbol] = OpenPosition(
            signal=signal, contract=contract, qty=qty, entry_premium=contract.ask
        )

    def _manage_position(self, symbol: str, now: datetime) -> None:
        pos = self.positions[symbol]
        try:
            price = yahoo.latest_price(symbol)
        except Exception as e:
            log.warning("Could not price %s: %s", symbol, e)
            return
        sig = pos.signal
        hit_stop = (price <= sig.stop) if sig.direction is Direction.LONG else (price >= sig.stop)
        hit_target = (price >= sig.target) if sig.direction is Direction.LONG else (price <= sig.target)
        if hit_stop or hit_target:
            reason = "stop" if hit_stop else "target"
            log.info("EXIT %s: underlying %.2f hit %s", symbol, price, reason)
            self._close(symbol, reason)

    def _close(self, symbol: str, reason: str) -> None:
        pos = self.positions.pop(symbol)
        if self.dry_run or self.broker is None:
            log.info("DRY RUN: would sell %s x%d (%s)", pos.contract.symbol, pos.qty, reason)
            return
        try:
            self.broker.close_position(pos.contract.symbol)
        except Exception:
            log.exception("Close failed for %s — manual intervention may be needed",
                          pos.contract.symbol)
            self.positions[symbol] = pos  # keep tracking it

    def _flatten_all(self, reason: str) -> None:
        for symbol in list(self.positions):
            log.info("Flattening %s (%s)", symbol, reason)
            self._close(symbol, reason)


def _market_hours(now: datetime) -> bool:
    return now.weekday() < 5 and MARKET_OPEN <= now.time() < MARKET_CLOSE
