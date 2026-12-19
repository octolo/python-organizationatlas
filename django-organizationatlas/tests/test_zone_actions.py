from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse
from django_organizationatlas.models import (
    OrganizationAtlasDocument,
    OrganizationAtlasEvent,
    OrganizationAtlasOrganization,
)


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
    html = _client().get(_url("organization_actions", organization)).content.decode()

    assert "Regulated financial publications" in html
    assert "Legal publications" in html
    assert "Legal documents" in html
    assert "Accounting documents" in html
    assert "Administrative and legal data" not in html
    assert _url("zone_action", organization, "service=get_regulated_financial_publications") in html
    assert _url("zone_action", organization, "service=get_legal_publications") in html
    assert _url("zone_action", organization, "service=get_legal_documents") in html
    assert _url("zone_action", organization, "service=get_accounting_documents") in html
    assert _url("zone_action", organization, "service=get_administrative_data") not in html


@pytest.mark.django_db
def test_organization_without_zone_actions_hides_balo():
    organization = _organization(country_code="DE")
    html = _client().get(_url("organization_actions", organization)).content.decode()

    assert "Regulated financial publications" not in html
    assert "Legal publications" not in html
    assert "Legal documents" not in html
    assert "Accounting documents" not in html
    assert "Administrative and legal data" not in html
    assert "service=get_regulated_financial_publications" not in html
    assert "service=get_legal_publications" not in html
    assert "service=get_legal_documents" not in html
    assert "service=get_accounting_documents" not in html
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
    assert "2026-11-11" in html
    assert "Assemblee generale" in html
    assert "dila" in html
    assert "https://example.test/balo.pdf" in html
    assert "Save all" in html
    assert "DILA" in html
    assert "DILA OpenData" in html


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
