import pytest

from organizationatlas.extraction import extract_document, extract_text
from organizationatlas.extraction import engine
from organizationatlas.extraction.canonical import build_representation


def test_participant_table_keeps_names_with_their_roles():
    result = extract_text("Jean Dupont    Président\nMarie Martin    Gérant")

    officers = {(item["name"], item["role"].casefold()) for item in result["officers"]}
    assert ("Jean Dupont", "président") in officers
    assert ("Marie Martin", "gérant") in officers


def test_vote_on_the_following_page_updates_the_resolution(monkeypatch):
    monkeypatch.setattr(
        engine,
        "read_document_details",
        lambda content, filename="": (
            [
                "Résolution : nomination de Jean Dupont comme président.",
                "Cette résolution est adoptée à l'unanimité.",
            ],
            "extracted",
            "text",
            ["native", "native"],
        ),
    )

    result = extract_document(b"minutes", "pv.txt")
    nomination = next(fact for fact in result["facts"] if fact.get("normalized_value") == "nomination")

    assert nomination["modality"] == "decided"
    assert "adoptée" in nomination["source_text"]


def test_rejected_vote_on_the_following_page_is_not_actual(monkeypatch):
    monkeypatch.setattr(
        engine,
        "read_document_details",
        lambda content, filename="": (
            [
                "Résolution : nomination de Jean Dupont comme président.",
                "Cette résolution est rejetée.",
            ],
            "extracted",
            "text",
            ["native", "native"],
        ),
    )

    result = extract_document(b"minutes", "pv.txt")
    nomination = next(fact for fact in result["facts"] if fact.get("normalized_value") == "nomination")

    assert nomination["modality"] == "rejected"


def test_difficult_ocr_page_is_marked_for_review():
    representation = build_representation(
        ["%%%%"],
        status="extracted",
        reader="ocr",
        page_methods=["ocr"],
    )

    assert representation["pages"][0]["quality"] == "review"
    assert representation["warnings"]


def test_acting_president_is_attached_as_an_officer():
    pytest.importorskip("spacy")
    pytest.importorskip("fr_core_news_lg")
    result = extract_text("Marie Martin, agissant en qualité de président de la Société, constate la décision.")

    officers = {(item["name"], item["role"].casefold()) for item in result["officers"]}
    assert ("Marie Martin", "président") in officers


def test_a_sentence_about_the_president_does_not_invent_an_officer():
    result = extract_text(
        "La feuille de présence, certifiée sincère et véritable par le Président, permet de délibérer.\n"
        "Le Président constate que l'assemblée peut valablement délibérer."
    )
    assert result["officers"] == []


def test_signed_extract_attaches_the_president_named_under_the_role():
    result = extract_text("Extrait certifié conforme par le président\n\nMarie Martin EUI-1234567890v1")

    officers = {(item["name"], item["role"].casefold()) for item in result["officers"]}
    assert ("Marie Martin", "président") in officers
    assert not any("EUI-" in item["name"] for item in result["officers"])


def test_meeting_secretary_and_guest_are_not_durable_officers():
    result = extract_text("Marie Martin est désignée secrétaire de séance. Paul Durand, invité, assiste à la réunion.")

    roles = {str(item.get("role") or "").casefold() for item in result["officers"]}
    assert "secrétaire de séance" not in roles
    assert "invité" not in roles
    assert "invite" not in roles
