import uuid
from datetime import date, timedelta
from importlib import import_module

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.urls import reverse
from django.utils import timezone

from django_organizationatlas.models import OrganizationAtlasCode, OrganizationAtlasOrganization
from django_organizationatlas.organization_codes import main_code_scheme


def create(code="552032534", **values):
    values = {"denomination": "Danone", "country_code": "FR", "source": "insee", **values}
    return OrganizationAtlasOrganization.objects.create(code=code, **values)


def codes(organization):
    return list(organization.codes.order_by("pk").values_list("scheme", "code", "source", "is_main"))


@pytest.mark.parametrize(
    ("country", "code", "scheme"),
    [
        ("FR", "552032534", "siren"),
        ("FR", "552 032 534", "siren"),
        ("fr", "55203253400646", "siret"),
        ("FR", "W751234567", "rna"),
        ("FR", "ABC", "code"),
        ("DE", "552032534", "code"),
        ("", "552032534", "code"),
    ],
)
def test_scheme_of_the_main_code(country, code, scheme):
    assert main_code_scheme(country, code) == scheme
    migration = import_module("django_organizationatlas.migrations.0003_fill_uuids_and_main_codes")
    assert migration._scheme(country, "".join(code.split())) == scheme


@pytest.mark.django_db
def test_the_main_code_follows_the_organization():
    organization = create()
    assert codes(organization) == [("siren", "552032534", "insee", True)]
    organization.code = "55203253400646"
    organization.save()
    assert codes(organization) == [("siret", "55203253400646", "insee", True)]
    organization.code = ""
    organization.save(update_fields=["code"])
    assert codes(organization) == []


@pytest.mark.django_db
def test_saving_other_fields_does_not_touch_the_codes(django_assert_num_queries):
    organization = create()
    organization.website = "https://www.danone.com"
    organization.save(update_fields=["website"])
    assert codes(organization) == [("siren", "552032534", "insee", True)]
    assert organization.codes.get().history.count() == 1


@pytest.mark.django_db
def test_an_organization_has_several_codes_from_several_sources():
    organization = create()
    other = create(code="775670417", denomination="Other")
    for source in ("gleif", "wikidata"):
        organization.codes.create(scheme="LEI", code="969500KMUQ2B6CBAF162", source=source)
    organization.codes.create(scheme="wikidata", code="Q207665", source="wikidata")
    find = OrganizationAtlasOrganization.objects.all().with_code
    assert list(find("lei", "969500KMUQ2B6CBAF162")) == [organization]
    assert list(find("siren", "552 032 534")) == [organization]
    assert list(find("siren", "775670417")) == [other]
    assert not find("cik", "552032534")


@pytest.mark.django_db
def test_an_ended_code_is_no_longer_found():
    organization = create()
    yesterday = timezone.localdate() - timedelta(days=1)
    organization.codes.create(scheme="cik", code="1", source="sec", valid_from=date(2000, 1, 1), valid_to=yesterday)
    assert not OrganizationAtlasOrganization.objects.all().with_code("cik", "1")


@pytest.mark.django_db
def test_one_source_does_not_repeat_an_open_code():
    organization = create()
    organization.codes.create(scheme="lei", code="A", source="gleif")
    again = OrganizationAtlasCode(organization=organization, scheme="lei", code=" a ".strip().upper(), source="gleif")
    with pytest.raises(ValidationError):
        again.full_clean()
    with pytest.raises(IntegrityError), transaction.atomic():
        again.save()
    # A source may give the main code too.
    row = OrganizationAtlasCode(organization=organization, scheme="siren", code="552032534", source="insee")
    row.full_clean()
    row.save()


@pytest.mark.django_db
def test_duplicates_share_a_code_but_not_a_uuid():
    original, copy = create(), create(is_duplicate=True)
    assert original.uuid != copy.uuid
    assert OrganizationAtlasOrganization.objects.all().with_code("siren", "552032534").count() == 2


@pytest.mark.django_db
def test_an_organization_with_codes_can_still_be_deleted():
    create().delete()
    assert not OrganizationAtlasCode.objects.exists()


@pytest.mark.django_db
def test_admin_lists_the_other_codes_and_accepts_a_year(client):
    client.force_login(get_user_model().objects.create_superuser("admin", password="admin"))
    organization = create()
    organization.codes.create(
        scheme="lei", code="969500KMUQ2B6CBAF162", source="gleif", valid_from="2014-01-01", valid_from_precision="year"
    )
    url = reverse("admin:django_organizationatlas_organizationatlasorganization_change", args=[organization.pk])
    response = client.get(url)
    assert response.status_code == 200
    formset = next(
        f.formset for f in response.context["inline_admin_formsets"] if f.opts.model is OrganizationAtlasCode
    )
    assert [form.instance.scheme for form in formset.initial_forms] == ["lei"]
    assert str(organization.uuid) in response.content.decode()
    search = reverse("admin:django_organizationatlas_organizationatlasorganization_changelist")
    assert client.get(search, {"q": "969500KMUQ2B6CBAF162"}).context["cl"].result_count == 1


@pytest.mark.django_db(transaction=True)
def test_migrations_keep_existing_organizations():
    app = "django_organizationatlas"
    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes(app)
    try:
        executor.migrate([(app, "0001_initial")])
        old = executor.loader.project_state([(app, "0001_initial")]).apps
        Old = old.get_model(app, "OrganizationAtlasOrganization")
        History = old.get_model(app, "HistoricalOrganizationAtlasOrganization")
        for index, (code, country) in enumerate([("552 032 534", "FR"), ("HRB 1", "DE"), ("", "US")]):
            row = Old.objects.create(
                denomination=f"O{index}", code=code, country_code=country, source="s", named_id=f"o{index}"
            )
            for kind in "+~":
                History.objects.create(
                    id=row.pk,
                    denomination=row.denomination,
                    code=code,
                    named_id=row.named_id,
                    history_date=timezone.now(),
                    history_type=kind,
                )
        deleted = History.objects.create(
            id=999, denomination="Gone", code="1", named_id="gone", history_date=timezone.now(), history_type="-"
        )
        executor = MigrationExecutor(connection)
        executor.migrate(latest)

        rows = OrganizationAtlasOrganization.objects.order_by("denomination")
        assert [codes(row) for row in rows] == [
            [("siren", "552032534", "s", True)],
            [("code", "HRB1", "s", True)],
            [],
        ]
        assert rows[0].code == "552 032 534"
        assert len({row.uuid for row in rows}) == 3
        for row in rows:
            assert {past.uuid for past in row.history.all()} == {row.uuid}
        gone = OrganizationAtlasOrganization.history.get(history_id=deleted.history_id)
        assert isinstance(gone.uuid, uuid.UUID)
        assert gone.uuid not in {row.uuid for row in rows}
    finally:
        MigrationExecutor(connection).migrate(latest)
