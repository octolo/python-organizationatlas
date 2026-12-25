from organizationatlas.extraction import enhance_extraction, extract_text
from organizationatlas.extraction import ai as extraction_ai


def test_nlp_result_exposes_versioned_claims_and_evidence():
    result = extract_text("M. Jean Dupont, directeur général. Assemblée générale le 12/05/2026.")

    assert result["assertion_schema_version"] == "2.1"
    assert result["run_id"]
    assert result["entities"]
    assert result["claims"]
    assert result["evidence"]
    holds = [claim for claim in result["claims"] if claim.get("predicate") == "holds_role"]
    assert holds
    assert holds[0]["evidence_id"]
    assert holds[0]["evidence_refs"]
    evidence = next(item for item in result["evidence"] if item["id"] == holds[0]["evidence_id"])
    assert evidence["exact_quote"]
    assert evidence["location_status"] in {"located", "ambiguous"}


def test_unknown_llm_predicate_is_kept_as_an_unclassified_claim(monkeypatch):
    text = "ABC SAS a consenti un nantissement de compte-titres au profit de Banque Nord."
    result = extract_text(text)

    def fake_run(intent, instruction, pages, **kwargs):
        return (
            {
                "extracted": {
                    "entities": [
                        {
                            "kind": "instrument",
                            "name": "nantissement de compte-titres",
                            "source_text": text,
                            "page": 1,
                        }
                    ],
                    "claims": [
                        {
                            "subject": "ABC SAS",
                            "predicate": "pledged_to",
                            "object": "Banque Nord",
                            "modality": "actual",
                            "source_text": text,
                            "page": 1,
                        }
                    ],
                    "officers": [],
                    "stakeholders": [],
                }
            },
            "fake",
            False,
            False,
        )

    monkeypatch.setattr(extraction_ai, "_run_intent", fake_run)
    enhanced = enhance_extraction(result, [text], enabled=True)
    claim = next(item for item in enhanced["claims"] if item.get("predicate") == "pledged_to")
    assert claim["subject"] == "ABC SAS"
    assert claim["object"] == "Banque Nord"
    assert claim["verification"] == "unverified"
    assert any(item.get("kind") == "instrument" for item in enhanced["claims"] if item.get("predicate") == "mentions")


def test_contradicted_nlp_event_keeps_both_modalities_and_is_not_actual(monkeypatch):
    text = "Le capital social a été augmenté d'un montant nominal de 4.000 euros."
    result = extract_text(text)
    capital = next(fact for fact in result["facts"] if fact.get("normalized_value") == "augmentation de capital")
    assert capital["modality"] == "actual"

    def fake_run(intent, instruction, pages, **kwargs):
        return (
            {
                "extracted": {
                    "entities": [
                        {
                            "kind": "event",
                            "name": "augmentation de capital",
                            "modality": "authorized",
                            "source_text": text,
                            "page": 1,
                        }
                    ],
                    "claims": [],
                    "officers": [],
                    "stakeholders": [],
                }
            },
            "fake",
            False,
            False,
        )

    monkeypatch.setattr(extraction_ai, "_run_intent", fake_run)
    enhanced = enhance_extraction(result, [text], enabled=True)
    merged = next(fact for fact in enhanced["facts"] if fact.get("normalized_value") == "augmentation de capital")
    assert merged["modality"] == "authorized"
    assert merged["nlp_modality"] == "actual"
    assert merged["llm_modality"] == "authorized"
    assert merged["verification"] == "contradicted"
    modalities = {
        claim.get("modality")
        for claim in enhanced["claims"]
        if claim.get("subject") == "augmentation de capital" or claim.get("object") == "augmentation de capital"
    }
    assert "actual" in modalities
    assert "authorized" in modalities


def test_invalid_llm_modality_is_not_promoted_to_actual(monkeypatch):
    text = "La scission des titres est évoquée."
    result = extract_text(text)

    def fake_run(intent, instruction, pages, **kwargs):
        return (
            {
                "extracted": {
                    "entities": [
                        {
                            "kind": "event",
                            "name": "scission",
                            "modality": "maybe-later",
                            "source_text": text,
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
    enhanced = enhance_extraction(result, [text], enabled=True)
    scission = [fact for fact in enhanced["facts"] if fact.get("normalized_value") == "scission"]
    assert not scission or scission[0].get("modality") != "actual"
    assert enhanced["ai"].get("quarantine")


def test_repeated_quote_without_page_is_marked_ambiguous():
    from organizationatlas.extraction.assertions import locate_quote

    located = locate_quote(
        [
            "Jean Dupont ouvre la séance.",
            "Plus tard, Jean Dupont signe le registre.",
        ],
        "Jean Dupont",
    )
    assert located["location_status"] == "ambiguous"
    assert located["page"] is None
    assert len(located["matches"]) == 2


def test_capital_and_voting_percentages_keep_distinct_bases():
    result = extract_text("Marie Martin possède 25 % du capital et 40 % des droits de vote.")
    stakes = [claim for claim in result["claims"] if claim.get("predicate") == "holds_stake"]
    bases = {(claim.get("object"), claim.get("qualifiers", {}).get("basis")) for claim in stakes}
    assert ("25", "capital") in bases
    assert ("40", "voting_rights") in bases
