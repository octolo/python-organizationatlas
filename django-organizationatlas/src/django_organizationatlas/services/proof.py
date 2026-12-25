"""Resolve canonical evidence for a proposal before a business write."""

from __future__ import annotations

from typing import Any

from django.contrib.contenttypes.models import ContentType
from django.db import IntegrityError, transaction
from django.db.utils import OperationalError, ProgrammingError
from organizationatlas.extraction.assertions import locate_quote
from organizationatlas.extraction.canonical import pages_from_representation
from organizationatlas.extraction.text import read_document_pages

from ..models import (
    OrganizationAtlasDocument,
    OrganizationAtlasEvent,
    OrganizationAtlasExtractionRepresentation,
)


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _history_ids(snapshot: dict[str, Any], key: str) -> set[str]:
    return {str(item.get(key) or "") for item in snapshot.get("extraction_history") or [] if isinstance(item, dict)}


def _payload_proof_ids(proposal) -> tuple[dict[str, Any], dict[str, Any], str, str]:
    payload = _mapping(proposal.payload)
    snapshot = _mapping(payload.get("evidence_snapshot"))
    representation_id = str(payload.get("representation_id") or snapshot.get("representation_id") or "")
    file_hash = str(payload.get("file_hash") or snapshot.get("file_hash") or "")
    return payload, snapshot, representation_id, file_hash


def _stale_proof(
    snapshot: dict[str, Any],
    *,
    representation_id: str,
    current_id: str,
    payload_hash: str,
    current_hash: str,
) -> dict[str, Any] | None:
    if payload_hash and current_hash and payload_hash != current_hash:
        if payload_hash not in _history_ids(snapshot, "file_hash"):
            return {"status": "stale", "reason": "file_hash_obsolete", "source_text": ""}
    if representation_id and current_id and representation_id != current_id:
        if representation_id not in _history_ids(snapshot, "representation_id"):
            return {"status": "stale", "reason": "representation_obsolete", "source_text": ""}
    return None


def _located_page(pages: list[str], located: dict[str, Any]) -> str:
    page_index = int(located.get("page") or 1) - 1
    if 0 <= page_index < len(pages):
        return pages[page_index]
    return ""


def _offset_mismatch(
    payload: dict[str, Any], snapshot: dict[str, Any], page_text: str, located: dict[str, Any]
) -> bool:
    start = located.get("start")
    end = located.get("end")
    expected_start = payload.get("start", snapshot.get("start"))
    expected_end = payload.get("end", snapshot.get("end"))
    if expected_start is None or expected_end is None:
        return False
    if expected_start != start or expected_end != end:
        return True
    if not isinstance(expected_start, int) or not isinstance(expected_end, int):
        return True
    return page_text[expected_start:expected_end] != page_text[start:end]


def resolve_proposal_proof(proposal) -> dict[str, Any]:
    """Return the canonical excerpt for a proposal, or a fail-closed status."""
    pages, snapshot = _canonical_pages(proposal)
    quote = str(proposal.source_text or _mapping(proposal.payload).get("source_text") or "")
    if not pages:
        return {"status": "missing", "reason": "canonical_representation_missing", "source_text": ""}
    payload, offsets, representation_id, payload_hash = _payload_proof_ids(proposal)
    current_id = str(snapshot.get("representation_id") or "")
    current_hash = str(snapshot.get("file_hash") or "")
    stale = _stale_proof(
        snapshot,
        representation_id=representation_id,
        current_id=current_id,
        payload_hash=payload_hash,
        current_hash=current_hash,
    )
    if stale is not None:
        return stale
    located = locate_quote(pages, quote, proposal.source_page)
    if located.get("location_status") != "located":
        return {
            "status": str(located.get("location_status") or "unlocated"),
            "reason": "citation_not_in_canonical_source",
            "source_text": "",
        }
    page_text = _located_page(pages, located)
    if _offset_mismatch(payload, offsets, page_text, located):
        return {"status": "unlocated", "reason": "citation_offsets_mismatch", "source_text": ""}
    start = located.get("start")
    end = located.get("end")
    excerpt = page_text[start:end] if isinstance(start, int) and isinstance(end, int) else quote
    return {
        "status": "located",
        "reason": "canonical_span",
        "source_text": excerpt or quote,
        "page": located.get("page"),
        "start": start,
        "end": end,
        "representation_id": current_id or representation_id,
    }


def _proof_defaults(source, result: dict[str, Any], representation: dict[str, Any]) -> dict[str, Any]:
    return {
        "organization": source.organization,
        "run_id": str(result.get("run_id") or ""),
        "file_hash": str(result.get("file_hash") or representation.get("file_hash") or ""),
        "engine_version": str(result.get("engine_version") or ""),
        "representation": representation,
        "evidence": [item for item in (result.get("evidence") or []) if isinstance(item, dict)],
        "source": getattr(source, "source", "") or "",
        "country_code": getattr(source, "country_code", "") or "",
    }


def persist_extraction_proof(source, result: dict[str, Any]) -> None:
    """Store one immutable representation. Missing tables keep the JSON history path."""
    representation = _mapping(result.get("representation"))
    representation_id = str(representation.get("representation_id") or result.get("representation_id") or "")
    if not representation_id or not pages_from_representation(representation):
        return
    defaults = _proof_defaults(source, result, representation)
    try:
        with transaction.atomic():
            stored, created = OrganizationAtlasExtractionRepresentation.objects.get_or_create(
                content_type=ContentType.objects.get_for_model(source),
                object_id=source.pk,
                representation_id=representation_id,
                defaults=defaults,
            )
    except (OperationalError, ProgrammingError, IntegrityError):
        return
    if created:
        return
    if stored.file_hash and defaults["file_hash"] and stored.file_hash != defaults["file_hash"]:
        return


def _source_data(source) -> dict[str, Any]:
    if source is None:
        return {}
    return _mapping(getattr(source, "search_data", None))


def _wanted_representation_id(proposal) -> str:
    _payload, _snapshot, representation_id, _file_hash = _payload_proof_ids(proposal)
    return representation_id


def _stored_snapshot(source, data: dict[str, Any], representation_id: str) -> tuple[list[str], dict[str, Any]] | None:
    stored = _stored_representation(source, representation_id)
    if stored is None:
        return None
    pages = pages_from_representation(_mapping(stored.representation))
    if not pages:
        return None
    snapshot = {
        **data,
        "representation": stored.representation,
        "representation_id": stored.representation_id,
        "file_hash": stored.file_hash or data.get("file_hash") or "",
        "extraction_history": data.get("extraction_history") or [],
    }
    return pages, snapshot


def _matched_snapshot(data: dict[str, Any], representation_id: str) -> tuple[list[str], dict[str, Any]] | None:
    matched = _snapshot_for_representation(data, representation_id)
    if matched is None:
        return None
    pages = pages_from_representation(_mapping(matched.get("representation")))
    if not pages:
        return None
    return pages, {**data, **matched}


def _current_snapshot(data: dict[str, Any], representation_id: str) -> tuple[list[str], dict[str, Any]] | None:
    representation = _mapping(data.get("representation"))
    pages = pages_from_representation(representation)
    current_id = str(data.get("representation_id") or representation.get("representation_id") or "")
    if pages and (not representation_id or representation_id == current_id):
        return pages, data
    return None


def _history_snapshot(data: dict[str, Any]) -> tuple[list[str], dict[str, Any]] | None:
    for item in reversed(list(data.get("extraction_history") or [])):
        if not isinstance(item, dict):
            continue
        pages = pages_from_representation(_mapping(item.get("representation")))
        if pages:
            return pages, {**data, **item}
    return None


def _file_or_event_pages(source, data: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    document = source if isinstance(source, OrganizationAtlasDocument) else None
    if document is None and isinstance(source, OrganizationAtlasEvent):
        document = source.document
    if document is not None and document.file:
        document.file.open("rb")
        try:
            content = document.file.read()
        finally:
            document.file.close()
        pages, _status = read_document_pages(content, document.file.name)
        return pages, data
    if isinstance(source, OrganizationAtlasEvent):
        text = str(getattr(source, "description", "") or getattr(source, "title", "") or "")
        return ([text] if text else []), data
    return [], data


def _canonical_pages(proposal) -> tuple[list[str], dict[str, Any]]:
    source = proposal.extracted_from
    data = _source_data(source)
    representation_id = _wanted_representation_id(proposal)
    stored = _stored_snapshot(source, data, representation_id)
    if stored is not None:
        return stored
    matched = _matched_snapshot(data, representation_id)
    if matched is not None:
        return matched
    current = _current_snapshot(data, representation_id)
    if current is not None:
        return current
    if representation_id:
        return [], data
    history = _history_snapshot(data)
    if history is not None:
        return history
    return _file_or_event_pages(source, data)


def _stored_representation(source, representation_id: str):
    if source is None or not representation_id:
        return None
    try:
        content_type = ContentType.objects.get_for_model(source)
        return OrganizationAtlasExtractionRepresentation.objects.filter(
            content_type=content_type,
            object_id=source.pk,
            representation_id=representation_id,
        ).first()
    except (OperationalError, ProgrammingError):
        return None


def _snapshot_for_representation(data: dict[str, Any], representation_id: str) -> dict[str, Any] | None:
    if not representation_id:
        return None
    current = _mapping(data.get("representation"))
    current_id = str(data.get("representation_id") or current.get("representation_id") or "")
    if current_id == representation_id:
        return data
    for item in data.get("extraction_history") or []:
        if isinstance(item, dict) and str(item.get("representation_id") or "") == representation_id:
            return item
    return None
