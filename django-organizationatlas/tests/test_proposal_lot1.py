import pytest
from django.core.files.base import ContentFile

from django_organizationatlas.models import (
    OrganizationAtlasDocument,
    OrganizationAtlasEvent,
    OrganizationAtlasExtractionProposal,
    OrganizationAtlasOrganization,
    OrganizationAtlasPersonRole,
)
from django_organizationatlas.services.extraction import extract_stored_document, reset_document_extraction
from django_organizationatlas.services.proposals import (
    ProposalReviewError,
    accept_proposals,
    change_destination,
)


def _organization(code="351058151"):
    return OrganizationAtlasOrganization.objects.create(
        denomination="ABC SAS",
        code=code,
        source="manual",
        country_code="FR",
    )


def _document(tmp_path, settings, text, organization=None, filename="notice.txt"):
    settings.MEDIA_ROOT = tmp_path
    document = OrganizationAtlasDocument(
        organization=organization or _organization(),
        document_type="pv",
        title="Assemblée générale",
        source="manual",
        country_code="FR",
    )
    document.file.save(filename, ContentFile(text.encode()), save=True)
    return document


@pytest.mark.django_db
def test_studied_capital_increase_does_not_create_an_event_proposal(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "La question d'une augmentation de capital est étudiée pour le prochain exercice.",
    )
    extract_stored_document(document)
    titles = list(document.extraction_proposals.filter(action="add_event").values_list("title", flat=True))
    assert "augmentation de capital" not in titles
    kept = [
        proposal
        for proposal in document.extraction_proposals.filter(action="keep_fact")
        if (proposal.payload or {}).get("value") == "augmentation de capital"
        or "augmentation de capital" in (proposal.title or "")
    ]
    assert kept


@pytest.mark.django_db
def test_revenue_percentage_does_not_create_a_stakeholder(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "M. Jean Dupont indique une hausse de 25 % du chiffre d'affaires.",
        organization=_organization("ca25"),
    )
    extract_stored_document(document)
    assert document.extraction_proposals.filter(action="add_stakeholder").count() == 0


@pytest.mark.django_db
def test_attested_holding_creates_a_stakeholder_for_the_holder(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "Mme Marie Martin détient 25 % du capital de ABC SAS.",
        organization=_organization("hold25"),
    )
    extract_stored_document(document)
    stakeholders = list(document.extraction_proposals.filter(action="add_stakeholder"))
    assert len(stakeholders) == 1
    assert stakeholders[0].payload["name"] == "Marie Martin"
    assert stakeholders[0].payload["percentage"] == "25"


@pytest.mark.django_db
def test_predecessor_sentence_does_not_create_an_officer_proposal(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "M. Jean Dupont déclare que son prédécesseur exerçait la fonction de président.",
        organization=_organization("pred"),
    )
    extract_stored_document(document)
    assert document.extraction_proposals.filter(action="add_officer").count() == 0


@pytest.mark.django_db
def test_reset_keeps_applied_proposals_and_business_rows(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "M. Jean Dupont, directeur général. Situation trimestrielle au 30 septembre 2026.",
        organization=_organization("reset1"),
    )
    extract_stored_document(document)
    accept_proposals(document.extraction_proposals.all())
    applied_ids = list(document.extraction_proposals.filter(applied=True).values_list("pk", flat=True))
    people = OrganizationAtlasPersonRole.objects.filter(organization=document.organization).count()
    events = OrganizationAtlasEvent.objects.filter(organization=document.organization).count()

    reset_document_extraction(document)

    assert applied_ids
    assert OrganizationAtlasExtractionProposal.objects.filter(pk__in=applied_ids, applied=True).count() == len(
        applied_ids
    )
    assert OrganizationAtlasPersonRole.objects.filter(organization=document.organization).count() == people
    assert OrganizationAtlasEvent.objects.filter(organization=document.organization).count() == events


@pytest.mark.django_db
def test_place_fact_cannot_be_reclassified_as_an_event(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "Siège social : 18, quai du Point-du-Jour, 92100 Boulogne-Billancourt.",
        organization=_organization("place1"),
    )
    extract_stored_document(document)
    kept = document.extraction_proposals.filter(action="keep_fact").first()
    assert kept is not None
    with pytest.raises(ProposalReviewError):
        change_destination(kept, "add_event")
    kept.refresh_from_db()
    assert kept.action == "keep_fact"
    assert OrganizationAtlasEvent.objects.filter(organization=document.organization).count() == 0
