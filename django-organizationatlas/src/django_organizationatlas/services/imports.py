"""Update stored records with what is new from a provider."""

from datetime import date

from django.db import models

IMPORTED = "imported"


def imported_metadata(values: dict, metadata: dict | None = None) -> dict:
    """Return metadata that remember the values a provider gave."""
    return {**(metadata or {}), IMPORTED: {field: _as_text(value) for field, value in values.items()}}


def imported_values(instance) -> dict:
    """Return the values that the provider last gave for a record, as text."""
    return (instance.metadata or {}).get(IMPORTED) or {}


def apply_fields(instance, values: dict) -> bool:
    """Apply the values of a provider.

    A value that only repeats the last import is not news: it does not undo a correction made since.
    A value that has changed at the provider is applied, whoever wrote the stored one.
    """
    values = dict(values)
    metadata = {**(instance.metadata or {}), **values.pop("metadata", {})}
    known = imported_values(instance)
    corrected = {field for field in values if field in known and _as_text(getattr(instance, field)) != known[field]}
    news = {field for field, value in values.items() if value not in (None, "") and _as_text(value) != known.get(field)}
    changed = []
    for field, value in values.items():
        # A date goes along with its precision.
        related = {field, f"{field}_precision", field.removesuffix("_precision")}
        if corrected & related and not news & related:
            continue
        if field not in known and value in (None, ""):
            continue
        if getattr(instance, field) != value:
            setattr(instance, field, value)
            changed.append(field)
    metadata = imported_metadata(values, metadata)
    if metadata != instance.metadata:
        instance.metadata = metadata
        changed.append("metadata")
    if not changed:
        return False
    instance.save(update_fields=[*changed, "updated_at"])
    return True


def _as_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, date):
        return value.isoformat()
    return str(value.pk if isinstance(value, models.Model) else value)
