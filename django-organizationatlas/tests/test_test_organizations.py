from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.contrib.auth.models import Permission, User
from django.test import Client, override_settings
from django.urls import reverse
from django_organizationatlas.models import OrganizationAtlasOrganization
from django_organizationatlas.services.test_organizations import (
    TEST_ORGANIZATIONS,
    create_test_organizations,
    find_provider_organization,
)


def _client():
    user = User.objects.create_superuser("ada", "ada@example.com", "password")
    client = Client()
    client.force_login(user)
    return client


def _organization(code="351058151", denomination="Boursorama"):
    return OrganizationAtlasOrganization.objects.create(
        denomination=denomination,
        code=code,
        source="insee",
        country_code="FR",
    )


def _virtual(code, denomination="Example"):
    return SimpleNamespace(
        denomination=denomination,
        reference=code,
        siren=code if code.isdigit() else "",
        siret="",
        rna=code if code.startswith("W") else "",
        country_code="FR",
        backend="insee",
        create_organization=lambda: OrganizationAtlasOrganization.objects.create(
            denomination=denomination,
            code=code,
            source="insee",
            country_code="FR",
        ),
    )


def test_test_panel_has_three_examples_per_kind():
    counts = {}
    for item in TEST_ORGANIZATIONS:
        counts[item["kind"]] = counts.get(item["kind"], 0) + 1
    assert counts == {
        "SAS": 3,
        "SARL": 3,
        "SA": 3,
        "SCI": 3,
        "SCIC": 3,
        "SNC": 3,
        "association": 3,
        "fondation": 3,
    }
    assert len({item["code"] for item in TEST_ORGANIZATIONS}) == 24


@pytest.mark.django_db
def test_create_test_organizations_creates_missing_and_skips_existing():
    existing = _organization()
    panel = (
        {"kind": "SA", "name": "BOURSORAMA", "code": "351058151"},
        {"kind": "SAS", "name": "DOCTOLIB", "code": "794598813"},
        {"kind": "SA", "name": "MISSING", "code": "000000000"},
    )

    def find(code):
        if code == "000000000":
            return None
        return _virtual(code, denomination=code)

    with (
        patch("django_organizationatlas.services.test_organizations.TEST_ORGANIZATIONS", panel),
        patch(
            "django_organizationatlas.services.test_organizations.find_provider_organization",
            side_effect=find,
        ),
    ):
        result = create_test_organizations()

    assert [organization.code for organization in result["created"]] == ["794598813"]
    assert result["skipped"] == [existing]
    assert result["missing"] == ["000000000"]
    assert result["errors"] == []
    assert OrganizationAtlasOrganization.objects.filter(code="794598813").exists()


@pytest.mark.django_db
def test_create_test_organizations_rewrites_a_stored_siret_to_the_siren():
    existing = _organization(code="35105815100033", denomination="Boursorama")
    panel = ({"kind": "SA", "name": "BOURSORAMA", "code": "351058151"},)

    with (
        patch("django_organizationatlas.services.test_organizations.TEST_ORGANIZATIONS", panel),
        patch(
            "django_organizationatlas.services.test_organizations.find_provider_organization",
            return_value=_virtual("351058151", denomination="Boursorama"),
        ),
    ):
        result = create_test_organizations()

    existing.refresh_from_db()
    assert result["created"] == []
    assert existing.code == "351058151"


def test_find_provider_organization_prefers_the_requested_reference():
    huwise = _virtual("35105815100033", denomination="Boursorama")
    huwise.siren = "351058151"
    insee = _virtual("351058151", denomination="Boursorama")
    manager = type("Manager", (), {"search_organization": staticmethod(lambda query: [huwise, insee])})()

    with patch(
        "django_organizationatlas.services.test_organizations.OrganizationAtlasVirtualOrganization.objects",
        manager,
    ):
        found = find_provider_organization("351058151")

    assert found is insee


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_debug_list_shows_load_button_and_run_actions():
    _organization()
    html = (
        _client()
        .get(reverse("admin:django_organizationatlas_organizationatlasorganization_changelist"))
        .content.decode()
    )

    assert "Load test organizations" in html
    assert "Run actions" in html
    assert 'name="_selected_action"' in html


@pytest.mark.django_db
@override_settings(DEBUG=False, ALLOWED_HOSTS=["testserver"])
def test_load_button_is_hidden_outside_debug():
    client = _client()
    html = client.get(
        reverse("admin:django_organizationatlas_organizationatlasorganization_changelist")
    ).content.decode()
    denied = client.get(reverse("admin:django_organizationatlas_organizationatlasorganization_load_test_organizations"))

    assert "Load test organizations" not in html
    assert denied.status_code == 403


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_load_test_organizations_creates_without_running_actions():
    client = _client()
    url = reverse("admin:django_organizationatlas_organizationatlasorganization_load_test_organizations")
    confirm = client.get(url)
    with (
        patch(
            "django_organizationatlas.admin.organization.create_test_organizations",
            return_value={
                "created": [_organization(code="794598813", denomination="Doctolib")],
                "skipped": [],
                "missing": [],
                "errors": [],
            },
        ) as create,
        patch("django_organizationatlas.admin.organization.enqueue_run_organization_actions") as enqueue,
    ):
        response = client.post(url, {"action": "confirm"})

    assert confirm.status_code == 200
    assert "Actions are not run" in confirm.content.decode()
    assert response.status_code == 302
    create.assert_called_once_with()
    enqueue.assert_not_called()


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_view_only_user_cannot_load_test_organizations():
    user = User.objects.create_user("reader", "reader@example.com", "password", is_staff=True)
    user.user_permissions.add(
        Permission.objects.get(codename="view_organizationatlasorganization"),
    )
    client = Client()
    client.force_login(user)

    response = client.get(
        reverse("admin:django_organizationatlas_organizationatlasorganization_load_test_organizations")
    )

    assert response.status_code == 403


@pytest.mark.django_db
def test_run_selected_actions_queues_each_checked_organization():
    first = _organization()
    second = _organization(code="552032534", denomination="Danone")
    client = _client()
    changelist = reverse("admin:django_organizationatlas_organizationatlasorganization_changelist")
    response = client.post(
        changelist,
        {
            "action": "run_selected_organization_actions",
            "_selected_action": [str(first.pk), str(second.pk)],
        },
    )
    form_url = response["Location"]
    form_page = client.get(form_url)
    with patch("django_organizationatlas.admin.organization.enqueue_run_organization_actions") as enqueue:
        queued = client.post(form_url, {"refresh": "on", "get_organization_officers": "on"})

    assert response.status_code == 302
    assert "ids=" in form_url
    assert form_page.status_code == 200
    assert 'name="refresh"' in form_page.content.decode()
    assert queued.status_code == 302
    assert enqueue.call_count == 2
    enqueue.assert_any_call(first.pk, ["refresh", "get_organization_officers"])
    enqueue.assert_any_call(second.pk, ["refresh", "get_organization_officers"])
