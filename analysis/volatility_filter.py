"""
Volatility and trend-strength filters using pandas-ta.

ADX:        Average Directional Index — measures trend strength, not direction.
            +DI / -DI give directional component.
Supertrend: ATR-based trailing stop that flips on trend changes.
            Clean BUY/SELL signal used as additional directional filter.
BB Squeeze: Bollinger Band width shrinking below Keltner Channels = low volatility
            compression; breakout expected.
"""
import pandas as pd
import pandas_ta as ta
from config.settings import ADX_PERIOD, ADX_THRESHOLD, ST_PERIOD, ST_MULTIPLIER


def add_adx(df: pd.DataFrame) -> pd.DataFrame:
    """Appends ADX, DMP (plus DI), DMN (minus DI) columns."""
    df = df.copy()
    adx = ta.adx(df["high"], df["low"], df["close"], length=ADX_PERIOD)
    if adx is not None:
        df = pd.concat([df, adx], axis=1)
    return df


def add_supertrend(df: pd.DataFrame) -> pd.DataFrame:
    """Appends SUPERT and SUPERTd columns (direction: 1=up, -1=down)."""
    df = df.copy()
    st = ta.supertrend(df["high"], df["low"], df["close"],
                       length=ST_PERIOD, multiplier=ST_MULTIPLIER)
    if st is not None:
        df = pd.concat([df, st], axis=1)
    return df


def add_macd(df: pd.DataFrame) -> pd.DataFrame:
    """Appends MACD, MACDh (histogram), MACDs (signal) columns."""
    df = df.copy()
    macd = ta.macd(df["close"], fast=12, slow=26, signal=9)
    if macd is not None:
        df = pd.concat([df, macd], axis=1)
    return df


def add_bbands(df: pd.DataFrame, period: int = 20) -> pd.DataFrame:
    """Appends Bollinger Band columns including BBB (bandwidth) and BBP (percent)."""
    df = df.copy()
    bb = ta.bbands(df["close"], length=period, std=2.0)
    if bb is not None:
        df = pd.concat([df, bb], axis=1)
    return df


def check_adx(df: pd.DataFrame, direction: str) -> bool:
    """
    Returns True if:
      1. ADX > ADX_THRESHOLD (market is trending, not ranging)
      2. +DI > -DI for BUY, -DI > +DI for SELL
    """
    adx_col = next((c for c in df.columns if c.startswith("ADX_")), None)
    dmp_col = next((c for c in df.columns if c.startswith("DMP_")), None)
    dmn_col = next((c for c in df.columns if c.startswith("DMN_")), None)

    if not all([adx_col, dmp_col, dmn_col]):
        return False

    last = df.iloc[-1]
    adx_val = last[adx_col]
    dmp_val = last[dmp_col]
    dmn_val = last[dmn_col]

    if pd.isna(adx_val) or adx_val < ADX_THRESHOLD:
        return False

    if direction == "BUY":
        return dmp_val > dmn_val
    return dmn_val > dmp_val


def check_supertrend(df: pd.DataFrame, direction: str) -> bool:
    """Returns True if Supertrend is in the same direction as the trade."""
    dir_col = next((c for c in df.columns if c.startswith("SUPERTd_")), None)
    if dir_col is None:
        return False
    val = df[dir_col].iloc[-1]
    if pd.isna(val):
        return False
    if direction == "BUY":
        return int(val) == 1
    return int(val) == -1


def is_bb_squeeze(df: pd.DataFrame, squeeze_pct: float = 0.7) -> bool:
    """
    Returns True if current BB bandwidth is in the bottom squeeze_pct percentile
    of its recent history (indicating compression / low volatility before a move).
    """
    bbb_col = next((c for c in df.columns if c.startswith("BBB_")), None)
    if bbb_col is None:
        return False
    series = df[bbb_col].dropna()
    if len(series) < 20:
        return False
    current = series.iloc[-1]
    threshold = series.quantile(squeeze_pct)
    return current <= threshold
