"""
ML Trade Predictor.

Trains a logistic regression classifier on closed trade history to predict
win probability for a candidate setup. Used as a final gate in analyse_symbol:
if the model's predicted win probability is below WIN_PROB_THRESHOLD the trade
is skipped, even when the confluence score passed.

Design for small dataset:
  - LogisticRegression C=0.1 (heavy L2): resists memorising <100 trades
  - class_weight='balanced': corrects for more SL than TP outcomes
  - Only activates when MIN_SAMPLES closed trades are available
  - Retrains every learning cycle (after new trade closes)
  - Model + scaler persisted to data/ml_model.pkl across restarts
"""

import pickle
import numpy as np
from pathlib import Path
from utils.logger import logger

MODEL_PATH         = Path(__file__).parent.parent / "data" / "ml_model.pkl"
MIN_SAMPLES        = 20    # minimum TP/SL trades before model activates
WIN_PROB_THRESHOLD = 0.40  # veto if predicted win probability is below this

REGIMES = ["trending", "ranging", "volatile", "normal"]
SYMBOLS = [
    "EURUSD.ecn", "GBPUSD.ecn", "USDJPY.ecn", "AUDUSD.ecn",
    "USDCAD.ecn", "XAUUSD.ecn", "BTCUSD.ecn", "GBPJPY.ecn", "XAGUSD.ecn",
]
SIGNAL_KEYS = [
    "market_structure", "mtf_bos", "order_block", "fvg", "breaker",
    "liquidity_sweep", "rsi", "ma_trend", "breakout", "divergence",
    "adx", "supertrend", "ote", "pattern", "currency_strength",
    "news_sentiment", "vwap", "ema_ribbon", "volume_spike",
]


def _feature_vector(
    symbol: str,
    direction: str,
    regime: str,
    score: float,
    signals_fired: dict,
) -> np.ndarray:
    feats = [score, 1.0 if direction == "BUY" else 0.0]
    for r in REGIMES:
        feats.append(1.0 if regime == r else 0.0)
    sym_key = symbol if symbol.endswith(".ecn") else symbol + ".ecn"
    for s in SYMBOLS:
        feats.append(1.0 if sym_key == s else 0.0)
    for sig in SIGNAL_KEYS:
        feats.append(float(signals_fired.get(sig, 0)))
    return np.array(feats, dtype=np.float32)


def _feature_vector_from_row(row: dict) -> np.ndarray:
    signals = {sig: row.get(f"sig_{sig}", 0) for sig in SIGNAL_KEYS}
    return _feature_vector(
        symbol=row.get("symbol", ""),
        direction=row.get("direction", "BUY"),
        regime=row.get("regime", "normal"),
        score=float(row.get("confluence_score") or 0),
        signals_fired=signals,
    )


class MLPredictor:
    def __init__(self):
        self._model    = None
        self._scaler   = None
        self._n_samples = 0
        self._active   = False
        self._load()

    # ── Public interface ──────────────────────────────────────────────────────

    def retrain(self) -> bool:
        """
        Reload all closed trades and retrain the classifier.
        Returns True if the model was trained successfully.
        """
        try:
            from sklearn.linear_model import LogisticRegression
            from sklearn.preprocessing import StandardScaler
        except ImportError:
            logger.warning("[ML] scikit-learn not installed — ML predictor disabled")
            return False

        from learning.trade_journal import get_recent_trades

        trades = [
            t for t in get_recent_trades(n=5000)
            if t.get("outcome") in ("TP", "SL")
        ]

        if len(trades) < MIN_SAMPLES:
            logger.debug(f"[ML] {len(trades)} trades — need {MIN_SAMPLES} to activate")
            self._active = False
            return False

        X = np.array([_feature_vector_from_row(t) for t in trades])
        y = np.array([1 if t["outcome"] == "TP" else 0 for t in trades])

        scaler = StandardScaler()
        X_scaled = X.copy()
        X_scaled[:, 0] = scaler.fit_transform(X[:, [0]]).ravel()

        model = LogisticRegression(
            C=0.1,
            class_weight="balanced",
            max_iter=500,
            random_state=42,
        )
        model.fit(X_scaled, y)

        self._model    = model
        self._scaler   = scaler
        self._n_samples = len(trades)
        self._active   = True

        logger.info(
            f"[ML] Retrained on {len(trades)} trades "
            f"(win rate {y.mean():.1%}) — predictor active"
        )
        self._log_top_features(model)
        self._save()
        return True

    def predict_win_prob(
        self,
        symbol: str,
        direction: str,
        regime: str,
        score: float,
        signals_fired: dict,
    ) -> float:
        """
        Return predicted win probability in [0, 1].
        Returns 1.0 (pass-through) when the model is not yet active.
        """
        if not self._active or self._model is None:
            return 1.0
        x = _feature_vector(symbol, direction, regime, score, signals_fired)
        x_scaled = x.copy()
        x_scaled[0] = float(self._scaler.transform([[x[0]]])[0][0])
        prob = self._model.predict_proba(x_scaled.reshape(1, -1))[0][1]
        return float(prob)

    def should_trade(
        self,
        symbol: str,
        direction: str,
        regime: str,
        score: float,
        signals_fired: dict,
    ) -> tuple[bool, float]:
        """
        Returns (allow, win_prob).
        allow is True when the model is inactive OR win_prob >= WIN_PROB_THRESHOLD.
        """
        prob = self.predict_win_prob(symbol, direction, regime, score, signals_fired)
        return prob >= WIN_PROB_THRESHOLD, prob

    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def n_samples(self) -> int:
        return self._n_samples

    # ── Internal ──────────────────────────────────────────────────────────────

    def _log_top_features(self, model) -> None:
        feature_names = (
            ["score", "direction_buy"]
            + [f"regime_{r}" for r in REGIMES]
            + [f"sym_{s.split('.')[0]}" for s in SYMBOLS]
            + [f"sig_{k}" for k in SIGNAL_KEYS]
        )
        coefs = model.coef_[0]
        top = sorted(zip(feature_names, coefs), key=lambda x: abs(x[1]), reverse=True)[:5]
        logger.info(f"[ML] Top features: { {n: round(c,3) for n,c in top} }")

    def _save(self) -> None:
        MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(MODEL_PATH, "wb") as f:
            pickle.dump({
                "model":   self._model,
                "scaler":  self._scaler,
                "n":       self._n_samples,
            }, f)

    def _load(self) -> None:
        if not MODEL_PATH.exists():
            return
        try:
            with open(MODEL_PATH, "rb") as f:
                data = pickle.load(f)
            self._model    = data["model"]
            self._scaler   = data["scaler"]
            self._n_samples = data.get("n", 0)
            self._active   = True
            logger.info(f"[ML] Loaded saved model (trained on {self._n_samples} trades)")
        except Exception as e:
            logger.warning(f"[ML] Failed to load saved model: {e}")


# ── Module-level singleton ────────────────────────────────────────────────────

_predictor: MLPredictor | None = None


def get_predictor() -> MLPredictor:
    global _predictor
    if _predictor is None:
        _predictor = MLPredictor()
    return _predictor


def retrain_predictor() -> bool:
    return get_predictor().retrain()
