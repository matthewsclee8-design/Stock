"""EMA momentum / trend continuation.

Long when the fast EMA crosses above the slow EMA while price is above the
session VWAP, MACD histogram is rising, and RSI shows momentum without being
exhausted. Mirror conditions for shorts. Classic trend-day continuation entry.
"""
from __future__ import annotations

import pandas as pd

from .. import indicators as ta
from .base import Strategy


class EmaMomentum(Strategy):
    name = "momentum"
    stop_atr = 1.2
    target_atr = 2.0

    def __init__(self, fast: int = 9, slow: int = 21):
        self.fast = fast
        self.slow = slow

    def signals(self, df: pd.DataFrame) -> pd.Series:
        close = df["close"]
        fast = ta.ema(close, self.fast)
        slow = ta.ema(close, self.slow)
        vwap = ta.session_vwap(df)
        _, _, hist = ta.macd(close)
        rsi = ta.rsi(close)

        cross_up = (fast > slow) & (fast.shift(1) <= slow.shift(1))
        cross_dn = (fast < slow) & (fast.shift(1) >= slow.shift(1))
        hist_rising = hist > hist.shift(1)
        hist_falling = hist < hist.shift(1)

        long_entry = cross_up & (close > vwap) & hist_rising & rsi.between(50, 75)
        short_entry = cross_dn & (close < vwap) & hist_falling & rsi.between(25, 50)

        out = pd.Series(0, index=df.index, dtype=int)
        out[long_entry] = 1
        out[short_entry] = -1
        return out
