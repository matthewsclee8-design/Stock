---
name: robinhood-algorithmic-trader
description: >-
  Autonomous EMA-crossover equity trading on a REAL Robinhood account via
  robin_stocks. Trigger when the user wants to run, monitor, or configure the
  Robinhood equity engine; size positions and place buy/sell/stop-loss orders;
  set up keychain credentials for headless (pyotp/TOTP) login; or run an
  EMA-crossover strategy on equities. Defaults to dry-run — real orders require
  an explicit --live flag and typed confirmation. NOT for Alpaca options (use
  the `trade` command) and NOT a backtester (use `backtest`).
---

# robinhood-algorithmic-trader

Autonomous equity trading on a **live, real-money Robinhood account**. There is
no Robinhood sandbox — every order placed with `--live` is real. This skill
reuses the repo's broker-agnostic strategy/indicator/risk layers and adds a
Robinhood execution adapter.

## Read this first — three risks you are accepting

1. **No official API / Terms-of-Service violation.** Robinhood publishes no
   trading API. `robin_stocks` drives the same private endpoints the apps use.
   Automating them violates Robinhood's ToS and can get an account flagged,
   restricted, or closed. This skill cannot make that risk go away.
2. **Headless login weakens 2FA.** `--live` reads your username, password, and
   (optionally) your TOTP **seed** from the OS keychain and mints 2FA codes
   inline with `pyotp`. Storing the seed collapses your two factors onto one
   machine: whoever reads this box can fully control the account. Deliberate
   tradeoff. If you are not comfortable with it, leave the seed unset and
   approve 2FA by hand, or stay in dry-run.
3. **Autonomous real-money execution.** Code-level risk caps are not "ironclad":
   stops slip through gaps, APIs time out, markets halt, bugs execute instantly
   with no undo. The rails below bound the damage; they do not eliminate it.

## Workflow pipeline

```
yfinance bars ──> EMA-crossover strategy ──> +1 / 0 / -1 signal
                                              │
        risk manager (shares_for: risk% / notional% / cash caps)
                                              │
        Robinhood market BUY ──> attach broker-side STOP-LOSS (survives a crash)
                                              │
        poll price ──> take-profit at target; bearish signal ──> exit (no shorting)
```

* **Data:** `daytrader/data/yahoo.py` (free feed, delayed ~15 min). Strategies
  only need an OHLCV DataFrame, so swap in a real-time feed for production.
* **Signal:** `ema_cross` — long on fast/slow EMA cross up (default 12/26), exit
  on cross down. The plain crossover, no confirmation filters (that's
  `momentum`), so it's easy to audit. Other registered strategies also work.
* **Risk shield:** `daytrader/risk.py::RiskManager.shares_for` sizes each entry
  to the **smallest** of: per-trade risk cap (`RISK_PER_TRADE_PCT`), per-position
  notional cap (`MAX_POSITION_PCT`), and available cash (no margin). The
  daily-loss circuit breaker (`MAX_DAILY_LOSS_PCT`) halts new entries after a
  drawdown.
* **Execution:** market buy, then a resting GTC stop-loss sell. The stop lives
  on Robinhood's servers, so it protects the position even if this process dies.
  Equities are **long-only** — retail accounts can't short, so a bearish signal
  only exits a held position.

## Safety rails (hold even in --live)

| Rail | Where | Effect |
|---|---|---|
| Dry-run default | `main.py` / `EquityEngine` | No orders, no login unless `--live` |
| Typed confirmation | `cmd_rhtrade` | Must type "I understand the risk" to go live |
| Per-trade risk cap | `RISK_PER_TRADE_PCT` | Shares × stop-distance ≤ % of equity |
| Notional cap | `MAX_POSITION_PCT` | Single position ≤ % of equity |
| No margin | `shares_for` | Shares × price ≤ buying power |
| Daily-loss breaker | `MAX_DAILY_LOSS_PCT` | No new entries after the day's drawdown |
| Kill switch | `KILL_SWITCH_FILE` | `touch ./.HALT` stops new entries immediately |
| Broker-side stop | `place_stop_loss` | Protection survives the engine crashing |

## Setup

```bash
pip install -r requirements.txt          # includes robin_stocks, pyotp, keyring
python -m daytrader.secrets_store set      # store credentials in the OS keychain
python -m daytrader.secrets_store status    # confirm what's stored (never values)
```

Secrets go in the OS keychain only — never the repo or a .env file. On a
headless server with no keychain backend, `--live` won't work by design; run
dry-run there.

## Usage

```bash
# Dry-run (DEFAULT): logs signals, sizing, and the order it WOULD place. No login.
python main.py rhtrade --symbols SPY AAPL --strategies ema_cross

# Live, real money: prompts for typed confirmation, then trades autonomously.
python main.py rhtrade --symbols AAPL --strategies ema_cross --live

# Flatten everything before the close instead of holding overnight.
python main.py rhtrade --symbols AAPL --strategies ema_cross --live --flat-eod
```

To stop a running live engine from opening anything new: `touch .HALT`
(or whatever `KILL_SWITCH_FILE` points at).

## Config (env vars / .env)

```
RISK_PER_TRADE_PCT=1.0     # % equity risked per trade (stop distance × shares)
MAX_POSITION_PCT=25.0      # cap any one position's notional at this % of equity
MAX_DAILY_LOSS_PCT=3.0     # halt new entries after this drawdown for the day
MAX_OPEN_POSITIONS=2       # simultaneous positions
KILL_SWITCH_FILE=.HALT     # presence of this file halts new entries
RH_KEYCHAIN_SERVICE=robinhood-algorithmic-trader
```

## Test prompts

1. **Dry-run signal check (no account, safe):**
   "Run the Robinhood engine in dry-run on SPY and AAPL with the EMA crossover
   and show me the signals and the position size it would take."
   → `python main.py rhtrade --symbols SPY AAPL --strategies ema_cross`

2. **Sizing / risk inspection:**
   "With $10k equity and a 1% per-trade risk cap, how many shares would a $100
   stock with a $98 stop get sized to, and which cap binds?"
   → exercises `RiskManager.shares_for` (see `tests/test_rh_smoke.py`).

3. **Go-live (real money, explicit):**
   "I've stored my keychain credentials. Start live autonomous trading on AAPL
   with the EMA crossover and a hard stop." → `--live`, requires typed
   confirmation; places a market buy plus a broker-side stop-loss.

## Tests

```bash
python tests/test_rh_smoke.py     # offline: sizing caps, kill switch, no-short, buy→stop
python tests/test_smoke.py          # strategy/indicator/backtest coverage (incl. ema_cross)
```

Both run fully offline against synthetic data and a fake broker — no network,
no robin_stocks, no login.

## Files

| File | Role |
|---|---|
| `daytrader/secrets_store.py` | Keychain-only credential storage + CLI |
| `daytrader/broker/robinhood_client.py` | robin_stocks adapter (lazy import, live-only) |
| `daytrader/equity_engine.py` | Autonomous loop, rails, markdown runtime log |
| `daytrader/strategies/ema_cross.py` | EMA-crossover signal engine |
| `daytrader/risk.py` | `shares_for` sizing + daily-loss breaker |
| `main.py` (`rhtrade`) | CLI entry with dry-run default + live gate |
