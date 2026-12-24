"""Score extraction output against an annotated reference set."""

from __future__ import annotations

import unicodedata
from typing import Any

_NAME_SUFFIXES = (
    " societe",
    " sas",
    " sa",
    " sarl",
    " sci",
    " snc",
)


def compare_modes(
    text: str,
    expected: dict[str, Any],
    modes: tuple[str, ...] = ("nlp_only", "llm_only"),
) -> dict[str, Any]:
    """Score the same text in each extraction mode."""
    from .engine import extract_text

    return {mode: score_extraction(extract_text(text, mode=mode), expected) for mode in modes}


def compare_results(live: dict[str, Any], candidate: dict[str, Any]) -> dict[str, list[str]]:
    """Return names and events added or removed by a candidate extraction."""
    return {
        "names_added": _delta(live.get("names"), candidate.get("names"), added=True),
        "names_removed": _delta(live.get("names"), candidate.get("names"), added=False),
        "events_added": _delta(live.get("events"), candidate.get("events"), added=True),
        "events_removed": _delta(live.get("events"), candidate.get("events"), added=False),
    }


def _delta(live: Any, candidate: Any, *, added: bool) -> list[str]:
    left = {_fold(item) for item in live or [] if _fold(item)}
    right = {_fold(item) for item in candidate or [] if _fold(item)}
    values = right - left if added else left - right
    return sorted(values)


def score_extraction(result: dict[str, Any], expected: dict[str, Any]) -> dict[str, Any]:
    """Return precision, recall and F1 for names, events and modalities.

    Officers are scored when the expected payload includes them. Accents and
    trailing legal-form suffixes are ignored so equivalent labels match.
    """
    scores: dict[str, Any] = {
        "names": _prf(_names(result.get("names")), _names(expected.get("names"))),
        "events": _prf(_events(result.get("events")), _events(expected.get("events"))),
        "modalities": _prf(_modalities(result), _modalities(expected)),
    }
    if "officers" in expected:
        scores["officers"] = _prf(_officers(result), _officers(expected))
    parts = [item["f1"] for item in scores.values() if isinstance(item, dict)]
    scores["f1"] = round(sum(parts) / len(parts), 4)
    return scores


def _fold(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    stripped = "".join(char for char in text if not unicodedata.combining(char))
    return " ".join(stripped.casefold().split())


def _name_key(value: Any) -> str:
    key = _fold(value)
    for suffix in _NAME_SUFFIXES:
        if key.endswith(suffix):
            return key[: -len(suffix)].strip()
    return key


def _event_key(value: Any) -> str:
    return _fold(value)


def _names(items: Any) -> set[str]:
    return {_name_key(item) for item in items or [] if _name_key(item)}


def _events(items: Any) -> set[str]:
    return {_event_key(item) for item in items or [] if _event_key(item)}


def _modalities(payload: dict[str, Any]) -> set[str]:
    rows = payload.get("facts") or payload.get("modalities") or []
    values = set()
    for item in rows:
        if isinstance(item, dict) and item.get("category") == "event":
            event = _event_key(item.get("normalized_value"))
            modality = _fold(item.get("modality") or "actual")
            if event:
                values.add(f"{event}:{modality}")
        elif isinstance(item, str) and _fold(item):
            values.add(_fold(item))
    return values


def _officers(payload: dict[str, Any]) -> set[str]:
    values = set()
    for item in payload.get("officers") or []:
        if not isinstance(item, dict):
            continue
        name = _name_key(item.get("name"))
        role = _fold(item.get("role"))
        if name and role:
            values.add(f"{name}:{role}")
    return values


def _prf(actual: set[str], expected: set[str]) -> dict[str, float]:
    true_positive = len(actual & expected)
    if not actual and not expected:
        precision = 1.0
        recall = 1.0
    else:
        precision = true_positive / len(actual) if actual else 0.0
        recall = true_positive / len(expected) if expected else 0.0
    f1 = 0.0 if precision + recall == 0 else 2 * precision * recall / (precision + recall)
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
    }
