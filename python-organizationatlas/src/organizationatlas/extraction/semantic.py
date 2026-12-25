"""Optional semantic verification hook.

Deterministic checks remain authoritative for numbers, dates, references and
located evidence. A semantic verifier may only abstain or contradict; it cannot
promote a claim that the deterministic pass did not support.
"""

from __future__ import annotations

from typing import Any, Protocol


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
    if not isinstance(verdict, dict):
        return {"status": "invalid", "label": "neutral", "reason": "semantic_response_invalid"}
    label = str(verdict.get("label") or verdict.get("status") or "neutral").strip().casefold()
    if label not in {"entailment", "contradiction", "neutral"}:
        label = "neutral"
    return {
        "status": "ok",
        "label": label,
        "reason": str(verdict.get("reason") or ""),
        "provenance": verdict.get("provenance") or "semantic",
    }


def apply_semantic_verdict(claim: dict[str, Any], verdict: dict[str, Any]) -> dict[str, Any]:
    """Never let a probabilistic verdict override a deterministic rejection."""
    if claim.get("verification") in {"unsupported", "contradicted", "invalid"}:
        return claim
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
