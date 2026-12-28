import threading
import time

import pytest
from django.core.files.base import ContentFile
from django.db import OperationalError, connection

from django_organizationatlas.models import (
    OrganizationAtlasDocument,
    OrganizationAtlasEvent,
    OrganizationAtlasOrganization,
    OrganizationAtlasPersonRole,
)
from django_organizationatlas.services.extraction import extract_stored_document, reset_document_extraction
from django_organizationatlas.services.proposals import accept_proposal
from organizationatlas.extraction import ai as extraction_ai


TEXT = "Claire Bernard est nommée présidente."


def _document(tmp_path, settings, text=TEXT, code="audit3cache"):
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
def test_s15_reread_is_not_ignored_when_the_cache_is_current(tmp_path, settings, monkeypatch):
    document = _document(tmp_path, settings, code="s15")
    extract_stored_document(document)
    calls = {"extract": 0, "representation": "unset"}
    original = __import__(
        "django_organizationatlas.services.extraction", fromlist=["extract_document"]
    ).extract_document

    def spy(content, filename="", representation=None, mode="nlp_only"):
        calls["extract"] += 1
        calls["representation"] = representation
        return original(content, filename, representation=representation, mode=mode)

    monkeypatch.setattr("django_organizationatlas.services.extraction.extract_document", spy)
    extract_stored_document(document, force=False, reread=True)
    assert calls["extract"] == 1
    assert calls["representation"] is None


@pytest.mark.django_db
def test_three_reextractions_keep_the_first_evidence_snapshot(tmp_path, settings):
    document = _document(tmp_path, settings, code="hist1")
    extract_stored_document(document)
    first_id = (document.search_data.get("representation") or {}).get("representation_id")
    first_claims = list(document.search_data.get("claims") or [])
    officer = document.extraction_proposals.filter(action="add_officer").first()
    extract_stored_document(document, force=True)
    extract_stored_document(document, force=True)
    extract_stored_document(document, force=True)
    document.refresh_from_db()
    history = document.search_data.get("extraction_history") or []
    assert history
    snapshots = [item.get("representation_id") for item in history]
    assert first_id in snapshots
    assert any(item.get("claims") == first_claims or item.get("claims") for item in history)
    if officer is not None:
        officer.refresh_from_db()
        payload = officer.payload or {}
        assert payload.get("evidence_snapshot") or payload.get("source_text") or officer.source_text
        person = document.extraction_proposals.filter(action="add_person").first()
        if person is not None and not person.applied:
            accept_proposal(person)
        if not officer.applied:
            accept_proposal(officer)
        officer.refresh_from_db()
        accept_proposal(officer)
        assert OrganizationAtlasPersonRole.objects.filter(organization=document.organization).count() == 1
    reset_document_extraction(document)
    document.refresh_from_db()
    retained = document.search_data or {}
    assert retained.get("extraction_history")
    assert retained.get("history_retained")
    assert first_id in {item.get("representation_id") for item in retained.get("extraction_history") or []}


@pytest.mark.django_db
def test_cached_result_without_supported_verification_is_replanned(tmp_path, settings, monkeypatch):
    settings.ORGANIZATIONATLAS_AI_ENABLED = True
    settings.ORGANIZATIONATLAS_EXTRACTION_MODE = "hybrid"

    def fake_run(intent, instruction, pages, **kwargs):
        return (
            {
                "extracted": {
                    "officers": [
                        {
                            "name": "Jean Dupont",
                            "role": "président",
                            "page": 1,
                            "source_text": "Jean Dupont est invité à la réunion.",
                            "modality": "actual",
                        }
                    ]
                }
            },
            "fake",
            False,
            False,
        )

    monkeypatch.setattr(extraction_ai, "_run_intent", fake_run)
    monkeypatch.setattr("django_organizationatlas.services.extraction.summarize_pages", lambda *args, **kwargs: "")
    document = _document(tmp_path, settings, "Jean Dupont est invité à la réunion.", code="legacy1")
    extract_stored_document(document)
    current = dict(document.search_data)
    for claim in current.get("claims") or []:
        claim["verification"] = ""
    document.search_data = current
    document.save(update_fields=["search_data", "updated_at"])
    from django_organizationatlas.services.proposals import propose_from_extraction

    propose_from_extraction(document, current)
    assert document.extraction_proposals.filter(action="add_officer").count() == 0


@pytest.mark.django_db(transaction=True)
def test_reextraction_during_apply_keeps_one_write_and_the_first_evidence(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "Situation trimestrielle au 30 septembre 2026.",
        code="conc1",
    )
    extract_stored_document(document)
    first_id = (document.search_data.get("representation") or {}).get("representation_id")
    event = document.extraction_proposals.get(action="add_event")
    errors = []

    def apply_event():
        try:
            for attempt in range(8):
                try:
                    current = type(event).objects.get(pk=event.pk)
                    accept_proposal(current)
                    return
                except OperationalError:
                    if attempt == 7:
                        raise
                    time.sleep(0.05)
        except Exception as exc:
            errors.append(exc)
        finally:
            connection.close()

    def reextract():
        try:
            for attempt in range(8):
                try:
                    current = OrganizationAtlasDocument.objects.get(pk=document.pk)
                    extract_stored_document(current, force=True)
                    return
                except OperationalError:
                    if attempt == 7:
                        raise
                    time.sleep(0.05)
        except Exception as exc:
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=apply_event), threading.Thread(target=reextract)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    document.refresh_from_db()
    event.refresh_from_db()
    assert errors == []
    assert event.applied is True
    assert OrganizationAtlasEvent.objects.filter(organization=document.organization).count() == 1
    history = document.search_data.get("extraction_history") or []
    assert first_id in {item.get("representation_id") for item in history} or first_id == (
        document.search_data.get("representation") or {}
    ).get("representation_id")
    accept_proposal(event)
    assert OrganizationAtlasEvent.objects.filter(organization=document.organization).count() == 1
