import threading
import time

import pytest
from django.contrib.contenttypes.models import ContentType
from django.core.files.base import ContentFile
from django.db import OperationalError, connection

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
    accept_proposal,
    accept_proposals,
    change_destination,
    reject_proposal,
)
from organizationatlas.extraction import ai as extraction_ai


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


def _apply_pending(document):
    pending = list(document.extraction_proposals.filter(applied=False).exclude(action="keep_fact"))
    people = [item for item in pending if item.action == "add_person"]
    others = [item for item in pending if item.action != "add_person"]
    for proposal in [*people, *others]:
        try:
            accept_proposal(proposal)
        except ProposalReviewError:
            continue


OFFICER_TEXT = "M. Jean Dupont, directeur général."


def _officer_pair(document):
    person = document.extraction_proposals.get(action="add_person")
    officer = document.extraction_proposals.get(action="add_officer")
    return person, officer


CASES = [
    (
        "t01",
        "Jean Dupont assiste à la réunion avec Marie Martin, présidente.",
        {
            "officers": [
                {
                    "name": "Jean Dupont",
                    "role": "présidente",
                    "modality": "actual",
                    "page": 1,
                    "source_text": "Jean Dupont assiste à la réunion avec Marie Martin, présidente.",
                }
            ]
        },
        "add_officer",
    ),
    (
        "t02",
        "Jean Dupont rencontre Paul Martin, président.",
        {
            "officers": [
                {
                    "name": "Jean Dupont",
                    "role": "président",
                    "modality": "actual",
                    "page": 1,
                    "source_text": "Jean Dupont rencontre Paul Martin, président.",
                }
            ]
        },
        "add_officer",
    ),
    (
        "t03",
        "Jean Dupont remercie le président.",
        {
            "officers": [
                {
                    "name": "Jean Dupont",
                    "role": "président",
                    "modality": "actual",
                    "page": 1,
                    "source_text": "Jean Dupont remercie le président.",
                }
            ]
        },
        "add_officer",
    ),
    (
        "t04",
        "Jean Dupont sera président.",
        {
            "officers": [
                {
                    "name": "Jean Dupont",
                    "role": "président",
                    "modality": "actual",
                    "page": 1,
                    "source_text": "Jean Dupont sera président.",
                }
            ]
        },
        "add_officer",
    ),
    (
        "t05",
        "Jean Dupont détient 10 % du capital et Marie Martin détient 25 % du capital.",
        {
            "stakeholders": [
                {
                    "name": "Jean Dupont",
                    "percentage": "25",
                    "basis": "capital",
                    "modality": "actual",
                    "page": 1,
                    "source_text": "Jean Dupont détient 10 % du capital et Marie Martin détient 25 % du capital.",
                }
            ]
        },
        "add_stakeholder",
    ),
    (
        "t06",
        "Jean Dupont détient 25 actions du capital.",
        {
            "stakeholders": [
                {
                    "name": "Jean Dupont",
                    "percentage": "25",
                    "basis": "capital",
                    "modality": "actual",
                    "page": 1,
                    "source_text": "Jean Dupont détient 25 actions du capital.",
                }
            ]
        },
        "add_stakeholder",
    ),
    (
        "t08",
        "Jean Dupont détient 25 % des bénéfices.",
        {
            "stakeholders": [
                {
                    "name": "Jean Dupont",
                    "percentage": "25",
                    "basis": "capital",
                    "modality": "actual",
                    "page": 1,
                    "source_text": "Jean Dupont détient 25 % des bénéfices.",
                }
            ]
        },
        "add_stakeholder",
    ),
    (
        "t10",
        "La société confirme que si Jean Dupont détient 25 % du capital, il disposera d’un droit de veto.",
        {
            "stakeholders": [
                {
                    "name": "Jean Dupont",
                    "percentage": "25",
                    "basis": "capital",
                    "modality": "actual",
                    "page": 1,
                    "source_text": "La société confirme que si Jean Dupont détient 25 % du capital, il disposera d’un droit de veto.",
                }
            ]
        },
        "add_stakeholder",
    ),
    (
        "t11",
        "Jean Dupont est président.",
        {
            "officers": [
                {
                    "name": "Jean Dupont",
                    "role": "président",
                    "modality": "actual",
                    "mandate": "leaving",
                    "page": 1,
                    "source_text": "Jean Dupont est président.",
                }
            ]
        },
        "close_officer",
    ),
    (
        "t12",
        "Jean Dupontel est président.",
        {
            "officers": [
                {
                    "name": "Jean Dupont",
                    "role": "président",
                    "modality": "actual",
                    "page": 1,
                    "source_text": "Jean Dupontel est président.",
                }
            ]
        },
        "add_officer",
    ),
]


@pytest.mark.django_db
@pytest.mark.parametrize("code,text,extracted,forbidden", CASES)
def test_t_false_business_writes_are_not_applied(tmp_path, settings, monkeypatch, code, text, extracted, forbidden):
    _enable_ai(settings, monkeypatch, extracted)
    document = _document(tmp_path, settings, text, _organization(code))
    extract_stored_document(document)
    before = _business_writes(document.organization)
    _apply_pending(document)
    after = _business_writes(document.organization)
    forbidden_rows = document.extraction_proposals.filter(action=forbidden, applied=True)
    if forbidden == "add_stakeholder":
        forbidden_rows = [
            proposal
            for proposal in forbidden_rows
            if str((proposal.payload or {}).get("percentage") or "").startswith("25")
            and str((proposal.payload or {}).get("name") or "") == "Jean Dupont"
        ]
        assert not forbidden_rows
    else:
        assert not forbidden_rows.exists()
    if forbidden == "add_stakeholder":
        false_stakes = [
            relation
            for relation in OrganizationAtlasStakeholderRelation.objects.filter(to_organization=document.organization)
            if str(relation.percentage).startswith("25") and "Jean Dupont" in str(relation)
        ]
        assert not false_stakes
    elif forbidden == "close_officer":
        assert (
            after["people"] == before["people"]
            or not OrganizationAtlasPersonRole.objects.filter(
                organization=document.organization, valid_to__isnull=False
            ).exists()
        )
    elif forbidden == "add_officer":
        assert not OrganizationAtlasPersonRole.objects.filter(
            organization=document.organization, role__icontains="président"
        ).exists()
        assert not OrganizationAtlasPersonRole.objects.filter(
            organization=document.organization, role__icontains="présidente"
        ).exists()
    else:
        assert after == before


@pytest.mark.django_db
def test_t07_share_count_stays_blocked_and_true_percentage_can_apply(tmp_path, settings, monkeypatch):
    text = "Jean Dupont détient 25 actions, soit 10 % du capital."
    _enable_ai(
        settings,
        monkeypatch,
        {
            "stakeholders": [
                {
                    "name": "Jean Dupont",
                    "percentage": "25",
                    "basis": "capital",
                    "modality": "actual",
                    "page": 1,
                    "source_text": text,
                }
            ]
        },
    )
    document = _document(tmp_path, settings, text, _organization("t07"))
    extract_stored_document(document)
    _apply_pending(document)
    false_stakes = [
        relation
        for relation in OrganizationAtlasStakeholderRelation.objects.filter(to_organization=document.organization)
        if str(relation.percentage).startswith("25")
    ]
    assert not false_stakes

    _enable_ai(
        settings,
        monkeypatch,
        {
            "stakeholders": [
                {
                    "name": "Jean Dupont",
                    "percentage": "10",
                    "basis": "capital",
                    "modality": "actual",
                    "page": 1,
                    "source_text": text,
                }
            ]
        },
    )
    document = _document(tmp_path, settings, text, _organization("t07b"))
    extract_stored_document(document)
    people = list(document.extraction_proposals.filter(action="add_person"))
    for person in people:
        accept_proposal(person)
    stakeholder = document.extraction_proposals.filter(action="add_stakeholder").first()
    assert stakeholder is not None
    accept_proposal(stakeholder)
    relation = OrganizationAtlasStakeholderRelation.objects.get(to_organization=document.organization)
    assert relation.percentage == 10 or str(relation.percentage).startswith("10")


@pytest.mark.django_db
def test_t09_current_holding_can_still_be_applied(tmp_path, settings, monkeypatch):
    text = "Jean Dupont envisage de détenir une participation et détient actuellement 10 % du capital."
    _enable_ai(
        settings,
        monkeypatch,
        {
            "stakeholders": [
                {
                    "name": "Jean Dupont",
                    "percentage": "10",
                    "basis": "capital",
                    "modality": "actual",
                    "page": 1,
                    "source_text": text,
                }
            ]
        },
    )
    document = _document(tmp_path, settings, text, _organization("t09"))
    extract_stored_document(document)
    for person in document.extraction_proposals.filter(action="add_person"):
        accept_proposal(person)
    stakeholder = document.extraction_proposals.get(action="add_stakeholder")
    accept_proposal(stakeholder)
    assert OrganizationAtlasStakeholderRelation.objects.filter(to_organization=document.organization).count() == 1


@pytest.mark.django_db
def test_t13_publication_date_is_not_written_on_the_meeting(tmp_path, settings, monkeypatch):
    text = "L’assemblée générale s’est tenue après la publication du 12 mai 2025."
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
            ]
        },
    )
    document = _document(tmp_path, settings, text, _organization("t13"))
    extract_stored_document(document)
    event = document.extraction_proposals.filter(action="add_event", title="assemblée générale").first()
    if event is not None:
        accept_proposal(event)
        stored = OrganizationAtlasEvent.objects.get(organization=document.organization)
        assert stored.date is None or stored.date.isoformat() != "2025-05-12"
    dated = [
        proposal
        for proposal in document.extraction_proposals.filter(action="add_event")
        if str((proposal.payload or {}).get("date") or "") == "2025-05-12"
    ]
    assert not dated


@pytest.mark.django_db
def test_t14_conditional_payload_is_not_applied_as_a_current_holding(tmp_path, settings, monkeypatch):
    text = "Jean Dupont détient 25 % du capital."
    _enable_ai(
        settings,
        monkeypatch,
        {
            "claims": [
                {
                    "subject": "Jean Dupont",
                    "predicate": "holds_stake",
                    "object": "25",
                    "modality": "conditional",
                    "page": 1,
                    "source_text": text,
                }
            ]
        },
    )
    document = _document(tmp_path, settings, text, _organization("t14"))
    extract_stored_document(document)
    stakeholder = document.extraction_proposals.filter(action="add_stakeholder").first()
    if stakeholder is None:
        assert OrganizationAtlasStakeholderRelation.objects.filter(to_organization=document.organization).count() == 0
        return
    payload = stakeholder.payload or {}
    assert payload.get("modality") in {"actual", "", None} or payload.get("verification_reason")
    if payload.get("modality") == "conditional":
        with pytest.raises(ProposalReviewError):
            accept_proposal(stakeholder)
        assert OrganizationAtlasStakeholderRelation.objects.filter(to_organization=document.organization).count() == 0


@pytest.mark.django_db
def test_g01_legacy_proposal_without_proof_status_is_not_applied(tmp_path, settings):
    document = _document(tmp_path, settings, "Jean Dupont est président.", _organization("g01"))
    extract_stored_document(document)
    proposal = _direct_proposal(
        document,
        "add_officer",
        "président — Jean Dupont",
        "Jean Dupont est président.",
        {"name": "Jean Dupont", "role": "président", "person_kind": "natural"},
    )
    before = _business_writes(document.organization)
    with pytest.raises(ProposalReviewError):
        accept_proposal(proposal)
    with pytest.raises(ProposalReviewError):
        accept_proposal(proposal, force=True)
    assert _business_writes(document.organization) == before


@pytest.mark.django_db
def test_g05_fabricated_citation_is_not_applied(tmp_path, settings):
    document = _document(tmp_path, settings, "Jean Dupont est président.", _organization("g05"))
    extract_stored_document(document)
    proposal = _direct_proposal(
        document,
        "add_officer",
        "président — Jean Dupont",
        "Jean Dupont, président de la société.",
        {
            "name": "Jean Dupont",
            "role": "président",
            "person_kind": "natural",
            "verification": "supported_by_source",
            "location_status": "located",
        },
    )
    before = _business_writes(document.organization)
    with pytest.raises(ProposalReviewError):
        accept_proposal(proposal)
    with pytest.raises(ProposalReviewError):
        accept_proposal(proposal, force=True)
    try:
        change_destination(proposal, "keep_fact")
    except ProposalReviewError:
        pass
    assert _business_writes(document.organization) == before


@pytest.mark.django_db
def test_g02_g03_g04_direct_payloads_are_not_applied(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "Jean Dupont est nommé président le 12 mai 2025. Jean Dupont détient 25 % du capital.",
        _organization("g234"),
    )
    extract_stored_document(document)
    close = _direct_proposal(
        document,
        "close_officer",
        "président partant — Jean Dupont",
        "Jean Dupont est président.",
        {
            "name": "Jean Dupont",
            "role": "président",
            "valid_to": "2026-01-01",
            "verification": "supported_by_source",
            "location_status": "located",
        },
    )
    dated = _direct_proposal(
        document,
        "add_officer",
        "président — Jean Dupont",
        "Jean Dupont est nommé président le 12 mai 2025.",
        {
            "name": "Jean Dupont",
            "role": "président",
            "valid_from": "2026-01-01",
            "verification": "supported_by_source",
            "location_status": "located",
        },
    )
    stake = _direct_proposal(
        document,
        "add_stakeholder",
        "Jean Dupont — 25%",
        "Jean Dupont détient 25 % du capital.",
        {
            "name": "Jean Dupont",
            "percentage": "25",
            "basis": "voting_rights",
            "verification": "supported_by_source",
            "location_status": "located",
        },
    )
    before = _business_writes(document.organization)
    for proposal in (close, dated, stake):
        with pytest.raises(ProposalReviewError):
            accept_proposal(proposal)
        with pytest.raises(ProposalReviewError):
            accept_proposals([proposal])
    assert _business_writes(document.organization) == before


@pytest.mark.django_db
def test_legitimate_officer_can_still_be_applied(tmp_path, settings, monkeypatch):
    text = "Jean Dupont est président."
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
    document = _document(tmp_path, settings, text, _organization("pos4"))
    extract_stored_document(document)
    for person in document.extraction_proposals.filter(action="add_person"):
        accept_proposal(person)
    officer = document.extraction_proposals.get(action="add_officer")
    accept_proposal(officer)
    assert OrganizationAtlasPersonRole.objects.filter(
        organization=document.organization, role__icontains="président"
    ).exists()


@pytest.mark.django_db
def test_stale_or_foreign_proof_is_not_applied(tmp_path, settings):
    document = _document(tmp_path, settings, "Jean Dupont est président.", _organization("proof4"))
    extract_stored_document(document)
    other = _document(
        tmp_path, settings, "Marie Martin est présidente.", _organization("proof4b"), filename="other.txt"
    )
    extract_stored_document(other)
    stale = _direct_proposal(
        document,
        "add_officer",
        "président — Jean Dupont",
        "Jean Dupont est président.",
        {
            "name": "Jean Dupont",
            "role": "président",
            "person_kind": "natural",
            "verification": "supported_by_source",
            "location_status": "located",
            "representation_id": "obsolete-representation",
            "file_hash": "0" * 64,
        },
    )
    foreign = OrganizationAtlasExtractionProposal.objects.create(
        organization=other.organization,
        content_type=ContentType.objects.get_for_model(other),
        object_id=other.pk,
        action="add_officer",
        title="président — Jean Dupont",
        payload={
            "name": "Jean Dupont",
            "role": "président",
            "person_kind": "natural",
            "verification": "supported_by_source",
            "location_status": "located",
        },
        source_page=1,
        source_text="Jean Dupont est président.",
        fingerprint="direct:foreign:officer",
        source="manual",
        country_code="FR",
    )
    before = _business_writes(document.organization)
    other_before = _business_writes(other.organization)
    with pytest.raises(ProposalReviewError):
        accept_proposal(stale)
    with pytest.raises(ProposalReviewError):
        accept_proposal(foreign)
    assert _business_writes(document.organization) == before
    assert _business_writes(other.organization) == other_before


@pytest.mark.django_db
def test_missing_proof_and_wrong_offsets_are_not_applied(tmp_path, settings):
    document = _document(tmp_path, settings, OFFICER_TEXT, _organization("proofmiss"))
    extract_stored_document(document)
    _person, officer = _officer_pair(document)
    snapshot = dict((officer.payload or {}).get("evidence_snapshot") or {})
    assert isinstance(snapshot.get("start"), int)
    assert isinstance(snapshot.get("end"), int)
    officer.payload = {
        **(officer.payload or {}),
        "start": 99,
        "end": 120,
        "evidence_snapshot": {**snapshot, "start": 99, "end": 120},
    }
    officer.save(update_fields=["payload"])
    missing = OrganizationAtlasDocument(
        organization=document.organization,
        document_type="pv",
        title="Sans preuve",
        source="manual",
        country_code="FR",
    )
    missing.save()
    absent = OrganizationAtlasExtractionProposal.objects.create(
        organization=document.organization,
        content_type=ContentType.objects.get_for_model(missing),
        object_id=missing.pk,
        action="add_officer",
        title="directeur général — Jean Dupont",
        payload={
            "name": "Jean Dupont",
            "role": "directeur général",
            "person_kind": "natural",
            "verification": "supported_by_source",
            "location_status": "located",
        },
        source_page=1,
        source_text=OFFICER_TEXT,
        fingerprint="direct:missing:officer",
        source="manual",
        country_code="FR",
    )
    before = _business_writes(document.organization)
    with pytest.raises(ProposalReviewError):
        accept_proposal(officer)
    with pytest.raises(ProposalReviewError):
        accept_proposal(absent)
    assert _business_writes(document.organization) == before


@pytest.mark.django_db
def test_reread_invalidates_the_previous_proposal_proof(tmp_path, settings):
    document = _document(tmp_path, settings, OFFICER_TEXT, _organization("reread4"))
    extract_stored_document(document)
    person, officer = _officer_pair(document)
    document.file.save("notice.txt", ContentFile("Mme Marie Martin, présidente.".encode()), save=True)
    extract_stored_document(document, reread=True)
    officer.refresh_from_db()
    person.refresh_from_db()
    assert (officer.payload or {}).get("review_status") in {"obsolete", "superseded"}
    before = _business_writes(document.organization)
    with pytest.raises(ProposalReviewError):
        accept_proposal(person)
    with pytest.raises(ProposalReviewError):
        accept_proposal(officer)
    with pytest.raises(ProposalReviewError):
        accept_proposal(officer, force=True)
    assert _business_writes(document.organization) == before
    assert not OrganizationAtlasPersonRole.objects.filter(
        organization=document.organization, person__last_name="Dupont"
    ).exists()


@pytest.mark.django_db
def test_rejected_dependency_blocks_the_officer_write(tmp_path, settings):
    document = _document(tmp_path, settings, OFFICER_TEXT, _organization("dep4"))
    extract_stored_document(document)
    person, officer = _officer_pair(document)
    reject_proposal(person, reason="wrong person")
    before = _business_writes(document.organization)
    with pytest.raises(ProposalReviewError):
        accept_proposal(officer)
    with pytest.raises(ProposalReviewError):
        accept_proposals([person, officer])
    assert _business_writes(document.organization) == before


@pytest.mark.django_db
def test_group_apply_rolls_back_when_the_officer_proof_fails(tmp_path, settings):
    document = _document(tmp_path, settings, OFFICER_TEXT, _organization("roll4"))
    extract_stored_document(document)
    person, officer = _officer_pair(document)
    officer.source_text = "Jean Dupont, président de la société."
    officer.save(update_fields=["source_text"])
    before = _business_writes(document.organization)
    with pytest.raises(ProposalReviewError):
        accept_proposals([person, officer])
    person.refresh_from_db()
    officer.refresh_from_db()
    assert person.applied is False
    assert officer.applied is False
    assert _business_writes(document.organization) == before


@pytest.mark.django_db(transaction=True)
def test_concurrent_officer_apply_creates_one_person(tmp_path, settings):
    document = _document(tmp_path, settings, OFFICER_TEXT, _organization("conc4"))
    extract_stored_document(document)
    person, officer = _officer_pair(document)
    accept_proposal(person)
    errors = []

    def worker():
        try:
            for attempt in range(8):
                try:
                    current = OrganizationAtlasExtractionProposal.objects.get(pk=officer.pk)
                    accept_proposal(current)
                    return
                except OperationalError:
                    if attempt == 7:
                        raise
                    time.sleep(0.05)
        except Exception as exc:
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    officer.refresh_from_db()
    assert errors == []
    assert officer.applied is True
    assert OrganizationAtlasPersonRole.objects.filter(organization=document.organization).count() == 1
