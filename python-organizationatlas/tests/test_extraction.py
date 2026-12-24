import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from organizationatlas.extraction import extract_document, extract_text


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


def test_extract_text_keeps_raw_and_normalized_values():
    result = extract_text(
        "M. Jean Dupont, directeur général, a annoncé le 15 septembre 2025 "
        "un investissement de 2,5 millions d'euros. "
        "SIREN 351 058 151. Capital de 53 576 889,20 Euros. "
        "Assemblée générale le 12/05/2026. Participation de 12,5 %."
    )

    assert result["status"] == "extracted"
    assert "Jean Dupont" in result["names"]
    assert "2025-09-15" in result["dates"]
    assert "2026-05-12" in result["dates"]
    assert "2500000" in result["figures"]
    assert "53576889.20" in result["figures"]
    assert "351058151" in result["figures"]
    assert "12.5" in result["figures"]
    assert "assemblée générale" in result["events"]
    fact = next(item for item in result["facts"] if item["category"] == "person")
    assert fact["value"].startswith("M. Jean Dupont")
    assert fact["normalized_value"] == "Jean Dupont"
    assert fact["rule"] == "person.civility"
    assert fact["source_text"]
    assert any(item["relation_type"] == "holds_role" and item["status"] == "resolved" for item in result["relations"])


def test_ambiguous_sentence_keeps_the_relation_unresolved():
    result = extract_text("M. Jean Dupont et Mme Marie Martin, président et gérant, ont signé.")

    relations = [item for item in result["relations"] if item["relation_type"] == "holds_role"]
    assert relations
    assert all(item["status"] == "unresolved" for item in relations)


def test_extract_document_reads_a_text_pdf():
    result = extract_document(_pdf("FUSION ACME 2026-03-01"), "notice.pdf")

    assert result["status"] == "extracted"
    assert result["dates"] == ["2026-03-01"]
    assert "fusion" in result["events"]
    assert result["file_hash"]
    assert result["facts"][0]["source_page"] == 1


def test_a_notice_number_on_its_own_line_is_not_a_place():
    result = extract_text("85111\nBOURSORAMA\nSiège social : 18, quai du Point-du-Jour, 92100 Boulogne-Billancourt.")

    places = [fact["normalized_value"] for fact in result["facts"] if fact["category"] == "place"]
    assert {"postal_code": "92100", "city": "Boulogne-Billancourt"} in places


def test_a_longer_role_is_not_also_counted_as_the_shorter_role():
    result = extract_text("Le président du conseil d'administration ouvre la séance.")

    roles = [fact["normalized_value"] for fact in result["facts"] if fact["category"] == "role"]
    assert roles == ["président du conseil d'administration"]


def test_bodacc_administration_reads_leaving_and_appointed_officers():
    from organizationatlas.extraction import extract_text, parse_administration

    text = (
        "Président partant : Brahami, Lionel, nomination du Président : Berbigier, Nicolas, "
        "Président du comité de direction partant : Brahami, Lionel, "
        "modification du Directeur général Baraban, Lionel"
    )
    officers = parse_administration(text)
    assert [(item["mandate"], item["role"], item["name"]) for item in officers] == [
        ("leaving", "Président", "Lionel Brahami"),
        ("appointed", "Président", "Nicolas Berbigier"),
        ("leaving", "Président du comité de direction", "Lionel Brahami"),
        ("modified", "Directeur général", "Lionel Baraban"),
    ]
    result = extract_text(text)
    assert "Nicolas Berbigier" in result["names"]
    assert result["officers"][0]["mandate"] == "leaving"


def test_last_officer_name_stops_before_the_following_bodacc_fields():
    from organizationatlas.extraction import parse_administration

    text = (
        "Administration : Membre du comité stratégique partant : Baraban, Lionel. "
        "Adresse du siège social : 59, avenue Victor Hugo, 75116 Paris. "
        "Commentaires : modification survenue sur l'administration."
    )
    officers = parse_administration(text)
    assert [(item["role"], item["name"], item["first_name"], item["last_name"]) for item in officers] == [
        ("Membre du comité stratégique", "Lionel Baraban", "Lionel", "Baraban"),
    ]


def test_pdf_without_text_is_marked_for_ocr():
    result = extract_document(b"%PDF-1.1\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n", "scan.pdf")

    assert result["status"] in {"needs_ocr", "unreadable"}
    assert result["facts"] == []


def test_meeting_attendee_list_keeps_people_and_companies():
    result = extract_text(
        "RTE S: ALTAIR È iFi\n"
        "PROCÈS-VERBAL DE L'ASSEMBLÉE GÉNÉRALE\n"
        "- Monsieur Luc BERNARD, propriétaire de 10.000 actions;\n"
        "- Sté ALPHA CONSULTING, propriétaire de 9.266 actions;\n"
        "- Sté BETA, propriétaire de 11.000 actions;\n"
        "La société EPSILON AUDIT, commissaire aux comptes titulaire, est absente.\n"
        "Bruit OCR Î Ë Ë et GTC BE."
    )
    names = {name.casefold() for name in result["names"]}

    assert "luc bernard" in names
    assert "alpha consulting" in names
    assert "beta" in names
    assert "epsilon audit" in names
    assert "altair" in names
    assert "î ë ë" not in names
    assert "gtc be" not in names


def test_ocr_misspelling_is_merged_with_the_officer_name():
    result = extract_text(
        "- Monsieur Maire MARTIN, propriétaire de 23.467 actions ordinaires;\n"
        "Monsieur Marie MARTIN préside la séance en sa qualité de Président."
    )
    names = {name.casefold() for name in result["names"]}

    assert "marie martin" in names
    assert "maire martin" not in names
    assert any(
        fact.get("category") == "person" and str(fact.get("normalized_value") or "").casefold() == "marie martin"
        for fact in result["facts"]
    )


def test_similar_person_names_stay_distinct_without_a_preferred_spelling():
    result = extract_text("M. Jean Dupont, propriétaire de 10 actions.\nM. Joan Dupont, propriétaire de 12 actions.")
    names = {name.casefold() for name in result["names"]}

    assert "jean dupont" in names
    assert "joan dupont" in names


def test_business_plan_is_not_an_organization():
    pytest.importorskip("spacy")
    pytest.importorskip("fr_core_news_lg")
    result = extract_text("ALPHA CONSULTING a apporté à la Société différentes analyses de Business Plan.")

    assert "business" not in {name.casefold() for name in result["names"]}
    assert "business plan" not in {name.casefold() for name in result["names"]}


def test_amount_in_words_is_not_a_person_name():
    result = extract_text("Apport évalué à SIX MILLE DEUX CENT EUROS.")

    assert "six mille deux" not in {name.casefold() for name in result["names"]}


def test_accounting_heading_is_not_an_organization():
    result = extract_text(
        "ACTIF IMMOBILISÉACTIF CIRCULANTComptes de Régularisation\nSAS FAMOCO\n75116 PARIS\n"
        "Immobilisations financières\nMontant Créances\nStock PX400\n"
        "Siège social : 59, avenue Victor Hugo, 75116 Paris"
    )

    organizations = [fact["normalized_value"] for fact in result["facts"] if fact["category"] == "organization"]
    people = [fact["normalized_value"] for fact in result["facts"] if fact["category"] == "person"]
    assert "FAMOCO SAS" in organizations
    assert not any("ACTIF" in name or "IMMOBILIS" in name for name in organizations)
    assert "Immobilisations financières" not in organizations
    assert "Montant Créances" not in organizations
    assert "Fonds commercial" not in extract_text("Fonds commercial\nSAS FAMOCO")["names"]
    assert "Stock PX400" not in people
    assert "Victor Hugo" not in people


def test_inpi_statutes_are_detected_as_an_event():
    result = extract_text("LISTE DES SOUSCRIPTEURS\nSTATUTS CONSTITUTIFS\nProcès-verbal")

    assert "statuts" in result["events"]
    assert "souscripteurs" in result["events"]
    assert "procès-verbal" in result["events"]


def test_french_ordinal_date_is_normalized():
    result = extract_text("L'assemblée s'est tenue le 1er janvier 2020.")

    assert "2020-01-01" in result["dates"]


def test_dateparser_reads_a_dotted_french_date():
    pytest.importorskip("dateparser")
    result = extract_text("La décision a été prise le 04.11.2026.")

    assert "2026-11-04" in result["dates"]


def test_bodacc_notice_keeps_the_company_and_drops_the_banner_names():
    text = (
        "ANNONCES BODACCBULLETIN CIVILES OFFICIEL ET COMMERCIALESDES\n"
        "GREFFE DU TRIBUNAL DES ACTIVITÉS ECONOMIQUES DE PARIS\n"
        "123 456 789 RCS Paris.\n"
        "ALTAIR.\n"
        "Forme : Société par actions simplifiée.\n"
        "Commentaires : modification survenue sur le capital (augmentation).\n"
        "La Directrice de l'information légale et administrative : Claire MARTIN"
    )
    result = extract_text(text)
    names = {name.casefold() for name in result["names"]}

    assert "altair" in names
    assert "bodaccbulletin" not in names
    assert "claire martin" not in names
    assert not any("économiques" in name or "economiques" in name for name in names)


def test_a_meeting_extract_is_not_read_as_a_bodacc_company():
    result = extract_text("ALTAIR\n123 456 789 RCS Paris\n\nASSEMBLEE GENERALE DES ASSOCIES\n\nDU 28 JUIN 2023\n")
    organizations = [fact["normalized_value"] for fact in result["facts"] if fact["category"] == "organization"]
    assert "ASSEMBLEE GENERALE DES ASSOCIES" not in organizations


def test_bodacc_administration_officers_stay_after_the_banner_filter():
    text = (
        "BODACC « B »\n"
        "123 456 789 RCS Paris.\n"
        "ALTAIR.\n"
        "Forme : Société par actions simplifiée.\n"
        "Administration : nomination du Président : Martin, Marie.\n"
        "La Directrice de l'information légale et administrative : Claire MARTIN"
    )
    result = extract_text(text)

    assert "ALTAIR" in result["names"]
    assert "Marie Martin" in result["names"]
    assert "Claire MARTIN" not in result["names"]


def test_president_decision_names_the_person_and_role_without_civility():
    pytest.importorskip("spacy")
    pytest.importorskip("fr_core_news_lg")
    result = extract_text("Nicolas Berbigier, agissant en qualité de président de la Société, constate la décision.")

    people = [fact for fact in result["facts"] if fact["category"] == "person"]
    assert any(fact["normalized_value"] == "Nicolas Berbigier" for fact in people)
    assert any(fact["rule"] == "ner.spacy" for fact in people)
    assert any(
        item["relation_type"] == "holds_role"
        and item["status"] == "resolved"
        and item["source"] == "Nicolas Berbigier"
        and item["target"] == "président"
        for item in result["relations"]
    )
    assert any(
        item.get("name") == "Nicolas Berbigier" and str(item.get("role") or "").casefold() == "président"
        for item in result["officers"]
    )


def test_optional_tools_are_not_required_for_base_extraction(monkeypatch):
    monkeypatch.setattr("organizationatlas.extraction.ner._nlp", lambda: None)
    monkeypatch.setattr("organizationatlas.extraction.rules._dateparser_dates", lambda text, spans: [])
    monkeypatch.setattr("organizationatlas.extraction.text._ocr_pdf_pages", lambda content, pages=None: None)

    result = extract_text("M. Jean Dupont, président, a signé le 15 septembre 2025.")
    assert "Jean Dupont" in result["names"]
    assert "2025-09-15" in result["dates"]

    unread = extract_document(_pdf(""), "scan.pdf")
    assert unread["status"] in {"needs_ocr", "empty", "extracted"}


def _image_pdf(text: str) -> bytes:
    if shutil.which("gs") is None:
        pytest.skip("Ghostscript is required to build a scanned PDF")
    img2pdf = pytest.importorskip("img2pdf")
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "text.pdf"
        image = Path(folder) / "page.png"
        source.write_bytes(_pdf(text))
        subprocess.check_call(
            [
                "gs",
                "-dSAFER",
                "-dBATCH",
                "-dNOPAUSE",
                "-sDEVICE=png16m",
                "-r200",
                f"-sOutputFile={image}",
                str(source),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return img2pdf.convert(str(image))


def test_ocr_reads_a_scanned_pdf():
    pytest.importorskip("ocrmypdf")
    if shutil.which("tesseract") is None:
        pytest.skip("Tesseract is required for OCR")
    result = extract_document(_image_pdf("FUSION ACME 2026-03-01"), "scan.pdf")

    assert result["status"] == "extracted"
    assert result["reader"] == "ocr.tesseract"
    assert "2026-03-01" in result["dates"]
    assert "fusion" in result["events"]
    assert any(fact.get("reader") == "ocr.tesseract" for fact in result["facts"])
