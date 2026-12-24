from organizationatlas.extraction import enhance_extraction, extract_text
from organizationatlas.extraction import ai as extraction_ai
from organizationatlas.extraction.engine import _extract_pages


def _event(result, name):
    return next(fact for fact in result["facts"] if fact.get("normalized_value") == name)


def test_studied_capital_increase_is_not_actual():
    result = extract_text("La question d'une augmentation de capital est étudiée pour le prochain exercice.")
    assert _event(result, "augmentation de capital")["modality"] == "unknown"


def test_agenda_mention_of_capital_increase_is_not_actual():
    result = extract_text("Une augmentation de capital figure à l'ordre du jour.")
    assert _event(result, "augmentation de capital")["modality"] == "unknown"


def test_draft_minutes_are_not_a_held_meeting():
    result = extract_text("Projet de procès-verbal d'une assemblée générale à venir.")
    modalities = {
        fact["normalized_value"]: fact.get("modality")
        for fact in result["facts"]
        if fact.get("category") == "event"
    }
    assert modalities.get("procès-verbal") in {"proposed", "unknown"}
    assert modalities.get("assemblée générale") in {"proposed", "unknown"}
    assert "actual" not in modalities.values()


def test_completed_capital_increase_stays_actual():
    result = extract_text("Le capital social a été augmenté d'un montant nominal de 4.000 euros.")
    assert _event(result, "augmentation de capital")["modality"] == "actual"


def test_following_page_vote_does_not_rewrite_unrelated_events():
    result = _extract_pages(
        [
            "Résolution 1 : nomination de Jean Dupont comme président.\n"
            "Assemblée générale extraordinaire.\n"
            "Augmentation de capital réalisée ce jour.",
            "Cette résolution est rejetée.",
        ],
        status="extracted",
    )
    modalities = {
        fact["normalized_value"]: fact.get("modality")
        for fact in result["facts"]
        if fact.get("category") == "event"
    }
    assert modalities["nomination"] != "rejected" or modalities["assemblée générale"] != "rejected"
    assert modalities["augmentation de capital"] == "actual"


def test_two_resolutions_keep_distinct_vote_results():
    result = _extract_pages(
        [
            "Première résolution : nomination de Jean Dupont.\n"
            "Deuxième résolution : augmentation de capital.",
            "La première résolution est rejetée. La deuxième résolution est adoptée.",
        ],
        status="extracted",
    )
    modalities = {
        fact["normalized_value"]: fact.get("modality")
        for fact in result["facts"]
        if fact.get("category") == "event"
    }
    assert not (
        modalities.get("nomination") == "rejected" and modalities.get("augmentation de capital") == "rejected"
    )


def test_predecessor_role_does_not_create_an_officer():
    result = extract_text("M. Jean Dupont déclare que son prédécesseur exerçait la fonction de président.")
    assert not any(item.get("name") == "Jean Dupont" for item in result["officers"])
    holds = [item for item in result["relations"] if item.get("relation_type") == "holds_role"]
    assert not any(item.get("status") == "resolved" and item.get("source") == "Jean Dupont" for item in holds)


def test_llm_authorized_demotes_an_nlp_actual_candidate(monkeypatch):
    text = "Une augmentation de capital figure à l'ordre du jour."
    result = extract_text(text)

    def fake_run(intent, instruction, pages, **kwargs):
        return (
            {
                "extracted": {
                    "entities": [
                        {
                            "kind": "event",
                            "name": "augmentation de capital",
                            "modality": "authorized",
                            "source_text": text,
                            "page": 1,
                        }
                    ],
                    "claims": [],
                    "officers": [],
                    "stakeholders": [],
                }
            },
            "fake",
            False,
            False,
        )

    monkeypatch.setattr(extraction_ai, "_run_intent", fake_run)
    enhanced = enhance_extraction(result, [text], enabled=True)
    capital = _event(enhanced, "augmentation de capital")
    assert capital["modality"] == "authorized"


def test_missing_llm_event_modality_is_not_stored_as_actual(monkeypatch):
    text = "La scission envisagée des titres est évoquée."
    result = extract_text(text)

    def fake_run(intent, instruction, pages, **kwargs):
        return (
            {
                "extracted": {
                    "entities": [
                        {
                            "kind": "event",
                            "name": "scission",
                            "source_text": text,
                            "page": 1,
                        }
                    ]
                }
            },
            "fake",
            False,
            False,
        )

    monkeypatch.setattr(extraction_ai, "_run_intent", fake_run)
    enhanced = enhance_extraction(result, [text], enabled=True)
    scission = _event(enhanced, "scission")
    assert scission.get("modality") in {None, "", "unknown"}
    assert scission.get("modality") != "actual"


def test_ai_officer_is_kept_when_nlp_already_found_another_officer(monkeypatch):
    text = "M. Jean Dupont, directeur général. Claire Bernard est nommée présidente."
    result = extract_text(text)

    def fake_run(intent, instruction, pages, **kwargs):
        return (
            {
                "extracted": {
                    "entities": [],
                    "officers": [
                        {
                            "name": "Claire Bernard",
                            "role": "présidente",
                            "mandate": "appointed",
                            "source_text": "Claire Bernard est nommée présidente.",
                            "page": 1,
                        }
                    ],
                    "stakeholders": [],
                    "claims": [],
                }
            },
            "fake",
            False,
            False,
        )

    monkeypatch.setattr(extraction_ai, "_run_intent", fake_run)
    enhanced = enhance_extraction(result, [text], enabled=True)
    officers = {(item.get("name"), str(item.get("role") or "").casefold()) for item in enhanced["officers"]}
    assert ("Claire Bernard", "présidente") in officers
