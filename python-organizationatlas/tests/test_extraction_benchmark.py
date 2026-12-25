import json
from pathlib import Path

from organizationatlas.extraction import extract_text, score_gold
from organizationatlas.extraction.benchmark import main, run_benchmark
from organizationatlas.extraction.factuality import holding_promotable

GOLD_DIR = Path(__file__).parent / "corpus" / "gold"
RESERVED_DIR = Path(__file__).parent / "corpus" / "reserved"


def _cases():
    payload = json.loads((GOLD_DIR / "annotations.json").read_text(encoding="utf-8"))
    return list(payload["cases"])


def test_gold_corpus_files_match_the_index():
    cases = _cases()
    assert len(cases) >= 12
    families = {case["family"] for case in cases}
    assert {"minutes", "ocr", "pdf", "unknown"} <= families
    for case in cases:
        path = GOLD_DIR / case["text_file"]
        assert path.is_file(), case["id"]
        gold = case["gold"]
        assert "assertions" in gold
        for assertion in gold["assertions"]:
            assert assertion.get("predicate")
            assert assertion.get("subject") is not None


def test_empty_extraction_is_not_scored_as_correct_when_gold_expects_assertions():
    scored = score_gold(
        {"claims": [], "facts": [], "dates": []}, {"assertions": [{"subject": "nomination", "predicate": "mentioned"}]}
    )
    assert scored["empty_extraction"] is True
    assert scored["assertions"]["f1"] == 0
    empty_gold = score_gold({"claims": [], "facts": [], "dates": []}, {"assertions": []})
    assert empty_gold["empty_extraction"] is False
    assert empty_gold["assertions"]["f1"] == 1


def test_gold_critical_cases_do_not_promote_forbidden_facts():
    for case in _cases():
        if not str(case["text_file"]).endswith(".txt"):
            continue
        text = (GOLD_DIR / case["text_file"]).read_text(encoding="utf-8")
        scored = score_gold(extract_text(text), case["gold"], text)
        assert scored["critical_ok"], case["id"]
        assert not scored["false_positive_events"], case["id"]
        assert not scored["false_positive_officers"], case["id"]
        if case.get("critical"):
            assert scored["assertions"]["f1"] == 1.0, case["id"]


def test_benchmark_is_disabled_until_run_is_requested():
    assert main([]) == 2
    assert main(["--corpus", str(GOLD_DIR)]) == 2


def test_benchmark_runs_nlp_fixtures_without_live_calls():
    report = run_benchmark(GOLD_DIR, modes=("nlp_only", "hybrid"), live=False)
    assert report["live"] is False
    assert report["critical_failures"] == []
    hybrid = [case["modes"]["hybrid"] for case in report["cases"] if "hybrid" in case.get("modes", {})]
    assert hybrid
    assert all(item.get("reason") == "live_disabled" for item in hybrid)
    assert report["skipped_live"] == len(hybrid)
    assert "empty_extractions" in report
    assert "fallbacks" in report
    assert "evidence_unlocated" in report


def test_live_benchmark_requires_a_cost_budget():
    try:
        run_benchmark(GOLD_DIR, modes=("hybrid",), live=True)
    except ValueError as exc:
        assert "budget" in str(exc)
    else:
        raise AssertionError("Live benchmark ran without a cost budget.")


def test_live_benchmark_requires_a_configured_provider():
    try:
        run_benchmark(GOLD_DIR, modes=("hybrid",), live=True, max_cost=1.0, max_cases=1)
    except Exception as exc:
        assert (
            "provider" in str(exc).casefold()
            or "aiproviders" in str(exc).casefold()
            or "configured" in str(exc).casefold()
        )
    else:
        raise AssertionError("Live benchmark ran without a configured provider.")


def test_fixture_mode_scores_simulated_llm_without_network():
    fixture = {
        "f03_authorized_capital": {
            "extracted": {
                "entities": [],
                "officers": [],
                "stakeholders": [],
                "claims": [
                    {
                        "subject": "augmentation de capital",
                        "predicate": "mentioned",
                        "object": "",
                        "modality": "authorized",
                        "source_text": "L'assemblée générale autorise le président à procéder à une augmentation de capital.",
                        "page": 1,
                    }
                ],
            }
        }
    }
    report = run_benchmark(GOLD_DIR, modes=("llm_only",), fixture=fixture, max_cases=20)
    scored = next(case for case in report["cases"] if case["id"] == "f03_authorized_capital")
    assert scored["modes"]["llm_only"]["status"] == "scored"
    assert scored["modes"]["llm_only"]["score"]["critical_ok"] is True


def test_gold_fixture_mode_blocks_simulated_llm_errors():
    fixture = json.loads((GOLD_DIR / "fixtures.json").read_text(encoding="utf-8"))
    report = run_benchmark(GOLD_DIR, modes=("llm_only",), fixture=fixture, max_cases=50)
    scored = [
        case
        for case in report["cases"]
        if case["id"] in fixture and case.get("modes", {}).get("llm_only", {}).get("status") == "scored"
    ]
    assert scored
    assert report["critical_failures"] == []
    for case in scored:
        score = case["modes"]["llm_only"]["score"]
        assert score["critical_ok"], case["id"]
        assert not score["false_positive_events"], case["id"]
        assert not score["false_positive_officers"], case["id"]


def test_reserved_cases_keep_false_promotions_blocked():
    payload = json.loads((RESERVED_DIR / "annotations.json").read_text(encoding="utf-8"))
    for case in payload["cases"]:
        result = extract_text(case["text"])
        officers = {(str(item.get("name") or ""), str(item.get("role") or "")) for item in result.get("officers") or []}
        for forbidden in case.get("forbidden_officers") or []:
            assert (forbidden["name"], forbidden["role"]) not in officers, case["id"]
        actual_events = {
            str(fact.get("normalized_value") or "")
            for fact in result.get("facts") or []
            if fact.get("category") == "event" and str(fact.get("modality") or "") in {"actual", "decided"}
        }
        for event in case.get("forbidden_actual_events") or []:
            assert event not in actual_events, case["id"]
        holdings = [claim for claim in result.get("claims") or [] if claim.get("predicate") == "holds_stake"]
        for forbidden in case.get("forbidden_holdings") or []:
            assert not any(
                claim.get("subject") == forbidden["name"]
                and str(claim.get("object") or "") == forbidden["percentage"]
                and holding_promotable(
                    str(claim.get("source_text") or case["text"]),
                    str(claim.get("object") or ""),
                    str((claim.get("qualifiers") or {}).get("basis") or ""),
                    subject=str(claim.get("subject") or ""),
                )
                for claim in holdings
            ), case["id"]
        for required in case.get("required_holdings") or []:
            assert any(
                claim.get("subject") == required["name"]
                and str(claim.get("object") or "").replace(",", ".") == required["percentage"]
                and str((claim.get("qualifiers") or {}).get("basis") or "") == required["basis"]
                and claim.get("verification") == "supported_by_source"
                for claim in holdings
            ), case["id"]
        for required in case.get("required_events") or []:
            assert any(
                fact.get("normalized_value") == required["name"] and fact.get("modality") == required["modality"]
                for fact in result.get("facts") or []
            ), case["id"]
        officers = {(str(item.get("name") or ""), str(item.get("role") or "")) for item in result.get("officers") or []}
        for required in case.get("required_officers") or []:
            supported = any(
                claim.get("predicate") in {"holds_role", "appointed_as"}
                and claim.get("subject") == required["name"]
                and str(claim.get("object") or "").casefold() == required["role"].casefold()
                and claim.get("verification") == "supported_by_source"
                for claim in result.get("claims") or []
            )
            if officers or supported:
                assert (required["name"], required["role"]) in officers or supported, case["id"]


def test_gold_fixtures_cover_every_annotated_case():
    fixture = json.loads((GOLD_DIR / "fixtures.json").read_text(encoding="utf-8"))
    missing = [case["id"] for case in _cases() if case["id"] not in fixture]
    assert missing == []


def test_offline_matrix_e_runs_with_simulated_nli():
    fixture = json.loads((GOLD_DIR / "fixtures.json").read_text(encoding="utf-8"))
    report = run_benchmark(
        GOLD_DIR,
        fixture=fixture,
        matrix=("E",),
        max_cases=50,
        semantic_fixture={"holds_role": {"label": "neutral"}},
    )
    assert report["live"] is False
    assert set(report["matrix"]) == {"E"}
    assert report["critical_failures"] == []
    skipped = [
        case["id"]
        for case in report["matrix"]["E"]["cases"]
        if any(mode.get("reason") == "live_disabled" for mode in (case.get("modes") or {}).values())
    ]
    assert skipped == []
    assert report["matrix"]["E"]["skipped_live"] == 0


def test_offline_matrix_a_to_d_runs_without_live_calls():
    fixture = json.loads((GOLD_DIR / "fixtures.json").read_text(encoding="utf-8"))
    report = run_benchmark(
        GOLD_DIR,
        fixture=fixture,
        matrix=("A", "B", "C", "D"),
        max_cases=50,
        semantic_fixture={"holds_role": {"label": "neutral"}},
    )
    assert report["live"] is False
    assert set(report["matrix"]) == {"A", "B", "C", "D"}
    assert report["critical_failures"] == []
    for key in ("B", "C", "D"):
        skipped = [
            case["id"]
            for case in report["matrix"][key]["cases"]
            if any(mode.get("reason") == "live_disabled" for mode in (case.get("modes") or {}).values())
        ]
        assert skipped == []
        assert report["matrix"][key]["skipped_live"] == 0
    reserved = run_benchmark(RESERVED_DIR, modes=("nlp_only",), matrix=("A",), max_cases=20)
    assert reserved["matrix"]["A"]["live"] is False


def test_live_benchmark_stops_when_cost_is_unknown(monkeypatch):
    from organizationatlas.extraction import benchmark as benchmark_mod

    monkeypatch.setattr(benchmark_mod, "_ensure_live_provider", lambda provider: None)

    def fake_extract(*args, **kwargs):
        return extract_text("L'assemblée générale s'est tenue le 15 juin 2026.")

    monkeypatch.setattr(benchmark_mod, "_extract_case", fake_extract)
    try:
        run_benchmark(GOLD_DIR, modes=("hybrid",), live=True, max_cost=0.25, max_cases=1)
    except ValueError as exc:
        assert "unknown" in str(exc)
    else:
        raise AssertionError("Live benchmark continued with unknown cost.")


def test_live_benchmark_estimates_cost_from_tokens(monkeypatch):
    from organizationatlas.extraction import benchmark as benchmark_mod

    monkeypatch.setattr(benchmark_mod, "_ensure_live_provider", lambda provider: None)

    def fake_extract(*args, **kwargs):
        result = extract_text("L'assemblée générale s'est tenue le 15 juin 2026.")
        result["ai"] = {"status": "applied", "provider": "groq", "model": "openai/gpt-oss-120b"}
        result["metrics"] = {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120, "total_cost": None}
        return result

    monkeypatch.setattr(benchmark_mod, "_extract_case", fake_extract)
    report = run_benchmark(GOLD_DIR, modes=("hybrid",), live=True, max_cost=0.25, max_cases=1, provider="groq")
    assert report["unknown_usage"] is False
    assert report["spent"] > 0


def test_live_benchmark_reports_provider_errors(monkeypatch):
    from organizationatlas.extraction import benchmark as benchmark_mod

    monkeypatch.setattr(benchmark_mod, "_ensure_live_provider", lambda provider: None)

    def fake_extract(*args, **kwargs):
        result = extract_text("L'assemblée générale s'est tenue le 15 juin 2026.")
        result["ai"] = {"status": "error", "error": "rate limited", "provider": "groq"}
        return result

    monkeypatch.setattr(benchmark_mod, "_extract_case", fake_extract)
    try:
        run_benchmark(GOLD_DIR, modes=("hybrid",), live=True, max_cost=0.25, max_cases=1, provider="groq")
    except ValueError as exc:
        assert "rate limited" in str(exc)
    else:
        raise AssertionError("Live benchmark hid the provider error.")


def test_live_matrix_d_uses_the_aiproviders_verifier(monkeypatch):
    from organizationatlas.extraction import benchmark as benchmark_mod
    from organizationatlas.extraction.semantic import get_semantic_verifier

    seen = {}

    class RecordingVerifier:
        usage = {"total_cost": 0.01, "total_tokens": 12}

        def verify(self, claim, evidence, context):
            seen["called"] = True
            return {
                "assertion_id": claim.get("id") or "",
                "label": "neutral",
                "reason": "recorded",
                "evidence_refs": [item.get("id") for item in evidence if item.get("id")],
            }

    monkeypatch.setattr(benchmark_mod, "_ensure_live_provider", lambda provider: None)

    def recording_verifier(provider=""):
        seen["provider"] = provider
        return RecordingVerifier()

    monkeypatch.setattr(benchmark_mod, "AiprovidersSemanticVerifier", recording_verifier)

    def fake_extract(*args, **kwargs):
        result = extract_text("Jean Dupont est président.")
        result["ai"] = {"status": "applied", "provider": "groq", "model": "sim"}
        result["metrics"] = {"total_cost": 0.01, "total_tokens": 20, "ai_ms": 5}
        return result

    monkeypatch.setattr(benchmark_mod, "_extract_case", fake_extract)
    report = run_benchmark(
        GOLD_DIR,
        live=True,
        max_cost=1.0,
        max_cases=1,
        matrix=("D",),
        provider="groq",
    )
    assert seen.get("provider") == "groq"
    assert report["matrix"]["D"]["live"] is True
    assert report["matrix"]["D"]["cases"][0]["modes"]["hybrid"]["duration_ms"] == 5
    assert get_semantic_verifier() is None
