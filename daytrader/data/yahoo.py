"""Market data via yfinance.

Yahoo serves 1m bars for the last ~7 days and 5m/15m bars for ~60 days,
delayed up to ~15 minutes on the free feed. Good enough for signal research
and slower intraday strategies; not for sub-minute scalping.
"""
from __future__ import annotations

import logging

import pandas as pd
import yfinance as yf

log = logging.getLogger(__name__)

_COLUMN_MAP = {"Open": "open", "High": "high", "Low": "low", "Close": "close", "Volume": "volume"}


def fetch_intraday(symbol: str, interval: str = "5m", period: str = "5d") -> pd.DataFrame:
    """Fetch intraday OHLCV bars, normalized to lowercase columns.

    interval: 1m, 2m, 5m, 15m, 30m, 60m
    period:   1d, 5d, 7d, 30d, 60d (Yahoo caps 1m data at 7d)
    """
    df = yf.download(
        symbol,
        interval=interval,
        period=period,
        progress=False,
        auto_adjust=True,
        prepost=False,
        multi_level_index=False,
    )
    if df is None or df.empty:
        raise RuntimeError(f"No data returned from Yahoo for {symbol} ({interval}/{period})")
    df = df.rename(columns=_COLUMN_MAP)[list(_COLUMN_MAP.values())]
    df = df.dropna(subset=["close"])
    # yfinance returns exchange-local tz (US/Eastern for US equities); keep it —
    # session logic (opening range, EOD flat) depends on Eastern time.
    if df.index.tz is None:
        df.index = df.index.tz_localize("America/New_York")
    return df


def fetch_daily(symbol: str, period: str = "1y") -> pd.DataFrame:
    """Daily bars, used for context (prior day high/low, gaps)."""
    df = yf.download(
        symbol, interval="1d", period=period, progress=False,
        auto_adjust=True, multi_level_index=False,
    )
    if df is None or df.empty:
        raise RuntimeError(f"No daily data returned from Yahoo for {symbol}")
    return df.rename(columns=_COLUMN_MAP)[list(_COLUMN_MAP.values())].dropna(subset=["close"])


def latest_price(symbol: str) -> float:
    """Most recent traded price (delayed on the free feed)."""
    ticker = yf.Ticker(symbol)
    price = ticker.fast_info.get("last_price") or ticker.fast_info.get("lastPrice")
    if price:
        return float(price)
    df = fetch_intraday(symbol, interval="1m", period="1d")
    return float(df["close"].iloc[-1])


def fetch_option_chain(symbol: str, expiry: str | None = None) -> dict:
    """Yahoo option chain for research/inspection.

    Returns {"expiry": str, "calls": DataFrame, "puts": DataFrame}.
    NOTE: live order routing uses Alpaca's chain (it has greeks and the
    tradeable contract symbols); this is for analysis only.
    """
    ticker = yf.Ticker(symbol)
    expirations = ticker.options
    if not expirations:
        raise RuntimeError(f"No option expirations found for {symbol}")
    if expiry is None:
        expiry = expirations[0]
    elif expiry not in expirations:
        raise ValueError(f"{expiry} not in available expirations: {expirations[:10]}")
    chain = ticker.option_chain(expiry)
    return {"expiry": expiry, "calls": chain.calls, "puts": chain.puts}
