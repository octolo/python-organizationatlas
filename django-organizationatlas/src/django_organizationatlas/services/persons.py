"""Persist provider officers and beneficial owners for an organization."""

from datetime import date, timedelta

from django.db import transaction
from django.db.models import Q
from organizationatlas.helpers import call_zone_action

from ..helpers import _address_items
from ..models import OrganizationAtlasAddress, OrganizationAtlasPerson, OrganizationAtlasPartyRole
from ..managers.party_role import BENEFICIAL_OWNER, party_role
from ..partial_dates import PartialDate
from .documents import _as_date, zone_action_providers
from .imports import apply_fields, imported_metadata, imported_values
from .role_variants import RoleTranslator, follow_translation
from .person_matches import add_person_code, contradictions, match_person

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
# What the provider said of the holder of a role, and the record made from it.
_HOLDER = "imported_holder"
_ADDRESS = "imported_address"
_IDENTITY_METADATA_KEYS = ("entity_name", "represented_siren", "birth_date")


def save_zone_action_persons(organization, service: str, **kwargs) -> tuple[int, int, int]:
    """Save every officer or beneficial owner returned by a zone service."""
    created = updated = skipped = 0
    kind = "owner" if service == _OWNER_SERVICE else "officer"
    providers = zone_action_providers(organization.country_code)
    translator = RoleTranslator()
    for item in call_zone_action(
        service,
        organization.code,
        organization.country_code,
        providers=providers,
        **kwargs,
    ):
        status = _save_person(organization, kind, item, translator)
        if status == "created":
            created += 1
        elif status == "updated":
            updated += 1
        else:
            skipped += 1
    return created, updated, skipped


def _save_person(organization, kind: str, item: dict, translator: RoleTranslator) -> str:
    source = str(item.get("backend") or item.get("backend_name") or "")
    reference = str(item.get("reference") or "")
    person_kind, denomination, first_name, last_name = _person_identity(item)
    if not first_name and not last_name and not denomination:
        return "skipped"
    metadata = _person_metadata(item, reference)
    identity = {
        "person_kind": person_kind,
        "denomination": denomination,
        "first_name": first_name,
        "last_name": last_name,
        **_birth_fields(item),
    }
    values = {
        "title": str(item.get("role") or "")[:255],
        **_role_dates(item),
    }
    if kind == "owner":
        office = party_role(BENEFICIAL_OWNER)
    else:
        office = translator.find(source, str(metadata.get("role_code") or ""), values["title"], "")
    recorded = {key: metadata[key] for key in _IDENTITY_METADATA_KEYS if key in metadata}
    with transaction.atomic():
        role = _existing_role(organization, source, kind, reference, identity, {**values, "metadata": metadata})
        described = {name: str(value or "") for name, value in identity.items()}
        created = role is None
        if role is None:
            values |= {
                "metadata": imported_metadata({**values, "role": office}, metadata),
                "organization": organization,
                "role": office,
                "source": source,
                "country_code": organization.country_code,
            }
            holder = _known_holder(organization, source, kind, reference)
            role = _new_role(holder, identity, recorded, values)
            role.metadata[_HOLDER] = {**described, "id": role.party_object_id}
            role.metadata.update(_known_address(role))
            role.save(update_fields=["metadata", "updated_at"])
            changed = True
        else:
            holder_id = _imported_holder(role).get("id", role.party_object_id)
            metadata[_HOLDER] = {**described, "id": holder_id}
            known, changed = imported_values(role), False
            if (known.get("title"), role.metadata.get("role_code")) == (values["title"], metadata.get("role_code")):
                # The provider says the same thing as before, and it is now understood in another way.
                changed, office = follow_translation(role, office)
            changed = apply_fields(role, {**values, "role": office, "metadata": metadata}) or changed
        # What the provider says of a person does not concern another holder chosen by hand.
        if role.person.source == source and _imported_holder(role)["id"] == role.party_object_id:
            changed = _update_holder(role, item, {**identity, "metadata": recorded}, changed)
    if created:
        return "created"
    return "updated" if changed else "skipped"


def _update_holder(role, item: dict, values: dict, changed: bool) -> bool:
    changed = apply_fields(role.person, values) or changed
    changed = _save_person_address(role, item) or changed
    if changed:
        _identify(role.person, item)
    return changed


def _birth_fields(item: dict) -> dict:
    birth = _partial_date(_recorded_birth(item))
    return {
        "birth_date": birth.earliest,
        "birth_date_precision": "" if birth.precision in {"day", "unknown"} else str(birth.precision),
    }


def _new_role(holder, identity: dict, recorded: dict, values: dict) -> OrganizationAtlasPartyRole:
    """Create a role, along with the person who holds it when the provider has not named it yet."""
    if holder is None:
        return OrganizationAtlasPartyRole.objects.create_with_person(
            person={**identity, "metadata": imported_metadata(identity, recorded)}, **values
        )
    apply_fields(holder, {**identity, "metadata": recorded})
    return OrganizationAtlasPartyRole.objects.create(party=holder, **values)


def _identify(person, item: dict) -> None:
    siren = str(item.get("represented_siren") or "")
    if person.person_kind == "legal" and siren:
        add_person_code(person, "siren", siren, source=person.source, country_code=person.country_code)
    else:
        match_person(person)


def _known_address(role) -> dict:
    """Return the address that the provider last gave with another role of the same person."""
    others = role.person.roles.filter(
        subject_content_type=role.subject_content_type,
        subject_object_id=role.subject_object_id,
        source=role.source,
        metadata__has_key=_ADDRESS,
    )
    other = others.exclude(pk=role.pk).order_by("-updated_at").first()
    return {_ADDRESS: other.metadata[_ADDRESS]} if other else {}


def _save_person_address(role, item: dict) -> bool:
    person = role.person
    incoming = _person_address(item)
    if not incoming:
        return False
    if (role.metadata or {}).get(_ADDRESS) == incoming:
        # Nothing new: an address corrected by hand stays.
        return False
    role.metadata = {**(role.metadata or {}), _ADDRESS: incoming}
    role.save(update_fields=["metadata", "updated_at"])
    current = (
        person.addresses.select_for_update(of=("self",))
        .filter(organization=role.subject_object_id, valid_to__isnull=True)
        .order_by("-created_at")
        .first()
    )
    if current and _address_items(current.address) == _address_items(incoming):
        return False
    today = date.today()
    if current and current.valid_from and current.valid_from >= today:
        current.address = incoming
        current.source = role.source
        current.save(update_fields=["address", "source", "updated_at"])
        return True
    if current:
        current.valid_to = today - timedelta(days=1)
        current.save(update_fields=["valid_to", "updated_at"])
    address = OrganizationAtlasAddress(
        organization=role.organization,
        source=role.source,
        country_code=role.country_code,
        address=incoming,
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


def _imported_roles(organization, source: str, kind: str):
    """Return what a provider gave before: an officer may be a mere member, once translated."""
    roles = OrganizationAtlasPartyRole.objects.of_people().filter(subject_object_id=organization.pk, source=source)
    owners = Q(role__code=BENEFICIAL_OWNER)
    return roles.filter(owners if kind == "owner" else ~owners)


def _existing_role(organization, source: str, kind: str, reference: str, identity: dict, values: dict):
    """Return the stored role that a row describes again: same holder, same title, periods in common."""
    roles = _imported_roles(organization, source, kind)
    if reference:
        roles = roles.filter(metadata__reference=reference)
    described = OrganizationAtlasPerson(**identity)
    siren = str(values["metadata"].get("represented_siren") or "")
    title = values["title"].casefold()
    # Compare with what the provider gave before, whatever was corrected by hand since.
    titles = {
        role: {str(imported_values(role).get("title", role.title)).casefold(), role.title.casefold()} for role in roles
    }
    for role in sorted(roles, key=lambda role: (title not in titles[role], role.pk)):
        if titles[role].isdisjoint({"", title}) or not _periods_meet(role, values):
            continue
        if reference:
            return role
        known = _imported_person(role)
        if any(getattr(known, name) != identity[name] for name in ("first_name", "last_name", "denomination")):
            continue
        known_siren = (role.metadata or {}).get("represented_siren")
        if known_siren and siren and known_siren != siren:
            continue
        if not contradictions(known, described):
            return role
    return None


def _imported_holder(role) -> dict:
    return (role.metadata or {}).get(_HOLDER) or {}


def _imported_person(role) -> OrganizationAtlasPerson:
    """Return the holder of a role as the provider last described it."""
    known = _imported_holder(role)
    names = ("person_kind", "denomination", "first_name", "last_name", "birth_date_precision")
    values = {name: known.get(name, getattr(role.person, name)) for name in names}
    return OrganizationAtlasPerson(birth_date=known.get("birth_date", role.person.birth_date) or None, **values)


def _periods_meet(role, values: dict) -> bool:
    known = imported_values(role)
    first, last = (_as_date(known.get(name, getattr(role, name))) for name in ("valid_from", "valid_to"))
    starts, ends = values["valid_from"], values["valid_to"]
    return not (last and starts and last < starts) and not (first and ends and ends < first)


def _known_holder(organization, source: str, kind: str, reference: str):
    """Return the person that a register already names by this reference in the organization."""
    if not reference:
        return None
    # A register numbers its officers and its beneficial owners apart.
    roles = _imported_roles(organization, source, kind).filter(metadata__reference=reference)
    role = roles.order_by("pk").first()
    if role is None:
        return None
    return OrganizationAtlasPerson.objects.filter(pk=_imported_holder(role).get("id", role.party_object_id)).first()


def _recorded_birth(item: dict) -> str:
    return _as_recorded(item.get("birth_date"), item, lambda key: key == "dateDeNaissance")


def _role_dates(item: dict) -> dict:
    """Return the dates of a role, with their precision."""
    start = _partial_date(
        _as_recorded(
            item.get("valid_from") or item.get("date"), item, lambda key: key.startswith(("dateEffet", "dateDebut"))
        )
    )
    end = _partial_date(
        _as_recorded(item.get("valid_to"), item, lambda key: key.startswith(("dateFin", "dateDesactivation")))
    )
    start_precision, end_precision = (
        "" if limit.precision in {"day", "unknown"} else str(limit.precision) for limit in (start, end)
    )
    return {
        "valid_from": start.earliest,
        "valid_from_precision": start_precision,
        "valid_from_latest": start.latest if start_precision else None,
        "valid_to": end.latest,
        "valid_to_precision": end_precision,
        "valid_to_earliest": end.earliest if end_precision else None,
    }


def _as_recorded(value, item: dict, is_date_key) -> str:
    """Return a date as the register wrote it: a provider may complete a month with its first day."""
    text = str(value or "").strip()
    for raw in _raw_dates(item.get("metadata"), is_date_key):
        if raw and text in (f"{raw}-01", f"{raw}-01-01"):
            return raw
    return text


def _raw_dates(value, is_date_key):
    if isinstance(value, list):
        for item in value:
            yield from _raw_dates(item, is_date_key)
    elif isinstance(value, dict):
        for key, item in value.items():
            if is_date_key(str(key)) and not isinstance(item, (dict, list)):
                yield str(item or "").strip()
            else:
                yield from _raw_dates(item, is_date_key)


def _partial_date(value) -> PartialDate:
    try:
        return PartialDate.parse(str(value or "")[:10])
    except ValueError:
        return PartialDate.unknown()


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
