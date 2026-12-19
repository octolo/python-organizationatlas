"""Shared constants and observation helpers for organization refresh."""

from datetime import date

from ..helpers import _as_date
from ..models.data import reference_value

DATE_KEY = "provider_valid_from"
DATE_VALUE_KEY = "provider_valid_value"
HEADQUARTERS_KEY = "provider_headquarters"
OBSERVATIONS_KEY = "provider_observations"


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
        return result
    for row in rows:
        metadata = row.metadata or {}
        valid_from = metadata.get(DATE_KEY) if metadata.get(DATE_VALUE_KEY) == row.value else None
        result[row.source] = {
            "value": row.value,
            "valid_from": valid_from,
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
