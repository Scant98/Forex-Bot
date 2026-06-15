import pandas as pd
from config.settings import SWING_LOOKBACK, LIQUIDITY_BUFFER


def find_liquidity_pools(df: pd.DataFrame, lookback: int = SWING_LOOKBACK) -> dict:
    """
    Identifies equal highs / equal lows and swing clusters where stop orders pool.

    In SMC: retail traders place stops just above recent highs or below recent lows.
    Institutions (smart money) drive price there to grab liquidity before reversing.

    Returns:
        buy_side:  list of price levels where buy-stops cluster (above equal highs)
        sell_side: list of price levels where sell-stops cluster (below equal lows)
    """
    buy_side  = []  # levels above which buy stops rest
    sell_side = []  # levels below which sell stops rest

    highs = df["high"].values
    lows  = df["low"].values

    # Equal highs (within buffer) = buy-side liquidity
    for i in range(len(highs) - lookback, len(highs)):
        h = highs[i]
        for j in range(max(0, i - 20), i):
            if abs(highs[j] - h) <= h * LIQUIDITY_BUFFER:
                level = max(h, highs[j])
                buy_side.append(level)

    # Equal lows = sell-side liquidity
    for i in range(len(lows) - lookback, len(lows)):
        l = lows[i]
        for j in range(max(0, i - 20), i):
            if abs(lows[j] - l) <= l * LIQUIDITY_BUFFER:
                level = min(l, lows[j])
                sell_side.append(level)

    return {
        "buy_side":  sorted(set(round(v, 5) for v in buy_side)),
        "sell_side": sorted(set(round(v, 5) for v in sell_side)),
    }


def detect_liquidity_sweep(df: pd.DataFrame, pools: dict, direction: str) -> bool:
    """
    A liquidity sweep happens when price pierces a liquidity level (wick through)
    and then CLOSES back inside — indicating smart money grabbed stops and reversed.

    For BUY setup: price swept sell-side liquidity (went below, closed above).
    For SELL setup: price swept buy-side liquidity (went above, closed below).
    """
    if len(df) < 3:
        return False

    last_candle = df.iloc[-1]
    prev_candle = df.iloc[-2]

    if direction == "BUY":
        for level in pools.get("sell_side", []):
            # wick went below level but candle closed above it
            if prev_candle["low"] < level and prev_candle["close"] > level:
                return True
    elif direction == "SELL":
        for level in pools.get("buy_side", []):
            # wick went above level but candle closed below it
            if prev_candle["high"] > level and prev_candle["close"] < level:
                return True

    return False


def price_near_liquidity(price: float, pools: dict, direction: str, proximity_pct: float = 0.001) -> bool:
    """True if price is near a liquidity pool in the trade direction."""
    targets = pools.get("sell_side" if direction == "BUY" else "buy_side", [])
    return any(abs(price - lvl) <= lvl * proximity_pct for lvl in targets)
