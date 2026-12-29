from datetime import date

from django.core.exceptions import FieldError
from django.db import models
from django.db.models import Case, CharField, F, Q, TextField, Value, When
from django.db.models.functions import Cast
from django.urls import reverse
from django.utils.translation import gettext as _

from .data import document_start_at_expression, start_at_expression

TIMELINE_FIELDS = (
    "kind",
    "source_id",
    "organization_id",
    "start_at",
    "valid_from",
    "valid_to",
    "entry_type",
    "source",
    "country_code",
)
TIMELINE_ORDER = ("start_at", "entry_type", "kind", "source_id")
TIMELINE_LOOKUPS = frozenset(TIMELINE_FIELDS)


class TimelineQuerySet:
    """Sliceable union queryset that hydrates unsaved timeline rows."""

    ordered = True

    def __init__(self, model, organization_id=None, order=TIMELINE_ORDER, search="", filters=()):
        self.model = model
        self.organization_id = organization_id
        self._order = tuple(order)
        self.search = search
        self._filters = tuple(filters)

    def _clone(self, **kwargs):
        return TimelineQuerySet(
            self.model,
            organization_id=kwargs.get("organization_id", self.organization_id),
            order=kwargs.get("order", self._order),
            search=kwargs.get("search", self.search),
            filters=kwargs.get("filters", self._filters),
        )

    def for_organization(self, organization):
        organization_id = getattr(organization, "pk", organization)
        return self._clone(organization_id=organization_id)

    def search_text(self, query):
        return self._clone(search=str(query or "").strip())

    def order_by(self, *fields):
        if not fields:
            return self._clone(order=TIMELINE_ORDER)
        normalized = []
        for field in fields:
            normalized.append(field)
        return self._clone(order=tuple(normalized))

    def filter(self, *args, **kwargs):
        filters = list(self._filters)
        for arg in args:
            if isinstance(arg, Q):
                known = _known_q(arg)
                if known is not None:
                    filters.append(known)
            elif isinstance(arg, dict):
                kept = _known_lookups(arg)
                if kept:
                    filters.append(kept)
            else:
                raise FieldError("Timeline filters accept lookups only.")
        kept = _known_lookups(kwargs)
        if kept:
            filters.append(kept)
        return self._clone(filters=tuple(filters))

    def distinct(self):
        return self._clone()

    def dates(self, field_name, kind, order="ASC"):
        if field_name != "start_at" or kind not in {"year", "month", "day"}:
            raise FieldError(f"Cannot resolve date hierarchy for {field_name}.")
        found = []
        seen = set()
        for row in self._union():
            value = row["start_at"]
            if value is None:
                continue
            if kind == "year":
                marker = date(value.year, 1, 1)
            elif kind == "month":
                marker = date(value.year, value.month, 1)
            else:
                marker = value
            if marker not in seen:
                seen.add(marker)
                found.append(marker)
        found.sort(reverse=order == "DESC")
        return found

    def aggregate(self, *args, **kwargs):
        return self._union().aggregate(*args, **kwargs)

    def count(self):
        return self._union().count()

    def __len__(self):
        return self.count()

    def __iter__(self):
        return iter(self._hydrate(list(self._union())))

    def __getitem__(self, key):
        rows = self._union()[key]
        if isinstance(key, slice):
            return self._hydrate(list(rows))
        hydrated = self._hydrate([rows])
        return hydrated[0]

    def _organization_filter(self):
        if self.organization_id in (None, ""):
            return {}
        return {"organization_id": self.organization_id}

    def _union(self):
        from ..helpers import _TIMELINE_EXCLUDED_DATA_TYPES
        from ..models.address import OrganizationAtlasAddress
        from ..models.data import OrganizationAtlasOrganizationData
        from ..models.document import OrganizationAtlasDocument
        from ..models.event import OrganizationAtlasEvent
        from ..models.party_role import OrganizationAtlasPartyRole

        org_filter = self._organization_filter()
        data = (
            OrganizationAtlasOrganizationData.objects.annotate(organization_id=F("object_id"))
            .filter(**org_filter)
            .exclude(data_type__data_type__in=_TIMELINE_EXCLUDED_DATA_TYPES)
            .with_data_reference()
            .filter(
                _text_search(
                    self.search,
                    "value",
                    "data_type__data_type",
                    "source",
                    "file",
                    "sql_data_reference",
                )
            )
            .order_by()
            .annotate(
                kind=Value("data", output_field=CharField()),
                source_id=F("pk"),
                entry_type=F("data_type__data_type"),
                start_at=start_at_expression(),
            )
        )
        data = self._apply_filters(data).values(*TIMELINE_FIELDS)
        addresses = (
            OrganizationAtlasAddress.objects.organization_owned()
            .filter(**org_filter)
            .exclude(Q(address__isnull=True) | Q(address={}))
            .annotate(address_text=Cast("address", TextField()))
            .filter(_text_search(self.search, "address_text", "source"))
            .order_by()
            .annotate(
                kind=Value("address", output_field=CharField()),
                source_id=F("pk"),
                entry_type=Case(
                    When(is_headquarters=True, then=Value("headquarters")),
                    default=Value("address"),
                    output_field=CharField(),
                ),
                start_at=start_at_expression(),
            )
        )
        addresses = self._apply_filters(addresses).values(*TIMELINE_FIELDS)
        events = (
            OrganizationAtlasEvent.objects.filter(**org_filter)
            .filter(_text_search(self.search, "title", "description", "event_type", "source", "document__file"))
            .order_by()
            .annotate(
                kind=Value("event", output_field=CharField()),
                source_id=F("pk"),
                entry_type=F("event_type"),
                start_at=start_at_expression(),
            )
        )
        events = self._apply_filters(events).values(*TIMELINE_FIELDS)
        documents = (
            OrganizationAtlasDocument.objects.filter(**org_filter)
            .with_has_event()
            .filter(sql_has_event=False)
            .filter(_text_search(self.search, "title", "document_type", "source", "file"))
            .order_by()
            .annotate(
                kind=Value("document", output_field=CharField()),
                source_id=F("pk"),
                entry_type=F("document_type"),
                start_at=document_start_at_expression(),
            )
        )
        documents = self._apply_filters(documents).values(*TIMELINE_FIELDS)
        people = (
            OrganizationAtlasPartyRole.objects.of_people()
            .annotate(organization_id=F("subject_object_id"))
            .filter(**org_filter)
            .filter(
                _text_search(
                    self.search,
                    "title",
                    "person__first_name",
                    "person__last_name",
                    "person__usual_name",
                    "person__denomination",
                    "source",
                )
            )
        )
        mandate_starts = self._mandate_rows(people.filter(valid_from__isnull=False), "mandate_start", "valid_from")
        mandate_ends = self._mandate_rows(people.filter(valid_to__isnull=False), "mandate_end", "valid_to")
        union = data.union(addresses, events, documents, mandate_starts, mandate_ends, all=True)
        return union.order_by(*self._sql_order())

    def _mandate_rows(self, people, kind, start_field):
        rows = people.order_by().annotate(
            kind=Value(kind, output_field=CharField()),
            source_id=F("pk"),
            entry_type=Value(kind, output_field=CharField()),
            start_at=F(start_field),
        )
        return self._apply_filters(rows).values(*TIMELINE_FIELDS)

    def _apply_filters(self, queryset):
        for item in self._filters:
            queryset = queryset.filter(item) if isinstance(item, Q) else queryset.filter(**item)
        return queryset

    def _sql_order(self):
        order = []
        for field in self._order:
            descending = field.startswith("-")
            name = field[1:] if descending else field
            expression = F(name)
            order.append(expression.desc(nulls_last=True) if descending else expression.asc(nulls_last=True))
        return order

    def _hydrate(self, rows):
        from ..models.address import OrganizationAtlasAddress
        from ..models.data import OrganizationAtlasData
        from ..models.document import OrganizationAtlasDocument
        from ..models.event import OrganizationAtlasEvent
        from ..models.party_role import OrganizationAtlasPartyRole

        ids = {"data": [], "address": [], "event": [], "document": [], "mandate_start": [], "mandate_end": []}
        for row in rows:
            ids[row["kind"]].append(row["source_id"])
        data = {
            item.pk: item
            for item in OrganizationAtlasData.objects.filter(pk__in=ids["data"])
            .select_related("data_type__category")
            .prefetch_related("owner")
            .with_data_reference()
        }
        addresses = {item.pk: item for item in OrganizationAtlasAddress.objects.filter(pk__in=ids["address"])}
        events = {
            item.pk: item
            for item in OrganizationAtlasEvent.objects.filter(pk__in=ids["event"]).select_related("document")
        }
        documents = {item.pk: item for item in OrganizationAtlasDocument.objects.filter(pk__in=ids["document"])}
        people = {
            item.pk: item
            for item in OrganizationAtlasPartyRole.objects.filter(
                pk__in=[*ids["mandate_start"], *ids["mandate_end"]]
            ).prefetch_related("party")
        }
        hydrated = []
        for row in rows:
            item = self._row(row, data, addresses, events, documents, people)
            if item is not None:
                hydrated.append(item)
        return hydrated

    def _row(self, row, data, addresses, events, documents, people):
        item = _timeline_item(self.model, row)
        kind = row["kind"]
        if kind == "data":
            return _hydrate_data_row(item, row, data)
        if kind == "address":
            return _hydrate_address_row(item, row, addresses)
        if kind == "event":
            return _hydrate_event_row(item, row, events)
        if kind == "document":
            return _hydrate_document_row(item, row, documents)
        if kind in {"mandate_start", "mandate_end"}:
            return _hydrate_mandate_row(item, row, people)
        return item


def _timeline_item(model, row):
    item = model(
        id=f"{row['kind']}:{row['source_id']}",
        kind=row["kind"],
        source_id=row["source_id"],
        organization_id=row["organization_id"],
        start_at=row["start_at"],
        valid_from=row["valid_from"],
        valid_to=row["valid_to"],
        entry_type=row["entry_type"] or "",
        source=row["source"] or "",
        country_code=row["country_code"] or "",
    )
    item._state.adding = False
    item._state.db = "default"
    item.data_type = item.entry_type
    item.data_type_url = ""
    item.data_reference = ""
    item.value = ""
    item.file = None
    return item


def _hydrate_data_row(item, row, data):
    source = data.get(row["source_id"])
    if source is None:
        return None
    item.data_type = source.data_type
    item.value = source.value
    item.file = source.file or None
    item.data_reference = source.data_reference
    item._source_row = source
    return item


def _hydrate_address_row(item, row, addresses):
    source = addresses.get(row["source_id"])
    if source is None:
        return None
    item.value = str(source.address or "")
    if not item.value.strip():
        return None
    return item


def _hydrate_event_row(item, row, events):
    source = events.get(row["source_id"])
    if source is None:
        return None
    item.value = source.title
    item.data_reference = source.description
    if source.document_id and source.document.file:
        item.file = source.document.file
    item.data_type_url = reverse(
        "admin:django_organizationatlas_organizationatlasevent_change",
        args=[source.pk],
    )
    return item


def _hydrate_document_row(item, row, documents):
    source = documents.get(row["source_id"])
    if source is None:
        return None
    item.value = source.title
    item.file = source.file or None
    item.data_type_url = reverse(
        "admin:django_organizationatlas_organizationatlasdocument_change",
        args=[source.pk],
    )
    return item


def _hydrate_mandate_row(item, row, people):
    source = people.get(row["source_id"])
    if source is None:
        return None
    item.data_type = _("Mandate start") if row["kind"] == "mandate_start" else _("Mandate end")
    item.value = _mandate_label(source)
    item.data_type_url = reverse(
        "admin:django_organizationatlas_organizationatlasperson_change",
        args=[source.party_object_id],
    )
    return item


def _mandate_label(role) -> str:
    name = role.person.full_name
    if role.title:
        return f"{name} — {role.title}"
    return name


def _known_lookups(lookups):
    return {key: value for key, value in lookups.items() if key.split("__", 1)[0] in TIMELINE_LOOKUPS}


def _known_q(query):
    children = []
    for child in query.children:
        if isinstance(child, Q):
            nested = _known_q(child)
            if nested is not None:
                children.append(nested)
        elif child[0].split("__", 1)[0] in TIMELINE_LOOKUPS:
            children.append(child)
    if not children:
        return None
    known = Q(*children)
    known.connector = query.connector
    known.negated = query.negated
    return known


def _text_search(query, *fields):
    terms = str(query or "").split()
    if not terms:
        return Q()
    matched = Q()
    for term in terms:
        term_match = Q()
        for field in fields:
            term_match |= Q(**{f"{field}__icontains": term})
        matched &= term_match
    return matched


class OrganizationAtlasTimelineManager(models.Manager):
    def get_queryset(self):
        return TimelineQuerySet(self.model)

    def for_organization(self, organization):
        return self.get_queryset().for_organization(organization)
