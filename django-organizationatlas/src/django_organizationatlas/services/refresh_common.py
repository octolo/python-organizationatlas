"""Shared constants and observation helpers for organization refresh."""

from datetime import date, datetime

from django.utils import timezone

from ..helpers import WRITTEN_DATE_KEY, _as_date, written_date
from ..models.data import reference_value
from ..models.source import USER_COUNTRY_CODE

DATE_KEY = "provider_valid_from"
DATE_VALUE_KEY = "provider_valid_value"
HEADQUARTERS_KEY = "provider_headquarters"
OBSERVATIONS_KEY = "provider_observations"
MANUAL_SOURCE = "manual"
# When a provider changed a value without giving its date.
CHANGED_KEY = "changed_at"


def known_date(row, value) -> str | None:
    """Return the date from which a stored value is known to be valid, whoever gave it.

    A refresh writes the day it noticed a value in ``valid_from``: that day is not used.
    """
    metadata = row.metadata or {}
    refreshed = OBSERVATIONS_KEY in metadata or HEADQUARTERS_KEY in metadata
    if not _corrected(row, value):
        if metadata.get(DATE_KEY) and metadata.get(DATE_VALUE_KEY) == value:
            return metadata[DATE_KEY]
        if refreshed:
            return None
    return written_date(row.valid_from) or None


def _corrected(row, value) -> bool:
    """Whether a refreshed value, or its date, was changed by hand since."""
    metadata = row.metadata or {}
    if WRITTEN_DATE_KEY in metadata and metadata[WRITTEN_DATE_KEY] != written_date(row.valid_from):
        return True
    observation = metadata.get(OBSERVATIONS_KEY, {}).get(row.source)
    if observation:
        return observation.get("value") != value
    return DATE_VALUE_KEY in metadata and metadata[DATE_VALUE_KEY] != value


def without_past_entries(rows) -> list:
    """Leave out the rows entered by hand before a provider changed its value without giving a date."""
    rows = list(rows)
    changes = [
        observation[CHANGED_KEY]
        for row in rows
        if (observation := (row.metadata or {}).get(OBSERVATIONS_KEY, {}).get(row.source, {})).get(CHANGED_KEY)
    ]
    if not changes:
        return rows
    last_change = datetime.fromisoformat(max(changes))
    today = timezone.localdate()
    return [
        row
        for row in rows
        if row.country_code != USER_COUNTRY_CODE
        or row.updated_at > last_change
        or (row.valid_from and row.valid_from > today)
    ]


def observation_rank(item, priorities):
    source, observation = item
    valid_from = _as_date(observation.get("valid_from"), field=DATE_KEY)
    return (
        valid_from is not None,
        valid_from or date.min,
        priorities.get(source, 0),
        source,
    )


def observations(current, rows):
    result = dict((current.metadata or {}).get(OBSERVATIONS_KEY, {}))
    if result:
        if _corrected(current, current.value):
            result[MANUAL_SOURCE] = {"value": current.value, "valid_from": known_date(current, current.value)}
        return result
    for row in rows:
        result[row.source] = {
            "value": row.value,
            "valid_from": known_date(row, row.value),
        }
    return result


def history_date_for_value(field, value, country, datatype, dates):
    matches = []
    for (history_field, history_value), valid_from in dates.items():
        if history_field != field:
            continue
        if history_value == value:
            matches.append(valid_from)
        elif datatype.value_type == "str":
            history_value = reference_value(
                field,
                country,
                history_value,
                category_id=datatype.category_id,
            )
            if history_value == value:
                matches.append(valid_from)
    return max(matches, default=None)
