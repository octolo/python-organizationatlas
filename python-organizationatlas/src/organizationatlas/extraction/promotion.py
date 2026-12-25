"""Shared fail-closed promotion decisions for planning and application."""

from __future__ import annotations

from typing import Any

from .factuality import event_promotable, holding_promotable, mandate_promotable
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
) -> dict[str, str]:
    """Return eligible, needs_review or blocked for one business operation."""
    payload = payload or {}
    source = source_text or str(payload.get("source_text") or "")
    location = location_status or str(payload.get("location_status") or "")
    stored = verification or str(payload.get("verification") or "")
    if action not in BUSINESS_ACTIONS:
        return {"decision": "eligible", "reason": "non_business_action"}
    if location and location not in PROMOTABLE_LOCATIONS:
        return {"decision": "blocked", "reason": "citation_not_located"}
    recomputed = _recompute(action, payload, source)
    if stored in {"contradicted", "unsupported", "invalid"}:
        return {"decision": "blocked", "reason": stored}
    if stored == "unverified":
        return {"decision": "needs_review", "reason": "unverified"}
    if stored and stored not in PROMOTABLE_VERIFICATIONS:
        return {"decision": "needs_review", "reason": "verification_not_promotable"}
    if not recomputed["supported"]:
        return {"decision": "blocked", "reason": recomputed["reason"]}
    if action in {"add_person", "add_officer", "close_officer", "update_officer", "add_stakeholder"}:
        if not identity_complete(payload):
            return {"decision": "needs_review", "reason": "identity_incomplete"}
    return {"decision": "eligible", "reason": recomputed["reason"]}


def promotion_allowed(action: str, payload: dict[str, Any] | None, source_text: str, **kwargs: Any) -> bool:
    return evaluate_promotion(action, payload, source_text, **kwargs)["decision"] == "eligible"


def _recompute(action: str, payload: dict[str, Any], source_text: str) -> dict[str, Any]:
    if action == "add_person":
        name = str(payload.get("name") or "")
        if mention_in_source(name, source_text):
            return {"supported": True, "reason": "person_mentioned"}
        return {"supported": False, "reason": "person_not_in_source"}
    if action in {"add_officer", "close_officer", "update_officer"}:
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
        return {"supported": True, "reason": "mandate_attested"}
    if action == "add_stakeholder":
        percentage = str(payload.get("percentage") or "")
        if not holding_promotable(
            source_text,
            percentage,
            str(payload.get("basis") or ""),
            subject=str(payload.get("name") or ""),
        ):
            return {"supported": False, "reason": "holding_not_attested"}
        if percentage and not percentage_in_source(source_text, percentage):
            return {"supported": False, "reason": "percentage_not_in_source"}
        return {"supported": True, "reason": "holding_attested"}
    if action == "add_event":
        fact = {
            "normalized_value": payload.get("event_type") or payload.get("value") or payload.get("title") or "",
            "source_text": source_text,
            "modality": payload.get("modality") or "actual",
            "verification": "supported_by_source",
        }
        if not event_promotable(fact):
            return {"supported": False, "reason": "event_not_attested"}
        date = str(payload.get("date") or "")
        if date and date not in dates_in_source(source_text) and date not in source_text:
            return {"supported": False, "reason": "event_date_not_attested"}
        return {"supported": True, "reason": "event_attested"}
    return {"supported": False, "reason": "unknown_action"}
