"""
Adaptive Configuration Manager.

Combines base settings + learned signal weights + regime adjustments into a
single runtime config object the confluence engine reads each cycle.

The learned state is persisted to data/adaptive_config.json so it survives
restarts. On first run the file is created with all defaults.

Key behaviors:
  - Signal weights updated by Wilson CI tracker
  - CONFLUENCE_MIN raised automatically if overall win rate drops
  - Position size reduced on consecutive loss streaks
  - Every adjustment is logged with its reason
"""
import json
from datetime import datetime, timezone
from pathlib import Path
from utils.logger import logger
from config.settings import CONFLUENCE_MIN as BASE_CONFLUENCE_MIN
from learning.signal_tracker import calculate_weights, format_weight_report
from learning.regime_detector import (
    REGIME_CONFLUENCE_DELTA, REGIME_SIZE_MULT, get_signal_mults
)

CONFIG_PATH = Path(__file__).parent.parent / "data" / "adaptive_config.json"

# Win rate thresholds for auto-adjusting CONFLUENCE_MIN
_WR_THRESHOLDS = [
    (0.60, 0),   # win rate ≥ 60% → no change
    (0.50, 0),   # win rate ≥ 50% → no change
    (0.45, 1),   # win rate ≥ 45% → +1
    (0.40, 2),   # win rate ≥ 40% → +2
    (0.00, 3),   # win rate < 40%  → +3 (something is very wrong)
]

# Consecutive loss thresholds for position size reduction
_LOSS_STREAK_SIZE = {3: 0.5, 5: 0.25}   # streak → size multiplier
PAUSE_AFTER_LOSSES = 5                    # pause new trades after this many consecutive SLs


class AdaptiveConfig:
    def __init__(self):
        self._data = self._load()

    # ── Public interface ──────────────────────────────────────────────────────

    def get_effective_score(self, signal: str, base_score: float, regime: str) -> float:
        """
        Returns the effective score for a signal after applying:
          1. Learned weight (Wilson CI from trade history)
          2. Regime multiplier (e.g. MA weight down in ranging market)
        """
        journal_w = self._data["signal_weights"].get(signal, 1.0)
        regime_w  = get_signal_mults(regime).get(signal, 1.0)
        return base_score * journal_w * regime_w

    def get_confluence_min(self, regime: str, overall_win_rate: float) -> float:
        """Dynamic CONFLUENCE_MIN = base + regime delta + win-rate delta."""
        regime_delta = REGIME_CONFLUENCE_DELTA.get(regime, 0)
        wr_delta     = next(d for wr, d in _WR_THRESHOLDS if overall_win_rate >= wr)
        return BASE_CONFLUENCE_MIN + regime_delta + wr_delta

    def get_scalping_confluence_min(self, overall_win_rate: float) -> float:
        """Dynamic scalping CONFLUENCE_MIN = SCALPING base + same win-rate delta as normal mode."""
        from config.settings import SCALPING_CONFLUENCE_MIN
        wr_delta = next(d for wr, d in _WR_THRESHOLDS if overall_win_rate >= wr)
        return float(SCALPING_CONFLUENCE_MIN + wr_delta)

    def get_size_multiplier(self, regime: str, consecutive_losses: int) -> float:
        """Position size multiplier based on regime and loss streak."""
        regime_mult  = REGIME_SIZE_MULT.get(regime, 1.0)
        streak_mult  = next(
            (v for k, v in sorted(_LOSS_STREAK_SIZE.items(), reverse=True)
             if consecutive_losses >= k),
            1.0,
        )
        return regime_mult * streak_mult

    def is_paused(self, consecutive_losses: int) -> bool:
        return consecutive_losses >= PAUSE_AFTER_LOSSES

    def update(self, signal_performance: dict, overall_stats: dict) -> None:
        """Recalculate weights from latest journal data and save."""
        new_weights = calculate_weights(signal_performance)
        old_weights = self._data["signal_weights"]

        changed = []
        for sig, new_w in new_weights.items():
            old_w = old_weights.get(sig, 1.0)
            if abs(new_w - old_w) > 0.05:
                changed.append(f"{sig}: {old_w:.2f}→{new_w:.2f}")

        self._data["signal_weights"] = new_weights
        self._data["total_trades"]   = overall_stats.get("total", 0)
        self._data["overall_win_rate"] = overall_stats.get("win_rate", 0.5)
        self._data["last_updated"]   = datetime.now(timezone.utc).isoformat()

        if changed:
            logger.info(f"[LEARN] Weight updates: {', '.join(changed)}")

        self._save()

    def add_lesson(self, lesson: str) -> None:
        lessons = self._data.setdefault("recent_lessons", [])
        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
        lessons.insert(0, f"{timestamp} — {lesson}")
        self._data["recent_lessons"] = lessons[:20]  # keep last 20
        self._save()

    def print_status(self) -> None:
        d = self._data
        logger.info(
            f"[ADAPTIVE] trades={d['total_trades']} "
            f"win_rate={d['overall_win_rate']:.1%} "
            f"last_updated={d.get('last_updated','never')}"
        )
        sp = d.get("signal_weights", {})
        adjusted = [(k, v) for k, v in sp.items() if abs(v - 1.0) > 0.05]
        if adjusted:
            logger.info(f"[ADAPTIVE] Adjusted signals: { {k: round(v,2) for k,v in adjusted} }")

    # ── Persistence ───────────────────────────────────────────────────────────

    def _load(self) -> dict:
        if CONFIG_PATH.exists():
            try:
                with open(CONFIG_PATH) as f:
                    data = json.load(f)
                logger.info(f"[ADAPTIVE] Loaded config: {data['total_trades']} trades in history")
                return data
            except Exception as e:
                logger.warning(f"[ADAPTIVE] Config load failed ({e}), using defaults")
        return self._defaults()

    def _save(self) -> None:
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(CONFIG_PATH, "w") as f:
            json.dump(self._data, f, indent=2)

    @staticmethod
    def _defaults() -> dict:
        from learning.trade_journal import SIGNAL_KEYS
        return {
            "version":          1,
            "total_trades":     0,
            "overall_win_rate": 0.5,
            "signal_weights":   {k: 1.0 for k in SIGNAL_KEYS},
            "recent_lessons":   [],
            "last_updated":     None,
        }
