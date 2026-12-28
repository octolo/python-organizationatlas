from datetime import date

import pytest
from django.core.files.base import ContentFile

from django_organizationatlas.models import (
    OrganizationAtlasDocument,
    OrganizationAtlasEvent,
    OrganizationAtlasOrganization,
    OrganizationAtlasPersonRole,
)
from django_organizationatlas.services.extraction import extract_stored_document, extract_stored_event
from django_organizationatlas.services.proposals import (
    ProposalReviewError,
    accept_proposal,
    accept_proposals,
    choose_person,
    reject_proposal,
)

from tests.people import create_role


def _organization(code="351058151"):
    return OrganizationAtlasOrganization.objects.create(
        denomination="ABC SAS",
        code=code,
        source="manual",
        country_code="FR",
    )


def _document(tmp_path, settings, text, organization=None, document_date=None, filename="notice.txt"):
    settings.MEDIA_ROOT = tmp_path
    document = OrganizationAtlasDocument(
        organization=organization or _organization(),
        document_type="pv",
        title="Assemblée générale",
        source="manual",
        country_code="FR",
        date=document_date,
    )
    document.file.save(filename, ContentFile(text.encode()), save=True)
    return document


@pytest.mark.django_db
def test_officer_does_not_depend_on_unrelated_events(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "M. Jean Dupont, directeur général. Situation trimestrielle au 30 septembre 2026. "
        "L'assemblée générale s'est tenue le 15 juin 2026.",
        organization=_organization("dep4"),
    )
    extract_stored_document(document)
    officer = document.extraction_proposals.get(action="add_officer")
    person = document.extraction_proposals.get(action="add_person")
    events = list(document.extraction_proposals.filter(action="add_event"))
    depends_on = officer.payload.get("depends_on") or []

    assert len(events) == 2
    assert person.fingerprint in depends_on
    assert all(event.fingerprint not in depends_on for event in events)

    quarterly = next(event for event in events if "situation trimestrielle" in event.fingerprint)
    reject_proposal(quarterly, reason="unrelated report")
    officer.refresh_from_db()
    assert officer.payload.get("review_status") != "blocked"
    accept_proposal(person)
    applied = accept_proposal(officer)
    assert applied.person.last_name == "Dupont"


@pytest.mark.django_db
def test_group_apply_rolls_back_when_a_dependent_proposal_fails(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "M. Jean Dupont, directeur général.",
        organization=_organization("roll4"),
    )
    extract_stored_document(document)
    person = document.extraction_proposals.get(action="add_person")
    officer = document.extraction_proposals.get(action="add_officer")
    officer.payload = {**officer.payload, "review_status": "conflict"}
    officer.save(update_fields=["payload"])

    with pytest.raises(ProposalReviewError):
        accept_proposals([person, officer])

    person.refresh_from_db()
    officer.refresh_from_db()
    assert person.applied is False
    assert officer.applied is False
    assert not OrganizationAtlasPersonRole.objects.filter(organization=document.organization).exists()


@pytest.mark.django_db
def test_undated_event_does_not_borrow_the_document_date(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "L'assemblée générale s'est tenue.",
        organization=_organization("date4"),
        document_date=date(2026, 1, 15),
    )
    extract_stored_document(document)
    event = document.extraction_proposals.get(action="add_event")
    assert event.payload.get("date") in {"", None}
    applied = accept_proposal(event)
    assert applied.date is None


@pytest.mark.django_db
def test_undated_events_from_two_documents_stay_distinct(tmp_path, settings):
    organization = _organization("evt4")
    first = _document(
        tmp_path, settings, "L'assemblée générale s'est tenue.", organization=organization, filename="one.txt"
    )
    second = _document(
        tmp_path, settings, "L'assemblée générale s'est tenue.", organization=organization, filename="two.txt"
    )
    extract_stored_document(first)
    extract_stored_document(second)
    first_event = accept_proposal(first.extraction_proposals.get(action="add_event"))
    second_event = accept_proposal(second.extraction_proposals.get(action="add_event"))
    assert first_event.pk != second_event.pk
    assert OrganizationAtlasEvent.objects.filter(organization=organization).count() == 2


@pytest.mark.django_db
def test_closing_a_mandate_without_a_date_does_not_invent_one():
    organization = OrganizationAtlasOrganization.objects.create(
        denomination="FAMOCO",
        code="lot4cls",
        source="manual",
        country_code="FR",
    )
    president = create_role(
        organization=organization,
        officer_or_owner="officer",
        person_kind="natural",
        role="Président",
        first_name="Lionel",
        last_name="Brahami",
        source="manual",
        country_code="FR",
        valid_from=date(2010, 10, 26),
    )
    event = OrganizationAtlasEvent.objects.create(
        organization=organization,
        event_type="modification",
        title="Modifications diverses",
        description="Président partant : Brahami, Lionel",
        source="manual",
        country_code="FR",
        metadata={
            "listepersonnes": (
                '{"personne": {"administration": "Président partant : Brahami, Lionel", "denomination": "FAMOCO"}}'
            ),
        },
    )
    extract_stored_event(event)
    closing = event.extraction_proposals.get(action="close_officer")
    for person_proposal in event.extraction_proposals.filter(action="add_person"):
        if (person_proposal.payload or {}).get("identity") == "ambiguous":
            choose_person(person_proposal, president.person_id)
        accept_proposal(person_proposal)
    with pytest.raises(ProposalReviewError):
        accept_proposal(closing)
    president.refresh_from_db()
    closing.refresh_from_db()
    assert closing.applied is False
    assert president.valid_to is None
