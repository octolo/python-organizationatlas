from organizationatlas.extraction import extract_text
from organizationatlas.extraction.assertions import finalize_assertions, locate_quote


def test_located_mandate_is_supported_only_after_deterministic_checks():
    result = extract_text("M. Jean Dupont est nommé président.")
    claim = next(item for item in result["claims"] if item.get("predicate") == "holds_role")

    assert claim["location_status"] == "located"
    assert claim["verification"] == "supported_by_source"
    assert claim["evidence_refs"] == [claim["evidence_id"]]
    assert result["representation_id"]


def test_unlocated_quote_is_not_marked_supported_by_source():
    result = extract_text("M. Jean Dupont est nommé président.")
    result["claims"][0]["source_text"] = "citation absente du document"
    result["evidence"][0]["location_status"] = "unlocated"
    result["claims"][0]["evidence_id"] = result["evidence"][0]["id"]
    finalize_assertions(result, ["M. Jean Dupont est nommé président."])

    assert result["claims"][0]["verification"] == "unverified"
    assert (
        locate_quote(["M. Jean Dupont est nommé président."], "citation absente du document")["location_status"]
        == "unlocated"
    )


def test_hypothetical_mandate_stays_unsupported_for_promotion():
    result = extract_text("Jean Dupont pourrait être nommé président.")
    blocked = [
        claim
        for claim in result["claims"]
        if claim.get("predicate") in {"holds_role", "appointed_as"} and claim.get("subject") == "Jean Dupont"
    ]
    assert blocked
    assert all(claim.get("predicate") == "appointed_as" for claim in blocked)
    assert all(claim.get("verification") != "supported_by_source" for claim in blocked)
    assert all(claim.get("modality") == "unknown" for claim in blocked)
    assert result["officers"] == []
    stake = extract_text("Jean Dupont détient 25 % du capital et 40 % des droits de vote.")
    holdings = [claim for claim in stake["claims"] if claim.get("predicate") == "holds_stake"]
    assert {claim.get("subject") for claim in holdings} == {"Jean Dupont"}
    voting = next(claim for claim in holdings if (claim.get("qualifiers") or {}).get("basis") == "voting_rights")
    assert voting["verification"] == "supported_by_source"
    assert voting["verification_method"] == "deterministic"
