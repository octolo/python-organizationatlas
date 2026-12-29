"""Update stored records with what is new from a provider."""

from datetime import date

from django.db import models

IMPORTED = "imported"


def imported_metadata(values: dict, metadata: dict | None = None) -> dict:
    """Return metadata that remember the values a provider gave."""
    given = {field: _as_text(value) for field, value in values.items()}
    details = {_detail(key): _as_text(value) for key, value in (metadata or {}).items() if _is_simple(key, value)}
    return {**(metadata or {}), IMPORTED: {**given, **details}}


def imported_values(instance) -> dict:
    """Return the values that the provider last gave for a record, as text."""
    return (instance.metadata or {}).get(IMPORTED) or {}


def apply_fields(instance, values: dict) -> bool:
    """Apply the values of a provider.

    A value that only repeats the last import is not news: it does not undo a correction made since.
    A value that has changed at the provider is applied, whoever wrote the stored one.
    """
    values = dict(values)
    known = imported_values(instance)
    incoming = values.pop("metadata", {})
    corrected = {field for field in values if field in known and _as_text(getattr(instance, field)) != known[field]}
    # An empty precision given with a date is news too: the day is exact.
    news = {
        field
        for field, value in values.items()
        if _as_text(value) != known.get(field) and values[_main_field(field)] not in (None, "")
    }
    changed = []
    for field, value in values.items():
        main = _main_field(field)
        # A date goes along with its precision and its other limit.
        related = {name for name in values if _main_field(name) == main}
        if corrected & related and not news & related:
            continue
        if field not in known and values[main] in (None, ""):
            continue
        if getattr(instance, field) != value:
            setattr(instance, field, value)
            changed.append(field)
            if main != field or f"{field}_precision" in values:
                instance.state_precision(main)
    stored = instance.metadata or {}
    kept = {
        key: stored[key]
        for key, value in incoming.items()
        if _is_simple(key, value) and key in stored and _as_text(value) == known.get(_detail(key))
    }
    metadata = {**stored, **incoming, **kept, IMPORTED: imported_metadata(values, incoming)[IMPORTED]}
    if metadata != instance.metadata:
        instance.metadata = metadata
        changed.append("metadata")
    if not changed:
        return False
    instance.save(update_fields=[*changed, "updated_at"])
    return True


def _main_field(field: str) -> str:
    """Return the date that a precision or another limit belongs to."""
    for suffix in ("_precision", "_latest", "_earliest"):
        field = field.removesuffix(suffix)
    return field


def _detail(key: str) -> str:
    return f"metadata.{key}"


def _is_simple(key: str, value) -> bool:
    return key != IMPORTED and isinstance(value, (str, int, float, bool))


def _as_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, date):
        return value.isoformat()
    return str(value.pk if isinstance(value, models.Model) else value)
