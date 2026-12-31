import json
import re
import zipfile

import pytest
from providerkit.api import ApiError, DescriptionError
from providerkit.api import client as client_module

from organizationatlas.helpers import call_person_service, get_organizationatlas_providers
from organizationatlas.providers import PERSON_SERVICES
from organizationatlas.providers._archive import kept_file
from organizationatlas.providers._networks import account
from organizationatlas.providers.europe.france import assemblee_nationale
from organizationatlas.providers.europe.france.assemblee_nationale import AssembleeNationaleProvider, _role
from organizationatlas.providers.world import wikidata as module
from organizationatlas.providers.world.wikidata import WikidataProvider


def answer(*rows):
    """Return lines as Wikidata gives them."""
    lines = [{name: {"type": "literal", "value": value} for name, value in row.items()} for row in rows]
    return {"results": {"bindings": lines}}


@pytest.fixture
def wikidata(monkeypatch):
    """Provider whose next answer is given with ``give``. The queries sent are in ``asked``."""
    provider = WikidataProvider()
    provider.asked = []
    rows = []

    def send(client, url, headers, query):
        provider.asked.append((query["query"], headers))
        items = re.findall(r"wd:(Q\d+)", query["query"].split("VALUES ?item {")[-1].split("}")[0])
        lines = [{"item": f"http://www.wikidata.org/entity/{item}", **row} for item in items or [""] for row in rows]
        return client_module.Answer(200, json.dumps(answer(*lines)).encode(), url), None

    monkeypatch.setattr(client_module.Client, "_send", send)
    monkeypatch.setattr("time.sleep", lambda _seconds: None)

    def give(*new):
        rows[:] = new

    provider.give = give
    return provider


def test_persons_are_described_by_both_sources():
    providers = {provider.name: provider for provider in get_organizationatlas_providers(format="python")}
    for name in ("wikidata", "assemblee_nationale"):
        assert all(providers[name].is_service_implemented(service) for service in PERSON_SERVICES)
        assert not providers[name].is_service_implemented("search_organization")


# Wikidata

PERSON = {
    "reference": "Q42",
    "usual_name": "Zoé Bérard",
    "gender": "Q6581072",
    "birth_date": "1970-01-01T00:00:00Z",
    "birth_date_precision": "9",
}


def test_wikidata_gives_a_person_with_the_precision_of_its_dates(wikidata):
    wikidata.give(PERSON, {**PERSON, "birth_date": "1971-02-03T00:00:00Z"})

    (person,) = call_person_service(wikidata, "search_person", "Zoé Bérard")

    assert (person["reference"], person["gender"]) == ("Q42", "female")
    assert (person["birth_date"], person["birth_date_precision"]) == ("1970-01-01", "year")
    assert person["url"] == "https://www.wikidata.org/wiki/Q42"


def test_wikidata_cannot_be_given_another_query(wikidata):
    wikidata.give()
    call_person_service(wikidata, "search_person", 'x" } SELECT ?a WHERE { ?a ?b "\\')
    query, headers = wikidata.asked[0]
    assert 'mwapi:search "x } SELECT ?a WHERE { ?a ?b"' in query
    assert "organizationatlas" in headers["User-Agent"]
    for code in ("Q42 } #", "P31", "", "Q042"):
        with pytest.raises(DescriptionError):
            call_person_service(wikidata, "get_person_roles", code)


ROLE = {
    "reference": "Q42-1",
    "title": "president",
    "role": "chair",
    "role_code": "Q9",
    "body_type": "office",
    "valid_from": "2022-06-28T00:00:00Z",
    "valid_from_precision": "11",
}


def test_wikidata_gives_one_role_for_several_lines(wikidata):
    first = {**ROLE, "organization_code": "Q1", "organization_name": "Assembly"}
    wikidata.give({**first, "role": "member"}, first, {**first, "ended": "true", "jurisdiction": "France"})

    (role,) = call_person_service(wikidata, "get_person_roles", "Q42")

    assert (role["role"], role["organization_code"]) == ("chair", "Q1")
    assert (role["valid_from"], role["valid_from_precision"]) == ("2022-06-28", "day")
    # It has ended, on a day that nobody has given.
    assert not role.get("valid_to") and role["valid_to_precision"] == "unknown"
    assert role["metadata"] == {"jurisdiction": "France"}


def test_wikidata_reads_several_persons_at_once(wikidata):
    wikidata.give(ROLE)
    wikidata.read_ahead(["Q42", "q43", "Q42"])
    assert len(wikidata.asked) == 4  # one for each service
    assert all("{ wd:Q42 wd:Q43 }" in query for query, _headers in wikidata.asked)

    for code in ("Q42", "Q43"):
        (role,) = call_person_service(wikidata, "get_person_roles", code)
        assert role["reference"] == "Q42-1"
    assert len(wikidata.asked) == 4

    # What was read ahead is used once: asking again gives what the source says now.
    call_person_service(wikidata, "get_person_roles", "Q42")
    assert len(wikidata.asked) == 5


def test_persons_that_cannot_be_read_together_are_asked_one_by_one(wikidata, monkeypatch):
    lines = module._lines

    def too_slow(query):
        if "wd:Q43" in query and "wd:Q42" in query:
            raise ApiError("HTTP 500")
        return lines(query)

    monkeypatch.setattr(module, "_lines", too_slow)
    wikidata.give(ROLE)
    wikidata.read_ahead(["Q42", "Q43"])
    assert not wikidata.asked
    assert len(call_person_service(wikidata, "get_person_roles", "Q43")) == 1


def test_wikidata_gives_studies_as_roles(wikidata):
    study = {
        "reference": "Q42-2",
        "title": "educated at",
        "role": "student",
        "role_code": "P69",
        "body_type": "education",
        "organization_code": "Q5",
        "organization_name": "University",
        "degree": "master",
        "graduated_on": "1994-01-01T00:00:00Z",
        "graduated_on_precision": "9",
    }
    bare = {name: study[name] for name in ("title", "role", "role_code", "body_type")}
    school = {**bare, "reference": "Q42-3", "organization_code": "Q6", "organization_name": "School"}
    wikidata.give(study, {**study, "field_of_study": "law", "class_name": "Class of 1994"}, school)

    university, other = call_person_service(wikidata, "get_person_roles", "Q42")

    assert (university["title"], university["role"], university["is_main"]) == ("master, law", "student", False)
    # The day of the degree is the end of the studies.
    assert not university.get("valid_from")
    assert (university["valid_to"], university["valid_to_precision"]) == ("1994-01-01", "year")
    assert university["metadata"] == {"degree": "master", "field_of_study": "law", "class_name": "Class of 1994"}
    # Without a date, nothing is said of the end.
    assert (other["organization_name"], other.get("title") or "") == ("School", "")
    assert not other.get("valid_to") and not other.get("valid_to_precision")


def test_wikidata_does_not_choose_between_several_organizations(wikidata):
    wikidata.give(
        *({**ROLE, "organization_code": code, "organization_name": name} for code, name in (("Q1", "A"), ("Q2", "B")))
    )

    (role,) = call_person_service(wikidata, "get_person_roles", "Q42")

    assert not role.get("organization_code")
    assert role["organization_choices"] == [{"code": "Q1", "name": "A"}, {"code": "Q2", "name": "B"}]


@pytest.mark.parametrize(
    ("network", "written", "name", "url"),
    [
        ("twitter", "@zoe", "zoe", "https://x.com/zoe"),
        ("twitter", "zoe?lang=fr", "zoe", "https://x.com/zoe"),
        ("facebook", "profile.php?id=61", "profile.php?id=61", "https://www.facebook.com/profile.php?id=61"),
        ("facebook", "Zoé Bérard", "Zoé Bérard", None),
        ("instagram", "instagram.com/zoe.b/", "zoe.b", "https://www.instagram.com/zoe.b/"),
        ("linkedin", "/in/fr.linkedin.com/in/zoe-b/?a=1/2", "zoe-b", "https://www.linkedin.com/in/zoe-b/"),
        ("linkedin", "/in/zoe@example.org", "/in/zoe@example.org", None),
        ("mastodon", "zoe@example.org", "zoe@example.org", "https://example.org/@zoe"),
        ("mastodon", "zoe", "zoe", None),
    ],
)
def test_an_account_is_read_however_it_is_written(network, written, name, url):
    assert account(network, written) == (name, url)


def test_wikidata_gives_the_accounts_of_a_person(wikidata):
    wikidata.give({"reference": "Q42-4", "field": "twitter", "value": "zoe"})

    (row,) = call_person_service(wikidata, "get_person_data", "Q42")

    assert (row["field"], row["value"], row["url"]) == ("twitter", "zoe", "https://x.com/zoe")


def test_wikidata_names_the_registers_it_knows(wikidata):
    wikidata.give(
        {"identifier_type": "P4123", "code": "12", "label": "Assemblée", "formatter": "https://example.org/$1"},
        {"identifier_type": "P1808", "code": "exemple_anne83008p"},
        # A few are written as the page.
        {"identifier_type": "P1808", "code": "exemple_paul83009r.html"},
        {"identifier_type": "P9999", "code": "abc"},
    )

    known, senator, page, other = call_person_service(wikidata, "get_person_identifiers", "Q42")

    assert (known["identifier_type"], known["url"]) == ("assemblee_nationale", "https://example.org/12")
    assert (senator["identifier_type"], senator["code"]) == ("senat", "83008P")
    assert page["code"] == "83009R"
    assert other["identifier_type"] == "wikidata_p9999"


# National Assembly


def archive(path):
    actor = {
        "uid": {"#text": "PA12"},
        "etatCivil": {
            "ident": {"civ": "Mme", "prenom": "Zoé", "nom": "Bérard"},
            "infoNaissance": {"dateNais": "1970-12-07", "villeNais": "Nancy"},
            "dateDeces": {"@xsi:nil": "true"},
        },
        "profession": {"libelleCourant": "Avocate"},
        "uri_hatvp": "https://www.hatvp.fr/pages_nominatives/berard-zoe",
        "adresses": {
            "adresse": [
                {"uid": "AD1", "type": "15", "typeLibelle": "Mèl", "valElec": "zoe@example.org"},
                {"uid": "AD2", "type": "24", "typeLibelle": "Twitter", "valElec": "@zoe"},
            ]
        },
        "mandats": {
            "mandat": [
                {
                    "uid": "PM1",
                    "typeOrgane": "ASSEMBLEE",
                    "legislature": "16",
                    "dateDebut": "2022-06-19",
                    "dateFin": "2024-06-09",
                    "infosQualite": {"codeQualite": "membre", "libQualiteSex": "membre"},
                    "organes": {"organeRef": "PO1"},
                    "mandature": {"datePriseFonction": "2022-06-22", "causeFin": "Dissolution"},
                    "election": {"lieu": {"departement": "Yvelines", "numCirco": "5"}},
                },
                {
                    "uid": "PM2",
                    "typeOrgane": "COMPER",
                    "dateDebut": "2022-06-30",
                    "infosQualite": {"codeQualite": "Président", "libQualiteSex": "Présidente de la"},
                    "organes": {"organeRef": ["PO2", "PO3"]},
                },
            ]
        },
    }
    bodies = {"PO1": "16e législature", "PO2": "Commission des lois", "PO3": "Commission des finances"}
    with zipfile.ZipFile(path, "w") as file:
        file.writestr("json/acteur/PA12.json", json.dumps({"acteur": actor}))
        for uid, name in bodies.items():
            file.writestr(f"json/organe/{uid}.json", json.dumps({"organe": {"uid": uid, "libelle": name}}))


@pytest.fixture
def assembly(tmp_path, monkeypatch):
    monkeypatch.setenv("ORGANIZATIONATLAS_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(assemblee_nationale, "_download", archive)
    return AssembleeNationaleProvider()


@pytest.mark.parametrize("query", ["berard", "ZOÉ BÉRARD", "Bérard Zoé"])
def test_the_assembly_finds_a_name_without_accents_or_order(assembly, query):
    (person,) = call_person_service(assembly, "search_person", query)
    assert (person["reference"], person["birth_date"], person["gender"]) == ("12", "1970-12-07", "female")
    assert not person.get("death_date")
    assert call_person_service(assembly, "search_person", "nobody") == []


def test_the_assembly_gives_every_role_with_its_dates(assembly):
    deputy, laws, finances = call_person_service(assembly, "get_person_roles", "PA12")

    assert (deputy["title"], deputy["role"], deputy["is_main"]) == ("Députée", "member_of_parliament", True)
    assert (deputy["valid_from"], deputy["took_office_on"]) == ("2022-06-19", "2022-06-22")
    assert (deputy["valid_to"], deputy["end_reason"]) == ("2024-06-09", "Dissolution")
    # One organization for every legislature.
    assert (deputy["organization_code"], deputy["organization_name"]) == ("ASSEMBLEE", "Assemblée nationale")
    assert deputy["organization_identifiers"] == {"wikidata": "Q193582"}
    assert deputy["metadata"]["legislature"] == "16"
    assert deputy["metadata"]["constituency_department"] == "Yvelines"

    assert (laws["title"], laws["role"], laws["is_main"]) == ("Présidente", "chair", False)
    assert (laws["organization_name"], finances["organization_name"]) == (
        "Commission des lois",
        "Commission des finances",
    )
    assert laws["reference"] != finances["reference"]
    assert not laws.get("valid_to")


def test_the_senate_is_known_by_its_wikidata_item():
    mandate = {"uid": "PM3", "typeOrgane": "SENAT", "organes": {"organeRef": "PO78718"}}
    senate = _role({}, mandate, {"libelle": "Sénat"}, "PO78718")
    assert senate["organization_code"] == "PO78718"
    assert senate["organization_identifiers"] == {"wikidata": "Q215987"}


def test_the_assembly_gives_the_data_and_the_accounts_of_a_person(assembly):
    data = call_person_service(assembly, "get_person_data", "12")
    assert {(row["field"], row["value"]) for row in data} == {
        ("occupation", "Avocate"),
        ("birth_place", "Nancy"),
        ("email", "zoe@example.org"),
        ("twitter", "zoe"),
    }
    assert next(row["url"] for row in data if row["field"] == "twitter") == "https://x.com/zoe"
    identifiers = call_person_service(assembly, "get_person_identifiers", "12")
    assert {row["identifier_type"]: row["code"] for row in identifiers} == {
        "assemblee_nationale": "12",
        "hatvp": "berard-zoe",
    }


def test_the_assembly_refuses_what_is_not_a_code(assembly):
    assert call_person_service(assembly, "search_person_by_reference", "99") == []
    with pytest.raises(DescriptionError):
        call_person_service(assembly, "get_person_roles", "../12")


def test_an_older_file_is_used_when_the_source_does_not_answer(tmp_path, monkeypatch):
    monkeypatch.setenv("ORGANIZATIONATLAS_CACHE_DIR", str(tmp_path))
    calls = []

    def fetch(path):
        calls.append(path)
        path.write_text("first")

    def fail(path):
        path.write_text("half")
        raise OSError("down")

    assert kept_file("a.zip", fetch).read_text() == "first"
    kept_file("a.zip", fetch)
    assert len(calls) == 1
    assert kept_file("a.zip", fail, max_age=0).read_text() == "first"
    with pytest.raises(OSError):
        kept_file("b.zip", fail)
    assert [path.name for path in tmp_path.iterdir()] == ["a.zip"]
