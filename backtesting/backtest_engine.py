"""
Walk-forward backtester.

For each LTF candle (starting after enough warm-up bars):
  1. Slice all three timeframes to data KNOWN at that bar's close (no look-ahead).
  2. Run the confluence scorer for BUY and SELL.
  3. If a signal passes, simulate entry at the NEXT bar's open.
  4. Walk forward until SL, TP, or max-bars timeout.
  5. Skip bars that are inside an open trade (one trade at a time per symbol).
"""
import MetaTrader5 as mt5
import pandas as pd
from datetime import datetime, timezone
from utils.logger import logger
import config.settings as settings
from config.settings import (
    HTF, MTF, LTF, LOOKBACK, MIN_RR_RATIO,
)
from backtesting.data_loader   import load_history, slice_to_time
from backtesting.trade_simulator import BacktestTrade, resolve_trade
from backtesting.metrics       import compute_metrics
from backtesting.report        import print_report, save_trades_csv, save_equity_curve_csv, plot_equity_curve
from strategies.confluence     import score_setup, determine_sl_tp
from core.risk_manager         import calculate_lot_size, validate_rr, pips

# Minimum bars needed before we start generating signals
WARMUP_BARS = max(LOOKBACK[HTF], LOOKBACK[MTF], LOOKBACK[LTF])


def _fake_symbol_info(digits: int = 5) -> dict:
    """Placeholder symbol info for backtesting (no live MT5 tick needed)."""
    point = 0.0001 if digits == 5 else 0.001
    return {
        "point": point, "digits": digits,
        "trade_contract_size": 100_000,
        "volume_min": 0.01, "volume_max": 100.0, "volume_step": 0.01,
        "bid": 0.0, "ask": 0.0, "spread": 2,
    }


def run_backtest(
    symbol: str,
    date_from: datetime,
    date_to: datetime,
    initial_balance: float = 10_000.0,
    output_dir: str = "results",
    digits: int = 5,
    show: bool = False,
    prefer_cache: bool = True,
    use_baselines: bool = False,
) -> dict:
    logger.info(f"Backtest {symbol} | {date_from.date()} → {date_to.date()}")

    # Toggle the same flag the live bot reads from .env, so this backtest run
    # exercises the exact additive baseline code path in check_volume_spike()
    # (see strategies/indicators.py) without needing USE_HISTORICAL_BASELINES
    # set in the environment. All symbols in one CLI invocation share this
    # setting — that matches the intended A/B usage (one full run per flag value).
    settings.USE_HISTORICAL_BASELINES = use_baselines

    # ── Load raw data ─────────────────────────────────────────────────────────
    htf_all = load_history(symbol, HTF, date_from, date_to, prefer_cache=prefer_cache)
    mtf_all = load_history(symbol, MTF, date_from, date_to, prefer_cache=prefer_cache)
    ltf_all = load_history(symbol, LTF, date_from, date_to, prefer_cache=prefer_cache)

    if ltf_all.empty:
        logger.error(f"No LTF data for {symbol}")
        return {}

    sym_info = _fake_symbol_info(digits)

    trades: list[BacktestTrade] = []
    open_trade: BacktestTrade | None = None
    skipped_signal  = 0
    skipped_warmup  = 0

    ltf_bars = list(ltf_all.iterrows())
    total    = len(ltf_bars)

    logger.info(f"Walking {total} LTF bars …")

    for i, (ts, _bar) in enumerate(ltf_bars):
        # Progress log every 500 bars
        if i % 500 == 0:
            logger.debug(f"  bar {i}/{total} ({ts.date()})")

        # ── Resolve open trade if any ─────────────────────────────────────────
        if open_trade and open_trade.exit_time is None:
            future = ltf_all[ltf_all.index > open_trade.entry_time]
            open_trade = resolve_trade(open_trade, future, sym_info)
            if open_trade.exit_time is not None:
                trades.append(open_trade)
                logger.debug(
                    f"  Trade closed: {open_trade.symbol} {open_trade.direction} "
                    f"{open_trade.outcome} pnl={open_trade.pnl_pips:+.1f}pips"
                )
                open_trade = None
            continue  # while trade open, don't look for new signals

        # ── Warmup guard ──────────────────────────────────────────────────────
        if i < WARMUP_BARS:
            skipped_warmup += 1
            continue

        # ── Slice data to current timestamp (strict no look-ahead) ───────────
        htf_slice = slice_to_time(htf_all, ts).tail(LOOKBACK[HTF])
        mtf_slice = slice_to_time(mtf_all, ts).tail(LOOKBACK[MTF])
        ltf_slice = slice_to_time(ltf_all, ts).tail(LOOKBACK[LTF])

        if len(htf_slice) < 30 or len(mtf_slice) < 30 or len(ltf_slice) < 30:
            continue

        # ── Score both directions ─────────────────────────────────────────────
        for direction in ("BUY", "SELL"):
            try:
                result = score_setup(symbol, direction, htf_slice, mtf_slice, ltf_slice, sym_info)
            except Exception as e:
                logger.debug(f"  score_setup error at {ts}: {e}")
                continue

            if not result["passes"]:
                continue

            # ── Entry at next bar's open ──────────────────────────────────────
            if i + 1 >= total:
                break
            next_ts, next_bar = ltf_bars[i + 1]
            entry_price = next_bar["open"]

            # Apply spread to buy entries
            if direction == "BUY":
                spread = sym_info["point"] * sym_info.get("spread", 2)
                entry_price += spread

            # Compute SL/TP
            atr = result["atr"]
            sl, tp = determine_sl_tp(
                direction, entry_price, atr,
                result.get("ob_hit"), result.get("fvg_hit"),
                sym_info,
            )

            if not validate_rr(entry_price, sl, tp, direction):
                skipped_signal += 1
                break

            sl_pips  = pips(abs(entry_price - sl), sym_info)
            lot_size = calculate_lot_size(initial_balance, sym_info, sl_pips)

            open_trade = BacktestTrade(
                symbol=symbol,
                direction=direction,
                entry_time=next_ts,
                entry_price=entry_price,
                sl=sl,
                tp=tp,
                lot_size=lot_size,
                score=result["score"],
                reasons=result["reasons"],
            )
            logger.debug(
                f"  Signal: {symbol} {direction} @ {entry_price:.5f} "
                f"SL={sl:.5f} TP={tp:.5f} score={result['score']}"
            )
            break  # one direction per bar

    # Resolve any trade still open at end of data
    if open_trade and open_trade.exit_time is None:
        future = ltf_all[ltf_all.index > open_trade.entry_time]
        if not future.empty:
            open_trade = resolve_trade(open_trade, future, sym_info, max_bars=len(future))
        open_trade.outcome = open_trade.outcome or "TIMEOUT"
        trades.append(open_trade)

    logger.info(f"Backtest complete | {len(trades)} trades | {skipped_signal} skipped (RR) | {skipped_warmup} warmup bars")

    # ── Metrics & report ──────────────────────────────────────────────────────
    metrics = compute_metrics(trades, initial_balance)
    date_from_str = date_from.date().isoformat()
    date_to_str   = date_to.date().isoformat()

    print_report(metrics, symbol, date_from_str, date_to_str)

    tag = f"{symbol}_{date_from_str}_{date_to_str}"
    save_trades_csv(trades, f"{output_dir}/{tag}_trades.csv")
    save_equity_curve_csv(metrics, f"{output_dir}/{tag}_equity.csv")
    plot_equity_curve(metrics, trades, symbol, date_from_str, date_to_str, f"{output_dir}/{tag}_equity.png", show=show)

    return metrics
