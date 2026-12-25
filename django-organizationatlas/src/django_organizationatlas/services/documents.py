"""Persist provider documents for an organization."""

from datetime import date, datetime
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import urlopen

from django.core.files.base import ContentFile
from django.db import transaction
from organizationatlas.helpers import call_zone_action, date_from_name, get_organizationatlas_providers

from ..models import OrganizationAtlasDocument


def save_zone_action_documents(organization, service: str, **kwargs) -> tuple[int, int, int]:
    """Save every notice returned by a zone service, updating stored references."""
    created = updated = skipped = 0
    providers = zone_action_providers(organization.country_code)
    for item in call_zone_action(
        service,
        organization.code,
        organization.country_code,
        providers=providers,
        **kwargs,
    ):
        status = _save_document(organization, service, item, providers)
        if status == "created":
            created += 1
        elif status == "updated":
            updated += 1
        else:
            skipped += 1
    return created, updated, skipped


def zone_action_providers(country_code: str) -> list:
    providers = get_organizationatlas_providers(
        format="python",
        attribute_search={"geo_code": country_code},
    )
    return providers if isinstance(providers, list) else []


def _save_document(organization, service: str, item: dict, providers: list | None = None) -> str:
    source = str(item.get("backend") or item.get("backend_name") or "")
    document_type = str(item.get("document_type") or service)
    reference = str(item.get("reference") or "")
    existing = _existing_document(organization, source, document_type, reference)
    if existing:
        return "updated" if _update_document(existing, item, service, providers) else "skipped"
    metadata = _document_metadata(item, reference)
    document = OrganizationAtlasDocument(
        organization=organization,
        document_type=document_type,
        source=source,
        country_code=organization.country_code,
        metadata=metadata,
        **_document_values(item, reference, document_type, service),
    )
    content = _download(item.get("file_url"), _backend(item), providers)
    with transaction.atomic():
        document.save()
        if content:
            _store_file(document, item, reference, content)
    return "created"


def _existing_document(organization, source: str, document_type: str, reference: str):
    if not reference:
        return None
    return OrganizationAtlasDocument.objects.filter(
        organization=organization,
        source=source,
        document_type=document_type,
        metadata__reference=reference,
    ).first()


def _update_document(document, item: dict, service: str, providers: list | None = None) -> bool:
    reference = str(item.get("reference") or "")
    document_type = str(item.get("document_type") or document.document_type or service)
    changed = apply_fields(
        document,
        {
            **_document_values(item, reference, document_type, service),
            "metadata": _document_metadata(item, reference),
        },
    )
    if document.file or not item.get("file_url"):
        return changed
    content = _download(item.get("file_url"), _backend(item), providers)
    if not content:
        return changed
    _store_file(document, item, reference, content)
    return True


def _document_values(item: dict, reference: str, document_type: str, service: str) -> dict:
    document_date, valid_from = _document_dates(item)
    return {
        "title": str(item.get("title") or reference or document_type or service)[:255],
        "date": document_date,
        "valid_from": valid_from,
        "resume": str(item.get("resume") or item.get("description") or ""),
    }


def _document_dates(item: dict) -> tuple[date | None, date | None]:
    document_date = _as_date(item.get("date"))
    valid_from = _as_date(item.get("valid_from"))
    if document_date is not None and valid_from is not None:
        return document_date, valid_from
    fallback = _filename_date(item)
    return document_date or fallback, valid_from or fallback


def _filename_date(item: dict) -> date | None:
    raw_metadata = item.get("metadata")
    metadata = raw_metadata if isinstance(raw_metadata, dict) else {}
    for name in (
        item.get("filename"),
        item.get("title"),
        metadata.get("filename"),
        metadata.get("nomDocument"),
    ):
        found = date_from_name(name)
        if found:
            return _as_date(found)
    return None


def _document_metadata(item: dict, reference: str) -> dict:
    metadata = dict(item.get("metadata") or {})
    if reference:
        metadata["reference"] = reference
    if item.get("file_url"):
        metadata["file_url"] = item["file_url"]
    return metadata


def _store_file(document, item: dict, reference: str, content: bytes) -> None:
    filename = str(item.get("filename") or f"{reference or document.pk}.pdf")
    document.file.save(filename, ContentFile(content), save=True)


def apply_fields(instance, values: dict) -> bool:
    changed = []
    for field, value in values.items():
        if getattr(instance, field) != value:
            setattr(instance, field, value)
            changed.append(field)
    if not changed:
        return False
    instance.save(update_fields=changed)
    return True


def _as_date(value) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _backend(item: dict) -> str:
    return str(item.get("backend") or item.get("backend_name") or "")


def _download(url, backend: str = "", providers: list | None = None) -> bytes | None:
    if not url:
        return None
    if backend:
        content = _download_with_provider(backend, str(url), providers)
        if content is not None:
            return content
    parsed = urlparse(str(url))
    if parsed.scheme not in {"http", "https"}:
        return None
    try:
        with urlopen(str(url), timeout=30) as response:  # nosec B310
            return response.read()
    except (URLError, OSError, ValueError):
        return None


def _download_with_provider(backend: str, url: str, providers: list | None = None) -> bytes | None:
    resolved = providers
    if resolved is None:
        loaded = get_organizationatlas_providers(format="python")
        resolved = loaded if isinstance(loaded, list) else None
    if not isinstance(resolved, list):
        return None
    for provider in resolved:
        if backend not in {getattr(provider, "name", None), getattr(provider, "display_name", None)}:
            continue
        download = getattr(provider, "download_file", None)
        if callable(download):
            return download(url)
    return None
