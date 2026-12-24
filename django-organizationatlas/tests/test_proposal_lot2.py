import pytest
from django.core.files.base import ContentFile

from django_organizationatlas.models import OrganizationAtlasDocument, OrganizationAtlasOrganization
from django_organizationatlas.services.extraction import extract_stored_document
from django_organizationatlas.services.proposals import propose_from_extraction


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
def test_unknown_claim_creates_a_keep_fact_proposal(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "ABC SAS a consenti un nantissement de compte-titres au profit de Banque Nord.",
        organization=_organization("pledge1"),
    )
    extract_stored_document(document)
    result = dict(document.search_data)
    result["claims"] = [
        {
            "id": "c-pledge",
            "subject": "ABC SAS",
            "predicate": "pledged_to",
            "object": "Banque Nord",
            "modality": "actual",
            "verification": "supported_by_source",
            "source_page": 1,
            "source_text": "ABC SAS a consenti un nantissement de compte-titres au profit de Banque Nord.",
        }
    ]
    propose_from_extraction(document, result)
    kept = [
        proposal
        for proposal in document.extraction_proposals.filter(action="keep_fact")
        if (proposal.payload or {}).get("predicate") == "pledged_to"
    ]
    assert kept
    assert kept[0].payload["subject"] == "ABC SAS"
    assert kept[0].payload["object"] == "Banque Nord"


@pytest.mark.django_db
def test_contradicted_capital_increase_does_not_create_an_event_proposal(tmp_path, settings, monkeypatch):
    settings.ORGANIZATIONATLAS_AI_ENABLED = True
    document = _document(
        tmp_path,
        settings,
        "Le capital social a été augmenté d'un montant nominal de 4.000 euros.",
        organization=_organization("contra1"),
    )

    def fake_enhance(result, pages, **kwargs):
        merged = dict(result)
        facts = []
        for fact in result.get("facts") or []:
            row = dict(fact)
            if row.get("normalized_value") == "augmentation de capital":
                row["nlp_modality"] = "actual"
                row["llm_modality"] = "authorized"
                row["modality"] = "authorized"
                row["verification"] = "contradicted"
            facts.append(row)
        merged["facts"] = facts
        claims = []
        for claim in result.get("claims") or []:
            row = dict(claim)
            if row.get("predicate") == "mentioned" and row.get("subject") == "augmentation de capital":
                row["modality"] = "authorized"
                row["verification"] = "contradicted"
            claims.append(row)
        merged["claims"] = claims
        merged["ai"] = {"status": "applied", "provider": "fake"}
        return merged

    monkeypatch.setattr("django_organizationatlas.services.extraction.enhance_extraction", fake_enhance)
    monkeypatch.setattr(
        "django_organizationatlas.services.extraction.summarize_pages",
        lambda *args, **kwargs: "",
    )
    extract_stored_document(document)
    titles = list(document.extraction_proposals.filter(action="add_event").values_list("title", flat=True))
    assert "augmentation de capital" not in titles
    kept = [
        proposal
        for proposal in document.extraction_proposals.filter(action="keep_fact")
        if (proposal.payload or {}).get("value") == "augmentation de capital"
    ]
    assert kept
