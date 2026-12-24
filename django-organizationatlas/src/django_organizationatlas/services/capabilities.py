"""Allowed extraction destinations and their business actions."""

from __future__ import annotations

EXTRACTION_CAPABILITIES = {
    "add_person": {
        "destination": "People",
        "model": "organizationatlasperson",
        "actions": ["create", "match"],
    },
    "add_event": {
        "destination": "Events",
        "model": "organizationatlasevent",
        "actions": ["create", "match", "add_source"],
    },
    "add_officer": {
        "destination": "Officers",
        "model": "organizationatlasperson",
        "actions": ["create", "match"],
        "requires": ["person"],
    },
    "close_officer": {
        "destination": "Officers",
        "model": "organizationatlasperson",
        "actions": ["close"],
        "requires": ["person"],
    },
    "update_officer": {
        "destination": "Officers",
        "model": "organizationatlasperson",
        "actions": ["update"],
        "requires": ["person"],
    },
    "add_stakeholder": {
        "destination": "Stakeholders",
        "model": "organizationatlasstakeholderrelation",
        "actions": ["create", "match"],
        "requires": ["person"],
    },
    "keep_fact": {
        "destination": "Unclassified facts",
        "model": "",
        "actions": ["keep"],
    },
}

COMPATIBLE_DESTINATIONS = {
    "keep_fact": ["keep_fact", "add_person", "add_event", "add_officer", "add_stakeholder"],
    "add_person": ["add_person", "keep_fact"],
    "add_event": ["add_event", "keep_fact"],
    "add_officer": ["add_officer", "close_officer", "update_officer", "keep_fact"],
    "close_officer": ["close_officer", "add_officer", "keep_fact"],
    "update_officer": ["update_officer", "add_officer", "keep_fact"],
    "add_stakeholder": ["add_stakeholder", "keep_fact"],
}


def capability_for(action: str) -> dict:
    """Return the registered capability for a proposal action."""
    return dict(EXTRACTION_CAPABILITIES.get(action) or {})


def compatible_destinations(action: str) -> list[str]:
    """Return destinations a reviewer may assign to this proposal."""
    return list(COMPATIBLE_DESTINATIONS.get(action) or [action])
