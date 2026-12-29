from datetime import date, timedelta

import pytest
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import NotSupportedError, connection
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.db.models import ProtectedError
from django.urls import reverse
from django.utils import timezone

from django_organizationatlas.models import (
    OrganizationAtlasData,
    OrganizationAtlasDataType,
    OrganizationAtlasOrganization,
    OrganizationAtlasOrganizationData,
    OrganizationAtlasPerson,
    OrganizationAtlasPersonData,
    OrganizationAtlasReferenceCategory,
)

APP = "django_organizationatlas"


def organization(**values):
    values = {"denomination": "Danone", "code": "552032534", "country_code": "FR", "source": "insee", **values}
    return OrganizationAtlasOrganization.objects.create(**values)


def person():
    return OrganizationAtlasPerson.objects.create(first_name="Alice", last_name="Martin", source="inpi")


def key(name):
    return OrganizationAtlasDataType.for_key(name)


@pytest.mark.django_db
def test_each_proxy_only_sees_its_own_owners():
    danone = organization()
    alice = person()
    lei = OrganizationAtlasOrganizationData.objects.create(organization=danone, data_type=key("lei"), value="A")
    job = OrganizationAtlasPersonData.objects.create(person=alice, data_type=key("job"), value="Chair")
    assert OrganizationAtlasData.objects.count() == 2
    assert [row.organization for row in OrganizationAtlasOrganizationData.objects.all()] == [danone]
    assert [row.person for row in OrganizationAtlasPersonData.objects.all()] == [alice]
    assert OrganizationAtlasData.objects.get(organization__denomination="Danone") == lei
    assert OrganizationAtlasData.objects.get(person__last_name="Martin") == job
    assert (danone.to_organizationatlasdata.get(), alice.data.get()) == (lei, job)
    assert OrganizationAtlasData.objects.get(pk=job.pk).organization is None


@pytest.mark.django_db
def test_a_proxy_refuses_another_type_of_owner():
    danone = organization()
    row = OrganizationAtlasPersonData(organization=danone, data_type=key("lei"), value="A")
    with pytest.raises(ValidationError):
        row.full_clean()
    with pytest.raises(ValidationError):
        row.save()


@pytest.mark.django_db
def test_owners_with_the_same_id_do_not_share_their_data():
    danone = organization()
    alice = OrganizationAtlasPerson(pk=danone.pk, last_name="Martin", source="inpi")
    alice.save()
    for owner in (danone, alice):
        OrganizationAtlasData.objects.create(owner=owner, data_type=key("website"), value="x")
    assert danone.to_organizationatlasdata.count() == alice.data.count() == 1


@pytest.mark.django_db
def test_an_organization_with_data_cannot_be_deleted_but_a_person_can():
    danone = organization()
    alice = person()
    OrganizationAtlasData.objects.create(owner=danone, data_type=key("lei"), value="A")
    OrganizationAtlasData.objects.create(owner=alice, data_type=key("job"), value="Chair")
    alice.delete()
    assert OrganizationAtlasData.objects.count() == 1
    with pytest.raises(ProtectedError):
        danone.delete()
    danone.to_organizationatlasdata.all().delete()
    danone.delete()


@pytest.mark.django_db
def test_the_owner_cannot_be_changed_in_bulk():
    with pytest.raises(NotSupportedError):
        OrganizationAtlasData.objects.update(object_id=1)


@pytest.mark.django_db
def test_changes_made_through_a_proxy_are_in_the_history():
    row = OrganizationAtlasOrganizationData.objects.create(organization=organization(), data_type=key("lei"), value="A")
    row.value = "B"
    row.save()
    pk = row.pk
    row.delete()
    history = OrganizationAtlasData.history.filter(id=pk).order_by("history_id")
    assert list(history.values_list("history_type", "value")) == [("+", "A"), ("~", "B"), ("-", "B")]


@pytest.mark.django_db
def test_an_organization_is_found_by_any_of_its_codes():
    danone, other = organization(), organization(code="775670417", denomination="Other")
    OrganizationAtlasData.objects.create(owner=danone, data_type=key("lei"), value="9695 00KM UQ2B")
    find = OrganizationAtlasOrganization.objects.with_code
    assert list(find("LEI", "969500KMUQ2B")) == [danone]
    assert list(find("siren", "552 032 534")) == [danone]
    assert list(find("siren", "775670417")) == [other]
    assert not find("cik", "552032534")


@pytest.mark.django_db
def test_an_ended_code_is_no_longer_found():
    yesterday = timezone.localdate() - timedelta(days=1)
    OrganizationAtlasData.objects.create(owner=organization(), data_type=key("cik"), value="1", valid_to=yesterday)
    assert not OrganizationAtlasOrganization.objects.with_code("cik", "1")


@pytest.mark.django_db
def test_admin_pages_of_the_data(client):
    client.force_login(get_user_model().objects.create_superuser("admin", password="admin"))
    danone = organization()
    alice = person()
    rows = {
        "organizationdata": OrganizationAtlasData.objects.create(owner=danone, data_type=key("lei"), value="A"),
        "persondata": OrganizationAtlasData.objects.create(owner=alice, data_type=key("job"), value="Chair"),
    }
    for name, row in rows.items():
        base = f"admin:{APP}_organizationatlas"
        listing = client.get(reverse(f"{base}{name}_changelist"), {"q": row.value})
        assert [item.pk for item in listing.context["cl"].result_list] == [row.pk]
        for page in ("change", "history"):
            assert client.get(reverse(f"{base}{name}_{page}", args=[row.pk])).status_code == 200
        assert client.get(reverse(f"{base}data_change", args=[row.pk])).status_code == 200
        assert client.get(reverse(f"{base}{name}_add")).status_code == 200
    assert client.get(reverse(f"{base}data_changelist"), {"q": "Martin"}).context["cl"].result_count == 1


@pytest.mark.django_db(transaction=True)
def test_migration_gives_their_owner_to_existing_data():
    names = [name for app, name in MigrationExecutor(connection).loader.disk_migrations if app == APP]
    before, after = (next((APP, name) for name in names if name.startswith(prefix)) for prefix in ("0004", "0007"))
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes(APP)
    try:
        MigrationExecutor(connection).migrate([before])
        old = MigrationExecutor(connection).loader.project_state([before]).apps
        danone = old.get_model(APP, "OrganizationAtlasOrganization").objects.create(
            denomination="Danone", code="552032534", country_code="FR", source="s", named_id="danone"
        )
        lei = old.get_model(APP, "OrganizationAtlasDataType").objects.create(data_type="lei")
        row = old.get_model(APP, "OrganizationAtlasData").objects.create(
            organization=danone, data_type=lei, value="A", source="gleif"
        )
        old.get_model(APP, "HistoricalOrganizationAtlasData").objects.create(
            id=999, organization=danone, data_type=lei, value="Z", history_date=timezone.now(), history_type="-"
        )

        MigrationExecutor(connection).migrate([after])
        new = MigrationExecutor(connection).loader.project_state([after]).apps
        owner = (ContentType.objects.get(app_label=APP, model="organizationatlasorganization").pk, danone.pk)
        for name, pk in (("OrganizationAtlasData", row.pk), ("HistoricalOrganizationAtlasData", 999)):
            moved = new.get_model(APP, name).objects.get(id=pk)
            assert (moved.content_type_id, moved.object_id) == owner
        with pytest.raises(IrreversibleError):
            MigrationExecutor(connection).migrate([before])
        new.get_model(APP, "OrganizationAtlasData").objects.all().delete()
        new.get_model(APP, "HistoricalOrganizationAtlasData").objects.all().delete()
    finally:
        MigrationExecutor(connection).migrate(latest)


@pytest.mark.django_db
def test_a_long_identifier_is_compared_whole():
    acme = OrganizationAtlasOrganization.objects.create(denomination="A", code="1", source="s", country_code="FR")
    OrganizationAtlasData.objects.create(
        owner=acme, data_type=OrganizationAtlasDataType.for_key("long"), value="x" * 300, source="s"
    )
    assert OrganizationAtlasOrganization.objects.with_code("long", "x" * 300).exists()
    assert not OrganizationAtlasOrganization.objects.with_code("long", "x" * 299 + "y").exists()


@pytest.mark.django_db
def test_a_main_code_written_with_spaces_is_found():
    OrganizationAtlasOrganization.objects.create(denomination="A", code="552 032 534", source="s", country_code="FR")
    assert OrganizationAtlasOrganization.objects.with_code("siren", "552032534").exists()


@pytest.mark.django_db
def test_an_uncertain_end_is_completed_before_the_rules_apply():
    acme = OrganizationAtlasOrganization.objects.create(denomination="A", code="1", source="s", country_code="FR")
    category = OrganizationAtlasReferenceCategory.objects.create(name="One", country_code="XG", unique=True)
    data_type = OrganizationAtlasDataType.for_key("one", category=category)
    first = OrganizationAtlasData.objects.create(owner=acme, data_type=data_type, value="1", source="s")
    OrganizationAtlasData.objects.create(
        owner=acme, data_type=data_type, value="2", source="s", valid_to=date(2001, 1, 1), valid_to_precision="century"
    )
    first.refresh_from_db()
    assert first.valid_to is not None


@pytest.mark.django_db
def test_a_code_replaced_today_is_no_longer_found():
    acme = organization()
    OrganizationAtlasData.objects.create(
        owner=acme, data_type=key("lei"), value="OLD", source="s", valid_to=timezone.localdate()
    )
    assert not OrganizationAtlasOrganization.objects.with_code("lei", "OLD").exists()
