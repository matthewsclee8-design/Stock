"""Opening Range Breakout (ORB).

Define the opening range as the high/low of the first N minutes of the
session. Go long on the first close above the range high with above-average
volume; short on the first close below the range low. One breakout per
direction per day. Stop at the opposite side of a half-range; target is a
multiple of the range size.
"""
from __future__ import annotations

from datetime import time

import numpy as np
import pandas as pd

from .base import Direction, Strategy

SESSION_OPEN = time(9, 30)


class OpeningRangeBreakout(Strategy):
    name = "orb"

    def __init__(self, range_minutes: int = 30, volume_mult: float = 1.2, target_r: float = 2.0):
        self.range_minutes = range_minutes
        self.volume_mult = volume_mult
        self.target_r = target_r  # target as multiple of risk

    def signals(self, df: pd.DataFrame) -> pd.Series:
        out = pd.Series(0, index=df.index, dtype=int)
        minutes = (
            (df.index.hour - SESSION_OPEN.hour) * 60 + (df.index.minute - SESSION_OPEN.minute)
        )
        in_range_window = (minutes >= 0) & (minutes < self.range_minutes)
        day = pd.Series(df.index.date, index=df.index)

        # Opening-range high/low per day, forward-filled across the session.
        or_high = df["high"].where(in_range_window).groupby(day.values).cummax().ffill()
        or_low = df["low"].where(in_range_window).groupby(day.values).cummin().ffill()

        avg_vol = df["volume"].rolling(20, min_periods=5).mean()
        vol_ok = df["volume"] > self.volume_mult * avg_vol

        after_range = minutes >= self.range_minutes
        breakout_up = after_range & (df["close"] > or_high) & vol_ok
        breakout_dn = after_range & (df["close"] < or_low) & vol_ok

        # Only the FIRST breakout in each direction per day fires.
        first_up = breakout_up & ~breakout_up.groupby(day.values).cummax().shift(1, fill_value=False)
        first_dn = breakout_dn & ~breakout_dn.groupby(day.values).cummax().shift(1, fill_value=False)

        out[first_up] = 1
        out[first_dn] = -1

        # Stash range levels so stops_for() can use them for the latest bar.
        self._or_high = float(or_high.iloc[-1]) if not np.isnan(or_high.iloc[-1]) else None
        self._or_low = float(or_low.iloc[-1]) if not np.isnan(or_low.iloc[-1]) else None
        return out

    def stops_for(self, direction: Direction, price: float, bar_atr: float, df: pd.DataFrame):
        or_high, or_low = getattr(self, "_or_high", None), getattr(self, "_or_low", None)
        if or_high is None or or_low is None:
            return super().stops_for(direction, price, bar_atr, df)
        mid = (or_high + or_low) / 2
        if direction is Direction.LONG:
            stop = mid
            return stop, price + self.target_r * (price - stop)
        stop = mid
        return stop, price - self.target_r * (stop - price)
