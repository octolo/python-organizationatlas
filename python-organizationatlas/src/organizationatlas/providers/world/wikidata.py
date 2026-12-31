"""Persons described by Wikidata, a free database that anyone can edit."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Any

from providerkit.api import ApiError, DescriptionError

from .. import OrganizationAtlasProvider
from .._http import ask
from .._networks import NETWORKS, account
from . import _wikidata_queries as queries

_ITEM = re.compile(r"Q[1-9]\d*")
_PROPERTY = re.compile(r"P\d+")
_SPARQL = "https://query.wikidata.org/sparql"
_ITEM_URL = "https://www.wikidata.org/wiki/{}"
# Precisions of Wikidata, from the century to the day. Longer periods are left out.
_PRECISIONS = {"7": "century", "8": "decade", "9": "year", "10": "month", "11": "day"}
_GENDERS = {"Q6581097": "male", "Q2449503": "male", "Q6581072": "female", "Q1052281": "female", "Q48270": "non_binary"}
# The most specific role first: a president of an assembly is also one of its members.
_ROLES = (
    "head_of_government",
    "monarch",
    "regent",
    "head_of_state",
    "mayor",
    "minister",
    "chair",
    "chief_executive",
    "member_of_parliament",
    "member",
    "student",
)
# These say what the organization is, not what the person does there.
_UNTITLED = {"party", "membership"}
#: Registers known by a name rather than by the number of their Wikidata property.
IDENTIFIER_TYPES = {
    "P213": "isni",
    "P214": "viaf",
    "P227": "gnd",
    "P244": "lcnaf",
    "P268": "bnf",
    "P269": "idref",
    "P345": "imdb",
    "P496": "orcid",
    "P1045": "sycomore",
    "P1808": "senat",
    "P4123": "assemblee_nationale",
    "P4703": "hatvp",
}


# How many persons to ask about at once: with more, the service may run out of time.
_TOGETHER = 25
# More lines than this for one person means that something is wrong.
_MOST_LINES = 5000


class WikidataProvider(OrganizationAtlasProvider):
    name = "wikidata"
    display_name = "Wikidata"
    description = "Free database that anyone can edit"
    documentation_url = "https://www.wikidata.org/wiki/Wikidata:SPARQL_query_service"
    site_url = "https://www.wikidata.org"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._ahead: dict[tuple[str, str], list[dict[str, str]]] = {}

    def read_ahead(self, codes: Iterable[str]) -> None:
        """Ask about several persons at once. The next call of each service for them then asks nothing.

        Persons that could not be read this way are asked one by one, as usual.
        """
        self._ahead.clear()
        items = list(dict.fromkeys(_item(code) for code in codes))
        for start in range(0, len(items), _TOGETHER):
            group = items[start : start + _TOGETHER]
            for query in (queries.PERSON, queries.ROLES, queries.DATA, queries.IDENTIFIERS):
                try:
                    found = _ask_about(group, query)
                except ApiError:
                    continue
                self._ahead.update({(query, item): rows for item, rows in found.items()})

    def _about(self, code: str, query: str) -> list[dict[str, str]]:
        item = _item(code)
        rows = self._ahead.pop((query, item), None)
        return _ask_about([item], query)[item] if rows is None else rows

    def get_normalize_country_code(self, data: dict[str, Any]) -> str:
        # A person of the world has no country of its own here.
        return ""

    def search_person(self, query: str, raw: bool = False, **kwargs: Any) -> list[dict[str, Any]]:
        # The words cannot change the question that they are written in.
        words = " ".join(str(query or "").replace("\\", " ").replace('"', " ").split())
        return _persons(_lines(queries.SEARCH.replace("QUERY", words)))

    def search_person_by_reference(self, code: str, raw: bool = False, **kwargs: Any) -> list[dict[str, Any]]:
        return _persons(self._about(code, queries.PERSON))

    def get_person_roles(self, code: str, raw: bool = False, **kwargs: Any) -> list[dict[str, Any]]:
        return [_role(record) for record in _grouped(self._about(code, queries.ROLES), "reference")]

    def get_person_data(self, code: str, raw: bool = False, **kwargs: Any) -> list[dict[str, Any]]:
        return _data(self._about(code, queries.DATA))

    def get_person_identifiers(self, code: str, raw: bool = False, **kwargs: Any) -> list[dict[str, Any]]:
        return _identifiers(self._about(code, queries.IDENTIFIERS))


def _item(code: str) -> str:
    item = str(code or "").strip().upper()
    if not _ITEM.fullmatch(item):
        raise DescriptionError("code", "needs a code such as Q42.")
    return item


def _ask_about(items: list[str], query: str) -> dict[str, list[dict[str, str]]]:
    """Return the lines about each person."""
    limit = _MOST_LINES * len(items)
    lines = _lines(query.replace("ITEMS", " ".join(f"wd:{item}" for item in items)) + f"LIMIT {limit}")
    if len(lines) >= limit:
        raise ApiError("Wikidata gave too many lines.")
    found: dict[str, list[dict[str, str]]] = {item: [] for item in items}
    for line in lines:
        # An address such as http://www.wikidata.org/entity/Q42.
        found[line.pop("item").rpartition("/")[2]].append(line)
    return found


def _lines(query: str) -> list[dict[str, str]]:
    """Return the lines of an answer. A value that is not known is not there."""
    # In one line, the address stays short.
    content = ask(_SPARQL, {"query": " ".join(query.split())}, accept="application/sparql-results+json")
    try:
        lines = json.loads(content)["results"]["bindings"]
    except (ValueError, KeyError, TypeError):
        raise ApiError("Wikidata did not give a readable answer.") from None
    return [{name: cell["value"].strip() for name, cell in line.items()} for line in lines]


def _grouped(rows: list[dict[str, str]], key: str) -> list[dict[str, list[str]]]:
    """Gather the lines of one record: the query gives one for each combination of values."""
    found: dict[str, dict[str, list[str]]] = {}
    for row in rows:
        record = found.setdefault(row[key], {})
        for name, value in row.items():
            values = record.setdefault(name, [])
            if value and value not in values:
                values.append(value)
    return list(found.values())


def _first(record: dict[str, list[str]], name: str) -> str | None:
    return next(iter(record.get(name) or []), None)


def _date(record: dict[str, list[str]], name: str) -> dict[str, str | None]:
    """Return a date as text with its precision, or nothing when the calendar of Python cannot hold it."""
    value, precision = _first(record, name), _PRECISIONS.get(_first(record, f"{name}_precision") or "")
    if not precision or not re.match(r"\d{4}-\d\d-\d\d", value or "") or (value or "").startswith("0000"):
        return {name: None, f"{name}_precision": None}
    return {name: (value or "")[:10], f"{name}_precision": precision}


def _period(record: dict[str, list[str]]) -> dict[str, str | None]:
    period = {**_date(record, "valid_from"), **_date(record, "valid_to")}
    if period["valid_to"] is None and _first(record, "ended"):
        period["valid_to_precision"] = "unknown"
    return period


def _persons(rows: list[dict[str, str]]) -> list[dict[str, Any]]:
    persons = []
    for record in _grouped(rows, "reference"):
        reference = _first(record, "reference") or ""
        name = _first(record, "usual_name")
        persons.append(
            {
                "reference": reference,
                # Without a name in these languages, Wikidata repeats the code.
                "usual_name": "" if name == reference else name,
                "description": _first(record, "description"),
                "gender": _GENDERS.get(_first(record, "gender") or ""),
                "birth_place": _first(record, "birth_place"),
                **_date(record, "birth_date"),
                **_date(record, "death_date"),
                "url": _ITEM_URL.format(reference),
            }
        )
    return persons


def _title(record: dict[str, list[str]], body_type: str) -> str | None:
    if body_type == "education":
        # Two studies in one school differ by what was learnt there.
        return ", ".join(record.get("degree", []) + record.get("field_of_study", []))
    return "" if body_type in _UNTITLED else _first(record, "title")


def _role(record: dict[str, list[str]]) -> dict[str, Any]:
    body_type = _first(record, "body_type") or ""
    organizations = list(zip(record.get("organization_code", []), record.get("organization_name", []), strict=False))
    known = {
        "title": _title(record, body_type),
        "role": next((role for role in _ROLES if role in record.get("role", [])), None),
        "body_type": body_type,
        "is_main": body_type not in ("membership", "education"),
    }
    only = organizations[0] if len(organizations) == 1 else (None, None)
    skipped = {"reference", "role_code", "organization_code", "organization_name", "ended", "end_reason", *known}
    skipped |= {"graduated_on", "graduated_on_precision"}
    period = _period(record)
    if not period["valid_to_precision"]:
        graduated = _date(record, "graduated_on")
        period |= {"valid_to": graduated["graduated_on"], "valid_to_precision": graduated["graduated_on_precision"]}
    details = {
        name: ", ".join(values)
        for name, values in record.items()
        if values and name not in skipped and not name.startswith("valid_")
    }
    return {
        **known,
        "reference": _first(record, "reference"),
        "role_code": _first(record, "role_code"),
        "organization_code": only[0],
        "organization_name": only[1],
        "organization_choices": [{"code": code, "name": name} for code, name in organizations] if not only[0] else [],
        "end_reason": _first(record, "end_reason"),
        **period,
        "metadata": details,
    }


def _data(rows: list[dict[str, str]]) -> list[dict[str, Any]]:
    found = []
    for record in _grouped(rows, "reference"):
        name, value, url = _first(record, "field") or "", _first(record, "value"), None
        if not value:
            continue
        if name in NETWORKS:
            value, url = account(name, value)
        found.append(
            {
                "field": name,
                "value": re.sub("^http://commons", "https://commons", value),
                "value_code": _first(record, "value_code"),
                "url": url,
                **_period(record),
                "metadata": {"reference": _first(record, "reference")},
            }
        )
    return found


def _own_code(number: str, code: str) -> str:
    """Return a code as its register writes it. For a senator Wikidata has ``name_first04033b``."""
    senator = re.search(r"([0-9a-z]{6})(\.html)?$", code) if number == "P1808" else None
    return senator[1].upper() if senator else code


def _identifiers(rows: list[dict[str, str]]) -> list[dict[str, Any]]:
    found: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        number, code = row["identifier_type"], row["code"]
        formatter = row.get("formatter") or ""
        found.setdefault(
            (number, code),
            {
                "identifier_type": IDENTIFIER_TYPES.get(number, f"wikidata_{number.lower()}"),
                "code": _own_code(number, code),
                "label": row.get("label"),
                "url": formatter.replace("$1", code) if formatter.startswith("http") else None,
                "metadata": {"wikidata_property": number} if _PROPERTY.fullmatch(number) else {},
            },
        )
    return list(found.values())
