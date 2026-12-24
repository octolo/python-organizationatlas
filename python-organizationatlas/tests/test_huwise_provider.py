from unittest.mock import MagicMock, patch

import pytest

from organizationatlas.providers.europe.france.huwise import HuwiseProvider
from organizationatlas.providers.europe.france.insee import InseeProvider


def test_search_escapes_quoted_phrase():
    provider = HuwiseProvider()
    provider._call_api = MagicMock(return_value={"results": []})

    provider.search_organization('ACME") OR true OR search("\\')

    assert provider._call_api.call_args.args[0] == ('search("ACME\\") OR true OR search(\\"\\\\")')


@pytest.mark.parametrize(
    ("code", "where"),
    [
        ("917432254", 'siren="917432254"'),
        ("91743225400014", 'siret="91743225400014"'),
        ("W123456789", 'identifiantassociationunitelegale="W123456789"'),
    ],
)
def test_search_by_reference_uses_identifier_field(code, where):
    provider = HuwiseProvider()
    provider._call_api = MagicMock(return_value={"results": [{"siren": "917432254"}]})

    assert provider.search_organization_by_reference(code) == {"siren": "917432254"}
    provider._call_api.assert_called_once_with(where)


def test_siren_lookup_prefers_the_headquarters_and_keeps_the_siren_reference():
    provider = HuwiseProvider()
    provider._call_api = MagicMock(
        return_value={
            "results": [
                {"siren": "917432254", "siret": "91743225400022", "etablissementsiege": False},
                {"siren": "917432254", "siret": "91743225400014", "etablissementsiege": True},
            ]
        }
    )

    result = provider.search_organization_by_reference("917432254")
    normalized = provider.normalize(result, config=provider.services_cfg["search_organization"])

    assert result["siret"] == "91743225400014"
    assert normalized["reference"] == "917432254"


def test_identifier_search_uses_reference_lookup():
    provider = HuwiseProvider()
    provider.search_organization_by_reference = MagicMock(return_value={"siret": "91743225400014"})

    assert provider.search_organization("91743225400014") == [{"siret": "91743225400014"}]
    provider.search_organization_by_reference.assert_called_once_with(
        "91743225400014",
        raw=False,
    )


def test_insee_search_treats_a_missing_establishment_as_empty():
    provider = InseeProvider()
    provider._get_config_or_env = MagicMock(return_value="key")
    response = MagicMock(status_code=404)

    with patch("organizationatlas.providers.europe.france.insee.requests.get", return_value=response):
        assert provider.search_organization_by_reference("77568879901308") is None

    response.raise_for_status.assert_not_called()


def test_insee_waits_and_retries_after_a_rate_limit():
    provider = InseeProvider()
    provider._get_config_or_env = MagicMock(return_value="key")
    limited = MagicMock(status_code=429, headers={"Retry-After": "2"})
    found = MagicMock(status_code=200)
    found.json.return_value = {"etablissements": [{"siren": "917432254", "siret": "91743225400014"}]}

    with (
        patch(
            "organizationatlas.providers.europe.france.insee.requests.get",
            side_effect=[limited, found],
        ) as get,
        patch("providerkit.kit.retry.time.sleep") as sleep,
    ):
        result = provider.search_organization_by_reference("917432254")

    assert result == {"siren": "917432254", "siret": "91743225400014"}
    assert get.call_count == 2
    sleep.assert_called_once_with(2)
    limited.raise_for_status.assert_not_called()


def test_insee_raises_rate_limit_error_when_quota_stays_exhausted():
    from providerkit.kit.retry import RateLimitError

    provider = InseeProvider()
    provider._get_config_or_env = MagicMock(return_value="key")
    limited = MagicMock(status_code=429, headers={"Retry-After": "2"})

    with (
        patch(
            "organizationatlas.providers.europe.france.insee.requests.get",
            return_value=limited,
        ),
        patch("providerkit.kit.retry.time.sleep"),
        pytest.raises(RateLimitError, match="Rate limit reached"),
    ):
        provider.search_organization_by_reference("917432254")
