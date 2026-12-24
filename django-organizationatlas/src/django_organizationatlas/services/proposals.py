"""Turn extracted facts into proposals and apply an accepted proposal."""

import re
from decimal import Decimal, InvalidOperation
from graphlib import CycleError, TopologicalSorter

from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.utils import timezone

from ..models import (
    OrganizationAtlasDocument,
    OrganizationAtlasEvent,
    OrganizationAtlasExtractionProposal,
    OrganizationAtlasPerson,
    OrganizationAtlasReference,
    OrganizationAtlasStakeholderRelation,
)
from .capabilities import capability_for
from .documents import _as_date

_CIVILITY = re.compile(
    r"^(?:m|mr|mme|mlle|monsieur|madame|mademoiselle)\.?\s+",
    flags=re.IGNORECASE,
)


def propose_from_extraction(document, result: dict) -> int:
    """Create pending proposals for events, officers and stakeholders."""
    return _store_proposals(
        result,
        extracted_from=document,
        organization=document.organization,
        source=document.source,
        country_code=document.country_code,
        event_date=document.date.isoformat() if document.date else "",
        include_events=True,
    )


def propose_from_event(event, result: dict) -> int:
    """Create pending officer and stakeholder proposals from an event."""
    event_date = ""
    if event.date:
        event_date = event.date.isoformat()
    elif event.valid_from:
        event_date = event.valid_from.isoformat()
    return _store_proposals(
        result,
        extracted_from=event,
        organization=event.organization,
        source=event.source,
        country_code=event.country_code,
        event_date=event_date,
        include_events=False,
    )


class ProposalReviewError(ValueError):
    """The proposal cannot be applied in its current review state."""


def accept_proposal(proposal: OrganizationAtlasExtractionProposal, *, force: bool = False):
    """Create or update the target record and mark the proposal applied."""
    if proposal.applied and not force:
        return proposal.target
    with transaction.atomic():
        locked = OrganizationAtlasExtractionProposal.objects.select_for_update().get(pk=proposal.pk)
        if locked.applied and not force:
            return locked.target
        _ensure_applicable(locked)
        target = _apply(locked)
        locked.payload = _stamp_review(locked)
        locked.applied = True
        locked.target = target
        locked.save(update_fields=["payload", "applied", "target_content_type", "target_object_id", "updated_at"])
    proposal.refresh_from_db()
    refresh_proposal_coverage(proposal.extracted_from)
    return target


def accept_proposals(proposals) -> list:
    """Apply proposals in dependency order."""
    ordered = _ordered_proposals(list(proposals))
    return [accept_proposal(proposal) for proposal in ordered]


def reject_proposal(
    proposal: OrganizationAtlasExtractionProposal, *, reason: str = ""
) -> OrganizationAtlasExtractionProposal:
    """Mark a proposal as rejected without writing business records."""
    if proposal.applied:
        raise ProposalReviewError("An applied proposal cannot be rejected.")
    payload = _stamp_review(proposal)
    payload["review_status"] = "rejected"
    if reason:
        payload["reject_reason"] = reason
    proposal.payload = payload
    proposal.save(update_fields=["payload", "updated_at"])
    _block_dependents(proposal)
    refresh_proposal_coverage(proposal.extracted_from)
    return proposal


def change_destination(
    proposal: OrganizationAtlasExtractionProposal,
    action: str,
) -> OrganizationAtlasExtractionProposal:
    """Move a pending proposal to another registered destination."""
    from .capabilities import compatible_destinations

    if proposal.applied:
        raise ProposalReviewError("An applied proposal cannot change destination.")
    if action not in compatible_destinations(proposal.action):
        raise ProposalReviewError("This destination is not compatible with the proposal.")
    payload = _stamp_review(proposal)
    payload["previous_action"] = proposal.action
    payload["capability"] = action
    payload["destination"] = capability_for(action).get("destination") or action
    proposal.action = action
    proposal.payload = payload
    proposal.save(update_fields=["action", "payload", "updated_at"])
    if proposal.extracted_from is not None:
        _link_group(proposal.extracted_from)
        proposal.refresh_from_db()
    refresh_proposal_coverage(proposal.extracted_from)
    return proposal


_PROMPT_EXAMPLE_LIMIT = 8
_PROMPT_EXAMPLE_FIELDS = ("name", "role", "event_type", "title", "date")


def review_examples(queryset=None) -> list[dict]:
    """Return stored review decisions for later evaluation."""
    rows = []
    proposals = queryset if queryset is not None else OrganizationAtlasExtractionProposal.objects.all()
    for proposal in proposals:
        payload = proposal.payload or {}
        if payload.get("review_status") not in {"rejected", "blocked"} and not payload.get("chosen_person_id"):
            if not payload.get("previous_action"):
                continue
        rows.append(
            {
                "proposal_id": proposal.pk,
                "action": proposal.action,
                "original_payload": payload.get("original_payload") or {},
                "review_status": payload.get("review_status") or "pending",
                "reject_reason": payload.get("reject_reason") or "",
                "chosen_person_id": payload.get("chosen_person_id"),
                "previous_action": payload.get("previous_action") or "",
            }
        )
    return rows


def prompt_review_examples(*, organization, exclude=None, limit: int = _PROMPT_EXAMPLE_LIMIT) -> list[dict]:
    """Return compact review decisions that can be sent as prompt hints."""
    proposals = OrganizationAtlasExtractionProposal.objects.filter(organization=organization).order_by("-updated_at")
    if exclude is not None:
        content_type = ContentType.objects.get_for_model(exclude)
        proposals = proposals.exclude(content_type=content_type, object_id=exclude.pk)
    examples = []
    for row in review_examples(proposals):
        if (
            row.get("review_status") != "rejected"
            and not row.get("previous_action")
            and not row.get("chosen_person_id")
        ):
            continue
        original = row.get("original_payload") or {}
        example = {
            "action": row.get("action") or "",
            "review_status": row.get("review_status") or "",
            "reject_reason": row.get("reject_reason") or "",
            "previous_action": row.get("previous_action") or "",
        }
        if row.get("chosen_person_id"):
            example["identity"] = "chosen"
        for field in _PROMPT_EXAMPLE_FIELDS:
            value = original.get(field)
            if value:
                example[field] = value
        examples.append(example)
        if len(examples) >= limit:
            break
    return examples


def choose_person(proposal: OrganizationAtlasExtractionProposal, person_id: int) -> OrganizationAtlasExtractionProposal:
    """Confirm the identity candidate chosen during review."""
    if proposal.applied:
        raise ProposalReviewError("An applied proposal cannot change identity.")
    payload = _stamp_review(proposal)
    candidates = payload.get("candidates") or []
    allowed = {int(item["id"]) for item in candidates if item.get("id")}
    person = OrganizationAtlasPerson.objects.filter(pk=person_id, organization=proposal.organization).first()
    if person is None or (allowed and person.pk not in allowed):
        raise ProposalReviewError("The chosen person is not a candidate for this proposal.")
    payload["chosen_person_id"] = person.pk
    payload["identity"] = "matched"
    payload["matched_person_id"] = person.pk
    if payload.get("review_status") == "blocked":
        payload["review_status"] = "pending"
    proposal.payload = payload
    proposal.target = person
    proposal.save(update_fields=["payload", "target_content_type", "target_object_id", "updated_at"])
    refresh_proposal_coverage(proposal.extracted_from)
    return proposal


def refresh_proposal_coverage(source) -> None:
    """Refresh proposal review metrics on the extracted source."""
    if source is None:
        return
    from .extraction import store_proposal_coverage

    source.refresh_from_db(fields=["search_data"])
    store_proposal_coverage(source, source.search_data if isinstance(source.search_data, dict) else {})


def _stamp_review(proposal: OrganizationAtlasExtractionProposal) -> dict:
    payload = dict(proposal.payload or {})
    if payload.get("reviewed_at"):
        return payload
    now = timezone.now()
    payload["reviewed_at"] = now.isoformat()
    created = proposal.created_at
    if created is not None:
        payload["review_ms"] = max(int((now - created).total_seconds() * 1000), 0)
    return payload


def _store_proposals(
    result: dict,
    *,
    extracted_from,
    organization,
    source: str,
    country_code: str,
    event_date: str,
    include_events: bool,
) -> int:
    created = 0
    content_type = ContentType.objects.get_for_model(extracted_from)
    document = extracted_from if isinstance(extracted_from, OrganizationAtlasDocument) else None
    group_id = f"{content_type.model}:{extracted_from.pk}"
    for proposal in _proposal_rows(result, event_date=event_date, include_events=include_events, document=document):
        proposal = _with_review(proposal, organization, group_id)
        targets = _target_fields(proposal, organization, document)
        if (proposal.get("payload") or {}).get("identity") == "ambiguous":
            targets["target_object_id"] = None
        _proposal, was_created = OrganizationAtlasExtractionProposal.objects.get_or_create(
            content_type=content_type,
            object_id=extracted_from.pk,
            fingerprint=proposal["fingerprint"],
            defaults={
                "organization": organization,
                "source": source,
                "country_code": country_code,
                **proposal,
                **targets,
            },
        )
        if was_created:
            created += 1
    _link_group(extracted_from)
    return created


def _proposal_rows(result: dict, *, event_date: str, include_events: bool, document) -> list[dict]:
    rows = []
    if include_events and document is not None:
        rows.extend(_event_proposals(document, result))
    officers = _officer_proposals(result, event_date)
    stakeholders = _stakeholder_proposals(result)
    rows.extend(_person_proposals(officers, stakeholders))
    rows.extend(officers)
    rows.extend(stakeholders)
    rows.extend(_unclassified_proposals(result, rows))
    return rows


def _event_proposals(document, result: dict) -> list[dict]:
    dates = {
        relation["source"]: relation
        for relation in result.get("relations") or []
        if relation.get("relation_type") == "dated" and relation.get("status") == "resolved"
    }
    rows = []
    seen = set()
    grouped: dict[str, list[dict]] = {}
    for fact in result.get("facts") or []:
        if fact.get("category") != "event":
            continue
        event = str(fact.get("normalized_value") or "")
        if event:
            grouped.setdefault(event, []).append(fact)
    for event, facts in grouped.items():
        actual = [fact for fact in facts if _event_is_actual(fact)]
        if not actual or event in seen:
            continue
        seen.add(event)
        fact = actual[0]
        relation = dates.get(event) or {}
        if relation and not _event_is_actual(relation):
            relation = {}
        event_date = relation.get("target") or (document.date.isoformat() if document.date else "")
        rows.append(
            {
                "action": "add_event",
                "title": event[:255],
                "fingerprint": f"add_event:{event}:{event_date}",
                "source_page": fact.get("source_page"),
                "source_text": relation.get("source_text") or fact.get("source_text") or "",
                "payload": {
                    "event_type": event[:100],
                    "title": (relation.get("source_text") or event)[:255],
                    "date": event_date,
                    "description": fact.get("source_text") or "",
                },
            }
        )
    return rows


def _event_is_actual(item: dict) -> bool:
    return str(item.get("modality") or "actual") in {"actual", "decided"}


def _person_proposals(officers: list[dict], stakeholders: list[dict]) -> list[dict]:
    rows = []
    seen = set()
    for proposal in [*officers, *stakeholders]:
        source_payload = proposal.get("payload") or {}
        name = str(source_payload.get("name") or "").strip()
        kind = "owner" if proposal.get("action") == "add_stakeholder" else "officer"
        person_payload = {
            "name": name,
            "person_kind": source_payload.get("person_kind") or "natural",
            "first_name": source_payload.get("first_name") or "",
            "last_name": source_payload.get("last_name") or "",
            "denomination": source_payload.get("denomination") or "",
            "officer_or_owner": kind,
            "role": source_payload.get("role") or "",
        }
        key = (_normalized_person_name(person_payload), kind)
        if not name or not key[0] or key in seen:
            continue
        seen.add(key)
        rows.append(
            {
                "action": "add_person",
                "title": name[:255],
                "fingerprint": f"add_person:{key[0]}:{kind}",
                "source_page": proposal.get("source_page"),
                "source_text": proposal.get("source_text") or "",
                "payload": person_payload,
            }
        )
    return rows


def _unclassified_proposals(result: dict, rows: list[dict]) -> list[dict]:
    used = {str(row.get("source_text") or "") for row in rows}
    proposals = []
    seen = set()
    for fact in result.get("facts") or []:
        category = str(fact.get("category") or "")
        if category in {"person", "organization", "event", "role", "percentage"}:
            continue
        source_text = str(fact.get("source_text") or "")
        value = str(fact.get("normalized_value") or fact.get("value") or "")
        key = f"{category}:{value}:{fact.get('source_page')}"
        if not value or key in seen or source_text in used:
            continue
        seen.add(key)
        proposals.append(
            {
                "action": "keep_fact",
                "title": f"{category}: {value}"[:255],
                "fingerprint": f"keep_fact:{key}",
                "source_page": fact.get("source_page"),
                "source_text": source_text,
                "payload": {
                    "category": category,
                    "value": value,
                    "modality": fact.get("modality") or "",
                },
            }
        )
    return proposals


def _is_ephemeral_role(role: str) -> bool:
    return str(role or "").strip().casefold() in {
        "secrétaire de séance",
        "secretaire de seance",
        "invité",
        "invite",
        "scrutateur",
    }


def _officer_proposals(result: dict, event_date: str) -> list[dict]:
    officers = result.get("officers") or []
    if officers:
        return [proposal for officer in officers if (proposal := _structured_officer_proposal(officer, event_date))]
    rows = []
    for relation in result.get("relations") or []:
        if relation.get("relation_type") != "holds_role" or relation.get("status") != "resolved":
            continue
        name = str(relation.get("source") or "").strip()
        role = str(relation.get("target") or "").strip()
        if not name or not role or _is_ephemeral_role(role):
            continue
        rows.append(
            {
                "action": "add_officer",
                "title": f"{role} — {name}"[:255],
                "fingerprint": f"add_officer:{name}:{role}",
                "source_page": relation.get("source_page"),
                "source_text": relation.get("source_text") or "",
                "payload": {"name": name, "role": role},
            }
        )
    return rows


def _structured_officer_proposal(officer: dict, event_date: str) -> dict:
    name = str(officer.get("name") or "").strip()
    role = str(officer.get("role") or "").strip()
    if _is_ephemeral_role(role):
        return {}
    mandate = str(officer.get("mandate") or "current")
    action = {"leaving": "close_officer", "modified": "update_officer"}.get(mandate, "add_officer")
    payload = {
        "name": name,
        "role": role,
        "person_kind": officer.get("person_kind") or "natural",
        "first_name": officer.get("first_name") or "",
        "last_name": officer.get("last_name") or "",
        "denomination": officer.get("denomination") or "",
        "representative": officer.get("representative") or "",
        "mandate": mandate,
    }
    if mandate == "leaving":
        payload["valid_to"] = event_date
        title = f"{role} partant — {name}"
    elif mandate == "appointed":
        payload["valid_from"] = event_date
        title = f"{role} — {name}"
    else:
        title = f"{role} — {name}"
    return {
        "action": action,
        "title": title[:255],
        "fingerprint": f"{action}:{name}:{role}:{mandate}:{event_date}",
        "source_page": officer.get("source_page"),
        "source_text": officer.get("source_text") or "",
        "payload": payload,
    }


def _stakeholder_proposals(result: dict) -> list[dict]:
    names = [fact for fact in result.get("facts") or [] if fact.get("category") in {"person", "organization"}]
    rows = []
    for fact in result.get("facts") or []:
        if fact.get("category") != "percentage":
            continue
        excerpt = str(fact.get("source_text") or "")
        matched = [item for item in names if str(item.get("normalized_value") or "") in excerpt]
        if len(matched) != 1:
            continue
        name = str(matched[0].get("normalized_value") or "").strip()
        percentage = str(fact.get("normalized_value") or "")
        rows.append(
            {
                "action": "add_stakeholder",
                "title": f"{name} — {percentage}%"[:255],
                "fingerprint": f"add_stakeholder:{name}:{percentage}",
                "source_page": fact.get("source_page"),
                "source_text": excerpt,
                "payload": {
                    "name": name,
                    "percentage": percentage,
                    "person_kind": "legal" if matched[0].get("category") == "organization" else "natural",
                },
            }
        )
    return rows


def _ensure_applicable(proposal: OrganizationAtlasExtractionProposal) -> None:
    payload = proposal.payload or {}
    status = payload.get("review_status")
    if status == "rejected":
        raise ProposalReviewError("A rejected proposal cannot be applied.")
    if status == "blocked":
        raise ProposalReviewError("A blocked proposal cannot be applied.")
    if status == "conflict":
        raise ProposalReviewError("A conflicting proposal cannot be applied.")
    if payload.get("identity") == "ambiguous" and not payload.get("chosen_person_id"):
        resolved = proposal.action in {"add_officer", "close_officer", "update_officer", "add_stakeholder"}
        if not resolved or _applied_person(proposal) is None:
            raise ProposalReviewError("An ambiguous identity needs a chosen person before it can be applied.")
    for dependency in _dependency_proposals(proposal):
        dep_status = (dependency.payload or {}).get("review_status")
        if dep_status in {"rejected", "blocked"}:
            raise ProposalReviewError("A dependent proposal cannot be applied after a prerequisite was rejected.")
        if not dependency.applied:
            raise ProposalReviewError("Apply dependent proposals first.")


def _with_review(proposal: dict, organization, group_id: str) -> dict:
    payload = dict(proposal.get("payload") or {})
    payload.setdefault("review_status", "pending")
    payload["group_id"] = group_id
    if proposal.get("action") in {"add_person", "add_officer", "close_officer", "update_officer", "add_stakeholder"}:
        payload.update(_identity_review(organization, payload, proposal.get("action")))
    proposal = {**proposal, "payload": payload}
    return proposal


def _identity_review(organization, payload: dict, action: str) -> dict:
    if action == "add_person":
        kind = str(payload.get("officer_or_owner") or "officer")
    else:
        kind = "owner" if action == "add_stakeholder" else "officer"
    matches = _people_named(organization, payload, kind)
    role = str(payload.get("role") or "").strip()
    role_matches = [person for person in matches if not role or person.role.casefold() == role.casefold()]
    candidates = [
        {
            "id": person.pk,
            "name": person.full_name,
            "role": person.role,
            "kind": person.officer_or_owner,
        }
        for person in matches
    ]
    if len(matches) > 1 and len(role_matches) != 1:
        return {"identity": "ambiguous", "candidates": candidates}
    if len(role_matches) == 1 or len(matches) == 1:
        chosen = role_matches[0] if len(role_matches) == 1 else matches[0]
        return {"identity": "matched", "candidates": candidates, "matched_person_id": chosen.pk}
    return {"identity": "new", "candidates": []}


def _people_named(organization, payload: dict, kind: str) -> list[OrganizationAtlasPerson]:
    wanted = _normalized_person_name(payload)
    if not wanted:
        return []
    people = OrganizationAtlasPerson.objects.filter(organization=organization, officer_or_owner=kind)
    return [person for person in people if _normalized_existing_name(person) == wanted]


def _normalized_person_name(payload: dict) -> str:
    person_kind = str(payload.get("person_kind") or "natural")
    if person_kind == "legal":
        return _normalize_name(payload.get("denomination") or payload.get("name") or "")
    first = str(payload.get("first_name") or "").strip()
    last = str(payload.get("last_name") or "").strip()
    if first or last:
        return _normalize_name(f"{first} {last}")
    return _normalize_name(payload.get("name") or "")


def _normalized_existing_name(person: OrganizationAtlasPerson) -> str:
    if person.person_kind == "legal":
        return _normalize_name(person.denomination or person.full_name)
    return _normalize_name(person.full_name)


def _normalize_name(value: str) -> str:
    text = " ".join(str(value or "").casefold().split())
    return _CIVILITY.sub("", text)


def _apply(proposal: OrganizationAtlasExtractionProposal):
    if proposal.action == "add_person":
        return _apply_person(proposal, str((proposal.payload or {}).get("officer_or_owner") or "officer"))
    if proposal.action == "keep_fact":
        return None
    if proposal.action == "add_event":
        return _apply_event(proposal)
    if proposal.action == "add_officer":
        return _apply_officer(proposal, close=False)
    if proposal.action == "close_officer":
        return _apply_officer(proposal, close=True)
    if proposal.action == "update_officer":
        return _apply_officer(proposal, close=False)
    if proposal.action == "add_stakeholder":
        return _apply_stakeholder(proposal)
    raise ValueError(f"Unknown proposal action: {proposal.action}")


def _apply_event(proposal: OrganizationAtlasExtractionProposal) -> OrganizationAtlasEvent:
    payload = proposal.payload or {}
    event_date = _as_date(payload.get("date"))
    document = _proposal_document(proposal)
    existing = proposal.target if isinstance(proposal.target, OrganizationAtlasEvent) else None
    if existing is None:
        existing = _matching_event(proposal, document)
    if existing:
        _attach_event_source(existing, proposal, document)
        return existing
    return OrganizationAtlasEvent.objects.create(
        organization=proposal.organization,
        document=document,
        source=proposal.source,
        country_code=proposal.country_code,
        event_type=str(payload.get("event_type") or proposal.title)[:100],
        title=str(payload.get("title") or proposal.title)[:255],
        date=event_date,
        valid_from=event_date,
        description=str(payload.get("description") or proposal.source_text),
        metadata={"proposal_id": proposal.pk, "source_text": proposal.source_text},
    )


def _apply_officer(proposal: OrganizationAtlasExtractionProposal, *, close: bool) -> OrganizationAtlasPerson:
    payload = proposal.payload or {}
    role = str(payload.get("role") or "").strip()
    existing = _chosen_person(proposal) or (
        proposal.target if isinstance(proposal.target, OrganizationAtlasPerson) else None
    )
    if existing is None:
        existing = _matching_officer(proposal.organization, payload, open_only=True) or _matching_officer(
            proposal.organization, payload, open_only=False
        )
    if existing is None:
        applied = _applied_person(proposal)
        applied_role = str(getattr(applied, "role", "") or "").strip()
        if applied is not None and (not applied_role or applied_role.casefold() == role.casefold()):
            existing = applied
    valid_from = _as_date(payload.get("valid_from"))
    valid_to = _as_date(payload.get("valid_to"))
    if existing and close:
        if existing.valid_to is None:
            existing.valid_to = valid_to or existing.valid_from
            existing.save(update_fields=["valid_to", "updated_at"])
        return existing
    if existing:
        update_fields = []
        if role and not existing.role:
            existing.role = role[:255]
            update_fields.append("role")
        if valid_from and existing.valid_from is None:
            existing.valid_from = valid_from
            update_fields.append("valid_from")
        if update_fields:
            existing.save(update_fields=[*update_fields, "updated_at"])
        if existing.valid_to is None:
            return existing
        if valid_from and existing.valid_to < valid_from:
            existing = None
        else:
            return existing
    person = _new_officer(proposal)
    if close:
        person.valid_to = valid_to
        if person.valid_from and person.valid_to and person.valid_to < person.valid_from:
            person.valid_from = person.valid_to
    elif valid_from:
        person.valid_from = valid_from
    person.save()
    return person


def _apply_stakeholder(proposal: OrganizationAtlasExtractionProposal) -> OrganizationAtlasStakeholderRelation:
    person = _applied_person(proposal) or _apply_person(proposal, "owner")
    relation_type = OrganizationAtlasReference.objects.filter(
        category__name="Stakeholder relation",
        code="shareholder",
    ).first()
    content_type = ContentType.objects.get_for_model(OrganizationAtlasPerson)
    existing = proposal.target if isinstance(proposal.target, OrganizationAtlasStakeholderRelation) else None
    if existing is None:
        existing = OrganizationAtlasStakeholderRelation.objects.filter(
            content_type=content_type,
            object_id=person.pk,
            to_organization=proposal.organization,
            relation_type=relation_type,
            valid_to__isnull=True,
        ).first()
    if existing:
        proposed = _percentage(proposal.payload.get("percentage"))
        if existing.percentage is not None and proposed is not None and existing.percentage != proposed:
            raise ProposalReviewError("The proposed ownership percentage conflicts with the current record.")
        return existing
    relation = OrganizationAtlasStakeholderRelation(
        content_type=content_type,
        object_id=person.pk,
        to_organization=proposal.organization,
        relation_type=relation_type,
        percentage=_percentage(proposal.payload.get("percentage")),
        source=proposal.source,
        country_code=proposal.country_code,
        metadata={"proposal_id": proposal.pk, "source_text": proposal.source_text},
    )
    relation.full_clean()
    relation.save()
    return relation


def _applied_person(proposal: OrganizationAtlasExtractionProposal):
    if proposal.extracted_from is None:
        return None
    kind = "owner" if proposal.action == "add_stakeholder" else "officer"
    fingerprint = f"add_person:{_normalized_person_name(proposal.payload or {})}:{kind}"
    person_proposal = (
        _source_proposals(proposal.extracted_from)
        .filter(
            action="add_person",
            fingerprint=fingerprint,
            applied=True,
        )
        .first()
    )
    if person_proposal is None:
        return None
    return person_proposal.target if isinstance(person_proposal.target, OrganizationAtlasPerson) else None


def _chosen_person(proposal: OrganizationAtlasExtractionProposal):
    chosen_id = (proposal.payload or {}).get("chosen_person_id")
    if not chosen_id:
        return None
    return OrganizationAtlasPerson.objects.filter(
        pk=chosen_id,
        organization=proposal.organization,
    ).first()


def _apply_person(proposal: OrganizationAtlasExtractionProposal, kind: str) -> OrganizationAtlasPerson:
    chosen = _chosen_person(proposal)
    if chosen is not None:
        return chosen
    payload = proposal.payload or {}
    matched_id = payload.get("matched_person_id")
    if matched_id:
        matched = OrganizationAtlasPerson.objects.filter(
            pk=matched_id,
            organization=proposal.organization,
        ).first()
        if matched is not None:
            return matched
    matches = _people_named(proposal.organization, payload, kind)
    if len(matches) == 1:
        return matches[0]
    name = str(payload.get("name") or "").strip()
    person_kind = str(payload.get("person_kind") or "natural")
    first_name, last_name, denomination = _split_name(name, person_kind)
    existing = OrganizationAtlasPerson.objects.filter(
        organization=proposal.organization,
        officer_or_owner=kind,
        first_name=first_name,
        last_name=last_name,
        denomination=denomination,
    ).first()
    if existing:
        return existing
    return OrganizationAtlasPerson.objects.create(
        organization=proposal.organization,
        officer_or_owner=kind,
        person_kind=person_kind,
        role=str(payload.get("role") or "")[:255],
        first_name=first_name,
        last_name=last_name,
        denomination=denomination,
        source=proposal.source,
        country_code=proposal.country_code,
        metadata=_person_metadata(proposal),
    )


def _new_officer(proposal: OrganizationAtlasExtractionProposal) -> OrganizationAtlasPerson:
    payload = proposal.payload or {}
    name = str(payload.get("name") or "").strip()
    person_kind = str(payload.get("person_kind") or "natural")
    first_name = str(payload.get("first_name") or "")
    last_name = str(payload.get("last_name") or "")
    denomination = str(payload.get("denomination") or "")
    if not first_name and not last_name and not denomination:
        first_name, last_name, denomination = _split_name(name, person_kind)
    return OrganizationAtlasPerson(
        organization=proposal.organization,
        officer_or_owner="officer",
        person_kind=person_kind,
        role=str(payload.get("role") or "")[:255],
        first_name=first_name[:100],
        last_name=last_name[:100],
        denomination=denomination[:255],
        source=proposal.source,
        country_code=proposal.country_code,
        metadata=_person_metadata(proposal),
    )


def _matching_officer(organization, payload: dict, *, open_only: bool):
    payload = payload or {}
    role = str(payload.get("role") or "").strip()
    people = OrganizationAtlasPerson.objects.filter(
        organization=organization,
        officer_or_owner="officer",
        role__iexact=role,
    )
    if open_only:
        people = people.filter(valid_to__isnull=True)
    for person in people:
        if _same_officer(person, payload):
            return person
    return None


def _same_officer(person: OrganizationAtlasPerson, payload: dict) -> bool:
    if person.person_kind == "legal" or payload.get("person_kind") == "legal":
        left = (person.denomination or person.full_name).casefold()
        right = str(payload.get("denomination") or payload.get("name") or "").casefold()
        return bool(left) and left == right
    first = str(payload.get("first_name") or "").casefold()
    last = str(payload.get("last_name") or "").casefold()
    if first or last:
        return person.first_name.casefold() == first and person.last_name.casefold() == last
    return person.full_name.casefold() == str(payload.get("name") or "").casefold()


def _person_metadata(proposal: OrganizationAtlasExtractionProposal) -> dict:
    metadata = {
        "proposal_id": proposal.pk,
        "source_text": proposal.source_text,
    }
    document = _proposal_document(proposal)
    event = _proposal_event(proposal)
    if document is not None:
        metadata["document_id"] = document.pk
    if event is not None:
        metadata["event_id"] = event.pk
    representative = str((proposal.payload or {}).get("representative") or "")
    if representative:
        metadata["representative"] = representative
    return metadata


def _split_name(name: str, person_kind: str) -> tuple[str, str, str]:
    if person_kind == "legal":
        return "", "", name[:255]
    parts = name.split()
    if not parts:
        return "", "", ""
    if len(parts) == 1:
        return "", parts[0][:100], ""
    return " ".join(parts[:-1])[:100], parts[-1][:100], ""


def _target_fields(proposal: dict, organization, document) -> dict:
    action = proposal.get("action")
    payload = proposal.get("payload") or {}
    target = None
    if action == "keep_fact":
        return {}
    if action == "add_person":
        model = OrganizationAtlasPerson
        kind = str(payload.get("officer_or_owner") or "officer")
        matches = _people_named(organization, payload, kind)
        target = matches[0] if len(matches) == 1 else None
    elif action == "add_event":
        model = OrganizationAtlasEvent
        target = _matching_event_values(organization, document, payload)
    elif action in {"add_officer", "close_officer", "update_officer"}:
        model = OrganizationAtlasPerson
        target = _matching_officer(organization, payload, open_only=True) or _matching_officer(
            organization, payload, open_only=False
        )
        if (
            action != "close_officer"
            and target is not None
            and target.valid_to
            and payload.get("valid_from")
            and target.valid_to < _as_date(payload.get("valid_from"))
        ):
            target = None
    elif action == "add_stakeholder":
        model = OrganizationAtlasStakeholderRelation
        target = _matching_stakeholder(organization, payload)
    else:
        return {}
    return {
        "target_content_type": ContentType.objects.get_for_model(model),
        "target_object_id": target.pk if target is not None else None,
    }


def _matching_event(proposal: OrganizationAtlasExtractionProposal, document):
    return _matching_event_values(proposal.organization, document, proposal.payload or {})


def _matching_event_values(organization, document, payload: dict):
    matches = OrganizationAtlasEvent.objects.filter(
        organization=organization,
        event_type=str(payload.get("event_type") or "")[:100],
        date=_as_date(payload.get("date")),
    )
    if document is not None:
        same_document = matches.filter(document=document).first()
        if same_document is not None:
            return same_document
    return matches.first()


def _attach_event_source(
    event: OrganizationAtlasEvent, proposal: OrganizationAtlasExtractionProposal, document
) -> None:
    metadata = dict(event.metadata or {})
    sources = list(metadata.get("sources") or [])
    source = {
        "proposal_id": proposal.pk,
        "document_id": document.pk if document is not None else None,
        "source_text": proposal.source_text,
    }
    if source not in sources:
        sources.append(source)
    metadata["sources"] = sources
    event.metadata = metadata
    update_fields = ["metadata", "updated_at"]
    if document is not None and event.document_id is None:
        event.document = document
        update_fields.append("document")
    event.save(update_fields=update_fields)


def _matching_stakeholder(organization, payload: dict):
    name = str((payload or {}).get("name") or "").strip()
    person_kind = str((payload or {}).get("person_kind") or "natural")
    first_name, last_name, denomination = _split_name(name, person_kind)
    person = OrganizationAtlasPerson.objects.filter(
        organization=organization,
        officer_or_owner="owner",
        first_name=first_name,
        last_name=last_name,
        denomination=denomination,
    ).first()
    if person is None:
        return None
    relation_type = OrganizationAtlasReference.objects.filter(
        category__name="Stakeholder relation",
        code="shareholder",
    ).first()
    return OrganizationAtlasStakeholderRelation.objects.filter(
        content_type=ContentType.objects.get_for_model(OrganizationAtlasPerson),
        object_id=person.pk,
        to_organization=organization,
        relation_type=relation_type,
        valid_to__isnull=True,
    ).first()


def _proposal_document(proposal: OrganizationAtlasExtractionProposal):
    source = proposal.extracted_from
    if isinstance(source, OrganizationAtlasDocument):
        return source
    if isinstance(source, OrganizationAtlasEvent):
        return source.document
    return None


def _proposal_event(proposal: OrganizationAtlasExtractionProposal):
    source = proposal.extracted_from
    if isinstance(source, OrganizationAtlasEvent):
        return source
    return None


def _source_proposals(extracted_from):
    content_type = ContentType.objects.get_for_model(extracted_from)
    return OrganizationAtlasExtractionProposal.objects.filter(
        content_type=content_type,
        object_id=extracted_from.pk,
    )


def _link_group(extracted_from) -> None:
    proposals = list(_source_proposals(extracted_from))
    event_fingerprints = [proposal.fingerprint for proposal in proposals if proposal.action == "add_event"]
    person_fingerprints = {proposal.fingerprint: proposal for proposal in proposals if proposal.action == "add_person"}
    for proposal in proposals:
        if proposal.applied:
            continue
        payload = dict(proposal.payload or {})
        capability = capability_for(proposal.action)
        payload["capability"] = proposal.action
        payload["destination"] = capability.get("destination") or proposal.action
        payload.setdefault(
            "original_payload",
            {
                key: value
                for key, value in payload.items()
                if key
                not in {
                    "review_status",
                    "identity",
                    "candidates",
                    "matched_person_id",
                    "chosen_person_id",
                    "group_id",
                    "depends_on",
                    "capability",
                    "destination",
                    "original_payload",
                    "reject_reason",
                    "conflict",
                    "previous_action",
                    "reviewed_at",
                    "review_ms",
                }
            },
        )
        payload["depends_on"] = _depends_on(proposal, event_fingerprints, person_fingerprints)
        if proposal.action == "add_stakeholder":
            conflict = _stakeholder_conflict(proposal)
            if conflict:
                payload["review_status"] = "conflict"
                payload["conflict"] = conflict
        proposal.payload = payload
        proposal.save(update_fields=["payload", "updated_at"])


def _stakeholder_conflict(proposal: OrganizationAtlasExtractionProposal) -> dict:
    existing = proposal.target if isinstance(proposal.target, OrganizationAtlasStakeholderRelation) else None
    if existing is None:
        existing = _matching_stakeholder(proposal.organization, proposal.payload or {})
    proposed = _percentage((proposal.payload or {}).get("percentage"))
    if existing is None or existing.percentage is None or proposed is None:
        return {}
    if existing.percentage == proposed:
        return {}
    return {
        "current": str(existing.percentage),
        "proposed": str(proposed),
        "relation_id": existing.pk,
    }


def _depends_on(proposal, event_fingerprints, person_fingerprints) -> list[str]:
    if proposal.action in {"add_event", "add_person", "keep_fact"}:
        return []
    depends = list(event_fingerprints)
    kind = "owner" if proposal.action == "add_stakeholder" else "officer"
    fingerprint = f"add_person:{_normalized_person_name(proposal.payload or {})}:{kind}"
    if fingerprint in person_fingerprints:
        depends.append(fingerprint)
    return depends


def _dependency_proposals(proposal: OrganizationAtlasExtractionProposal):
    fingerprints = (proposal.payload or {}).get("depends_on") or []
    if not fingerprints or proposal.extracted_from is None:
        return []
    return list(_source_proposals(proposal.extracted_from).filter(fingerprint__in=fingerprints))


def _block_dependents(proposal: OrganizationAtlasExtractionProposal) -> None:
    if proposal.extracted_from is None:
        return
    for dependent in _source_proposals(proposal.extracted_from):
        if dependent.applied or dependent.pk == proposal.pk:
            continue
        depends_on = (dependent.payload or {}).get("depends_on") or []
        if proposal.fingerprint not in depends_on:
            continue
        payload = dict(dependent.payload or {})
        if payload.get("review_status") in {"rejected", "blocked"}:
            continue
        payload["review_status"] = "blocked"
        payload["blocked_by"] = proposal.fingerprint
        dependent.payload = payload
        dependent.save(update_fields=["payload", "updated_at"])


def _ordered_proposals(
    proposals: list[OrganizationAtlasExtractionProposal],
) -> list[OrganizationAtlasExtractionProposal]:
    by_fingerprint = {proposal.fingerprint: proposal for proposal in proposals}
    sorter = TopologicalSorter()
    for proposal in proposals:
        deps = [
            by_fingerprint[fingerprint]
            for fingerprint in (proposal.payload or {}).get("depends_on") or []
            if fingerprint in by_fingerprint
        ]
        sorter.add(proposal, *deps)
    try:
        return list(sorter.static_order())
    except CycleError as exc:
        raise ProposalReviewError("Proposal dependencies contain a cycle.") from exc


def _percentage(value) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
