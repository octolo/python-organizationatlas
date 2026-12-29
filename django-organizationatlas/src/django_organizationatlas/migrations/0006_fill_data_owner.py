from django.db import migrations
from django.db.models import F


def fill(apps, schema_editor):
    using = schema_editor.connection.alias
    ContentType = apps.get_model("contenttypes", "ContentType")
    organization_type = None
    for name in ("OrganizationAtlasData", "HistoricalOrganizationAtlasData"):
        rows = apps.get_model("django_organizationatlas", name).objects.using(using)
        if not rows.exists():
            continue
        if organization_type is None:
            organization_type, _created = ContentType.objects.using(using).get_or_create(
                app_label="django_organizationatlas", model="organizationatlasorganization"
            )
        rows.update(content_type_id=organization_type.pk, object_id=F("organization_id"))


class Migration(migrations.Migration):

    dependencies = [
        ("django_organizationatlas", "0005_data_owner"),
    ]

    # The next migration refuses to go back once data is stored.
    operations = [
        migrations.RunPython(fill, migrations.RunPython.noop),
    ]
