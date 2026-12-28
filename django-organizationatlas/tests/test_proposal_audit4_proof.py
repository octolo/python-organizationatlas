import pytest
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import connection

from django_organizationatlas.models import (
    OrganizationAtlasDocument,
    OrganizationAtlasExtractionRepresentation,
    OrganizationAtlasOrganization,
    OrganizationAtlasPersonRole,
)
from django_organizationatlas.services.extraction import extract_stored_document, reset_document_extraction
from django_organizationatlas.services.proposals import ProposalReviewError, accept_proposal

OFFICER_TEXT = "M. Jean Dupont, directeur général."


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


def _officer_pair(document):
    person = document.extraction_proposals.get(action="add_person")
    officer = document.extraction_proposals.get(action="add_officer")
    return person, officer


def _representation_table_ready() -> bool:
    table = OrganizationAtlasExtractionRepresentation._meta.db_table
    return table in connection.introspection.table_names()


@pytest.mark.django_db
def test_history_representation_is_used_when_live_search_data_changes(tmp_path, settings):
    document = _document(tmp_path, settings, OFFICER_TEXT, _organization("histproof"))
    extract_stored_document(document)
    person, officer = _officer_pair(document)
    representation_id = (officer.payload or {}).get("representation_id")
    original = dict(document.search_data or {})
    current = dict(original)
    current["representation"] = {
        "representation_id": "tampered-representation",
        "pages": [{"number": 1, "text": "Mme Marie Martin, présidente."}],
    }
    current["representation_id"] = "tampered-representation"
    current["extraction_history"] = [
        {
            "representation_id": representation_id,
            "file_hash": original.get("file_hash") or "",
            "representation": original.get("representation") or {},
            "claims": original.get("claims") or [],
            "evidence": original.get("evidence") or [],
        }
    ]
    document.search_data = current
    document.save(update_fields=["search_data"])
    if _representation_table_ready():
        OrganizationAtlasExtractionRepresentation.objects.filter(
            content_type=ContentType.objects.get_for_model(document),
            object_id=document.pk,
        ).delete()
    accept_proposal(person)
    accept_proposal(officer)
    officer.refresh_from_db()
    assert officer.applied is True
    assert representation_id
    assert OrganizationAtlasPersonRole.objects.filter(organization=document.organization).exists()


@pytest.mark.django_db
def test_versioned_representation_survives_reset_and_stays_immutable(tmp_path, settings):
    if not _representation_table_ready():
        pytest.skip("Extraction representation tables are not migrated yet.")
    document = _document(tmp_path, settings, OFFICER_TEXT, _organization("immproof"))
    extract_stored_document(document)
    stored = OrganizationAtlasExtractionRepresentation.objects.get(
        content_type=ContentType.objects.get_for_model(document),
        object_id=document.pk,
    )
    first_id = stored.representation_id
    first_pages = list((stored.representation or {}).get("pages") or [])
    stored.file_hash = "changed"
    with pytest.raises(ValidationError):
        stored.save()
    reset_document_extraction(document)
    document.refresh_from_db()
    kept = OrganizationAtlasExtractionRepresentation.objects.get(pk=stored.pk)
    assert kept.representation_id == first_id
    assert list((kept.representation or {}).get("pages") or []) == first_pages


@pytest.mark.django_db
def test_stored_representation_is_the_apply_authority(tmp_path, settings):
    if not _representation_table_ready():
        pytest.skip("Extraction representation tables are not migrated yet.")
    document = _document(tmp_path, settings, OFFICER_TEXT, _organization("authproof"))
    extract_stored_document(document)
    person, officer = _officer_pair(document)
    current = dict(document.search_data or {})
    current["representation"] = {
        "representation_id": (officer.payload or {}).get("representation_id"),
        "pages": [{"number": 1, "text": "Mme Marie Martin, présidente."}],
    }
    current["extraction_history"] = []
    document.search_data = current
    document.save(update_fields=["search_data"])
    accept_proposal(person)
    accept_proposal(officer)
    assert OrganizationAtlasPersonRole.objects.filter(organization=document.organization).exists()


@pytest.mark.django_db
def test_reread_keeps_the_previous_representation_row(tmp_path, settings):
    if not _representation_table_ready():
        pytest.skip("Extraction representation tables are not migrated yet.")
    document = _document(tmp_path, settings, OFFICER_TEXT, _organization("rereadproof"))
    extract_stored_document(document)
    person, officer = _officer_pair(document)
    first_id = (officer.payload or {}).get("representation_id")
    document.file.save("notice.txt", ContentFile("Mme Marie Martin, présidente.".encode()), save=True)
    extract_stored_document(document, reread=True)
    ids = set(
        OrganizationAtlasExtractionRepresentation.objects.filter(
            content_type=ContentType.objects.get_for_model(document),
            object_id=document.pk,
        ).values_list("representation_id", flat=True)
    )
    assert first_id in ids
    officer.refresh_from_db()
    with pytest.raises(ProposalReviewError):
        accept_proposal(officer)
    with pytest.raises(ProposalReviewError):
        accept_proposal(person)
