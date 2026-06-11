"""Configuration loaded from environment variables (and .env if present)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # .env loading is a convenience; plain env vars still work
    pass


def _env_bool(name: str, default: bool) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def _env_float(name: str, default: float) -> float:
    val = os.getenv(name)
    return float(val) if val else default


def _env_int(name: str, default: int) -> int:
    val = os.getenv(name)
    return int(val) if val else default


@dataclass
class Settings:
    # Alpaca credentials
    alpaca_api_key: str = field(default_factory=lambda: os.getenv("ALPACA_API_KEY", ""))
    alpaca_secret_key: str = field(default_factory=lambda: os.getenv("ALPACA_SECRET_KEY", ""))
    paper: bool = field(default_factory=lambda: _env_bool("ALPACA_PAPER", True))

    # Risk
    risk_per_trade_pct: float = field(default_factory=lambda: _env_float("RISK_PER_TRADE_PCT", 1.0))
    max_daily_loss_pct: float = field(default_factory=lambda: _env_float("MAX_DAILY_LOSS_PCT", 3.0))
    max_contracts: int = field(default_factory=lambda: _env_int("MAX_CONTRACTS", 5))
    max_open_positions: int = field(default_factory=lambda: _env_int("MAX_OPEN_POSITIONS", 2))

    # Option selection
    target_delta: float = field(default_factory=lambda: _env_float("TARGET_DELTA", 0.40))
    min_dte: int = field(default_factory=lambda: _env_int("MIN_DTE", 0))
    max_dte: int = field(default_factory=lambda: _env_int("MAX_DTE", 7))

    # Equity trading (Robinhood adapter)
    # Cap any single position's notional at this % of equity, independent of the
    # per-trade risk budget — stops a tiny stop-distance from sizing into a
    # giant position. No-margin: shares are also capped by buying power.
    max_position_pct: float = field(default_factory=lambda: _env_float("MAX_POSITION_PCT", 25.0))
    # Touch this file (default ./.HALT) to stop all new entries immediately.
    kill_switch_file: str = field(default_factory=lambda: os.getenv("KILL_SWITCH_FILE", ".HALT"))
    # OS keychain service name secrets_store reads/writes under.
    rh_keychain_service: str = field(
        default_factory=lambda: os.getenv("RH_KEYCHAIN_SERVICE", "robinhood-algorithmic-trader")
    )

    def require_keys(self) -> None:
        if not self.alpaca_api_key or not self.alpaca_secret_key:
            raise RuntimeError(
                "Missing Alpaca credentials. Copy .env.example to .env and fill in "
                "ALPACA_API_KEY / ALPACA_SECRET_KEY (free paper keys at app.alpaca.markets)."
            )


settings = Settings()
