from organizationatlas.extraction import enhance_extraction, extract_text
from organizationatlas.extraction import ai as extraction_ai
from organizationatlas.extraction.ai import _extracted_payload, _merge_extract_payloads, _prompt_payload
from organizationatlas.extraction.assertions import locate_quote


def test_f07_normalized_quote_offsets_point_to_the_original_text():
    page = "Titre   de page\nMarie  Martin est présente."
    quote = "Marie Martin est présente."
    located = locate_quote([page], quote)

    assert located["location_status"] == "located"
    assert located["start"] == page.find("Marie  Martin")
    assert page[located["start"] : located["end"]].replace("  ", " ") == quote
    assert located["start"] != " ".join(page.split()).find(quote)


def test_f08_repeated_quote_with_page_hint_stays_ambiguous():
    page = "Jean Dupont. Jean Dupont."
    located = locate_quote([page], "Jean Dupont", 1)

    assert located["location_status"] == "ambiguous"
    assert located["page"] is None
    assert extraction_ai._locate([page], "Jean Dupont", 1) is None


def test_valid_extract_envelope_is_decoded():
    payload = _prompt_payload({"result": {"extracted": {"entities": [], "claims": []}}, "usage": {}})
    extracted = _extracted_payload(payload)
    assert extracted == {"entities": [], "officers": [], "stakeholders": [], "claims": []}


def test_nested_result_envelope_is_decoded_once():
    payload = _prompt_payload({"result": {"result": {"extracted": {"entities": [], "claims": []}}}})
    extracted = _extracted_payload(payload)
    assert extracted["entities"] == []
    assert extracted["claims"] == []


def test_invalid_extract_list_types_are_rejected():
    payload = _prompt_payload({"result": {"extracted": {"entities": "invalid"}}})
    try:
        _extracted_payload(payload)
    except ValueError as exc:
        assert "entities" in str(exc)
    else:
        raise AssertionError("invalid entities payload must be rejected")


def test_invalid_second_chunk_is_not_silently_dropped():
    try:
        _merge_extract_payloads(
            [
                {"extracted": {"entities": [{"name": "Marie"}]}},
                {"unrelated": "unexpected"},
            ]
        )
    except ValueError:
        return
    raise AssertionError("an invalid chunk must not produce a consolidated extraction")


def test_invalid_ai_payload_falls_back_without_promoting_llm_facts(monkeypatch):
    text = "Claire Bernard est nommée présidente."
    result = extract_text(text)

    def fake_run(intent, instruction, pages, **kwargs):
        return ({"extracted": {"entities": "invalid"}}, "fake", False, False)

    monkeypatch.setattr(extraction_ai, "_run_intent", fake_run)
    enhanced = enhance_extraction(result, [text], enabled=True, mode="hybrid")
    assert enhanced["ai"]["status"] == "error"
    assert enhanced["facts"] == result["facts"]
