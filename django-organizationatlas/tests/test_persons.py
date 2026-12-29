from datetime import date, timedelta
from decimal import Decimal
from io import StringIO

import pytest
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.db.models import ProtectedError
from django.urls import reverse
from django.utils import timezone

from django_organizationatlas.managers.party_role import party_role
from django_organizationatlas.models import (
    OrganizationAtlasAddress,
    OrganizationAtlasDataType,
    OrganizationAtlasOrganization,
    OrganizationAtlasPerson,
    OrganizationAtlasPersonData,
    OrganizationAtlasPersonMatch,
    OrganizationAtlasPartyRole,
    OrganizationAtlasReference,
    OrganizationAtlasReferenceCategory,
    OrganizationAtlasStakeholderRelation,
)
from django_organizationatlas.partial_dates import PartialDate
from django_organizationatlas.services.ownership import ownership_interests
from django_organizationatlas.services.person_matches import add_person_code, match_person

APP = "django_organizationatlas"
Status = OrganizationAtlasPersonMatch.Status


def organization(code="552032534", name="Acme"):
    return OrganizationAtlasOrganization.objects.create(denomination=name, code=code, source="insee", country_code="FR")


def person(birth="", death="", **values):
    row = OrganizationAtlasPerson(**{"first_name": "Jean", "last_name": "Dupont", "source": "a", **values})
    if birth:
        row.birth = PartialDate.parse(birth)
    if death:
        row.death = PartialDate.parse(death)
    row.save()
    return row


def role(who, where, **values):
    return OrganizationAtlasPartyRole.objects.create(
        party=who, subject=where, role=party_role("officer"), source="a", **values
    )


def born(who, place):
    OrganizationAtlasPersonData.objects.create(
        person=who, data_type=OrganizationAtlasDataType.for_key("birth_place"), value=place, source="a"
    )


def same(*people):
    roots = set()
    for row in people:
        row.refresh_from_db()
        roots.add(row.same_as_id or row.pk)
    return len(roots) == 1


@pytest.mark.django_db
def test_a_person_needs_no_organization_and_can_have_several_roles():
    alice = person(first_name="Alice")
    alice.full_clean()
    assert alice.roles.count() == 0
    first, second = organization(), organization("111111111", "Other")
    role(alice, first, title="Chair", valid_from=date(2020, 1, 1), valid_to=date(2021, 1, 1))
    role(alice, second, title="Director")
    assert [row.person for row in first.party_roles.all()] == [alice]
    assert alice.roles.count() == 2
    assert OrganizationAtlasPerson.objects.get(uuid=alice.uuid) == alice


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("text", "stored", "precision"),
    [("1980", date(1980, 1, 1), "year"), ("1980-05", date(1980, 5, 1), "month"), ("1980-05-09", date(1980, 5, 9), "")],
)
def test_birth_and_death_keep_their_precision(text, stored, precision):
    row = person(birth=text, death=text)
    row.refresh_from_db()
    assert (row.birth_date, row.birth_date_precision) == (stored, precision)
    assert (row.death_date, row.death_date_precision) == (stored, precision)
    assert row.birth == PartialDate.parse(text)


@pytest.mark.django_db
@pytest.mark.parametrize("precision", ["decade", "century"])
def test_birth_can_be_known_to_the_decade_or_the_century(precision):
    row = person()
    row.birth = PartialDate.of(date(1755, 11, 2), precision)
    row.save()
    row.refresh_from_db()
    row.full_clean()
    assert row.birth == PartialDate.of(date(1755, 11, 2), precision)


@pytest.mark.django_db
def test_a_shared_register_code_links_two_records_and_keeps_both():
    first, second = person(birth="1980"), person(birth="1980-05-09", source="b")
    add_person_code(first, "Wikidata", "Q 42", source="a")
    assert not OrganizationAtlasPersonMatch.objects.exists()
    add_person_code(second, "wikidata", "Q42", source="b")
    match = OrganizationAtlasPersonMatch.objects.get()
    assert match.status == Status.CONFIRMED
    assert "code" in match.reasons
    assert same(first, second)
    assert set(first.records()) == set(second.records()) == {first, second}
    assert set(OrganizationAtlasPerson.objects.with_code("wikidata", "Q42")) == {first, second}
    assert second.data.get().source == "b"


@pytest.mark.django_db
@pytest.mark.parametrize(("field", "other"), [("birth", "1981"), ("death", "2001-02")])
def test_a_shared_code_with_contradictory_dates_waits_for_review(field, other):
    first, second = person(**{field: "1980-05-09"}), person(**{field: other})
    for row in (first, second):
        add_person_code(row, "wikidata", "Q42", source="a")
    assert OrganizationAtlasPersonMatch.objects.get().status == Status.SUGGESTED
    assert not same(first, second)


@pytest.mark.django_db
def test_a_shared_name_alone_suggests_nothing():
    person()
    person(birth="1980")
    assert match_person(person(birth="1980")) == []


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("first", "second", "suggested"),
    [
        ("1980-05", "1980-05-09", True),
        ("1980-05-09", "1980-05-09", True),
        ("1980-05", "1980-06-01", False),
        ("1980", "1980-05-09", False),
        ("", "1980-05-09", False),
    ],
)
def test_the_same_name_and_birth_month_is_only_suggested(first, second, suggested):
    one, other = person(birth=first), person(birth=second, first_name="JEAN")
    matches = match_person(other)
    assert [match.status for match in matches] == ([Status.SUGGESTED] if suggested else [])
    assert not same(one, other)


@pytest.mark.django_db
@pytest.mark.parametrize(("birth", "suggested"), [("", True), ("1980", True), ("1979", False)])
def test_the_same_name_in_the_same_organization_is_suggested_unless_dates_exclude_it(birth, suggested):
    acme = organization()
    one, other = person(birth="1980-05-09"), person(birth=birth)
    role(one, acme)
    role(other, acme)
    assert bool(match_person(other)) is suggested


@pytest.mark.django_db
def test_different_birth_places_do_not_block_a_suggestion():
    one, other = person(birth="1980-05-09"), person(birth="1980-05-09")
    for row, place in ((one, "Paris 14e"), (other, "Paris")):
        born(row, place)
    assert match_person(other)[0].reasons == ["name", "birth_date"]


@pytest.mark.django_db
def test_the_same_birth_place_strengthens_a_suggestion():
    one, other = person(birth="1980-05-09"), person(birth="1980-05-09")
    for row, place in ((one, "Paris"), (other, "PARIS")):
        born(row, place)
    assert match_person(other)[0].reasons == ["name", "birth_date", "birth_place"]


@pytest.mark.django_db
def test_the_code_of_a_record_is_an_identifier_of_its_source():
    first = person(source="wikidata", code="Q 42")
    second = person(first_name="J.", source="assemblee", code="PA1")
    add_person_code(second, "wikidata", "Q42", source="assemblee")
    assert first.code == "Q42"
    assert same(first, second)
    assert OrganizationAtlasPerson.objects.with_code("assemblee", "PA1").get() == second


@pytest.mark.django_db
def test_other_data_in_common_does_not_link_two_records():
    for row in (person(), person(first_name="Paul")):
        OrganizationAtlasPersonData.objects.create(
            person=row, data_type=OrganizationAtlasDataType.for_key("job"), value="Chair", source="a"
        )
        assert match_person(row) == []
    assert not OrganizationAtlasPerson.objects.with_code("job", "Chair")


@pytest.mark.django_db
def test_two_sources_can_give_the_same_role():
    acme, alice = organization(), person(first_name="Alice")
    role(alice, acme, title="Chair")
    again = OrganizationAtlasPartyRole(party=alice, subject=acme, role=party_role("officer"), title="Chair", source="b")
    again.full_clean()
    again.save()
    again.pk = None
    with pytest.raises(ValidationError):
        again.full_clean()


@pytest.mark.django_db
def test_an_organization_with_roles_cannot_be_deleted():
    acme, holding = organization(), organization("111111111", "Holding")
    held = role(holding, acme, title="Chair")
    for row in (acme, holding):
        with pytest.raises(ProtectedError):
            row.delete()
    held.delete()
    alice = person()
    role(alice, acme)
    alice.delete()
    acme.delete()


@pytest.mark.django_db
def test_different_codes_in_one_register_block_a_suggestion():
    one, other = person(birth="1980-05-09"), person(birth="1980-05-09")
    add_person_code(one, "wikidata", "Q1", source="a")
    add_person_code(other, "wikidata", "Q2", source="a")
    assert not OrganizationAtlasPersonMatch.objects.exists()


@pytest.mark.django_db
def test_a_new_contradictory_date_removes_the_suggestion():
    one, other = person(birth="1980-05"), person(birth="1980-05-09")
    match_person(other)
    one.birth = PartialDate.parse("1980-06")
    one.save()
    match_person(one)
    assert not OrganizationAtlasPersonMatch.objects.exists()


@pytest.mark.django_db
def test_a_rejected_match_is_remembered_even_with_a_shared_code():
    one, other = person(birth="1980-05-09"), person(birth="1980-05-09")
    match_person(other)[0].reject()
    assert match_person(other) == []
    for row in (one, other):
        add_person_code(row, "wikidata", "Q42", source="a")
    assert OrganizationAtlasPersonMatch.objects.get().status == Status.REJECTED
    assert not same(one, other)


@pytest.mark.django_db
@pytest.mark.parametrize("undo", ["reject", "delete"])
def test_a_confirmed_match_can_be_undone(undo):
    first, second, third = person(), person(), person()
    left = OrganizationAtlasPersonMatch.objects.create(first=first, second=second)
    right = OrganizationAtlasPersonMatch.objects.create(first=second, second=third)
    left.confirm()
    right.confirm()
    assert same(first, second, third)
    getattr(left, undo)()
    assert same(second, third)
    assert not same(first, second)


@pytest.mark.django_db
def test_a_match_cannot_join_two_records_known_to_be_different():
    first, second, third = person(), person(), person()
    OrganizationAtlasPersonMatch.objects.create(first=first, second=third).reject()
    OrganizationAtlasPersonMatch.objects.create(first=first, second=second).confirm()
    match = OrganizationAtlasPersonMatch.objects.create(first=second, second=third)
    with pytest.raises(ValidationError):
        match.confirm()
    match.refresh_from_db()
    assert match.status == Status.SUGGESTED
    assert not same(second, third)


@pytest.mark.django_db
def test_two_records_have_one_ordered_match():
    first, second = person(), person()
    match = OrganizationAtlasPersonMatch(first=second, second=first)
    match.full_clean()
    assert (match.first, match.second) == (first, second)
    match.save()
    for pair in ((first, second), (second, first), (first, first)):
        with pytest.raises(IntegrityError), transaction.atomic():
            OrganizationAtlasPersonMatch.objects.create(first=pair[0], second=pair[1])


@pytest.mark.django_db
def test_match_persons_command_can_run_twice():
    one, other = person(birth="1980-05"), person(birth="1980-05")
    outputs = []
    for _ in range(2):
        out = StringIO()
        call_command("match_persons", stdout=out)
        outputs.append(out.getvalue().strip())
    assert outputs == ["1 new matches.", "0 new matches."]
    assert not same(one, other)


@pytest.mark.django_db
def test_linked_records_count_as_one_owner():
    acme = organization()
    category = OrganizationAtlasReferenceCategory.objects.create(name="Stakeholder relation", country_code="XG")
    shareholder = OrganizationAtlasReference.objects.create(category=category, code="shareholder", priority=10)
    records = [person(), person()]
    for row in records:
        OrganizationAtlasStakeholderRelation.objects.create(
            content_type=ContentType.objects.get_for_model(row),
            object_id=row.pk,
            to_organization=acme,
            relation_type=shareholder,
            percentage=Decimal("20"),
        )
    assert [share.percentage for share in ownership_interests(acme)] == [Decimal("20.0000")] * 2
    OrganizationAtlasPersonMatch.objects.create(first=records[0], second=records[1]).confirm()
    # Two sources report the same holding: it counts once.
    assert [share.percentage for share in ownership_interests(acme)] == [Decimal("20.0000")]


@pytest.mark.django_db
@pytest.mark.parametrize("deferred", [(), ("birth_date_precision",)])
def test_a_birth_date_is_stored_with_its_precision(deferred):
    alice = OrganizationAtlasPerson.objects.defer(*deferred).get(pk=person(birth="1980").pk)
    alice.birth_date = date(1980, 5, 9)
    alice.save(update_fields=["birth_date"])
    assert str(OrganizationAtlasPerson.objects.get(pk=alice.pk).birth) == "1980-05-09"
    alice.birth = PartialDate.parse("1980-05")
    alice.save(update_fields=["birth_date"])
    alice = OrganizationAtlasPerson.objects.get(pk=alice.pk)
    assert str(alice.birth) == "1980-05"
    alice.birth = PartialDate.parse("1980-06")
    alice.save()
    alice.refresh_from_db()
    assert str(alice.birth) == "1980-06"


@pytest.mark.django_db
def test_a_usual_name_matches_the_first_and_last_names_both_ways():
    known = person(birth="1980-05")
    other = person(birth="1980-05", first_name="", last_name="", usual_name="Jean Dupont")
    assert len(match_person(other)) == 1
    OrganizationAtlasPersonMatch.objects.all().delete()
    assert len(match_person(known)) == 1


@pytest.mark.django_db
def test_an_automatic_link_checks_every_linked_record():
    first, undated, third = person(birth="1980"), person(), person(birth="1981")
    for row in (first, undated):
        add_person_code(row, "wikidata", "Q1", source="a")
    assert same(first, undated)
    add_person_code(undated, "isni", "X", source="a")
    add_person_code(third, "isni", "X", source="a")
    assert not same(undated, third)
    assert OrganizationAtlasPersonMatch.objects.filter(status=Status.SUGGESTED).count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("reviewed", [False, True])
def test_a_new_contradiction_reopens_an_automatic_link_only(reviewed):
    first, other = person(birth="1980"), person()
    for row in (first, other):
        add_person_code(row, "wikidata", "Q1", source="a")
    assert same(first, other)
    if reviewed:
        OrganizationAtlasPersonMatch.objects.get().confirm()
    other.refresh_from_db()
    other.birth = PartialDate.parse("1970")
    other.save()
    match_person(other)
    assert same(first, other) is reviewed


@pytest.mark.django_db
def test_rejecting_one_match_of_a_group_separates_the_two_records():
    one, two, three = person(), person(), person()
    for first, second in ((one, two), (one, three), (two, three)):
        OrganizationAtlasPersonMatch.objects.create(first=first, second=second).confirm()
    OrganizationAtlasPersonMatch.objects.get(first=one, second=two).reject()
    assert not same(one, two)
    assert same(one, three)
    assert OrganizationAtlasPersonMatch.objects.get(first=two, second=three).status == Status.SUGGESTED


@pytest.mark.django_db
@pytest.mark.parametrize("removed", [0, 1])
def test_deleting_a_record_keeps_the_links_of_the_others(removed):
    people = [person(), person(), person()]
    for first, second in (people[:2], people[1:]):
        OrganizationAtlasPersonMatch.objects.create(first=first, second=second).confirm()
    assert same(*people)
    OrganizationAtlasPerson.objects.filter(pk=people.pop(removed).pk).delete()
    # The middle record was the only link between the two others.
    assert same(*people) is (removed == 0)


@pytest.mark.django_db
def test_an_automatic_link_waits_when_another_register_disagrees():
    first, other = person(), person()
    add_person_code(first, "isni", "X", source="a")
    add_person_code(other, "isni", "Y", source="a")
    add_person_code(first, "wikidata", "Q1", source="a")
    add_person_code(other, "wikidata", "Q1", source="a")
    assert not same(first, other)
    assert OrganizationAtlasPersonMatch.objects.get().status == Status.SUGGESTED


@pytest.mark.django_db
@pytest.mark.parametrize("period", [{"valid_from": 9}, {"valid_to": 0}])
def test_an_identifier_of_the_future_or_ended_today_links_nobody(period):
    first, other = person(), person()
    add_person_code(first, "wikidata", "Q1", source="a")
    OrganizationAtlasPersonData.objects.create(
        person=other,
        data_type=first.data.get().data_type,
        value="Q1",
        source="a",
        **{field: timezone.localdate() + timedelta(days=days) for field, days in period.items()},
    )
    assert match_person(other) == []


@pytest.mark.django_db
def test_a_contradiction_reopens_the_automatic_links_of_the_whole_group():
    first, middle, last = person(), person(), person(birth="1981")
    OrganizationAtlasPersonMatch.objects.create(first=first, second=middle).confirm()
    for row in (middle, last):
        add_person_code(row, "wikidata", "Q1", source="a")
    assert same(first, middle, last)
    first.refresh_from_db()
    first.birth = PartialDate.parse("1980")
    first.save()
    match_person(first)
    assert same(first, middle)
    assert not same(middle, last)


@pytest.mark.django_db
def test_match_persons_uses_the_siren_of_older_versions():
    rows = [
        person(person_kind="legal", denomination=name, metadata={"represented_siren": "123456789"})
        for name in ("HOLDING", "HOLDING SAS")
    ]
    call_command("match_persons", stdout=StringIO())
    assert same(*rows)


@pytest.mark.django_db
def test_saving_a_role_in_the_admin_suggests_matches(client):
    client.force_login(get_user_model().objects.create_superuser("root", "root@example.com", "root"))
    acme, one, other = organization(), person(), person()
    role(one, acme)
    response = client.post(
        reverse(f"admin:{APP}_organizationatlaspartyrole_add"),
        {
            "subject_content_type": ContentType.objects.get_for_model(acme).pk,
            "subject_object_id": acme.pk,
            "party_content_type": ContentType.objects.get_for_model(other).pk,
            "party_object_id": other.pk,
            "role": party_role("officer").pk,
            "valid_from": "1910-01-01",
            "valid_from_precision": "approximate",
            "valid_from_latest": "1920-01-01",
            "source": "a",
            "metadata": "{}",
        },
    )
    assert response.status_code == 302, response.context["adminform"].form.errors
    match = OrganizationAtlasPersonMatch.objects.get()
    assert match.reasons == ["name", "organization"]
    assert other.roles.get().start == PartialDate.between(date(1910, 1, 1), date(1920, 1, 1))


@pytest.mark.django_db
def test_a_person_address_needs_a_role_in_the_organization():
    acme, other = organization(), organization("111111111", "Other")
    alice = person()
    address = OrganizationAtlasAddress(organization=acme, address={"city": "Paris"}, owner=alice)
    with pytest.raises(ValidationError) as error:
        address.full_clean()
    assert "organization" in error.value.message_dict
    role(alice, acme)
    address.full_clean()
    address.save()
    role(alice, other)
    OrganizationAtlasAddress(organization=other, address={"city": "Lyon"}, owner=alice).full_clean()


@pytest.mark.django_db
def test_admin_shows_people_and_reviews_matches(client):
    client.force_login(get_user_model().objects.create_superuser("admin", password="admin"))
    acme = organization()
    one, other = person(birth="1980-05"), person(birth="1980-05-09")
    role(one, acme, title="Chair")
    match = match_person(other)[0]
    base = f"admin:{APP}_organizationatlas"
    for name, row in (("person", one), ("partyrole", one.roles.get()), ("personmatch", match)):
        assert client.get(reverse(f"{base}{name}_changelist")).status_code == 200
        page = client.get(reverse(f"{base}{name}_change", args=[row.pk]))
        assert page.status_code == 200
        assert "Acme" in page.content.decode()
    assert client.get(reverse(f"{base}personmatch_add")).status_code == 200
    changelist = reverse(f"{base}personmatch_changelist")
    client.post(changelist, {"action": "confirm_matches", "_selected_action": [match.pk]})
    assert same(one, other)
    client.post(changelist, {"action": "reject_matches", "_selected_action": [match.pk]})
    assert not same(one, other)


@pytest.mark.django_db(transaction=True)
def test_migrations_turn_officers_and_owners_into_people_with_a_role():
    before, after = "0007", "0010"
    names = [name for app, name in MigrationExecutor(connection).loader.disk_migrations if app == APP]
    before, after = (next((APP, name) for name in names if name.startswith(prefix)) for prefix in (before, after))
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes(APP)
    try:
        MigrationExecutor(connection).migrate([before])
        executor = MigrationExecutor(connection)
        old = executor.loader.project_state([before]).apps
        Person = old.get_model(APP, "OrganizationAtlasPerson")
        History = old.get_model(APP, "HistoricalOrganizationAtlasPerson")
        Proposal = old.get_model(APP, "OrganizationAtlasExtractionProposal")
        Type = old.get_model("contenttypes", "ContentType")
        acme = old.get_model(APP, "OrganizationAtlasOrganization").objects.create(
            denomination="Acme", code="552032534", country_code="FR", source="s", named_id="acme"
        )
        births = [
            (date(1980, 5, 1), "1980-05"),
            (date(1980, 1, 1), "1980"),
            (date(1980, 5, 1), "1980-05-01"),
            (date(1980, 5, 9), "1980-05"),
            (date(1980, 6, 1), "1980-06-01"),
            (None, None),
        ]
        people = [
            Person.objects.create(
                organization=acme,
                officer_or_owner="owner" if index else "officer",
                role="Chair",
                first_name="Jean",
                last_name="Dupont",
                birth_date=birth,
                valid_from=date(2020, 1, 1),
                valid_to=date(2021, 1, 1),
                source="inpi",
                country_code="FR",
                created_by="ada",
                metadata={"reference": str(index), "birth_date": recorded},
            )
            for index, (birth, recorded) in enumerate(births)
        ]
        people[4].metadata["individu"] = {"descriptionPersonne": {"dateDeNaissance": "1980-06"}}
        people[4].save()
        past = {"history_date": timezone.now(), "organization_id": acme.pk, "last_name": "Dupont", "role": "Chair"}
        History.objects.create(id=people[0].pk, history_type="+", officer_or_owner="officer", **past)
        History.objects.create(id=999, history_type="-", officer_or_owner="owner", **past)
        category = old.get_model(APP, "OrganizationAtlasReferenceCategory").objects.create(
            name="Party role", country_code="XG", unique=False
        )
        chair = old.get_model(APP, "OrganizationAtlasReference").objects.create(
            category=category, code="CHAIR", display_code="chair"
        )
        person_type, _created = Type.objects.get_or_create(app_label=APP, model="organizationatlasperson")
        organization_type, _created = Type.objects.get_or_create(app_label=APP, model="organizationatlasorganization")
        kept = old.get_model(APP, "OrganizationAtlasPartyRole").objects.create(
            subject_content_type=organization_type,
            subject_object_id=acme.pk,
            party_content_type=organization_type,
            party_object_id=999,
            role=chair,
        )
        for action in ("add_officer", "add_person"):
            Proposal.objects.create(
                organization=acme,
                action=action,
                fingerprint=action,
                target_content_type=person_type,
                target_object_id=people[0].pk,
            )

        MigrationExecutor(connection).migrate([after])
        new = MigrationExecutor(connection).loader.project_state([after]).apps
        Person = new.get_model(APP, "OrganizationAtlasPerson")
        Role = new.get_model(APP, "OrganizationAtlasPartyRole")
        rows = list(Person.objects.order_by("pk"))
        assert [row.pk for row in rows] == [row.pk for row in people]
        assert [row.birth_date_precision for row in rows] == ["month", "year", "", "", "month", ""]
        assert len({row.uuid for row in rows}) == len(rows)
        for index, (was, moved) in enumerate(zip(people, Role.objects.exclude(pk=kept.pk).order_by("pk"), strict=True)):
            assert (moved.party_content_type_id, moved.party_object_id) == (person_type.pk, was.pk)
            assert (moved.subject_content_type.model, moved.subject_object_id) == (
                "organizationatlasorganization",
                acme.pk,
            )
            assert (moved.role.code, moved.title) == ("BENEFICIAL_OWNER" if index else "OFFICER", "Chair")
            assert (moved.valid_from, moved.valid_to) == (date(2020, 1, 1), date(2021, 1, 1))
            assert (moved.source, moved.created_by, moved.created_at) == ("inpi", "ada", was.created_at)
            assert moved.metadata["reference"] == str(index)
        PastPerson = new.get_model(APP, "HistoricalOrganizationAtlasPerson")
        PastRole = new.get_model(APP, "HistoricalOrganizationAtlasPartyRole")
        assert PastPerson.objects.get(id=people[0].pk).uuid == rows[0].uuid
        assert PastPerson.objects.get(id=999).uuid
        officer = Role.objects.get(party_object_id=people[0].pk)
        assert set(PastRole.objects.values_list("id", "party_object_id", "history_type", "title")) == {
            (officer.pk, people[0].pk, "+", "Chair"),
            (PastRole.objects.get(party_object_id=999).id, 999, "-", "Chair"),
        }
        assert PastRole.objects.get(party_object_id=999).id not in set(Role.objects.values_list("pk", flat=True))
        targets = new.get_model(APP, "OrganizationAtlasExtractionProposal").objects.values_list(
            "action", "target_content_type__model", "target_object_id"
        )
        assert set(targets) == {
            ("add_officer", "organizationatlaspartyrole", officer.pk),
            ("add_person", "organizationatlasperson", people[0].pk),
        }
        # The next ID must be free, on a database with sequences too.
        officer.pk = None
        officer.source = "other"
        officer.save()
        assert officer.pk
        with pytest.raises(IrreversibleError):
            MigrationExecutor(connection).migrate([before])
    finally:
        MigrationExecutor(connection).migrate(latest)
