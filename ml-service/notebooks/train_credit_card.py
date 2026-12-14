# -*- coding: utf-8 -*-
"""
train_credit_card.py
====================
Credit-Card Fraud Detection - Full ML Pipeline
Dataset : data/raw/credit_card_fraud.parquet  (15M rows, 34 columns)
Target  : is_fraud  (binary 0/1,  ~4.9% fraud)

33 input features:
  Numeric  (7) : transaction_amount, avg_amount_deviation_sigma,
                 geo_velocity_kmh, geo_distance_km, session_duration_sec,
                 cards_on_device_30d, failed_attempts_before_success,
                 account_age_days, chargeback_history_count
  Ordinal  (bin cols already encoded in preprocessing)
  Categorical (20 low-cardinality string cols)
  ID columns dropped: customer_id, transaction_id

Models trained (6):
  1. Logistic Regression
  2. Decision Tree
  3. Random Forest
  4. XGBoost
  5. LightGBM
  6. CatBoost

MLflow: every run logged under experiment "CreditCard_Fraud_Detection"
Best model: saved to saved_models/fraud_pipeline.joblib  (Pipeline = preprocessor + model)
"""

import os
import sys
import json
import time
import warnings
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import joblib
import mlflow
import mlflow.sklearn

from sklearn.pipeline import Pipeline
from sklearn.compose import ColumnTransformer
from sklearn.preprocessing import OrdinalEncoder, StandardScaler
from sklearn.model_selection import train_test_split, StratifiedKFold
from sklearn.linear_model import LogisticRegression
from sklearn.tree import DecisionTreeClassifier
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import (
    accuracy_score, precision_score, recall_score,
    f1_score, roc_auc_score, average_precision_score,
    confusion_matrix, classification_report,
)
from xgboost import XGBClassifier
from lightgbm import LGBMClassifier
from catboost import CatBoostClassifier

warnings.filterwarnings("ignore")

# ── Paths ─────────────────────────────────────────────────────────────────────
ROOT         = Path(__file__).resolve().parent.parent
DATA_PATH    = ROOT / "data" / "raw" / "credit_card_fraud.parquet"
SAVED_DIR    = ROOT / "saved_models"
TRAINED_DIR  = ROOT / "trained_models"
MLFLOW_DB    = ROOT / "mlflow.db"

SAVED_DIR.mkdir(exist_ok=True)
TRAINED_DIR.mkdir(exist_ok=True)

# ── MLflow ────────────────────────────────────────────────────────────────────
mlflow.set_tracking_uri(f"sqlite:///{MLFLOW_DB}")
mlflow.set_experiment("CreditCard_Fraud_Detection")

# ── Feature schema ────────────────────────────────────────────────────────────
# ID columns to drop (not features)
DROP_COLS = ["customer_id", "transaction_id"]
TARGET    = "is_fraud"

# Numeric features (continuous + integer)
NUM_FEATURES = [
    "transaction_amount",
    "avg_amount_deviation_sigma",
    "geo_velocity_kmh",
    "geo_distance_km",
    "session_duration_sec",
    "cards_on_device_30d",
    "failed_attempts_before_success",
    "account_age_days",
    "chargeback_history_count",
]

# Low-cardinality categorical features
CAT_FEATURES = [
    "transaction_amount_bin",
    "merchant_category",
    "merchant_risk_score",
    "merchant_category_vs_history",
    "geo_velocity_bin",
    "geo_distance_bin",
    "merchant_location",
    "country_consistency",
    "ip_address_type",
    "device_fingerprint_match",
    "session_duration_bin",
    "network_carrier_type",
    "cvv_match_status",
    "three_ds_auth_result",
    "tokenization_used",
    "transaction_velocity_1h",
    "time_of_transaction",
    "account_credential_change_recency",
    "card_present_cnp",
    "order_shipping_speed",
    "segment",
    "customer_type",
]

ALL_FEATURES = NUM_FEATURES + CAT_FEATURES  # 31 features total (33 - 2 IDs)


# ═══════════════════════════════════════════════════════════════════════════════
# 1. LOAD & SAMPLE
# ═══════════════════════════════════════════════════════════════════════════════
def load_data(sample_rows=1_500_000, random_state=42):
    """
    Load parquet efficiently using pyarrow — reads full file then samples.
    Uses 1.5M rows (10% of 15M) for fast training while preserving statistics.
    """
    import pyarrow.parquet as pq
    print(f"Loading {DATA_PATH} ...")

    # Read only the required columns (much faster on parquet)
    table = pq.read_table(DATA_PATH, columns=ALL_FEATURES + [TARGET])
    total_rows = len(table)
    print(f"  Total rows: {total_rows:,}")

    # Convert to pandas
    df = table.to_pandas()
    del table  # free memory

    # Stratified sample
    fraud = df[df[TARGET] == 1]
    legit = df[df[TARGET] == 0]

    fraud_rate = len(fraud) / total_rows   # ~4.9%
    n_fraud = int(sample_rows * fraud_rate)
    n_legit = sample_rows - n_fraud

    sample_fraud = fraud.sample(n=min(n_fraud, len(fraud)), random_state=random_state)
    sample_legit = legit.sample(n=min(n_legit, len(legit)), random_state=random_state)

    df_sample = pd.concat([sample_fraud, sample_legit]).sample(
        frac=1, random_state=random_state
    ).reset_index(drop=True)

    print(f"  Sampled: {df_sample.shape}  |  Fraud rate: {df_sample[TARGET].mean()*100:.2f}%")
    return df_sample


# ═══════════════════════════════════════════════════════════════════════════════
# 2. PREPROCESSING PIPELINE
# ═══════════════════════════════════════════════════════════════════════════════
def build_preprocessor():
    """
    ColumnTransformer:
      - Numeric  : StandardScaler (zero mean, unit variance)
      - Categorical: OrdinalEncoder (handles unknown categories at inference)
    """
    numeric_transformer = Pipeline([
        ("scaler", StandardScaler()),
    ])
    categorical_transformer = Pipeline([
        ("ordinal", OrdinalEncoder(
            handle_unknown="use_encoded_value",
            unknown_value=-1,
            dtype=np.float32,
        )),
    ])
    preprocessor = ColumnTransformer(
        transformers=[
            ("num", numeric_transformer, NUM_FEATURES),
            ("cat", categorical_transformer, CAT_FEATURES),
        ],
        remainder="drop",
        n_jobs=-1,
    )
    return preprocessor


# ═══════════════════════════════════════════════════════════════════════════════
# 3. MODEL DEFINITIONS
# ═══════════════════════════════════════════════════════════════════════════════
def get_models(scale_pos_weight):
    """Return dict of model_name -> sklearn estimator."""
    return {
        "LogisticRegression": LogisticRegression(
            class_weight="balanced",
            max_iter=500,
            C=1.0,
            solver="saga",
            n_jobs=-1,
            random_state=42,
        ),
        "DecisionTree": DecisionTreeClassifier(
            class_weight="balanced",
            max_depth=12,
            min_samples_leaf=50,
            random_state=42,
        ),
        "RandomForest": RandomForestClassifier(
            n_estimators=200,
            class_weight="balanced",
            max_depth=15,
            min_samples_leaf=20,
            n_jobs=-1,
            random_state=42,
        ),
        "XGBoost": XGBClassifier(
            n_estimators=400,
            max_depth=6,
            learning_rate=0.05,
            subsample=0.8,
            colsample_bytree=0.8,
            scale_pos_weight=scale_pos_weight,
            eval_metric="aucpr",
            early_stopping_rounds=30,
            tree_method="hist",
            random_state=42,
            n_jobs=-1,
        ),
        "LightGBM": LGBMClassifier(
            n_estimators=400,
            max_depth=6,
            learning_rate=0.05,
            subsample=0.8,
            colsample_bytree=0.8,
            scale_pos_weight=scale_pos_weight,
            random_state=42,
            n_jobs=-1,
            verbose=-1,
        ),
        "CatBoost": CatBoostClassifier(
            iterations=400,
            depth=6,
            learning_rate=0.05,
            auto_class_weights="Balanced",
            eval_metric="AUC",
            early_stopping_rounds=30,
            random_seed=42,
            verbose=0,
        ),
    }


# ═══════════════════════════════════════════════════════════════════════════════
# 4. METRICS
# ═══════════════════════════════════════════════════════════════════════════════
def compute_metrics(y_true, y_pred, y_prob):
    tn, fp, fn, tp = confusion_matrix(y_true, y_pred).ravel()
    return {
        "accuracy"  : round(accuracy_score(y_true, y_pred), 4),
        "precision" : round(precision_score(y_true, y_pred, zero_division=0), 4),
        "recall"    : round(recall_score(y_true, y_pred, zero_division=0), 4),
        "f1"        : round(f1_score(y_true, y_pred, zero_division=0), 4),
        "roc_auc"   : round(roc_auc_score(y_true, y_prob), 4),
        "pr_auc"    : round(average_precision_score(y_true, y_prob), 4),
        "tp": int(tp), "fp": int(fp), "tn": int(tn), "fn": int(fn),
        "false_alarm_rate": round(fp / (fp + tn) if (fp + tn) > 0 else 0, 4),
    }


def find_best_threshold_f2(y_true, y_prob):
    """F2 threshold: recall-weighted, minimises missed fraud."""
    from sklearn.metrics import precision_recall_curve
    precisions, recalls, thresholds = precision_recall_curve(y_true, y_prob)
    precisions, recalls = precisions[:-1], recalls[:-1]
    denom = 4 * precisions + recalls
    f2 = np.where(denom > 0, 5 * precisions * recalls / denom, 0)
    idx = np.argmax(f2)
    return float(thresholds[idx])


# ═══════════════════════════════════════════════════════════════════════════════
# 5. TRAIN ONE MODEL WITH MLFLOW TRACKING
# ═══════════════════════════════════════════════════════════════════════════════
def train_model(name, model, preprocessor, X_train, y_train, X_test, y_test,
                scale_pos_weight, run_index, total):
    """Train, evaluate, and log one model in a MLflow run."""
    print(f"\n{'='*65}")
    print(f"  [{run_index}/{total}] Training: {name}")
    print(f"{'='*65}")

    t0 = time.time()

    with mlflow.start_run(run_name=name) as run:
        # ── Hyperparameters ────────────────────────────────────────────────
        mlflow.set_tag("model_name", name)
        mlflow.set_tag("dataset", "credit_card_fraud")
        mlflow.set_tag("n_features", str(len(ALL_FEATURES)))
        mlflow.log_param("model_type", name)
        mlflow.log_param("scale_pos_weight", round(scale_pos_weight, 2))
        mlflow.log_param("n_train", len(X_train))
        mlflow.log_param("n_test",  len(X_test))

        params = model.get_params()
        for k, v in params.items():
            try:
                mlflow.log_param(k, v)
            except Exception:
                pass

        # ── Build full pipeline: preprocessor + model ──────────────────────
        # CatBoost needs raw features (handles cats internally); others go through CT
        if name == "CatBoost":
            # For CatBoost: encode categoricals via ordinal, then pass to CB
            pipeline = Pipeline([
                ("preprocessor", preprocessor),
                ("model", model),
            ])
        else:
            pipeline = Pipeline([
                ("preprocessor", preprocessor),
                ("model", model),
            ])

        # XGBoost and LightGBM need eval_set after preprocessing
        if name in ("XGBoost", "LightGBM"):
            X_train_t = preprocessor.fit_transform(X_train, y_train)
            X_test_t  = preprocessor.transform(X_test)

            print(f"  Fitting {name} with eval_set...")
            if name == "LightGBM":
                model.fit(
                    X_train_t, y_train,
                    eval_set=[(X_test_t, y_test)],
                )
            else:
                model.fit(
                    X_train_t, y_train,
                    eval_set=[(X_test_t, y_test)],
                    verbose=False,
                )
            # Wrap fitted preprocessor + fitted model into a simple pipeline
            pipeline = Pipeline([
                ("preprocessor", preprocessor),
                ("model", model),
            ])
            # Mark preprocessor as fitted so pipeline.predict works
            # (preprocessor already fitted above)
        else:
            print(f"  Fitting {name}...")
            pipeline.fit(X_train, y_train)

        elapsed = time.time() - t0
        print(f"  Trained in {elapsed:.1f}s")

        # ── Predict ────────────────────────────────────────────────────────
        y_prob = pipeline.predict_proba(X_test)[:, 1]
        threshold = find_best_threshold_f2(y_test, y_prob)
        y_pred = (y_prob >= threshold).astype(int)

        # ── Metrics ────────────────────────────────────────────────────────
        m = compute_metrics(y_test, y_pred, y_prob)
        mlflow.log_param("threshold", round(threshold, 4))
        for k, v in m.items():
            mlflow.log_metric(k, float(v))
        mlflow.log_metric("training_time_s", round(elapsed, 1))

        # ── Print results ──────────────────────────────────────────────────
        print(f"\n  {'Metric':<18} {'Value':>10}")
        print(f"  {'─'*30}")
        for k in ["accuracy","precision","recall","f1","roc_auc","pr_auc"]:
            print(f"  {k:<18} {m[k]:>10.4f}")
        print(f"  {'threshold':<18} {threshold:>10.4f}")
        print(f"  {'tp/fp/fn/tn':<18} {m['tp']}/{m['fp']}/{m['fn']}/{m['tn']}")

        # ── Log model artifact ─────────────────────────────────────────────
        # Save pipeline as joblib artifact (avoids skops trust issues in MLflow 3.x
        # which applies security checks to sklearn/xgboost/lgbm/catboost models)
        import tempfile as _tempfile, os as _os
        with _tempfile.TemporaryDirectory() as tmp:
            tmp_model = _os.path.join(tmp, "pipeline.joblib")
            joblib.dump(pipeline, tmp_model, compress=3)
            mlflow.log_artifact(tmp_model, artifact_path="pipeline")

        run_id = run.info.run_id
        print(f"\n  MLflow run_id: {run_id}")

        # Also save to trained_models/ dir with joblib for direct access
        tmp_path = TRAINED_DIR / f"{name.lower().replace(' ','_')}_pipeline.joblib"
        joblib.dump(pipeline, tmp_path, compress=3)

    return {
        "name"       : name,
        "run_id"     : run_id,
        "pipeline"   : pipeline,
        "threshold"  : threshold,
        "metrics"    : m,
        "train_time" : round(elapsed, 1),
    }


# ═══════════════════════════════════════════════════════════════════════════════
# 6. MAIN
# ═══════════════════════════════════════════════════════════════════════════════
def main():
    print("=" * 65)
    print("  BankShield — Credit Card Fraud Detection Training")
    print(f"  Dataset: {DATA_PATH}")
    print("=" * 65)

    # ── Load & sample ──────────────────────────────────────────────────────
    df = load_data(sample_rows=1_500_000)

    X = df[ALL_FEATURES]
    y = df[TARGET].astype(int)

    # ── Train / Test split (80/20, stratified) ─────────────────────────────
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, stratify=y, random_state=42
    )
    print(f"\nTrain: {len(X_train):,}  |  Test: {len(X_test):,}")

    n_neg = (y_train == 0).sum()
    n_pos = (y_train == 1).sum()
    scale_pos_weight = n_neg / max(n_pos, 1)
    print(f"scale_pos_weight: {scale_pos_weight:.1f}")

    # ── Preprocessor ──────────────────────────────────────────────────────
    preprocessor = build_preprocessor()

    # ── Train all 6 models ────────────────────────────────────────────────
    models = get_models(scale_pos_weight)
    results = []
    total = len(models)

    for i, (name, model) in enumerate(models.items(), 1):
        # Fresh preprocessor clone for each model
        from sklearn.base import clone
        prep = clone(preprocessor)
        result = train_model(
            name, model, prep,
            X_train, y_train, X_test, y_test,
            scale_pos_weight, i, total
        )
        results.append(result)

    # ── Comparison table ───────────────────────────────────────────────────
    print("\n" + "=" * 95)
    print("  COMPARISON TABLE (sorted by F1 score)")
    print("=" * 95)
    print(f"  {'#':<3} {'Model':<22} {'Accuracy':>9} {'Precision':>10} {'Recall':>8}"
          f" {'F1':>7} {'ROC-AUC':>9} {'PR-AUC':>8} {'Train(s)':>9}")
    print(f"  {'─'*91}")

    results.sort(key=lambda r: r["metrics"]["f1"], reverse=True)
    for i, r in enumerate(results, 1):
        m = r["metrics"]
        marker = " <-- BEST" if i == 1 else ""
        print(f"  {i:<3} {r['name']:<22} {m['accuracy']:>9.4f} {m['precision']:>10.4f}"
              f" {m['recall']:>8.4f} {m['f1']:>7.4f} {m['roc_auc']:>9.4f}"
              f" {m['pr_auc']:>8.4f} {r['train_time']:>8.1f}s{marker}")

    # ── Save best model ────────────────────────────────────────────────────
    best = results[0]
    print(f"\n{'='*65}")
    print(f"  WINNING MODEL: {best['name']}")
    print(f"  F1={best['metrics']['f1']}  Recall={best['metrics']['recall']}"
          f"  Precision={best['metrics']['precision']}")
    print(f"  ROC-AUC={best['metrics']['roc_auc']}  PR-AUC={best['metrics']['pr_auc']}")
    print(f"  Threshold={best['threshold']:.4f}")
    print(f"{'='*65}")

    # Save pipeline (preprocessor + model together)
    pipeline_path = SAVED_DIR / "fraud_pipeline.joblib"
    joblib.dump(best["pipeline"], pipeline_path, compress=3)
    print(f"\n  Saved pipeline -> {pipeline_path}")

    # Save threshold
    threshold_path = SAVED_DIR / "threshold.json"
    with open(threshold_path, "w") as f:
        json.dump({
            "threshold" : best["threshold"],
            "strategy"  : "f2",
            "model"     : best["name"],
            "run_id"    : best["run_id"],
        }, f, indent=2)
    print(f"  Saved threshold -> {threshold_path}")

    # Save feature list
    feature_path = SAVED_DIR / "feature_names.json"
    with open(feature_path, "w") as f:
        json.dump({
            "all_features": ALL_FEATURES,
            "num_features": NUM_FEATURES,
            "cat_features": CAT_FEATURES,
            "target"      : TARGET,
            "drop_cols"   : DROP_COLS,
        }, f, indent=2)
    print(f"  Saved features  -> {feature_path}")

    # Save full metrics for all models
    metrics_path = TRAINED_DIR / "training_metrics.json"
    with open(metrics_path, "w") as f:
        json.dump({
            "best_model"   : best["name"],
            "best_run_id"  : best["run_id"],
            "threshold"    : best["threshold"],
            "best_metrics" : best["metrics"],
            "all_results"  : [
                {"model": r["name"], "run_id": r["run_id"],
                 "metrics": r["metrics"], "threshold": r["threshold"]}
                for r in results
            ],
        }, f, indent=2, default=str)
    print(f"  Saved metrics   -> {metrics_path}")

    # ── MLflow UI hint ─────────────────────────────────────────────────────
    print(f"\n{'='*65}")
    print(f"  MLflow UI: mlflow ui --backend-store-uri sqlite:///{MLFLOW_DB} --port 5001")
    print(f"  Open: http://localhost:5001")
    print(f"  Experiment: CreditCard_Fraud_Detection  |  Runs: {total}")
    print(f"{'='*65}\n")


if __name__ == "__main__":
    main()
