"""Optional local NLI verifier.

Disabled unless a caller installs it. A probabilistic NLI label can veto a
relation; it cannot promote a claim that the deterministic pass did not support.

Default model: almanach/camembertav2-base-xnli
- French NLI, MIT, about 111M parameters
- weights about 446 MB on disk, about 2 GB RAM for CPU inference
- needs the optional ``nli`` extra (transformers and torch)
- first use downloads the weights; later calls reuse the local cache
- CPU latency is typically tens to a few hundred milliseconds per assertion

XNLI training does not cover French legal minutes. Keep this module off until a
measured gold evaluation shows a useful veto rate on this corpus.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from typing import Any

from .semantic import VERIFIER_CONTRACT_VERSION

DEFAULT_NLI_MODEL = "almanach/camembertav2-base-xnli"
NLI_METHOD = "nli"

_LABELS = {
    "entailment": "entailment",
    "entail": "entailment",
    "contradiction": "contradiction",
    "contradict": "contradiction",
    "neutral": "neutral",
}


def _claim_basis(claim: dict[str, Any]) -> str:
    raw_qualifiers = claim.get("qualifiers")
    qualifiers = raw_qualifiers if isinstance(raw_qualifiers, dict) else {}
    return str(qualifiers.get("basis") or "").strip()


def _holding_hypothesis(subject: str, obj: str, basis: str) -> str:
    unit = "%" if "%" not in obj else ""
    basis_text = {
        "capital": " du capital",
        "voting_rights": " des droits de vote",
        "profits": " des bénéfices",
        "shares": " des actions",
    }.get(basis, "")
    return f"{subject} détient {obj}{unit}{basis_text}."


def _fallback_hypothesis(subject: str, predicate: str, obj: str) -> str:
    parts = [part for part in (subject, predicate, obj) if part]
    return " ".join(parts)


def _role_hypothesis(subject: str, predicate: str, obj: str) -> str:
    if predicate in {"holds_role", "appointed_as"} and subject and obj:
        return f"{subject} est {obj}."
    if predicate == "served_as" and subject and obj:
        return f"{subject} n'est plus {obj}."
    return ""


def _dated_hypothesis(subject: str, predicate: str, obj: str) -> str:
    if predicate in {"occurred_on", "dated"} and (subject or obj):
        return f"{subject} a eu lieu le {obj}.".strip()
    return ""


def verbalize_claim(claim: dict[str, Any]) -> str:
    """Turn one assertion into a French hypothesis for NLI."""
    subject = str(claim.get("subject") or "").strip()
    predicate = str(claim.get("predicate") or "").strip()
    obj = str(claim.get("object") or "").strip()
    role = _role_hypothesis(subject, predicate, obj)
    if role:
        return role
    if predicate == "holds_stake" and subject and obj:
        return _holding_hypothesis(subject, obj, _claim_basis(claim))
    dated = _dated_hypothesis(subject, predicate, obj)
    if dated:
        return dated
    if predicate == "mentioned" and subject:
        return f"{subject} est mentionné."
    return _fallback_hypothesis(subject, predicate, obj)


def normalize_nli_label(raw: Any) -> str:
    """Map a model or fixture label onto entailment, contradiction or neutral."""
    if isinstance(raw, dict):
        raw = raw.get("label") or raw.get("status") or ""
    text = str(raw or "").strip().casefold().replace("label_", "")
    return _LABELS.get(text, "neutral")


class NliSemanticVerifier:
    """SemanticVerifier backed by a local NLI model or a simulated classifier."""

    method = NLI_METHOD

    def __init__(
        self,
        *,
        model: str = "",
        classify: Callable[[str, str], Any] | None = None,
        device: str = "cpu",
    ) -> None:
        self.model = model or DEFAULT_NLI_MODEL
        self.device = device or "cpu"
        self._classify = classify
        self._pipeline = None
        self._load_error: Exception | None = None
        self.usage: dict[str, Any] = {"calls": 0}

    def verify(
        self,
        claim: dict[str, Any],
        evidence: list[dict[str, Any]],
        context: dict[str, Any],
    ) -> dict[str, Any]:
        premise = _premise(claim, evidence, context)
        hypothesis = verbalize_claim(claim)
        if not premise or not hypothesis:
            return {
                "assertion_id": claim.get("id") or "",
                "label": "neutral",
                "reason": "nli_input_incomplete",
                "evidence_refs": [item.get("id") for item in evidence if item.get("id")],
                "provenance": self._provenance(claim, premise, hypothesis, "incomplete"),
            }
        scored = self._score(premise, hypothesis)
        self.usage["calls"] = int(self.usage.get("calls") or 0) + 1
        return {
            "assertion_id": claim.get("id") or "",
            "label": scored["label"],
            "reason": scored.get("reason") or f"nli_{scored['label']}",
            "evidence_refs": [item.get("id") for item in evidence if item.get("id")],
            "checks": {},
            "provenance": self._provenance(claim, premise, hypothesis, "ok"),
        }

    def _score(self, premise: str, hypothesis: str) -> dict[str, str]:
        if self._classify is not None:
            raw = self._classify(premise, hypothesis)
            return {"label": normalize_nli_label(raw), "reason": "nli_fixture"}
        pipeline = self._load()
        raw = pipeline({"text": premise, "text_pair": hypothesis}, top_k=None)
        label = _best_pipeline_label(raw)
        return {"label": label, "reason": f"nli_{label}"}

    def _load(self):
        if self._pipeline is not None:
            return self._pipeline
        if self._load_error is not None:
            raise self._load_error
        try:
            from transformers import pipeline
        except ImportError as exc:
            self._load_error = RuntimeError("The optional NLI extra is not installed.")
            raise self._load_error from exc
        try:
            device = -1 if self.device == "cpu" else 0
            self._pipeline = pipeline(
                "text-classification",
                model=self.model,
                tokenizer=self.model,
                device=device,
            )
        except Exception as exc:
            self._load_error = RuntimeError(f"The NLI model is not available: {exc}")
            raise self._load_error from exc
        return self._pipeline

    def _provenance(
        self,
        claim: dict[str, Any],
        premise: str,
        hypothesis: str,
        status: str,
    ) -> dict[str, Any]:
        payload = {
            "premise": premise,
            "hypothesis": hypothesis,
            "assertion_id": claim.get("id") or "",
            "model": self.model,
        }
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
        return {
            "method": "fixture" if self._classify is not None else NLI_METHOD,
            "model": self.model,
            "contract_version": VERIFIER_CONTRACT_VERSION,
            "input_hash": hashlib.sha256(encoded.encode()).hexdigest()[:16],
            "response_status": status,
        }


def _premise(claim: dict[str, Any], evidence: list[dict[str, Any]], context: dict[str, Any]) -> str:
    for item in evidence:
        text = str(item.get("source_text") or "").strip()
        if text:
            return text
    return str(context.get("source_text") or claim.get("source_text") or "").strip()


def _best_pipeline_label(raw: Any) -> str:
    rows = raw
    if isinstance(raw, list) and raw and isinstance(raw[0], list):
        rows = raw[0]
    if isinstance(rows, dict):
        rows = [rows]
    if not isinstance(rows, list) or not rows:
        return "neutral"
    best = max(
        (item for item in rows if isinstance(item, dict)),
        key=lambda item: float(item.get("score") or 0),
        default={},
    )
    return normalize_nli_label(best.get("label"))
