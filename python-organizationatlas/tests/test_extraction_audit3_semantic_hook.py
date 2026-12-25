from organizationatlas.extraction.assertions import finalize_assertions
from organizationatlas.extraction.semantic import (
    apply_semantic_verdict,
    run_semantic_verification,
    semantic_verification_enabled,
    set_semantic_verifier,
)
from organizationatlas.extraction.verification import verify_claim


def _located_claim(**overrides):
    claim = {
        "subject": "Jean Dupont",
        "predicate": "holds_role",
        "object": "président",
        "modality": "actual",
        "source_text": "Jean Dupont est nommé président.",
        "location_status": "located",
        "origin": "llm",
        "verification": "unverified",
    }
    claim.update(overrides)
    return claim


def teardown_function():
    set_semantic_verifier(None)


def test_semantic_verifier_is_disabled_by_default():
    assert semantic_verification_enabled() is False
    verdict = run_semantic_verification(_located_claim())
    assert verdict["status"] == "disabled"


def test_semantic_entailment_cannot_promote_a_deterministically_unsupported_claim():
    class Verifier:
        def verify(self, claim, evidence, context):
            return {"label": "entailment", "reason": "looks_true"}

    set_semantic_verifier(Verifier())
    claim = _located_claim(
        source_text="Jean Dupont est invité à la réunion.",
        verification="unsupported",
    )
    apply_semantic_verdict(claim, {"label": "entailment", "status": "ok"})
    assert claim["verification"] == "unsupported"


def test_semantic_contradiction_can_downgrade_a_supported_claim():
    claim = _located_claim(verification="supported_by_source")
    apply_semantic_verdict(claim, {"label": "contradiction", "status": "ok", "reason": "nli"})
    assert claim["verification"] == "contradicted"


def test_semantic_errors_and_neutral_answers_abstain():
    class Broken:
        def verify(self, claim, evidence, context):
            raise RuntimeError("offline")

    set_semantic_verifier(Broken())
    verdict = run_semantic_verification(_located_claim())
    assert verdict["label"] == "neutral"
    claim = _located_claim(verification="unverified")
    apply_semantic_verdict(claim, verdict)
    assert claim["verification"] == "unverified"


def test_verify_claim_keeps_deterministic_blocks_when_a_verifier_is_installed():
    class Verifier:
        def verify(self, claim, evidence, context):
            return {"label": "entailment"}

    set_semantic_verifier(Verifier())
    claim = _located_claim(source_text="Jean Dupont n’est pas président.")
    verify_claim(claim)
    assert claim["verification"] != "supported_by_source"
    result = finalize_assertions(
        {
            "claims": [claim],
            "evidence": [],
            "facts": [],
            "officers": [],
            "relations": [],
        },
        ["Jean Dupont n’est pas président."],
    )
    assert all(
        item.get("verification") != "supported_by_source"
        for item in result["claims"]
        if item.get("predicate") == "holds_role"
    )
