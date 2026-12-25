"""Shared factuality gates for extraction and proposal planning."""

from __future__ import annotations

import re
from typing import Any

from .assertions import normalize_modality, percentage_basis
from .engine import event_modality
from .values import event_supported_by_source, holding_conditional, mention_in_source, percentage_in_source

PROMOTABLE_MODALITIES = {"actual", "decided"}
BLOCKED_MODALITIES = {
    "unknown",
    "rejected",
    "proposed",
    "authorized",
    "conditional",
    "cancelled",
    "canceled",
    "planned",
}
_REJECTED = re.compile(r"\b(rejetée?s?|rejetee?s?|refusée?s?|refusee?s?)\b", flags=re.IGNORECASE)
_HYPOTHETICAL = re.compile(
    r"\b(pourrait|pourraient)\b",
    flags=re.IGNORECASE,
)
_DRAFT = re.compile(r"\b(projets?|à venir|a venir)\b", flags=re.IGNORECASE)
_AUTHORIZED = re.compile(
    r"\b(autorise|autorisent|autorisation|autorisée?s?|autorisee?s?)\b",
    flags=re.IGNORECASE,
)
_HOLDING = re.compile(
    r"\b(détient|detient|détiennent|detiennent|possède|possede|possèdent|possedent|détention|detention)\b",
    flags=re.IGNORECASE,
)
_NEGATED_HOLDING = re.compile(
    r"\b(?:ne\s+(?:détient|detient|détiennent|detiennent|possède|possede|possèdent|possedent)\s+pas|"
    r"n['’](?:en\s+)?(?:détient|detient|possède|possede)\s+pas)\b",
    flags=re.IGNORECASE,
)
_PREDECESSOR = re.compile(r"\b(prédécesseur|predecesseur|ancienne?|ex-)\b", flags=re.IGNORECASE)
_NEGATED_MANDATE = re.compile(
    r"\bne\b.{0,40}\bpas\b.{0,40}\b(?:nomm|président|president|directeur|gérant|gerant|administrateur)\b|"
    r"\bne\b.{0,20}\b(?:est|sera|a été|a ete)\s+pas\s+(?:nomm|président|president)|"
    r"\bn['’](?:est|était|etait|a)\s+pas\b.{0,40}\b(?:nomm|président|president|directeur|gérant|gerant|administrateur|présidente|presidente)\b",
    flags=re.IGNORECASE,
)
_ROLE_LINK = re.compile(
    r",|\||comme|qualité|qualite|nomm|désign|design|\best\b|\bsont\b|\bélue?s?\b|\belue?s?\b",
    flags=re.IGNORECASE,
)
_GUEST = re.compile(
    r"\b(invitée?s?|invitee?s?|présente?s?|presente?s?|assiste|destinataire)\b",
    flags=re.IGNORECASE,
)


def source_blocks_mandate(source_text: str) -> bool:
    text = source_text or ""
    return bool(
        _REJECTED.search(text)
        or _HYPOTHETICAL.search(text)
        or _DRAFT.search(text)
        or _NEGATED_MANDATE.search(text)
        or _PREDECESSOR.search(text)
    )


def mandate_relation_supported(source_text: str, name: str = "", role: str = "") -> bool:
    """Return whether the quote positively ties this person to this role."""
    text = source_text or ""
    if source_blocks_mandate(text):
        return False
    if name and not mention_in_source(name, text):
        return False
    if role and not mention_in_source(role, text):
        return False
    if _GUEST.search(text) and not re.search(
        r"\b(nomm|président|president|directeur|gérant|gerant|administrateur)",
        text,
        flags=re.IGNORECASE,
    ):
        return False
    return True


def fold_find(text: str, mention: str) -> int:
    from .values import fold_text

    haystack = fold_text(text)
    needle = fold_text(mention)
    return haystack.find(needle) if needle else -1


def mandate_promotable(
    source_text: str,
    modality: Any = "",
    *,
    origin: str = "",
    name: str = "",
    role: str = "",
) -> bool:
    """Return whether a mandate mention may become an applicable officer proposal."""
    if source_blocks_mandate(source_text):
        return False
    if name or role:
        if not mandate_relation_supported(source_text, name, role):
            return False
    elif role == "" and name == "":
        # Apply-time callers always pass name and role. Bare source checks still
        # require a positive role mention rather than the absence of blockers.
        if not re.search(
            r"\b(président|president|présidente|presidente|directeur|directrice|gérant|gerant|administrateur|administratrice|nomm)",
            source_text or "",
            flags=re.IGNORECASE,
        ):
            return False
    value = str(modality or "").strip()
    if not value:
        return True
    normalized = normalize_modality(value)
    if origin == "nlp" and normalized == "unknown":
        return True
    return normalized in PROMOTABLE_MODALITIES


def holding_negated(source_text: str) -> bool:
    return bool(_NEGATED_HOLDING.search(source_text or ""))


def resolved_holding_basis(source_text: str, percentage: str, declared: str = "") -> str:
    inferred = percentage_basis(source_text, percentage)
    declared_basis = str(declared or "").strip().casefold()
    if inferred in {"capital", "voting_rights"}:
        return inferred
    if declared_basis in {"capital", "voting_rights"}:
        return declared_basis
    return inferred


def holding_promotable(
    source_text: str,
    percentage: str = "",
    basis: str = "",
    *,
    subject: str = "",
) -> bool:
    """Return whether a holding may become a capital stakeholder proposal."""
    if holding_negated(source_text) or holding_conditional(source_text):
        return False
    if not _HOLDING.search(source_text or ""):
        return False
    if percentage and not percentage_in_source(source_text, percentage):
        return False
    if subject and not mention_in_source(subject, source_text):
        return False
    resolved = resolved_holding_basis(source_text, percentage, basis)
    return resolved == "capital"


def resolved_event_modality(
    source_text: str,
    event_name: str,
    declared: Any = "",
    *,
    page_text: str = "",
) -> str:
    """Prefer source modality over a model-declared actual status."""
    source = event_modality(source_text, event_name, page_text=page_text)
    declared_modality = normalize_modality(declared) if str(declared or "").strip() else ""
    if not declared_modality or declared_modality in {"actual", "unknown"}:
        return source
    if source in {"actual", "unknown"}:
        return declared_modality
    return source


def event_promotable(fact: dict[str, Any]) -> bool:
    if str(fact.get("verification") or "") in {"contradicted", "unsupported", "unverified", "invalid"}:
        return False
    name = str(fact.get("normalized_value") or fact.get("value") or "")
    source_text = str(fact.get("source_text") or "")
    declared = str(fact.get("modality") or "")
    if declared and declared != "actual":
        return False
    if name and source_text and not event_supported_by_source(name, source_text):
        return False
    return resolved_event_modality(source_text, name, declared) == "actual"


def claim_blocks_mandate(claim: dict[str, Any], name: str, role: str) -> bool:
    predicate = str(claim.get("predicate") or "").strip().casefold()
    if predicate not in {"holds_role", "served_as", "appointed_as"}:
        return False
    subject = str(claim.get("subject") or "").strip()
    obj = str(claim.get("object") or "").strip()
    if subject.casefold() != name.casefold() or obj.casefold() != role.casefold():
        return False
    return not mandate_promotable(
        str(claim.get("source_text") or ""),
        claim.get("modality"),
        origin=str(claim.get("origin") or ""),
        name=subject,
        role=obj,
    )
