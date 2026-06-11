"""Position sizing and daily risk guards.

A long option's worst case is losing 100% of the premium, so size contracts
such that total premium <= risk_per_trade_pct of equity. A daily loss
circuit-breaker halts new entries once the account is down max_daily_loss_pct
from the day's starting equity.
"""
from __future__ import annotations

import logging
from datetime import date

from .config import Settings

log = logging.getLogger(__name__)


class RiskManager:
    def __init__(self, settings: Settings, starting_equity: float):
        self.settings = settings
        self.day = date.today()
        self.starting_equity = starting_equity

    def contracts_for(self, premium: float, equity: float) -> int:
        """How many contracts can we buy risking risk_per_trade_pct of equity?"""
        if premium <= 0:
            return 0
        risk_budget = equity * self.settings.risk_per_trade_pct / 100
        qty = int(risk_budget // (premium * 100))  # 100 shares per contract
        return max(0, min(qty, self.settings.max_contracts))

    def daily_loss_hit(self, current_equity: float) -> bool:
        if date.today() != self.day:  # new session, reset the anchor
            self.day = date.today()
            self.starting_equity = current_equity
            return False
        drawdown_pct = (self.starting_equity - current_equity) / self.starting_equity * 100
        if drawdown_pct >= self.settings.max_daily_loss_pct:
            log.error(
                "DAILY LOSS LIMIT HIT: down %.2f%% (limit %.2f%%). No new entries today.",
                drawdown_pct, self.settings.max_daily_loss_pct,
            )
            return True
        return False

    def can_open(self, open_positions: int, current_equity: float) -> bool:
        if open_positions >= self.settings.max_open_positions:
            log.info("Max open positions (%d) reached; skipping entry",
                     self.settings.max_open_positions)
            return False
        return not self.daily_loss_hit(current_equity)
