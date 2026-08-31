"""
Resume bullet: anomaly detection via behavioral analytics.

Combines supervised-adjacent IsolationForest on anonymized V-features
with interpretable merchant/amount/velocity rules.
"""
from __future__ import annotations

from typing import Dict, List, Optional

import numpy as np
from sklearn.ensemble import IsolationForest

from . import ml_models

_ISO_FOREST = None


def apply_behavioral_rules(amount: float, merchant: Optional[str] = None, base_score: float = 0.01) -> dict:
    score = float(base_score)
    flags: List[str] = []
    merchant_l = (merchant or "").lower()

    if merchant_l and "starbucks" in merchant_l and amount > 500:
        score = max(score, 0.08)
        flags.append("high_amount_at_coffee_shop")
    if amount > 10000:
        score = max(score, 0.06)
        flags.append("very_high_amount")
    if amount < 0.1:
        score = max(score, 0.07)
        flags.append("micro_transaction_card_test")
    if merchant_l and any(term in merchant_l for term in ("unknown", "suspicious")):
        score = max(score, 0.12)
        flags.append("unknown_or_suspicious_merchant")
    if merchant_l and "uber" in merchant_l and amount > 300:
        score = max(score, 0.04)
        flags.append("high_ride_share_cost")
    if merchant_l and "whole foods" in merchant_l and (amount < 5 or amount > 500):
        score = max(score, 0.03)
        flags.append("unusual_grocery_amount")

    return {"score": min(score, 1.0), "flags": flags}


def decision_from_score(score: float) -> str:
    if score < 0.01:
        return "allow"
    if score < 0.05:
        return "challenge"
    return "block"


def _feature_row(payload: Dict[str, float]) -> np.ndarray:
    return np.array([payload.get(f"V{i}", 0.0) for i in range(1, 29)] + [payload.get("Amount", 0.0)], dtype=float)


def fit_anonymous_detector(vectors: List[Dict[str, float]]) -> Optional[IsolationForest]:
    global _ISO_FOREST
    if len(vectors) < 8:
        return None
    X = np.vstack([_feature_row(v) for v in vectors])
    model = IsolationForest(contamination=0.05, random_state=42)
    model.fit(X)
    _ISO_FOREST = model
    return model


def identify_anonymous_patterns(payload: Dict[str, float]) -> dict:
    """Flag anomalous patterns in anonymized PCA space (V1-V28)."""
    row = _feature_row(payload).reshape(1, -1)
    if _ISO_FOREST is None:
        return {"anomalous": False, "anomaly_score": 0.0, "method": "unfitted"}
    pred = int(_ISO_FOREST.predict(row)[0])
    raw = float(-_ISO_FOREST.decision_function(row)[0])
    return {
        "anomalous": pred == -1,
        "anomaly_score": raw,
        "method": "isolation_forest_pca",
    }


def score_transaction(payload: Dict[str, float], merchant: Optional[str] = None, algorithm: Optional[str] = None) -> dict:
    """ML score + behavioral overlay + anonymous-pattern flag."""
    algo = algorithm or getattr(ml_models, "_active_algorithm", "ann")
    ml_score = 0.01
    ml_result = {"algorithm": algo, "confidence": 0.5}
    try:
        if ml_models.is_ready(algo):
            ml_result = ml_models.predict_fraud(payload, algo)
            ml_score = float(ml_result["score"])
    except Exception:
        ml_score = 0.01

    behavior = apply_behavioral_rules(float(payload.get("Amount", 0.0)), merchant, ml_score)
    anonymous = identify_anonymous_patterns(payload)
    final_score = behavior["score"]
    if anonymous.get("anomalous"):
        final_score = max(final_score, 0.05)
        if "anonymous_pca_outlier" not in behavior["flags"]:
            behavior["flags"].append("anonymous_pca_outlier")

    decision = decision_from_score(final_score)
    return {
        "score": final_score,
        "ml_score": ml_score,
        "decision": decision,
        "algorithm": ml_result.get("algorithm", algo),
        "confidence": ml_result.get("confidence", 0.5),
        "behavior_flags": behavior["flags"],
        "anonymous_pattern": anonymous,
        "model_version": "v1.0",
    }
