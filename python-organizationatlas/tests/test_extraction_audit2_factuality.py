from organizationatlas.extraction import enhance_extraction, extract_text
from organizationatlas.extraction import ai as extraction_ai
from organizationatlas.extraction.engine import event_modality


def _fake_extract(extracted):
    def fake_run(intent, instruction, pages, **kwargs):
        return ({"extracted": extracted}, "fake", False, False)

    return fake_run


def _enhance(text, extracted, monkeypatch, *, mode="hybrid"):
    monkeypatch.setattr(extraction_ai, "_run_intent", _fake_extract(extracted))
    result = extract_text(text, mode="llm_only" if mode == "llm_only" else "nlp_only")
    return enhance_extraction(result, [text], enabled=True, mode=mode)


def _officer_names(result):
    return {(item.get("name"), str(item.get("role") or "").casefold()) for item in result.get("officers") or []}


def test_f01_unknown_mandate_claim_is_not_promoted(monkeypatch):
    text = "Jean Dupont pourrait être nommé président."
    extracted = {
        "claims": [
            {
                "subject": "Jean Dupont",
                "predicate": "appointed_as",
                "object": "président",
                "modality": "unknown",
                "source_text": text,
                "page": 1,
            }
        ],
        "officers": [],
        "stakeholders": [],
        "entities": [],
    }
    for mode in ("llm_only", "hybrid"):
        enhanced = _enhance(text, extracted, monkeypatch, mode=mode)
        assert ("Jean Dupont", "président") not in _officer_names(enhanced)
        holds = [
            relation
            for relation in enhanced.get("relations") or []
            if relation.get("relation_type") == "holds_role" and relation.get("source") == "Jean Dupont"
        ]
        assert not any(relation.get("status") == "resolved" for relation in holds)
        claim = next(item for item in enhanced["claims"] if item.get("predicate") == "appointed_as")
        assert claim["modality"] == "unknown"


def test_f02_rejected_officer_list_is_not_promoted(monkeypatch):
    text = "La nomination de Jean Dupont comme président est rejetée."
    extracted = {
        "officers": [
            {
                "name": "Jean Dupont",
                "role": "président",
                "mandate": "appointed",
                "source_text": text,
                "page": 1,
            }
        ],
        "claims": [],
        "stakeholders": [],
        "entities": [],
    }
    nlp = extract_text(text)
    assert not nlp["officers"]
    for mode in ("llm_only", "hybrid"):
        enhanced = _enhance(text, extracted, monkeypatch, mode=mode)
        assert ("Jean Dupont", "président") not in _officer_names(enhanced)


def test_f03_authorized_capital_increase_is_not_stored_as_actual(monkeypatch):
    text = "L'assemblée autorise le président à augmenter le capital."
    extracted = {
        "entities": [
            {
                "kind": "event",
                "name": "augmentation de capital",
                "modality": "actual",
                "source_text": text,
                "page": 1,
            }
        ],
        "claims": [],
        "officers": [],
        "stakeholders": [],
    }
    for mode in ("llm_only", "hybrid"):
        enhanced = _enhance(text, extracted, monkeypatch, mode=mode)
        capital = next(fact for fact in enhanced["facts"] if fact.get("normalized_value") == "augmentation de capital")
        assert capital["modality"] != "actual"
        assert capital["modality"] in {"authorized", "unknown"}


def test_f04_negated_holding_is_not_an_actual_stake(monkeypatch):
    text = "Jean Dupont ne détient pas 25 % du capital."
    extracted = {
        "stakeholders": [
            {
                "name": "Jean Dupont",
                "percentage": "25",
                "source_text": text,
                "page": 1,
            }
        ],
        "claims": [],
        "officers": [],
        "entities": [],
    }
    for mode in ("llm_only", "hybrid"):
        enhanced = _enhance(text, extracted, monkeypatch, mode=mode)
        stakes = [claim for claim in enhanced["claims"] if claim.get("predicate") == "holds_stake"]
        assert stakes
        assert all(claim.get("modality") != "actual" for claim in stakes)
        assert all(claim.get("polarity") == "negative" for claim in stakes)


def test_f05_capital_and_voting_rights_keep_distinct_bases(monkeypatch):
    text = "Jean Dupont détient 25 % du capital et 40 % des droits de vote."
    extracted = {
        "stakeholders": [
            {
                "name": "Jean Dupont",
                "percentage": "25",
                "basis": "capital",
                "source_text": text,
                "page": 1,
            },
            {
                "name": "Jean Dupont",
                "percentage": "40",
                "basis": "voting_rights",
                "source_text": text,
                "page": 1,
            },
        ],
        "claims": [],
        "officers": [],
        "entities": [],
    }
    enhanced = _enhance(text, extracted, monkeypatch, mode="llm_only")
    stakes = [claim for claim in enhanced["claims"] if claim.get("predicate") == "holds_stake"]
    bases = {(claim.get("object"), (claim.get("qualifiers") or {}).get("basis")) for claim in stakes}
    assert ("25", "capital") in bases
    assert ("40", "voting_rights") in bases


def test_f06_meeting_mentions_are_not_actual_without_positive_evidence():
    assert event_modality("Assemblée générale.", "assemblée générale") == "unknown"
    assert event_modality("L'assemblée générale pourrait se réunir en juin.", "assemblée générale") != "actual"
    assert event_modality("L'assemblée générale n'a pas eu lieu.", "assemblée générale") != "actual"
    assert event_modality("L'assemblée générale s'est tenue le 15 juin 2024.", "assemblée générale") == "actual"
    assert event_modality("ASSEMBLEE GENERALE DES ASSOCIES", "assemblee generale") == "actual"
    assert event_modality("EXTRAIT DU PROCES-VERBAL", "proces-verbal") == "actual"
    assert (
        event_modality(
            "L'assemblée générale des associés a adopté la résolution suivante :",
            "assemblée générale",
        )
        == "actual"
    )

    bare = extract_text("Assemblée générale.")
    meeting = next(fact for fact in bare["facts"] if fact.get("normalized_value") == "assemblée générale")
    assert meeting["modality"] == "unknown"

    held = extract_text("L'assemblée générale s'est tenue le 15 juin 2024.")
    held_meeting = next(fact for fact in held["facts"] if fact.get("normalized_value") == "assemblée générale")
    assert held_meeting["modality"] == "actual"


def test_attested_ai_officer_and_holding_remain_promotable(monkeypatch):
    text = "Claire Bernard est nommée présidente. Paul Durand détient 12,5 % du capital."
    extracted = {
        "officers": [
            {
                "name": "Claire Bernard",
                "role": "présidente",
                "mandate": "appointed",
                "source_text": "Claire Bernard est nommée présidente.",
                "page": 1,
            }
        ],
        "stakeholders": [
            {
                "name": "Paul Durand",
                "percentage": "12.5",
                "basis": "capital",
                "source_text": "Paul Durand détient 12,5 % du capital.",
                "page": 1,
            }
        ],
        "claims": [],
        "entities": [],
    }
    enhanced = _enhance(text, extracted, monkeypatch, mode="llm_only")
    assert ("Claire Bernard", "présidente") in _officer_names(enhanced)
    stakes = [claim for claim in enhanced["claims"] if claim.get("predicate") == "holds_stake"]
    assert any(claim.get("modality") == "actual" and claim.get("subject") == "Paul Durand" for claim in stakes)


def test_coverage_is_recomputed_after_ai_merge(monkeypatch):
    text = "Claire Bernard est nommée présidente."
    extracted = {
        "entities": [{"kind": "person", "name": "Claire Bernard", "source_text": text, "page": 1}],
        "officers": [
            {
                "name": "Claire Bernard",
                "role": "présidente",
                "mandate": "appointed",
                "source_text": text,
                "page": 1,
            }
        ],
        "stakeholders": [],
        "claims": [],
    }
    result = extract_text("Document sans officier nommé.")
    monkeypatch.setattr(extraction_ai, "_run_intent", _fake_extract(extracted))
    enhanced = enhance_extraction(result, [text], enabled=True)
    assert enhanced["coverage"]["facts"] == len(enhanced["facts"])
