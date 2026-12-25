"""Shared fail-closed promotion decisions for planning and application."""

from __future__ import annotations

from typing import Any

from .factuality import event_promotable, holding_promotable, mandate_promotable, resolved_holding_basis
from .relations import cessation_supported, date_relation
from .values import dates_in_source, identity_complete, mention_in_source, percentage_in_source

PROMOTABLE_VERIFICATIONS = {"supported_by_source"}
PROMOTABLE_LOCATIONS = {"located"}
BUSINESS_ACTIONS = {
    "add_event",
    "add_officer",
    "close_officer",
    "update_officer",
    "add_stakeholder",
    "add_person",
}


def evaluate_promotion(
    action: str,
    payload: dict[str, Any] | None,
    source_text: str,
    *,
    location_status: str = "",
    verification: str = "",
    attested_dates: tuple[str, ...] | list[str] = (),
) -> dict[str, str]:
    """Return eligible, needs_review or blocked for one business operation."""
    payload = payload or {}
    source = source_text or str(payload.get("source_text") or "")
    location = location_status or str(payload.get("location_status") or "")
    stored = verification or str(payload.get("verification") or "")
    early = _promotion_input_decision(action, location, stored)
    if early:
        return early
    recomputed = _recompute(action, payload, source, attested_dates=tuple(attested_dates or ()))
    return _promotion_stored_decision(action, payload, stored, recomputed)


def _promotion_input_decision(action: str, location: str, stored: str) -> dict[str, str] | None:
    if action not in BUSINESS_ACTIONS:
        return {"decision": "eligible", "reason": "non_business_action"}
    if not location:
        return {"decision": "needs_review", "reason": "proof_status_missing"}
    if location not in PROMOTABLE_LOCATIONS:
        return {"decision": "blocked", "reason": "citation_not_located"}
    if not stored:
        return {"decision": "needs_review", "reason": "proof_status_missing"}
    return None


def _promotion_stored_decision(
    action: str,
    payload: dict[str, Any],
    stored: str,
    recomputed: dict[str, Any],
) -> dict[str, str]:
    if stored in {"contradicted", "unsupported", "invalid"}:
        return {"decision": "blocked", "reason": stored}
    if stored == "unverified":
        return {"decision": "needs_review", "reason": "unverified"}
    if stored not in PROMOTABLE_VERIFICATIONS:
        return {"decision": "needs_review", "reason": "verification_not_promotable"}
    if not recomputed["supported"]:
        return {"decision": "blocked", "reason": recomputed["reason"]}
    if _identity_required(action) and not identity_complete(payload):
        return {"decision": "needs_review", "reason": "identity_incomplete"}
    return {"decision": "eligible", "reason": recomputed["reason"]}


def _identity_required(action: str) -> bool:
    return action in {"add_person", "add_officer", "close_officer", "update_officer", "add_stakeholder"}


def promotion_allowed(action: str, payload: dict[str, Any] | None, source_text: str, **kwargs: Any) -> bool:
    return evaluate_promotion(action, payload, source_text, **kwargs)["decision"] == "eligible"


def _attested_date(source_text: str, value: str, attested_dates: tuple[str, ...] = ()) -> bool:
    return bool(value) and (value in dates_in_source(source_text) or value in source_text or value in attested_dates)


def _recompute_person(payload: dict[str, Any], source_text: str) -> dict[str, Any]:
    name = str(payload.get("name") or "")
    if mention_in_source(name, source_text):
        return {"supported": True, "reason": "person_mentioned"}
    return {"supported": False, "reason": "person_not_in_source"}


def _recompute_close_officer(
    payload: dict[str, Any],
    source_text: str,
    attested_dates: tuple[str, ...],
) -> dict[str, Any]:
    name = str(payload.get("name") or "")
    role = str(payload.get("role") or "")
    if not cessation_supported(source_text, name, role):
        return {"supported": False, "reason": "cessation_not_attested"}
    valid_to = str(payload.get("valid_to") or "")
    if valid_to and not _attested_date(source_text, valid_to, attested_dates):
        return {"supported": False, "reason": "mandate_date_not_attested"}
    return {"supported": True, "reason": "cessation_attested"}


def _recompute_officer(
    payload: dict[str, Any],
    source_text: str,
    attested_dates: tuple[str, ...],
) -> dict[str, Any]:
    name = str(payload.get("name") or "")
    role = str(payload.get("role") or "")
    if not mandate_promotable(
        source_text,
        payload.get("modality"),
        origin=str(payload.get("origin") or ""),
        name=name,
        role=role,
    ):
        return {"supported": False, "reason": "mandate_not_attested"}
    valid_from = str(payload.get("valid_from") or "")
    if valid_from and not _attested_date(source_text, valid_from, attested_dates):
        return {"supported": False, "reason": "mandate_date_not_attested"}
    return {"supported": True, "reason": "mandate_attested"}


def _recompute_stakeholder(payload: dict[str, Any], source_text: str) -> dict[str, Any]:
    percentage = str(payload.get("percentage") or "")
    declared = str(payload.get("basis") or "")
    inferred = resolved_holding_basis(source_text, percentage, "")
    if declared and inferred and declared != inferred:
        return {"supported": False, "reason": "holding_basis_mismatch"}
    if not holding_promotable(
        source_text,
        percentage,
        declared,
        subject=str(payload.get("name") or ""),
    ):
        return {"supported": False, "reason": "holding_not_attested"}
    if percentage and not percentage_in_source(source_text, percentage):
        return {"supported": False, "reason": "percentage_not_in_source"}
    return {"supported": True, "reason": "holding_attested"}


def _recompute_event(payload: dict[str, Any], source_text: str) -> dict[str, Any]:
    fact = {
        "normalized_value": payload.get("event_type") or payload.get("value") or payload.get("title") or "",
        "source_text": source_text,
        "modality": payload.get("modality") or "actual",
        "verification": "supported_by_source",
    }
    if not event_promotable(fact):
        return {"supported": False, "reason": "event_not_attested"}
    date = str(payload.get("date") or "")
    if date and date_relation(source_text, str(fact.get("normalized_value") or ""), date)["status"] != "supported":
        return {"supported": False, "reason": "event_date_not_attested"}
    return {"supported": True, "reason": "event_attested"}


def _recompute(
    action: str,
    payload: dict[str, Any],
    source_text: str,
    *,
    attested_dates: tuple[str, ...] = (),
) -> dict[str, Any]:
    modality = str(payload.get("modality") or "").strip()
    if modality in {"conditional", "planned", "proposed", "authorized", "rejected"}:
        return {"supported": False, "reason": "modality_not_promotable"}
    if action == "add_person":
        return _recompute_person(payload, source_text)
    if action == "close_officer":
        return _recompute_close_officer(payload, source_text, attested_dates)
    if action in {"add_officer", "update_officer"}:
        return _recompute_officer(payload, source_text, attested_dates)
    if action == "add_stakeholder":
        return _recompute_stakeholder(payload, source_text)
    if action == "add_event":
        return _recompute_event(payload, source_text)
    return {"supported": False, "reason": "unknown_action"}
