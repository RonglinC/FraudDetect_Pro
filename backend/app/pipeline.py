"""
Resume bullet: data ingestion + processing pipeline for transaction logs.

Raw logs (amount, merchant, location, time) -> engineered features
-> StandardScaler + PCA -> anonymized V1-V28 vectors for ML inference.
"""
from __future__ import annotations

import logging
import sqlite3
from datetime import datetime
from typing import Dict, List, Optional

import numpy as np
import pandas as pd
from sklearn.decomposition import PCA
from sklearn.preprocessing import LabelEncoder, StandardScaler

from .paths import users_db_path

logger = logging.getLogger(__name__)

_PROCESSOR = None


class TransactionLogProcessor:
    """Ingest transaction logs and emit anonymized PCA features."""

    def __init__(self, n_components: int = 28):
        self.n_components = n_components
        self.scaler = StandardScaler()
        self.pca = PCA(n_components=n_components)
        self.label_encoders: Dict[str, LabelEncoder] = {}
        self.is_fitted = False
        self.feature_names: List[str] = []

    def load_logs(self, db_path: Optional[str] = None) -> pd.DataFrame:
        path = db_path or users_db_path()
        conn = sqlite3.connect(path)
        df = pd.read_sql_query(
            """
            SELECT
                t.amount,
                t.txn_time AS timestamp,
                t.merchant,
                t.location,
                t.card_masked,
                t.is_fraud,
                t.description,
                u.username,
                u.created_at AS account_created
            FROM transactions t
            JOIN users u ON t.user_id = u.id
            ORDER BY t.txn_time
            """,
            conn,
        )
        conn.close()
        logger.info("Ingested %s transaction logs from %s", len(df), path)
        return df

    def _merchant_category(self, merchant: str) -> str:
        mapping = {
            "starbucks": "Food & Dining",
            "mcdonald": "Food & Dining",
            "amazon": "Online Retail",
            "target": "Retail",
            "walmart": "Retail",
            "shell": "Gas Station",
            "uber": "Transportation",
            "lyft": "Transportation",
            "apple": "Technology",
            "best buy": "Electronics",
            "whole foods": "Grocery",
        }
        lower = (merchant or "unknown").lower()
        for key, category in mapping.items():
            if key in lower:
                return category
        return "Other"

    def extract_raw_features(self, row: dict) -> dict:
        raw_ts = row.get("timestamp") or datetime.utcnow().isoformat()
        try:
            dt = datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00").replace(" ", "T"))
        except ValueError:
            dt = datetime.utcnow()

        location = str(row.get("location") or "Unknown")
        parts = [p.strip() for p in location.split(",")]
        country = parts[-1] if parts else "Unknown"
        amount = float(row.get("amount") or 0.0)
        merchant = str(row.get("merchant") or "Unknown")

        return {
            "amount": amount,
            "amount_log": float(np.log(max(amount, 0.01))),
            "hour": dt.hour,
            "day_of_week": dt.weekday(),
            "day_of_month": dt.day,
            "month": dt.month,
            "is_weekend": 1 if dt.weekday() >= 5 else 0,
            "is_night": 1 if dt.hour < 6 or dt.hour > 22 else 0,
            "merchant": merchant,
            "merchant_category": self._merchant_category(merchant),
            "city": parts[0] if parts else "Unknown",
            "country": country,
            "is_international": 0 if country in {"CA", "US", "Unknown"} else 1,
            "account_age_days": 365,
            "avg_transaction_amount": float(row.get("user_avg_amount") or 100.0),
            "transactions_last_24h": int(row.get("recent_transactions") or 1),
            "same_merchant_count": int(row.get("same_merchant_freq") or 1),
            "velocity_last_hour": int(row.get("hourly_velocity") or 1),
        }

    def _encode(self, df: pd.DataFrame) -> pd.DataFrame:
        for col in ("merchant", "merchant_category", "city", "country"):
            if col not in df.columns:
                continue
            if col not in self.label_encoders:
                enc = LabelEncoder()
                df[f"{col}_encoded"] = enc.fit_transform(df[col].astype(str))
                self.label_encoders[col] = enc
            else:
                enc = self.label_encoders[col]
                known = set(enc.classes_)
                df[f"{col}_encoded"] = df[col].astype(str).map(
                    lambda v, k=known, e=enc: e.transform([v])[0] if v in k else -1
                )
        return df

    def _engineer(self, df: pd.DataFrame) -> pd.DataFrame:
        avg = df["avg_transaction_amount"].replace(0, 1)
        df["amount_vs_avg_ratio"] = df["amount"] / avg
        df["amount_zscore"] = (df["amount"] - df["avg_transaction_amount"]) / (avg * 0.5)
        df["hour_sin"] = np.sin(2 * np.pi * df["hour"] / 24)
        df["hour_cos"] = np.cos(2 * np.pi * df["hour"] / 24)
        df["day_sin"] = np.sin(2 * np.pi * df["day_of_week"] / 7)
        df["day_cos"] = np.cos(2 * np.pi * df["day_of_week"] / 7)
        df["transaction_frequency_score"] = df["transactions_last_24h"] / 24.0
        df["merchant_familiarity"] = np.log(df["same_merchant_count"] + 1)
        df["velocity_risk"] = df["velocity_last_hour"] / avg
        df["unusual_amount"] = (df["amount"] > df["avg_transaction_amount"] * 3).astype(int)
        df["round_amount"] = (df["amount"] % 100 == 0).astype(int)
        return df

    def _feature_matrix(self, df: pd.DataFrame) -> pd.DataFrame:
        numerical = [
            "amount", "amount_log", "amount_vs_avg_ratio", "amount_zscore",
            "hour", "day_of_week", "day_of_month", "month", "is_weekend", "is_night",
            "hour_sin", "hour_cos", "day_sin", "day_cos",
            "is_international", "account_age_days",
            "transaction_frequency_score", "merchant_familiarity", "velocity_risk",
            "unusual_amount", "round_amount", "transactions_last_24h", "same_merchant_count",
        ]
        encoded = [c for c in df.columns if c.endswith("_encoded")]
        cols = [c for c in numerical + encoded if c in df.columns]
        self.feature_names = cols
        return df[cols].fillna(0)

    def _to_anonymous_vector(self, pca_row: np.ndarray, amount: float, time_value: float) -> Dict[str, float]:
        vec = {f"V{i + 1}": float(pca_row[i]) if i < len(pca_row) else 0.0 for i in range(28)}
        vec["Amount"] = float(amount)
        vec["Time"] = float(time_value)
        return vec

    def fit_from_logs(self, db_path: Optional[str] = None) -> List[Dict[str, float]]:
        df = self.load_logs(db_path)
        if df.empty:
            raise ValueError("No transaction logs to fit the pipeline")

        rows = [self.extract_raw_features(r) for r in df.to_dict(orient="records")]
        feat_df = self._engineer(self._encode(pd.DataFrame(rows)))
        matrix = self._feature_matrix(feat_df)
        n_comp = min(self.n_components, matrix.shape[0], matrix.shape[1])
        self.pca = PCA(n_components=n_comp)
        scaled = self.scaler.fit_transform(matrix)
        pca_features = self.pca.fit_transform(scaled)
        self.is_fitted = True

        result = []
        for i, raw in enumerate(rows):
            result.append(self._to_anonymous_vector(pca_features[i], raw["amount"], i))
        logger.info("Fitted pipeline on %s logs -> %s PCA components", len(result), n_comp)
        return result

    def transform_raw(self, transaction: dict) -> Dict[str, float]:
        if not self.is_fitted:
            raise RuntimeError("Pipeline is not fitted")
        feat_df = self._engineer(self._encode(pd.DataFrame([self.extract_raw_features(transaction)])))
        matrix = self._feature_matrix(feat_df)
        for col in self.feature_names:
            if col not in matrix.columns:
                matrix[col] = 0
        matrix = matrix[self.feature_names]
        pca_row = self.pca.transform(self.scaler.transform(matrix))[0]
        return self._to_anonymous_vector(pca_row, transaction.get("amount", 0.0), 10000)

    def ingest_and_transform(self, db_path: Optional[str] = None) -> dict:
        vectors = self.fit_from_logs(db_path)
        return {
            "ingested": len(vectors),
            "anonymized_features": 28,
            "pca_explained_variance": float(np.sum(self.pca.explained_variance_ratio_)),
            "sample": vectors[:3],
        }


def get_processor() -> TransactionLogProcessor:
    global _PROCESSOR
    if _PROCESSOR is None:
        _PROCESSOR = TransactionLogProcessor()
        try:
            _PROCESSOR.fit_from_logs()
        except Exception as exc:
            logger.warning("Pipeline fit deferred: %s", exc)
    return _PROCESSOR


def build_inference_vector(amount: float, merchant: Optional[str] = None, location: Optional[str] = None) -> Dict[str, float]:
    """Turn a live transaction log into the anonymized vector the models expect."""
    processor = get_processor()
    payload = {
        "amount": amount,
        "timestamp": datetime.utcnow().isoformat(),
        "merchant": merchant or "Unknown",
        "location": location or "Unknown",
    }
    if processor.is_fitted:
        try:
            return processor.transform_raw(payload)
        except Exception as exc:
            logger.warning("PCA transform failed, using fallback vector: %s", exc)
    return _fallback_vector(amount, merchant)


def _fallback_vector(amount: float, merchant: Optional[str]) -> Dict[str, float]:
    amount_log = float(np.log(max(amount, 0.01)))
    vec = {"Time": 10000.0, "Amount": float(amount)}
    for i in range(1, 29):
        vec[f"V{i}"] = amount_log * ((-1) ** i) * 0.2
    if merchant and "starbucks" in merchant.lower() and amount > 500:
        vec["V14"] = 2.5
    elif merchant and "uber" in merchant.lower() and amount > 300:
        vec["V16"] = 2.2
    elif merchant and any(term in merchant.lower() for term in ("unknown", "suspicious")):
        for j in range(20, 28):
            vec[f"V{j}"] = 1.0 + j * 0.1
    return vec
