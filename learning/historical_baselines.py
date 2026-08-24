"""
Loader for long-run (5yr) statistical baselines built by
backtesting/build_baselines.py from data/historical/raw/*.csv.

This module is read-only from the live bot's perspective — the baseline file
is regenerated offline/rarely, never written to by the running bot. Every
lookup degrades gracefully (returns None) if the file is missing, malformed,
or has no entry for the requested symbol/timeframe/hour, so callers can
always fall back to their existing in-window logic unchanged.
"""
import json
from pathlib import Path

from utils.logger import logger

BASELINE_PATH = Path(__file__).parent.parent / "data" / "historical" / "baselines.json"

_baselines: dict | None = None  # lazy-loaded singleton; {} if absent/corrupt


def _load() -> dict:
    global _baselines
    if _baselines is not None:
        return _baselines
    try:
        _baselines = json.loads(BASELINE_PATH.read_text())
    except Exception as e:
        logger.debug(f"[BASELINES] No historical baseline loaded ({e}) — falling back to live-only logic")
        _baselines = {}
    return _baselines


def get_volume_zscore(symbol: str, timeframe: str, hour_utc: int, current_volume: float) -> float | None:
    """Z-score of current_volume vs. the long-run baseline for this
    symbol/timeframe/hour-of-day (UTC). Returns None if no baseline exists
    for this key."""
    entry = (
        _load()
        .get("volume_baseline", {})
        .get(symbol, {})
        .get(timeframe, {})
        .get(str(hour_utc))
    )
    if not entry or not entry.get("std"):
        return None
    return (current_volume - entry["mean"]) / entry["std"]


def get_atr_percentile_threshold(symbol: str, pct: str = "p80") -> float | None:
    """Long-run ATR value at the given percentile for `symbol`, or None if no
    baseline exists for this symbol."""
    entry = _load().get("atr_baseline", {}).get(symbol)
    if not entry:
        return None
    return entry.get(pct)
