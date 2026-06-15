"""
Signal weight calculator using Wilson Score Confidence Intervals.

Why Wilson Score (not simple win rate)?
  - A signal with 5 trades and 4 wins (80%) is NOT more reliable than one with
    100 trades and 65 wins (65%). The 80% is mostly noise.
  - Wilson Score gives the LOWER BOUND of the true win rate at 95% confidence.
  - This means: we only raise a signal's weight when we're statistically SURE
    it's outperforming, and only lower it when we're sure it's underperforming.
  - With < MIN_SAMPLES trades, weight stays at 1.0 (no adjustment yet).

Weight mapping:
  Wilson lower bound → weight multiplier
  ≥ 0.65  (very reliable)  → 1.5   (+50%)
  ≥ 0.55  (reliable)       → 1.2   (+20%)
  ≥ 0.45  (near baseline)  → 1.0   (no change)
  ≥ 0.35  (weak)           → 0.7   (-30%)
  <  0.35  (unreliable)    → 0.4   (-60%)

Weights are capped at [0.3, 2.0] to prevent runaway adjustments.
"""
from math import sqrt
from learning.trade_journal import SIGNAL_KEYS

MIN_SAMPLES = 15      # don't adjust until we have this many trades for a signal
WEIGHT_FLOOR  = 0.3
WEIGHT_CEILING = 2.0


def wilson_lower_bound(wins: int, n: int, z: float = 1.645) -> float:
    """
    Wilson score lower bound at ~95% confidence (z=1.645).
    Returns 0.5 (neutral) if n < MIN_SAMPLES.
    """
    if n < MIN_SAMPLES:
        return 0.5
    p = wins / n
    denom = 1 + z * z / n
    centre = p + z * z / (2 * n)
    spread = z * sqrt((p * (1 - p) + z * z / (4 * n)) / n)
    return (centre - spread) / denom


def _lower_bound_to_weight(lb: float) -> float:
    if   lb >= 0.65: return 1.5
    elif lb >= 0.55: return 1.2
    elif lb >= 0.45: return 1.0
    elif lb >= 0.35: return 0.7
    else:            return 0.4


def calculate_weights(signal_performance: dict) -> dict[str, float]:
    """
    Given signal_performance from the journal, return a weight multiplier for
    each signal. Signals not yet in the journal default to 1.0.
    """
    weights = {k: 1.0 for k in SIGNAL_KEYS}

    for signal, perf in signal_performance.items():
        if signal not in weights:
            continue
        n    = perf.get("total_trades", 0)
        wins = perf.get("wins", 0)
        lb   = wilson_lower_bound(wins, n)
        w    = _lower_bound_to_weight(lb)
        weights[signal] = max(WEIGHT_FLOOR, min(WEIGHT_CEILING, w))

    return weights


def format_weight_report(weights: dict[str, float], signal_performance: dict) -> str:
    lines = ["Signal Weight Report:"]
    for sig in SIGNAL_KEYS:
        perf = signal_performance.get(sig, {})
        n    = perf.get("total_trades", 0)
        wins = perf.get("wins", 0)
        wr   = wins / n if n > 0 else 0.0
        w    = weights.get(sig, 1.0)
        flag = " ← adjusted" if w != 1.0 else ""
        lines.append(
            f"  {sig:<22} weight={w:.2f}  n={n:>3}  wr={wr:.0%}{flag}"
        )
    return "\n".join(lines)
