import pandas as pd
import numpy as np
from config.settings import (
    RSI_PERIOD, MA_FAST, MA_SLOW, MA_TREND, BREAKOUT_PERIOD,
    RSI_OVERSOLD, RSI_OVERBOUGHT, EMA_SCALP_FAST, EMA_SCALP_SLOW,
)
from analysis.volatility_filter import add_adx, add_supertrend, add_macd, add_bbands


def rsi(df: pd.DataFrame, period: int = RSI_PERIOD) -> pd.Series:
    delta  = df["close"].diff()
    gain   = delta.clip(lower=0)
    loss   = (-delta).clip(lower=0)
    avg_g  = gain.ewm(com=period - 1, min_periods=period).mean()
    avg_l  = loss.ewm(com=period - 1, min_periods=period).mean()
    rs     = avg_g / avg_l
    return 100 - (100 / (1 + rs))


def ema(df: pd.DataFrame, period: int) -> pd.Series:
    return df["close"].ewm(span=period, adjust=False).mean()


def calc_vwap(df: pd.DataFrame) -> pd.Series:
    """Daily VWAP resetting at UTC midnight. Falls back to session VWAP if no datetime index."""
    tp = (df["high"] + df["low"] + df["close"]) / 3
    vwap = pd.Series(index=df.index, dtype=float)
    try:
        dates = df.index.normalize()
        for day in dates.unique():
            mask = dates == day
            tp_d   = tp[mask]
            vol_d  = df["volume"][mask]
            cum_vol = vol_d.cumsum().replace(0, 1)
            vwap[mask] = (tp_d * vol_d).cumsum() / cum_vol
    except Exception:
        # fallback: rolling session VWAP over last 200 bars
        cum_vol = df["volume"].cumsum().replace(0, 1)
        vwap = (tp * df["volume"]).cumsum() / cum_vol
    return vwap


def check_vwap(df: pd.DataFrame, direction: str) -> bool:
    """Price on the correct side of VWAP and not overextended (ATR-relative, not fixed %)."""
    if "vwap" not in df.columns or "atr" not in df.columns:
        return False
    last = df.iloc[-1]
    vwap_val = last["vwap"]
    atr_val  = last["atr"]
    if pd.isna(vwap_val) or vwap_val == 0 or pd.isna(atr_val) or atr_val == 0:
        return False
    # Overextended = price more than 2 ATRs away from VWAP in the entry direction
    # (entering a trade when price is already far from VWAP has poor mean-reversion odds)
    if abs(last["close"] - vwap_val) > atr_val * 2.0:
        return False
    if direction == "BUY":
        return last["close"] >= vwap_val
    return last["close"] <= vwap_val


def check_ema_ribbon(df: pd.DataFrame, direction: str) -> bool:
    """9/21 EMA ribbon aligned with direction AND showing momentum (fast EMA moving in direction)."""
    if "ema_scalp_fast" not in df.columns or "ema_scalp_slow" not in df.columns:
        return False
    if len(df) < 3:
        return False
    last = df.iloc[-1]
    prev = df.iloc[-2]
    if direction == "BUY":
        return (last["ema_scalp_fast"] > last["ema_scalp_slow"] and
                last["ema_scalp_fast"] > prev["ema_scalp_fast"])
    return (last["ema_scalp_fast"] < last["ema_scalp_slow"] and
            last["ema_scalp_fast"] < prev["ema_scalp_fast"])


def check_volume_spike(
    df: pd.DataFrame,
    multiplier: float = 1.5,
    symbol: str | None = None,
    timeframe: str | None = None,
) -> bool:
    """Last candle volume > multiplier × 20-bar average — institutional participation.

    When USE_HISTORICAL_BASELINES is on and a long-run baseline exists for
    this symbol/timeframe/hour, also fires on a strong z-score vs. the 5yr
    baseline (see learning/historical_baselines.py). This is additive-only —
    it can make the signal fire in more cases, never suppress the existing
    in-window check.
    """
    if len(df) < 22:
        return False
    avg_vol = df["volume"].iloc[-22:-2].mean()
    if avg_vol == 0:
        return False
    local_spike = df["volume"].iloc[-1] > avg_vol * multiplier

    from config.settings import USE_HISTORICAL_BASELINES
    if not USE_HISTORICAL_BASELINES or symbol is None or timeframe is None:
        return local_spike

    from learning.historical_baselines import get_volume_zscore
    hour = df.index[-1].hour
    z = get_volume_zscore(symbol, timeframe, hour, df["volume"].iloc[-1])
    if z is None:
        return local_spike
    return local_spike or z > 2.0


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["ema_fast"]       = ema(df, MA_FAST)
    df["ema_slow"]       = ema(df, MA_SLOW)
    df["ema_trend"]      = ema(df, MA_TREND)
    df["ema_scalp_fast"] = ema(df, EMA_SCALP_FAST)
    df["ema_scalp_slow"] = ema(df, EMA_SCALP_SLOW)
    df["vwap"]           = calc_vwap(df)
    df["rsi"]            = rsi(df)
    df["atr"]            = _atr(df, 14)
    df["high_break"]     = df["high"].rolling(BREAKOUT_PERIOD).max().shift(1)
    df["low_break"]      = df["low"].rolling(BREAKOUT_PERIOD).min().shift(1)
    # Advanced indicators via pandas-ta (non-blocking — ignore if ta fails)
    try:
        df = add_adx(df)
        df = add_supertrend(df)
        df = add_macd(df)
        df = add_bbands(df)
    except Exception:
        pass
    return df


def _atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    hl  = df["high"] - df["low"]
    hpc = (df["high"] - df["close"].shift()).abs()
    lpc = (df["low"]  - df["close"].shift()).abs()
    tr  = pd.concat([hl, hpc, lpc], axis=1).max(axis=1)
    return tr.ewm(span=period, adjust=False).mean()


def check_ma_trend(df: pd.DataFrame, direction: str) -> bool:
    last = df.iloc[-1]
    if direction == "BUY":
        return last["ema_fast"] > last["ema_slow"] > last["ema_trend"]
    return last["ema_fast"] < last["ema_slow"] < last["ema_trend"]


def check_ma_crossover(df: pd.DataFrame) -> str | None:
    """Returns 'BUY', 'SELL', or None based on recent EMA crossover."""
    if len(df) < 3:
        return None
    prev = df.iloc[-2]
    curr = df.iloc[-1]
    if prev["ema_fast"] <= prev["ema_slow"] and curr["ema_fast"] > curr["ema_slow"]:
        return "BUY"
    if prev["ema_fast"] >= prev["ema_slow"] and curr["ema_fast"] < curr["ema_slow"]:
        return "SELL"
    return None


def check_rsi(df: pd.DataFrame, direction: str) -> bool:
    """RSI momentum confirmation: value must be in bullish/bearish territory AND trending that way."""
    if len(df) < 3:
        return False
    curr = df["rsi"].iloc[-1]
    prev = df["rsi"].iloc[-2]
    if direction == "BUY":
        # RSI rising, not overbought, ideally above mid-point (momentum is building)
        return RSI_OVERSOLD < curr < RSI_OVERBOUGHT and curr > prev and curr > 45
    # RSI falling, not oversold, ideally below mid-point
    return RSI_OVERSOLD < curr < RSI_OVERBOUGHT and curr < prev and curr < 55


def check_breakout(df: pd.DataFrame, direction: str) -> bool:
    last = df.iloc[-1]
    if direction == "BUY":
        return last["close"] > last["high_break"]
    return last["close"] < last["low_break"]
