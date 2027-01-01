"""Merge provider observations and apply provider history rows."""

from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext as _

from ..category_names import category_name
from ..helpers import (
    _as_date,
    _data_type,
    _incoming_data,
    _save_api_history_trace,
    _sync_provider_reference,
    apply_organization_history,
    WRITTEN_DATE_KEY,
    write_date,
    written_date,
)
from ..models import OrganizationAtlasData
from ..models.data import reference_value
from ..models.source import USER_COUNTRY_CODE
from .refresh_common import (
    CHANGED_KEY,
    DATE_KEY,
    DATE_VALUE_KEY,
    MANUAL_SOURCE,
    OBSERVATIONS_KEY,
    history_date_for_value,
    observation_rank,
    observations,
)


def _merged_metadata(current, observation_map, winner):
    metadata = dict(current.metadata or {}) if current else {}
    metadata[OBSERVATIONS_KEY] = observation_map
    metadata.pop(DATE_KEY, None)
    metadata.pop(DATE_VALUE_KEY, None)
    if winner["valid_from"]:
        metadata[DATE_KEY] = winner["valid_from"]
        metadata[DATE_VALUE_KEY] = winner["value"]
    return metadata


def _create_merged_data(organization, datatype, country, source, winner, metadata, *, valid_from=None):
    kwargs = {
        "organization": organization,
        "data_type": datatype,
        "country_code": country,
        "source": source,
        "value": winner["value"],
        "metadata": metadata,
    }
    if valid_from is not None:
        kwargs["valid_from"] = valid_from
    metadata[WRITTEN_DATE_KEY] = written_date(valid_from)
    current = OrganizationAtlasData.objects.create(**kwargs)
    _sync_provider_reference(current)
    return current


def _update_merged_row(current, source, winner, metadata):
    metadata[WRITTEN_DATE_KEY] = written_date(current.valid_from)
    changed = current.value != winner["value"] or current.source != source or (current.metadata or {}) != metadata
    if not changed:
        _sync_provider_reference(current)
        return
    previous_value = current.value
    current.value = winner["value"]
    current.source = source
    current.metadata = metadata
    current.save(update_fields=["value", "source", "metadata", "updated_at"])
    _sync_provider_reference(current, previous_value)


def save_merged_data(organization, datatype, country, rows, observation_map, provider_priorities):
    source, winner = max(
        observation_map.items(),
        key=lambda item: observation_rank(item, provider_priorities),
    )
    current = rows[0] if rows else None
    if current is not None:
        matches = [row for row in rows if row.source == source]
        if len(matches) > 1:
            raise ValidationError(
                _("Existing %(datatype)s rows conflict with merging.") % {"datatype": datatype.data_type}
            )
        if matches:
            current = matches[0]
    metadata = _merged_metadata(current, observation_map, winner)
    if not current:
        _create_merged_data(organization, datatype, country, source, winner, metadata)
        return
    current_day = current.valid_from or current.created_at.date()
    if current.value != winner["value"] and current_day < date.today():
        current.valid_to = date.today() - timedelta(days=1)
        current.save(update_fields=["valid_to", "updated_at"])
        _create_merged_data(
            organization,
            datatype,
            country,
            source,
            winner,
            metadata,
            valid_from=date.today(),
        )
        return
    _update_merged_row(current, source, winner, metadata)


def _provider_value(field, country, datatype, rows, raw_value):
    if datatype.value_type != "str":
        return raw_value
    value = reference_value(
        field,
        country,
        raw_value,
        category_id=datatype.category_id,
    )
    if not rows:
        return value
    current = rows[0]
    normalized = reference_value(
        field,
        country,
        current.value,
        category_id=datatype.category_id,
    )
    category_filter = (
        Q(category_id=datatype.category_id) if datatype.category_id else Q(category__name=category_name(field))
    )
    if (raw_value != value or normalized != current.value) and current.reference.filter(
        ~category_filter | Q(default_value__gt="")
    ).exists():
        return raw_value
    return value


def _without_past_entry(observation_map):
    """Leave out what was entered by hand: a value that has just changed at a provider is more recent."""
    today = date.today().isoformat()
    return {
        source: observation
        for source, observation in observation_map.items()
        if source != MANUAL_SOURCE or (observation.get("valid_from") or "") > today
    }


def _merge_field(organization, country, field, incoming, provider_priorities, rank):
    lookup_country = organization.country_code or "" if country in ("", USER_COUNTRY_CODE) else country
    datatype = _data_type(field, country=lookup_country)
    rows = list(
        organization.to_organizationatlasdata.select_for_update()
        .filter(
            country_code=country,
            data_type=datatype,
        )
        .active()
        .order_by("pk")
    )
    rows.sort(
        key=lambda row: (
            bool((row.metadata or {}).get(OBSERVATIONS_KEY)),
            rank(row, provider_priorities),
        ),
        reverse=True,
    )
    observation_map = observations(rows[0], rows) if rows else {}
    for source, raw_value, dates in incoming:
        value = _provider_value(field, lookup_country, datatype, rows, raw_value)
        previous = observation_map.get(source, {})
        valid_from = history_date_for_value(field, value, lookup_country, datatype, dates)
        if not valid_from and previous.get("value") == value:
            valid_from = previous.get("valid_from")
        observation = {"value": value, "valid_from": valid_from}
        if not valid_from and previous:
            if previous.get("value") != value:
                observation_map = _without_past_entry(observation_map)
                observation[CHANGED_KEY] = timezone.now().isoformat()
            elif CHANGED_KEY in previous:
                observation[CHANGED_KEY] = previous[CHANGED_KEY]
        observation_map[source] = observation
    save_merged_data(
        organization,
        datatype,
        country,
        rows,
        observation_map,
        provider_priorities,
    )


def history_dates(rows):
    result = {}
    for row in rows:
        if row.get("valid_to") or not row.get("field") or not row.get("value"):
            continue
        start = _as_date(row.get("valid_from"), field="valid_from")
        if start is not None:
            key = (str(row["field"]), str(row["value"]))
            result[key] = max(result.get(key, ""), start.isoformat())
    return result


def upsert_merged_data(organization, results, provider_priorities, rank):
    fields = {}
    for obj, history in results:
        country = getattr(obj, "country_code", None) or ""
        dates = history_dates(history)
        for field, raw_value in _incoming_data(obj).items():
            fields.setdefault((country, field), []).append((obj.backend, raw_value, dates))
    for (country, field), incoming in fields.items():
        _merge_field(
            organization,
            country,
            field,
            incoming,
            provider_priorities,
            rank,
        )


def update_source_dates(organization, source, country, incoming, previous, dates):
    rows = (
        organization.to_organizationatlasdata.filter(
            source=source,
            country_code=country,
            data_type__data_type__in=incoming,
        )
        .active()
        .select_related("data_type")
    )
    for row in rows:
        field = row.data_type.data_type
        metadata = dict(row.metadata or {})
        if previous.get(field) != row.value:
            metadata.pop(DATE_KEY, None)
            metadata.pop(DATE_VALUE_KEY, None)
        source_date = history_date_for_value(field, row.value, country, row.data_type, dates)
        if source_date:
            metadata[DATE_KEY] = source_date
            metadata[DATE_VALUE_KEY] = row.value
            observation_map = dict(metadata.get(OBSERVATIONS_KEY, {}))
            observation = observation_map.get(source)
            if observation and observation.get("value") == row.value:
                observation_map[source] = {
                    **observation,
                    "valid_from": source_date,
                }
                metadata[OBSERVATIONS_KEY] = observation_map
        if metadata != (row.metadata or {}):
            row.metadata = metadata
            row.save(update_fields=["metadata", "updated_at"])


def _history_row_value(row, datatype, country):
    value = str(row["value"])
    if datatype.value_type == "str":
        return reference_value(
            row["field"],
            country,
            value,
            category_id=datatype.category_id,
        )
    return value


def _merged_observation_row(candidates, source):
    return next(
        (candidate for candidate in candidates if source in (candidate.metadata or {}).get(OBSERVATIONS_KEY, {})),
        None,
    )


def _update_merged_observation_date(
    organization,
    merged,
    candidates,
    source,
    row,
    observation_map,
    provider_priorities,
    country,
):
    valid_from = _as_date(row.get("valid_from"), field="valid_from")
    if not valid_from:
        return merged.source != source
    observation_map[source] = {
        **observation_map[source],
        "valid_from": valid_from.isoformat(),
    }
    candidates.remove(merged)
    save_merged_data(
        organization,
        merged.data_type,
        country,
        [merged, *candidates],
        observation_map,
        provider_priorities,
    )
    winner = max(
        observation_map.items(),
        key=lambda item: observation_rank(item, provider_priorities),
    )[0]
    return winner != source


def _merge_history_observation(organization, source, row, provider_priorities):
    country = row.get("country_code") or organization.country_code or ""
    candidates = list(
        organization.to_organizationatlasdata.select_for_update()
        .filter(
            country_code=country,
            data_type__data_type=row["field"],
        )
        .active()
        .select_related("data_type")
        .order_by("pk")
    )
    merged = _merged_observation_row(candidates, source)
    if merged is None:
        return False
    observation_map = dict(merged.metadata[OBSERVATIONS_KEY])
    value = _history_row_value(row, merged.data_type, country)
    if observation_map[source]["value"] != value:
        raise ValidationError(_("History conflicts with observed %(field)s data.") % {"field": row["field"]})
    return _update_merged_observation_date(
        organization,
        merged,
        candidates,
        source,
        row,
        observation_map,
        provider_priorities,
        country,
    )


def _current_provider_data(organization, source, country, field):
    return (
        OrganizationAtlasData.objects.select_for_update()
        .filter(
            organization=organization,
            source=source,
            country_code=country,
            data_type__data_type=field,
        )
        .active()
        .select_related("data_type")
        .first()
    )


def _is_establishment_history_field(row):
    field = str(row.get("field") or "")
    return row.get("scope") == "establishment" or field.startswith("establishment_") or field.startswith("trade_sign_")


def _replace_stale_establishment_history(organization, source, rows):
    """Drop establishment periods recorded against a previous establishment."""
    open_rows = [
        row
        for row in rows
        if _is_establishment_history_field(row) and not row.get("valid_to") and row.get("field") and row.get("value")
    ]
    if not open_rows:
        return
    country = open_rows[0].get("country_code") or organization.country_code or ""
    stale = False
    for row in open_rows:
        current = _current_provider_data(organization, source, country, row["field"])
        if current is None:
            continue
        if current.value != _history_row_value(row, current.data_type, country):
            stale = True
            break
    if not stale:
        return
    fields = {row["field"] for row in rows if _is_establishment_history_field(row) and row.get("field")}
    fields.update(
        organization.to_organizationatlasdata.filter(
            source=source,
            country_code=country,
        )
        .filter(
            Q(data_type__data_type__startswith="establishment_") | Q(data_type__data_type__startswith="trade_sign_")
        )
        .values_list("data_type__data_type", flat=True)
    )
    organization.to_organizationatlasdata.filter(
        source=source,
        country_code=country,
        data_type__data_type__in=fields,
    ).delete()


def _align_current_with_history(current, row, country):
    value = _history_row_value(row, current.data_type, country)
    start = _as_date(row.get("valid_from"), field="valid_from")
    if current.value != value:
        if not start or not current.valid_from or start <= current.valid_from:
            raise ValidationError(_("History conflicts with current %(field)s data.") % {"field": row["field"]})
        return
    if start is not None and current.valid_from and start < current.valid_from:
        write_date(current, start)
        current.save(update_fields=["valid_from", "metadata", "updated_at"])


def _apply_history_row(organization, source, row, provider_priorities, skipped):
    if row.get("valid_to") or not row.get("field") or not row.get("value"):
        return
    if _merge_history_observation(organization, source, row, provider_priorities):
        skipped.add(id(row))
        return
    country = row.get("country_code") or organization.country_code or ""
    current = _current_provider_data(organization, source, country, row["field"])
    if current is not None:
        _align_current_with_history(current, row, country)


def _refresh_source_dates_after_history(organization, source, rows):
    current = (
        OrganizationAtlasData.objects.filter(
            organization=organization,
            source=source,
        )
        .active()
        .select_related("data_type")
    )
    dates = history_dates(rows)
    countries = {row.country_code for row in current}
    for country in countries:
        rows_for_country = [row for row in current if row.country_code == country]
        values = {row.data_type.data_type: row.value for row in rows_for_country}
        update_source_dates(
            organization,
            source,
            country,
            values,
            values,
            dates,
        )


@transaction.atomic
def apply_provider_history(organization, rows, *, source, provider_priorities):
    from ..models import OrganizationAtlasOrganization

    OrganizationAtlasOrganization.objects.select_for_update().get(pk=organization.pk)
    skipped = set()
    _replace_stale_establishment_history(organization, source, rows)
    for row in rows:
        _apply_history_row(organization, source, row, provider_priorities, skipped)
    apply_organization_history(
        organization,
        [row for row in rows if id(row) not in skipped],
        source=source,
    )
    _save_api_history_trace(organization, rows, source=source)
    _refresh_source_dates_after_history(organization, source, rows)
