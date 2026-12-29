from datetime import date
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.urls import reverse

from django_organizationatlas.managers.party_role import party_role
from django_organizationatlas.models import (
    OrganizationAtlasOffice,
    OrganizationAtlasOrganization,
    OrganizationAtlasPartyRole,
    OrganizationAtlasPerson,
    OrganizationAtlasPersonData,
    OrganizationAtlasRoleDraft,
)
from django_organizationatlas.partial_dates import PartialDate
from django_organizationatlas.services import person_sources
from django_organizationatlas.services.person_matches import add_person_code
from django_organizationatlas.services.person_sources import (
    UnknownPerson,
    apply_office,
    complete_role,
    import_person,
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
    # Nobody has said yet what this code means.
    assert whip.role.code == "OFFICER" and whip.office.role is None and not whip.office.is_main
    values = OrganizationAtlasPersonData.objects.filter(object_id=person.pk, data_type__data_type="occupation")
    assert sorted(values.values_list("value", flat=True)) == ["Lawyer", "Teacher"]
    assert OrganizationAtlasPersonData.objects.get(data_type__data_type="wikidata").value == "Q42"
    assert result.to_complete == 1 and not result.errors


def test_the_same_import_changes_nothing(sources):
    sources.append(parliament())
    import_person("parliament", "12")

    result = import_person("parliament", "12")

    assert (result.created, result.updated) == (0, 0)
    assert roles().count() == 2 and OrganizationAtlasRoleDraft.objects.count() == 1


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
    assert not OrganizationAtlasRoleDraft.objects.exists()

    sources[0].answers["get_person_roles"] = [DEPUTY, COMMITTEE]
    assert import_person("parliament", "12").updated == 1
    deputy.refresh_from_db()
    assert "not_given_since" not in deputy.metadata


def test_a_service_that_fails_does_not_touch_what_it_gave_before(sources):
    sources.append(parliament())
    import_person("parliament", "12")
    sources[0].fails = {"get_person_roles"}

    result = import_person("parliament", "12")

    assert result.errors == ["Parliament: get_person_roles is down"]
    assert not roles(metadata__has_key="not_given_since").exists()
    assert OrganizationAtlasRoleDraft.objects.count() == 1


def test_a_role_without_a_clear_organization_waits_for_somebody(sources):
    sources.append(parliament())
    import_person("parliament", "12")
    draft = OrganizationAtlasRoleDraft.objects.get()
    town = OrganizationAtlasOrganization.objects.create(denomination="Le Vésinet", source="manual")

    role = complete_role(draft, town)

    assert (role.subject, role.role.code, role.start) == (town, "MAYOR", PartialDate.parse("2014-04"))
    assert role.end.precision == "unknown"
    assert not OrganizationAtlasRoleDraft.objects.exists()
    # The next import recognises it and leaves the chosen organization.
    result = import_person("parliament", "12")
    assert (result.created, result.updated, result.to_complete) == (0, 0, 0)
    role.refresh_from_db()
    assert role.subject == town


def test_the_choice_made_for_an_office_applies_to_its_roles(sources):
    sources.append(parliament())
    person = import_person("parliament", "12").person
    whip = roles(title="Whip").get()
    corrected = roles(title="Députée").get()
    office = whip.office
    office.role = party_role("chair")
    office.save()

    assert apply_office(office) == (1, 0)
    whip.refresh_from_db()
    assert whip.role.code == "CHAIR"
    assert import_person("parliament", "12").updated == 0

    # A role that somebody corrected stays when the office changes.
    corrected.role = party_role("representative")
    corrected.save()
    corrected.office.role = party_role("member")
    corrected.office.save()
    assert apply_office(corrected.office) == (0, 0)

    mayor = OrganizationAtlasOffice.objects.get(code="Q30185")
    mayor.organization = OrganizationAtlasOrganization.objects.create(denomination="Le Vésinet", source="manual")
    mayor.save()
    assert apply_office(mayor) == (0, 1)
    assert roles(person=person, role__code="MAYOR").exists()


def test_two_open_roles_that_are_the_same_are_reported(sources):
    sources.append(parliament(get_person_roles=[COMMITTEE, {**COMMITTEE, "reference": "M9"}]))

    result = import_person("parliament", "12")

    assert roles().count() == 1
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
    assert "Roles to complete" in page and "Refresh from sources" in page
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
    draft = OrganizationAtlasRoleDraft.objects.get()
    town = OrganizationAtlasOrganization.objects.create(denomination="Le Vésinet", source="manual")
    assert "Le Vésinet" in admin.get(reverse(f"{APP}roledraft_changelist")).content.decode()
    url = reverse(f"{APP}roledraft_change", args=[draft.pk])
    assert admin.get(url).status_code == 200

    # Nothing is chosen, nothing changes.
    admin.post(url, {"organization": ""})
    assert OrganizationAtlasRoleDraft.objects.exists()

    answer = admin.post(url, {"organization": town.pk})
    role = roles(role__code="MAYOR").get()
    assert role.subject == town
    assert answer.url == reverse(f"{APP}partyrole_change", args=[role.pk])


def test_the_admin_classifies_an_office(admin, sources):
    sources.append(parliament())
    import_person("parliament", "12")
    page = admin.get(reverse(f"{APP}office_changelist"), {"chosen": "no"}).content.decode()
    assert "COMMITTEE:whip" in page and "ASSEMBLY:member" not in page
    office = OrganizationAtlasOffice.objects.get(code="COMMITTEE:whip")
    url = reverse(f"{APP}office_change", args=[office.pk])
    form = {
        name: value if value is not None else ""
        for name, value in admin.get(url).context["adminform"].form.initial.items()
    }

    answer = admin.post(url, {**form, "role": party_role("chair").pk})

    assert answer.status_code == 302
    assert roles(title="Whip").get().role.code == "CHAIR"


def test_a_long_list_of_roles_is_shown_without_fields(admin, sources):
    many = [{**COMMITTEE, "reference": f"M{n}", "valid_from": "2022", "valid_to": "2023"} for n in range(60)]
    sources.append(parliament(get_person_roles=many))
    person = import_person("parliament", "12").person
    url = reverse(f"{APP}person_change", args=[person.pk])

    page = admin.get(url)

    content = page.content.decode()
    assert content.count("Finance committee") >= 60
    assert 'name="roles-0-title"' not in content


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
