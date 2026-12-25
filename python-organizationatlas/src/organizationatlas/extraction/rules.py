"""Deterministic extraction rules."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

RULE_VERSION = "6"

_ORG_FORMS = ("SAS", "SA", "SARL", "SCI", "SNC", "SEL", "SCA")
_ORG_NOISE = {
    "actif",
    "passif",
    "bilan",
    "immobilise",
    "immobilisé",
    "circulant",
    "regularisation",
    "régularisation",
    "comptes",
    "capitaux",
    "propres",
    "exercice",
    "annexe",
    "resultat",
    "résultat",
    "produits",
    "charges",
    "total",
    "page",
}

_MONTHS = {
    "janvier": 1,
    "fevrier": 2,
    "février": 2,
    "mars": 3,
    "avril": 4,
    "mai": 5,
    "juin": 6,
    "juillet": 7,
    "aout": 8,
    "août": 8,
    "septembre": 9,
    "octobre": 10,
    "novembre": 11,
    "decembre": 12,
    "décembre": 12,
}

_EVENTS = (
    "assemblée générale",
    "assemblee generale",
    "convocation",
    "nomination",
    "démission",
    "demission",
    "fusion",
    "acquisition",
    "cession",
    "augmentation de capital",
    "réduction de capital",
    "reduction de capital",
    "dissolution",
    "liquidation",
    "situation trimestrielle",
    "dépôt des comptes",
    "depot des comptes",
    "approbation des comptes",
    "procès-verbal",
    "proces-verbal",
    "statuts",
    "souscription",
    "souscripteurs",
)
_EVENT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"capital\s*\(\s*augmentation\s*\)", flags=re.IGNORECASE), "augmentation de capital"),
    (re.compile(r"augmentation du capital", flags=re.IGNORECASE), "augmentation de capital"),
    (
        re.compile(r"capital(?:\s+social)?\s+a\s+[ée]t[ée]\s+augment[ée]e?s?", flags=re.IGNORECASE),
        "augmentation de capital",
    ),
)
_INSTRUMENT_SOUSCRIPTION = re.compile(
    r"(?:bulletins?|bons?)\s+de\s+souscription|droits?\s+[àa]\s+la\s+souscription",
    flags=re.IGNORECASE,
)
_HELD_ON_NOTICE = re.compile(r"sur\s+convocations?", flags=re.IGNORECASE)

_ROLES = (
    "président du conseil d'administration",
    "président du conseil d’administration",
    "présidente du conseil d'administration",
    "présidente du conseil d’administration",
    "directeur général",
    "directeur general",
    "directrice générale",
    "directrice generale",
    "président",
    "president",
    "présidente",
    "presidente",
    "gérant",
    "gerant",
    "gérante",
    "gerante",
    "administrateur",
    "administratrice",
    "commissaire aux comptes",
    "représentant permanent",
    "representant permanent",
    "liquidateur",
    "liquidatrice",
    "secrétaire de séance",
    "secretaire de seance",
)


@dataclass(frozen=True)
class Rule:
    """One registered extraction rule."""

    name: str
    category: str
    version: str
    finder: Callable[[str], list[tuple[str, Any]]]


def _iso_date(year: int, month: int, day: int) -> str | None:
    if not 1 <= month <= 12 or not 1 <= day <= 31:
        return None
    return f"{year:04d}-{month:02d}-{day:02d}"


def _find_dates(text: str) -> list[tuple[str, Any]]:
    found: list[tuple[str, Any]] = []
    spans: list[tuple[int, int]] = []
    for match in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", text):
        normalized = _iso_date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        if normalized:
            found.append((match.group(0), normalized))
            spans.append(match.span())
    for match in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", text):
        normalized = _iso_date(int(match.group(3)), int(match.group(2)), int(match.group(1)))
        if normalized:
            found.append((match.group(0), normalized))
            spans.append(match.span())
    months = "|".join(_MONTHS)
    for match in re.finditer(
        rf"\b(\d{{1,2}})(?:er|ère|eme|ème)?\s+({months})\s+(\d{{4}})\b",
        text,
        flags=re.IGNORECASE,
    ):
        normalized = _iso_date(int(match.group(3)), _MONTHS[match.group(2).lower()], int(match.group(1)))
        if normalized:
            found.append((match.group(0), normalized))
            spans.append(match.span())
    found.extend(_dateparser_dates(text, spans))
    return found


def _dateparser_dates(text: str, spans: list[tuple[int, int]]) -> list[tuple[str, Any]]:
    try:
        from dateparser.search import search_dates
    except ImportError:
        return []
    try:
        matches = search_dates(
            text,
            languages=["fr"],
            settings={
                "DATE_ORDER": "DMY",
                "REQUIRE_PARTS": ["day", "month", "year"],
                "PREFER_DAY_OF_MONTH": "first",
                "RETURN_AS_TIMEZONE_AWARE": False,
            },
        )
    except Exception:
        return []
    if not matches:
        return []
    found: list[tuple[str, Any]] = []
    cursor = 0
    for raw, parsed in matches:
        located = _dateparser_match(text, raw, parsed, cursor, spans)
        if located is None:
            continue
        raw_text, normalized, end = located
        cursor = end
        if normalized:
            found.append((raw_text, normalized))
    return found


def _dateparser_match(
    text: str,
    raw: Any,
    parsed: Any,
    cursor: int,
    spans: list[tuple[int, int]],
) -> tuple[str, str, int] | None:
    raw_text = " ".join(str(raw).split())
    if not raw_text or parsed is None:
        return None
    start = text.find(raw_text, cursor)
    if start < 0:
        start = text.lower().find(raw_text.lower(), cursor)
    if start < 0:
        return None
    end = start + len(raw_text)
    if any(start < span_end and end > span_start for span_start, span_end in spans):
        return raw_text, "", end
    normalized = _iso_date(parsed.year, parsed.month, parsed.day)
    if not normalized:
        return raw_text, "", end
    spans.append((start, end))
    return raw_text, normalized, end


def _amount_number(raw: str) -> str:
    compact = raw.replace("\u00a0", "").replace(" ", "")
    if "," in compact and "." in compact:
        compact = compact.replace(".", "").replace(",", ".")
    elif "," in compact:
        compact = compact.replace(",", ".")
    elif compact.count(".") > 1 or (compact.count(".") == 1 and len(compact.rsplit(".", 1)[-1]) == 3):
        compact = compact.replace(".", "")
    return compact


def _find_amounts(text: str) -> list[tuple[str, Any]]:
    pattern = re.compile(
        r"(?P<number>\d{1,3}(?:[ \u00a0.]\d{3})+(?:,\d+)?|\d+(?:,\d+)?)"
        r"\s*(?P<million>millions?)?\s*(?:d['’])?(?:euros?|eur|€)",
        flags=re.IGNORECASE,
    )
    found = []
    for match in pattern.finditer(text):
        number = _amount_number(match.group("number"))
        if match.group("million"):
            number = str(float(number) * 1_000_000).rstrip("0").rstrip(".")
        found.append((match.group(0), {"amount": number, "currency": "EUR"}))
    return found


def _find_percentages(text: str) -> list[tuple[str, Any]]:
    found = []
    for match in re.finditer(r"\b(\d+(?:[,.]\d+)?)\s*%", text):
        found.append((match.group(0), match.group(1).replace(",", ".")))
    return found


def _find_sirens(text: str) -> list[tuple[str, Any]]:
    found = []
    for match in re.finditer(r"(?:siren|rcs)\s*[:\s]*(\d{3}\s?\d{3}\s?\d{3})\b", text, flags=re.IGNORECASE):
        found.append((match.group(0), re.sub(r"\s+", "", match.group(1))))
    return found


def _keyword_spans(text: str, words: tuple[str, ...]) -> list[tuple[int, int, str, str]]:
    found: list[tuple[int, int, str, str]] = []
    for word in sorted(words, key=len, reverse=True):
        pattern = re.compile(rf"(?<!\w){re.escape(word)}(?!\w)", flags=re.IGNORECASE)
        for match in pattern.finditer(text):
            if any(start <= match.start() and match.end() <= end for start, end, _raw, _word in found):
                continue
            found.append((match.start(), match.end(), match.group(0), word))
    found.sort(key=lambda item: item[0])
    return found


def _find_keywords(text: str, words: tuple[str, ...]) -> list[tuple[str, Any]]:
    return [(raw, word) for _start, _end, raw, word in _keyword_spans(text, words)]


def _find_events(text: str) -> list[tuple[str, Any]]:
    found = [
        item for item in _keyword_spans(text, _EVENTS) if not _is_contextual_event(text, item[0], item[1], item[3])
    ]
    occupied = [(start, end) for start, end, _raw, _word in found]
    for pattern, normalized in _EVENT_PATTERNS:
        for match in pattern.finditer(text):
            if any(start <= match.start() and match.end() <= end for start, end in occupied):
                continue
            found.append((match.start(), match.end(), match.group(0), normalized))
            occupied.append(match.span())
    found.sort(key=lambda item: item[0])
    return [(raw, word) for _start, _end, raw, word in found]


def _is_contextual_event(text: str, start: int, end: int, word: str) -> bool:
    if word == "souscription":
        return any(match.start() <= start and end <= match.end() for match in _INSTRUMENT_SOUSCRIPTION.finditer(text))
    if word == "convocation":
        return any(match.start() <= start and end <= match.end() for match in _HELD_ON_NOTICE.finditer(text))
    return False


def _find_roles(text: str) -> list[tuple[str, Any]]:
    return _find_keywords(text, _ROLES)


def _find_people(text: str) -> list[tuple[str, Any]]:
    pattern = re.compile(
        r"\b(?:M\.|Mme|Mlle|Monsieur|Madame)\s+"
        r"([A-ZÉÈÀÂÎÔÛ][\w'’-]+(?:\s+[A-ZÉÈÀÂÎÔÛ][\w'’-]+){0,3})"
    )
    return [(match.group(0), " ".join(match.group(1).split())) for match in pattern.finditer(text)]


_BODACC_COMPANY = re.compile(
    r"\b\d{3}\s?\d{3}\s?\d{3}\s*RCS\s*[^\n]+?\n\s*([^\n]{2,80})\n\s*"
    r"(forme|capital|adresse|administration)\b",
    flags=re.IGNORECASE,
)
_BODACC_STOP = re.compile(
    r"^(forme|capital|adresse|administration|si[eè]ge|commentaire|nom commercial|enseigne)\b",
    flags=re.IGNORECASE,
)


def _find_bodacc_companies(text: str) -> list[tuple[str, Any]]:
    if "bodacc" not in (text or "").casefold():
        return []
    found: list[tuple[str, Any]] = []
    seen: set[str] = set()
    for match in _BODACC_COMPANY.finditer(text):
        raw = match.group(1).strip()
        name = _bodacc_denomination(raw)
        if not name or name in seen:
            continue
        seen.add(name)
        found.append((raw, name))
    return found


def _bodacc_denomination(value: str) -> str | None:
    name = " ".join(value.strip().strip(".").split())
    if not name or len(name) > 80 or _BODACC_STOP.match(name):
        return None
    if not re.search(r"[A-Za-zÉÈÀÂÎÔÛéèàâîôû]", name):
        return None
    return name


_ATTENDEE_ORG = re.compile(
    r"\b(?:(?i:St[ée]|Ste))\s+([A-Z0-9][\w&.'’ -]{1,60}?)"
    r"(?=\s*[,;.]|\s+propriétaire|\s*$)",
)
_NAMED_COMPANY = re.compile(
    r"\b(?:(?i:la\s+)?(?i:société|societe))\s+([A-Z0-9][\w&.'’ -]{1,60}?)"
    r"(?=\s*[,.]|\s+a\s+|\s*$)",
)
_HEADER_TOKEN = re.compile(r":\s*([A-ZÉÈÀÂÎÔÛ]{5,})\b")
_HEADER_SKIP = {
    "PROCES",
    "VERBAL",
    "ASSEMBLEE",
    "ASSEMBLÉE",
    "GENERALE",
    "GÉNÉRALE",
    "EXTRAORDINAIRE",
    "SOCIETE",
    "SOCIÉTÉ",
    "ACTIONS",
    "SIMPLIFIEE",
    "SIMPLIFIÉE",
    "CAPITAL",
    "SIEGE",
    "SIÈGE",
    "SOCIAL",
    "PARIS",
    "MONSIEUR",
    "MADAME",
    "PRESIDENT",
    "PRÉSIDENT",
    "FRANCE",
    "ANNEES",
    "ANNÉES",
}


def _find_attendee_organizations(text: str) -> list[tuple[str, Any]]:
    found: list[tuple[str, Any]] = []
    seen: set[str] = set()
    for pattern in (_ATTENDEE_ORG, _NAMED_COMPANY):
        for match in pattern.finditer(text):
            raw = match.group(0).strip()
            name = " ".join(match.group(1).strip(" ,;.").split())
            if not name or name.casefold() in seen or not _usable_org_name(name):
                continue
            seen.add(name.casefold())
            found.append((raw, name))
    found.extend(_find_header_companies(text, seen))
    return found


def _find_header_companies(text: str, seen: set[str]) -> list[tuple[str, Any]]:
    folded = (text or "").casefold()
    if "assemblée" not in folded and "assemblee" not in folded and "procès-verbal" not in folded:
        return []
    found = []
    header = "\n".join((text or "").splitlines()[:8])
    for match in _HEADER_TOKEN.finditer(header):
        name = match.group(1)
        if name in _HEADER_SKIP or name.casefold() in seen:
            continue
        seen.add(name.casefold())
        found.append((name, name))
    return found


def _usable_org_name(name: str) -> bool:
    tokens = [token for token in name.split() if token]
    if not tokens or len(tokens) > 6 or len(name) > 60:
        return False
    if any(
        token.casefold() in {"société", "societe", "actions", "simplifiée", "simplifiee", "par", "la", "le"}
        for token in tokens
    ):
        return False
    return bool(re.search(r"[A-Za-zÉÈÀÂÎÔÛéèàâîôû]", name))


def _find_organizations(text: str) -> list[tuple[str, Any]]:
    forms = "|".join(_ORG_FORMS)
    found: list[tuple[str, Any]] = []
    seen: set[str] = set()
    trailing = re.compile(rf"\b([A-Z0-9][\w&.'’ -]{{1,60}}?)[ \t]+({forms})\b")
    leading = re.compile(rf"\b({forms})[ \t]+([A-Z][\w&.'’-]*(?:[ \t]+[A-Z0-9][\w&.'’-]*){{0,5}})\b")
    for match in trailing.finditer(text):
        name = " ".join(match.group(1).split())
        normalized = _organization_value(name, match.group(2))
        if normalized and normalized not in seen:
            seen.add(normalized)
            found.append((match.group(0), normalized))
    for match in leading.finditer(text):
        name = " ".join(match.group(2).split())
        normalized = _organization_value(name, match.group(1))
        if normalized and normalized not in seen:
            seen.add(normalized)
            found.append((match.group(0), normalized))
    return found


def _organization_tokens_ok(name: str, tokens: list[str]) -> bool:
    if not tokens or len(tokens) > 6 or len(name) > 50:
        return False
    lowered = {token.casefold().strip(".:") for token in tokens}
    if lowered & _ORG_NOISE:
        return False
    if any(len(token) > 24 for token in tokens):
        return False
    return bool(re.search(r"[A-Za-zÉÈÀÂÎÔÛéèàâîôû]", name))


def _organization_value(name: str, form: str) -> str | None:
    tokens = [token for token in re.split(r"[\s/-]+", name) if token]
    if not _organization_tokens_ok(name, tokens):
        return None
    return f"{name} {form}"


def _find_places(text: str) -> list[tuple[str, Any]]:
    pattern = re.compile(r"\b(\d{5})[ \t]+([A-ZÉÈÀÂÎÔÛ][\w'’-]+(?:[ -][A-ZÉÈÀÂÎÔÛ][\w'’-]+){0,3})")
    return [
        (match.group(0), {"postal_code": match.group(1), "city": match.group(2)}) for match in pattern.finditer(text)
    ]


RULES: tuple[Rule, ...] = (
    Rule("date", "date", RULE_VERSION, _find_dates),
    Rule("amount.euro", "amount", RULE_VERSION, _find_amounts),
    Rule("percentage", "percentage", RULE_VERSION, _find_percentages),
    Rule("siren", "amount", RULE_VERSION, _find_sirens),
    Rule("event.keyword", "event", RULE_VERSION, _find_events),
    Rule("role.keyword", "role", RULE_VERSION, _find_roles),
    Rule("person.civility", "person", RULE_VERSION, _find_people),
    Rule("organization.bodacc", "organization", RULE_VERSION, _find_bodacc_companies),
    Rule("organization.attendee", "organization", RULE_VERSION, _find_attendee_organizations),
    Rule("organization.legal_form", "organization", RULE_VERSION, _find_organizations),
    Rule("place.postal_code", "place", RULE_VERSION, _find_places),
)
