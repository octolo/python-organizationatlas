"""Temporal validity mixin for fact-like models (bitemporal: valid-time vs the
transaction-time already provided by OrganizationAtlasSourceBase)."""

from datetime import date

from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _

from ..partial_dates import UNDATED_PRECISIONS, DatePrecision, PartialDate, precision_limits

ORGANIZATIONATLAS_FIELDS_TEMPORAL = ["valid_from", "valid_from_precision", "valid_to", "valid_to_precision"]


# The other limit of each date, when the date is uncertain.
_INNER_LIMITS = {"valid_from": "valid_from_latest", "valid_to": "valid_to_earliest"}
_VALIDITY_FIELDS = frozenset(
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
        editable=False,
        verbose_name=_("Latest start"),
        help_text=_("Last possible day of an uncertain start"),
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
        editable=False,
        verbose_name=_("Earliest end"),
        help_text=_("First possible last day of an uncertain end"),
    )

    class Meta:
        abstract = True

    @classmethod
    def from_db(cls, db, field_names, values, **kwargs):
        instance = super().from_db(db, field_names, values, **kwargs)
        instance._remember_validity()
        return instance

    def refresh_from_db(self, *args, **kwargs):
        super().refresh_from_db(*args, **kwargs)
        self._remember_validity()

    @property
    def start(self) -> PartialDate:
        """When the validity starts, with its precision."""
        return self._partial_date("valid_from", missing=DatePrecision.UNKNOWN)

    @start.setter
    def start(self, value: PartialDate) -> None:
        self.valid_from, self.valid_from_latest = value.earliest, value.latest
        self.valid_from_precision = value.precision

    @property
    def end(self) -> PartialDate:
        """Last day of validity, with its precision."""
        return self._partial_date("valid_to", missing=DatePrecision.OPEN)

    @end.setter
    def end(self, value: PartialDate) -> None:
        self.valid_to, self.valid_to_earliest = value.latest, value.earliest
        self.valid_to_precision = value.precision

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

    def _remember_validity(self) -> None:
        # Deferred fields are absent from __dict__ and must not be loaded here.
        self._loaded_validity = {name: self.__dict__[name] for name in _VALIDITY_FIELDS if name in self.__dict__}

    def _normalize_validity(self, *, stated: bool = False) -> list[str]:
        """Make each date agree with its precision, and return the changed fields.

        ``stated`` means that a form submitted the precision along with the date.
        """
        changed = []
        for name in _INNER_LIMITS:
            changed += self._normalize_limit(name, stated)
        return changed

    def _normalize_limit(self, name: str, stated: bool) -> list[str]:
        inner_name, precision_name = _INNER_LIMITS[name], f"{name}_precision"
        names = (name, inner_name, precision_name)
        if any(field in self.get_deferred_fields() for field in names):
            return []
        before = tuple(_to_python(self, field) for field in names)
        outer, inner, precision = before
        loaded = getattr(self, "_loaded_validity", {})
        if precision and name in loaded and outer != loaded[name]:
            untouched = (inner, precision) == (loaded.get(inner_name), loaded.get(precision_name))
            if untouched and (not stated or precision in UNDATED_PRECISIONS):
                # Code that knows nothing of precisions gave an exact day.
                inner, precision = None, ""
        if not precision:
            inner = None
        elif precision in UNDATED_PRECISIONS:
            if outer is not None:
                raise ValidationError({precision_name: _("This precision cannot be used with a date.")})
            inner = None
        elif outer is None:
            raise ValidationError({name: _("This precision needs a date.")})
        elif precision != DatePrecision.APPROXIMATE:
            earliest, latest = precision_limits(outer, precision)
            outer, inner = (earliest, latest) if name == "valid_from" else (latest, earliest)
        elif inner is None or (inner < outer if name == "valid_from" else inner > outer):
            raise ValidationError({precision_name: _("An approximate date needs two limits in order.")})
        after = (outer, inner, precision)
        for field, value in zip(names, after):
            setattr(self, field, value)
        return [field for field, old, new in zip(names, before, after) if old != new]

    def save(self, *args, **kwargs):
        changed = self._normalize_validity()
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and not _VALIDITY_FIELDS.isdisjoint(update_fields):
            kwargs["update_fields"] = list(dict.fromkeys([*update_fields, *changed]))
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
        self._normalize_validity(stated=True)
        self._remember_validity()
        if self.valid_from and self.valid_to and self.valid_to < self.valid_from:
            raise ValidationError({"valid_to": _("'Valid to' cannot be earlier than 'Valid from'.")})
        self._validate_single_open_record()
