"""Schemes of the codes that identify an organization."""

import re

UNSPECIFIED_SCHEME = "code"
_FRENCH_SCHEMES = (
    ("siren", re.compile(r"\d{9}")),
    ("siret", re.compile(r"\d{14}")),
    ("rna", re.compile(r"W[0-9A-Z]{9}")),
)


def normalize_organization_code(value: str) -> str:
    """Return a code without the spaces used to display it."""
    return "".join((value or "").split())


def main_code_scheme(country_code: str, code: str) -> str:
    """Return the scheme of an organization's main code, when its form tells it."""
    if (country_code or "").upper() == "FR":
        for scheme, pattern in _FRENCH_SCHEMES:
            if pattern.fullmatch(normalize_organization_code(code).upper()):
                return scheme
    return UNSPECIFIED_SCHEME
