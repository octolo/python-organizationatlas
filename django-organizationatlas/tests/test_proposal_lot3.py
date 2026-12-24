import pytest
from django.core.files.base import ContentFile

from django_organizationatlas.models import (
    OrganizationAtlasDocument,
    OrganizationAtlasOrganization,
    OrganizationAtlasPerson,
)
from django_organizationatlas.services.extraction import extract_stored_document
from django_organizationatlas.services.proposals import (
    ProposalReviewError,
    accept_proposal,
    choose_person,
)


def _organization(code="351058151"):
    return OrganizationAtlasOrganization.objects.create(
        denomination="ABC SAS",
        code=code,
        source="manual",
        country_code="FR",
    )


def _document(tmp_path, settings, text, organization=None):
    settings.MEDIA_ROOT = tmp_path
    document = OrganizationAtlasDocument(
        organization=organization or _organization(),
        document_type="pv",
        title="Assemblée générale",
        source="manual",
        country_code="FR",
    )
    document.file.save("notice.txt", ContentFile(text.encode()), save=True)
    return document


@pytest.mark.django_db
def test_officer_and_shareholder_share_one_identity_key(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "M. Jean Dupont, directeur général. M. Jean Dupont détient 25 % du capital.",
        organization=_organization("idshare"),
    )
    extract_stored_document(document)
    officer = document.extraction_proposals.get(action="add_officer")
    stakeholder = document.extraction_proposals.get(action="add_stakeholder")
    people = list(document.extraction_proposals.filter(action="add_person"))
    keys = {
        (officer.payload or {}).get("identity_key"),
        (stakeholder.payload or {}).get("identity_key"),
        *((proposal.payload or {}).get("identity_key") for proposal in people),
    }
    assert len(people) == 1
    assert people[0].fingerprint == "add_person:jean dupont"
    assert len(keys) == 1
    assert None not in keys
    assert "" not in keys


@pytest.mark.django_db
def test_meeting_secretary_is_kept_without_an_officer_proposal(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "Mme Marie Martin est désignée secrétaire de séance. Assemblée générale.",
        organization=_organization("secre1"),
    )
    extract_stored_document(document)
    assert document.extraction_proposals.filter(action="add_officer").count() == 0
    kept = [
        proposal
        for proposal in document.extraction_proposals.filter(action="keep_fact")
        if "Marie Martin" in str((proposal.payload or {}).get("value") or proposal.title)
    ]
    assert kept
    assert document.extraction_proposals.filter(action="add_stakeholder").count() == 0


@pytest.mark.django_db
def test_unique_namesake_without_discriminant_needs_human_choice(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "M. Jean Dupont, directeur général.",
        organization=_organization("name1"),
    )
    existing = OrganizationAtlasPerson.objects.create(
        organization=document.organization,
        officer_or_owner="officer",
        person_kind="natural",
        role="administrateur",
        first_name="Jean",
        last_name="Dupont",
        source="manual",
        country_code="FR",
    )
    extract_stored_document(document)
    person = document.extraction_proposals.get(action="add_person")
    officer = document.extraction_proposals.get(action="add_officer")
    assert person.payload["identity"] == "ambiguous"
    assert officer.payload["identity"] == "ambiguous"
    assert existing.pk in {item["id"] for item in person.payload["candidates"]}
    with pytest.raises(ProposalReviewError):
        accept_proposal(person)


@pytest.mark.django_db
def test_chosen_identity_propagates_to_dependent_officer(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "M. Jean Dupont, directeur général.",
        organization=_organization("prop1"),
    )
    first = OrganizationAtlasPerson.objects.create(
        organization=document.organization,
        officer_or_owner="officer",
        person_kind="natural",
        role="administrateur",
        first_name="Jean",
        last_name="Dupont",
        source="manual",
        country_code="FR",
    )
    OrganizationAtlasPerson.objects.create(
        organization=document.organization,
        officer_or_owner="officer",
        person_kind="natural",
        role="gérant",
        first_name="Jean",
        last_name="Dupont",
        source="manual",
        country_code="FR",
    )
    extract_stored_document(document)
    person = document.extraction_proposals.get(action="add_person")
    officer = document.extraction_proposals.get(action="add_officer")
    choose_person(person, first.pk)
    officer.refresh_from_db()
    assert officer.payload["chosen_person_id"] == first.pk
    accept_proposal(person)
    assert accept_proposal(officer) == first
