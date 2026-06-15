"""
Candlestick pattern recognition.

Patterns are only meaningful at key levels (OBs, FVGs, swing highs/lows).
The confluence engine applies them after confirming a key level is present.

Patterns detected:
  - Bullish / Bearish Engulfing
  - Hammer / Pin Bar (bullish) & Shooting Star / Pin Bar (bearish)
  - Morning Star (3-bar bullish reversal)
  - Evening Star (3-bar bearish reversal)
  - Inside Bar (indecision — reduces score if present at key level)
"""
import pandas as pd


def _body(candle: pd.Series) -> float:
    return abs(candle["close"] - candle["open"])


def _upper_wick(candle: pd.Series) -> float:
    return candle["high"] - max(candle["open"], candle["close"])


def _lower_wick(candle: pd.Series) -> float:
    return min(candle["open"], candle["close"]) - candle["low"]


def _is_bullish(candle: pd.Series) -> bool:
    return candle["close"] > candle["open"]


def _is_bearish(candle: pd.Series) -> bool:
    return candle["close"] < candle["open"]


def detect_engulfing(df: pd.DataFrame) -> str | None:
    """Bullish or bearish engulfing on the last two completed candles."""
    if len(df) < 2:
        return None
    prev = df.iloc[-2]
    curr = df.iloc[-1]

    if _is_bearish(prev) and _is_bullish(curr):
        if curr["open"] <= prev["close"] and curr["close"] >= prev["open"]:
            return "bullish"

    if _is_bullish(prev) and _is_bearish(curr):
        if curr["open"] >= prev["close"] and curr["close"] <= prev["open"]:
            return "bearish"

    return None


def detect_pin_bar(df: pd.DataFrame, wick_ratio: float = 2.0) -> str | None:
    """
    Pin bar / Hammer / Shooting Star.
    Criteria: body ≤ 33% of total range, dominant wick ≥ wick_ratio × body.
    """
    if len(df) < 1:
        return None
    c = df.iloc[-1]
    total = c["high"] - c["low"]
    if total == 0:
        return None

    body  = _body(c)
    upper = _upper_wick(c)
    lower = _lower_wick(c)

    if body / total > 0.33:
        return None

    if lower >= wick_ratio * max(body, 0.0001) and upper < lower * 0.5:
        return "bullish"  # hammer / bullish pin bar

    if upper >= wick_ratio * max(body, 0.0001) and lower < upper * 0.5:
        return "bearish"  # shooting star / bearish pin bar

    return None


def detect_morning_star(df: pd.DataFrame) -> bool:
    """3-bar bullish reversal: large bearish → small body (doji/star) → large bullish."""
    if len(df) < 3:
        return False
    c1, c2, c3 = df.iloc[-3], df.iloc[-2], df.iloc[-1]
    total_c1 = c1["high"] - c1["low"]
    if total_c1 == 0:
        return False
    return (
        _is_bearish(c1) and _body(c1) > total_c1 * 0.5   # large bearish
        and _body(c2) < total_c1 * 0.3                    # small body star
        and _is_bullish(c3) and _body(c3) > total_c1 * 0.5  # large bullish recovery
        and c3["close"] > (c1["open"] + c1["close"]) / 2   # closes above c1 midpoint
    )


def detect_evening_star(df: pd.DataFrame) -> bool:
    """3-bar bearish reversal: large bullish → small body (doji/star) → large bearish."""
    if len(df) < 3:
        return False
    c1, c2, c3 = df.iloc[-3], df.iloc[-2], df.iloc[-1]
    total_c1 = c1["high"] - c1["low"]
    if total_c1 == 0:
        return False
    return (
        _is_bullish(c1) and _body(c1) > total_c1 * 0.5
        and _body(c2) < total_c1 * 0.3
        and _is_bearish(c3) and _body(c3) > total_c1 * 0.5
        and c3["close"] < (c1["open"] + c1["close"]) / 2
    )


def detect_pattern(df: pd.DataFrame, direction: str) -> str | None:
    """
    Run all pattern detectors and return the best matching pattern name,
    or None if nothing relevant fires in the given direction.
    """
    # 3-bar patterns take priority
    if direction == "BUY" and detect_morning_star(df):
        return "morning_star"
    if direction == "SELL" and detect_evening_star(df):
        return "evening_star"

    # 2-bar patterns
    eng = detect_engulfing(df)
    if eng == "bullish" and direction == "BUY":
        return "bullish_engulfing"
    if eng == "bearish" and direction == "SELL":
        return "bearish_engulfing"

    # 1-bar patterns
    pin = detect_pin_bar(df)
    if pin == "bullish" and direction == "BUY":
        return "hammer"
    if pin == "bearish" and direction == "SELL":
        return "shooting_star"

    return None
