"""
RSI and MACD divergence detection.

Regular divergence signals potential reversals:
  - Bullish: price makes lower low, RSI makes higher low  → likely reversal up
  - Bearish: price makes higher high, RSI makes lower high → likely reversal down

Hidden divergence signals trend continuation:
  - Hidden Bullish: price makes higher low, RSI makes lower low → trend continues up
  - Hidden Bearish: price makes lower high, RSI makes higher high → trend continues down
"""
import numpy as np
import pandas as pd


def _local_extrema(series: np.ndarray, order: int = 3) -> tuple[np.ndarray, np.ndarray]:
    """
    Pure-numpy local extrema detection — no scipy dependency.
    A point i is a local maximum if it is >= all points within [i-order, i+order].
    """
    n = len(series)
    maxima, minima = [], []
    for i in range(order, n - order):
        window = series[i - order: i + order + 1]
        if series[i] >= window.max():
            maxima.append(i)
        if series[i] <= window.min():
            minima.append(i)
    return np.array(maxima), np.array(minima)


def detect_rsi_divergence(df: pd.DataFrame, lookback: int = 40) -> str | None:
    """
    Detect regular RSI divergence on the last `lookback` bars.

    Returns: 'bullish', 'bearish', or None
    """
    if "rsi" not in df.columns or len(df) < lookback:
        return None

    window = df.tail(lookback)
    prices = window["close"].values
    rsi    = window["rsi"].values

    order = 3
    price_maxima, price_minima = _local_extrema(prices, order)
    rsi_maxima,   rsi_minima   = _local_extrema(rsi,    order)

    # Bearish divergence: last two price highs HH, last two RSI highs LH
    if len(price_maxima) >= 2 and len(rsi_maxima) >= 2:
        p1, p2 = price_maxima[-2], price_maxima[-1]
        r1, r2 = rsi_maxima[-2],   rsi_maxima[-1]
        if prices[p2] > prices[p1] and rsi[r2] < rsi[r1]:
            return "bearish"

    # Bullish divergence: last two price lows LL, last two RSI lows HL
    if len(price_minima) >= 2 and len(rsi_minima) >= 2:
        p1, p2 = price_minima[-2], price_minima[-1]
        r1, r2 = rsi_minima[-2],   rsi_minima[-1]
        if prices[p2] < prices[p1] and rsi[r2] > rsi[r1]:
            return "bullish"

    return None


def detect_macd_divergence(df: pd.DataFrame, lookback: int = 40) -> str | None:
    """
    Detect divergence between price and MACD histogram.
    Expects df to have 'MACDh_12_26_9' column (added by pandas-ta).
    Falls back gracefully if column absent.
    """
    hist_col = next((c for c in df.columns if c.startswith("MACDh")), None)
    if hist_col is None or len(df) < lookback:
        return None

    window = df.tail(lookback)
    prices = window["close"].values
    hist   = window[hist_col].values

    if np.isnan(hist).any():
        return None

    order = 3
    price_maxima, price_minima = _local_extrema(prices, order)
    hist_maxima,  hist_minima  = _local_extrema(hist,   order)

    if len(price_maxima) >= 2 and len(hist_maxima) >= 2:
        p1, p2 = price_maxima[-2], price_maxima[-1]
        h1, h2 = hist_maxima[-2],  hist_maxima[-1]
        if prices[p2] > prices[p1] and hist[h2] < hist[h1]:
            return "bearish"

    if len(price_minima) >= 2 and len(hist_minima) >= 2:
        p1, p2 = price_minima[-2], price_minima[-1]
        h1, h2 = hist_minima[-2],  hist_minima[-1]
        if prices[p2] < prices[p1] and hist[h2] > hist[h1]:
            return "bullish"

    return None


def has_divergence(df: pd.DataFrame, direction: str) -> tuple[bool, str]:
    """
    Check if any divergence type supports the given trade direction.
    Returns (found: bool, source: str).
    """
    rsi_div  = detect_rsi_divergence(df)
    macd_div = detect_macd_divergence(df)

    for div, source in [(rsi_div, "RSI"), (macd_div, "MACD")]:
        if div and div == direction.lower()[:7]:  # 'bullish' / 'bearish'
            return True, source
        # 'bullish' for BUY, 'bearish' for SELL
        if direction == "BUY"  and div == "bullish":
            return True, source
        if direction == "SELL" and div == "bearish":
            return True, source

    return False, ""
