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

_PERSON_SOURCE_FIELDS = {
    "metadata": _f("Metadata", "json", "Everything else that the source says"),
    "country_code": _f("Country code"),
    "backend": _f("Backend display name"),
    "backend_name": _f("Simple backend name (e.g., insee)"),
}
_PERIOD_FIELDS = {
    "valid_from": _f("Valid from", "date", "First day. Empty when the source does not know it"),
    "valid_from_precision": _f(
        "Start precision", description="day, month, year, decade or century. Empty means an exact day"
    ),
    "valid_to": _f("Valid to", "date", "Last day, included. Empty while it is current"),
    "valid_to_precision": _f(
        "End precision", description="Like the start precision, or unknown when it ended on an unknown day"
    ),
}
ORGANIZATIONATLAS_SEARCH_PERSON_FIELDS = {
    "reference": _f("Reference", description="Code of the person in the source"),
    "usual_name": _f("Usual name"),
    "first_name": _f("First name"),
    "last_name": _f("Last name"),
    "description": _f("Description", description="Short text that helps to choose between namesakes"),
    "gender": _f("Gender", description="Code of the Gender references, such as female"),
    "birth_date": _f("Birth date", "date"),
    "birth_date_precision": _f("Birth date precision", description="day, month or year. Empty means an exact day"),
    "birth_place": _f("Birth place"),
    "death_date": _f("Death date", "date"),
    "death_date_precision": _f("Death date precision", description="day, month or year. Empty means an exact day"),
    "url": _f("URL", description="Public page of the person"),
    "organizationatlas_id": _ID_FIELD,
    **_PERSON_SOURCE_FIELDS,
}
ORGANIZATIONATLAS_GET_PERSON_ROLES_FIELDS = {
    "reference": _f("Reference", description="Code of the role in the source"),
    "title": _f("Title", description="Exact title given by the source"),
    "role": _f("Role", description="Suggested code of the Party role references, such as minister"),
    "role_code": _f("Role code", description="Code of the office in the source"),
    "body_type": _f("Body type", description="Kind of body, such as committee or party"),
    "is_main": _f("Main role", "bool", "Whether to show this role before the others"),
    "organization_code": _f("Organization code", description="Code of the organization in the source"),
    "organization_name": _f("Organization name"),
    "organization_identifiers": _f(
        "Organization identifiers", "json", "Codes of the organization in other registers, by register"
    ),
    "organization_choices": _f(
        "Possible organizations", "json", "Codes and names, when the source does not name only one"
    ),
    **_PERIOD_FIELDS,
    "took_office_on": _f("Took office on", "date", "Day the person started to act, when it is not the first day"),
    "end_reason": _f("End reason"),
    **_PERSON_SOURCE_FIELDS,
}
ORGANIZATIONATLAS_GET_PERSON_DATA_FIELDS = {
    "field": _f("Field", description="Kind of data, such as occupation or citizenship"),
    "value": _f("Value"),
    "value_code": _f("Value code", description="Code of the value in the source"),
    "url": _f("URL", description="Address of the account, for a social network"),
    **_PERIOD_FIELDS,
    **_PERSON_SOURCE_FIELDS,
}
ORGANIZATIONATLAS_GET_PERSON_IDENTIFIERS_FIELDS = {
    "identifier_type": _f("Identifier type", description="Register, such as wikidata"),
    "code": _f("Code", description="Code of the person in the register"),
    "label": _f("Label", description="Name of the register"),
    "url": _f("URL", description="Public page of the person in the register"),
    **_PERSON_SOURCE_FIELDS,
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
