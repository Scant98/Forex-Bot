"""
Bulk historical data downloader.

Pulls up to N years of OHLC + tick-volume history from MT5 for every symbol
in config.settings.SYMBOLS across multiple timeframes, chunked by
calendar-time window and resumable via a JSON manifest.

Must run under Wine Python (same as the live bot / backtester) since the
`MetaTrader5` package only works there:

    wine python backtesting/history_downloader.py --years 5
    wine python backtesting/history_downloader.py --years 5 --symbols EURUSD.ecn --timeframes H1 D1

Safe to run alongside the live bot — MT5 supports multiple simultaneous API
clients against the same terminal. Safe to Ctrl-C and re-run: progress is
tracked per symbol/timeframe in data/historical/manifest.json and resumed
from the last completed chunk rather than restarting from scratch.
"""
import argparse
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import MetaTrader5 as mt5
import pandas as pd

from utils.logger import logger
from core.mt5_connector import connect, disconnect
from config.settings import SYMBOLS

OUT_DIR       = Path(__file__).parent.parent / "data" / "historical" / "raw"
MANIFEST_PATH = Path(__file__).parent.parent / "data" / "historical" / "manifest.json"

_TF_MAP = {
    "M1":  mt5.TIMEFRAME_M1,
    "M15": mt5.TIMEFRAME_M15,
    "H1":  mt5.TIMEFRAME_H1,
    "H4":  mt5.TIMEFRAME_H4,
    "D1":  mt5.TIMEFRAME_D1,
}

# Chunk size per timeframe — finer timeframes get finer chunks so a broker's
# retention limit is discovered (and resumed from) with less wasted re-fetch,
# and so no single request is unreasonably large.
_CHUNK_DAYS = {
    "M1":  30,     # ~1 month/chunk — most likely to hit broker retention limits
    "M15": 90,     # ~1 quarter/chunk
    "H1":  365,    # ~1 year/chunk
    "H4":  365,
    "D1":  365,
}

ALL_TIMEFRAMES = ["D1", "H4", "H1", "M15", "M1"]


class Manifest:
    """Tracks per symbol/timeframe download progress so runs are resumable."""

    def __init__(self, path: Path):
        self.path = path
        self.data: dict = {}
        if path.exists():
            try:
                self.data = json.loads(path.read_text())
            except Exception:
                logger.warning(f"Could not parse existing manifest at {path} — starting fresh")
                self.data = {}

    def key(self, symbol: str, timeframe: str) -> str:
        return f"{symbol}|{timeframe}"

    def get(self, symbol: str, timeframe: str) -> dict:
        return self.data.get(self.key(symbol, timeframe), {})

    def update(self, symbol: str, timeframe: str, **fields) -> None:
        k = self.key(symbol, timeframe)
        entry = self.data.setdefault(k, {})
        entry.update(fields)
        entry["updated_at"] = datetime.now(timezone.utc).isoformat()
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2, default=str))


def _fetch_chunk(symbol: str, tf_const: int, date_from: datetime, date_to: datetime, retries: int = 3) -> pd.DataFrame | None:
    """Fetch one chunk, retrying on transient empties. Returns None if the
    broker genuinely has no data in this range (not an error — just history
    exhausted at this point)."""
    for attempt in range(retries):
        rates = mt5.copy_rates_range(symbol, tf_const, date_from, date_to)
        if rates is not None and len(rates) > 0:
            df = pd.DataFrame(rates)
            df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
            df.set_index("time", inplace=True)
            df.rename(columns={"tick_volume": "volume"}, inplace=True)
            return df[["open", "high", "low", "close", "volume"]]
        if attempt < retries - 1:
            logger.debug(f"  empty chunk, retry {attempt+1}/{retries} for {symbol} {date_from.date()}→{date_to.date()}")
            time.sleep(2)
    return None


def download_symbol_timeframe(
    symbol: str,
    timeframe: str,
    years_back: int = 5,
    out_dir: Path = OUT_DIR,
    manifest: Manifest | None = None,
) -> dict:
    """Downloads as much of `years_back` years of history as the broker has,
    walking backward from now in chunks, appending to a per-symbol/timeframe
    CSV. Resumable via manifest. Returns a summary dict."""
    tf_const = _TF_MAP[timeframe]
    chunk_days = _CHUNK_DAYS[timeframe]
    out_path = out_dir / f"{symbol}_{timeframe}.csv"

    entry = manifest.get(symbol, timeframe) if manifest else {}
    if entry.get("status") in ("done", "partial"):
        logger.info(f"[{symbol} {timeframe}] already {entry['status']} — skipping (delete manifest entry to force re-download)")
        return entry

    now = datetime.now(timezone.utc)
    requested_from = now - timedelta(days=365 * years_back)

    # Resume point: if we already made progress, continue from where we left off.
    walk_to = now
    if entry.get("last_chunk_start"):
        try:
            walk_to = datetime.fromisoformat(entry["last_chunk_start"])
        except Exception:
            pass

    earliest_seen = entry.get("earliest_downloaded")
    latest_seen   = entry.get("latest_downloaded")
    bars_total    = entry.get("bars_total", 0)
    # Resume (append) whenever a prior chunk was actually written for this
    # symbol/timeframe, regardless of whether that earlier attempt ended in
    # "in_progress" or "failed" — truncating here would silently lose bars
    # already on disk while the resume cursor still assumed they existed.
    resuming      = out_path.exists() and entry.get("last_chunk_start") is not None
    write_mode    = "a" if resuming else "w"
    header_needed = not resuming

    if manifest:
        manifest.update(symbol, timeframe, status="in_progress", requested_from=requested_from.isoformat())

    status = "done"
    reason = None

    while walk_to > requested_from:
        chunk_from = max(walk_to - timedelta(days=chunk_days), requested_from)
        chunk_to   = walk_to

        df = _fetch_chunk(symbol, tf_const, chunk_from, chunk_to)

        if df is None or df.empty:
            status = "partial"
            reason = "broker history exhausted"
            logger.info(f"[{symbol} {timeframe}] no data before {chunk_to.date()} — stopping (broker retention limit)")
            break

        # A gap of a few days between the requested chunk start and the
        # earliest bar returned is normal (weekends/holidays at the boundary)
        # — only treat this as "broker retention limit reached" when the gap
        # is large enough that it can't just be calendar noise.
        actual_earliest = df.index.min()
        gap = actual_earliest - pd.Timestamp(chunk_from)
        if gap > timedelta(days=14):
            status = "partial"
            reason = "broker history starts later than requested"

        df.to_csv(out_path, mode=write_mode, header=header_needed)
        write_mode, header_needed = "a", False

        bars_total += len(df)
        latest_seen = latest_seen or df.index.max().isoformat()
        earliest_seen = df.index.min().isoformat()

        if manifest:
            manifest.update(
                symbol, timeframe,
                status="in_progress",
                last_chunk_start=chunk_from.isoformat(),
                earliest_downloaded=earliest_seen,
                latest_downloaded=latest_seen,
                bars_total=bars_total,
            )

        logger.info(f"[{symbol} {timeframe}] chunk {chunk_from.date()}→{chunk_to.date()}: {len(df)} bars (total {bars_total})")

        if status == "partial":
            break

        walk_to = chunk_from

    # Chunks are fetched newest-to-oldest (so retention limits are discovered
    # from the most useful/recent data first) and appended to disk in that
    # same order — meaning the file is NOT chronologically sorted overall
    # (each chunk is internally ascending, but chunks are in descending
    # order). Re-sort once at the end so the on-disk file is directly usable
    # by anything that assumes chronological order (backtester, manual
    # exploration, etc).
    if out_path.exists():
        final_df = pd.read_csv(out_path, parse_dates=["time"], index_col="time")
        final_df = final_df[~final_df.index.duplicated(keep="first")].sort_index()
        final_df.to_csv(out_path)

    summary = {
        "status": status,
        "reason": reason,
        "requested_from": requested_from.isoformat(),
        "earliest_downloaded": earliest_seen,
        "latest_downloaded": latest_seen,
        "bars_total": bars_total,
    }
    if manifest:
        manifest.update(symbol, timeframe, **summary)
    return summary


def download_all(
    symbols: list[str] = SYMBOLS,
    timeframes: list[str] = ALL_TIMEFRAMES,
    years_back: int = 5,
) -> None:
    manifest = Manifest(MANIFEST_PATH)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    if not connect():
        logger.error("Cannot connect to MT5 — is the terminal running? (see start_mt5.sh)")
        return

    try:
        for symbol in symbols:
            for timeframe in timeframes:
                try:
                    download_symbol_timeframe(symbol, timeframe, years_back, OUT_DIR, manifest)
                except Exception as e:
                    logger.exception(f"[{symbol} {timeframe}] download failed: {e}")
                    manifest.update(symbol, timeframe, status="failed", last_error=str(e))
    finally:
        disconnect()

    logger.info(f"Done. Manifest written to {MANIFEST_PATH}")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Bulk MT5 historical data downloader")
    p.add_argument("--years", type=int, default=5, help="Years of history to request")
    p.add_argument("--symbols", nargs="+", default=SYMBOLS, help="Symbols to download (default: all configured symbols)")
    p.add_argument("--timeframes", nargs="+", default=ALL_TIMEFRAMES, choices=list(_TF_MAP), help="Timeframes to download")
    return p.parse_args()


if __name__ == "__main__":
    args = parse_args()
    download_all(symbols=args.symbols, timeframes=args.timeframes, years_back=args.years)
