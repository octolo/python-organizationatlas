"""Shared factuality gates for extraction and proposal planning."""

from __future__ import annotations

import re
from typing import Any

from .assertions import normalize_modality, percentage_basis
from .engine import event_modality
from .relations import holding_relation, mandate_relation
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
    if _guest_without_role(text):
        return False
    if name and role:
        return mandate_relation(text, name, role)["status"] == "supported"
    return True


def _guest_without_role(text: str) -> bool:
    return bool(
        _GUEST.search(text)
        and not re.search(
            r"\b(nomm|président|president|directeur|gérant|gerant|administrateur)",
            text,
            flags=re.IGNORECASE,
        )
    )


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
    if not _mandate_names_supported(source_text, name, role):
        return False
    return _promotable_modality(modality, origin)


def _mandate_names_supported(source_text: str, name: str, role: str) -> bool:
    if name or role:
        return mandate_relation_supported(source_text, name, role)
    if role == "" and name == "":
        return bool(
            re.search(
                r"\b(président|president|présidente|presidente|directeur|directrice|gérant|gerant|administrateur|administratrice|nomm)",
                source_text or "",
                flags=re.IGNORECASE,
            )
        )
    return True


def _promotable_modality(modality: Any, origin: str) -> bool:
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
    if inferred in {"capital", "voting_rights", "profits", "shares"}:
        return inferred
    if declared_basis and inferred in {"", "holding"} and declared_basis == inferred:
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
    if not _holding_source_open(source_text, percentage, subject):
        return False
    inferred = resolved_holding_basis(source_text, percentage, "")
    declared = str(basis or "").strip().casefold()
    if declared and inferred and declared != inferred:
        return False
    return inferred == "capital"


def _holding_source_mentions(source_text: str, percentage: str, subject: str) -> bool:
    if percentage and not percentage_in_source(source_text, percentage):
        return False
    if not subject or not mention_in_source(subject, source_text):
        return False
    if percentage and holding_relation(source_text, subject, percentage)["status"] != "supported":
        return False
    return True


def _holding_source_open(source_text: str, percentage: str, subject: str) -> bool:
    if holding_negated(source_text) or holding_conditional(source_text):
        return False
    if not _HOLDING.search(source_text or ""):
        return False
    return _holding_source_mentions(source_text, percentage, subject)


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
    if not _event_reference_present(name, source_text):
        return False
    return resolved_event_modality(source_text, name, declared) == "actual"


def _event_reference_present(name: str, source_text: str) -> bool:
    if name and source_text and not event_supported_by_source(name, source_text):
        return False
    return True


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
