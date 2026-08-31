"""
Resume bullet: REST APIs that process transaction data and return risk scores
for downstream consumers (homepage, chatbot, other services).
"""
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from .. import anomaly, llm_assistant, ml_models, pipeline

router = APIRouter(tags=["platform"])


class RawTransaction(BaseModel):
    amount: float
    merchant: Optional[str] = None
    location: Optional[str] = None
    Time: Optional[float] = None


class LLMAnalyzeRequest(BaseModel):
    amount: float
    merchant: Optional[str] = None
    location: Optional[str] = None
    user_id: Optional[str] = None
    algorithm: Optional[str] = None


@router.post("/pipeline/ingest")
def ingest_transaction_logs():
    processor = pipeline.get_processor()
    try:
        result = processor.ingest_and_transform()
        anomaly.fit_anonymous_detector(processor.fit_from_logs())
        return {"status": "ok", **result}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/pipeline/transform")
def transform_transaction(txn: RawTransaction):
    vec = pipeline.build_inference_vector(txn.amount, txn.merchant, txn.location)
    return {"vector": vec, "anonymized": True}


@router.get("/anomalies/patterns")
def anonymous_patterns(amount: float = Query(...), merchant: Optional[str] = None):
    vec = pipeline.build_inference_vector(amount, merchant)
    scored = anomaly.score_transaction(vec, merchant)
    return scored


@router.post("/llm/analyze")
def llm_analyze(req: LLMAnalyzeRequest):
    vec = pipeline.build_inference_vector(req.amount, req.merchant, req.location)
    scored = anomaly.score_transaction(vec, req.merchant, req.algorithm)
    analysis = llm_assistant.analyze_transaction_behavior(
        req.amount, req.merchant, scored, {"user_id": req.user_id} if req.user_id else None
    )
    return {**scored, **analysis}


@router.get("/metrics")
def metrics(algorithm: Optional[str] = None):
    return ml_models.get_metrics(algorithm)
