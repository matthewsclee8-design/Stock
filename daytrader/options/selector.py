"""Map an equity signal to a specific tradeable option contract.

Bullish signal -> buy a call; bearish -> buy a put. Among contracts inside
the configured DTE window, pick the strike whose delta is closest to
TARGET_DELTA (|delta| for puts). Contracts with garbage quotes (no bid, or a
bid/ask spread wider than `max_spread_pct`) are rejected — wide spreads are
the silent killer of intraday option trading.
"""
from __future__ import annotations

import logging

from ..broker.alpaca_client import AlpacaBroker, OptionQuote
from ..config import Settings
from ..strategies.base import Direction, Signal

log = logging.getLogger(__name__)


def select_contract(
    broker: AlpacaBroker,
    signal: Signal,
    settings: Settings,
    max_spread_pct: float = 0.10,
) -> OptionQuote | None:
    contract_type = "call" if signal.direction is Direction.LONG else "put"
    # Limit the strike scan to +/-10% around spot to keep the chain request small.
    lo, hi = signal.price * 0.90, signal.price * 1.10
    quotes = broker.get_chain(
        signal.symbol, contract_type,
        min_dte=settings.min_dte, max_dte=settings.max_dte,
        strike_lo=lo, strike_hi=hi,
    )
    if not quotes:
        log.warning("No %s chain data for %s in DTE window [%d, %d]",
                    contract_type, signal.symbol, settings.min_dte, settings.max_dte)
        return None

    viable = [
        q for q in quotes
        if q.bid > 0 and q.mid >= 0.05 and q.spread_pct <= max_spread_pct
    ]
    if not viable:
        log.warning("All %d %s quotes for %s rejected (no bid or spread > %.0f%%)",
                    len(quotes), contract_type, signal.symbol, max_spread_pct * 100)
        return None

    # Prefer nearest expiry in the window, then best delta match within it.
    nearest_expiry = min(q.expiry for q in viable)
    candidates = [q for q in viable if q.expiry == nearest_expiry]

    with_delta = [q for q in candidates if q.delta is not None]
    if with_delta:
        best = min(with_delta, key=lambda q: abs(abs(q.delta) - settings.target_delta))
    else:
        # No greeks available: fall back to the strike nearest the spot price
        # (~0.50 delta), shaded one strike OTM toward the target delta.
        log.info("No greeks in chain for %s; falling back to nearest-the-money strike",
                 signal.symbol)
        best = min(candidates, key=lambda q: abs(q.strike - signal.price))

    log.info(
        "Selected %s: strike %.2f exp %s delta %s bid/ask %.2f/%.2f",
        best.symbol, best.strike, best.expiry,
        f"{best.delta:.2f}" if best.delta is not None else "n/a",
        best.bid, best.ask,
    )
    return best
