from unittest.mock import patch

from organizationatlas.providers.europe.france.dila import DilaProvider
from organizationatlas.providers.europe.france.inpi import InpiProvider
from organizationatlas.providers.europe.france.insee import InseeProvider

_ACTE = {
    "updatedAt": "2024-04-19T06:02:36+02:00",
    "siren": "351058151",
    "denomination": "BOURSORAMA",
    "dateDepot": "2024-04-11",
    "numChrono": "9999",
    "nomDocument": "statuts",
    "confidentiality": "Public",
    "deleted": False,
    "id": "acte-1",
    "typeRdd": [
        {
            "typeActe": "Statuts mis à jour",
            "decision": "Modification(s) statutaire(s)",
        }
    ],
}
_BILAN = {
    "siren": "351058151",
    "dateDepot": "2023-03-14",
    "nomDocument": "CA_351058151",
    "confidentiality": "Public",
    "deleted": False,
    "id": "bilan-1",
    "dateCloture": "2022-12-31",
    "typeBilan": "C",
}
_ORGANIZATION = {
    "siren": "351058151",
    "content": {
        "personneMorale": {
            "identite": {"entreprise": {"denomination": "BOURSORAMA"}},
            "etablissementPrincipal": {
                "adresse": {
                    "numVoie": "44",
                    "typeVoie": "RUE",
                    "voie": "TRAVERSIERE",
                    "codePostal": "75012",
                    "commune": "PARIS",
                }
            },
        },
        "natureCreation": {"dateCreation": "1985-01-01"},
    },
}


def test_inpi_implements_the_document_and_administrative_services():
    provider = InpiProvider()
    assert provider.is_service_implemented("get_legal_documents")
    assert provider.is_service_implemented("get_accounting_documents")
    assert provider.is_service_implemented("get_administrative_data")
    assert not DilaProvider().is_service_implemented("get_legal_documents")
    assert not InseeProvider().is_service_implemented("get_administrative_data")


@patch.object(InpiProvider, "_call_api")
def test_inpi_legal_documents_map_public_actes(call_api):
    call_api.return_value = {
        "actes": [_ACTE, {**_ACTE, "id": "gone", "deleted": True}],
        "bilans": [_BILAN],
    }

    rows = InpiProvider().get_legal_documents("351058151")

    call_api.assert_called_once_with(
        "https://registre-national-entreprises.inpi.fr/api/companies/351058151/attachments"
    )
    assert rows == [
        {
            "document_type": "legal_document",
            "title": "Statuts mis à jour",
            "date": "2024-04-11",
            "valid_from": "2024-04-11",
            "resume": "Modification(s) statutaire(s)",
            "reference": "acte-1",
            "siren": "351058151",
            "filename": "statuts.pdf",
            "file_url": ("https://registre-national-entreprises.inpi.fr/api/actes/acte-1/download"),
            "metadata": {**_ACTE, "kind": "acte"},
        }
    ]
    provider = InpiProvider()
    assert provider.normalize(rows[0], provider.services_cfg["get_legal_documents"])["reference"] == "acte-1"


@patch.object(InpiProvider, "_call_api")
def test_inpi_accounting_documents_map_public_bilans(call_api):
    call_api.return_value = {"actes": [_ACTE], "bilans": [_BILAN]}

    rows = InpiProvider().get_accounting_documents("35105815100012")

    assert rows[0]["document_type"] == "accounting_document"
    assert rows[0]["title"] == "Annual accounts 2022-12-31"
    assert rows[0]["date"] == "2022-12-31"
    assert rows[0]["valid_from"] == "2023-03-14"
    assert rows[0]["metadata"]["kind"] == "bilan"
    assert rows[0]["file_url"].endswith("/api/bilans/bilan-1/download")
    provider = InpiProvider()
    assert provider.normalize(rows[0], provider.services_cfg["get_accounting_documents"])["reference"] == "bilan-1"
    assert provider.normalize(_ORGANIZATION, provider.services_cfg["search_organization"])["reference"] == "351058151"


@patch.object(InpiProvider, "search_organization_by_reference", return_value=_ORGANIZATION)
def test_inpi_administrative_data_keeps_the_organization_record(search):
    rows = InpiProvider().get_administrative_data("351058151")

    search.assert_called_once_with("351058151", raw=True)
    assert rows[0]["title"] == "BOURSORAMA"
    assert rows[0]["date"] == "1985-01-01"
    assert rows[0]["reference"] == "351058151"
    assert rows[0]["metadata"]["kind"] == "entreprise"
    assert rows[0]["metadata"]["siren"] == "351058151"


def test_inpi_download_ignores_a_foreign_url():
    assert InpiProvider().download_file("https://example.test/file.pdf") is None
