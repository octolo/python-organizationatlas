import pytest

from organizationatlas.extraction import enhance_extraction, extract_text
from organizationatlas.extraction import ai as extraction_ai
from organizationatlas.extraction.ai import _extracted_payload, _validated_extract_payload


def test_s14_invalid_officer_types_are_quarantined():
    payload = {
        "extracted": {
            "officers": [
                {
                    "name": {},
                    "role": 17,
                    "page": "n/a",
                    "modality": "not_valid",
                }
            ]
        }
    }
    validated = _validated_extract_payload(payload)
    extracted = _extracted_payload(validated)
    assert extracted["officers"] == []
    quarantine = validated.get("quarantine") or extracted.get("quarantine") or []
    assert quarantine
    assert any("officer" in str(item.get("kind") or item.get("field") or "") for item in quarantine)


def test_valid_empty_lists_are_not_an_error():
    validated = _validated_extract_payload(
        {"extracted": {"entities": [], "officers": [], "stakeholders": [], "claims": []}}
    )
    assert validated["extracted"]["officers"] == []
    assert not validated.get("quarantine")


def test_one_invalid_item_does_not_drop_a_valid_sibling():
    payload = {
        "extracted": {
            "officers": [
                {"name": {}, "role": 17, "page": "n/a", "modality": "not_valid"},
                {
                    "name": "Claire Bernard",
                    "role": "présidente",
                    "page": 1,
                    "source_text": "Claire Bernard est nommée présidente.",
                    "modality": "actual",
                },
            ]
        }
    }
    validated = _validated_extract_payload(payload)
    officers = validated["extracted"]["officers"]
    assert len(officers) == 1
    assert officers[0]["name"] == "Claire Bernard"
    assert validated.get("quarantine")


def test_unknown_predicate_stays_a_claim_without_being_rewritten():
    payload = {
        "extracted": {
            "claims": [
                {
                    "subject": "ABC SAS",
                    "predicate": "governs_under",
                    "object": "droit français",
                    "page": 1,
                    "source_text": "ABC SAS est régie par le droit français.",
                    "modality": "actual",
                }
            ]
        }
    }
    validated = _validated_extract_payload(payload)
    claims = validated["extracted"]["claims"]
    assert claims[0]["predicate"] == "governs_under"


def test_invalid_item_does_not_promote_llm_facts(monkeypatch):
    text = "Claire Bernard est nommée présidente."
    result = extract_text("Document sans officier nommé.")

    def fake_run(intent, instruction, pages, **kwargs):
        return (
            {
                "extracted": {
                    "officers": [{"name": {}, "role": 17, "page": "n/a", "modality": "not_valid"}],
                    "entities": [],
                    "stakeholders": [],
                    "claims": [],
                }
            },
            "fake",
            False,
            False,
        )

    monkeypatch.setattr(extraction_ai, "_run_intent", fake_run)
    enhanced = enhance_extraction(result, [text], enabled=True, mode="hybrid")
    assert enhanced["ai"]["status"] in {"applied", "partial"}
    assert not any(officer.get("name") == "Claire Bernard" for officer in enhanced.get("officers") or [])
    assert enhanced["ai"].get("quarantine") or enhanced.get("quarantine")


def test_non_list_extract_fields_are_still_rejected():
    with pytest.raises(ValueError, match="entities"):
        _validated_extract_payload({"extracted": {"entities": "invalid"}})
