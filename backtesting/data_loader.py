"""
Loads historical OHLCV data from MT5 or CSV files.
Keeps the backtester decoupled from a live MT5 connection.
"""
import MetaTrader5 as mt5
import pandas as pd
from pathlib import Path
from datetime import datetime
from utils.logger import logger

_TF_MAP = {
    "M1":  mt5.TIMEFRAME_M1,
    "M5":  mt5.TIMEFRAME_M5,
    "M15": mt5.TIMEFRAME_M15,
    "H1":  mt5.TIMEFRAME_H1,
    "H4":  mt5.TIMEFRAME_H4,
    "D1":  mt5.TIMEFRAME_D1,
}


def load_from_mt5(
    symbol: str,
    timeframe: str,
    date_from: datetime,
    date_to: datetime,
) -> pd.DataFrame:
    tf = _TF_MAP.get(timeframe)
    if tf is None:
        raise ValueError(f"Unknown timeframe: {timeframe}")

    rates = mt5.copy_rates_range(symbol, tf, date_from, date_to)
    if rates is None or len(rates) == 0:
        raise RuntimeError(f"No MT5 data for {symbol} {timeframe}: {mt5.last_error()}")

    df = pd.DataFrame(rates)
    df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
    df.set_index("time", inplace=True)
    df.rename(columns={"tick_volume": "volume"}, inplace=True)
    logger.info(f"Loaded {len(df)} bars | {symbol} {timeframe} {date_from.date()} → {date_to.date()}")
    return df[["open", "high", "low", "close", "volume"]]


def load_from_csv(path: str) -> pd.DataFrame:
    df = pd.read_csv(path, parse_dates=["time"], index_col="time")
    df.index = pd.to_datetime(df.index, utc=True)
    return df[["open", "high", "low", "close", "volume"]]


def save_to_csv(df: pd.DataFrame, path: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path)
    logger.info(f"Saved {len(df)} bars to {path}")


def slice_to_time(df: pd.DataFrame, ts: pd.Timestamp) -> pd.DataFrame:
    """Return only rows with index <= ts (no look-ahead)."""
    return df[df.index <= ts]
