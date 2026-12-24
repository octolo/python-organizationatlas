"""Versioned claims and evidence derived from extraction results."""

from __future__ import annotations

from typing import Any

ASSERTION_SCHEMA_VERSION = "1.0"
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
    return result


def claims_from_result(result: dict[str, Any], pages: list[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    claims: list[dict[str, Any]] = []
    evidence: list[dict[str, Any]] = []
    for fact in result.get("facts") or []:
        category = str(fact.get("category") or "")
        value = str(fact.get("normalized_value") or fact.get("value") or "")
        if not value:
            continue
        located = locate_quote(pages, fact.get("source_text") or value, fact.get("source_page"))
        evidence_id = _add_evidence(evidence, located, fact.get("source_text") or value, fact.get("source_page"))
        if category == "event":
            _add_claim(
                claims,
                subject=value,
                predicate="mentioned",
                obj="",
                modality=normalize_modality(fact.get("modality")),
                origin="nlp",
                page=fact.get("source_page"),
                source_text=str(fact.get("source_text") or ""),
                evidence_id=evidence_id,
                verification="supported_by_source",
            )
        elif category == "percentage":
            _add_claim(
                claims,
                subject="",
                predicate="holds_stake",
                obj=value,
                modality="unknown",
                origin="nlp",
                page=fact.get("source_page"),
                source_text=str(fact.get("source_text") or ""),
                evidence_id=evidence_id,
                verification="supported_by_source",
                qualifiers={"basis": percentage_basis(str(fact.get("source_text") or ""), value)},
            )
    for relation in result.get("relations") or []:
        predicate = str(relation.get("relation_type") or "")
        if not predicate:
            continue
        located = locate_quote(pages, relation.get("source_text") or relation.get("source"), relation.get("source_page"))
        evidence_id = _add_evidence(
            evidence,
            located,
            relation.get("source_text") or relation.get("source"),
            relation.get("source_page"),
        )
        _add_claim(
            claims,
            subject=str(relation.get("source") or ""),
            predicate=predicate,
            obj=str(relation.get("target") or ""),
            modality=normalize_modality(relation.get("modality")),
            origin="nlp",
            page=relation.get("source_page"),
            source_text=str(relation.get("source_text") or ""),
            evidence_id=evidence_id,
            verification="supported_by_source" if relation.get("status") == "resolved" else "unverified",
        )
    return claims, evidence


def locate_quote(pages: list[str], quote: Any, page_hint: Any = None) -> dict[str, Any]:
    """Locate a quote and mark repeated matches as ambiguous."""
    needle = str(quote or "").strip()
    matches = []
    if needle:
        for index, page in enumerate(pages, start=1):
            found = _quote_spans(page, needle)
            if found:
                matches.extend(
                    {"page": index, "start": start, "end": end, "exact_quote": needle} for start, end in found
                )
                continue
            folded_page = " ".join(page.split())
            folded_needle = " ".join(needle.split())
            folded = _quote_spans(folded_page, folded_needle)
            matches.extend(
                {"page": index, "start": start, "end": end, "exact_quote": needle} for start, end in folded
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


def percentage_basis(excerpt: str, percentage: str) -> str:
    text = excerpt or ""
    marker = f"{percentage} %"
    index = text.find(marker)
    if index < 0:
        index = text.find(f"{percentage}%")
    window = text[index : index + 48].casefold() if index >= 0 else text.casefold()
    stop = window.find(" et ")
    if stop >= 0:
        window = window[:stop]
    if "vote" in window or "droit" in window:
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
