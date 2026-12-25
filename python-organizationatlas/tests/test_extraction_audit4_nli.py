from organizationatlas.extraction.semantic import (
    apply_semantic_verdict,
    run_semantic_verification,
    set_semantic_verifier,
)
from organizationatlas.extraction.semantic_nli import (
    DEFAULT_NLI_MODEL,
    NliSemanticVerifier,
    normalize_nli_label,
    verbalize_claim,
)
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
        "origin": "nlp",
        "verification": "unverified",
    }
    claim.update(overrides)
    return claim


def test_nli_stays_disabled_until_a_verifier_is_installed():
    verdict = run_semantic_verification(_claim(), evidence=[{"id": "ev1", "source_text": "Jean Dupont est président."}])
    assert verdict["status"] == "disabled"
    assert NliSemanticVerifier().model == DEFAULT_NLI_MODEL


def test_nli_verbalizes_role_and_holding_hypotheses():
    assert verbalize_claim(_claim()) == "Jean Dupont est président."
    assert (
        verbalize_claim(_claim(predicate="holds_stake", object="25", qualifiers={"basis": "capital"}))
        == "Jean Dupont détient 25% du capital."
    )


def test_nli_unknown_labels_stay_neutral():
    assert normalize_nli_label("ENTAILMENT") == "entailment"
    assert normalize_nli_label("LABEL_2") == "neutral"
    assert normalize_nli_label({"label": "contradiction"}) == "contradiction"


def test_simulated_nli_can_veto_a_supported_relation():
    def classify(premise, hypothesis):
        assert "remercie le président" in premise
        assert hypothesis == "Jean Dupont est président."
        return {"label": "contradiction"}

    set_semantic_verifier(NliSemanticVerifier(classify=classify, model="sim"))
    claim = _claim(
        source_text="Jean Dupont remercie le président.",
        verification="supported_by_source",
    )
    verdict = run_semantic_verification(
        claim,
        evidence=[{"id": "ev1", "source_text": claim["source_text"]}],
    )
    assert verdict["label"] == "contradiction"
    assert verdict["provenance"]["method"] == "fixture"
    apply_semantic_verdict(claim, verdict)
    assert claim["verification"] == "contradicted"


def test_nli_entailment_cannot_promote_an_unverified_claim():
    set_semantic_verifier(NliSemanticVerifier(classify=lambda premise, hypothesis: "entailment"))
    claim = _claim(
        source_text="Jean Dupont rencontre le président.",
        verification="unverified",
    )
    verify_claim(claim)
    assert claim["verification"] != "supported_by_source"


def test_missing_nli_model_abstains_without_promoting():
    verifier = NliSemanticVerifier()
    verifier._load_error = RuntimeError("The NLI model is not available: offline")
    set_semantic_verifier(verifier)
    verdict = run_semantic_verification(
        _claim(),
        evidence=[{"id": "ev1", "source_text": "Jean Dupont est président."}],
    )
    assert verdict["status"] == "error"
    claim = _claim()
    apply_semantic_verdict(claim, verdict)
    assert claim["verification"] == "unverified"
