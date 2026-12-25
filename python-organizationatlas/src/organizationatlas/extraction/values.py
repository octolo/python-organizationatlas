"""Typed quantities, mentions and dates used by assertion verification."""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Any

_NUMBER = re.compile(r"(?<!\d)(\d+(?:[.,]\d+)?)(?!\d)")
_PERCENT_NEAR = re.compile(r"%|pour\s*cent", flags=re.IGNORECASE)
_BIRTH_YEAR = re.compile(r"\bn[ée]e?\s+en\s+(\d{4})\b", flags=re.IGNORECASE)
_CIVILITY = re.compile(
    r"^(?:m|mr|mme|mlle|monsieur|madame|mademoiselle)\.?\s+",
    flags=re.IGNORECASE,
)
_CONDITIONAL_HOLDING = re.compile(
    r"\bsi\b|\bsous r[ée]serve\b|\b[àa] condition\b|\bsous condition\b",
    flags=re.IGNORECASE,
)
_TOKEN = re.compile(r"[0-9A-Za-zÀ-ÿ]+", flags=re.UNICODE)
_PERCENT_UNIT = re.compile(r"%|pour\s*cent", flags=re.IGNORECASE)
_SHARE_UNIT = re.compile(r"\b(actions?|parts?)\b", flags=re.IGNORECASE)
_MONEY_UNIT = re.compile(r"\b(euros?|eur)\b", flags=re.IGNORECASE)


def fold_text(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    stripped = "".join(char for char in text if not unicodedata.combining(char))
    return " ".join(stripped.casefold().replace("’", "'").split())


def _legal_identity_complete(data: dict[str, Any]) -> bool:
    return bool(str(data.get("denomination") or data.get("name") or "").strip())


def _natural_name_parts(data: dict[str, Any]) -> list[str]:
    name = _CIVILITY.sub("", str(data.get("name") or "").strip())
    return [part for part in name.replace(",", " ").split() if part]


def identity_complete(payload: Any) -> bool:
    """A last-name-only mention is not a unique natural-person identity."""
    data = payload if isinstance(payload, dict) else {}
    kind = str(data.get("person_kind") or "natural")
    if kind == "legal":
        return _legal_identity_complete(data)
    first = str(data.get("first_name") or "").strip()
    last = str(data.get("last_name") or "").strip()
    if first and last:
        return True
    return len(_natural_name_parts(data)) >= 2


def strip_civility(value: Any) -> str:
    return _CIVILITY.sub("", str(value or "").strip()).strip()


def mention_tokens(value: Any) -> list[str]:
    return [fold_text(token) for token in _TOKEN.findall(strip_civility(value)) if fold_text(token)]


def mention_spans(mention: Any, source_text: Any) -> list[tuple[int, int]]:
    """Return character spans where the mention appears as complete tokens."""
    source = str(source_text or "")
    needle = mention_tokens(mention)
    if not needle:
        return []
    tokens = [(fold_text(match.group(0)), match.start(), match.end()) for match in _TOKEN.finditer(source)]
    found: list[tuple[int, int]] = []
    variants = [needle]
    if len(needle) >= 2:
        variants.append([needle[-1], *needle[:-1]])
    width = len(needle)
    for variant in variants:
        for index in range(0, len(tokens) - width + 1):
            window = [item[0] for item in tokens[index : index + width]]
            if window == variant:
                found.append((tokens[index][1], tokens[index + width - 1][2]))
    return found


def mention_in_source(mention: Any, source_text: Any) -> bool:
    return bool(mention_spans(mention, source_text))


def _parse_float_decimal(value: float) -> Decimal | None:
    if value != value or value in {float("inf"), float("-inf")}:
        return None
    return Decimal(str(value))


def _parse_text_decimal(value: Any) -> Decimal | None:
    text = str(value).strip().replace(" ", "").replace("%", "").replace(",", ".")
    if not text:
        return None
    try:
        parsed = Decimal(text)
    except InvalidOperation:
        return None
    return parsed if parsed.is_finite() else None


def parse_decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        return _parse_float_decimal(value)
    return _parse_text_decimal(value)


def numeric_tokens(text: str) -> list[Decimal]:
    tokens = []
    for match in _NUMBER.finditer(text or ""):
        parsed = parse_decimal(match.group(1))
        if parsed is not None:
            tokens.append(parsed)
    return tokens


def percentage_tokens(text: str) -> list[tuple[Decimal, int, int]]:
    found = []
    source = text or ""
    for match in _NUMBER.finditer(source):
        parsed = parse_decimal(match.group(1))
        if parsed is None:
            continue
        window = source[match.end() : match.end() + 16]
        if _PERCENT_NEAR.search(window) or "%" in source[max(0, match.start() - 1) : match.end() + 2]:
            found.append((parsed, match.start(), match.end()))
    return found


def quantity_unit(source_text: str, start: int, end: int) -> str:
    window = (source_text or "")[end : end + 24]
    before = (source_text or "")[max(0, start - 2) : end + 2]
    if _PERCENT_UNIT.search(window) or "%" in before:
        return "percent"
    if _SHARE_UNIT.search(window):
        return "shares"
    if _MONEY_UNIT.search(window):
        return "money"
    return "number"


def percentage_in_source(source_text: str, percentage: Any) -> bool:
    wanted = parse_decimal(percentage)
    if wanted is None:
        return False
    return any(token == wanted for token, _start, _end in percentage_tokens(source_text))


def percentage_span(source_text: str, percentage: Any) -> tuple[int, int] | None:
    wanted = parse_decimal(percentage)
    if wanted is None:
        return None
    for token, start, end in percentage_tokens(source_text):
        if token == wanted:
            return start, end
    return None


def dates_in_source(source_text: str) -> list[str]:
    from .rules import _find_dates

    found = []
    for _raw, normalized in _find_dates(source_text or ""):
        value = str(normalized or "")
        if value and value not in found:
            found.append(value)
    return found


def birth_year(source_text: str) -> str:
    match = _BIRTH_YEAR.search(source_text or "")
    return match.group(1) if match else ""


def holding_conditional(source_text: str) -> bool:
    return bool(_CONDITIONAL_HOLDING.search(source_text or ""))


def event_supported_by_source(event_name: str, source_text: str) -> bool:
    """Return whether the quote itself supports this event type."""
    if mention_in_source(event_name, source_text):
        return True
    from .rules import RULES
    from .values import fold_text as _fold

    wanted = _fold(event_name)
    for rule in RULES:
        if rule.category != "event":
            continue
        for _raw, normalized in rule.finder(source_text or ""):
            if _fold(normalized) == wanted:
                return True
    return False
