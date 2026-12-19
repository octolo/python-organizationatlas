import pytest
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.test import Client
from django.urls import reverse

from django_organizationatlas.models import (
    OrganizationAtlasDocument,
    OrganizationAtlasEvent,
    OrganizationAtlasOrganization,
)


def test_document_keeps_file_and_resume():
    names = {field.name for field in OrganizationAtlasDocument._meta.get_fields()}
    assert "file" in names
    assert "resume" in names
    assert "url" not in names
    assert "content" not in names
    assert "search_data" in names
    assert "date_title" not in names
    assert "valid_from" in names
    assert "valid_to" in names
    assert "publication_date" not in names


def test_event_keeps_optional_url_and_document():
    names = {field.name for field in OrganizationAtlasEvent._meta.get_fields()}
    assert "url" in names
    assert "document" in names
    assert OrganizationAtlasEvent._meta.get_field("url").blank
    assert OrganizationAtlasEvent._meta.get_field("document").null


@pytest.mark.django_db
def test_dev_server_serves_the_stored_document_file(tmp_path, settings):
    settings.DEBUG = True
    settings.MEDIA_ROOT = tmp_path
    organization = OrganizationAtlasOrganization.objects.create(
        denomination="Boursorama",
        code="351058151",
        source="INSEE",
        country_code="FR",
    )
    document = OrganizationAtlasDocument(
        organization=organization,
        document_type="bodacc",
        title="Depot des comptes",
        source="dila",
        country_code="FR",
    )
    document.file.save("notice.pdf", ContentFile(b"%PDF-1.1"), save=True)

    response = Client().get(f"/{document.file.name}")

    assert document.file.name.startswith("organizationatlas/documents/")
    assert response.status_code == 200
    assert response.getvalue() == b"%PDF-1.1"


@pytest.mark.django_db
def test_document_stores_the_uploaded_file(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    organization = OrganizationAtlasOrganization.objects.create(
        denomination="Boursorama",
        code="351058151",
        source="INSEE",
        country_code="FR",
    )
    document = OrganizationAtlasDocument(
        organization=organization,
        document_type="balo",
        title="Situation trimestrielle",
        resume="Situation trimestrielle au 30 septembre 2026",
        source="dila",
        country_code="FR",
    )
    document.file.save("notice.pdf", ContentFile(b"%PDF-1.1"), save=True)
    document.refresh_from_db()

    assert document.file.name.startswith("organizationatlas/documents/")
    content = document.file.read()
    document.file.close()
    assert content == b"%PDF-1.1"
    assert document.resume == "Situation trimestrielle au 30 septembre 2026"


@pytest.mark.django_db
def test_document_manager_reports_whether_an_event_is_associated():
    organization = OrganizationAtlasOrganization.objects.create(
        denomination="Boursorama",
        code="351058151",
        source="INSEE",
        country_code="FR",
    )
    document = OrganizationAtlasDocument.objects.create(
        organization=organization,
        document_type="bodacc",
        title="Depot des comptes",
        source="dila",
        country_code="FR",
    )

    assert not OrganizationAtlasDocument.objects.has_event(document)
    assert not OrganizationAtlasDocument.objects.with_has_event().get(pk=document.pk).sql_has_event

    OrganizationAtlasEvent.objects.create(
        organization=organization,
        event_type="dpc",
        title="Depot des comptes",
        document=document,
        source="dila",
        country_code="FR",
    )

    assert OrganizationAtlasDocument.objects.has_event(document)
    assert OrganizationAtlasDocument.objects.with_has_event().get(pk=document.pk).sql_has_event


@pytest.mark.django_db
def test_document_admin_shows_whether_an_event_is_associated():
    organization = OrganizationAtlasOrganization.objects.create(
        denomination="Boursorama",
        code="351058151",
        source="INSEE",
        country_code="FR",
    )
    document = OrganizationAtlasDocument.objects.create(
        organization=organization,
        document_type="bodacc",
        title="Depot des comptes",
        source="dila",
        country_code="FR",
    )
    user = User.objects.create_superuser("ada", "ada@example.com", "password")
    client = Client()
    client.force_login(user)
    list_url = reverse("admin:django_organizationatlas_organizationatlasdocument_changelist")
    change_url = reverse(
        "admin:django_organizationatlas_organizationatlasdocument_change",
        args=[document.pk],
    )

    listing = client.get(list_url).content.decode()
    change = client.get(change_url).content.decode()
    assert "Event" in listing
    assert "icon-no.svg" in listing
    assert "Event:" in change
    assert "icon-no.svg" in change

    event = OrganizationAtlasEvent.objects.create(
        organization=organization,
        event_type="dpc",
        title="Depot des comptes",
        document=document,
        source="dila",
        country_code="FR",
    )
    event_url = reverse(
        "admin:django_organizationatlas_organizationatlasevent_change",
        args=[event.pk],
    )

    listing = client.get(list_url).content.decode()
    change = client.get(change_url).content.decode()
    assert event_url in listing
    assert "Depot des comptes" in listing
    assert event_url in change
    assert "Depot des comptes" in change
