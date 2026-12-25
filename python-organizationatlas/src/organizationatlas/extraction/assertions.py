"""Versioned claims and evidence derived from extraction results."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Any

ASSERTION_SCHEMA_VERSION = "2.1"
KNOWN_PREDICATES = {
    "holds_role",
    "served_as",
    "appointed_as",
    "occurred_on",
    "dated",
    "holds_stake",
    "mentioned",
    "mentions",
}
ALLOWED_MODALITIES = {
    "actual",
    "decided",
    "authorized",
    "authorised",
    "proposed",
    "planned",
    "conditional",
    "rejected",
    "cancelled",
    "canceled",
    "unknown",
}


def attach_assertions(result: dict[str, Any], pages: list[str] | None = None) -> dict[str, Any]:
    """Attach NLP claims and evidence to an extraction result."""
    claims, evidence = claims_from_result(result, pages or [])
    result["assertion_schema_version"] = ASSERTION_SCHEMA_VERSION
    result["claims"] = claims
    result["evidence"] = evidence
    return finalize_assertions(result, pages or [])


def claims_from_result(result: dict[str, Any], pages: list[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    claims: list[dict[str, Any]] = []
    evidence: list[dict[str, Any]] = []
    _adapt_fact_claims(result, pages, claims, evidence)
    _adapt_relation_claims(result, pages, claims, evidence)
    _adapt_officer_claims(result, pages, claims, evidence)
    _adapt_blocked_mandate_mentions(result, pages, claims, evidence)
    _adapt_mention_evidence(result, pages, evidence)
    return claims, evidence


def _adapt_mention_evidence(
    result: dict[str, Any],
    pages: list[str],
    evidence: list[dict[str, Any]],
) -> None:
    """Keep located person and organization mentions as evidence even without a claim."""
    seen = {str(item.get("quote") or item.get("source_text") or "") for item in evidence}
    for fact in result.get("facts") or []:
        if str(fact.get("category") or "") not in {"person", "organization"}:
            continue
        quote = str(fact.get("normalized_value") or fact.get("value") or "")
        if not quote or quote in seen:
            continue
        located = locate_quote(pages, quote, fact.get("source_page"))
        _add_evidence(evidence, located, quote, fact.get("source_page"))
        seen.add(quote)


def _adapt_fact_claims(
    result: dict[str, Any],
    pages: list[str],
    claims: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
) -> None:
    existing_events = {
        (str(claim.get("subject") or "").casefold(), str(claim.get("source_text") or ""))
        for claim in claims
        if claim.get("predicate") == "mentioned"
    }
    existing_stakes = {
        (str(claim.get("object") or ""), str(claim.get("source_text") or ""))
        for claim in claims
        if claim.get("predicate") == "holds_stake"
    }
    for fact in result.get("facts") or []:
        category = str(fact.get("category") or "")
        value = str(fact.get("normalized_value") or fact.get("value") or "")
        source_text = str(fact.get("source_text") or "")
        if not value:
            continue
        if category == "event" and (value.casefold(), source_text) in existing_events:
            continue
        if category == "percentage" and (value, source_text) in existing_stakes:
            continue
        if category not in {"event", "percentage"}:
            continue
        located = locate_quote(pages, fact.get("source_text") or value, fact.get("source_page"))
        evidence_id = _add_evidence(evidence, located, fact.get("source_text") or value, fact.get("source_page"))
        if category == "event":
            key = (value.casefold(), source_text)
            _add_claim(
                claims,
                subject=value,
                predicate="mentioned",
                obj="",
                modality=normalize_modality(fact.get("modality")),
                origin="nlp",
                page=fact.get("source_page"),
                source_text=source_text,
                evidence_id=evidence_id,
                verification="supported_by_source",
            )
            existing_events.add(key)
        elif category == "percentage":
            key = (value, source_text)
            if key in existing_stakes:
                continue
            _add_claim(
                claims,
                subject="",
                predicate="holds_stake",
                obj=value,
                modality="unknown",
                origin="nlp",
                page=fact.get("source_page"),
                source_text=source_text,
                evidence_id=evidence_id,
                verification="supported_by_source",
                qualifiers={"basis": percentage_basis(source_text, value)},
                polarity="negative" if _negated_holding(source_text) else "",
            )
            existing_stakes.add(key)


def finalize_assertions(result: dict[str, Any], pages: list[str] | None = None) -> dict[str, Any]:
    """Stamp identifiers, entity refs and deterministic verification on claims."""
    pages = list(pages or [])
    if not pages:
        representation = result.get("representation") if isinstance(result.get("representation"), dict) else {}
        pages = [str(page.get("text") or "") for page in representation.get("pages") or [] if isinstance(page, dict)]
    claims = list(result.get("claims") or [])
    evidence = list(result.get("evidence") or [])
    _adapt_fact_claims(result, pages, claims, evidence)
    _adapt_relation_claims(result, pages, claims, evidence)
    _adapt_officer_claims(result, pages, claims, evidence)
    _adapt_blocked_mandate_mentions(result, pages, claims, evidence)
    _fill_stake_subjects(claims, result)
    result["claims"] = claims
    result["evidence"] = evidence
    result["assertion_schema_version"] = ASSERTION_SCHEMA_VERSION
    result["run_id"] = result.get("run_id") or _run_id(result)
    representation = result.get("representation") if isinstance(result.get("representation"), dict) else {}
    representation_id = str(representation.get("representation_id") or result.get("representation_id") or "")
    if representation_id:
        result["representation_id"] = representation_id
    _sync_claims_from_facts(result)
    result["entities"] = _build_entities(result)
    evidence_by_id = {item.get("id"): item for item in evidence if isinstance(item, dict)}
    entity_ids = {(item.get("kind"), str(item.get("label") or "").casefold()): item.get("id") for item in result["entities"]}
    for claim in claims:
        if not isinstance(claim, dict):
            continue
        evidence_id = str(claim.get("evidence_id") or "")
        claim["evidence_refs"] = [evidence_id] if evidence_id else []
        claim["support"] = "explicit" if claim.get("source_text") else "inferred"
        subject_ref = entity_ids.get(("person", str(claim.get("subject") or "").casefold())) or entity_ids.get(
            ("organization", str(claim.get("subject") or "").casefold())
        ) or entity_ids.get(("event", str(claim.get("subject") or "").casefold()))
        object_ref = entity_ids.get(("person", str(claim.get("object") or "").casefold())) or entity_ids.get(
            ("organization", str(claim.get("object") or "").casefold())
        ) or entity_ids.get(("role", str(claim.get("object") or "").casefold()))
        if subject_ref:
            claim["subject_ref"] = subject_ref
        if object_ref:
            claim["object_ref"] = object_ref
        located = evidence_by_id.get(evidence_id) or {}
        if located.get("location_status"):
            claim["location_status"] = located.get("location_status")
        if representation_id:
            claim["representation_id"] = representation_id
        claim["run_id"] = result["run_id"]
        from .verification import verify_claim

        verify_claim(claim)
    _refresh_compatibility_views(result)
    return result


def _adapt_relation_claims(
    result: dict[str, Any],
    pages: list[str],
    claims: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
) -> None:
    existing = {
        (
            str(claim.get("predicate") or ""),
            str(claim.get("subject") or "").casefold(),
            str(claim.get("object") or "").casefold(),
            str(claim.get("source_text") or ""),
        )
        for claim in claims
    }
    existing_mandates = {
        (
            str(claim.get("subject") or "").casefold(),
            str(claim.get("object") or "").casefold(),
            str(claim.get("source_text") or ""),
        )
        for claim in claims
        if claim.get("predicate") in {"holds_role", "appointed_as", "served_as"}
    }
    officer_mentions = {
        (
            str(officer.get("name") or "").casefold(),
            str(officer.get("role") or "").casefold(),
            str(officer.get("source_text") or ""),
        )
        for officer in result.get("officers") or []
    }
    from .factuality import source_blocks_mandate

    for relation in result.get("relations") or []:
        predicate = str(relation.get("relation_type") or "")
        subject = str(relation.get("source") or "")
        obj = str(relation.get("target") or "")
        source_text = str(relation.get("source_text") or "")
        if (
            predicate == "holds_role"
            and source_blocks_mandate(source_text)
            and "nomm" in source_text.casefold()
        ):
            predicate = "appointed_as"
        key = (predicate, subject.casefold(), obj.casefold(), source_text)
        mandate_key = (subject.casefold(), obj.casefold(), source_text)
        if not predicate or key in existing:
            continue
        if predicate in {"holds_role", "appointed_as"} and mandate_key in existing_mandates:
            continue
        located = locate_quote(pages, source_text or subject, relation.get("source_page"))
        evidence_id = _add_evidence(evidence, located, source_text or subject, relation.get("source_page"))
        qualifiers = {}
        status = str(relation.get("status") or "")
        if predicate == "holds_role" and (subject.casefold(), obj.casefold(), source_text) in officer_mentions:
            status = "resolved"
        if status:
            qualifiers["relation_status"] = status
        _add_claim(
            claims,
            subject=subject,
            predicate=predicate,
            obj=obj,
            modality=normalize_modality(relation.get("modality")),
            origin="nlp",
            page=relation.get("source_page"),
            source_text=source_text,
            evidence_id=evidence_id,
            verification="unverified",
            location_status=str(located.get("location_status") or ""),
            qualifiers=qualifiers or None,
        )
        existing.add(key)
        if predicate in {"holds_role", "appointed_as"}:
            existing_mandates.add(mandate_key)


_PERSON_NAME = re.compile(
    r"\b([A-ZÉÈÀÂÎÔÛ][\w'’-]+(?:\s+[A-ZÉÈÀÂÎÔÛ][\w'’-]+)+)\b"
)
_NAME_PREFIX = re.compile(
    r"^(?:si|m|mr|mme|mlle|monsieur|madame|mademoiselle)\.?\s+",
    flags=re.IGNORECASE,
)


def _clean_person_mention(name: str) -> str:
    cleaned = _NAME_PREFIX.sub("", str(name or "")).strip()
    return cleaned if len(cleaned.split()) >= 2 else ""


def _adapt_blocked_mandate_mentions(
    result: dict[str, Any],
    pages: list[str],
    claims: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
) -> None:
    from .factuality import source_blocks_mandate

    existing = {
        (str(claim.get("subject") or "").casefold(), str(claim.get("object") or "").casefold())
        for claim in claims
        if claim.get("predicate") in {"holds_role", "appointed_as", "served_as"}
    }
    roles = [
        str(fact.get("normalized_value") or fact.get("value") or "")
        for fact in result.get("facts") or []
        if fact.get("category") == "role"
    ]
    for page_number, page in enumerate(pages, start=1):
        for sentence in _assertion_sentences(page):
            if not source_blocks_mandate(sentence):
                continue
            names = list(dict.fromkeys(filter(None, (_clean_person_mention(item) for item in _PERSON_NAME.findall(sentence)))))
            matched_roles = [role for role in roles if role and role.casefold() in sentence.casefold()]
            matched_roles = list(dict.fromkeys(matched_roles))
            if len(names) != 1 or len(matched_roles) != 1:
                continue
            name, role = names[0], matched_roles[0]
            if (name.casefold(), role.casefold()) in existing:
                continue
            located = locate_quote(pages, sentence, page_number)
            evidence_id = _add_evidence(evidence, located, sentence, page_number)
            predicate = "appointed_as" if "nomm" in sentence.casefold() else "holds_role"
            _add_claim(
                claims,
                subject=name,
                predicate=predicate,
                obj=role,
                modality="unknown",
                origin="nlp",
                page=located.get("page") or page_number,
                source_text=sentence,
                evidence_id=evidence_id,
                verification="unverified",
                location_status=str(located.get("location_status") or ""),
            )
            existing.add((name.casefold(), role.casefold()))


def _assertion_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text or "")
    return [part.strip() for part in parts if part.strip()]


def _adapt_officer_claims(
    result: dict[str, Any],
    pages: list[str],
    claims: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
) -> None:
    existing = {
        (str(claim.get("subject") or "").casefold(), str(claim.get("object") or "").casefold())
        for claim in claims
        if claim.get("predicate") in {"holds_role", "appointed_as", "served_as"}
    }
    for officer in result.get("officers") or []:
        name = str(officer.get("name") or "").strip()
        role = str(officer.get("role") or "").strip()
        if not name or not role or (name.casefold(), role.casefold()) in existing:
            continue
        located = locate_quote(pages, officer.get("source_text") or name, officer.get("source_page"))
        evidence_id = _add_evidence(evidence, located, officer.get("source_text") or name, officer.get("source_page"))
        _add_claim(
            claims,
            subject=name,
            predicate="holds_role",
            obj=role,
            modality=normalize_modality(officer.get("modality")),
            origin=str(officer.get("origin") or "nlp"),
            page=officer.get("source_page"),
            source_text=str(officer.get("source_text") or ""),
            evidence_id=evidence_id,
            verification="unverified",
            location_status=str(located.get("location_status") or ""),
            qualifiers={
                "mandate": officer.get("mandate") or "",
                "date": officer.get("date") or "",
                "person_kind": officer.get("person_kind") or "",
                "first_name": officer.get("first_name") or "",
                "last_name": officer.get("last_name") or "",
                "denomination": officer.get("denomination") or "",
                "representative": officer.get("representative") or "",
            },
        )
        existing.add((name.casefold(), role.casefold()))


def _build_entities(result: dict[str, Any]) -> list[dict[str, Any]]:
    entities: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def add(kind: str, label: str) -> None:
        key = (kind, label.casefold())
        if not label or key in seen:
            return
        seen.add(key)
        entities.append({"id": f"{kind[0]}{len(entities) + 1}", "kind": kind, "label": label})

    for fact in result.get("facts") or []:
        category = str(fact.get("category") or "")
        value = str(fact.get("normalized_value") or fact.get("value") or "")
        if category in {"person", "organization", "event", "role"}:
            add(category, value)
    for officer in result.get("officers") or []:
        add("person", str(officer.get("name") or ""))
        add("role", str(officer.get("role") or ""))
    for claim in result.get("claims") or []:
        predicate = str(claim.get("predicate") or "")
        if predicate in {"holds_role", "appointed_as", "served_as"}:
            add("person", str(claim.get("subject") or ""))
            add("role", str(claim.get("object") or ""))
        elif predicate == "holds_stake":
            add("person", str(claim.get("subject") or ""))
        elif predicate == "mentioned":
            add("event", str(claim.get("subject") or ""))
    return entities


def _sync_claims_from_facts(result: dict[str, Any]) -> None:
    event_facts = [
        fact
        for fact in result.get("facts") or []
        if fact.get("category") == "event" and fact.get("normalized_value")
    ]
    used_events: set[int] = set()
    officers = {
        (str(officer.get("name") or "").casefold(), str(officer.get("role") or "").casefold()): officer
        for officer in result.get("officers") or []
    }
    for claim in result.get("claims") or []:
        if claim.get("predicate") == "mentioned":
            fact = _matching_event_fact(claim, event_facts, used_events)
            if not fact:
                continue
            if fact.get("modality") and not claim.get("modality"):
                claim["modality"] = fact.get("modality")
            if fact.get("verification") and not claim.get("verification"):
                claim["verification"] = fact.get("verification")
            if fact.get("source_text") and not claim.get("source_text"):
                claim["source_text"] = fact.get("source_text")
        if claim.get("predicate") in {"holds_role", "appointed_as", "served_as"}:
            officer = officers.get(
                (str(claim.get("subject") or "").casefold(), str(claim.get("object") or "").casefold())
            )
            if not officer:
                continue
            qualifiers = dict(claim.get("qualifiers") or {})
            if officer.get("mandate"):
                qualifiers["mandate"] = officer.get("mandate")
            if officer.get("date"):
                qualifiers["date"] = officer.get("date")
            if qualifiers:
                claim["qualifiers"] = qualifiers


def _matching_event_fact(claim: dict[str, Any], facts: list[dict[str, Any]], used: set[int]) -> dict[str, Any] | None:
    subject = str(claim.get("subject") or "").casefold()
    source = str(claim.get("source_text") or "")
    for index, fact in enumerate(facts):
        if index in used:
            continue
        if str(fact.get("normalized_value") or "").casefold() != subject:
            continue
        if source and str(fact.get("source_text") or "") == source:
            used.add(index)
            return fact
    for index, fact in enumerate(facts):
        if index in used:
            continue
        if str(fact.get("normalized_value") or "").casefold() == subject:
            used.add(index)
            return fact
    return None


def _fill_stake_subjects(claims: list[dict[str, Any]], result: dict[str, Any]) -> None:
    names = [
        str(fact.get("normalized_value") or "")
        for fact in result.get("facts") or []
        if fact.get("category") in {"person", "organization"} and fact.get("normalized_value")
    ]
    names.extend(
        str(claim.get("subject") or "")
        for claim in claims
        if claim.get("predicate") in {"holds_role", "appointed_as", "served_as"} and claim.get("subject")
    )
    for claim in claims:
        if claim.get("predicate") != "holds_stake" or claim.get("subject"):
            continue
        source = str(claim.get("source_text") or "")
        matched = [name for name in dict.fromkeys(names) if name and name in source]
        if not matched:
            matched = [name for name in (_clean_person_mention(item) for item in _PERSON_NAME.findall(source)) if name]
        if len(matched) == 1:
            claim["subject"] = matched[0]


def _refresh_compatibility_views(result: dict[str, Any]) -> None:
    """Filter officer and event views from verified claims without inventing promotions."""
    from .engine import _is_ephemeral_role
    from .factuality import mandate_promotable

    claims = [claim for claim in result.get("claims") or [] if isinstance(claim, dict)]
    officers = []
    for officer in result.get("officers") or []:
        name = str(officer.get("name") or "").strip()
        role = str(officer.get("role") or "").strip()
        if not name or not role or _is_ephemeral_role(role):
            continue
        match = _matching_mandate_claim(claims, name, role, str(officer.get("source_text") or ""))
        if match and match.get("verification") in {"contradicted", "unsupported"}:
            continue
        if match and not mandate_promotable(
            str(match.get("source_text") or officer.get("source_text") or ""),
            match.get("modality") or officer.get("modality"),
            origin=str(match.get("origin") or officer.get("origin") or ""),
            name=name,
            role=role,
        ):
            continue
        if not mandate_promotable(
            str(officer.get("source_text") or ""),
            officer.get("modality"),
            origin=str(officer.get("origin") or ""),
            name=name,
            role=role,
        ):
            continue
        officers.append(officer)
    result["officers"] = officers

    mentioned = [claim for claim in claims if claim.get("predicate") == "mentioned"]
    for fact in result.get("facts") or []:
        if fact.get("category") != "event" or fact.get("verification") == "contradicted":
            continue
        subject = str(fact.get("normalized_value") or "").casefold()
        source = str(fact.get("source_text") or "")
        matches = [
            claim
            for claim in mentioned
            if str(claim.get("subject") or "").casefold() == subject
            and (not source or str(claim.get("source_text") or "") == source)
        ]
        if not matches:
            matches = [
                claim
                for claim in mentioned
                if str(claim.get("subject") or "").casefold() == subject
            ]
            sources = {str(claim.get("source_text") or "") for claim in matches}
            if len(sources) > 1:
                continue
        modalities = {str(claim.get("modality") or "") for claim in matches if claim.get("modality")}
        verifications = {str(claim.get("verification") or "") for claim in matches if claim.get("verification")}
        if len(modalities) > 1 or any(claim.get("verification") == "contradicted" for claim in matches):
            fact["verification"] = "contradicted"
            continue
        if len(modalities) == 1:
            fact["modality"] = next(iter(modalities))
        if len(verifications) == 1:
            fact["verification"] = next(iter(verifications))

    relations = []
    for relation in result.get("relations") or []:
        if relation.get("relation_type") != "holds_role":
            relations.append(relation)
            continue
        match = _matching_mandate_claim(
            claims,
            str(relation.get("source") or ""),
            str(relation.get("target") or ""),
            str(relation.get("source_text") or ""),
        )
        updated = dict(relation)
        if match and not _claim_keeps_officer(match, mandate_promotable):
            updated["status"] = "unresolved"
        relations.append(updated)
    result["relations"] = relations


def _matching_mandate_claim(claims: list[dict[str, Any]], name: str, role: str, source_text: str) -> dict[str, Any] | None:
    candidates = [
        claim
        for claim in claims
        if claim.get("predicate") in {"holds_role", "appointed_as", "served_as"}
        and str(claim.get("subject") or "").casefold() == name.casefold()
        and str(claim.get("object") or "").casefold() == role.casefold()
    ]
    if source_text:
        sourced = [claim for claim in candidates if str(claim.get("source_text") or "") == source_text]
        if sourced:
            return sourced[0]
    return candidates[0] if candidates else None


def _claim_keeps_officer(claim: dict[str, Any], mandate_promotable) -> bool:
    if claim.get("verification") in {"contradicted", "unsupported"}:
        return False
    if (claim.get("qualifiers") or {}).get("relation_status") == "unresolved":
        return False
    return mandate_promotable(
        str(claim.get("source_text") or ""),
        claim.get("modality"),
        origin=str(claim.get("origin") or ""),
        name=str(claim.get("subject") or ""),
        role=str(claim.get("object") or ""),
    )


def _run_id(result: dict[str, Any]) -> str:
    representation = result.get("representation") if isinstance(result.get("representation"), dict) else {}
    material = "|".join(
        [
            str(result.get("file_hash") or ""),
            str(result.get("engine_version") or ""),
            str(result.get("rule_version") or ""),
            str(representation.get("representation_id") or ""),
            str(result.get("mode") or ""),
        ]
    )
    return hashlib.sha256(material.encode()).hexdigest()[:16]


def locate_quote(pages: list[str], quote: Any, page_hint: Any = None) -> dict[str, Any]:
    """Locate a quote and mark repeated matches as ambiguous."""
    needle = str(quote or "").strip()
    matches = []
    if needle:
        for index, page in enumerate(pages, start=1):
            seen = set()
            found = _quote_spans(page, needle)
            for start, end in found:
                key = (start, end)
                if key in seen:
                    continue
                seen.add(key)
                matches.append({"page": index, "start": start, "end": end, "exact_quote": needle})
            folded_page, index_map = _fold_with_map(page)
            folded_needle, _needle_map = _fold_with_map(needle)
            folded = _quote_spans(folded_page, folded_needle)
            for start, end in folded:
                if not (
                    start < len(index_map)
                    and end - 1 < len(index_map)
                    and 0 <= index_map[start] < index_map[end - 1] + 1 <= len(page)
                ):
                    continue
                mapped = (index_map[start], index_map[end - 1] + 1)
                if mapped in seen:
                    continue
                seen.add(mapped)
                matches.append(
                    {
                        "page": index,
                        "start": mapped[0],
                        "end": mapped[1],
                        "exact_quote": needle,
                    }
                )
    hinted = _page_hint(page_hint)
    if hinted is not None:
        hinted_matches = [item for item in matches if item["page"] == hinted]
        if len(hinted_matches) == 1:
            match = hinted_matches[0]
            return {**match, "location_status": "located", "matches": hinted_matches}
        if len(hinted_matches) > 1:
            return {
                "page": None,
                "start": None,
                "end": None,
                "exact_quote": needle,
                "location_status": "ambiguous",
                "matches": hinted_matches,
            }
    if len(matches) == 1:
        return {**matches[0], "location_status": "located", "matches": matches}
    if len(matches) > 1:
        return {
            "page": None,
            "start": None,
            "end": None,
            "exact_quote": needle,
            "location_status": "ambiguous",
            "matches": matches,
        }
    return {
        "page": hinted,
        "start": None,
        "end": None,
        "exact_quote": needle,
        "location_status": "unlocated",
        "matches": [],
    }


def _fold_with_map(text: str) -> tuple[str, list[int]]:
    """Normalize whitespace, Unicode and hyphenation, mapping back to the original string."""
    chars: list[str] = []
    mapping: list[int] = []
    pending_space = False
    started = False
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char == "-" and index + 1 < length and text[index + 1] in "\r\n":
            index += 1
            while index < length and text[index] in "\r\n":
                index += 1
            continue
        if char.isspace():
            if started:
                pending_space = True
            index += 1
            continue
        decomposed = unicodedata.normalize("NFKD", char)
        base = "".join(item for item in decomposed if not unicodedata.combining(item))
        if not base:
            index += 1
            continue
        if pending_space:
            chars.append(" ")
            mapping.append(index)
            pending_space = False
        started = True
        for item in base:
            chars.append(item)
            mapping.append(index)
        index += 1
    return "".join(chars), mapping


def _quote_spans(text: str, needle: str) -> list[tuple[int, int]]:
    if not needle:
        return []
    spans = []
    start = 0
    while True:
        index = text.find(needle, start)
        if index < 0:
            break
        spans.append((index, index + len(needle)))
        start = index + max(len(needle), 1)
    return spans


def _negated_holding(excerpt: str) -> bool:
    text = excerpt or ""
    return bool(
        re.search(
            r"\b(?:ne\s+(?:détient|detient|détiennent|detiennent|possède|possede|possèdent|possedent)\s+pas|"
            r"n['’](?:en\s+)?(?:détient|detient|possède|possede)\s+pas)\b",
            text,
            flags=re.IGNORECASE,
        )
    )


def percentage_basis(excerpt: str, percentage: str) -> str:
    from .values import percentage_span

    text = excerpt or ""
    span = percentage_span(text, percentage)
    if span is None:
        window = text.casefold()
    else:
        window = text[span[0] : span[1] + 48].casefold()
    stop = window.find(" et ")
    if stop >= 0:
        window = window[:stop]
    if re.search(r"droits?\s+de\s+vote|\bvotes?\b", window):
        return "voting_rights"
    if "capital" in window:
        return "capital"
    return "holding"


def normalize_modality(modality: Any) -> str:
    value = str(modality or "").strip().casefold()
    if value == "authorised":
        return "authorized"
    if value in ALLOWED_MODALITIES:
        return value
    return "unknown"


def add_claim(
    claims: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
    *,
    pages: list[str],
    subject: str,
    predicate: str,
    obj: str,
    modality: str,
    origin: str,
    page: Any,
    source_text: str,
    verification: str,
    kind: str = "",
    qualifiers: dict[str, Any] | None = None,
    polarity: str = "",
) -> dict[str, Any]:
    located = locate_quote(pages, source_text or subject, page)
    evidence_id = _add_evidence(evidence, located, source_text or subject, page)
    return _add_claim(
        claims,
        subject=subject,
        predicate=predicate,
        obj=obj,
        modality=normalize_modality(modality),
        origin=origin,
        page=located.get("page") or page,
        source_text=source_text,
        evidence_id=evidence_id,
        verification=verification,
        kind=kind,
        qualifiers=qualifiers,
        location_status=str(located.get("location_status") or ""),
        polarity=polarity,
    )


def _add_claim(
    claims: list[dict[str, Any]],
    *,
    subject: str,
    predicate: str,
    obj: str,
    modality: str,
    origin: str,
    page: Any,
    source_text: str,
    evidence_id: str,
    verification: str,
    kind: str = "",
    qualifiers: dict[str, Any] | None = None,
    location_status: str = "",
    polarity: str = "",
) -> dict[str, Any]:
    claim = {
        "id": f"c{len(claims) + 1}",
        "subject": subject,
        "predicate": predicate,
        "object": obj,
        "modality": modality,
        "origin": origin,
        "verification": verification,
        "source_page": page,
        "source_text": source_text,
        "evidence_id": evidence_id,
    }
    if polarity:
        claim["polarity"] = polarity
    if kind:
        claim["kind"] = kind
    if qualifiers:
        claim["qualifiers"] = qualifiers
    if location_status:
        claim["location_status"] = location_status
    claims.append(claim)
    return claim


def _add_evidence(
    evidence: list[dict[str, Any]],
    located: dict[str, Any],
    quote: Any,
    page: Any,
) -> str:
    evidence_id = f"ev{len(evidence) + 1}"
    evidence.append(
        {
            "id": evidence_id,
            "page": located.get("page") or page,
            "exact_quote": located.get("exact_quote") or str(quote or ""),
            "start": located.get("start"),
            "end": located.get("end"),
            "location_status": located.get("location_status") or "unlocated",
            "matches": located.get("matches") or [],
        }
    )
    return evidence_id


def _page_hint(page_hint: Any) -> int | None:
    if isinstance(page_hint, int) and page_hint >= 1:
        return page_hint
    if isinstance(page_hint, str) and page_hint.isdigit():
        return int(page_hint)
    return None
