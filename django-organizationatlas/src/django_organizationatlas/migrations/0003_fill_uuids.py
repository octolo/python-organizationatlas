import uuid

from django.db import migrations
from django.db.models import OuterRef, Subquery

_BATCH = 500


def fill(apps, schema_editor):
    using = schema_editor.connection.alias
    Organization = apps.get_model("django_organizationatlas", "OrganizationAtlasOrganization")
    History = apps.get_model("django_organizationatlas", "HistoricalOrganizationAtlasOrganization")

    organizations = []
    missing = Organization.objects.using(using).filter(uuid__isnull=True)
    for organization in missing.only("pk").order_by("pk").iterator(chunk_size=_BATCH):
        organization.uuid = uuid.uuid4()
        organizations.append(organization)
        if len(organizations) == _BATCH:
            Organization.objects.using(using).bulk_update(organizations, ["uuid"])
            organizations = []
    Organization.objects.using(using).bulk_update(organizations, ["uuid"])

    # Past states get the UUID of their organization, deleted ones included.
    current = Organization.objects.using(using).filter(pk=OuterRef("id")).values("uuid")
    History.objects.using(using).filter(uuid__isnull=True).update(uuid=Subquery(current))
    past = History.objects.using(using).filter(uuid__isnull=True).order_by("id").values_list("id", flat=True).distinct()
    for pk in list(past):
        History.objects.using(using).filter(id=pk).update(uuid=uuid.uuid4())


class Migration(migrations.Migration):

    dependencies = [
        ("django_organizationatlas", "0002_uuid_and_partial_dates"),
    ]

    operations = [
        migrations.RunPython(fill, migrations.RunPython.noop),
    ]
