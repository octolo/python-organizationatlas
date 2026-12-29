from datetime import date

import pytest
from django.core.files.base import ContentFile

from django_organizationatlas.models import (
    OrganizationAtlasDocument,
    OrganizationAtlasExtractionProposal,
    OrganizationAtlasOrganization,
    OrganizationAtlasPartyRole,
)
from django_organizationatlas.services.extraction import extract_stored_document
from django_organizationatlas.services.proposals import (
    ProposalReviewError,
    accept_proposal,
    choose_person,
    _matched_person_changed,
    _matching_officer,
    _person_role,
)

from tests.people import create_role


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
    existing = create_role(
        organization=document.organization,
        person_kind="natural",
        title="administrateur",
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
    assert existing.party_object_id in {item["id"] for item in person.payload["candidates"]}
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
    first = create_role(
        organization=document.organization,
        person_kind="natural",
        title="administrateur",
        first_name="Jean",
        last_name="Dupont",
        source="manual",
        country_code="FR",
    )
    create_role(
        organization=document.organization,
        person_kind="natural",
        title="gérant",
        first_name="Jean",
        last_name="Dupont",
        source="manual",
        country_code="FR",
    )
    extract_stored_document(document)
    person = document.extraction_proposals.get(action="add_person")
    officer = document.extraction_proposals.get(action="add_officer")
    choose_person(person, first.party_object_id)
    officer.refresh_from_db()
    assert officer.payload["chosen_person_id"] == first.party_object_id
    accept_proposal(person)
    assert accept_proposal(officer).person == first.person


@pytest.mark.django_db
@pytest.mark.parametrize(
    "title, ends, expected", [("Chair", "2015-06-30", 0), ("Chair", "2022-01-01", 1), ("Director", "2022-01-01", None)]
)
def test_a_departure_only_closes_the_office_it_names(title, ends, expected):
    organization = _organization("period")
    first = create_role(
        organization=organization,
        title="Chair",
        first_name="Jean",
        last_name="Dupont",
        valid_from=date(2010, 1, 1),
        valid_to=date(2015, 6, 30),
        source="manual",
    )
    second = OrganizationAtlasPartyRole.objects.create(
        party=first.person,
        organization=organization,
        role=first.role,
        title="Chair",
        valid_from=date(2020, 1, 1),
        source="manual",
    )
    offices = [first.pk, second.pk]
    payload = {"name": "Jean Dupont", "role": title, "valid_to": ends}
    found = _matching_officer(organization, payload, open_only=False)
    assert (found and found.pk) == (None if expected is None else offices[expected])
    chosen = _person_role(first.person, organization, payload)
    assert (chosen and chosen.pk) == (None if expected is None else offices[expected])


@pytest.mark.django_db
def test_an_accepted_identity_gets_only_the_accepted_roles(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "M. Jean Dupont, directeur général. M. Jean Dupont détient 25 % du capital.",
        organization=_organization("roles1"),
    )
    extract_stored_document(document)
    person = accept_proposal(document.extraction_proposals.get(action="add_person"))
    assert not OrganizationAtlasPartyRole.objects.exists()
    accept_proposal(document.extraction_proposals.get(action="add_stakeholder"))
    assert [role.kind for role in person.roles.all()] == ["owner"]
    accept_proposal(document.extraction_proposals.get(action="add_officer"))
    assert sorted(role.kind for role in person.roles.all()) == ["officer", "owner"]


@pytest.mark.django_db
def test_a_matched_person_can_get_another_office():
    held = create_role(
        organization=_organization("another"), title="Chair", first_name="Jean", last_name="Dupont", source="manual"
    )
    payload = {"identity": "matched", "matched_person_id": held.party_object_id, "role": "Director"}
    proposal = OrganizationAtlasExtractionProposal(
        organization=held.organization, action="add_officer", payload=payload
    )
    assert not _matched_person_changed(proposal)
    proposal.target = held
    assert _matched_person_changed(proposal)
