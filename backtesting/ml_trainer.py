"""
ML training-data generator.

Walks the 5-year cached history (data/historical/raw/, built by
history_downloader.py) with the same no-look-ahead walk-forward logic as
backtest_engine, but records every simulated trade WITH the full entry
context the ML predictor needs: market regime, confluence score and the
individual signals that fired.

Output: data/historical/ml_training/<symbol>.csv — one row per closed trade.
ml_predictor.retrain() automatically folds these rows into its training set
alongside live journal trades (live trades are weighted higher).

Run under Wine Python (same environment as the live bot):

  wine python backtesting/ml_trainer.py --symbol all
  wine python backtesting/ml_trainer.py --symbol EURUSD.ecn --from 2024-01-01
  wine python backtesting/ml_trainer.py --evaluate       # out-of-sample check
"""
import argparse
import csv
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from utils.logger import logger
import config.settings as settings
from config.settings import HTF, MTF, LTF, LOOKBACK, SYMBOLS
from backtesting.data_loader import load_history
from backtesting.trade_simulator import BacktestTrade, resolve_trade
from backtesting.backtest_engine import _fake_symbol_info, WARMUP_BARS
from strategies.confluence import score_setup, determine_sl_tp
from strategies.indicators import add_indicators
from learning.regime_detector import detect_regime
from learning.trade_journal import SIGNAL_KEYS
from core.risk_manager import validate_rr

OUT_DIR = Path(__file__).parent.parent / "data" / "historical" / "ml_training"


def _memoize(fn, maxsize: int = 6):
    """
    Content-keyed memo for the pure per-slice analysis functions.

    score_setup recomputes swings/structure/zones/indicators from scratch for
    BUY and again for SELL on the same slices, and the HTF/MTF slices only
    change when a new H4/H1 bar closes — so most calls during the walk are
    exact repeats. Key on the slice's boundary timestamps + length (unique per
    timeframe within one symbol run) plus any scalar args (e.g. direction).
    """
    cache: dict = {}
    order: list = []

    def wrapper(df, *args, **kwargs):
        key = (
            df.index[0], df.index[-1], len(df),
            tuple(a for a in args if isinstance(a, (str, int, float))),
        )
        if key in cache:
            return cache[key]
        val = fn(df, *args, **kwargs)
        cache[key] = val
        order.append(key)
        if len(order) > maxsize:
            cache.pop(order.pop(0), None)
        return val

    return wrapper


def _enable_memoization() -> None:
    """Patch the heavy pure functions where score_setup looks them up."""
    import strategies.confluence as conf
    for name in (
        "detect_structure", "find_order_blocks", "find_fvg",
        "find_breaker_blocks", "add_indicators", "find_liquidity_pools",
        "in_favorable_zone", "has_divergence",
    ):
        setattr(conf, name, _memoize(getattr(conf, name)))

# Price digits per symbol (same convention as backtest.py --digits)
DIGITS = {
    "USDJPY.ecn": 3, "GBPJPY.ecn": 3,
    "XAUUSD.ecn": 2, "XAGUSD.ecn": 3, "BTCUSD.ecn": 2,
}

CSV_FIELDS = (
    ["symbol", "direction", "entry_time", "exit_time", "regime",
     "confluence_score", "outcome", "pnl_pips"]
    + [f"sig_{k}" for k in SIGNAL_KEYS]
)


def _trade_row(trade: BacktestTrade, regime: str, signals_fired: dict) -> dict:
    row = {
        "symbol":           trade.symbol,
        "direction":        trade.direction,
        "entry_time":       trade.entry_time.isoformat(),
        "exit_time":        trade.exit_time.isoformat() if trade.exit_time is not None else "",
        "regime":           regime,
        "confluence_score": trade.score,
        "outcome":          trade.outcome or "",
        "pnl_pips":         round(trade.pnl_pips, 1),
    }
    for k in SIGNAL_KEYS:
        row[f"sig_{k}"] = int(signals_fired.get(k, 0))
    return row


def collect_symbol(
    symbol: str,
    date_from: datetime,
    date_to: datetime,
    use_baselines: bool = True,
    stride: int = 1,
) -> int:
    """
    Walk the cached history for one symbol and write all simulated trades
    (with regime + signals context) to OUT_DIR/<symbol>.csv.
    stride > 1 evaluates signals only every Nth bar (trades still resolve on
    every bar) — a speed/coverage trade-off for training-data generation.
    Returns the number of trades written.
    """
    settings.USE_HISTORICAL_BASELINES = use_baselines
    _enable_memoization()

    htf_all = load_history(symbol, HTF, date_from, date_to)
    mtf_all = load_history(symbol, MTF, date_from, date_to)
    ltf_all = load_history(symbol, LTF, date_from, date_to)
    if ltf_all.empty:
        logger.error(f"[TRAINER] No LTF data for {symbol}")
        return 0

    sym_info = _fake_symbol_info(DIGITS.get(symbol, 5))

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    part_path  = OUT_DIR / f"{symbol}.csv.part"
    final_path = OUT_DIR / f"{symbol}.csv"

    ltf_index = ltf_all.index
    ltf_open  = ltf_all["open"].to_numpy()
    total     = len(ltf_index)
    n_trades  = 0

    # Regime changes only when a new MTF bar closes — cache per MTF timestamp.
    regime_cache_ts: pd.Timestamp | None = None
    regime = "normal"

    open_trade: BacktestTrade | None = None
    open_ctx:   tuple[str, dict] | None = None  # (regime, signals_fired) at entry

    logger.info(f"[TRAINER] {symbol}: walking {total} {LTF} bars "
                f"({date_from.date()} → {date_to.date()})")

    with open(part_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        writer.writeheader()

        for i, ts in enumerate(ltf_index):
            if i % 2000 == 0 and i > 0:
                logger.info(f"[TRAINER] {symbol}: bar {i}/{total} ({ts.date()}) — {n_trades} trades")

            if open_trade and open_trade.exit_time is None:
                # Positional view slice — a boolean mask here copies the full
                # 100k-row frame per trade and dominates runtime at scale.
                epos = ltf_all.index.searchsorted(open_trade.entry_time, side="right")
                future = ltf_all.iloc[epos:epos + 250]
                open_trade = resolve_trade(open_trade, future, sym_info)
                if open_trade.exit_time is not None:
                    writer.writerow(_trade_row(open_trade, *open_ctx))
                    f.flush()
                    n_trades += 1
                    open_trade = None
                    open_ctx = None
                continue

            if i < WARMUP_BARS or i % stride:
                continue

            # Positional view slices (no per-bar full-frame copies).
            hpos = htf_all.index.searchsorted(ts, side="right")
            mpos = mtf_all.index.searchsorted(ts, side="right")
            htf_slice = htf_all.iloc[max(0, hpos - LOOKBACK[HTF]):hpos]
            mtf_slice = mtf_all.iloc[max(0, mpos - LOOKBACK[MTF]):mpos]
            ltf_slice = ltf_all.iloc[max(0, i + 1 - LOOKBACK[LTF]):i + 1]
            if len(htf_slice) < 30 or len(mtf_slice) < 30 or len(ltf_slice) < 30:
                continue

            mtf_last = mtf_slice.index[-1]
            if regime_cache_ts != mtf_last:
                try:
                    regime = detect_regime(add_indicators(mtf_slice), symbol=symbol)
                except Exception as e:
                    logger.debug(f"[TRAINER] detect_regime error at {ts}: {e}")
                    regime = "normal"
                regime_cache_ts = mtf_last

            for direction in ("BUY", "SELL"):
                try:
                    result = score_setup(
                        symbol, direction, htf_slice, mtf_slice, ltf_slice,
                        sym_info, regime=regime,
                    )
                except Exception as e:
                    logger.debug(f"[TRAINER] score_setup error at {ts}: {e}")
                    continue

                if not result["passes"]:
                    continue

                if i + 1 >= total:
                    break
                next_ts = ltf_index[i + 1]
                entry_price = float(ltf_open[i + 1])
                if direction == "BUY":
                    entry_price += sym_info["point"] * sym_info.get("spread", 2)

                sl, tp = determine_sl_tp(
                    direction, entry_price, result["atr"],
                    result.get("ob_hit"), result.get("fvg_hit"),
                    sym_info,
                )
                if not validate_rr(entry_price, sl, tp, direction):
                    break

                open_trade = BacktestTrade(
                    symbol=symbol, direction=direction,
                    entry_time=next_ts, entry_price=entry_price,
                    sl=sl, tp=tp, lot_size=0.01,
                    score=result["score"], reasons=result["reasons"],
                )
                open_ctx = (regime, result["signals_fired"])
                break  # one direction per bar

        # Resolve any trade still open at end of data
        if open_trade and open_trade.exit_time is None:
            epos = ltf_all.index.searchsorted(open_trade.entry_time, side="right")
            future = ltf_all.iloc[epos:]
            if not future.empty:
                open_trade = resolve_trade(open_trade, future, sym_info, max_bars=len(future))
            open_trade.outcome = open_trade.outcome or "TIMEOUT"
            writer.writerow(_trade_row(open_trade, *open_ctx))
            n_trades += 1

    part_path.rename(final_path)
    logger.info(f"[TRAINER] {symbol}: done — {n_trades} trades → {final_path.name}")
    return n_trades


def evaluate() -> None:
    """
    Honest out-of-sample check: train on the oldest 80% of historical trades
    (time-ordered), test on the newest 20%. Reports accuracy and AUC vs the
    always-predict-majority baseline.
    """
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler
    from sklearn.metrics import roc_auc_score
    import numpy as np
    from learning.ml_predictor import _feature_vector_from_row

    rows = []
    for p in sorted(OUT_DIR.glob("*.csv")):
        with open(p, newline="") as f:
            rows += [r for r in csv.DictReader(f) if r["outcome"] in ("TP", "SL")]
    if len(rows) < 100:
        print(f"Only {len(rows)} closed trades — need at least 100 to evaluate.")
        return

    rows.sort(key=lambda r: r["entry_time"])
    split = int(len(rows) * 0.8)
    train, test = rows[:split], rows[split:]

    def xy(rs):
        X = np.array([_feature_vector_from_row(r) for r in rs])
        y = np.array([1 if r["outcome"] == "TP" else 0 for r in rs])
        return X, y

    X_tr, y_tr = xy(train)
    X_te, y_te = xy(test)

    scaler = StandardScaler()
    X_tr[:, 0] = scaler.fit_transform(X_tr[:, [0]]).ravel()
    X_te[:, 0] = scaler.transform(X_te[:, [0]]).ravel()

    model = LogisticRegression(C=0.1, class_weight="balanced", max_iter=500, random_state=42)
    model.fit(X_tr, y_tr)

    prob = model.predict_proba(X_te)[:, 1]
    pred = (prob >= 0.5).astype(int)
    acc  = (pred == y_te).mean()
    base = max(y_te.mean(), 1 - y_te.mean())
    auc  = roc_auc_score(y_te, prob)

    print(f"Trades: {len(rows)} total | train {len(train)} / test {len(test)} (time-ordered split)")
    print(f"Test window: {test[0]['entry_time'][:10]} → {test[-1]['entry_time'][:10]}")
    print(f"Test win rate: {y_te.mean():.1%}")
    print(f"Accuracy:  {acc:.1%}  (majority-class baseline {base:.1%})")
    print(f"AUC:       {auc:.3f}  (0.5 = no skill)")

    # How well does the live gate (veto below 40% win prob) separate outcomes?
    for lo, hi in [(0.0, 0.4), (0.4, 0.5), (0.5, 0.6), (0.6, 1.01)]:
        mask = (prob >= lo) & (prob < hi)
        if mask.sum() > 0:
            print(f"  predicted {lo:.0%}–{hi:.0%}: {mask.sum():>4} trades, actual win rate {y_te[mask].mean():.1%}")


def main() -> None:
    p = argparse.ArgumentParser(description="Generate ML training data from 5yr history")
    p.add_argument("--symbol", nargs="+", default=["all"], help="Symbols or 'all'")
    p.add_argument("--from", dest="date_from", default="2021-01-01", help="Start date YYYY-MM-DD")
    p.add_argument("--to",   dest="date_to",   default=None,         help="End date YYYY-MM-DD")
    p.add_argument("--force", action="store_true", help="Regenerate symbols that already have output")
    p.add_argument("--stride", type=int, default=1, help="Evaluate signals every Nth bar (speed/coverage trade-off)")
    p.add_argument("--no-baselines", action="store_true", help="Disable historical volume/ATR baselines")
    p.add_argument("--evaluate", action="store_true", help="Out-of-sample evaluation of collected data")
    args = p.parse_args()

    if args.evaluate:
        evaluate()
        return

    # The walk calls score_setup twice per bar; its INFO logging (console +
    # file, doubly slow under Wine) dominates runtime. Keep only trainer
    # progress lines.
    logger.remove()
    logger.add(
        sys.stderr,
        format="{time:HH:mm:ss} | {message}",
        level="INFO",
        filter=lambda r: "[TRAINER]" in r["message"],
    )

    date_from = datetime.strptime(args.date_from, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    date_to = (
        datetime.strptime(args.date_to, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        if args.date_to else datetime.now(timezone.utc)
    )

    symbols = SYMBOLS if args.symbol == ["all"] else args.symbol
    grand_total = 0
    for sym in symbols:
        if (OUT_DIR / f"{sym}.csv").exists() and not args.force:
            logger.info(f"[TRAINER] {sym}: output exists, skipping (use --force to redo)")
            continue
        try:
            grand_total += collect_symbol(sym, date_from, date_to,
                                          use_baselines=not args.no_baselines,
                                          stride=args.stride)
        except Exception as e:
            logger.exception(f"[TRAINER] {sym} failed: {e}")

    logger.info(f"[TRAINER] All done — {grand_total} new trades in {OUT_DIR}")


if __name__ == "__main__":
    main()
