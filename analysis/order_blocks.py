import pandas as pd
from config.settings import OB_LOOKBACK


def find_order_blocks(df: pd.DataFrame, lookback: int = OB_LOOKBACK) -> list[dict]:
    """
    Detects institutional order blocks (OBs).

    Bullish OB: the last bearish (down) candle BEFORE a strong bullish impulse.
    Bearish OB: the last bullish (up) candle BEFORE a strong bearish impulse.

    An impulse is identified as a consecutive move that breaks the prior swing.
    Returns list of OBs sorted most-recent first, each containing:
        type, top, bottom, index, mitigated
    """
    df = df.copy().tail(lookback).reset_index()
    obs = []

    for i in range(2, len(df) - 2):
        # Bullish OB: bearish candle followed by strong bullish move
        if df["close"].iloc[i] < df["open"].iloc[i]:  # bearish candle
            next_move = df["close"].iloc[i + 1 : i + 4].max() - df["high"].iloc[i]
            candle_range = df["high"].iloc[i] - df["low"].iloc[i]
            if candle_range > 0 and next_move > candle_range * 1.5:
                top    = df["high"].iloc[i]
                bottom = df["low"].iloc[i]
                # check if price has returned to the OB (mitigated)
                future_low = df["low"].iloc[i + 1 :].min() if i + 1 < len(df) else float("inf")
                mitigated  = future_low <= top
                obs.append({
                    "type":      "bullish",
                    "top":       top,
                    "bottom":    bottom,
                    "midpoint":  (top + bottom) / 2,
                    "index":     df["time"].iloc[i] if "time" in df.columns else i,
                    "mitigated": mitigated,
                })

        # Bearish OB: bullish candle followed by strong bearish move
        if df["close"].iloc[i] > df["open"].iloc[i]:  # bullish candle
            next_move = df["low"].iloc[i] - df["low"].iloc[i + 1 : i + 4].min()
            candle_range = df["high"].iloc[i] - df["low"].iloc[i]
            if candle_range > 0 and next_move > candle_range * 1.5:
                top    = df["high"].iloc[i]
                bottom = df["low"].iloc[i]
                future_high = df["high"].iloc[i + 1 :].max() if i + 1 < len(df) else -float("inf")
                mitigated   = future_high >= bottom
                obs.append({
                    "type":      "bearish",
                    "top":       top,
                    "bottom":    bottom,
                    "midpoint":  (top + bottom) / 2,
                    "index":     df["time"].iloc[i] if "time" in df.columns else i,
                    "mitigated": mitigated,
                })

    # Return only unmitigated OBs, most recent first
    obs = [o for o in obs if not o["mitigated"]]
    obs.reverse()
    return obs


def price_at_order_block(price: float, obs: list[dict], direction: str) -> dict | None:
    """Returns the most relevant OB if current price is inside or touching it."""
    target_type = "bullish" if direction == "BUY" else "bearish"
    for ob in obs:
        if ob["type"] != target_type:
            continue
        if ob["bottom"] <= price <= ob["top"]:
            return ob
    return None
