"""Strict local schema for extract payloads, independent of the provider."""

from __future__ import annotations

from typing import Any

from .assertions import ALLOWED_MODALITIES
from .values import parse_decimal

EXTRACT_SCHEMA_VERSION = "2"
_LIST_FIELDS = ("entities", "officers", "stakeholders", "claims")
_MANDATES = {"", "current", "leaving", "appointed", "modified"}
_PERSON_KINDS = {"", "natural", "legal"}


def validate_extract_lists(candidate: dict[str, Any]) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    """Keep valid items and quarantine malformed ones without dropping the chunk."""
    cleaned: dict[str, list[dict[str, Any]]] = {key: [] for key in _LIST_FIELDS}
    quarantine: list[dict[str, Any]] = []
    for field in _LIST_FIELDS:
        value = candidate.get(field, [])
        if value is None:
            value = []
        if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
            raise ValueError(f"AI extract field {field!r} must be a list of objects.")
        for index, item in enumerate(value):
            error = _item_error(field, item)
            if error:
                quarantine.append({"field": field, "kind": field[:-1], "index": index, "error": error, "item": item})
                continue
            cleaned[field].append(item)
    return cleaned, quarantine


def _item_error(field: str, item: dict[str, Any]) -> str:
    if field == "entities":
        return _entity_error(item)
    if field == "officers":
        return _officer_error(item)
    if field == "stakeholders":
        return _stakeholder_error(item)
    return _claim_error(item)


def _entity_error(item: dict[str, Any]) -> str:
    if not _optional_string(item, "kind") or not _required_string(item, "name", "value"):
        return "entity requires string name"
    if not _optional_page(item.get("page")):
        return "entity page must be an integer"
    if not _optional_modality(item.get("modality")):
        return "entity modality is invalid"
    if "source_text" in item and item.get("source_text") is not None and not isinstance(item.get("source_text"), str):
        return "entity source_text must be a string"
    return ""


def _officer_error(item: dict[str, Any]) -> str:
    if not isinstance(item.get("name"), str) or not str(item.get("name") or "").strip():
        return "officer name must be a non-empty string"
    if not isinstance(item.get("role"), str) or not str(item.get("role") or "").strip():
        return "officer role must be a non-empty string"
    if "page" in item and not _optional_page(item.get("page")):
        return "officer page must be an integer"
    if not _optional_modality(item.get("modality")):
        return "officer modality is invalid"
    mandate = str(item.get("mandate") or "")
    if mandate not in _MANDATES:
        return "officer mandate is invalid"
    kind = str(item.get("person_kind") or "")
    if kind not in _PERSON_KINDS:
        return "officer person_kind is invalid"
    if "source_text" in item and item.get("source_text") is not None and not isinstance(item.get("source_text"), str):
        return "officer source_text must be a string"
    return ""


def _stakeholder_error(item: dict[str, Any]) -> str:
    if not isinstance(item.get("name"), str) or not str(item.get("name") or "").strip():
        return "stakeholder name must be a non-empty string"
    if parse_decimal(item.get("percentage")) is None:
        return "stakeholder percentage must be a finite number"
    if "page" in item and not _optional_page(item.get("page")):
        return "stakeholder page must be an integer"
    if not _optional_modality(item.get("modality")):
        return "stakeholder modality is invalid"
    if "basis" in item and item.get("basis") is not None and not isinstance(item.get("basis"), str):
        return "stakeholder basis must be a string"
    if "source_text" in item and item.get("source_text") is not None and not isinstance(item.get("source_text"), str):
        return "stakeholder source_text must be a string"
    return ""


def _claim_error(item: dict[str, Any]) -> str:
    if not isinstance(item.get("predicate"), str) or not str(item.get("predicate") or "").strip():
        return "claim predicate must be a non-empty string"
    if "subject" in item and item.get("subject") is not None and not isinstance(item.get("subject"), str):
        return "claim subject must be a string"
    obj = item.get("object")
    if obj is not None and not isinstance(obj, (str, int, float)):
        return "claim object must be a string or finite number"
    if isinstance(obj, float) and parse_decimal(obj) is None:
        return "claim object must be a finite number"
    if "page" in item and not _optional_page(item.get("page")):
        return "claim page must be an integer"
    if not _optional_modality(item.get("modality")):
        return "claim modality is invalid"
    if "source_text" in item and item.get("source_text") is not None and not isinstance(item.get("source_text"), str):
        return "claim source_text must be a string"
    return ""


def _required_string(item: dict[str, Any], *keys: str) -> bool:
    for key in keys:
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return True
    return False


def _optional_string(item: dict[str, Any], key: str) -> bool:
    if key not in item or item.get(key) is None:
        return True
    return isinstance(item.get(key), str)


def _optional_page(value: Any) -> bool:
    if value is None or value == "":
        return True
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return value >= 1
    if isinstance(value, str) and value.isdigit():
        return int(value) >= 1
    return False


def _optional_modality(value: Any) -> bool:
    if value is None or value == "":
        return True
    if not isinstance(value, str):
        return False
    folded = value.strip().casefold()
    return folded in ALLOWED_MODALITIES or folded == "authorised"
