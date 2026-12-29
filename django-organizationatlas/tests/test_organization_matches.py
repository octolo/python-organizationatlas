from datetime import date
from io import StringIO

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse

from django_organizationatlas.models import (
    OrganizationAtlasAddress,
    OrganizationAtlasOrganization,
    OrganizationAtlasOrganizationMatch,
)
from django_organizationatlas.services.organization_matches import add_organization_code, match_organization

Status = OrganizationAtlasOrganizationMatch.Status


def organization(code, source="wikidata", country_code="", **values):
    return OrganizationAtlasOrganization.objects.create(
        denomination="Acme", code=code, source=source, country_code=country_code, **values
    )


@pytest.mark.django_db
def test_a_shared_identifier_links_two_organizations_and_can_be_undone():
    first = organization("552032534", "insee", "FR")
    second = organization("Q1")
    add_organization_code(second, "siren", "552 032 534", source="wikidata")
    second.refresh_from_db()
    assert second.same_as == first
    assert set(first.records()) == set(second.records()) == {first, second}
    OrganizationAtlasOrganizationMatch.objects.get().reject()
    second.refresh_from_db()
    assert second.same_as is None
    assert match_organization(second) == []


@pytest.mark.django_db
def test_different_codes_in_one_register_leave_the_link_to_review():
    first, second = organization("Q1"), organization("Q2")
    for row in (first, second):
        add_organization_code(row, "lei", "X", source="a")
    assert OrganizationAtlasOrganizationMatch.objects.get().status == Status.SUGGESTED


@pytest.mark.django_db
def test_establishments_do_not_tell_organizations_apart():
    first, second = organization("Q1"), organization("5493", "gleif")
    for row, siret in ((first, "55203253400001"), (second, "55203253400002")):
        add_organization_code(row, "siret", siret, source="a")
        add_organization_code(row, "lei", "X", source="a")
    assert OrganizationAtlasOrganizationMatch.objects.get().status == Status.CONFIRMED


@pytest.mark.django_db
def test_a_separate_copy_is_never_linked_by_itself():
    organization("552032534", "insee", "FR")
    copy = organization("552032534", "insee", "FR", is_duplicate=True)
    match_organization(copy)
    copy.refresh_from_db()
    assert copy.same_as is None


@pytest.mark.django_db
def test_match_organizations_command_can_run_twice():
    first, second = organization("552032534", "insee", "FR"), organization("Q1")
    add_organization_code(second, "siren", "552032534", source="wikidata")
    OrganizationAtlasOrganizationMatch.objects.all().delete()
    second.refresh_from_db()
    assert second.same_as is None
    for expected in ("1 new matches.", "0 new matches."):
        out = StringIO()
        call_command("match_organizations", stdout=out)
        assert expected in out.getvalue()
    second.refresh_from_db()
    assert second.same_as == first


@pytest.mark.django_db
def test_each_source_keeps_its_headquarters():
    acme = organization("Q1")
    for source, best in (("insee", True), ("wikidata", False)):
        OrganizationAtlasAddress.objects.create(
            organization=acme,
            address={"city": source},
            source=source,
            is_headquarters=best,
            metadata={"provider_headquarters": True},
            valid_from=date(2020, 1, 1),
        )
    OrganizationAtlasAddress.objects.create(organization=acme, address={"city": "Plant"}, source="insee")
    found = acme.to_organizationatlasaddress.headquarters()
    assert set(found.values_list("source", flat=True)) == {"insee", "wikidata"}


@pytest.mark.django_db
def test_matches_are_reviewed_in_the_admin(client):
    client.force_login(get_user_model().objects.create_superuser("admin", "a@example.com", "x"))
    first, second = organization("Q1"), organization("5493", "gleif")
    match = OrganizationAtlasOrganizationMatch.objects.create(first=first, second=second)
    base = "admin:django_organizationatlas_organizationatlasorganizationmatch"
    response = client.get(reverse(f"{base}_change", args=[match.pk]))
    assert "gleif 5493" in response.content.decode()
    client.post(reverse(f"{base}_changelist"), {"action": "confirm_matches", "_selected_action": [match.pk]})
    second.refresh_from_db()
    assert second.same_as == first
