"""Deterministic relation linking for subjects, roles, quantities and dates."""

from __future__ import annotations

import re
from typing import Any

from .values import (
    dates_in_source,
    fold_text,
    holding_conditional,
    mention_spans,
    mention_tokens,
    percentage_span,
    percentage_tokens,
    strip_civility,
)

_PERSON = re.compile(
    r"\b[A-ZÉÈÀÂÎÔÛÄËÏÖÜ][\w'’-]+(?:\s+[A-ZÉÈÀÂÎÔÛÄËÏÖÜ][\w'’-]+)+\b",
)
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_FUTURE = re.compile(r"\b(sera|seront|deviendra|deviendront|serait|seraient)\b", flags=re.IGNORECASE)
_COPULA = re.compile(
    r"\b(est|sont|était|etait|étaient|etaient|demeure|reste)\b",
    flags=re.IGNORECASE,
)
_APPOINT = re.compile(r"\b(nommée?s?|nommee?s?|désignée?s?|designee?s?|élue?s?|elue?s?)\b", flags=re.IGNORECASE)
_CEASE = re.compile(
    r"\b(démissionn\w*|demissionn\w*|quitt(?:e|é|ee|ent)|n['’]est plus|révoqu\w*|revoqu\w*|"
    r"fin de (?:son |leur )?mandat|mandat .{0,40}(?:prend fin|expir\w*)|cessé|cesse|partante?s?)\b",
    flags=re.IGNORECASE,
)
_QUALITY = re.compile(
    r"\b(en (?:sa |leur )?qualité de|en qualite de|préside|preside)\b",
    flags=re.IGNORECASE,
)
_MODIFIED = re.compile(r"\b(modification|modifi[ée]e?s?)\b", flags=re.IGNORECASE)
_ROLE_THEN_NAME = re.compile(r"^[\s:\-–,|]*$")
_TABLE_GAP = re.compile(r"^[\s|,:;\-–]*$")
_HOLDING = re.compile(
    r"\b(détient|detient|détiennent|detiennent|possède|possede|possèdent|possedent|détention|detention)\b",
    flags=re.IGNORECASE,
)
_PUBLICATION = re.compile(
    r"\b(publication|publiée?s?|publiee?s?|parution|signature|signée?s?|signee?s?|référence|reference)\b",
    flags=re.IGNORECASE,
)
_EVENT_DATE = re.compile(
    r"\b(tenue?s?|réuni(?:e|s|es)?|reuni(?:e|s|es)?|assemblée|assemblee|conseil|nommée?s?|nommee?s?|"
    r"situation(?:\s+trimestrielle)?|trimestrielle)\b",
    flags=re.IGNORECASE,
)
_DATE_LINK = re.compile(r"\b(au|du|le|en date du|à compter du|a compter du)\s+$", flags=re.IGNORECASE)
_BIRTH = re.compile(r"\bn[ée]e?\s+en\s+\d{4}\b", flags=re.IGNORECASE)


def sentences(text: str) -> list[str]:
    return [part.strip() for part in _SENTENCE.split(text or "") if part.strip()]


def holding_clauses(text: str) -> list[str]:
    parts = [part.strip() for part in re.split(r"\s+et\s+", text or "") if part.strip()]
    if len(parts) <= 1:
        return [text or ""]
    clauses = [parts[0]]
    for part in parts[1:]:
        if _HOLDING.search(part) or person_mentions(part):
            clauses.append(part)
        else:
            clauses[-1] = f"{clauses[-1]} et {part}"
    return clauses


def person_mentions(text: str) -> list[tuple[str, int, int]]:
    found = []
    for match in _PERSON.finditer(text or ""):
        raw = match.group(0)
        stripped = strip_civility(raw)
        if not stripped:
            continue
        start = match.start() + (len(raw) - len(stripped))
        found.append((stripped, start, match.end()))
    return found


def _owner_before(text: str, position: int) -> str:
    owner = ""
    for name, _start, end in person_mentions(text):
        if end <= position:
            owner = name
    return owner


def _same_person(left: str, right: str) -> bool:
    return (
        mention_tokens(left) == mention_tokens(right)
        or mention_tokens(left) == list(reversed(mention_tokens(right)))[:1] + mention_tokens(right)[:-1]
        or (
            len(mention_tokens(left)) >= 2
            and mention_tokens(left) == [mention_tokens(right)[-1], *mention_tokens(right)[:-1]]
            if mention_tokens(right)
            else False
        )
    )


def same_mention(left: Any, right: Any) -> bool:
    a = mention_tokens(left)
    b = mention_tokens(right)
    if not a or not b:
        return False
    if a == b:
        return True
    if len(a) >= 2 and a == [b[-1], *b[:-1]]:
        return True
    if len(b) >= 2 and b == [a[-1], *a[:-1]]:
        return True
    return False


def _mandate_inputs_missing(text: str, name: str, role: str) -> dict[str, str] | None:
    if not name or not mention_spans(name, text):
        return {"status": "unsupported", "reason": "subject_missing"}
    if not role or not mention_spans(role, text):
        return {"status": "unsupported", "reason": "role_missing"}
    if _FUTURE.search(text) and not _CEASE.search(text):
        return {"status": "unsupported", "reason": "future_mandate"}
    return None


def _mandate_table_row(text: str, name_spans: list[tuple[int, int]], role_spans: list[tuple[int, int]]) -> bool:
    for _name_start, name_end in name_spans:
        for role_start, _role_end in role_spans:
            if role_start < name_end:
                continue
            between = text[name_end:role_start]
            if _TABLE_GAP.match(between) and not person_mentions(between):
                return True
    return False


def _other_people_between(text: str, name: str, name_end: int, role_start: int) -> list[str]:
    return [
        other
        for other, start, _end in person_mentions(text)
        if name_end < start < role_start and not same_mention(other, name)
    ]


def _mandate_name_then_role(
    text: str,
    name: str,
    role: str,
    name_spans: list[tuple[int, int]],
    role_spans: list[tuple[int, int]],
) -> str:
    for role_start, _role_end in role_spans:
        owner = _owner_before(text, role_start)
        if owner and not same_mention(owner, name):
            continue
        window_start = name_spans[0][1]
        between = text[window_start:role_start]
        if _PERSON.search(between[len(name) :]) and not same_mention(name, owner or name):
            continue
        other_between = _other_people_between(text, name, name_spans[0][1], role_start)
        if other_between:
            continue
        cleaned = _BIRTH.sub(" ", between)
        if _APPOINT.search(cleaned) or _COPULA.search(cleaned) or _QUALITY.search(cleaned):
            return "mandate_linked"
        if "," in cleaned or fold_text(role) in fold_text(cleaned):
            return "mandate_apposition"
        after_name = text[name_spans[0][1] : role_start]
        if "," in after_name and not other_between:
            return "mandate_apposition"
    return ""


def _role_then_name_window_ok(between: str, window: str) -> bool:
    return bool(
        ":" in between
        or "\n" in between
        or _APPOINT.search(window)
        or _QUALITY.search(window)
        or _MODIFIED.search(window)
    )


def _mandate_role_then_name(
    text: str,
    name: str,
    role: str,
    name_spans: list[tuple[int, int]],
    role_spans: list[tuple[int, int]],
) -> bool:
    for role_start, role_end in role_spans:
        for name_start, _name_end in name_spans:
            if name_start < role_end:
                continue
            between = text[role_end:name_start]
            if not _ROLE_THEN_NAME.match(between) and "\n" not in between:
                continue
            if person_mentions(between):
                continue
            window = text[max(0, role_start - 32) : name_start]
            if cessation_supported(text, name, role):
                continue
            if _role_then_name_window_ok(between, window):
                return True
    return False


def mandate_relation(source_text: str, name: str, role: str) -> dict[str, str]:
    text = source_text or ""
    missing = _mandate_inputs_missing(text, name, role)
    if missing:
        return missing
    role_spans = mention_spans(role, text)
    name_spans = mention_spans(name, text)
    if _mandate_table_row(text, name_spans, role_spans):
        return {"status": "supported", "reason": "mandate_table_row"}
    linked = _mandate_name_then_role(text, name, role, name_spans, role_spans)
    if linked:
        return {"status": "supported", "reason": linked}
    if _mandate_role_then_name(text, name, role, name_spans, role_spans):
        return {"status": "supported", "reason": "mandate_role_then_name"}
    if cessation_supported(text, name, role):
        return {"status": "unsupported", "reason": "mandate_ceased"}
    return {"status": "unsupported", "reason": "mandate_unlinked"}


def _cessation_spans(text: str, name: str, role: str) -> tuple[list[tuple[int, int]], list[tuple[int, int]]] | None:
    if not _CEASE.search(text):
        return None
    name_spans = mention_spans(name, text) if name else []
    role_spans = mention_spans(role, text) if role else []
    if name and not name_spans:
        return None
    if role and not role_spans:
        return None
    return name_spans, role_spans


def _cessation_blocked_by_other(text: str, name: str, start: int, end: int) -> bool:
    between = text[start:end]
    if not person_mentions(between):
        return False
    others = [
        other
        for other, other_start, _other_end in person_mentions(text)
        if start < other_start < end and not same_mention(other, name)
    ]
    return bool(others)


def _cessation_near_pair(text: str, start: int, end: int) -> bool:
    between = text[start:end]
    return bool(_CEASE.search(between) or _CEASE.search(text[max(0, start - 16) : end + 16]))


def cessation_supported(source_text: str, name: str = "", role: str = "") -> bool:
    text = source_text or ""
    spans = _cessation_spans(text, name, role)
    if spans is None:
        return False
    name_spans, role_spans = spans
    if not name_spans and not role_spans:
        return True
    pairs = [(name_span, role_span) for name_span in name_spans or [(0, 0)] for role_span in role_spans or [(0, 0)]]
    for (name_start, name_end), (role_start, role_end) in pairs:
        start = min(name_start, role_start)
        end = max(name_end, role_end)
        if _cessation_blocked_by_other(text, name, start, end):
            continue
        if _cessation_near_pair(text, start, end):
            return True
    return False


def _holding_verb_before(clause: str, position: int) -> Any:
    verb = None
    for match in _HOLDING.finditer(clause):
        if match.start() < position:
            verb = match
    return verb


def _holding_clause_owner(clause: str, verb: Any, local_start: int, inherited: str) -> str:
    return _owner_before(clause, verb.start()) or _owner_before(clause, local_start) or inherited


def _holding_clause_result(clause: str, name: str, local: tuple[int, int], inherited: str) -> dict[str, str] | None:
    verb = _holding_verb_before(clause, local[0])
    if verb is None:
        return None
    owner = _holding_clause_owner(clause, verb, local[0], inherited)
    if owner and same_mention(owner, name):
        return {"status": "supported", "reason": "holding_linked"}
    if mention_spans(name, clause[: local[0]]) and not owner:
        return {"status": "supported", "reason": "holding_linked"}
    if owner and not same_mention(owner, name):
        return {"status": "unsupported", "reason": "holding_other_holder"}
    return None


def holding_relation(source_text: str, name: str, percentage: str) -> dict[str, str]:
    text = source_text or ""
    if not percentage_tokens(text) or percentage_span(text, percentage) is None:
        return {"status": "unsupported", "reason": "percentage_unit_missing"}
    if not name or not mention_spans(name, text):
        return {"status": "unsupported", "reason": "holder_missing"}
    wanted = percentage_span(text, percentage)
    assert wanted is not None
    inherited = ""
    for clause in holding_clauses(text):
        local_owner = _owner_before(clause, len(clause))
        local = percentage_span(clause, percentage)
        if local is None:
            if local_owner:
                inherited = local_owner
            continue
        if holding_conditional(clause) or holding_conditional(text):
            return {"status": "unsupported", "reason": "holding_conditional"}
        result = _holding_clause_result(clause, name, local, inherited)
        if result:
            return result
        if local_owner:
            inherited = local_owner
    return {"status": "unsupported", "reason": "holding_unlinked"}


def date_role(source_text: str, iso_date: str) -> str:
    text = source_text or ""
    if iso_date not in dates_in_source(text) and iso_date not in text:
        return "missing"
    from .rules import _find_dates

    for raw, normalized in _find_dates(text):
        if str(normalized) != iso_date:
            continue
        start = text.find(raw)
        if start < 0:
            start = fold_text(text).find(fold_text(raw))
        window = text[max(0, start - 48) : start + len(raw) + 24]
        before = text[max(0, start - 24) : start]
        if _PUBLICATION.search(window):
            return "publication"
        if _EVENT_DATE.search(text) or _DATE_LINK.search(before):
            return "event"
        return "unknown"
    if _PUBLICATION.search(text):
        return "publication"
    return "unknown"


def date_relation(source_text: str, subject: str, iso_date: str) -> dict[str, str]:
    role = date_role(source_text, iso_date)
    if role == "missing":
        return {"status": "unsupported", "reason": "date_not_in_source"}
    if subject and not mention_spans(subject, source_text) and fold_text(subject) not in fold_text(source_text):
        return {"status": "unsupported", "reason": "dated_subject_missing"}
    if role == "publication":
        return {"status": "unsupported", "reason": "publication_date"}
    if role == "event":
        return {"status": "supported", "reason": "event_date"}
    found = dates_in_source(source_text)
    if len(found) > 1:
        return {"status": "unverified", "reason": "ambiguous_date"}
    return {"status": "unverified", "reason": "date_role_unknown"}
