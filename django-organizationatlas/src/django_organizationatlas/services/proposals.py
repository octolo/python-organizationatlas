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
_HOLDING = re.compile(
    r"\b(détient|detient|détiennent|detiennent|possède|possede|possèdent|possedent|détention|detention)\b",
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
        event_date="",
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
    """Apply proposals in dependency order, rolling back a failed dependent group."""
    ordered = _ordered_proposals(list(proposals))
    applied = []
    for group in _proposal_groups(ordered):
        with transaction.atomic():
            locked = {
                proposal.pk: proposal
                for proposal in OrganizationAtlasExtractionProposal.objects.select_for_update().filter(
                    pk__in=[item.pk for item in group]
                )
            }
            for proposal in group:
                applied.append(accept_proposal(locked[proposal.pk]))
    return applied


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
    _ensure_destination_supported(proposal, action)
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


def feedback_summary(queryset=None) -> dict:
    """Return review decision counts for later evaluation."""
    proposals = list(queryset if queryset is not None else OrganizationAtlasExtractionProposal.objects.all())
    reasons: dict[str, int] = {}
    rejected = corrected = chosen = 0
    for proposal in proposals:
        payload = proposal.payload or {}
        if payload.get("review_status") == "rejected":
            rejected += 1
            reason = str(payload.get("reject_reason") or "").strip()
            if reason:
                reasons[reason] = reasons.get(reason, 0) + 1
        if payload.get("previous_action"):
            corrected += 1
        if payload.get("chosen_person_id"):
            chosen += 1
    return {
        "proposals": len(proposals),
        "rejected": rejected,
        "corrected": corrected,
        "identity_chosen": chosen,
        "reject_reasons": reasons,
    }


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
    _propagate_identity(proposal, person)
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
    return [_with_identity_key(row) for row in rows]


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
        event_date = relation.get("target") or ""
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
                    "modality": "actual",
                    "category": "event",
                    "value": event,
                },
            }
        )
    return rows


def _event_is_actual(item: dict) -> bool:
    return str(item.get("modality") or "") == "actual"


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
            "identity_key": _normalized_person_name(
                {
                    "name": name,
                    "person_kind": source_payload.get("person_kind") or "natural",
                    "first_name": source_payload.get("first_name") or "",
                    "last_name": source_payload.get("last_name") or "",
                    "denomination": source_payload.get("denomination") or "",
                }
            ),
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
        modality = str(fact.get("modality") or "")
        if category == "event":
            if modality == "actual":
                continue
        elif category in {"organization", "role", "percentage"}:
            continue
        elif category == "person" and _person_already_proposed(fact, rows):
            continue
        source_text = str(fact.get("source_text") or "")
        value = str(fact.get("normalized_value") or fact.get("value") or "")
        key = f"{category}:{value}:{fact.get('source_page')}"
        if not value or key in seen or (category != "event" and source_text in used):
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
    known_predicates = {
        "holds_role",
        "served_as",
        "appointed_as",
        "occurred_on",
        "dated",
        "holds_stake",
        "mentioned",
        "mentions",
    }
    for claim in result.get("claims") or []:
        predicate = str(claim.get("predicate") or "")
        if not predicate or predicate in known_predicates:
            continue
        subject = str(claim.get("subject") or "")
        obj = str(claim.get("object") or "")
        key = f"claim:{predicate}:{subject}:{obj}:{claim.get('source_page')}"
        if key in seen:
            continue
        seen.add(key)
        proposals.append(
            {
                "action": "keep_fact",
                "title": f"{predicate}: {subject} {obj}".strip()[:255],
                "fingerprint": f"keep_fact:{key}",
                "source_page": claim.get("source_page"),
                "source_text": str(claim.get("source_text") or ""),
                "payload": {
                    "category": "claim",
                    "predicate": predicate,
                    "subject": subject,
                    "object": obj,
                    "value": obj or subject,
                    "modality": claim.get("modality") or "",
                    "verification": claim.get("verification") or "",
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
        "représentant permanent",
        "representant permanent",
    }


def _officer_proposals(result: dict, event_date: str) -> list[dict]:
    officers = result.get("officers") or []
    if officers:
        return [proposal for officer in officers if (proposal := _structured_officer_proposal(officer, event_date))]
    rows = []
    for relation in result.get("relations") or []:
        if relation.get("relation_type") != "holds_role" or relation.get("status") != "resolved":
            continue
        if str(relation.get("modality") or "") in {"rejected", "proposed", "authorized", "conditional"}:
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
    officer_date = str(officer.get("date") or event_date or "")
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
        payload["valid_to"] = officer_date
        title = f"{role} partant — {name}"
    elif mandate == "appointed":
        payload["valid_from"] = officer_date
        title = f"{role} — {name}"
    else:
        title = f"{role} — {name}"
    return {
        "action": action,
        "title": title[:255],
        "fingerprint": f"{action}:{name}:{role}:{mandate}:{officer_date}",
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
        if not _HOLDING.search(excerpt):
            continue
        matched = [item for item in names if str(item.get("normalized_value") or "") in excerpt]
        holder = _holding_subject(excerpt, matched)
        if holder is None:
            continue
        name = str(holder.get("normalized_value") or "").strip()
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
                    "person_kind": "legal" if holder.get("category") == "organization" else "natural",
                },
            }
        )
    return rows


def _holding_subject(excerpt: str, matched: list[dict]) -> dict | None:
    verb = _HOLDING.search(excerpt or "")
    if verb is None:
        return None
    before = excerpt[: verb.start()]
    holders = [item for item in matched if str(item.get("normalized_value") or "") in before]
    unique_holders = _unique_named_facts(holders)
    if len(unique_holders) == 1:
        return unique_holders[0]
    unique_matched = _unique_named_facts(matched)
    if len(unique_matched) == 1:
        return unique_matched[0]
    return None


def _unique_named_facts(items: list[dict]) -> list[dict]:
    unique = []
    seen = set()
    for item in items:
        name = _normalize_name(item.get("normalized_value") or "")
        if not name or name in seen:
            continue
        seen.add(name)
        unique.append(item)
    return unique


def _ensure_destination_supported(proposal: OrganizationAtlasExtractionProposal, action: str) -> None:
    payload = proposal.payload or {}
    source_text = proposal.source_text or ""
    if action == "add_event":
        modality = str(payload.get("modality") or "")
        if proposal.action == "add_event" or modality == "actual":
            return
        raise ProposalReviewError("This fact is not an attested realized event.")
    if action == "add_stakeholder":
        if proposal.action == "add_stakeholder" or _HOLDING.search(source_text):
            return
        raise ProposalReviewError("This fact is not an attested holding.")
    if action == "add_officer":
        if proposal.action in {"add_officer", "close_officer", "update_officer"}:
            return
        if payload.get("name") and payload.get("role"):
            return
        raise ProposalReviewError("This fact is not an attested mandate.")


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
    if _matched_person_changed(proposal):
        payload["review_status"] = "conflict"
        proposal.payload = payload
        proposal.save(update_fields=["payload", "updated_at"])
        raise ProposalReviewError("The matched business record changed after the proposal was generated.")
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
    matches = _people_named(organization, payload)
    supported = [person for person in matches if _identity_supported(person, payload)]
    candidates = [
        {
            "id": person.pk,
            "name": person.full_name,
            "role": person.role,
            "kind": person.officer_or_owner,
            "birth_date": person.birth_date.isoformat() if person.birth_date else "",
        }
        for person in matches
    ]
    if len(supported) == 1 and not _birth_date_conflict(supported[0], payload):
        return {"identity": "matched", "candidates": candidates, "matched_person_id": supported[0].pk}
    if matches:
        return {"identity": "ambiguous", "candidates": candidates, "match_reason": "lexical_name"}
    return {"identity": "new", "candidates": []}


def _identity_supported(person: OrganizationAtlasPerson, payload: dict) -> bool:
    if _birth_date_conflict(person, payload):
        return False
    payload_birth = str(payload.get("birth_date") or "")
    if payload_birth and person.birth_date and person.birth_date.isoformat() == payload_birth:
        return True
    role = str(payload.get("role") or "").strip()
    return bool(role) and person.role.casefold() == role.casefold()


def _matched_person_changed(proposal: OrganizationAtlasExtractionProposal) -> bool:
    if proposal.action not in {"add_officer", "close_officer", "update_officer"}:
        return False
    payload = proposal.payload or {}
    if payload.get("chosen_person_id") or payload.get("identity") != "matched":
        return False
    matched_id = payload.get("matched_person_id")
    if not matched_id:
        return False
    person = OrganizationAtlasPerson.objects.filter(pk=matched_id, organization=proposal.organization).first()
    if person is None:
        return True
    role = str(payload.get("role") or "").strip()
    return bool(role) and bool(person.role) and person.role.casefold() != role.casefold()


def _birth_date_conflict(person: OrganizationAtlasPerson, payload: dict) -> bool:
    payload_birth = str(payload.get("birth_date") or "")
    if not payload_birth or person.birth_date is None:
        return False
    return person.birth_date.isoformat() != payload_birth


def _people_named(organization, payload: dict, kind: str | None = None) -> list[OrganizationAtlasPerson]:
    wanted = _normalized_person_name(payload)
    if not wanted:
        return []
    people = OrganizationAtlasPerson.objects.filter(organization=organization)
    if kind:
        people = people.filter(officer_or_owner=kind)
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
        if str((proposal.payload or {}).get("modality") or "actual") != "actual":
            raise ProposalReviewError("This fact is not an attested realized event.")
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
    if close and not valid_to:
        raise ProposalReviewError("Closing a mandate needs a known end date.")
    if existing and close:
        if existing.valid_to is None:
            existing.valid_to = valid_to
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
    supported = [person for person in matches if _identity_supported(person, payload)]
    if len(supported) == 1:
        return supported[0]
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
        matched_id = payload.get("matched_person_id")
        target = OrganizationAtlasPerson.objects.filter(pk=matched_id, organization=organization).first() if matched_id else None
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
    event_date = _as_date(payload.get("date"))
    matches = OrganizationAtlasEvent.objects.filter(
        organization=organization,
        event_type=str(payload.get("event_type") or "")[:100],
        date=event_date,
    )
    if document is not None:
        same_document = matches.filter(document=document).first()
        if same_document is not None:
            return same_document
        if event_date is None:
            return None
    elif event_date is None:
        return None
    title = str(payload.get("title") or "").strip()
    description = str(payload.get("description") or "").strip()
    for candidate in matches:
        if title and candidate.title == title:
            return candidate
        if description and candidate.description == description:
            return candidate
    return None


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
        payload["depends_on"] = _depends_on(proposal, person_fingerprints)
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


def _depends_on(proposal, person_fingerprints) -> list[str]:
    if proposal.action in {"add_event", "add_person", "keep_fact"}:
        return []
    kind = "owner" if proposal.action == "add_stakeholder" else "officer"
    fingerprint = f"add_person:{_normalized_person_name(proposal.payload or {})}:{kind}"
    if fingerprint in person_fingerprints:
        return [fingerprint]
    return []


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


def _proposal_groups(
    proposals: list[OrganizationAtlasExtractionProposal],
) -> list[list[OrganizationAtlasExtractionProposal]]:
    parent = {proposal.fingerprint: proposal.fingerprint for proposal in proposals}

    def find(fingerprint: str) -> str:
        while parent[fingerprint] != fingerprint:
            parent[fingerprint] = parent[parent[fingerprint]]
            fingerprint = parent[fingerprint]
        return fingerprint

    known = {proposal.fingerprint: proposal for proposal in proposals}
    for proposal in proposals:
        for dependency in (proposal.payload or {}).get("depends_on") or []:
            if dependency in known:
                left = find(proposal.fingerprint)
                right = find(dependency)
                if left != right:
                    parent[right] = left
    grouped: dict[str, list[OrganizationAtlasExtractionProposal]] = {}
    order = []
    for proposal in proposals:
        root = find(proposal.fingerprint)
        if root not in grouped:
            grouped[root] = []
            order.append(root)
        grouped[root].append(proposal)
    return [grouped[root] for root in order]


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


_IDENTITY_ACTIONS = {
    "add_person",
    "add_officer",
    "close_officer",
    "update_officer",
    "add_stakeholder",
}


def _with_identity_key(row: dict) -> dict:
    payload = dict(row.get("payload") or {})
    if row.get("action") in _IDENTITY_ACTIONS:
        payload.setdefault("identity_key", _normalized_person_name(payload))
    return {**row, "payload": payload}


def _person_already_proposed(fact: dict, rows: list[dict]) -> bool:
    wanted = _normalize_name(str(fact.get("normalized_value") or fact.get("value") or ""))
    if not wanted:
        return False
    for row in rows:
        if row.get("action") not in _IDENTITY_ACTIONS:
            continue
        payload = row.get("payload") or {}
        if _normalized_person_name(payload) == wanted or _normalize_name(payload.get("name") or "") == wanted:
            return True
    return False


def _propagate_identity(proposal: OrganizationAtlasExtractionProposal, person: OrganizationAtlasPerson) -> None:
    if proposal.extracted_from is None:
        return
    identity_key = str((proposal.payload or {}).get("identity_key") or _normalized_person_name(proposal.payload or {}))
    if not identity_key:
        return
    for related in _source_proposals(proposal.extracted_from):
        if related.pk == proposal.pk or related.applied or related.action not in _IDENTITY_ACTIONS:
            continue
        payload = dict(related.payload or {})
        related_key = str(payload.get("identity_key") or _normalized_person_name(payload))
        if related_key != identity_key:
            continue
        allowed = {int(item["id"]) for item in payload.get("candidates") or [] if item.get("id")}
        if allowed and person.pk not in allowed:
            continue
        payload["chosen_person_id"] = person.pk
        payload["identity"] = "matched"
        payload["matched_person_id"] = person.pk
        if payload.get("review_status") == "blocked":
            payload["review_status"] = "pending"
        related.payload = payload
        update_fields = ["payload", "updated_at"]
        if related.action != "add_stakeholder":
            related.target = person
            update_fields.extend(["target_content_type", "target_object_id"])
        related.save(update_fields=update_fields)
