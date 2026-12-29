"""Find persons in the sources, and keep what each source says of them.

Nothing here is needed to use persons: a provider only fills the tables that the admin also fills.
Every source keeps its own record of a person. A code in common links the records.
"""

import re
from dataclasses import dataclass, field
from typing import Any

from django.db import transaction
from django.utils import timezone
from django_providerkit.models import ApiSource
from organizationatlas.helpers import call_person_service, get_organizationatlas_providers
from organizationatlas.providers import PERSON_SERVICES

from ..country_codes import GLOBAL_COUNTRY_CODE
from ..managers.data import normalize_code
from ..managers.organization import FRENCH_CODES, french_code
from ..managers.party_role import OFFICER, party_role
from ..managers.reference import IDENTIFIER_CATEGORY
from ..models import (
    OrganizationAtlasDataType,
    OrganizationAtlasOffice,
    OrganizationAtlasOrganization,
    OrganizationAtlasPartyRole,
    OrganizationAtlasPerson,
    OrganizationAtlasPersonData,
    OrganizationAtlasReference,
    OrganizationAtlasReferenceCategory,
    OrganizationAtlasRoleDraft,
)
from ..models.person import GENDER_CATEGORIES
from ..partial_dates import DatePrecision, PartialDate
from ..reference_codes import normalize_reference_code
from .imports import IMPORTED, apply_fields, imported_metadata, imported_values
from .organization_matches import add_organization_code
from .person_matches import match_person, person_codes

_SEARCH, _BY_REFERENCE = "search_person", "search_person_by_reference"
_ROLES, _DATA, _IDENTIFIERS = "get_person_roles", "get_person_data", "get_person_identifiers"
_BIRTH_PRECISIONS = {DatePrecision.DAY, DatePrecision.MONTH, DatePrecision.YEAR}
_ROLE_DETAILS = ("role_code", "body_type", "took_office_on", "end_reason")
# Organization that the source gave with a role, when it gave one.
_SUBJECT = "imported_subject"
_MISSING_SINCE = "not_given_since"
_COUNTRY = re.compile(r"[A-Z]{2}")


class UnknownPerson(LookupError):
    """The source does not know this code."""


@dataclass
class PersonImport:
    """What an import has done. ``person`` is the record of the source that was asked for."""

    person: OrganizationAtlasPerson | None = None
    created: int = 0
    updated: int = 0
    to_complete: int = 0
    errors: list[str] = field(default_factory=list)

    def add(self, other: "PersonImport") -> None:
        self.person = self.person or other.person
        self.created += other.created
        self.updated += other.updated
        self.to_complete += other.to_complete
        self.errors += other.errors

    def _count(self, created: bool, changed: bool) -> None:
        self.created += created
        self.updated += changed and not created


def person_providers(service: str = "") -> dict:
    """Return the providers that describe persons by name: those of the library, then the APIs of the project."""
    found: dict[str, Any] = {}
    services = (service,) if service else PERSON_SERVICES
    providers: Any = get_organizationatlas_providers(format="python")
    for provider in providers if isinstance(providers, list) else []:
        if any(provider.is_service_implemented(name) for name in services):
            found[provider.name] = provider
    for api in ApiSource.objects.filter(services__name__in=services).distinct():
        found.setdefault(api.code, api.get_provider())
    return found


def search_persons(query: str, *, source: str = "", errors: list[str] | None = None) -> list[dict]:
    """Return the persons that the sources find by name. Nothing is stored."""
    rows = []
    for name, provider in person_providers(_SEARCH).items():
        if source and name != source:
            continue
        try:
            found = call_person_service(provider, _SEARCH, query)
        except Exception as exc:
            _note(errors, provider, exc)
            continue
        rows += [_from_source(provider, row) for row in found if row.get("reference")]
    return rows


def find_person(source: str, code: str) -> dict | None:
    """Return what a source says of the person that it knows by this code."""
    provider = person_providers(_BY_REFERENCE).get(source)
    rows = call_person_service(provider, _BY_REFERENCE, code) if provider else []
    return _from_source(provider, rows[0]) if rows else None


def import_person(source: str, code: str, *, follow: bool = True) -> PersonImport:
    """Store a person as a source describes it, with its roles, data and identifiers.

    With ``follow``, the other sources that the identifiers lead to are read too.
    A source that fails is reported in ``errors``: the others are still stored.
    """
    providers = person_providers(_BY_REFERENCE)
    if source not in providers:
        raise UnknownPerson(f"{source} is not a source of persons.")
    result = _import_from(providers[source], code)
    if follow:
        assert result.person is not None
        _follow(result, providers, result.person, {(source, normalize_code(result.person.code))})
    return result


def refresh_person(person: OrganizationAtlasPerson) -> PersonImport:
    """Read again every source that knows one of the codes of a person."""
    result = PersonImport()
    _follow(result, person_providers(_BY_REFERENCE), person, set())
    return result


def _follow(result: PersonImport, providers: dict, person, seen: set[tuple[str, str]]) -> None:
    pending = [person]
    while pending:
        person = pending.pop(0)
        codes = set().union(*(person_codes(record) for record in person.records()), person_codes(person))
        for source, code in sorted(codes - seen):
            seen.add((source, code))
            if source not in providers:
                continue
            try:
                found = _import_from(providers[source], code)
            except Exception as exc:
                _note(result.errors, providers[source], exc)
                continue
            result.add(found)
            pending.append(found.person)


def _note(errors: list[str] | None, provider, exc: Exception) -> None:
    if errors is not None:
        errors.append(f"{getattr(provider, 'display_name', '') or provider.name}: {exc}")


def _from_source(provider, row: dict) -> dict:
    return {
        **{name: value for name, value in row.items() if name != "raw"},
        "backend": provider.name,
        "backend_name": getattr(provider, "display_name", "") or provider.name,
    }


def _import_from(provider, code: str) -> PersonImport:
    result = PersonImport()
    rows = call_person_service(provider, _BY_REFERENCE, code)
    if not rows:
        raise UnknownPerson(f"{code} is unknown.")
    # Everything is read before anything is stored: no lock is held while a source answers.
    found: dict[str, list[dict] | None] = {}
    for service in (_ROLES, _DATA, _IDENTIFIERS):
        found[service] = None
        if provider.is_service_implemented(service):
            try:
                found[service] = call_person_service(provider, service, code)
            except Exception as exc:
                _note(result.errors, provider, exc)
    with transaction.atomic():
        writer = _Writer(provider.name, result, rows[0])
        writer.save_roles(found[_ROLES])
        writer.save_data(found[_DATA])
        writer.save_identifiers(found[_IDENTIFIERS])
        match_person(writer.person)
    return result


def _text(value) -> str:
    return "" if value is None else str(value).strip()


def _partial(value, precision) -> PartialDate:
    """Return a date given as text with its precision. A text such as 1970 or 1970-12 is precise enough by itself."""
    text, precision = _text(value)[:10], _text(precision)
    try:
        date = PartialDate.parse(text)
        if precision in ("", DatePrecision.DAY) or date.earliest is None:
            return date
        return PartialDate.of(date.earliest, precision)
    except ValueError:
        return PartialDate.unknown()


def _stored_precision(date: PartialDate) -> str:
    return "" if date.precision in (DatePrecision.DAY, DatePrecision.UNKNOWN) else str(date.precision)


def _period(item: dict) -> dict:
    start = _partial(item.get("valid_from"), item.get("valid_from_precision"))
    end = _partial(item.get("valid_to"), item.get("valid_to_precision"))
    start_precision, end_precision = _stored_precision(start), _stored_precision(end)
    if end.latest is None and _text(item.get("valid_to_precision")) == DatePrecision.UNKNOWN:
        # It has ended, nobody knows when.
        end_precision = str(DatePrecision.UNKNOWN)
    return {
        "valid_from": start.earliest,
        "valid_from_precision": start_precision,
        "valid_from_latest": start.latest if start_precision else None,
        "valid_to": end.latest,
        "valid_to_precision": end_precision,
        "valid_to_earliest": end.earliest if end_precision else None,
    }


def _country(item: dict) -> str:
    country = _text(item.get("country_code")).upper()
    return country if _COUNTRY.fullmatch(country) else ""


def _details(item: dict, names=()) -> dict:
    return {
        **(item.get("metadata") or {}),
        **{name: item[name] for name in names if item.get(name) not in (None, "", [], {})},
    }


def _give_again(record) -> bool:
    if record.metadata.pop(_MISSING_SINCE, None) is None:
        return False
    record.save(update_fields=["metadata", "updated_at"])
    return True


def _filled_body(item: dict) -> dict:
    return {"body_type": item["body_type"]} if item.get("body_type") else {}


def role_reference(office: OrganizationAtlasOffice) -> OrganizationAtlasReference:
    return office.role or party_role(OFFICER)


class _Writer:
    """Stores what one source says of one person."""

    def __init__(self, source: str, result: PersonImport, item: dict) -> None:
        self.source = source
        self.result = result
        self.country = _country(item)
        self.organizations: dict[str, OrganizationAtlasOrganization] = {}
        self.offices: dict[str, OrganizationAtlasOffice] = {}
        self.person = result.person = self._save_person(item)

    def _save_person(self, item: dict) -> OrganizationAtlasPerson:
        first, last, usual = (_text(item.get(name)) for name in ("first_name", "last_name", "usual_name"))
        birth, death = (
            _partial(item.get(name), item.get(f"{name}_precision")) for name in ("birth_date", "death_date")
        )
        values: dict[str, Any] = {
            "first_name": first[:150],
            "last_name": last[:150],
            "usual_name": "" if usual == f"{first} {last}".strip() else usual[:300],
            "gender": self._gender(_text(item.get("gender"))),
        }
        for name, date in (("birth_date", birth), ("death_date", death)):
            known = date.precision in _BIRTH_PRECISIONS
            values[name] = date.earliest if known else None
            values[f"{name}_precision"] = _stored_precision(date) if known else ""
        metadata = _details(item, ("description", "url"))
        code = normalize_code(_text(item.get("reference")))
        person = OrganizationAtlasPerson.objects.filter(source=self.source, code=code).order_by("pk").first()
        if person is None:
            person = OrganizationAtlasPerson.objects.create(
                source=self.source,
                country_code=self.country,
                code=code,
                metadata=imported_metadata(values, metadata),
                **values,
            )
            self.result._count(True, True)
        else:
            self.result._count(False, apply_fields(person, {**values, "metadata": metadata}))
        return person

    @staticmethod
    def _gender(code: str) -> OrganizationAtlasReference | None:
        if not code:
            return None
        reference, _created = OrganizationAtlasReference.objects.get_or_create(
            category=OrganizationAtlasReferenceCategory.for_name(GENDER_CATEGORIES[0], GLOBAL_COUNTRY_CODE),
            code=normalize_reference_code(code),
            defaults={"display_code": code, "source": "organizationatlas"},
        )
        return reference

    # Roles

    def save_roles(self, items: list[dict] | None) -> None:
        if items is None:
            return
        known = {
            role.metadata.get("reference"): role
            for role in OrganizationAtlasPartyRole.objects.filter(person=self.person, source=self.source)
            if role.metadata.get("reference")
        }
        drafts = {draft.reference: draft for draft in self.person.role_drafts.filter(source=self.source)}
        given = set()
        for item in items:
            reference = _text(item.get("reference"))
            if not reference or not _text(item.get("role_code")):
                continue
            given.add(reference)
            role = known.get(reference)
            office = self._office(item)
            organization = self._organization(item)
            if role is not None:
                self.result._count(False, self._update_role(role, office, organization, item))
            elif organization or office.organization:
                created = create_role(
                    self.person, office, organization or office.organization, item, self.result.errors
                )
                if created and organization is not None:
                    created.metadata[_SUBJECT] = organization.pk
                    created.save(update_fields=["metadata", "updated_at"])
                self.result._count(created is not None, False)
            else:
                self._save_draft(drafts.pop(reference, None), office, item)
                continue
            if reference in drafts:
                drafts.pop(reference).delete()
        for draft in drafts.values():
            # The source has taken back what nobody had completed.
            draft.delete()
        self._mark_missing(known, given)

    def _office(self, item: dict) -> OrganizationAtlasOffice:
        code = _text(item.get("role_code"))[:255]
        if code not in self.offices:
            suggested = _text(item.get("role"))
            self.offices[code], _created = OrganizationAtlasOffice.objects.select_related(
                "role", "organization"
            ).get_or_create(
                source=self.source,
                code=code,
                defaults={
                    "title": _text(item.get("title"))[:255],
                    "body_type": _text(item.get("body_type"))[:50],
                    "is_main": item.get("is_main") is not False,
                    "country_code": self.country,
                    "role": party_role(suggested) if suggested else None,
                },
            )
        return self.offices[code]

    def _organization(self, item: dict) -> OrganizationAtlasOrganization | None:
        code, name = _text(item.get("organization_code")), _text(item.get("organization_name"))
        if not code or not name:
            return None
        if code not in self.organizations:
            organization = self._known_organization(code)
            values = {"denomination": name[:255]}
            if organization is None:
                organization = OrganizationAtlasOrganization.objects.create(
                    source=self.source,
                    country_code=self.country,
                    # An organization of another source may hold this code already.
                    code=f"{self.source}:{code}"[:255] if self._with_main_code(code).exists() else code,
                    metadata=imported_metadata(values, _filled_body(item)),
                    **values,
                )
                self.result._count(True, True)
                codes = {self.source: code, **(item.get("organization_identifiers") or {})}
                for scheme, value in codes.items():
                    add_organization_code(
                        organization, scheme, _text(value), source=self.source, country_code=self.country
                    )
            elif organization.source == self.source:
                self.result._count(False, apply_fields(organization, {**values, "metadata": _filled_body(item)}))
            self.organizations[code] = organization
        return self.organizations[code]

    def _known_organization(self, code: str) -> OrganizationAtlasOrganization | None:
        """Return the record of this source, or the one that a French register identifies by the same code."""
        records = OrganizationAtlasOrganization.objects.filter(source=self.source, is_duplicate=False)
        known = records.with_code(self.source, code).order_by("pk").first()
        if known is None and self.country == "FR" and any(french_code(scheme, code) for scheme in FRENCH_CODES):
            known = self._with_main_code(code).first()
        return known

    def _with_main_code(self, code: str):
        return OrganizationAtlasOrganization.objects.filter(country_code=self.country, code=code, is_duplicate=False)

    @staticmethod
    def _update_role(role, office, organization, item: dict) -> bool:
        given_again = _give_again(role)
        values = _role_values(office, item)
        changed = given_again | apply_fields(role, {**values, "metadata": _role_metadata(item)})
        fields = []
        if organization is not None and role.metadata.get(_SUBJECT) != organization.pk:
            # The source now names another organization.
            role.subject = organization
            role.metadata[_SUBJECT] = organization.pk
            fields += ["subject_content_type", "subject_object_id", "metadata"]
        if role.office_id != office.pk:
            role.office = office
            fields.append("office")
        if fields:
            role.save(update_fields=[*fields, "updated_at"])
        return changed or bool(fields)

    def _save_draft(self, draft, office, item: dict) -> None:
        self.result.to_complete += 1
        kept = {name: value for name, value in item.items() if value not in (None, "", [], {}) and name != "raw"}
        if draft is None:
            OrganizationAtlasRoleDraft.objects.create(
                person=self.person,
                office=office,
                reference=_text(item.get("reference"))[:255],
                source=self.source,
                country_code=self.country,
                item=kept,
            )
        elif draft.item != kept or draft.office_id != office.pk:
            draft.item, draft.office = kept, office
            draft.save()

    @staticmethod
    def _mark_missing(known: dict, given: set) -> None:
        """Remember since when the source no longer gives a record. It is never deleted, nor given an end."""
        for reference, record in known.items():
            if reference not in given and _MISSING_SINCE not in record.metadata:
                record.metadata[_MISSING_SINCE] = timezone.localdate().isoformat()
                record.save(update_fields=["metadata", "updated_at"])

    # Data

    def save_data(self, items: list[dict] | None) -> None:
        if items is not None:
            self._save_rows(items, None)

    def save_identifiers(self, items: list[dict] | None) -> None:
        if items is None:
            return
        category = OrganizationAtlasReferenceCategory.for_name(IDENTIFIER_CATEGORY, "")
        rows = [
            {
                **item,
                "field": _text(item.get("identifier_type")).lower(),
                "value": normalize_code(_text(item.get("code"))),
            }
            for item in items
        ]
        self._save_rows(rows, category)

    def _save_rows(self, items: list[dict], category) -> None:
        stored = OrganizationAtlasPersonData.objects.filter(
            object_id=self.person.pk, source=self.source, data_type__category=category, metadata__has_key="trace"
        ).select_related("data_type")
        known = {(row.data_type.data_type, row.metadata["trace"]): row for row in stored}
        given = set()
        for item in items:
            name, value = _text(item.get("field")), _text(item.get("value"))
            # Several values of one kind are told apart by their trace.
            trace = _text((item.get("metadata") or {}).get("reference")) or value
            if not name or not value or (name, trace) in given:
                continue
            given.add((name, trace))
            values = {"value": value, **_period(item)}
            metadata = {**_details(item, ("value_code", "label", "url")), "trace": trace}
            row = known.get((name, trace))
            if row is not None:
                given_again = _give_again(row)
                self.result._count(False, given_again | apply_fields(row, {**values, "metadata": metadata}))
                continue
            if category is not None and self._has_code(name, value):
                continue
            OrganizationAtlasPersonData.objects.create(
                owner=self.person,
                data_type=self._data_type(name, category),
                source=self.source,
                country_code=self.country,
                metadata=imported_metadata(values, metadata),
                **values,
            )
            self.result._count(True, True)
        self._mark_missing(known, given)

    def _has_code(self, scheme: str, code: str) -> bool:
        return (scheme, code) in person_codes(self.person)

    @staticmethod
    def _data_type(name: str, category) -> OrganizationAtlasDataType:
        types = OrganizationAtlasDataType.objects
        return types.filter(data_type=name, category=category).first() or types.for_key(name, category=category)


def _role_values(office: OrganizationAtlasOffice, item: dict) -> dict:
    return {"role": role_reference(office), "title": _text(item.get("title"))[:255], **_period(item)}


def _role_metadata(item: dict) -> dict:
    return _details(item, ("reference", *_ROLE_DETAILS))


def create_role(person, office, organization, item: dict, errors: list[str] | None = None):
    """Create the role that a source describes, or say why it cannot be."""
    values = _role_values(office, item)
    if values["valid_to"] is None:
        same = OrganizationAtlasPartyRole.objects.filter(
            person=person,
            organization=organization,
            role=values["role"],
            title=values["title"],
            source=person.source,
            valid_to__isnull=True,
        )
        if same.exists():
            if errors is not None:
                errors.append(
                    f"{person.source}: {organization.denomination}, {values['title']}: given twice without an end"
                )
            return None
    role = OrganizationAtlasPartyRole(
        source=person.source,
        country_code=person.country_code,
        office=office,
        metadata=imported_metadata(values, _role_metadata(item)),
        **values,
    )
    role.subject, role.party = organization, person
    role.save()
    return role


@transaction.atomic
def complete_role(draft: OrganizationAtlasRoleDraft, organization) -> OrganizationAtlasPartyRole | None:
    """Turn a draft into a role held in the organization that somebody chose."""
    role = create_role(draft.person, draft.office, organization, draft.item)
    if role is not None:
        draft.delete()
        match_person(role.person)
    return role


@transaction.atomic
def apply_office(office: OrganizationAtlasOffice) -> tuple[int, int]:
    """Apply the choices made for an office, and return how many roles were changed and completed.

    A role that somebody corrected by hand stays.
    """
    reference = role_reference(office)
    changed = 0
    for role in office.party_roles.all():
        given = imported_values(role).get("role")
        if str(role.role_id) != given or role.role_id == reference.pk:
            continue
        role.role = reference
        role.metadata = {**role.metadata, IMPORTED: {**imported_values(role), "role": str(reference.pk)}}
        role.save(update_fields=["role", "metadata", "updated_at"])
        changed += 1
    completed = 0
    if office.organization:
        for draft in office.role_drafts.select_related("person", "office"):
            completed += complete_role(draft, office.organization) is not None
    return changed, completed
