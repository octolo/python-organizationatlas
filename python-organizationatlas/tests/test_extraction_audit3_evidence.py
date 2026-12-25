from organizationatlas.extraction.assertions import locate_quote


def test_s13_exact_and_normalized_matches_on_the_same_page_are_ambiguous():
    page = "Jean Dupont. Jean  Dupont."
    located = locate_quote([page], "Jean Dupont", 1)

    assert located["location_status"] == "ambiguous"
    assert located["page"] is None
    spans = {(item["start"], item["end"]) for item in located.get("matches") or []}
    assert len(spans) >= 2


def test_s13_offsets_cover_the_original_normalized_span():
    page = "Jean Dupont. Jean  Dupont."
    located = locate_quote([page], "Jean Dupont", 1)
    for match in located.get("matches") or []:
        excerpt = page[match["start"] : match["end"]]
        assert excerpt.replace("  ", " ") == "Jean Dupont"


def test_s13_person_mention_evidence_is_ambiguous_after_extraction():
    from organizationatlas.extraction import extract_text

    text = "Jean Dupont. Jean  Dupont."
    result = extract_text(text)
    located = locate_quote([text], "Jean Dupont", 1)
    assert located["location_status"] == "ambiguous"
    mentions = [
        item
        for item in result.get("evidence") or []
        if (item.get("exact_quote") or "") == "Jean Dupont"
    ]
    if mentions:
        assert mentions[0]["location_status"] == "ambiguous"
        assert len(mentions[0].get("matches") or []) >= 2


def test_f07_and_f08_are_preserved():
    page = "Titre   de page\nMarie  Martin est présente."
    located = locate_quote([page], "Marie Martin est présente.")
    assert located["location_status"] == "located"
    assert located["start"] == page.find("Marie  Martin")

    repeated = locate_quote(["Jean Dupont. Jean Dupont."], "Jean Dupont", 1)
    assert repeated["location_status"] == "ambiguous"
