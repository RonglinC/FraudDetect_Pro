from fastapi import FastAPI, Query, HTTPException
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from typing import Optional
import sqlite3
import logging

from . import anomaly, ml_models, pipeline
from .routes_auth_poc import router as auth_poc_router
from .routers.chatbot import router as chatbot_router
from .routers.platform import router as platform_router
from .paths import users_db_path

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

app = FastAPI(title="Login Fraud Scoring POC")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Dev; restrict in production
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include routers
app.include_router(auth_poc_router)
app.include_router(chatbot_router)
app.include_router(platform_router)

# ----------------------------
# Database
# ----------------------------
DB_PATH = users_db_path()

# ----------------------------
# Startup: load/train ANN model
# ----------------------------
@app.on_event("startup")
def train_models_on_startup():
    """Load pickled models; fit the log pipeline and anonymous-pattern detector."""
    success = ml_models.train_algorithm("ann", force_retrain=False)
    if success:
        logger.info("Startup: ANN model ready")
    else:
        logger.error("Startup: Failed to load/train ANN model")
    try:
        processor = pipeline.get_processor()
        if processor.is_fitted:
            vectors = processor.fit_from_logs()
            anomaly.fit_anonymous_detector(vectors)
            logger.info("Startup: ingestion pipeline and IsolationForest ready")
    except Exception as exc:
        logger.warning("Startup: pipeline/anomaly init skipped: %s", exc)

# ----------------------------
# User Authentication
# ----------------------------
@app.post("/login_user")
def login_user(payload: dict):
    username = payload.get("username")
    password = payload.get("password")

    if not username or not password:
        raise HTTPException(status_code=400, detail="Missing username or password")

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT id FROM users WHERE username=? AND password=?", (username, password))
    row = cur.fetchone()
    conn.close()

    if not row:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    return {"user_id": row[0]}

# ----------------------------
# Transaction Endpoints
# ----------------------------
@app.get("/transactions/{user_id}")
def get_transactions(user_id: int):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT * FROM transactions WHERE user_id=?", (user_id,))
    columns = [desc[0] for desc in cur.description]
    data = [dict(zip(columns, row)) for row in cur.fetchall()]
    conn.close()
    return {"transactions": data}

@app.get("/transactions/by_username/{username}")
def get_transactions_by_username(username: str):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT id FROM users WHERE username=?", (username,))
    user = cur.fetchone()
    if not user:
        conn.close()
        raise HTTPException(status_code=404, detail="User not found")
    user_id = user[0]
    cur.execute("SELECT * FROM transactions WHERE user_id=?", (user_id,))
    columns = [desc[0] for desc in cur.description]
    data = [dict(zip(columns, row)) for row in cur.fetchall()]
    conn.close()
    return {"transactions": data}

# ----------------------------
# Fraud Detection
# ----------------------------
@app.post("/detect_fraud/{user_id}")
def detect_fraud(user_id: int):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT * FROM transactions WHERE user_id=?", (user_id,))
    rows = cur.fetchall()
    conn.close()

    if not rows:
        raise HTTPException(status_code=404, detail="No transactions found for this user")

    # Prepare features (skip id and user_id)
    try:
        feature_matrix = [list(map(float, r[2:])) for r in rows]
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Error preparing features: {e}")

    algo = ml_models._active_algorithm
    if not ml_models.is_ready(algo):
        raise HTTPException(status_code=503, detail=f"Model {algo} not loaded")

    predictions = []
    for features in feature_matrix:
        payload = {f"feature_{i}": val for i, val in enumerate(features)}
        result = ml_models.predict_fraud(payload, algo)
        predictions.append({
            "score": result["score"],
            "decision": (
                "allow" if result["score"] < 0.25
                else "challenge" if result["score"] < 0.6
                else "block"
            ),
            "confidence": result["confidence"],
            "algorithm": result["algorithm"]
        })

    return {"user_id": user_id, "results": predictions}

# ----------------------------
# Homepage transactions for template
# ----------------------------
@app.get("/homepage/transactions/{username}")
def get_homepage_transactions(username: str, limit: int = Query(10, ge=1, le=50)):
    try:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute("SELECT id FROM users WHERE username = ?", (username,))
        user_row = cur.fetchone()
        if not user_row:
            conn.close()
            raise HTTPException(status_code=404, detail="User not found")

        cur.execute("""
            SELECT id, txn_time, amount, merchant, location, is_fraud
            FROM transactions
            WHERE user_id = ?
            ORDER BY txn_time DESC
            LIMIT ?
        """, (user_row["id"], limit))

        transactions = []
        for row in cur.fetchall():
            transactions.append([
                row["id"],
                row["txn_time"][:16].replace("T", " "),
                f"{row['amount']:.2f}",
                row["merchant"] or "Unknown",
                row["location"] or "Unknown",
                "FRAUD" if row["is_fraud"] else "SAFE"
            ])
        conn.close()
        return transactions
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")

# ----------------------------
# Score endpoint
# ----------------------------
@app.post("/score")
async def score(payload: dict, algorithm: Optional[str] = Query(None)):
    algo = algorithm or ml_models._active_algorithm
    merchant = payload.get("merchant") or payload.get("Merchant")

    if "V1" not in payload and "Amount" in payload:
        payload = {
            **pipeline.build_inference_vector(
                float(payload.get("Amount", 0)),
                merchant,
                payload.get("location"),
            ),
            **{k: v for k, v in payload.items() if k in ("merchant", "location")},
        }

    try:
        result = anomaly.score_transaction(payload, merchant, algo)
    except Exception as e:
        return JSONResponse(status_code=400, content={"error": str(e)})

    return {
        "score": result["score"],
        "decision": result["decision"],
        "algorithm": result["algorithm"],
        "confidence": result["confidence"],
        "behavior_flags": result["behavior_flags"],
        "anonymous_pattern": result["anonymous_pattern"],
        "model_version": result["model_version"],
    }

# ----------------------------
# List available algorithms
# ----------------------------
@app.get("/algorithms")
async def list_algorithms():
    available = ml_models.get_available_algorithms()
    return {
        "algorithms": ["ann", "svm", "knn"],
        "available": available,
        "active": ml_models._active_algorithm
    }

# ----------------------------
# Train a model on-demand
# ----------------------------
@app.post("/train/{algorithm}")
async def train_model(algorithm: str, force_retrain: bool = Query(False)):
    if algorithm not in ["ann", "svm", "knn"]:
        return JSONResponse(status_code=400, content={"error": f"Unknown algorithm: {algorithm}"})

    success = ml_models.train_algorithm(algorithm, force_retrain=force_retrain)
    if success:
        metrics = ml_models.get_metrics(algorithm)
        return {"status": "success", "algorithm": algorithm, "metrics": metrics}
    else:
        return JSONResponse(status_code=500, content={"error": f"Training failed for {algorithm}"})

# ----------------------------
# Select active algorithm
# ----------------------------
@app.post("/select/{algorithm}")
async def select_algorithm(algorithm: str):
    if algorithm not in ["ann", "svm", "knn"]:
        return JSONResponse(status_code=400, content={"error": f"Unknown algorithm: {algorithm}"})

    success = ml_models.set_active_algorithm(algorithm)
    if success:
        return {
            "status": "success",
            "active_algorithm": algorithm,
            "message": f"{algorithm.upper()} is now the active algorithm"
        }
    else:
        return JSONResponse(status_code=500, content={"error": f"Failed to activate {algorithm}"})

# ----------------------------
# Healthcheck
# ----------------------------
@app.get("/healthz")
def health():
    return {"status": "ok"}
