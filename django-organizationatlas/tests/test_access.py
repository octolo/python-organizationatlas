import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from django_organizationatlas.domain import domain_data_type, normalize_domain
from django_organizationatlas.managers.reference import ACCESS_OPTION_CATEGORY
from django_organizationatlas.models import (
    OrganizationAtlasData,
    OrganizationAtlasOrganization,
    OrganizationAtlasReference,
    OrganizationAtlasReferenceCategory,
)
from django_organizationatlas.services.reference import fixtures_root, import_csv_file


def _organization(**kwargs):
    values = {
        "denomination": "Octolo",
        "code": "917432254",
        "source": "organizationatlas",
        "country_code": "FR",
    }
    values.update(kwargs)
    return OrganizationAtlasOrganization.objects.create(**values)


def _load_access_catalog():
    root = fixtures_root() / "autres"
    import_csv_file(root / "list_cat.csv")
    import_csv_file(root / "access_option_ref.csv")


def _access_option(code):
    return OrganizationAtlasReference.objects.get(
        category__name=ACCESS_OPTION_CATEGORY,
        code=code,
    )


def _add_domain(organization, value):
    return OrganizationAtlasData.objects.create(
        organization=organization,
        data_type=domain_data_type(),
        value=value,
        source="organizationatlas",
        country_code="FR",
    )


def test_normalize_domain_strips_scheme_www_and_path():
    assert normalize_domain("https://www.Octolo.tech/login") == "octolo.tech"
    assert normalize_domain("octolo.fr") == "octolo.fr"


@pytest.mark.django_db
def test_access_options_are_empty_by_default():
    organization = _organization()

    assert list(organization.involved_access.all()) == []
    assert list(organization.manager_access.all()) == []
    assert list(organization.access_options("involved")) == []
    assert list(organization.access_options("manager")) == []


@pytest.mark.django_db
def test_involved_and_manager_access_can_require_different_options():
    _load_access_catalog()
    organization = _organization()
    authenticated_contact = _access_option("AUTHENTICATED_CONTACT")
    two_factor = _access_option("TWO_FACTOR")
    organization_sso = _access_option("ORGANIZATION_SSO")

    organization.involved_access.add(authenticated_contact)
    organization.manager_access.add(two_factor, organization_sso)

    assert list(organization.access_options("involved").values_list("code", flat=True)) == [
        "AUTHENTICATED_CONTACT",
    ]
    assert set(organization.access_options("manager").values_list("code", flat=True)) == {
        "TWO_FACTOR",
        "ORGANIZATION_SSO",
    }


@pytest.mark.django_db
def test_access_option_queryset_excludes_other_categories():
    _load_access_catalog()
    OrganizationAtlasReference.objects.create(
        category=OrganizationAtlasReferenceCategory.for_name("ape", "FR"),
        code="62.01Z",
        description="Programmation",
        source="organizationatlas",
    )

    codes = set(OrganizationAtlasReference.objects.access_options().values_list("code", flat=True))
    assert "TENANTED" in codes
    assert "EMAIL_DOMAIN" in codes
    assert "SSO_REQUIRED" in codes
    assert "62.01Z" not in codes
    assert OrganizationAtlasReference.objects.access_options().count() == 9


@pytest.mark.django_db
def test_organization_domains_can_store_several_values():
    organization = _organization(website="https://www.octolo.tech")
    _add_domain(organization, "octolo.tech")
    _add_domain(organization, "Octolo.fr")

    assert set(organization.domain_values()) == {"octolo.tech", "octolo.fr"}
    assert organization.email_matches_domain("ada@octolo.tech")
    assert organization.email_matches_domain("ada@octolo.fr")
    assert not organization.email_matches_domain("ada@example.com")


@pytest.mark.django_db
def test_organization_domains_fall_back_to_the_website():
    organization = _organization(website="https://www.octolo.tech/about")

    assert organization.domain_values() == ["octolo.tech"]
    assert organization.email_matches_domain("contact@octolo.tech")


@pytest.mark.django_db
def test_organization_change_shows_both_access_zones(client):
    get_user_model().objects.create_superuser("admin", "admin@example.com", "admin")
    client.force_login(get_user_model().objects.get(username="admin"))
    _load_access_catalog()
    organization = _organization()
    url = reverse(
        "admin:django_organizationatlas_organizationatlasorganization_change",
        args=[organization.pk],
    )

    html = client.get(url).content.decode()

    assert "involved_access" in html
    assert "manager_access" in html
    assert "Authenticated contact" in html
    assert "Organization SSO" in html
