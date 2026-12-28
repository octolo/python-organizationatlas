"""Dates known only to the month, the year, or within limits."""

import calendar
import re
from dataclasses import dataclass
from datetime import date

from django.db import models
from django.utils.translation import gettext_lazy as _


class DatePrecision(models.TextChoices):
    DAY = "day", _("Day")
    MONTH = "month", _("Month")
    YEAR = "year", _("Year")
    DECADE = "decade", _("Decade")
    CENTURY = "century", _("Century")
    APPROXIMATE = "approximate", _("Approximate")
    OPEN = "open", _("No limit")
    UNKNOWN = "unknown", _("Unknown")


UNDATED_PRECISIONS = (DatePrecision.OPEN, DatePrecision.UNKNOWN)


def precision_limits(day: date, precision: str) -> tuple[date, date]:
    """Return the first and last day of the calendar unit containing a day."""
    if precision == DatePrecision.DAY:
        return day, day
    if precision == DatePrecision.MONTH:
        last = calendar.monthrange(day.year, day.month)[1]
        return day.replace(day=1), day.replace(day=last)
    if precision == DatePrecision.YEAR:
        first_year = last_year = day.year
    elif precision == DatePrecision.DECADE:
        # Year 0 does not exist, so the first decade has nine years.
        first_year = max(day.year - day.year % 10, 1)
        last_year = day.year - day.year % 10 + 9
    elif precision == DatePrecision.CENTURY:
        first_year = (day.year - 1) // 100 * 100 + 1
        last_year = min(first_year + 99, date.max.year)
    else:
        raise ValueError(f"Precision {precision!r} is not a calendar unit.")
    return date(first_year, 1, 1), date(last_year, 12, 31)


@dataclass(frozen=True)
class PartialDate:
    """A day known only to lie between two days, both included."""

    earliest: date | None
    latest: date | None
    precision: str

    def __post_init__(self) -> None:
        if self.precision not in DatePrecision.values:
            raise ValueError(f"Unknown date precision: {self.precision!r}")
        if self.precision in UNDATED_PRECISIONS:
            if self.earliest is not None or self.latest is not None:
                raise ValueError(f"Precision {self.precision!r} carries no date.")
            return
        if self.earliest is None or self.latest is None:
            raise ValueError(f"Precision {self.precision!r} needs both limits.")
        if self.earliest > self.latest:
            raise ValueError("The earliest day is after the latest day.")
        if self.precision != DatePrecision.APPROXIMATE:
            if (self.earliest, self.latest) != precision_limits(self.earliest, self.precision):
                raise ValueError(f"{self.earliest} to {self.latest} is not one {self.precision}.")

    def __str__(self) -> str:
        if self.precision in UNDATED_PRECISIONS:
            return str(DatePrecision(self.precision).label)
        assert self.earliest is not None
        length = {"day": 10, "month": 7, "year": 4}.get(self.precision)
        if length:
            return self.earliest.isoformat()[:length]
        return f"{self.earliest} ~ {self.latest}"

    @classmethod
    def of(cls, day: date, precision: str = DatePrecision.DAY) -> "PartialDate":
        """Return the calendar unit containing a day."""
        return cls(*precision_limits(day, precision), precision)

    @classmethod
    def between(cls, earliest: date, latest: date) -> "PartialDate":
        """Return an approximate date with explicit limits."""
        return cls(earliest, latest, DatePrecision.APPROXIMATE)

    @classmethod
    def open(cls) -> "PartialDate":
        """Return the absence of a limit: since always, or still valid."""
        return cls(None, None, DatePrecision.OPEN)

    @classmethod
    def unknown(cls) -> "PartialDate":
        """Return a limit that may exist but is not known."""
        return cls(None, None, DatePrecision.UNKNOWN)

    @classmethod
    def parse(cls, value: str) -> "PartialDate":
        """Read ``1919``, ``1919-05`` or ``1919-05-06``."""
        match = re.fullmatch(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?", value.strip())
        if match is None:
            raise ValueError(f"Invalid partial date: {value!r}")
        year, month, day = match.groups()
        precision = DatePrecision.DAY if day else DatePrecision.MONTH if month else DatePrecision.YEAR
        return cls.of(date(int(year), int(month or 1), int(day or 1)), precision)
