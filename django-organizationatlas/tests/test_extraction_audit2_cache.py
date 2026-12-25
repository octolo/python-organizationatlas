import json

import pytest
from django.core.files.base import ContentFile

from django_organizationatlas.models import OrganizationAtlasDocument, OrganizationAtlasOrganization
from django_organizationatlas.services.extraction import extract_stored_document
from organizationatlas.extraction.ai import AI_CONTRACT_VERSION, prompt_fingerprint

aiproviders = pytest.importorskip("aiproviders")
OpenAIProvider = pytest.importorskip("aiproviders.providers.openai").OpenAIProvider


TEXT = "Claire Bernard est nommée présidente."
EXTRACTED = {
    "entities": [{"kind": "person", "name": "Claire Bernard", "source_text": TEXT, "page": 1}],
    "officers": [
        {
            "name": "Claire Bernard",
            "role": "présidente",
            "mandate": "appointed",
            "source_text": TEXT,
            "page": 1,
        }
    ],
    "stakeholders": [],
    "claims": [],
}


def _document(tmp_path, settings, text=TEXT, code="cache1"):
    settings.MEDIA_ROOT = tmp_path
    organization = OrganizationAtlasOrganization.objects.create(
        denomination="ABC SAS",
        code=code,
        source="manual",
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


def _stamp_ai(result, *, provider="openai", model="gpt-test"):
    merged = dict(result)
    merged["ai"] = {
        "status": "applied",
        "provider": provider,
        "model": model,
        "model_known": True,
        "prompt_hash": prompt_fingerprint(),
        "contract_version": AI_CONTRACT_VERSION,
    }
    return merged


@pytest.mark.django_db
def test_identical_ai_inputs_reuse_the_cached_extraction(tmp_path, settings, monkeypatch):
    settings.ORGANIZATIONATLAS_AI_ENABLED = True
    settings.ORGANIZATIONATLAS_EXTRACTION_MODE = "hybrid"
    settings.ORGANIZATIONATLAS_AI_PROVIDER = "openai"
    document = _document(tmp_path, settings, code="cachehit")
    calls = {"enhance": 0}

    def fake_enhance(result, pages, **kwargs):
        calls["enhance"] += 1
        return _stamp_ai(result, provider=kwargs.get("provider") or "openai")

    monkeypatch.setattr("django_organizationatlas.services.extraction.enhance_extraction", fake_enhance)
    monkeypatch.setattr("django_organizationatlas.services.extraction.summarize_pages", lambda *args, **kwargs: "")
    monkeypatch.setattr("django_organizationatlas.services.extraction.current_ai_model", lambda provider="": "gpt-test")

    first = extract_stored_document(document)
    second = extract_stored_document(document)

    assert calls["enhance"] == 1
    assert second["file_hash"] == first["file_hash"]
    assert second["ai"]["model"] == "gpt-test"
    assert second["cache"]["nlp"]
    assert second["cache"]["llm"]
    assert second["cache"]["planning"]
    assert second["cache"]["representation"]


@pytest.mark.django_db
def test_model_or_prompt_change_invalidates_the_ai_cache(tmp_path, settings, monkeypatch):
    settings.ORGANIZATIONATLAS_AI_ENABLED = True
    settings.ORGANIZATIONATLAS_EXTRACTION_MODE = "hybrid"
    settings.ORGANIZATIONATLAS_AI_PROVIDER = "openai"
    document = _document(tmp_path, settings, code="cachemiss")
    calls = {"enhance": 0}
    identity = {"model": "gpt-a", "prompt": prompt_fingerprint()}

    def fake_enhance(result, pages, **kwargs):
        calls["enhance"] += 1
        merged = _stamp_ai(result, model=identity["model"])
        merged["ai"]["prompt_hash"] = identity["prompt"]
        return merged

    monkeypatch.setattr("django_organizationatlas.services.extraction.enhance_extraction", fake_enhance)
    monkeypatch.setattr("django_organizationatlas.services.extraction.summarize_pages", lambda *args, **kwargs: "")
    monkeypatch.setattr(
        "django_organizationatlas.services.extraction.current_ai_model",
        lambda provider="": identity["model"],
    )
    monkeypatch.setattr(
        "django_organizationatlas.services.extraction.prompt_fingerprint",
        lambda: identity["prompt"],
    )

    extract_stored_document(document)
    identity["model"] = "gpt-b"
    extract_stored_document(document)
    identity["prompt"] = "changed-prompt"
    extract_stored_document(document)

    assert calls["enhance"] == 3


@pytest.mark.django_db
def test_unknown_model_is_not_served_as_the_current_ai_cache(tmp_path, settings, monkeypatch):
    settings.ORGANIZATIONATLAS_AI_ENABLED = True
    settings.ORGANIZATIONATLAS_EXTRACTION_MODE = "hybrid"
    document = _document(tmp_path, settings, code="cacheunk")
    calls = {"enhance": 0}

    def fake_enhance(result, pages, **kwargs):
        calls["enhance"] += 1
        merged = dict(result)
        merged["ai"] = {"status": "applied", "provider": "openai"}
        return merged

    monkeypatch.setattr("django_organizationatlas.services.extraction.enhance_extraction", fake_enhance)
    monkeypatch.setattr("django_organizationatlas.services.extraction.summarize_pages", lambda *args, **kwargs: "")
    monkeypatch.setattr("django_organizationatlas.services.extraction.current_ai_model", lambda provider="": "gpt-test")

    extract_stored_document(document)
    extract_stored_document(document)

    assert calls["enhance"] == 2


@pytest.mark.django_db
def test_force_reextract_keeps_applied_proposals_and_canonical_representation(tmp_path, settings):
    document = _document(tmp_path, settings, "M. Jean Dupont, directeur général.", code="cacheforce")
    first = extract_stored_document(document)
    person = document.extraction_proposals.get(action="add_person")
    officer = document.extraction_proposals.get(action="add_officer")
    from django_organizationatlas.services.proposals import accept_proposal

    accept_proposal(person)
    accept_proposal(officer)
    second = extract_stored_document(document, force=True)
    officer.refresh_from_db()

    assert officer.applied is True
    assert officer.source_text
    assert second["representation"]["representation_id"] == first["representation"]["representation_id"]


@pytest.mark.django_db
def test_shadow_error_does_not_replace_live_results_or_create_proposals(tmp_path, settings, monkeypatch):
    document = _document(tmp_path, settings, "M. Jean Dupont, directeur général.", code="shadowerr")
    extract_stored_document(document)
    live_names = list(document.search_data["names"])
    proposal_count = document.extraction_proposals.count()

    settings.ORGANIZATIONATLAS_EXTRACTION_SHADOW = True

    def boom(*args, **kwargs):
        raise RuntimeError("shadow failed")

    monkeypatch.setattr("django_organizationatlas.services.extraction.extract_document", boom)
    extract_stored_document(document, force=True)
    document.refresh_from_db()

    assert document.search_data["names"] == live_names
    assert document.extraction_proposals.count() == proposal_count
    assert document.search_data["shadow"]["status"] == "error"
    assert "shadow failed" in document.search_data["shadow"]["error"]


@pytest.mark.django_db
def test_django_extract_uses_real_aiproviders_with_simulated_transport(tmp_path, settings, monkeypatch):
    settings.ORGANIZATIONATLAS_AI_ENABLED = True
    settings.ORGANIZATIONATLAS_EXTRACTION_MODE = "llm_only"
    settings.ORGANIZATIONATLAS_AI_PROVIDER = "openai"
    document = _document(tmp_path, settings, code="aiprov")
    provider = OpenAIProvider()

    def fake_complete(messages, **kwargs):
        schema = kwargs.get("json_schema") or {}
        required = schema.get("required") or []
        if "result" in required and kwargs.get("schema_name", "").startswith("summarize"):
            content = '{"result": {"summary": "Claire Bernard est nommée présidente."}}'
        elif any("Summarize" in str(message.get("content") or "") for message in messages):
            content = '{"result": {"summary": "Claire Bernard est nommée présidente."}}'
        else:
            content = '{"result": {"extracted": ' + json.dumps(EXTRACTED) + "}}"
        return content, {"input_tokens": 3, "output_tokens": 2, "total_tokens": 5, "total_cost": None}

    provider._complete_chat = fake_complete
    provider.is_config_ready = lambda config=None: True
    provider.are_packages_installed = lambda: True
    monkeypatch.setattr("organizationatlas.extraction.ai._ready_providers", lambda provider_name="": [provider])
    monkeypatch.setattr("organizationatlas.extraction.ai._ready_provider", lambda provider_name="": provider)

    result = extract_stored_document(document)
    document.refresh_from_db()

    assert result["ai"]["status"] == "applied"
    assert result["ai"]["provider"] == "openai"
    assert result["ai"]["model"] == "gpt-4.1"
    assert result["ai"]["prompt_hash"] == prompt_fingerprint()
    assert any(officer.get("name") == "Claire Bernard" for officer in result.get("officers") or [])
    assert document.extraction_proposals.filter(action="add_officer").exists()


@pytest.mark.django_db
def test_rule_or_schema_change_invalidates_the_extraction_cache(tmp_path, settings, monkeypatch):
    document = _document(tmp_path, settings, "M. Jean Dupont, directeur général.", code="cachrule")
    calls = {"extract": 0}
    original = __import__(
        "django_organizationatlas.services.extraction", fromlist=["extract_document"]
    ).extract_document

    def wrapped(*args, **kwargs):
        calls["extract"] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr("django_organizationatlas.services.extraction.extract_document", wrapped)
    extract_stored_document(document)
    extract_stored_document(document)
    monkeypatch.setattr("django_organizationatlas.services.extraction.RULE_VERSION", "changed-rules")
    extract_stored_document(document)
    monkeypatch.setattr("django_organizationatlas.services.extraction.SCHEMA_VERSION", "changed-schema")
    extract_stored_document(document)

    assert calls["extract"] == 3


@pytest.mark.django_db
def test_planner_version_change_replans_without_rereading(tmp_path, settings, monkeypatch):
    document = _document(tmp_path, settings, "M. Jean Dupont, directeur général.", code="cacheplan")
    calls = {"extract": 0, "propose": 0}
    extraction = __import__("django_organizationatlas.services.extraction", fromlist=["extract_document"])
    original_extract = extraction.extract_document
    from django_organizationatlas.services import proposals as proposal_service

    original_propose = proposal_service.propose_from_extraction

    def wrapped_extract(*args, **kwargs):
        calls["extract"] += 1
        return original_extract(*args, **kwargs)

    def wrapped_propose(*args, **kwargs):
        calls["propose"] += 1
        return original_propose(*args, **kwargs)

    monkeypatch.setattr("django_organizationatlas.services.extraction.extract_document", wrapped_extract)
    monkeypatch.setattr("django_organizationatlas.services.proposals.propose_from_extraction", wrapped_propose)
    extract_stored_document(document)
    extract_stored_document(document)
    monkeypatch.setattr("django_organizationatlas.services.proposals.PLANNER_VERSION", "changed-planner")
    extract_stored_document(document)
    document.refresh_from_db()

    assert calls["extract"] == 1
    assert calls["propose"] == 2
    assert document.search_data["cache"]["planning"]
