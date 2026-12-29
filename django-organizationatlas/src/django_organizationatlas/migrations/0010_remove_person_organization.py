import uuid

from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError


def keep_people(apps, schema_editor):
    """Going back would lose the roles of the people already stored."""
    for name in ("OrganizationAtlasPerson", "HistoricalOrganizationAtlasPerson"):
        model = apps.get_model("django_organizationatlas", name)
        if model.objects.using(schema_editor.connection.alias).exists():
            raise IrreversibleError("People are stored: restore a backup to go back before their roles were split.")


class Migration(migrations.Migration):

    dependencies = [
        ("django_organizationatlas", "0009_move_person_roles"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="organizationatlasperson",
            options={
                "ordering": ["last_name", "first_name", "denomination", "pk"],
                "verbose_name": "Person",
                "verbose_name_plural": "Persons",
            },
        ),
        migrations.RemoveConstraint(
            model_name="organizationatlaspartyrole",
            name="unique_open_party_role",
        ),
        migrations.RemoveIndex(
            model_name="organizationatlasperson",
            name="django_orga_organiz_4d2f31_idx",
        ),
        migrations.RemoveField(
            model_name="historicalorganizationatlasperson",
            name="officer_or_owner",
        ),
        migrations.RemoveField(
            model_name="historicalorganizationatlasperson",
            name="organization",
        ),
        migrations.RemoveField(
            model_name="historicalorganizationatlasperson",
            name="role",
        ),
        migrations.RemoveField(
            model_name="historicalorganizationatlasperson",
            name="valid_from",
        ),
        migrations.RemoveField(
            model_name="historicalorganizationatlasperson",
            name="valid_from_latest",
        ),
        migrations.RemoveField(
            model_name="historicalorganizationatlasperson",
            name="valid_from_precision",
        ),
        migrations.RemoveField(
            model_name="historicalorganizationatlasperson",
            name="valid_to",
        ),
        migrations.RemoveField(
            model_name="historicalorganizationatlasperson",
            name="valid_to_earliest",
        ),
        migrations.RemoveField(
            model_name="historicalorganizationatlasperson",
            name="valid_to_precision",
        ),
        migrations.AddConstraint(
            model_name="organizationatlaspartyrole",
            constraint=models.UniqueConstraint(
                condition=models.Q(("valid_to__isnull", True)),
                fields=(
                    "subject_content_type",
                    "subject_object_id",
                    "party_content_type",
                    "party_object_id",
                    "role",
                    "title",
                    "source",
                ),
                name="unique_open_party_role",
            ),
        ),
        migrations.RemoveField(
            model_name="organizationatlasperson",
            name="officer_or_owner",
        ),
        migrations.RemoveField(
            model_name="organizationatlasperson",
            name="organization",
        ),
        migrations.RemoveField(
            model_name="organizationatlasperson",
            name="role",
        ),
        migrations.RemoveField(
            model_name="organizationatlasperson",
            name="valid_from",
        ),
        migrations.RemoveField(
            model_name="organizationatlasperson",
            name="valid_from_latest",
        ),
        migrations.RemoveField(
            model_name="organizationatlasperson",
            name="valid_from_precision",
        ),
        migrations.RemoveField(
            model_name="organizationatlasperson",
            name="valid_to",
        ),
        migrations.RemoveField(
            model_name="organizationatlasperson",
            name="valid_to_earliest",
        ),
        migrations.RemoveField(
            model_name="organizationatlasperson",
            name="valid_to_precision",
        ),
        migrations.AlterField(
            model_name="historicalorganizationatlasperson",
            name="uuid",
            field=models.UUIDField(
                db_index=True,
                default=uuid.uuid4,
                editable=False,
                help_text="Stable public identifier",
                verbose_name="UUID",
            ),
        ),
        migrations.AlterField(
            model_name="organizationatlasperson",
            name="uuid",
            field=models.UUIDField(
                default=uuid.uuid4,
                editable=False,
                help_text="Stable public identifier",
                unique=True,
                verbose_name="UUID",
            ),
        ),
        migrations.RunPython(migrations.RunPython.noop, keep_people),
    ]
