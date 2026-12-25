"""Parse BODACC administration lists into officer mandates."""

from __future__ import annotations

import html
import re
from typing import Any

_ROLES = (
    "président du conseil d'administration",
    "président du conseil d’administration",
    "président du comité de direction",
    "président du comité stratégique",
    "vice-président du comité de direction",
    "vice-président du comité stratégique",
    "vice président du comité de direction",
    "directeur général délégué",
    "directeur general delegue",
    "directrice générale déléguée",
    "directrice generale deleguee",
    "directeur général",
    "directeur general",
    "directrice générale",
    "directrice generale",
    "commissaire aux comptes titulaire",
    "commissaire aux comptes suppléant",
    "commissaire aux comptes suppleant",
    "membre du comité stratégique",
    "membre du comité de direction",
    "membre du directoire",
    "président du directoire",
    "présidente du directoire",
    "administrateur",
    "administratrice",
    "président",
    "president",
    "présidente",
    "presidente",
    "gérant",
    "gerant",
    "gérante",
    "gerante",
    "liquidateur",
    "liquidatrice",
    "représentant permanent",
    "representant permanent",
)

_ROLE_ALT = "|".join(re.escape(role) for role in sorted(_ROLES, key=len, reverse=True))
_ENTRY = re.compile(
    rf"(?:(?P<prefix>nomination du|modification du)\s+)?"
    rf"(?P<roles>(?:{_ROLE_ALT})(?:(?:\s*,\s*|\s+et\s+|\s+)(?:{_ROLE_ALT}))*)"
    rf"(?:\s+(?P<leaving>partante?))?"
    rf"\s*:?\s*",
    flags=re.IGNORECASE,
)
_GLUED_ROLE = re.compile(rf"(?<=\w)(?=(?:{_ROLE_ALT})\b)", flags=re.IGNORECASE)
_STATUS_TAIL = re.compile(
    r"\s+(?:en fonction|modification)\s+le\s+\d{1,2}\s+\S+\s+\d{4}\.?\s*$",
    flags=re.IGNORECASE,
)
_NAME_STOP = re.compile(
    r"(?:"
    r"\s*;\s*"
    r"|\.\s+"
    r"|\.$"
    r"|\n"
    r"|\b(?:adresse|commentaires?|la directrice|modification survenue|"
    r"cr[ée]ation|etablissement|établissement|https?://|www\.)"
    r")",
    flags=re.IGNORECASE,
)
_REPRESENTED = re.compile(r"\s+représenté(?:e)?\s+par\s+(?P<name>.+)$", flags=re.IGNORECASE)
_LEGAL_HINT = re.compile(
    r"\b(audit|associes|associés|partners|investissement|capital|ventures|banque|"
    r"societe|société|caisse|deloitte|kpmg|ernst|pricewaterhouse|sa|sas|sarl)\b",
    flags=re.IGNORECASE,
)


def parse_administration(value: Any) -> list[dict[str, Any]]:
    """Return officer mandates found in a BODACC administration string."""
    text = _GLUED_ROLE.sub(" ", _clean(value))
    if not text:
        return []
    matches = list(_ENTRY.finditer(text))
    officers = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        between = text[match.start() : match.end()]
        if ":" not in between and not match.group("prefix") and not match.group("leaving"):
            continue
        name = _clean_name(_name_span(text[match.end() : end]))
        if not name:
            continue
        identity = split_officer_name(name)
        mandate = _mandate(match)
        source = text[match.start() : end].strip(" ,;.")
        for role in _split_roles(match.group("roles")):
            officers.append(
                {
                    "role": role,
                    "name": identity["name"],
                    "person_kind": identity["person_kind"],
                    "first_name": identity["first_name"],
                    "last_name": identity["last_name"],
                    "denomination": identity["denomination"],
                    "representative": identity["representative"],
                    "mandate": mandate,
                    "source_text": source,
                }
            )
    return officers


def _comma_officer_name(cleaned: str, representative: str) -> dict[str, str] | None:
    if "," not in cleaned:
        return None
    last, first = [part.strip() for part in cleaned.split(",", 1)]
    if last and first and not _LEGAL_HINT.search(cleaned):
        return _natural(first, last, representative)
    return None


def _uppercase_last_name(cleaned: str, representative: str) -> dict[str, str] | None:
    parts = cleaned.split()
    if not (len(parts) >= 2 and parts[0].isupper() and not _looks_legal(cleaned) and not parts[-1].isupper()):
        return None
    split_at = 1
    while split_at < len(parts) - 1 and parts[split_at].isupper():
        split_at += 1
    return _natural(" ".join(parts[split_at:]), " ".join(parts[:split_at]), representative)


def split_officer_name(name: str) -> dict[str, str]:
    """Split a BODACC officer label into a natural person or a legal entity."""
    cleaned = _clean(name)
    represented = _REPRESENTED.search(cleaned)
    representative = ""
    if represented:
        representative = _clean_name(represented.group("name"))
        cleaned = _clean_name(cleaned[: represented.start()])
    else:
        cleaned = _clean_name(cleaned)
    comma_split = _comma_officer_name(cleaned, representative)
    if comma_split is not None:
        return comma_split
    last_first = _uppercase_last_name(cleaned, representative)
    if last_first is not None:
        return last_first
    parts = cleaned.split()
    if _looks_legal(cleaned) or len(parts) >= 2:
        return _legal_officer(cleaned, representative)
    return _natural("", cleaned, representative)


def _legal_officer(cleaned: str, representative: str) -> dict[str, str]:
    return {
        "name": cleaned,
        "person_kind": "legal",
        "first_name": "",
        "last_name": "",
        "denomination": cleaned,
        "representative": representative,
    }


def _mandate(match: re.Match[str]) -> str:
    if match.group("leaving"):
        return "leaving"
    prefix = (match.group("prefix") or "").lower()
    if prefix.startswith("nomination"):
        return "appointed"
    if prefix.startswith("modification"):
        return "modified"
    return "current"


def _split_roles(value: str) -> list[str]:
    roles = []
    remaining = " ".join(value.split())
    ordered = sorted(_ROLES, key=len, reverse=True)
    while remaining:
        matched = next(
            (role for role in ordered if remaining.lower().startswith(role)),
            "",
        )
        if not matched:
            break
        roles.append(remaining[: len(matched)])
        remaining = remaining[len(matched) :].lstrip(" ,")
        if remaining.lower().startswith("et "):
            remaining = remaining[3:]
    return roles


def _name_span(value: str) -> str:
    match = _NAME_STOP.search(value)
    if match:
        return value[: match.start()]
    return value


def _clean_name(value: str) -> str:
    cleaned = _STATUS_TAIL.sub("", _clean(value))
    return cleaned.strip(" ,;.")


def _clean(value: Any) -> str:
    text = html.unescape(str(value or "")).replace("\xa0", " ")
    return " ".join(text.split())


def _looks_legal(name: str) -> bool:
    if _LEGAL_HINT.search(name):
        return True
    letters = [char for char in name if char.isalpha()]
    return bool(letters) and name.upper() == name and len(name.split()) >= 2


def _natural(first_name: str, last_name: str, representative: str) -> dict[str, str]:
    name = f"{first_name} {last_name}".strip()
    return {
        "name": name or last_name,
        "person_kind": "natural",
        "first_name": first_name,
        "last_name": last_name,
        "denomination": "",
        "representative": representative,
    }
