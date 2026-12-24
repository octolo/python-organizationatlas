from organizationatlas.extraction import extract_text
from organizationatlas.extraction import ai as extraction_ai
from organizationatlas.extraction.engine import _extract_pages


def _event_modalities(result):
    return {
        fact["normalized_value"]: fact.get("modality")
        for fact in result["facts"]
        if fact.get("category") == "event"
    }


def test_numbered_resolutions_keep_distinct_vote_results_on_the_same_page():
    result = extract_text(
        "Première résolution : nomination de Jean Dupont.\n"
        "La première résolution est rejetée.\n"
        "Deuxième résolution : augmentation de capital.\n"
        "La deuxième résolution est adoptée."
    )
    modalities = _event_modalities(result)

    assert modalities["nomination"] == "rejected"
    assert modalities["augmentation de capital"] == "decided"
    assert not any(item.get("name") == "Jean Dupont" for item in result["officers"])


def test_numbered_resolutions_keep_distinct_vote_results_on_the_following_page():
    result = _extract_pages(
        [
            "Première résolution : nomination de Jean Dupont.\n"
            "Deuxième résolution : augmentation de capital.",
            "La première résolution est rejetée. La deuxième résolution est adoptée.",
        ],
        status="extracted",
    )
    modalities = _event_modalities(result)

    assert modalities["nomination"] == "rejected"
    assert modalities["augmentation de capital"] == "decided"


def test_permanent_representative_is_not_a_durable_officer():
    result = extract_text("M. Jean Dupont, représentant permanent de HOLDING SAS.")
    roles = {str(item.get("role") or "").casefold() for item in result["officers"]}

    assert "représentant permanent" not in roles
    assert "representant permanent" not in roles
    assert "Jean Dupont" in result["names"]


def test_appointed_officers_keep_their_own_dates_and_leaving_mandate():
    result = extract_text(
        "M. Jean Dupont est nommé président à compter du 1er mars 2024. "
        "Mme Claire Bernard est nommée directeur général à compter du 15 avril 2024. "
        "M. Paul Martin quitte ses fonctions de directeur général le 14 avril 2024."
    )
    officers = {
        (item.get("name"), str(item.get("role") or "").casefold()): item
        for item in result["officers"]
    }

    president = officers[("Jean Dupont", "président")]
    director = officers[("Claire Bernard", "directeur général")]
    leaving = officers[("Paul Martin", "directeur général")]
    assert president.get("mandate") == "appointed"
    assert director.get("mandate") == "appointed"
    assert leaving.get("mandate") == "leaving"
    assert "1er mars 2024" in (president.get("source_text") or "")
    assert "15 avril 2024" in (director.get("source_text") or "")
    assert "14 avril 2024" in (leaving.get("source_text") or "")


def test_long_page_split_does_not_cut_inside_a_name():
    page = ("X" * 23950) + " Première résolution : nomination de Jean Dupont comme président. Suite du texte."
    parts = extraction_ai._split_page(page, 1)

    assert len(parts) > 1
    assert all("Jean Du" not in part or "Jean Dupont" in part for part in parts)
    assert any("Jean Dupont comme président" in part for part in parts)
