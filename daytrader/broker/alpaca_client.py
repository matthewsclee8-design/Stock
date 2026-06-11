"""Alpaca options trading wrapper.

Uses alpaca-py. Defaults to PAPER trading — live trading requires explicitly
setting ALPACA_PAPER=false. Long calls and long puts only (options trading
level 2), which keeps risk strictly limited to premium paid.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta

from alpaca.data.historical.option import OptionHistoricalDataClient
from alpaca.data.requests import OptionChainRequest, OptionLatestQuoteRequest
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import AssetStatus, ContractType, OrderSide, TimeInForce
from alpaca.trading.requests import (
    GetOptionContractsRequest,
    LimitOrderRequest,
    MarketOrderRequest,
)

from ..config import Settings

log = logging.getLogger(__name__)


@dataclass
class OptionQuote:
    symbol: str           # OCC symbol, e.g. SPY260612C00600000
    bid: float
    ask: float
    delta: float | None
    strike: float
    expiry: date
    contract_type: str    # "call" | "put"

    @property
    def mid(self) -> float:
        return round((self.bid + self.ask) / 2, 2)

    @property
    def spread_pct(self) -> float:
        return (self.ask - self.bid) / self.mid if self.mid else float("inf")


class AlpacaBroker:
    def __init__(self, settings: Settings):
        settings.require_keys()
        self.settings = settings
        self.trading = TradingClient(
            settings.alpaca_api_key, settings.alpaca_secret_key, paper=settings.paper
        )
        self.option_data = OptionHistoricalDataClient(
            settings.alpaca_api_key, settings.alpaca_secret_key
        )
        mode = "PAPER" if settings.paper else "LIVE"
        log.info("Alpaca broker initialized in %s mode", mode)

    # ---------- account ----------

    def equity(self) -> float:
        return float(self.trading.get_account().equity)

    def buying_power(self) -> float:
        return float(self.trading.get_account().options_buying_power)

    def open_option_positions(self) -> list:
        return [p for p in self.trading.get_all_positions() if p.asset_class == "us_option"]

    # ---------- option chain ----------

    def get_chain(
        self, underlying: str, contract_type: str, min_dte: int, max_dte: int,
        strike_lo: float | None = None, strike_hi: float | None = None,
    ) -> list[OptionQuote]:
        """Snapshot chain with greeks for one side (calls or puts)."""
        today = date.today()
        req = OptionChainRequest(
            underlying_symbol=underlying,
            type=ContractType.CALL if contract_type == "call" else ContractType.PUT,
            expiration_date_gte=today + timedelta(days=min_dte),
            expiration_date_lte=today + timedelta(days=max_dte),
            strike_price_gte=strike_lo,
            strike_price_lte=strike_hi,
        )
        snapshots = self.option_data.get_option_chain(req)
        quotes: list[OptionQuote] = []
        for occ_symbol, snap in snapshots.items():
            quote = getattr(snap, "latest_quote", None)
            if quote is None or quote.bid_price is None or quote.ask_price is None:
                continue
            greeks = getattr(snap, "greeks", None)
            strike, expiry, ctype = _parse_occ(occ_symbol)
            quotes.append(
                OptionQuote(
                    symbol=occ_symbol,
                    bid=float(quote.bid_price),
                    ask=float(quote.ask_price),
                    delta=float(greeks.delta) if greeks and greeks.delta is not None else None,
                    strike=strike,
                    expiry=expiry,
                    contract_type=ctype,
                )
            )
        return quotes

    def list_contracts(self, underlying: str, contract_type: str, min_dte: int, max_dte: int):
        """Tradeable contract metadata from the trading API (no quotes)."""
        today = date.today()
        req = GetOptionContractsRequest(
            underlying_symbols=[underlying],
            type=ContractType.CALL if contract_type == "call" else ContractType.PUT,
            status=AssetStatus.ACTIVE,
            expiration_date_gte=today + timedelta(days=min_dte),
            expiration_date_lte=today + timedelta(days=max_dte),
            limit=500,
        )
        return self.trading.get_option_contracts(req).option_contracts or []

    def latest_quote(self, occ_symbol: str) -> tuple[float, float]:
        res = self.option_data.get_option_latest_quote(
            OptionLatestQuoteRequest(symbol_or_symbols=occ_symbol)
        )
        q = res[occ_symbol]
        return float(q.bid_price), float(q.ask_price)

    # ---------- orders ----------

    def buy_option(self, occ_symbol: str, qty: int, limit_price: float | None = None):
        """Buy-to-open `qty` contracts. Limit order if a price is given."""
        if limit_price is not None:
            req = LimitOrderRequest(
                symbol=occ_symbol, qty=qty, side=OrderSide.BUY,
                time_in_force=TimeInForce.DAY, limit_price=round(limit_price, 2),
            )
        else:
            req = MarketOrderRequest(
                symbol=occ_symbol, qty=qty, side=OrderSide.BUY, time_in_force=TimeInForce.DAY
            )
        order = self.trading.submit_order(req)
        log.info("Submitted BUY %s x%d (order %s)", occ_symbol, qty, order.id)
        return order

    def sell_option(self, occ_symbol: str, qty: int, limit_price: float | None = None):
        """Sell-to-close `qty` contracts."""
        if limit_price is not None:
            req = LimitOrderRequest(
                symbol=occ_symbol, qty=qty, side=OrderSide.SELL,
                time_in_force=TimeInForce.DAY, limit_price=round(limit_price, 2),
            )
        else:
            req = MarketOrderRequest(
                symbol=occ_symbol, qty=qty, side=OrderSide.SELL, time_in_force=TimeInForce.DAY
            )
        order = self.trading.submit_order(req)
        log.info("Submitted SELL %s x%d (order %s)", occ_symbol, qty, order.id)
        return order

    def close_position(self, occ_symbol: str):
        order = self.trading.close_position(occ_symbol)
        log.info("Closing position %s (order %s)", occ_symbol, getattr(order, "id", "?"))
        return order

    def close_all(self):
        log.warning("Closing ALL open positions")
        return self.trading.close_all_positions(cancel_orders=True)


def _parse_occ(occ_symbol: str) -> tuple[float, date, str]:
    """Parse an OCC symbol like SPY260612C00600000 -> (strike, expiry, type)."""
    body = occ_symbol[-15:]
    yy, mm, dd = int(body[0:2]), int(body[2:4]), int(body[4:6])
    ctype = "call" if body[6] == "C" else "put"
    strike = int(body[7:]) / 1000
    return strike, date(2000 + yy, mm, dd), ctype
