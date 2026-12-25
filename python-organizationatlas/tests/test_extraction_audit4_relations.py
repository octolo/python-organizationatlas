from organizationatlas.extraction.ai import _merge_extracted
from organizationatlas.extraction.assertions import finalize_assertions
from organizationatlas.extraction.promotion import evaluate_promotion
from organizationatlas.extraction.values import mention_in_source, percentage_in_source


def _pages_result(source):
    return {
        "facts": [],
        "relations": [],
        "officers": [],
        "claims": [],
        "evidence": [],
        "representation": {"pages": [{"text": source}]},
    }


def _run_merge(source, extracted):
    pages = [source]
    result = _merge_extracted(_pages_result(source), extracted, pages)
    return finalize_assertions(result, pages)


def _supported(result, predicate):
    return [
        claim
        for claim in result.get("claims") or []
        if claim.get("predicate") == predicate and claim.get("verification") == "supported_by_source"
    ]


def test_mention_matching_uses_complete_tokens():
    assert mention_in_source("Jean Dupont", "Jean Dupont est président.")
    assert mention_in_source("Jean Dupont", "Dupont, Jean est président.")
    assert not mention_in_source("Jean Dupont", "Jean Dupontel est président.")
    assert mention_in_source("président", "Jean Dupontel est président.")


def test_percentage_requires_a_percent_unit():
    assert percentage_in_source("Jean Dupont détient 25 % du capital.", "25")
    assert not percentage_in_source("Jean Dupont détient 25 actions du capital.", "25")
    assert not percentage_in_source("Jean Dupont détient 25 actions, soit 10 % du capital.", "25")
    assert percentage_in_source("Jean Dupont détient 25 actions, soit 10 % du capital.", "10")


def test_t01_guest_with_another_president_is_not_an_officer():
    source = "Jean Dupont assiste à la réunion avec Marie Martin, présidente."
    result = _run_merge(
        source,
        {
            "officers": [
                {
                    "name": "Jean Dupont",
                    "role": "présidente",
                    "modality": "actual",
                    "page": 1,
                    "source_text": source,
                }
            ]
        },
    )
    assert not _supported(result, "holds_role")


def test_t02_meeting_another_president_is_not_an_officer():
    source = "Jean Dupont rencontre Paul Martin, président."
    result = _run_merge(
        source,
        {
            "officers": [
                {
                    "name": "Jean Dupont",
                    "role": "président",
                    "modality": "actual",
                    "page": 1,
                    "source_text": source,
                }
            ]
        },
    )
    assert not _supported(result, "holds_role")


def test_t03_thanking_the_president_is_not_a_mandate():
    source = "Jean Dupont remercie le président."
    result = _run_merge(
        source,
        {
            "officers": [
                {
                    "name": "Jean Dupont",
                    "role": "président",
                    "modality": "actual",
                    "page": 1,
                    "source_text": source,
                }
            ]
        },
    )
    assert not _supported(result, "holds_role")


def test_t04_future_presidency_is_not_a_current_mandate():
    source = "Jean Dupont sera président."
    result = _run_merge(
        source,
        {
            "officers": [
                {
                    "name": "Jean Dupont",
                    "role": "président",
                    "modality": "actual",
                    "page": 1,
                    "source_text": source,
                }
            ]
        },
    )
    assert not _supported(result, "holds_role")


def test_t05_percentage_stays_with_its_holder():
    source = "Jean Dupont détient 10 % du capital et Marie Martin détient 25 % du capital."
    result = _run_merge(
        source,
        {
            "stakeholders": [
                {
                    "name": "Jean Dupont",
                    "percentage": "25",
                    "basis": "capital",
                    "modality": "actual",
                    "page": 1,
                    "source_text": source,
                }
            ]
        },
    )
    assert not _supported(result, "holds_stake")
    genuine = _run_merge(
        source,
        {
            "stakeholders": [
                {
                    "name": "Jean Dupont",
                    "percentage": "10",
                    "basis": "capital",
                    "modality": "actual",
                    "page": 1,
                    "source_text": source,
                },
                {
                    "name": "Marie Martin",
                    "percentage": "25",
                    "basis": "capital",
                    "modality": "actual",
                    "page": 1,
                    "source_text": source,
                },
            ]
        },
    )
    supported = {(claim.get("subject"), str(claim.get("object"))) for claim in _supported(genuine, "holds_stake")}
    assert ("Jean Dupont", "10") in supported
    assert ("Marie Martin", "25") in supported


def test_t06_share_count_is_not_a_percentage():
    source = "Jean Dupont détient 25 actions du capital."
    result = _run_merge(
        source,
        {
            "stakeholders": [
                {
                    "name": "Jean Dupont",
                    "percentage": "25",
                    "basis": "capital",
                    "modality": "actual",
                    "page": 1,
                    "source_text": source,
                }
            ]
        },
    )
    assert not _supported(result, "holds_stake")


def test_t07_share_count_does_not_become_the_stated_percentage():
    source = "Jean Dupont détient 25 actions, soit 10 % du capital."
    result = _run_merge(
        source,
        {
            "stakeholders": [
                {
                    "name": "Jean Dupont",
                    "percentage": "25",
                    "basis": "capital",
                    "modality": "actual",
                    "page": 1,
                    "source_text": source,
                }
            ]
        },
    )
    assert not _supported(result, "holds_stake")
    genuine = _run_merge(
        source,
        {
            "stakeholders": [
                {
                    "name": "Jean Dupont",
                    "percentage": "10",
                    "basis": "capital",
                    "modality": "actual",
                    "page": 1,
                    "source_text": source,
                }
            ]
        },
    )
    assert _supported(genuine, "holds_stake")


def test_t08_profit_share_is_not_capital():
    source = "Jean Dupont détient 25 % des bénéfices."
    result = _run_merge(
        source,
        {
            "stakeholders": [
                {
                    "name": "Jean Dupont",
                    "percentage": "25",
                    "basis": "capital",
                    "modality": "actual",
                    "page": 1,
                    "source_text": source,
                }
            ]
        },
    )
    assert not _supported(result, "holds_stake")


def test_t09_current_holding_survives_a_separate_project():
    source = "Jean Dupont envisage de détenir une participation et détient actuellement 10 % du capital."
    result = _run_merge(
        source,
        {
            "stakeholders": [
                {
                    "name": "Jean Dupont",
                    "percentage": "10",
                    "basis": "capital",
                    "modality": "actual",
                    "page": 1,
                    "source_text": source,
                }
            ]
        },
    )
    assert _supported(result, "holds_stake")


def test_t10_mid_sentence_condition_is_not_a_current_holding():
    source = "La société confirme que si Jean Dupont détient 25 % du capital, il disposera d’un droit de veto."
    result = _run_merge(
        source,
        {
            "stakeholders": [
                {
                    "name": "Jean Dupont",
                    "percentage": "25",
                    "basis": "capital",
                    "modality": "actual",
                    "page": 1,
                    "source_text": source,
                }
            ]
        },
    )
    assert not _supported(result, "holds_stake")


def test_t11_current_presidency_does_not_support_leaving():
    source = "Jean Dupont est président."
    result = _run_merge(
        source,
        {
            "officers": [
                {
                    "name": "Jean Dupont",
                    "role": "président",
                    "modality": "actual",
                    "mandate": "leaving",
                    "page": 1,
                    "source_text": source,
                }
            ]
        },
    )
    leaving = [
        claim
        for claim in result.get("claims") or []
        if (claim.get("qualifiers") or {}).get("mandate") == "leaving"
        and claim.get("verification") == "supported_by_source"
    ]
    assert not leaving
    decision = evaluate_promotion(
        "close_officer",
        {"name": "Jean Dupont", "role": "président", "valid_to": "2026-01-01", "mandate": "leaving"},
        source,
        location_status="located",
        verification="supported_by_source",
    )
    assert decision["decision"] != "eligible"


def test_t12_nearby_name_is_not_the_same_person():
    source = "Jean Dupontel est président."
    result = _run_merge(
        source,
        {
            "officers": [
                {
                    "name": "Jean Dupont",
                    "role": "président",
                    "modality": "actual",
                    "page": 1,
                    "source_text": source,
                }
            ]
        },
    )
    assert not _supported(result, "holds_role")


def test_t13_publication_date_is_not_the_meeting_date():
    source = "L’assemblée générale s’est tenue après la publication du 12 mai 2025."
    result = _run_merge(
        source,
        {
            "entities": [
                {
                    "kind": "event",
                    "name": "assemblée générale",
                    "modality": "actual",
                    "page": 1,
                    "source_text": source,
                }
            ],
            "claims": [
                {
                    "subject": "assemblée générale",
                    "predicate": "dated",
                    "object": "2025-05-12",
                    "modality": "actual",
                    "page": 1,
                    "source_text": source,
                }
            ],
        },
    )
    dated = [
        claim
        for claim in result.get("claims") or []
        if claim.get("predicate") in {"dated", "occurred_on"} and claim.get("object") == "2025-05-12"
    ]
    assert dated
    assert all(claim.get("verification") != "supported_by_source" for claim in dated)


def test_t14_stored_conditional_modality_is_not_silently_promoted():
    source = "Jean Dupont détient 25 % du capital."
    result = _run_merge(
        source,
        {
            "claims": [
                {
                    "subject": "Jean Dupont",
                    "predicate": "holds_stake",
                    "object": "25",
                    "modality": "conditional",
                    "page": 1,
                    "source_text": source,
                }
            ]
        },
    )
    stakes = [claim for claim in result.get("claims") or [] if claim.get("predicate") == "holds_stake"]
    assert stakes
    claim = stakes[0]
    if claim.get("verification") == "supported_by_source":
        assert claim.get("modality") == "actual"
        assert claim.get("verification_reason")
        assert "requalif" in str(claim.get("verification_reason") or "") or claim.get("modality_requalified")
    else:
        assert claim.get("verification") in {"unverified", "unsupported"}


def test_positive_mandate_and_holding_remain_supported():
    officer = _run_merge(
        "Jean Dupont est président.",
        {
            "officers": [
                {
                    "name": "Jean Dupont",
                    "role": "président",
                    "modality": "actual",
                    "page": 1,
                    "source_text": "Jean Dupont est président.",
                }
            ]
        },
    )
    holding = _run_merge(
        "Jean Dupont détient 25 % du capital.",
        {
            "stakeholders": [
                {
                    "name": "Jean Dupont",
                    "percentage": "25",
                    "basis": "capital",
                    "modality": "actual",
                    "page": 1,
                    "source_text": "Jean Dupont détient 25 % du capital.",
                }
            ]
        },
    )
    meeting = _run_merge(
        "Le 12 mai 2025, l'assemblée générale s'est tenue.",
        {
            "entities": [
                {
                    "kind": "event",
                    "name": "assemblée générale",
                    "modality": "actual",
                    "page": 1,
                    "source_text": "Le 12 mai 2025, l'assemblée générale s'est tenue.",
                }
            ],
            "claims": [
                {
                    "subject": "assemblée générale",
                    "predicate": "dated",
                    "object": "2025-05-12",
                    "modality": "actual",
                    "page": 1,
                    "source_text": "Le 12 mai 2025, l'assemblée générale s'est tenue.",
                }
            ],
        },
    )
    assert _supported(officer, "holds_role")
    assert _supported(holding, "holds_stake")
    assert _supported(meeting, "dated") or _supported(meeting, "occurred_on")


def test_g01_missing_proof_status_is_not_eligible():
    decision = evaluate_promotion(
        "add_officer",
        {"name": "Jean Dupont", "role": "président"},
        "Jean Dupont est président.",
    )
    assert decision["decision"] != "eligible"


def test_g02_close_without_cessation_is_blocked():
    decision = evaluate_promotion(
        "close_officer",
        {"name": "Jean Dupont", "role": "président", "valid_to": "2026-01-01"},
        "Jean Dupont est président.",
        location_status="located",
        verification="supported_by_source",
    )
    assert decision["decision"] != "eligible"


def test_g03_wrong_mandate_start_date_is_blocked():
    decision = evaluate_promotion(
        "add_officer",
        {"name": "Jean Dupont", "role": "président", "valid_from": "2026-01-01"},
        "Jean Dupont est nommé président le 12 mai 2025.",
        location_status="located",
        verification="supported_by_source",
    )
    assert decision["decision"] != "eligible"


def test_minimal_relation_pairs_keep_true_facts_and_block_false_ones():
    from organizationatlas.extraction import extract_text
    from organizationatlas.extraction.relations import date_relation, mandate_relation

    assert mandate_relation("Jean Dupont est président.", "Jean Dupont", "président")["status"] == "supported"
    assert mandate_relation("Jean Dupont rencontre le président.", "Jean Dupont", "président")["status"] != "supported"
    assert (
        mandate_relation("Marie Martin, présidente, rencontre Jean Dupont.", "Marie Martin", "présidente")["status"]
        == "supported"
    )
    assert (
        mandate_relation("Jean Dupont, président, rencontre Marie Martin.", "Jean Dupont", "président")["status"]
        == "supported"
    )
    holding = extract_text("Jean Dupont détient 25 % du capital.")
    shares = extract_text("Jean Dupont détient 25 actions.")
    profits = extract_text("Jean Dupont détient 25 % des bénéfices.")
    assert any(
        claim.get("verification") == "supported_by_source"
        for claim in holding.get("claims") or []
        if claim.get("predicate") == "holds_stake"
    )
    assert not any(
        claim.get("verification") == "supported_by_source"
        for claim in shares.get("claims") or []
        if claim.get("predicate") == "holds_stake"
    )
    assert not any(
        claim.get("verification") == "supported_by_source"
        for claim in profits.get("claims") or []
        if claim.get("predicate") == "holds_stake"
    )
    assert date_relation("le 12 mai 2025, l'assemblée s'est tenue", "assemblée", "2025-05-12")["status"] == "supported"
    assert (
        date_relation("l'assemblée s'est tenue après la publication du 12 mai 2025", "assemblée", "2025-05-12")[
            "status"
        ]
        != "supported"
    )
    from organizationatlas.extraction.relations import cessation_supported

    resigned = "Jean Dupont a démissionné de son mandat de président le 12 mai 2025."
    current = extract_text("Jean Dupont est président.")
    assert cessation_supported(resigned, "Jean Dupont", "président")
    assert not cessation_supported("Jean Dupont est président.", "Jean Dupont", "président")
    assert not any(
        claim.get("predicate") == "holds_role" and claim.get("verification") == "supported_by_source"
        for claim in extract_text(resigned).get("claims") or []
    )
    assert mandate_relation("Jean Dupont est président.", "Jean Dupont", "président")["status"] == "supported"
    assert any(
        claim.get("predicate") == "holds_role" and claim.get("verification") == "supported_by_source"
        for claim in current.get("claims") or []
    ) or not (current.get("claims") or [])


def test_g04_wrong_holding_basis_is_blocked():
    decision = evaluate_promotion(
        "add_stakeholder",
        {"name": "Jean Dupont", "percentage": "25", "basis": "voting_rights"},
        "Jean Dupont détient 25 % du capital.",
        location_status="located",
        verification="supported_by_source",
    )
    assert decision["decision"] != "eligible"
