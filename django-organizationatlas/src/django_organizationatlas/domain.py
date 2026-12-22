"""Organization mail and website domains."""

from urllib.parse import urlparse

DOMAIN_DATA_TYPE = "domain"


def normalize_domain(value: str) -> str:
    """Return a lowercase host without scheme, path, port, or leading www."""
    raw = (value or "").strip().lower()
    if not raw:
        return ""
    if "://" not in raw:
        raw = f"//{raw}"
    parsed = urlparse(raw)
    host = (parsed.hostname or parsed.path.split("/")[0]).strip(".")
    if host.startswith("www."):
        host = host[4:]
    return host


def website_domain(website: str) -> str:
    """Return the domain of an organization website, if any."""
    return normalize_domain(website)


def email_domain(email: str) -> str:
    """Return the domain of an email address, if any."""
    _local, separator, domain = (email or "").strip().lower().partition("@")
    if not separator:
        return ""
    return normalize_domain(domain)


def domain_data_type():
    """Return the shared domain data type, creating the Domain category if needed."""
    from .managers.reference import DOMAIN_CATEGORY
    from .models.data import OrganizationAtlasDataType
    from .models.reference import OrganizationAtlasReferenceCategory

    category = OrganizationAtlasReferenceCategory.for_name(DOMAIN_CATEGORY, "")
    return OrganizationAtlasDataType.for_key(
        DOMAIN_DATA_TYPE,
        "str",
        category=category,
    )
