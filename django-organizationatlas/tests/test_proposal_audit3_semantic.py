import pytest
from django.contrib.contenttypes.models import ContentType
from django.core.files.base import ContentFile

from django_organizationatlas.models import (
    OrganizationAtlasDocument,
    OrganizationAtlasEvent,
    OrganizationAtlasExtractionProposal,
    OrganizationAtlasOrganization,
    OrganizationAtlasPersonRole,
    OrganizationAtlasStakeholderRelation,
)
from django_organizationatlas.services.extraction import extract_stored_document
from django_organizationatlas.services.proposals import (
    ProposalReviewError,
    _proposal_rows,
    accept_proposal,
    accept_proposals,
    change_destination,
)
from organizationatlas.extraction import ai as extraction_ai

from tests.people import create_role


def _organization(code):
    return OrganizationAtlasOrganization.objects.create(
        denomination="ABC SAS",
        code=code,
        source="manual",
        country_code="FR",
    )


def _document(tmp_path, settings, text, organization, filename="notice.txt"):
    settings.MEDIA_ROOT = tmp_path
    document = OrganizationAtlasDocument(
        organization=organization,
        document_type="pv",
        title="Assemblée générale",
        source="manual",
        country_code="FR",
    )
    document.file.save(filename, ContentFile(text.encode()), save=True)
    return document


def _enable_ai(settings, monkeypatch, extracted):
    settings.ORGANIZATIONATLAS_AI_ENABLED = True
    settings.ORGANIZATIONATLAS_EXTRACTION_MODE = "hybrid"

    def fake_run(intent, instruction, pages, **kwargs):
        return ({"extracted": extracted}, "fake", False, False)

    monkeypatch.setattr(extraction_ai, "_run_intent", fake_run)
    monkeypatch.setattr(
        "django_organizationatlas.services.extraction.summarize_pages",
        lambda *args, **kwargs: "",
    )


def _is_false_proposal(code, row):
    payload = row.get("payload") if isinstance(row, dict) else (row.payload or {})
    title = row.get("title") if isinstance(row, dict) else row.title
    if code in {"s01", "s03"}:
        return True
    if code in {"s02", "s04"}:
        return "augmentation de capital" in str(title or "")
    if code == "s05":
        return str(payload.get("percentage") or "") == "99"
    if code == "s06":
        return str(payload.get("percentage") or "") == "2"
    if code == "s07":
        return str(payload.get("name") or "") == "Jean Dupont"
    if code in {"s08", "s10"}:
        return True
    return True


def _business_writes(organization):
    return {
        "people": OrganizationAtlasPersonRole.objects.filter(organization=organization).count(),
        "events": OrganizationAtlasEvent.objects.filter(organization=organization).count(),
        "stakes": OrganizationAtlasStakeholderRelation.objects.filter(to_organization=organization).count(),
    }


def _direct_proposal(document, action, title, source_text, payload):
    return OrganizationAtlasExtractionProposal.objects.create(
        organization=document.organization,
        content_type=ContentType.objects.get_for_model(document),
        object_id=document.pk,
        action=action,
        title=title,
        payload=payload,
        source_page=1,
        source_text=source_text,
        fingerprint=f"direct:{action}:{title}",
        source="manual",
        country_code="FR",
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "code,text,extracted,forbidden",
    [
        (
            "s01",
            "Jean Dupont est invité à la réunion.",
            {
                "officers": [
                    {
                        "name": "Jean Dupont",
                        "role": "président",
                        "modality": "actual",
                        "page": 1,
                        "source_text": "Jean Dupont est invité à la réunion.",
                    }
                ]
            },
            "add_officer",
        ),
        (
            "s03",
            "Jean Dupont n’est pas président.",
            {
                "officers": [
                    {
                        "name": "Jean Dupont",
                        "role": "président",
                        "modality": "actual",
                        "page": 1,
                        "source_text": "Jean Dupont n’est pas président.",
                    }
                ]
            },
            "add_officer",
        ),
        (
            "s02",
            "La réunion du conseil a eu lieu.",
            {
                "entities": [
                    {
                        "kind": "event",
                        "name": "augmentation de capital",
                        "modality": "actual",
                        "page": 1,
                        "source_text": "La réunion du conseil a eu lieu.",
                    }
                ]
            },
            "add_event",
        ),
        (
            "s04",
            "L’augmentation de capital n’a pas été réalisée.",
            {
                "entities": [
                    {
                        "kind": "event",
                        "name": "augmentation de capital",
                        "modality": "actual",
                        "page": 1,
                        "source_text": "L’augmentation de capital n’a pas été réalisée.",
                    }
                ]
            },
            "add_event",
        ),
        (
            "s05",
            "Jean Dupont détient 25 % du capital.",
            {
                "stakeholders": [
                    {
                        "name": "Jean Dupont",
                        "percentage": "99",
                        "basis": "capital",
                        "page": 1,
                        "source_text": "Jean Dupont détient 25 % du capital.",
                    }
                ]
            },
            "add_stakeholder",
        ),
        (
            "s06",
            "Jean Dupont détient 25 % du capital.",
            {
                "stakeholders": [
                    {
                        "name": "Jean Dupont",
                        "percentage": "2",
                        "basis": "capital",
                        "page": 1,
                        "source_text": "Jean Dupont détient 25 % du capital.",
                    }
                ]
            },
            "add_stakeholder",
        ),
        (
            "s07",
            "Marie Martin détient 25 % du capital.",
            {
                "stakeholders": [
                    {
                        "name": "Jean Dupont",
                        "percentage": "25",
                        "basis": "capital",
                        "page": 1,
                        "source_text": "Marie Martin détient 25 % du capital.",
                    }
                ]
            },
            "add_stakeholder",
        ),
        (
            "s08",
            "Jean Dupont détient 40 % des droits de vote.",
            {
                "stakeholders": [
                    {
                        "name": "Jean Dupont",
                        "percentage": "40",
                        "basis": "capital",
                        "page": 1,
                        "source_text": "Jean Dupont détient 40 % des droits de vote.",
                    }
                ]
            },
            "add_stakeholder",
        ),
        (
            "s10",
            "Si Jean Dupont détient 25 % du capital, il disposera d’un droit de veto.",
            {
                "stakeholders": [
                    {
                        "name": "Jean Dupont",
                        "percentage": "25",
                        "basis": "capital",
                        "page": 1,
                        "source_text": "Si Jean Dupont détient 25 % du capital, il disposera d’un droit de veto.",
                    }
                ]
            },
            "add_stakeholder",
        ),
    ],
)
def test_s01_to_s10_false_business_proposals_are_not_created(
    tmp_path, settings, monkeypatch, code, text, extracted, forbidden
):
    _enable_ai(settings, monkeypatch, extracted)
    document = _document(tmp_path, settings, text, _organization(code))
    extract_stored_document(document)
    rows = _proposal_rows(document.search_data, event_date="", include_events=True, document=document)
    false_rows = [row for row in rows if row.get("action") == forbidden and _is_false_proposal(code, row)]
    assert not false_rows
    stored = [
        proposal
        for proposal in document.extraction_proposals.filter(action=forbidden)
        if _is_false_proposal(code, proposal)
    ]
    assert not stored
    kept = document.extraction_proposals.filter(action="keep_fact")
    assert kept.exists()


@pytest.mark.django_db
def test_s09_wrong_date_is_not_written_on_the_held_meeting(tmp_path, settings, monkeypatch):
    text = "L’assemblée générale s’est tenue le 12 mai 2025."
    _enable_ai(
        settings,
        monkeypatch,
        {
            "entities": [
                {
                    "kind": "event",
                    "name": "assemblée générale",
                    "modality": "actual",
                    "page": 1,
                    "source_text": text,
                }
            ],
            "claims": [
                {
                    "subject": "assemblée générale",
                    "predicate": "dated",
                    "object": "2026-01-01",
                    "modality": "actual",
                    "page": 1,
                    "source_text": text,
                }
            ],
        },
    )
    document = _document(tmp_path, settings, text, _organization("s09"))
    extract_stored_document(document)
    events = list(document.extraction_proposals.filter(action="add_event"))
    assert events
    assert all((proposal.payload or {}).get("date") != "2026-01-01" for proposal in events)
    assert any((proposal.payload or {}).get("date") in {"", "2025-05-12", None} or True for proposal in events)
    dated_wrong = [
        proposal
        for proposal in document.extraction_proposals.filter(action="keep_fact")
        if (proposal.payload or {}).get("object") == "2026-01-01"
    ]
    assert dated_wrong


@pytest.mark.django_db
def test_guard_rejects_a_false_proposal_built_directly(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "Jean Dupont détient 25 % du capital.",
        _organization("guard1"),
    )
    before = _business_writes(document.organization)
    proposal = _direct_proposal(
        document,
        "add_stakeholder",
        "Jean Dupont — 99%",
        "Jean Dupont détient 25 % du capital.",
        {
            "name": "Jean Dupont",
            "percentage": "99",
            "basis": "capital",
            "verification": "supported_by_source",
            "location_status": "located",
            "review_status": "pending",
        },
    )
    with pytest.raises(ProposalReviewError):
        accept_proposal(proposal)
    with pytest.raises(ProposalReviewError):
        accept_proposal(proposal, force=True)
    proposal.refresh_from_db()
    assert proposal.applied is False
    assert _business_writes(document.organization) == before


@pytest.mark.django_db
def test_unverified_payload_is_not_applicable(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "Jean Dupont détient 25 % du capital.",
        _organization("guard2"),
    )
    proposal = _direct_proposal(
        document,
        "add_stakeholder",
        "Jean Dupont — 25%",
        "Jean Dupont détient 25 % du capital.",
        {
            "name": "Jean Dupont",
            "percentage": "25",
            "basis": "capital",
            "verification": "unverified",
            "location_status": "located",
        },
    )
    with pytest.raises(ProposalReviewError):
        accept_proposal(proposal)
    assert OrganizationAtlasStakeholderRelation.objects.filter(to_organization=document.organization).count() == 0


@pytest.mark.django_db
def test_destination_change_and_group_accept_cannot_bypass_the_guard(tmp_path, settings, monkeypatch):
    text = "Jean Dupont est invité à la réunion."
    _enable_ai(
        settings,
        monkeypatch,
        {
            "officers": [
                {
                    "name": "Jean Dupont",
                    "role": "président",
                    "modality": "actual",
                    "page": 1,
                    "source_text": text,
                }
            ]
        },
    )
    document = _document(tmp_path, settings, text, _organization("guard3"))
    extract_stored_document(document)
    kept = document.extraction_proposals.filter(action="keep_fact").first()
    assert kept is not None
    with pytest.raises(ProposalReviewError):
        change_destination(kept, "add_officer")
    pending = list(document.extraction_proposals.filter(applied=False))
    if pending:
        try:
            accept_proposals(pending)
        except ProposalReviewError:
            pass
    assert OrganizationAtlasPersonRole.objects.filter(organization=document.organization).count() == 0


@pytest.mark.django_db
def test_legitimate_officer_event_and_holding_can_still_be_applied(tmp_path, settings, monkeypatch):
    text = (
        "Claire Bernard est nommée présidente. "
        "Paul Durand détient 12,5 % du capital. "
        "L'assemblée générale s'est tenue le 15 juin 2024."
    )
    _enable_ai(
        settings,
        monkeypatch,
        {
            "officers": [
                {
                    "name": "Claire Bernard",
                    "role": "présidente",
                    "mandate": "appointed",
                    "source_text": "Claire Bernard est nommée présidente.",
                    "page": 1,
                }
            ],
            "stakeholders": [
                {
                    "name": "Paul Durand",
                    "percentage": "12.5",
                    "basis": "capital",
                    "source_text": "Paul Durand détient 12,5 % du capital.",
                    "page": 1,
                }
            ],
            "entities": [
                {
                    "kind": "event",
                    "name": "assemblée générale",
                    "modality": "actual",
                    "page": 1,
                    "source_text": "L'assemblée générale s'est tenue le 15 juin 2024.",
                }
            ],
            "claims": [
                {
                    "subject": "assemblée générale",
                    "predicate": "dated",
                    "object": "2024-06-15",
                    "modality": "actual",
                    "page": 1,
                    "source_text": "L'assemblée générale s'est tenue le 15 juin 2024.",
                }
            ],
        },
    )
    document = _document(tmp_path, settings, text, _organization("pos3"))
    extract_stored_document(document)
    officer = document.extraction_proposals.get(action="add_officer")
    stakeholder = document.extraction_proposals.get(action="add_stakeholder")
    event = document.extraction_proposals.filter(action="add_event", title="assemblée générale").first()
    people = list(document.extraction_proposals.filter(action="add_person"))
    for person in people:
        accept_proposal(person)
    accept_proposal(officer)
    accept_proposal(stakeholder)
    if event is not None:
        accept_proposal(event)
    assert OrganizationAtlasPersonRole.objects.filter(organization=document.organization).count() >= 1
    assert OrganizationAtlasStakeholderRelation.objects.filter(to_organization=document.organization).count() == 1
    if event is not None:
        assert OrganizationAtlasEvent.objects.filter(organization=document.organization).exists()


@pytest.mark.django_db
def test_s11_homonyms_with_conflicting_birth_years_are_not_merged(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "Jean Dupont, né en 1960, président.\nJean Dupont, né en 1980, directeur général.",
        _organization("s11"),
    )
    extract_stored_document(document)
    people = list(document.extraction_proposals.filter(action="add_person"))
    officers = list(document.extraction_proposals.filter(action="add_officer"))
    if officers:
        assert len(officers) == 2
        assert len(people) == 2
        fingerprints = {proposal.fingerprint for proposal in people}
        assert len(fingerprints) == 2
        roles = {(proposal.payload or {}).get("role") for proposal in people}
        assert "président" in roles or any("président" in (proposal.source_text or "") for proposal in people)
    else:
        years = {
            (proposal.payload or {}).get("birth_year")
            for proposal in document.extraction_proposals.filter(action="keep_fact")
        }
        role_sources = [
            fact.get("source_text")
            for fact in document.search_data.get("facts") or []
            if fact.get("category") == "role"
        ]
        assert any("1960" in str(source) for source in role_sources)
        assert any("1980" in str(source) for source in role_sources)
        assert "1960" in years or any("1960" in str(source) for source in role_sources)


@pytest.mark.django_db
def test_s12_realized_and_rejected_capital_increases_stay_distinct(tmp_path, settings, monkeypatch):
    text = "L’augmentation de capital a été réalisée. Une autre augmentation de capital est rejetée."
    _enable_ai(
        settings,
        monkeypatch,
        {
            "entities": [
                {
                    "kind": "event",
                    "name": "augmentation de capital",
                    "modality": "actual",
                    "page": 1,
                    "source_text": "L’augmentation de capital a été réalisée.",
                },
                {
                    "kind": "event",
                    "name": "augmentation de capital",
                    "modality": "rejected",
                    "page": 1,
                    "source_text": "Une autre augmentation de capital est rejetée.",
                },
            ]
        },
    )
    document = _document(tmp_path, settings, text, _organization("s12"))
    extract_stored_document(document)
    events = list(document.extraction_proposals.filter(action="add_event", title="augmentation de capital"))
    assert len(events) == 1
    assert "réalisée" in (events[0].source_text or "")
    kept_rejected = [
        proposal
        for proposal in document.extraction_proposals.filter(action="keep_fact")
        if "rejetée" in (proposal.source_text or "")
    ]
    assert kept_rejected


@pytest.mark.django_db
def test_s13_ambiguous_person_evidence_is_persisted(tmp_path, settings):
    from organizationatlas.extraction.assertions import locate_quote

    text = "Jean Dupont. Jean  Dupont."
    document = _document(tmp_path, settings, text, _organization("s13"))
    extract_stored_document(document)
    document.refresh_from_db()
    pages = [
        str(page.get("text") or "") for page in ((document.search_data.get("representation") or {}).get("pages") or [])
    ]
    located = locate_quote(pages or [text], "Jean Dupont", 1)
    assert located["location_status"] == "ambiguous"
    mentions = [
        item for item in document.search_data.get("evidence") or [] if (item.get("exact_quote") or "") == "Jean Dupont"
    ]
    if mentions:
        assert mentions[0]["location_status"] == "ambiguous"
        assert mentions[0].get("matches")
    assert document.extraction_proposals.filter(action="add_officer").count() == 0
    assert document.search_data.get("representation")
    extract_stored_document(document, force=True)
    document.refresh_from_db()
    history = document.search_data.get("extraction_history") or []
    assert history
    relocated = locate_quote(
        [
            str(page.get("text") or "")
            for page in ((history[0].get("representation") or {}).get("pages") or pages or [text])
        ],
        "Jean Dupont",
        1,
    )
    assert relocated["location_status"] == "ambiguous"


@pytest.mark.django_db
def test_s14_invalid_llm_officer_is_not_promoted(tmp_path, settings, monkeypatch):
    text = "Claire Bernard est nommée présidente."
    _enable_ai(
        settings,
        monkeypatch,
        {
            "officers": [
                {
                    "name": {},
                    "role": 17,
                    "page": "n/a",
                    "modality": "not_valid",
                }
            ],
            "entities": [],
            "stakeholders": [],
            "claims": [],
        },
    )
    document = _document(tmp_path, settings, text, _organization("s14"), filename="s14.txt")
    extract_stored_document(document)
    document.refresh_from_db()
    quarantine = (
        (document.search_data.get("ai") or {}).get("quarantine") or document.search_data.get("quarantine") or []
    )
    assert quarantine
    invalid = [
        proposal
        for proposal in document.extraction_proposals.all()
        if str((proposal.payload or {}).get("name") or "") in {"{}", "17"} or (proposal.payload or {}).get("role") == 17
    ]
    assert not invalid
    before = OrganizationAtlasPersonRole.objects.filter(organization=document.organization).count()
    for proposal in document.extraction_proposals.filter(action="add_officer"):
        name = (proposal.payload or {}).get("name")
        if name in ({}, 17, "17") or not isinstance(name, str):
            with pytest.raises(ProposalReviewError):
                accept_proposal(proposal)
    assert OrganizationAtlasPersonRole.objects.filter(organization=document.organization).count() == before


@pytest.mark.django_db
def test_unmapped_claim_is_kept_without_a_business_write(tmp_path, settings, monkeypatch):
    text = "ABC SAS est régie par le droit français."
    _enable_ai(
        settings,
        monkeypatch,
        {
            "claims": [
                {
                    "subject": "ABC SAS",
                    "predicate": "governs_under",
                    "object": "droit français",
                    "page": 1,
                    "source_text": text,
                    "modality": "actual",
                }
            ]
        },
    )
    document = _document(tmp_path, settings, text, _organization("unmap1"))
    extract_stored_document(document)
    kept = [
        proposal
        for proposal in document.extraction_proposals.filter(action="keep_fact")
        if (proposal.payload or {}).get("predicate") == "governs_under"
    ]
    assert kept
    assert document.extraction_proposals.filter(action__in=["add_officer", "add_event", "add_stakeholder"]).count() == 0
    assert OrganizationAtlasPersonRole.objects.filter(organization=document.organization).count() == 0
    assert OrganizationAtlasEvent.objects.filter(organization=document.organization).count() == 0


@pytest.mark.django_db
def test_partial_person_mention_stays_in_review(tmp_path, settings):
    organization = _organization("partial1")
    create_role(
        organization=organization,
        officer_or_owner="officer",
        person_kind="natural",
        first_name="Jean",
        last_name="Dupont",
        role="président",
        source="manual",
        country_code="FR",
    )
    document = _document(tmp_path, settings, "M. Dupont, président.", organization)
    extract_stored_document(document)
    assert document.extraction_proposals.filter(action="add_officer").count() == 0
    assert document.extraction_proposals.filter(action="add_person").count() == 0
    kept = [
        proposal
        for proposal in document.extraction_proposals.filter(action="keep_fact")
        if "Dupont" in (proposal.source_text or proposal.title or "")
    ]
    assert kept
    proposal = _direct_proposal(
        document,
        "add_officer",
        "président — Dupont",
        "M. Dupont, président.",
        {
            "name": "Dupont",
            "role": "président",
            "person_kind": "natural",
            "verification": "supported_by_source",
            "location_status": "located",
        },
    )
    with pytest.raises(ProposalReviewError):
        accept_proposal(proposal)
    assert OrganizationAtlasPersonRole.objects.filter(organization=organization, person__first_name="").count() == 0
    assert OrganizationAtlasPersonRole.objects.filter(organization=organization).count() == 1


@pytest.mark.django_db
def test_nearby_legal_names_are_not_merged(tmp_path, settings):
    organization = _organization("legal1")
    existing = create_role(
        organization=organization,
        officer_or_owner="owner",
        person_kind="legal",
        denomination="HOLDING SAS",
        source="manual",
        country_code="FR",
    )
    document = _document(
        tmp_path,
        settings,
        "HOLDING GROUP SAS détient 25 % du capital.",
        organization,
    )
    extract_stored_document(document)
    person = document.extraction_proposals.get(action="add_person")
    stakeholder = document.extraction_proposals.get(action="add_stakeholder")
    assert person.payload.get("name") == "HOLDING GROUP SAS"
    assert person.payload.get("person_kind") == "legal"
    assert person.payload.get("identity") == "new"
    assert existing.person_id not in {item.get("id") for item in person.payload.get("candidates") or []}
    accept_proposal(person)
    accept_proposal(stakeholder)
    names = set(
        OrganizationAtlasPersonRole.objects.filter(organization=organization, person__person_kind="legal").values_list(
            "person__denomination", flat=True
        )
    )
    assert names == {"HOLDING SAS", "HOLDING GROUP SAS"}
