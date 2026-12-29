"""Temporal validity mixin for fact-like models (bitemporal: valid-time vs the
transaction-time already provided by OrganizationAtlasSourceBase)."""

from datetime import date

from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _

from ..partial_dates import UNDATED_PRECISIONS, DatePrecision, PartialDate, precision_limits

ORGANIZATIONATLAS_FIELDS_TEMPORAL = [
    "valid_from",
    "valid_from_precision",
    "valid_from_latest",
    "valid_to",
    "valid_to_precision",
    "valid_to_earliest",
]
# Without the other limits, for the tables of the admin.
ORGANIZATIONATLAS_FIELDS_TEMPORAL_SHORT = ["valid_from", "valid_from_precision", "valid_to", "valid_to_precision"]

# The other limit of each date, when the date is uncertain.
_INNER_LIMITS = {"valid_from": "valid_from_latest", "valid_to": "valid_to_earliest"}
VALIDITY_FIELDS = frozenset(
    {
        *_INNER_LIMITS,
        *_INNER_LIMITS.values(),
        *(f"{name}_precision" for name in _INNER_LIMITS),
    }
)


def _to_python(record: models.Model, name: str):
    field = record._meta.get_field(name)
    assert isinstance(field, models.Field)
    return field.to_python(getattr(record, name))


def _limit_fields(name: str) -> tuple[str, str, str]:
    return name, _INNER_LIMITS[name], f"{name}_precision"


def complete_validity_fields(update_fields) -> list[str]:
    """Add to the fields to store those that go along with a date: its precision and its other limit."""
    fields = list(update_fields)
    for names in map(_limit_fields, _INNER_LIMITS):
        if not set(names).isdisjoint(fields):
            fields = list(dict.fromkeys([*fields, *names]))
    return fields


class TemporalValidityMixin(models.Model):
    """Adds a real-world validity period (depuis / jusqu'au) to a record.

    A record with ``valid_to = None`` is the *current* (open) version. History is
    kept by closing the old version (setting ``valid_to``) and inserting a new one.

    Concrete models may set ``temporal_key_fields`` to enforce "only one open
    record per logical key" — both at the DB level (declare a partial
    ``UniqueConstraint(... condition=Q(valid_to__isnull=True))``) and at the
    validation level via ``clean()``.

    ``valid_from`` and ``valid_to`` are the widest possible period. When a date is
    uncertain, its precision says so and ``valid_from_latest`` or
    ``valid_to_earliest`` holds the other limit. An empty precision keeps the
    plain meaning: an exact day, an unknown start or a record still current.
    """

    # Logical key used to enforce a single open (current) record. Empty = no check.
    temporal_key_fields: tuple[str, ...] = ()

    valid_from = models.DateField(
        null=True,
        blank=True,
        verbose_name=_("Valid from"),
        help_text=_("Date from which the information is valid (depuis)"),
    )
    valid_to = models.DateField(
        null=True,
        blank=True,
        verbose_name=_("Valid to"),
        help_text=_("Date until which the information was valid (jusqu'au, empty = still current)"),
    )

    valid_from_precision = models.CharField(
        max_length=20,
        choices=DatePrecision.choices,
        blank=True,
        default="",
        verbose_name=_("Start precision"),
        help_text=_("How precisely the start is known. Empty means an exact day."),
    )
    valid_from_latest = models.DateField(
        null=True,
        blank=True,
        verbose_name=_("Latest start"),
        help_text=_("Last possible day of an approximate start"),
    )
    valid_to_precision = models.CharField(
        max_length=20,
        choices=DatePrecision.choices,
        blank=True,
        default="",
        verbose_name=_("End precision"),
        help_text=_("How precisely the end is known. Empty means an exact day."),
    )
    valid_to_earliest = models.DateField(
        null=True,
        blank=True,
        verbose_name=_("Earliest end"),
        help_text=_("First possible last day of an approximate end"),
    )

    class Meta:
        abstract = True

    @classmethod
    def from_db(cls, db, field_names, values, **kwargs):
        instance = super().from_db(db, field_names, values, **kwargs)
        instance._remember_validity()
        return instance

    def refresh_from_db(self, using=None, fields=None, **kwargs):
        super().refresh_from_db(using, fields, **kwargs)
        self._remember_validity(fields)

    @property
    def start(self) -> PartialDate:
        """When the validity starts, with its precision."""
        return self._partial_date("valid_from", missing=DatePrecision.UNKNOWN)

    @start.setter
    def start(self, value: PartialDate) -> None:
        self.valid_from, self.valid_from_latest = value.earliest, value.latest
        self.valid_from_precision = value.precision
        self._stated_limits.add("valid_from")

    @property
    def end(self) -> PartialDate:
        """Last day of validity, with its precision."""
        return self._partial_date("valid_to", missing=DatePrecision.OPEN)

    @end.setter
    def end(self, value: PartialDate) -> None:
        self.valid_to, self.valid_to_earliest = value.latest, value.earliest
        self.valid_to_precision = value.precision
        self._stated_limits.add("valid_to")

    def _partial_date(self, name: str, *, missing: str) -> PartialDate:
        outer = getattr(self, name)
        inner = getattr(self, _INNER_LIMITS[name])
        precision = getattr(self, f"{name}_precision")
        if outer is None:
            return PartialDate(None, None, precision or missing)
        if not precision:
            return PartialDate.of(outer)
        earliest, latest = sorted((outer, inner or outer))
        return PartialDate(earliest, latest, precision)

    @property
    def _stated_limits(self) -> set[str]:
        """Dates given along with their precision since the record was loaded."""
        return self.__dict__.setdefault("_stated_limit_names", set())

    def state_precision(self, field: str) -> None:
        """Say that a date is given along with its precision."""
        self._stated_limits.add(field)

    def _remember_validity(self, fields=None) -> None:
        """Remember the stored dates, to notice code that changes a date without its precision."""
        loaded = self.__dict__.setdefault("_loaded_validity", {})
        names = VALIDITY_FIELDS if fields is None else VALIDITY_FIELDS.intersection(fields)
        loaded.update({name: self.__dict__[name] for name in names if name in self.__dict__})
        if fields is None:
            self._stated_limits.clear()

    def _state_submitted_limits(self) -> None:
        """A form submits each date along with its precision."""
        for name in _INNER_LIMITS:
            if self.__dict__.get(f"{name}_precision") not in UNDATED_PRECISIONS:
                self._stated_limits.add(name)

    def _normalize_validity(self) -> None:
        """Make each date agree with its precision."""
        for name in _INNER_LIMITS:
            self._normalize_limit(name)

    def _normalize_limit(self, name: str) -> None:
        names = _limit_fields(name)
        _name, inner_name, precision_name = names
        loaded = self.__dict__.get("_loaded_validity", {})
        if self._is_untouched(names, loaded):
            return
        outer, inner, precision = (_to_python(self, field) for field in names)
        if precision and name in loaded and outer != loaded[name] and name not in self._stated_limits:
            if (inner, precision) == (loaded.get(inner_name), loaded.get(precision_name)):
                # Code that knows nothing of precisions gave an exact day.
                inner, precision = None, ""
        outer, inner = self._agreed_limits(name, outer, inner, precision)
        for field, value in zip(names, (outer, inner, precision)):
            setattr(self, field, value)

    def _is_untouched(self, names, loaded: dict) -> bool:
        """Whether some of these fields are deferred, and none of the others has changed."""
        if not self.get_deferred_fields().intersection(names):
            return False
        present = [field for field in names if field in self.__dict__]
        return all(field in loaded and self.__dict__[field] == loaded[field] for field in present)

    @staticmethod
    def _agreed_limits(name: str, outer, inner, precision: str) -> tuple:
        """Return the two limits of a date as its precision wants them."""
        precision_name = f"{name}_precision"
        if not precision:
            return outer, None
        if precision in UNDATED_PRECISIONS:
            if outer is not None:
                raise ValidationError({precision_name: _("This precision cannot be used with a date.")})
            return None, None
        if outer is None:
            raise ValidationError({name: _("This precision needs a date.")})
        if precision != DatePrecision.APPROXIMATE:
            earliest, latest = precision_limits(outer, precision)
            return (earliest, latest) if name == "valid_from" else (latest, earliest)
        if inner is None or (inner < outer if name == "valid_from" else inner > outer):
            raise ValidationError({precision_name: _("An approximate date needs two limits in order.")})
        return outer, inner

    def save(self, *args, **kwargs):
        self._normalize_validity()
        update_fields = kwargs.get("update_fields")
        if update_fields is not None:
            kwargs["update_fields"] = complete_validity_fields(update_fields)
        super().save(*args, **kwargs)
        self._remember_validity()

    @property
    def is_current(self) -> bool:
        return self.valid_to is None or self.valid_to >= date.today()

    def _temporal_key(self) -> dict:
        key = {}
        for name in self.temporal_key_fields:
            attname = f"{name}_id" if hasattr(self, f"{name}_id") else name
            key[attname] = getattr(self, attname)
        return key

    def _validate_single_open_record(self):
        if self.valid_to is not None or not self.temporal_key_fields:
            return
        qs = type(self)._base_manager.filter(valid_to__isnull=True, **self._temporal_key())
        if self.pk:
            qs = qs.exclude(pk=self.pk)
        if qs.exists():
            raise ValidationError(
                _(
                    "An open record already exists for this key. Close it "
                    "(set 'Valid to') before inserting a new version."
                )
            )

    def clean(self):
        super().clean()
        self._state_submitted_limits()
        self._normalize_validity()
        if self.valid_from and self.valid_to and self.valid_to < self.valid_from:
            raise ValidationError({"valid_to": _("'Valid to' cannot be earlier than 'Valid from'.")})
        self._validate_single_open_record()
