"""OrganizationAtlas — field schemas and version."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("python-organizationatlas")
except PackageNotFoundError:
    __version__ = "0.0.0.dev"


def _f(label: str, fmt: str = "str", description: str | None = None) -> dict:
    return {"label": label, "description": description or label, "format": fmt}


_ID_FIELD = _f("Organizationatlas ID")


def _list_response_fields(name: str, label: str) -> dict:
    return {name: _f(label, "list"), "organizationatlas_id": _ID_FIELD}


ORGANIZATIONATLAS_SEARCH_ORGANIZATION_FIELDS = {
    "denomination": _f("Denomination"),
    "reference": _f("Reference"),
    "source_field": _f("Source field"),
    "country_code": _f("Country code"),
    "address": _f("Address"),
    "address_json": _f("Address JSON", "json"),
    "organizationatlas_id": _ID_FIELD,
    "data_source": _f("Data source"),
    "backend": _f("Backend display name"),
    "backend_name": _f("Simple backend name (e.g., insee)"),
}

ORGANIZATIONATLAS_GET_ORGANIZATION_DOCUMENTS_FIELDS = {
    "document_type": _f("Document type", description="Document type, such as balo"),
    "title": _f("Title"),
    "date": _f("Date", "date"),
    "valid_from": _f(
        "Valid from",
        "date",
        "Date the source published the document",
    ),
    "resume": _f("Resume", description="Short resume of the document"),
    "reference": _f("Reference", description="Publisher identifier of the document"),
    "filename": _f("Filename"),
    "file_url": _f("File URL", description="Address used to download the document file"),
    "metadata": _f("Metadata", "json"),
    "country_code": _f("Country code"),
    "organizationatlas_id": _ID_FIELD,
    "backend": _f("Backend display name"),
    "backend_name": _f("Simple backend name (e.g., insee)"),
}
ORGANIZATIONATLAS_GET_ORGANIZATION_EVENT_FIELDS = {
    "event_type": _f("Event type", description="Event type, such as collective or modification"),
    "title": _f("Title"),
    "date": _f("Date", "date"),
    "valid_from": _f(
        "Valid from",
        "date",
        "Date the source published the event",
    ),
    "description": _f("Description"),
    "reference": _f("Reference", description="Publisher identifier of the event"),
    "url": _f("URL", description="Public page of the event"),
    "filename": _f("Filename"),
    "file_url": _f("File URL", description="Address used to download the event document"),
    "metadata": _f("Metadata", "json"),
    "country_code": _f("Country code"),
    "organizationatlas_id": _ID_FIELD,
    "backend": _f("Backend display name"),
    "backend_name": _f("Simple backend name (e.g., insee)"),
}
ORGANIZATIONATLAS_GET_ADMINISTRATIVE_DATA_FIELDS = {
    "title": _f("Title"),
    "date": _f("Date", "date"),
    "valid_from": _f(
        "Valid from",
        "date",
        "Date the source published the administrative record",
    ),
    "description": _f("Description"),
    "reference": _f("Reference", description="Registry identifier of the organization"),
    "metadata": _f("Metadata", "json"),
    "country_code": _f("Country code"),
    "organizationatlas_id": _ID_FIELD,
    "backend": _f("Backend display name"),
    "backend_name": _f("Simple backend name (e.g., insee)"),
}
ORGANIZATIONATLAS_GET_ORGANIZATION_EVENTS_FIELDS = _list_response_fields("events", "Events")
ORGANIZATIONATLAS_GET_ORGANIZATION_OFFICERS_FIELDS = {
    "title": _f("Title"),
    "role": _f("Role", description="Office held, such as chair or manager"),
    "role_code": _f("Role code", description="Provider code of the office"),
    "first_name": _f("First name"),
    "last_name": _f("Last name"),
    "entity_name": _f("Entity name", description="Name when the officer is a legal entity"),
    "birth_date": _f("Birth date", "date"),
    "date": _f("Date", "date"),
    "valid_from": _f("Valid from", "date", "Date the office took effect"),
    "valid_to": _f("Valid to", "date", "Date the office ended. Empty while the mandate is current"),
    "resume": _f("Resume"),
    "active": _f("Active", "bool"),
    "reference": _f("Reference"),
    "represented_siren": _f(
        "Represented SIREN",
        description="SIREN when the officer is a legal entity",
    ),
    "address": _f("Address"),
    "address_json": _f("Address JSON", "json"),
    "metadata": _f("Metadata", "json"),
    "country_code": _f("Country code"),
    "organizationatlas_id": _ID_FIELD,
    "backend": _f("Backend display name"),
    "backend_name": _f("Simple backend name (e.g., insee)"),
}
ORGANIZATIONATLAS_GET_ULTIMATE_BENEFICIAL_OWNERS_FIELDS = {
    "title": _f("Title"),
    "first_name": _f("First name"),
    "last_name": _f("Last name"),
    "birth_date": _f("Birth date", "date"),
    "date": _f("Date", "date"),
    "valid_from": _f("Valid from", "date", "Date the beneficial ownership started"),
    "valid_to": _f("Valid to", "date", "Date the ownership ended. Empty while it is current"),
    "resume": _f("Resume"),
    "active": _f("Active", "bool"),
    "percentage": _f("Percentage", description="Share of capital held, from 0 to 100"),
    "voting_percentage": _f(
        "Voting percentage",
        description="Share of voting rights held, from 0 to 100",
    ),
    "address": _f("Address"),
    "address_json": _f("Address JSON", "json"),
    "reference": _f("Reference"),
    "metadata": _f("Metadata", "json"),
    "country_code": _f("Country code"),
    "organizationatlas_id": _ID_FIELD,
    "backend": _f("Backend display name"),
    "backend_name": _f("Simple backend name (e.g., insee)"),
}

ORGANIZATIONATLAS_GET_REFERENTIEL_FIELDS = {
    "category": _f("Category"),
    "code": _f("Code"),
    "description": _f("Description"),
    "characteristics": _f("Characteristics"),
    "priority": _f("Priority", "int"),
}

ORGANIZATIONATLAS_GET_ORGANIZATION_HISTORY_FIELDS = {
    "field": _f("Field", description="Historized variable, such as denomination, legalform or ape"),
    "value": _f("Value"),
    "valid_from": _f("Valid from", "date"),
    "valid_to": _f("Valid to", "date", "Empty when the value is still current"),
    "scope": _f("Scope", description="legal_unit or establishment"),
    "reference": _f("Reference"),
    "siren": _f("SIREN"),
    "siret": _f("SIRET"),
    "country_code": _f("Country code"),
    "organizationatlas_id": _ID_FIELD,
    "backend": _f("Backend display name"),
    "backend_name": _f("Simple backend name (e.g., insee)"),
}

ORGANIZATIONATLAS_SEARCH_COMPANY_FIELDS = ORGANIZATIONATLAS_SEARCH_ORGANIZATION_FIELDS
ORGANIZATIONATLAS_GET_COMPANY_DOCUMENTS_FIELDS = ORGANIZATIONATLAS_GET_ORGANIZATION_DOCUMENTS_FIELDS
ORGANIZATIONATLAS_GET_COMPANY_EVENT_FIELDS = ORGANIZATIONATLAS_GET_ORGANIZATION_EVENT_FIELDS
ORGANIZATIONATLAS_GET_COMPANY_EVENTS_FIELDS = ORGANIZATIONATLAS_GET_ORGANIZATION_EVENTS_FIELDS
ORGANIZATIONATLAS_GET_COMPANY_OFFICERS_FIELDS = ORGANIZATIONATLAS_GET_ORGANIZATION_OFFICERS_FIELDS

__all__ = [
    "ORGANIZATIONATLAS_SEARCH_ORGANIZATION_FIELDS",
    "ORGANIZATIONATLAS_GET_ORGANIZATION_DOCUMENTS_FIELDS",
    "ORGANIZATIONATLAS_GET_ORGANIZATION_EVENT_FIELDS",
    "ORGANIZATIONATLAS_GET_ADMINISTRATIVE_DATA_FIELDS",
    "ORGANIZATIONATLAS_GET_ORGANIZATION_EVENTS_FIELDS",
    "ORGANIZATIONATLAS_GET_ORGANIZATION_OFFICERS_FIELDS",
    "ORGANIZATIONATLAS_GET_ULTIMATE_BENEFICIAL_OWNERS_FIELDS",
    "ORGANIZATIONATLAS_GET_REFERENTIEL_FIELDS",
    "ORGANIZATIONATLAS_GET_ORGANIZATION_HISTORY_FIELDS",
    "ORGANIZATIONATLAS_SEARCH_COMPANY_FIELDS",
    "ORGANIZATIONATLAS_GET_COMPANY_DOCUMENTS_FIELDS",
    "ORGANIZATIONATLAS_GET_COMPANY_EVENT_FIELDS",
    "ORGANIZATIONATLAS_GET_COMPANY_EVENTS_FIELDS",
    "ORGANIZATIONATLAS_GET_COMPANY_OFFICERS_FIELDS",
]
