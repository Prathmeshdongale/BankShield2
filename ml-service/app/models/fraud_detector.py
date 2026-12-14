# -*- coding: utf-8 -*-
"""
fraud_detector.py -- Credit-Card Fraud Detection using the new sklearn Pipeline.

The new model is a joblib-serialised sklearn Pipeline:
    Pipeline([
        ("preprocessor", ColumnTransformer([...])),   # StandardScaler + OrdinalEncoder
        ("model",         XGBClassifier(...)),
    ])

It expects the 31 raw features from the credit_card_fraud dataset directly
(no manual pre-processing needed -- the pipeline handles everything internally).

Decision tiers:
    prob >= block_threshold  =>  is_fraud=True,  decision="BLOCK"
    prob >= flag_threshold   =>  is_fraud=False, decision="REVIEW"
    prob <  flag_threshold   =>  is_fraud=False, decision="APPROVE"
"""

import json
import os
from pathlib import Path
from typing import Optional

import joblib
import numpy as np

from app.core.config import settings
from app.core.logging import logger

try:
    import shap as _shap
    _SHAP_AVAILABLE = True
except ImportError:
    _shap = None
    _SHAP_AVAILABLE = False
    logger.warning("shap not installed - SHAP explanations unavailable")

# ── Default thresholds ────────────────────────────────────────────────────────
_DEFAULT_FLAG_THRESHOLD  = 0.45
_DEFAULT_BLOCK_THRESHOLD = 0.80

MODEL_VERSION = "xgboost-credit-card-v1.0"

# ── Feature schema (31 features matching training) ────────────────────────────
NUM_FEATURES = [
    "transaction_amount", "avg_amount_deviation_sigma", "geo_velocity_kmh",
    "geo_distance_km", "session_duration_sec", "cards_on_device_30d",
    "failed_attempts_before_success", "account_age_days", "chargeback_history_count",
]
CAT_FEATURES = [
    "transaction_amount_bin", "merchant_category", "merchant_risk_score",
    "merchant_category_vs_history", "geo_velocity_bin", "geo_distance_bin",
    "merchant_location", "country_consistency", "ip_address_type",
    "device_fingerprint_match", "session_duration_bin", "network_carrier_type",
    "cvv_match_status", "three_ds_auth_result", "tokenization_used",
    "transaction_velocity_1h", "time_of_transaction",
    "account_credential_change_recency", "card_present_cnp",
    "order_shipping_speed", "segment", "customer_type",
]
ALL_FEATURES = NUM_FEATURES + CAT_FEATURES  # 31 total

# Safe defaults for every feature (used when a field is missing in the payload)
FEATURE_DEFAULTS = {
    # Numeric
    "transaction_amount"              : 0.0,
    "avg_amount_deviation_sigma"      : 0.0,
    "geo_velocity_kmh"                : 0.0,
    "geo_distance_km"                 : 0.0,
    "session_duration_sec"            : 60.0,
    "cards_on_device_30d"             : 1,
    "failed_attempts_before_success"  : 0,
    "account_age_days"                : 365,
    "chargeback_history_count"        : 0,
    # Categorical
    "transaction_amount_bin"          : "medium",
    "merchant_category"               : "retail",
    "merchant_risk_score"             : "low_risk",
    "merchant_category_vs_history"    : "frequent_category",
    "geo_velocity_bin"                : "normal",
    "geo_distance_bin"                : "same_location",
    "merchant_location"               : "home_city",
    "country_consistency"             : "same_country",
    "ip_address_type"                 : "residential",
    "device_fingerprint_match"        : "known_device",
    "session_duration_bin"            : "normal",
    "network_carrier_type"            : "wifi",
    "cvv_match_status"                : "cvv2_match",
    "three_ds_auth_result"            : "frictionless_pass",
    "tokenization_used"               : "emv_chip_token",
    "transaction_velocity_1h"         : "within_normal",
    "time_of_transaction"             : "afternoon_12_18",
    "account_credential_change_recency": "no_recent_change",
    "card_present_cnp"                : "cnp_online",
    "order_shipping_speed"            : "standard",
    "segment"                         : "B_regular",
    "customer_type"                   : "customer_based",
}


def _load_threshold() -> float:
    """Load F2-optimised decision threshold from saved_models/ or trained_models/."""
    candidates = [
        Path(settings.MODEL_DIR) / "threshold.json",
        Path(settings.MODEL_DIR).parent / "trained_models" / "threshold.json",
    ]
    for p in candidates:
        if p.exists():
            try:
                data = json.loads(p.read_text())
                t = float(data.get("threshold", _DEFAULT_FLAG_THRESHOLD))
                logger.info(f"Loaded threshold {t:.4f} from {p}")
                return t
            except Exception as e:
                logger.warning(f"Cannot read threshold.json: {e}")
    return _DEFAULT_FLAG_THRESHOLD


def _find_pipeline_path() -> Optional[str]:
    """Find the fraud pipeline joblib in saved_models/ or trained_models/."""
    candidates = [
        Path(settings.MODEL_DIR) / "fraud_pipeline.joblib",
        Path(settings.MODEL_DIR).parent / "trained_models" / "xgboost_pipeline.joblib",
        Path(settings.MODEL_DIR) / "xgboost_fraud_model.joblib",  # legacy
    ]
    for p in candidates:
        if p.exists():
            return str(p)
    return None


class FraudDetector:
    """
    Wraps the new sklearn Pipeline (preprocessor + XGBoost) for real-time scoring.

    The pipeline accepts a pandas DataFrame or dict with the 31 credit-card
    fraud features and returns fraud probability directly.
    """

    def __init__(self):
        self.pipeline         = None
        self.flag_threshold   = _DEFAULT_FLAG_THRESHOLD
        self.block_threshold  = _DEFAULT_BLOCK_THRESHOLD
        self._explainer       = None
        self._load()

    # -- Keep .model and .preprocessor as properties for health-check compat ---
    @property
    def model(self):
        """Return the XGBoost estimator inside the pipeline (for health checks)."""
        if self.pipeline is not None:
            return self.pipeline.named_steps.get("model")
        return None

    @property
    def preprocessor(self):
        return self

    @property
    def feature_names(self):
        return ALL_FEATURES

    def _load(self):
        path = _find_pipeline_path()
        if path:
            try:
                self.pipeline = joblib.load(path)
                self.flag_threshold  = _load_threshold()
                # Block threshold: flag + 10% margin, but cap at 0.97
                self.block_threshold = min(self.flag_threshold + 0.10, 0.97)
                logger.info(
                    f"Loaded fraud pipeline from {path}  "
                    f"(flag>={self.flag_threshold:.4f}, block>={self.block_threshold:.4f})"
                )
                # Build SHAP explainer on the XGBoost estimator
                if _SHAP_AVAILABLE:
                    try:
                        xgb_model = self.pipeline.named_steps["model"]
                        self._explainer = _shap.TreeExplainer(xgb_model)
                        logger.info("SHAP TreeExplainer initialised.")
                    except Exception as e:
                        self._explainer = None
                        logger.warning(f"SHAP init failed: {e}")
            except Exception as e:
                logger.warning(f"Could not load pipeline: {e} -- using heuristic")
                self.pipeline = None
        else:
            logger.warning(
                "No fraud_pipeline.joblib found in saved_models/. "
                "Run: python notebooks/train_credit_card.py"
            )

    def _build_dataframe(self, payload: dict):
        """Convert incoming payload dict to a 1-row DataFrame with all 31 features."""
        import pandas as pd
        row = {}
        for feat in ALL_FEATURES:
            val = payload.get(feat, FEATURE_DEFAULTS.get(feat))
            row[feat] = val
        return pd.DataFrame([row])

    def predict_risk(self, data: dict) -> dict:
        """
        Score a transaction payload dict.

        Parameters
        ----------
        data : dict  -- keys from TransactionFeatures schema (all optional except amount)

        Returns
        -------
        dict:
            risk_score    float  0.0-1.0
            is_fraud      bool
            decision      "BLOCK" | "REVIEW" | "APPROVE"
            model_version str
            shap_values   list[{feature, value, shap}]
        """
        if self.pipeline is not None:
            try:
                df  = self._build_dataframe(data)
                prob = float(self.pipeline.predict_proba(df)[0][1])
                ver  = MODEL_VERSION
            except Exception as e:
                logger.warning(f"Pipeline predict failed: {e} -- using heuristic")
                prob = self._heuristic(data)
                ver  = "heuristic-fallback"
        else:
            prob = self._heuristic(data)
            ver  = "heuristic-baseline"

        is_fraud = prob >= self.block_threshold
        if prob >= self.block_threshold:
            decision = "BLOCK"
        elif prob >= self.flag_threshold:
            decision = "REVIEW"
        else:
            decision = "APPROVE"

        shap_top5 = self._compute_shap(data, prob)

        return {
            "risk_score"   : round(prob, 4),
            "is_fraud"     : is_fraud,
            "decision"     : decision,
            "model_version": ver,
            "shap_values"  : shap_top5,
        }

    def _compute_shap(self, data: dict, prob: float) -> list:
        """Return top-5 SHAP feature contributions for the fraud class."""
        if self._explainer is None or not _SHAP_AVAILABLE or self.pipeline is None:
            return []
        try:
            import pandas as pd
            df  = self._build_dataframe(data)
            prep = self.pipeline.named_steps["preprocessor"]
            X_t  = prep.transform(df)
            # X_t is a numpy array of encoded numerics — SHAP works on this
            sv = self._explainer.shap_values(X_t)
            if isinstance(sv, list):
                sv_row = np.array(sv[1][0]) if len(sv) > 1 else np.array(sv[0][0])
            else:
                sv_row = np.array(sv[0])

            # Map encoded feature indices back to original feature names
            # preprocessor column order: NUM_FEATURES first, then CAT_FEATURES
            contributions = []
            for i, name in enumerate(ALL_FEATURES):
                if i >= len(sv_row):
                    break
                raw_val = data.get(name, FEATURE_DEFAULTS.get(name))
                contributions.append({
                    "feature": name,
                    "value"  : round(float(raw_val) if isinstance(raw_val, (int, float)) else 0.0, 4),
                    "shap"   : round(float(sv_row[i]), 4),
                })
            contributions.sort(key=lambda x: abs(x["shap"]), reverse=True)
            return contributions[:5]
        except Exception as e:
            logger.warning(f"SHAP failed: {e}")
            return []

    # ── Heuristic fallback ────────────────────────────────────────────────────
    @staticmethod
    def _heuristic(data: dict) -> float:
        score = 0.03
        amt   = float(data.get("transaction_amount", data.get("amount", 0)))

        if amt > 50_000:    score += 0.20
        if amt > 200_000:   score += 0.25
        if amt > 1_000_000: score += 0.20

        # High-risk signals
        if data.get("ip_address_type") in ("tor", "vpn", "proxy"):         score += 0.25
        if data.get("three_ds_auth_result") in ("challenge_fail","bypassed"): score += 0.20
        if data.get("device_fingerprint_match") in ("spoofed","emulator"):  score += 0.20
        if data.get("country_consistency") in ("new_country","high_risk_country"): score += 0.15
        if data.get("geo_velocity_bin") == "impossible":                    score += 0.25
        if data.get("transaction_velocity_1h") in ("5x_baseline","burst_pattern"): score += 0.20
        if data.get("cvv_match_status") == "cvv2_mismatch":                 score += 0.15
        if data.get("merchant_risk_score") == "very_high_risk":             score += 0.15
        if data.get("account_credential_change_recency") == "changed_within_24h": score += 0.15
        if data.get("time_of_transaction") == "late_night_0_5":             score += 0.10
        if int(data.get("chargeback_history_count", 0)) > 2:               score += 0.15
        if int(data.get("failed_attempts_before_success", 0)) >= 3:         score += 0.15

        return round(min(max(score, 0.01), 0.99), 4)


# Module-level singleton
fraud_detector = FraudDetector()
