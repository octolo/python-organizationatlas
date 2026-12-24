from organizationatlas.extraction import enhance_extraction, extract_text
from organizationatlas.extraction import ai as extraction_ai


TEXT = "M. Jean Dupont, directeur général, a signé le procès-verbal."


def test_default_mode_is_nlp_only_and_records_metrics():
    result = extract_text(TEXT)

    assert result["mode"] == "nlp_only"
    assert "Jean Dupont" in result["names"]
    assert result["metrics"]["mode"] == "nlp_only"
    assert result["metrics"]["nlp_ms"] >= 0
    assert result["metrics"]["facts"] == len(result["facts"])
    assert result["representation"]["pages"][0]["text"]


def test_llm_only_keeps_the_same_representation_without_nlp_facts():
    nlp = extract_text(TEXT, mode="nlp_only")
    llm = extract_text(TEXT, mode="llm_only")

    assert llm["mode"] == "llm_only"
    assert llm["facts"] == []
    assert llm["names"] == []
    assert llm["representation"]["pages"][0]["text"] == nlp["representation"]["pages"][0]["text"]
    assert llm["metrics"]["nlp_ms"] >= 0


def test_hybrid_sends_nlp_candidates_to_the_provider(monkeypatch):
    seen = {}

    def fake_run(intent, instruction, pages, **kwargs):
        seen["include_candidates"] = kwargs.get("include_candidates")
        seen["candidate_count"] = len((kwargs.get("result") or {}).get("facts") or [])
        return ({"extracted": {"entities": []}}, "fake", False, False)

    monkeypatch.setattr(extraction_ai, "_run_intent", fake_run)
    result = extract_text(TEXT, mode="hybrid")
    enhanced = enhance_extraction(result, [TEXT], enabled=True, mode="hybrid")

    assert seen["include_candidates"] is True
    assert seen["candidate_count"] > 0
    assert enhanced["mode"] == "hybrid"
    assert enhanced["ai"]["status"] == "applied"
    assert "Jean Dupont" in enhanced["names"]
    assert "ai_ms" in enhanced["metrics"]


def test_llm_only_extracts_from_ai_without_nlp_candidates(monkeypatch):
    seen = {}

    def fake_run(intent, instruction, pages, **kwargs):
        seen["include_candidates"] = kwargs.get("include_candidates")
        return (
            {
                "extracted": {
                    "entities": [
                        {
                            "kind": "person",
                            "name": "Jean Dupont",
                            "source_text": TEXT,
                            "page": 1,
                        }
                    ]
                }
            },
            "fake",
            False,
            False,
        )

    monkeypatch.setattr(extraction_ai, "_run_intent", fake_run)
    result = extract_text(TEXT, mode="llm_only")
    enhanced = enhance_extraction(result, [TEXT], enabled=True, mode="llm_only")

    assert seen["include_candidates"] is False
    assert enhanced["mode"] == "llm_only"
    assert "Jean Dupont" in enhanced["names"]
    assert all(fact.get("rule") == "ai.aiproviders" for fact in enhanced["facts"] if fact["category"] == "person")


def test_llm_only_falls_back_to_nlp_when_ai_is_unavailable(monkeypatch):
    def missing_provider(provider=""):
        raise extraction_ai._AIUnavailable("No configured AI provider is available.")

    monkeypatch.setattr(extraction_ai, "_ready_providers", missing_provider)
    result = extract_text(TEXT, mode="llm_only")
    enhanced = enhance_extraction(result, [TEXT], enabled=True, mode="llm_only")

    assert enhanced["ai"]["status"] == "unavailable"
    assert enhanced["metrics"]["fallback"] == "nlp_only"
    assert "Jean Dupont" in enhanced["names"]


def test_nlp_only_does_not_call_ai_even_when_enabled(monkeypatch):
    def fail_run(*args, **kwargs):
        raise AssertionError("nlp_only must not call the AI provider.")

    monkeypatch.setattr(extraction_ai, "_run_intent", fail_run)
    result = extract_text(TEXT, mode="nlp_only")
    enhanced = enhance_extraction(result, [TEXT], enabled=True, mode="nlp_only")

    assert enhanced == result
    assert "Jean Dupont" in enhanced["names"]
