"""
Market Regime Detector.

Regime matters because the same signals have very different reliability depending
on whether the market is trending, ranging, or experiencing unusual volatility.

Regimes:
  trending   — ADX > 25, consistent directional structure
  ranging    — ADX < 20, price oscillating between levels
  volatile   — ATR in top 20th percentile (news/event spikes)
  normal     — default when none of the above is definitive

Per-regime signal multipliers allow the adaptive system to, for example,
trust MA crossovers less in ranging markets and RSI more in ranging markets.

The regime is detected from MTF (H1) data which is always available.
"""
import numpy as np
import pandas as pd

REGIME_SIGNAL_MULTS: dict[str, dict[str, float]] = {
    "trending": {
        "ma_trend":         1.3,
        "breakout":         1.3,
        "supertrend":       1.3,
        "market_structure": 1.2,
        "adx":              1.2,
        "divergence":       0.7,   # divergence less reliable in strong trends
        "rsi":              0.8,
        "ote":              1.1,   # OTE still useful for pullback entries
    },
    "ranging": {
        "rsi":              1.4,
        "ote":              1.5,   # buy discount / sell premium is king in ranges
        "liquidity_sweep":  1.3,   # equal high/low sweeps are very reliable in ranges
        "pattern":          1.2,
        "ma_trend":         0.5,   # MA signals unreliable in ranges
        "breakout":         0.4,   # false breakouts common in ranges
        "supertrend":       0.6,
        "adx":              0.7,
    },
    "volatile": {
        # Technicals are unreliable when news/ATR is driving price
        "market_structure": 0.6,
        "order_block":      0.6,
        "fvg":              0.6,
        "liquidity_sweep":  0.6,
        "breaker":          0.6,
        "ma_trend":         0.4,   # MA crossovers lag badly in news spikes
        "breakout":         0.3,   # range breakouts are often false in volatile markets
        "rsi":              0.5,   # momentum RSI unreliable when ATR spikes
        "supertrend":       0.4,   # trend-following fails in choppy news moves
        "adx":              0.5,
        "divergence":       0.5,
        "news_sentiment":   1.5,   # news IS the driver — weight it higher
    },
    "normal": {},  # all 1.0
}

# Regime-specific CONFLUENCE_MIN adjustments
REGIME_CONFLUENCE_DELTA: dict[str, int] = {
    "trending":  0,
    "ranging":   1,   # be more selective in ranges
    "volatile":  2,   # be very selective in high volatility
    "normal":    0,
}

# Regime-specific position size multipliers
REGIME_SIZE_MULT: dict[str, float] = {
    "trending": 1.0,
    "ranging":  0.8,
    "volatile": 0.5,
    "normal":   1.0,
}


def detect_regime(mtf_df: pd.DataFrame, symbol: str | None = None) -> str:
    """
    Detect market regime from MTF (H1) OHLCV data.
    Uses ADX and ATR percentile.
    Returns one of: 'trending', 'ranging', 'volatile', 'normal'

    When USE_HISTORICAL_BASELINES is on and a long-run ATR baseline exists
    for `symbol` (see backtesting/build_baselines.py), the 80th-percentile
    volatility threshold is raised to the greater of the in-window value and
    the 5yr baseline — never lowered — making "volatile" classification more
    conservative, never looser, and falling back to current behavior exactly
    if the flag is off or no baseline exists for this symbol.
    """
    if len(mtf_df) < 30:
        return "normal"

    # ── ATR percentile (volatility check) ────────────────────────────────────
    try:
        hl  = mtf_df["high"] - mtf_df["low"]
        hpc = (mtf_df["high"] - mtf_df["close"].shift()).abs()
        lpc = (mtf_df["low"]  - mtf_df["close"].shift()).abs()
        tr  = pd.concat([hl, hpc, lpc], axis=1).max(axis=1)
        atr = tr.ewm(span=14, adjust=False).mean()
        current_atr = atr.iloc[-1]
        atr_80th    = atr.quantile(0.80)

        from config.settings import USE_HISTORICAL_BASELINES
        if USE_HISTORICAL_BASELINES and symbol:
            from learning.historical_baselines import get_atr_percentile_threshold
            baseline_p80 = get_atr_percentile_threshold(symbol, "p80")
            if baseline_p80 is not None:
                atr_80th = max(atr_80th, baseline_p80)
        if current_atr > atr_80th:
            return "volatile"
    except Exception:
        pass

    # ── ADX check (trend vs range) ────────────────────────────────────────────
    try:
        adx_col = next((c for c in mtf_df.columns if c.startswith("ADX_")), None)
        if adx_col:
            adx_val = mtf_df[adx_col].iloc[-1]
            if not pd.isna(adx_val):
                if adx_val > 25:
                    return "trending"
                if adx_val < 20:
                    return "ranging"
    except Exception:
        pass

    # ── Fallback: swing structure ─────────────────────────────────────────────
    try:
        closes = mtf_df["close"].values[-20:]
        highs  = [closes[i] for i in range(1, len(closes) - 1)
                  if closes[i] > closes[i - 1] and closes[i] > closes[i + 1]]
        lows   = [closes[i] for i in range(1, len(closes) - 1)
                  if closes[i] < closes[i - 1] and closes[i] < closes[i + 1]]
        if len(highs) >= 2 and len(lows) >= 2:
            if highs[-1] > highs[-2] and lows[-1] > lows[-2]:
                return "trending"
            if highs[-1] < highs[-2] and lows[-1] < lows[-2]:
                return "trending"
            if abs(highs[-1] - highs[-2]) / max(highs[-2], 1e-10) < 0.005:
                return "ranging"
    except Exception:
        pass

    return "normal"


def get_signal_mults(regime: str) -> dict[str, float]:
    """Return regime-specific multipliers for each signal (default 1.0)."""
    base = {k: 1.0 for k in [
        "market_structure", "mtf_bos", "order_block", "fvg", "breaker",
        "liquidity_sweep", "rsi", "ma_trend", "breakout", "divergence",
        "adx", "supertrend", "ote", "pattern", "currency_strength", "news_sentiment",
    ]}
    base.update(REGIME_SIGNAL_MULTS.get(regime, {}))
    return base
