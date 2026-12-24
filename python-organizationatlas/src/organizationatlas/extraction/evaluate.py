"""Score extraction output against an annotated reference set."""

from __future__ import annotations

import unicodedata
from typing import Any

from .assertions import locate_quote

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


def score_gold(result: dict[str, Any], gold: dict[str, Any], text: str = "") -> dict[str, Any]:
    """Score assertion-level gold without treating an empty extraction as correct."""
    expected = list(gold.get("assertions") or [])
    predicted = _predicted_assertions(result)
    assertion_scores = _prf_assertions(_assertion_keys(predicted), _assertion_keys(expected))
    if expected and not predicted:
        assertion_scores = {"precision": 0.0, "recall": 0.0, "f1": 0.0}
    evidence_total = 0
    evidence_valid = 0
    pages = [text] if text else []
    ambiguous = 0
    unlocated = 0
    for item in predicted:
        quote = str(item.get("source_text") or "")
        if not quote:
            continue
        evidence_total += 1
        if pages:
            located = locate_quote(pages, quote, item.get("source_page") or item.get("page"))
            status = located.get("location_status")
            if status == "located":
                evidence_valid += 1
            elif status == "ambiguous":
                ambiguous += 1
            else:
                unlocated += 1
            continue
        evidence_valid += 1
    dates_expected = {_fold(item) for item in gold.get("dates") or [] if _fold(item)}
    dates_actual = {_fold(item) for item in result.get("dates") or [] if _fold(item)}
    forbidden_events = {_fold(item) for item in gold.get("forbidden_actual_events") or []}
    actual_events = {
        _fold(fact.get("normalized_value"))
        for fact in result.get("facts") or []
        if fact.get("category") == "event" and str(fact.get("modality") or "") in {"actual", "decided"}
    }
    forbidden_officers = {
        f"{_name_key(item.get('name'))}:{_fold(item.get('role'))}"
        for item in gold.get("forbidden_officers") or []
        if isinstance(item, dict)
    }
    predicted_officers = _officers(result)
    false_positive_events = sorted(forbidden_events & actual_events)
    false_positive_officers = sorted(forbidden_officers & predicted_officers)
    return {
        "assertions": assertion_scores,
        "dates": _prf(dates_actual, dates_expected) if dates_expected else {"precision": 1.0, "recall": 1.0, "f1": 1.0},
        "evidence_valid": evidence_valid,
        "evidence_total": evidence_total,
        "evidence_rate": round(evidence_valid / evidence_total, 4) if evidence_total else 1.0,
        "evidence_ambiguous": ambiguous,
        "evidence_unlocated": unlocated,
        "empty_extraction": bool(expected) and not predicted,
        "false_positive_events": false_positive_events,
        "false_positive_officers": false_positive_officers,
        "critical_ok": not false_positive_events and not false_positive_officers,
        "f1": assertion_scores["f1"],
    }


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


def _predicted_assertions(result: dict[str, Any]) -> list[dict[str, Any]]:
    claims = [item for item in result.get("claims") or [] if isinstance(item, dict)]
    if claims:
        return claims
    rows = []
    for fact in result.get("facts") or []:
        if not isinstance(fact, dict):
            continue
        rows.append(
            {
                "subject": fact.get("normalized_value") or fact.get("value") or "",
                "predicate": "mentioned" if fact.get("category") == "event" else str(fact.get("category") or ""),
                "object": "",
                "modality": fact.get("modality") or "",
                "source_text": fact.get("source_text") or "",
            }
        )
    return rows


def _assertion_keys(items: list[dict[str, Any]]) -> set[str]:
    keys = set()
    for item in items:
        predicate = _fold(item.get("predicate"))
        obj = _fold(item.get("object"))
        subject = _name_key(item.get("subject"))
        modality = _fold(item.get("modality"))
        polarity = _fold(item.get("polarity"))
        basis = _fold((item.get("qualifiers") or {}).get("basis") or item.get("basis"))
        if predicate == "holds_stake":
            keys.add("|".join([subject, predicate, obj, basis, polarity]))
            continue
        keys.add("|".join([subject, predicate, obj, modality]))
    return {key for key in keys if key.strip("|")}


def _prf_assertions(predicted: set[str], expected: set[str]) -> dict[str, float]:
    remaining = set(predicted)
    matched_expected = set()
    for key in expected:
        if key in remaining:
            remaining.remove(key)
            matched_expected.add(key)
            continue
        parts = key.split("|")
        if parts and parts[-1] == "":
            prefix = "|".join(parts[:-1]) + "|"
            match = next((item for item in remaining if item.startswith(prefix)), None)
            if match:
                remaining.remove(match)
                matched_expected.add(key)
    true_positive = len(matched_expected)
    precision = 1.0 if not predicted else round(true_positive / len(predicted), 4)
    recall = 1.0 if not expected else round(true_positive / len(expected), 4)
    f1 = 0.0 if precision + recall == 0 else round(2 * precision * recall / (precision + recall), 4)
    if not predicted and not expected:
        precision = recall = f1 = 1.0
    return {"precision": precision, "recall": recall, "f1": f1}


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
