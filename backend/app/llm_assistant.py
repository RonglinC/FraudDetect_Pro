"""
Resume bullet: LLM-assisted platform to analyze transaction behavior
and identify anomalous patterns in anonymized features.

Same interface for OpenAI-compatible LLMs and the local fallback,
so the chatbot always goes through this analysis layer.
"""
from __future__ import annotations

import json
import os
from typing import Optional

import httpx

SYSTEM_PROMPT = """You are a fraud-detection assistant.
Analyze transaction behavior and identify anomalous patterns.
The V1-V28 values are anonymized PCA features (no raw PII).
Return a concise analyst summary covering: risk, why it looks anomalous,
and allow / review / block. Use the provided scores and behavior flags.
"""


def build_analysis_prompt(
    amount: float,
    merchant: Optional[str],
    score_result: dict,
    user_context: Optional[dict] = None,
) -> str:
    anonymous = score_result.get("anonymous_pattern") or {}
    context = user_context or {}
    return (
        f"Transaction: ${amount:.2f} at {merchant or 'Unknown'}\n"
        f"ML score: {score_result.get('ml_score', 0):.4f}\n"
        f"Final risk score: {score_result.get('score', 0):.4f}\n"
        f"Decision: {score_result.get('decision')}\n"
        f"Algorithm: {score_result.get('algorithm')}\n"
        f"Behavior flags: {score_result.get('behavior_flags')}\n"
        f"Anonymous PCA outlier: {anonymous.get('anomalous')} "
        f"(score={anonymous.get('anomaly_score', 0):.4f}, method={anonymous.get('method')})\n"
        f"User context: {json.dumps(context, default=str)}\n"
        "Identify anomalous patterns and recommend next action."
    )


def _call_openai(prompt: str) -> Optional[str]:
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        return None
    base = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.environ.get("LLM_MODEL", "gpt-4o-mini")
    try:
        resp = httpx.post(
            f"{base}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": model,
                "temperature": 0.2,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": prompt},
                ],
            },
            timeout=20.0,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"]
    except Exception:
        return None


def _local_completion(prompt: str, score_result: dict, amount: float, merchant: Optional[str]) -> str:
    """Deterministic analyst write-up used when no LLM key is configured."""
    decision = score_result.get("decision", "allow")
    score = float(score_result.get("score") or 0)
    flags = score_result.get("behavior_flags") or []
    anonymous = score_result.get("anonymous_pattern") or {}
    merchant_info = f" at {merchant}" if merchant else ""

    if decision == "allow":
        status, advice, level = "LEGITIMATE", "This transaction appears safe to proceed.", "LOW RISK"
    elif decision == "challenge":
        status, advice, level = "REQUIRES REVIEW", "Additional verification recommended.", "MEDIUM RISK"
    else:
        status, advice, level = "HIGH RISK", "This transaction should be blocked immediately.", "HIGH RISK"

    flag_text = ", ".join(flags) if flags else "none"
    pca_text = "yes" if anonymous.get("anomalous") else "no"
    return (
        f"**Transaction Analysis Complete**\n\n"
        f"**Transaction Details**\n"
        f"• Amount: ${amount:.2f}{merchant_info}\n"
        f"• Algorithm: {str(score_result.get('algorithm', 'ann')).upper()}\n"
        f"• Risk Score: {score:.1%}\n\n"
        f"**Risk Assessment**\n"
        f"• Status: {status}\n"
        f"• Risk Level: {level}\n"
        f"• Behavior flags: {flag_text}\n"
        f"• Anomalous pattern in anonymized PCA features: {pca_text}\n\n"
        f"**Recommendation**\n{advice}\n\n"
        f"**Technical Details**\n"
        f"• Model Version: {score_result.get('model_version', 'v1.0')}\n"
        f"• Analysis: LLM-assisted ({'openai' if os.environ.get('OPENAI_API_KEY') else 'local fallback'})\n"
    )


def analyze_transaction_behavior(
    amount: float,
    merchant: Optional[str],
    score_result: dict,
    user_context: Optional[dict] = None,
) -> dict:
    prompt = build_analysis_prompt(amount, merchant, score_result, user_context)
    llm_text = _call_openai(prompt)
    used = "openai" if llm_text else "local_fallback"
    explanation = llm_text or _local_completion(prompt, score_result, amount, merchant)
    return {
        "provider": used,
        "prompt": prompt,
        "system_prompt": SYSTEM_PROMPT,
        "explanation": explanation,
    }
