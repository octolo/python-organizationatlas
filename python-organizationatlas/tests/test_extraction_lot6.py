from organizationatlas.extraction import compare_modes, extract_text, score_extraction


TEXT = "M. Jean Dupont, directeur général. Assemblée générale le 15 juin 2024."
EXPECTED = {
    "names": ["Jean Dupont"],
    "events": ["assemblée générale"],
    "facts": [
        {"category": "event", "normalized_value": "assemblée générale", "modality": "unknown"},
    ],
}


def test_compare_modes_scores_nlp_and_llm_only_separately():
    report = compare_modes(TEXT, EXPECTED)

    assert set(report) == {"nlp_only", "llm_only"}
    assert report["nlp_only"]["names"]["recall"] == 1
    assert report["llm_only"]["names"]["recall"] == 0
    assert report["nlp_only"]["f1"] > report["llm_only"]["f1"]
    assert score_extraction(extract_text(TEXT), EXPECTED)["f1"] == report["nlp_only"]["f1"]
