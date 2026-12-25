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


def _non_empty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(str(value or "").strip())


def _invalid_optional_page(item: dict[str, Any]) -> bool:
    return "page" in item and not _optional_page(item.get("page"))


def _officer_error(item: dict[str, Any]) -> str:
    if not _non_empty_string(item.get("name")):
        return "officer name must be a non-empty string"
    if not _non_empty_string(item.get("role")):
        return "officer role must be a non-empty string"
    if _invalid_optional_page(item):
        return "officer page must be an integer"
    if not _optional_modality(item.get("modality")):
        return "officer modality is invalid"
    if str(item.get("mandate") or "") not in _MANDATES:
        return "officer mandate is invalid"
    if str(item.get("person_kind") or "") not in _PERSON_KINDS:
        return "officer person_kind is invalid"
    if not _optional_string(item, "source_text"):
        return "officer source_text must be a string"
    return ""


def _stakeholder_error(item: dict[str, Any]) -> str:
    if not _non_empty_string(item.get("name")):
        return "stakeholder name must be a non-empty string"
    if parse_decimal(item.get("percentage")) is None:
        return "stakeholder percentage must be a finite number"
    if _invalid_optional_page(item):
        return "stakeholder page must be an integer"
    if not _optional_modality(item.get("modality")):
        return "stakeholder modality is invalid"
    if not _optional_string(item, "basis"):
        return "stakeholder basis must be a string"
    if not _optional_string(item, "source_text"):
        return "stakeholder source_text must be a string"
    return ""


def _claim_object_error(obj: Any) -> str:
    if obj is not None and not isinstance(obj, (str, int, float)):
        return "claim object must be a string or finite number"
    if isinstance(obj, float) and parse_decimal(obj) is None:
        return "claim object must be a finite number"
    return ""


def _claim_error(item: dict[str, Any]) -> str:
    if not _non_empty_string(item.get("predicate")):
        return "claim predicate must be a non-empty string"
    if not _optional_string(item, "subject"):
        return "claim subject must be a string"
    object_error = _claim_object_error(item.get("object"))
    if object_error:
        return object_error
    if _invalid_optional_page(item):
        return "claim page must be an integer"
    if not _optional_modality(item.get("modality")):
        return "claim modality is invalid"
    if not _optional_string(item, "source_text"):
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
