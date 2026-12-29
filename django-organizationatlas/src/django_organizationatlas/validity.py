"""Filters on the validity period of temporal records."""

from datetime import date

from django.db.models import Q

from .partial_dates import DatePrecision


def possibly_valid_on(day: date) -> Q:
    """Match the records that may be valid on a day, uncertain dates included."""
    return (Q(valid_from__isnull=True) | Q(valid_from__lte=day)) & (Q(valid_to__isnull=True) | Q(valid_to__gte=day))


def certainly_valid_on(day: date) -> Q:
    """Match the records valid on a day whatever their exact limits turn out to be.

    A record without a start date is certain only if its precision is ``open``.
    """
    started = (
        Q(valid_from_precision=DatePrecision.OPEN)
        | Q(valid_from_latest__lte=day)
        | Q(valid_from_latest__isnull=True, valid_from__lte=day)
    )
    not_ended = (
        (Q(valid_to__isnull=True) & ~Q(valid_to_precision=DatePrecision.UNKNOWN))
        | Q(valid_to_earliest__gte=day)
        | Q(valid_to_earliest__isnull=True, valid_to__gte=day)
    )
    return started & not_ended
