"""
Currency Strength Meter.

Measures relative strength of each major currency using percentage change
across all available pairs. The strongest currency vs. weakest gives highest-
probability directional bias.

Method:
  For each pair, calculate % change over `period` bars.
  Attribute that change to the base and quote currencies (with opposite signs).
  Normalise by number of observations per currency.

Example:
  EURUSD +0.4%  → EUR += 0.4, USD -= 0.4
  GBPUSD -0.2%  → GBP -= 0.2, USD += 0.2
  USDJPY +0.5%  → USD += 0.5, JPY -= 0.5
  → USD is strongest, JPY weakest → USDJPY bias is long USD
"""
import pandas as pd
from utils.logger import logger

# Base and quote for each symbol we trade
_PAIR_CURRENCIES = {
    "EURUSD": ("EUR", "USD"),
    "GBPUSD": ("GBP", "USD"),
    "USDJPY": ("USD", "JPY"),
    "AUDUSD": ("AUD", "USD"),
    "USDCAD": ("USD", "CAD"),
    "NZDUSD": ("NZD", "USD"),
    "USDCHF": ("USD", "CHF"),
    "GBPJPY":    ("GBP", "JPY"),
    "GBPJPY.ecn": ("GBP", "JPY"),
    # XAUUSD, XAGUSD excluded — commodities, not currencies
}


def calculate_strength(candles: dict[str, pd.DataFrame], period: int = 14) -> dict[str, float]:
    """
    Args:
        candles: {symbol: DataFrame with 'close' column} for as many pairs as available.
        period:  Number of bars to measure change over.

    Returns:
        {currency: strength_score} — positive = strong, negative = weak.
    """
    scores: dict[str, list[float]] = {}

    for symbol, df in candles.items():
        mapping = _PAIR_CURRENCIES.get(symbol)
        if mapping is None or len(df) < period + 1:
            continue

        base, quote = mapping
        pct_change = (df["close"].iloc[-1] - df["close"].iloc[-period]) / df["close"].iloc[-period] * 100

        scores.setdefault(base,  []).append( pct_change)
        scores.setdefault(quote, []).append(-pct_change)

    strength = {cur: sum(vals) / len(vals) for cur, vals in scores.items() if vals}
    logger.debug(f"Currency strength: { {k: round(v, 3) for k, v in sorted(strength.items(), key=lambda x: -x[1])} }")
    return strength


def get_pair_bias(symbol: str, strength: dict[str, float]) -> str | None:
    """
    Returns 'BUY', 'SELL', or None based on currency strength for the given pair.
    BUY  = base currency is stronger than quote.
    SELL = quote currency is stronger than base.
    Returns None if data unavailable or difference is below threshold.
    """
    mapping = _PAIR_CURRENCIES.get(symbol)
    if mapping is None:
        return None

    base, quote = mapping
    base_str  = strength.get(base)
    quote_str = strength.get(quote)

    if base_str is None or quote_str is None:
        return None

    diff = base_str - quote_str
    if abs(diff) < 0.05:  # too close to call
        return None

    return "BUY" if diff > 0 else "SELL"


def strength_aligns(symbol: str, direction: str, strength: dict[str, float]) -> bool:
    """True if currency strength supports the trade direction."""
    bias = get_pair_bias(symbol, strength)
    return bias == direction
