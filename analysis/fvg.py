import pandas as pd
from config.settings import FVG_MIN_SIZE_PIPS


def find_fvg(df: pd.DataFrame, symbol_info: dict) -> list[dict]:
    """
    Fair Value Gaps (Imbalance Zones):
    Bullish FVG: candle[i-1].high < candle[i+1].low  — gap between two candles.
    Bearish FVG: candle[i-1].low  > candle[i+1].high

    Returns list of unmitigated FVGs, most recent first.
    """
    point      = symbol_info.get("point", 0.0001)
    digits     = symbol_info.get("digits", 5)
    pip_factor = 10 if digits in (4, 5) else 1
    pip_size   = point * pip_factor

    fvgs = []
    df = df.copy()

    for i in range(1, len(df) - 1):
        prev  = df.iloc[i - 1]
        curr  = df.iloc[i]
        after = df.iloc[i + 1]

        # Bullish FVG
        if prev["high"] < after["low"]:
            gap_pips = (after["low"] - prev["high"]) / pip_size
            if gap_pips >= FVG_MIN_SIZE_PIPS:
                top    = after["low"]
                bottom = prev["high"]
                # mitigated if price has since traded into the gap
                future_low = df["low"].iloc[i + 1:].min() if i + 1 < len(df) else float("inf")
                mitigated  = future_low <= top
                fvgs.append({
                    "type":      "bullish",
                    "top":       top,
                    "bottom":    bottom,
                    "midpoint":  (top + bottom) / 2,
                    "gap_pips":  gap_pips,
                    "index":     df.index[i],
                    "mitigated": mitigated,
                })

        # Bearish FVG
        if prev["low"] > after["high"]:
            gap_pips = (prev["low"] - after["high"]) / pip_size
            if gap_pips >= FVG_MIN_SIZE_PIPS:
                top    = prev["low"]
                bottom = after["high"]
                future_high = df["high"].iloc[i + 1:].max() if i + 1 < len(df) else -float("inf")
                mitigated   = future_high >= bottom
                fvgs.append({
                    "type":      "bearish",
                    "top":       top,
                    "bottom":    bottom,
                    "midpoint":  (top + bottom) / 2,
                    "gap_pips":  gap_pips,
                    "index":     df.index[i],
                    "mitigated": mitigated,
                })

    fvgs = [f for f in fvgs if not f["mitigated"]]
    fvgs.reverse()
    return fvgs


def price_in_fvg(price: float, fvgs: list[dict], direction: str) -> dict | None:
    target = "bullish" if direction == "BUY" else "bearish"
    for fvg in fvgs:
        if fvg["type"] != target:
            continue
        if fvg["bottom"] <= price <= fvg["top"]:
            return fvg
    return None
