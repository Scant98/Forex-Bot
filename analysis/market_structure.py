import pandas as pd
import numpy as np
from config.settings import SWING_LOOKBACK


def find_swings(df: pd.DataFrame, lookback: int = SWING_LOOKBACK) -> pd.DataFrame:
    """
    Marks swing highs (SH) and swing lows (SL) in the dataframe.
    A swing high: high is the highest of lookback bars on each side.
    A swing low:  low  is the lowest  of lookback bars on each side.
    """
    df = df.copy()
    df["swing_high"] = False
    df["swing_low"]  = False

    for i in range(lookback, len(df) - lookback):
        window_highs = df["high"].iloc[i - lookback : i + lookback + 1]
        window_lows  = df["low"].iloc[i - lookback : i + lookback + 1]

        if df["high"].iloc[i] == window_highs.max():
            df.at[df.index[i], "swing_high"] = True
        if df["low"].iloc[i] == window_lows.min():
            df.at[df.index[i], "swing_low"] = True

    return df


def detect_structure(df: pd.DataFrame) -> dict:
    """
    Detects the current market structure.
    Returns:
        trend: 'bullish' | 'bearish' | 'ranging'
        last_bos: dict with {type, price, index} for the most recent Break of Structure
        last_choch: dict for Change of Character (first sign of reversal)
    """
    df = find_swings(df)

    swing_highs = df[df["swing_high"]].copy()
    swing_lows  = df[df["swing_low"]].copy()

    result = {
        "trend":      "ranging",
        "last_bos":   None,
        "last_choch": None,
        "swing_highs": swing_highs,
        "swing_lows":  swing_lows,
    }

    if len(swing_highs) < 2 or len(swing_lows) < 2:
        return result

    # Check last two swing highs and lows for HH/HL or LH/LL
    sh_vals = swing_highs["high"].values[-3:]
    sl_vals = swing_lows["low"].values[-3:]

    hh = sh_vals[-1] > sh_vals[-2] if len(sh_vals) >= 2 else False
    hl = sl_vals[-1] > sl_vals[-2] if len(sl_vals) >= 2 else False
    lh = sh_vals[-1] < sh_vals[-2] if len(sh_vals) >= 2 else False
    ll = sl_vals[-1] < sl_vals[-2] if len(sl_vals) >= 2 else False

    if hh and hl:
        result["trend"] = "bullish"
    elif lh and ll:
        result["trend"] = "bearish"

    # BOS: price closes above most recent swing high (bullish BOS) or below swing low (bearish BOS)
    last_close = df["close"].iloc[-1]
    recent_sh  = swing_highs["high"].iloc[-1] if len(swing_highs) else None
    recent_sl  = swing_lows["low"].iloc[-1]   if len(swing_lows)  else None

    if recent_sh and last_close > recent_sh:
        result["last_bos"] = {"type": "bullish", "price": recent_sh, "index": swing_highs.index[-1]}
    elif recent_sl and last_close < recent_sl:
        result["last_bos"] = {"type": "bearish", "price": recent_sl, "index": swing_lows.index[-1]}

    # CHoCH: structure breaking against the prevailing trend
    if result["trend"] == "bullish" and result["last_bos"] and result["last_bos"]["type"] == "bearish":
        result["last_choch"] = result["last_bos"]
        result["last_bos"]   = None
    elif result["trend"] == "bearish" and result["last_bos"] and result["last_bos"]["type"] == "bullish":
        result["last_choch"] = result["last_bos"]
        result["last_bos"]   = None

    return result
