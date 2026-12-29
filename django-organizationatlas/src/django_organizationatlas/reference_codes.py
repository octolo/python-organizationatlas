"""Normalization of reference codes."""

import re
import unicodedata


def normalize_reference_code(value: str) -> str:
    """Return the comparison form of a reference code."""
    return value.strip().replace(".", "").upper()


def normalize_variant(value: str) -> str:
    """Return the comparison form of a variant: case, accents, hyphens and spaces do not matter."""
    plain = "".join(char for char in unicodedata.normalize("NFKD", value) if not unicodedata.combining(char))
    return " ".join(re.sub(r"[-‐‑‒–]", " ", plain).casefold().split())
