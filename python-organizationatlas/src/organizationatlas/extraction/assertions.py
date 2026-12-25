"""Versioned claims and evidence derived from extraction results."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Any

ASSERTION_SCHEMA_VERSION = "2.2"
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


def _existing_event_keys(claims: list[dict[str, Any]]) -> set[tuple[str, str]]:
    return {
        (str(claim.get("subject") or "").casefold(), str(claim.get("source_text") or ""))
        for claim in claims
        if claim.get("predicate") == "mentioned"
    }


def _existing_stake_keys(claims: list[dict[str, Any]]) -> set[tuple[str, str]]:
    return {
        (str(claim.get("object") or ""), str(claim.get("source_text") or ""))
        for claim in claims
        if claim.get("predicate") == "holds_stake"
    }


def _fact_claim_value(fact: dict[str, Any]) -> str:
    return str(fact.get("normalized_value") or fact.get("value") or "")


def _skip_fact_claim(
    fact: dict[str, Any],
    existing_events: set[tuple[str, str]],
    existing_stakes: set[tuple[str, str]],
) -> bool:
    category = str(fact.get("category") or "")
    value = _fact_claim_value(fact)
    source_text = str(fact.get("source_text") or "")
    if not value:
        return True
    if category == "event" and (value.casefold(), source_text) in existing_events:
        return True
    if category == "percentage" and (value, source_text) in existing_stakes:
        return True
    return category not in {"event", "percentage"}


def _adapt_event_fact_claim(
    fact: dict[str, Any],
    claims: list[dict[str, Any]],
    evidence_id: str,
    existing_events: set[tuple[str, str]],
) -> None:
    value = _fact_claim_value(fact)
    source_text = str(fact.get("source_text") or "")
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
    existing_events.add((value.casefold(), source_text))


def _adapt_percentage_fact_claim(
    fact: dict[str, Any],
    claims: list[dict[str, Any]],
    evidence_id: str,
    existing_stakes: set[tuple[str, str]],
) -> None:
    value = _fact_claim_value(fact)
    source_text = str(fact.get("source_text") or "")
    key = (value, source_text)
    if key in existing_stakes:
        return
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


def _adapt_fact_claims(
    result: dict[str, Any],
    pages: list[str],
    claims: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
) -> None:
    existing_events = _existing_event_keys(claims)
    existing_stakes = _existing_stake_keys(claims)
    for fact in result.get("facts") or []:
        if _skip_fact_claim(fact, existing_events, existing_stakes):
            continue
        value = _fact_claim_value(fact)
        located = locate_quote(pages, fact.get("source_text") or value, fact.get("source_page"))
        evidence_id = _add_evidence(evidence, located, fact.get("source_text") or value, fact.get("source_page"))
        category = str(fact.get("category") or "")
        if category == "event":
            _adapt_event_fact_claim(fact, claims, evidence_id, existing_events)
        elif category == "percentage":
            _adapt_percentage_fact_claim(fact, claims, evidence_id, existing_stakes)


def _assertion_pages(result: dict[str, Any], pages: list[str] | None) -> list[str]:
    resolved = list(pages or [])
    if resolved:
        return resolved
    raw_representation = result.get("representation")
    representation = raw_representation if isinstance(raw_representation, dict) else {}
    return [str(page.get("text") or "") for page in representation.get("pages") or [] if isinstance(page, dict)]


def _representation_id(result: dict[str, Any]) -> str:
    raw_representation = result.get("representation")
    representation = raw_representation if isinstance(raw_representation, dict) else {}
    return str(representation.get("representation_id") or result.get("representation_id") or "")


def _entity_id_map(entities: list[dict[str, Any]]) -> dict[tuple[Any, str], Any]:
    return {(item.get("kind"), str(item.get("label") or "").casefold()): item.get("id") for item in entities}


def _claim_entity_ref(entity_ids: dict[tuple[Any, str], Any], value: str, kinds: tuple[str, ...]) -> Any:
    folded = str(value or "").casefold()
    for kind in kinds:
        found = entity_ids.get((kind, folded))
        if found:
            return found
    return None


def _stamp_claim_identity(
    claim: dict[str, Any],
    evidence_by_id: dict[Any, dict[str, Any]],
    entity_ids: dict[tuple[Any, str], Any],
    representation_id: str,
    run_id: str,
) -> None:
    evidence_id = str(claim.get("evidence_id") or "")
    claim["evidence_refs"] = [evidence_id] if evidence_id else []
    claim["support"] = "explicit" if claim.get("source_text") else "inferred"
    subject_ref = _claim_entity_ref(entity_ids, str(claim.get("subject") or ""), ("person", "organization", "event"))
    object_ref = _claim_entity_ref(entity_ids, str(claim.get("object") or ""), ("person", "organization", "role"))
    if subject_ref:
        claim["subject_ref"] = subject_ref
    if object_ref:
        claim["object_ref"] = object_ref
    located = evidence_by_id.get(evidence_id) or {}
    if located.get("location_status"):
        claim["location_status"] = located.get("location_status")
    if representation_id:
        claim["representation_id"] = representation_id
    claim["run_id"] = run_id


def _stamp_claims(
    claims: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
    entities: list[dict[str, Any]],
    representation_id: str,
    run_id: str,
) -> None:
    evidence_by_id = {item.get("id"): item for item in evidence if isinstance(item, dict)}
    entity_ids = _entity_id_map(entities)
    from .verification import verify_claim

    for claim in claims:
        if not isinstance(claim, dict):
            continue
        _stamp_claim_identity(claim, evidence_by_id, entity_ids, representation_id, run_id)
        verify_claim(claim)


def finalize_assertions(result: dict[str, Any], pages: list[str] | None = None) -> dict[str, Any]:
    """Stamp identifiers, entity refs and deterministic verification on claims."""
    pages = _assertion_pages(result, pages)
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
    representation_id = _representation_id(result)
    if representation_id:
        result["representation_id"] = representation_id
    _sync_claims_from_facts(result)
    result["entities"] = _build_entities(result)
    _stamp_claims(claims, evidence, result["entities"], representation_id, result["run_id"])
    _refresh_compatibility_views(result)
    return result


def _relation_claim_keys(claims: list[dict[str, Any]]) -> set[tuple[str, str, str, str]]:
    return {
        (
            str(claim.get("predicate") or ""),
            str(claim.get("subject") or "").casefold(),
            str(claim.get("object") or "").casefold(),
            str(claim.get("source_text") or ""),
        )
        for claim in claims
    }


def _mandate_claim_keys(claims: list[dict[str, Any]]) -> set[tuple[str, str, str]]:
    return {
        (
            str(claim.get("subject") or "").casefold(),
            str(claim.get("object") or "").casefold(),
            str(claim.get("source_text") or ""),
        )
        for claim in claims
        if claim.get("predicate") in {"holds_role", "appointed_as", "served_as"}
    }


def _officer_mention_keys(result: dict[str, Any]) -> set[tuple[str, str, str]]:
    return {
        (
            str(officer.get("name") or "").casefold(),
            str(officer.get("role") or "").casefold(),
            str(officer.get("source_text") or ""),
        )
        for officer in result.get("officers") or []
    }


def _relation_claim_predicate(relation: dict[str, Any]) -> str:
    from .factuality import source_blocks_mandate

    predicate = str(relation.get("relation_type") or "")
    source_text = str(relation.get("source_text") or "")
    if predicate == "holds_role" and source_blocks_mandate(source_text) and "nomm" in source_text.casefold():
        return "appointed_as"
    return predicate


def _skip_relation_claim(
    predicate: str,
    key: tuple[str, str, str, str],
    mandate_key: tuple[str, str, str],
    existing: set[tuple[str, str, str, str]],
    existing_mandates: set[tuple[str, str, str]],
) -> bool:
    if not predicate or key in existing:
        return True
    return predicate in {"holds_role", "appointed_as"} and mandate_key in existing_mandates


def _relation_claim_qualifiers(
    predicate: str,
    subject: str,
    obj: str,
    source_text: str,
    status: str,
    officer_mentions: set[tuple[str, str, str]],
) -> dict[str, Any] | None:
    if predicate == "holds_role" and (subject.casefold(), obj.casefold(), source_text) in officer_mentions:
        status = "resolved"
    if status:
        return {"relation_status": status}
    return None


def _adapt_one_relation_claim(
    relation: dict[str, Any],
    pages: list[str],
    claims: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
    existing: set[tuple[str, str, str, str]],
    existing_mandates: set[tuple[str, str, str]],
    officer_mentions: set[tuple[str, str, str]],
) -> None:
    predicate = _relation_claim_predicate(relation)
    subject = str(relation.get("source") or "")
    obj = str(relation.get("target") or "")
    source_text = str(relation.get("source_text") or "")
    key = (predicate, subject.casefold(), obj.casefold(), source_text)
    mandate_key = (subject.casefold(), obj.casefold(), source_text)
    if _skip_relation_claim(predicate, key, mandate_key, existing, existing_mandates):
        return
    located = locate_quote(pages, source_text or subject, relation.get("source_page"))
    evidence_id = _add_evidence(evidence, located, source_text or subject, relation.get("source_page"))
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
        qualifiers=_relation_claim_qualifiers(
            predicate,
            subject,
            obj,
            source_text,
            str(relation.get("status") or ""),
            officer_mentions,
        ),
    )
    existing.add(key)
    if predicate in {"holds_role", "appointed_as"}:
        existing_mandates.add(mandate_key)


def _adapt_relation_claims(
    result: dict[str, Any],
    pages: list[str],
    claims: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
) -> None:
    existing = _relation_claim_keys(claims)
    existing_mandates = _mandate_claim_keys(claims)
    officer_mentions = _officer_mention_keys(result)
    for relation in result.get("relations") or []:
        _adapt_one_relation_claim(relation, pages, claims, evidence, existing, existing_mandates, officer_mentions)


_PERSON_NAME = re.compile(r"\b([A-ZÉÈÀÂÎÔÛ][\w'’-]+(?:\s+[A-ZÉÈÀÂÎÔÛ][\w'’-]+)+)\b")
_NAME_PREFIX = re.compile(
    r"^(?:si|m|mr|mme|mlle|monsieur|madame|mademoiselle)\.?\s+",
    flags=re.IGNORECASE,
)


def _clean_person_mention(name: str) -> str:
    cleaned = _NAME_PREFIX.sub("", str(name or "")).strip()
    return cleaned if len(cleaned.split()) >= 2 else ""


def _mandate_pair_keys(claims: list[dict[str, Any]]) -> set[tuple[str, str]]:
    return {
        (str(claim.get("subject") or "").casefold(), str(claim.get("object") or "").casefold())
        for claim in claims
        if claim.get("predicate") in {"holds_role", "appointed_as", "served_as"}
    }


def _role_fact_values(result: dict[str, Any]) -> list[str]:
    return [
        str(fact.get("normalized_value") or fact.get("value") or "")
        for fact in result.get("facts") or []
        if fact.get("category") == "role"
    ]


def _sentence_person_names(sentence: str) -> list[str]:
    return list(dict.fromkeys(filter(None, (_clean_person_mention(item) for item in _PERSON_NAME.findall(sentence)))))


def _sentence_matched_roles(sentence: str, roles: list[str]) -> list[str]:
    matched_roles = [role for role in roles if role and role.casefold() in sentence.casefold()]
    return list(dict.fromkeys(matched_roles))


def _blocked_mandate_pair(sentence: str, roles: list[str]) -> tuple[str, str] | None:
    names = _sentence_person_names(sentence)
    matched_roles = _sentence_matched_roles(sentence, roles)
    if len(names) != 1 or len(matched_roles) != 1:
        return None
    return names[0], matched_roles[0]


def _add_blocked_mandate_claim(
    pages: list[str],
    claims: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
    sentence: str,
    page_number: int,
    name: str,
    role: str,
) -> None:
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


def _adapt_blocked_mandate_mentions(
    result: dict[str, Any],
    pages: list[str],
    claims: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
) -> None:
    from .factuality import source_blocks_mandate

    existing = _mandate_pair_keys(claims)
    roles = _role_fact_values(result)
    for page_number, page in enumerate(pages, start=1):
        for sentence in _assertion_sentences(page):
            if not source_blocks_mandate(sentence):
                continue
            pair = _blocked_mandate_pair(sentence, roles)
            if pair is None:
                continue
            name, role = pair
            if (name.casefold(), role.casefold()) in existing:
                continue
            _add_blocked_mandate_claim(pages, claims, evidence, sentence, page_number, name, role)
            existing.add((name.casefold(), role.casefold()))


def _assertion_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text or "")
    return [part.strip() for part in parts if part.strip()]


def _officer_claim_qualifiers(officer: dict[str, Any]) -> dict[str, Any]:
    return {
        "mandate": officer.get("mandate") or "",
        "date": officer.get("date") or "",
        "person_kind": officer.get("person_kind") or "",
        "first_name": officer.get("first_name") or "",
        "last_name": officer.get("last_name") or "",
        "denomination": officer.get("denomination") or "",
        "representative": officer.get("representative") or "",
    }


def _adapt_one_officer_claim(
    officer: dict[str, Any],
    pages: list[str],
    claims: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
    existing: set[tuple[str, str]],
) -> None:
    name = str(officer.get("name") or "").strip()
    role = str(officer.get("role") or "").strip()
    if not name or not role or (name.casefold(), role.casefold()) in existing:
        return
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
        qualifiers=_officer_claim_qualifiers(officer),
    )
    existing.add((name.casefold(), role.casefold()))


def _adapt_officer_claims(
    result: dict[str, Any],
    pages: list[str],
    claims: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
) -> None:
    existing = _mandate_pair_keys(claims)
    for officer in result.get("officers") or []:
        _adapt_one_officer_claim(officer, pages, claims, evidence, existing)


def _add_entity(
    entities: list[dict[str, Any]],
    seen: set[tuple[str, str]],
    kind: str,
    label: str,
) -> None:
    key = (kind, label.casefold())
    if not label or key in seen:
        return
    seen.add(key)
    entities.append({"id": f"{kind[0]}{len(entities) + 1}", "kind": kind, "label": label})


def _add_fact_entities(result: dict[str, Any], entities: list[dict[str, Any]], seen: set[tuple[str, str]]) -> None:
    for fact in result.get("facts") or []:
        category = str(fact.get("category") or "")
        value = str(fact.get("normalized_value") or fact.get("value") or "")
        if category in {"person", "organization", "event", "role"}:
            _add_entity(entities, seen, category, value)


def _add_officer_entities(result: dict[str, Any], entities: list[dict[str, Any]], seen: set[tuple[str, str]]) -> None:
    for officer in result.get("officers") or []:
        _add_entity(entities, seen, "person", str(officer.get("name") or ""))
        _add_entity(entities, seen, "role", str(officer.get("role") or ""))


def _add_claim_entities(result: dict[str, Any], entities: list[dict[str, Any]], seen: set[tuple[str, str]]) -> None:
    for claim in result.get("claims") or []:
        predicate = str(claim.get("predicate") or "")
        if predicate in {"holds_role", "appointed_as", "served_as"}:
            _add_entity(entities, seen, "person", str(claim.get("subject") or ""))
            _add_entity(entities, seen, "role", str(claim.get("object") or ""))
        elif predicate == "holds_stake":
            _add_entity(entities, seen, "person", str(claim.get("subject") or ""))
        elif predicate == "mentioned":
            _add_entity(entities, seen, "event", str(claim.get("subject") or ""))


def _build_entities(result: dict[str, Any]) -> list[dict[str, Any]]:
    entities: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    _add_fact_entities(result, entities, seen)
    _add_officer_entities(result, entities, seen)
    _add_claim_entities(result, entities, seen)
    return entities


def _event_facts(result: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        fact for fact in result.get("facts") or [] if fact.get("category") == "event" and fact.get("normalized_value")
    ]


def _officer_lookup(result: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    return {
        (str(officer.get("name") or "").casefold(), str(officer.get("role") or "").casefold()): officer
        for officer in result.get("officers") or []
    }


def _fill_missing_claim_fields(claim: dict[str, Any], fact: dict[str, Any]) -> None:
    if fact.get("modality") and not claim.get("modality"):
        claim["modality"] = fact.get("modality")
    if fact.get("verification") and not claim.get("verification"):
        claim["verification"] = fact.get("verification")
    if fact.get("source_text") and not claim.get("source_text"):
        claim["source_text"] = fact.get("source_text")


def _sync_mentioned_claim(claim: dict[str, Any], event_facts: list[dict[str, Any]], used_events: set[int]) -> None:
    fact = _matching_event_fact(claim, event_facts, used_events)
    if fact:
        _fill_missing_claim_fields(claim, fact)


def _sync_mandate_claim(claim: dict[str, Any], officers: dict[tuple[str, str], dict[str, Any]]) -> None:
    officer = officers.get((str(claim.get("subject") or "").casefold(), str(claim.get("object") or "").casefold()))
    if not officer:
        return
    qualifiers = dict(claim.get("qualifiers") or {})
    if officer.get("mandate"):
        qualifiers["mandate"] = officer.get("mandate")
    if officer.get("date"):
        qualifiers["date"] = officer.get("date")
    if qualifiers:
        claim["qualifiers"] = qualifiers


def _sync_claims_from_facts(result: dict[str, Any]) -> None:
    event_facts = _event_facts(result)
    used_events: set[int] = set()
    officers = _officer_lookup(result)
    for claim in result.get("claims") or []:
        if claim.get("predicate") == "mentioned":
            _sync_mentioned_claim(claim, event_facts, used_events)
        if claim.get("predicate") in {"holds_role", "appointed_as", "served_as"}:
            _sync_mandate_claim(claim, officers)


def _unused_event_fact(index: int, fact: dict[str, Any], used: set[int], subject: str) -> bool:
    if index in used:
        return False
    return str(fact.get("normalized_value") or "").casefold() == subject


def _matching_event_fact(claim: dict[str, Any], facts: list[dict[str, Any]], used: set[int]) -> dict[str, Any] | None:
    subject = str(claim.get("subject") or "").casefold()
    source = str(claim.get("source_text") or "")
    for index, fact in enumerate(facts):
        if not _unused_event_fact(index, fact, used, subject):
            continue
        if source and str(fact.get("source_text") or "") == source:
            used.add(index)
            return fact
    for index, fact in enumerate(facts):
        if _unused_event_fact(index, fact, used, subject):
            used.add(index)
            return fact
    return None


def _stake_subject_names(claims: list[dict[str, Any]], result: dict[str, Any]) -> list[str]:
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
    return names


def _matched_stake_names(names: list[str], source: str) -> list[str]:
    from .values import mention_in_source

    matched = [name for name in dict.fromkeys(names) if name and mention_in_source(name, source)]
    if matched:
        return matched
    return [name for name in (_clean_person_mention(item) for item in _PERSON_NAME.findall(source)) if name]


def _linked_stake_names(matched: list[str], source: str, percentage: str) -> list[str]:
    from .relations import holding_relation

    return [name for name in matched if holding_relation(source, name, percentage)["status"] == "supported"]


def _fill_one_stake_subject(claim: dict[str, Any], names: list[str]) -> None:
    if claim.get("predicate") != "holds_stake" or claim.get("subject"):
        return
    source = str(claim.get("source_text") or "")
    matched = _matched_stake_names(names, source)
    if len(matched) == 1:
        claim["subject"] = matched[0]
        return
    linked = _linked_stake_names(matched, source, str(claim.get("object") or ""))
    if len(linked) == 1:
        claim["subject"] = linked[0]


def _fill_stake_subjects(claims: list[dict[str, Any]], result: dict[str, Any]) -> None:
    names = _stake_subject_names(claims, result)
    for claim in claims:
        _fill_one_stake_subject(claim, names)


def _dict_claims(result: dict[str, Any]) -> list[dict[str, Any]]:
    return [claim for claim in result.get("claims") or [] if isinstance(claim, dict)]


def _officer_leaving(mandate: str, match: dict[str, Any] | None) -> bool:
    return mandate == "leaving" or bool(match and match.get("predicate") == "served_as")


def _officer_cessation_ok(source: str, name: str, role: str) -> bool:
    from .relations import cessation_supported

    return cessation_supported(source, name, role)


def _match_mandate_promotable(
    match: dict[str, Any], officer: dict[str, Any], source: str, name: str, role: str
) -> bool:
    from .factuality import mandate_promotable

    return mandate_promotable(
        source,
        match.get("modality") or officer.get("modality"),
        origin=str(match.get("origin") or officer.get("origin") or ""),
        name=name,
        role=role,
    )


def _officer_row_promotable(officer: dict[str, Any], name: str, role: str) -> bool:
    from .factuality import mandate_promotable

    return mandate_promotable(
        str(officer.get("source_text") or ""),
        officer.get("modality"),
        origin=str(officer.get("origin") or ""),
        name=name,
        role=role,
    )


def _officer_identity(officer: dict[str, Any]) -> tuple[str, str] | None:
    from .engine import _is_ephemeral_role

    name = str(officer.get("name") or "").strip()
    role = str(officer.get("role") or "").strip()
    if not name or not role or _is_ephemeral_role(role):
        return None
    return name, role


def _keep_existing_officer(officer: dict[str, Any], claims: list[dict[str, Any]]) -> bool:
    identity = _officer_identity(officer)
    if identity is None:
        return False
    name, role = identity
    match = _matching_mandate_claim(claims, name, role, str(officer.get("source_text") or ""))
    if match and match.get("verification") in {"contradicted", "unsupported"}:
        return False
    mandate = str((match or officer).get("mandate") or officer.get("mandate") or "")
    source = str((match or {}).get("source_text") or officer.get("source_text") or "")
    if _officer_leaving(mandate, match):
        return _officer_cessation_ok(source, name, role)
    if match and not _match_mandate_promotable(match, officer, source, name, role):
        return False
    return _officer_row_promotable(officer, name, role)


def _retained_officers(result: dict[str, Any], claims: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [officer for officer in result.get("officers") or [] if _keep_existing_officer(officer, claims)]


def _officer_pair_keys(officers: list[dict[str, Any]]) -> set[tuple[str, str]]:
    return {
        (str(officer.get("name") or "").casefold(), str(officer.get("role") or "").casefold()) for officer in officers
    }


def _officer_from_claim(claim: dict[str, Any]) -> dict[str, Any]:
    qualifiers = claim.get("qualifiers") or {}
    return {
        "name": str(claim.get("subject") or "").strip(),
        "role": str(claim.get("object") or "").strip(),
        "mandate": qualifiers.get("mandate") or "current",
        "person_kind": qualifiers.get("person_kind") or "natural",
        "first_name": qualifiers.get("first_name") or "",
        "last_name": qualifiers.get("last_name") or "",
        "denomination": qualifiers.get("denomination") or "",
        "representative": qualifiers.get("representative") or "",
        "source_page": claim.get("source_page"),
        "source_text": claim.get("source_text") or "",
    }


def _claim_adds_officer(claim: dict[str, Any], seen: set[tuple[str, str]]) -> bool:
    from .engine import _is_ephemeral_role
    from .factuality import mandate_promotable

    if claim.get("predicate") not in {"holds_role", "appointed_as", "served_as"}:
        return False
    if not _claim_keeps_officer(claim, mandate_promotable):
        return False
    name = str(claim.get("subject") or "").strip()
    role = str(claim.get("object") or "").strip()
    key = (name.casefold(), role.casefold())
    return bool(name and role and key not in seen and not _is_ephemeral_role(role))


def _append_officers_from_claims(officers: list[dict[str, Any]], claims: list[dict[str, Any]]) -> None:
    seen = _officer_pair_keys(officers)
    for claim in claims:
        if not _claim_adds_officer(claim, seen):
            continue
        officers.append(_officer_from_claim(claim))
        seen.add(
            (str(claim.get("subject") or "").strip().casefold(), str(claim.get("object") or "").strip().casefold())
        )


def _mentioned_claims(claims: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [claim for claim in claims if claim.get("predicate") == "mentioned"]


def _event_claim_matches(mentioned: list[dict[str, Any]], subject: str, source: str) -> list[dict[str, Any]]:
    matches = [
        claim
        for claim in mentioned
        if str(claim.get("subject") or "").casefold() == subject
        and (not source or str(claim.get("source_text") or "") == source)
    ]
    if matches:
        return matches
    fallback = [claim for claim in mentioned if str(claim.get("subject") or "").casefold() == subject]
    sources = {str(claim.get("source_text") or "") for claim in fallback}
    if len(sources) > 1:
        return []
    return fallback


def _event_matches_contradicted(matches: list[dict[str, Any]], modalities: set[str]) -> bool:
    return len(modalities) > 1 or any(claim.get("verification") == "contradicted" for claim in matches)


def _skip_event_refresh(fact: dict[str, Any]) -> bool:
    return fact.get("category") != "event" or fact.get("verification") == "contradicted"


def _apply_event_match_fields(fact: dict[str, Any], matches: list[dict[str, Any]]) -> None:
    modalities = {str(claim.get("modality") or "") for claim in matches if claim.get("modality")}
    verifications = {str(claim.get("verification") or "") for claim in matches if claim.get("verification")}
    if _event_matches_contradicted(matches, modalities):
        fact["verification"] = "contradicted"
        return
    if len(modalities) == 1:
        fact["modality"] = next(iter(modalities))
    if len(verifications) == 1:
        fact["verification"] = next(iter(verifications))


def _refresh_event_fact(fact: dict[str, Any], mentioned: list[dict[str, Any]]) -> None:
    if _skip_event_refresh(fact):
        return
    subject = str(fact.get("normalized_value") or "").casefold()
    source = str(fact.get("source_text") or "")
    matches = _event_claim_matches(mentioned, subject, source)
    if not matches and source:
        return
    _apply_event_match_fields(fact, matches)


def _refresh_event_facts(result: dict[str, Any], claims: list[dict[str, Any]]) -> None:
    mentioned = _mentioned_claims(claims)
    for fact in result.get("facts") or []:
        _refresh_event_fact(fact, mentioned)


def _refresh_holds_role_relation(relation: dict[str, Any], claims: list[dict[str, Any]]) -> dict[str, Any]:
    from .factuality import mandate_promotable

    if relation.get("relation_type") != "holds_role":
        return relation
    match = _matching_mandate_claim(
        claims,
        str(relation.get("source") or ""),
        str(relation.get("target") or ""),
        str(relation.get("source_text") or ""),
    )
    updated = dict(relation)
    if match and not _claim_keeps_officer(match, mandate_promotable):
        updated["status"] = "unresolved"
    return updated


def _refresh_compatibility_views(result: dict[str, Any]) -> None:
    """Filter officer and event views from verified claims without inventing promotions."""
    claims = _dict_claims(result)
    officers = _retained_officers(result, claims)
    _append_officers_from_claims(officers, claims)
    result["officers"] = officers
    _refresh_event_facts(result, claims)
    result["relations"] = [_refresh_holds_role_relation(relation, claims) for relation in result.get("relations") or []]


def _matching_mandate_claim(
    claims: list[dict[str, Any]], name: str, role: str, source_text: str
) -> dict[str, Any] | None:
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
    if claim.get("verification") in {"contradicted", "unsupported", "unverified"}:
        return False
    mandate = str((claim.get("qualifiers") or {}).get("mandate") or "")
    if mandate == "leaving" or claim.get("predicate") == "served_as":
        from .relations import cessation_supported

        return cessation_supported(
            str(claim.get("source_text") or ""),
            str(claim.get("subject") or ""),
            str(claim.get("object") or ""),
        )
    return mandate_promotable(
        str(claim.get("source_text") or ""),
        claim.get("modality"),
        origin=str(claim.get("origin") or ""),
        name=str(claim.get("subject") or ""),
        role=str(claim.get("object") or ""),
    )


def _run_id(result: dict[str, Any]) -> str:
    raw_representation = result.get("representation")
    representation = raw_representation if isinstance(raw_representation, dict) else {}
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


def _mapped_quote_span(start: int, end: int, index_map: list[int], page: str) -> tuple[int, int] | None:
    if not (
        start < len(index_map)
        and end - 1 < len(index_map)
        and 0 <= index_map[start] < index_map[end - 1] + 1 <= len(page)
    ):
        return None
    return index_map[start], index_map[end - 1] + 1


def _page_quote_matches(page: str, page_number: int, needle: str) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    seen: set[tuple[int, int]] = set()
    for start, end in _quote_spans(page, needle):
        key = (start, end)
        if key in seen:
            continue
        seen.add(key)
        matches.append({"page": page_number, "start": start, "end": end, "exact_quote": needle})
    folded_page, index_map = _fold_with_map(page)
    folded_needle, _needle_map = _fold_with_map(needle)
    for start, end in _quote_spans(folded_page, folded_needle):
        mapped = _mapped_quote_span(start, end, index_map, page)
        if mapped is None or mapped in seen:
            continue
        seen.add(mapped)
        matches.append({"page": page_number, "start": mapped[0], "end": mapped[1], "exact_quote": needle})
    return matches


def _collect_quote_matches(pages: list[str], needle: str) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    if not needle:
        return matches
    for index, page in enumerate(pages, start=1):
        matches.extend(_page_quote_matches(page, index, needle))
    return matches


def _ambiguous_location(needle: str, matches: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "page": None,
        "start": None,
        "end": None,
        "exact_quote": needle,
        "location_status": "ambiguous",
        "matches": matches,
    }


def _unlocated_location(needle: str, hinted: int | None) -> dict[str, Any]:
    return {
        "page": hinted,
        "start": None,
        "end": None,
        "exact_quote": needle,
        "location_status": "unlocated",
        "matches": [],
    }


def _resolve_quote_matches(needle: str, matches: list[dict[str, Any]], hinted: int | None) -> dict[str, Any]:
    if hinted is not None:
        hinted_matches = [item for item in matches if item["page"] == hinted]
        if len(hinted_matches) == 1:
            return {**hinted_matches[0], "location_status": "located", "matches": hinted_matches}
        if len(hinted_matches) > 1:
            return _ambiguous_location(needle, hinted_matches)
    if len(matches) == 1:
        return {**matches[0], "location_status": "located", "matches": matches}
    if len(matches) > 1:
        return _ambiguous_location(needle, matches)
    return _unlocated_location(needle, hinted)


def locate_quote(pages: list[str], quote: Any, page_hint: Any = None) -> dict[str, Any]:
    """Locate a quote and mark repeated matches as ambiguous."""
    needle = str(quote or "").strip()
    return _resolve_quote_matches(needle, _collect_quote_matches(pages, needle), _page_hint(page_hint))


def _skip_hyphen_break(text: str, index: int) -> int | None:
    length = len(text)
    if not (text[index] == "-" and index + 1 < length and text[index + 1] in "\r\n"):
        return None
    index += 1
    while index < length and text[index] in "\r\n":
        index += 1
    return index


def _fold_base(char: str) -> str:
    decomposed = unicodedata.normalize("NFKD", char)
    return "".join(item for item in decomposed if not unicodedata.combining(item))


def _append_folded(
    chars: list[str],
    mapping: list[int],
    base: str,
    index: int,
    pending_space: bool,
) -> bool:
    if pending_space:
        chars.append(" ")
        mapping.append(index)
    for item in base:
        chars.append(item)
        mapping.append(index)
    return False


def _fold_with_map(text: str) -> tuple[str, list[int]]:
    """Normalize whitespace, Unicode and hyphenation, mapping back to the original string."""
    chars: list[str] = []
    mapping: list[int] = []
    pending_space = False
    started = False
    index = 0
    length = len(text)
    while index < length:
        skipped = _skip_hyphen_break(text, index)
        if skipped is not None:
            index = skipped
            continue
        char = text[index]
        if char.isspace():
            if started:
                pending_space = True
            index += 1
            continue
        base = _fold_base(char)
        if not base:
            index += 1
            continue
        pending_space = _append_folded(chars, mapping, base, index, pending_space)
        started = True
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


def _percentage_window(excerpt: str, percentage: str) -> str:
    from .values import percentage_span

    text = excerpt or ""
    span = percentage_span(text, percentage)
    window = text.casefold() if span is None else text[span[0] : span[1] + 48].casefold()
    stop = window.find(" et ")
    if stop >= 0:
        return window[:stop]
    return window


def percentage_basis(excerpt: str, percentage: str) -> str:
    window = _percentage_window(excerpt, percentage)
    if re.search(r"droits?\s+de\s+vote|\bvotes?\b", window):
        return "voting_rights"
    if re.search(r"b[ée]n[ée]fices?|profits?|r[ée]sultats?", window):
        return "profits"
    if re.search(r"\bactions?\b|\bparts?\b", window) and "%" not in window and "pour cent" not in window:
        return "shares"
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
