import pytest
from django.core.files.base import ContentFile

from django_organizationatlas.models import OrganizationAtlasDocument, OrganizationAtlasOrganization
from django_organizationatlas.services.extraction import extract_stored_document
from django_organizationatlas.services.proposals import reject_proposal


def _document(tmp_path, settings, text: str) -> OrganizationAtlasDocument:
    settings.MEDIA_ROOT = tmp_path
    organization = OrganizationAtlasOrganization.objects.create(
        denomination="Boursorama",
        code="351058151",
        source="INSEE",
        country_code="FR",
    )
    document = OrganizationAtlasDocument(
        organization=organization,
        document_type="pv",
        title="Assemblée générale",
        source="manual",
        country_code="FR",
    )
    document.file.save("notice.txt", ContentFile(text.encode()), save=True)
    return document


@pytest.mark.django_db
def test_extract_does_not_enable_ai_by_default(tmp_path, settings, monkeypatch):
    document = _document(
        tmp_path,
        settings,
        "M. Jean Dupont, directeur général. Situation trimestrielle au 30 septembre 2026.",
    )
    called = {"enhance": 0, "summarize": 0}

    def fail_enhance(*args, **kwargs):
        called["enhance"] += 1
        raise AssertionError("AI extraction must stay disabled by default.")

    def fail_summarize(*args, **kwargs):
        called["summarize"] += 1
        raise AssertionError("AI summary must stay disabled by default.")

    monkeypatch.setattr("django_organizationatlas.services.extraction.enhance_extraction", fail_enhance)
    monkeypatch.setattr("django_organizationatlas.services.extraction.summarize_pages", fail_summarize)

    result = extract_stored_document(document)
    document.refresh_from_db()

    assert result["status"] == "extracted"
    assert "ai" not in document.search_data
    assert "Jean Dupont" in document.resume
    assert called == {"enhance": 0, "summarize": 0}


@pytest.mark.django_db
def test_extract_llm_only_reads_the_document_without_nlp_facts(tmp_path, settings, monkeypatch):
    settings.ORGANIZATIONATLAS_AI_ENABLED = True
    settings.ORGANIZATIONATLAS_EXTRACTION_MODE = "llm_only"
    document = _document(
        tmp_path,
        settings,
        "M. Jean Dupont, directeur général. Situation trimestrielle au 30 septembre 2026.",
    )
    seen = {}

    def fake_enhance(result, pages, **kwargs):
        seen["mode"] = kwargs.get("mode")
        seen["facts"] = list(result.get("facts") or [])
        merged = dict(result)
        merged["ai"] = {"status": "applied", "provider": "fake"}
        return merged

    monkeypatch.setattr("django_organizationatlas.services.extraction.enhance_extraction", fake_enhance)
    monkeypatch.setattr(
        "django_organizationatlas.services.extraction.summarize_pages",
        lambda *args, **kwargs: "",
    )

    result = extract_stored_document(document)

    assert seen["mode"] == "llm_only"
    assert seen["facts"] == []
    assert result["mode"] == "llm_only"
    assert result["representation"]["pages"][0]["text"]
    assert result["metrics"]["mode"] == "llm_only"


@pytest.mark.django_db
def test_extract_sends_compact_review_examples_to_optional_ai(tmp_path, settings, monkeypatch):
    settings.ORGANIZATIONATLAS_AI_ENABLED = True
    first = _document(
        tmp_path,
        settings,
        "M. Jean Dupont, directeur général. Situation trimestrielle au 30 septembre 2026.",
    )
    extract_stored_document(first)
    officer = first.extraction_proposals.get(action="add_officer")
    reject_proposal(officer, reason="wrong identity")
    second = OrganizationAtlasDocument(
        organization=first.organization,
        document_type="pv",
        title="Assemblée suivante",
        source="manual",
        country_code="FR",
    )
    second.file.save(
        "next.txt",
        ContentFile(b"Claire Bernard est nommee presidente."),
        save=True,
    )
    seen = {}

    def fake_enhance(result, pages, **kwargs):
        seen["examples"] = list((kwargs.get("business_context") or {}).get("review_examples") or [])
        merged = dict(result)
        merged["ai"] = {"status": "applied", "provider": "fake"}
        return merged

    monkeypatch.setattr("django_organizationatlas.services.extraction.enhance_extraction", fake_enhance)
    monkeypatch.setattr(
        "django_organizationatlas.services.extraction.summarize_pages",
        lambda *args, **kwargs: "",
    )

    extract_stored_document(second)

    assert seen["examples"]
    assert seen["examples"][0]["reject_reason"] == "wrong identity"
    assert seen["examples"][0]["name"] == "Jean Dupont"
    assert "source_text" not in seen["examples"][0]
    assert "chosen_person_id" not in seen["examples"][0]


@pytest.mark.django_db
def test_extract_uses_optional_ai_for_facts_and_resume(tmp_path, settings, monkeypatch):
    settings.ORGANIZATIONATLAS_AI_ENABLED = True
    document = _document(
        tmp_path,
        settings,
        "Claire Bernard est nommée présidente. Paul Durand détient 12,5 % du capital.",
    )

    def fake_enhance(result, pages, **kwargs):
        assert kwargs["enabled"] is True
        tracer = kwargs.get("tracer")
        assert callable(tracer)
        tracer(
            {
                "intent": "extract",
                "instruction": "extract facts",
                "context": {"intent": "extract", "business_context": {"document_type": "pv"}},
                "provider_name": "fake",
                "model_name": "fake-small",
                "usage": {"input_tokens": 11, "output_tokens": 7, "total_tokens": 18, "total_cost": 0.02},
                "response": {"extracted": {}},
            }
        )
        merged = dict(result)
        merged["facts"] = list(result.get("facts") or []) + [
            {
                "category": "person",
                "value": "Claire Bernard",
                "normalized_value": "Claire Bernard",
                "source_page": 1,
                "source_text": "Claire Bernard est nommée présidente.",
                "rule": "ai.aiproviders",
                "rule_version": "2",
            }
        ]
        merged["relations"] = list(result.get("relations") or []) + [
            {
                "source": "Claire Bernard",
                "target": "présidente",
                "relation_type": "holds_role",
                "source_page": 1,
                "source_text": "Claire Bernard est nommée présidente.",
                "status": "resolved",
            }
        ]
        merged["names"] = list(result.get("names") or []) + ["Claire Bernard"]
        merged["ai"] = {"status": "applied", "provider": "fake"}
        return merged

    monkeypatch.setattr("django_organizationatlas.services.extraction.enhance_extraction", fake_enhance)

    def fake_summarize(*args, **kwargs):
        tracer = kwargs.get("tracer")
        assert callable(tracer)
        tracer(
            {
                "intent": "summarize",
                "instruction": "summarize",
                "context": {"intent": "summarize"},
                "provider_name": "fake",
                "model_name": "fake-small",
                "usage": {"input_tokens": 5, "output_tokens": 3, "total_tokens": 8},
                "response": {"summary": "Claire Bernard est nommée présidente de la société."},
            }
        )
        return "Claire Bernard est nommée présidente de la société."

    monkeypatch.setattr(
        "django_organizationatlas.services.extraction.summarize_pages",
        fake_summarize,
    )

    result = extract_stored_document(document)
    document.refresh_from_db()

    assert result["ai"]["status"] == "applied"
    assert result["ai"]["usage"]["input_tokens"] == 16
    assert result["ai"]["usage"]["output_tokens"] == 10
    assert result["ai"]["usage"]["total_tokens"] == 26
    from django.apps import apps

    if apps.is_installed("django_aiproviders"):
        assert len(result["ai"]["handle_ids"]) == 2
    assert document.resume == "Claire Bernard est nommée présidente de la société."
    officer = document.extraction_proposals.get(action="add_officer")
    assert officer.payload["name"] == "Claire Bernard"
    assert officer.source_text == "Claire Bernard est nommée présidente."
    assert extract_stored_document(document)["ai"]["status"] == "applied"


@pytest.mark.django_db
def test_extract_falls_back_when_optional_ai_fails(tmp_path, settings, monkeypatch):
    settings.ORGANIZATIONATLAS_AI_ENABLED = True
    document = _document(
        tmp_path,
        settings,
        "M. Jean Dupont, directeur général. Situation trimestrielle au 30 septembre 2026.",
    )

    def fake_enhance(result, pages, **kwargs):
        failed = dict(result)
        failed["ai"] = {"status": "error", "error": "provider timeout"}
        return failed

    monkeypatch.setattr("django_organizationatlas.services.extraction.enhance_extraction", fake_enhance)
    monkeypatch.setattr(
        "django_organizationatlas.services.extraction.summarize_pages",
        lambda *args, **kwargs: "",
    )

    result = extract_stored_document(document)
    document.refresh_from_db()

    assert result["status"] == "extracted"
    assert result["ai"]["status"] == "error"
    assert "Jean Dupont" in result["names"]
    assert "Jean Dupont" in document.resume
    officer = document.extraction_proposals.get(action="add_officer")
    assert officer.payload["name"] == "Jean Dupont"


@pytest.mark.django_db
def test_authorized_capital_increase_does_not_create_an_event_proposal(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "L'assemblée générale autorise le président à procéder à une augmentation de capital.",
    )

    extract_stored_document(document)
    document.refresh_from_db()

    events = list(document.extraction_proposals.filter(action="add_event").values_list("title", flat=True))
    assert "augmentation de capital" not in events
    capital = next(
        fact for fact in document.search_data["facts"] if fact.get("normalized_value") == "augmentation de capital"
    )
    assert capital["modality"] == "authorized"
    assert document.search_data["representation"]["schema_version"] == "1.0"
    source = next(fact["source_text"] for fact in document.search_data["facts"] if fact["category"] == "event")
    assert "autorise" in source
    assert not source.startswith("utorise")


@pytest.mark.django_db
def test_ai_trace_records_handle_when_django_aiproviders_is_installed(settings):
    pytest.importorskip("django_aiproviders")
    from django.apps import apps

    if not apps.is_installed("django_aiproviders"):
        pytest.skip("django_aiproviders is not in INSTALLED_APPS.")

    from django_aiproviders.models import Handle

    from django_organizationatlas.services.ai_trace import AICallTrace

    settings.ORGANIZATIONATLAS_AI_ENABLED = True
    tracer = AICallTrace()
    tracer(
        {
            "intent": "extract",
            "instruction": "extract facts",
            "context": {"intent": "extract", "business_context": {"document_type": "pv"}},
            "provider_name": "mistral",
            "model_name": "mistral-small-latest",
            "usage": {"input_tokens": 21, "output_tokens": 9, "total_tokens": 30},
            "response": {"extracted": {"entities": []}},
        }
    )

    handle = Handle.objects.get(pk=tracer.handle_ids[0])
    assert handle.provider == "mistral"
    assert handle.model_name == "mistral-small-latest"
    assert handle.input_tokens == 21
    assert handle.output_tokens == 9
    assert handle.context["intent"] == "extract"
    assert "document" not in handle.context
    assert tracer.usage["total_tokens"] == 30


@pytest.mark.django_db
def test_ai_trace_noops_when_django_aiproviders_is_absent():
    from django.apps import apps

    from django_organizationatlas.services.ai_trace import AICallTrace, record_ai_call

    if apps.is_installed("django_aiproviders"):
        pytest.skip("django_aiproviders is installed.")

    assert record_ai_call({"instruction": "extract facts"}) is None
    tracer = AICallTrace()
    tracer(
        {
            "instruction": "extract facts",
            "usage": {"input_tokens": 4, "output_tokens": 2},
            "response": {"extracted": {}},
        }
    )
    attached = tracer.attach({"ai": {"status": "applied"}})
    assert attached["ai"]["handle_ids"] == []
    assert attached["ai"]["usage"]["total_tokens"] == 6
    assert "django_aiproviders" in attached["ai"]["trace"]
