import unicodedata

from organizationatlas.extraction import extract_text
from organizationatlas.extraction import ai as extraction_ai
from organizationatlas.extraction.assertions import locate_quote
from organizationatlas.extraction.canonical import build_representation
from organizationatlas.extraction.engine import _coverage


def test_unicode_composed_and_decomposed_quotes_map_to_original_offsets():
    page = "Marie est nommée présidente."
    quote = unicodedata.normalize("NFD", "Marie est nommée présidente.")
    located = locate_quote([page], quote)

    assert located["location_status"] == "located"
    assert located["start"] == 0
    assert located["end"] == len(page)
    assert page[located["start"] : located["end"]] == page


def test_hyphenated_line_break_keeps_original_span():
    page = "Marie Mar-\ntin est présente."
    located = locate_quote([page], "Marie Martin est présente.")

    assert located["location_status"] == "located"
    assert page[located["start"] : located["end"]] == page
    assert 0 <= located["start"] < located["end"] <= len(page)


def test_last_sentence_of_a_page_is_located():
    page = "Assemblée générale.\nMarie Martin est présente."
    located = locate_quote([page], "Marie Martin est présente.")

    assert located["location_status"] == "located"
    assert page[located["start"] : located["end"]] == "Marie Martin est présente."


def test_quote_split_across_pages_is_not_located_on_one_page():
    located = locate_quote(["Marie", "Martin est présente."], "Marie Martin est présente.")

    assert located["location_status"] == "unlocated"
    assert located["start"] is None
    assert located["end"] is None


def test_repeated_quote_across_pages_stays_ambiguous():
    located = locate_quote(["Jean Dupont", "Jean Dupont"], "Jean Dupont")

    assert located["location_status"] == "ambiguous"
    assert located["page"] is None


def test_quote_crossing_blocks_maps_to_the_original_text():
    page = "Jean Dupont\nest nommé président."
    located = locate_quote([page], "Jean Dupont est nommé président.")

    assert located["location_status"] == "located"
    assert page[located["start"] : located["end"]] == page


def test_located_offsets_stay_inside_the_page():
    page = "Titre\nMarie Martin est présente.\nFin."
    located = locate_quote([page], "Marie Martin est présente.")

    assert located["location_status"] == "located"
    assert 0 <= located["start"] < located["end"] <= len(page)


def test_uncertain_ocr_page_marks_claims_unverified():
    text = "M. Jean Dupont est nommé président. Situation trimestrielle au 30 septembre 2026."
    result = extract_text(text)
    result["representation"] = build_representation(
        [("%%%% " * 40) + text],
        status="extracted",
        reader="ocr",
        page_methods=["ocr"],
    )
    coverage = _coverage(result)

    assert result["representation"]["pages"][0]["quality"] == "review"
    assert coverage["pages_to_review"] == 1
    assert coverage["claims_unverified"] >= 1
    assert any(claim.get("uncertainty") == "ocr_review" for claim in result["claims"])


def test_feminine_appointment_is_extracted_with_its_effective_date():
    result = extract_text(
        "Mme Marie Martin est désignée secrétaire de séance. "
        "Mme Marie Martin est nommée administratrice à compter du 1er juillet 2026."
    )
    officers = {
        (item["name"], item["role"].casefold(), item.get("mandate"), item.get("date")) for item in result["officers"]
    }

    assert ("Marie Martin", "administratrice", "appointed", "2026-07-01") in officers
    assert all(item["role"].casefold() != "secrétaire de séance" for item in result["officers"])


def test_long_canonical_document_keeps_block_ids_in_llm_chunks():
    pages = ["\n\n".join(f"Paragraphe {index}." for index in range(2500)), "Claire Bernard est nommée présidente."]
    representation = build_representation(pages, status="extracted", reader="text")
    chunks, content_format, chunked = extraction_ai._intent_chunks(
        pages,
        {"representation": representation},
    )

    assert content_format == "markdown"
    assert chunked is True
    assert any("[b" in chunk and "p.2" in chunk for chunk in chunks)
    assert any("Claire Bernard est nommée présidente." in chunk for chunk in chunks)
    assert all(len(chunk) <= extraction_ai._MAX_DOCUMENT_CHARS for chunk in chunks)
