"""Turn extracted facts into proposals and apply an accepted proposal."""

import hashlib
import re
from decimal import Decimal, InvalidOperation
from graphlib import CycleError, TopologicalSorter

from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from ..models import (
    OrganizationAtlasDocument,
    OrganizationAtlasEvent,
    OrganizationAtlasExtractionProposal,
    OrganizationAtlasPartyRole,
    OrganizationAtlasPerson,
    OrganizationAtlasReference,
    OrganizationAtlasStakeholderRelation,
)
from organizationatlas.extraction.assertions import finalize_assertions, locate_quote
from organizationatlas.extraction.canonical import pages_from_representation
from organizationatlas.extraction.factuality import (
    event_promotable,
    holding_negated,
    holding_promotable,
    mandate_promotable,
    resolved_holding_basis,
)
from organizationatlas.extraction.promotion import evaluate_promotion
from organizationatlas.extraction.values import birth_year, identity_complete

from .proof import resolve_proposal_proof

from .capabilities import capability_for
from ..managers.party_role import BENEFICIAL_OWNER, OFFICER, party_role
from ..partial_dates import DatePrecision, PartialDate
from .documents import _as_date
from .person_matches import contradictions, match_person

PLANNER_VERSION = "4"

_OFFICER_ACTIONS = {"add_officer", "close_officer", "update_officer"}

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
        raise ProposalReviewError(_("An applied proposal cannot be rejected."))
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
        raise ProposalReviewError(_("An applied proposal cannot change destination."))
    if action not in compatible_destinations(proposal.action):
        raise ProposalReviewError(_("This destination is not compatible with the proposal."))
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
        raise ProposalReviewError(_("An applied proposal cannot change identity."))
    payload = _stamp_review(proposal)
    candidates = payload.get("candidates") or []
    allowed = {int(item["id"]) for item in candidates if item.get("id")}
    person = _organization_person(proposal.organization, person_id)
    if person is None or (allowed and person.pk not in allowed):
        raise ProposalReviewError(_("The chosen person is not a candidate for this proposal."))
    payload["chosen_person_id"] = person.pk
    payload["identity"] = "matched"
    payload["matched_person_id"] = person.pk
    if payload.get("review_status") == "blocked":
        payload["review_status"] = "pending"
    proposal.payload = payload
    _set_identity_target(proposal, person)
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
    seen_fingerprints = set()
    provenance = _extraction_provenance(result)
    pages = pages_from_representation(
        result.get("representation") if isinstance(result.get("representation"), dict) else {}
    )
    for proposal in _proposal_rows(result, event_date=event_date, include_events=include_events, document=document):
        proposal = _with_review(proposal, organization, group_id)
        payload = dict(proposal.get("payload") or {})
        payload.update(provenance)
        located = locate_quote(pages, proposal.get("source_text") or "", proposal.get("source_page"))
        payload["evidence_snapshot"] = {
            "source_text": proposal.get("source_text") or "",
            "source_page": proposal.get("source_page"),
            "claim_id": payload.get("claim_id") or "",
            "evidence_id": payload.get("evidence_id") or "",
            "representation_id": provenance.get("representation_id") or "",
            "run_id": provenance.get("run_id") or "",
            "verification": payload.get("verification") or "",
            "start": located.get("start") if located.get("location_status") == "located" else None,
            "end": located.get("end") if located.get("location_status") == "located" else None,
        }
        proposal["payload"] = payload
        targets = _target_fields(proposal, organization, document)
        if (proposal.get("payload") or {}).get("identity") == "ambiguous":
            targets["target_object_id"] = None
        seen_fingerprints.add(proposal["fingerprint"])
        created += _upsert_proposal(
            proposal,
            content_type=content_type,
            extracted_from=extracted_from,
            organization=organization,
            source=source,
            country_code=country_code,
            targets=targets,
        )
    _obsolete_missing_proposals(extracted_from, seen_fingerprints)
    _link_group(extracted_from)
    return created


def _proposal_rows(result: dict, *, event_date: str, include_events: bool, document) -> list[dict]:
    result = _assertions_for_planning(result)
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


def _assertions_for_planning(result: dict) -> dict:
    pages = pages_from_representation(
        result.get("representation") if isinstance(result.get("representation"), dict) else {}
    )
    if not result.get("claims"):
        from organizationatlas.extraction.assertions import attach_assertions

        attach_assertions(result, pages)
    return finalize_assertions(result, pages)


def _event_proposals(document, result: dict) -> list[dict]:
    rows = []
    seen = set()
    for fact in _event_claim_sources(result):
        row = _event_proposal_from_fact(fact, result)
        if row is None or row["fingerprint"] in seen:
            continue
        seen.add(row["fingerprint"])
        rows.append(row)
    return rows


def _event_proposal_from_fact(fact: dict, result: dict) -> dict | None:
    if not _event_is_actual(fact):
        return None
    event = str(fact.get("normalized_value") or "")
    if not event:
        return None
    dated, event_date = _event_dated_source(fact, result)
    instance = _instance_key(fact)
    fingerprint = f"add_event:{event}:{event_date}:{instance}"
    return {
        "action": "add_event",
        "title": event[:255],
        "fingerprint": fingerprint[:255],
        "source_page": fact.get("source_page"),
        "source_text": (dated or {}).get("source_text") or fact.get("source_text") or "",
        "payload": {
            "event_type": event[:100],
            "title": ((dated or {}).get("source_text") or event)[:255],
            "date": event_date,
            "description": fact.get("source_text") or "",
            "modality": "actual",
            "category": "event",
            "value": event,
            "instance_id": instance,
            "claim_id": fact.get("claim_id") or "",
            "evidence_id": fact.get("evidence_id") or "",
            "verification": fact.get("verification") or "",
            "location_status": fact.get("location_status") or "",
            "source_text": fact.get("source_text") or "",
        },
    }


def _event_dated_source(fact: dict, result: dict) -> tuple[dict, str]:
    dated = _dated_claim_for(fact, result.get("claims") or [])
    if dated and str(dated.get("verification") or "") != "supported_by_source":
        dated = {}
    if dated and not _event_is_actual(dated) and str(dated.get("modality") or "") not in {"", "actual"}:
        dated = {}
    event_date = (dated or {}).get("object") or ""
    if event_date:
        from organizationatlas.extraction.relations import date_relation

        dated_source = str((dated or {}).get("source_text") or fact.get("source_text") or "")
        event = str(fact.get("normalized_value") or "")
        if date_relation(dated_source, event, event_date)["status"] != "supported":
            event_date = ""
    return dated, event_date


def _event_claim_key(claim: dict) -> str:
    return f"{claim.get('subject') or ''}|{claim.get('source_text') or ''}|{claim.get('source_page') or ''}"


def _usable_event_claim(claim: dict, conflicted: set[str]) -> bool:
    return (
        claim.get("location_status") == "located"
        and _event_claim_key(claim) not in conflicted
        and claim.get("verification") == "supported_by_source"
    )


def _event_claim_source(claim: dict, conflicted: set[str]) -> dict:
    return {
        "category": "event",
        "normalized_value": claim.get("subject"),
        "source_text": claim.get("source_text") or "",
        "source_page": claim.get("source_page"),
        "modality": claim.get("modality") or "",
        "verification": (
            "contradicted" if _event_claim_key(claim) in conflicted else (claim.get("verification") or "")
        ),
        "location_status": claim.get("location_status") or "",
        "claim_id": claim.get("id") or "",
        "evidence_id": claim.get("evidence_id") or "",
    }


def _event_claim_sources(result: dict) -> list[dict]:
    claims = [
        claim for claim in result.get("claims") or [] if claim.get("predicate") == "mentioned" and claim.get("subject")
    ]
    conflicted = _conflicted_event_subjects(claims)
    return [_event_claim_source(claim, conflicted) for claim in claims if _usable_event_claim(claim, conflicted)]


def _conflicted_event_subjects(claims: list[dict]) -> set[str]:
    grouped: dict[str, list[dict]] = {}
    for claim in claims:
        key = f"{claim.get('subject') or ''}|{claim.get('source_text') or ''}|{claim.get('source_page') or ''}"
        grouped.setdefault(key, []).append(claim)
    conflicted = set()
    for key, rows in grouped.items():
        modalities = {str(row.get("modality") or "") for row in rows if row.get("modality")}
        if any(row.get("verification") == "contradicted" for row in rows) or len(modalities) > 1:
            conflicted.add(key)
    return conflicted


def _event_is_actual(item: dict) -> bool:
    if item.get("category") == "event" or item.get("normalized_value"):
        return event_promotable(item)
    return str(item.get("modality") or "") == "actual"


def _person_proposal_identity(proposal: dict) -> tuple | None:
    source_payload = proposal.get("payload") or {}
    name = str(source_payload.get("name") or "").strip()
    if not identity_complete(source_payload):
        return None
    identity_key = _normalized_person_name(
        {
            "name": name,
            "person_kind": source_payload.get("person_kind") or "natural",
            "first_name": source_payload.get("first_name") or "",
            "last_name": source_payload.get("last_name") or "",
            "denomination": source_payload.get("denomination") or "",
        }
    )
    if not name or not identity_key:
        return None
    mention_id = _mention_id(proposal)
    year = birth_year(str(proposal.get("source_text") or ""))
    if year:
        identity_key = f"{identity_key}:{year}"
    kind = "owner" if proposal.get("action") == "add_stakeholder" else "officer"
    source_payload["identity_key"] = identity_key
    proposal["payload"] = source_payload
    return identity_key, mention_id, year, name, kind, source_payload


def _new_person_proposal(proposal, name, identity_key, mention_id, year, kind, source_payload) -> dict:
    return {
        "action": "add_person",
        "title": name[:255],
        "fingerprint": f"add_person:{identity_key}",
        "source_page": proposal.get("source_page"),
        "source_text": proposal.get("source_text") or "",
        "payload": {
            "name": name,
            "person_kind": source_payload.get("person_kind") or "natural",
            "first_name": source_payload.get("first_name") or "",
            "last_name": source_payload.get("last_name") or "",
            "denomination": source_payload.get("denomination") or "",
            "officer_or_owner": kind,
            "qualities": [kind],
            "role": source_payload.get("role") or "",
            "identity_key": identity_key,
            "mention_id": mention_id,
            "mention_ids": [mention_id],
            "birth_year": year,
            "verification": source_payload.get("verification") or "",
            "location_status": source_payload.get("location_status") or "",
        },
    }


def _merge_person_proposal(current: dict, mention_id: str, kind: str, source_payload: dict) -> None:
    payload = current["payload"]
    if kind not in payload["qualities"]:
        payload["qualities"].append(kind)
    if mention_id not in payload["mention_ids"]:
        payload["mention_ids"].append(mention_id)
    if kind == "officer":
        payload["officer_or_owner"] = "officer"
        payload["role"] = source_payload.get("role") or payload.get("role") or ""


def _person_proposals(officers: list[dict], stakeholders: list[dict]) -> list[dict]:
    grouped: dict[str, dict] = {}
    for proposal in [*officers, *stakeholders]:
        identity = _person_proposal_identity(proposal)
        if identity is None:
            continue
        identity_key, mention_id, year, name, kind, source_payload = identity
        current = grouped.get(identity_key)
        if current is None:
            grouped[identity_key] = _new_person_proposal(
                proposal, name, identity_key, mention_id, year, kind, source_payload
            )
            continue
        _merge_person_proposal(current, mention_id, kind, source_payload)
    return list(grouped.values())


_UNCLASSIFIED_FACT_CATEGORIES = {"date", "amount", "place", "person", "organization", "role"}
_PROMOTED_PREDICATES = {"mentions"}
_MANDATE_PREDICATES = {"holds_role", "served_as", "appointed_as"}


def _unclassified_fact_proposal(fact: dict, used: set[str], seen: set[str]) -> dict | None:
    category = str(fact.get("category") or "")
    if category not in _UNCLASSIFIED_FACT_CATEGORIES:
        return None
    source_text = str(fact.get("source_text") or "")
    value = str(fact.get("normalized_value") or fact.get("value") or "")
    key = f"{category}:{value}:{fact.get('source_page')}"
    if not value or key in seen or source_text in used:
        return None
    seen.add(key)
    return {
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


def _promoted_officer_keys(rows: list[dict]) -> set[tuple[str, str]]:
    return {
        (
            str((row.get("payload") or {}).get("name") or "").casefold(),
            str((row.get("payload") or {}).get("role") or "").casefold(),
        )
        for row in rows
        if row.get("action") in {"add_officer", "close_officer", "update_officer"}
    }


def _promoted_stake_keys(rows: list[dict]) -> set[tuple[str, str, str]]:
    return {
        (
            str((row.get("payload") or {}).get("name") or "").casefold(),
            str((row.get("payload") or {}).get("percentage") or ""),
            str((row.get("payload") or {}).get("basis") or "capital"),
        )
        for row in rows
        if row.get("action") == "add_stakeholder"
    }


def _event_row_matches(row: dict, subject: str, *, date: str | None = None, source_text: str | None = None) -> bool:
    if row.get("action") != "add_event":
        return False
    if str((row.get("payload") or {}).get("event_type") or "") != subject:
        return False
    if date is not None and str((row.get("payload") or {}).get("date") or "") != date:
        return False
    if source_text is not None and str(row.get("source_text") or "") != source_text:
        return False
    return True


def _officer_claim_classified(predicate: str, subject: str, obj: str, promoted_officers) -> bool:
    return predicate in _MANDATE_PREDICATES and (subject.casefold(), obj.casefold()) in promoted_officers


def _stake_claim_classified(predicate: str, subject: str, obj: str, basis: str, promoted_stakes) -> bool:
    return predicate == "holds_stake" and (subject.casefold(), obj, basis or "capital") in promoted_stakes


def _event_claim_classified(predicate: str, subject: str, obj: str, claim: dict, rows: list[dict]) -> bool:
    if predicate == "occurred_on" and any(_event_row_matches(row, subject) for row in rows):
        return True
    if predicate in {"dated", "occurred_on"} and any(_event_row_matches(row, subject, date=obj) for row in rows):
        return True
    if predicate == "mentioned" and any(
        _event_row_matches(row, subject, source_text=str(claim.get("source_text") or "")) for row in rows
    ):
        return True
    return False


def _claim_already_classified(
    claim: dict,
    rows: list[dict],
    promoted_officers: set[tuple[str, str]],
    promoted_stakes: set[tuple[str, str, str]],
) -> bool:
    predicate = str(claim.get("predicate") or "")
    if not predicate or predicate in _PROMOTED_PREDICATES:
        return True
    subject = str(claim.get("subject") or "")
    obj = str(claim.get("object") or "")
    basis = str((claim.get("qualifiers") or {}).get("basis") or "")
    if _officer_claim_classified(predicate, subject, obj, promoted_officers):
        return True
    if _stake_claim_classified(predicate, subject, obj, basis, promoted_stakes):
        return True
    return _event_claim_classified(predicate, subject, obj, claim, rows)


def _unclassified_claim_payload(claim: dict, predicate: str, subject: str, obj: str, basis: str) -> dict:
    payload = {
        "category": "claim",
        "predicate": predicate,
        "subject": subject,
        "object": obj,
        "value": obj or subject,
        "modality": claim.get("modality") or "",
        "verification": claim.get("verification") or "",
    }
    if basis:
        payload["basis"] = basis
    if claim.get("polarity"):
        payload["polarity"] = claim.get("polarity")
    return payload


def _unclassified_claim_proposal(claim: dict, seen: set[str]) -> dict | None:
    predicate = str(claim.get("predicate") or "")
    subject = str(claim.get("subject") or "")
    obj = str(claim.get("object") or "")
    basis = str((claim.get("qualifiers") or {}).get("basis") or "")
    key = f"claim:{predicate}:{subject}:{obj}:{claim.get('source_page')}"
    if key in seen:
        return None
    seen.add(key)
    return {
        "action": "keep_fact",
        "title": f"{predicate}: {subject} {obj}".strip()[:255],
        "fingerprint": f"keep_fact:{key}",
        "source_page": claim.get("source_page"),
        "source_text": str(claim.get("source_text") or ""),
        "payload": _unclassified_claim_payload(claim, predicate, subject, obj, basis),
    }


def _unclassified_proposals(result: dict, rows: list[dict]) -> list[dict]:
    used = {str(row.get("source_text") or "") for row in rows}
    proposals = []
    seen: set[str] = set()
    for fact in result.get("facts") or []:
        proposal = _unclassified_fact_proposal(fact, used, seen)
        if proposal is None:
            continue
        proposals.append(proposal)
    promoted_officers = _promoted_officer_keys(rows)
    promoted_stakes = _promoted_stake_keys(rows)
    for claim in result.get("claims") or []:
        if _claim_already_classified(claim, rows, promoted_officers, promoted_stakes):
            continue
        proposal = _unclassified_claim_proposal(claim, seen)
        if proposal is None:
            continue
        proposals.append(proposal)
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


def _officer_from_claim(claim: dict) -> dict:
    qualifiers = claim.get("qualifiers") or {}
    return {
        "name": str(claim.get("subject") or "").strip(),
        "role": str(claim.get("object") or "").strip(),
        "source_text": claim.get("source_text") or "",
        "source_page": claim.get("source_page"),
        "modality": claim.get("modality") or "",
        "origin": claim.get("origin") or "",
        "mandate": qualifiers.get("mandate") or "current",
        "date": qualifiers.get("date") or "",
        "person_kind": qualifiers.get("person_kind") or "natural",
        "first_name": qualifiers.get("first_name") or "",
        "last_name": qualifiers.get("last_name") or "",
        "denomination": qualifiers.get("denomination") or "",
        "representative": qualifiers.get("representative") or "",
    }


def _officer_proposal_from_claim(claim: dict, event_date: str) -> dict | None:
    if not _claim_promotes_mandate(claim):
        return None
    proposal = _structured_officer_proposal(_officer_from_claim(claim), event_date)
    if not proposal:
        return None
    payload = dict(proposal.get("payload") or {})
    payload.update(
        {
            "claim_id": claim.get("id") or "",
            "evidence_id": claim.get("evidence_id") or "",
            "verification": claim.get("verification") or "",
            "location_status": claim.get("location_status") or "",
            "modality": claim.get("modality") or payload.get("modality") or "",
            "origin": claim.get("origin") or "",
        }
    )
    proposal["payload"] = payload
    return proposal


def _officer_proposals(result: dict, event_date: str) -> list[dict]:
    claims = result.get("claims") or []
    mandate_claims = [
        claim for claim in claims if claim.get("predicate") in {"holds_role", "appointed_as", "served_as"}
    ]
    if not mandate_claims:
        return []
    rows = []
    seen_fingerprints = set()
    for claim in mandate_claims:
        proposal = _officer_proposal_from_claim(claim, event_date)
        if not proposal or proposal["fingerprint"] in seen_fingerprints:
            continue
        seen_fingerprints.add(proposal["fingerprint"])
        rows.append(proposal)
    return rows


def _claim_promotes_mandate(claim: dict) -> bool:
    name = str(claim.get("subject") or "").strip()
    role = str(claim.get("object") or "").strip()
    if not name or not role or _is_ephemeral_role(role):
        return False
    identity = dict(claim.get("qualifiers") or {})
    identity.setdefault("name", name)
    if not identity_complete(identity):
        return False
    if claim.get("location_status") != "located":
        return False
    if claim.get("verification") != "supported_by_source":
        return False
    mandate = str((claim.get("qualifiers") or {}).get("mandate") or "")
    if mandate == "leaving" or claim.get("predicate") == "served_as":
        from organizationatlas.extraction.relations import cessation_supported

        return cessation_supported(str(claim.get("source_text") or ""), name, role)
    return mandate_promotable(
        str(claim.get("source_text") or ""),
        claim.get("modality"),
        origin=str(claim.get("origin") or ""),
        name=name,
        role=role,
    )


def _structured_officer_proposal(officer: dict, event_date: str) -> dict:
    name = str(officer.get("name") or "").strip()
    role = str(officer.get("role") or "").strip()
    if _is_ephemeral_role(role):
        return {}
    mandate = str(officer.get("mandate") or "current")
    officer_date = str(officer.get("date") or "")
    if not officer_date and event_date:
        officer_date = event_date
    action = {"leaving": "close_officer", "modified": "update_officer"}.get(mandate, "add_officer")
    if action == "close_officer":
        from organizationatlas.extraction.relations import cessation_supported

        if not cessation_supported(str(officer.get("source_text") or ""), name, role):
            return {}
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


def _stakeholder_names(result: dict) -> list[dict]:
    names = [
        {
            "category": "person" if entity.get("kind") == "person" else "organization",
            "normalized_value": entity.get("label"),
        }
        for entity in result.get("entities") or []
        if entity.get("kind") in {"person", "organization"} and entity.get("label")
    ]
    names.extend(
        {"category": "person", "normalized_value": claim.get("subject")}
        for claim in result.get("claims") or []
        if claim.get("predicate") in {"holds_stake", "holds_role", "appointed_as", "served_as"} and claim.get("subject")
    )
    return names


def _stake_sources(result: dict) -> list[dict]:
    return [
        {
            "category": "percentage",
            "normalized_value": claim.get("object"),
            "source_text": claim.get("source_text") or "",
            "source_page": claim.get("source_page"),
            "basis": (claim.get("qualifiers") or {}).get("basis") or "",
            "claim_id": claim.get("id") or "",
            "evidence_id": claim.get("evidence_id") or "",
            "verification": claim.get("verification") or "",
            "location_status": claim.get("location_status") or "",
            "subject": claim.get("subject") or "",
            "modality": claim.get("modality") or "",
        }
        for claim in result.get("claims") or []
        if claim.get("predicate") == "holds_stake"
        and claim.get("location_status") == "located"
        and claim.get("verification") == "supported_by_source"
        and str(claim.get("modality") or "actual") in {"", "actual", "decided", "unknown"}
    ]


def _resolved_stake_holder(excerpt: str, names: list[dict], claim: dict | None, fact: dict) -> dict | None:
    matched = [item for item in names if str(item.get("normalized_value") or "") in excerpt]
    holder = _holding_subject(excerpt, matched)
    if holder is None and (claim and claim.get("subject") or fact.get("subject")):
        holder = {
            "normalized_value": (claim or {}).get("subject") or fact.get("subject"),
            "category": "person",
        }
    return holder


def _stakeholder_payload(
    name: str, percentage: str, basis: str, person_kind: str, fact: dict, claim: dict | None
) -> dict:
    claim = claim or {}
    return {
        "name": name,
        "percentage": percentage,
        "basis": basis,
        "person_kind": person_kind,
        "claim_id": fact.get("claim_id") or claim.get("id") or "",
        "evidence_id": fact.get("evidence_id") or claim.get("evidence_id") or "",
        "verification": fact.get("verification") or claim.get("verification") or "",
        "location_status": fact.get("location_status") or claim.get("location_status") or "",
        "modality": claim.get("modality") or fact.get("modality") or "actual",
        "verification_reason": claim.get("verification_reason") or "",
    }


def _stakeholder_proposal_from_fact(result: dict, names: list[dict], fact: dict) -> dict | None:
    if fact.get("category") != "percentage":
        return None
    excerpt = str(fact.get("source_text") or "")
    percentage = str(fact.get("normalized_value") or "")
    claim = _stake_claim(result, percentage, excerpt)
    basis = resolved_holding_basis(
        excerpt,
        percentage,
        str((claim or {}).get("qualifiers", {}).get("basis") or fact.get("basis") or ""),
    )
    if holding_negated(excerpt) or (claim or {}).get("polarity") == "negative":
        return None
    holder_name = str((claim or {}).get("subject") or fact.get("subject") or "")
    if not holding_promotable(excerpt, percentage, basis, subject=holder_name):
        return None
    if basis != "capital":
        return None
    holder = _resolved_stake_holder(excerpt, names, claim, fact)
    if holder is None:
        return None
    name = str(holder.get("normalized_value") or "").strip()
    person_kind = "legal" if holder.get("category") == "organization" else "natural"
    if not identity_complete({"name": name, "person_kind": person_kind}):
        return None
    return {
        "action": "add_stakeholder",
        "title": f"{name} — {percentage}%"[:255],
        "fingerprint": f"add_stakeholder:{name}:{percentage}:{basis or 'capital'}",
        "source_page": fact.get("source_page"),
        "source_text": excerpt,
        "payload": _stakeholder_payload(name, percentage, basis, person_kind, fact, claim),
    }


def _stakeholder_proposals(result: dict) -> list[dict]:
    names = _stakeholder_names(result)
    rows = []
    for fact in _stake_sources(result):
        proposal = _stakeholder_proposal_from_fact(result, names, fact)
        if proposal is None:
            continue
        rows.append(proposal)
    return rows


def _stake_claim(result: dict, percentage: str, excerpt: str) -> dict | None:
    matches = [
        claim
        for claim in result.get("claims") or []
        if claim.get("predicate") == "holds_stake" and str(claim.get("object") or "") == percentage
    ]
    if excerpt:
        sourced = [
            claim
            for claim in matches
            if str(claim.get("source_text") or "") in excerpt or excerpt in str(claim.get("source_text") or "")
        ]
        if sourced:
            matches = sourced
    if len(matches) == 1:
        return matches[0]
    return matches[0] if matches else None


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


def _proposal_attested_dates(proposal: OrganizationAtlasExtractionProposal) -> tuple[str, ...]:
    source = proposal.extracted_from
    if not isinstance(source, OrganizationAtlasEvent):
        return ()
    dates = []
    if source.date:
        dates.append(source.date.isoformat())
    if source.valid_from:
        dates.append(source.valid_from.isoformat())
    return tuple(dates)


def _ensure_destination_supported(proposal: OrganizationAtlasExtractionProposal, action: str) -> None:
    payload = dict(proposal.payload or {})
    payload.setdefault("name", payload.get("subject") or payload.get("name") or "")
    payload.setdefault("role", payload.get("object") or payload.get("role") or "")
    payload.setdefault("percentage", payload.get("object") or payload.get("percentage") or "")
    payload.setdefault("event_type", payload.get("subject") or payload.get("event_type") or proposal.title)
    proof = resolve_proposal_proof(proposal)
    if proof.get("status") != "located":
        raise ProposalReviewError(_("This fact is not supported by the source."))
    decision = evaluate_promotion(
        action,
        payload,
        str(proof.get("source_text") or ""),
        location_status="located",
        verification=str(payload.get("verification") or ""),
        attested_dates=_proposal_attested_dates(proposal),
    )
    if decision["decision"] != "eligible":
        raise ProposalReviewError(_("This fact is not supported by the source."))


def _ensure_review_status(status) -> None:
    if status == "rejected":
        raise ProposalReviewError(_("A rejected proposal cannot be applied."))
    if status == "blocked":
        raise ProposalReviewError(_("A blocked proposal cannot be applied."))
    if status == "conflict":
        raise ProposalReviewError(_("A conflicting proposal cannot be applied."))
    if status in {"superseded", "obsolete"}:
        raise ProposalReviewError(_("A superseded proposal cannot be applied."))


def _ensure_promotion_allowed(proposal: OrganizationAtlasExtractionProposal, payload: dict) -> None:
    proof = resolve_proposal_proof(proposal)
    if proof.get("status") != "located":
        raise ProposalReviewError(_("This fact needs a located citation before it can be applied."))
    decision = evaluate_promotion(
        proposal.action,
        payload,
        str(proof.get("source_text") or ""),
        location_status="located",
        verification=str(payload.get("verification") or ""),
        attested_dates=_proposal_attested_dates(proposal),
    )
    if decision["decision"] != "eligible":
        raise ProposalReviewError(_("This fact is not supported by the source."))
    if payload.get("location_status") in {"ambiguous", "unlocated"}:
        raise ProposalReviewError(_("This fact needs a located citation before it can be applied."))


def _ensure_ambiguous_identity(proposal: OrganizationAtlasExtractionProposal, payload: dict) -> None:
    if payload.get("identity") != "ambiguous" or payload.get("chosen_person_id"):
        return
    resolved = proposal.action in {"add_officer", "close_officer", "update_officer", "add_stakeholder"}
    if not resolved or _applied_person(proposal) is None:
        raise ProposalReviewError(_("An ambiguous identity needs a chosen person before it can be applied."))


def _ensure_matched_person(proposal: OrganizationAtlasExtractionProposal, payload: dict) -> None:
    if not _matched_person_changed(proposal):
        return
    payload["review_status"] = "conflict"
    proposal.payload = payload
    proposal.save(update_fields=["payload", "updated_at"])
    raise ProposalReviewError(_("The matched business record changed after the proposal was generated."))


def _ensure_dependencies_applied(proposal: OrganizationAtlasExtractionProposal) -> None:
    for dependency in _dependency_proposals(proposal):
        dep_status = (dependency.payload or {}).get("review_status")
        if dep_status in {"rejected", "blocked"}:
            raise ProposalReviewError(_("A dependent proposal cannot be applied after a prerequisite was rejected."))
        if not dependency.applied:
            raise ProposalReviewError(_("Apply dependent proposals first."))


def _ensure_applicable(proposal: OrganizationAtlasExtractionProposal) -> None:
    payload = proposal.payload or {}
    _ensure_review_status(payload.get("review_status"))
    if proposal.action in {
        "add_event",
        "add_officer",
        "close_officer",
        "update_officer",
        "add_stakeholder",
        "add_person",
    }:
        _ensure_promotion_allowed(proposal, payload)
    _ensure_ambiguous_identity(proposal, payload)
    _ensure_matched_person(proposal, payload)
    _ensure_dependencies_applied(proposal)


def _extraction_provenance(result: dict) -> dict:
    raw_representation = result.get("representation")
    representation = raw_representation if isinstance(raw_representation, dict) else {}
    provenance = {
        "representation_id": representation.get("representation_id") or "",
        "file_hash": result.get("file_hash") or representation.get("file_hash") or "",
        "engine_version": result.get("engine_version") or "",
        "rule_version": result.get("rule_version") or "",
        "assertion_schema_version": result.get("assertion_schema_version") or "",
        "run_id": result.get("run_id") or "",
    }
    return {key: value for key, value in provenance.items() if value}


def _with_review(proposal: dict, organization, group_id: str) -> dict:
    payload = dict(proposal.get("payload") or {})
    payload.setdefault("review_status", "pending")
    payload["group_id"] = group_id
    if proposal.get("action") in {"add_person", "add_officer", "close_officer", "update_officer", "add_stakeholder"}:
        payload.update(_identity_review(organization, payload, str(proposal.get("action") or "")))
    proposal = {**proposal, "payload": payload}
    return proposal


def _identity_review(organization, payload: dict, action: str) -> dict:
    matches = _people_named(organization, payload)
    supported = [person for person in matches if _identity_supported(person, payload)]
    candidates = [_identity_candidate(organization, person) for person in matches]
    if len(supported) == 1 and not _birth_date_conflict(supported[0], payload):
        return {"identity": "matched", "candidates": candidates, "matched_person_id": supported[0].pk}
    if matches:
        return {"identity": "ambiguous", "candidates": candidates, "match_reason": "lexical_name"}
    return {"identity": "new", "candidates": []}


def _identity_candidate(organization, person: OrganizationAtlasPerson) -> dict:
    roles = list(person.roles.filter(organization=organization).order_by("pk"))
    return {
        "id": person.pk,
        "name": person.full_name,
        "role": ", ".join(dict.fromkeys(role.title for role in roles if role.title)),
        "kind": roles[0].kind if roles else "",
        "birth_date": "" if person.birth_date is None else str(person.birth),
    }


def _identity_supported(person: OrganizationAtlasPerson, payload: dict) -> bool:
    birth = _payload_birth(payload)
    return birth.precision == DatePrecision.DAY and person.birth == birth


def _matched_person_changed(proposal: OrganizationAtlasExtractionProposal) -> bool:
    if proposal.action not in _OFFICER_ACTIONS:
        return False
    payload = proposal.payload or {}
    if payload.get("chosen_person_id") or payload.get("identity") != "matched":
        return False
    matched_id = payload.get("matched_person_id")
    if not matched_id:
        return False
    person = _organization_person(proposal.organization, matched_id)
    if person is None:
        return True
    if proposal.target_object_id is None:
        # A new office, whatever the person already holds.
        return False
    office = proposal.target
    if not isinstance(office, OrganizationAtlasPartyRole) or office.party_object_id != person.pk:
        return True
    role = str(payload.get("role") or "").strip().casefold()
    return bool(role) and office.title.casefold() not in ("", role)


def _birth_date_conflict(person: OrganizationAtlasPerson, payload: dict) -> bool:
    described = OrganizationAtlasPerson(person_kind=person.person_kind)
    described.birth = _payload_birth(payload)
    return "birth_date" in contradictions(person, described)


def _payload_birth(payload: dict) -> PartialDate:
    try:
        return PartialDate.parse(str(payload.get("birth_date") or ""))
    except ValueError:
        return PartialDate.unknown()


def _organization_person(organization, person_id) -> OrganizationAtlasPerson | None:
    return OrganizationAtlasPerson.objects.filter(pk=person_id, roles__organization=organization).distinct().first()


def _people_named(organization, payload: dict, kind: str | None = None) -> list[OrganizationAtlasPerson]:
    wanted = _normalized_person_name(payload)
    if not wanted:
        return []
    roles = OrganizationAtlasPartyRole.objects.of_people().filter(subject_object_id=organization.pk)
    if kind:
        roles = roles.of_kind(kind)
    people = OrganizationAtlasPerson.objects.filter(pk__in=roles.values("party_object_id")).order_by("pk")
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
        return _apply_person(proposal)
    if proposal.action == "keep_fact":
        return None
    if proposal.action == "add_event":
        if str((proposal.payload or {}).get("modality") or "actual") != "actual":
            raise ProposalReviewError(_("This fact is not an attested realized event."))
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
        metadata={
            "proposal_id": proposal.pk,
            "source_text": proposal.source_text,
            "instance_id": str(payload.get("instance_id") or ""),
        },
    )


def _person_role(person: OrganizationAtlasPerson, organization, payload: dict) -> OrganizationAtlasPartyRole | None:
    """Return the office of a person that a proposal is about, the open ones first."""
    role = str(payload.get("role") or "").strip()
    held = (
        OrganizationAtlasPartyRole.objects.of_people()
        .of_kind("officer")
        .filter(subject_object_id=organization.pk, party_object_id=person.pk)
    )
    offices = sorted(
        (office for office in held if _in_period(office, payload)),
        key=lambda office: (office.valid_to is not None, office.pk),
    )
    if not role:
        return offices[0] if offices else None
    for wanted in (role.casefold(), ""):
        for office in offices:
            if office.title.casefold() == wanted:
                return office
    return None


def _in_period(office: OrganizationAtlasPartyRole, payload: dict) -> bool:
    """Whether an office was held at the dates of a proposal."""
    starts, ends = _as_date(payload.get("valid_from")), _as_date(payload.get("valid_to"))
    return not (starts and office.valid_to and office.valid_to < starts) and not (
        ends and office.valid_from and ends < office.valid_from
    )


def _set_identity_target(proposal: OrganizationAtlasExtractionProposal, person: OrganizationAtlasPerson) -> None:
    if proposal.action not in _OFFICER_ACTIONS:
        proposal.target = person
        return
    office = _person_role(person, proposal.organization, proposal.payload or {})
    proposal.target_content_type = ContentType.objects.get_for_model(OrganizationAtlasPartyRole)
    proposal.target_object_id = office.pk if office is not None else None


def _existing_officer(
    proposal: OrganizationAtlasExtractionProposal, payload: dict
) -> OrganizationAtlasPartyRole | None:
    chosen = _chosen_person(proposal)
    if chosen is not None:
        return _person_role(chosen, proposal.organization, payload)
    if isinstance(proposal.target, OrganizationAtlasPartyRole):
        return proposal.target
    existing = _matching_officer(proposal.organization, payload, open_only=True) or _matching_officer(
        proposal.organization, payload, open_only=False
    )
    if existing is None:
        applied = _applied_person(proposal)
        if applied is not None:
            existing = _person_role(applied, proposal.organization, payload)
    return existing


def _close_existing_officer(existing: OrganizationAtlasPartyRole, valid_to) -> OrganizationAtlasPartyRole:
    if existing.valid_to is None:
        existing.valid_to = valid_to
        existing.save(update_fields=["valid_to", "updated_at"])
    return existing


def _reuse_existing_officer(existing: OrganizationAtlasPartyRole, role: str, valid_from):
    update_fields = []
    if role and not existing.title:
        existing.title = role[:255]
        update_fields.append("title")
    if valid_from and existing.valid_from is None:
        existing.valid_from = valid_from
        update_fields.append("valid_from")
    if update_fields:
        existing.save(update_fields=[*update_fields, "updated_at"])
    if existing.valid_to is None:
        return existing
    if valid_from and existing.valid_to < valid_from:
        return None
    return existing


def _save_new_officer(proposal: OrganizationAtlasExtractionProposal, *, close: bool, valid_from, valid_to):
    office = _new_officer(proposal)
    if close:
        office.valid_to = valid_to
        if office.valid_from and office.valid_to and office.valid_to < office.valid_from:
            office.valid_from = office.valid_to
    elif valid_from:
        office.valid_from = valid_from
    office.save()
    match_person(office.person)
    return office


def _apply_officer(proposal: OrganizationAtlasExtractionProposal, *, close: bool) -> OrganizationAtlasPartyRole:
    payload = proposal.payload or {}
    role = str(payload.get("role") or "").strip()
    existing = _existing_officer(proposal, payload)
    valid_from = _as_date(payload.get("valid_from"))
    valid_to = _as_date(payload.get("valid_to"))
    if close and not valid_to:
        raise ProposalReviewError(_("Closing a mandate needs a known end date."))
    if existing and close:
        return _close_existing_officer(existing, valid_to)
    if existing:
        existing = _reuse_existing_officer(existing, role, valid_from)
        if existing is not None:
            return existing
    return _save_new_officer(proposal, close=close, valid_from=valid_from, valid_to=valid_to)


def _apply_stakeholder(proposal: OrganizationAtlasExtractionProposal) -> OrganizationAtlasStakeholderRelation:
    person = _applied_person(proposal) or _apply_person(proposal)
    _ensure_owner_role(proposal, person)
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
            raise ProposalReviewError(_("The proposed ownership percentage conflicts with the current record."))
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
    fingerprint = _person_fingerprint(proposal.payload or {})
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
    if not _same_identity_mention(proposal, person_proposal):
        return None
    return person_proposal.target if isinstance(person_proposal.target, OrganizationAtlasPerson) else None


def _chosen_person(proposal: OrganizationAtlasExtractionProposal):
    chosen_id = (proposal.payload or {}).get("chosen_person_id")
    if not chosen_id:
        return None
    return _organization_person(proposal.organization, chosen_id)


def _apply_person(proposal: OrganizationAtlasExtractionProposal) -> OrganizationAtlasPerson:
    chosen = _chosen_person(proposal)
    if chosen is not None:
        return chosen
    if isinstance(proposal.target, OrganizationAtlasPerson):
        return proposal.target
    payload = proposal.payload or {}
    matched_id = payload.get("matched_person_id")
    if matched_id:
        matched = _organization_person(proposal.organization, matched_id)
        if matched is not None:
            return matched
    person = _create_person(proposal)
    match_person(person)
    return person


def _ensure_owner_role(proposal: OrganizationAtlasExtractionProposal, person: OrganizationAtlasPerson) -> None:
    roles = OrganizationAtlasPartyRole.objects.of_people().of_kind("owner")
    held = roles.filter(subject_object_id=proposal.organization_id, party_object_id=person.pk)
    if held.filter(valid_to__isnull=True).exists():
        return
    OrganizationAtlasPartyRole.objects.create(
        party=person,
        organization=proposal.organization,
        role=party_role(BENEFICIAL_OWNER),
        source=proposal.source,
        country_code=proposal.country_code,
        metadata=_person_metadata(proposal),
    )


def _new_officer(proposal: OrganizationAtlasExtractionProposal) -> OrganizationAtlasPartyRole:
    person = _chosen_person(proposal) or _applied_person(proposal) or _create_person(proposal)
    return OrganizationAtlasPartyRole(
        party=person,
        subject=proposal.organization,
        role=party_role(OFFICER),
        title=str((proposal.payload or {}).get("role") or "")[:255],
        source=proposal.source,
        country_code=proposal.country_code,
        metadata=_person_metadata(proposal),
    )


def _create_person(proposal: OrganizationAtlasExtractionProposal) -> OrganizationAtlasPerson:
    payload = proposal.payload or {}
    name = str(payload.get("name") or "").strip()
    person_kind = str(payload.get("person_kind") or "natural")
    first_name = str(payload.get("first_name") or "")
    last_name = str(payload.get("last_name") or "")
    denomination = str(payload.get("denomination") or "")
    if not first_name and not last_name and not denomination:
        first_name, last_name, denomination = _split_name(name, person_kind)
    return OrganizationAtlasPerson.objects.create(
        person_kind=person_kind,
        first_name=first_name[:100],
        last_name=last_name[:100],
        denomination=denomination[:255],
        source=proposal.source,
        country_code=proposal.country_code,
        metadata=_person_metadata(proposal),
    )


def _matching_officer(organization, payload: dict, *, open_only: bool) -> OrganizationAtlasPartyRole | None:
    payload = payload or {}
    role = str(payload.get("role") or "").strip()
    offices = (
        OrganizationAtlasPartyRole.objects.of_people()
        .of_kind("officer")
        .filter(
            subject_object_id=organization.pk,
            title__iexact=role,
        )
    )
    if open_only:
        offices = offices.filter(valid_to__isnull=True)
    for office in offices:
        if _in_period(office, payload) and _same_officer(office.person, payload):
            return office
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
        target = _organization_person(organization, matched_id) if matched_id else None
    elif action == "add_event":
        model = OrganizationAtlasEvent
        target = _matching_event_values(organization, document, payload)
    elif action in _OFFICER_ACTIONS:
        model = OrganizationAtlasPartyRole
        target = _matching_officer(organization, payload, open_only=True) or _matching_officer(
            organization, payload, open_only=False
        )
        starts = _as_date(payload.get("valid_from"))
        if action != "close_officer" and target is not None and target.valid_to and starts and target.valid_to < starts:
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


def _match_event_on_document(same_document, instance_id: str, description: str):
    for candidate in same_document:
        metadata = candidate.metadata or {}
        if instance_id and metadata.get("instance_id") == instance_id:
            return candidate
        if description and candidate.description == description:
            return candidate
    return None


def _match_event_by_fields(matches, title: str, description: str):
    for candidate in matches:
        if title and candidate.title == title and (not description or candidate.description == description):
            return candidate
        if description and candidate.description == description:
            return candidate
    return None


def _matching_event_values(organization, document, payload: dict):
    event_date = _as_date(payload.get("date"))
    matches = OrganizationAtlasEvent.objects.filter(
        organization=organization,
        event_type=str(payload.get("event_type") or "")[:100],
        date=event_date,
    )
    title = str(payload.get("title") or "").strip()
    description = str(payload.get("description") or "").strip()
    instance_id = str(payload.get("instance_id") or "")
    if document is not None:
        matched = _match_event_on_document(matches.filter(document=document), instance_id, description)
        if matched is not None:
            return matched
        if event_date is None:
            return None
    elif event_date is None:
        return None
    return _match_event_by_fields(matches, title, description)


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
        roles__organization=organization,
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
    fingerprint = _person_fingerprint(proposal.payload or {})
    if fingerprint in person_fingerprints:
        return [fingerprint]
    mention_id = str((proposal.payload or {}).get("mention_id") or "")
    if mention_id:
        for candidate, person_proposal in person_fingerprints.items():
            mention_ids = (person_proposal.payload or {}).get("mention_ids") or []
            if mention_id in mention_ids or mention_id == (person_proposal.payload or {}).get("mention_id"):
                return [candidate]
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
    sorter: TopologicalSorter[OrganizationAtlasExtractionProposal] = TopologicalSorter()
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
        raise ProposalReviewError(_("Proposal dependencies contain a cycle.")) from exc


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
        identity_key = _normalized_person_name(payload)
        year = str(payload.get("birth_year") or birth_year(str(row.get("source_text") or "")))
        if year and not str(payload.get("identity_key") or "").endswith(f":{year}"):
            identity_key = f"{identity_key}:{year}"
        payload.setdefault("identity_key", identity_key)
        payload.setdefault("mention_id", _mention_id(row))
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


def _related_identity_payload(related, proposal, identity_key: str, person: OrganizationAtlasPerson) -> dict | None:
    if related.pk == proposal.pk or related.applied or related.action not in _IDENTITY_ACTIONS:
        return None
    payload = dict(related.payload or {})
    related_key = str(payload.get("identity_key") or _normalized_person_name(payload))
    if related_key != identity_key:
        return None
    if not _same_mention(proposal.payload or {}, payload):
        return None
    allowed = {int(item["id"]) for item in payload.get("candidates") or [] if item.get("id")}
    if allowed and person.pk not in allowed:
        return None
    return payload


def _store_propagated_identity(related, person: OrganizationAtlasPerson, payload: dict) -> None:
    payload["chosen_person_id"] = person.pk
    payload["identity"] = "matched"
    payload["matched_person_id"] = person.pk
    if payload.get("review_status") == "blocked":
        payload["review_status"] = "pending"
    related.payload = payload
    update_fields = ["payload", "updated_at"]
    if related.action != "add_stakeholder":
        _set_identity_target(related, person)
        update_fields.extend(["target_content_type", "target_object_id"])
    related.save(update_fields=update_fields)


def _propagate_identity(proposal: OrganizationAtlasExtractionProposal, person: OrganizationAtlasPerson) -> None:
    if proposal.extracted_from is None:
        return
    identity_key = str((proposal.payload or {}).get("identity_key") or _normalized_person_name(proposal.payload or {}))
    if not identity_key:
        return
    for related in _source_proposals(proposal.extracted_from):
        payload = _related_identity_payload(related, proposal, identity_key, person)
        if payload is None:
            continue
        _store_propagated_identity(related, person, payload)


def _same_mention(source: dict, related: dict) -> bool:
    source_mention = str(source.get("mention_id") or "")
    related_mention = str(related.get("mention_id") or "")
    return bool(source_mention) and source_mention == related_mention


def _same_identity_mention(
    proposal: OrganizationAtlasExtractionProposal,
    person_proposal: OrganizationAtlasExtractionProposal,
) -> bool:
    payload = proposal.payload or {}
    person_payload = person_proposal.payload or {}
    mention_ids = [item for item in person_payload.get("mention_ids") or [] if item]
    if payload.get("identity") != "ambiguous" and person_payload.get("identity") != "ambiguous":
        return True
    if len(mention_ids) <= 1:
        return True
    return _same_mention(payload, person_payload)


def _person_fingerprint(payload: dict) -> str:
    identity_key = str(payload.get("identity_key") or _normalized_person_name(payload))
    return f"add_person:{identity_key}"


def _mention_id(proposal: dict) -> str:
    payload = proposal.get("payload") or {}
    raw = "|".join(
        [
            str(payload.get("name") or proposal.get("title") or ""),
            str(proposal.get("source_page") or ""),
            str(proposal.get("source_text") or ""),
        ]
    )
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def _instance_key(fact: dict) -> str:
    raw = "|".join(
        [
            str(fact.get("normalized_value") or ""),
            str(fact.get("source_page") or ""),
            str(fact.get("source_text") or ""),
        ]
    )
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def _dated_claim_for(fact: dict, claims: list[dict]) -> dict:
    event = str(fact.get("normalized_value") or "")
    page = fact.get("source_page")
    source = str(fact.get("source_text") or "")
    matches = []
    for claim in claims:
        if claim.get("predicate") not in {"dated", "occurred_on"}:
            continue
        if str(claim.get("subject") or "") != event:
            continue
        if page and claim.get("source_page") not in {None, page}:
            continue
        claim_source = str(claim.get("source_text") or "")
        if source and claim_source and source not in claim_source and claim_source not in source:
            continue
        if claim.get("verification") not in {"", "supported_by_source"}:
            continue
        matches.append(claim)
    supported = [claim for claim in matches if claim.get("verification") == "supported_by_source"]
    if len(supported) == 1:
        return supported[0]
    if len(matches) == 1 and matches[0].get("verification") in {"", "supported_by_source"}:
        return matches[0]
    return {}


def _proposal_signature(proposal) -> str:
    raw_payload = proposal.get("payload") if isinstance(proposal, dict) else (proposal.payload or {})
    payload = raw_payload if isinstance(raw_payload, dict) else {}
    source_text = proposal.get("source_text") if isinstance(proposal, dict) else proposal.source_text
    action = proposal.get("action") if isinstance(proposal, dict) else proposal.action
    relevant = {
        "action": action,
        "source_text": source_text or "",
        "name": payload.get("name") or "",
        "role": payload.get("role") or "",
        "percentage": payload.get("percentage") or "",
        "basis": payload.get("basis") or "",
        "modality": payload.get("modality") or "",
        "date": payload.get("date") or "",
        "value": payload.get("value") or "",
        "predicate": payload.get("predicate") or "",
    }
    return hashlib.sha256(repr(sorted(relevant.items())).encode()).hexdigest()[:16]


def _upsert_proposal(
    proposal: dict,
    *,
    content_type,
    extracted_from,
    organization,
    source: str,
    country_code: str,
    targets: dict,
) -> int:
    existing = OrganizationAtlasExtractionProposal.objects.filter(
        content_type=content_type,
        object_id=extracted_from.pk,
        fingerprint=proposal["fingerprint"],
    ).first()
    defaults = {
        "organization": organization,
        "source": source,
        "country_code": country_code,
        **proposal,
        **targets,
    }
    if existing is None:
        OrganizationAtlasExtractionProposal.objects.create(
            content_type=content_type,
            object_id=extracted_from.pk,
            **defaults,
        )
        return 1
    if existing.applied:
        if _proposal_signature(existing) != _proposal_signature(proposal):
            revision = f"{proposal['fingerprint']}:correction:{_proposal_signature(proposal)}"[:255]
            _row, created = OrganizationAtlasExtractionProposal.objects.get_or_create(
                content_type=content_type,
                object_id=extracted_from.pk,
                fingerprint=revision,
                defaults={
                    **defaults,
                    "fingerprint": revision,
                    "action": "keep_fact",
                    "title": f"Correction: {proposal['title']}"[:255],
                },
            )
            return 1 if created else 0
        return 0
    status = (existing.payload or {}).get("review_status")
    if status == "rejected":
        return 0
    if _proposal_signature(existing) == _proposal_signature(proposal):
        payload = dict(existing.payload or {})
        changed = False
        if status == "obsolete":
            payload["review_status"] = "pending"
            changed = True
        incoming = proposal.get("payload") or {}
        for key in (
            "representation_id",
            "file_hash",
            "engine_version",
            "rule_version",
            "assertion_schema_version",
            "run_id",
        ):
            if incoming.get(key) and not payload.get(key):
                payload[key] = incoming[key]
                changed = True
        if changed:
            existing.payload = payload
            existing.save(update_fields=["payload", "updated_at"])
        return 0
    existing.fingerprint = f"{existing.fingerprint}:superseded:{existing.pk}"[:255]
    payload = dict(existing.payload or {})
    payload["review_status"] = "superseded"
    existing.payload = payload
    existing.save(update_fields=["fingerprint", "payload", "updated_at"])
    OrganizationAtlasExtractionProposal.objects.create(
        content_type=content_type,
        object_id=extracted_from.pk,
        **defaults,
    )
    return 1


def _obsolete_missing_proposals(extracted_from, seen_fingerprints: set[str]) -> None:
    for proposal in _source_proposals(extracted_from):
        if proposal.applied or proposal.fingerprint in seen_fingerprints:
            continue
        payload = dict(proposal.payload or {})
        if payload.get("review_status") in {"rejected", "superseded", "obsolete"}:
            continue
        if ":superseded:" in proposal.fingerprint or ":correction:" in proposal.fingerprint:
            continue
        payload["review_status"] = "obsolete"
        proposal.payload = payload
        proposal.save(update_fields=["payload", "updated_at"])
