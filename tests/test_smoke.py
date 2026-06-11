"""Offline smoke tests on synthetic intraday data.

These don't need network access: they verify indicator math, that each
strategy produces sane signals without lookahead crashes, that the
backtester runs end-to-end, and that OCC option symbols parse correctly.

Run with: python -m pytest tests/ -q   (or just: python tests/test_smoke.py)
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from daytrader import indicators as ta
from daytrader.backtest import run_backtest
from daytrader.broker.alpaca_client import _parse_occ
from daytrader.strategies import STRATEGIES


def make_intraday(days: int = 10, seed: int = 7) -> pd.DataFrame:
    """Synthetic 5-minute session bars (9:30–16:00 ET) with trends + noise."""
    rng = np.random.default_rng(seed)
    frames = []
    price = 500.0
    start = pd.Timestamp("2026-06-01", tz="America/New_York")
    for d in range(days):
        day = start + pd.Timedelta(days=d)
        if day.weekday() >= 5:
            continue
        idx = pd.date_range(day + pd.Timedelta(hours=9, minutes=30),
                            day + pd.Timedelta(hours=15, minutes=55), freq="5min")
        n = len(idx)
        drift = rng.choice([-0.04, 0.0, 0.04])  # trend day up/flat/down
        rets = rng.normal(drift, 0.08, n)
        closes = price * np.exp(np.cumsum(rets) / 100)
        opens = np.concatenate([[price], closes[:-1]])
        highs = np.maximum(opens, closes) + np.abs(rng.normal(0, 0.3, n))
        lows = np.minimum(opens, closes) - np.abs(rng.normal(0, 0.3, n))
        vols = rng.integers(50_000, 500_000, n).astype(float)
        frames.append(pd.DataFrame(
            {"open": opens, "high": highs, "low": lows, "close": closes, "volume": vols},
            index=idx,
        ))
        price = closes[-1]
    return pd.concat(frames)


def test_indicators():
    df = make_intraday()
    vwap = ta.session_vwap(df)
    assert vwap.notna().all(), "VWAP has NaNs"
    # VWAP must reset daily: first bar of each day equals its typical price
    first_bars = df.groupby(df.index.date).head(1)
    expected = (first_bars["high"] + first_bars["low"] + first_bars["close"]) / 3
    assert np.allclose(vwap.loc[first_bars.index], expected), "VWAP doesn't reset daily"

    r = ta.rsi(df["close"])
    assert r.between(0, 100).all(), "RSI out of [0, 100]"
    assert (ta.atr(df) > 0).iloc[5:].all(), "ATR not positive"
    print("  indicators OK")


def test_strategies_no_lookahead():
    df = make_intraday()
    for name, cls in STRATEGIES.items():
        strat = cls()
        sig_full = strat.signals(df)
        assert set(sig_full.unique()) <= {-1, 0, 1}, f"{name}: bad signal values"
        # Signal at bar i must be identical when future bars are removed.
        cut = len(df) // 2
        sig_half = cls().signals(df.iloc[:cut])
        mismatches = (sig_full.iloc[:cut] != sig_half).sum()
        assert mismatches == 0, f"{name}: {mismatches} signals change when future data is hidden (lookahead!)"
        print(f"  {name}: {int((sig_full != 0).sum())} signals over {df.index.nunique()} bars, no lookahead")


def test_backtest_runs():
    df = make_intraday(days=15)
    for name, cls in STRATEGIES.items():
        result = run_backtest(df, cls(), "TEST")
        for t in result.trades:
            assert t.exit_time >= t.signal.time, f"{name}: exit before entry"
            assert t.signal.risk_per_share > 0, f"{name}: zero-risk trade"
        print(f"  {name}: backtest produced {len(result.trades)} trades")


def test_occ_parsing():
    strike, expiry, ctype = _parse_occ("SPY260612C00600000")
    assert (strike, expiry, ctype) == (600.0, date(2026, 6, 12), "call")
    strike, expiry, ctype = _parse_occ("QQQ261218P00485500")
    assert (strike, expiry, ctype) == (485.5, date(2026, 12, 18), "put")
    print("  OCC symbol parsing OK")


if __name__ == "__main__":
    for fn in (test_indicators, test_strategies_no_lookahead, test_backtest_runs, test_occ_parsing):
        print(f"{fn.__name__}:")
        fn()
    print("\nAll smoke tests passed.")
