import json

import pytest

from organizationatlas.extraction import enhance_extraction, extract_text
from organizationatlas.extraction import ai as extraction_ai
from organizationatlas.extraction.ai import _extracted_payload, _prompt_payload

aiproviders = pytest.importorskip("aiproviders")
OpenAIProvider = pytest.importorskip("aiproviders.providers.openai").OpenAIProvider
InvalidStructuredResponseError = pytest.importorskip("aiproviders.exceptions").InvalidStructuredResponseError


TEXT = "Claire Bernard est nommée présidente."
EXTRACTED = {
    "entities": [
        {
            "kind": "person",
            "name": "Claire Bernard",
            "source_text": TEXT,
            "page": 1,
        }
    ],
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


def _provider_with_fake_transport(content: str):
    provider = OpenAIProvider()
    seen = {}

    def fake_complete(messages, **kwargs):
        seen["messages"] = messages
        seen["schema"] = kwargs.get("json_schema")
        seen["model"] = kwargs.get("model")
        return content, {
            "input_tokens": 3,
            "output_tokens": 2,
            "total_tokens": 5,
            "total_cost": None,
        }

    provider._complete_chat = fake_complete
    provider.is_config_ready = lambda config=None: True
    provider.are_packages_installed = lambda: True
    return provider, seen


def test_real_aiproviders_prompt_envelope_is_decoded_without_network():
    provider, seen = _provider_with_fake_transport(
        '{"result": {"extracted": {"entities": [], "officers": [], "stakeholders": [], "claims": []}}}'
    )
    response = provider.prompt(
        extraction_ai._EXTRACT_INSTRUCTION,
        context={"document": TEXT, "content_format": "pages"},
        intent="extract",
        output_type="json",
        max_steps=1,
    )

    extracted = _extracted_payload(_prompt_payload(response))
    assert response["status"] == "completed"
    assert extracted["entities"] == []
    assert seen["schema"]["required"] == ["result"]
    assert seen["model"]
    assert any(TEXT in str(message.get("content") or "") for message in seen["messages"])


def test_enhance_extraction_uses_the_real_provider_prompt(monkeypatch):
    provider, _seen = _provider_with_fake_transport(
        '{"result": {"extracted": ' + json.dumps(EXTRACTED) + "}}"
    )
    monkeypatch.setattr(extraction_ai, "_ready_providers", lambda provider_name="": [provider])
    result = extract_text(TEXT, mode="llm_only")
    enhanced = enhance_extraction(result, [TEXT], enabled=True, mode="llm_only")

    assert enhanced["ai"]["status"] == "applied"
    assert enhanced["ai"]["provider"] == "openai"
    assert enhanced["ai"]["model"] == "gpt-4.1"
    assert enhanced["ai"]["model_known"] is True
    assert enhanced["ai"]["prompt_hash"]
    assert any(officer.get("name") == "Claire Bernard" for officer in enhanced["officers"])


def test_mistral_provider_prompt_stays_offline_with_fake_transport():
    MistralProvider = pytest.importorskip("aiproviders.providers.mistral").MistralProvider
    provider = MistralProvider()
    seen = {}

    def fake_complete(messages, **kwargs):
        seen["model"] = kwargs.get("model")
        return '{"result": {"extracted": {"entities": [], "officers": [], "stakeholders": [], "claims": []}}}', {
            "input_tokens": 1,
            "output_tokens": 1,
            "total_tokens": 2,
            "total_cost": None,
        }

    provider._complete_chat = fake_complete
    provider.is_config_ready = lambda config=None: True
    provider.are_packages_installed = lambda: True
    response = provider.prompt(
        extraction_ai._EXTRACT_INSTRUCTION,
        context={"document": TEXT, "content_format": "pages"},
        intent="extract",
        output_type="json",
        max_steps=1,
    )
    extracted = _extracted_payload(_prompt_payload(response))
    assert extracted["claims"] == []
    assert seen["model"]


def test_aiproviders_rejects_extract_json_without_result():
    provider, _seen = _provider_with_fake_transport(
        '{"extracted": {"entities": [], "claims": []}}'
    )
    with pytest.raises(InvalidStructuredResponseError):
        provider.prompt(
            extraction_ai._EXTRACT_INSTRUCTION,
            context={"document": TEXT, "content_format": "pages"},
            intent="extract",
            output_type="json",
            max_steps=1,
        )
