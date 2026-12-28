from datetime import date

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from django_organizationatlas.models import (
    OrganizationAtlasEvent,
    OrganizationAtlasOrganization,
    OrganizationAtlasPersonRole,
)
from django_organizationatlas.services.extraction import extract_stored_event
from django_organizationatlas.services.proposals import accept_proposal, accept_proposals, choose_person

from tests.people import create_role


ADMINISTRATION = (
    "Président partant : Brahami, Lionel, nomination du Président : Berbigier, Nicolas, "
    "Président du comité de direction partant : Brahami, Lionel, "
    "modification du Directeur général Baraban, Lionel"
)


@pytest.mark.django_db
def test_event_extraction_proposes_closing_and_opening_a_mandate():
    organization = OrganizationAtlasOrganization.objects.create(
        denomination="FAMOCO",
        code="527948814",
        source="INSEE",
        country_code="FR",
    )
    president = create_role(
        organization=organization,
        officer_or_owner="officer",
        person_kind="natural",
        role="Président",
        first_name="Lionel",
        last_name="Brahami",
        source="bodacc",
        country_code="FR",
        valid_from=date(2010, 10, 26),
    )
    event = OrganizationAtlasEvent.objects.create(
        organization=organization,
        event_type="modification",
        title="Modifications diverses",
        description="modification survenue sur l'administration",
        date=date(2013, 3, 21),
        source="dilaopendata",
        country_code="FR",
        metadata={
            "publication": "bodacc",
            "listepersonnes": ('{"personne": {"administration": "%s", "denomination": "FAMOCO"}}' % ADMINISTRATION),
        },
    )

    result = extract_stored_event(event)
    event.refresh_from_db()

    assert "Nicolas Berbigier" in result["names"]
    closing = event.extraction_proposals.get(action="close_officer", payload__role="Président")
    opening = event.extraction_proposals.get(action="add_officer", payload__role="Président")
    assert closing.payload["name"] == "Lionel Brahami"
    assert closing.payload["valid_to"] == "2013-03-21"
    assert closing.payload["identity"] == "ambiguous"
    assert president.person_id in {item["id"] for item in closing.payload.get("candidates") or []}
    assert closing.target is None
    assert opening.payload["name"] == "Nicolas Berbigier"
    assert opening.payload["valid_from"] == "2013-03-21"
    assert opening.target_content_type.model == "organizationatlaspersonrole"
    assert opening.target_object_id is None
    assert opening.applied is False
    modified = event.extraction_proposals.get(action="update_officer", payload__role="Directeur général")
    assert modified.payload["name"] == "Lionel Baraban"
    assert modified.payload["first_name"] == "Lionel"
    assert modified.payload["last_name"] == "Baraban"
    assert event.extraction_proposals.filter(action="add_event").count() == 0

    for person_proposal in event.extraction_proposals.filter(action="add_person"):
        if (person_proposal.payload or {}).get("identity") == "ambiguous":
            choose_person(person_proposal, president.person_id)
    accept_proposals(event.extraction_proposals.filter(action="add_person"))
    closed = accept_proposal(closing)
    opened = accept_proposal(opening)
    president.refresh_from_db()

    assert closed == president
    assert president.valid_to == date(2013, 3, 21)
    assert opened.person.last_name == "Berbigier"
    assert opened.role == "Président"
    assert opened.valid_from == date(2013, 3, 21)
    assert opened.valid_to is None

    user = User.objects.create_superuser("ada", "ada@example.com", "password")
    client = Client()
    client.force_login(user)
    list_url = reverse("admin:django_organizationatlas_organizationatlasevent_changelist")
    listing = client.get(list_url).content.decode()
    assert "Extract" in listing
    assert 'name="action"' in listing
    assert 'name="_selected_action"' in listing
    response = client.post(
        list_url,
        {"action": "extract_selected_events", "_selected_action": [str(event.pk)]},
    )
    assert response.status_code == 302
    change_url = reverse(
        "admin:django_organizationatlas_organizationatlasevent_change",
        args=[event.pk],
    )
    change = client.get(change_url).content.decode()
    assert "Extract" in change
    extract_url = reverse(
        "admin:django_organizationatlas_organizationatlasevent_extract",
        args=[event.pk],
    )
    confirm = client.get(extract_url)
    assert confirm.status_code == 200
    confirm_html = confirm.content.decode()
    assert "Extract this event?" in confirm_html
    assert "Confirm with erase" in confirm_html
    extracted = client.post(extract_url, {"action": "confirm"})
    assert extracted.status_code == 302
    event.refresh_from_db()
    assert event.search_data["engine"] == "organizationatlas.extraction"
    modified = event.extraction_proposals.get(action="update_officer", payload__role="Directeur général")
    modified.payload = {"name": "stale", "role": "Directeur général"}
    modified.save(update_fields=["payload"])
    erased = client.post(extract_url, {"action": "erase"})
    assert erased.status_code == 302
    modified = event.extraction_proposals.get(action="update_officer", payload__role="Directeur général")
    assert modified.payload["name"] == "Lionel Baraban"


@pytest.mark.django_db
def test_leaving_officer_is_created_already_closed_when_missing():
    organization = OrganizationAtlasOrganization.objects.create(
        denomination="FAMOCO",
        code="527948814",
        source="INSEE",
        country_code="FR",
    )
    event = OrganizationAtlasEvent.objects.create(
        organization=organization,
        event_type="modification",
        title="Modifications diverses",
        date=date(2013, 3, 21),
        source="dilaopendata",
        country_code="FR",
        metadata={"listepersonnes": {"personne": {"administration": ADMINISTRATION}}},
    )

    extract_stored_event(event)
    closing = event.extraction_proposals.get(
        action="close_officer", payload__name="Lionel Brahami", payload__role="Président"
    )
    accept_proposal(event.extraction_proposals.get(action="add_person", payload__name="Lionel Brahami"))
    role = accept_proposal(closing)

    assert role.valid_to == date(2013, 3, 21)
    assert role.person.first_name == "Lionel"
    assert OrganizationAtlasPersonRole.objects.filter(organization=organization, role="Président").count() == 1
