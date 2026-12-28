import pytest
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.test import Client
from django.urls import reverse

from django_organizationatlas.models import (
    OrganizationAtlasDocument,
    OrganizationAtlasEvent,
    OrganizationAtlasOrganization,
    OrganizationAtlasPersonRole,
)
from django_organizationatlas.services.proposals import accept_proposal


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
    assert "search_data" in names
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
def test_extract_stored_document_fills_search_data(tmp_path, settings):
    from django_organizationatlas.services.extraction import extract_stored_document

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
        source="dila",
        country_code="FR",
    )
    document.file.save(
        "notice.txt",
        ContentFile(
            "M. Jean Dupont, directeur général. Situation trimestrielle au 30 septembre 2026. "
            "SIREN 351 058 151.".encode()
        ),
        save=True,
    )

    result = extract_stored_document(document)
    document.refresh_from_db()

    assert result["status"] == "extracted"
    assert "Jean Dupont" in document.search_data["names"]
    assert document.search_data["dates"] == ["2026-09-30"]
    assert "351058151" in document.search_data["figures"]
    assert "situation trimestrielle" in document.search_data["events"]
    assert "Jean Dupont" in document.resume
    officer = document.extraction_proposals.get(action="add_officer")
    event = document.extraction_proposals.get(action="add_event")
    person_proposal = document.extraction_proposals.get(action="add_person")
    assert officer.applied is False
    assert officer.payload["name"] == "Jean Dupont"
    assert officer.target_content_type.model == "organizationatlaspersonrole"
    assert officer.target_object_id is None
    assert event.target_content_type.model == "organizationatlasevent"
    assert event.target_object_id is None
    assert event.applied is False
    assert person_proposal.applied is False
    assert not OrganizationAtlasEvent.objects.filter(document=document).exists()
    accept_proposal(event)
    accept_proposal(person_proposal)
    role = accept_proposal(officer)
    officer.refresh_from_db()
    assert officer.applied is True
    assert officer.target == role
    assert role.person.last_name == "Dupont"
    assert role.role == "directeur général"
    assert OrganizationAtlasPersonRole.objects.filter(pk=role.pk, officer_or_owner="officer").exists()
    assert accept_proposal(officer, force=True) == role
    assert (
        OrganizationAtlasPersonRole.objects.filter(
            organization=document.organization, officer_or_owner="officer"
        ).count()
        == 1
    )
    assert extract_stored_document(document)["file_hash"] == result["file_hash"]

    user = User.objects.create_superuser("ada", "ada@example.com", "password")
    client = Client()
    client.force_login(user)
    list_url = reverse("admin:django_organizationatlas_organizationatlasdocument_changelist")
    listing = client.get(list_url).content.decode()
    assert "Extract" in listing
    assert 'name="action"' in listing
    assert 'name="_selected_action"' in listing
    response = client.post(
        list_url,
        {"action": "extract_selected_documents", "_selected_action": [str(document.pk)]},
    )
    assert response.status_code == 302
    change_url = reverse(
        "admin:django_organizationatlas_organizationatlasdocument_change",
        args=[document.pk],
    )
    change = client.get(change_url).content.decode()
    assert "Extract" in change
    extract_url = reverse(
        "admin:django_organizationatlas_organizationatlasdocument_extract",
        args=[document.pk],
    )
    confirm = client.get(extract_url)
    assert confirm.status_code == 200
    confirm_html = confirm.content.decode()
    assert "Extract this document?" in confirm_html
    assert "Confirm with erase" in confirm_html
    extracted = client.post(extract_url, {"action": "confirm"})
    assert extracted.status_code == 302
    document.refresh_from_db()
    assert document.search_data["status"] == "extracted"
    officer = document.extraction_proposals.get(action="add_officer")
    event = document.extraction_proposals.get(action="add_event")
    kept = document.extraction_proposals.filter(action="keep_fact").first()
    assert officer.applied is True
    assert event.applied is True
    assert kept is not None
    kept.payload = {"value": "stale"}
    kept.save(update_fields=["payload"])
    erased = client.post(extract_url, {"action": "erase"})
    assert erased.status_code == 302
    officer = document.extraction_proposals.get(action="add_officer")
    event = document.extraction_proposals.get(action="add_event")
    kept = document.extraction_proposals.filter(action="keep_fact").first()
    assert officer.applied is True
    assert event.applied is True
    assert officer.payload["name"] == "Jean Dupont"
    assert kept is not None
    assert kept.payload.get("value") != "stale"
    event_apply_url = reverse(
        "admin:django_organizationatlas_organizationatlasextractionproposal_apply",
        args=[event.pk],
    )
    assert client.post(event_apply_url, {"action": "confirm"}).status_code == 302
    person_proposal = document.extraction_proposals.get(action="add_person")
    person_apply_url = reverse(
        "admin:django_organizationatlas_organizationatlasextractionproposal_apply",
        args=[person_proposal.pk],
    )
    assert client.post(person_apply_url, {"action": "confirm"}).status_code == 302
    proposal_url = reverse(
        "admin:django_organizationatlas_organizationatlasextractionproposal_change",
        args=[officer.pk],
    )
    proposal_page = client.get(proposal_url).content.decode()
    assert "Apply" in proposal_page
    apply_url = reverse(
        "admin:django_organizationatlas_organizationatlasextractionproposal_apply",
        args=[officer.pk],
    )
    confirm = client.get(apply_url)
    assert confirm.status_code == 200
    assert "Reapply this proposal?" in confirm.content.decode()
    applied = client.post(apply_url, {"action": "confirm"})
    assert applied.status_code == 302
    officer.refresh_from_db()
    assert officer.applied is True
    reconfirm = client.get(apply_url)
    assert "Reapply this proposal?" in reconfirm.content.decode()
    reapplied = client.post(apply_url, {"action": "confirm"})
    assert reapplied.status_code == 302
    officer.refresh_from_db()
    assert officer.applied is True
    assert (
        OrganizationAtlasPersonRole.objects.filter(
            organization=document.organization, officer_or_owner="officer"
        ).count()
        == 1
    )
    proposal_list = reverse("admin:django_organizationatlas_organizationatlasextractionproposal_changelist")
    listing = client.get(proposal_list).content.decode()
    assert "Apply selected proposals" in listing
    assert 'name="_selected_action"' in listing
    listed = client.post(
        proposal_list,
        {"action": "apply_selected_proposals", "_selected_action": [str(officer.pk)]},
    )
    assert listed.status_code == 302
    officer.refresh_from_db()
    assert officer.applied is True
    assert (
        OrganizationAtlasPersonRole.objects.filter(
            organization=document.organization, officer_or_owner="officer"
        ).count()
        == 1
    )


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
