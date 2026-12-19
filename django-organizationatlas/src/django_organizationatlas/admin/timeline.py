from django.urls import reverse

from ..category_names import category_name
from ..country_codes import GLOBAL_COUNTRY_CODE
from ..models.reference import OrganizationAtlasReferenceCategory
from ..models.source import USER_COUNTRY_CODE
from ..models.timeline import OrganizationAtlasTimeline

TIMELINE_PAGE_SIZE = 50
TIMELINE_ORDER_DESC = ("-start_at", "-entry_type", "-kind", "-source_id")


def timeline_order(value):
    return "desc" if value == "desc" else "asc"


def timeline_search(value):
    return str(value or "").strip()


def timeline_queryset(organization, order="asc", search=""):
    queryset = OrganizationAtlasTimeline.objects.for_organization(organization).search_text(search)
    if timeline_order(order) == "desc":
        return queryset.order_by(*TIMELINE_ORDER_DESC)
    return queryset


def timeline_entries(organization):
    entries = list(timeline_queryset(organization))
    _attach_category_urls(entries, organization)
    return entries


def timeline_page_entries(organization, rows):
    entries = list(rows)
    _attach_category_urls(entries, organization)
    return entries


def _attach_category_urls(entries, organization):
    data_rows = [
        entry._source_row
        for entry in entries
        if entry.kind == "data" and getattr(entry, "_source_row", None) is not None
    ]
    category_urls = _category_urls(data_rows, organization)
    for entry in entries:
        if entry.kind == "data":
            entry.data_type_url = category_urls.get(entry.source_id, "")


def _category_urls(rows, organization):
    """Reference changelist filtered on the category named like the data type."""
    names = {
        row.data_type.category.name if row.data_type.category_id else category_name(str(row.data_type)) for row in rows
    }
    if not names:
        return {}
    grouped = {}
    for category in OrganizationAtlasReferenceCategory.objects.filter(name__in=names):
        grouped.setdefault(category.name, []).append(category)
    urls = {}
    for row in rows:
        country = row.country_code
        if not country or country == USER_COUNTRY_CODE:
            country = organization.country_code or ""
        name = category_name(str(row.data_type))
        category = (
            row.data_type.category
            if row.data_type.category_id
            else _category_for_country(grouped.get(name, []), country)
        )
        urls[row.pk] = _reference_changelist_url(category.pk) if category else ""
    return urls


def _category_for_country(categories, country):
    for category in categories:
        if category.country_code == country:
            return category
    for category in categories:
        if category.country_code == GLOBAL_COUNTRY_CODE:
            return category
    return None


def _reference_changelist_url(category_id):
    url = reverse("admin:django_organizationatlas_organizationatlasreference_changelist")
    return f"{url}?category__id__exact={category_id}"


def timeline_groups(rows):
    groups = []
    current_start = object()
    current = None
    for row in rows:
        if row.start_at != current_start:
            current_start = row.start_at
            current = {"start_at": row.start_at, "rows": []}
            groups.append(current)
        current["rows"].append(row)
    return groups
