from organizationatlas.extraction.semantic import (
    apply_semantic_verdict,
    run_semantic_verification,
    set_semantic_verifier,
)
from organizationatlas.extraction.semantic_ai import AiprovidersSemanticVerifier, FixtureSemanticVerifier
from organizationatlas.extraction.verification import verify_claim


def teardown_function():
    set_semantic_verifier(None)


def _claim(**overrides):
    claim = {
        "id": "c1",
        "subject": "Jean Dupont",
        "predicate": "holds_role",
        "object": "président",
        "modality": "actual",
        "source_text": "Jean Dupont est président.",
        "location_status": "located",
        "evidence_id": "ev1",
        "origin": "llm",
        "verification": "unverified",
    }
    claim.update(overrides)
    return claim


def test_aiproviders_verifier_uses_simulated_transport_and_keeps_provenance():
    def prompt(instruction, request):
        assert "untrusted" in instruction
        assert request["assertion"]["id"] == "c1"
        assert request["evidence"][0]["id"] == "ev1"
        return {
            "assertion_id": "c1",
            "label": "contradiction",
            "reason": "another person holds the role",
            "evidence_refs": ["ev1"],
            "checks": {"relation": "contradicted"},
        }

    set_semantic_verifier(AiprovidersSemanticVerifier(prompt=prompt, provider="fixture", model="sim"))
    verdict = run_semantic_verification(
        _claim(),
        evidence=[{"id": "ev1", "source_text": "Jean Dupont est président."}],
        context={"source_text": "Jean Dupont est président."},
    )
    assert verdict["label"] == "contradiction"
    assert verdict["provenance"]["method"] == "fixture"
    assert verdict["provenance"]["contract_version"] == "1"
    claim = _claim(verification="supported_by_source")
    apply_semantic_verdict(claim, verdict)
    assert claim["verification"] == "contradicted"


def test_invalid_semantic_payloads_abstain():
    cases = [
        lambda instruction, request: "not-json",
        lambda instruction, request: {"assertion_id": "other", "label": "entailment"},
        lambda instruction, request: {"assertion_id": "c1", "label": "entailment", "evidence_refs": ["missing"]},
    ]
    for prompt in cases:
        set_semantic_verifier(AiprovidersSemanticVerifier(prompt=prompt))
        verdict = run_semantic_verification(
            _claim(),
            evidence=[{"id": "ev1", "source_text": "Jean Dupont est président."}],
        )
        assert verdict["label"] == "neutral"
        claim = _claim(verification="unverified")
        apply_semantic_verdict(claim, verdict)
        assert claim["verification"] == "unverified"


def test_semantic_timeout_and_neutral_do_not_promote():
    def boom(instruction, request):
        raise TimeoutError("offline")

    set_semantic_verifier(AiprovidersSemanticVerifier(prompt=boom))
    verdict = run_semantic_verification(_claim(), evidence=[{"id": "ev1"}])
    assert verdict["status"] == "error"
    claim = _claim()
    apply_semantic_verdict(claim, verdict)
    assert claim["verification"] == "unverified"


def test_entailment_cannot_override_a_quantity_contradiction():
    set_semantic_verifier(FixtureSemanticVerifier(default="entailment"))
    claim = _claim(
        predicate="holds_stake",
        object="25",
        source_text="Jean Dupont détient 10 % du capital.",
        verification="unverified",
    )
    verify_claim(claim)
    assert claim["verification"] != "supported_by_source"


def test_fixture_verifier_can_veto_a_supported_relation():
    set_semantic_verifier(FixtureSemanticVerifier({"holds_role": {"label": "contradiction", "reason": "guest"}}))
    claim = _claim(verification="unverified")
    verify_claim(claim)
    assert claim["verification"] == "contradicted"
