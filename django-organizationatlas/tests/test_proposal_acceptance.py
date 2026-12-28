from datetime import date

import pytest
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import Client
from django.urls import reverse

from django_organizationatlas.models import (
    OrganizationAtlasDocument,
    OrganizationAtlasEvent,
    OrganizationAtlasOrganization,
    OrganizationAtlasPersonRole,
)
from django_organizationatlas.services.extraction import extract_stored_document
from django_organizationatlas.services.proposals import (
    accept_proposal,
    accept_proposals,
    change_destination,
    reject_proposal,
    review_examples,
)

from tests.people import create_role


def _organization(code="351058151", denomination="Boursorama"):
    return OrganizationAtlasOrganization.objects.create(
        denomination=denomination,
        code=code,
        source="INSEE",
        country_code="FR",
    )


def _document(tmp_path, settings, text: str, organization=None) -> OrganizationAtlasDocument:
    settings.MEDIA_ROOT = tmp_path
    organization = organization or _organization()
    document = OrganizationAtlasDocument(
        organization=organization,
        document_type="pv",
        title="Assemblée générale",
        source="manual",
        country_code="FR",
    )
    document.file.save("notice.txt", ContentFile(text.encode()), save=True)
    return document


@pytest.mark.django_db
def test_same_person_creates_one_person_proposal(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "M. Jean Dupont, directeur général. M. Jean Dupont, directeur général, signe le registre.",
    )
    extract_stored_document(document)

    assert document.extraction_proposals.filter(action="add_person").count() == 1
    accept_proposals(document.extraction_proposals.all())
    assert (
        OrganizationAtlasPersonRole.objects.filter(
            organization=document.organization, person__last_name="Dupont"
        ).count()
        == 1
    )


@pytest.mark.django_db
def test_unclassified_place_is_kept_without_a_business_write(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "Siège social : 18, quai du Point-du-Jour, 92100 Boulogne-Billancourt.",
    )
    extract_stored_document(document)
    kept = next(
        proposal
        for proposal in document.extraction_proposals.filter(action="keep_fact")
        if (proposal.payload or {}).get("category") == "place"
    )
    assert accept_proposal(kept) is None
    kept.refresh_from_db()
    assert kept.applied is True
    assert not OrganizationAtlasPersonRole.objects.filter(organization=document.organization).exists()
    assert not OrganizationAtlasEvent.objects.filter(organization=document.organization).exists()


@pytest.mark.django_db
def test_reviewer_can_change_destination_and_keep_the_example(tmp_path, settings):
    document = _document(tmp_path, settings, "M. Jean Dupont, directeur général.")
    extract_stored_document(document)
    officer = document.extraction_proposals.get(action="add_officer")

    user = User.objects.create_superuser("ada", "ada@example.com", "password")
    client = Client()
    client.force_login(user)
    change_url = reverse(
        "admin:django_organizationatlas_organizationatlasextractionproposal_change_destination",
        args=[officer.pk],
    )
    assert client.get(change_url).status_code == 200
    change_destination(officer, "keep_fact")
    officer.refresh_from_db()
    assert officer.action == "keep_fact"
    assert officer.payload["previous_action"] == "add_officer"
    reject_proposal(officer, reason="wrong destination")
    examples = review_examples(document.extraction_proposals.all())
    assert any(item["previous_action"] == "add_officer" for item in examples)
    assert any(item["reject_reason"] == "wrong destination" for item in examples)


@pytest.mark.django_db
def test_identity_search_stays_inside_the_organization(tmp_path, settings):
    other = _organization(code="123456789", denomination="Other")
    create_role(
        organization=other,
        officer_or_owner="officer",
        person_kind="natural",
        role="directeur général",
        first_name="Jean",
        last_name="Dupont",
        source="manual",
        country_code="FR",
    )
    document = _document(tmp_path, settings, "M. Jean Dupont, directeur général.")
    extract_stored_document(document)
    person = document.extraction_proposals.get(action="add_person")

    assert person.payload["identity"] == "new"
    assert person.target_object_id is None


@pytest.mark.django_db
def test_events_on_different_dates_are_historized_separately(tmp_path, settings):
    first = _document(tmp_path, settings, "Situation trimestrielle au 30 septembre 2026.")
    extract_stored_document(first)
    first_event = accept_proposal(first.extraction_proposals.get(action="add_event"))
    second = OrganizationAtlasDocument(
        organization=first.organization,
        document_type="pv",
        title="Suivant",
        source="manual",
        country_code="FR",
    )
    second.file.save(
        "suivant.txt",
        ContentFile("Situation trimestrielle au 31 décembre 2026.".encode()),
        save=True,
    )
    extract_stored_document(second)
    second_event = accept_proposal(second.extraction_proposals.get(action="add_event"))

    assert first_event.pk != second_event.pk
    assert OrganizationAtlasEvent.objects.filter(organization=first.organization).count() == 2
    assert first_event.date == date(2026, 9, 30)
    assert second_event.date == date(2026, 12, 31)


@pytest.mark.django_db
def test_reapplying_a_proposal_does_not_duplicate_the_event(tmp_path, settings):
    document = _document(tmp_path, settings, "Situation trimestrielle au 30 septembre 2026.")
    extract_stored_document(document)
    proposal = document.extraction_proposals.get(action="add_event")
    first = accept_proposal(proposal)
    second = accept_proposal(proposal)

    assert first.pk == second.pk
    assert OrganizationAtlasEvent.objects.filter(organization=document.organization).count() == 1


@pytest.mark.django_db
def test_extract_documents_command_honors_limit_and_offset(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    organization = _organization()
    documents = []
    for index in range(2):
        document = OrganizationAtlasDocument(
            organization=organization,
            document_type="pv",
            title=f"Doc {index}",
            source="manual",
            country_code="FR",
        )
        document.file.save(f"doc{index}.txt", ContentFile(b"Situation trimestrielle au 30 septembre 2026."), save=True)
        documents.append(document)

    call_command("extract_documents", limit=1)
    documents[0].refresh_from_db()
    documents[1].refresh_from_db()
    assert documents[0].search_data.get("status") == "extracted"
    assert not documents[1].search_data

    call_command("extract_documents", offset=1, limit=1)
    documents[1].refresh_from_db()
    assert documents[1].search_data.get("status") == "extracted"


@pytest.mark.django_db
def test_secretary_does_not_create_an_officer_proposal(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "Marie Martin est désignée secrétaire de séance. Paul Durand, invité, assiste à la réunion.",
    )
    extract_stored_document(document)

    assert document.extraction_proposals.filter(action="add_officer").count() == 0
    assert not OrganizationAtlasPersonRole.objects.filter(organization=document.organization).exists()
