from organizationatlas.providers.europe.france.entdatagouv import EntdatagouvProvider
from organizationatlas.providers.europe.france.huwise import HuwiseProvider
from organizationatlas.providers.europe.france.insee import InseeProvider


def _normalize(provider, data):
    return provider.normalize(data, config=provider.services_cfg["search_organization"])


def test_insee_organization_fields():
    normalized = _normalize(
        InseeProvider(),
        {
            "siren": "917432254",
            "trancheEffectifsEtablissement": "03",
            "uniteLegale": {
                "activitePrincipaleUniteLegale": "62.01Z",
                "nomenclatureActivitePrincipaleUniteLegale": "NAFRev2",
                "categorieJuridiqueUniteLegale": "5710",
                "categorieEntreprise": "PME",
                "dateCreationUniteLegale": "2022-07-01",
                "trancheEffectifsUniteLegale": "03",
            },
        },
    )
    assert normalized["ape"] == "62.01Z"
    assert normalized["ape_noun"] == "NAFRev2"
    assert normalized["legalform"] == "5710"
    assert normalized["category"] == "PME"
    assert normalized["slice_effective"] == "03"
    assert normalized["since"] == "2022-07-01"
    assert normalized["registry_type"] is None
    assert normalized["isin"] is None
    assert normalized["ticker"] is None
    assert normalized["is_headquarters"] is False
    assert normalized["organization_type"] is None
    assert normalized["stakeholder_kind"] == "shareholder"
    assert normalized["stock_kind"] == "shareholder"
    assert normalized["nic"] is None


def test_insee_organization_type_follows_rna_or_legal_form():
    provider = InseeProvider()
    cases = (
        ({"uniteLegale": {"categorieJuridiqueUniteLegale": "9220"}}, "association"),
        ({"uniteLegale": {"identifiantAssociationUniteLegale": "W123456789"}}, "association"),
        (
            {
                "uniteLegale": {
                    "categorieJuridiqueUniteLegale": "5710",
                    "identifiantAssociationUniteLegale": "W123456789",
                },
            },
            "association",
        ),
        ({"uniteLegale": {"categorieJuridiqueUniteLegale": "9300"}}, "foundation"),
        ({"uniteLegale": {"categorieJuridiqueUniteLegale": "6316"}}, "cooperative"),
        ({"uniteLegale": {"categorieJuridiqueUniteLegale": "5202"}}, "partnership"),
        ({"uniteLegale": {"categorieJuridiqueUniteLegale": "2400"}}, "trust"),
        ({"uniteLegale": {"categorieJuridiqueUniteLegale": "7111"}}, "government"),
        ({"uniteLegale": {"categorieJuridiqueUniteLegale": "5710"}}, None),
    )
    for data, expected in cases:
        assert _normalize(provider, data)["organization_type"] == expected


def test_kinds_follow_the_legal_form():
    provider = InseeProvider()
    cases = (
        ("5410", "associate", "shares"),
        ("9220", "member", "voice"),
        ("5192", "adherent", "shareholder"),
        ("5196", "shareholder", "shares"),
        ("5720", "shareholder", "voice"),
        ("5710", "shareholder", "shareholder"),
    )
    for legal_form, stakeholder, stock in cases:
        normalized = _normalize(
            provider,
            {
                "uniteLegale": {"categorieJuridiqueUniteLegale": legal_form},
            },
        )
        assert normalized["stakeholder_kind"] == stakeholder
        assert normalized["stock_kind"] == stock
    without_form = _normalize(
        provider,
        {
            "uniteLegale": {"identifiantAssociationUniteLegale": "W123456789"},
        },
    )
    assert without_form["stakeholder_kind"] == "member"
    assert without_form["stock_kind"] == "voice"
    lawyers = _normalize(
        provider,
        {
            "uniteLegale": {"categorieJuridiqueUniteLegale": "9224"},
        },
    )
    assert lawyers["stakeholder_kind"] == "associate"
    assert lawyers["stock_kind"] == "voice"
    lawyers_rna = _normalize(
        provider,
        {
            "uniteLegale": {
                "categorieJuridiqueUniteLegale": "9224",
                "identifiantAssociationUniteLegale": "W123456789",
            },
        },
    )
    assert lawyers_rna["stakeholder_kind"] == "member"
    assert lawyers_rna["stock_kind"] == "voice"
    entdatagouv = _normalize(EntdatagouvProvider(), {"nature_juridique": "6540"})
    assert entdatagouv["stakeholder_kind"] == "associate"
    assert entdatagouv["stock_kind"] == "shares"


def test_entdatagouv_organization_type_follows_legal_form():
    normalized = _normalize(EntdatagouvProvider(), {"nature_juridique": "9220"})
    assert normalized["organization_type"] == "association"


def test_nic_comes_from_the_establishment_or_the_siret():
    provider = InseeProvider()
    from_siret = _normalize(provider, {"siret": "91743225400014"})
    from_nic = _normalize(provider, {"nic": "00099", "siret": "91743225400014"})
    assert from_siret["nic"] == "00014"
    assert from_nic["nic"] == "00099"


def test_repetition_index_is_kept_on_the_address():
    insee = _normalize(
        InseeProvider(),
        {
            "adresseEtablissement": {
                "numeroVoieEtablissement": "10",
                "indiceRepetitionEtablissement": "B",
                "typeVoieEtablissement": "RUE",
                "libelleVoieEtablissement": "DE RIVOLI",
                "codePostalEtablissement": "75001",
                "libelleCommuneEtablissement": "PARIS",
            },
        },
    )
    assert insee["address_json"]["number"] == "B"
    assert insee["address_json"]["address_line1"] == "10 B RUE DE RIVOLI"
    assert insee["address"] == "10 B RUE DE RIVOLI, 75001, PARIS, france"

    huwise = _normalize(
        HuwiseProvider(),
        {
            "numerovoieetablissement": "10",
            "indicerepetitionetablissement": "T",
            "typevoieetablissement": "RUE",
            "libellevoieetablissement": "DE RIVOLI",
        },
    )
    assert huwise["address_json"]["number"] == "T"
    assert huwise["address_json"]["address_line1"] == "10 T RUE DE RIVOLI"

    entdatagouv = _normalize(
        EntdatagouvProvider(),
        {
            "siege": {
                "numero_voie": "10",
                "indice_repetition": "B",
                "type_voie": "RUE",
                "libelle_voie": "DE RIVOLI",
            },
        },
    )
    assert entdatagouv["address_json"]["number"] == "B"
    assert entdatagouv["address_json"]["address_line1"] == "10 B RUE DE RIVOLI"


def test_person_name_fills_denomination_when_the_organization_name_is_empty():
    insee = InseeProvider()
    named = _normalize(
        insee,
        {
            "uniteLegale": {
                "denominationUniteLegale": "OCTOLO",
                "nomUniteLegale": "DUPONT",
            },
        },
    )
    person = _normalize(insee, {"uniteLegale": {"nomUniteLegale": "DUPONT"}})
    blank = _normalize(
        insee,
        {
            "uniteLegale": {"denominationUniteLegale": " ", "nomUniteLegale": "DUPONT"},
        },
    )
    assert named["denomination"] == "OCTOLO"
    assert person["denomination"] == "DUPONT"
    assert blank["denomination"] == "DUPONT"

    huwise_named = _normalize(
        HuwiseProvider(),
        {
            "denominationunitelegale": "OCTOLO",
            "nomunitelegale": "DUPONT",
        },
    )
    huwise_sign = _normalize(
        HuwiseProvider(),
        {
            "denominationusuelleetablissement": "BOULANGERIE",
            "nomunitelegale": "DUPONT",
        },
    )
    huwise_person = _normalize(HuwiseProvider(), {"nomunitelegale": "DUPONT"})
    assert huwise_named["denomination"] == "OCTOLO"
    assert huwise_sign["denomination"] == "BOULANGERIE"
    assert huwise_person["denomination"] == "DUPONT"


def test_address_keeps_complement_cedex_distribution_and_country():
    insee = _normalize(
        InseeProvider(),
        {
            "adresseEtablissement": {
                "numeroVoieEtablissement": "10",
                "typeVoieEtablissement": "RUE",
                "libelleVoieEtablissement": "DE RIVOLI",
                "codePostalEtablissement": "75001",
                "libelleCommuneEtablissement": "PARIS",
                "complementAdresseEtablissement": "Bâtiment B",
                "codeCedexEtablissement": "75116",
                "libelleCedexEtablissement": "PARIS CEDEX 16",
                "distributionSpecialeEtablissement": "BP 100",
                "libellePaysEtrangerEtablissement": "ALLEMAGNE",
                "codePaysEtrangerEtablissement": "99109",
            },
        },
    )
    assert insee["address_json"]["address_line2"] == "Bâtiment B"
    assert insee["address_json"]["sorting_code"] == "75116 PARIS CEDEX 16"
    assert insee["address_json"]["po_box"] == "BP 100"
    assert insee["address_json"]["country"] == "allemagne"
    assert insee["address_json"]["country_code"] == "99109"
    assert insee["address"].endswith(", allemagne")

    french = _normalize(
        InseeProvider(),
        {
            "adresseEtablissement": {
                "numeroVoieEtablissement": "10",
                "libelleVoieEtablissement": "DE RIVOLI",
                "libelleCommuneEtablissement": "PARIS",
            },
        },
    )
    assert french["address_json"]["country"] == "france"
    assert french["address_json"]["country_code"] == "FR"
    assert "address_line2" not in french["address_json"]
    assert "sorting_code" not in french["address_json"]
    assert "po_box" not in french["address_json"]

    huwise = _normalize(
        HuwiseProvider(),
        {
            "numerovoieetablissement": "10",
            "libellevoieetablissement": "DE RIVOLI",
            "complementadresseetablissement": "Bâtiment B",
            "libellecedexetablissement": "PARIS CEDEX 16",
            "distributionspecialeetablissement": "BP 100",
            "libellepaysetrangeretablissement": "Belgique",
            "codepaysetrangeretablissement": "99131",
        },
    )
    assert huwise["address_json"]["address_line2"] == "Bâtiment B"
    assert huwise["address_json"]["sorting_code"] == "PARIS CEDEX 16"
    assert huwise["address_json"]["po_box"] == "BP 100"
    assert huwise["address_json"]["country"] == "belgique"
    assert huwise["address_json"]["country_code"] == "99131"

    entdatagouv = _normalize(
        EntdatagouvProvider(),
        {
            "siege": {"libelle_voie": "DE RIVOLI", "cedex": "PARIS CEDEX 16"},
        },
    )
    assert entdatagouv["address_json"]["sorting_code"] == "PARIS CEDEX 16"
    assert entdatagouv["address_json"]["country"] == "france"
    assert "address_line2" not in entdatagouv["address_json"]


def test_insee_reads_etablissement_siege():
    provider = InseeProvider()
    siege = _normalize(provider, {"etablissementSiege": True})
    secondary = _normalize(provider, {"etablissementSiege": "false"})
    assert siege["is_headquarters"] is True
    assert secondary["is_headquarters"] is False


def test_entdatagouv_uses_siren_not_siret_as_reference():
    normalized = _normalize(
        EntdatagouvProvider(),
        {
            "siren": "917432254",
            "nom_complet": "OCTOLO",
            "nom_raison_sociale": "OCTOLO",
            "nature_juridique": "5710",
            "categorie_entreprise": "PME",
            "activite_principale": "62.01Z",
            "date_creation": "2022-07-01",
            "siege": {
                "activite_principale": "62.01Z",
                "tranche_effectif_salarie": "03",
                "siret": "91743225400014",
                "numero_voie": "295",
                "type_voie": "BOULEVARD",
                "libelle_voie": "SAINT-DENIS",
                "code_postal": "92400",
                "libelle_commune": "COURBEVOIE",
                "date_creation": "2022-07-01",
            },
            "complements": {"identifiant_association": None, "est_association": False},
        },
    )
    assert normalized["siren"] == "917432254"
    assert normalized["siret"] == "91743225400014"
    assert normalized["nic"] == "00014"
    assert normalized["reference"] == "917432254"
    assert normalized["source_field"] == "siren"
    assert normalized["denomination"] == "OCTOLO"
    assert normalized["ape"] == "62.01Z"
    assert normalized["legalform"] == "5710"
    assert normalized["category"] == "PME"
    assert normalized["slice_effective"] == "03"
    assert normalized["since"] == "2022-07-01"
    assert normalized["address"] == "295 BOULEVARD SAINT-DENIS, 92400, COURBEVOIE"
    assert normalized["is_headquarters"] is True


def test_entdatagouv_organization_fields():
    normalized = _normalize(
        EntdatagouvProvider(),
        {
            "siren": "917432254",
            "nature_juridique": "5710",
            "categorie_entreprise": "ETI",
            "date_creation": "2022-07-01",
            "siege": {"activite_principale": "62.01Z", "tranche_effectif_salarie": "03"},
        },
    )
    assert normalized["ape"] == "62.01Z"
    assert normalized["ape_noun"] is None
    assert normalized["legalform"] == "5710"
    assert normalized["category"] == "ETI"
    assert normalized["slice_effective"] == "03"
    assert normalized["since"] == "2022-07-01"
    assert normalized["registry_type"] is None
    assert normalized["isin"] is None
    assert normalized["ticker"] is None
    assert normalized["is_headquarters"] is False


def test_entdatagouv_matching_establishment_is_not_headquarters():
    normalized = _normalize(
        EntdatagouvProvider(),
        {
            "matching_etablissements": [
                {
                    "numero_voie": "10",
                    "type_voie": "RUE",
                    "libelle_voie": "DE RIVOLI",
                    "code_postal": "75001",
                    "libelle_commune": "PARIS",
                }
            ],
        },
    )
    assert normalized["is_headquarters"] is False
    assert normalized["address"] == "10 RUE DE RIVOLI, 75001, PARIS"


def test_huwise_organization_fields():
    normalized = _normalize(
        HuwiseProvider(),
        {
            "siren": "917432254",
            "activiteprincipaleunitelegale": "6201Z",
            "nomenclatureactiviteprincipaleunitelegale": "NAFRev2",
            "categoriejuridiqueunitelegale": "5710",
            "categorieentreprise": "GE",
            "trancheeffectifsunitelegale": "03",
            "datecreationunitelegale": "2022-07-01",
        },
    )
    assert normalized["ape"] == "6201Z"
    assert normalized["ape_noun"] == "NAFRev2"
    assert normalized["legalform"] == "5710"
    assert normalized["category"] == "GE"
    assert normalized["slice_effective"] == "03"
    assert normalized["since"] == "2022-07-01"
    assert normalized["registry_type"] is None
    assert normalized["isin"] is None
    assert normalized["ticker"] is None
    assert normalized["is_headquarters"] is False


def test_huwise_reads_etablissement_siege():
    provider = HuwiseProvider()
    siege = _normalize(provider, {"etablissementSiege": "true"})
    secondary = _normalize(provider, {"etablissementsiege": False})
    assert siege["is_headquarters"] is True
    assert secondary["is_headquarters"] is False
