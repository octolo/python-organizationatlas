"""Providers and people fill the same data: dates decide, and nothing needs a provider."""

import socket
from datetime import date
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse

from django_organizationatlas.managers.party_role import party_role
from django_organizationatlas.models import (
    OrganizationAtlasData,
    OrganizationAtlasDataType,
    OrganizationAtlasOrganization,
    OrganizationAtlasPartyRole,
    OrganizationAtlasPerson,
)
from django_organizationatlas.services.refresh import refresh_from_providers

from .test_task_refresh import _provider, _virtual

REFRESH = "django_organizationatlas.services.refresh"


def _organization():
    return OrganizationAtlasOrganization.objects.create(
        denomination="Old", code="123", source="manual", country_code="FR"
    )


def _refresh(organization, name, since):
    history = [{"field": "denomination", "value": name, "valid_from": since}]
    with (
        patch(f"{REFRESH}.available_providers", return_value=[_provider("first", 5, history=True)]),
        patch(f"{REFRESH}.fetch_organization_for_refresh", return_value=_virtual("first", name, "11")),
        patch(f"{REFRESH}.fetch_organization_history", return_value=history),
    ):
        assert refresh_from_providers(organization)["errors"] == []
    organization.refresh_from_db()


@pytest.mark.django_db
@pytest.mark.parametrize("country", ["FR", "XX"])
def test_the_latest_date_wins_whoever_gave_the_value(country):
    organization = _organization()
    OrganizationAtlasData.objects.create(
        organization=organization,
        data_type=OrganizationAtlasDataType.for_key("denomination"),
        value="By hand",
        valid_from=date(2020, 1, 1),
        source="manual",
        country_code=country,
    )
    _refresh(organization, "Provider", "2010-01-01")
    assert organization.denomination == "By hand"
    _refresh(organization, "Provider again", "2022-01-01")
    assert organization.denomination == "Provider again"


@pytest.mark.django_db
def test_a_refreshed_value_changed_by_hand_competes_with_its_date():
    organization = _organization()
    _refresh(organization, "Provider", "2010-01-01")
    row = organization.to_organizationatlasdata.active().get(data_type__data_type="denomination")
    row.value, row.valid_from = "By hand", date(2020, 1, 1)
    row.save()
    _refresh(organization, "Provider", "2010-01-01")
    assert organization.denomination == "By hand"
    _refresh(organization, "Provider again", "2022-01-01")
    assert organization.denomination == "Provider again"


@pytest.mark.django_db
def test_everything_can_be_entered_without_any_provider(client, monkeypatch):
    def unreachable(*args, **kwargs):
        raise OSError("No network")

    monkeypatch.setattr(socket.socket, "connect", unreachable)
    client.force_login(get_user_model().objects.create_superuser("root", "root@example.com", "root"))

    def url(model, action, *args):
        return reverse(f"admin:django_organizationatlas_{model._meta.model_name}_{action}", args=args)

    organization = _organization()
    person = OrganizationAtlasPerson.objects.create(first_name="Alice", last_name="Martin", source="manual")
    response = client.post(
        url(OrganizationAtlasPartyRole, "add"),
        {
            "subject_content_type": ContentType.objects.get_for_model(organization).pk,
            "subject_object_id": organization.pk,
            "party_content_type": ContentType.objects.get_for_model(person).pk,
            "party_object_id": person.pk,
            "role": party_role("board_member").pk,
            "title": "Administratrice",
            "valid_from": "2020-01-01",
            "source": "manual",
            "metadata": "{}",
        },
    )
    assert response.status_code == 302
    assert organization.party_roles.of_people().get().person == person
    for record in (organization, person, person.roles.get()):
        assert client.get(url(type(record), "change", record.pk)).status_code == 200
        assert client.get(url(type(record), "changelist")).status_code == 200
    refresh_from_providers(organization)
    organization.refresh_from_db()
    assert organization.denomination == "Old"


@pytest.mark.django_db
def test_a_date_corrected_by_hand_counts_even_if_the_value_is_the_same():
    organization = _organization()
    _refresh(organization, "Provider", "2010-01-01")
    row = organization.to_organizationatlasdata.active().get(data_type__data_type="denomination")
    row.valid_from = date(2020, 1, 1)
    row.save()
    _refresh(organization, "Provider again", "2015-01-01")
    assert organization.denomination == "Provider"


@pytest.mark.django_db
def test_an_undated_change_at_the_provider_is_more_recent_than_a_correction():
    organization = _organization()
    _refresh(organization, "Provider", "")
    row = organization.to_organizationatlasdata.active().get(data_type__data_type="denomination")
    row.value, row.valid_from = "By hand", date(2020, 1, 1)
    row.save()
    _refresh(organization, "Provider", "")
    assert organization.denomination == "By hand"
    _refresh(organization, "Provider again", "")
    assert organization.denomination == "Provider again"


@pytest.mark.django_db
def test_an_undated_change_at_the_provider_outranks_an_older_separate_entry():
    organization = _organization()
    _refresh(organization, "Provider", "")
    row = OrganizationAtlasData.objects.create(
        organization=organization,
        data_type=OrganizationAtlasDataType.for_key("denomination"),
        value="By hand",
        valid_from=date(2020, 1, 1),
        source="1",
        country_code="XX",
    )
    _refresh(organization, "Provider", "")
    assert organization.denomination == "By hand"
    _refresh(organization, "Provider again", "")
    _refresh(organization, "Provider again", "")
    assert organization.denomination == "Provider again"
    row.value = "By hand again"
    row.save()
    _refresh(organization, "Provider again", "")
    assert organization.denomination == "By hand again"


@pytest.mark.django_db
def test_an_undated_change_keeps_the_observation_of_an_unavailable_provider():
    organization = _organization()
    _refresh(organization, "Provider", "")
    row = organization.to_organizationatlasdata.active().get(data_type__data_type="denomination")
    row.metadata["provider_observations"]["GONE"] = {"value": "Dated", "valid_from": "2020-01-01"}
    row.save()
    _refresh(organization, "Provider again", "")
    assert organization.denomination == "Dated"


@pytest.mark.django_db
def test_the_dates_of_a_data_row_are_entered_in_the_admin(client):
    client.force_login(get_user_model().objects.create_superuser("root", "root@example.com", "root"))
    organization = _organization()
    url = reverse("admin:django_organizationatlas_organizationatlasorganizationdata_add")
    values = {
        "object_id": organization.pk,
        "data_type": OrganizationAtlasDataType.for_key("denomination").pk,
        "value": "By hand",
        "valid_from": "2020-01-01",
        "valid_from_precision": "year",
        "source": "manual",
        "metadata": "{}",
    }
    assert client.post(url, {**values, "object_id": 999999}).status_code == 200
    response = client.post(url, values)
    assert response.status_code == 302
    assert str(organization.to_organizationatlasdata.get().start) == "2020"
