"""
Backtest CLI

Usage examples:

  # Single symbol, last 6 months
  python backtest.py --symbol EURUSD --months 6

  # Specific date range
  python backtest.py --symbol GBPUSD --from 2024-01-01 --to 2024-12-31

  # Multiple symbols in one run
  python backtest.py --symbol EURUSD GBPUSD USDJPY --months 12

  # JPY pair (3-digit pricing)
  python backtest.py --symbol USDJPY --months 6 --digits 3

  # Gold (XAU)
  python backtest.py --symbol XAUUSD --months 3 --digits 2

  # Custom starting balance
  python backtest.py --symbol EURUSD --months 6 --balance 5000
"""
import argparse
import sys
from datetime import datetime, timezone, timedelta

import MetaTrader5 as mt5

from utils.logger import logger
from core.mt5_connector import connect, disconnect
from backtesting.backtest_engine import run_backtest


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Forex Bot Backtester")
    p.add_argument("--symbol",  nargs="+", required=True,  help="Symbol(s) to backtest e.g. EURUSD.ecn GBPUSD.ecn")
    p.add_argument("--from",    dest="date_from", default=None, help="Start date YYYY-MM-DD")
    p.add_argument("--to",      dest="date_to",   default=None, help="End date   YYYY-MM-DD")
    p.add_argument("--months",  type=int, default=6,            help="Months of history (ignored if --from/--to set)")
    p.add_argument("--years",   type=int, default=None,         help="Years of history (shortcut for --months, ignored if --from/--to set)")
    p.add_argument("--balance", type=float, default=10_000.0,   help="Starting balance in USD")
    p.add_argument("--digits",  type=int, default=5,            help="Price digits (5=majors, 3=JPY, 2=Gold)")
    p.add_argument("--output",  default="results",              help="Directory to save CSV output")
    p.add_argument("--show",    action="store_true",            help="Open the equity chart after the run")
    p.add_argument("--source",  choices=["mt5", "cache"], default="cache",
                    help="Data source: 'cache' reads data/historical/raw/ (from history_downloader.py) "
                         "falling back to live MT5 per-symbol/timeframe if not cached; 'mt5' always pulls live")
    p.add_argument("--use-baselines", action="store_true",
                    help="Enable USE_HISTORICAL_BASELINES for this run (see backtesting/build_baselines.py)")
    return p.parse_args()


def main() -> None:
    args = parse_args()

    now = datetime.now(timezone.utc)

    if args.date_from:
        date_from = datetime.strptime(args.date_from, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    elif args.years:
        date_from = now - timedelta(days=args.years * 365)
    else:
        date_from = now - timedelta(days=args.months * 30)

    if args.date_to:
        date_to = datetime.strptime(args.date_to, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    else:
        date_to = now

    if not connect():
        logger.error("Cannot connect to MT5")
        sys.exit(1)

    all_metrics = {}
    try:
        for symbol in args.symbol:
            try:
                metrics = run_backtest(
                    symbol=symbol,
                    date_from=date_from,
                    date_to=date_to,
                    initial_balance=args.balance,
                    output_dir=args.output,
                    digits=args.digits,
                    show=args.show,
                    prefer_cache=(args.source == "cache"),
                    use_baselines=args.use_baselines,
                )
                all_metrics[symbol] = metrics
            except Exception as e:
                logger.exception(f"Backtest failed for {symbol}: {e}")
    finally:
        disconnect()

    if len(args.symbol) > 1:
        _print_summary(all_metrics)


def _print_summary(all_metrics: dict) -> None:
    print("\n" + "═" * 60)
    print("  MULTI-SYMBOL SUMMARY")
    print("═" * 60)
    print(f"  {'Symbol':<10} {'Trades':>7} {'WinRate':>8} {'NetPips':>9} {'PF':>6} {'MaxDD':>7} {'Return':>8}")
    print("  " + "─" * 56)
    for sym, m in all_metrics.items():
        if "error" in m:
            print(f"  {sym:<10} {'no data':>40}")
            continue
        pf = f"{m['profit_factor']:.2f}" if m["profit_factor"] != float("inf") else "  ∞"
        print(
            f"  {sym:<10} {m['total_trades']:>7} {m['win_rate_pct']:>7.1f}%"
            f" {m['net_pips']:>+9.1f} {pf:>6} {m['max_drawdown_pct']:>6.1f}%"
            f" {m['total_return_pct']:>+7.1f}%"
        )
    print("═" * 60 + "\n")


if __name__ == "__main__":
    main()
