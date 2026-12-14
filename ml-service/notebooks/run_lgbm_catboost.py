# -*- coding: utf-8 -*-
"""
run_lgbm_catboost.py  --  Train LightGBM and CatBoost, pick overall best model.
Run from ml-service directory with venv active.
"""
import json, time, warnings, sys, os
import numpy as np
import pandas as pd
import joblib
import mlflow

from pathlib import Path
from sklearn.pipeline import Pipeline
from sklearn.compose import ColumnTransformer
from sklearn.preprocessing import OrdinalEncoder, StandardScaler
from sklearn.model_selection import train_test_split
from sklearn.metrics import (
    accuracy_score, precision_score, recall_score,
    f1_score, roc_auc_score, average_precision_score,
    confusion_matrix, precision_recall_curve,
)
from lightgbm import LGBMClassifier
from catboost import CatBoostClassifier

warnings.filterwarnings("ignore")

ROOT        = Path(__file__).resolve().parent.parent
DATA_PATH   = ROOT / "data" / "raw" / "credit_card_fraud.parquet"
SAVED_DIR   = ROOT / "saved_models"
TRAINED_DIR = ROOT / "trained_models"
MLFLOW_DB   = ROOT / "mlflow.db"

NUM_FEATURES = [
    "transaction_amount","avg_amount_deviation_sigma","geo_velocity_kmh",
    "geo_distance_km","session_duration_sec","cards_on_device_30d",
    "failed_attempts_before_success","account_age_days","chargeback_history_count",
]
CAT_FEATURES = [
    "transaction_amount_bin","merchant_category","merchant_risk_score",
    "merchant_category_vs_history","geo_velocity_bin","geo_distance_bin",
    "merchant_location","country_consistency","ip_address_type",
    "device_fingerprint_match","session_duration_bin","network_carrier_type",
    "cvv_match_status","three_ds_auth_result","tokenization_used",
    "transaction_velocity_1h","time_of_transaction","account_credential_change_recency",
    "card_present_cnp","order_shipping_speed","segment","customer_type",
]
ALL_FEATURES = NUM_FEATURES + CAT_FEATURES
TARGET = "is_fraud"

# ── MLflow ────────────────────────────────────────────────────────────────────
mlflow.set_tracking_uri(f"sqlite:///{MLFLOW_DB}")
mlflow.set_experiment("CreditCard_Fraud_Detection")

# ── Load 1.5M stratified sample ───────────────────────────────────────────────
print("Loading dataset ...")
import pyarrow.parquet as pq
table = pq.read_table(DATA_PATH, columns=ALL_FEATURES + [TARGET])
df    = table.to_pandas(); del table
fraud = df[df[TARGET]==1]; legit = df[df[TARGET]==0]
n_fraud = int(1_500_000 * len(fraud)/len(df))
df_s = pd.concat([
    fraud.sample(n=n_fraud, random_state=42),
    legit.sample(n=1_500_000 - n_fraud, random_state=42),
]).sample(frac=1, random_state=42).reset_index(drop=True)
del df, fraud, legit
print(f"Sample: {df_s.shape}  fraud={df_s[TARGET].mean()*100:.2f}%")

X = df_s[ALL_FEATURES]; y = df_s[TARGET].astype(int)
X_train, X_test, y_train, y_test = train_test_split(
    X, y, test_size=0.2, stratify=y, random_state=42)
spw = (y_train==0).sum() / max((y_train==1).sum(), 1)
print(f"Train={len(X_train):,}  Test={len(X_test):,}  spw={spw:.1f}")

# ── Preprocessor ──────────────────────────────────────────────────────────────
preprocessor = ColumnTransformer([
    ("num", Pipeline([("sc", StandardScaler())]), NUM_FEATURES),
    ("cat", Pipeline([("oe", OrdinalEncoder(
        handle_unknown="use_encoded_value", unknown_value=-1, dtype=np.float32
    ))]), CAT_FEATURES),
], remainder="drop", n_jobs=-1)

X_train_t = preprocessor.fit_transform(X_train, y_train)
X_test_t  = preprocessor.transform(X_test)

# ── Helpers ───────────────────────────────────────────────────────────────────
def metrics(y_true, y_pred, y_prob):
    tn,fp,fn,tp = confusion_matrix(y_true, y_pred).ravel()
    return {
        "accuracy" : round(accuracy_score(y_true, y_pred), 4),
        "precision": round(precision_score(y_true, y_pred, zero_division=0), 4),
        "recall"   : round(recall_score(y_true, y_pred, zero_division=0), 4),
        "f1"       : round(f1_score(y_true, y_pred, zero_division=0), 4),
        "roc_auc"  : round(roc_auc_score(y_true, y_prob), 4),
        "pr_auc"   : round(average_precision_score(y_true, y_prob), 4),
        "tp":int(tp),"fp":int(fp),"fn":int(fn),"tn":int(tn),
    }

def best_threshold_f2(y_true, y_prob):
    p, r, t = precision_recall_curve(y_true, y_prob)
    p, r = p[:-1], r[:-1]
    d = 4*p + r
    f2 = np.where(d>0, 5*p*r/d, 0)
    return float(t[np.argmax(f2)])

def run_model(name, model):
    print(f"\n{'='*60}\n  Training: {name}\n{'='*60}")
    t0 = time.time()
    with mlflow.start_run(run_name=name) as run:
        mlflow.set_tag("model_name", name)
        mlflow.log_params({"model_type": name, "spw": round(spw, 2),
                           "n_train": len(X_train), "n_test": len(X_test)})
        model.fit(X_train_t, y_train)
        elapsed = time.time() - t0
        y_prob = model.predict_proba(X_test_t)[:, 1]
        thr    = best_threshold_f2(y_test, y_prob)
        y_pred = (y_prob >= thr).astype(int)
        m      = metrics(y_test, y_pred, y_prob)
        for k,v in m.items(): mlflow.log_metric(k, float(v))
        mlflow.log_metric("training_time_s", round(elapsed, 1))
        mlflow.log_param("threshold", round(thr, 4))

        # Save pipeline (preprocessor + model)
        pipe = Pipeline([("preprocessor", preprocessor), ("model", model)])
        artifact_path = TRAINED_DIR / f"{name.lower()}_pipeline.joblib"
        joblib.dump(pipe, artifact_path, compress=3)

        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "pipeline.joblib")
            joblib.dump(pipe, p, compress=3)
            mlflow.log_artifact(p, artifact_path="pipeline")

        print(f"  Trained in {elapsed:.1f}s")
        for k in ["accuracy","precision","recall","f1","roc_auc","pr_auc"]:
            print(f"  {k:<18} {m[k]:>8.4f}")
        print(f"  threshold          {thr:>8.4f}")
        print(f"  tp/fp/fn/tn        {m['tp']}/{m['fp']}/{m['fn']}/{m['tn']}")
        print(f"  MLflow run_id: {run.info.run_id}")
        return {"name": name, "run_id": run.info.run_id,
                "pipeline": pipe, "threshold": thr,
                "metrics": m, "train_time": round(elapsed, 1)}

# ── Train LightGBM ────────────────────────────────────────────────────────────
lgbm = LGBMClassifier(
    n_estimators=400, max_depth=6, learning_rate=0.05,
    subsample=0.8, colsample_bytree=0.8,
    scale_pos_weight=spw, random_state=42, n_jobs=-1, verbose=-1,
)
r_lgbm = run_model("LightGBM", lgbm)

# ── Train CatBoost ────────────────────────────────────────────────────────────
cb = CatBoostClassifier(
    iterations=400, depth=6, learning_rate=0.05,
    auto_class_weights="Balanced", random_seed=42, verbose=0,
)
r_catboost = run_model("CatBoost", cb)

# ── Merge with previous 4 results ────────────────────────────────────────────
prev_path = TRAINED_DIR / "training_metrics.json"
all_results = [r_lgbm, r_catboost]

prev_names = []
if prev_path.exists():
    with open(prev_path) as f:
        prev = json.load(f)
    for r in prev.get("all_results", []):
        if r["model"] not in [r_lgbm["name"], r_catboost["name"]]:
            pipe_p = TRAINED_DIR / f"{r['model'].lower().replace(' ','_')}_pipeline.joblib"
            pipe   = joblib.load(pipe_p) if pipe_p.exists() else None
            all_results.append({"name": r["model"], "run_id": r["run_id"],
                                 "pipeline": pipe, "threshold": r["threshold"],
                                 "metrics": r["metrics"], "train_time": 0})
            prev_names.append(r["model"])

all_results.sort(key=lambda r: r["metrics"]["f1"], reverse=True)

# ── Print comparison ──────────────────────────────────────────────────────────
print("\n" + "="*95)
print("  FINAL COMPARISON  —  All 6 Models  (sorted by F1)")
print("="*95)
print(f"  {'#':<3} {'Model':<22} {'Accuracy':>9} {'Precision':>10} {'Recall':>8}"
      f" {'F1':>7} {'ROC-AUC':>9} {'PR-AUC':>8}")
print(f"  {'-'*79}")
for i, r in enumerate(all_results, 1):
    m = r["metrics"]
    tag = " <-- BEST" if i == 1 else ""
    print(f"  {i:<3} {r['name']:<22} {m['accuracy']:>9.4f} {m['precision']:>10.4f}"
          f" {m['recall']:>8.4f} {m['f1']:>7.4f} {m['roc_auc']:>9.4f}"
          f" {m['pr_auc']:>8.4f}{tag}")

# ── Save best model to saved_models/ ─────────────────────────────────────────
best = all_results[0]
print(f"\nBEST MODEL : {best['name']}")
print(f"F1={best['metrics']['f1']}  Recall={best['metrics']['recall']}"
      f"  Precision={best['metrics']['precision']}")
print(f"ROC-AUC={best['metrics']['roc_auc']}  PR-AUC={best['metrics']['pr_auc']}")

if best["pipeline"] is not None:
    out = SAVED_DIR / "fraud_pipeline.joblib"
    joblib.dump(best["pipeline"], out, compress=3)
    print(f"Saved pipeline   -> {out}")

with open(SAVED_DIR / "threshold.json", "w") as f:
    json.dump({"threshold": best["threshold"], "strategy": "f2",
               "model": best["name"], "run_id": best["run_id"]}, f, indent=2)
print(f"Saved threshold  -> {SAVED_DIR}/threshold.json")

with open(SAVED_DIR / "feature_names.json", "w") as f:
    json.dump({"all_features": ALL_FEATURES, "num_features": NUM_FEATURES,
               "cat_features": CAT_FEATURES, "target": TARGET,
               "drop_cols": ["customer_id", "transaction_id"]}, f, indent=2)
print(f"Saved features   -> {SAVED_DIR}/feature_names.json")

with open(TRAINED_DIR / "training_metrics.json", "w") as f:
    json.dump({
        "best_model": best["name"], "best_run_id": best["run_id"],
        "threshold": best["threshold"], "best_metrics": best["metrics"],
        "all_results": [{"model": r["name"], "run_id": r["run_id"],
                         "metrics": r["metrics"], "threshold": r["threshold"]}
                        for r in all_results],
    }, f, indent=2, default=str)
print(f"Saved metrics    -> {TRAINED_DIR}/training_metrics.json")

print(f"\nMLflow UI: mlflow ui --backend-store-uri sqlite:///{MLFLOW_DB} --port 5001")
print("Open: http://localhost:5001  |  Experiment: CreditCard_Fraud_Detection")
