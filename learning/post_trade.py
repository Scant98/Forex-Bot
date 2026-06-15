"""
Post-trade analysis — generates a human-readable lesson explaining WHY a trade
won or lost, and identifies which signals were most/least predictive.

For losses (SL hit), the analyzer tries to identify a root cause from these
categories:
  - RANGING MARKET  — ADX was low, trend signals unreliable
  - NEWS OVERRIDE   — High-impact news likely moved price
  - FALSE SWEEP     — Liquidity sweep turned into trend continuation against us
  - WEAK STRUCTURE  — Low confluence score, marginal setup
  - OB BROKEN       — Order block invalidated without retracing
  - TIMING          — Entered at wrong time (poor kill zone or premium/discount)
  - UNKNOWN         — Cannot determine clear cause

For wins (TP hit), the analyzer reinforces:
  - Which signal combination drove the win
  - Whether the regime was favorable
  - What score threshold proved reliable
"""
from learning.trade_journal import SIGNAL_KEYS


def _fired(trade: dict, signal: str) -> bool:
    return bool(trade.get(f"sig_{signal}", 0))


def analyse_loss(trade: dict) -> tuple[str, str]:
    """
    Identify likely cause of a losing trade.
    Returns (loss_type: str, lesson: str).
    """
    symbol    = trade.get("symbol", "?")
    direction = trade.get("direction", "?")
    score     = trade.get("confluence_score", 0)
    regime    = trade.get("regime", "normal")
    reasons   = trade.get("reasons", "")

    # ── Diagnose ──────────────────────────────────────────────────────────────

    if regime == "volatile":
        loss_type = "NEWS_OVERRIDE"
        lesson = (
            f"{symbol} {direction}: Loss in volatile/news-driven market. "
            f"Technical signals are unreliable when ATR spikes. "
            f"Lesson: Increase CONFLUENCE_MIN to 9+ during high-volatility regime."
        )

    elif regime == "ranging" and (_fired(trade, "ma_trend") or _fired(trade, "breakout")):
        loss_type = "RANGING_MARKET"
        lesson = (
            f"{symbol} {direction}: Trend signals (MA/breakout) fired in a RANGING market. "
            f"These signals produce false positives when ADX < 20. "
            f"Lesson: In ranging markets, rely on OTE + RSI + liquidity sweeps instead."
        )

    elif _fired(trade, "liquidity_sweep") and not _fired(trade, "order_block"):
        loss_type = "FALSE_SWEEP"
        lesson = (
            f"{symbol} {direction}: Liquidity sweep occurred but no order block supported the entry. "
            f"A sweep without an OB or breaker to return to becomes a trap. "
            f"Lesson: Require OB or breaker confirmation alongside sweep signals."
        )

    elif score <= 7:
        loss_type = "WEAK_CONFLUENCE"
        lesson = (
            f"{symbol} {direction}: Trade taken with low confluence score ({score}). "
            f"Low-score setups have statistically lower win rate. "
            f"Lesson: Consider raising CONFLUENCE_MIN threshold."
        )

    elif not _fired(trade, "market_structure"):
        loss_type = "COUNTER_STRUCTURE"
        lesson = (
            f"{symbol} {direction}: Traded AGAINST HTF market structure. "
            f"Counter-trend trades require the highest-quality setups to work. "
            f"Lesson: Always require market structure alignment (CHoCH minimum)."
        )

    elif _fired(trade, "order_block") and not _fired(trade, "fvg") and not _fired(trade, "breaker"):
        loss_type = "OB_INVALIDATED"
        lesson = (
            f"{symbol} {direction}: Only an order block supported the entry with no FVG or breaker. "
            f"Standalone OBs without adjacent FVG have lower probability. "
            f"Lesson: Require FVG or breaker to co-locate with OB entries."
        )

    else:
        loss_type = "UNKNOWN"
        lesson = (
            f"{symbol} {direction}: Loss with score={score} regime={regime}. "
            f"Signals fired: {reasons}. "
            f"No clear structural pattern identified — market noise or stop hunt."
        )

    return loss_type, lesson


def analyse_win(trade: dict) -> tuple[str, str]:
    """
    Reinforce what worked in a winning trade.
    Returns (win_type: str, lesson: str).
    """
    symbol    = trade.get("symbol", "?")
    direction = trade.get("direction", "?")
    score     = trade.get("confluence_score", 0)
    regime    = trade.get("regime", "normal")

    # Identify the most predictive combination
    premium_signals = [
        s for s in ["order_block", "liquidity_sweep", "market_structure", "breaker", "ote"]
        if _fired(trade, s)
    ]
    support_signals = [
        s for s in ["fvg", "divergence", "pattern", "adx", "currency_strength"]
        if _fired(trade, s)
    ]

    if _fired(trade, "liquidity_sweep") and _fired(trade, "order_block"):
        win_type = "SWEEP_PLUS_OB"
        lesson = (
            f"{symbol} {direction}: WIN — Classic liquidity sweep + order block combination. "
            f"Score={score} regime={regime}. "
            f"This setup type is highly reliable — prioritise it."
        )
    elif _fired(trade, "ote") and _fired(trade, "order_block"):
        win_type = "OTE_PLUS_OB"
        lesson = (
            f"{symbol} {direction}: WIN — OTE zone entry at order block. "
            f"ICT fibonacci confluence with SMC zone. Score={score}."
        )
    elif score >= 10:
        win_type = "HIGH_CONFLUENCE"
        lesson = (
            f"{symbol} {direction}: WIN — High confluence setup (score={score}). "
            f"Regime={regime}. Premium signals: {premium_signals}. "
            f"High-score setups are outperforming — trust them."
        )
    else:
        win_type = "STANDARD_WIN"
        lesson = (
            f"{symbol} {direction}: WIN — Score={score} regime={regime}. "
            f"Signals: {premium_signals + support_signals}."
        )

    return win_type, lesson


def analyse_trade(trade: dict) -> tuple[str, str]:
    """Dispatch to loss or win analyser based on outcome."""
    outcome = trade.get("outcome", "")
    if outcome == "SL":
        return analyse_loss(trade)
    elif outcome == "TP":
        return analyse_win(trade)
    else:
        return "TIMEOUT", f"{trade.get('symbol')} {trade.get('direction')}: Trade timed out."
