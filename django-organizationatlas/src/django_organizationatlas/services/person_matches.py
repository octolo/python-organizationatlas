"""Link the records of one person without confusing namesakes.

A shared name is never enough: with a birth date or an organization in common,
it gives a suggestion to review.
"""

from django.db.models import Q

from ..models import (
    OrganizationAtlasPartyRole,
    OrganizationAtlasPerson,
    OrganizationAtlasPersonData,
    OrganizationAtlasPersonMatch,
)
from ..models.person import BIRTH_PLACE_DATA_TYPE
from ..partial_dates import DatePrecision, PartialDate
from .matches import RecordMatcher

_PRECISE = {DatePrecision.DAY, DatePrecision.MONTH}


def birth_place(person) -> str:
    row = person.data.active().filter(data_type__data_type=BIRTH_PLACE_DATA_TYPE).order_by("-pk").first()
    return row.value.strip() if row else ""


def match_role_holders(roles) -> None:
    """Look for the other records of the people whose roles have changed."""
    for person in {role.party for role in roles if isinstance(role.party, OrganizationAtlasPerson)}:
        match_person(person)


def _exclude_each_other(date: PartialDate, other: PartialDate) -> bool:
    if date.earliest is None or date.latest is None or other.earliest is None or other.latest is None:
        return False
    return date.latest < other.earliest or other.latest < date.earliest


class PersonMatcher(RecordMatcher):
    match_model = OrganizationAtlasPersonMatch
    data_model = OrganizationAtlasPersonData
    data_relation = "data"

    def contradictions(self, person, other) -> list[str]:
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

    def common_points(self, person, other) -> list[str]:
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

    def suggestions(self, person, codes, excluded):
        if person.person_kind != "natural":
            return
        same_name = Q(usual_name__iexact=person.full_name)
        words = person.full_name.split()
        for count in range(1, len(words)):
            same_name |= Q(first_name__iexact=" ".join(words[:count]), last_name__iexact=" ".join(words[count:]))
        if person.first_name and person.last_name:
            same_name |= Q(first_name__iexact=person.first_name, last_name__iexact=person.last_name)
        namesakes = OrganizationAtlasPerson.objects.filter(same_name, person_kind="natural").exclude(pk__in=excluded)
        for other in namesakes.order_by("pk"):
            if self.contradictions(person, other) or self.has_other_code(codes, other):
                continue
            reasons = self.common_points(person, other)
            if "birth_date" in reasons or "organization" in reasons:
                yield other, ["name", *reasons]


_matcher = PersonMatcher()
add_person_code = _matcher.add_code
person_codes = _matcher.codes
match_person = _matcher.match
contradictions = _matcher.contradictions
