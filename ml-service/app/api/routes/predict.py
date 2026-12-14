# -*- coding: utf-8 -*-
"""
predict.py -- POST /predict  (core inference endpoint for new credit-card fraud model)

Accepts the 31-feature credit-card fraud schema.
Passes raw payload to FraudDetector which uses the sklearn Pipeline internally.
"""

import time
import uuid
import logging

from fastapi import APIRouter, Request, HTTPException, status

from app.schemas.transaction import TransactionFeatures
from app.schemas.prediction  import PredictionResponse, score_to_risk_level
from app.models.fraud_detector import fraud_detector

logger = logging.getLogger("bankshield-ml")
router = APIRouter()


def _build_rule_triggers(payload: dict, fraud_prob: float) -> list:
    """Human-readable fraud signals that fired -- used in PredictionResponse.rules_triggered."""
    triggers = []

    if payload.get("ip_address_type") in ("tor", "vpn", "proxy"):
        triggers.append(f"suspicious_ip:{payload['ip_address_type']}")
    if payload.get("three_ds_auth_result") in ("challenge_fail", "bypassed"):
        triggers.append(f"3ds_failed:{payload['three_ds_auth_result']}")
    if payload.get("device_fingerprint_match") in ("spoofed", "emulator"):
        triggers.append(f"device_anomaly:{payload['device_fingerprint_match']}")
    if payload.get("geo_velocity_bin") == "impossible":
        triggers.append("impossible_geo_velocity")
    if payload.get("country_consistency") in ("new_country", "high_risk_country"):
        triggers.append(f"country_risk:{payload['country_consistency']}")
    if payload.get("transaction_velocity_1h") in ("5x_baseline", "burst_pattern"):
        triggers.append(f"velocity_burst:{payload['transaction_velocity_1h']}")
    if payload.get("cvv_match_status") == "cvv2_mismatch":
        triggers.append("cvv_mismatch")
    if payload.get("merchant_risk_score") in ("high_risk", "very_high_risk"):
        triggers.append(f"high_risk_merchant:{payload['merchant_risk_score']}")
    if payload.get("account_credential_change_recency") == "changed_within_24h":
        triggers.append("credential_changed_recently")
    if payload.get("time_of_transaction") == "late_night_0_5":
        triggers.append("late_night_transaction")
    if int(payload.get("chargeback_history_count", 0)) > 2:
        triggers.append(f"chargeback_history:{payload['chargeback_history_count']}")
    if int(payload.get("failed_attempts_before_success", 0)) >= 3:
        triggers.append(f"failed_attempts:{payload['failed_attempts_before_success']}")
    if payload.get("session_duration_bin") == "bot_speed":
        triggers.append("bot_speed_session")
    if payload.get("merchant_category_vs_history") == "never_before_category":
        triggers.append("new_merchant_category")
    if fraud_prob >= 0.90:
        triggers.append("model_high_confidence_fraud")

    return triggers


@router.post(
    "/predict",
    response_model=PredictionResponse,
    summary="Fraud Risk Prediction (Credit-Card Model)",
    description=(
        "Score a transaction for fraud risk using the XGBoost credit-card fraud pipeline. "
        "Accepts 31 raw features. Returns risk score (0-100), decision (APPROVE/REVIEW/BLOCK), "
        "and top-5 SHAP feature contributions."
    ),
    status_code=status.HTTP_200_OK,
    tags=["Inference"],
)
async def predict_fraud(payload: TransactionFeatures, request: Request) -> PredictionResponse:
    request_id = str(uuid.uuid4())
    t_start    = time.perf_counter()

    # Build the dict passed to FraudDetector
    payload_dict = payload.model_dump()

    # Map legacy `amount` alias -> transaction_amount
    if payload_dict.get("transaction_amount") is None or payload_dict.get("transaction_amount") == 0:
        if payload_dict.get("amount"):
            payload_dict["transaction_amount"] = payload_dict["amount"]

    try:
        result = fraud_detector.predict_risk(payload_dict)
    except Exception as exc:
        logger.error("[predict] inference error request_id=%s error=%s",
                     request_id, str(exc), exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Inference failed -- check model availability.",
        )

    latency_ms        = (time.perf_counter() - t_start) * 1000
    fraud_probability = float(result["risk_score"])
    risk_score        = round(fraud_probability * 100, 1)
    risk_level        = score_to_risk_level(risk_score)
    prediction        = bool(result["is_fraud"])
    decision          = str(result["decision"])
    model_version     = str(result.get("model_version", "unknown"))
    shap_top5         = result.get("shap_values") or []

    rules_triggered = _build_rule_triggers(payload_dict, fraud_probability)

    feature_contributions = (
        {item["feature"]: item["shap"] for item in shap_top5}
        if shap_top5 else None
    )

    logger.info(
        "[predict] req=%s amount=%.2f fraud_prob=%.4f risk=%s decision=%s "
        "latency=%.2fms engine=%s",
        request_id,
        float(payload_dict.get("transaction_amount", 0)),
        fraud_probability, risk_level, decision, latency_ms, model_version,
    )

    return PredictionResponse(
        fraud_probability     = fraud_probability,
        risk_score            = risk_score,
        risk_level            = risk_level,
        prediction            = prediction,
        decision              = decision,
        model_version         = model_version,
        latency_ms            = round(latency_ms, 2),
        request_id            = request_id,
        rules_triggered       = rules_triggered,
        feature_contributions = feature_contributions,
        shap_values           = shap_top5,
    )
