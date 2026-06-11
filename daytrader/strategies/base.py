"""Strategy framework.

Strategies are vectorized: `signals(df)` returns a +1/0/-1 Series aligned to
the bar index (+1 = bullish entry → buy calls, -1 = bearish entry → buy puts).
The same code path drives both the backtester (full history) and the live
engine (which only acts on the most recent completed bar).
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, time
from enum import Enum

import pandas as pd

from .. import indicators as ta


class Direction(Enum):
    LONG = 1    # bullish on underlying -> buy calls
    SHORT = -1  # bearish on underlying -> buy puts


@dataclass
class Signal:
    symbol: str
    direction: Direction
    price: float          # underlying price at signal
    time: datetime
    stop: float           # stop level on the underlying
    target: float         # profit target on the underlying
    strategy: str
    reason: str = ""

    @property
    def risk_per_share(self) -> float:
        return abs(self.price - self.stop)


# Default trading window (US/Eastern): skip the chaotic first bars and stop
# initiating trades late in the day so positions can be flattened by the close.
ENTRY_START = time(9, 45)
ENTRY_END = time(15, 30)
EOD_FLAT = time(15, 55)


class Strategy(ABC):
    name: str = "base"

    #: multiple of ATR for stop / target when the strategy doesn't override
    stop_atr: float = 1.0
    target_atr: float = 1.5

    @abstractmethod
    def signals(self, df: pd.DataFrame) -> pd.Series:
        """Return +1 / 0 / -1 per bar. Must not look ahead."""

    def in_entry_window(self, ts: pd.Timestamp) -> bool:
        return ENTRY_START <= ts.time() <= ENTRY_END

    def evaluate(self, symbol: str, df: pd.DataFrame) -> Signal | None:
        """Build a Signal from the latest completed bar, or None."""
        if len(df) < 30:
            return None
        sig = self.signals(df)
        last = sig.iloc[-1]
        ts = df.index[-1]
        if last == 0 or not self.in_entry_window(ts):
            return None
        direction = Direction.LONG if last > 0 else Direction.SHORT
        price = float(df["close"].iloc[-1])
        bar_atr = float(ta.atr(df).iloc[-1])
        stop, target = self.stops_for(direction, price, bar_atr, df)
        return Signal(
            symbol=symbol, direction=direction, price=price,
            time=ts.to_pydatetime(), stop=stop, target=target,
            strategy=self.name,
        )

    def stops_for(
        self, direction: Direction, price: float, bar_atr: float, df: pd.DataFrame
    ) -> tuple[float, float]:
        """Default ATR-based stop/target; strategies may override."""
        if direction is Direction.LONG:
            return price - self.stop_atr * bar_atr, price + self.target_atr * bar_atr
        return price + self.stop_atr * bar_atr, price - self.target_atr * bar_atr
