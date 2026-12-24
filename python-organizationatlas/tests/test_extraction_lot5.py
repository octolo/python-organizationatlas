from organizationatlas.extraction import extract_document, extract_text
from organizationatlas.extraction import engine, text as reader
from organizationatlas.extraction.assertions import locate_quote
from organizationatlas.extraction.canonical import build_representation
from organizationatlas.extraction.engine import _coverage


def test_table_rows_become_a_canonical_table_block():
    representation = build_representation(
        ["Nom | Role\nJean Dupont | Président"],
        status="extracted",
        reader="text",
        file_hash="abc123",
    )
    table = next(block for block in representation["blocks"] if block["kind"] == "table")

    assert representation["representation_id"]
    assert table["cells"] == [["Nom", "Role"], ["Jean Dupont", "Président"]]
    assert table["page_refs"] == [1]


def test_corrupted_native_page_is_not_treated_as_useful_text(monkeypatch):
    monkeypatch.setattr(reader, "_extract_pdf_pages", lambda content: ["%%%% #### @@@@ \ufffd\ufffd\ufffd"])
    called = {"ocr": False}

    def fake_ocr(content, pages=None):
        called["ocr"] = True
        called["pages"] = pages
        return ["Jean Dupont, président."]

    monkeypatch.setattr(reader, "_ocr_pdf_pages", fake_ocr)
    pages, status, _reader, methods = reader.read_document_details(b"%PDF-1.4 weak", "weak.pdf")

    assert called["ocr"] is True
    assert called["pages"] == [1]
    assert status == "extracted"
    assert methods == ["ocr"]
    assert pages == ["Jean Dupont, président."]


def test_wrapped_sentence_keeps_the_full_source_excerpt():
    result = extract_text("M. Jean Dupont\nest nommé directeur général de la société.")
    fact = next(item for item in result["facts"] if item["category"] == "person")

    assert "Jean Dupont" in fact["source_text"]
    assert "directeur général" in fact["source_text"]
    assert fact["source_text"] != "M. Jean Dupont"


def test_repeated_quote_on_the_same_page_is_ambiguous():
    located = locate_quote(["Jean Dupont ouvre. Plus tard Jean Dupont signe."], "Jean Dupont")

    assert located["location_status"] == "ambiguous"
    assert len(located["matches"]) == 2


def test_empty_source_text_does_not_mark_every_block_as_covered():
    coverage = _coverage(
        {
            "representation": {
                "pages": [{"text": "AAA", "quality": "ok"}],
                "blocks": [{"text": "Premier bloc"}, {"text": "Second bloc"}],
            },
            "facts": [{"source_text": ""}],
            "relations": [],
        }
    )

    assert coverage["blocks_with_facts"] == 0
    assert coverage["blocks_without_facts"] == 2


def test_evidence_keeps_the_representation_id():
    result = extract_document(b"M. Jean Dupont, directeur general.", "notice.txt")
    representation_id = result["representation"]["representation_id"]

    assert representation_id
    assert result["evidence"]
    assert all(item.get("representation_id") == representation_id for item in result["evidence"])
    assert result["coverage"]["pages_report"]
    assert result["coverage"]["pages_report"][0]["page"] == 1


def test_force_analysis_can_reuse_the_stored_representation(monkeypatch):
    calls = {"count": 0}
    original = engine.read_document_details

    def spy(content, filename=""):
        calls["count"] += 1
        return original(content, filename)

    monkeypatch.setattr(engine, "read_document_details", spy)
    content = b"M. Jean Dupont, directeur general."
    first = extract_document(content, "notice.txt")
    second = extract_document(content, "notice.txt", representation=first["representation"])

    assert calls["count"] == 1
    assert second["representation"]["representation_id"] == first["representation"]["representation_id"]
