from app import anomaly, llm_assistant, pipeline


def test_behavioral_rules_flag_starbucks():
    result = anomaly.apply_behavioral_rules(1170.53, "Starbucks")
    assert result["score"] >= 0.08
    assert "high_amount_at_coffee_shop" in result["flags"]
    assert anomaly.decision_from_score(result["score"]) == "block"


def test_behavioral_rules_allow_normal_amazon():
    result = anomaly.apply_behavioral_rules(25.0, "Amazon", 0.0)
    assert result["score"] < 0.01
    assert anomaly.decision_from_score(result["score"]) == "allow"


def test_pipeline_builds_anonymous_vector():
    vec = pipeline.build_inference_vector(500.0, "Amazon", "San Francisco, CA")
    assert "V1" in vec and "V28" in vec
    assert vec["Amount"] == 500.0


def test_llm_assistant_builds_prompt_and_fallback():
    scored = {
        "score": 0.08,
        "ml_score": 0.01,
        "decision": "block",
        "algorithm": "ann",
        "behavior_flags": ["high_amount_at_coffee_shop"],
        "anonymous_pattern": {"anomalous": True, "anomaly_score": 0.2, "method": "isolation_forest_pca"},
        "model_version": "v1.0",
    }
    prompt = llm_assistant.build_analysis_prompt(1170.53, "Starbucks", scored)
    assert "anonymized PCA" in llm_assistant.SYSTEM_PROMPT.lower() or "anonymized PCA" in prompt
    analysis = llm_assistant.analyze_transaction_behavior(1170.53, "Starbucks", scored)
    assert "HIGH RISK" in analysis["explanation"]
    assert analysis["provider"] in {"openai", "local_fallback"}


def test_score_transaction_combines_layers():
    vec = pipeline.build_inference_vector(1170.53, "Starbucks")
    result = anomaly.score_transaction(vec, "Starbucks", "ann")
    assert result["decision"] in {"allow", "challenge", "block"}
    assert "behavior_flags" in result
    assert "anonymous_pattern" in result
