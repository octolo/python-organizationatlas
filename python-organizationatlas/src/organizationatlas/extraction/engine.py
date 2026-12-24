"""Run extraction rules and keep each fact linked to its source text."""

from __future__ import annotations

import hashlib
import re
import time
from typing import Any

from .administration import parse_administration
from .canonical import (
    build_representation,
    pages_from_representation,
    representation_is_reusable,
)
from .ner import find_entities
from .rules import RULE_VERSION, RULES
from .text import DocumentReadError, read_document_details

ENGINE_NAME = "organizationatlas.extraction"
ENGINE_VERSION = "11"
EXTRACTION_MODES = ("nlp_only", "llm_only", "hybrid")
_MEETING_EVENTS = {
    "assemblée générale",
    "assemblee generale",
    "convocation",
    "procès-verbal",
    "proces-verbal",
    "statuts",
    "situation trimestrielle",
    "dépôt des comptes",
    "depot des comptes",
    "approbation des comptes",
    "souscription",
    "souscripteurs",
}
_AUTHORIZED = re.compile(
    r"\b(autorise|autorisent|autorisation|autorisée?s?|projet d(?:e|')|projets d(?:e|'))\b",
    flags=re.IGNORECASE,
)
_REJECTED = re.compile(r"\b(rejetée?s?|refusée?s?)\b", flags=re.IGNORECASE)
_NOT_CARRIED = re.compile(
    r"\b(?:pas lieu [àa]|n['’]y a pas lieu(?: [àa])?|pas d(?:e |['’])|aucune? )\b",
    flags=re.IGNORECASE,
)
_CONDITIONAL = re.compile(
    r"\b(sous condition|conditionnelle?s?|éventuelle?s?|eventuelle?s?|à compter|a compter|prendra effet|prendront effet)\b",
    flags=re.IGNORECASE,
)
_CONVOCATION = re.compile(r"\bconvocations?\b", flags=re.IGNORECASE)
_HELD_ON_NOTICE = re.compile(r"\bsur convocations?\b", flags=re.IGNORECASE)
_VOTE_ADOPTED = re.compile(
    r"\b(adoptée?s?|approuvée?s?|à l['’]unanimité|a l['’]unanimite)\b",
    flags=re.IGNORECASE,
)
_VOTE_REJECTED = re.compile(r"\b(rejetée?s?|refusée?s?)\b", flags=re.IGNORECASE)
_EPHEMERAL_ROLES = {
    "secrétaire de séance",
    "secretaire de seance",
    "invité",
    "invite",
    "scrutateur",
}
_TABLE_ROW = re.compile(
    r"^(?P<name>(?:M\.|Mme|Mlle)?\s*[A-ZÉÈÀÂÎÔÛ][\w'’\-]+(?:\s+[A-ZÉÈÀÂÎÔÛ][\w'’\-]+)+)"
    r"(?:\s*[|\t]\s*|\s{2,})(?P<role>.+)$"
)
_ABBREVIATION = re.compile(r"(?:M|Mme|Mlle|Dr)\.$")
_EUI = re.compile(r"\bEUI-\w+\b", flags=re.IGNORECASE)
_SIGNATURE_OFFICER = re.compile(
    r"(?:(?i:certifi[ée]e?s?\s+conforme\s+par\s+(?:le\s+|la\s+)?))?"
    r"(?:(?i:le|la)\s+)?"
    r"(?P<role>(?i:président(?:e)?|president(?:e)?|gérant(?:e)?|gerant(?:e)?|"
    r"directeur général|directeur general))"
    r"\s*[:.]?\s*\n+\s*"
    r"(?P<name>[A-ZÉÈÀÂÎÔÛ][\w'’-]+(?:\s+[A-ZÉÈÀÂÎÔÛ][\w'’-]+)+)"
    r"[ \t]*(?:\n|$)",
)
_ROLE_NAME_NOISE = {
    "président",
    "presidente",
    "president",
    "présidente",
    "gérant",
    "gerant",
    "directeur",
    "général",
    "general",
    "feuille",
    "présence",
    "presence",
}
_TITLE_FIRST_NAMES = {
    "maire",
    "président",
    "presidente",
    "president",
    "présidente",
}


def extract_text(text: str, *, page: int | None = None, mode: str = "nlp_only") -> dict[str, Any]:
    """Extract facts from already decoded text."""
    started = time.perf_counter()
    pages = [text]
    resolved = normalize_extraction_mode(mode)
    nlp_started = time.perf_counter()
    result = _extract_for_mode(
        pages,
        status="extracted" if text.strip() else "empty",
        page_offset=page,
        mode=resolved,
    )
    nlp_ms = _elapsed_ms(nlp_started)
    result["representation"] = build_representation(
        pages,
        status=result["status"],
        reader="text",
        page_methods=["native"],
    )
    result["coverage"] = _coverage(result)
    return attach_metrics(result, mode=resolved, read_ms=0, nlp_ms=nlp_ms, started=started)


def extract_document(
    content: bytes,
    filename: str = "",
    *,
    representation: dict[str, Any] | None = None,
    mode: str = "nlp_only",
) -> dict[str, Any]:
    """Extract facts from a document, keeping page and source text."""
    started = time.perf_counter()
    resolved = normalize_extraction_mode(mode)
    digest = hashlib.sha256(content).hexdigest()
    if representation_is_reusable(representation, digest):
        read_started = time.perf_counter()
        pages = pages_from_representation(representation)
        status = str(representation.get("status") or "extracted")
        reader = str(representation.get("reader") or "")
        read_ms = _elapsed_ms(read_started)
        nlp_started = time.perf_counter()
        result = _extract_for_mode(pages, status=status, reader=reader, mode=resolved)
        nlp_ms = _elapsed_ms(nlp_started)
        result["file_hash"] = digest
        result["filename"] = filename
        result["representation"] = representation
        result["coverage"] = _coverage(result)
        return attach_metrics(result, mode=resolved, read_ms=read_ms, nlp_ms=nlp_ms, started=started)
    read_started = time.perf_counter()
    try:
        pages, status, reader, methods = read_document_details(content, filename)
    except DocumentReadError as exc:
        result = _result([], status="unreadable", file_hash=digest, error=str(exc))
        result["representation"] = build_representation(
            [],
            status="unreadable",
            file_hash=digest,
            filename=filename,
        )
        result["coverage"] = _coverage(result)
        return attach_metrics(
            result,
            mode=resolved,
            read_ms=_elapsed_ms(read_started),
            nlp_ms=0,
            started=started,
        )
    read_ms = _elapsed_ms(read_started)
    nlp_started = time.perf_counter()
    result = _extract_for_mode(pages, status=status, reader=reader, mode=resolved)
    nlp_ms = _elapsed_ms(nlp_started)
    result["file_hash"] = digest
    result["filename"] = filename
    result["representation"] = build_representation(
        pages,
        status=status,
        reader=reader,
        page_methods=methods,
        file_hash=digest,
        filename=filename,
    )
    result["coverage"] = _coverage(result)
    return attach_metrics(result, mode=resolved, read_ms=read_ms, nlp_ms=nlp_ms, started=started)


def normalize_extraction_mode(mode: str | None) -> str:
    """Return a supported extraction mode, defaulting to ``nlp_only``."""
    value = str(mode or "nlp_only").strip().casefold()
    return value if value in EXTRACTION_MODES else "nlp_only"


def attach_metrics(
    result: dict[str, Any],
    *,
    mode: str,
    read_ms: float | None = None,
    nlp_ms: float | None = None,
    ai_ms: float | None = None,
    started: float | None = None,
    usage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Attach comparable runtime metrics to an extraction result."""
    metrics = dict(result.get("metrics") or {})
    metrics["mode"] = mode
    if read_ms is not None:
        metrics["read_ms"] = read_ms
    if nlp_ms is not None:
        metrics["nlp_ms"] = nlp_ms
    if ai_ms is not None:
        metrics["ai_ms"] = ai_ms
    if started is not None:
        metrics["total_ms"] = _elapsed_ms(started)
    representation = result.get("representation") if isinstance(result.get("representation"), dict) else {}
    pages = representation.get("pages") or []
    metrics["pages"] = len(pages)
    metrics["chars"] = sum(len(str((page or {}).get("text") or "")) for page in pages if isinstance(page, dict))
    metrics["facts"] = len(result.get("facts") or [])
    metrics["candidates"] = len(result.get("facts") or [])
    if usage:
        for key in ("input_tokens", "output_tokens", "total_tokens", "total_cost"):
            if key in usage:
                metrics[key] = usage[key]
    result["mode"] = mode
    result["metrics"] = metrics
    return result


def _extract_for_mode(
    pages: list[str],
    *,
    status: str,
    page_offset: int | None = None,
    reader: str = "",
    mode: str = "nlp_only",
) -> dict[str, Any]:
    if mode == "llm_only":
        return _result([], status=status, reader=reader)
    return _extract_pages(pages, status=status, page_offset=page_offset, reader=reader)


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 2)


def _extract_pages(
    pages: list[str],
    *,
    status: str,
    page_offset: int | None = None,
    reader: str = "",
) -> dict[str, Any]:
    facts: list[dict[str, Any]] = []
    relations: list[dict[str, Any]] = []
    officers: list[dict[str, Any]] = []
    for index, page_text in enumerate(pages, start=1):
        page = page_offset or index
        page_facts = _page_facts(page_text, page, reader=reader)
        facts.extend(page_facts)
        page_relations = _sentence_relations(page_text, page, page_facts)
        relations.extend(page_relations)
        officers.extend(_page_officers(page_text, page))
        officers.extend(_table_officers(page_text, page))
        officers.extend(_relation_officers(page_relations, page))
        officers.extend(_signature_officers(page_text, page))
    _apply_following_vote(pages, facts, page_offset=page_offset)
    officers = _unique_officers([officer for officer in officers if not _is_ephemeral_role(officer.get("role"))])
    facts, relations, officers = _align_person_variants(facts, relations, officers)
    officers = _unique_officers(officers)
    return _result(facts, status=status, relations=relations, officers=officers, reader=reader)


def _page_facts(text: str, page: int, reader: str = "") -> list[dict[str, Any]]:
    facts = []
    seen: set[tuple[str, str]] = set()
    seen_raw: dict[tuple[str, str], int] = {}
    for rule in RULES:
        for raw, normalized in rule.finder(text):
            if rule.category == "event":
                key = (rule.name, raw)
                occurrence = seen_raw.get(key, 0)
                seen_raw[key] = occurrence + 1
                source_text = _excerpt_at(text, raw, occurrence)
            else:
                source_text = _excerpt(text, raw)
            fact = {
                "category": rule.category,
                "value": raw,
                "normalized_value": normalized,
                "source_page": page,
                "source_text": source_text,
                "rule": rule.name,
                "rule_version": rule.version,
            }
            if rule.category == "event":
                fact["modality"] = event_modality(source_text, str(normalized))
            if reader:
                fact["reader"] = reader
            facts.append(fact)
            seen.add((rule.category, _fact_key(normalized)))
    for category, raw, normalized in find_entities(text):
        key = (category, _fact_key(normalized))
        if key in seen:
            continue
        seen.add(key)
        fact = {
            "category": category,
            "value": raw,
            "normalized_value": normalized,
            "source_page": page,
            "source_text": _excerpt(text, raw),
            "rule": "ner.spacy",
            "rule_version": RULE_VERSION,
        }
        if reader:
            fact["reader"] = reader
        facts.append(fact)
    return _without_bodacc_banner(text, _without_fragment_names(facts))


def event_modality(sentence: str, event_name: str) -> str:
    """Return the factual modality of an event mention in its sentence."""
    text = sentence or ""
    if _REJECTED.search(text) or _event_not_carried(text, event_name):
        return "rejected"
    if _CONDITIONAL.search(text) and event_name not in _MEETING_EVENTS:
        return "conditional"
    if _CONVOCATION.search(text) and not (
        event_name in _MEETING_EVENTS and event_name != "convocation" and _HELD_ON_NOTICE.search(text)
    ):
        return "proposed"
    if _AUTHORIZED.search(text) and event_name not in _MEETING_EVENTS:
        if re.search(r"\bprojets?\b", text, flags=re.IGNORECASE):
            return "proposed"
        return "authorized"
    return "actual"


def _event_not_carried(sentence: str, event_name: str) -> bool:
    folded_event = re.escape(event_name or "")
    if not folded_event or not _NOT_CARRIED.search(sentence):
        return False
    return bool(
        re.search(
            rf"(?:pas lieu [àa]|n['’]y a pas lieu(?: [àa])?|pas de|pas d['’]|aucune?)"
            rf"\s+(?:\w+\s+){{0,3}}{folded_event}",
            sentence,
            flags=re.IGNORECASE,
        )
    )


_BODACC_RCS = re.compile(r"\d{3}\s?\d{3}\s?\d{3}\s*RCS", flags=re.IGNORECASE)
_BODACC_FOOTER = re.compile(
    r"direct(?:eur|rice) de l['’]information l[ée]gale",
    flags=re.IGNORECASE,
)


def _without_bodacc_banner(text: str, facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if "bodacc" not in (text or "").casefold():
        return facts
    header_end = match.start() if (match := _BODACC_RCS.search(text)) else 0
    footer_start = match.start() if (match := _BODACC_FOOTER.search(text)) else len(text)
    kept = []
    for fact in facts:
        if fact.get("category") not in {"person", "organization"}:
            kept.append(fact)
            continue
        start = _mention_start(text, str(fact.get("value") or ""))
        if start is None or header_end <= start < footer_start:
            kept.append(fact)
    return kept


def _mention_start(text: str, raw: str) -> int | None:
    if not raw:
        return None
    index = text.find(raw)
    return None if index < 0 else index


def _without_fragment_names(facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    last_names = {
        str(fact.get("normalized_value") or "").split()[-1].casefold()
        for fact in facts
        if fact.get("category") == "person" and str(fact.get("normalized_value") or "").split()
    }
    organizations = [
        str(fact.get("normalized_value") or "").casefold() for fact in facts if fact.get("category") == "organization"
    ]
    kept = []
    for fact in facts:
        value = str(fact.get("normalized_value") or "")
        folded = value.casefold()
        if fact.get("category") == "organization" and " " not in value and folded in last_names:
            continue
        if fact.get("category") == "organization" and any(
            other != folded and other.startswith(folded + " ") for other in organizations
        ):
            continue
        kept.append(fact)
    return kept


def _align_person_variants(
    facts: list[dict[str, Any]],
    relations: list[dict[str, Any]],
    officers: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    aliases = _person_alias_map(facts, officers)
    if not aliases:
        return facts, relations, officers
    for fact in facts:
        if fact.get("category") != "person":
            continue
        preferred = aliases.get(str(fact.get("normalized_value") or "").casefold())
        if preferred:
            fact["normalized_value"] = preferred
    for relation in relations:
        if relation.get("relation_type") != "holds_role":
            continue
        preferred = aliases.get(str(relation.get("source") or "").casefold())
        if preferred:
            relation["source"] = preferred
    rewritten = []
    for officer in officers:
        preferred = aliases.get(str(officer.get("name") or "").casefold())
        if not preferred:
            rewritten.append(officer)
            continue
        first_name, last_name = _split_person_name(preferred)
        rewritten.append({**officer, "name": preferred, "first_name": first_name, "last_name": last_name})
    return facts, relations, rewritten


def _person_alias_map(facts: list[dict[str, Any]], officers: list[dict[str, Any]]) -> dict[str, str]:
    names: list[str] = []
    seen: set[str] = set()
    for value in [
        *(str(fact.get("normalized_value") or "") for fact in facts if fact.get("category") == "person"),
        *(str(officer.get("name") or "") for officer in officers),
    ]:
        key = value.casefold()
        if not value or key in seen:
            continue
        seen.add(key)
        names.append(value)
    parent = {name: name for name in names}

    def find(name: str) -> str:
        while parent[name] != name:
            parent[name] = parent[parent[name]]
            name = parent[name]
        return name

    for index, left in enumerate(names):
        for right in names[index + 1 :]:
            if _near_duplicate_person(left, right):
                parent[find(right)] = find(left)
    clusters: dict[str, list[str]] = {}
    for name in names:
        clusters.setdefault(find(name), []).append(name)
    officer_keys = {str(officer.get("name") or "").casefold() for officer in officers}
    counts: dict[str, int] = {}
    for fact in facts:
        if fact.get("category") != "person":
            continue
        key = str(fact.get("normalized_value") or "").casefold()
        counts[key] = counts.get(key, 0) + 1
    aliases: dict[str, str] = {}
    for members in clusters.values():
        if len(members) < 2:
            continue
        preferred = _preferred_person_name(members, officer_keys, counts)
        if not preferred:
            continue
        for member in members:
            if member.casefold() != preferred.casefold():
                aliases[member.casefold()] = preferred
    return aliases


def _preferred_person_name(members: list[str], officer_keys: set[str], counts: dict[str, int]) -> str | None:
    officer_names = [name for name in members if name.casefold() in officer_keys]
    if len({name.casefold() for name in officer_names}) == 1:
        return officer_names[0]
    if officer_names:
        return None
    ranked = sorted(members, key=lambda name: counts.get(name.casefold(), 0), reverse=True)
    if counts.get(ranked[0].casefold(), 0) > counts.get(ranked[1].casefold(), 0):
        return ranked[0]
    untitled = [name for name in members if _first_name(name) not in _TITLE_FIRST_NAMES]
    titled = [name for name in members if _first_name(name) in _TITLE_FIRST_NAMES]
    if titled and len(untitled) == 1:
        return untitled[0]
    return None


def _near_duplicate_person(left: str, right: str) -> bool:
    left_first, left_last = _split_person_name(left)
    right_first, right_last = _split_person_name(right)
    if not left_first or not right_first or left_last.casefold() != right_last.casefold():
        return False
    if left_first.casefold() == right_first.casefold():
        return False
    return _damerau_distance(left_first.casefold(), right_first.casefold()) <= 1


def _first_name(name: str) -> str:
    first_name, _last_name = _split_person_name(name)
    return first_name.casefold()


def _damerau_distance(left: str, right: str) -> int:
    if left == right:
        return 0
    if not left:
        return len(right)
    if not right:
        return len(left)
    rows = len(left) + 1
    cols = len(right) + 1
    dist = [[0] * cols for _ in range(rows)]
    for index in range(rows):
        dist[index][0] = index
    for index in range(cols):
        dist[0][index] = index
    for row in range(1, rows):
        for col in range(1, cols):
            cost = 0 if left[row - 1] == right[col - 1] else 1
            dist[row][col] = min(
                dist[row - 1][col] + 1,
                dist[row][col - 1] + 1,
                dist[row - 1][col - 1] + cost,
            )
            if row > 1 and col > 1 and left[row - 1] == right[col - 2] and left[row - 2] == right[col - 1]:
                dist[row][col] = min(dist[row][col], dist[row - 2][col - 2] + 1)
    return dist[rows - 1][cols - 1]


def _fact_key(value: Any) -> str:
    if isinstance(value, dict):
        return str(sorted(value.items())).casefold()
    return str(value).casefold()


def _page_officers(text: str, page: int) -> list[dict[str, Any]]:
    officers = []
    for officer in parse_administration(text):
        officers.append({**officer, "source_page": page})
    return officers


def _relation_officers(relations: list[dict[str, Any]], page: int) -> list[dict[str, Any]]:
    officers = []
    for relation in relations:
        if relation.get("relation_type") != "holds_role" or relation.get("status") != "resolved":
            continue
        officers.append(
            _officer_row(
                str(relation.get("source") or ""),
                str(relation.get("target") or ""),
                page,
                str(relation.get("source_text") or ""),
            )
        )
    return [officer for officer in officers if officer]


def _signature_officers(text: str, page: int) -> list[dict[str, Any]]:
    officers = []
    for match in _SIGNATURE_OFFICER.finditer(text or ""):
        name = match.group("name")
        if not _looks_like_person_name(name):
            continue
        officer = _officer_row(name, match.group("role"), page, match.group(0).strip())
        if officer:
            officers.append(officer)
    return officers


def _officer_row(name: str, role: str, page: int, source_text: str) -> dict[str, Any]:
    cleaned_name = " ".join(_EUI.sub(" ", name).split())
    cleaned_role = " ".join(role.split())
    if not cleaned_name or not cleaned_role or _is_ephemeral_role(cleaned_role):
        return {}
    first_name, last_name = _split_person_name(cleaned_name)
    return {
        "name": cleaned_name,
        "role": cleaned_role,
        "mandate": "current",
        "person_kind": "natural",
        "first_name": first_name,
        "last_name": last_name,
        "denomination": "",
        "representative": "",
        "source_page": page,
        "source_text": source_text,
    }


def _looks_like_person_name(name: str) -> bool:
    parts = name.split()
    if len(parts) < 2:
        return False
    if parts[0].casefold() in {"le", "la", "les", "un", "une"}:
        return False
    if any(part.casefold() in _ROLE_NAME_NOISE for part in parts):
        return False
    return all(part[0].isupper() for part in parts if part)


def _split_person_name(name: str) -> tuple[str, str]:
    parts = name.split()
    if len(parts) < 2:
        return "", name
    return " ".join(parts[:-1]), parts[-1]


def _unique_officers(officers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, str, str]] = set()
    kept = []
    for officer in officers:
        key = (
            str(officer.get("name") or "").casefold(),
            str(officer.get("role") or "").casefold(),
            str(officer.get("mandate") or "current"),
        )
        if key in seen:
            continue
        seen.add(key)
        kept.append(officer)
    return kept


def _table_officers(text: str, page: int) -> list[dict[str, Any]]:
    officers = []
    for line in (text or "").splitlines():
        match = _TABLE_ROW.match(line.strip())
        if not match:
            continue
        name = " ".join(match.group("name").split())
        role = " ".join(match.group("role").split())
        if _is_ephemeral_role(role):
            continue
        officers.append(
            {
                "name": name,
                "role": role,
                "mandate": "current",
                "source_page": page,
                "source_text": line.strip(),
            }
        )
    return officers


def _apply_following_vote(pages: list[str], facts: list[dict[str, Any]], *, page_offset: int | None) -> None:
    for index, page_text in enumerate(pages):
        vote = _vote_modality(page_text)
        if not vote or index == 0:
            continue
        previous_page = (page_offset or 1) + index - 1
        previous_text = pages[index - 1]
        for fact in facts:
            if fact.get("category") != "event" or fact.get("source_page") != previous_page:
                continue
            if fact.get("modality") not in {None, "", "actual"}:
                continue
            fact["modality"] = vote
            fact["source_text"] = " ".join(
                part for part in (fact.get("source_text") or previous_text, page_text.strip()) if part
            )[:2000]


def _vote_modality(text: str) -> str:
    if _VOTE_REJECTED.search(text or ""):
        return "rejected"
    if _VOTE_ADOPTED.search(text or ""):
        return "decided"
    return ""


def _is_ephemeral_role(role: Any) -> bool:
    return str(role or "").strip().casefold() in _EPHEMERAL_ROLES


def _sentence_relations(text: str, page: int, _facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    relations = []
    for sentence in _sentences(text):
        local = _page_facts(sentence, page)
        relations.extend(_pair(local, sentence, page, "person", "role", "holds_role"))
        relations.extend(_pair(local, sentence, page, "event", "date", "dated"))
        relations.extend(_pair(local, sentence, page, "event", "amount", "amount"))
    return relations


def _pair(
    facts: list[dict[str, Any]],
    sentence: str,
    page: int,
    left: str,
    right: str,
    relation_type: str,
) -> list[dict[str, Any]]:
    sources = [fact for fact in facts if fact["category"] == left]
    targets = [fact for fact in facts if fact["category"] == right]
    if not sources or not targets:
        return []
    status = "resolved" if len(sources) == 1 and len(targets) == 1 else "unresolved"
    return [
        {
            "source": source["normalized_value"],
            "target": target["normalized_value"],
            "relation_type": relation_type,
            "source_page": page,
            "source_text": sentence.strip(),
            "status": status,
            "modality": source.get("modality") or "actual",
        }
        for source in sources
        for target in targets
    ]


def _sentences(text: str) -> list[str]:
    protected = re.sub(r"\b(M|Mme|Mlle|Dr)\.", lambda match: match.group(1) + "\u2024", text)
    parts = re.split(r"(?<=[.!?])\s+|\n+", protected)
    return [part.replace("\u2024", ".").strip() for part in parts if part.strip()]


def _excerpt_at(text: str, raw: str, occurrence: int) -> str:
    spans = _mention_spans(text, raw)
    if occurrence >= len(spans):
        return _excerpt(text, raw)
    start, end = spans[occurrence]
    return _sentence_around(text, start, end)


def _excerpt(text: str, raw: str) -> str:
    spans = _mention_spans(text, raw)
    if not spans:
        return raw
    sentences = []
    for start, end in spans:
        sentence = _sentence_around(text, start, end)
        if sentence not in sentences:
            sentences.append(sentence)
    if len(sentences) == 1:
        return sentences[0]
    return raw


def _mention_spans(text: str, raw: str) -> list[tuple[int, int]]:
    if not raw:
        return []
    spans = []
    start = 0
    while True:
        index = text.find(raw, start)
        if index < 0:
            break
        spans.append((index, index + len(raw)))
        start = index + max(len(raw), 1)
    return spans


def _sentence_around(text: str, start: int, end: int) -> str:
    left = start
    while left > 0:
        previous = text[left - 1]
        if previous in "\n":
            break
        if previous in ".!?" and not _ABBREVIATION.search(text[max(0, left - 5) : left]):
            break
        left -= 1
    right = end
    while right < len(text):
        current = text[right]
        if current in "\n":
            break
        right += 1
        if current in ".!?":
            break
    excerpt = " ".join(text[left:right].split()).strip()
    return excerpt or text[start:end]


def _unique(values: list[Any]) -> list[Any]:
    seen = []
    for value in values:
        if value not in seen:
            seen.append(value)
    return seen


def _coverage(result: dict[str, Any]) -> dict[str, Any]:
    representation = result.get("representation") if isinstance(result.get("representation"), dict) else {}
    pages = representation.get("pages") or []
    blocks = representation.get("blocks") or []
    facts = result.get("facts") or []
    used_blocks = 0
    for block in blocks:
        text = str((block or {}).get("text") or "")
        if not text:
            continue
        if any(
            str(fact.get("source_text") or "") in text or text in str(fact.get("source_text") or "") for fact in facts
        ):
            used_blocks += 1
    return {
        "pages": len(pages),
        "blocks": len(blocks),
        "blocks_with_facts": used_blocks,
        "blocks_without_facts": max(len(blocks) - used_blocks, 0),
        "pages_to_review": sum(1 for page in pages if isinstance(page, dict) and page.get("quality") == "review"),
        "facts": len(facts),
        "relations": len(result.get("relations") or []),
        "events_not_actual": sum(
            1 for fact in facts if fact.get("category") == "event" and fact.get("modality") not in {None, "", "actual"}
        ),
        "unclassified_facts": sum(1 for fact in facts if fact.get("category") in {"place", "amount", "date"}),
    }


def _result(
    facts: list[dict[str, Any]],
    *,
    status: str,
    relations: list[dict[str, Any]] | None = None,
    officers: list[dict[str, Any]] | None = None,
    file_hash: str = "",
    error: str = "",
    reader: str = "",
) -> dict[str, Any]:
    officer_rows = officers or []
    result = {
        "engine": ENGINE_NAME,
        "engine_version": ENGINE_VERSION,
        "rule_version": RULE_VERSION,
        "status": status,
        "names": _unique(
            [fact["normalized_value"] for fact in facts if fact["category"] in {"person", "organization"}]
            + [officer["name"] for officer in officer_rows]
        ),
        "dates": _unique([fact["normalized_value"] for fact in facts if fact["category"] == "date"]),
        "figures": _unique(
            [
                fact["normalized_value"]["amount"]
                if isinstance(fact["normalized_value"], dict) and "amount" in fact["normalized_value"]
                else fact["normalized_value"]
                for fact in facts
                if fact["category"] in {"amount", "percentage"}
            ]
        ),
        "events": _unique([fact["normalized_value"] for fact in facts if fact["category"] == "event"]),
        "facts": facts,
        "relations": relations or [],
        "officers": officer_rows,
    }
    if file_hash:
        result["file_hash"] = file_hash
    if reader:
        result["reader"] = reader
    if error:
        result["error"] = error
    return result
