import re
from datetime import date
from pathlib import PurePosixPath
from typing import Any, cast
from urllib.parse import unquote, urlparse

from providerkit.helpers import call_providers, get_providers

from .providers import OrganizationAtlasProvider

ADD_FIELDS = {
    "geo_data": {
        "label": "Data source",
        "description": "Data source",
        "format": "str",
    },
}


def get_organizationatlas_providers(*args: Any, **kwargs: Any) -> dict[str, Any] | str:
    """Get organizationatlas providers."""
    lib_name = kwargs.pop("lib_name", "organizationatlas")
    return cast("dict[str, Any] | str", get_providers(*args, lib_name=lib_name, add_fields=ADD_FIELDS, **kwargs))


def get_organizationatlas_provider(
    attribute_search: dict[str, Any], *args: Any, **kwargs: Any
) -> OrganizationAtlasProvider:
    """Get a single organizationatlas provider by attribute search."""
    lib_name = kwargs.pop("lib_name", "organizationatlas")
    providers = get_providers(
        *args, attribute_search=attribute_search, format="python", lib_name=lib_name, add_fields=ADD_FIELDS, **kwargs
    )
    if not providers:
        raise ValueError("No providers found")
    if len(providers) > 1:
        raise ValueError(f"Expected 1 provider, got {len(providers)}")
    return cast("OrganizationAtlasProvider", providers[0])


def _make_provider_call(command: str, arg_name: str):
    def _fn(*args: Any, **kwargs: Any) -> Any:
        if args:
            value, rest = args[0], args[1:]
        else:
            value = kwargs.pop(arg_name)
            rest = ()
        return call_providers(*rest, command=command, lib_name="organizationatlas", **{arg_name: value}, **kwargs)

    _fn.__name__ = command
    _fn.__qualname__ = command
    return _fn


search_organization = _make_provider_call("search_organization", "query")
search_organization_by_reference = _make_provider_call("search_organization_by_reference", "code")
get_organization_documents = _make_provider_call("get_organization_documents", "code")
get_regulated_financial_publications = _make_provider_call("get_regulated_financial_publications", "code")
get_legal_publications = _make_provider_call("get_legal_publications", "code")
get_legal_documents = _make_provider_call("get_legal_documents", "code")
get_accounting_documents = _make_provider_call("get_accounting_documents", "code")
get_administrative_data = _make_provider_call("get_administrative_data", "code")
get_organization_events = _make_provider_call("get_organization_events", "code")
get_organization_officers = _make_provider_call("get_organization_officers", "code")
get_ultimate_beneficial_owners = _make_provider_call("get_ultimate_beneficial_owners", "code")
get_organization_history = _make_provider_call("get_organization_history", "code")
search_person = _make_provider_call("search_person", "query")
search_person_by_reference = _make_provider_call("search_person_by_reference", "code")
get_person_roles = _make_provider_call("get_person_roles", "code")
get_person_data = _make_provider_call("get_person_data", "code")
get_person_identifiers = _make_provider_call("get_person_identifiers", "code")


def call_person_service(provider: Any, service: str, value: str) -> list[dict[str, Any]]:
    """Call one service about a person and return its normalized rows. Raises what the provider raises."""
    provider.call_service(service, value)
    rows = provider.get_service_normalize(service) or []
    return [row for row in ([rows] if isinstance(rows, dict) else rows) if isinstance(row, dict)]


def call_zone_action(service: str, code: str, country_code: str, **kwargs: Any) -> list[dict[str, Any]]:
    """Call a geographic service and return the normalized rows."""
    backend = kwargs.pop("backend", None)
    errors = kwargs.pop("errors", None)
    providers = kwargs.pop("providers", None)
    attribute_search = {"geo_code": country_code}
    attribute_search.update(kwargs.pop("attribute_search", None) or {})
    if providers is None:
        results = call_providers(
            command=service,
            lib_name="organizationatlas",
            code=code,
            attribute_search=attribute_search,
            **kwargs,
        )
    else:
        results = _call_loaded_providers(
            providers,
            service,
            code,
            attribute_search,
            first=bool(kwargs.pop("first", False)),
        )
    rows: list[dict[str, Any]] = []
    for result in results or []:
        _collect_zone_rows(result, service, backend, errors, rows)
    return [_with_filename_dates(row) for row in rows]


def _collect_zone_rows(
    result: Any,
    service: str,
    backend: Any,
    errors: Any,
    rows: list[dict[str, Any]],
) -> None:
    if backend and result.get("name") != backend:
        return
    if not isinstance(result, dict):
        return
    if result.get("error"):
        _remember_zone_action_error(result, service, errors)
        return
    provider = result.get("provider")
    if provider is None:
        return
    _append_normalized_rows(provider.get_service_normalize(service), result, service, errors, rows)


def _append_normalized_rows(
    normalized: Any,
    result: dict[str, Any],
    service: str,
    errors: Any,
    rows: list[dict[str, Any]],
) -> None:
    if isinstance(normalized, dict):
        if normalized.get("error"):
            _remember_zone_action_error({**result, "error": normalized["error"]}, service, errors)
            return
        rows.append(normalized)
        return
    if isinstance(normalized, list):
        rows.extend(item for item in normalized if isinstance(item, dict))


def _call_loaded_providers(
    providers: list[Any],
    service: str,
    code: str,
    attribute_search: dict[str, Any],
    first: bool,
) -> list[dict[str, Any]]:
    country_code = str(attribute_search.get("geo_code") or "").lower()
    results: list[dict[str, Any]] = []
    for provider in providers:
        geo_code = str(getattr(provider, "geo_code", "") or "").lower()
        if country_code and country_code not in geo_code:
            continue
        result: dict[str, Any] = {"name": getattr(provider, "name", ""), "provider": provider}
        try:
            result["result"] = provider.call_service(service, code=code, attribute_search=attribute_search)
        except Exception as exc:
            result["error"] = str(exc)
            results.append(result)
            continue
        results.append(result)
        if first:
            return results
    return results


_MONTHS = {
    "janvier": 1,
    "janv": 1,
    "january": 1,
    "jan": 1,
    "fevrier": 2,
    "février": 2,
    "fev": 2,
    "fév": 2,
    "february": 2,
    "feb": 2,
    "mars": 3,
    "march": 3,
    "mar": 3,
    "avril": 4,
    "avr": 4,
    "april": 4,
    "apr": 4,
    "mai": 5,
    "may": 5,
    "juin": 6,
    "june": 6,
    "jun": 6,
    "juillet": 7,
    "juil": 7,
    "july": 7,
    "jul": 7,
    "aout": 8,
    "août": 8,
    "august": 8,
    "aug": 8,
    "septembre": 9,
    "sept": 9,
    "sep": 9,
    "octobre": 10,
    "oct": 10,
    "october": 10,
    "novembre": 11,
    "nov": 11,
    "november": 11,
    "decembre": 12,
    "décembre": 12,
    "dec": 12,
    "déc": 12,
    "december": 12,
}
_YMD = re.compile(r"(?<!\d)(?P<year>(?:19|20)\d{2})[-_./](?P<month>\d{1,2})[-_./](?P<day>\d{1,2})(?!\d)")
_DMY = re.compile(r"(?<!\d)(?P<day>\d{1,2})[-_./](?P<month>\d{1,2})[-_./](?P<year>(?:19|20)\d{2})(?!\d)")
_COMPACT_YMD = re.compile(r"(?<!\d)(?P<year>(?:19|20)\d{2})(?P<month>\d{2})(?P<day>\d{2})")
_COMPACT_DMY = re.compile(r"(?<!\d)(?P<day>\d{2})(?P<month>\d{2})(?P<year>(?:19|20)\d{2})(?!\d)")
_TEXT_DATE = re.compile(
    r"(?<!\d)(?P<day>\d{1,2})(?:er)?[\s._-]+(?P<month>[^\W\d_]+)\.?[\s._-]+(?P<year>(?:19|20)\d{2})(?!\d)",
    re.IGNORECASE,
)
_YEAR = re.compile(r"(?<![A-Za-z0-9])(?P<year>(?:19|20)\d{2})(?![A-Za-z0-9])")


def date_from_name(name: Any) -> str | None:
    """Return an ISO date found in a document name, or None."""
    text = _document_name(name)
    if not text:
        return None
    found = _named_dates(text)
    if not found:
        found = _year_dates(text)
    if not found:
        return None
    found.sort()
    return found[0][2].isoformat()


def _named_dates(text: str) -> list[tuple[int, int, date]]:
    found: list[tuple[int, int, date]] = []
    for pattern in (_YMD, _DMY, _TEXT_DATE):
        _collect_pattern_dates(pattern, text, found)
    for match in _COMPACT_YMD.finditer(text):
        if match.end() < len(text) and text[match.end()].isdigit() and match.start() != 0:
            continue
        _append_parsed_date(match, found)
    for match in _COMPACT_DMY.finditer(text):
        _append_parsed_date(match, found)
    return found


def _collect_pattern_dates(pattern: re.Pattern[str], text: str, found: list[tuple[int, int, date]]) -> None:
    for match in pattern.finditer(text):
        _append_parsed_date(match, found)


def _append_parsed_date(match: re.Match[str], found: list[tuple[int, int, date]]) -> None:
    parsed = _matched_date(match)
    if parsed is not None:
        found.append((match.start(), 0, parsed))


def _year_dates(text: str) -> list[tuple[int, int, date]]:
    return [(match.start(), 1, date(int(match.group("year")), 1, 1)) for match in _YEAR.finditer(text)]


def _document_name(name: Any) -> str:
    text = unquote(str(name or "")).strip()
    if not text:
        return ""
    path = urlparse(text).path or text
    filename = PurePosixPath(path.replace("\\", "/")).name
    stem = filename.rsplit(".", 1)[0] if "." in filename else filename
    return stem


def _matched_date(match: re.Match[str]) -> date | None:
    month = match.group("month")
    if month.isdigit():
        month_number = int(month)
    else:
        named_month = _MONTHS.get(month.casefold())
        if named_month is None:
            return None
        month_number = named_month
    try:
        return date(int(match.group("year")), month_number, int(match.group("day")))
    except ValueError:
        return None


def _with_filename_dates(row: dict[str, Any]) -> dict[str, Any]:
    if row.get("date") and row.get("valid_from"):
        return row
    found = (
        date_from_name(row.get("filename"))
        or date_from_name(row.get("title"))
        or date_from_name(_metadata_name(row.get("metadata")))
    )
    if not found:
        return row
    filled = dict(row)
    if not filled.get("date"):
        filled["date"] = found
    if not filled.get("valid_from"):
        filled["valid_from"] = found
    return filled


def _metadata_name(metadata: Any) -> Any:
    if not isinstance(metadata, dict):
        return None
    return metadata.get("filename") or metadata.get("nomDocument")


def _remember_zone_action_error(result: dict[str, Any], service: str, errors: list[str] | None) -> None:
    if errors is None:
        return
    provider = result.get("provider")
    checker = getattr(provider, "is_service_implemented", None)
    if callable(checker) and not checker(service):
        return
    error = str(result.get("error") or "").strip()
    if not error:
        return
    label = getattr(provider, "display_name", None) or result.get("name") or ""
    errors.append(f"{label}: {error}" if label else error)
