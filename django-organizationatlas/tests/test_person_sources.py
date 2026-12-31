import json
from datetime import date
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.urls import reverse

from django_organizationatlas.managers.party_role import party_role
from django_organizationatlas.models import (
    OrganizationAtlasGrouping,
    OrganizationAtlasOrganization,
    OrganizationAtlasPartyRole,
    OrganizationAtlasPerson,
    OrganizationAtlasPersonData,
    OrganizationAtlasReference,
    OrganizationAtlasReferenceCategory,
)
from django_organizationatlas.partial_dates import PartialDate
from django_organizationatlas.services import person_sources
from django_organizationatlas.services.person_matches import add_person_code
from django_organizationatlas.services.person_sources import (
    UnknownPerson,
    import_person,
    import_persons,
    refresh_person,
    search_persons,
)

pytestmark = pytest.mark.django_db
APP = "admin:django_organizationatlas_organizationatlas"


class Source:
    """Provider that answers from memory."""

    def __init__(self, name, person=None, roles=(), data=(), identifiers=()):
        self.name, self.display_name = name, name.title()
        self.fails: set[str] = set()
        self.answers = {
            "search_person": [person] if person else [],
            "search_person_by_reference": [person] if person else [],
            "get_person_roles": list(roles),
            "get_person_data": list(data),
            "get_person_identifiers": list(identifiers),
        }

    def is_service_implemented(self, name):
        return name in self.answers

    @property
    def roles(self):
        return self.answers["get_person_roles"]


def answer(provider, service, value):
    if service in provider.fails:
        raise RuntimeError(f"{service} is down")
    return [dict(row) for row in provider.answers[service]]


@pytest.fixture
def sources():
    found: list[Source] = []
    with (
        patch.object(person_sources, "get_organizationatlas_providers", lambda **_: found),
        patch.object(person_sources, "call_person_service", answer),
    ):
        yield found


JEANNE = {"reference": "12", "first_name": "Jeanne", "last_name": "Martin", "usual_name": "Jeanne Martin"}
DEPUTY = {
    "reference": "M1",
    "title": "Députée",
    "role": "member_of_parliament",
    "role_code": "ASSEMBLY:member",
    "body_type": "ASSEMBLY",
    "organization_code": "ASSEMBLY",
    "organization_name": "National Assembly",
    "organization_identifiers": {"wikidata": "Q1"},
    "valid_from": "2022-06-19",
    "valid_to": "2024-06-09",
    "took_office_on": "2022-06-22",
}
COMMITTEE = {
    "reference": "M2",
    "title": "Whip",
    "role_code": "COMMITTEE:whip",
    "is_main": False,
    "organization_code": "C1",
    "organization_name": "Finance committee",
    "valid_from": "2022",
}
MAYOR = {
    "reference": "M3",
    "title": "Mayor",
    "role": "mayor",
    "role_code": "Q30185",
    "valid_from": "2014-04",
    "valid_from_precision": "month",
    "valid_to_precision": "unknown",
    "metadata": {"jurisdiction": "Le Vésinet"},
}


def parliament(**values):
    source = Source(
        "parliament",
        {**JEANNE, "gender": "female", "birth_date": "1970-12-07", "url": "https://example.org/12"},
        roles=[DEPUTY, COMMITTEE, MAYOR],
        data=[{"field": "occupation", "value": "Lawyer"}, {"field": "occupation", "value": "Teacher"}],
        identifiers=[{"identifier_type": "wikidata", "code": "Q42", "label": "Wikidata"}],
    )
    for name, value in values.items():
        source.answers[name] = value
    return source


def roles(**filters):
    return OrganizationAtlasPartyRole.objects.filter(**filters)


def test_an_import_keeps_dates_roles_data_and_identifiers(sources):
    sources.append(parliament())

    result = import_person("parliament", "12")

    person = result.person
    assert (str(person), person.usual_name, person.gender.code) == ("Jeanne Martin", "", "FEMALE")
    assert person.birth == PartialDate.parse("1970-12-07")
    deputy = roles(person=person, role__code="MEMBER_OF_PARLIAMENT").get()
    assert (deputy.start, deputy.end) == (PartialDate.parse("2022-06-19"), PartialDate.parse("2024-06-09"))
    assert deputy.metadata["took_office_on"] == "2022-06-22"
    whip = roles(title="Whip").get()
    assert whip.start == PartialDate.parse("2022") and whip.end.precision == "open"
    # The source does not say which role this is: its title and its code stay.
    assert whip.role.code == "OFFICER" and whip.metadata["role_code"] == "COMMITTEE:whip"
    assert deputy.is_main and not whip.is_main
    values = OrganizationAtlasPersonData.objects.filter(object_id=person.pk, data_type__data_type="occupation")
    assert sorted(values.values_list("value", flat=True)) == ["Lawyer", "Teacher"]
    assert OrganizationAtlasPersonData.objects.get(data_type__data_type="wikidata").value == "Q42"
    assert result.to_complete == 1 and not result.errors


def test_the_same_import_changes_nothing(sources):
    sources.append(parliament())
    import_person("parliament", "12")

    result = import_person("parliament", "12")

    assert (result.created, result.updated) == (0, 0)
    assert roles().count() == 3


def test_a_source_that_repeats_itself_keeps_a_correction_and_a_changed_date_is_applied(sources):
    sources.append(parliament())
    import_person("parliament", "12")
    role = roles(title="Députée").get()
    role.end = PartialDate.parse("2024-06-08")
    role.save()

    import_person("parliament", "12")
    role.refresh_from_db()
    assert role.valid_to == date(2024, 6, 8)

    sources[0].roles[0] = {**DEPUTY, "valid_to": "2024-06-10"}
    import_person("parliament", "12")
    role.refresh_from_db()
    assert role.valid_to == date(2024, 6, 10)


def test_a_role_that_is_no_longer_given_stays_and_says_so(sources):
    sources.append(parliament())
    import_person("parliament", "12")
    sources[0].answers["get_person_roles"] = [COMMITTEE]

    import_person("parliament", "12")
    deputy = roles(title="Députée").get()
    assert deputy.metadata["not_given_since"] and deputy.valid_to == date(2024, 6, 9)
    assert roles().count() == 3

    sources[0].answers["get_person_roles"] = [DEPUTY, COMMITTEE]
    assert import_person("parliament", "12").updated == 1
    deputy.refresh_from_db()
    assert "not_given_since" not in deputy.metadata


def test_a_date_that_the_source_leaves_out_stays(sources):
    sources.append(parliament())
    person = import_person("parliament", "12").person
    complete = sources[0].answers["search_person_by_reference"]
    sources[0].answers["search_person_by_reference"] = [JEANNE]

    import_person("parliament", "12")
    person.refresh_from_db()
    assert person.birth == PartialDate.parse("1970-12-07") and person.gender.code == "FEMALE"
    assert set(person.metadata["not_given_since"]) == {"birth_date", "gender"}
    assert import_person("parliament", "12").updated == 0

    # A correction made meanwhile stays when the source gives its old date again.
    person.birth = PartialDate.parse("1970-12-08")
    person.save()
    sources[0].answers["search_person_by_reference"] = complete
    import_person("parliament", "12")
    person.refresh_from_db()
    assert person.birth == PartialDate.parse("1970-12-08")
    assert not person.metadata["not_given_since"]


@pytest.mark.parametrize(("precision", "first"), [("decade", date(1970, 1, 1)), ("century", date(1901, 1, 1))])
def test_a_vague_date_is_kept_as_vague_as_it_is_given(sources, precision, first):
    sources.append(parliament())
    person = import_person("parliament", "12").person
    given = {**JEANNE, "birth_date": "1970-01-01", "birth_date_precision": precision}
    sources[0].answers["search_person_by_reference"] = [given]
    import_person("parliament", "12")
    person.refresh_from_db()
    assert (person.birth_date, person.birth_date_precision) == (first, precision)
    assert import_person("parliament", "12").updated == 0

    # A date that cannot be read does not remove the known one.
    sources[0].answers["search_person_by_reference"] = [{**given, "birth_date": "about 1970"}]
    import_person("parliament", "12")
    person.refresh_from_db()
    assert (person.birth_date, person.birth_date_precision) == (first, precision)


def test_a_service_that_fails_does_not_touch_what_it_gave_before(sources):
    sources.append(parliament())
    import_person("parliament", "12")
    sources[0].fails = {"get_person_roles"}

    result = import_person("parliament", "12")

    assert result.errors == ["Parliament: get_person_roles is down"]
    assert result.unanswered == ["get_person_roles"]
    assert roles().count() == 3 and not roles(metadata__has_key="not_given_since").exists()


def test_a_role_without_a_clear_organization_waits_for_somebody(sources):
    sources.append(parliament())
    assert import_person("parliament", "12").to_complete == 1
    role = roles().to_complete().get()
    assert (role.subject, role.role.code, role.start) == (None, "MAYOR", PartialDate.parse("2014-04"))
    assert role.end.precision == "unknown" and str(role) == "Jeanne Martin → Mayor → ?"

    role.subject = town = OrganizationAtlasOrganization.objects.create(denomination="Le Vésinet", source="manual")
    role.save()

    # The next import leaves the chosen organization.
    result = import_person("parliament", "12")
    assert (result.created, result.updated, result.to_complete) == (0, 0, 0)
    role.refresh_from_db()
    assert role.subject == town


def test_the_source_may_name_the_organization_later(sources):
    sources.append(parliament())
    import_person("parliament", "12")
    sources[0].roles[2] = {**MAYOR, "organization_code": "T1", "organization_name": "Le Vésinet"}

    assert import_person("parliament", "12").to_complete == 0
    assert roles(title="Mayor").get().subject.denomination == "Le Vésinet"


def test_two_waiting_roles_may_have_the_same_title(sources):
    waiting = {"title": "President", "role": "chair", "role_code": "Q9", "valid_from": "2020"}
    sources.append(parliament(get_person_roles=[{**waiting, "reference": n} for n in ("M1", "M2")]))

    result = import_person("parliament", "12")

    assert result.to_complete == 2 and not result.errors
    for role in roles():
        role.full_clean()


def test_a_subject_is_given_whole_or_not_at_all():
    person = OrganizationAtlasPerson.objects.create(first_name="Jeanne", last_name="Martin", source="manual")
    role = OrganizationAtlasPartyRole(party=person, role=party_role("mayor"), source="manual", subject_object_id=3)
    with pytest.raises(ValidationError):
        role.full_clean()


def test_a_role_corrected_by_hand_stays_and_the_others_follow_the_provider(sources):
    sources.append(parliament())
    import_person("parliament", "12")
    whip = roles(title="Whip").get()
    whip.role, whip.is_main = party_role("chair"), True
    whip.save()

    assert import_person("parliament", "12").updated == 0
    whip.refresh_from_db()
    assert whip.role.code == "CHAIR" and whip.is_main

    # A later version of the provider knows more.
    sources[0].roles[0] = {**DEPUTY, "role": "representative"}
    import_person("parliament", "12")
    assert roles(title="Députée").get().role.code == "REPRESENTATIVE"


def test_a_new_variant_does_not_undo_a_correction_at_the_next_import(sources):
    sources.append(parliament())
    import_person("parliament", "12")
    whip = roles(title="Whip").get()
    whip.role = party_role("representative")
    whip.save()
    chair, manager = party_role("chair"), party_role("manager")
    chair.variants, manager.variants = "parliament:COMMITTEE:whip", "parliament:ASSEMBLY:member"
    chair.save()
    manager.save()

    import_person("parliament", "12")

    whip.refresh_from_db()
    assert whip.role.code == "REPRESENTATIVE"
    assert roles(title="Députée").get().role.code == "MANAGER"
    assert import_person("parliament", "12").updated == 0
    # The office itself has changed at the source.
    sources[0].roles[1] = {**COMMITTEE, "role_code": "COMMITTEE:chair", "role": "manager"}
    import_person("parliament", "12")
    whip.refresh_from_db()
    assert whip.role.code == "MANAGER"


def test_two_open_roles_that_are_the_same_are_reported(sources):
    sources.append(parliament(get_person_roles=[COMMITTEE, {**COMMITTEE, "reference": "M9"}]))

    result = import_person("parliament", "12")

    assert roles().count() == result.person.roles.count() == 1
    assert "given twice" in result.errors[0]


def test_an_organization_of_two_sources_is_linked_by_its_identifier(sources):
    sources += [
        parliament(),
        Source(
            "wikidata",
            {"reference": "Q42", "usual_name": "Jeanne Martin"},
            roles=[
                {
                    "reference": "Q42-1",
                    "role_code": "Q5",
                    "title": "deputy",
                    "organization_code": "Q1",
                    "organization_name": "Assembly",
                }
            ],
            identifiers=[{"identifier_type": "parliament", "code": "12"}],
        ),
    ]

    import_person("wikidata", "Q42")

    first, second = OrganizationAtlasPerson.objects.order_by("pk")
    assert (first.source, second.source) == ("wikidata", "parliament")
    assert second.same_as == first and first.usual_name == "Jeanne Martin"
    wikidata, assembly = (
        OrganizationAtlasOrganization.objects.get(source=source, code=code)
        for source, code in (("wikidata", "Q1"), ("parliament", "ASSEMBLY"))
    )
    assert assembly.same_as == wikidata


def test_studies_are_roles_in_a_school_and_not_offices(sources):
    study = {
        "reference": "S1",
        "title": "master, law",
        "role": "student",
        "role_code": "P69",
        "is_main": False,
        "organization_code": "Q5",
        "organization_name": "University",
        "valid_to": "1994-01-01",
        "valid_to_precision": "year",
        "metadata": {"degree": "master"},
    }
    sources.append(parliament(get_person_roles=[study, DEPUTY]))

    person = import_person("parliament", "12").person

    student = person.roles.get(role__code="STUDENT")
    assert (student.subject.denomination, student.title) == ("University", "master, law")
    assert (student.valid_from, student.end) == (None, PartialDate.parse("1994"))
    assert student.metadata["degree"] == "master"
    assert roles().of_kind("officer").get().title == "Députée"


def test_an_identifier_given_later_completes_a_known_organization(sources):
    sources.append(parliament(get_person_roles=[{**DEPUTY, "organization_identifiers": {}}]))
    import_person("parliament", "12")
    known = OrganizationAtlasOrganization.objects.create(denomination="Assembly", code="Q1", source="wikidata")

    sources[0].answers["get_person_roles"] = [DEPUTY]
    import_person("parliament", "12")

    known.refresh_from_db()
    assert known.same_as == OrganizationAtlasOrganization.objects.get(code="ASSEMBLY")


def test_another_organization_with_the_same_code_is_not_reused(sources):
    other = OrganizationAtlasOrganization.objects.create(denomination="Other", code="C1", source="elsewhere")
    OrganizationAtlasOrganization.objects.create(denomination="Third", code="ASSEMBLY", source="elsewhere")
    sources.append(parliament())

    import_person("parliament", "12")

    committee = roles(title="Whip").get().subject
    assert committee != other and committee.denomination == "Finance committee"
    # The main code is taken: the identifier in the data finds this record again.
    result = import_person("parliament", "12")
    assert (result.created, result.updated) == (0, 0)
    assert roles(title="Whip").get().subject == committee


def test_a_french_code_leads_to_the_organization_already_stored(sources):
    acme = OrganizationAtlasOrganization.objects.create(
        denomination="Acme", code="552032534", source="insee", country_code="FR"
    )
    chair = {**COMMITTEE, "organization_code": "552032534", "organization_name": "ACME SA"}
    sources.append(parliament(get_person_roles=[chair]))
    sources[0].answers["search_person_by_reference"] = [{**JEANNE, "country_code": "FR"}]

    import_person("parliament", "12")

    assert roles(title="Whip").get().subject == acme
    acme.refresh_from_db()
    assert acme.denomination == "Acme"


def test_an_organization_corrected_by_hand_stays_until_the_source_names_another(sources):
    sources.append(parliament())
    import_person("parliament", "12")
    role = roles(title="Whip").get()
    role.subject = chosen = OrganizationAtlasOrganization.objects.create(denomination="Chosen", source="manual")
    role.save()

    import_person("parliament", "12")
    assert roles(title="Whip").get().subject == chosen

    sources[0].roles[1] = {**COMMITTEE, "organization_code": "C2", "organization_name": "Law committee"}
    import_person("parliament", "12")
    assert roles(title="Whip").get().subject.denomination == "Law committee"


def test_the_other_sources_are_stored_when_one_is_down(sources):
    down = Source("wikidata", {"reference": "Q42", "usual_name": "Jeanne"})
    down.fails = {"search_person_by_reference", "search_person"}
    sources += [parliament(), down]

    result = import_person("parliament", "12")
    assert result.person and result.errors == ["Wikidata: search_person_by_reference is down"]
    assert result.unanswered == ["search_person_by_reference"]

    errors: list[str] = []
    assert [row["backend"] for row in search_persons("jeanne", errors=errors)] == ["parliament"]
    assert errors == ["Wikidata: search_person is down"]


def test_a_person_entered_by_hand_is_filled_from_its_identifier(sources):
    sources.append(parliament())
    person = OrganizationAtlasPerson.objects.create(first_name="Jeanne", last_name="Martin", source="manual")
    assert refresh_person(person).person is None

    add_person_code(person, "parliament", "12", source="manual")
    result = refresh_person(person)

    result.person.refresh_from_db()
    assert result.person.source == "parliament" and result.person.same_as == person
    person.refresh_from_db()
    assert person.source == "manual" and person.birth_date is None


def test_many_persons_are_read_together_and_given_one_by_one(sources, monkeypatch):
    monkeypatch.setattr(person_sources, "_GROUP", 2)
    source = parliament()
    source.groups = []
    source.read_ahead = source.groups.append
    sources.append(source)

    found = import_persons("parliament", iter(["12", "12", "12"]))
    code, first = next(found)
    assert (code, first.created > 0) == ("12", True)
    assert source.groups == [["12", "12"]]  # The following ones wait.
    assert OrganizationAtlasPerson.objects.filter(source="parliament").count() == 1

    source.fails = {"search_person_by_reference"}
    assert [type(result) for _code, result in found] == [RuntimeError, RuntimeError]
    assert source.groups == [["12", "12"], ["12"]]
    with pytest.raises(UnknownPerson):
        next(import_persons("elsewhere", ["12"]))


def test_persons_are_asked_one_by_one_when_reading_them_together_fails(sources):
    source = parliament()
    source.read_ahead = lambda codes: 1 / 0
    sources.append(source)
    ((_code, result),) = import_persons("parliament", ["12"])
    assert result.person.code == "12"


def test_an_unknown_person_or_source_is_refused(sources):
    sources.append(Source("parliament"))
    with pytest.raises(UnknownPerson):
        import_person("parliament", "99")
    with pytest.raises(UnknownPerson):
        import_person("nowhere", "99")
    assert not OrganizationAtlasPerson.objects.exists()


# Administration


@pytest.fixture
def admin(client):
    client.force_login(get_user_model().objects.create_superuser("admin", password="x"))
    return client


def test_the_admin_searches_then_imports(admin, sources):
    sources.append(parliament())
    page = admin.get(reverse(f"{APP}virtualperson_changelist"), {"q": "jeanne"})
    assert "Jeanne Martin" in page.content.decode() and "1970-12-07" in page.content.decode()

    url = reverse(f"{APP}virtualperson_change", args=["parliament:12"])
    assert "Import this person" in admin.get(url).content.decode()
    answer = admin.post(url, {"import_person": "1"})

    person = OrganizationAtlasPerson.objects.get()
    assert answer.url == reverse(f"{APP}person_change", args=[person.pk])
    page = admin.get(answer.url).content.decode()
    assert "To complete" in page and "Refresh from sources" in page
    answer = admin.post(answer.url, {"refresh_person": "1"}, follow=True)
    assert "0 created and 0 updated" in answer.content.decode()


def test_the_admin_import_needs_the_right_to_add_persons(client, sources):
    sources.append(parliament())
    client.force_login(get_user_model().objects.create_user("reader", password="x", is_staff=True))
    client.post(reverse(f"{APP}virtualperson_change", args=["parliament:12"]), {"import_person": "1"})
    assert not OrganizationAtlasPerson.objects.exists()


def test_the_admin_completes_a_role(admin, sources):
    sources.append(parliament())
    import_person("parliament", "12")
    role = roles().to_complete().get()
    town = OrganizationAtlasOrganization.objects.create(denomination="Le Vésinet", source="manual")
    page = admin.get(reverse(f"{APP}partyrole_changelist"), {"subject": "to_complete"}).content.decode()
    assert "Mayor" in page and "Whip" not in page
    url = reverse(f"{APP}partyrole_change", args=[role.pk])
    page = admin.get(url)
    assert "Le Vésinet" in page.content.decode()
    form = {name: "" if value is None else value for name, value in page.context["adminform"].form.initial.items()}
    form["metadata"] = json.dumps(form["metadata"])
    # Saving another field does not need the organization.
    assert admin.post(url, {**form, "title": "Mayor of the town"}).status_code == 302

    kind = ContentType.objects.get_for_model(OrganizationAtlasOrganization)
    answer = admin.post(url, {**form, "subject_content_type": kind.pk, "subject_object_id": town.pk})

    assert answer.status_code == 302
    role.refresh_from_db()
    assert role.subject == town


def test_the_admin_shows_the_main_roles_first(admin, sources):
    sources.append(parliament())
    person = import_person("parliament", "12").person
    page = admin.get(reverse(f"{APP}partyrole_changelist"), {"is_main__exact": "0"}).content.decode()
    assert "Whip" in page and "Députée" not in page
    page = admin.get(reverse(f"{APP}person_change", args=[person.pk])).content.decode()
    assert page.index('value="Députée"') < page.index('value="Whip"')


def test_a_long_list_of_roles_is_shown_without_fields(admin, sources):
    many = [{**COMMITTEE, "reference": f"M{n}", "valid_from": "2022", "valid_to": "2023"} for n in range(60)]
    sources.append(parliament(get_person_roles=many))
    person = import_person("parliament", "12").person
    url = reverse(f"{APP}person_change", args=[person.pk])

    page = admin.get(url)

    content = page.content.decode()
    assert content.count("Finance committee") >= 60
    assert 'name="roles-0-title"' not in content


def test_a_grouping_shows_its_roles(admin):
    kind = OrganizationAtlasReference.objects.create(
        category=OrganizationAtlasReferenceCategory.for_name("Grouping", ""), code="indivision"
    )
    grouping = OrganizationAtlasGrouping.objects.create(name="Heirs", kind=kind, source="manual")
    person = OrganizationAtlasPerson.objects.create(first_name="Jeanne", last_name="Martin", source="manual")
    OrganizationAtlasPartyRole.objects.create(
        subject=grouping, party=person, role=party_role("member"), title="Heir", source="manual"
    )
    page = admin.get(reverse(f"{APP}grouping_change", args=[grouping.pk]))
    assert 'value="Heir"' in page.content.decode()


# Command


def test_the_command_searches_imports_and_refreshes(sources, capsys):
    sources.append(parliament())
    call_command("import_person", "parliament", search="jeanne")
    assert "parliament 12: Jeanne Martin" in capsys.readouterr().out
    call_command("import_person", "parliament", "12")
    assert "1 roles to complete" in capsys.readouterr().out
    call_command("import_person", refresh=True)
    assert "0 created, 0 updated" in capsys.readouterr().out
    with pytest.raises(CommandError):
        call_command("import_person", "nowhere", "12")
    with pytest.raises(CommandError):
        call_command("import_person")


def test_two_codes_that_only_differ_by_case_are_one(sources):
    codes = [{"identifier_type": "ballotpedia", "code": code} for code in ("jeanne-martin", "Jeanne-Martin")]
    sources.append(parliament(get_person_identifiers=codes))
    person = import_person("parliament", "12").person
    # The source may give them in another order the next time.
    sources[0].answers["get_person_identifiers"].reverse()
    refresh_person(person)
    saved = OrganizationAtlasPersonData.objects.filter(object_id=person.pk, data_type__data_type="ballotpedia")
    assert [row.value.lower() for row in saved] == ["jeanne-martin"]
