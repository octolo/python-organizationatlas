import re
import uuid

from django.db import migrations

_BATCH = 500
_FRENCH_SCHEMES = (
    ("siren", re.compile(r"\d{9}")),
    ("siret", re.compile(r"\d{14}")),
    ("rna", re.compile(r"W[0-9A-Z]{9}")),
)


def _scheme(country_code, code):
    if country_code.upper() == "FR":
        for scheme, pattern in _FRENCH_SCHEMES:
            if pattern.fullmatch(code.upper()):
                return scheme
    return "code"


def fill(apps, schema_editor):
    using = schema_editor.connection.alias
    Organization = apps.get_model("django_organizationatlas", "OrganizationAtlasOrganization")
    History = apps.get_model("django_organizationatlas", "HistoricalOrganizationAtlasOrganization")
    Code = apps.get_model("django_organizationatlas", "OrganizationAtlasCode")

    organizations, codes = [], []

    def flush():
        Organization.objects.using(using).bulk_update(organizations, ["uuid"])
        Code.objects.using(using).bulk_create(codes)
        organizations.clear()
        codes.clear()

    rows = Organization.objects.using(using).only("pk", "code", "source", "country_code").order_by("pk")
    for organization in rows.iterator(chunk_size=_BATCH):
        organization.uuid = uuid.uuid4()
        organizations.append(organization)
        code = "".join(organization.code.split())
        if code:
            codes.append(
                Code(
                    organization_id=organization.pk,
                    scheme=_scheme(organization.country_code, code),
                    code=code,
                    source=organization.source,
                    country_code=organization.country_code,
                    is_main=True,
                )
            )
        if len(organizations) == _BATCH:
            flush()
    flush()

    # Past states get the UUID of their organization, deleted ones included.
    known = dict(Organization.objects.using(using).values_list("pk", "uuid"))
    past = History.objects.using(using).order_by("id").values_list("id", flat=True).distinct()
    for pk in list(past):
        History.objects.using(using).filter(id=pk).update(uuid=known.get(pk) or uuid.uuid4())


class Migration(migrations.Migration):

    dependencies = [
        ('django_organizationatlas', '0002_codes_and_partial_dates'),
    ]

    operations = [
        migrations.RunPython(fill, migrations.RunPython.noop),
    ]
