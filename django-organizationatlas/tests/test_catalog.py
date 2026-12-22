import pytest
from django.contrib.auth.models import Permission, User
from django.test import Client
from django.urls import reverse

from django_organizationatlas.helpers import catalog
from django_organizationatlas.models import (
    OrganizationAtlasDataType,
    OrganizationAtlasReference,
    OrganizationAtlasReferenceCategory,
)


def _reference(category, code, description):
    return OrganizationAtlasReference.objects.create(
        category=category,
        code=code,
        description=description,
        country_code=category.country_code,
        source="insee",
    )


@pytest.mark.django_db
def test_catalog_returns_every_reference_for_a_data_type():
    category = OrganizationAtlasReferenceCategory.for_name("ape", "FR")
    first = _reference(category, "6201Z", "Programmation informatique")
    second = _reference(category, "6202A", "Conseil en systemes informatiques")
    other = OrganizationAtlasReferenceCategory.for_name("legalform", "FR")
    _reference(other, "5710", "SAS")

    codes = set(catalog("ape").values_list("code", flat=True))

    assert codes == {first.code, second.code}
    assert set(catalog("APE code").values_list("pk", flat=True)) == {first.pk, second.pk}


@pytest.mark.django_db
def test_catalog_uses_the_data_type_category_and_country():
    french = OrganizationAtlasReferenceCategory.objects.create(name="Activity", country_code="FR")
    belgian = OrganizationAtlasReferenceCategory.objects.create(name="Activity", country_code="BE")
    french_reference = _reference(french, "6201Z", "French activity")
    _reference(belgian, "62010", "Belgian activity")
    OrganizationAtlasDataType.for_key("activity", category=french)
    OrganizationAtlasDataType.for_key("activity", category=belgian)

    assert list(catalog("activity", country="FR")) == [french_reference]
    assert catalog("missing").count() == 0
    assert catalog("").count() == 0


@pytest.mark.django_db
def test_catalog_unions_several_data_types():
    ape = OrganizationAtlasReferenceCategory.for_name("ape", "FR")
    legal_form = OrganizationAtlasReferenceCategory.for_name("legalform", "FR")
    ape_reference = _reference(ape, "6201Z", "Programmation informatique")
    legal_reference = _reference(legal_form, "5710", "SAS")

    codes = set(catalog("ape", "legalform").values_list("code", flat=True))
    listed = set(catalog(["ape", "legalform"]).values_list("code", flat=True))

    assert codes == {ape_reference.code, legal_reference.code}
    assert listed == codes


def _catalog_client(*permissions):
    user = User.objects.create_user("reader", "reader@example.com", "password")
    if permissions:
        user.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="django_organizationatlas",
                codename__in=permissions,
            )
        )
    client = Client()
    client.force_login(user)
    return client


@pytest.mark.django_db
def test_catalog_json_view_returns_requested_types():
    ape = OrganizationAtlasReferenceCategory.for_name("ape", "FR")
    legal_form = OrganizationAtlasReferenceCategory.for_name("legalform", "FR")
    _reference(ape, "6201Z", "Programmation informatique")
    _reference(legal_form, "5710", "SAS")
    client = _catalog_client("view_organizationatlasreference")
    url = reverse("django_organizationatlas:catalog")

    response = client.get(url, {"type": ["ape", "legalform"], "country": "FR"})
    payload = response.json()

    assert response.status_code == 200
    assert {row["code"] for row in payload} == {"6201Z", "5710"}
    assert {row["category"] for row in payload} == {"APE code", "Legal form"}
    assert client.get(url).status_code == 400


@pytest.mark.django_db
def test_catalog_json_view_requires_reference_permission():
    url = reverse("django_organizationatlas:catalog")
    anonymous = Client()
    denied = _catalog_client()

    login = anonymous.get(url, {"type": "ape"})
    assert login.status_code == 302
    assert denied.get(url, {"type": "ape"}).status_code == 403


@pytest.mark.django_db
def test_catalog_json_view_can_be_public(settings):
    settings.ORGANIZATIONATLAS_CATALOG_PUBLIC = True
    ape = OrganizationAtlasReferenceCategory.for_name("ape", "FR")
    _reference(ape, "6201Z", "Programmation informatique")
    url = reverse("django_organizationatlas:catalog")

    response = Client().get(url, {"type": "ape", "country": "FR"})

    assert response.status_code == 200
    assert response.json()[0]["code"] == "6201Z"


@pytest.mark.django_db
def test_admin_catalog_json_view_returns_requested_types():
    ape = OrganizationAtlasReferenceCategory.for_name("ape", "FR")
    _reference(ape, "6201Z", "Programmation informatique")
    user = User.objects.create_superuser("ada", "ada@example.com", "password")
    client = Client()
    client.force_login(user)
    url = reverse("admin:django_organizationatlas_organizationatlasreference_catalog_json")

    response = client.get(url, {"type": "ape", "country": "FR"})

    assert response.status_code == 200
    assert response.json()[0]["code"] == "6201Z"
    assert response.json()[0]["description"] == "Programmation informatique"
