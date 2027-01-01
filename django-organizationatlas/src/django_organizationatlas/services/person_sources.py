"""Find persons in the sources, and keep what each source says of them.

Nothing here is needed to use persons: a provider only fills the tables that the admin also fills.
Every source keeps its own record of a person. A code in common links the records.
"""

import logging
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date
from itertools import islice
from typing import Any

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext as _
from django_providerkit.models import ApiSource
from organizationatlas.helpers import call_person_service, get_organizationatlas_providers
from organizationatlas.providers import PERSON_SERVICES

from ..country_codes import GLOBAL_COUNTRY_CODE
from ..managers.data import normalize_code
from ..managers.organization import FRENCH_CODES, french_code
from ..managers.reference import IDENTIFIER_CATEGORY
from ..models import (
    OrganizationAtlasDataType,
    OrganizationAtlasOrganization,
    OrganizationAtlasPartyRole,
    OrganizationAtlasPerson,
    OrganizationAtlasPersonData,
    OrganizationAtlasReference,
    OrganizationAtlasReferenceCategory,
)
from ..models.person import GENDER_CATEGORIES
from ..partial_dates import DatePrecision, PartialDate
from ..reference_codes import normalize_reference_code
from .imports import apply_fields, imported_metadata, imported_values
from .organization_matches import add_organization_code
from .role_variants import RoleTranslator, follow_translation
from .person_matches import match_person, person_codes

logger = logging.getLogger(__name__)

_SEARCH, _BY_REFERENCE = "search_person", "search_person_by_reference"
_ROLES, _DATA, _IDENTIFIERS = "get_person_roles", "get_person_data", "get_person_identifiers"
_ROLE_DETAILS = ("role_code", "body_type", "took_office_on", "end_reason", "organization_choices")
# Organization that the source gave with a role, when it gave one.
_SUBJECT = "imported_subject"
_MISSING_SINCE = "not_given_since"
_COUNTRY = re.compile(r"[A-Z]{2}")
# How many persons are read before they are stored.
_GROUP = 25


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
    #: Services that did not answer: what they say is worth asking again. They are in ``errors`` too.
    unanswered: list[str] = field(default_factory=list)

    def add(self, other: "PersonImport") -> None:
        self.person = self.person or other.person
        self.created += other.created
        self.updated += other.updated
        self.to_complete += other.to_complete
        self.errors += other.errors
        self.unanswered += other.unanswered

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
        raise UnknownPerson(_("%(source)s is not a source of persons.") % {"source": source})
    result = _import_from(providers[source], code)
    if follow:
        assert result.person is not None
        _follow(result, providers, result.person, {(source, normalize_code(result.person.code))})
    return result


def import_persons(source: str, codes: Iterable[str]) -> Iterator[tuple[str, PersonImport | Exception]]:
    """Store many persons of a source, and give each one as soon as it is stored.

    This is ``import_person`` without the other sources, for each code. A source that can describe
    several persons in one answer is asked far less often. An error is given in the place of the
    import, and the others go on: stop reading to give up.
    """
    provider = person_providers(_BY_REFERENCE).get(source)
    if provider is None:
        raise UnknownPerson(_("%(source)s is not a source of persons.") % {"source": source})
    read_ahead = getattr(provider, "read_ahead", None)
    remaining = iter(codes)
    while group := list(islice(remaining, _GROUP)):
        if read_ahead:
            try:
                read_ahead(group)
            except Exception:
                # Each code is then asked by itself, and says what is wrong.
                logger.warning("%s could not be asked about several persons.", source, exc_info=True)
        for code in group:
            try:
                found: PersonImport | Exception = _import_from(provider, code)
            except Exception as exc:
                found = exc
            yield code, found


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
                if not isinstance(exc, UnknownPerson):
                    result.unanswered.append(_BY_REFERENCE)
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
        raise UnknownPerson(_("%(code)s is unknown.") % {"code": code})
    # Everything is read before anything is stored: no lock is held while a source answers.
    found: dict[str, list[dict] | None] = {}
    for service in (_ROLES, _DATA, _IDENTIFIERS):
        found[service] = None
        if provider.is_service_implemented(service):
            try:
                found[service] = call_person_service(provider, service, code)
            except Exception as exc:
                _note(result.errors, provider, exc)
                result.unanswered.append(service)
    with transaction.atomic():
        writer = _Writer(provider.name, result, rows[0])
        writer.save_roles(found[_ROLES])
        writer.save_data(found[_DATA])
        writer.save_identifiers(found[_IDENTIFIERS])
        match_person(writer.person)
    return result


def _text(value) -> str:
    return "" if value is None else str(value).strip()


def given_date(value, precision) -> PartialDate:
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
    start = given_date(item.get("valid_from"), item.get("valid_from_precision"))
    end = given_date(item.get("valid_to"), item.get("valid_to_precision"))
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


class _Writer:
    """Stores what one source says of one person."""

    def __init__(self, source: str, result: PersonImport, item: dict) -> None:
        self.source = source
        self.result = result
        self.country = _country(item)
        self.organizations: dict[str, OrganizationAtlasOrganization] = {}
        self.translator = RoleTranslator()
        self.person = result.person = self._save_person(item)

    def _save_person(self, item: dict) -> OrganizationAtlasPerson:
        first, last, usual = (_text(item.get(name)) for name in ("first_name", "last_name", "usual_name"))
        birth, death = (
            given_date(item.get(name), item.get(f"{name}_precision")) for name in ("birth_date", "death_date")
        )
        values: dict[str, Any] = {
            "first_name": first[:150],
            "last_name": last[:150],
            "usual_name": "" if usual == f"{first} {last}".strip() else usual[:300],
            "gender": self._gender(_text(item.get("gender"))),
        }
        for name, day in (("birth_date", birth), ("death_date", death)):
            values[name], values[f"{name}_precision"] = day.earliest, _stored_precision(day)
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
            omitted = {
                name for name in ("first_name", "last_name", "usual_name", "gender") if not _text(item.get(name))
            }
            # A date that cannot be read says nothing either.
            omitted |= {name for name in ("birth_date", "death_date") if values[name] is None}
            metadata |= self._keep_omitted(person, values, omitted)
            self.result._count(False, apply_fields(person, {**values, "metadata": metadata}))
        return person

    @staticmethod
    def _keep_omitted(person, values: dict[str, Any], omitted: set[str]) -> dict:
        """Repeat what the source gave before and leaves out now, and return since when it does."""
        known, since = imported_values(person), person.metadata.get(_MISSING_SINCE) or {}
        kept = {name for name in omitted if known.get(name)}
        for name in kept:
            values[name] = known[name]
            if name == "gender":
                values[name] = OrganizationAtlasReference.objects.filter(pk=known[name]).first()
            elif f"{name}_precision" in values:
                values[name] = date.fromisoformat(known[name])
                values[f"{name}_precision"] = known.get(f"{name}_precision", "")
        if not kept and not since:
            return {}
        today = timezone.localdate().isoformat()
        return {_MISSING_SINCE: {name: since.get(name, today) for name in sorted(kept)}}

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
        given = set()
        for item in items:
            reference = _text(item.get("reference"))
            if not reference:
                continue
            given.add(reference)
            organization = self._organization(item)
            role = known.get(reference)
            try:
                with transaction.atomic():
                    if role is None:
                        self._create_role(organization, item)
                        self.result._count(True, True)
                    else:
                        self.result._count(False, self._update_role(role, organization, item))
            except IntegrityError:
                # Only one open role can have this title there.
                where = organization.denomination if organization else "?"
                self.result.errors.append(
                    f"{self.source}: {where}, {_text(item.get('title'))}: given twice without an end"
                )
        self._mark_missing(known, given)
        self.result.to_complete += self.person.roles.filter(source=self.source, subject_object_id__isnull=True).count()

    def _create_role(self, organization, item: dict) -> None:
        values = self._role_values(item)
        role = OrganizationAtlasPartyRole(
            source=self.source,
            country_code=self.country,
            metadata=imported_metadata(values, _role_metadata(item)),
            **values,
        )
        if organization is not None:
            role.metadata[_SUBJECT] = organization.pk
        role.subject, role.party = organization, self.person
        role.save()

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
                self._identify(organization, {self.source: code, **(item.get("organization_identifiers") or {})})
            elif organization.source == self.source:
                self.result._count(False, apply_fields(organization, {**values, "metadata": _filled_body(item)}))
                self._identify(organization, item.get("organization_identifiers") or {})
            self.organizations[code] = organization
        return self.organizations[code]

    def _identify(self, organization, codes: dict) -> None:
        for scheme, value in codes.items():
            add_organization_code(organization, scheme, _text(value), source=self.source, country_code=self.country)

    def _known_organization(self, code: str) -> OrganizationAtlasOrganization | None:
        """Return the record of this source, or the one that a French register identifies by the same code."""
        records = OrganizationAtlasOrganization.objects.filter(source=self.source, is_duplicate=False)
        known = records.with_code(self.source, code).order_by("pk").first()
        if known is None and self.country == "FR" and any(french_code(scheme, code) for scheme in FRENCH_CODES):
            known = self._with_main_code(code).first()
        return known

    def _with_main_code(self, code: str):
        return OrganizationAtlasOrganization.objects.filter(country_code=self.country, code=code, is_duplicate=False)

    def _role_values(self, item: dict) -> dict:
        title = _text(item.get("title"))[:255]
        return {
            "role": self.translator.find(self.source, _text(item.get("role_code")), title, _text(item.get("role"))),
            "title": title,
            "is_main": item.get("is_main") is not False,
            **_period(item),
        }

    def _update_role(self, role, organization, item: dict) -> bool:
        given_again = _give_again(role)
        values = self._role_values(item)
        if role.metadata.get("role_code") == item.get("role_code"):
            # The source says the same thing as before, and it is now understood in another way.
            translated, values["role"] = follow_translation(role, values["role"])
            given_again |= translated
        changed = given_again | apply_fields(role, {**values, "metadata": _role_metadata(item)})
        fields = []
        if organization is not None and role.metadata.get(_SUBJECT) != organization.pk:
            # The source now names another organization.
            role.subject = organization
            role.metadata[_SUBJECT] = organization.pk
            fields += ["subject_content_type", "subject_object_id", "metadata"]
        if fields:
            role.save(update_fields=[*fields, "updated_at"])
        return changed or bool(fields)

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
        # Upper and lower case do not tell two codes apart: the data of a person refuse such a pair.
        return (scheme, code.lower()) in {(known, value.lower()) for known, value in person_codes(self.person)}

    @staticmethod
    def _data_type(name: str, category) -> OrganizationAtlasDataType:
        types = OrganizationAtlasDataType.objects
        return types.filter(data_type=name, category=category).first() or types.for_key(name, category=category)


def _role_metadata(item: dict) -> dict:
    metadata = _details(item, ("reference", *_ROLE_DETAILS))
    return {**metadata, "suggested_role": item["role"]} if item.get("role") else metadata
