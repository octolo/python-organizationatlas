from unittest.mock import MagicMock

from providerkit.kit import memory

from organizationatlas.providers.europe.france.huwise import HuwiseProvider


def test_reference_lookup_is_reused_by_the_next_provider() -> None:
    first = HuwiseProvider()
    first._call_api = MagicMock(return_value={"results": [{"siren": "917432254"}]})

    assert first.search_organization_by_reference("917432254") == {"siren": "917432254"}
    first._call_api.assert_called_once()

    second = HuwiseProvider()
    second._call_api = MagicMock(return_value={"results": [{"siren": "other"}]})

    assert second.search_organization_by_reference("917432254") == {"siren": "917432254"}
    second._call_api.assert_not_called()


def test_reference_lookup_can_be_refreshed() -> None:
    provider = HuwiseProvider()
    provider._call_api = MagicMock(
        side_effect=[
            {"results": [{"siren": "917432254", "name": "old"}]},
            {"results": [{"siren": "917432254", "name": "new"}]},
        ]
    )

    assert provider.search_organization_by_reference("917432254")["name"] == "old"
    refreshed = provider.search_organization_by_reference("917432254", ignore_cache=True)

    assert refreshed["name"] == "new"
    assert provider._call_api.call_count == 2


def test_expired_reference_lookup_is_fetched_again() -> None:
    memory.store(
        "organizationatlas|huwise|reference|917432254",
        {"siren": "917432254", "name": "stale"},
        -1,
    )
    provider = HuwiseProvider()
    provider._call_api = MagicMock(return_value={"results": [{"siren": "917432254", "name": "fresh"}]})

    assert provider.search_organization_by_reference("917432254")["name"] == "fresh"
    provider._call_api.assert_called_once()
