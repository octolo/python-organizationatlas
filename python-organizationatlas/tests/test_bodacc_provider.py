from unittest.mock import MagicMock, patch

from organizationatlas.providers.europe.france.dila import DilaProvider
from organizationatlas.providers.europe.france.dilaopendata import DilaopendataProvider
from organizationatlas.providers.europe.france.entdatagouv import EntdatagouvProvider
from organizationatlas.providers.europe.france.insee import InseeProvider

_JUDGMENT = {
    "id": "A201300652927",
    "dateparution": "2013-03-04",
    "familleavis": "collective",
    "familleavis_lib": "Procédures collectives",
    "commercant": "HEMBERT",
    "publicationavis": "A",
    "parution": "20130065",
    "numeroannonce": 2927,
    "tribunal": "TRIBUNAL DE COMMERCE DE BOULOGNE-SUR-MER",
    "jugement": (
        '{"famille": "Jugement de clôture",'
        ' "nature": "Jugement de clôture pour insuffisance d\'actif",'
        ' "date": "21 mars 2013",'
        ' "complementJugement": "Clôture pour insuffisance d\'actif."}'
    ),
    "url_complete": "https://www.bodacc.fr/pages/annonces-commerciales-detail/?q.id=id:A201300652927",
}


def test_bodacc_sources_query_their_own_catalogue():
    assert DilaProvider().config_defaults["BODACC_BASE_URL"] == "https://www.bodacc.fr"
    assert DilaopendataProvider().config_defaults["BODACC_BASE_URL"] == ("https://bodacc-datadila.opendatasoft.com")
    assert EntdatagouvProvider().config_defaults["DATAGOUV_URL"] == ("https://www.data.gouv.fr")
    assert "BODACC_BASE_URL" not in EntdatagouvProvider().config_defaults
    assert DilaProvider().is_service_implemented("get_legal_publications")
    assert DilaopendataProvider().is_service_implemented("get_legal_publications")
    assert EntdatagouvProvider().is_service_implemented("get_legal_publications")
    assert not InseeProvider().is_service_implemented("get_legal_publications")


@patch("organizationatlas.providers.europe.france.dila.requests.get")
def test_bodacc_judgment_keeps_event_date_and_publication_date(get):
    response = MagicMock()
    response.json.return_value = {"total_count": 1, "results": [_JUDGMENT]}
    get.return_value = response

    rows = DilaProvider().get_legal_publications("482309382")

    assert get.call_args.args[0] == (
        "https://www.bodacc.fr/api/explore/v2.1/catalog/datasets/annonces-commerciales/records"
    )
    assert get.call_args.kwargs["params"]["where"] == 'registre="482309382"'
    assert rows == [
        {
            "event_type": "collective",
            "document_type": "bodacc",
            "title": "Jugement de clôture pour insuffisance d'actif",
            "date": "2013-03-21",
            "valid_from": "2013-03-04",
            "description": "Clôture pour insuffisance d'actif.",
            "reference": "A201300652927",
            "siren": "482309382",
            "url": ("https://www.bodacc.fr/pages/annonces-commerciales-detail/?q.id=id:A201300652927"),
            "filename": None,
            "file_url": None,
            "metadata": {**_JUDGMENT, "publication": "bodacc"},
        }
    ]


@patch("organizationatlas.providers.europe.france.dilaopendata.requests.get")
def test_opendata_bodacc_keeps_the_full_source_record(get):
    response = MagicMock()
    response.json.return_value = {"total_count": 1, "results": [_JUDGMENT]}
    get.return_value = response

    rows = DilaopendataProvider().get_legal_publications("482309382")

    assert rows[0]["metadata"] == {**_JUDGMENT, "publication": "bodacc"}


@patch("organizationatlas.providers.europe.france.entdatagouv.requests.get")
def test_datagouv_bodacc_uses_the_published_dataservice(get):
    dataservice = MagicMock()
    dataservice.json.return_value = {"base_api_url": "https://bodacc-datadila.opendatasoft.com/api/explore/v2.0"}
    records = MagicMock()
    records.json.return_value = {
        "total_count": 1,
        "records": [{"record": {"fields": _JUDGMENT}}],
    }
    get.side_effect = [dataservice, records]

    rows = EntdatagouvProvider().get_legal_publications("482309382")

    assert get.call_args_list[0].args[0] == (
        "https://www.data.gouv.fr/api/1/dataservices/api-bulletin-officiel-des-annonces-civiles-et-commerciales-bodacc"
    )
    assert get.call_args_list[1].args[0] == (
        "https://bodacc-datadila.opendatasoft.com/api/explore/v2.0/catalog/datasets/annonces-commerciales/records"
    )
    assert rows[0]["date"] == "2013-03-21"
    assert rows[0]["valid_from"] == "2013-03-04"
    assert rows[0]["metadata"] == {**_JUDGMENT, "publication": "bodacc"}


def test_bodacc_unit_pdf_is_mapped_when_the_notice_has_one():
    from organizationatlas.providers.europe.france._bodacc import bodacc_pdf

    file_url, filename = bodacc_pdf(
        {
            "ispdf_unitaire": "oui",
            "publicationavis": "B",
            "parution": "20250235",
            "dateparution": "2025-12-07",
            "numeroannonce": 2926,
            "pdf_parution_subfolder": 1,
        }
    )
    assert filename == "BODACC_B_PDF_Unitaire_20250235_02926.pdf"
    assert file_url == (
        "https://www.bodacc.fr/telechargements/COMMERCIALES/PDF/B/2025/"
        "20250235/1/BODACC_B_PDF_Unitaire_20250235_02926.pdf"
    )
    assert bodacc_pdf({"ispdf_unitaire": "non"}) == (None, None)
