# BankShield — Project Information

> **Last Updated:** December 2026  
> This file is the single source of truth for the entire project.  
> Update it whenever you change technology, model, or architecture.

---

## 1. Project Overview

**BankShield** is an AI-powered banking platform that combines ACID-safe core banking with real-time fraud detection. It scores every transaction using a credit-card fraud XGBoost model (trained on 1.5M real-pattern transactions) with SHAP explainability, and provides role-based investigation dashboards for fraud analysts, branch managers, and customers.

| Property | Value |
|---|---|
| **Status** | Production-ready (deployed) |
| **Frontend** | https://bank-shield2.vercel.app |
| **Backend API** | https://bankshield-api-5m3j.onrender.com |
| **ML Service** | https://bankshield-ml.onrender.com |
| **Repository** | https://github.com/Prathmeshdongale/BankShield2 |

---

## 2. Technology Stack

### Frontend
| Component | Technology | Version |
|---|---|---|
| Framework | React | 19.3.0 |
| Build tool | Vite | 8.3.0 |
| Routing | React Router DOM | 7.18.4 |
| Styling | Tailwind CSS | 4.3.3 |
| Forms | React Hook Form + Zod | 7.89 / 4.6.5 |
| Charts | Recharts | 3.10.1 |
| Icons | Lucide React | 1.49.0 |
| HTTP client | Axios | 1.20.0 |
| Hosting | Vercel | — |

### Backend API
| Component | Technology | Version |
|---|---|---|
| Runtime | Node.js | 22+ |
| Framework | Express | 5.2.1 (ESM) |
| Database | PostgreSQL 15 (Neon Cloud) | — |
| Auth | JWT (15m access / 7d refresh) | jsonwebtoken 9.0.3 |
| Password | bcrypt | 6.0.0 |
| Security | Helmet | 8.3.0 |
| Rate limiting | express-rate-limit | 8.7.1 |
| Email (OTP) | Nodemailer (Gmail SMTP) | 10.0.15 |
| File upload | Multer | 2.4.0 |
| PDF/Excel reports | PDFKit + ExcelJS | 0.20.2 / 4.4.0 |
| Hosting | Render.com (Docker) | — |

### ML Service
| Component | Technology | Version |
|---|---|---|
| Runtime | Python | 3.11 |
| API framework | FastAPI | 0.142.2 |
| Server | Uvicorn | 0.54.0 |
| ML model | XGBoost (sklearn Pipeline) | 3.2.0 |
| Preprocessing | scikit-learn ColumnTransformer | 1.9.1 |
| Explainability | SHAP TreeExplainer | 0.51.0 |
| Experiment tracking | MLflow (SQLite backend) | 3.18.0 |
| Data processing | pandas + pyarrow | 3.0.6 |
| Model serialization | joblib | 1.6.0 |
| Hosting | Render.com (Docker) | — |

### DevOps & CI/CD
| Component | Technology |
|---|---|
| Containerization | Docker (multi-stage builds) |
| Orchestration | Docker Compose (local) |
| CI/CD | Jenkins (Windows local) |
| Frontend deploy | Vercel CLI (`vercel --prod`) |
| Backend deploy | Render.com (auto-deploy on Git push) |
| Version control | Git + GitHub |

---

## 3. Architecture

```
┌──────────────────────────────────────────────────────────────────┐
│                   React 19 + Vite (Vercel)                        │
│   Customer | Branch Manager | Fraud Analyst | Super Admin         │
└──────────────────────┬───────────────────────────────────────────┘
                       │  HTTPS /api/*
                       ▼
┌──────────────────────────────────────────────────────────────────┐
│              Express 5 API (Render.com :5000)                     │
│  JWT Auth · RBAC (7 roles, 34 permissions) · Rate Limiting        │
│  ACID Ledger · Idempotency · Compensating Reversals               │
└───────────────┬──────────────────────────┬───────────────────────┘
                │ PostgreSQL (Neon)         │ POST /predict
                ▼                          ▼
┌──────────────────────────┐  ┌─────────────────────────────────┐
│  PostgreSQL 15 (Neon)     │  │  FastAPI ML Service (Render :8000)│
│  23 tables, ACID          │  │  XGBoost Pipeline (31 features)  │
│  Row-level locking        │  │  SHAP TreeExplainer              │
│  Audit logs               │  │  Heuristic fallback              │
└──────────────────────────┘  └─────────────────────────────────┘
```

---

## 4. Role-Based Access Control

| Role | Access |
|---|---|
| `super_admin` | System health, user management, audit logs (no banking data) |
| `branch_manager` | Customer onboarding, accounts, transactions, branch reports |
| `fraud_analyst` | Full fraud workbench: SHAP charts, alert triage, case management |
| `teller` | Deposits, withdrawals, customer lookup |
| `compliance_officer` | Audit trail, KYC verification, reports |
| `customer` | Own accounts, transactions, security alerts, fraud disputes |

Authentication: Password + 6-digit email OTP (5 min TTL). Gmail SMTP configured on Render.

---

## 5. ML Model — Fraud Detection

### Dataset
| Property | Value |
|---|---|
| File | `credit_card_fraud.parquet` |
| Total rows | 15,000,000 |
| Sample used for training | 1,500,000 (stratified 10%) |
| Train / Test split | 80% / 20% |
| Fraud rate | 4.90% |
| Features | 31 (9 numeric + 22 categorical) |
| Target column | `is_fraud` (0 = legitimate, 1 = fraud) |
| Dropped columns | `customer_id`, `transaction_id` (IDs, not predictive) |

### Features Used (31)

**Numeric (9):**
`transaction_amount`, `avg_amount_deviation_sigma`, `geo_velocity_kmh`,
`geo_distance_km`, `session_duration_sec`, `cards_on_device_30d`,
`failed_attempts_before_success`, `account_age_days`, `chargeback_history_count`

**Categorical (22):**
`transaction_amount_bin`, `merchant_category`, `merchant_risk_score`,
`merchant_category_vs_history`, `geo_velocity_bin`, `geo_distance_bin`,
`merchant_location`, `country_consistency`, `ip_address_type`,
`device_fingerprint_match`, `session_duration_bin`, `network_carrier_type`,
`cvv_match_status`, `three_ds_auth_result`, `tokenization_used`,
`transaction_velocity_1h`, `time_of_transaction`, `account_credential_change_recency`,
`card_present_cnp`, `order_shipping_speed`, `segment`, `customer_type`

### Preprocessing Pipeline
```
ColumnTransformer
  ├── Numeric  → StandardScaler (zero mean, unit variance)
  └── Categorical → OrdinalEncoder (unknown → -1)
      └── XGBClassifier
```
The full pipeline (preprocessor + model) is serialised with `joblib` as `saved_models/fraud_pipeline.joblib`.

### Threshold Strategy
**F2 score optimisation** — recall-weighted threshold selection. In fraud detection, missing a fraudulent transaction (false negative) costs more than a false alarm (false positive), so the threshold is tuned to maximise the F2 score (which weights recall twice as heavily as precision).

---

## 6. MLflow Experiment — All 6 Models Compared

Experiment name: `CreditCard_Fraud_Detection`  
Backend: `sqlite:///ml-service/mlflow.db`  
Test set: 300,000 transactions (stratified)

### Results Table (sorted by F1 — primary selection metric)

| Rank | Model | Accuracy | Precision | Recall | **F1** | ROC-AUC | PR-AUC | FP | FN | Threshold |
|---|---|---|---|---|---|---|---|---|---|---|
| **1 ✅ DEPLOYED** | **XGBoost** | **0.9988** | **0.9989** | 0.9759 | **0.9873** | **0.9992** | **0.9916** | **16** | 354 | 0.8704 |
| 2 | LightGBM | 0.9988 | 0.9986 | 0.9760 | 0.9872 | 0.9991 | 0.9916 | 20 | 353 | 0.8936 |
| 3 | CatBoost | 0.9988 | 0.9986 | 0.9761 | 0.9872 | 0.9991 | 0.9915 | 20 | 351 | 0.8257 |
| 4 | RandomForest | 0.9988 | 0.9983 | 0.9764 | 0.9872 | 0.9983 | 0.9887 | 24 | 347 | 0.5532 |
| 5 | DecisionTree | 0.9975 | 0.9787 | 0.9695 | 0.9741 | 0.9951 | 0.9848 | 310 | 449 | 0.8552 |
| 6 | LogisticRegression | 0.9973 | 0.9778 | 0.9662 | 0.9720 | 0.9936 | 0.9827 | 322 | 497 | 0.7540 |

### Confusion Matrix — XGBoost (Deployed Model, 300K test set)

```
                  Predicted Legit    Predicted Fraud
Actual Legit          285,280              16         ← 16 false alarms
Actual Fraud              354          14,350         ← 354 missed frauds
```

- **True Positive Rate (Recall):** 97.59% — catches 97.6 out of 100 fraud cases
- **False Positive Rate:** 0.006% — only 16 legitimate transactions flagged per 285K
- **Precision:** 99.89% — when model says fraud, it's right 99.9% of the time

### Why XGBoost Won

1. **Highest ROC-AUC (0.9992)** — best overall discrimination between fraud and legit
2. **Highest PR-AUC (0.9916)** — best performance on the imbalanced class (most important metric for fraud)
3. **Fewest false positives (16 FP)** — LightGBM and CatBoost had 20 FP each; XGBoost had only 16
4. **F1 margin** — 0.9873 vs 0.9872 for 2nd/3rd place (tiebreaker: PR-AUC + FP count)
5. **Training speed** — 45s vs 157s for RandomForest

### MLflow Run IDs

| Model | MLflow Run ID |
|---|---|
| XGBoost (deployed) | `c22d3779727144faa1658164d21b924b` |
| LightGBM | `eb8f06c0d1fe480f99d910dcd0f5be22` |
| CatBoost | `b19c4f221d414f389cf6ba0ce2137fe8` |
| RandomForest | `6d513cbeb37b43e6b66a30113ecb6e0e` |
| DecisionTree | `069de6cb1fea41f796e2d21a01e127c1` |
| LogisticRegression | `f02d0e9cce10449ebf037e1fbf9d45a6` |

To view all runs locally:
```powershell
cd ml-service
.\venv\Scripts\activate
mlflow ui --backend-store-uri sqlite:///mlflow.db --port 5001
# Open http://localhost:5001
```

---

## 7. Deployed Model Artifacts

| File | Location | Purpose |
|---|---|---|
| `fraud_pipeline.joblib` | `ml-service/saved_models/` | sklearn Pipeline (preprocessor + XGBoost). Used by FastAPI at runtime. |
| `threshold.json` | `ml-service/saved_models/` | Decision threshold `{"threshold": 0.8704, "strategy": "f2"}` |
| `feature_names.json` | `ml-service/saved_models/` | 31 feature names with num/cat split |
| `training_metrics.json` | `ml-service/trained_models/` | Full comparison metrics for all 6 models |

> **Note:** The dataset (`credit_card_fraud.parquet`, 510 MB) is **not** in the repository.  
> Place it at `ml-service/data/raw/credit_card_fraud.parquet` before retraining.

---

## 8. Retraining the Model

```powershell
cd ml-service
.\venv\Scripts\activate
python notebooks/train_credit_card.py
```

This will:
1. Load 1.5M stratified sample from `data/raw/credit_card_fraud.parquet`
2. Train all 6 models with MLflow tracking
3. Save the winning pipeline to `saved_models/fraud_pipeline.joblib`
4. Update `threshold.json`, `feature_names.json`, `training_metrics.json`

After retraining, **update Section 6 and 7 of this file** with the new metrics.

---

## 9. Local Development

### Prerequisites
- Node.js 22+, Python 3.11+, PostgreSQL 15+

### Run All Services (3 terminals)

**Terminal 1 — ML Service**
```powershell
cd ml-service
.\venv\Scripts\activate
uvicorn app.main:app --host 0.0.0.0 --port 8001
```

**Terminal 2 — Backend API**
```powershell
cd server
node src/server.js
```

**Terminal 3 — Frontend**
```powershell
cd client
npm run dev
```

Open http://localhost:5173

### Demo Credentials

| Role | Email | Password |
|---|---|---|
| Super Admin | `superadmin@bankshield.internal` | *(OTP only — leave blank)* |
| Fraud Analyst | `analyst@bankshield.in` | `Analyst@12345!` |
| Branch Manager | `manager@bankshield.internal` | `BranchManager@2025!` |
| Customer | `samdae@email.com` | `BankShield@Sam2025!` |

OTP is shown as an auto-fill chip on the login screen in development mode.

---

## 10. Project Structure

```
bankshield/
├── client/                      # React 19 + Vite frontend
│   ├── src/
│   │   ├── components/          # Shared UI (fraud, layout, ui primitives)
│   │   ├── context/             # AuthContext, ThemeContext
│   │   ├── pages/               # All page views by role
│   │   ├── services/            # Axios API client modules
│   │   └── config.js            # API base URL (injected at build)
│   ├── vercel.json              # SPA routing + API proxy to Render
│   └── .env.production          # VITE_API_URL for Vercel build
├── server/                      # Node.js + Express 5 REST API
│   ├── src/
│   │   ├── controllers/         # HTTP request handlers
│   │   ├── db/                  # PostgreSQL queries, migrations, seeds
│   │   ├── middleware/          # Auth, RBAC, rate limiting
│   │   ├── routes/              # Express routers
│   │   ├── services/            # Business logic (transactions, fraud, ML)
│   │   └── validators/          # express-validator chains
│   └── Dockerfile               # Production container
├── ml-service/                  # Python 3.11 FastAPI ML service
│   ├── app/
│   │   ├── api/routes/          # /predict, /explain, /health
│   │   ├── models/              # FraudDetector (sklearn Pipeline wrapper)
│   │   └── schemas/             # Pydantic request/response models (31 features)
│   ├── notebooks/
│   │   └── train_credit_card.py # Training script (6 models + MLflow)
│   ├── saved_models/            # Deployment artifacts (fraud_pipeline.joblib)
│   ├── trained_models/          # training_metrics.json
│   └── Dockerfile               # Production container
├── docs/
│   ├── HOW_TO_RUN.md            # Detailed run guide
│   └── CI_CD_SETUP.md           # Jenkins + Docker + Vercel + Render guide
├── Jenkinsfile                  # CI/CD pipeline (3 deploy stages)
├── render.yaml                  # Render.com blueprint (2 services)
├── docker-compose.yml           # Local full-stack Docker testing
├── vercel.json                  # Root-level Vercel config (repo-root builds)
└── PROJECT_INFO.md              # ← This file
```

---

## 11. CI/CD Pipeline (Jenkins → Vercel + Render)

```
GitHub push (main branch)
        │
        ▼
   Jenkins Pipeline
        │
        ├── Stage 1: Build Express API (Docker) → health check
        ├── Stage 2: Build FastAPI ML (Docker)   → model loaded check
        ├── Stage 3: Deploy Frontend → Vercel CLI (vercel --prod)
        ├── Stage 4: Deploy Backend  → Render API trigger
        └── Stage 5: Deploy ML Svc   → Render API trigger
```

Required Jenkins credentials: `VERCEL_TOKEN`, `VERCEL_ORG_ID`, `VERCEL_PROJECT_ID`,
`RENDER_API_KEY`, `RENDER_SERVICE_API`, `RENDER_SERVICE_ML`

---

## 12. Change Log

| Date | Change |
|---|---|
| Dec 2026 | Clean project — removed smoke tests, unused assets, placeholder pages, audit report |
| Dec 2026 | New credit-card fraud model (XGBoost, 31 features, F1=0.9873). Replaced 21-feature synthetic model |
| Dec 2026 | MLflow tracking added — 6 models compared (LR, DT, RF, XGBoost, LightGBM, CatBoost) |
| Dec 2026 | CI/CD pipeline: Jenkins + Docker + Vercel + Render |
| Nov 2026 | Graph network features added (degree_out_7d, fan_out_1h, round_trip_flag) |
| Oct 2026 | Initial deployment — React + Express + FastAPI + PostgreSQL |
