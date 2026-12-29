"""Ownership interest and beneficial-owner calculation.

Walks open shareholder relations. A natural person's interest is the direct
holding plus every indirect chain. A chain is the product of the percentages
along it, and chains are added together (Regulation (EU) 2024/1624, Article 52).
A grouping, such as an indivision, contributes through its open member roles
and each member's share of the grouping. Representatives are not owners.

Control by other means (voting pacts, the power to appoint directors) is not
inferred: those facts have no percentage to multiply. French CMF R.561-1 still
flags a person only strictly above 25 percent; pass ``inclusive=False`` for
that comparison. The default follows the EU rule: 25 percent or more.
"""

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_EVEN

from django.contrib.contenttypes.models import ContentType

from ..category_names import category_name
from ..models.grouping import OrganizationAtlasGrouping
from ..models.organization import OrganizationAtlasOrganization
from ..models.party_role import OrganizationAtlasPartyRole
from ..models.person import OrganizationAtlasPerson
from ..models.stakeholder import OrganizationAtlasStakeholderRelation
from ..reference_codes import normalize_reference_code

BENEFICIAL_OWNER_THRESHOLD = Decimal("25")
_SHAREHOLDER_CODE = normalize_reference_code("shareholder")
_MEMBER_CODE = normalize_reference_code("member")
_STAKEHOLDER_CATEGORY = category_name("stakeholder_relation")
_PARTY_ROLE_CATEGORY = category_name("party_role")
_QUANTUM = Decimal("0.0001")


@dataclass(frozen=True)
class OwnershipShare:
    """Aggregated ownership of one natural person in one organization."""

    person: OrganizationAtlasPerson
    percentage: Decimal
    direct_percentage: Decimal
    indirect_percentage: Decimal


class _Accum:
    __slots__ = ("total", "direct")

    def __init__(self):
        self.total = Decimal(0)
        self.direct = Decimal(0)


def ownership_interests(organization) -> list[OwnershipShare]:
    """Return each natural person who holds ``organization``, direct or through companies."""
    totals = _accumulate_organization(organization.pk, set(), {})
    if not totals:
        return []
    people = OrganizationAtlasPerson.objects.in_bulk(totals)
    shares = []
    for person_id, accum in totals.items():
        person = people.get(person_id)
        if person is None:
            continue
        total = _quantize(accum.total)
        direct = _quantize(accum.direct)
        shares.append(
            OwnershipShare(
                person=person,
                percentage=total,
                direct_percentage=direct,
                indirect_percentage=total - direct,
            )
        )
    shares.sort(key=lambda share: (-share.percentage, share.person.pk))
    return shares


def beneficial_owners(
    organization,
    *,
    threshold=BENEFICIAL_OWNER_THRESHOLD,
    inclusive=True,
) -> list[OwnershipShare]:
    """Return natural persons whose aggregated ownership reaches ``threshold``."""
    threshold = Decimal(threshold)
    return [share for share in ownership_interests(organization) if _reaches(share.percentage, threshold, inclusive)]


def _accumulate_organization(organization_id, stack, memo):
    key = ("organization", organization_id)
    if key in memo:
        return memo[key]
    if key in stack or organization_id is None:
        return {}
    stack.add(key)
    relations = _without_repeated_reports(_open_shareholder_relations(organization_id), "stakeholder")
    derived = _derived_percentages(relations)
    totals = {}
    for relation in relations:
        weight = _usable_percentage(relation.percentage)
        if weight is None:
            weight = derived.get(relation.pk)
        if not weight:
            continue
        _apply_holder(totals, relation.stakeholder, weight, stack, memo, direct=True)
    stack.remove(key)
    memo[key] = totals
    return totals


def _accumulate_grouping(grouping_id, stack, memo):
    key = ("grouping", grouping_id)
    if key in memo:
        return memo[key]
    if key in stack or grouping_id is None:
        return {}
    stack.add(key)
    totals = {}
    for role in _without_repeated_reports(_open_member_roles(grouping_id), "party"):
        weight = _usable_percentage(role.percentage)
        if not weight:
            continue
        _apply_holder(totals, role.party, weight, stack, memo, direct=False)
    stack.remove(key)
    memo[key] = totals
    return totals


def _apply_holder(totals, holder, weight, stack, memo, *, direct):
    if isinstance(holder, OrganizationAtlasPerson):
        _add(totals, holder.same_as_id or holder.pk, weight, direct=direct)
        return
    if isinstance(holder, OrganizationAtlasOrganization):
        upstream = _accumulate_organization(holder.pk, stack, memo)
    elif isinstance(holder, OrganizationAtlasGrouping):
        upstream = _accumulate_grouping(holder.pk, stack, memo)
    else:
        return
    for person_id, accum in upstream.items():
        _add(totals, person_id, accum.total * weight / Decimal(100), direct=False)


def _without_repeated_reports(holdings, holder_name: str) -> list:
    """Keep one record of each person: its other records report the same holding from another source."""
    holdings = list(holdings)
    reports: dict[int, dict[int, list]] = {}
    for holding in holdings:
        holder = getattr(holding, holder_name)
        if isinstance(holder, OrganizationAtlasPerson):
            records = reports.setdefault(holder.same_as_id or holder.pk, {})
            records.setdefault(holder.pk, []).append(holding)
    repeated: set[int] = set()
    for records in reports.values():
        kept = max(records, key=lambda pk: (_reported_size(records[pk]), -pk))
        repeated.update(holding.pk for pk, rows in records.items() if pk != kept for holding in rows)
    return [holding for holding in holdings if holding.pk not in repeated]


def _reported_size(holdings) -> tuple:
    percentage = sum((_usable_percentage(row.percentage) or Decimal(0) for row in holdings), Decimal(0))
    return percentage, sum((getattr(row, "shares_count", None) or Decimal(0) for row in holdings), Decimal(0))


def _open_member_roles(grouping_id):
    return OrganizationAtlasPartyRole.objects.filter(
        subject_content_type=ContentType.objects.get_for_model(OrganizationAtlasGrouping),
        subject_object_id=grouping_id,
        valid_to__isnull=True,
        role__code=_MEMBER_CODE,
        role__category__name=_PARTY_ROLE_CATEGORY,
    ).select_related("party_content_type", "role")


def _open_shareholder_relations(organization_id):
    return OrganizationAtlasStakeholderRelation.objects.filter(
        to_organization_id=organization_id,
        valid_to__isnull=True,
        relation_type__code=_SHAREHOLDER_CODE,
        relation_type__category__name=_STAKEHOLDER_CATEGORY,
    ).select_related("content_type", "relation_type")


def _derived_percentages(relations):
    """Fill percentages from share counts only when no relation states a percentage."""
    if any(relation.percentage is not None for relation in relations):
        return {}
    if any(relation.shares_count is None or relation.shares_count < 0 for relation in relations):
        return {}
    total = sum((relation.shares_count for relation in relations), Decimal(0))
    if total <= 0:
        return {}
    return {relation.pk: relation.shares_count * Decimal(100) / total for relation in relations}


def _usable_percentage(value):
    if value is None or value < 0 or value > 100:
        return None
    return value


def _add(totals, person_id, weight, *, direct):
    accum = totals.get(person_id)
    if accum is None:
        accum = _Accum()
        totals[person_id] = accum
    accum.total += weight
    if direct:
        accum.direct += weight


def _quantize(value):
    return value.quantize(_QUANTUM, rounding=ROUND_HALF_EVEN)


def _reaches(percentage, threshold, inclusive):
    if inclusive:
        return percentage >= threshold
    return percentage > threshold
