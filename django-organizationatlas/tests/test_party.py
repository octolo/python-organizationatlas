from datetime import date
from decimal import Decimal

import pytest
from django.contrib.contenttypes.models import ContentType
from django import forms
from django.core.exceptions import ValidationError

from django_organizationatlas.forms.person import OrganizationAtlasPersonForm
from django_organizationatlas.models import (
    OrganizationAtlasGrouping,
    OrganizationAtlasOrganization,
    OrganizationAtlasPartyRole,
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
        last_name="Durand",
    )


def _reference(category_name, code):
    category, _created = OrganizationAtlasReferenceCategory.objects.get_or_create(
        name=category_name,
        country_code="XG",
    )
    return OrganizationAtlasReference.objects.create(
        category=category,
        code=code,
        priority=10,
    )


def _role(subject, party, role, **fields):
    link = OrganizationAtlasPartyRole(role=role, **fields)
    link.subject = subject
    link.party = party
    link.full_clean()
    link.save()
    return link


def _shareholder(holder, organization, relation_type, percentage):
    return OrganizationAtlasStakeholderRelation.objects.create(
        content_type=ContentType.objects.get_for_model(holder),
        object_id=holder.pk,
        to_organization=organization,
        relation_type=relation_type,
        percentage=percentage,
    )


@pytest.mark.django_db
def test_gender_is_limited_to_a_natural_person():
    organization = _organization("Octolo", "917432254")
    person = _person(organization, "Alice")
    person.gender = _reference("Ownership structure", "indivision")
    with pytest.raises(ValidationError):
        person.full_clean()

    person.gender = _reference("Gender", "female")
    person.full_clean()


@pytest.mark.django_db
def test_person_form_uses_selects_and_requires_a_legal_denomination():
    organization = _organization("Octolo", "917432254")
    form = OrganizationAtlasPersonForm()
    assert isinstance(form.fields["person_kind"].widget, forms.Select)
    assert isinstance(form.fields["officer_or_owner"].widget, forms.Select)
    assert isinstance(form.fields["gender"].widget, forms.Select)
    assert not isinstance(form.fields["gender"].widget, forms.RadioSelect)

    legal = OrganizationAtlasPerson(
        organization=organization,
        officer_or_owner="officer",
        person_kind="legal",
    )
    with pytest.raises(ValidationError) as error:
        legal.full_clean()
    assert "denomination" in error.value.message_dict

    legal.denomination = "HOLDING"
    legal.full_clean()
    assert legal.full_name == "HOLDING"


@pytest.mark.django_db
def test_indivision_lists_members_and_a_representative_with_dates():
    organization = _organization("Octolo", "917432254")
    holding = _organization("Holding Durand", "111111111")
    alice = _person(organization, "Alice")
    paul = _person(organization, "Paul")
    indivision = OrganizationAtlasGrouping.objects.create(
        name="Indivision Durand",
        kind=_reference("Grouping", "indivision"),
    )
    member = _reference("Party role", "member")
    representative = _reference("Party role", "representative")

    alice_role = _role(
        indivision,
        alice,
        member,
        percentage=Decimal("60"),
        valid_from=date(2020, 6, 1),
    )
    _role(indivision, paul, member, percentage=Decimal("40"), valid_from=date(2020, 6, 1))
    _role(
        indivision,
        holding,
        representative,
        valid_from=date(2021, 1, 1),
        valid_to=date(2024, 12, 31),
    )

    assert alice_role.valid_from == date(2020, 6, 1)
    assert alice_role.valid_to is None
    assert OrganizationAtlasPartyRole.objects.filter(subject_object_id=indivision.pk).count() == 3


@pytest.mark.django_db
def test_a_party_cannot_be_linked_to_itself():
    organization = _organization("Octolo", "917432254")
    alice = _person(organization, "Alice")
    member = _reference("Party role", "member")
    link = OrganizationAtlasPartyRole(role=member)
    link.subject = alice
    link.party = alice

    with pytest.raises(ValidationError):
        link.full_clean()


@pytest.mark.django_db
def test_beneficial_owners_follow_open_member_shares():
    organization = _organization("Cible", "111111111")
    holding = _organization("Holding Durand", "222222222")
    alice = _person(holding, "Alice")
    paul = _person(organization, "Paul")
    indivision = OrganizationAtlasGrouping.objects.create(
        name="Indivision Durand",
        kind=_reference("Grouping", "indivision"),
    )
    member = _reference("Party role", "member")
    representative = _reference("Party role", "representative")
    shareholder = _reference("Stakeholder relation", "shareholder")
    _shareholder(indivision, organization, shareholder, Decimal("50"))
    _shareholder(alice, holding, shareholder, Decimal("100"))
    _role(indivision, alice, member, percentage=Decimal("60"))
    _role(indivision, paul, member, percentage=Decimal("40"))
    _role(indivision, holding, representative, percentage=Decimal("100"))
    _role(
        indivision,
        alice,
        member,
        percentage=Decimal("90"),
        valid_to=date(2019, 1, 1),
    )

    shares = {share.person.first_name: share.percentage for share in ownership_interests(organization)}

    assert shares == {"Alice": Decimal("30.0000"), "Paul": Decimal("20.0000")}
    assert [share.person.first_name for share in beneficial_owners(organization)] == ["Alice"]


@pytest.mark.django_db
def test_a_legal_entity_can_be_a_member_of_an_indivision():
    organization = _organization("Cible", "111111111")
    holding = _organization("Holding Durand", "222222222")
    alice = _person(holding, "Alice")
    indivision = OrganizationAtlasGrouping.objects.create(
        name="Indivision Durand",
        kind=_reference("Grouping", "indivision"),
    )
    member = _reference("Party role", "member")
    shareholder = _reference("Stakeholder relation", "shareholder")
    _shareholder(alice, holding, shareholder, Decimal("100"))
    _shareholder(indivision, organization, shareholder, Decimal("40"))
    _role(indivision, holding, member, percentage=Decimal("100"))

    shares = {share.person.first_name: share.percentage for share in ownership_interests(organization)}

    assert shares == {"Alice": Decimal("40.0000")}
