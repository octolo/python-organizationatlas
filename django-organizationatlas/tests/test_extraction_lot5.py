import pytest
from django.core.files.base import ContentFile

from django_organizationatlas.models import OrganizationAtlasDocument, OrganizationAtlasOrganization
from django_organizationatlas.services import extraction as extraction_service
from django_organizationatlas.services.extraction import extract_stored_document


def _document(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    organization = OrganizationAtlasOrganization.objects.create(
        denomination="ABC SAS",
        code="lot5doc",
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
    document.file.save(
        "notice.txt",
        ContentFile(b"M. Jean Dupont, directeur general."),
        save=True,
    )
    return document


@pytest.mark.django_db
def test_forced_extract_reuses_the_canonical_representation(tmp_path, settings, monkeypatch):
    document = _document(tmp_path, settings)
    first = extract_stored_document(document)
    calls = {"count": 0}
    original = extraction_service.read_document_pages

    def spy(content, filename=""):
        calls["count"] += 1
        return original(content, filename)

    monkeypatch.setattr(extraction_service, "read_document_pages", spy)
    monkeypatch.setattr(
        "organizationatlas.extraction.engine.read_document_details",
        lambda content, filename="": (_ for _ in ()).throw(AssertionError("document was read again")),
    )
    second = extract_stored_document(document, force=True)

    assert calls["count"] == 0
    assert second["representation"]["representation_id"] == first["representation"]["representation_id"]
    assert second["representation"]["pages"][0]["text"] == first["representation"]["pages"][0]["text"]


@pytest.mark.django_db
def test_reread_rebuilds_the_canonical_representation(tmp_path, settings, monkeypatch):
    document = _document(tmp_path, settings)
    extract_stored_document(document)
    calls = {"count": 0}
    original = extraction_service.extract_document

    def spy(content, filename="", representation=None, mode="nlp_only"):
        calls["count"] += 1
        calls["representation"] = representation
        return original(content, filename, representation=representation, mode=mode)

    monkeypatch.setattr(extraction_service, "extract_document", spy)
    extract_stored_document(document, force=True, reread=True)

    assert calls["count"] == 1
    assert calls["representation"] is None
