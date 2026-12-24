from organizationatlas.extraction import extract_text, score_extraction

CORPUS = (
    {
        "text": (
            "M. Jean Dupont, directeur général, a annoncé le 15 septembre 2025 "
            "un investissement de 2,5 millions d'euros."
        ),
        "expected": {
            "names": ["Jean Dupont"],
            "events": [],
            "facts": [],
        },
    },
    {
        "text": "L'assemblée générale autorise le président à procéder à une augmentation de capital.",
        "expected": {
            "names": [],
            "events": ["assemblée générale", "augmentation de capital"],
            "facts": [
                {
                    "category": "event",
                    "normalized_value": "assemblée générale",
                    "modality": "actual",
                },
                {
                    "category": "event",
                    "normalized_value": "augmentation de capital",
                    "modality": "authorized",
                },
            ],
        },
    },
    {
        "text": "Convocation à l'assemblée générale du 15 juin 2024.",
        "expected": {
            "names": [],
            "events": ["assemblée générale"],
            "facts": [
                {
                    "category": "event",
                    "normalized_value": "assemblée générale",
                    "modality": "proposed",
                },
            ],
        },
    },
)


def test_reference_corpus_keeps_a_minimum_f1():
    scores = []
    for case in CORPUS:
        result = extract_text(case["text"])
        scored = score_extraction(result, case["expected"])
        scores.append(scored["f1"])
        if case["expected"]["facts"]:
            assert scored["modalities"]["recall"] == 1
    assert min(scores) >= 0.6
    assert sum(scores) / len(scores) >= 0.7
