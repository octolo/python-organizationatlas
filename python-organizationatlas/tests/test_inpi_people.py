from unittest.mock import patch

from organizationatlas.providers.europe.france.inpi import InpiProvider
from organizationatlas.providers.europe.france.insee import InseeProvider

_PRESIDENT = {
    "roleEntreprise": "73",
    "representantId": "president-1",
    "actif": True,
    "dateEffet": "2019-06-01",
    "individu": {
        "descriptionPersonne": {
            "nom": "MARTIN",
            "prenoms": ["Alice", "Marie"],
            "dateDeNaissance": "1975-03-12",
        }
    },
}
_COMPANY_MANAGER = {
    "roleEntreprise": "30",
    "representantId": "holding-1",
    "actif": False,
    "dateEffet": "2018-01-15",
    "dateFin": "2024-03-01",
    "entreprise": {"siren": "123456789", "denomination": "HOLDING"},
}
_OWNER = {
    "beneficiaireId": "owner-1",
    "actif": True,
    "dateDebut": "2020-01-15",
    "beneficiaire": {
        "descriptionPersonne": {
            "nom": "DUPONT",
            "prenoms": ["Jean"],
            "dateDeNaissance": "1980-05",
        }
    },
    "modalite": {"detentionPartTotale": 50, "detentionVoteTotal": 60},
}
_ORGANIZATION = {
    "siren": "351058151",
    "content": {
        "personneMorale": {
            "composition": {"pouvoirs": [_PRESIDENT, _COMPANY_MANAGER]},
            "beneficiairesEffectifs": [_OWNER],
        }
    },
}


def test_inpi_implements_officers_and_beneficial_owners():
    provider = InpiProvider()
    assert provider.is_service_implemented("get_organization_officers")
    assert provider.is_service_implemented("get_ultimate_beneficial_owners")
    assert not InseeProvider().is_service_implemented("get_organization_officers")
    assert not InseeProvider().is_service_implemented("get_ultimate_beneficial_owners")


@patch.object(InpiProvider, "search_organization_by_reference", return_value=_ORGANIZATION)
def test_inpi_officers_map_powers(search):
    rows = InpiProvider().get_organization_officers("351058151")

    search.assert_called_once_with("351058151", raw=True)
    assert rows[0]["title"] == "Président de SAS — Alice Marie MARTIN"
    assert rows[0]["role_code"] == "73"
    assert rows[0]["first_name"] == "Alice Marie"
    assert rows[0]["last_name"] == "MARTIN"
    assert rows[0]["birth_date"] == "1975-03-12"
    assert rows[0]["valid_from"] == "2019-06-01"
    assert rows[0]["active"] is True
    assert rows[0]["reference"] == "president-1"
    assert rows[0]["siren"] == "351058151"
    assert rows[1]["role"] == "Gérant"
    assert rows[1]["valid_from"] == "2018-01-15"
    assert rows[1]["valid_to"] == "2024-03-01"
    assert rows[1]["entity_name"] == "HOLDING"
    assert rows[1]["represented_siren"] == "123456789"
    assert rows[1]["active"] is False
    assert rows[1]["title"] == "Gérant — HOLDING"
    assert rows[0]["address_json"] is None
    provider = InpiProvider()
    normalized = provider.normalize(rows[0], provider.services_cfg["get_organization_officers"])
    assert normalized["reference"] == "president-1"
    assert normalized["role"] == "Président de SAS"


@patch.object(
    InpiProvider,
    "search_organization_by_reference",
    return_value={
        "siren": "351058151",
        "formality": {
            "historique": [
                {
                    "codeEvenement": "35M",
                    "dateEffet": "2021-04-02",
                    "cheminDateEffetId": "content.personneMorale.composition.pouvoirs[president-1].dateEffet34Or35M",
                },
                {
                    "codeEvenement": "35M",
                    "dateEffet": "2024-09-01",
                    "cheminDateEffetId": "content.personneMorale.composition.pouvoirs[president-1].dateEffet34Or35M",
                },
            ],
            "content": {
                "personneMorale": {
                    "composition": {
                        "pouvoirs": [
                            {
                                "roleEntreprise": "73",
                                "representantId": "president-1",
                                "actif": True,
                                "individu": {"descriptionPersonne": {"nom": "MARTIN", "prenoms": ["Alice"]}},
                            }
                        ]
                    }
                }
            },
        },
    },
)
def test_inpi_officer_start_comes_from_the_earliest_history_event(search):
    rows = InpiProvider().get_organization_officers("351058151")

    assert rows[0]["valid_from"] == "2021-04-02"
    assert search.called


@patch.object(InpiProvider, "search_organization_by_reference", return_value=_ORGANIZATION)
def test_inpi_beneficial_owners_map_capital_and_votes(search):
    rows = InpiProvider().get_ultimate_beneficial_owners("351 058 151")

    search.assert_called_once_with("351 058 151", raw=True)
    assert rows == [
        {
            "title": "Jean DUPONT",
            "first_name": "Jean",
            "last_name": "DUPONT",
            "birth_date": "1980-05-01",
            "date": "2020-01-15",
            "valid_from": "2020-01-15",
            "valid_to": None,
            "resume": "50% of capital, 60% of voting rights",
            "active": True,
            "percentage": 50,
            "voting_percentage": 60,
            "reference": "owner-1",
            "siren": "351058151",
            "address": None,
            "address_json": None,
            "metadata": {**_OWNER, "kind": "beneficiaire"},
        }
    ]


@patch.object(
    InpiProvider,
    "search_organization_by_reference",
    return_value={
        "formality": {
            "content": {
                "personnePhysique": {
                    "identite": {
                        "entrepreneur": {
                            "descriptionPersonne": {"nom": "DURAND", "prenoms": ["Paul"]},
                        }
                    }
                }
            }
        }
    },
)
def test_inpi_officer_falls_back_to_the_entrepreneur(search):
    rows = InpiProvider().get_organization_officers("351058151")

    assert rows[0]["role"] == "Entrepreneur"
    assert rows[0]["role_code"] == "101"
    assert rows[0]["last_name"] == "DURAND"
    assert search.called


@patch.object(
    InpiProvider,
    "search_organization_by_reference",
    return_value={
        "siren": "351058151",
        "content": {
            "personneMorale": {
                "beneficiairesEffectifs": [
                    {
                        "beneficiaireId": "year-only",
                        "actif": True,
                        "beneficiaire": {"descriptionPersonne": {"nom": "BERNARD", "dateDeNaissance": "1962"}},
                    }
                ]
            }
        },
    },
)
def test_inpi_birth_year_starts_on_the_first_of_january(search):
    rows = InpiProvider().get_ultimate_beneficial_owners("351058151")

    assert rows[0]["birth_date"] == "1962-01-01"
    assert search.called


@patch.object(
    InpiProvider,
    "search_organization_by_reference",
    return_value={
        "siren": "351058151",
        "content": {
            "personneMorale": {
                "composition": {
                    "pouvoirs": [
                        {
                            "roleEntreprise": "73",
                            "representantId": "president-1",
                            "actif": True,
                            "individu": {
                                "descriptionPersonne": {"nom": "MARTIN", "prenoms": ["Alice"]},
                                "adresseDomicile": {
                                    "codePostal": "92400",
                                    "commune": "Courbevoie",
                                    "pays": "FRANCE",
                                    "codePays": "FRA",
                                },
                            },
                        },
                        {
                            "roleEntreprise": "30",
                            "representantId": "holding-1",
                            "actif": True,
                            "entreprise": {"siren": "123456789", "denomination": "HOLDING"},
                            "adresseEntreprise": {
                                "numVoie": "2",
                                "voie": "Des Saisons",
                                "codePostal": "92400",
                                "commune": "Courbevoie",
                                "pays": "FRANCE",
                                "codePays": "FRA",
                            },
                        },
                    ]
                }
            }
        },
    },
)
def test_inpi_officers_map_the_available_address(search):
    rows = InpiProvider().get_organization_officers("351058151")

    assert rows[0]["address_json"] == {
        "postal_code": "92400",
        "city": "Courbevoie",
        "country": "FRANCE",
        "country_code": "FR",
    }
    assert rows[0]["address"] == "92400, Courbevoie"
    assert rows[1]["address_json"]["address_line1"] == "2 Des Saisons"
    assert rows[1]["address_json"]["postal_code"] == "92400"
    assert rows[1]["address"] == "2 Des Saisons, 92400, Courbevoie"
    normalized = InpiProvider().normalize(rows[1], InpiProvider().services_cfg["get_organization_officers"])
    assert normalized["address_json"]["address_line1"] == "2 Des Saisons"
    assert normalized["address"] == "2 Des Saisons, 92400, Courbevoie"
    assert search.called


@patch.object(InpiProvider, "search_organization_by_reference", return_value=_ORGANIZATION)
def test_inpi_people_raw_returns_the_source_lists(search):
    provider = InpiProvider()

    assert provider.get_organization_officers("351058151", raw=True) == [_PRESIDENT, _COMPANY_MANAGER]
    assert provider.get_ultimate_beneficial_owners("351058151", raw=True) == [_OWNER]
    assert search.call_count == 2
