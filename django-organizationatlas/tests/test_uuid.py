import uuid

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from django_organizationatlas.models import OrganizationAtlasOrganization


@pytest.mark.django_db
def test_duplicates_share_a_code_but_not_a_uuid():
    values = {"denomination": "Danone", "code": "552032534", "country_code": "FR", "source": "insee"}
    original = OrganizationAtlasOrganization.objects.create(**values)
    copy = OrganizationAtlasOrganization.objects.create(is_duplicate=True, **values)
    assert original.uuid != copy.uuid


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
        assert [row.code for row in rows] == ["552 032 534", "HRB 1", ""]
        assert len({row.uuid for row in rows}) == 3
        for row in rows:
            assert {past.uuid for past in row.history.all()} == {row.uuid}
        gone = OrganizationAtlasOrganization.history.get(history_id=deleted.history_id)
        assert isinstance(gone.uuid, uuid.UUID)
        assert gone.uuid not in {row.uuid for row in rows}
    finally:
        MigrationExecutor(connection).migrate(latest)
