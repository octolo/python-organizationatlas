"""Optional semantic verification hook.

Deterministic checks remain authoritative for numbers, dates, references and
located evidence. A semantic verifier may only abstain or contradict; it cannot
promote a claim that the deterministic pass did not support.

Two policies stay distinct:
- Deterministic autonomous: locally demonstrated relations can be eligible.
- Complementary verification: unverified relations stay in review unless a later
  explicit policy is evaluated. Entailment never bypasses a false date, value or
  missing proof.
"""

from __future__ import annotations

from typing import Any, Protocol

VERIFIER_CONTRACT_VERSION = "1"
VERIFICATION_POLICY_VERSION = "verification-4"
SEMANTIC_LABELS = {"entailment", "contradiction", "neutral"}


class SemanticVerifier(Protocol):
    def verify(
        self,
        claim: dict[str, Any],
        evidence: list[dict[str, Any]],
        context: dict[str, Any],
    ) -> dict[str, Any]:
        """Return entailment, contradiction or neutral with provenance."""


_VERIFIER: SemanticVerifier | None = None


def set_semantic_verifier(verifier: SemanticVerifier | None) -> None:
    global _VERIFIER
    _VERIFIER = verifier


def get_semantic_verifier() -> SemanticVerifier | None:
    return _VERIFIER


def semantic_verification_enabled() -> bool:
    return _VERIFIER is not None


def run_semantic_verification(
    claim: dict[str, Any],
    evidence: list[dict[str, Any]] | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run the optional verifier. Failures and neutral answers stay abstentions."""
    if _VERIFIER is None:
        return {"status": "disabled", "label": "neutral", "reason": "semantic_verification_disabled"}
    try:
        verdict = _VERIFIER.verify(claim, list(evidence or []), dict(context or {}))
    except Exception as exc:
        return {"status": "error", "label": "neutral", "reason": str(exc)}
    return validate_semantic_verdict(claim, evidence or [], verdict)


def _invalid_semantic(reason: str) -> dict[str, Any]:
    return {"status": "invalid", "label": "neutral", "reason": reason}


def _semantic_ids_mismatch(claim: dict[str, Any], verdict: dict[str, Any]) -> bool:
    assertion_id = str(verdict.get("assertion_id") or "")
    claim_id = str(claim.get("id") or "")
    return bool(assertion_id and claim_id and assertion_id != claim_id)


def _semantic_evidence_unknown(evidence: list[dict[str, Any]], verdict: dict[str, Any]) -> bool:
    known_ids = {str(item.get("id") or "") for item in evidence if isinstance(item, dict) and item.get("id")}
    refs = verdict.get("evidence_refs") or []
    return bool(refs and known_ids and any(str(item) not in known_ids for item in refs))


def _semantic_label(verdict: dict[str, Any]) -> str:
    label = str(verdict.get("label") or verdict.get("status") or "neutral").strip().casefold()
    return label if label in SEMANTIC_LABELS else "neutral"


def _semantic_provenance(verdict: dict[str, Any]) -> dict[str, Any]:
    provenance = verdict.get("provenance") if isinstance(verdict.get("provenance"), dict) else {}
    return provenance or {"method": "semantic", "contract_version": VERIFIER_CONTRACT_VERSION}


def validate_semantic_verdict(
    claim: dict[str, Any],
    evidence: list[dict[str, Any]],
    verdict: Any,
) -> dict[str, Any]:
    """Reject a malformed, mismatched or unreferenced semantic verdict."""
    invalid = _semantic_verdict_error(claim, evidence, verdict)
    if invalid:
        return invalid
    refs = verdict.get("evidence_refs") or []
    assertion_id = str(verdict.get("assertion_id") or "")
    claim_id = str(claim.get("id") or "")
    return {
        "status": "ok",
        "label": _semantic_label(verdict),
        "reason": str(verdict.get("reason") or ""),
        "checks": verdict.get("checks") if isinstance(verdict.get("checks"), dict) else {},
        "evidence_refs": list(refs) if isinstance(refs, list) else [],
        "assertion_id": assertion_id or claim_id,
        "provenance": _semantic_provenance(verdict),
    }


def _semantic_verdict_error(
    claim: dict[str, Any], evidence: list[dict[str, Any]], verdict: Any
) -> dict[str, Any] | None:
    if not isinstance(verdict, dict):
        return _invalid_semantic("semantic_response_invalid")
    if _semantic_ids_mismatch(claim, verdict):
        return _invalid_semantic("semantic_assertion_mismatch")
    if _semantic_evidence_unknown(evidence, verdict):
        return _invalid_semantic("semantic_evidence_unknown")
    return None


def apply_semantic_verdict(claim: dict[str, Any], verdict: dict[str, Any]) -> dict[str, Any]:
    """Never let a probabilistic verdict override a deterministic rejection."""
    claim["semantic_verdict"] = {
        "status": verdict.get("status") or "",
        "label": verdict.get("label") or "neutral",
        "reason": verdict.get("reason") or "",
        "provenance": verdict.get("provenance") or {},
        "contract_version": VERIFIER_CONTRACT_VERSION,
    }
    if claim.get("verification") in {"unsupported", "contradicted", "invalid"}:
        return claim
    return _apply_open_semantic_verdict(claim, verdict)


def _apply_open_semantic_verdict(claim: dict[str, Any], verdict: dict[str, Any]) -> dict[str, Any]:
    label = str(verdict.get("label") or "neutral")
    if label == "contradiction":
        claim["verification"] = "contradicted"
        claim["verification_reason"] = verdict.get("reason") or "semantic_contradiction"
        claim["verification_method"] = "semantic"
        return claim
    if claim.get("verification") == "supported_by_source":
        return claim
    if label == "entailment":
        claim["verification"] = "unverified"
        claim["verification_reason"] = "semantic_entailment_without_deterministic_support"
        return claim
    if verdict.get("status") not in {"disabled", ""}:
        claim["verification"] = "unverified"
        claim["verification_reason"] = claim.get("verification_reason") or "semantic_abstention"
    return claim
