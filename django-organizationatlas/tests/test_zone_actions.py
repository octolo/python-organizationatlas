from datetime import date
from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse
from django_organizationatlas.models import (
    OrganizationAtlasDocument,
    OrganizationAtlasEvent,
    OrganizationAtlasOrganization,
    OrganizationAtlasPartyRole,
    OrganizationAtlasPerson,
    OrganizationAtlasReference,
)
from django_organizationatlas.managers.party_role import party_role
from django_organizationatlas.services.reference import import_library_fixture, resolve_fixture
from django_organizationatlas.services.events import save_zone_action_events
from django_organizationatlas.services.persons import save_zone_action_persons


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


def _url(name, organization, query=""):
    url = reverse(
        f"admin:django_organizationatlas_organizationatlasorganization_{name}",
        args=[organization.pk],
    )
    if query:
        return f"{url}?{query}"
    return url


@pytest.mark.django_db
def test_french_organization_actions_include_balo():
    organization = _organization()
    html = _client().get(_url("change", organization)).content.decode()

    assert "Associated data" in html
    assert "Actions" in html
    assert "Reading" not in html
    assert "Regulated financial publications" in html
    assert "Legal publications" in html
    assert "Legal documents" in html
    assert "Accounting documents" in html
    assert "Officers" in html
    assert "Ultimate beneficial owners" in html
    assert "Administrative and legal data" not in html
    assert _url("zone_action", organization, "service=get_regulated_financial_publications") in html
    assert _url("zone_action", organization, "service=get_legal_publications") in html
    assert _url("zone_action", organization, "service=get_legal_documents") in html
    assert _url("zone_action", organization, "service=get_accounting_documents") in html
    assert _url("zone_action", organization, "service=get_organization_officers") in html
    assert _url("zone_action", organization, "service=get_ultimate_beneficial_owners") in html
    assert _url("zone_action", organization, "service=get_administrative_data") not in html


@pytest.mark.django_db
def test_organization_without_zone_actions_hides_balo():
    organization = _organization(country_code="DE")
    html = _client().get(_url("change", organization)).content.decode()

    assert "Regulated financial publications" not in html
    assert "Legal publications" not in html
    assert "Legal documents" not in html
    assert "Accounting documents" not in html
    assert "Officers" not in html
    assert "Ultimate beneficial owners" not in html
    assert "Administrative and legal data" not in html
    assert "service=get_regulated_financial_publications" not in html
    assert "service=get_legal_publications" not in html
    assert "service=get_legal_documents" not in html
    assert "service=get_accounting_documents" not in html
    assert "service=get_organization_officers" not in html
    assert "service=get_ultimate_beneficial_owners" not in html
    assert "service=get_administrative_data" not in html


@pytest.mark.django_db
def test_balo_action_lists_provider_notices():
    organization = _organization()
    notices = [
        {
            "title": "Convocation",
            "date": "2026-11-11",
            "valid_from": "2026-11-11",
            "resume": "Assemblee generale",
            "backend_name": "dila",
            "file_url": "https://example.test/balo.pdf",
        }
    ]
    with patch(
        "django_organizationatlas.admin.organization.call_zone_action",
        return_value=notices,
    ) as call:
        response = _client().get(_url("zone_action", organization, "service=get_regulated_financial_publications"))

    html = response.content.decode()
    assert response.status_code == 200
    call.assert_called_once_with(
        "get_regulated_financial_publications",
        "351058151",
        "FR",
        errors=[],
        first=True,
    )
    assert "Convocation" in html
    assert "Regulated financial publications" in html
    assert "Zone action" not in html
    assert "2026-11-11" in html
    assert "Assemblee generale" in html
    assert "dila" in html
    assert "https://example.test/balo.pdf" in html
    assert "Save all" in html
    assert "DILA" in html
    assert "DILA OpenData" in html


@pytest.mark.django_db
def test_officers_action_lists_officer_title_date_and_source():
    organization = _organization()
    rows = [
        {
            "role": "Président de SAS",
            "first_name": "Alice",
            "last_name": "Martin",
            "date": "2019-06-01",
            "birth_date": "1975-03-12",
            "resume": "Président de SAS",
            "valid_from": "2019-06-01",
            "valid_to": "2024-03-01",
            "backend_name": "INPI",
        }
    ]
    with patch(
        "django_organizationatlas.admin.organization.call_zone_action",
        return_value=rows,
    ):
        response = _client().get(_url("zone_action", organization, "service=get_organization_officers"))

    html = response.content.decode()
    assert response.status_code == 200
    assert "Officer" in html
    assert "Title" in html
    assert "Alice Martin" in html
    assert "Président de SAS" in html
    assert "Valid from" in html
    assert "Valid to" in html
    assert "2019-06-01" in html
    assert "2024-03-01" in html
    assert "Birth date" in html
    assert "1975-03-12" in html
    assert "INPI" in html
    assert "Resume" not in html


@pytest.mark.django_db
def test_beneficial_owners_action_lists_available_dates():
    organization = _organization()
    rows = [
        {
            "first_name": "Jean",
            "last_name": "Dupont",
            "birth_date": "1980-05-01",
            "valid_from": "2020-01-15",
            "resume": "50% of capital",
            "backend_name": "INPI",
        }
    ]
    with patch(
        "django_organizationatlas.admin.organization.call_zone_action",
        return_value=rows,
    ):
        response = _client().get(_url("zone_action", organization, "service=get_ultimate_beneficial_owners"))

    html = response.content.decode()
    assert response.status_code == 200
    assert "Jean Dupont" in html
    assert "Valid from" in html
    assert "2020-01-15" in html
    assert "Birth date" in html
    assert "1980-05-01" in html
    assert "Valid to" in html
    assert "50% of capital" in html


@pytest.mark.django_db
def test_balo_action_saves_all_notices(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    organization = _organization()
    notices = [
        {
            "title": "Convocation",
            "date": "2026-11-11",
            "valid_from": "2026-11-11",
            "resume": "Assemblee generale",
            "backend": "dila",
            "document_type": "balo",
            "reference": "BALO-1",
            "filename": "notice.pdf",
            "file_url": "https://example.test/balo.pdf",
            "metadata": {"announce": "AGO"},
        }
    ]
    client = _client()
    url = _url("zone_action", organization, "service=get_regulated_financial_publications")
    with (
        patch(
            "django_organizationatlas.admin.organization.call_zone_action",
            return_value=notices,
        ),
        patch(
            "django_organizationatlas.services.documents.call_zone_action",
            return_value=notices,
        ) as save_call,
        patch(
            "django_organizationatlas.services.documents.urlopen",
        ) as download,
    ):
        download.return_value.__enter__.return_value.read.return_value = b"%PDF-1.1"
        first = client.post(url, {"action": "save_all_zone_action_results"})
        second = client.post(url, {"action": "save_all_zone_action_results"})

    document = OrganizationAtlasDocument.objects.get()
    documents_url = reverse("admin:django_organizationatlas_organizationatlasdocument_changelist")
    assert first.status_code == 302
    assert second.status_code == 302
    assert first.url == f"{documents_url}?organization_id={organization.pk}"
    assert second.url == f"{documents_url}?organization_id={organization.pk}"
    listing = client.get(first.url).content.decode()
    assert "Convocation" in listing
    assert document.organization == organization
    assert document.document_type == "balo"
    assert document.title == "Convocation"
    assert str(document.date) == "2026-11-11"
    assert str(document.valid_from) == "2026-11-11"
    assert document.source == "dila"
    assert document.resume == "Assemblee generale"
    assert document.metadata["reference"] == "BALO-1"
    assert document.search_data == {}
    content = document.file.read()
    document.file.close()
    assert content == b"%PDF-1.1"
    assert OrganizationAtlasDocument.objects.count() == 1
    assert save_call.call_count == 2
    assert save_call.call_args.args == ("get_regulated_financial_publications", "351058151", "FR")
    assert save_call.call_args.kwargs["first"] is True
    assert "providers" in save_call.call_args.kwargs


@pytest.mark.django_db
def test_balo_action_updates_a_stored_notice(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    organization = _organization()
    document = OrganizationAtlasDocument.objects.create(
        organization=organization,
        document_type="balo",
        title="Old title",
        source="dila",
        country_code="FR",
        metadata={"reference": "BALO-1"},
    )
    notices = [
        {
            "title": "Convocation",
            "date": "2026-11-11",
            "valid_from": "2026-11-11",
            "resume": "Assemblee generale",
            "backend": "dila",
            "document_type": "balo",
            "reference": "BALO-1",
            "filename": "notice.pdf",
            "file_url": "https://example.test/balo.pdf",
            "metadata": {"announce": "AGO"},
        }
    ]
    with (
        patch(
            "django_organizationatlas.admin.organization.call_zone_action",
            return_value=notices,
        ),
        patch(
            "django_organizationatlas.services.documents.call_zone_action",
            return_value=notices,
        ),
        patch(
            "django_organizationatlas.services.documents.urlopen",
        ) as download,
    ):
        download.return_value.__enter__.return_value.read.return_value = b"%PDF-1.1"
        response = _client().post(
            _url("zone_action", organization, "service=get_regulated_financial_publications"),
            {"action": "save_all_zone_action_results"},
        )

    document.refresh_from_db()
    documents_url = reverse("admin:django_organizationatlas_organizationatlasdocument_changelist")
    assert response.status_code == 302
    assert response.url == f"{documents_url}?organization_id={organization.pk}"
    assert OrganizationAtlasDocument.objects.count() == 1
    assert document.title == "Convocation"
    assert str(document.valid_from) == "2026-11-11"
    assert document.resume == "Assemblee generale"
    content = document.file.read()
    document.file.close()
    assert content == b"%PDF-1.1"


@pytest.mark.django_db
def test_balo_action_provider_filter_selects_one_backend():
    organization = _organization()
    notices = [
        {
            "title": "Convocation DILA",
            "date": "2026-11-11",
            "resume": "Assemblee generale",
            "backend_name": "DILA",
            "file_url": "https://example.test/dila.pdf",
        }
    ]
    with patch(
        "django_organizationatlas.admin.organization.call_zone_action",
        return_value=notices,
    ) as call:
        response = _client().get(
            _url("zone_action", organization, "service=get_regulated_financial_publications&bck=dila")
        )

    html = response.content.decode()
    assert response.status_code == 200
    call.assert_called_once_with(
        "get_regulated_financial_publications",
        "351058151",
        "FR",
        errors=[],
        backend="dila",
    )
    assert "Convocation DILA" in html


@pytest.mark.django_db
def test_zone_action_shows_a_provider_error():
    organization = _organization()
    message = "INPI: INPI rate limit reached (HTTP 429). This address is temporarily blocked."

    def fail_with_error(*args, **kwargs):
        kwargs["errors"].append(message)
        return []

    with patch(
        "django_organizationatlas.admin.organization.call_zone_action",
        side_effect=fail_with_error,
    ):
        response = _client().get(_url("zone_action", organization, "service=get_legal_documents"))

    html = response.content.decode()
    assert response.status_code == 200
    assert message in html


@pytest.mark.django_db
def test_bodacc_action_saves_all_events(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    organization = _organization()
    notices = [
        {
            "title": "Jugement de clôture pour insuffisance d'actif",
            "date": "2013-03-21",
            "valid_from": "2013-03-04",
            "description": "Clôture pour insuffisance d'actif.",
            "backend": "dila",
            "event_type": "collective",
            "document_type": "bodacc",
            "reference": "A201300652927",
            "url": "https://example.test/bodacc",
            "filename": "notice.pdf",
            "file_url": "https://example.test/bodacc.pdf",
            "metadata": {"bulletin": "A", "publication": "bodacc"},
        }
    ]
    client = _client()
    url = _url("zone_action", organization, "service=get_legal_publications")
    with (
        patch(
            "django_organizationatlas.admin.organization.call_zone_action",
            return_value=notices,
        ),
        patch(
            "django_organizationatlas.services.events.call_zone_action",
            return_value=notices,
        ) as save_call,
        patch(
            "django_organizationatlas.services.documents.urlopen",
        ) as download,
    ):
        download.return_value.__enter__.return_value.read.return_value = b"%PDF-1.1"
        first = client.post(url, {"action": "save_all_zone_action_results"})
        second = client.post(url, {"action": "save_all_zone_action_results"})

    event = OrganizationAtlasEvent.objects.get()
    document = OrganizationAtlasDocument.objects.get()
    events_url = reverse("admin:django_organizationatlas_organizationatlasevent_changelist")
    assert first.status_code == 302
    assert second.status_code == 302
    assert first.url == f"{events_url}?organization_id={organization.pk}"
    assert second.url == f"{events_url}?organization_id={organization.pk}"
    listing = client.get(first.url).content.decode()
    assert "Jugement de cl" in listing
    assert event.organization == organization
    assert event.event_type == "collective"
    assert event.title == "Jugement de clôture pour insuffisance d'actif"
    assert str(event.date) == "2013-03-21"
    assert str(event.valid_from) == "2013-03-04"
    assert event.description == "Clôture pour insuffisance d'actif."
    assert event.url == "https://example.test/bodacc"
    assert event.document == document
    assert event.source == "dila"
    assert event.metadata["reference"] == "A201300652927"
    assert document.document_type == "bodacc"
    content = document.file.read()
    document.file.close()
    assert content == b"%PDF-1.1"
    assert OrganizationAtlasEvent.objects.count() == 1
    assert OrganizationAtlasDocument.objects.count() == 1
    assert save_call.call_count == 2
    assert save_call.call_args.args == ("get_legal_publications", "351058151", "FR")
    assert save_call.call_args.kwargs["first"] is True
    assert "providers" in save_call.call_args.kwargs


@pytest.mark.django_db
def test_bodacc_action_updates_a_stored_event(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    organization = _organization()
    event = OrganizationAtlasEvent.objects.create(
        organization=organization,
        event_type="collective",
        title="Old title",
        source="dila",
        country_code="FR",
        metadata={"reference": "A201300652927"},
    )
    notices = [
        {
            "title": "Jugement de clôture pour insuffisance d'actif",
            "date": "2013-03-21",
            "valid_from": "2013-03-04",
            "description": "Clôture pour insuffisance d'actif.",
            "backend": "dila",
            "event_type": "collective",
            "document_type": "bodacc",
            "reference": "A201300652927",
            "url": "https://example.test/bodacc",
            "filename": "notice.pdf",
            "file_url": "https://example.test/bodacc.pdf",
            "metadata": {"bulletin": "A", "publication": "bodacc"},
        }
    ]
    with (
        patch(
            "django_organizationatlas.admin.organization.call_zone_action",
            return_value=notices,
        ),
        patch(
            "django_organizationatlas.services.events.call_zone_action",
            return_value=notices,
        ),
        patch(
            "django_organizationatlas.services.documents.urlopen",
        ) as download,
    ):
        download.return_value.__enter__.return_value.read.return_value = b"%PDF-1.1"
        response = _client().post(
            _url("zone_action", organization, "service=get_legal_publications"),
            {"action": "save_all_zone_action_results"},
        )

    event.refresh_from_db()
    document = OrganizationAtlasDocument.objects.get()
    events_url = reverse("admin:django_organizationatlas_organizationatlasevent_changelist")
    assert response.status_code == 302
    assert response.url == f"{events_url}?organization_id={organization.pk}"
    assert OrganizationAtlasEvent.objects.count() == 1
    assert event.title == "Jugement de clôture pour insuffisance d'actif"
    assert str(event.date) == "2013-03-21"
    assert str(event.valid_from) == "2013-03-04"
    assert event.description == "Clôture pour insuffisance d'actif."
    assert event.url == "https://example.test/bodacc"
    assert event.document == document
    content = document.file.read()
    document.file.close()
    assert content == b"%PDF-1.1"


@pytest.mark.django_db
def test_accounting_save_keeps_each_bilan_and_downloads_with_the_provider(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    organization = _organization()
    rows = [
        {
            "title": "Annual accounts 2022-12-31",
            "date": "2022-12-31",
            "valid_from": "2023-03-14",
            "resume": "C",
            "backend": "inpi",
            "backend_name": "INPI",
            "document_type": "accounting_document",
            "reference": "bilan-1",
            "filename": "bilan-1.pdf",
            "file_url": "https://registre-national-entreprises.inpi.fr/api/bilans/bilan-1/download",
            "metadata": {"kind": "bilan"},
        },
        {
            "title": "Annual accounts 2021-12-31",
            "date": "2021-12-31",
            "valid_from": "2022-06-01",
            "resume": "C",
            "backend": "inpi",
            "backend_name": "INPI",
            "document_type": "accounting_document",
            "reference": "bilan-2",
            "filename": "bilan-2.pdf",
            "file_url": "https://registre-national-entreprises.inpi.fr/api/bilans/bilan-2/download",
            "metadata": {"kind": "bilan"},
        },
    ]
    downloads = []
    provider = type(
        "Provider",
        (),
        {
            "name": "inpi",
            "display_name": "INPI",
            "geo_code": "FR",
            "download_file": lambda self, url: downloads.append(url) or b"%PDF-1.4",
        },
    )()
    with (
        patch(
            "django_organizationatlas.admin.organization.call_zone_action",
            return_value=rows,
        ),
        patch(
            "django_organizationatlas.services.documents.call_zone_action",
            return_value=rows,
        ) as save_call,
        patch(
            "django_organizationatlas.services.documents.get_organizationatlas_providers",
            return_value=[provider],
        ) as load_providers,
    ):
        response = _client().post(
            _url("zone_action", organization, "service=get_accounting_documents"),
            {"action": "save_all_zone_action_results"},
        )

    documents = list(OrganizationAtlasDocument.objects.order_by("metadata__reference"))
    assert response.status_code == 302
    load_providers.assert_called_once()
    save_call.assert_called_once_with(
        "get_accounting_documents",
        "351058151",
        "FR",
        providers=[provider],
        first=True,
    )
    assert len(downloads) == 2
    assert [document.metadata["reference"] for document in documents] == ["bilan-1", "bilan-2"]
    for document in documents:
        content = document.file.read()
        document.file.close()
        assert content == b"%PDF-1.4"


@pytest.mark.django_db
def test_save_fills_missing_document_dates_from_the_filename(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    organization = _organization()
    rows = [
        {
            "title": "Copie des statuts mis à jour",
            "date": None,
            "valid_from": None,
            "backend": "inpi",
            "document_type": "legal_document",
            "reference": "acte-undated",
            "filename": "COOPIMMO_STATUTS_MODIFIES_AG_18_09_2024.pdf",
            "file_url": "https://example.test/statuts.pdf",
            "metadata": {"kind": "acte"},
        },
        {
            "title": "Annual accounts 2016-12-31",
            "date": "2016-12-31",
            "valid_from": "2017-07-21",
            "backend": "inpi",
            "document_type": "accounting_document",
            "reference": "bilan-2016",
            "filename": "CA_692044191_2016.pdf",
            "file_url": "https://example.test/bilan.pdf",
            "metadata": {"kind": "bilan"},
        },
    ]
    with (
        patch(
            "django_organizationatlas.admin.organization.call_zone_action",
            return_value=rows,
        ),
        patch(
            "django_organizationatlas.services.documents.call_zone_action",
            return_value=rows,
        ),
        patch(
            "django_organizationatlas.services.documents.get_organizationatlas_providers",
            return_value=[],
        ),
        patch(
            "django_organizationatlas.services.documents.urlopen",
        ) as download,
    ):
        download.return_value.__enter__.return_value.read.return_value = b"%PDF-1.1"
        response = _client().post(
            _url("zone_action", organization, "service=get_legal_documents"),
            {"action": "save_all_zone_action_results"},
        )

    dated = OrganizationAtlasDocument.objects.get(metadata__reference="acte-undated")
    accounts = OrganizationAtlasDocument.objects.get(metadata__reference="bilan-2016")
    assert response.status_code == 302
    assert str(dated.date) == "2024-09-18"
    assert str(dated.valid_from) == "2024-09-18"
    assert str(accounts.date) == "2016-12-31"
    assert str(accounts.valid_from) == "2017-07-21"


@pytest.mark.django_db
def test_officers_action_saves_people_and_updates_them():
    organization = _organization()
    rows = [
        {
            "title": "Président de SAS — Alice Martin",
            "role": "Président de SAS",
            "role_code": "73",
            "first_name": "Alice",
            "last_name": "Martin",
            "birth_date": "1975-03-12",
            "date": "2019-06-01",
            "valid_to": "2024-03-01",
            "backend": "inpi",
            "reference": "president-1",
            "active": True,
            "address_json": {"postal_code": "92400", "city": "Courbevoie", "country_code": "FR"},
        },
        {
            "role": "Gérant",
            "role_code": "30",
            "entity_name": "HOLDING",
            "represented_siren": "123456789",
            "backend": "inpi",
            "reference": "holding-1",
            "active": False,
        },
    ]
    client = _client()
    url = _url("zone_action", organization, "service=get_organization_officers")
    with patch(
        "django_organizationatlas.services.persons.call_zone_action",
        return_value=rows,
    ):
        first = client.post(url, {"action": "save_all_zone_action_results"})
        rows[0]["first_name"] = "Alice Marie"
        rows[0]["address_json"] = {"address_line1": "2 rue B", "postal_code": "75001", "city": "Paris"}
        second = client.post(url, {"action": "save_all_zone_action_results"})

    people = OrganizationAtlasPartyRole.objects.order_by("person__last_name")
    president = people.get(metadata__reference="president-1")
    holding = people.get(metadata__reference="holding-1")
    persons_url = reverse("admin:django_organizationatlas_organizationatlaspartyrole_changelist")
    assert first.status_code == 302
    assert second.status_code == 302
    assert first.url == (
        f"{persons_url}?subject_object_id={organization.pk}&subject_content_type__model=organizationatlasorganization"
    )
    assert people.count() == 2
    assert president.kind == "officer"
    assert president.person.first_name == "Alice Marie"
    assert president.person.last_name == "Martin"
    assert str(president.person.birth_date) == "1975-03-12"
    assert str(president.valid_from) == "2019-06-01"
    assert str(president.valid_to) == "2024-03-01"
    assert president.source == "inpi"
    assert president.title == "Président de SAS"
    assert president.metadata["role"] == "Président de SAS"
    assert holding.title == "Gérant"
    assert holding.person.person_kind == "legal"
    assert holding.person.denomination == "HOLDING"
    assert holding.person.first_name == ""
    assert holding.person.last_name == ""
    assert holding.metadata["represented_siren"] == "123456789"
    assert holding.metadata["active"] is False
    addresses = list(president.person.addresses.order_by("created_at"))
    assert len(addresses) == 2
    assert addresses[0].address["city"] == "Courbevoie"
    assert addresses[0].valid_to is not None
    assert addresses[1].address["city"] == "Paris"
    assert addresses[1].valid_to is None
    assert holding.person.addresses.count() == 0


@pytest.mark.django_db
def test_beneficial_owners_action_saves_owners():
    organization = _organization()
    rows = [
        {
            "first_name": "Jean",
            "last_name": "Dupont",
            "birth_date": "1980-05",
            "percentage": 50,
            "voting_percentage": 60,
            "resume": "50% of capital, 60% of voting rights",
            "backend": "inpi",
            "reference": "owner-1",
            "active": True,
        }
    ]
    url = _url("zone_action", organization, "service=get_ultimate_beneficial_owners")
    with patch(
        "django_organizationatlas.services.persons.call_zone_action",
        return_value=rows,
    ):
        response = _client().post(url, {"action": "save_all_zone_action_results"})

    owner = OrganizationAtlasPartyRole.objects.get()
    assert response.status_code == 302
    assert owner.kind == "owner"
    assert owner.person.first_name == "Jean"
    assert owner.person.last_name == "Dupont"
    assert str(owner.person.birth_date) == "1980-05-01"
    assert owner.metadata["birth_date"] == "1980-05"
    assert owner.metadata["percentage"] == 50
    assert owner.metadata["voting_percentage"] == 60
    assert owner.metadata["reference"] == "owner-1"


def _import_officers(organization, *rows):
    with patch("django_organizationatlas.services.persons.call_zone_action", return_value=rows):
        return save_zone_action_persons(organization, "get_organization_officers")


@pytest.mark.django_db
def test_one_representative_can_hold_several_offices():
    organization = _organization()
    base = {"first_name": "Alice", "last_name": "Martin", "backend": "inpi", "reference": "1"}
    rows = [
        {**base, "role": "Chair", "valid_from": "2010-01-01", "valid_to": "2015-01-01"},
        {**base, "role": "Chair", "valid_from": "2020-01-01"},
        {**base, "role": "Manager", "valid_from": "2020-01-01"},
    ]
    assert _import_officers(organization, *rows) == (3, 0, 0)
    assert _import_officers(organization, *rows) == (0, 0, 3)
    assert OrganizationAtlasPerson.objects.count() == 1


@pytest.mark.django_db
def test_two_companies_of_the_same_name_stay_apart():
    organization = _organization()
    rows = [
        {"entity_name": "HOLDING", "role": "Chair", "represented_siren": siren, "backend": "inpi"}
        for siren in ("123456789", "987654321")
    ]
    assert _import_officers(organization, *rows) == (2, 0, 0)
    assert _import_officers(organization, *rows) == (0, 0, 2)


@pytest.mark.django_db
def test_a_birth_month_completed_by_the_provider_stays_a_month():
    row = {
        "first_name": "Alice",
        "last_name": "Martin",
        "birth_date": "1980-05-01",
        "backend": "inpi",
        "metadata": {"individu": {"descriptionPersonne": {"dateDeNaissance": "1980-05"}}},
    }
    _import_officers(_organization(), row)
    assert str(OrganizationAtlasPerson.objects.get().birth) == "1980-05"


@pytest.mark.django_db
@pytest.mark.parametrize("reference", ["", "1"])
def test_an_import_applies_only_what_is_new_at_the_provider(reference):
    organization = _organization()
    row = {
        "first_name": "Alice",
        "last_name": "Martin",
        "role": "Administrateur",
        "birth_date": "1980-05",
        "address": "1 rue A",
        "backend": "inpi",
        "reference": reference,
    }
    _import_officers(organization, row)
    office = OrganizationAtlasPartyRole.objects.get()
    office.role = party_role("board_member")
    office.title = "Administratrice"
    office.valid_from = date(2020, 1, 1)
    office.save()
    office.person.last_name = "Durand"
    office.person.birth_date = date(1981, 6, 9)
    office.person.save()
    address = office.person.addresses.get()
    address.address = {"address_line1": "2 rue B"}
    address.save()

    # The provider only repeats itself.
    assert _import_officers(organization, row) == (0, 0, 1)
    assert _import_officers(organization, {**row, "valid_to": "2024-01-01"}) == (0, 1, 0)
    office = OrganizationAtlasPartyRole.objects.get()
    assert (office.role.code, office.title) == ("BOARD_MEMBER", "Administratrice")
    assert (office.valid_from, office.valid_to) == (date(2020, 1, 1), date(2024, 1, 1))
    assert (office.person.last_name, str(office.person.birth)) == ("Durand", "1981-06-09")
    assert office.person.addresses.get().address == {"address_line1": "2 rue B"}

    # Without a reference, another birth date would be another person.
    birth = {"birth_date": "1981-07"} if reference else {}
    news = {**row, **birth, "valid_from": "2021-01-01", "valid_to": "2024-01-01"}
    assert _import_officers(organization, news) == (0, 1, 0)
    office = OrganizationAtlasPartyRole.objects.get()
    assert (office.title, office.valid_from) == ("Administratrice", date(2021, 1, 1))
    assert (office.person.last_name, str(office.person.birth)) == ("Durand", "1981-07" if reference else "1981-06-09")


@pytest.mark.django_db
def test_an_import_leaves_a_holder_chosen_by_hand():
    organization = _organization()
    row = {"first_name": "Alice", "last_name": "Martin", "role": "Chair", "backend": "inpi", "reference": "1"}
    _import_officers(organization, row)
    chosen = OrganizationAtlasPerson.objects.create(first_name="A.", last_name="Durand", source="manual")
    office = OrganizationAtlasPartyRole.objects.get()
    office.party = chosen
    office.save()
    _import_officers(organization, row)
    chosen.refresh_from_db()
    assert (OrganizationAtlasPartyRole.objects.get().person, chosen.last_name) == (chosen, "Durand")


@pytest.mark.django_db
def test_an_import_updates_only_what_is_new_in_an_event():
    organization = _organization()
    row = {"title": "Vote", "description": "One", "backend": "balo", "reference": "1"}
    with patch("django_organizationatlas.services.events.call_zone_action", return_value=[row]):
        save_zone_action_events(organization, "get_organization_events")
        event = OrganizationAtlasEvent.objects.get()
        event.title = "Annual vote"
        event.save()
        row["description"] = "Two"
        assert save_zone_action_events(organization, "get_organization_events") == (0, 1, 0)
    event.refresh_from_db()
    assert (event.title, event.description) == ("Annual vote", "Two")


ALICE = {"first_name": "Alice", "last_name": "Martin", "role": "Chair", "backend": "inpi"}


@pytest.mark.django_db
@pytest.mark.parametrize("reference", ["", "1"])
def test_another_holder_from_the_same_source_is_left_alone(reference):
    organization = _organization()
    row = {**ALICE, "reference": reference, "address": "1 rue A"}
    _import_officers(organization, row)
    bob = OrganizationAtlasPerson.objects.create(first_name="Bob", last_name="Durand", source="inpi")
    office = OrganizationAtlasPartyRole.objects.get()
    office.party = bob
    office.save()
    assert _import_officers(organization, row) == (0, 0, 1)
    _import_officers(organization, {**row, "address": "2 rue B"})
    bob.refresh_from_db()
    assert (OrganizationAtlasPartyRole.objects.get().person, bob.last_name) == (bob, "Durand")
    assert not bob.addresses.exists()


@pytest.mark.django_db
def test_a_new_office_updates_the_person_it_names():
    organization = _organization()
    _import_officers(organization, {**ALICE, "reference": "1"})
    _import_officers(organization, {**ALICE, "reference": "1", "last_name": "Durand", "role": "Manager"})
    assert OrganizationAtlasPerson.objects.get().last_name == "Durand"
    assert OrganizationAtlasPartyRole.objects.count() == 2


@pytest.mark.django_db
def test_a_provider_can_confirm_a_corrected_title():
    organization = _organization()
    _import_officers(organization, ALICE)
    office = OrganizationAtlasPartyRole.objects.get()
    office.title = "President"
    office.save()
    assert _import_officers(organization, {**ALICE, "role": "President"}) == (0, 1, 0)
    assert OrganizationAtlasPartyRole.objects.get().title == "President"


@pytest.mark.django_db
def test_a_missing_siren_is_not_another_company():
    organization = _organization()
    row = {"entity_name": "HOLDING", "role": "Chair", "backend": "inpi"}
    _import_officers(organization, {**row, "represented_siren": "123456789"})
    _import_officers(organization, row)
    assert OrganizationAtlasPerson.objects.count() == 1


@pytest.mark.django_db
def test_an_unchanged_import_keeps_a_corrected_percentage():
    organization = _organization()
    row = {**ALICE, "percentage": 50}
    _import_officers(organization, row)
    office = OrganizationAtlasPartyRole.objects.get()
    office.metadata["percentage"] = 40
    office.save()
    _import_officers(organization, row)
    office.refresh_from_db()
    assert office.metadata["percentage"] == 40
    _import_officers(organization, {**row, "percentage": 60})
    office.refresh_from_db()
    assert office.metadata["percentage"] == 60


@pytest.mark.django_db
def test_an_address_entered_by_hand_is_the_only_open_one():
    organization = _organization()
    row = {**ALICE, "address": "1 rue A"}
    _import_officers(organization, row)
    person = OrganizationAtlasPerson.objects.get()
    person.addresses.all().delete()
    by_hand = person.addresses.create(
        organization=organization, address={"address_line1": "2 rue B"}, source="manual", valid_from=date(2020, 1, 1)
    )
    _import_officers(organization, row)
    assert person.addresses.get(valid_to__isnull=True) == by_hand
    _import_officers(organization, {**row, "address": "3 rue C"})
    assert person.addresses.get(valid_to__isnull=True).address == {"address_line1": "3 rue C"}


@pytest.mark.django_db
def test_imported_dates_keep_their_precision():
    organization = _organization()
    row = {**ALICE, "reference": "1", "birth_date": "1980-05", "valid_from": "2020", "valid_to": "2024-03"}
    _import_officers(organization, row)
    office = OrganizationAtlasPartyRole.objects.get()
    assert (str(office.start), str(office.end), office.valid_to) == ("2020", "2024-03", date(2024, 3, 31))
    _import_officers(organization, {**row, "birth_date": "1980-06", "valid_to": "2024-04"})
    office = OrganizationAtlasPartyRole.objects.get()
    assert (str(office.end), str(office.person.birth)) == ("2024-04", "1980-06")
    office.person.birth_date = date(1980, 7, 9)
    office.person.save()
    _import_officers(organization, {**row, "birth_date": "1980-06-01"})
    assert str(OrganizationAtlasPerson.objects.get().birth) == "1980-06-01"


@pytest.mark.django_db
def test_another_office_does_not_undo_a_corrected_address():
    organization = _organization()
    row = {**ALICE, "reference": "1", "address": "1 rue A"}
    _import_officers(organization, row)
    address = OrganizationAtlasPerson.objects.get().addresses.get()
    address.address = {"address_line1": "2 rue B"}
    address.save()
    _import_officers(organization, {**row, "role": "Manager"})
    assert OrganizationAtlasPerson.objects.get().addresses.get().address == {"address_line1": "2 rue B"}


@pytest.mark.django_db
def test_an_owner_and_an_officer_with_the_same_reference_are_two_people():
    organization = _organization()
    _import_officers(organization, {**ALICE, "reference": "1"})
    owner = {"first_name": "Bob", "last_name": "Durand", "backend": "inpi", "reference": "1"}
    with patch("django_organizationatlas.services.persons.call_zone_action", return_value=[owner]):
        save_zone_action_persons(organization, "get_ultimate_beneficial_owners")
    assert set(OrganizationAtlasPerson.objects.values_list("first_name", flat=True)) == {"Alice", "Bob"}


@pytest.mark.django_db
def test_a_deleted_holder_is_not_replaced_by_the_one_chosen_by_hand():
    organization = _organization()
    _import_officers(organization, {**ALICE, "reference": "1"})
    alice = OrganizationAtlasPerson.objects.get()
    bob = OrganizationAtlasPerson.objects.create(first_name="Bob", last_name="Durand", source="inpi")
    office = OrganizationAtlasPartyRole.objects.get()
    office.party = bob
    office.save()
    alice.delete()
    _import_officers(organization, {**ALICE, "reference": "1", "role": "Manager"})
    bob.refresh_from_db()
    assert bob.last_name == "Durand"
    assert bob.roles.count() == 1


@pytest.mark.django_db
def test_the_precision_of_a_start_does_not_change_the_end():
    row = {
        **ALICE,
        "valid_from": "2020-01-01",
        "valid_to": "2020-01-01",
        "metadata": {"dateEffet": "2020", "dateFin": "2020-01-01"},
    }
    _import_officers(_organization(), row)
    office = OrganizationAtlasPartyRole.objects.get()
    assert (str(office.start), str(office.end)) == ("2020", "2020-01-01")


@pytest.mark.django_db
def test_officers_get_the_role_that_their_title_stands_for():
    organization = _organization()
    rows = [
        {**ALICE, "reference": "1", "role": "Président de SAS", "role_code": "73"},
        {**ALICE, "reference": "2", "first_name": "Bob", "role": "Gérant", "role_code": "30"},
        {**ALICE, "reference": "3", "first_name": "Eve", "role": "Membre", "role_code": "11"},
        {**ALICE, "reference": "4", "first_name": "Zoé", "role": "Autre", "role_code": "99"},
    ]
    # Imported before the references were there, then by a version that did not write the role down.
    _import_officers(organization, *rows)
    assert set(OrganizationAtlasPartyRole.objects.values_list("role__code", flat=True)) == {"OFFICER"}
    for role in OrganizationAtlasPartyRole.objects.all():
        del role.metadata["imported"]["role"]
        role.save()
    corrected = OrganizationAtlasPartyRole.objects.get(person__first_name="Bob")
    corrected.role = party_role("chair")
    corrected.save()

    # The new variants translate them at once, except the one corrected by hand.
    import_library_fixture(resolve_fixture("autres/party_role_ref.csv", "_ref.csv"), "_ref.csv")
    expected = {"Alice": "CHAIR", "Bob": "CHAIR", "Eve": "MEMBER", "Zoé": "OFFICER"}
    codes = OrganizationAtlasPartyRole.objects.values_list("person__first_name", "role__code")
    assert dict(codes) == expected

    # The same import adds nobody, even for a mere member.
    assert _import_officers(organization, *rows) == (0, 0, 4)
    assert dict(codes.all()) == expected


@pytest.mark.django_db
def test_an_import_translates_the_officers_of_a_former_version():
    organization = _organization()
    row = {**ALICE, "reference": "1", "role": "Gérant", "role_code": "30"}
    _import_officers(organization, row)
    office = OrganizationAtlasPartyRole.objects.get()
    del office.metadata["imported"]["role"]
    office.save()
    manager = party_role("manager")
    OrganizationAtlasReference.objects.filter(pk=manager.pk).update(variants="Gérant")

    assert _import_officers(organization, row) == (0, 1, 0)
    assert OrganizationAtlasPartyRole.objects.get().role == manager
    # Another office at the source is news.
    chair = party_role("chair")
    OrganizationAtlasReference.objects.filter(pk=chair.pk).update(variants="inpi:51")
    news = {**row, "role": "Président du conseil d'administration", "role_code": "51"}
    _import_officers(organization, {**news, "valid_from": "2024-01-01"})
    assert OrganizationAtlasPartyRole.objects.latest("pk").role == chair


@pytest.mark.django_db
def test_an_import_keeps_a_role_whose_translation_is_already_there():
    organization = _organization()
    row = {**ALICE, "reference": "1", "role": "Gérant", "role_code": "30"}
    _import_officers(organization, row)
    office = OrganizationAtlasPartyRole.objects.get()
    manager = party_role("manager")
    OrganizationAtlasPartyRole.objects.create(
        party=office.person, organization=organization, role=manager, title=office.title, source=office.source
    )
    OrganizationAtlasReference.objects.filter(pk=manager.pk).update(variants="Gérant")

    _import_officers(organization, {**row, "valid_from": "2020-01-01"})
    office.refresh_from_db()
    assert office.role.code == "OFFICER"
    assert str(office.start) == "2020-01-01"
    assert _import_officers(organization, {**row, "valid_from": "2020-01-01"}) == (0, 0, 1)


@pytest.mark.django_db
@pytest.mark.parametrize("former", [False, True])
def test_an_import_keeps_a_role_corrected_by_hand(former):
    organization = _organization()
    row = {**ALICE, "reference": "1", "role": "Autre", "role_code": "99"}
    _import_officers(organization, row)
    office = OrganizationAtlasPartyRole.objects.get()
    if former:
        # A former version did not write the role down.
        del office.metadata["imported"]["role"]
    office.role = party_role("chair")
    office.save()
    for start in ("", "2020-01-01", "2020-01-01"):
        _import_officers(organization, {**row, "valid_from": start})
        office.refresh_from_db()
        assert office.role.code == "CHAIR"
