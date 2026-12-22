"""Tests for organizationatlas helpers and providers."""

from unittest.mock import MagicMock

import pytest

from organizationatlas import (
    ORGANIZATIONATLAS_GET_ORGANIZATION_DOCUMENTS_FIELDS,
    ORGANIZATIONATLAS_GET_ORGANIZATION_EVENTS_FIELDS,
    ORGANIZATIONATLAS_GET_ORGANIZATION_OFFICERS_FIELDS,
    ORGANIZATIONATLAS_GET_ULTIMATE_BENEFICIAL_OWNERS_FIELDS,
    ORGANIZATIONATLAS_GET_REFERENTIEL_FIELDS,
    ORGANIZATIONATLAS_SEARCH_ORGANIZATION_FIELDS,
)
from organizationatlas.helpers import call_zone_action
from organizationatlas.providers import get_search_organization_fields, get_zone_actions
from organizationatlas.providers.europe.france import OrganizationAtlasFranceProvider
from organizationatlas.providers.europe.france.entdatagouv import EntdatagouvProvider


class TestFieldSchemas:
    def test_search_organization_fields_has_required_keys(self):
        required = {"denomination", "reference", "organizationatlas_id", "backend_name"}
        assert required.issubset(ORGANIZATIONATLAS_SEARCH_ORGANIZATION_FIELDS)

    def test_country_fields_declared_on_country_provider(self):
        france_fields = OrganizationAtlasFranceProvider.services_cfg["search_organization"]["fields"]
        assert "siren" not in ORGANIZATIONATLAS_SEARCH_ORGANIZATION_FIELDS
        assert {"siren", "denomination"}.issubset(france_fields)
        assert {"siren", "denomination"}.issubset(get_search_organization_fields())

    def test_publication_services_are_global_and_france_adds_siren(self):
        from organizationatlas import ORGANIZATIONATLAS_GET_ORGANIZATION_EVENT_FIELDS
        from organizationatlas.providers import OrganizationAtlasProvider

        financial = "get_regulated_financial_publications"
        legal = "get_legal_publications"
        assert financial in OrganizationAtlasProvider.services_cfg
        assert legal in OrganizationAtlasProvider.services_cfg
        assert "siren" not in ORGANIZATIONATLAS_GET_ORGANIZATION_DOCUMENTS_FIELDS
        assert "siren" not in ORGANIZATIONATLAS_GET_ORGANIZATION_EVENT_FIELDS
        france_financial = OrganizationAtlasFranceProvider.services_cfg[financial]["fields"]
        france_legal = OrganizationAtlasFranceProvider.services_cfg[legal]["fields"]
        assert "siren" in france_financial
        assert "document_type" in france_financial
        assert "siren" in france_legal
        assert "event_type" in france_legal
        assert "valid_from" in france_legal

    def test_france_publishes_publication_services_as_zone_actions(self):
        france_actions = get_zone_actions("FR")
        assert [action["name"] for action in france_actions] == [
            "get_regulated_financial_publications",
            "get_legal_publications",
            "get_legal_documents",
            "get_accounting_documents",
            "get_organization_officers",
            "get_ultimate_beneficial_owners",
        ]
        assert france_actions[0]["label"] == "Regulated financial publications"
        assert france_actions[1]["label"] == "Legal publications"
        assert france_actions[2]["label"] == "Legal documents"
        assert france_actions[3]["label"] == "Accounting documents"
        assert france_actions[0]["zone"] == "world"
        assert get_zone_actions("DE") == []
        assert get_zone_actions("") == []

    def test_list_response_fields_have_organizationatlas_id(self):
        for schema in [
            ORGANIZATIONATLAS_GET_ORGANIZATION_DOCUMENTS_FIELDS,
            ORGANIZATIONATLAS_GET_ORGANIZATION_EVENTS_FIELDS,
            ORGANIZATIONATLAS_GET_ORGANIZATION_OFFICERS_FIELDS,
            ORGANIZATIONATLAS_GET_ULTIMATE_BENEFICIAL_OWNERS_FIELDS,
        ]:
            assert "organizationatlas_id" in schema

    def test_referentiel_fields(self):
        expected = {"category", "code", "description", "characteristics", "priority"}
        assert expected == set(ORGANIZATIONATLAS_GET_REFERENTIEL_FIELDS)


class TestFranceProviderValidation:
    @pytest.fixture
    def provider(self):
        class ConcreteProvider(OrganizationAtlasFranceProvider):
            name = "test"
            display_name = "Test"
            abstract = False

        return ConcreteProvider()

    def test_is_siren(self, provider):
        assert provider.is_siren("123456789")
        assert not provider.is_siren("12345678")
        assert not provider.is_siren("12345678901234")
        assert not provider.is_siren("")
        assert not provider.is_siren(None)

    def test_is_siret(self, provider):
        assert provider.is_siret("12345678901234")
        assert not provider.is_siret("123456789")
        assert not provider.is_siret("")

    def test_is_rna(self, provider):
        assert provider.is_rna("W123456789")
        assert provider.is_rna("w123456789")
        assert not provider.is_rna("W")
        assert not provider.is_rna("W123")
        assert not provider.is_rna("W12345678")
        assert not provider.is_rna("W1234567890")
        assert not provider.is_rna("123456789")
        assert not provider.is_rna("")

    def test_detect_code_type(self, provider):
        assert provider._detect_code_type("123456789") == "siren"
        assert provider._detect_code_type("12345678901234") == "siret"
        assert provider._detect_code_type("W123456789") == "rna"
        assert provider._detect_code_type("invalid") is None

    def test_format_siren(self, provider):
        assert provider._format_siren("123 456 789") == "123456789"
        assert provider._format_siren("123-456-789") == "123456789"
        assert provider._format_siren("1234567890") == "1234567890"

    def test_validate_siren(self, provider):
        assert provider._validate_siren("123456789")
        assert not provider._validate_siren("12345678")


def test_entdatagouv_rna_lookup_uses_search_endpoint():
    provider = EntdatagouvProvider()
    provider._call_api = MagicMock(return_value={"results": [{"siren": "917432254"}]})

    assert provider.search_organization_by_reference("W123456789") == {"siren": "917432254"}
    provider._call_api.assert_called_once_with("https://recherche-entreprises.api.gouv.fr/search?q=W123456789")


def test_call_zone_action_keeps_country_when_filtering_provider():
    with pytest.MonkeyPatch.context() as monkeypatch:
        captured = {}

        def fake_call_providers(**kwargs):
            captured.update(kwargs)
            return []

        monkeypatch.setattr("organizationatlas.helpers.call_providers", fake_call_providers)
        call_zone_action(
            "get_regulated_financial_publications",
            "351058151",
            "FR",
            first=True,
            attribute_search={"geo_code": "FR"},
        )

    assert captured["first"] is True
    assert captured["attribute_search"] == {"geo_code": "FR"}
    assert "backend" not in captured


def test_call_zone_action_backend_keeps_exact_provider():
    class Provider:
        def __init__(self, name):
            self.name = name

        def get_service_normalize(self, service):
            return [{"backend": self.name, "title": self.name}]

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(
            "organizationatlas.helpers.call_providers",
            lambda **kwargs: [
                {"name": "dilaopendata", "provider": Provider("dilaopendata")},
                {"name": "dila", "provider": Provider("dila")},
            ],
        )
        rows = call_zone_action(
            "get_regulated_financial_publications",
            "351058151",
            "FR",
            backend="dila",
        )

    assert rows == [{"backend": "dila", "title": "dila"}]


def test_call_zone_action_keeps_errors_from_providers_that_implement_the_service():
    class Provider:
        def __init__(self, name, implemented):
            self.name = name
            self.display_name = name.upper()
            self._implemented = implemented

        def is_service_implemented(self, service):
            return self._implemented

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(
            "organizationatlas.helpers.call_providers",
            lambda **kwargs: [
                {
                    "name": "dila",
                    "provider": Provider("dila", False),
                    "error": "Service 'get_legal_documents' is not implemented",
                },
                {
                    "name": "inpi",
                    "provider": Provider("inpi", True),
                    "error": ("INPI rate limit reached (HTTP 429). This address is temporarily blocked."),
                },
            ],
        )
        errors = []
        rows = call_zone_action(
            "get_legal_documents",
            "351058151",
            "FR",
            first=True,
            errors=errors,
        )

    assert rows == []
    assert errors == ["INPI: INPI rate limit reached (HTTP 429). This address is temporarily blocked."]


def test_call_zone_action_reuses_the_given_providers():
    class Provider:
        name = "inpi"
        geo_code = "FR"

        def __init__(self):
            self.calls = 0

        def call_service(self, service, code, attribute_search):
            self.calls += 1
            return [{"title": code}]

        def get_service_normalize(self, service):
            return [{"backend": self.name, "title": "kept"}]

    provider = Provider()

    def fail_if_reloaded(**kwargs):
        raise AssertionError("providers should be reused")

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr("organizationatlas.helpers.call_providers", fail_if_reloaded)
        rows = call_zone_action(
            "get_accounting_documents",
            "692044191",
            "FR",
            first=True,
            providers=[provider],
        )

    assert provider.calls == 1
    assert rows == [{"backend": "inpi", "title": "kept"}]


def test_normalized_id_requires_reference():
    provider = EntdatagouvProvider()

    assert (
        provider.get_insert_normalized_organizationatlas_id(
            {},
            {"reference": None},
            {},
        )
        is None
    )
