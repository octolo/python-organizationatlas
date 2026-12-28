import pytest
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.test import Client
from django.urls import reverse

from django_organizationatlas.models import (
    OrganizationAtlasDocument,
    OrganizationAtlasEvent,
    OrganizationAtlasOrganization,
    OrganizationAtlasPerson,
    OrganizationAtlasPersonRole,
)
from django_organizationatlas.services.extraction import extract_stored_document
from django_organizationatlas.services.proposals import (
    ProposalReviewError,
    accept_proposal,
    accept_proposals,
    change_destination,
    choose_person,
    reject_proposal,
)

from tests.people import create_role


def _document(tmp_path, settings, text: str) -> OrganizationAtlasDocument:
    settings.MEDIA_ROOT = tmp_path
    organization = OrganizationAtlasOrganization.objects.create(
        denomination="Boursorama",
        code="351058151",
        source="INSEE",
        country_code="FR",
    )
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
def test_rejected_proposal_is_not_applied(tmp_path, settings):
    document = _document(tmp_path, settings, "M. Jean Dupont, directeur général.")
    extract_stored_document(document)
    officer = document.extraction_proposals.get(action="add_officer")

    reject_proposal(officer, reason="wrong identity")
    officer.refresh_from_db()
    document.refresh_from_db()

    assert officer.applied is False
    assert officer.payload["review_status"] == "rejected"
    assert officer.payload["reviewed_at"]
    assert officer.payload["review_ms"] >= 0
    coverage = document.search_data["coverage"]
    assert coverage["proposals_rejected"] >= 1
    assert coverage["reject_reasons"]["wrong identity"] >= 1
    assert coverage["review_ms_avg"] >= 0
    with pytest.raises(ProposalReviewError):
        accept_proposal(officer, force=True)
    assert not OrganizationAtlasPersonRole.objects.filter(organization=document.organization).exists()


@pytest.mark.django_db
def test_homonyms_block_apply_until_a_person_is_chosen(tmp_path, settings):
    document = _document(tmp_path, settings, "M. Jean Dupont, directeur général.")
    first = create_role(
        organization=document.organization,
        officer_or_owner="officer",
        person_kind="natural",
        role="administrateur",
        first_name="Jean",
        last_name="Dupont",
        source="manual",
        country_code="FR",
    )
    second = create_role(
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
    officer = document.extraction_proposals.get(action="add_officer")
    person = document.extraction_proposals.get(action="add_person")

    assert officer.payload["identity"] == "ambiguous"
    assert person.payload["identity"] == "ambiguous"
    assert {item["id"] for item in officer.payload["candidates"]} == {first.person_id, second.person_id}
    assert officer.target_object_id is None
    with pytest.raises(ProposalReviewError):
        accept_proposal(officer)

    choose_person(person, first.person_id)
    accept_proposal(person)
    officer.payload = {**officer.payload, "chosen_person_id": first.person_id}
    officer.save(update_fields=["payload"])
    chosen = accept_proposal(officer)

    assert chosen.person == first.person
    assert chosen.role == "directeur général"
    officer.refresh_from_db()
    assert officer.applied is True
    assert OrganizationAtlasPerson.objects.filter(last_name="Dupont").count() == 2
    assert first.person.roles.count() == 2


@pytest.mark.django_db
def test_document_admin_shows_extraction_coverage(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "M. Jean Dupont, directeur général. Situation trimestrielle au 30 septembre 2026.",
    )
    extract_stored_document(document)
    user = User.objects.create_superuser("ada", "ada@example.com", "password")
    client = Client()
    client.force_login(user)
    change_url = reverse(
        "admin:django_organizationatlas_organizationatlasdocument_change",
        args=[document.pk],
    )
    change = client.get(change_url).content.decode()
    officer = document.extraction_proposals.get(action="add_officer")
    proposal_url = reverse(
        "admin:django_organizationatlas_organizationatlasextractionproposal_change",
        args=[officer.pk],
    )
    proposal_page = client.get(proposal_url).content.decode()
    reject_url = reverse(
        "admin:django_organizationatlas_organizationatlasextractionproposal_reject",
        args=[officer.pk],
    )

    assert "Coverage" in change
    assert "fact(s)" in change
    assert "applied unchanged" in change
    assert "average review time" in change
    assert "Reject" in proposal_page
    assert document.file.url in proposal_page
    assert "Open original, page 1" in proposal_page
    rejected = client.post(reject_url, {"reason": "wrong identity"})
    assert rejected.status_code == 302
    officer.refresh_from_db()
    assert officer.payload["review_status"] == "rejected"
    assert officer.payload["reject_reason"] == "wrong identity"


@pytest.mark.django_db
def test_officer_waits_for_the_event_proposal(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "M. Jean Dupont, directeur général. Situation trimestrielle au 30 septembre 2026.",
    )
    extract_stored_document(document)
    officer = document.extraction_proposals.get(action="add_officer")
    event = document.extraction_proposals.get(action="add_event")
    person_proposal = document.extraction_proposals.get(action="add_person")

    assert event.fingerprint not in officer.payload["depends_on"]
    assert person_proposal.fingerprint in officer.payload["depends_on"]
    with pytest.raises(ProposalReviewError):
        accept_proposal(officer)
    accept_proposal(person_proposal)
    role = accept_proposal(officer)
    assert role.person.last_name == "Dupont"


@pytest.mark.django_db
def test_rejected_event_blocks_dependent_officer(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "M. Jean Dupont, directeur général. Situation trimestrielle au 30 septembre 2026.",
    )
    extract_stored_document(document)
    officer = document.extraction_proposals.get(action="add_officer")
    event = document.extraction_proposals.get(action="add_event")

    reject_proposal(event, reason="not this meeting")
    officer.refresh_from_db()
    assert officer.payload["review_status"] != "blocked"
    person_proposal = document.extraction_proposals.get(action="add_person")
    reject_proposal(person_proposal, reason="wrong identity")
    officer.refresh_from_db()
    assert officer.payload["review_status"] == "blocked"
    with pytest.raises(ProposalReviewError):
        accept_proposal(officer)


@pytest.mark.django_db
def test_choose_person_unblocks_homonym_apply(tmp_path, settings):
    document = _document(tmp_path, settings, "M. Jean Dupont, directeur général.")
    first = create_role(
        organization=document.organization,
        officer_or_owner="officer",
        person_kind="natural",
        role="administrateur",
        first_name="Jean",
        last_name="Dupont",
        source="manual",
        country_code="FR",
    )
    create_role(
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
    officer = document.extraction_proposals.get(action="add_officer")
    person = document.extraction_proposals.get(action="add_person")
    choose_person(person, first.person_id)
    choose_person(officer, first.person_id)
    officer.refresh_from_db()
    assert officer.payload["chosen_person_id"] == first.person_id
    accept_proposal(person)
    assert accept_proposal(officer).person == first.person


@pytest.mark.django_db
def test_second_document_reuses_the_same_event(tmp_path, settings):
    first = _document(
        tmp_path,
        settings,
        "Situation trimestrielle au 30 septembre 2026.",
    )
    extract_stored_document(first)
    event_proposal = first.extraction_proposals.get(action="add_event")
    event = accept_proposal(event_proposal)

    second = OrganizationAtlasDocument(
        organization=first.organization,
        document_type="pv",
        title="Annexe",
        source="manual",
        country_code="FR",
    )
    second.file.save(
        "annexe.txt",
        ContentFile("Situation trimestrielle au 30 septembre 2026.".encode()),
        save=True,
    )
    extract_stored_document(second)
    reused = accept_proposal(second.extraction_proposals.get(action="add_event"))
    assert reused.pk == event.pk
    assert OrganizationAtlasEvent.objects.filter(organization=first.organization).count() == 1
    event.refresh_from_db()
    assert event.metadata["sources"]


@pytest.mark.django_db
def test_shadow_extraction_does_not_create_proposals(tmp_path, settings):
    settings.ORGANIZATIONATLAS_EXTRACTION_SHADOW = True
    document = _document(tmp_path, settings, "M. Jean Dupont, directeur général.")
    extract_stored_document(document)
    assert document.extraction_proposals.count() == 0
    document.refresh_from_db()
    assert "Jean Dupont" in document.search_data["shadow"]["names"]


@pytest.mark.django_db
def test_group_apply_respects_dependency_order(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "M. Jean Dupont, directeur général. Situation trimestrielle au 30 septembre 2026.",
    )
    extract_stored_document(document)
    accept_proposals(document.extraction_proposals.all())
    document.refresh_from_db()
    coverage = document.search_data["coverage"]
    applied = document.extraction_proposals.filter(applied=True).count()
    assert document.extraction_proposals.filter(applied=False).count() == 0
    assert OrganizationAtlasPersonRole.objects.filter(
        organization=document.organization, person__last_name="Dupont"
    ).exists()
    assert coverage["proposals_applied"] == applied
    assert coverage["proposals_applied_unchanged"] == applied
    assert coverage["proposals_corrected"] == 0
    assert coverage["proposals_reviewed"] == applied
    assert coverage["review_ms_avg"] >= 0
    for proposal in document.extraction_proposals.all():
        assert proposal.payload["reviewed_at"]
        assert proposal.payload["review_ms"] >= 0


@pytest.mark.django_db
def test_destination_change_counts_as_a_correction(tmp_path, settings):
    document = _document(tmp_path, settings, "M. Jean Dupont, directeur général.")
    extract_stored_document(document)
    officer = document.extraction_proposals.get(action="add_officer")

    change_destination(officer, "keep_fact")
    officer.refresh_from_db()
    document.refresh_from_db()
    coverage = document.search_data["coverage"]

    assert officer.payload["reviewed_at"]
    assert officer.payload["previous_action"] == "add_officer"
    assert coverage["proposals_corrected"] == 1
    assert coverage["proposals_applied_unchanged"] == 0
    assert coverage["proposals_reviewed"] == 1
    accept_proposal(officer)
    document.refresh_from_db()
    coverage = document.search_data["coverage"]
    assert coverage["proposals_applied"] == 1
    assert coverage["proposals_applied_unchanged"] == 0
    assert coverage["proposals_corrected"] == 1
