"""Link the records of one person without confusing namesakes.

Only an identifier shared in a register links two records by itself. A shared
name is never enough: with a birth date or an organization in common, it gives
a suggestion to review.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from ..models import (
    OrganizationAtlasDataType,
    OrganizationAtlasPartyRole,
    OrganizationAtlasPerson,
    OrganizationAtlasPersonData,
    OrganizationAtlasPersonMatch,
    OrganizationAtlasReferenceCategory,
)
from ..models.person import BIRTH_PLACE_DATA_TYPE
from ..models.person_match import connected_persons, link_persons, lock_matches
from ..managers.data import normalize_code
from ..managers.reference import IDENTIFIER_CATEGORY
from ..partial_dates import DatePrecision, PartialDate
from ..validity import possibly_valid_on

Status = OrganizationAtlasPersonMatch.Status
_SOURCE = "organizationatlas"
_PRECISE = {DatePrecision.DAY, DatePrecision.MONTH}


def add_person_code(person, scheme: str, code: str, *, source: str, country_code: str = "") -> None:
    """Store an identifier given by a register, and link the records that share it."""
    scheme, code = scheme.strip().lower(), normalize_code(code)
    if not scheme or not code:
        return
    with transaction.atomic():
        if (scheme, code) not in person_codes(person):
            category = OrganizationAtlasReferenceCategory.for_name(IDENTIFIER_CATEGORY, "")
            OrganizationAtlasPersonData.objects.create(
                owner=person,
                data_type=OrganizationAtlasDataType.for_key(scheme, category=category),
                value=code,
                source=source,
                country_code=country_code,
            )
        match_person(person)


def person_codes(person) -> set[tuple[str, str]]:
    """Codes that registers give to a person: its own one, and its data of the Identifier category."""
    rows = person.data.active().filter(
        possibly_valid_on(timezone.localdate()), data_type__category__name=IDENTIFIER_CATEGORY
    )
    codes = {
        (scheme.lower(), normalize_code(code)) for scheme, code in rows.values_list("data_type__data_type", "value")
    }
    if person.source and person.code:
        codes.add((person.source.lower(), person.code))
    return codes


def birth_place(person) -> str:
    row = person.data.active().filter(data_type__data_type=BIRTH_PLACE_DATA_TYPE).order_by("-pk").first()
    return row.value.strip() if row else ""


def match_person(person) -> list[OrganizationAtlasPersonMatch]:
    """Link or suggest the other records of a person, and return the new matches."""
    _review_contradicted_links(person)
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
        if "code" in reasons and match.status == Status.SUGGESTED:
            _confirm_automatically(match, reasons)
    return created


def match_role_holders(roles) -> None:
    """Look for the other records of the people whose roles have changed."""
    for person in {role.party for role in roles if isinstance(role.party, OrganizationAtlasPerson)}:
        match_person(person)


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


def _confirm_automatically(match, reasons=None) -> None:
    """Link two records that share an identifier, unless something excludes it or a person answered."""
    with transaction.atomic():
        lock_matches()
        match.refresh_from_db()
        if match.status != Status.SUGGESTED or _contradicted(match.first, match.second):
            return
        match.reasons = reasons or match.reasons
        try:
            match.confirm(automatic=True)
        except ValidationError:
            # A rejected match between their other records wins: leave it to review.
            pass


def _contradicted(person, other) -> bool:
    """Whether two records, or the records already linked to them, exclude each other."""
    others = [(item, person_codes(item)) for item in _linked_records(other)]
    return any(
        contradictions(record, item) or _exclusive_codes(codes, item_codes)
        for record, codes in ((record, person_codes(record)) for record in _linked_records(person))
        for item, item_codes in others
    )


def _exclusive_codes(codes, others) -> bool:
    """Whether a register gives only different identifiers to two records."""
    shared = {scheme for scheme, _code in codes} & {scheme for scheme, _code in others}
    return any(not {item for item in codes & others if item[0] == scheme} for scheme in shared)


def _linked_records(person) -> list[OrganizationAtlasPerson]:
    return list(OrganizationAtlasPerson.objects.filter(pk__in=connected_persons([person.pk])))


def _review_contradicted_links(person) -> None:
    """Send back to review the automatic links that newer facts about a person rule out."""
    codes = person_codes(person)
    group = _linked_records(person)
    if not any(contradictions(person, other) or _exclusive_codes(codes, person_codes(other)) for other in group):
        return
    with transaction.atomic():
        lock_matches()
        ids = [record.pk for record in group]
        reopened = list(
            OrganizationAtlasPersonMatch.objects.filter(
                first__in=ids, second__in=ids, status=Status.CONFIRMED, automatic=True
            ).order_by("pk")
        )
        for match in reopened:
            match.reopen()
        link_persons(ids)
        for match in reopened:
            _confirm_automatically(match)
    person.refresh_from_db(fields=["same_as"])


def _drop_excluded_suggestions(person) -> None:
    """Remove the unanswered suggestions that newer facts rule out."""
    codes = person_codes(person)
    suggestions = OrganizationAtlasPersonMatch.objects.filter(
        Q(first=person) | Q(second=person), status=Status.SUGGESTED, source=_SOURCE
    ).select_related("first", "second")
    for match in suggestions:
        other = match.second if match.first_id == person.pk else match.first
        if "code" not in match.reasons and (contradictions(person, other) or _other_code(codes, other)):
            match.delete()


def _candidates(person):
    codes = person_codes(person)
    linked = set(person.records().values_list("pk", flat=True))
    same_code = set()
    for scheme, code in codes:
        same_code.update(OrganizationAtlasPerson.objects.with_code(scheme, code).values_list("pk", flat=True))
    for other in OrganizationAtlasPerson.objects.filter(pk__in=same_code - linked).order_by("pk"):
        yield other, ["code", *_common_points(person, other)]
    if person.person_kind != "natural":
        return
    same_name = Q(usual_name__iexact=person.full_name)
    words = person.full_name.split()
    for count in range(1, len(words)):
        same_name |= Q(first_name__iexact=" ".join(words[:count]), last_name__iexact=" ".join(words[count:]))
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
    place = birth_place(person)
    if place and place.casefold() == birth_place(other).casefold():
        reasons.append("birth_place")
    roles = OrganizationAtlasPartyRole.objects.of_people()
    organizations = roles.filter(party_object_id=person.pk).values("subject_object_id")
    if roles.filter(party_object_id=other.pk, subject_object_id__in=organizations).exists():
        reasons.append("organization")
    return reasons


def _other_code(codes, other) -> bool:
    """Whether the same register gives the two records different identifiers."""
    schemes = {scheme for scheme, _code in codes}
    return any(scheme in schemes for scheme, _code in person_codes(other))


def _exclude_each_other(date: PartialDate, other: PartialDate) -> bool:
    if date.earliest is None or date.latest is None or other.earliest is None or other.latest is None:
        return False
    return date.latest < other.earliest or other.latest < date.earliest
