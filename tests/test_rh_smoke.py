"""Offline tests for the Robinhood equity adapter and engine.

No network, no robin_stocks, no real login: the engine talks to a FakeBroker
and a deterministic stub strategy. Verifies position sizing caps, the buy ->
protective-stop order sequence, the kill switch, and the no-shorting rule.

Run: python tests/test_rh_smoke.py   (or: python -m pytest tests/ -q)
"""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from daytrader.config import Settings
from daytrader.equity_engine import EquityEngine
from daytrader.risk import RiskManager
from daytrader.strategies.base import Direction, Signal


class StubStrategy:
    """Returns a fixed signal so the engine path is deterministic."""
    name = "stub"

    def __init__(self, signal: Signal | None):
        self._signal = signal

    def evaluate(self, symbol: str, df) -> Signal | None:
        return self._signal


class FakeBroker:
    def __init__(self, equity=10_000.0, buying_power=10_000.0, price=100.0):
        self._equity = equity
        self._bp = buying_power
        self._price = price
        self._positions: dict[str, float] = {}
        self.calls: list[tuple] = []

    def equity(self):
        return self._equity

    def buying_power(self):
        return self._bp

    def positions(self):
        return dict(self._positions)

    def latest_price(self, symbol):
        return self._price

    def buy_market(self, symbol, qty):
        self.calls.append(("buy", symbol, qty))
        self._positions[symbol] = self._positions.get(symbol, 0) + qty
        return {"id": "fake-order-1", "state": "filled"}

    def sell_market(self, symbol, qty):
        self.calls.append(("sell", symbol, qty))
        self._positions.pop(symbol, None)
        return {"id": "fake-order-2", "state": "filled"}

    def place_stop_loss(self, symbol, qty, stop_price):
        self.calls.append(("stop", symbol, qty, round(stop_price, 2)))
        return {"id": "fake-stop-1"}

    def cancel_symbol_orders(self, symbol):
        return 0

    def close_position(self, symbol):
        self.calls.append(("close", symbol))
        self._positions.pop(symbol, None)
        return {"id": "fake-order-3"}


def _settings(**over):
    s = Settings()
    s.risk_per_trade_pct = over.get("risk_per_trade_pct", 1.0)
    s.max_position_pct = over.get("max_position_pct", 25.0)
    s.max_daily_loss_pct = over.get("max_daily_loss_pct", 3.0)
    s.max_open_positions = over.get("max_open_positions", 5)
    s.kill_switch_file = over.get("kill_switch_file", s.kill_switch_file)
    return s


def _long_signal(symbol="AAPL", price=100.0, stop=98.0, target=104.0):
    return Signal(symbol=symbol, direction=Direction.LONG, price=price,
                  time=datetime(2026, 6, 11, 10, 0), stop=stop, target=target,
                  strategy="stub")


def test_shares_for_caps():
    # Loose notional cap (100%) so the *risk* cap can bind: $100 budget / $2 = 50.
    rm_loose = RiskManager(_settings(risk_per_trade_pct=1.0, max_position_pct=100.0),
                           starting_equity=10_000.0)
    assert rm_loose.shares_for(price=100.0, stop=98.0, equity=10_000.0, buying_power=10_000.0) == 50
    # Low buying power binds instead: $500 / $100 = 5 shares.
    assert rm_loose.shares_for(price=100.0, stop=98.0, equity=10_000.0, buying_power=500.0) == 5

    # Tight 25% notional cap binds despite a near-zero stop distance:
    # 25% of 10k = $2500 / $100 = 25 shares.
    rm_tight = RiskManager(_settings(risk_per_trade_pct=1.0, max_position_pct=25.0),
                           starting_equity=10_000.0)
    assert rm_tight.shares_for(price=100.0, stop=99.99, equity=10_000.0, buying_power=10_000.0) == 25

    # Degenerate inputs -> no trade.
    assert rm_loose.shares_for(price=100.0, stop=100.0, equity=10_000.0, buying_power=10_000.0) == 0
    assert rm_loose.shares_for(price=0.0, stop=0.0, equity=10_000.0, buying_power=10_000.0) == 0
    print("  shares_for caps (risk / notional / cash / degenerate) OK")


def test_live_buy_then_stop():
    broker = FakeBroker(equity=10_000.0, buying_power=10_000.0)
    eng = EquityEngine(
        symbols=["AAPL"], strategies=[StubStrategy(_long_signal())],
        settings=_settings(max_position_pct=100.0), dry_run=False, broker=broker,
        data_fn=lambda *a: object(),  # data is ignored by the stub strategy
    )
    eng.tick(datetime(2026, 6, 11, 10, 0))
    assert ("buy", "AAPL", 50) in broker.calls, "expected risk-sized buy of 50 shares"
    assert ("stop", "AAPL", 50, 98.0) in broker.calls, "expected protective stop after buy"
    assert broker.calls.index(("buy", "AAPL", 50)) < broker.calls.index(("stop", "AAPL", 50, 98.0)), \
        "stop must be placed AFTER the buy"
    assert "AAPL" in eng.positions
    print("  live buy -> protective stop sequence OK")


def test_no_shorting():
    broker = FakeBroker()
    short_sig = Signal(symbol="AAPL", direction=Direction.SHORT, price=100.0,
                       time=datetime(2026, 6, 11, 10, 0), stop=102.0, target=96.0,
                       strategy="stub")
    eng = EquityEngine(symbols=["AAPL"], strategies=[StubStrategy(short_sig)],
                       settings=_settings(), dry_run=False, broker=broker,
                       data_fn=lambda *a: object())
    eng.tick(datetime(2026, 6, 11, 10, 0))
    assert broker.calls == [], "bearish signal with no position must place no orders"
    print("  no-shorting rule OK")


def test_kill_switch_blocks_entries():
    with tempfile.TemporaryDirectory() as d:
        halt = os.path.join(d, ".HALT")
        Path(halt).touch()
        broker = FakeBroker()
        eng = EquityEngine(symbols=["AAPL"], strategies=[StubStrategy(_long_signal())],
                           settings=_settings(kill_switch_file=halt), dry_run=False,
                           broker=broker, data_fn=lambda *a: object())
        eng.tick(datetime(2026, 6, 11, 10, 0))
        assert broker.calls == [], "kill switch present must block all new entries"
    print("  kill switch blocks entries OK")


def test_dry_run_places_nothing():
    eng = EquityEngine(symbols=["AAPL"], strategies=[StubStrategy(_long_signal())],
                       settings=_settings(), dry_run=True,
                       data_fn=lambda *a: object())
    eng.tick(datetime(2026, 6, 11, 10, 0))
    assert eng.broker is None, "dry-run must not create a broker (no login)"
    assert "AAPL" in eng.positions and eng.positions["AAPL"].qty == 0
    print("  dry-run places nothing OK")


if __name__ == "__main__":
    for fn in (test_shares_for_caps, test_live_buy_then_stop, test_no_shorting,
               test_kill_switch_blocks_entries, test_dry_run_places_nothing):
        print(f"{fn.__name__}:")
        fn()
    print("\nAll Robinhood adapter tests passed.")
