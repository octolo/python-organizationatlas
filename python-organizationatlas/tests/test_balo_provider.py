from unittest.mock import MagicMock, patch

from organizationatlas.providers.europe.france import OrganizationAtlasFranceProvider
from organizationatlas.providers.europe.france.dila import DilaProvider
from organizationatlas.providers.europe.france.dilaopendata import DilaopendataProvider
from organizationatlas.providers.europe.france.inpi import InpiProvider

_RECORD = {
    "id_annonce": "202611112604179135",
    "dateparution": "2026-11-11",
    "parutiondate": "20261111",
    "siren": ["351058151"],
    "numero_affaire": "2604179",
    "categorie_code": "4",
    "facette_categorie_libelle": ("PUBLICATIONS PERIODIQUES##Chiffres d’affaires et situations trimestrielles"),
    "fichiers_joints_fichier_pdf_text": "202611112604179.pdf",
    "num_bulletin": "135",
    "ftcontent": "BOURSORAMA situation trimestrielle",
}


def test_balo_providers_implement_the_regulated_financial_publications_service():
    from organizationatlas.providers import OrganizationAtlasProvider
    from organizationatlas.providers.europe.france.insee import InseeProvider

    service = "get_regulated_financial_publications"
    assert service in OrganizationAtlasProvider.services_cfg
    for provider in (DilaProvider(), DilaopendataProvider()):
        assert isinstance(provider, OrganizationAtlasFranceProvider)
        assert service in provider.services_cfg
        assert provider.is_service_implemented(service)
        assert not provider.is_service_implemented("get_organization_documents")
    assert service not in OrganizationAtlasFranceProvider.__dict__
    assert "get_legal_publications" not in OrganizationAtlasFranceProvider.__dict__
    assert not InseeProvider().is_service_implemented(service)
    assert not InpiProvider().is_service_implemented(service)
    assert not DilaProvider().is_service_implemented("search_organization")
    assert InpiProvider().is_service_implemented("search_organization")


def test_dila_sources_query_their_own_catalogue():
    assert DilaProvider().config_defaults["BASE_URL"] == ("https://www.journal-officiel.gouv.fr")
    assert DilaopendataProvider().config_defaults["BASE_URL"] == ("https://journal-officiel-datadila.opendatasoft.com")


@patch("organizationatlas.providers.europe.france.dila.requests.get")
def test_dila_documents_are_mapped_from_a_siren(get):
    response = MagicMock()
    response.json.return_value = {"total_count": 1, "results": [_RECORD]}
    get.return_value = response

    rows = DilaProvider().get_regulated_financial_publications("351058151")

    assert get.call_args.args[0] == (
        "https://www.journal-officiel.gouv.fr/api/explore/v2.1/catalog/datasets/balo/records"
    )
    assert get.call_args.kwargs["params"]["where"] == 'siren="351058151"'
    assert rows == [
        {
            "document_type": "balo",
            "title": ("PUBLICATIONS PERIODIQUES - Chiffres d’affaires et situations trimestrielles"),
            "date": "2026-11-11",
            "valid_from": "2026-11-11",
            "resume": "BOURSORAMA situation trimestrielle",
            "reference": "202611112604179135",
            "siren": "351058151",
            "filename": "202611112604179.pdf",
            "file_url": ("https://www.journal-officiel.gouv.fr/telechargements/BALO/pdf/2026/1111/202611112604179.pdf"),
            "metadata": {
                "publication": "balo",
                "announce": "4",
                "case": "2604179",
                "bulletin": "135",
                "filename": "202611112604179.pdf",
            },
        }
    ]


@patch("organizationatlas.providers.europe.france.dilaopendata.requests.get")
def test_siret_uses_the_siren_and_unknown_code_returns_nothing(get):
    response = MagicMock()
    response.json.return_value = {"total_count": 0, "results": []}
    get.return_value = response
    provider = DilaopendataProvider()

    assert provider.get_regulated_financial_publications("35105815100012") == []
    assert get.call_args.args[0] == (
        "https://journal-officiel-datadila.opendatasoft.com/api/explore/v2.1/catalog/datasets/balo/records"
    )
    assert get.call_args.kwargs["params"]["where"] == 'siren="351058151"'
    get.reset_mock()
    assert provider.get_regulated_financial_publications("not-a-code") == []
    get.assert_not_called()
