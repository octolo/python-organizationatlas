"""Upsert organization addresses during provider refresh."""

import json
from datetime import date, timedelta

from django.db.models import Q

from ..helpers import WRITTEN_DATE_KEY, _address_items, _as_date
from ..models import OrganizationAtlasAddress
from .refresh_common import DATE_KEY, DATE_VALUE_KEY, HEADQUARTERS_KEY


def _history_address_value(row):
    value = row.get("value")
    if value in (None, ""):
        return None
    if row["field"] == "address_json" and isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return None
    return value


def _history_address_matches(obj, row, value):
    if row["field"] == "address":
        return value == getattr(obj, "address", None)
    return _address_items(value) == _address_items(obj.address_json)


def _address_date(obj, rows):
    dates = []
    for row in rows:
        if row.get("valid_to") or row.get("field") not in (
            "address",
            "address_json",
        ):
            continue
        value = _history_address_value(row)
        if value is None or not _history_address_matches(obj, row, value):
            continue
        start = _as_date(row.get("valid_from"), field="valid_from")
        if start is not None:
            dates.append(start.isoformat())
    return max(dates) if dates else None


def _address_metadata(incoming, source_date, base=None, *, reset_dates=False):
    metadata = {**(base or {}), HEADQUARTERS_KEY: True}
    if reset_dates:
        metadata.pop(DATE_KEY, None)
        metadata.pop(DATE_VALUE_KEY, None)
    if source_date:
        metadata[DATE_KEY] = source_date
        metadata[DATE_VALUE_KEY] = _address_items(incoming)
    return metadata


def _current_headquarters_address(organization, source, country):
    return (
        organization.to_organizationatlasaddress.organization_owned()
        .select_for_update(of=("self",))
        .filter(
            source=source,
            country_code=country,
            valid_to__isnull=True,
        )
        .filter(Q(is_headquarters=True) | Q(metadata__provider_headquarters=True))
        .order_by("-created_at")
        .first()
    )


def _touch_same_address(current, incoming, source_date):
    metadata = _address_metadata(incoming, source_date, base=current.metadata or {})
    if metadata != (current.metadata or {}):
        current.metadata = metadata
        current.save(update_fields=["metadata", "updated_at"])


def _replace_same_day_address(current, incoming, source_date):
    current.address = incoming
    current.metadata = _address_metadata(
        incoming,
        source_date,
        base=current.metadata or {},
        reset_dates=True,
    )
    current.save(update_fields=["address", "metadata", "updated_at"])


def _supersede_address(organization, current, incoming, source, country, source_date):
    today = date.today()
    if current:
        current.valid_to = today - timedelta(days=1)
        current.is_headquarters = False
        current.save(update_fields=["valid_to", "is_headquarters", "updated_at"])
    OrganizationAtlasAddress.objects.create(
        organization=organization,
        source=source,
        country_code=country,
        address=incoming,
        is_headquarters=False,
        valid_from=today,
        metadata={**_address_metadata(incoming, source_date), WRITTEN_DATE_KEY: today.isoformat()},
    )


def _is_headquarters(obj) -> bool:
    return getattr(obj, "is_headquarters", False) is True


def _store_establishment(organization, incoming, source, country):
    rows = (
        organization.to_organizationatlasaddress.organization_owned()
        .select_for_update(of=("self",))
        .filter(
            source=source,
            country_code=country,
            valid_to__isnull=True,
        )
    )
    incoming_items = _address_items(incoming)
    for row in rows:
        if _address_items(row.address) != incoming_items:
            continue
        if row.is_headquarters or (row.metadata or {}).get(HEADQUARTERS_KEY):
            metadata = {**(row.metadata or {})}
            metadata.pop(HEADQUARTERS_KEY, None)
            row.is_headquarters = False
            row.metadata = metadata
            row.save(update_fields=["is_headquarters", "metadata", "updated_at"])
        return
    OrganizationAtlasAddress.objects.create(
        organization=organization,
        source=source,
        country_code=country,
        address=incoming,
        is_headquarters=False,
        valid_from=date.today(),
    )


def upsert_address(organization, obj, history):
    incoming = getattr(obj, "address_json", None)
    if not incoming:
        return
    source = getattr(obj, "backend", None) or ""
    country = getattr(obj, "country_code", None) or ""
    if not _is_headquarters(obj):
        _store_establishment(organization, incoming, source, country)
        return
    source_date = _address_date(obj, history)
    current = _current_headquarters_address(organization, source, country)
    if current and _address_items(current.address) == _address_items(incoming):
        _touch_same_address(current, incoming, source_date)
        return
    today = date.today()
    if current and current.valid_from and current.valid_from >= today:
        _replace_same_day_address(current, incoming, source_date)
        return
    _supersede_address(organization, current, incoming, source, country, source_date)
