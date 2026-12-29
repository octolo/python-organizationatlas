"""Persist provider officers and beneficial owners for an organization."""

from datetime import date, timedelta

from django.db import transaction
from organizationatlas.helpers import call_zone_action

from ..helpers import _address_items
from ..models import OrganizationAtlasAddress, OrganizationAtlasPerson, OrganizationAtlasPartyRole
from ..managers.party_role import BENEFICIAL_OWNER, OFFICER, party_role
from ..partial_dates import PartialDate
from .documents import _as_date, zone_action_providers
from .imports import apply_fields, imported_metadata, imported_values
from .person_matches import add_person_code, conflicting_codes, contradictions, match_person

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
_IDENTITY_METADATA_KEYS = ("entity_name", "represented_siren", "birth_date")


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
    birth = _partial_date(_recorded_birth(item))
    metadata = _person_metadata(item, reference)
    identity = {
        "person_kind": person_kind,
        "denomination": denomination,
        "first_name": first_name,
        "last_name": last_name,
        "birth_date": birth.earliest,
        "birth_date_precision": "" if birth.precision in {"day", "unknown"} else str(birth.precision),
    }
    values = {
        "title": str(item.get("role") or "")[:255],
        "valid_from": _completed_date(item.get("valid_from") or item.get("date")),
        "valid_to": _completed_date(item.get("valid_to")),
    }
    recorded = {key: metadata[key] for key in _IDENTITY_METADATA_KEYS if key in metadata}
    with transaction.atomic():
        role = _existing_role(organization, source, kind, reference, identity, {**values, "metadata": metadata})
        created = role is None
        if role is None:
            values |= {
                "metadata": imported_metadata(values, metadata),
                "organization": organization,
                "role": BENEFICIAL_OWNER if kind == "owner" else OFFICER,
                "source": source,
                "country_code": organization.country_code,
            }
            holder = _known_holder(organization, source, reference)
            if holder is None:
                role = OrganizationAtlasPartyRole.objects.create_with_person(
                    person={**identity, "metadata": imported_metadata(identity, recorded)}, **values
                )
            else:
                values["role"] = party_role(values["role"])
                role = OrganizationAtlasPartyRole.objects.create(party=holder, **values)
            changed = True
        else:
            # A holder chosen by hand comes from another source: it stays as it is.
            changed = role.person.source == source and apply_fields(role.person, {**identity, "metadata": recorded})
            changed = apply_fields(role, {**values, "metadata": metadata}) or changed
        changed = _save_person_address(role, item) or changed
        if changed:
            _identify(role.person, item)
    if created:
        return "created"
    return "updated" if changed else "skipped"


def _identify(person, item: dict) -> None:
    siren = str(item.get("represented_siren") or "")
    if person.person_kind == "legal" and siren:
        add_person_code(person, "siren", siren, source=person.source, country_code=person.country_code)
    else:
        match_person(person)


def _save_person_address(role, item: dict) -> bool:
    person = role.person
    incoming = _person_address(item)
    if not incoming:
        return False
    current = (
        person.addresses.select_for_update(of=("self",))
        .filter(organization=role.subject_object_id, source=role.source, valid_to__isnull=True)
        .order_by("-created_at")
        .first()
    )
    if current and (current.metadata or {}).get("imported_address") == incoming:
        # Nothing new: an address corrected by hand stays.
        return False
    if current and _address_items(current.address) == _address_items(incoming):
        return False
    today = date.today()
    if current and current.valid_from and current.valid_from >= today:
        current.address = incoming
        current.metadata = {**(current.metadata or {}), "imported_address": incoming}
        current.save(update_fields=["address", "metadata", "updated_at"])
        return True
    if current:
        current.valid_to = today - timedelta(days=1)
        current.save(update_fields=["valid_to", "updated_at"])
    address = OrganizationAtlasAddress(
        organization=role.organization,
        source=role.source,
        country_code=role.country_code,
        address=incoming,
        metadata={"imported_address": incoming},
        valid_from=today if current else (role.valid_from or today),
    )
    address.owner = person
    address.save()
    return True


def _person_address(item: dict):
    value = item.get("address_json") or item.get("address")
    if isinstance(value, str):
        text = value.strip()
        return {"address_line1": text} if text else None
    if isinstance(value, dict) and _address_items(value):
        return value
    return None


def _existing_role(organization, source: str, kind: str, reference: str, identity: dict, values: dict):
    """Return the stored role that a row describes again: same holder, same title, periods in common."""
    roles = (
        OrganizationAtlasPartyRole.objects.of_people()
        .of_kind(kind)
        .filter(subject_object_id=organization.pk, source=source)
    )
    if reference:
        roles = roles.filter(metadata__reference=reference)
    described = OrganizationAtlasPerson(**identity)
    siren = str(values["metadata"].get("represented_siren") or "")
    title = values["title"].casefold()
    # Compare with what the provider gave before, whatever was corrected by hand since.
    titles = {role: str(imported_values(role).get("title", role.title)).casefold() for role in roles}
    for role in sorted(roles, key=lambda role: (titles[role] != title, role.pk)):
        if titles[role] not in ("", title) or not _periods_meet(role, values):
            continue
        if reference:
            return role
        known = _imported_person(role.person)
        if any(getattr(known, name) != identity[name] for name in ("first_name", "last_name", "denomination")):
            continue
        if not contradictions(known, described) and not conflicting_codes(role.person, "siren", siren):
            return role
    return None


def _imported_person(person) -> OrganizationAtlasPerson:
    """Return a person as its provider last described it."""
    known = imported_values(person)
    names = ("person_kind", "denomination", "first_name", "last_name", "birth_date_precision")
    values = {name: known.get(name, getattr(person, name)) for name in names}
    return OrganizationAtlasPerson(birth_date=known.get("birth_date", person.birth_date) or None, **values)


def _periods_meet(role, values: dict) -> bool:
    known = imported_values(role)
    first, last = (_as_date(known.get(name, getattr(role, name))) for name in ("valid_from", "valid_to"))
    starts, ends = values["valid_from"], values["valid_to"]
    return not (last and starts and last < starts) and not (first and ends and ends < first)


def _known_holder(organization, source: str, reference: str):
    """Return the person that a register already names by this reference in the organization."""
    if not reference:
        return None
    roles = OrganizationAtlasPartyRole.objects.of_people().filter(
        subject_object_id=organization.pk, source=source, metadata__reference=reference
    )
    role = roles.order_by("pk").first()
    return role.person if role else None


def _recorded_birth(item: dict) -> str:
    """Return the birth date as the register wrote it: a provider may complete a month with its first day."""
    birth = str(item.get("birth_date") or "")
    for raw in _raw_births(item.get("metadata")):
        if raw and birth in (f"{raw}-01", f"{raw}-01-01"):
            return raw
    return birth


def _raw_births(value):
    if isinstance(value, list):
        for item in value:
            yield from _raw_births(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            if key == "dateDeNaissance":
                yield str(item or "").strip()
            else:
                yield from _raw_births(item)


def _partial_date(value) -> PartialDate:
    try:
        return PartialDate.parse(str(value or "")[:10])
    except ValueError:
        return PartialDate.unknown()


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
