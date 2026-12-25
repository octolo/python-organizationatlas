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
from .relations import cessation_supported, date_relation, holding_relation
from .semantic import apply_semantic_verdict, run_semantic_verification
from .values import event_supported_by_source, mention_in_source, percentage_in_source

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


def _dispatch_claim_verification(claim: dict[str, Any], source_text: str) -> None:
    predicate = str(claim.get("predicate") or "")
    if predicate in {"holds_role", "appointed_as", "served_as"}:
        _verify_mandate(claim, source_text)
        return
    if predicate == "holds_stake":
        _verify_holding(claim, source_text)
        return
    if predicate == "mentioned":
        _verify_event(claim, source_text)
        return
    if predicate in {"dated", "occurred_on"}:
        _verify_date(claim, source_text)
        return
    _set_verification(claim, "unverified", "no_deterministic_rule")


def verify_claim(claim: dict[str, Any]) -> dict[str, Any]:
    """Verify one claim from source evidence, without trusting extractor origin."""
    claim["verification_method"] = "deterministic"
    if claim.get("verification") == "contradicted" or claim.get("uncertainty") == "ocr_review":
        claim["verification_reason"] = claim.get("verification_reason") or "preserved_status"
        return _finish(claim)
    if claim.get("location_status") != "located":
        return _finish(_set_verification(claim, "unverified", "citation_not_located"))
    _dispatch_claim_verification(claim, str(claim.get("source_text") or ""))
    return _finish(claim)


def _object_supported(claim: dict[str, Any]) -> bool:
    source_text = str(claim.get("source_text") or "")
    return bool(
        not claim.get("object")
        or mention_in_source(claim.get("object"), claim.get("source_text"))
        or percentage_in_source(source_text, claim.get("object"))
    )


def _verification_details(claim: dict[str, Any]) -> dict[str, str]:
    supported = claim.get("verification") == "supported_by_source"
    return {
        "subject": "supported" if mention_in_source(claim.get("subject"), claim.get("source_text")) else "unsupported",
        "predicate": "supported" if supported else "unverified",
        "object": "supported" if _object_supported(claim) else "unsupported",
        "modality": "supported" if supported else "unverified",
        "basis": str((claim.get("qualifiers") or {}).get("basis") or ""),
    }


def _claim_evidence(claim: dict[str, Any]) -> list[dict[str, Any]]:
    if not (claim.get("evidence_id") or claim.get("source_text")):
        return []
    return [
        {
            "id": claim.get("evidence_id") or "",
            "source_text": claim.get("source_text") or "",
            "page": claim.get("source_page"),
            "start": claim.get("start"),
            "end": claim.get("end"),
            "location_status": claim.get("location_status") or "",
        }
    ]


def _finish(claim: dict[str, Any]) -> dict[str, Any]:
    claim["verification_details"] = _verification_details(claim)
    verdict = run_semantic_verification(
        claim,
        evidence=_claim_evidence(claim),
        context={
            "source_text": claim.get("source_text"),
            "assertion_id": claim.get("id"),
            "representation_id": claim.get("representation_id"),
            "run_id": claim.get("run_id"),
        },
    )
    return apply_semantic_verdict(claim, verdict)


def _set_verification(claim: dict[str, Any], status: str, reason: str) -> dict[str, Any]:
    claim["verification"] = status
    claim["verification_reason"] = reason
    return claim


def _verify_leaving_mandate(claim: dict[str, Any], source_text: str, name: str, role: str) -> dict[str, Any]:
    if cessation_supported(source_text, name, role):
        return _set_verification(claim, "supported_by_source", "cessation_attested")
    return _set_verification(claim, "unsupported", "cessation_not_attested")


def _mandate_attested(claim: dict[str, Any], source_text: str, name: str, role: str) -> bool:
    return mandate_promotable(
        source_text,
        claim.get("modality"),
        origin=str(claim.get("origin") or ""),
        name=name,
        role=role,
    ) and mandate_relation_supported(source_text, name, role)


def _verify_mandate(claim: dict[str, Any], source_text: str) -> dict[str, Any]:
    name = str(claim.get("subject") or "")
    role = str(claim.get("object") or "")
    if source_blocks_mandate(source_text):
        return _set_verification(claim, "unsupported", "source_blocks_mandate")
    if not mention_in_source(name, source_text) or not mention_in_source(role, source_text):
        return _set_verification(claim, "unsupported", "mandate_reference_missing")
    mandate = str((claim.get("qualifiers") or {}).get("mandate") or "")
    if mandate == "leaving" or claim.get("predicate") == "served_as":
        return _verify_leaving_mandate(claim, source_text, name, role)
    if _mandate_attested(claim, source_text, name, role):
        return _set_verification(claim, "supported_by_source", "mandate_attested")
    if (claim.get("qualifiers") or {}).get("relation_status") == "unresolved":
        return _set_verification(claim, "unverified", "ambiguous_relation")
    return _set_verification(claim, "unverified", "mandate_not_attested")


def _stamp_holding_basis(claim: dict[str, Any], source_text: str, percentage: str, declared: str) -> str:
    basis = resolved_holding_basis(source_text, percentage, declared)
    if not basis:
        return basis
    qualifiers = dict(claim.get("qualifiers") or {})
    qualifiers["basis"] = basis
    claim["qualifiers"] = qualifiers
    return basis


def _holding_early_status(
    claim: dict[str, Any],
    source_text: str,
    subject: str,
    percentage: str,
    declared: str,
    inferred: str,
) -> dict[str, Any] | None:
    if holding_negated(source_text) or claim.get("polarity") == "negative":
        return _set_verification(claim, "supported_by_source", "holding_negated")
    if holding_conditional(source_text):
        claim["modality"] = "conditional"
        return _set_verification(claim, "unsupported", "holding_conditional")
    if not subject or not mention_in_source(subject, source_text):
        return _set_verification(claim, "unverified", "holding_subject_missing")
    if percentage and not percentage_in_source(source_text, percentage):
        return _set_verification(claim, "unsupported", "holding_value_missing")
    if declared and inferred in {"capital", "voting_rights", "profits", "shares"} and declared != inferred:
        return _set_verification(claim, "unsupported", "holding_basis_mismatch")
    if percentage and holding_relation(source_text, subject, percentage)["status"] != "supported":
        return _set_verification(claim, "unsupported", holding_relation(source_text, subject, percentage)["reason"])
    return None


def _source_holding_actual(source_text: str, percentage: str) -> bool:
    return (
        percentage_in_source(source_text, percentage)
        and not holding_conditional(source_text)
        and not holding_negated(source_text)
    )


def _requalify_holding_modality(claim: dict[str, Any], basis: str) -> dict[str, Any]:
    claim["modality"] = "actual"
    claim["modality_requalified"] = True
    status = "supported_by_source" if basis in {"capital", "voting_rights"} else "unverified"
    return _set_verification(claim, status, "modality_requalified_from_source")


def _holding_attested(source_text: str, percentage: str, basis: str) -> bool:
    folded = source_text.casefold()
    return (
        percentage_in_source(source_text, percentage)
        and any(marker in folded for marker in _HOLDING_MARKERS)
        and basis in {"capital", "voting_rights"}
    )


def _verify_holding(claim: dict[str, Any], source_text: str) -> dict[str, Any]:
    percentage = str(claim.get("object") or "")
    subject = str(claim.get("subject") or "")
    inferred = resolved_holding_basis(source_text, percentage, "")
    declared = str((claim.get("qualifiers") or {}).get("basis") or "")
    basis = _stamp_holding_basis(claim, source_text, percentage, declared)
    early = _holding_early_status(claim, source_text, subject, percentage, declared, inferred)
    if early is not None:
        return early
    declared_modality = str(claim.get("modality") or "")
    if declared_modality == "conditional" and _source_holding_actual(source_text, percentage):
        return _requalify_holding_modality(claim, basis)
    if declared_modality in {"conditional", "planned", "proposed", "authorized", "rejected"}:
        return _set_verification(claim, "unverified", "holding_modality_unresolved")
    if _holding_attested(source_text, percentage, basis):
        return _set_verification(claim, "supported_by_source", f"holding_{basis}")
    return _set_verification(claim, "unverified", "holding_not_attested")


def _verify_event(claim: dict[str, Any], source_text: str) -> dict[str, Any]:
    subject = str(claim.get("subject") or "")
    if subject and not event_supported_by_source(subject, source_text):
        claim["modality"] = "unknown"
        return _set_verification(claim, "unsupported", "event_reference_missing")
    declared = str(claim.get("modality") or "")
    resolved = resolved_event_modality(source_text, subject, declared)
    claim["modality"] = resolved or declared
    if resolved == "actual" and declared in {"actual", "decided", ""}:
        return _set_verification(claim, "supported_by_source", "event_attested")
    if resolved and resolved not in {"actual", "unknown"}:
        status = "unsupported" if declared in {"actual", "decided"} else "supported_by_source"
        _set_verification(claim, status, "event_modality_checked")
        if declared in {"actual", "decided"} and resolved != "actual":
            claim["verification"] = "unsupported"
        return claim
    return _set_verification(claim, "unverified", "event_not_attested")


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
    relation = date_relation(source_text, subject, declared)
    if relation["status"] == "supported":
        claim["verification"] = "supported_by_source"
        claim["verification_reason"] = relation["reason"]
        return claim
    if relation["status"] == "unverified":
        claim["verification"] = "unverified"
        claim["verification_reason"] = relation["reason"]
        return claim
    claim["verification"] = "unsupported"
    claim["verification_reason"] = relation["reason"]
    return claim
