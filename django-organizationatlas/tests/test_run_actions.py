from unittest.mock import patch

import pytest
from django.contrib.auth.models import Permission, User
from django.test import Client
from django.urls import reverse
from django_organizationatlas.models import OrganizationAtlasOrganization
from django_organizationatlas.services.actions import run_organization_actions


def _organization(country_code="FR"):
    return OrganizationAtlasOrganization.objects.create(
        denomination="Boursorama",
        code="351058151",
        source="insee",
        country_code=country_code,
    )


def _client():
    user = User.objects.create_superuser("ada", "ada@example.com", "password")
    client = Client()
    client.force_login(user)
    return client


def _url(name, organization):
    return reverse(
        f"admin:django_organizationatlas_organizationatlasorganization_{name}",
        args=[organization.pk],
    )


@pytest.mark.django_db
def test_run_actions_form_lists_refresh_history_and_zone_actions():
    organization = _organization()
    client = _client()

    change = client.get(_url("change", organization))
    assert _url("run_actions", organization) in change.content.decode()

    response = client.get(_url("run_actions", organization))
    html = response.content.decode()
    assert response.status_code == 200
    assert html.count('type="checkbox"') == 8
    assert 'name="refresh"' in html
    assert 'name="history"' in html
    assert 'name="get_organization_officers"' in html
    assert 'name="get_ultimate_beneficial_owners"' in html
    assert 'name="get_regulated_financial_publications"' in html
    assert 'name="actions"' not in html
    assert "Officers" in html
    assert "Run" in html


@pytest.mark.django_db
def test_run_actions_form_hides_zone_actions_for_an_unsupported_country():
    organization = _organization(country_code="DE")
    html = _client().get(_url("run_actions", organization)).content.decode()

    assert 'name="refresh"' in html
    assert 'name="history"' in html
    assert 'name="get_organization_officers"' not in html


@pytest.mark.django_db
def test_run_actions_queues_only_the_checked_actions():
    organization = _organization()
    client = _client()
    with patch("django_organizationatlas.admin.organization.enqueue_run_organization_actions") as enqueue:
        response = client.post(
            _url("run_actions", organization),
            {"refresh": "on", "get_organization_officers": "on"},
        )

    assert response.status_code == 302
    enqueue.assert_called_once_with(organization.pk, ["refresh", "get_organization_officers"])


@pytest.mark.django_db
def test_run_actions_requires_a_selection():
    organization = _organization()
    with patch("django_organizationatlas.admin.organization.enqueue_run_organization_actions") as enqueue:
        response = _client().post(_url("run_actions", organization), {})

    assert response.status_code == 200
    enqueue.assert_not_called()


@pytest.mark.django_db
def test_view_only_user_cannot_run_actions():
    organization = _organization()
    user = User.objects.create_user("reader", "reader@example.com", "password", is_staff=True)
    user.user_permissions.add(
        Permission.objects.get(codename="view_organizationatlasorganization"),
    )
    client = Client()
    client.force_login(user)

    with patch("django_organizationatlas.admin.organization.enqueue_run_organization_actions") as enqueue:
        denied = client.post(
            _url("run_actions", organization),
            {"refresh": "on"},
        )

    assert denied.status_code == 403
    enqueue.assert_not_called()


@pytest.mark.django_db
def test_run_organization_actions_saves_checked_zone_actions():
    organization = _organization()
    with (
        patch(
            "django_organizationatlas.services.actions.refresh_from_providers",
            return_value={"refreshed": ["insee"], "errors": []},
        ) as refresh,
        patch(
            "django_organizationatlas.services.actions.load_history_from_providers",
        ) as history,
        patch(
            "django_organizationatlas.services.actions.save_zone_action_persons",
            return_value=(1, 0, 0),
        ) as save_persons,
        patch(
            "django_organizationatlas.services.actions.save_zone_action_events",
        ) as save_events,
    ):
        ran = run_organization_actions(
            organization.pk,
            ["refresh", "get_organization_officers"],
        )

    assert ran == ["refresh", "get_organization_officers"]
    refresh.assert_called_once()
    history.assert_not_called()
    save_events.assert_not_called()
    save_persons.assert_called_once_with(
        organization,
        "get_organization_officers",
        first=True,
    )


@pytest.mark.django_db
def test_run_organization_actions_keeps_going_and_reports_failures():
    organization = _organization()
    with (
        patch(
            "django_organizationatlas.services.actions.refresh_from_providers",
            return_value={"refreshed": [], "errors": ["insee: refresh failed"]},
        ),
        patch(
            "django_organizationatlas.services.actions.save_zone_action_persons",
            return_value=(1, 0, 0),
        ) as save_persons,
        pytest.raises(RuntimeError, match="refresh failed"),
    ):
        run_organization_actions(organization.pk, ["refresh", "get_organization_officers"])

    save_persons.assert_called_once()


@pytest.mark.django_db
def test_run_organization_actions_rejects_an_unavailable_action():
    organization = _organization(country_code="DE")
    with pytest.raises(ValueError, match="available action"):
        run_organization_actions(organization.pk, ["get_organization_officers"])
