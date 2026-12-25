"""Optional local named-entity recognition."""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

_PERSON_LABELS = {"PER", "PERSON"}
_ORG_LABELS = {"ORG"}
_PLACE_LABELS = {"LOC", "GPE"}
_SKIP_ORGS = {
    "société",
    "societe",
    "la société",
    "la societe",
    "societe par actions simplifiee",
    "société par actions",
    "s.a.s.",
    "sas",
    "sa",
    "sarl",
    "denomination",
    "dénomination",
    "souscripteurs",
    "versements",
}
_NOISE = {
    "actif",
    "passif",
    "bilan",
    "annexe",
    "capital",
    "capitaux",
    "chiffre",
    "clients",
    "créances",
    "creances",
    "dont",
    "cessions",
    "commercial",
    "exercice",
    "financiers",
    "fonds",
    "groupe",
    "immobilisations",
    "impôts",
    "impots",
    "installations",
    "montant",
    "observations",
    "poste",
    "prêts",
    "prets",
    "primes",
    "produits",
    "reprises",
    "rémunération",
    "remuneration",
    "résultat",
    "resultat",
    "stock",
    "terrains",
    "total",
    "valeur",
    "valeurs",
}
_PERSON_NOISE = {
    "commerce",
    "délai",
    "delai",
    "prorogation",
    "registre",
    "sociétés",
    "societes",
    "tribunal",
    "président",
    "presidente",
    "president",
    "présidente",
}
_NUMBER_WORDS = {
    "un",
    "une",
    "deux",
    "trois",
    "quatre",
    "cinq",
    "six",
    "sept",
    "huit",
    "neuf",
    "dix",
    "onze",
    "douze",
    "treize",
    "quatorze",
    "quinze",
    "seize",
    "vingt",
    "trente",
    "quarante",
    "cinquante",
    "soixante",
    "cent",
    "mille",
    "million",
    "millions",
    "milliard",
    "milliards",
    "euro",
    "euros",
}
_ORG_PREFIX = re.compile(r"^(?:st[ée]|ste|société|societe)\s+", flags=re.IGNORECASE)
_ROLE_ORGS = {
    "président",
    "presidente",
    "president",
    "présidente",
    "actions simplifiée",
    "actions simplifiee",
    "société par actions simplifiée",
    "par actions",
    "par actions simplifiée",
    "par actions simplifiee",
}
_TITLE = re.compile(r"^(?:M\.|Mme|Mlle|Monsieur|Madame)\s+", flags=re.IGNORECASE)
_STREET_PREFIX = re.compile(
    r"(?:avenue|av\.|rue|boulevard|bd|place|quai|allée|allee|impasse|chemin|cours)\s+$",
    flags=re.IGNORECASE,
)
_EUI = re.compile(r"\bEUI-\w+\b", flags=re.IGNORECASE)
_DOCUMENT_COMPOUNDS = {
    "business": re.compile(r"\s+plans?\b", flags=re.IGNORECASE),
}


@lru_cache(maxsize=1)
def _nlp():
    try:
        import spacy
    except ImportError:
        return None
    for name in ("fr_core_news_lg", "fr_core_news_md", "fr_core_news_sm"):
        try:
            return spacy.load(name)
        except OSError:
            continue
    return None


def find_entities(text: str) -> list[tuple[str, str, Any]]:
    """Return ``(category, raw, normalized)`` candidates from a local model."""
    nlp = _nlp()
    if nlp is None or not text.strip():
        return []
    found: list[tuple[str, str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for ent in nlp(text).ents:
        item = _normalize_entity(ent.label_, ent.text, text, ent.start_char)
        if item is None:
            continue
        category, raw, normalized = item
        key = (category, str(normalized).casefold())
        if key in seen:
            continue
        seen.add(key)
        found.append((category, raw, normalized))
    return found


def _normalize_entity(label: str, raw: str, text: str, start: int) -> tuple[str, str, Any] | None:
    cleaned = " ".join(_EUI.sub(" ", raw).replace("\n", " ").split())
    if not cleaned:
        return None
    if label in _PERSON_LABELS:
        name = _person_name(cleaned, text, start)
        if name:
            return "person", raw, name
        return None
    if label in _ORG_LABELS:
        name = _organization_name(cleaned)
        if name and not _is_document_compound(name, text, start + len(raw)):
            return "organization", raw, name
        return None
    if label in _PLACE_LABELS:
        name = _place_name(cleaned)
        if name:
            return "place", raw, name
        return None
    return None


def _person_parts_invalid(parts: list[str], value: str) -> bool:
    if len(parts) < 2 or len(value) > 80:
        return True
    if any(re.search(r"\d", part) for part in parts):
        return True
    return not all(re.match(r"[A-ZÉÈÀÂÎÔÛ]", part) for part in parts)


def _person_parts_rejected(parts: list[str], value: str) -> bool:
    if _person_parts_invalid(parts, value):
        return True
    if parts[0].casefold() in _NOISE:
        return True
    if any(part.casefold() in _PERSON_NOISE for part in parts):
        return True
    return all(part.casefold().strip("-") in _NUMBER_WORDS for part in parts)


def _person_name(value: str, text: str, start: int) -> str | None:
    value = _TITLE.sub("", value).strip(" ,;:")
    parts = value.split()
    if _person_parts_rejected(parts, value) or _looks_like_ocr_noise(value):
        return None
    prefix = text[max(start - 24, 0) : start]
    if _STREET_PREFIX.search(prefix):
        return None
    return " ".join(parts)


def _organization_tokens(value: str) -> list[str]:
    return [token.strip(".:") for token in value.split() if token.strip(".:")]


def _organization_rejected(value: str) -> bool:
    folded = value.casefold()
    if len(value) < 3 or len(value) > 80:
        return True
    if folded in _SKIP_ORGS or folded in _ROLE_ORGS:
        return True
    if folded in {"business plan", "business plans"}:
        return True
    if _looks_like_ocr_noise(value):
        return True
    if all(token.casefold().strip("-") in _NUMBER_WORDS for token in value.split()):
        return True
    return bool(re.search(r"\d", value))


def _short_org_token(tokens: list[str]) -> bool:
    if len(tokens) == 1 and (len(tokens[0]) <= 4 or (tokens[0].isupper() and len(tokens[0]) <= 5)):
        return True
    return len(tokens) > 1 and all(len(token) <= 3 for token in tokens)


def _organization_tokens_rejected(tokens: list[str]) -> bool:
    if not tokens or len(tokens) > 8:
        return True
    if any(token.casefold() in _NOISE for token in tokens):
        return True
    if any(token.islower() and len(token) > 8 for token in tokens):
        return True
    return _short_org_token(tokens)


def _organization_name(value: str) -> str | None:
    value = _ORG_PREFIX.sub("", value).strip()
    if _organization_rejected(value):
        return None
    tokens = _organization_tokens(value)
    if _organization_tokens_rejected(tokens):
        return None
    if not re.search(r"[A-Za-zÉÈÀÂÎÔÛéèàâîôû]", value):
        return None
    return value


def _is_document_compound(name: str, text: str, end: int) -> bool:
    pattern = _DOCUMENT_COMPOUNDS.get(name.casefold())
    if pattern is None:
        return False
    return bool(pattern.match(text[end : end + 16]))


def _ocr_noise_letters(letters: list[str]) -> bool:
    if not letters:
        return True
    odd = sum(1 for char in letters if char in "ÎËÊÄÖÜîëêäöü")
    return odd >= 2 or odd / len(letters) > 0.3


def _looks_like_ocr_noise(value: str) -> bool:
    letters = [char for char in value if char.isalpha()]
    if _ocr_noise_letters(letters):
        return True
    tokens = [token for token in re.split(r"\s+", value) if token]
    return any(len(token) == 1 for token in tokens)


def _place_tokens_rejected(tokens: list[str]) -> bool:
    if not tokens or any(token.casefold() in _NOISE for token in tokens):
        return True
    if len(tokens) == 1 and tokens[0].casefold() in {"etat", "état", "taxe", "art", "france"}:
        return tokens[0].casefold() != "france"
    return False


def _place_name(value: str) -> str | None:
    if len(value) < 2 or len(value) > 60:
        return None
    if re.search(r"\d|\+|/", value):
        return None
    tokens = [token.strip(".:") for token in value.split() if token.strip(".:")]
    if _place_tokens_rejected(tokens):
        return None
    return value
