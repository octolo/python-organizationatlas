import json
from pathlib import Path

from organizationatlas.extraction import extract_text, score_extraction

HOLDOUT_DIR = Path(__file__).parent / "corpus" / "holdout"
# Measured on the beta engine with local NLP available. The floor locks that baseline.
BASELINE_MEAN_F1 = 0.75


def _cases() -> list[dict]:
    payload = json.loads((HOLDOUT_DIR / "annotations.json").read_text(encoding="utf-8"))
    return list(payload["cases"])


def test_holdout_files_match_the_index():
    cases = _cases()
    assert len(cases) >= 8
    forms = {case["legal_form"] for case in cases}
    assert {"SAS", "SARL", "SA", "SCI", "SCIC"} <= forms
    for case in cases:
        text_path = HOLDOUT_DIR / case["text_file"]
        assert text_path.is_file(), case["id"]
        assert text_path.read_text(encoding="utf-8").strip()
        expected = case["expected"]
        assert "names" in expected
        assert "events" in expected
        assert "facts" in expected


def test_holdout_keeps_the_measured_baseline():
    scores = []
    for case in _cases():
        text = (HOLDOUT_DIR / case["text_file"]).read_text(encoding="utf-8")
        scored = score_extraction(extract_text(text), case["expected"])
        scores.append(scored["f1"])
    assert scores
    assert sum(scores) / len(scores) >= BASELINE_MEAN_F1
