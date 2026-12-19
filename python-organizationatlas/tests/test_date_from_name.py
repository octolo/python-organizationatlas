from unittest.mock import patch

from organizationatlas.helpers import call_zone_action, date_from_name


def test_date_from_name_reads_common_document_formats():
    assert date_from_name("COOPIMMO_PV_AG_18_09_2024_Certifie.pdf") == "2024-09-18"
    assert date_from_name("statuts-18-09-2024.pdf") == "2024-09-18"
    assert date_from_name("statuts.18.09.2024.pdf") == "2024-09-18"
    assert date_from_name("bilan 2016-12-31.pdf") == "2016-12-31"
    assert date_from_name("201611091605123.pdf") == "2016-11-09"
    assert date_from_name("C0022A1001L283140D20170103H191136TPIJ.pdf") == "2017-01-03"
    assert date_from_name("COOPIMM_Statuts_Modifies_AGm_17062025_vdef.pdf") == "2025-06-17"
    assert date_from_name("PV AG 18 septembre 2024.pdf") == "2024-09-18"
    assert date_from_name("PV_AG_Coopimmo_2024_Extrait.pdf") == "2024-01-01"


def test_date_from_name_ignores_identifiers_without_a_date():
    assert date_from_name("CNL_Lettre_designation_COOPIMMO_M_CORZANI-1_public.pdf") is None
    assert date_from_name("CA_692044191_9401_1986B17014_C.pdf") is None
    assert date_from_name("notice.pdf") is None
    assert date_from_name("") is None


def test_call_zone_action_fills_missing_dates_from_the_filename():
    class Provider:
        name = "inpi"

        def get_service_normalize(self, service):
            return [
                {
                    "title": "Copie des statuts mis à jour",
                    "filename": "COOPIMMO_STATUTS_MODIFIES_AG_18_09_2024.pdf",
                    "date": None,
                    "valid_from": None,
                },
                {
                    "title": "Annual accounts 2016-12-31",
                    "filename": "CA_2016.pdf",
                    "date": "2016-12-31",
                    "valid_from": "2017-07-21",
                },
            ]

    with patch(
        "organizationatlas.helpers.call_providers",
        return_value=[{"name": "inpi", "provider": Provider()}],
    ):
        rows = call_zone_action("get_legal_documents", "692044191", "FR")

    assert rows[0]["date"] == "2024-09-18"
    assert rows[0]["valid_from"] == "2024-09-18"
    assert rows[1]["date"] == "2016-12-31"
    assert rows[1]["valid_from"] == "2017-07-21"
