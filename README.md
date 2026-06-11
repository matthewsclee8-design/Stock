# Day-Trading Options Bot

Intraday strategies on **yfinance** data, executed as **long calls / long puts**
through the **Alpaca options trading API** (paper trading by default).

```
yfinance bars ──> strategies (ORB / VWAP / momentum) ──> signal (long or short)
                                                            │
                              Alpaca option chain <─────────┘
                              (pick strike by delta, reject wide spreads)
                                                            │
                              risk manager (size, daily loss cap)
                                                            │
                              Alpaca order  ──>  paper or live account
```

> **Disclaimer:** This is educational software, not financial advice. Day
> trading short-dated options is one of the fastest known ways to lose money.
> Everything defaults to paper trading — keep it there until backtests *and*
> extended paper results convince you otherwise.

## Setup

```bash
pip install -r requirements.txt
cp .env.example .env        # then add your Alpaca keys
```

Free paper-trading API keys: <https://app.alpaca.markets> (sign up → Paper
account → API Keys). Options paper trading is enabled by default at level 2
(long calls/puts), which is all this bot uses.

## Usage

### 1. Backtest a strategy

```bash
python main.py backtest --symbol SPY --strategy orb --interval 5m --period 30d
python main.py backtest --symbol QQQ --strategy vwap
python main.py backtest --symbol TSLA --strategy momentum --interval 15m --period 60d
```

Reports win rate, average R-multiple, underlying P&L, and an *approximate*
option P&L per contract (constant-delta model with spread costs — it ignores
theta/gamma, so treat it as a signal-quality score, not a promised return).

### 2. Inspect an option chain (Yahoo data)

```bash
python main.py chain --symbol SPY
python main.py chain --symbol SPY --expiry 2026-06-19
```

### 3. Run the engine

```bash
# Dry run (default): logs signals and the contract it WOULD buy, no orders
python main.py trade --symbols SPY QQQ --strategies orb momentum

# Paper trading: real orders against your Alpaca paper account
python main.py trade --symbols SPY --strategies orb --execute

# Live trading requires ALPACA_PAPER=false in .env AND an interactive
# confirmation prompt. Don't.
```

## Strategies

| Name | Idea | Entry | Stop / Target |
|---|---|---|---|
| `orb` | Opening Range Breakout | First close beyond the 30-min opening range with >1.2× average volume; once per direction per day | Stop at range midpoint, target 2R |
| `vwap` | VWAP mean reversion | Price stretched >2σ from session VWAP with RSI <30 (long) / >70 (short) | Stop one more band out, target = VWAP |
| `momentum` | Trend continuation | 9/21 EMA cross on the right side of VWAP, MACD histogram confirming, RSI 50–75 (long) / 25–50 (short) | 1.2× ATR stop, 2× ATR target |

All strategies share session rules: no entries before 9:45 or after 15:30 ET,
and the engine force-flattens everything at 15:55 — no overnight options risk.

Add your own: subclass `Strategy` in `daytrader/strategies/`, implement
`signals(df) -> pd.Series` of +1/0/-1 (no lookahead!), and register it in
`daytrader/strategies/__init__.py`. It immediately works in both the
backtester and the live engine.

## How signals become option trades

1. Bullish signal → calls; bearish → puts (`daytrader/options/selector.py`).
2. Expiry: nearest within `MIN_DTE`–`MAX_DTE` (default 0–7 days).
3. Strike: delta closest to `TARGET_DELTA` (default 0.40) using Alpaca's
   chain greeks; falls back to nearest-the-money if greeks are missing.
4. Liquidity filter: rejects contracts with no bid or a bid/ask spread >10%
   of mid.
5. Sizing: premium at risk ≤ `RISK_PER_TRADE_PCT` of equity, capped at
   `MAX_CONTRACTS` (`daytrader/risk.py`).
6. Entry is a marketable limit at the ask; exits trigger off the
   underlying's stop/target and at end of day.

## Risk controls

- **Paper by default** — live needs an env flag *and* typed confirmation.
- **Long options only** — max loss is the premium paid, no margin blowups.
- **Daily circuit breaker** — no new entries after losing `MAX_DAILY_LOSS_PCT`
  (default 3%) from the day's starting equity.
- **Position caps** — `MAX_OPEN_POSITIONS` (default 2), one per underlying.
- **Always flat by the close.**

## Known limitations

- **yfinance is delayed ~15 minutes** on the free feed and rate-limited.
  Fine for research and slower setups; for real-time execution swap
  `daytrader/data/yahoo.py` for Alpaca's stock data feed (the strategies
  only need an OHLCV DataFrame, so it's a drop-in change).
- The backtester models option P&L with a constant delta — no theta decay,
  no gamma, no IV crush. Validate on paper before trusting anything.
- Yahoo caps 1-minute history at ~7 days and 5-minute at ~60 days.

## Tests

```bash
python tests/test_smoke.py     # or: python -m pytest tests/ -q
```

Runs offline on synthetic data: indicator math, per-strategy lookahead
checks, end-to-end backtests, and OCC symbol parsing.
