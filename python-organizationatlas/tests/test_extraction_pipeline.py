from organizationatlas.extraction import extract_document, extract_text
from organizationatlas.extraction import engine, text as reader


def _pdf(text: str) -> bytes:
    stream = f"BT /F1 12 Tf 10 100 Td ({text}) Tj ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 144] "
            b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>"
        ),
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    parts = [b"%PDF-1.1\n"]
    offsets = [0]
    for index, body in enumerate(objects, start=1):
        offsets.append(sum(len(part) for part in parts))
        parts.append(f"{index} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = sum(len(part) for part in parts)
    parts.append(f"xref\n0 {len(objects) + 1}\n".encode())
    parts.append(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        parts.append(f"{offset:010d} 00000 n \n".encode())
    parts.append(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return b"".join(parts)


def test_source_excerpt_keeps_the_full_sentence_without_cutting_words():
    text = (
        "motlong " * 20
        + "Préambule de séance. "
        + "M. Jean Dupont, directeur général, a signé le procès-verbal de séance."
    )
    result = extract_text(text)
    fact = next(item for item in result["facts"] if item["category"] == "person")

    assert fact["source_text"] == "M. Jean Dupont, directeur général, a signé le procès-verbal de séance."
    assert not fact["source_text"].startswith("tlong")
    assert "Jean Dupont" in fact["source_text"]


def test_ambiguous_mention_keeps_the_exact_quote():
    text = "M. Jean Dupont ouvre la séance. Plus tard, M. Jean Dupont signe le registre."
    result = extract_text(text)
    fact = next(item for item in result["facts"] if item["category"] == "person")

    assert fact["value"].startswith("M. Jean Dupont")
    assert fact["source_text"] in {fact["value"], "M. Jean Dupont"}


def test_authorized_capital_increase_is_not_an_actual_event():
    result = extract_text("L'assemblée générale autorise le président à procéder à une augmentation de capital.")
    capital = next(fact for fact in result["facts"] if fact.get("normalized_value") == "augmentation de capital")
    meeting = next(fact for fact in result["facts"] if fact.get("normalized_value") == "assemblée générale")

    assert capital["modality"] == "authorized"
    assert meeting["modality"] == "actual"
    assert "augmentation de capital" in result["events"]
    assert result["coverage"]["events_not_actual"] >= 1
    assert result["representation"]["schema_version"] == "1.0"
    assert result["representation"]["blocks"]


def test_representation_is_reused_without_reading_the_file_again(monkeypatch):
    calls = {"count": 0}
    original = engine.read_document_details

    def spy(content, filename=""):
        calls["count"] += 1
        return original(content, filename)

    monkeypatch.setattr(engine, "read_document_details", spy)
    content = b"M. Jean Dupont, directeur general, a signe le 15 septembre 2025."

    first = extract_document(content, "notice.txt")
    second = extract_document(content, "notice.txt", representation=first["representation"])

    assert calls["count"] == 1
    assert second["file_hash"] == first["file_hash"]
    assert second["representation"]["pages"][0]["text"] == first["representation"]["pages"][0]["text"]
    assert "Jean Dupont" in second["names"]


def test_mixed_pdf_keeps_native_text_and_ocrs_empty_pages(monkeypatch):
    monkeypatch.setattr(
        reader,
        "_extract_pdf_pages",
        lambda content: ["Assemblée générale du 15 juin 2024 avec un texte natif suffisant.", ""],
    )
    monkeypatch.setattr(
        reader,
        "_ocr_pdf_pages",
        lambda content, pages=None: ["OCR should not replace native text on page one.", "Jean Dupont, président."],
    )

    pages, status, read_as, methods = reader.read_document_details(b"%PDF-1.4 mixed", "mixed.pdf")

    assert status == "extracted"
    assert read_as == "mixed"
    assert methods == ["native", "ocr"]
    assert pages[0].startswith("Assemblée générale")
    assert pages[1] == "Jean Dupont, président."


def test_native_pdf_does_not_call_ocr(monkeypatch):
    called = {"ocr": False}

    def fail_ocr(content, pages=None):
        called["ocr"] = True
        return ["ocr"]

    monkeypatch.setattr(reader, "_ocr_pdf_pages", fail_ocr)
    result = extract_document(_pdf("FUSION ACME 2026-03-01"), "notice.pdf")

    assert result["status"] == "extracted"
    assert result["reader"] == "pypdf.layout"
    assert called["ocr"] is False
    assert result["representation"]["pages"][0]["reading_method"] == "native"


def test_rejected_resolution_is_not_an_actual_event():
    result = extract_text("La nomination de Jean Dupont comme président a été rejetée.")
    events = [fact for fact in result["facts"] if fact.get("category") == "event"]
    assert events
    assert all(fact.get("modality") == "rejected" for fact in events)


def test_bodacc_capital_increase_wording_is_detected():
    result = extract_text("Commentaires : modification survenue sur le capital (augmentation).")
    capital = next(fact for fact in result["facts"] if fact.get("normalized_value") == "augmentation de capital")
    assert capital["modality"] == "actual"


def test_completed_capital_increase_wording_is_detected():
    result = extract_text("Le capital social a été augmenté d’un montant nominal de 4.000 euros.")
    capital = next(fact for fact in result["facts"] if fact.get("normalized_value") == "augmentation de capital")
    assert capital["modality"] == "actual"


def test_a_decision_against_early_dissolution_is_not_actual():
    result = extract_text(
        "Consultation sur l’éventuelle dissolution anticipée de la Société. "
        "L’assemblée décide qu’il n’y a pas lieu à dissolution anticipée de la Société."
    )
    modalities = {fact.get("modality") for fact in result["facts"] if fact.get("normalized_value") == "dissolution"}
    assert "actual" not in modalities
    assert "rejected" in modalities
    assert "conditional" in modalities


def test_conditional_capital_increase_is_not_actual():
    result = extract_text("L'augmentation de capital prendra effet sous condition suspensive.")
    capital = next(fact for fact in result["facts"] if fact.get("normalized_value") == "augmentation de capital")
    assert capital["modality"] == "conditional"


def test_a_meeting_held_on_notice_stays_actual():
    result = extract_text(
        "Les associés se sont réunis en assemblée générale extraordinaire sur convocation du Président."
    )
    meeting = next(fact for fact in result["facts"] if fact.get("normalized_value") == "assemblée générale")
    assert meeting["modality"] == "actual"
    assert "convocation" not in result["events"]


def test_convocation_is_not_treated_as_a_held_meeting():
    result = extract_text("Convocation à l'assemblée générale du 15 juin 2024.")
    meeting = next(fact for fact in result["facts"] if fact.get("normalized_value") == "assemblée générale")
    assert meeting["modality"] == "proposed"
    assert "convocation" in result["events"]


def test_subscription_instruments_are_not_a_subscription_event():
    result = extract_text(
        "Au vu du bulletin de souscription, le président constate l'exercice de 2.000 bons de "
        "souscription donnant droit à la souscription de 2.000 actions. Le capital social a été augmenté."
    )
    assert "souscription" not in result["events"]
    assert "augmentation de capital" in result["events"]


def test_an_open_subscription_period_stays_an_event():
    result = extract_text("La période de souscription de l'augmentation de capital est ouverte.")
    assert "souscription" in result["events"]


def test_hyphenated_line_break_keeps_the_word_intact():
    pages, _status, _reader, _methods = reader.read_document_details(
        "Le prési-\ndent ouvre la séance.".encode(),
        "notice.txt",
    )
    assert "président" in pages[0]
    assert "prési-" not in pages[0]
