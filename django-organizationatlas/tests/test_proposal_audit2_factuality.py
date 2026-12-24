import pytest
from django.core.files.base import ContentFile

from django_organizationatlas.models import OrganizationAtlasDocument, OrganizationAtlasOrganization
from django_organizationatlas.services.extraction import extract_stored_document
from organizationatlas.extraction import ai as extraction_ai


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


def _enable_ai(settings, monkeypatch, extracted):
    settings.ORGANIZATIONATLAS_AI_ENABLED = True
    settings.ORGANIZATIONATLAS_EXTRACTION_MODE = "hybrid"

    def fake_run(intent, instruction, pages, **kwargs):
        return ({"extracted": extracted}, "fake", False, False)

    monkeypatch.setattr(extraction_ai, "_run_intent", fake_run)
    monkeypatch.setattr(
        "django_organizationatlas.services.extraction.summarize_pages",
        lambda *args, **kwargs: "",
    )


def _actions(document):
    return list(document.extraction_proposals.values_list("action", "title"))


@pytest.mark.django_db
def test_f01_unknown_mandate_does_not_create_an_officer_proposal(tmp_path, settings, monkeypatch):
    text = "Jean Dupont pourrait être nommé président."
    _enable_ai(
        settings,
        monkeypatch,
        {
            "claims": [
                {
                    "subject": "Jean Dupont",
                    "predicate": "appointed_as",
                    "object": "président",
                    "modality": "unknown",
                    "source_text": text,
                    "page": 1,
                }
            ]
        },
    )
    document = _document(tmp_path, settings, text, _organization("f01"))
    extract_stored_document(document)
    assert document.extraction_proposals.filter(action="add_officer").count() == 0
    kept = [
        proposal
        for proposal in document.extraction_proposals.filter(action="keep_fact")
        if (proposal.payload or {}).get("predicate") == "appointed_as"
        or "président" in (proposal.title or "")
        or "Jean Dupont" in (proposal.source_text or "")
    ]
    assert kept


@pytest.mark.django_db
def test_f02_rejected_officer_list_does_not_create_an_officer_proposal(tmp_path, settings, monkeypatch):
    text = "La nomination de Jean Dupont comme président est rejetée."
    _enable_ai(
        settings,
        monkeypatch,
        {
            "officers": [
                {
                    "name": "Jean Dupont",
                    "role": "président",
                    "mandate": "appointed",
                    "source_text": text,
                    "page": 1,
                }
            ]
        },
    )
    document = _document(tmp_path, settings, text, _organization("f02"))
    extract_stored_document(document)
    assert document.extraction_proposals.filter(action="add_officer").count() == 0


@pytest.mark.django_db
def test_f03_authorized_capital_increase_does_not_create_an_event_proposal(tmp_path, settings, monkeypatch):
    text = "L'assemblée autorise le président à augmenter le capital."
    _enable_ai(
        settings,
        monkeypatch,
        {
            "entities": [
                {
                    "kind": "event",
                    "name": "augmentation de capital",
                    "modality": "actual",
                    "source_text": text,
                    "page": 1,
                }
            ]
        },
    )
    document = _document(tmp_path, settings, text, _organization("f03"))
    extract_stored_document(document)
    titles = list(document.extraction_proposals.filter(action="add_event").values_list("title", flat=True))
    assert "augmentation de capital" not in titles


@pytest.mark.django_db
def test_f04_negated_holding_does_not_create_a_stakeholder(tmp_path, settings, monkeypatch):
    text = "Jean Dupont ne détient pas 25 % du capital."
    _enable_ai(
        settings,
        monkeypatch,
        {
            "stakeholders": [
                {
                    "name": "Jean Dupont",
                    "percentage": "25",
                    "source_text": text,
                    "page": 1,
                }
            ]
        },
    )
    document = _document(tmp_path, settings, text, _organization("f04"))
    extract_stored_document(document)
    assert document.extraction_proposals.filter(action="add_stakeholder").count() == 0


@pytest.mark.django_db
def test_f05_voting_rights_are_not_stored_as_capital_holdings(tmp_path, settings, monkeypatch):
    text = "Jean Dupont détient 25 % du capital et 40 % des droits de vote."
    _enable_ai(
        settings,
        monkeypatch,
        {
            "stakeholders": [
                {
                    "name": "Jean Dupont",
                    "percentage": "25",
                    "basis": "capital",
                    "source_text": text,
                    "page": 1,
                },
                {
                    "name": "Jean Dupont",
                    "percentage": "40",
                    "basis": "voting_rights",
                    "source_text": text,
                    "page": 1,
                },
            ]
        },
    )
    document = _document(tmp_path, settings, text, _organization("f05"))
    extract_stored_document(document)
    stakeholders = list(document.extraction_proposals.filter(action="add_stakeholder"))
    assert len(stakeholders) == 1
    assert stakeholders[0].payload["percentage"] == "25"
    assert stakeholders[0].payload.get("basis") == "capital"
    voting = [
        proposal
        for proposal in document.extraction_proposals.filter(action="keep_fact")
        if (proposal.payload or {}).get("basis") == "voting_rights"
        or (proposal.payload or {}).get("object") == "40"
    ]
    assert voting


@pytest.mark.django_db
def test_f06_bare_meeting_mention_does_not_create_an_event_proposal(tmp_path, settings):
    document = _document(tmp_path, settings, "Assemblée générale.", _organization("f06"))
    extract_stored_document(document)
    titles = list(document.extraction_proposals.filter(action="add_event").values_list("title", flat=True))
    assert "assemblée générale" not in titles


@pytest.mark.django_db
@pytest.mark.django_db
def test_officer_list_does_not_override_an_unsupported_claim(tmp_path, settings):
    document = _document(
        tmp_path,
        settings,
        "Jean Dupont pourrait être nommé président.",
        _organization("claim1"),
    )
    extract_stored_document(document)
    result = dict(document.search_data)
    result["officers"] = [
        {
            "name": "Jean Dupont",
            "role": "président",
            "mandate": "appointed",
            "source_text": "Jean Dupont pourrait être nommé président.",
            "source_page": 1,
        }
    ]
    from django_organizationatlas.services.proposals import propose_from_extraction

    propose_from_extraction(document, result)
    assert document.extraction_proposals.filter(action="add_officer").count() == 0
    kept = [
        proposal
        for proposal in document.extraction_proposals.filter(action="keep_fact")
        if (proposal.payload or {}).get("predicate") in {"appointed_as", "holds_role"}
        or "Jean Dupont" in (proposal.source_text or "")
    ]
    assert kept


@pytest.mark.django_db
def test_attested_holding_and_officer_still_create_proposals(tmp_path, settings, monkeypatch):
    text = "Claire Bernard est nommée présidente. Paul Durand détient 12,5 % du capital."
    _enable_ai(
        settings,
        monkeypatch,
        {
            "officers": [
                {
                    "name": "Claire Bernard",
                    "role": "présidente",
                    "mandate": "appointed",
                    "source_text": "Claire Bernard est nommée présidente.",
                    "page": 1,
                }
            ],
            "stakeholders": [
                {
                    "name": "Paul Durand",
                    "percentage": "12.5",
                    "basis": "capital",
                    "source_text": "Paul Durand détient 12,5 % du capital.",
                    "page": 1,
                }
            ],
        },
    )
    document = _document(tmp_path, settings, text, _organization("pos1"))
    extract_stored_document(document)
    assert document.extraction_proposals.filter(action="add_officer", payload__name="Claire Bernard").exists()
    stakeholder = document.extraction_proposals.get(action="add_stakeholder")
    assert stakeholder.payload["name"] == "Paul Durand"
    assert _actions(document)
