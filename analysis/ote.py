"""
ICT Optimal Trade Entry (OTE) and Premium/Discount zone detection.

Core concept:
  - Draw Fibonacci from the most recent significant swing low → swing high (bullish context)
    or swing high → swing low (bearish context).
  - The 50% level (equilibrium) divides price into Premium (above) and Discount (below).
  - Discount = buy zone; Premium = sell zone.
  - OTE zone: 62%–78.6% retracement = highest-probability institutional entry.
"""
import pandas as pd
import numpy as np
from config.settings import OTE_FIBO_LOW, OTE_FIBO_HIGH, EQUILIBRIUM, SWING_LOOKBACK
from analysis.market_structure import find_swings


def _recent_swing_pair(df: pd.DataFrame) -> tuple[float, float, str] | None:
    """
    Returns (swing_low, swing_high, 'bullish'|'bearish') for the most recent
    significant swing pair in the data.

    The ordering matters:
      - If the swing_low came AFTER the swing_high → price just swept low → bullish bias
      - If the swing_high came AFTER the swing_low → price just swept high → bearish bias
    """
    df_swings = find_swings(df, SWING_LOOKBACK)

    highs = df_swings[df_swings["swing_high"]]["high"]
    lows  = df_swings[df_swings["swing_low"]]["low"]

    if highs.empty or lows.empty:
        return None

    last_high_ts = highs.index[-1]
    last_low_ts  = lows.index[-1]
    last_high_val = highs.iloc[-1]
    last_low_val  = lows.iloc[-1]

    if last_low_ts > last_high_ts:
        # Most recent significant move was downward; price swept liquidity below
        # → bullish reversal context: fib from prior high down to this low
        prior_high = highs.iloc[-1] if len(highs) >= 1 else last_high_val
        return last_low_val, prior_high, "bullish"
    else:
        # Most recent significant move was upward; price swept liquidity above
        # → bearish reversal context: fib from prior low up to this high
        prior_low = lows.iloc[-1] if len(lows) >= 1 else last_low_val
        return prior_low, last_high_val, "bearish"


def get_fib_levels(swing_low: float, swing_high: float) -> dict:
    diff = swing_high - swing_low
    return {
        "0.0":   swing_high,
        "0.236": swing_high - 0.236 * diff,
        "0.382": swing_high - 0.382 * diff,
        "0.5":   swing_high - 0.5   * diff,  # equilibrium
        "0.618": swing_high - 0.618 * diff,  # golden ratio
        "0.65":  swing_high - 0.65  * diff,
        "0.705": swing_high - 0.705 * diff,
        "0.786": swing_high - 0.786 * diff,  # OTE upper bound
        "1.0":   swing_low,
    }


def analyse_ote(df: pd.DataFrame, direction: str) -> dict:
    """
    Evaluate whether current price is in a favorable Fibonacci zone for the
    given trade direction.

    Returns:
        in_discount     — price below 50% fib (favors BUY)
        in_premium      — price above 50% fib (favors SELL)
        in_ote          — price between 62%–78.6% retracement (highest-prob entry)
        equilibrium     — the 50% price level
        ote_low/ote_high— the OTE zone price boundaries
        swing_low/high  — the swing used for the calculation
        context         — 'bullish' or 'bearish' swing context detected
    """
    result = {
        "in_discount": False,
        "in_premium":  False,
        "in_ote":      False,
        "equilibrium": None,
        "ote_low":     None,
        "ote_high":    None,
        "context":     None,
    }

    pair = _recent_swing_pair(df)
    if pair is None:
        return result

    swing_low, swing_high, context = pair
    if swing_high <= swing_low:
        return result

    fibs   = get_fib_levels(swing_low, swing_high)
    price  = df["close"].iloc[-1]
    eq     = fibs["0.5"]

    # OTE zone for BUY: price retraced into 62–78.6% from the HIGH back toward the LOW
    ote_buy_low  = fibs["0.786"]
    ote_buy_high = fibs["0.618"]
    # OTE zone for SELL: price bounced into 62–78.6% from the LOW back toward the HIGH
    ote_sell_low  = fibs["0.618"]
    ote_sell_high = fibs["0.786"]

    result["equilibrium"] = eq
    result["context"]     = context

    if direction == "BUY":
        result["in_discount"] = price < eq
        result["in_premium"]  = price > eq
        result["ote_low"]     = ote_buy_low
        result["ote_high"]    = ote_buy_high
        result["in_ote"]      = ote_buy_low <= price <= ote_buy_high
    else:
        result["in_discount"] = price < eq
        result["in_premium"]  = price > eq
        result["ote_low"]     = ote_sell_low
        result["ote_high"]    = ote_sell_high
        # For SELL the OTE is the same range but we're in premium (above eq)
        result["in_ote"]      = ote_sell_low <= price <= ote_sell_high and price > eq

    return result


def in_favorable_zone(df: pd.DataFrame, direction: str) -> tuple[bool, bool, dict]:
    """
    Convenience wrapper. Returns (in_right_zone, in_ote, full_result).
    in_right_zone: discount for BUY, premium for SELL.
    """
    r = analyse_ote(df, direction)
    in_right_zone = r["in_discount"] if direction == "BUY" else r["in_premium"]
    return in_right_zone, r["in_ote"], r
