import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.urls import reverse

from django_organizationatlas.managers.reference import (
    INTEGRATION_CATEGORY,
    INTEGRATION_FIELD_CATEGORY,
)
from django_organizationatlas.models import (
    OrganizationAtlasOrganization,
    OrganizationAtlasOrganizationIntegration,
    OrganizationAtlasOrganizationIntegrationValue,
    OrganizationAtlasReference,
    OrganizationAtlasReferenceCategory,
    OrganizationAtlasReferenceRequirement,
)
from django_organizationatlas.services.reference import fixtures_root, import_csv_file


def _reference(category_name, code):
    category = OrganizationAtlasReferenceCategory.for_name(category_name, "")
    return OrganizationAtlasReference.objects.create(
        category=category,
        code=code,
        description=code,
        source="organizationatlas",
    )


def _organization():
    return OrganizationAtlasOrganization.objects.create(
        denomination="Octolo",
        code="917432254",
        source="organizationatlas",
        country_code="FR",
    )


def _load_integration_catalog():
    root = fixtures_root() / "autres"
    for name in (
        "list_cat.csv",
        "integration_field_ref.csv",
        "integration_ref.csv",
        "integration_req.csv",
    ):
        import_csv_file(root / name)


@pytest.mark.django_db
def test_integration_querysets_return_only_their_category():
    brevo = _reference(INTEGRATION_CATEGORY, "brevo")
    api_key = _reference(INTEGRATION_FIELD_CATEGORY, "api_key")
    _reference("ape", "62.01Z")

    assert list(OrganizationAtlasReference.objects.integrations()) == [brevo]
    assert list(OrganizationAtlasReference.objects.integration_fields()) == [api_key]


@pytest.mark.django_db
def test_requirement_links_an_integration_to_its_fields():
    brevo = _reference(INTEGRATION_CATEGORY, "brevo")
    teams = _reference(INTEGRATION_CATEGORY, "teams")
    api_key = _reference(INTEGRATION_FIELD_CATEGORY, "api_key")
    tenant_id = _reference(INTEGRATION_FIELD_CATEGORY, "tenant_id")
    OrganizationAtlasReferenceRequirement.objects.create(
        integration=brevo,
        field=api_key,
        secret=True,
    )
    OrganizationAtlasReferenceRequirement.objects.create(
        integration=teams,
        field=tenant_id,
    )

    assert list(brevo.requirements.all()) == [api_key]
    assert list(api_key.required_by.all()) == [brevo]
    assert list(teams.requirements.all()) == [tenant_id]
    assert api_key not in teams.requirements.all()


@pytest.mark.django_db
def test_requirement_rejects_references_from_the_wrong_category():
    ape = _reference("ape", "62.01Z")
    api_key = _reference(INTEGRATION_FIELD_CATEGORY, "api_key")
    requirement = OrganizationAtlasReferenceRequirement(integration=ape, field=api_key)

    with pytest.raises(ValidationError) as raised:
        requirement.clean()

    assert "integration" in raised.value.error_dict


@pytest.mark.django_db
def test_organization_can_store_its_brevo_api_key():
    _load_integration_catalog()
    organization = _organization()
    brevo = OrganizationAtlasReference.objects.get(
        category__name=INTEGRATION_CATEGORY,
        code="BREVO",
    )
    api_key = OrganizationAtlasReference.objects.get(
        category__name=INTEGRATION_FIELD_CATEGORY,
        code="API_KEY",
    )
    organization_integration = OrganizationAtlasOrganizationIntegration.objects.create(
        organization=organization,
        integration=brevo,
    )
    stored = OrganizationAtlasOrganizationIntegrationValue(
        organization_integration=organization_integration,
        field=api_key,
        value="xkeysib-test",
    )
    stored.full_clean()
    stored.save()

    assert stored.is_secret is True
    assert list(organization.integrations.all()) == [organization_integration]
    assert organization_integration.values.get().value == "xkeysib-test"
    missing = {field.code for field in organization_integration.missing_required_fields()}
    assert missing == set()


@pytest.mark.django_db
def test_organization_value_rejects_a_field_the_integration_does_not_need():
    _load_integration_catalog()
    organization = _organization()
    brevo = OrganizationAtlasReference.objects.get(
        category__name=INTEGRATION_CATEGORY,
        code="BREVO",
    )
    tenant_id = OrganizationAtlasReference.objects.get(
        category__name=INTEGRATION_FIELD_CATEGORY,
        code="TENANT_ID",
    )
    organization_integration = OrganizationAtlasOrganizationIntegration.objects.create(
        organization=organization,
        integration=brevo,
    )
    stored = OrganizationAtlasOrganizationIntegrationValue(
        organization_integration=organization_integration,
        field=tenant_id,
        value="tenant",
    )

    with pytest.raises(ValidationError) as raised:
        stored.full_clean()

    assert "field" in raised.value.error_dict


@pytest.mark.django_db
def test_base_catalog_declares_teams_zoom_brevo_and_smtp_fields():
    call_command("reference", "--import", str(fixtures_root() / "autres"))

    teams = OrganizationAtlasReference.objects.get(
        category__name=INTEGRATION_CATEGORY,
        code="TEAMS",
    )
    zoom = OrganizationAtlasReference.objects.get(
        category__name=INTEGRATION_CATEGORY,
        code="ZOOM",
    )
    brevo = OrganizationAtlasReference.objects.get(
        category__name=INTEGRATION_CATEGORY,
        code="BREVO",
    )
    smtp = OrganizationAtlasReference.objects.get(
        category__name=INTEGRATION_CATEGORY,
        code="SMTP",
    )
    microsoft = OrganizationAtlasReference.objects.get(
        category__name=INTEGRATION_CATEGORY,
        code="MICROSOFT",
    )
    google = OrganizationAtlasReference.objects.get(
        category__name=INTEGRATION_CATEGORY,
        code="GOOGLE",
    )
    oidc = OrganizationAtlasReference.objects.get(
        category__name=INTEGRATION_CATEGORY,
        code="OIDC",
    )
    saml = OrganizationAtlasReference.objects.get(
        category__name=INTEGRATION_CATEGORY,
        code="SAML",
    )

    assert list(teams.requirement_links.values_list("field__code", "secret")) == [
        ("TENANT_ID", False),
        ("CLIENT_ID", False),
        ("CLIENT_SECRET", True),
    ]
    assert list(zoom.requirement_links.values_list("field__code", flat=True)) == [
        "ACCOUNT_ID",
        "CLIENT_ID",
        "CLIENT_SECRET",
    ]
    api_key = brevo.requirement_links.get(field__code="API_KEY")
    assert api_key.required is True
    assert api_key.secret is True
    base_url = brevo.requirement_links.get(field__code="BASE_URL")
    assert base_url.required is False
    assert base_url.default_value == "https://api.brevo.com"
    assert list(smtp.requirement_links.values_list("field__code", flat=True)) == [
        "HOST",
        "PORT",
        "USERNAME",
        "PASSWORD",
    ]
    assert list(microsoft.requirement_links.values_list("field__code", flat=True)) == [
        "TENANT_ID",
        "CLIENT_ID",
        "CLIENT_SECRET",
    ]
    assert list(google.requirement_links.values_list("field__code", "required")) == [
        ("CLIENT_ID", True),
        ("CLIENT_SECRET", True),
        ("HOSTED_DOMAIN", False),
    ]
    assert list(oidc.requirement_links.values_list("field__code", "secret")) == [
        ("BASE_URL", False),
        ("CLIENT_ID", False),
        ("CLIENT_SECRET", True),
    ]
    assert list(saml.requirement_links.values_list("field__code", flat=True)) == [
        "METADATA_URL",
        "ENTITY_ID",
        "CERTIFICATE",
    ]


@pytest.mark.django_db
def test_organization_change_shows_nested_integration_config(client):
    get_user_model().objects.create_superuser("admin", "admin@example.com", "admin")
    client.force_login(get_user_model().objects.get(username="admin"))
    _load_integration_catalog()
    organization = _organization()
    brevo = OrganizationAtlasReference.objects.get(
        category__name=INTEGRATION_CATEGORY,
        code="BREVO",
    )
    api_key = OrganizationAtlasReference.objects.get(
        category__name=INTEGRATION_FIELD_CATEGORY,
        code="API_KEY",
    )
    organization_integration = OrganizationAtlasOrganizationIntegration.objects.create(
        organization=organization,
        integration=brevo,
    )
    OrganizationAtlasOrganizationIntegrationValue.objects.create(
        organization_integration=organization_integration,
        field=api_key,
        value="xkeysib-test",
    )
    url = reverse(
        "admin:django_organizationatlas_organizationatlasorganization_change",
        args=[organization.pk],
    )

    html = client.get(url).content.decode()

    assert "integrations-group" in html
    assert "brevo" in html.lower()
    assert "api_key" in html.lower()
    assert "••••" in html or "xkeysib-test" in html
