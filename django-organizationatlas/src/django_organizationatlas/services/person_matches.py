"""Link the records of one person without confusing namesakes.

Only an identifier shared in a register links two records by itself. A shared
name is never enough: with a birth date or an organization in common, it gives
a suggestion to review.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from ..models import (
    OrganizationAtlasPerson,
    OrganizationAtlasPersonCode,
    OrganizationAtlasPersonMatch,
    OrganizationAtlasPersonRole,
)
from ..partial_dates import DatePrecision, PartialDate

Status = OrganizationAtlasPersonMatch.Status
_SOURCE = "organizationatlas"
_PRECISE = {DatePrecision.DAY, DatePrecision.MONTH}


def add_person_code(person, scheme: str, code: str, *, source: str, country_code: str = "") -> None:
    """Store an identifier given by a register, and link the records that share it."""
    row = OrganizationAtlasPersonCode(person=person, scheme=scheme, code=code)
    row.clean()
    if not row.scheme or not row.code:
        return
    with transaction.atomic():
        person.codes.get_or_create(
            scheme=row.scheme,
            code=row.code,
            defaults={"source": source, "country_code": country_code},
        )
        match_person(person)


def match_person(person) -> list[OrganizationAtlasPersonMatch]:
    """Link or suggest the other records of a person, and return the new matches."""
    _drop_excluded_suggestions(person)
    created = []
    for other, reasons in _candidates(person):
        first, second = sorted((person, other), key=lambda item: item.pk)
        match, is_new = OrganizationAtlasPersonMatch.objects.get_or_create(
            first=first,
            second=second,
            defaults={"reasons": reasons, "source": _SOURCE},
        )
        if is_new:
            created.append(match)
        if "code" in reasons and match.status == Status.SUGGESTED and not contradictions(person, other):
            match.reasons = reasons
            try:
                match.confirm()
            except ValidationError:
                # A rejected match between their other records wins: leave it to review.
                match.status = Status.SUGGESTED
    return created


def contradictions(person, other) -> list[str]:
    """Return what proves that two records are different persons.

    A missing or less precise value proves nothing. Birth places are not compared:
    the same town is written in too many ways.
    """
    found = []
    if person.person_kind != other.person_kind:
        found.append("person_kind")
    if _exclude_each_other(person.birth, other.birth):
        found.append("birth_date")
    if _exclude_each_other(person.death, other.death):
        found.append("death_date")
    return found


def _drop_excluded_suggestions(person) -> None:
    """Remove the unanswered suggestions that newer facts rule out."""
    codes = list(person.codes.values_list("scheme", "code"))
    suggestions = OrganizationAtlasPersonMatch.objects.filter(
        Q(first=person) | Q(second=person), status=Status.SUGGESTED, source=_SOURCE
    ).select_related("first", "second")
    for match in suggestions:
        other = match.second if match.first_id == person.pk else match.first
        if "code" not in match.reasons and (contradictions(person, other) or _other_code(codes, other)):
            match.delete()


def _candidates(person):
    codes = list(person.codes.values_list("scheme", "code"))
    linked = set(person.records().values_list("pk", flat=True))
    same_code = set()
    for scheme, code in codes:
        same_code.update(
            OrganizationAtlasPersonCode.objects.filter(scheme=scheme, code=code).values_list("person_id", flat=True)
        )
    for other in OrganizationAtlasPerson.objects.filter(pk__in=same_code - linked).order_by("pk"):
        yield other, ["code", *_common_points(person, other)]
    if person.person_kind != "natural":
        return
    same_name = Q(usual_name__iexact=person.full_name)
    if person.first_name and person.last_name:
        same_name |= Q(first_name__iexact=person.first_name, last_name__iexact=person.last_name)
    namesakes = OrganizationAtlasPerson.objects.filter(same_name, person_kind="natural").exclude(
        pk__in=linked | same_code
    )
    for other in namesakes.order_by("pk"):
        if contradictions(person, other) or _other_code(codes, other):
            continue
        reasons = _common_points(person, other)
        if "birth_date" in reasons or "organization" in reasons:
            yield other, ["name", *reasons]


def _common_points(person, other) -> list[str]:
    reasons = []
    if {person.birth.precision, other.birth.precision} <= _PRECISE and not _exclude_each_other(
        person.birth, other.birth
    ):
        reasons.append("birth_date")
    if person.birth_place and person.birth_place.casefold() == other.birth_place.casefold():
        reasons.append("birth_place")
    organizations = OrganizationAtlasPersonRole.objects.filter(person=person).values("organization")
    if OrganizationAtlasPersonRole.objects.filter(person=other, organization__in=organizations).exists():
        reasons.append("organization")
    return reasons


def _other_code(codes, other) -> bool:
    """Whether the same register gives the two records different identifiers."""
    schemes = {scheme for scheme, _code in codes}
    return other.codes.filter(scheme__in=schemes).exists()


def _exclude_each_other(date: PartialDate, other: PartialDate) -> bool:
    if date.earliest is None or date.latest is None or other.earliest is None or other.latest is None:
        return False
    return date.latest < other.earliest or other.latest < date.earliest
