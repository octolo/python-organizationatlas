import uuid

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('django_organizationatlas', '0003_fill_uuids_and_main_codes'),
    ]

    operations = [
        migrations.AlterField(
            model_name='historicalorganizationatlasorganization',
            name='uuid',
            field=models.UUIDField(db_index=True, default=uuid.uuid4, editable=False, help_text='Stable public identifier', verbose_name='UUID'),
        ),
        migrations.AlterField(
            model_name='organizationatlasorganization',
            name='uuid',
            field=models.UUIDField(default=uuid.uuid4, editable=False, help_text='Stable public identifier', unique=True, verbose_name='UUID'),
        ),
    ]
