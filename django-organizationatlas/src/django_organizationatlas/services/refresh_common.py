"""Shared constants and observation helpers for organization refresh."""

from datetime import date

from ..helpers import _as_date
from ..models.data import reference_value

DATE_KEY = "provider_valid_from"
DATE_VALUE_KEY = "provider_valid_value"
HEADQUARTERS_KEY = "provider_headquarters"
OBSERVATIONS_KEY = "provider_observations"
MANUAL_SOURCE = "manual"


def known_date(row, value) -> str | None:
    """Return the date from which a stored value is known to be valid, whoever gave it.

    A refresh writes the day it noticed a value in ``valid_from``: that day is not used.
    """
    metadata = row.metadata or {}
    if metadata.get(DATE_KEY) and metadata.get(DATE_VALUE_KEY) == value:
        return metadata[DATE_KEY]
    refreshed = OBSERVATIONS_KEY in metadata or HEADQUARTERS_KEY in metadata
    if refreshed and not _corrected(row, value):
        return None
    return row.valid_from.isoformat() if row.valid_from else None


def _corrected(row, value) -> bool:
    """Whether a refreshed value was changed by hand since."""
    metadata = row.metadata or {}
    observation = metadata.get(OBSERVATIONS_KEY, {}).get(row.source)
    if observation:
        return observation.get("value") != value
    return DATE_VALUE_KEY in metadata and metadata[DATE_VALUE_KEY] != value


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
