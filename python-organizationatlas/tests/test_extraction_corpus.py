import json
from pathlib import Path

import pytest

from organizationatlas.extraction import extract_text, score_extraction

CORPUS_DIR = Path(__file__).parent / "corpus"
# Measured on the beta engine with the French spaCy large model. Floors lock that baseline.
ORIGINAL_CASE_IDS = {
    "bodacc_capital_increase",
    "bodacc_accounts_filing",
    "president_capital_increase",
    "ag_no_dissolution",
    "ag_equity_rebuilt",
    "age_meeting_held",
}
ORIGINAL_MEAN_F1 = 1.0
BASELINE_MEAN_F1 = 0.85
BASELINE_EVENT_RECALL = 0.80
BASELINE_NAME_RECALL = 0.90


def _cases() -> list[dict]:
    payload = json.loads((CORPUS_DIR / "annotations.json").read_text(encoding="utf-8"))
    return list(payload["cases"])


def test_annotated_corpus_files_match_the_index():
    cases = _cases()
    assert len(cases) >= 12
    families = {case["family"] for case in cases}
    assert {"bodacc", "decision", "minutes", "ocr", "statutes"} <= families
    for case in cases:
        text_path = CORPUS_DIR / case["text_file"]
        assert text_path.is_file(), case["id"]
        assert text_path.read_text(encoding="utf-8").strip()
        expected = case["expected"]
        assert "names" in expected
        assert "events" in expected
        assert "facts" in expected


def _require_french_large_nlp() -> None:
    pytest.importorskip("spacy")
    pytest.importorskip("fr_core_news_lg")


def test_annotated_corpus_keeps_the_measured_baseline():
    _require_french_large_nlp()
    scores = []
    event_recalls = []
    name_recalls = []
    for case in _cases():
        text = (CORPUS_DIR / case["text_file"]).read_text(encoding="utf-8")
        scored = score_extraction(extract_text(text), case["expected"])
        scores.append(scored["f1"])
        event_recalls.append(scored["events"]["recall"])
        name_recalls.append(scored["names"]["recall"])
    assert sum(scores) / len(scores) >= BASELINE_MEAN_F1
    assert sum(event_recalls) / len(event_recalls) >= BASELINE_EVENT_RECALL
    assert sum(name_recalls) / len(name_recalls) >= BASELINE_NAME_RECALL
    original_scores = [
        score_extraction(
            extract_text((CORPUS_DIR / case["text_file"]).read_text(encoding="utf-8")),
            case["expected"],
        )["f1"]
        for case in _cases()
        if case["id"] in ORIGINAL_CASE_IDS
    ]
    assert original_scores
    assert sum(original_scores) / len(original_scores) >= ORIGINAL_MEAN_F1


def test_annotated_corpus_keeps_critical_event_modalities():
    for case in _cases():
        result = extract_text((CORPUS_DIR / case["text_file"]).read_text(encoding="utf-8"))
        actual_events = {
            str(fact.get("normalized_value") or "").casefold()
            for fact in result["facts"]
            if fact.get("category") == "event" and fact.get("modality") in {"actual", "decided"}
        }
        for event in case.get("forbidden_actual_events") or []:
            assert event.casefold() not in actual_events, case["id"]
        expected_events = {str(event).casefold() for event in case["expected"].get("events") or []}
        if "augmentation de capital" in expected_events:
            assert "augmentation de capital" in {event.casefold() for event in result["events"]}, case["id"]


def test_score_extraction_folds_accents_and_legal_forms():
    scored = score_extraction(
        {
            "names": ["ALTAIR Société", "Marie Martin"],
            "events": ["assemblee generale"],
            "facts": [
                {
                    "category": "event",
                    "normalized_value": "assemblee generale",
                    "modality": "actual",
                }
            ],
        },
        {
            "names": ["ALTAIR", "Marie Martin"],
            "events": ["assemblée générale"],
            "facts": [
                {
                    "category": "event",
                    "normalized_value": "assemblée générale",
                    "modality": "actual",
                }
            ],
        },
    )
    assert scored["names"]["f1"] == 1
    assert scored["events"]["f1"] == 1
    assert scored["modalities"]["f1"] == 1
