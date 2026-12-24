import pytest
from django.core.files.base import ContentFile

from django_organizationatlas.models import OrganizationAtlasDocument, OrganizationAtlasOrganization
from django_organizationatlas.services.extraction import extract_stored_document
from django_organizationatlas.services.proposals import feedback_summary, reject_proposal


def _document(tmp_path, settings, text="M. Jean Dupont, directeur général.", code="lot6"):
    settings.MEDIA_ROOT = tmp_path
    organization = OrganizationAtlasOrganization.objects.create(
        denomination="ABC SAS",
        code=code,
        source="manual",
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
def test_shadow_keeps_live_results_and_stores_a_candidate(tmp_path, settings):
    document = _document(tmp_path, settings, code="lot6live")
    extract_stored_document(document)
    live_names = list(document.search_data["names"])
    proposal_count = document.extraction_proposals.count()

    settings.ORGANIZATIONATLAS_EXTRACTION_SHADOW = True
    extract_stored_document(document)
    document.refresh_from_db()

    assert document.extraction_proposals.count() == proposal_count
    assert document.search_data["names"] == live_names
    assert "Jean Dupont" in document.search_data["shadow"]["names"]
    assert document.search_data["shadow"]["shadow"] is True
    assert "names_added" in document.search_data["shadow_comparison"]
    assert "names_removed" in document.search_data["shadow_comparison"]


@pytest.mark.django_db
def test_shadow_on_a_fresh_document_does_not_create_proposals(tmp_path, settings):
    settings.ORGANIZATIONATLAS_EXTRACTION_SHADOW = True
    document = _document(tmp_path, settings, code="lot6fresh")
    extract_stored_document(document)
    document.refresh_from_db()

    assert document.extraction_proposals.count() == 0
    assert "Jean Dupont" in document.search_data["shadow"]["names"]
    assert not document.search_data.get("names")


@pytest.mark.django_db
def test_requested_hybrid_without_ai_records_the_nlp_fallback(tmp_path, settings):
    settings.ORGANIZATIONATLAS_AI_ENABLED = False
    settings.ORGANIZATIONATLAS_EXTRACTION_MODE = "hybrid"
    document = _document(tmp_path, settings, code="lot6mode")
    result = extract_stored_document(document)

    assert result["requested_mode"] == "hybrid"
    assert result["mode"] == "nlp_only"
    assert result["metrics"]["fallback"] == "nlp_only"


@pytest.mark.django_db
def test_feedback_summary_counts_review_decisions(tmp_path, settings):
    document = _document(tmp_path, settings, code="lot6fb")
    extract_stored_document(document)
    officer = document.extraction_proposals.get(action="add_officer")
    reject_proposal(officer, reason="wrong identity")

    summary = feedback_summary(document.extraction_proposals.all())
    assert summary["rejected"] >= 1
    assert summary["reject_reasons"]["wrong identity"] >= 1
