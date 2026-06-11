"""Autonomous equity engine for the Robinhood adapter.

Loop: pull fresh bars -> run strategies -> on a bullish signal, size shares
against the risk manager, place a market buy, and immediately attach a
broker-side protective stop-loss. Bearish signals exit a held position (no
shorting). Take-profit is managed by polling price; the resting stop is the
backstop that survives this process being killed.

Safety rails that hold even in --live, fully-autonomous mode:
  * dry_run defaults to True — nothing is ordered until you pass --live.
  * Per-trade risk cap, per-position notional cap, no-margin cash cap (risk.py).
  * Daily-loss circuit breaker halts new entries (risk.py).
  * Kill switch: touch settings.kill_switch_file to stop new entries at once.

Data is injected (`data_fn`) so the engine is testable offline; it defaults to
the yfinance fetcher, which is delayed ~15 min on the free feed.
"""
from __future__ import annotations

import logging
import os
import time as time_mod
from dataclasses import dataclass
from datetime import datetime, time
from typing import Callable
from zoneinfo import ZoneInfo

import pandas as pd

from .config import Settings
from .risk import RiskManager
from .strategies.base import EOD_FLAT, Direction, Signal, Strategy

log = logging.getLogger(__name__)
EASTERN = ZoneInfo("America/New_York")
MARKET_OPEN, MARKET_CLOSE = time(9, 30), time(16, 0)

DataFn = Callable[[str, str, str], pd.DataFrame]


def _default_data_fn(symbol: str, interval: str, period: str) -> pd.DataFrame:
    from .data import yahoo
    return yahoo.fetch_intraday(symbol, interval=interval, period=period)


@dataclass
class EquityPosition:
    signal: Signal
    qty: int
    entry_price: float
    stop: float
    target: float


class EquityEngine:
    def __init__(
        self,
        symbols: list[str],
        strategies: list[Strategy],
        settings: Settings,
        dry_run: bool = True,
        interval: str = "5m",
        poll_seconds: int = 60,
        flat_eod: bool = False,
        data_fn: DataFn | None = None,
        broker=None,
    ):
        self.symbols = symbols
        self.strategies = strategies
        self.settings = settings
        self.dry_run = dry_run
        self.interval = interval
        self.poll_seconds = poll_seconds
        self.flat_eod = flat_eod
        self.data_fn = data_fn or _default_data_fn
        self.positions: dict[str, EquityPosition] = {}
        self.broker = broker
        self.risk: RiskManager | None = None

        if not dry_run:
            if self.broker is None:
                from .broker.robinhood_client import RobinhoodBroker
                self.broker = RobinhoodBroker(settings)
            self.risk = RiskManager(settings, self.broker.equity())
            self._log_account_banner()
        else:
            log.info("DRY RUN — signals logged, NO orders placed, no Robinhood login")

    # ---------- main loop ----------

    def run(self) -> None:
        mode = "dry-run" if self.dry_run else "LIVE (real money)"
        log.info(
            "Equity engine started | %s | strategies: %s | %s",
            ", ".join(self.symbols),
            ", ".join(s.name for s in self.strategies),
            mode,
        )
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
        for symbol in list(self.positions):
            self._manage_position(symbol)

        if self.flat_eod and now.time() >= EOD_FLAT:
            self._flatten_all("end of day")
            return

        if self._kill_switch_active():
            log.warning("KILL SWITCH active (%s present) — no new entries",
                        self.settings.kill_switch_file)
            return

        for symbol in self.symbols:
            if symbol in self.positions:
                continue
            try:
                df = self.data_fn(symbol, self.interval, "5d")
            except Exception as e:
                log.warning("Data fetch failed for %s: %s", symbol, e)
                continue
            for strategy in self.strategies:
                signal = strategy.evaluate(symbol, df)
                if signal:
                    self._on_signal(signal)
                    break

    # ---------- signal handling ----------

    def _on_signal(self, signal: Signal) -> None:
        action = "BUY" if signal.direction is Direction.LONG else "SELL/EXIT"
        log.info("SIGNAL %s %s @ %.2f (stop %.2f / target %.2f) [%s]",
                 action, signal.symbol, signal.price, signal.stop, signal.target,
                 signal.strategy)
        if signal.direction is Direction.SHORT:
            # No shorting: a bearish signal only matters if we hold the name.
            log.info("HOLD/none: bearish signal on %s but no long position; "
                     "skipping (shorting disabled)", signal.symbol)
            return
        self._enter_long(signal)

    def _enter_long(self, signal: Signal) -> None:
        if self.dry_run or self.broker is None:
            log.info("DRY RUN: would BUY %s and attach a stop at %.2f",
                     signal.symbol, signal.stop)
            self.positions[signal.symbol] = EquityPosition(
                signal=signal, qty=0, entry_price=signal.price,
                stop=signal.stop, target=signal.target,
            )
            return

        assert self.risk is not None
        equity = self.broker.equity()
        buying_power = self.broker.buying_power()
        if not self.risk.can_open(len(self.positions), equity):
            return
        qty = self.risk.shares_for(signal.price, signal.stop, equity, buying_power)
        if qty <= 0:
            log.warning("Risk/cash budget too small for even 1 share of %s @ %.2f",
                        signal.symbol, signal.price)
            return

        self._log_order_payload(signal, qty, equity)
        resp = self.broker.buy_market(signal.symbol, qty)
        log.info("Robinhood response: %s", resp)
        try:
            self.broker.place_stop_loss(signal.symbol, qty, signal.stop)
        except Exception:
            log.exception("Stop-loss placement FAILED for %s — closing the unprotected "
                          "position immediately", signal.symbol)
            self.broker.close_position(signal.symbol)
            return
        self.positions[signal.symbol] = EquityPosition(
            signal=signal, qty=qty, entry_price=signal.price,
            stop=signal.stop, target=signal.target,
        )

    def _manage_position(self, symbol: str) -> None:
        pos = self.positions[symbol]
        if self.dry_run or self.broker is None:
            return
        try:
            price = self.broker.latest_price(symbol)
        except Exception as e:
            log.warning("Could not price %s: %s", symbol, e)
            return
        # The resting broker stop handles downside; we only act on the target.
        if price >= pos.target:
            log.info("EXIT %s: price %.2f hit target %.2f", symbol, price, pos.target)
            self._close(symbol, "target")

    def _close(self, symbol: str, reason: str) -> None:
        pos = self.positions.pop(symbol)
        if self.dry_run or self.broker is None:
            log.info("DRY RUN: would close %s (%s)", symbol, reason)
            return
        try:
            self.broker.close_position(symbol)
            log.info("Closed %s x%d (%s)", symbol, pos.qty, reason)
        except Exception:
            log.exception("Close FAILED for %s — re-tracking; manual check advised", symbol)
            self.positions[symbol] = pos

    def _flatten_all(self, reason: str) -> None:
        for symbol in list(self.positions):
            self._close(symbol, reason)

    # ---------- helpers ----------

    def _kill_switch_active(self) -> bool:
        return bool(self.settings.kill_switch_file) and os.path.exists(
            self.settings.kill_switch_file
        )

    def _log_account_banner(self) -> None:
        assert self.broker is not None
        log.info("### Account\n- Equity: $%.2f\n- Buying power: $%.2f",
                 self.broker.equity(), self.broker.buying_power())

    def _log_order_payload(self, signal: Signal, qty: int, equity: float) -> None:
        risk_dollars = qty * abs(signal.price - signal.stop)
        log.info(
            "### Order — %s\n"
            "- Side: BUY market, qty %d\n"
            "- Est. entry: $%.2f  | protective stop: $%.2f  | target: $%.2f\n"
            "- $ at risk: $%.2f (%.2f%% of $%.2f equity)",
            signal.symbol, qty, signal.price, signal.stop, signal.target,
            risk_dollars, (risk_dollars / equity * 100) if equity else 0, equity,
        )


def _market_hours(now: datetime) -> bool:
    return now.weekday() < 5 and MARKET_OPEN <= now.time() < MARKET_CLOSE
