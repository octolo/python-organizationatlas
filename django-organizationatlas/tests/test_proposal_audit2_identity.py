import pytest
from django.core.files.base import ContentFile

from django_organizationatlas.models import (
    OrganizationAtlasDocument,
    OrganizationAtlasEvent,
    OrganizationAtlasExtractionProposal,
    OrganizationAtlasOrganization,
    OrganizationAtlasPerson,
)
from django_organizationatlas.services.extraction import (
    extract_stored_document,
    extract_stored_event,
    reset_document_extraction,
    reset_event_extraction,
)
from django_organizationatlas.services.proposals import (
    ProposalReviewError,
    accept_proposal,
    accept_proposals,
    choose_person,
)


def _organization(code):
    return OrganizationAtlasOrganization.objects.create(
        denomination="ABC SAS",
        code=code,
        source="manual",
        country_code="FR",
    )


def _document(tmp_path, settings, text, organization, filename="notice.txt"):
    settings.MEDIA_ROOT = tmp_path
    document = OrganizationAtlasDocument(
        organization=organization,
        document_type="pv",
        title="Assemblée générale",
        source="manual",
        country_code="FR",
    )
    document.file.save(filename, ContentFile(text.encode()), save=True)
    return document


@pytest.mark.django_db
def test_officer_and_owner_share_one_person_proposal(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "M. Jean Dupont, directeur général. M. Jean Dupont détient 25 % du capital.",
        _organization("idp1"),
    )
    extract_stored_document(document)
    people = list(document.extraction_proposals.filter(action="add_person"))
    assert len(people) == 1
    assert people[0].fingerprint == "add_person:jean dupont"
    officer = document.extraction_proposals.get(action="add_officer")
    stakeholder = document.extraction_proposals.get(action="add_stakeholder")
    assert people[0].fingerprint in (officer.payload.get("depends_on") or [])
    assert people[0].fingerprint in (stakeholder.payload.get("depends_on") or [])


@pytest.mark.django_db
def test_unique_namesake_with_the_same_role_is_not_auto_matched(tmp_path, settings):
    organization = _organization("idp2")
    OrganizationAtlasPerson.objects.create(
        organization=organization,
        officer_or_owner="officer",
        person_kind="natural",
        first_name="Jean",
        last_name="Dupont",
        role="directeur général",
        source="manual",
        country_code="FR",
    )
    document = _document(tmp_path, settings, "M. Jean Dupont, directeur général.", organization)
    extract_stored_document(document)
    person = document.extraction_proposals.get(action="add_person")
    assert person.payload["identity"] == "ambiguous"
    with pytest.raises(ProposalReviewError):
        accept_proposal(person)


@pytest.mark.django_db
def test_choosing_one_homonym_mention_does_not_propagate_to_another(tmp_path, settings):
    organization = _organization("idp3")
    first = OrganizationAtlasPerson.objects.create(
        organization=organization,
        officer_or_owner="officer",
        person_kind="natural",
        first_name="Jean",
        last_name="Dupont",
        role="président",
        source="manual",
        country_code="FR",
    )
    OrganizationAtlasPerson.objects.create(
        organization=organization,
        officer_or_owner="officer",
        person_kind="natural",
        first_name="Jean",
        last_name="Dupont",
        role="directeur général",
        source="manual",
        country_code="FR",
    )
    document = _document(
        tmp_path,
        settings,
        "M. Jean Dupont est nommé président. Plus tard, M. Jean Dupont est nommé directeur général.",
        organization,
    )
    extract_stored_document(document)
    people = list(document.extraction_proposals.filter(action="add_person"))
    officers = list(document.extraction_proposals.filter(action="add_officer"))
    assert len(people) >= 1
    choose_person(people[0], first.pk)
    for officer in officers:
        officer.refresh_from_db()
        if officer.payload.get("mention_id") != people[0].payload.get("mention_id"):
            assert officer.payload.get("chosen_person_id") != first.pk


@pytest.mark.django_db
def test_two_meetings_same_day_in_one_document_stay_distinct(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "L'assemblée générale extraordinaire s'est tenue le 15 juin 2026. "
        "L'assemblée générale ordinaire s'est tenue le 15 juin 2026.",
        _organization("idp4"),
    )
    extract_stored_document(document)
    events = list(document.extraction_proposals.filter(action="add_event", title="assemblée générale"))
    assert len(events) == 2
    applied = [accept_proposal(proposal) for proposal in events]
    assert applied[0].pk != applied[1].pk
    assert OrganizationAtlasEvent.objects.filter(organization=document.organization).count() == 2


@pytest.mark.django_db
def test_reextraction_supersedes_a_pending_proposal_when_the_fact_changes(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "Le capital social a été augmenté d'un montant nominal de 4.000 euros.",
        _organization("idp5"),
    )
    extract_stored_document(document)
    original = document.extraction_proposals.get(action="add_event", title="augmentation de capital")
    result = dict(document.search_data)
    for fact in result.get("facts") or []:
        if fact.get("normalized_value") == "augmentation de capital":
            fact["modality"] = "authorized"
            fact["source_text"] = "L'assemblée autorise une augmentation de capital."
    for claim in result.get("claims") or []:
        if claim.get("predicate") == "mentioned" and claim.get("subject") == "augmentation de capital":
            claim["modality"] = "authorized"
            claim["source_text"] = "L'assemblée autorise une augmentation de capital."
    from django_organizationatlas.services.proposals import propose_from_extraction

    propose_from_extraction(document, result)
    original.refresh_from_db()
    assert original.payload.get("review_status") in {"superseded", "obsolete"}
    with pytest.raises(ProposalReviewError):
        accept_proposal(original)
    applicable = [
        proposal
        for proposal in document.extraction_proposals.filter(action="add_event", title="augmentation de capital")
        if (proposal.payload or {}).get("review_status") not in {"superseded", "obsolete"}
    ]
    assert applicable == []


@pytest.mark.django_db
def test_reset_keeps_representation_for_applied_proposals(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "M. Jean Dupont, directeur général. Situation trimestrielle au 30 septembre 2026.",
        _organization("idp6"),
    )
    extract_stored_document(document)
    accept_proposals(document.extraction_proposals.all())
    representation = document.search_data.get("representation")
    reset_document_extraction(document)
    document.refresh_from_db()
    assert document.extraction_proposals.filter(applied=True).exists()
    assert document.search_data.get("representation") == representation
    applied = document.extraction_proposals.filter(applied=True).first()
    assert applied.source_text


@pytest.mark.django_db
def test_rejected_nomination_still_creates_no_officer(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "La nomination de Jean Dupont comme président est rejetée.",
        _organization("idp7"),
    )
    extract_stored_document(document)
    assert document.extraction_proposals.filter(action="add_officer").count() == 0


@pytest.mark.django_db
def test_reapplying_an_applied_event_does_not_duplicate_it(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "Situation trimestrielle au 30 septembre 2026.",
        _organization("idp8"),
    )
    extract_stored_document(document)
    proposal = document.extraction_proposals.get(action="add_event")
    first = accept_proposal(proposal)
    second = accept_proposal(proposal)
    assert first.pk == second.pk
    assert OrganizationAtlasEvent.objects.filter(organization=document.organization).count() == 1
    extract_stored_document(document, force=True)
    assert OrganizationAtlasExtractionProposal.objects.filter(pk=proposal.pk, applied=True).exists()


@pytest.mark.django_db
def test_secretary_then_later_appointment_keeps_one_person_and_the_effective_date(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "Mme Marie Martin est désignée secrétaire de séance. "
        "Mme Marie Martin est nommée administratrice à compter du 1er juillet 2026.",
        _organization("idp9"),
    )
    extract_stored_document(document)
    people = list(document.extraction_proposals.filter(action="add_person"))
    officers = list(document.extraction_proposals.filter(action="add_officer"))
    secretary = [
        proposal
        for proposal in document.extraction_proposals.filter(action="keep_fact")
        if "secrétaire de séance" in str(proposal.source_text or proposal.title)
    ]

    assert len(people) == 1
    assert len(officers) == 1
    assert officers[0].payload["role"].casefold() == "administratrice"
    assert officers[0].payload.get("valid_from") == "2026-07-01"
    assert secretary
    accept_proposals(document.extraction_proposals.all())
    assert OrganizationAtlasPerson.objects.filter(organization=document.organization).count() == 1
    person = OrganizationAtlasPerson.objects.get(organization=document.organization)
    assert person.role.casefold() == "administratrice"
    assert str(person.valid_from) == "2026-07-01"


@pytest.mark.django_db
def test_two_same_day_nominations_stay_distinct_instances(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "M. Jean Dupont est nommé président. Mme Claire Bernard est nommée directeur général.",
        _organization("idp10"),
    )
    extract_stored_document(document)
    officers = list(document.extraction_proposals.filter(action="add_officer"))
    people = list(document.extraction_proposals.filter(action="add_person"))

    assert len(officers) == 2
    assert len(people) == 2
    assert { (officer.payload.get("name"), officer.payload.get("role")) for officer in officers } == {
        ("Jean Dupont", "président"),
        ("Claire Bernard", "directeur général"),
    }
    assert len({officer.fingerprint for officer in officers}) == 2
    accept_proposals(document.extraction_proposals.all())
    names = {
        (person.first_name, person.last_name, person.role.casefold())
        for person in OrganizationAtlasPerson.objects.filter(organization=document.organization)
    }
    assert names == {("Jean", "Dupont", "président"), ("Claire", "Bernard", "directeur général")}


@pytest.mark.django_db
def test_proposals_keep_representation_provenance(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "M. Jean Dupont, directeur général.",
        _organization("idp11"),
    )
    extract_stored_document(document)
    document.refresh_from_db()
    proposal = document.extraction_proposals.get(action="add_officer")
    representation = document.search_data.get("representation") or {}

    assert proposal.payload.get("representation_id") == representation.get("representation_id")
    assert proposal.payload.get("file_hash") == document.search_data.get("file_hash")
    assert proposal.payload.get("engine_version") == document.search_data.get("engine_version")
    assert proposal.payload.get("rule_version")
    assert proposal.payload.get("run_id")
    assert proposal.payload.get("claim_id")
    assert proposal.payload.get("evidence_id")


@pytest.mark.django_db
def test_event_reset_keeps_evidence_for_applied_proposals():
    organization = _organization("idp12")
    event = OrganizationAtlasEvent.objects.create(
        organization=organization,
        event_type="modification",
        title="Nomination",
        description="M. Jean Dupont est nommé président.",
        source="manual",
        country_code="FR",
    )
    extract_stored_event(event)
    accept_proposals(event.extraction_proposals.all())
    representation = event.search_data.get("representation")
    evidence = event.search_data.get("evidence")
    reset_event_extraction(event)
    event.refresh_from_db()

    assert event.extraction_proposals.filter(applied=True).exists()
    assert event.search_data.get("representation") == representation
    assert event.search_data.get("evidence") == evidence
    assert event.search_data.get("history_retained") is True
