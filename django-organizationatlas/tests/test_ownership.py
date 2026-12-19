from datetime import date
from decimal import Decimal

import pytest
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError

from django_organizationatlas.models import (
    OrganizationAtlasOrganization,
    OrganizationAtlasPerson,
    OrganizationAtlasReference,
    OrganizationAtlasReferenceCategory,
    OrganizationAtlasStakeholderRelation,
)
from django_organizationatlas.services.ownership import beneficial_owners, ownership_interests


def _organization(name, code):
    return OrganizationAtlasOrganization.objects.create(
        denomination=name,
        code=code,
        source="insee",
        country_code="FR",
    )


def _person(organization, first_name):
    return OrganizationAtlasPerson.objects.create(
        organization=organization,
        officer_or_owner="owner",
        first_name=first_name,
        last_name="Martin",
    )


def _relation_types():
    category = OrganizationAtlasReferenceCategory.objects.create(
        name="Stakeholder relation",
        country_code="XG",
    )
    shareholder = OrganizationAtlasReference.objects.create(
        category=category,
        code="shareholder",
        priority=10,
    )
    director = OrganizationAtlasReference.objects.create(
        category=category,
        code="director",
        priority=8,
    )
    return shareholder, director


def _hold(holder, organization, relation_type, **fields):
    return OrganizationAtlasStakeholderRelation.objects.create(
        content_type=ContentType.objects.get_for_model(holder),
        object_id=holder.pk,
        to_organization=organization,
        relation_type=relation_type,
        **fields,
    )


def _percentages(organization):
    return {share.person.first_name: share.percentage for share in ownership_interests(organization)}


@pytest.mark.django_db
def test_percentage_and_shares_count_are_bounded():
    company = _organization("Octolo", "917432254")
    person = _person(company, "Alice")
    shareholder, _director = _relation_types()
    relation = _hold(person, company, shareholder, percentage=Decimal("30"), shares_count=Decimal("10"))

    relation.percentage = Decimal("100.0001")
    with pytest.raises(ValidationError):
        relation.full_clean()

    relation.percentage = Decimal("30")
    relation.shares_count = Decimal("-1")
    with pytest.raises(ValidationError):
        relation.full_clean()


@pytest.mark.django_db
def test_direct_holding_at_25_percent_is_a_beneficial_owner():
    company = _organization("Octolo", "917432254")
    alice = _person(company, "Alice")
    shareholder, _director = _relation_types()
    _hold(alice, company, shareholder, percentage=Decimal("25"))

    owners = beneficial_owners(company)

    assert [share.person.pk for share in owners] == [alice.pk]
    assert owners[0].direct_percentage == Decimal("25.0000")
    assert owners[0].indirect_percentage == Decimal("0.0000")
    assert beneficial_owners(company, inclusive=False) == []


@pytest.mark.django_db
def test_indirect_chains_are_multiplied_and_added():
    company = _organization("Cible", "111111111")
    holding = _organization("Holding", "222222222")
    sister = _organization("Soeur", "333333333")
    alice = _person(holding, "Alice")
    shareholder, _director = _relation_types()
    _hold(alice, company, shareholder, percentage=Decimal("10"))
    _hold(alice, holding, shareholder, percentage=Decimal("40"))
    _hold(alice, sister, shareholder, percentage=Decimal("50"))
    _hold(holding, company, shareholder, percentage=Decimal("50"))
    _hold(sister, company, shareholder, percentage=Decimal("40"))

    shares = {share.person.pk: share for share in ownership_interests(company)}

    assert shares[alice.pk].percentage == Decimal("50.0000")
    assert shares[alice.pk].direct_percentage == Decimal("10.0000")
    assert shares[alice.pk].indirect_percentage == Decimal("40.0000")
    assert [share.person.pk for share in beneficial_owners(company)] == [alice.pk]


@pytest.mark.django_db
def test_holding_below_the_threshold_is_excluded():
    company = _organization("Octolo", "917432254")
    alice = _person(company, "Alice")
    shareholder, _director = _relation_types()
    _hold(alice, company, shareholder, percentage=Decimal("24.9999"))

    assert _percentages(company) == {"Alice": Decimal("24.9999")}
    assert beneficial_owners(company) == []


@pytest.mark.django_db
def test_only_open_shareholder_relations_count():
    company = _organization("Octolo", "917432254")
    alice = _person(company, "Alice")
    shareholder, director = _relation_types()
    _hold(
        alice,
        company,
        shareholder,
        percentage=Decimal("80"),
        valid_to=date(2020, 1, 1),
    )
    _hold(alice, company, shareholder, percentage=Decimal("10"))
    _hold(alice, company, director, percentage=Decimal("90"))

    assert _percentages(company) == {"Alice": Decimal("10.0000")}
    assert beneficial_owners(company) == []


@pytest.mark.django_db
def test_percentages_are_derived_from_share_counts_when_missing():
    company = _organization("Octolo", "917432254")
    alice = _person(company, "Alice")
    bob = _person(company, "Bob")
    shareholder, _director = _relation_types()
    _hold(alice, company, shareholder, shares_count=Decimal("80"))
    _hold(bob, company, shareholder, shares_count=Decimal("20"))

    assert _percentages(company) == {
        "Alice": Decimal("80.0000"),
        "Bob": Decimal("20.0000"),
    }
    assert [share.person.first_name for share in beneficial_owners(company)] == ["Alice"]


@pytest.mark.django_db
def test_share_counts_do_not_override_a_stated_percentage():
    company = _organization("Octolo", "917432254")
    alice = _person(company, "Alice")
    bob = _person(company, "Bob")
    shareholder, _director = _relation_types()
    _hold(alice, company, shareholder, percentage=Decimal("10"))
    _hold(bob, company, shareholder, shares_count=Decimal("500"))

    assert _percentages(company) == {"Alice": Decimal("10.0000")}


@pytest.mark.django_db
def test_a_company_holder_without_a_natural_person_is_not_an_owner():
    company = _organization("Cible", "111111111")
    holding = _organization("Holding", "222222222")
    shareholder, _director = _relation_types()
    _hold(holding, company, shareholder, percentage=Decimal("100"))

    assert ownership_interests(company) == []


@pytest.mark.django_db
def test_a_cycle_does_not_inflate_ownership():
    company = _organization("Cible", "111111111")
    holding = _organization("Holding", "222222222")
    alice = _person(holding, "Alice")
    shareholder, _director = _relation_types()
    _hold(alice, holding, shareholder, percentage=Decimal("100"))
    _hold(holding, company, shareholder, percentage=Decimal("50"))
    _hold(company, holding, shareholder, percentage=Decimal("40"))

    assert _percentages(company) == {"Alice": Decimal("50.0000")}
    assert _percentages(holding) == {"Alice": Decimal("100.0000")}
