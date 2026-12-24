from unittest.mock import MagicMock

from providerkit.kit import memory

from organizationatlas.providers.europe.france.huwise import HuwiseProvider
from organizationatlas.providers.europe.france.insee import InseeProvider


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


def test_history_lookup_is_reused_without_replacing_the_reference_cache() -> None:
    memory.store(
        "organizationatlas|insee|reference|917432254",
        {"siren": "917432254", "name": "kept"},
        60,
    )
    provider = InseeProvider()
    provider._fetch_sirene = MagicMock(
        side_effect=[
            {"uniteLegale": {"siren": "917432254", "periodesUniteLegale": []}},
            {"etablissement": {"periodesEtablissement": []}},
        ]
    )

    first = provider.get_organization_history("917432254")
    second = InseeProvider()
    second._fetch_sirene = MagicMock(side_effect=AssertionError("history fetched again"))

    assert second.get_organization_history("917432254") == first
    second._fetch_sirene.assert_not_called()
    found, cached = memory.lookup("organizationatlas|insee|reference|917432254")
    assert found
    assert cached == {"siren": "917432254", "name": "kept"}


def test_history_lookup_can_be_refreshed() -> None:
    provider = InseeProvider()
    provider._fetch_sirene = MagicMock(
        side_effect=[
            {
                "uniteLegale": {
                    "siren": "917432254",
                    "periodesUniteLegale": [
                        {
                            "dateDebut": "2020-01-01",
                            "dateFin": None,
                            "denominationUniteLegale": "OLD",
                        }
                    ],
                }
            },
            {
                "uniteLegale": {
                    "siren": "917432254",
                    "periodesUniteLegale": [
                        {
                            "dateDebut": "2020-01-01",
                            "dateFin": None,
                            "denominationUniteLegale": "NEW",
                        }
                    ],
                }
            },
        ]
    )

    assert provider.get_organization_history("917432254")[0]["value"] == "OLD"
    refreshed = provider.get_organization_history("917432254", ignore_cache=True)

    assert refreshed[0]["value"] == "NEW"
    assert provider._fetch_sirene.call_count == 2
