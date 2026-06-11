"""EMA crossover — the plainest trend strategy there is.

Long when the fast EMA crosses above the slow EMA; flat/exit when it crosses
back below. No VWAP / MACD / RSI confirmation (that is what `momentum` adds) —
this is the bare crossover so its behavior is easy to reason about and audit
before any real money is involved.

Stops and targets default to ATR multiples from the base Strategy. Signals are
vectorized and lookahead-free: the cross on bar *t* uses only bars <= t.
"""
from __future__ import annotations

import pandas as pd

from .. import indicators as ta
from .base import Strategy


class EmaCross(Strategy):
    name = "ema_cross"
    stop_atr = 1.5
    target_atr = 2.0

    def __init__(self, fast: int = 12, slow: int = 26):
        if fast >= slow:
            raise ValueError(f"fast ({fast}) must be < slow ({slow})")
        self.fast = fast
        self.slow = slow

    def signals(self, df: pd.DataFrame) -> pd.Series:
        close = df["close"]
        fast = ta.ema(close, self.fast)
        slow = ta.ema(close, self.slow)

        cross_up = (fast > slow) & (fast.shift(1) <= slow.shift(1))
        cross_dn = (fast < slow) & (fast.shift(1) >= slow.shift(1))

        out = pd.Series(0, index=df.index, dtype=int)
        out[cross_up] = 1
        out[cross_dn] = -1
        return out
