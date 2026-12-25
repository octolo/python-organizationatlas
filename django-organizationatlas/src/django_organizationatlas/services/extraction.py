"""Extract search data from stored organization documents and events."""

import hashlib
import json

from django.contrib.contenttypes.models import ContentType
from organizationatlas.extraction import (
    ENGINE_VERSION,
    DocumentReadError,
    compare_results,
    enhance_extraction,
    extract_document,
    extract_text,
    normalize_extraction_mode,
    pages_from_representation,
    prompt_fingerprint,
    read_document_pages,
    summarize_pages,
)
from organizationatlas.extraction.ai import AI_CONTRACT_VERSION, current_ai_model
from organizationatlas.extraction.assertions import ASSERTION_SCHEMA_VERSION, attach_assertions
from organizationatlas.extraction.canonical import SCHEMA_VERSION
from organizationatlas.extraction.rules import RULE_VERSION

from ..models import (
    OrganizationAtlasDocument,
    OrganizationAtlasEvent,
    OrganizationAtlasExtractionProposal,
)

_RESUME_LENGTH = 500
_EVENT_TEXT_KEYS = (
    "familleavis_lib",
    "commercant",
    "tribunal",
    "administration",
    "activite",
    "descriptif",
    "complementJugement",
    "typeDepot",
)


def extract_stored_document(
    document: OrganizationAtlasDocument, *, force: bool = False, reread: bool = False
) -> dict:
    """Read one stored document and save the extracted facts on ``search_data``."""
    if not document.file:
        document.search_data = {
            "engine": "organizationatlas.extraction",
            "status": "empty",
            "facts": [],
            "relations": [],
        }
        document.save(update_fields=["search_data", "updated_at"])
        return document.search_data

    document.file.open("rb")
    try:
        content = document.file.read()
    finally:
        document.file.close()

    current = document.search_data if isinstance(document.search_data, dict) else {}
    filename = document.file.name or ""
    digest = hashlib.sha256(content).hexdigest()
    ai_enabled, ai_provider, mode = _extraction_settings()
    if reread:
        force = True
    if _shadow_mode():
        if not force and _shadow_is_current(
            current, digest, ai_enabled=ai_enabled, mode=mode, provider=ai_provider
        ):
            return current
    elif not force and _extraction_is_current(
        current, digest, ai_enabled=ai_enabled, mode=mode, provider=ai_provider
    ):
        return _reuse_or_replan_document(document, current)

    try:
        stored_representation = None if reread else (
            current.get("representation") if isinstance(current.get("representation"), dict) else None
        )
        result = extract_document(content, filename, representation=stored_representation, mode=mode)
        pages = pages_from_representation(result.get("representation")) or _document_pages(content, filename)
        business_context = _document_ai_context(document)
        ai_trace = None
        if ai_enabled and mode != "nlp_only":
            from .proposals import prompt_review_examples

            business_context["review_examples"] = prompt_review_examples(
                organization=document.organization,
                exclude=document,
            )
            from .ai_trace import AICallTrace

            ai_trace = AICallTrace()
            result = enhance_extraction(
                result,
                pages,
                enabled=True,
                provider=ai_provider,
                business_context=business_context,
                tracer=ai_trace,
                mode=mode,
            )
        update_fields = ["search_data", "updated_at"]
        if not _shadow_mode() and not document.resume.strip():
            resume = ""
            if ai_enabled and mode != "nlp_only":
                resume = summarize_pages(
                    pages,
                    enabled=True,
                    provider=ai_provider,
                    business_context=business_context,
                    tracer=ai_trace,
                )
            if not resume:
                resume = _resume_from_pages(pages) or _resume_from_result(result, content, filename)
            if resume:
                document.resume = resume
                update_fields.append("resume")
        if ai_trace is not None:
            result = ai_trace.attach(result)
        result = _stamp_cache(_stamp_mode(result), digest=digest, mode=mode, provider=ai_provider)
        result["extraction_history"] = _append_extraction_history(current, result)
    except Exception as exc:
        if _shadow_mode():
            return _store_shadow_error(document, current, digest, mode=mode, error=exc)
        raise
    if _shadow_mode():
        return _store_shadow(document, current, result)
    document.search_data = result
    document.save(update_fields=update_fields)
    from .proposals import propose_from_extraction

    propose_from_extraction(document, result)
    _store_proposal_coverage(document, result)
    return document.search_data


def reset_document_extraction(document: OrganizationAtlasDocument) -> None:
    """Drop stored extraction results and pending proposals for one document."""
    _delete_pending_proposals(document)
    current = document.search_data if isinstance(document.search_data, dict) else {}
    retained = {
        key: current[key]
        for key in (
            "representation",
            "file_hash",
            "filename",
            "reader",
            "evidence",
            "claims",
            "extraction_history",
        )
        if key in current
    }
    if retained:
        retained["history_retained"] = True
        retained["extraction_history"] = _append_extraction_history(current, retained)
    document.search_data = retained
    document.save(update_fields=["search_data", "updated_at"])


def extract_documents(documents, *, force: bool = False, erase: bool = False, reread: bool = False) -> int:
    """Extract documents one at a time."""
    count = 0
    for document in documents:
        if erase:
            reset_document_extraction(document)
        extract_stored_document(document, force=force, reread=reread or erase)
        count += 1
    return count


def extract_stored_event(event: OrganizationAtlasEvent, *, force: bool = False) -> dict:
    """Extract facts from one event and save them on ``search_data``."""
    text = event_extraction_text(event)
    digest = hashlib.sha256(text.encode()).hexdigest()
    current = event.search_data if isinstance(event.search_data, dict) else {}
    ai_enabled, ai_provider, mode = _extraction_settings()
    if _shadow_mode():
        if not force and _shadow_is_current(
            current, digest, ai_enabled=ai_enabled, mode=mode, provider=ai_provider
        ):
            return current
    elif not force and _extraction_is_current(
        current, digest, ai_enabled=ai_enabled, mode=mode, provider=ai_provider
    ):
        return _reuse_or_replan_event(event, current)
    try:
        result = extract_text(text, mode=mode)
        administrations = _administration_texts(event.metadata if isinstance(event.metadata, dict) else {})
        if administrations:
            from organizationatlas.extraction import parse_administration

            officers = []
            for administration in administrations:
                officers.extend(parse_administration(administration))
            result["officers"] = officers
            result["names"] = _unique_names(result, officers)
            result["claims"] = [
                claim
                for claim in result.get("claims") or []
                if claim.get("predicate") not in {"holds_role", "appointed_as", "served_as"}
            ]
            attach_assertions(result, [text] if text.strip() else [])
        result["file_hash"] = digest
        if ai_enabled and mode != "nlp_only":
            from .ai_trace import AICallTrace
            from .proposals import prompt_review_examples

            ai_trace = AICallTrace()
            business_context = _event_ai_context(event)
            business_context["review_examples"] = prompt_review_examples(
                organization=event.organization,
                exclude=event,
            )
            result = enhance_extraction(
                result,
                [text] if text.strip() else [],
                enabled=True,
                provider=ai_provider,
                business_context=business_context,
                tracer=ai_trace,
                mode=mode,
            )
            result["file_hash"] = digest
            result = ai_trace.attach(result)
        result = _stamp_cache(_stamp_mode(result), digest=digest, mode=mode, provider=ai_provider)
    except Exception as exc:
        if _shadow_mode():
            return _store_shadow_error(event, current, digest, mode=mode, error=exc)
        raise
    if _shadow_mode():
        return _store_shadow(event, current, result)
    event.search_data = result
    event.save(update_fields=["search_data", "updated_at"])
    from .proposals import propose_from_event

    propose_from_event(event, result)
    _store_proposal_coverage(event, result)
    return event.search_data


def reset_event_extraction(event: OrganizationAtlasEvent) -> None:
    """Drop stored extraction results and pending proposals for one event."""
    _delete_pending_proposals(event)
    current = event.search_data if isinstance(event.search_data, dict) else {}
    retained = {
        key: current[key]
        for key in (
            "representation",
            "file_hash",
            "filename",
            "reader",
            "evidence",
            "claims",
            "extraction_history",
        )
        if key in current
    }
    if retained:
        retained["history_retained"] = True
        retained["extraction_history"] = _append_extraction_history(current, retained)
    event.search_data = retained
    event.save(update_fields=["search_data", "updated_at"])


def extract_events(events, *, force: bool = False, erase: bool = False) -> int:
    """Extract events one at a time."""
    count = 0
    for event in events:
        if erase:
            reset_event_extraction(event)
        extract_stored_event(event, force=force)
        count += 1
    return count


def event_extraction_text(event: OrganizationAtlasEvent) -> str:
    """Build the text an event contributes to extraction."""
    parts = [event.title, event.event_type, event.description]
    if event.date:
        parts.append(event.date.isoformat())
    parts.extend(_metadata_texts(event.metadata if isinstance(event.metadata, dict) else {}))
    unique = []
    seen = set()
    for part in parts:
        text = str(part or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        unique.append(text)
    return "\n".join(unique)


def _proposals_for(obj):
    return OrganizationAtlasExtractionProposal.objects.filter(
        content_type=ContentType.objects.get_for_model(obj),
        object_id=obj.pk,
    )


def _delete_pending_proposals(obj) -> None:
    for proposal in _proposals_for(obj):
        status = (proposal.payload or {}).get("review_status")
        if proposal.applied or status in {"rejected", "superseded", "obsolete"}:
            continue
        proposal.delete()


def _metadata_texts(value) -> list[str]:
    if isinstance(value, str):
        parsed = _json_value(value)
        if parsed is not value:
            return _metadata_texts(parsed)
        return [value]
    if isinstance(value, dict):
        texts = []
        for key, item in value.items():
            if key in _EVENT_TEXT_KEYS or isinstance(item, (dict, list, str)):
                texts.extend(_metadata_texts(item))
            elif key in {"montantCapital", "dateCloture", "date", "categorieVente", "categorieCreation"}:
                texts.extend(_metadata_texts(item))
        return texts
    if isinstance(value, list):
        texts = []
        for item in value:
            texts.extend(_metadata_texts(item))
        return texts
    if value in (None, ""):
        return []
    return [str(value)]


def _administration_texts(metadata: dict) -> list[str]:
    found = []
    _collect_administration(metadata, found)
    return found


def _collect_administration(value, found: list[str]) -> None:
    if isinstance(value, str):
        parsed = _json_value(value)
        if parsed is not value:
            _collect_administration(parsed, found)
        return
    if isinstance(value, dict):
        administration = value.get("administration")
        if isinstance(administration, str) and administration.strip():
            found.append(administration)
        for key, item in value.items():
            if key != "administration":
                _collect_administration(item, found)
        return
    if isinstance(value, list):
        for item in value:
            _collect_administration(item, found)


def _unique_names(result: dict, officers: list[dict]) -> list[str]:
    names = []
    for fact in result.get("facts") or []:
        if fact.get("category") in {"person", "organization"}:
            value = fact.get("normalized_value")
            if value and value not in names:
                names.append(value)
    for officer in officers:
        name = officer.get("name")
        if name and name not in names:
            names.append(name)
    return names


def _json_value(value: str):
    text = value.strip()
    if not text or text[0] not in "{[":
        return value
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return value


def _resume_from_result(result: dict, content: bytes, filename: str) -> str:
    if result.get("status") != "extracted":
        return ""
    return _resume_from_pages(_document_pages(content, filename))


def _resume_from_pages(pages: list[str]) -> str:
    text = " ".join(" ".join(page.split()) for page in pages).strip()
    return text[:_RESUME_LENGTH]


def _document_pages(content: bytes, filename: str) -> list[str]:
    try:
        pages, _status = read_document_pages(content, filename)
    except DocumentReadError:
        return []
    return pages


def _shadow_mode() -> bool:
    from django.conf import settings

    return bool(getattr(settings, "ORGANIZATIONATLAS_EXTRACTION_SHADOW", False))


def _stamp_mode(result: dict) -> dict:
    requested = _requested_mode()
    stamped = dict(result)
    stamped["requested_mode"] = requested
    if requested != stamped.get("mode"):
        metrics = dict(stamped.get("metrics") or {})
        metrics["fallback"] = stamped.get("mode") or "nlp_only"
        stamped["metrics"] = metrics
    return stamped


def _store_shadow(source, current: dict, result: dict) -> dict:
    payload = dict(current) if isinstance(current, dict) else {}
    shadow = dict(result)
    shadow["shadow"] = True
    payload["shadow"] = shadow
    live = {key: value for key, value in payload.items() if key not in {"shadow", "shadow_comparison"}}
    if live.get("engine_version") or live.get("facts") or live.get("names"):
        payload["shadow_comparison"] = compare_results(live, result)
    else:
        payload.pop("shadow_comparison", None)
    source.search_data = payload
    source.save(update_fields=["search_data", "updated_at"])
    return payload


def _shadow_is_current(
    current: dict, digest: str, *, ai_enabled: bool, mode: str, provider: str = ""
) -> bool:
    shadow = current.get("shadow") if isinstance(current.get("shadow"), dict) else {}
    if shadow.get("status") == "error":
        return False
    return _extraction_is_current(
        shadow, digest, ai_enabled=ai_enabled, mode=mode, provider=provider
    )


def _store_shadow_error(source, current: dict, digest: str, *, mode: str, error: Exception) -> dict:
    payload = dict(current) if isinstance(current, dict) else {}
    payload["shadow"] = {
        "shadow": True,
        "status": "error",
        "error": str(error),
        "file_hash": digest,
        "mode": mode,
        "engine_version": ENGINE_VERSION,
    }
    source.search_data = payload
    source.save(update_fields=["search_data", "updated_at"])
    return payload


def _stamp_cache(result: dict, *, digest: str, mode: str, provider: str) -> dict:
    stamped = dict(result)
    stamped["cache"] = _cache_fingerprints(stamped, digest=digest, mode=mode, provider=provider)
    return stamped


def _cache_fingerprints(result: dict, *, digest: str, mode: str, provider: str) -> dict:
    from .proposals import PLANNER_VERSION

    representation = result.get("representation") if isinstance(result.get("representation"), dict) else {}
    ai_info = result.get("ai") if isinstance(result.get("ai"), dict) else {}
    return {
        "representation": _fingerprint(
            digest,
            representation.get("schema_version") or SCHEMA_VERSION,
            representation.get("reader") or result.get("reader") or "",
        ),
        "nlp": _fingerprint(digest, ENGINE_VERSION, RULE_VERSION, mode if mode == "nlp_only" else "nlp_candidates"),
        "llm": _fingerprint(
            digest,
            provider or ai_info.get("provider") or "",
            ai_info.get("model") or "",
            ai_info.get("prompt_hash") or prompt_fingerprint(),
            ai_info.get("contract_version") or AI_CONTRACT_VERSION,
            mode,
        )
        if ai_info
        else "",
        "planning": _fingerprint(ASSERTION_SCHEMA_VERSION, RULE_VERSION, PLANNER_VERSION, "verification-3"),
    }


def _expected_cache(current: dict, *, digest: str, mode: str, provider: str, ai_enabled: bool) -> dict:
    expected = _cache_fingerprints(current, digest=digest, mode=mode, provider=provider)
    if ai_enabled and mode != "nlp_only":
        stored_ai = current.get("ai") if isinstance(current.get("ai"), dict) else {}
        expected["llm"] = _fingerprint(
            digest,
            provider or stored_ai.get("provider") or "",
            current_ai_model(provider or str(stored_ai.get("provider") or "")),
            prompt_fingerprint(),
            AI_CONTRACT_VERSION,
            mode,
        )
    return expected


def _planning_is_current(current: dict) -> bool:
    stored = current.get("cache") if isinstance(current.get("cache"), dict) else {}
    if not stored.get("planning"):
        return False
    from .proposals import PLANNER_VERSION

    return stored.get("planning") == _fingerprint(ASSERTION_SCHEMA_VERSION, RULE_VERSION, PLANNER_VERSION, "verification-3")


def _reuse_or_replan_document(document: OrganizationAtlasDocument, current: dict) -> dict:
    if _planning_is_current(current):
        return current
    from .proposals import propose_from_extraction

    propose_from_extraction(document, current)
    current = dict(current)
    cache = dict(current.get("cache") or {})
    cache["planning"] = _cache_fingerprints(
        current,
        digest=str(current.get("file_hash") or ""),
        mode=str(current.get("mode") or "nlp_only"),
        provider=str((current.get("ai") or {}).get("provider") or ""),
    )["planning"]
    current["cache"] = cache
    document.search_data = current
    document.save(update_fields=["search_data", "updated_at"])
    _store_proposal_coverage(document, current)
    return document.search_data


def _reuse_or_replan_event(event: OrganizationAtlasEvent, current: dict) -> dict:
    if _planning_is_current(current):
        return current
    from .proposals import propose_from_event

    propose_from_event(event, current)
    current = dict(current)
    cache = dict(current.get("cache") or {})
    cache["planning"] = _cache_fingerprints(
        current,
        digest=str(current.get("file_hash") or ""),
        mode=str(current.get("mode") or "nlp_only"),
        provider=str((current.get("ai") or {}).get("provider") or ""),
    )["planning"]
    current["cache"] = cache
    event.search_data = current
    event.save(update_fields=["search_data", "updated_at"])
    _store_proposal_coverage(event, current)
    return event.search_data


def _append_extraction_history(current: dict, incoming: dict) -> list[dict]:
    history = [item for item in (current.get("extraction_history") or []) if isinstance(item, dict)]
    representation = current.get("representation") if isinstance(current.get("representation"), dict) else {}
    if current.get("claims") or current.get("evidence") or representation:
        snapshot = {
            "representation_id": representation.get("representation_id") or current.get("representation_id") or "",
            "run_id": current.get("run_id") or "",
            "file_hash": current.get("file_hash") or "",
            "engine_version": current.get("engine_version") or "",
            "claims": current.get("claims") or [],
            "evidence": current.get("evidence") or [],
            "representation": representation,
        }
        if not history or history[-1].get("run_id") != snapshot["run_id"] or history[-1].get("representation_id") != snapshot["representation_id"]:
            history.append(snapshot)
    incoming_history = incoming.get("extraction_history") if isinstance(incoming, dict) else None
    if incoming_history and incoming_history is not history:
        for item in incoming_history:
            if isinstance(item, dict) and item not in history:
                history.append(item)
    return history


def _fingerprint(*parts: object) -> str:
    raw = "|".join(str(part or "") for part in parts)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def store_proposal_coverage(source, result: dict) -> None:
    """Store proposal review metrics on the extracted source."""
    proposals = list(source.extraction_proposals.all())
    coverage = dict(result.get("coverage") or {})
    coverage["proposals"] = len(proposals)
    coverage["proposals_applied"] = sum(1 for proposal in proposals if proposal.applied)
    coverage["proposals_rejected"] = sum(
        1 for proposal in proposals if (proposal.payload or {}).get("review_status") == "rejected"
    )
    coverage["proposals_blocked"] = sum(
        1 for proposal in proposals if (proposal.payload or {}).get("review_status") == "blocked"
    )
    coverage["proposals_conflict"] = sum(
        1 for proposal in proposals if (proposal.payload or {}).get("review_status") == "conflict"
    )
    coverage["proposals_corrected"] = sum(1 for proposal in proposals if _proposal_was_corrected(proposal))
    coverage["proposals_applied_unchanged"] = sum(
        1 for proposal in proposals if proposal.applied and not _proposal_was_corrected(proposal)
    )
    coverage["proposals_pending"] = sum(
        1
        for proposal in proposals
        if not proposal.applied and (proposal.payload or {}).get("review_status") not in {"rejected", "blocked"}
    )
    reasons: dict[str, int] = {}
    review_times = []
    for proposal in proposals:
        payload = proposal.payload or {}
        reason = str(payload.get("reject_reason") or "").strip()
        if payload.get("review_status") == "rejected" and reason:
            reasons[reason] = reasons.get(reason, 0) + 1
        if payload.get("review_ms") is not None:
            review_times.append(int(payload.get("review_ms") or 0))
    coverage["reject_reasons"] = reasons
    coverage["proposals_reviewed"] = len(review_times)
    coverage["review_ms_total"] = sum(review_times)
    coverage["review_ms_avg"] = round(sum(review_times) / len(review_times), 2) if review_times else 0
    result = dict(result)
    result["coverage"] = coverage
    source.search_data = result
    source.save(update_fields=["search_data", "updated_at"])


def _store_proposal_coverage(source, result: dict) -> None:
    store_proposal_coverage(source, result)


def _proposal_was_corrected(proposal) -> bool:
    payload = proposal.payload or {}
    return bool(payload.get("previous_action") or payload.get("chosen_person_id"))


def _ai_settings() -> tuple[bool, str]:
    enabled, provider, _mode = _extraction_settings()
    return enabled, provider


def _requested_mode() -> str:
    from django.conf import settings

    enabled = bool(getattr(settings, "ORGANIZATIONATLAS_AI_ENABLED", False))
    requested = str(getattr(settings, "ORGANIZATIONATLAS_EXTRACTION_MODE", "") or "")
    if requested:
        return normalize_extraction_mode(requested)
    return "hybrid" if enabled else "nlp_only"


def _extraction_settings() -> tuple[bool, str, str]:
    from django.conf import settings

    enabled = bool(getattr(settings, "ORGANIZATIONATLAS_AI_ENABLED", False))
    provider = str(getattr(settings, "ORGANIZATIONATLAS_AI_PROVIDER", "") or "")
    mode = _requested_mode()
    if mode in {"llm_only", "hybrid"} and not enabled:
        mode = "nlp_only"
    return enabled, provider, mode


def _extraction_is_current(
    current: dict, digest: str, *, ai_enabled: bool, mode: str, provider: str = ""
) -> bool:
    if current.get("file_hash") != digest or current.get("engine_version") != ENGINE_VERSION:
        return False
    if current.get("rule_version") not in {None, "", RULE_VERSION}:
        return False
    if current.get("assertion_schema_version") not in {None, "", ASSERTION_SCHEMA_VERSION}:
        return False
    representation = current.get("representation") if isinstance(current.get("representation"), dict) else {}
    if representation and representation.get("schema_version") not in {None, "", SCHEMA_VERSION}:
        return False
    stored_cache = current.get("cache") if isinstance(current.get("cache"), dict) else {}
    if stored_cache:
        expected = _expected_cache(
            current, digest=digest, mode=mode, provider=provider, ai_enabled=ai_enabled
        )
        if stored_cache.get("representation") != expected.get("representation"):
            return False
        if stored_cache.get("nlp") != expected.get("nlp"):
            return False
        if ai_enabled and mode != "nlp_only" and stored_cache.get("llm") != expected.get("llm"):
            return False
    stored_mode = current.get("mode") or (
        "hybrid" if (current.get("ai") or {}).get("status") == "applied" else "nlp_only"
    )
    if stored_mode != mode:
        return False
    if ai_enabled and mode != "nlp_only":
        stored_ai = current.get("ai") or {}
        if stored_ai.get("status") != "applied":
            return False
        stored_provider = str(stored_ai.get("provider") or "")
        if provider and stored_provider and stored_provider != provider:
            return False
        if str(stored_ai.get("prompt_hash") or "") != prompt_fingerprint():
            return False
        if str(stored_ai.get("contract_version") or "") != AI_CONTRACT_VERSION:
            return False
        stored_model = str(stored_ai.get("model") or "")
        current_model = current_ai_model(provider or stored_provider)
        if not stored_ai.get("model_known") or not stored_model or not current_model:
            return False
        return stored_model == current_model
    return True


def _document_ai_context(document: OrganizationAtlasDocument) -> dict:
    return {
        "organization": document.organization.denomination if document.organization_id else "",
        "document_type": document.document_type,
        "title": document.title,
        "date": document.date.isoformat() if document.date else None,
    }


def _event_ai_context(event: OrganizationAtlasEvent) -> dict:
    return {
        "organization": event.organization.denomination if event.organization_id else "",
        "event_type": event.event_type,
        "title": event.title,
        "date": event.date.isoformat() if event.date else None,
    }
