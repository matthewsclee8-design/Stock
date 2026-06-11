"""VWAP mean reversion.

When price stretches more than `band_mult` standard deviations away from the
session VWAP and RSI confirms an extreme, fade the move back toward VWAP.
Long when stretched below with RSI oversold; short when stretched above with
RSI overbought. Target is the VWAP itself; stop is a further stretch.
"""
from __future__ import annotations

import pandas as pd

from .. import indicators as ta
from .base import Direction, Strategy


class VwapReversion(Strategy):
    name = "vwap"

    def __init__(self, band_mult: float = 2.0, rsi_low: float = 30, rsi_high: float = 70,
                 std_window: int = 20):
        self.band_mult = band_mult
        self.rsi_low = rsi_low
        self.rsi_high = rsi_high
        self.std_window = std_window

    def signals(self, df: pd.DataFrame) -> pd.Series:
        vwap = ta.session_vwap(df)
        stretch = df["close"] - vwap
        band = ta.rolling_std_from_vwap(df, self.std_window) * self.band_mult
        rsi = ta.rsi(df["close"])

        below = (stretch < -band) & (rsi < self.rsi_low)
        above = (stretch > band) & (rsi > self.rsi_high)

        # Fire on the first bar of each excursion, not every bar while stretched.
        long_entry = below & ~below.shift(1, fill_value=False)
        short_entry = above & ~above.shift(1, fill_value=False)

        out = pd.Series(0, index=df.index, dtype=int)
        out[long_entry] = 1
        out[short_entry] = -1

        self._vwap_last = float(vwap.iloc[-1])
        self._band_last = float(band.iloc[-1]) if pd.notna(band.iloc[-1]) else None
        return out

    def stops_for(self, direction: Direction, price: float, bar_atr: float, df: pd.DataFrame):
        vwap, band = getattr(self, "_vwap_last", None), getattr(self, "_band_last", None)
        if vwap is None or band is None:
            return super().stops_for(direction, price, bar_atr, df)
        if direction is Direction.LONG:
            return price - band, vwap   # stop = one more band of pain, target = VWAP
        return price + band, vwap
