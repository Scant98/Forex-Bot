"""
Breaker Blocks (ICT concept).

When an Order Block (OB) is broken — price closes through it — that OB becomes a
"Breaker Block." Price typically returns to this zone from the other side before
continuing in the new direction.

Bullish Breaker:
  A bearish OB that price breaks above (bullish BOS through it).
  Price returns to test the top of that zone = bullish entry.

Bearish Breaker:
  A bullish OB that price breaks below (bearish BOS through it).
  Price returns to test the bottom of that zone = bearish entry.
"""
import pandas as pd
from config.settings import OB_LOOKBACK


def find_breaker_blocks(df: pd.DataFrame, lookback: int = OB_LOOKBACK) -> list[dict]:
    """
    Scan for order blocks that have been broken (creating breaker blocks).
    A breaker is only valid if:
      1. The original OB formed (bearish or bullish candle before impulse)
      2. Price broke THROUGH the OB (close beyond the OB)
      3. Price has not yet returned to retest it (unmitigated breaker)

    Returns list of breaker blocks, most recent first, each containing:
        type:    'bullish' | 'bearish'   (the NEW direction after the break)
        top:     upper boundary
        bottom:  lower boundary
        index:   timestamp of the original OB candle
    """
    df = df.copy().tail(lookback).reset_index()
    breakers = []

    for i in range(2, len(df) - 3):
        candle = df.iloc[i]
        future = df.iloc[i + 1:]

        # ── Potential bullish breaker: was a bearish OB, then price broke above ──
        if candle["close"] < candle["open"]:  # bearish candle (the original bearish OB)
            ob_top    = candle["high"]
            ob_bottom = candle["low"]
            # Check if price subsequently closed above the OB top (broke through it)
            break_idx = future[future["close"] > ob_top].index
            if not break_idx.empty:
                first_break = break_idx[0]
                # The breaker is now a bullish zone; price should return to test it
                after_break = df.iloc[first_break + 1:]
                future_low  = after_break["low"].min() if not after_break.empty else float("inf")
                # Unmitigated if price hasn't returned below ob_top yet
                mitigated = future_low < ob_top
                if not mitigated:
                    breakers.append({
                        "type":     "bullish",
                        "top":      ob_top,
                        "bottom":   ob_bottom,
                        "midpoint": (ob_top + ob_bottom) / 2,
                        "index":    df["time"].iloc[i] if "time" in df.columns else i,
                    })

        # ── Potential bearish breaker: was a bullish OB, then price broke below ──
        if candle["close"] > candle["open"]:  # bullish candle (the original bullish OB)
            ob_top    = candle["high"]
            ob_bottom = candle["low"]
            break_idx = future[future["close"] < ob_bottom].index
            if not break_idx.empty:
                first_break = break_idx[0]
                after_break = df.iloc[first_break + 1:]
                future_high = after_break["high"].max() if not after_break.empty else -float("inf")
                mitigated = future_high > ob_bottom
                if not mitigated:
                    breakers.append({
                        "type":     "bearish",
                        "top":      ob_top,
                        "bottom":   ob_bottom,
                        "midpoint": (ob_top + ob_bottom) / 2,
                        "index":    df["time"].iloc[i] if "time" in df.columns else i,
                    })

    breakers.reverse()
    return breakers


def price_at_breaker(price: float, breakers: list[dict], direction: str) -> dict | None:
    """Returns the most relevant breaker block if price is inside or touching it."""
    for b in breakers:
        if b["type"] != direction.lower()[:7]:  # 'bullish' / 'bearish'
            continue
        if b["type"] == "bullish" and direction == "BUY":
            if b["bottom"] <= price <= b["top"]:
                return b
        if b["type"] == "bearish" and direction == "SELL":
            if b["bottom"] <= price <= b["top"]:
                return b
    return None
