import re
import uuid

from django.db import connections, migrations
from django.core.management.color import no_style

_APP = "django_organizationatlas"
_BATCH = 500
_MOVED = (
    "organization_id",
    "officer_or_owner",
    "role",
    "valid_from",
    "valid_from_precision",
    "valid_from_latest",
    "valid_to",
    "valid_to_precision",
    "valid_to_earliest",
    "source",
    "country_code",
    "metadata",
    "created_at",
    "updated_at",
    "created_by",
    "updated_by",
)
_HISTORY = ("history_date", "history_change_reason", "history_type", "history_user_id")
_OFFICER_ACTIONS = ("add_officer", "close_officer", "update_officer")


def _birth_precision(person):
    """Registers often give only a month, which used to be stored as its first day."""
    recorded = str((person.metadata or {}).get("birth_date") or "")
    if person.birth_date is None or not re.fullmatch(r"\d{4}(-\d{2})?", recorded):
        return ""
    precision, completed = ("year", f"{recorded}-01-01") if len(recorded) == 4 else ("month", f"{recorded}-01")
    return precision if person.birth_date.isoformat() == completed else ""


def _batches(queryset):
    batch = []
    for row in queryset.iterator(chunk_size=_BATCH):
        batch.append(row)
        if len(batch) == _BATCH:
            yield batch
            batch = []
    if batch:
        yield batch


def move(apps, schema_editor):
    using = schema_editor.connection.alias
    Person = apps.get_model(_APP, "OrganizationAtlasPerson")
    Role = apps.get_model(_APP, "OrganizationAtlasPersonRole")
    PastPerson = apps.get_model(_APP, "HistoricalOrganizationAtlasPerson")
    PastRole = apps.get_model(_APP, "HistoricalOrganizationAtlasPersonRole")
    Proposal = apps.get_model(_APP, "OrganizationAtlasExtractionProposal")
    ContentType = apps.get_model("contenttypes", "ContentType")

    # Each person keeps its ID, and its only role takes the same one: nobody is merged.
    for people in _batches(Person.objects.using(using).order_by("pk")):
        roles = []
        for person in people:
            person.uuid = uuid.uuid4()
            person.birth_date_precision = _birth_precision(person)
            roles.append(Role(id=person.pk, person_id=person.pk, **{name: getattr(person, name) for name in _MOVED}))
        Role.objects.using(using).bulk_create(roles)
        for person, role in zip(people, roles):
            # The dates of the record are set on creation, whatever the values given.
            Role.objects.using(using).filter(pk=role.pk).update(
                created_at=person.created_at, updated_at=person.updated_at
            )
        Person.objects.using(using).bulk_update(people, ["uuid", "birth_date_precision"])

    known = dict(Person.objects.using(using).values_list("pk", "uuid"))
    for past in _batches(PastPerson.objects.using(using).order_by("history_id")):
        for row in past:
            row.uuid = known.setdefault(row.id, uuid.uuid4())
            row.birth_date_precision = _birth_precision(row)
        PastPerson.objects.using(using).bulk_update(past, ["uuid", "birth_date_precision"])
        PastRole.objects.using(using).bulk_create(
            PastRole(id=row.id, person_id=row.id, **{name: getattr(row, name) for name in (*_MOVED, *_HISTORY)})
            for row in past
        )

    person_type = ContentType.objects.using(using).filter(app_label=_APP, model="organizationatlasperson").first()
    if person_type is not None:
        role_type, _created = ContentType.objects.using(using).get_or_create(
            app_label=_APP, model="organizationatlaspersonrole"
        )
        PastProposal = apps.get_model(_APP, "HistoricalOrganizationAtlasExtractionProposal")
        for model in (Proposal, PastProposal):
            model.objects.using(using).filter(
                action__in=_OFFICER_ACTIONS, target_content_type_id=person_type.pk
            ).update(target_content_type_id=role_type.pk)

    # The IDs were given explicitly, so the sequence has not moved.
    connection = connections[using]
    with connection.cursor() as cursor:
        for statement in connection.ops.sequence_reset_sql(no_style(), [Role]):
            cursor.execute(statement)


class Migration(migrations.Migration):

    dependencies = [
        (_APP, "0005_independent_persons"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    # The next migration refuses to go back once people are stored.
    operations = [
        migrations.RunPython(move, migrations.RunPython.noop),
    ]
