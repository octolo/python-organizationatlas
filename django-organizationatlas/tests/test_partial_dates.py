from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from django_organizationatlas.models import (
    OrganizationAtlasData,
    OrganizationAtlasDataType,
    OrganizationAtlasOrganization,
)
from django_organizationatlas.partial_dates import DatePrecision, PartialDate
from django_organizationatlas.validity import certainly_valid_on, possibly_valid_on


@pytest.fixture
def record(db):
    organization = OrganizationAtlasOrganization.objects.create(
        denomination="Danone", code="552032534", country_code="FR", source="insee"
    )
    data_type = OrganizationAtlasDataType.objects.create(data_type="former_name")

    def create(start=None, end=None, **values):
        row = OrganizationAtlasData(
            organization=organization, data_type=data_type, value="BSN", source="wikidata", **values
        )
        if start is not None:
            row.start = start
        if end is not None:
            row.end = end
        row.save()
        return OrganizationAtlasData.objects.get(pk=row.pk)

    return create


@pytest.mark.parametrize(
    ("text", "earliest", "latest", "precision"),
    [
        ("1919", date(1919, 1, 1), date(1919, 12, 31), "year"),
        ("1920-02", date(1920, 2, 1), date(1920, 2, 29), "month"),
        ("1919-05-06", date(1919, 5, 6), date(1919, 5, 6), "day"),
    ],
)
def test_parse_keeps_the_precision_of_the_text(text, earliest, latest, precision):
    value = PartialDate.parse(text)
    assert (value.earliest, value.latest, value.precision) == (earliest, latest, precision)
    assert str(value) == text


@pytest.mark.parametrize("text", ["", "19", "1919-13", "1919-02-30", "05/1919"])
def test_parse_refuses_anything_else(text):
    with pytest.raises(ValueError):
        PartialDate.parse(text)


def test_decade_and_century_limits():
    assert PartialDate.of(date(1987, 3, 1), "decade").latest == date(1989, 12, 31)
    assert PartialDate.of(date(1900, 3, 1), "century").earliest == date(1801, 1, 1)
    assert PartialDate.of(date(5, 1, 1), "decade").earliest == date(1, 1, 1)
    assert PartialDate.of(date(9950, 1, 1), "century").latest == date(9999, 12, 31) == date.max


def test_limits_must_match_the_precision():
    with pytest.raises(ValueError):
        PartialDate(date(1919, 2, 1), date(1919, 12, 31), "year")
    with pytest.raises(ValueError):
        PartialDate.between(date(1920, 1, 1), date(1919, 1, 1))
    with pytest.raises(ValueError):
        PartialDate(date(1919, 1, 1), None, "unknown")


def test_an_uncertain_period_is_stored_with_its_widest_limits(record):
    row = record(PartialDate.parse("1919"), PartialDate.parse("1967-04"))
    assert (row.valid_from, row.valid_from_latest) == (date(1919, 1, 1), date(1919, 12, 31))
    assert (row.valid_to_earliest, row.valid_to) == (date(1967, 4, 1), date(1967, 4, 30))
    assert (str(row.start), str(row.end)) == ("1919", "1967-04")


def test_records_without_precision_keep_their_meaning(record):
    row = record(valid_from=date(2020, 5, 1))
    assert row.start == PartialDate.of(date(2020, 5, 1))
    assert row.end == PartialDate.open()
    assert (row.valid_from_precision, row.valid_from_latest) == ("", None)
    assert record(valid_to=date(2019, 1, 1)).start == PartialDate.unknown()


def test_certain_and_possible_days(record):
    row = record(PartialDate.parse("1919"), PartialDate.parse("1967"))
    rows = OrganizationAtlasData.objects.filter(pk=row.pk)
    for day, possible, certain in [
        (date(1918, 12, 31), False, False),
        (date(1919, 6, 1), True, False),
        (date(1919, 12, 31), True, True),
        (date(1967, 1, 1), True, True),
        (date(1967, 6, 1), True, False),
        (date(1968, 1, 1), False, False),
    ]:
        assert rows.filter(possibly_valid_on(day)).exists() is possible, day
        assert rows.filter(certainly_valid_on(day)).exists() is certain, day


@pytest.mark.parametrize(
    ("start", "end", "certain"),
    [
        (PartialDate.open(), PartialDate.open(), True),
        (PartialDate.unknown(), PartialDate.open(), False),
        (PartialDate.open(), PartialDate.unknown(), False),
        (None, None, False),
    ],
)
def test_open_is_certain_and_unknown_is_not(record, start, end, certain):
    row = record(start, end)
    rows = OrganizationAtlasData.objects.filter(pk=row.pk)
    assert rows.filter(possibly_valid_on(date(1900, 1, 1))).exists()
    assert rows.filter(certainly_valid_on(date(1900, 1, 1))).exists() is certain


@pytest.mark.parametrize(
    "start", [PartialDate.parse("1919"), PartialDate.between(date(1918, 1, 1), date(1920, 1, 1)), PartialDate.open()]
)
def test_code_that_only_writes_the_date_gives_an_exact_day(record, start):
    row = record(start)
    row.valid_from = date(1919, 5, 6)
    row.save(update_fields=["valid_from"])
    row.refresh_from_db()
    assert row.start == PartialDate.of(date(1919, 5, 6))
    assert (row.valid_from_precision, row.valid_from_latest) == ("", None)


def test_a_form_keeps_the_precision_it_submits(record):
    row = record(PartialDate.parse("1919"))
    row.valid_from = date(1920, 3, 1)
    row.full_clean()
    row.save()
    row.refresh_from_db()
    assert str(row.start) == "1920"


def test_saving_unrelated_fields_keeps_the_period(record):
    row = record(PartialDate.between(date(1918, 1, 1), date(1920, 1, 1)))
    row.value = "Boussois"
    row.save()
    row = OrganizationAtlasData.objects.defer("valid_from").get(pk=row.pk)
    row.value = "Gervais"
    row.save(update_fields=["value"])
    row = OrganizationAtlasData.objects.get(pk=row.pk)
    assert row.start == PartialDate.between(date(1918, 1, 1), date(1920, 1, 1))


@pytest.mark.parametrize(
    "values",
    [
        {"valid_from_precision": DatePrecision.YEAR},
        {"valid_from": date(1919, 1, 1), "valid_from_precision": DatePrecision.UNKNOWN},
        {"valid_from": date(1919, 1, 1), "valid_from_precision": DatePrecision.APPROXIMATE},
    ],
)
def test_a_precision_that_contradicts_its_date_is_refused(record, values):
    with pytest.raises(ValidationError):
        record(**values)


def test_dates_given_as_text_are_accepted(record):
    assert str(record(valid_from="1919-05-06", valid_from_precision="year").start) == "1919"


def test_closing_a_record_works_whatever_its_start(record):
    row = record(PartialDate.parse("1919"), PartialDate.open())
    row.valid_to = timezone.localdate()
    row.save(update_fields=["valid_to", "updated_at"])
    row.refresh_from_db()
    assert row.end == PartialDate.of(timezone.localdate())
    assert str(row.start) == "1919"


@pytest.mark.parametrize("deferred", [(), ("valid_from_precision", "valid_from_latest")])
def test_a_date_is_stored_with_its_precision_whatever_the_fields_saved(record, deferred):
    row = record(PartialDate.parse("1919"))
    row = OrganizationAtlasData.objects.defer(*deferred).get(pk=row.pk)
    row.valid_from = date(1921, 5, 6)
    row.save(update_fields=["valid_from"])
    assert OrganizationAtlasData.objects.get(pk=row.pk).start == PartialDate.of(date(1921, 5, 6))
    row.start = PartialDate.parse("1922")
    row.save(update_fields=["valid_from"])
    assert str(OrganizationAtlasData.objects.get(pk=row.pk).start) == "1922"


def test_one_limit_of_a_range_can_change(record):
    row = record(PartialDate.between(date(1910, 1, 1), date(1920, 1, 1)))
    row = OrganizationAtlasData.objects.get(pk=row.pk)
    row.start = PartialDate.between(date(1911, 1, 1), date(1920, 1, 1))
    row.save()
    row.refresh_from_db()
    assert row.start == PartialDate.between(date(1911, 1, 1), date(1920, 1, 1))
