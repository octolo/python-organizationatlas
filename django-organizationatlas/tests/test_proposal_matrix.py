import pytest
from django.core.files.base import ContentFile

from django_organizationatlas.models import (
    OrganizationAtlasDocument,
    OrganizationAtlasEvent,
    OrganizationAtlasOrganization,
    OrganizationAtlasPersonRole,
)
from django_organizationatlas.services.extraction import extract_stored_document
from django_organizationatlas.services.proposals import (
    ProposalReviewError,
    accept_proposal,
    change_destination,
)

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


@pytest.mark.django_db
def test_two_meetings_of_the_same_type_on_the_same_day_stay_distinct(tmp_path, settings):
    organization = _organization("p05m")
    first = _document(
        tmp_path,
        settings,
        "L'assemblée générale extraordinaire s'est tenue le 15 juin 2026. Nomination de Jean Dupont.",
        organization,
        "age.txt",
    )
    second = _document(
        tmp_path,
        settings,
        "L'assemblée générale ordinaire s'est tenue le 15 juin 2026. Approbation des comptes.",
        organization,
        "ago.txt",
    )
    extract_stored_document(first)
    extract_stored_document(second)
    first_event = accept_proposal(first.extraction_proposals.get(action="add_event", title="assemblée générale"))
    second_event = accept_proposal(second.extraction_proposals.get(action="add_event", title="assemblée générale"))

    assert first_event.pk != second_event.pk
    assert (
        OrganizationAtlasEvent.objects.filter(organization=organization, event_type="assemblée générale").count() == 2
    )


@pytest.mark.django_db
def test_apply_detects_a_business_change_made_after_the_proposal(tmp_path, settings):
    organization = _organization("p07m")
    person = create_role(
        organization=organization,
        officer_or_owner="officer",
        person_kind="natural",
        first_name="Jean",
        last_name="Dupont",
        role="Directeur général",
        source="manual",
        country_code="FR",
    )
    document = _document(tmp_path, settings, "M. Jean Dupont, directeur général.", organization)
    extract_stored_document(document)
    person.role = "Président"
    person.save(update_fields=["role", "updated_at"])
    officer = document.extraction_proposals.get(action="add_officer")

    with pytest.raises(ProposalReviewError):
        accept_proposal(document.extraction_proposals.get(action="add_person"))
        accept_proposal(officer)

    person.refresh_from_db()
    officer.refresh_from_db()
    assert person.role == "Président"
    assert officer.applied is False


@pytest.mark.django_db
def test_place_fact_cannot_be_reclassified_as_an_officer(tmp_path, settings):
    organization = _organization("s02m")
    document = _document(
        tmp_path,
        settings,
        "Siège social : 18, quai du Point-du-Jour, 92100 Boulogne-Billancourt.",
        organization,
    )
    extract_stored_document(document)
    kept = next(
        proposal
        for proposal in document.extraction_proposals.filter(action="keep_fact")
        if (proposal.payload or {}).get("category") == "place"
    )

    with pytest.raises(ProposalReviewError):
        change_destination(kept, "add_officer")

    kept.refresh_from_db()
    assert kept.action == "keep_fact"
    assert not OrganizationAtlasPersonRole.objects.filter(organization=organization).exists()


@pytest.mark.django_db
def test_provider_change_reextracts_without_rereading_as_a_new_file(tmp_path, settings, monkeypatch):
    organization = _organization("d06m")
    document = _document(tmp_path, settings, "M. Jean Dupont, directeur général.", organization)
    settings.ORGANIZATIONATLAS_AI_ENABLED = True
    settings.ORGANIZATIONATLAS_EXTRACTION_MODE = "hybrid"
    settings.ORGANIZATIONATLAS_AI_PROVIDER = "alpha"
    calls = []

    def fake_enhance(result, pages, **kwargs):
        calls.append(kwargs.get("provider"))
        merged = dict(result)
        merged["ai"] = {"status": "applied", "provider": kwargs.get("provider")}
        return merged

    monkeypatch.setattr("django_organizationatlas.services.extraction.enhance_extraction", fake_enhance)
    monkeypatch.setattr("django_organizationatlas.services.extraction.summarize_pages", lambda *args, **kwargs: "")
    extract_stored_document(document)
    settings.ORGANIZATIONATLAS_AI_PROVIDER = "beta"
    extract_stored_document(document)

    assert calls == ["alpha", "beta"]
    document.refresh_from_db()
    assert document.search_data["ai"]["provider"] == "beta"


@pytest.mark.django_db
def test_officer_proposals_keep_appointment_and_leaving_dates(tmp_path, settings):
    organization = _organization("r04m")
    document = _document(
        tmp_path,
        settings,
        "M. Jean Dupont est nommé président à compter du 1er mars 2024. "
        "Mme Claire Bernard est nommée directeur général à compter du 15 avril 2024. "
        "M. Paul Martin quitte ses fonctions de directeur général le 14 avril 2024.",
        organization,
    )
    extract_stored_document(document)
    appointed = {
        (proposal.payload.get("name"), proposal.payload.get("role")): proposal
        for proposal in document.extraction_proposals.filter(action="add_officer")
    }
    leaving = document.extraction_proposals.get(action="close_officer")

    assert appointed[("Jean Dupont", "président")].payload.get("valid_from") == "2024-03-01"
    assert appointed[("Claire Bernard", "directeur général")].payload.get("valid_from") == "2024-04-15"
    assert leaving.payload.get("name") == "Paul Martin"
    assert leaving.payload.get("valid_to") == "2024-04-14"


@pytest.mark.django_db
def test_permanent_representative_is_kept_without_an_officer_proposal(tmp_path, settings):
    organization = _organization("i02m")
    document = _document(
        tmp_path,
        settings,
        "M. Jean Dupont, représentant permanent de HOLDING SAS.",
        organization,
    )
    extract_stored_document(document)

    assert document.extraction_proposals.filter(action="add_officer").count() == 0
    kept_names = {
        (proposal.payload or {}).get("value") for proposal in document.extraction_proposals.filter(action="keep_fact")
    }
    assert "Jean Dupont" in kept_names or any(
        "Jean Dupont" in str((proposal.payload or {}).get("value") or "")
        for proposal in document.extraction_proposals.filter(action="keep_fact")
    )
