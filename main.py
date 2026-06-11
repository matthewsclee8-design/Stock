#!/usr/bin/env python3
"""Day-trading CLI.

Examples:
  python main.py backtest --symbol SPY --strategy orb
  python main.py backtest --symbol QQQ --strategy vwap --interval 5m --period 30d
  python main.py chain --symbol SPY
  python main.py trade --symbols SPY QQQ --strategies orb momentum            # dry-run
  python main.py trade --symbols SPY --strategies orb --execute              # paper orders
"""
from __future__ import annotations

import argparse
import logging
import sys

from daytrader.config import settings
from daytrader.strategies import STRATEGIES, build_strategy

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)


def cmd_backtest(args) -> None:
    from daytrader.backtest import run_backtest
    from daytrader.data import yahoo

    df = yahoo.fetch_intraday(args.symbol, interval=args.interval, period=args.period)
    strategy = build_strategy(args.strategy)
    result = run_backtest(df, strategy, args.symbol, delta=settings.target_delta)
    print()
    print(result.summary())


def cmd_chain(args) -> None:
    from daytrader.data import yahoo

    chain = yahoo.fetch_option_chain(args.symbol, args.expiry)
    spot = yahoo.latest_price(args.symbol)
    print(f"\n{args.symbol} spot ~{spot:.2f}, expiry {chain['expiry']}\n")
    cols = ["strike", "lastPrice", "bid", "ask", "volume", "openInterest", "impliedVolatility"]
    for side in ("calls", "puts"):
        df = chain[side]
        near = df[(df["strike"] > spot * 0.95) & (df["strike"] < spot * 1.05)]
        print(f"--- {side.upper()} (strikes within 5% of spot) ---")
        print(near[[c for c in cols if c in near.columns]].to_string(index=False))
        print()


def cmd_trade(args) -> None:
    from daytrader.engine import TradingEngine

    dry_run = not args.execute
    if not dry_run:
        settings.require_keys()
        if not settings.paper:
            answer = input(
                "ALPACA_PAPER=false — this will trade REAL MONEY. Type 'I understand' to continue: "
            )
            if answer.strip() != "I understand":
                print("Aborted.")
                sys.exit(1)
    strategies = [build_strategy(name) for name in args.strategies]
    engine = TradingEngine(
        symbols=args.symbols,
        strategies=strategies,
        settings=settings,
        dry_run=dry_run,
        interval=args.interval,
        poll_seconds=args.poll,
    )
    engine.run()


def cmd_rhtrade(args) -> None:
    from daytrader.equity_engine import EquityEngine

    dry_run = not args.live
    if not dry_run:
        print(
            "\n*** LIVE Robinhood trading: REAL MONEY, no sandbox. ***\n"
            "robin_stocks uses Robinhood's private API (against their Terms of\n"
            "Service) and this engine will place orders autonomously. Credentials\n"
            "(incl. any TOTP seed) are read from your OS keychain.\n"
            f"Kill switch: create the file '{settings.kill_switch_file}' to halt entries.\n"
        )
        answer = input("Type 'I understand the risk' to start live trading: ")
        if answer.strip() != "I understand the risk":
            print("Aborted.")
            sys.exit(1)
    strategies = [build_strategy(name) for name in args.strategies]
    engine = EquityEngine(
        symbols=args.symbols,
        strategies=strategies,
        settings=settings,
        dry_run=dry_run,
        interval=args.interval,
        poll_seconds=args.poll,
        flat_eod=args.flat_eod,
    )
    engine.run()


def main() -> None:
    parser = argparse.ArgumentParser(description="yfinance day-trading strategies + Alpaca options execution")
    sub = parser.add_subparsers(dest="command", required=True)

    p_bt = sub.add_parser("backtest", help="Backtest a strategy on intraday history")
    p_bt.add_argument("--symbol", default="SPY")
    p_bt.add_argument("--strategy", default="orb", choices=list(STRATEGIES))
    p_bt.add_argument("--interval", default="5m", help="bar size: 1m, 5m, 15m")
    p_bt.add_argument("--period", default="30d", help="lookback: 5d, 30d, 60d (1m capped at 7d)")
    p_bt.set_defaults(func=cmd_backtest)

    p_ch = sub.add_parser("chain", help="Show the Yahoo option chain near the money")
    p_ch.add_argument("--symbol", default="SPY")
    p_ch.add_argument("--expiry", default=None, help="YYYY-MM-DD (default: nearest)")
    p_ch.set_defaults(func=cmd_chain)

    p_tr = sub.add_parser("trade", help="Run the live engine (dry-run unless --execute)")
    p_tr.add_argument("--symbols", nargs="+", default=["SPY"])
    p_tr.add_argument("--strategies", nargs="+", default=["orb"], choices=list(STRATEGIES))
    p_tr.add_argument("--interval", default="5m")
    p_tr.add_argument("--poll", type=int, default=60, help="seconds between scans")
    p_tr.add_argument("--execute", action="store_true",
                      help="actually place orders via Alpaca (paper by default)")
    p_tr.set_defaults(func=cmd_trade)

    p_rh = sub.add_parser(
        "rhtrade",
        help="Run the autonomous Robinhood EQUITY engine (dry-run unless --live)",
    )
    p_rh.add_argument("--symbols", nargs="+", default=["SPY"])
    p_rh.add_argument("--strategies", nargs="+", default=["ema_cross"], choices=list(STRATEGIES))
    p_rh.add_argument("--interval", default="5m")
    p_rh.add_argument("--poll", type=int, default=60, help="seconds between scans")
    p_rh.add_argument("--flat-eod", action="store_true", dest="flat_eod",
                      help="force-flatten all positions before the close")
    p_rh.add_argument("--live", action="store_true",
                      help="place REAL orders on Robinhood (default: dry-run, no login)")
    p_rh.set_defaults(func=cmd_rhtrade)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
