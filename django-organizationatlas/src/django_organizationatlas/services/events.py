"""Persist provider events for an organization."""

from django.db import transaction
from organizationatlas.helpers import call_zone_action

from ..models import OrganizationAtlasDocument, OrganizationAtlasEvent
from .documents import (
    _as_date,
    _document_dates,
    _document_metadata,
    _download,
    _existing_document,
    _store_file,
    _update_document,
    zone_action_providers,
)
from .imports import apply_fields, imported_metadata


def save_zone_action_events(organization, service: str, **kwargs) -> tuple[int, int, int]:
    """Save every event returned by a zone service, updating stored references."""
    created = updated = skipped = 0
    providers = zone_action_providers(organization.country_code)
    for item in call_zone_action(
        service,
        organization.code,
        organization.country_code,
        providers=providers,
        **kwargs,
    ):
        status = _save_event(organization, service, item, providers)
        if status == "created":
            created += 1
        elif status == "updated":
            updated += 1
        else:
            skipped += 1
    return created, updated, skipped


def _save_event(organization, service: str, item: dict, providers: list | None = None) -> str:
    source = str(item.get("backend") or item.get("backend_name") or "")
    event_type = str(item.get("event_type") or service)
    reference = str(item.get("reference") or "")
    document = _event_document(organization, service, source, item, providers)
    values = {
        "title": str(item.get("title") or reference or event_type)[:255],
        "date": _as_date(item.get("date")),
        "valid_from": _as_date(item.get("valid_from")),
        "description": str(item.get("description") or ""),
        "url": str(item.get("url") or ""),
        "document": document,
    }
    metadata = _event_metadata(item, reference)
    existing = _existing_event(organization, source, event_type, reference)
    if existing:
        return "updated" if apply_fields(existing, {**values, "metadata": metadata}) else "skipped"
    OrganizationAtlasEvent.objects.create(
        organization=organization,
        event_type=event_type,
        source=source,
        country_code=organization.country_code,
        metadata=imported_metadata(values, metadata),
        **values,
    )
    return "created"


def _existing_event(organization, source: str, event_type: str, reference: str):
    if not reference:
        return None
    return OrganizationAtlasEvent.objects.filter(
        organization=organization,
        source=source,
        event_type=event_type,
        metadata__reference=reference,
    ).first()


def _event_metadata(item: dict, reference: str) -> dict:
    metadata = dict(item.get("metadata") or {})
    if reference:
        metadata["reference"] = reference
    return metadata


def _event_document(organization, service: str, source: str, item: dict, providers: list | None = None):
    file_url = item.get("file_url")
    if not file_url:
        return None
    reference = str(item.get("reference") or "")
    metadata = item.get("metadata")
    if not isinstance(metadata, dict):
        metadata = {}
    document_type = str(item.get("document_type") or metadata.get("publication") or "document")
    existing = _existing_document(organization, source, document_type, reference)
    if existing:
        _update_document(existing, item, service, providers)
        return existing
    document_date, valid_from = _document_dates(item)
    values = {
        "title": str(item.get("title") or reference or document_type)[:255],
        "date": document_date,
        "valid_from": valid_from,
        "resume": str(item.get("description") or item.get("resume") or ""),
    }
    document = OrganizationAtlasDocument(
        organization=organization,
        document_type=document_type,
        source=source,
        country_code=organization.country_code,
        metadata=imported_metadata(values, _document_metadata(item, reference)),
        **values,
    )
    content = _download(file_url, source, providers)
    with transaction.atomic():
        document.save()
        if content:
            _store_file(document, item, reference, content)
    return document
