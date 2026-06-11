"""Walk-forward backtester for the intraday strategies.

Simulates signals on the underlying with stop/target/end-of-day exits, then
approximates the option P&L using a constant-delta model: option return ≈
underlying move × delta × 100 per contract, minus a per-side cost haircut for
spread/slippage. This deliberately ignores gamma and theta, so treat results
as a *signal quality* measure, not a promise of option returns — theta decay
makes real 0-7 DTE results worse on slow trades and gamma makes fast wins
better.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time

import pandas as pd

from .strategies.base import Direction, Signal, Strategy, EOD_FLAT


@dataclass
class Trade:
    signal: Signal
    exit_time: datetime
    exit_price: float
    exit_reason: str  # "target" | "stop" | "eod"

    @property
    def underlying_pnl(self) -> float:
        move = self.exit_price - self.signal.price
        return move if self.signal.direction is Direction.LONG else -move

    @property
    def r_multiple(self) -> float:
        risk = self.signal.risk_per_share
        return self.underlying_pnl / risk if risk else 0.0


@dataclass
class BacktestResult:
    symbol: str
    strategy: str
    trades: list[Trade] = field(default_factory=list)
    delta: float = 0.40
    cost_per_side: float = 0.02  # option $ haircut per side (spread + slippage)

    @property
    def option_pnl_per_contract(self) -> float:
        gross = sum(t.underlying_pnl * self.delta * 100 for t in self.trades)
        costs = len(self.trades) * 2 * self.cost_per_side * 100
        return gross - costs

    def summary(self) -> str:
        n = len(self.trades)
        if n == 0:
            return f"{self.symbol} / {self.strategy}: no trades generated."
        wins = [t for t in self.trades if t.underlying_pnl > 0]
        win_rate = len(wins) / n * 100
        avg_r = sum(t.r_multiple for t in self.trades) / n
        total_pts = sum(t.underlying_pnl for t in self.trades)
        by_exit = pd.Series([t.exit_reason for t in self.trades]).value_counts().to_dict()
        lines = [
            f"Backtest — {self.symbol} / {self.strategy}",
            f"  Trades:                {n}",
            f"  Win rate:              {win_rate:.1f}%",
            f"  Avg R multiple:        {avg_r:+.2f}",
            f"  Underlying P&L (pts):  {total_pts:+.2f}",
            f"  Option P&L/contract:   ${self.option_pnl_per_contract:+,.0f}  "
            f"(constant delta={self.delta}, costs included; ignores theta/gamma)",
            f"  Exits:                 {by_exit}",
        ]
        return "\n".join(lines)


def run_backtest(
    df: pd.DataFrame,
    strategy: Strategy,
    symbol: str,
    delta: float = 0.40,
) -> BacktestResult:
    """One position at a time; entry at the close of the signal bar."""
    sig = strategy.signals(df)
    result = BacktestResult(symbol=symbol, strategy=strategy.name, delta=delta)
    open_trade: Signal | None = None

    for i in range(len(df)):
        ts = df.index[i]
        bar = df.iloc[i]

        if open_trade is not None:
            exit_info = _check_exit(open_trade, bar, ts)
            if exit_info:
                result.trades.append(Trade(open_trade, *exit_info))
                open_trade = None

        if open_trade is None and sig.iloc[i] != 0 and strategy.in_entry_window(ts):
            direction = Direction.LONG if sig.iloc[i] > 0 else Direction.SHORT
            price = float(bar["close"])
            # Recompute strategy-specific stops on data up to this bar only.
            window = df.iloc[: i + 1]
            strategy.signals(window)  # refresh internal levels (no lookahead)
            from . import indicators as ta
            bar_atr = float(ta.atr(window).iloc[-1])
            stop, target = strategy.stops_for(direction, price, bar_atr, window)
            open_trade = Signal(
                symbol=symbol, direction=direction, price=price,
                time=ts.to_pydatetime(), stop=stop, target=target,
                strategy=strategy.name,
            )
    return result


def _check_exit(trade: Signal, bar: pd.Series, ts) -> tuple | None:
    """Return (exit_time, exit_price, reason) if the bar exits the trade.

    Conservative fill assumption: if a bar touches both stop and target,
    the stop fills first.
    """
    if trade.direction is Direction.LONG:
        if bar["low"] <= trade.stop:
            return ts.to_pydatetime(), float(trade.stop), "stop"
        if bar["high"] >= trade.target:
            return ts.to_pydatetime(), float(trade.target), "target"
    else:
        if bar["high"] >= trade.stop:
            return ts.to_pydatetime(), float(trade.stop), "stop"
        if bar["low"] <= trade.target:
            return ts.to_pydatetime(), float(trade.target), "target"
    if ts.time() >= EOD_FLAT:
        return ts.to_pydatetime(), float(bar["close"]), "eod"
    return None
