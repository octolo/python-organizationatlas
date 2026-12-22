from datetime import date

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from django_organizationatlas.admin.timeline import TIMELINE_PAGE_SIZE
from django_organizationatlas.models import (
    OrganizationAtlasData,
    OrganizationAtlasDataType,
    OrganizationAtlasDocument,
    OrganizationAtlasEvent,
    OrganizationAtlasOrganization,
    OrganizationAtlasPerson,
    OrganizationAtlasTimeline,
)


def _organization():
    return OrganizationAtlasOrganization.objects.create(
        denomination="Boursorama",
        code="351058151",
        source="INSEE",
        country_code="FR",
    )


def _client():
    user = User.objects.create_superuser("ada", "ada@example.com", "password")
    client = Client()
    client.force_login(user)
    return client


def _timeline_url(organization, query=""):
    url = reverse(
        "admin:django_organizationatlas_organizationatlasorganization_timeline",
        args=[organization.pk],
    )
    if query:
        return f"{url}?{query}"
    return url


@pytest.mark.django_db
def test_timeline_queryset_unions_records_and_skips_documents_with_events():
    organization = _organization()
    OrganizationAtlasData.objects.create(
        organization=organization,
        data_type=OrganizationAtlasDataType.for_key("denomination"),
        value="BOURSORAMA",
        valid_from=date(2020, 1, 1),
        source="insee",
        country_code="FR",
    )
    document = OrganizationAtlasDocument.objects.create(
        organization=organization,
        document_type="bodacc",
        title="Depot des comptes",
        valid_from=date(2016, 7, 8),
        source="dila",
        country_code="FR",
    )
    OrganizationAtlasEvent.objects.create(
        organization=organization,
        event_type="dpc",
        title="Depot des comptes",
        valid_from=date(2016, 7, 8),
        document=document,
        source="dila",
        country_code="FR",
    )
    OrganizationAtlasDocument.objects.create(
        organization=organization,
        document_type="balo",
        title="Convocation",
        resume="Hidden resume text",
        valid_from=date(2005, 2, 16),
        source="dila",
        country_code="FR",
    )

    rows = list(OrganizationAtlasTimeline.objects.for_organization(organization))

    assert [row.kind for row in rows] == ["document", "event", "data"]
    assert rows[0].value == "Convocation"
    assert rows[0].data_reference == ""
    assert rows[1].value == "Depot des comptes"
    assert rows[2].value == "BOURSORAMA"
    assert OrganizationAtlasTimeline.objects.for_organization(organization).count() == 3
    assert OrganizationAtlasTimeline.objects.for_organization(organization)[1].kind == "event"

    html = _client().get(_timeline_url(organization)).content.decode()
    assert "Convocation" in html
    assert "Hidden resume text" not in html


@pytest.mark.django_db
def test_timeline_lists_a_mandate_start_and_end():
    organization = _organization()
    OrganizationAtlasPerson.objects.create(
        organization=organization,
        officer_or_owner="officer",
        first_name="Alice",
        last_name="Martin",
        role="Président de SAS",
        valid_from=date(2019, 6, 1),
        valid_to=date(2024, 3, 1),
        source="inpi",
        country_code="FR",
    )
    OrganizationAtlasPerson.objects.create(
        organization=organization,
        officer_or_owner="officer",
        first_name="Jean",
        last_name="Dupont",
        role="Administrateur",
        valid_from=date(2021, 1, 15),
        source="inpi",
        country_code="FR",
    )

    rows = list(OrganizationAtlasTimeline.objects.for_organization(organization))

    assert [(row.start_at, row.kind, row.data_type, row.value) for row in rows] == [
        (date(2019, 6, 1), "mandate_start", "Mandate start", "Alice Martin — Président de SAS"),
        (date(2021, 1, 15), "mandate_start", "Mandate start", "Jean Dupont — Administrateur"),
        (date(2024, 3, 1), "mandate_end", "Mandate end", "Alice Martin — Président de SAS"),
    ]
    html = _client().get(_timeline_url(organization)).content.decode()
    assert "Mandate start" in html
    assert "Mandate end" in html
    assert "Alice Martin — Président de SAS" in html
    assert "2019-06-01" in html
    assert "2024-03-01" in html


@pytest.mark.django_db
def test_timeline_page_is_paginated_and_scrollable():
    organization = _organization()
    data_type = OrganizationAtlasDataType.for_key("ape")
    for index in range(TIMELINE_PAGE_SIZE + 1):
        OrganizationAtlasData.objects.create(
            organization=organization,
            data_type=data_type,
            value=f"code-{index:02d}",
            valid_from=date(2020, 1, 1),
            valid_to=date(2020, 1, 2),
            source="insee",
            country_code="FR",
        )
    client = _client()

    first = client.get(_timeline_url(organization))
    html = first.content.decode()
    assert first.status_code == 200
    assert html.count('<div class="oa-timeline__entry">') == TIMELINE_PAGE_SIZE
    assert "Scroll to load more" in html
    assert 'data-jump="prev"' in html
    assert 'data-jump="next"' in html
    assert "code-00" in html
    assert f"code-{TIMELINE_PAGE_SIZE:02d}" not in html

    second = client.get(_timeline_url(organization, "p=2"))
    second_html = second.content.decode()
    assert second_html.count('<div class="oa-timeline__entry">') == 1
    assert f"code-{TIMELINE_PAGE_SIZE:02d}" in second_html

    partial = client.get(_timeline_url(organization, "p=2&partial=1"))
    assert partial.status_code == 200
    assert partial["X-Timeline-Next"] == ""
    assert f"code-{TIMELINE_PAGE_SIZE:02d}" in partial.content.decode()
    assert "oa-timeline__item" in partial.content.decode()


@pytest.mark.django_db
def test_timeline_places_a_document_on_its_date_when_valid_from_is_empty():
    organization = _organization()
    OrganizationAtlasDocument.objects.create(
        organization=organization,
        document_type="balo",
        title="Comptes annuels",
        date=date(2016, 11, 9),
        source="dila",
        country_code="FR",
    )

    rows = list(OrganizationAtlasTimeline.objects.for_organization(organization))

    assert len(rows) == 1
    assert rows[0].start_at == date(2016, 11, 9)


@pytest.mark.django_db
def test_timeline_search_filters_each_source_and_keeps_the_query():
    organization = _organization()
    OrganizationAtlasData.objects.create(
        organization=organization,
        data_type=OrganizationAtlasDataType.for_key("denomination"),
        value="BOURSORAMA",
        valid_from=date(2020, 1, 1),
        source="insee",
        country_code="FR",
    )
    OrganizationAtlasEvent.objects.create(
        organization=organization,
        event_type="modification",
        title="Changement de dirigeant",
        description="Nomination du president",
        valid_from=date(2018, 3, 4),
        source="dilaopendata",
        country_code="FR",
    )
    OrganizationAtlasDocument.objects.create(
        organization=organization,
        document_type="balo",
        title="Comptes annuels",
        valid_from=date(2016, 11, 9),
        source="dila",
        country_code="FR",
    )
    OrganizationAtlasDocument.objects.create(
        organization=organization,
        document_type="legal_document",
        title="Statuts mis a jour",
        valid_from=date(2024, 9, 18),
        source="inpi",
        country_code="FR",
    )

    rows = list(OrganizationAtlasTimeline.objects.for_organization(organization).search_text("statuts"))
    assert [row.value for row in rows] == ["Statuts mis a jour"]

    client = _client()
    html = client.get(_timeline_url(organization, "q=comptes&order=desc")).content.decode()
    assert "Comptes annuels" in html
    assert "Statuts mis a jour" not in html
    assert "BOURSORAMA" not in html
    assert 'id="changelist-search"' in html
    assert 'id="searchbar"' in html
    assert 'value="comptes"' in html
    assert "q=comptes" in html
    assert 'name="order" value="desc"' in html

    empty = client.get(_timeline_url(organization, "q=introuvable")).content.decode()
    assert "No timeline entry matches this search." in empty
    assert "Comptes annuels" not in empty

    dated = client.get(_timeline_url(organization, "start_at__year=2016")).content.decode()
    assert "Comptes annuels" in dated
    assert "Statuts mis a jour" not in dated
    assert "BOURSORAMA" not in dated
    assert 'id="changelist-filter"' in dated


@pytest.mark.django_db
def test_timeline_order_can_be_reversed():
    organization = _organization()
    OrganizationAtlasDocument.objects.create(
        organization=organization,
        document_type="balo",
        title="Old notice",
        valid_from=date(2005, 2, 16),
        source="dila",
        country_code="FR",
    )
    OrganizationAtlasData.objects.create(
        organization=organization,
        data_type=OrganizationAtlasDataType.for_key("denomination"),
        value="BOURSORAMA",
        valid_from=date(2020, 1, 1),
        source="insee",
        country_code="FR",
    )
    rows = list(
        OrganizationAtlasTimeline.objects.for_organization(organization).order_by(
            "-start_at", "-entry_type", "-kind", "-source_id"
        )
    )
    assert [row.value for row in rows] == ["BOURSORAMA", "Old notice"]

    client = _client()
    html = client.get(_timeline_url(organization, "order=desc")).content.decode()
    assert html.index("Newest first") < html.index("Old notice")
    assert html.index("BOURSORAMA") < html.index("Old notice")
    assert "order=desc" in html
    assert 'aria-current="true"' in html

    partial = client.get(_timeline_url(organization, "order=desc&partial=1"))
    assert partial.status_code == 200
    assert partial.content.decode().index("BOURSORAMA") < partial.content.decode().index("Old notice")
