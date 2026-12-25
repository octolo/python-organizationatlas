"""Independent deterministic verification of extraction claims."""

from __future__ import annotations

from typing import Any

from .factuality import (
    holding_conditional,
    holding_negated,
    mandate_promotable,
    mandate_relation_supported,
    resolved_event_modality,
    resolved_holding_basis,
    source_blocks_mandate,
)
from .semantic import apply_semantic_verdict, run_semantic_verification
from .values import dates_in_source, event_supported_by_source, mention_in_source, percentage_in_source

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
        return _finish(claim)
    if claim.get("location_status") != "located":
        claim["verification"] = "unverified"
        claim["verification_reason"] = "citation_not_located"
        return _finish(claim)
    source_text = str(claim.get("source_text") or "")
    predicate = str(claim.get("predicate") or "")
    if predicate in {"holds_role", "appointed_as", "served_as"}:
        _verify_mandate(claim, source_text)
    elif predicate == "holds_stake":
        _verify_holding(claim, source_text)
    elif predicate == "mentioned":
        _verify_event(claim, source_text)
    elif predicate in {"dated", "occurred_on"}:
        _verify_date(claim, source_text)
    else:
        claim["verification"] = "unverified"
        claim["verification_reason"] = "no_deterministic_rule"
    return _finish(claim)


def _finish(claim: dict[str, Any]) -> dict[str, Any]:
    details = {
        "subject": "supported" if mention_in_source(claim.get("subject"), claim.get("source_text")) else "unsupported",
        "predicate": "supported" if claim.get("verification") == "supported_by_source" else "unverified",
        "object": "supported" if not claim.get("object") or mention_in_source(claim.get("object"), claim.get("source_text")) or percentage_in_source(str(claim.get("source_text") or ""), claim.get("object")) else "unsupported",
        "modality": "supported" if claim.get("verification") == "supported_by_source" else "unverified",
        "basis": str((claim.get("qualifiers") or {}).get("basis") or ""),
    }
    claim["verification_details"] = details
    verdict = run_semantic_verification(claim, evidence=[], context={"source_text": claim.get("source_text")})
    return apply_semantic_verdict(claim, verdict)


def _verify_mandate(claim: dict[str, Any], source_text: str) -> dict[str, Any]:
    name = str(claim.get("subject") or "")
    role = str(claim.get("object") or "")
    if source_blocks_mandate(source_text):
        claim["verification"] = "unsupported"
        claim["verification_reason"] = "source_blocks_mandate"
        return claim
    if not mention_in_source(name, source_text) or not mention_in_source(role, source_text):
        claim["verification"] = "unsupported"
        claim["verification_reason"] = "mandate_reference_missing"
        return claim
    if (claim.get("qualifiers") or {}).get("relation_status") == "unresolved":
        claim["verification"] = "unverified"
        claim["verification_reason"] = "ambiguous_relation"
        return claim
    if mandate_promotable(
        source_text,
        claim.get("modality"),
        origin=str(claim.get("origin") or ""),
        name=name,
        role=role,
    ) and mandate_relation_supported(source_text, name, role):
        claim["verification"] = "supported_by_source"
        claim["verification_reason"] = "mandate_attested"
        return claim
    claim["verification"] = "unverified"
    claim["verification_reason"] = "mandate_not_attested"
    return claim


def _verify_holding(claim: dict[str, Any], source_text: str) -> dict[str, Any]:
    percentage = str(claim.get("object") or "")
    subject = str(claim.get("subject") or "")
    inferred = resolved_holding_basis(source_text, percentage, "")
    declared = str((claim.get("qualifiers") or {}).get("basis") or "")
    basis = resolved_holding_basis(source_text, percentage, declared)
    qualifiers = dict(claim.get("qualifiers") or {})
    if basis:
        qualifiers["basis"] = basis
        claim["qualifiers"] = qualifiers
    if holding_negated(source_text) or claim.get("polarity") == "negative":
        claim["verification"] = "supported_by_source"
        claim["verification_reason"] = "holding_negated"
        return claim
    if holding_conditional(source_text):
        claim["modality"] = "conditional"
        claim["verification"] = "unsupported"
        claim["verification_reason"] = "holding_conditional"
        return claim
    if subject and not mention_in_source(subject, source_text):
        claim["verification"] = "unsupported"
        claim["verification_reason"] = "holding_subject_missing"
        return claim
    if percentage and not percentage_in_source(source_text, percentage):
        claim["verification"] = "unsupported"
        claim["verification_reason"] = "holding_value_missing"
        return claim
    if declared and inferred in {"capital", "voting_rights"} and declared != inferred:
        claim["verification"] = "unsupported"
        claim["verification_reason"] = "holding_basis_mismatch"
        return claim
    folded = source_text.casefold()
    if percentage_in_source(source_text, percentage) and any(marker in folded for marker in _HOLDING_MARKERS) and basis:
        claim["verification"] = "supported_by_source"
        claim["verification_reason"] = f"holding_{basis}"
        return claim
    claim["verification"] = "unverified"
    claim["verification_reason"] = "holding_not_attested"
    return claim


def _verify_event(claim: dict[str, Any], source_text: str) -> dict[str, Any]:
    subject = str(claim.get("subject") or "")
    if subject and not event_supported_by_source(subject, source_text):
        claim["verification"] = "unsupported"
        claim["verification_reason"] = "event_reference_missing"
        claim["modality"] = "unknown"
        return claim
    declared = str(claim.get("modality") or "")
    resolved = resolved_event_modality(source_text, subject, declared)
    claim["modality"] = resolved or declared
    if resolved == "actual" and declared in {"actual", "decided", ""}:
        claim["verification"] = "supported_by_source"
        claim["verification_reason"] = "event_attested"
        return claim
    if resolved and resolved not in {"actual", "unknown"}:
        claim["verification"] = "unsupported" if declared in {"actual", "decided"} else "supported_by_source"
        claim["verification_reason"] = "event_modality_checked"
        if declared in {"actual", "decided"} and resolved != "actual":
            claim["verification"] = "unsupported"
        return claim
    claim["verification"] = "unverified"
    claim["verification_reason"] = "event_not_attested"
    return claim


def _verify_date(claim: dict[str, Any], source_text: str) -> dict[str, Any]:
    declared = str(claim.get("object") or "")
    subject = str(claim.get("subject") or "")
    if not declared:
        claim["verification"] = "unverified"
        claim["verification_reason"] = "missing_date"
        return claim
    if subject and not mention_in_source(subject, source_text):
        claim["verification"] = "unsupported"
        claim["verification_reason"] = "dated_subject_missing"
        return claim
    found = dates_in_source(source_text)
    if declared in found and len(found) == 1:
        claim["verification"] = "supported_by_source"
        claim["verification_reason"] = "dated_relation"
        return claim
    if declared in found and len(found) > 1:
        claim["verification"] = "unverified"
        claim["verification_reason"] = "ambiguous_date"
        return claim
    claim["verification"] = "unsupported"
    claim["verification_reason"] = "date_not_in_source"
    return claim
