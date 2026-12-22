"""Persist provider officers and beneficial owners for an organization."""

from django.db import transaction
from organizationatlas.helpers import call_zone_action

from ..models import OrganizationAtlasPerson
from .documents import _as_date, apply_fields, zone_action_providers

_OWNER_SERVICE = "get_ultimate_beneficial_owners"
_METADATA_KEYS = (
    "role",
    "role_code",
    "entity_name",
    "represented_siren",
    "percentage",
    "voting_percentage",
    "active",
    "resume",
    "birth_date",
)


def save_zone_action_persons(organization, service: str, **kwargs) -> tuple[int, int, int]:
    """Save every officer or beneficial owner returned by a zone service."""
    created = updated = skipped = 0
    kind = "owner" if service == _OWNER_SERVICE else "officer"
    providers = zone_action_providers(organization.country_code)
    for item in call_zone_action(
        service,
        organization.code,
        organization.country_code,
        providers=providers,
        **kwargs,
    ):
        status = _save_person(organization, kind, item)
        if status == "created":
            created += 1
        elif status == "updated":
            updated += 1
        else:
            skipped += 1
    return created, updated, skipped


def _save_person(organization, kind: str, item: dict) -> str:
    source = str(item.get("backend") or item.get("backend_name") or "")
    reference = str(item.get("reference") or "")
    person_kind, denomination, first_name, last_name = _person_identity(item)
    if not first_name and not last_name and not denomination:
        return "skipped"
    values = {
        "person_kind": person_kind,
        "denomination": denomination,
        "role": str(item.get("role") or "")[:255],
        "valid_from": _completed_date(item.get("valid_from") or item.get("date")),
        "valid_to": _completed_date(item.get("valid_to")),
        "first_name": first_name,
        "last_name": last_name,
        "birth_date": _completed_date(item.get("birth_date")),
        "metadata": _person_metadata(item, reference),
    }
    existing = _existing_person(organization, source, kind, reference, first_name, last_name, denomination)
    if existing:
        return "updated" if apply_fields(existing, values) else "skipped"
    with transaction.atomic():
        OrganizationAtlasPerson.objects.create(
            organization=organization,
            officer_or_owner=kind,
            source=source,
            country_code=organization.country_code,
            **values,
        )
    return "created"


def _existing_person(
    organization,
    source: str,
    kind: str,
    reference: str,
    first_name: str,
    last_name: str,
    denomination: str,
):
    people = OrganizationAtlasPerson.objects.filter(
        organization=organization,
        source=source,
        officer_or_owner=kind,
    )
    if reference:
        return people.filter(metadata__reference=reference).first()
    return people.filter(first_name=first_name, last_name=last_name, denomination=denomination).first()


def _completed_date(value):
    text = str(value or "").strip()
    if len(text) == 4 and text.isdigit():
        text = f"{text}-01-01"
    elif len(text) == 7 and text[4] == "-" and text[:4].isdigit() and text[5:7].isdigit():
        text = f"{text}-01"
    return _as_date(text)


def _person_identity(item: dict) -> tuple[str, str, str, str]:
    first_name = str(item.get("first_name") or "").strip()[:100]
    last_name = str(item.get("last_name") or "").strip()[:100]
    denomination = str(item.get("entity_name") or item.get("denomination") or "").strip()[:255]
    if denomination and not first_name and not last_name:
        return "legal", denomination, "", ""
    return "natural", "", first_name, last_name


def _person_metadata(item: dict, reference: str) -> dict:
    metadata = dict(item.get("metadata") or {})
    if reference:
        metadata["reference"] = reference
    for key in _METADATA_KEYS:
        value = item.get(key)
        if value not in (None, ""):
            metadata[key] = value
    return metadata
