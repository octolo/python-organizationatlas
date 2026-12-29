from __future__ import annotations

import copy
import json
from functools import wraps
from typing import Any

from providerkit import ProviderBase
from providerkit.kit import memory

from .. import (
    ORGANIZATIONATLAS_GET_ADMINISTRATIVE_DATA_FIELDS,
    ORGANIZATIONATLAS_GET_ORGANIZATION_DOCUMENTS_FIELDS,
    ORGANIZATIONATLAS_GET_ORGANIZATION_EVENT_FIELDS,
    ORGANIZATIONATLAS_GET_ORGANIZATION_EVENTS_FIELDS,
    ORGANIZATIONATLAS_GET_ORGANIZATION_OFFICERS_FIELDS,
    ORGANIZATIONATLAS_GET_ULTIMATE_BENEFICIAL_OWNERS_FIELDS,
    ORGANIZATIONATLAS_GET_ORGANIZATION_HISTORY_FIELDS,
    ORGANIZATIONATLAS_GET_PERSON_DATA_FIELDS,
    ORGANIZATIONATLAS_GET_PERSON_IDENTIFIERS_FIELDS,
    ORGANIZATIONATLAS_GET_PERSON_ROLES_FIELDS,
    ORGANIZATIONATLAS_GET_REFERENTIEL_FIELDS,
    ORGANIZATIONATLAS_SEARCH_ORGANIZATION_FIELDS,
    ORGANIZATIONATLAS_SEARCH_PERSON_FIELDS,
)

# Lookups are reused for a short time so a later service can read the same
# provider response. History uses its own key and never replaces a reference.
_LOOKUP_TTL = 5 * 60


def _remember_lookup(kind: str, method: Any) -> Any:
    @wraps(method)
    def wrapper(self: Any, code: str, raw: bool = False, **kwargs: Any) -> Any:
        ignore_cache = bool(kwargs.pop("ignore_cache", False))
        key = f"organizationatlas|{getattr(self, 'name', '')}|{kind}|{code}"
        if not ignore_cache:
            found, cached = memory.lookup(key)
            if found:
                return copy.deepcopy(cached)
        result = method(self, code, raw=raw, **kwargs)
        if result is not None:
            memory.store(key, copy.deepcopy(result), _LOOKUP_TTL)
        return result

    setattr(wrapper, "_remembered_lookup", True)
    return wrapper


def remember_reference_lookup(method: Any) -> Any:
    return _remember_lookup("reference", method)


def remember_history_lookup(method: Any) -> Any:
    return _remember_lookup("history", method)


class OrganizationAtlasProvider(ProviderBase):
    services_cfg: dict[str, dict[str, Any]]
    geo_zone = "world"
    geo_country = "world"
    geo_code = "ww"
    config_prefix = "ORGANIZATIONATLAS"
    provider_key = "key"
    _default_services_cfg = {
        "search_organization": {
            "label": "Search organization",
            "description": "Search organization",
            "format": "str",
            "fields": ORGANIZATIONATLAS_SEARCH_ORGANIZATION_FIELDS,
        },
        "search_organization_by_reference": {
            "label": "Search organization by reference",
            "description": "Search organization by reference",
            "format": "str",
            "fields": ORGANIZATIONATLAS_SEARCH_ORGANIZATION_FIELDS,
        },
        "get_organization_documents": {
            "label": "Get organization documents",
            "description": "Get organization documents",
            "format": "list",
            "fields": ORGANIZATIONATLAS_GET_ORGANIZATION_DOCUMENTS_FIELDS,
        },
        "get_organization_events": {
            "label": "Get organization events",
            "description": "Get organization events",
            "format": "str",
            "fields": ORGANIZATIONATLAS_GET_ORGANIZATION_EVENTS_FIELDS,
        },
        "get_organization_officers": {
            "label": "Officers",
            "description": "Get the officers of an organization",
            "format": "list",
            "fields": ORGANIZATIONATLAS_GET_ORGANIZATION_OFFICERS_FIELDS,
        },
        "get_ultimate_beneficial_owners": {
            "label": "Ultimate beneficial owners",
            "description": "Get the ultimate beneficial owners of an organization",
            "format": "list",
            "fields": ORGANIZATIONATLAS_GET_ULTIMATE_BENEFICIAL_OWNERS_FIELDS,
        },
        "get_referentiel": {
            "label": "Get referentiel",
            "description": "Get referentiel data (governance sources, legal frameworks, etc.)",
            "format": "list",
            "fields": ORGANIZATIONATLAS_GET_REFERENTIEL_FIELDS,
        },
        "get_organization_history": {
            "label": "Get organization history",
            "description": "Historized values exposed by the provider (denomination, legal form, activity, and the other period fields)",
            "format": "list",
            "fields": ORGANIZATIONATLAS_GET_ORGANIZATION_HISTORY_FIELDS,
        },
        "get_regulated_financial_publications": {
            "label": "Regulated financial publications",
            "description": "Get regulated financial publications for an organization",
            "format": "list",
            "fields": ORGANIZATIONATLAS_GET_ORGANIZATION_DOCUMENTS_FIELDS,
        },
        "get_legal_publications": {
            "label": "Legal publications",
            "description": "Get legal publications for an organization",
            "format": "list",
            "fields": ORGANIZATIONATLAS_GET_ORGANIZATION_EVENT_FIELDS,
        },
        "get_legal_documents": {
            "label": "Legal documents",
            "description": "Get legal documents for an organization",
            "format": "list",
            "fields": ORGANIZATIONATLAS_GET_ORGANIZATION_DOCUMENTS_FIELDS,
        },
        "get_accounting_documents": {
            "label": "Accounting documents",
            "description": "Get accounting documents for an organization",
            "format": "list",
            "fields": ORGANIZATIONATLAS_GET_ORGANIZATION_DOCUMENTS_FIELDS,
        },
        "get_administrative_data": {
            "label": "Administrative and legal data",
            "description": "Get administrative and legal data for an organization",
            "format": "list",
            "fields": ORGANIZATIONATLAS_GET_ADMINISTRATIVE_DATA_FIELDS,
        },
        "search_person": {
            "label": "Search person",
            "description": "Search a person by name",
            "format": "list",
            "fields": ORGANIZATIONATLAS_SEARCH_PERSON_FIELDS,
        },
        "search_person_by_reference": {
            "label": "Search person by reference",
            "description": "Get a person from its code in the source",
            "format": "list",
            "fields": ORGANIZATIONATLAS_SEARCH_PERSON_FIELDS,
        },
        "get_person_roles": {
            "label": "Roles of a person",
            "description": "Get the dated roles and mandates of a person",
            "format": "list",
            "fields": ORGANIZATIONATLAS_GET_PERSON_ROLES_FIELDS,
        },
        "get_person_data": {
            "label": "Data of a person",
            "description": "Get what the source says of a person, such as an occupation",
            "format": "list",
            "fields": ORGANIZATIONATLAS_GET_PERSON_DATA_FIELDS,
        },
        "get_person_identifiers": {
            "label": "Identifiers of a person",
            "description": "Get the codes of a person in other registers",
            "format": "list",
            "fields": ORGANIZATIONATLAS_GET_PERSON_IDENTIFIERS_FIELDS,
        },
    }

    @property
    def geo_data(self) -> str:
        return f"{self.geo_zone}/{self.geo_country} ({self.geo_code})"

    def get_normalize_country(self, data: dict[str, Any]) -> str:
        return self.geo_data

    def get_normalize_country_code(self, data: dict[str, Any]) -> str:
        return self.geo_code

    def get_normalize_data_source(self, data: dict[str, Any]) -> str:
        return json.dumps(data, ensure_ascii=False, default=str)

    def get_insert_normalized_organizationatlas_id(
        self, data: Any, normalized: dict[str, Any], _config: dict[str, Any]
    ) -> str | None:
        reference = normalized.get("reference")
        if reference in (None, ""):
            return None
        return f"{self.name}_{reference}"

    def response(self, *args: Any, **kwargs: Any) -> str:
        readable = kwargs.pop("readable", False)
        command = args[0]
        mode = args[2]
        if readable and mode == "terminal":
            original_cfg = self.services_cfg
            self.services_cfg = copy.deepcopy(original_cfg)
            self.services_cfg[command]["fields"].pop("organizationatlas_id", None)
            self.services_cfg[command]["fields"].pop("data_source", None)
            self.services_cfg[command]["fields"].pop("address_json", None)
            try:
                return super().response(*args, **kwargs)
            finally:
                self.services_cfg = original_cfg
        return super().response(*args, **kwargs)


#: Services that describe a person. A provider may offer only some of them.
PERSON_SERVICES = (
    "search_person",
    "search_person_by_reference",
    "get_person_roles",
    "get_person_data",
    "get_person_identifiers",
)


def _import_geo_providers() -> None:
    import importlib
    import pkgutil

    from . import europe, world

    # Concrete providers must be imported so implemented services can be discovered.
    for package in (europe, world):
        for module in pkgutil.walk_packages(package.__path__, package.__name__ + "."):
            importlib.import_module(module.name)


def _provider_classes() -> list[type[OrganizationAtlasProvider]]:
    _import_geo_providers()
    found: list[type[OrganizationAtlasProvider]] = []
    pending: list[type[OrganizationAtlasProvider]] = [OrganizationAtlasProvider]
    while pending:
        cls = pending.pop(0)
        found.append(cls)
        pending.extend(cls.__subclasses__())
    return found


def _class_covers_country(cls: type[OrganizationAtlasProvider], country_code: str) -> bool:
    own_code = cls.__dict__.get("geo_code")
    if own_code:
        return str(own_code).upper() == country_code
    own_zone = cls.__dict__.get("geo_zone")
    if own_zone and own_zone != "world":
        return any(_class_covers_country(sub, country_code) for sub in cls.__subclasses__())
    return cls is OrganizationAtlasProvider or str(getattr(cls, "geo_code", "")).upper() == country_code


def get_search_organization_fields() -> dict[str, dict[str, Any]]:
    """World search fields merged with the fields of every geographic level."""
    fields: dict[str, dict[str, Any]] = {}
    for cls in _provider_classes():
        fields.update(cls.services_cfg["search_organization"]["fields"])
    return fields


_GLOBAL_ACTIONS = (
    "get_regulated_financial_publications",
    "get_legal_publications",
    "get_legal_documents",
    "get_accounting_documents",
    "get_organization_officers",
    "get_ultimate_beneficial_owners",
)


def get_zone_actions(country_code: str) -> list[dict[str, Any]]:
    """Services published for this country, including implemented global actions."""
    country = (country_code or "").strip().upper()
    if not country:
        return []
    world_services = set(OrganizationAtlasProvider.services_cfg)
    actions: list[dict[str, Any]] = []
    seen = set(world_services)
    for cls in _provider_classes():
        _append_provider_actions(cls, country, seen, actions)
    _append_global_actions(country, actions)
    return actions


def _append_provider_actions(
    cls: Any,
    country: str,
    seen: set[str],
    actions: list[dict[str, Any]],
) -> None:
    if cls is OrganizationAtlasProvider or not _class_covers_country(cls, country):
        return
    zone = cls.__dict__.get("geo_country") or cls.__dict__.get("geo_zone") or ""
    for name, cfg in cls.services_cfg.items():
        if name in seen:
            continue
        seen.add(name)
        actions.append(_zone_action(name, cfg, zone, country))


def _append_global_actions(country: str, actions: list[dict[str, Any]]) -> None:
    published = {action["name"] for action in actions}
    for name in _GLOBAL_ACTIONS:
        if name in published or not _country_implements(country, name):
            continue
        cfg = OrganizationAtlasProvider.services_cfg[name]
        actions.append(_zone_action(name, cfg, "world", country))


def _zone_action(name: str, cfg: dict[str, Any], zone: str, country: str) -> dict[str, Any]:
    return {
        "name": name,
        "label": cfg.get("label") or name,
        "description": cfg.get("description") or "",
        "zone": zone,
        "country_code": country,
        "fields": cfg.get("fields") or {},
    }


def _country_implements(country_code: str, service: str) -> bool:
    for cls in _provider_classes():
        if cls.__dict__.get("abstract", False):
            continue
        if not _class_covers_country(cls, country_code):
            continue
        if callable(getattr(cls, service, None)):
            return True
    return False


__all__ = [
    "PERSON_SERVICES",
    "OrganizationAtlasProvider",
    "get_search_organization_fields",
    "get_zone_actions",
]
