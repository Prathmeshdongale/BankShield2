# -*- coding: utf-8 -*-
"""
transaction.py -- Pydantic schema for POST /predict.

Accepts the 31 credit-card fraud features from the new XGBoost pipeline.
All fields are optional except transaction_amount; safe defaults are applied.
"""

from pydantic import BaseModel, Field, ConfigDict
from typing import Optional


class TransactionFeatures(BaseModel):
    model_config = ConfigDict(json_schema_extra={
        "example": {
            "transaction_amount"              : 75000.0,
            "avg_amount_deviation_sigma"      : 2.5,
            "geo_velocity_kmh"                : 850.0,
            "geo_distance_km"                 : 1200.0,
            "session_duration_sec"            : 12.0,
            "cards_on_device_30d"             : 3,
            "failed_attempts_before_success"  : 2,
            "account_age_days"                : 45,
            "chargeback_history_count"        : 1,
            "transaction_amount_bin"          : "very_high",
            "merchant_category"               : "electronics",
            "merchant_risk_score"             : "high_risk",
            "merchant_category_vs_history"    : "never_before_category",
            "geo_velocity_bin"                : "impossible",
            "geo_distance_bin"                : "long",
            "merchant_location"               : "foreign_far",
            "country_consistency"             : "new_country",
            "ip_address_type"                 : "tor",
            "device_fingerprint_match"        : "spoofed",
            "session_duration_bin"            : "bot_speed",
            "network_carrier_type"            : "datacenter_hosting",
            "cvv_match_status"                : "cvv2_mismatch",
            "three_ds_auth_result"            : "challenge_fail",
            "tokenization_used"               : "raw_pan_online",
            "transaction_velocity_1h"         : "burst_pattern",
            "time_of_transaction"             : "late_night_0_5",
            "account_credential_change_recency": "changed_within_24h",
            "card_present_cnp"                : "cnp_online",
            "order_shipping_speed"            : "overnight",
            "segment"                         : "D_guest",
            "customer_type"                   : "global",
        }
    })

    # ── Numeric features ──────────────────────────────────────────────────────
    transaction_amount: float = Field(
        ..., gt=0, description="Transaction amount"
    )
    avg_amount_deviation_sigma: Optional[float] = Field(
        0.0, description="Z-score of amount vs account history"
    )
    geo_velocity_kmh: Optional[float] = Field(
        0.0, ge=0, description="Speed km/h between consecutive transactions"
    )
    geo_distance_km: Optional[float] = Field(
        0.0, ge=0, description="Distance km from last transaction location"
    )
    session_duration_sec: Optional[float] = Field(
        60.0, ge=0, description="Web/app session duration before transaction"
    )
    cards_on_device_30d: Optional[int] = Field(
        1, ge=0, description="Number of distinct cards used on this device in 30 days"
    )
    failed_attempts_before_success: Optional[int] = Field(
        0, ge=0, description="Failed auth attempts before this successful one"
    )
    account_age_days: Optional[int] = Field(
        365, ge=0, description="Days since account was created"
    )
    chargeback_history_count: Optional[int] = Field(
        0, ge=0, description="Number of chargebacks on this account"
    )

    # ── Categorical features ──────────────────────────────────────────────────
    transaction_amount_bin: Optional[str] = Field(
        "medium",
        description="low | medium | high | very_high"
    )
    merchant_category: Optional[str] = Field(
        "retail",
        description="grocery | electronics | travel | healthcare | restaurant | "
                    "entertainment | clothing | utilities | online_services"
    )
    merchant_risk_score: Optional[str] = Field(
        "low_risk",
        description="low_risk | medium_risk | high_risk | very_high_risk"
    )
    merchant_category_vs_history: Optional[str] = Field(
        "frequent_category",
        description="frequent_category | occasional_category | rare_category | "
                    "never_before_category | no_history"
    )
    geo_velocity_bin: Optional[str] = Field(
        "normal",
        description="normal | fast | impossible"
    )
    geo_distance_bin: Optional[str] = Field(
        "same_location",
        description="same_location | short | long"
    )
    merchant_location: Optional[str] = Field(
        "home_city",
        description="home_city | same_country | neighboring_country | foreign_far"
    )
    country_consistency: Optional[str] = Field(
        "same_country",
        description="same_country | frequent_travel_country | new_country | high_risk_country"
    )
    ip_address_type: Optional[str] = Field(
        "residential",
        description="residential | corporate | proxy | vpn | tor | datacenter"
    )
    device_fingerprint_match: Optional[str] = Field(
        "known_device",
        description="known_device | new_device | unknown_device | emulator | spoofed"
    )
    session_duration_bin: Optional[str] = Field(
        "normal",
        description="slow | normal | very_fast | bot_speed"
    )
    network_carrier_type: Optional[str] = Field(
        "wifi",
        description="wifi | mobile_data | corporate_vpn | datacenter_hosting"
    )
    cvv_match_status: Optional[str] = Field(
        "cvv2_match",
        description="cvv2_match | icvv_match | cvv2_mismatch | not_provided"
    )
    three_ds_auth_result: Optional[str] = Field(
        "frictionless_pass",
        description="frictionless_pass | challenge_pass | challenge_fail | bypassed | not_enrolled"
    )
    tokenization_used: Optional[str] = Field(
        "emv_chip_token",
        description="emv_chip_token | network_token_wallet | issuer_token | "
                    "raw_pan_online | raw_pan_manual_entry"
    )
    transaction_velocity_1h: Optional[str] = Field(
        "within_normal",
        description="within_normal | 2x_baseline | 5x_baseline | burst_pattern"
    )
    time_of_transaction: Optional[str] = Field(
        "afternoon_12_18",
        description="morning_6_12 | afternoon_12_18 | evening_18_24 | late_night_0_5"
    )
    account_credential_change_recency: Optional[str] = Field(
        "no_recent_change",
        description="no_recent_change | changed_1_7d_ago | changed_7_30d_ago | "
                    "changed_within_24h | not_applicable"
    )
    card_present_cnp: Optional[str] = Field(
        "cnp_online",
        description="cnp_online | cnp_moto | card_present_chip | "
                    "card_present_swipe | contactless"
    )
    order_shipping_speed: Optional[str] = Field(
        "standard",
        description="in_store_pickup | standard | expedited | overnight | same_day"
    )
    segment: Optional[str] = Field(
        "B_regular",
        description="A_established | B_regular | C_new | D_guest"
    )
    customer_type: Optional[str] = Field(
        "customer_based",
        description="customer_based | global"
    )

    # ── Legacy / pass-through fields (kept for Node.js compatibility) ─────────
    amount: Optional[float] = Field(
        None, description="Alias for transaction_amount (legacy)"
    )
    source_account_id:      Optional[str] = Field(None)
    destination_account_id: Optional[str] = Field(None)
    ip_address:             Optional[str] = Field(None)
    channel:                Optional[str] = Field(None)
    merchant_name:          Optional[str] = Field(None)
    location:               Optional[str] = Field(None)
