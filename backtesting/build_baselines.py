"""
Builds long-run statistical baselines from the local historical cache
(data/historical/raw/*.csv, produced by history_downloader.py).

Runs on the native Linux venv — no MT5 connection needed, pure file reads:

    python3 backtesting/build_baselines.py

Computes:
  1. Volume baseline — mean/std of tick volume per (symbol, timeframe,
     hour-of-day UTC), for z-score comparison against live volume. Far more
     robust than the live bot's current 20-bar rolling-window comparison
     (see strategies/indicators.py::check_volume_spike).
  2. ATR percentile baseline — per symbol, computed on H1 data using the same
     ATR(14) calc as learning/regime_detector.py::detect_regime, over the
     full available history instead of ~200 bars (~8 days).

Output: data/historical/baselines.json — a separate, read-only-from-the-bot's
perspective file, not merged into data/adaptive_config.json (which the live
bot rewrites every learning cycle).
"""
import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

RAW_DIR   = Path(__file__).parent.parent / "data" / "historical" / "raw"
OUT_PATH  = Path(__file__).parent.parent / "data" / "historical" / "baselines.json"

ATR_PERCENTILES = [0.50, 0.60, 0.70, 0.80, 0.90, 0.95]


def _load_csv(symbol: str, timeframe: str) -> pd.DataFrame | None:
    path = RAW_DIR / f"{symbol}_{timeframe}.csv"
    if not path.exists():
        return None
    df = pd.read_csv(path, parse_dates=["time"], index_col="time")
    df.index = pd.to_datetime(df.index, utc=True)
    # history_downloader.py writes chunks newest-to-oldest, so the file is
    # NOT chronologically ordered overall — the ATR EWM calc below depends
    # on ascending order, so always re-sort. Also drop chunk-boundary dupes.
    df = df[~df.index.duplicated(keep="first")].sort_index()
    return df


def _discover_symbols_timeframes() -> dict[str, list[str]]:
    """Scan data/historical/raw/ for {SYMBOL}_{TIMEFRAME}.csv files."""
    by_symbol: dict[str, list[str]] = {}
    for f in sorted(RAW_DIR.glob("*.csv")):
        # filenames are SYMBOL_TIMEFRAME.csv, e.g. EURUSD.ecn_M15.csv
        stem = f.stem
        symbol, _, timeframe = stem.rpartition("_")
        if not symbol:
            continue
        by_symbol.setdefault(symbol, []).append(timeframe)
    return by_symbol


def build_volume_baseline(symbol: str, timeframe: str) -> dict | None:
    df = _load_csv(symbol, timeframe)
    if df is None or df.empty or "volume" not in df.columns:
        return None

    hours = df.index.hour
    out: dict[str, dict] = {}
    for hour in range(24):
        vols = df.loc[hours == hour, "volume"]
        if len(vols) < 10:
            continue
        out[str(hour)] = {
            "mean": round(float(vols.mean()), 3),
            "std":  round(float(vols.std(ddof=0)), 3),
            "n":    int(len(vols)),
        }
    return out or None


def build_atr_baseline(symbol: str) -> dict | None:
    """ATR(14) percentile baseline on H1 data, same calc as regime_detector.py."""
    df = _load_csv(symbol, "H1")
    if df is None or len(df) < 30:
        return None

    hl  = df["high"] - df["low"]
    hpc = (df["high"] - df["close"].shift()).abs()
    lpc = (df["low"]  - df["close"].shift()).abs()
    tr  = pd.concat([hl, hpc, lpc], axis=1).max(axis=1)
    atr = tr.ewm(span=14, adjust=False).mean().dropna()

    if atr.empty:
        return None

    percentiles = {f"p{int(p*100)}": round(float(atr.quantile(p)), 8) for p in ATR_PERCENTILES}
    return {
        **percentiles,
        "sample_start": df.index.min().date().isoformat(),
        "sample_end":   df.index.max().date().isoformat(),
        "n":            int(len(atr)),
    }


def build_all() -> dict:
    by_symbol = _discover_symbols_timeframes()
    if not by_symbol:
        raise RuntimeError(f"No historical CSVs found in {RAW_DIR} — run history_downloader.py first")

    volume_baseline: dict[str, dict] = {}
    atr_baseline:    dict[str, dict] = {}

    for symbol, timeframes in sorted(by_symbol.items()):
        sym_vol: dict[str, dict] = {}
        for timeframe in sorted(timeframes):
            vb = build_volume_baseline(symbol, timeframe)
            if vb:
                sym_vol[timeframe] = vb
        if sym_vol:
            volume_baseline[symbol] = sym_vol

        ab = build_atr_baseline(symbol)
        if ab:
            atr_baseline[symbol] = ab

    return {
        "generated_at":    datetime.now(timezone.utc).isoformat(),
        "source":          str(RAW_DIR),
        "volume_baseline": volume_baseline,
        "atr_baseline":    atr_baseline,
    }


def main() -> None:
    baselines = build_all()
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(baselines, indent=2))

    n_symbols = len(baselines["atr_baseline"])
    n_vol_keys = sum(len(tfs) for tfs in baselines["volume_baseline"].values())
    print(f"Wrote {OUT_PATH}")
    print(f"  ATR baselines:    {n_symbols} symbols")
    print(f"  Volume baselines: {n_vol_keys} symbol/timeframe combos")


if __name__ == "__main__":
    main()
