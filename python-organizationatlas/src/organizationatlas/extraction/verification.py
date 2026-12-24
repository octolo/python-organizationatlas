"""Independent deterministic verification of extraction claims."""

from __future__ import annotations

from typing import Any

from .factuality import (
    holding_negated,
    mandate_promotable,
    resolved_event_modality,
    resolved_holding_basis,
    source_blocks_mandate,
)

_HOLDING_MARKERS = (
    "détient",
    "detient",
    "détiennent",
    "detiennent",
    "possède",
    "possede",
    "possèdent",
    "possedent",
    "détention",
    "detention",
)


def verify_claim(claim: dict[str, Any]) -> dict[str, Any]:
    """Verify one claim from source evidence, without trusting extractor origin."""
    claim["verification_method"] = "deterministic"
    if claim.get("verification") == "contradicted" or claim.get("uncertainty") == "ocr_review":
        claim["verification_reason"] = claim.get("verification_reason") or "preserved_status"
        return claim
    if claim.get("location_status") != "located":
        claim["verification"] = "unverified"
        claim["verification_reason"] = "citation_not_located"
        return claim
    source_text = str(claim.get("source_text") or "")
    predicate = str(claim.get("predicate") or "")
    if predicate in {"holds_role", "appointed_as", "served_as"}:
        return _verify_mandate(claim, source_text)
    if predicate == "holds_stake":
        return _verify_holding(claim, source_text)
    if predicate == "mentioned":
        return _verify_event(claim, source_text)
    if predicate in {"dated", "occurred_on"}:
        claim["verification"] = "supported_by_source" if claim.get("object") else "unverified"
        claim["verification_reason"] = "dated_relation" if claim.get("object") else "missing_date"
        return claim
    claim["verification"] = "unverified"
    claim["verification_reason"] = "no_deterministic_rule"
    return claim


def _verify_mandate(claim: dict[str, Any], source_text: str) -> dict[str, Any]:
    if source_blocks_mandate(source_text):
        claim["verification"] = "unsupported"
        claim["verification_reason"] = "source_blocks_mandate"
        return claim
    if (claim.get("qualifiers") or {}).get("relation_status") == "unresolved":
        claim["verification"] = "unverified"
        claim["verification_reason"] = "ambiguous_relation"
        return claim
    if mandate_promotable(source_text, claim.get("modality"), origin=str(claim.get("origin") or "")):
        claim["verification"] = "supported_by_source"
        claim["verification_reason"] = "mandate_attested"
        return claim
    claim["verification"] = "unverified"
    claim["verification_reason"] = "mandate_not_attested"
    return claim


def _verify_holding(claim: dict[str, Any], source_text: str) -> dict[str, Any]:
    percentage = str(claim.get("object") or "")
    basis = resolved_holding_basis(
        source_text,
        percentage,
        str((claim.get("qualifiers") or {}).get("basis") or ""),
    )
    if holding_negated(source_text) or claim.get("polarity") == "negative":
        claim["verification"] = "supported_by_source"
        claim["verification_reason"] = "holding_negated"
        return claim
    compact = source_text.replace(" ", "")
    if percentage and (percentage in source_text or percentage in compact):
        folded = source_text.casefold()
        if any(marker in folded for marker in _HOLDING_MARKERS) and basis:
            claim["verification"] = "supported_by_source"
            claim["verification_reason"] = f"holding_{basis}"
            return claim
    claim["verification"] = "unverified"
    claim["verification_reason"] = "holding_not_attested"
    return claim


def _verify_event(claim: dict[str, Any], source_text: str) -> dict[str, Any]:
    declared = str(claim.get("modality") or "")
    resolved = resolved_event_modality(source_text, str(claim.get("subject") or ""), declared)
    if declared in {"actual", "decided"} and resolved == "actual":
        claim["verification"] = "supported_by_source"
        claim["verification_reason"] = "event_attested"
        return claim
    if declared and declared not in {"actual", "decided", ""} and resolved != "actual":
        claim["verification"] = "supported_by_source"
        claim["verification_reason"] = "event_modality_checked"
        return claim
    claim["verification"] = "unverified"
    claim["verification_reason"] = "event_not_attested"
    return claim
