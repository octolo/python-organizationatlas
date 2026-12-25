from organizationatlas.extraction import enhance_extraction, extract_text
from organizationatlas.extraction import ai as extraction_ai
from organizationatlas.extraction.ai import _merge_extracted
from organizationatlas.extraction.assertions import finalize_assertions, locate_quote
from organizationatlas.extraction.engine import event_modality
from organizationatlas.extraction.values import percentage_in_source


def _fake_extract(extracted):
    def fake_run(intent, instruction, pages, **kwargs):
        return ({"extracted": extracted}, "fake", False, False)

    return fake_run


def _pages_result(source):
    return {
        "facts": [],
        "relations": [],
        "officers": [],
        "claims": [],
        "evidence": [],
        "representation": {"pages": [{"text": source}]},
    }


def _run_merge(source, extracted):
    pages = [source]
    result = _merge_extracted(_pages_result(source), extracted, pages)
    return finalize_assertions(result, pages)


def _enhance(text, extracted, monkeypatch, *, mode="hybrid"):
    monkeypatch.setattr(extraction_ai, "_run_intent", _fake_extract(extracted))
    result = extract_text(text, mode="llm_only" if mode == "llm_only" else "nlp_only")
    return enhance_extraction(result, [text], enabled=True, mode=mode)


def _claims(result, predicate):
    return [claim for claim in result.get("claims") or [] if claim.get("predicate") == predicate]


def test_percentage_tokens_do_not_match_substrings():
    source = "Jean Dupont détient 25 % du capital."
    assert percentage_in_source(source, "25")
    assert not percentage_in_source(source, "2")
    assert not percentage_in_source(source, "5")
    assert not percentage_in_source("Jean Dupont détient 2,5 % du capital.", "25")
    assert percentage_in_source("Jean Dupont détient 12,5 % du capital.", "12.5")


def test_s01_guest_is_not_an_officer(monkeypatch):
    text = "Jean Dupont est invité à la réunion."
    extracted = {
        "officers": [
            {
                "name": "Jean Dupont",
                "role": "président",
                "modality": "actual",
                "page": 1,
                "source_text": text,
            }
        ],
        "claims": [
            {
                "subject": "Jean Dupont",
                "predicate": "holds_role",
                "object": "président",
                "modality": "actual",
                "page": 1,
                "source_text": text,
            }
        ],
    }
    merged = _run_merge(text, extracted)
    mandate = [claim for claim in merged["claims"] if claim.get("predicate") in {"holds_role", "appointed_as"}]
    assert mandate
    assert all(claim.get("verification") != "supported_by_source" for claim in mandate)
    assert not merged.get("officers")
    for mode in ("llm_only", "hybrid"):
        enhanced = _enhance(text, extracted, monkeypatch, mode=mode)
        assert not enhanced.get("officers")


def test_s02_unrelated_meeting_does_not_realize_a_capital_increase(monkeypatch):
    text = "La réunion du conseil a eu lieu."
    extracted = {
        "entities": [
            {
                "kind": "event",
                "name": "augmentation de capital",
                "modality": "actual",
                "page": 1,
                "source_text": text,
            }
        ]
    }
    merged = _run_merge(text, extracted)
    events = _claims(merged, "mentioned")
    assert all(claim.get("verification") != "supported_by_source" or claim.get("modality") != "actual" for claim in events)
    enhanced = _enhance(text, extracted, monkeypatch, mode="llm_only")
    actual = [
        fact
        for fact in enhanced.get("facts") or []
        if fact.get("normalized_value") == "augmentation de capital" and fact.get("modality") == "actual"
    ]
    assert not actual


def test_s03_negated_presidency_is_not_supported(monkeypatch):
    text = "Jean Dupont n’est pas président."
    extracted = {
        "officers": [
            {
                "name": "Jean Dupont",
                "role": "président",
                "modality": "actual",
                "page": 1,
                "source_text": text,
            }
        ]
    }
    merged = _run_merge(text, extracted)
    mandate = [claim for claim in merged["claims"] if claim.get("predicate") in {"holds_role", "appointed_as"}]
    assert mandate
    assert all(claim.get("verification") in {"unsupported", "contradicted"} for claim in mandate)
    assert not merged.get("officers")
    enhanced = _enhance(text, extracted, monkeypatch, mode="hybrid")
    assert not enhanced.get("officers")


def test_s04_unrealized_capital_increase_is_not_actual(monkeypatch):
    text = "L’augmentation de capital n’a pas été réalisée."
    extracted = {
        "entities": [
            {
                "kind": "event",
                "name": "augmentation de capital",
                "modality": "actual",
                "page": 1,
                "source_text": text,
            }
        ]
    }
    merged = _run_merge(text, extracted)
    events = _claims(merged, "mentioned")
    assert events
    assert all(claim.get("modality") != "actual" for claim in events)
    enhanced = _enhance(text, extracted, monkeypatch, mode="llm_only")
    actual = [
        fact
        for fact in enhanced.get("facts") or []
        if fact.get("normalized_value") == "augmentation de capital" and str(fact.get("modality") or "") == "actual"
    ]
    assert not actual


def test_s05_and_s06_wrong_percentages_are_not_supported():
    text = "Jean Dupont détient 25 % du capital."
    for percentage in ("99", "2"):
        extracted = {
            "stakeholders": [
                {
                    "name": "Jean Dupont",
                    "percentage": percentage,
                    "basis": "capital",
                    "modality": "actual",
                    "page": 1,
                    "source_text": text,
                }
            ],
            "claims": [
                {
                    "subject": "Jean Dupont",
                    "predicate": "holds_stake",
                    "object": percentage,
                    "modality": "actual",
                    "page": 1,
                    "source_text": text,
                    "qualifiers": {"basis": "capital"},
                }
            ],
        }
        merged = _run_merge(text, extracted)
        stakes = _claims(merged, "holds_stake")
        assert stakes
        assert all(claim.get("verification") != "supported_by_source" for claim in stakes)


def test_s07_holder_must_be_the_person_named_in_the_quote():
    text = "Marie Martin détient 25 % du capital."
    extracted = {
        "stakeholders": [
            {
                "name": "Jean Dupont",
                "percentage": "25",
                "basis": "capital",
                "modality": "actual",
                "page": 1,
                "source_text": text,
            }
        ]
    }
    merged = _run_merge(text, extracted)
    stakes = _claims(merged, "holds_stake")
    assert stakes
    assert all(claim.get("verification") != "supported_by_source" for claim in stakes)


def test_s08_voting_rights_are_not_rewritten_as_capital():
    text = "Jean Dupont détient 40 % des droits de vote."
    extracted = {
        "stakeholders": [
            {
                "name": "Jean Dupont",
                "percentage": "40",
                "basis": "capital",
                "modality": "actual",
                "page": 1,
                "source_text": text,
            }
        ]
    }
    merged = _run_merge(text, extracted)
    stakes = _claims(merged, "holds_stake")
    assert stakes
    assert all((claim.get("qualifiers") or {}).get("basis") == "voting_rights" for claim in stakes)
    assert all(claim.get("verification") != "supported_by_source" or (claim.get("qualifiers") or {}).get("basis") != "capital" for claim in stakes)


def test_s09_wrong_date_is_not_supported_while_the_meeting_remains():
    text = "L’assemblée générale s’est tenue le 12 mai 2025."
    extracted = {
        "entities": [
            {
                "kind": "event",
                "name": "assemblée générale",
                "modality": "actual",
                "page": 1,
                "source_text": text,
            }
        ],
        "claims": [
            {
                "subject": "assemblée générale",
                "predicate": "dated",
                "object": "2026-01-01",
                "modality": "actual",
                "page": 1,
                "source_text": text,
            }
        ],
    }
    merged = _run_merge(text, extracted)
    dated = _claims(merged, "dated")
    assert dated
    assert all(claim.get("verification") != "supported_by_source" for claim in dated)
    meetings = [claim for claim in _claims(merged, "mentioned") if claim.get("subject") == "assemblée générale"]
    assert meetings
    assert any(claim.get("modality") == "actual" and claim.get("verification") == "supported_by_source" for claim in meetings)


def test_s10_conditional_holding_is_not_an_actual_stake(monkeypatch):
    text = "Si Jean Dupont détient 25 % du capital, il disposera d’un droit de veto."
    extracted = {
        "stakeholders": [
            {
                "name": "Jean Dupont",
                "percentage": "25",
                "basis": "capital",
                "modality": "actual",
                "page": 1,
                "source_text": text,
            }
        ]
    }
    merged = _run_merge(text, extracted)
    stakes = _claims(merged, "holds_stake")
    assert stakes
    assert all(claim.get("verification") != "supported_by_source" for claim in stakes)
    enhanced = _enhance(text, extracted, monkeypatch, mode="hybrid")
    promoted = [
        claim
        for claim in enhanced.get("claims") or []
        if claim.get("predicate") == "holds_stake" and claim.get("verification") == "supported_by_source"
    ]
    assert not promoted


def test_partial_person_mention_is_not_a_complete_identity():
    from organizationatlas.extraction.promotion import evaluate_promotion
    from organizationatlas.extraction.values import identity_complete

    assert identity_complete({"name": "Jean Dupont", "person_kind": "natural"})
    assert identity_complete({"name": "HOLDING SAS", "person_kind": "legal"})
    assert not identity_complete({"name": "Dupont", "person_kind": "natural"})
    decision = evaluate_promotion(
        "add_officer",
        {"name": "Dupont", "role": "président", "person_kind": "natural"},
        "M. Dupont, président.",
        location_status="located",
        verification="supported_by_source",
    )
    assert decision["decision"] != "eligible"


def test_s11_homonym_mentions_keep_distinct_birth_years_and_roles():
    from organizationatlas.extraction.values import birth_year

    text = "Jean Dupont, né en 1960, président.\nJean Dupont, né en 1980, directeur général."
    result = extract_text(text)
    mandates = [
        claim
        for claim in result.get("claims") or []
        if claim.get("predicate") in {"holds_role", "appointed_as"}
    ]
    sources = [sentence.strip() for sentence in text.splitlines() if sentence.strip()]
    assert {birth_year(sentence) for sentence in sources} == {"1960", "1980"}
    if mandates:
        years = {birth_year(claim.get("source_text")) for claim in mandates}
        roles = {claim.get("object") for claim in mandates}
        assert years == {"1960", "1980"}
        assert "président" in roles
        assert "directeur général" in roles
        assert len({claim.get("source_text") for claim in mandates}) == 2
    else:
        roles = {
            str(fact.get("normalized_value") or "")
            for fact in result.get("facts") or []
            if fact.get("category") == "role"
        }
        assert "président" in roles
        assert "directeur général" in roles


def test_s12_two_capital_increases_keep_distinct_modalities():
    text = "L’augmentation de capital a été réalisée. Une autre augmentation de capital est rejetée."
    extracted = {
        "entities": [
            {
                "kind": "event",
                "name": "augmentation de capital",
                "modality": "actual",
                "page": 1,
                "source_text": "L’augmentation de capital a été réalisée.",
            },
            {
                "kind": "event",
                "name": "augmentation de capital",
                "modality": "rejected",
                "page": 1,
                "source_text": "Une autre augmentation de capital est rejetée.",
            },
        ]
    }
    merged = _run_merge(text, extracted)
    events = _claims(merged, "mentioned")
    modalities = {(claim.get("source_text"), claim.get("modality")) for claim in events}
    assert any(modality == "actual" and "réalisée" in (source or "") for source, modality in modalities)
    assert any(modality == "rejected" and "rejetée" in (source or "") for source, modality in modalities)


def test_attested_officer_holding_and_meeting_remain_supported(monkeypatch):
    text = "Claire Bernard est nommée présidente. Paul Durand détient 12,5 % du capital. L'assemblée générale s'est tenue le 15 juin 2024."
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
        "entities": [
            {
                "kind": "event",
                "name": "assemblée générale",
                "modality": "actual",
                "page": 1,
                "source_text": "L'assemblée générale s'est tenue le 15 juin 2024.",
            }
        ],
        "claims": [
            {
                "subject": "assemblée générale",
                "predicate": "dated",
                "object": "2024-06-15",
                "modality": "actual",
                "page": 1,
                "source_text": "L'assemblée générale s'est tenue le 15 juin 2024.",
            }
        ],
    }
    enhanced = _enhance(text, extracted, monkeypatch, mode="llm_only")
    assert any(officer.get("name") == "Claire Bernard" for officer in enhanced.get("officers") or [])
    stakes = [claim for claim in enhanced["claims"] if claim.get("predicate") == "holds_stake"]
    assert any(
        claim.get("subject") == "Paul Durand"
        and claim.get("verification") == "supported_by_source"
        and claim.get("object") in {"12.5", "12,5"}
        for claim in stakes
    )
    dated = [claim for claim in enhanced["claims"] if claim.get("predicate") == "dated"]
    assert any(claim.get("object") == "2024-06-15" and claim.get("verification") == "supported_by_source" for claim in dated)


def test_locate_quote_still_maps_normalized_unique_spans():
    page = "Titre   de page\nMarie  Martin est présente."
    located = locate_quote([page], "Marie Martin est présente.")
    assert located["location_status"] == "located"
