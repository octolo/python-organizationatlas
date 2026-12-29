import re
import uuid

from django.core.management.color import no_style
from django.db import connections, migrations
from django.db.models import Max

_APP = "django_organizationatlas"
_BATCH = 500
_MOVED = (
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
_ROLES = {"officer": "OFFICER", "owner": "BENEFICIAL_OWNER"}
_OFFICER_ACTIONS = ("add_officer", "close_officer", "update_officer")


def _recorded_births(value):
    if isinstance(value, list):
        for item in value:
            yield from _recorded_births(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            if key in ("birth_date", "dateDeNaissance"):
                yield str(item or "").strip()
            else:
                yield from _recorded_births(item)


def _birth_precision(person):
    """Registers often give only a month, which used to be stored as its first day."""
    if person.birth_date is None:
        return ""
    stored = person.birth_date.isoformat()
    for recorded in _recorded_births(person.metadata or {}):
        if re.fullmatch(r"\d{4}", recorded) and stored == f"{recorded}-01-01":
            return "year"
        if re.fullmatch(r"\d{4}-\d{2}", recorded) and stored == f"{recorded}-01":
            return "month"
    return ""


def _batches(queryset):
    batch = []
    for row in queryset.iterator(chunk_size=_BATCH):
        batch.append(row)
        if len(batch) == _BATCH:
            yield batch
            batch = []
    if batch:
        yield batch


def _references(apps, using):
    """References of the two kinds of people known so far."""
    category, _created = (
        apps.get_model(_APP, "OrganizationAtlasReferenceCategory")
        .objects.using(using)
        .get_or_create(name="Party role", country_code="XG", defaults={"unique": False})
    )
    references = apps.get_model(_APP, "OrganizationAtlasReference").objects.using(using)
    return {
        kind: references.get_or_create(
            category=category,
            code=code,
            defaults={"display_code": code.lower(), "country_code": "XG", "source": "organizationatlas"},
        )[0].pk
        for kind, code in _ROLES.items()
    }


def move(apps, schema_editor):
    using = schema_editor.connection.alias
    Person = apps.get_model(_APP, "OrganizationAtlasPerson")
    Role = apps.get_model(_APP, "OrganizationAtlasPartyRole")
    PastPerson = apps.get_model(_APP, "HistoricalOrganizationAtlasPerson")
    PastRole = apps.get_model(_APP, "HistoricalOrganizationAtlasPartyRole")
    ContentType = apps.get_model("contenttypes", "ContentType")

    people_ids = set(Person.objects.using(using).values_list("pk", flat=True))
    deleted_ids = set(PastPerson.objects.using(using).values_list("id", flat=True)) - people_ids
    if not people_ids and not deleted_ids:
        return
    person_type, organization_type, role_type = (
        ContentType.objects.using(using).get_or_create(app_label=_APP, model=f"organizationatlas{name}")[0].pk
        for name in ("person", "organization", "partyrole")
    )
    references = _references(apps, using)
    # New IDs, also for the past roles of deleted people: they come first, so that the sequence ends after them.
    last = max(model.objects.using(using).aggregate(last=Max("id"))["last"] or 0 for model in (Role, PastRole))
    role_ids = {pk: last + rank for rank, pk in enumerate([*sorted(deleted_ids), *sorted(people_ids)], start=1)}

    def held_role(model, person, pk, names):
        return model(
            id=role_ids[pk],
            subject_content_type_id=organization_type,
            subject_object_id=person.organization_id,
            party_content_type_id=person_type,
            party_object_id=pk,
            role_id=references[person.officer_or_owner],
            title=person.role,
            **{name: getattr(person, name) for name in names},
        )

    # Each person gets the one role it had: nobody is merged.
    for people in _batches(Person.objects.using(using).order_by("pk")):
        for person in people:
            person.uuid = uuid.uuid4()
            person.birth_date_precision = _birth_precision(person)
        Role.objects.using(using).bulk_create(held_role(Role, person, person.pk, _MOVED) for person in people)
        for person in people:
            # The dates of the record are set on creation, whatever the values given.
            Role.objects.using(using).filter(pk=role_ids[person.pk]).update(
                created_at=person.created_at, updated_at=person.updated_at
            )
        Person.objects.using(using).bulk_update(people, ["uuid", "birth_date_precision"])

    known = dict(Person.objects.using(using).values_list("pk", "uuid"))
    for past in _batches(PastPerson.objects.using(using).order_by("history_id")):
        for row in past:
            row.uuid = known.setdefault(row.id, uuid.uuid4())
            row.birth_date_precision = _birth_precision(row)
        PastPerson.objects.using(using).bulk_update(past, ["uuid", "birth_date_precision"])
        PastRole.objects.using(using).bulk_create(held_role(PastRole, row, row.id, (*_MOVED, *_HISTORY)) for row in past)

    # A proposal about an officer is about the role, no longer about the person.
    for name in ("OrganizationAtlasExtractionProposal", "HistoricalOrganizationAtlasExtractionProposal"):
        Proposal = apps.get_model(_APP, name)
        proposals = Proposal.objects.using(using).filter(
            action__in=_OFFICER_ACTIONS, target_content_type_id=person_type
        )
        for batch in _batches(proposals.only("pk", "target_object_id").order_by("pk")):
            for proposal in batch:
                proposal.target_content_type_id = role_type
                proposal.target_object_id = role_ids.get(proposal.target_object_id)
            Proposal.objects.using(using).bulk_update(batch, ["target_content_type_id", "target_object_id"])

    # The IDs were given explicitly, so the sequence has not moved. A passing row takes it after the
    # past roles too, whose IDs must never be given again.
    passing = Role.objects.using(using).create(
        id=max(role_ids.values()) + 1,
        subject_content_type_id=organization_type,
        subject_object_id=0,
        party_content_type_id=person_type,
        party_object_id=0,
        role_id=references["officer"],
        source="organizationatlas",
    )
    connection = connections[using]
    with connection.cursor() as cursor:
        for statement in connection.ops.sequence_reset_sql(no_style(), [Role]):
            cursor.execute(statement)
    passing.delete()


class Migration(migrations.Migration):

    dependencies = [
        (_APP, "0008_independent_persons"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    # The next migration refuses to go back once people are stored.
    operations = [
        migrations.RunPython(move, migrations.RunPython.noop),
    ]
