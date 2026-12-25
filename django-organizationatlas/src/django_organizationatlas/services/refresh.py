"""Refresh organizations from multiple providers."""

import logging
from datetime import date

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from providerkit.helpers import get_providerkit
from providerkit.kit.retry import RateLimitError

from ..helpers import (
    _address_items,
    _as_date,
    _save_api_history_trace,
    _save_api_trace,
    fetch_organization_for_refresh,
    fetch_organization_history,
)
from ..models import OrganizationAtlasData, OrganizationAtlasOrganization
from .refresh_address import upsert_address
from .refresh_common import DATE_KEY, DATE_VALUE_KEY, HEADQUARTERS_KEY, OBSERVATIONS_KEY
from .refresh_merge import (
    apply_provider_history as _apply_provider_history_rows,
    upsert_merged_data,
)

logger = logging.getLogger(__name__)


def _provider_failure(provider_name, action, exc):
    if isinstance(exc, RateLimitError) or "rate limit" in str(exc).lower():
        return f"{provider_name}: {exc}"
    return f"{provider_name}: {action}"


def _priorities():
    priorities = {}
    for provider in available_providers():
        priority = getattr(provider, "priority", 0) or 0
        priorities[provider.name] = priority
        priorities[getattr(provider, "display_name", None) or provider.name] = priority
    return priorities


def available_providers():
    """Return concrete providers supporting refresh or history."""
    providers = get_providerkit().get_providers(lib_name="organizationatlas")
    if isinstance(providers, dict):
        providers = providers.values()
    return sorted(
        (
            provider
            for provider in providers
            if callable(getattr(provider, "search_organization_by_reference", None))
            or callable(getattr(provider, "get_organization_history", None))
        ),
        key=lambda provider: (
            -(getattr(provider, "priority", 0) or 0),
            provider.name,
        ),
    )


def _selected_providers(organization, names):
    providers = available_providers()
    by_name = {provider.name: provider for provider in providers}
    unknown = set(names or ()) - by_name.keys()
    if unknown:
        raise ValidationError(f"Unknown providers: {', '.join(sorted(unknown))}")
    return [
        provider
        for provider in providers
        if (not names or provider.name in names)
        and (
            not organization.country_code
            or str(getattr(provider, "geo_code", "WW")).upper()
            in (
                organization.country_code.upper(),
                "WW",
            )
        )
    ]


def _provider_source(organization, provider):
    display = getattr(provider, "display_name", None) or provider.name
    if display == provider.name:
        return display
    names = {provider.name, display}
    sources = set(
        organization.to_organizationatlasdata.filter(source__in=names).values_list("source", flat=True).distinct()
    )
    sources.update(
        organization.to_organizationatlasaddress.organization_owned()
        .filter(source__in=names)
        .values_list("source", flat=True)
        .distinct()
    )
    for metadata in organization.to_organizationatlasdata.values_list("metadata", flat=True):
        sources.update(names.intersection((metadata or {}).get(OBSERVATIONS_KEY, {})))
    if len(sources) > 1:
        raise ValidationError(f"Provider {provider.name} has conflicting source labels.")
    return next(iter(sources), display)


def _rank(row, priorities):
    value = (row.metadata or {}).get(DATE_KEY)
    current = row.value if isinstance(row, OrganizationAtlasData) else _address_items(row.address)
    if (row.metadata or {}).get(DATE_VALUE_KEY) != current:
        value = None
    start = _as_date(value, field=DATE_KEY) if value else None
    return (
        start is not None,
        start or date.min,
        priorities.get(row.source, 0),
        -row.pk,
    )


def preferred_data(organization, priorities=None):
    """Return preferred current data rows keyed by country and data type."""
    if priorities is None:
        priorities = _priorities()
    rows = organization.to_organizationatlasdata.active().exclude(
        data_type__data_type__in=["apitrace", "apihistorytrace"],
    )
    result = {}
    for row in rows.select_related("data_type"):
        key = (row.country_code, row.data_type.data_type)
        if key not in result or _rank(row, priorities) > _rank(
            result[key],
            priorities,
        ):
            result[key] = row
    return result


def _preferred_denomination(organization, priorities):
    return max(
        (row for (_country, field), row in preferred_data(organization, priorities).items() if field == "denomination"),
        key=lambda row: _rank(row, priorities),
        default=None,
    )


def _open_headquarters_addresses(organization):
    return list(
        organization.to_organizationatlasaddress.organization_owned()
        .filter(
            valid_to__isnull=True,
        )
        .filter(Q(is_headquarters=True) | Q(metadata__provider_headquarters=True))
    )


def _assign_headquarters(addresses, priorities):
    best = max(addresses, key=lambda row: _rank(row, priorities))
    for address in addresses:
        if address.is_headquarters and address.pk != best.pk:
            address.is_headquarters = False
            address.metadata = {
                **(address.metadata or {}),
                HEADQUARTERS_KEY: True,
            }
            address.save(update_fields=["is_headquarters", "metadata", "updated_at"])
    if not best.is_headquarters:
        best.is_headquarters = True
        best.save(update_fields=["is_headquarters", "updated_at"])


def _choose_current(organization, priorities):
    best = _preferred_denomination(organization, priorities)
    if best is not None and organization.denomination != best.value:
        organization.denomination = best.value
        organization.save(update_fields=["denomination", "updated_at"])
    addresses = _open_headquarters_addresses(organization)
    if addresses:
        _assign_headquarters(addresses, priorities)


@transaction.atomic
def _apply_provider(organization, provider, obj, history):
    OrganizationAtlasOrganization.objects.select_for_update().get(pk=organization.pk)
    source = _provider_source(organization, provider)
    obj.backend = source
    _save_api_trace(organization, obj)
    if history:
        _save_api_history_trace(organization, history, source=source)
    upsert_address(organization, obj, history)


def _refresh_providers(organization, provider_names):
    providers = [
        provider
        for provider in _selected_providers(organization, provider_names)
        if callable(getattr(provider, "search_organization_by_reference", None))
    ]
    selected = {provider.name for provider in providers}
    errors = [
        f"{name}: provider unavailable for refresh or country"
        for name in (provider_names or ())
        if name not in selected
    ]
    return providers, errors


def _legal_unit_code(code):
    """French lookups use the SIREN when the stored code is a SIRET."""
    value = str(code or "").strip()
    if value.isdigit() and len(value) == 14:
        return value[:9]
    return value


def _organization_identifiers(obj):
    return {str(getattr(obj, name, "") or "").strip().upper() for name in ("reference", "siren", "siret", "rna")}


def _cached_history(provider, code, history_cache):
    if history_cache is not None and provider.name in history_cache:
        return history_cache[provider.name]
    history = fetch_organization_history(code, provider.name)
    if history_cache is not None:
        history_cache[provider.name] = history
    return history


def _fetch_provider_history(organization, provider, code, history_cache, errors):
    if not callable(getattr(provider, "get_organization_history", None)):
        return []
    try:
        return _cached_history(provider, code, history_cache)
    except Exception as exc:
        logger.exception(
            "History fetch failed for organization %s and provider %s",
            organization.pk,
            provider.name,
        )
        errors.append(_provider_failure(provider.name, "history failed", exc))
        if history_cache is not None:
            history_cache[provider.name] = []
        return []


def _validate_refresh_result(provider, obj, code, errors):
    if obj is None or not (getattr(obj, "denomination", None) or getattr(obj, "reference", None)):
        errors.append(f"{provider.name}: no organization found")
        return False
    if code.strip().upper() not in _organization_identifiers(obj):
        errors.append(f"{provider.name}: organization identifier mismatch")
        return False
    return True


def _fetch_provider_refresh(organization, provider, code, history_cache, errors):
    try:
        obj = fetch_organization_for_refresh(code, provider.name)
        if not _validate_refresh_result(provider, obj, code, errors):
            return None
        history = _fetch_provider_history(organization, provider, code, history_cache, errors)
        return (provider, obj, history)
    except Exception as exc:
        logger.exception(
            "Organization refresh failed for organization %s and provider %s",
            organization.pk,
            provider.name,
        )
        errors.append(_provider_failure(provider.name, "refresh failed", exc))
        return None


def _apply_refresh_results(organization, fetched, priorities, errors):
    refreshed = []
    results = []
    with transaction.atomic():
        OrganizationAtlasOrganization.objects.select_for_update().get(
            pk=organization.pk,
        )
        for provider, obj, history in fetched:
            try:
                _apply_provider(organization, provider, obj, history)
            except Exception as exc:
                logger.exception(
                    "Organization refresh failed for organization %s and provider %s",
                    organization.pk,
                    provider.name,
                )
                errors.append(_provider_failure(provider.name, "refresh failed", exc))
                continue
            refreshed.append(provider.name)
            results.append((obj, history))
        if results:
            upsert_merged_data(organization, results, priorities, _rank)
            _choose_current(organization, priorities)
    return refreshed


def _merge_refresh_results(organization, fetched, priorities, errors):
    if not fetched:
        return []
    try:
        return _apply_refresh_results(organization, fetched, priorities, errors)
    except Exception:
        logger.exception(
            "Organization merge failed for organization %s",
            organization.pk,
        )
        errors.append("Organization merge failed")
        return []


def refresh_from_providers(organization, provider_names=None, *, history_cache=None):
    """Refresh each selected provider and return results and errors."""
    providers, errors = _refresh_providers(organization, provider_names)
    if not providers:
        return {
            "refreshed": [],
            "errors": errors or ["No applicable providers available"],
        }
    fetched = []
    for provider in providers:
        result = _fetch_provider_refresh(
            organization,
            provider,
            _legal_unit_code(organization.code),
            history_cache,
            errors,
        )
        if result is not None:
            fetched.append(result)
    refreshed = _merge_refresh_results(organization, fetched, _priorities(), errors)
    return {"refreshed": refreshed, "errors": errors}


def _history_capable_providers(organization, provider_names):
    return [
        provider
        for provider in _selected_providers(organization, provider_names)
        if callable(getattr(provider, "get_organization_history", None))
    ]


def _load_provider_history_rows(organization, provider, history_cache):
    if history_cache is not None and provider.name in history_cache:
        return history_cache[provider.name]
    rows = fetch_organization_history(_legal_unit_code(organization.code), provider.name)
    if history_cache is not None:
        history_cache[provider.name] = rows
    return rows


def _apply_provider_history(organization, provider, rows):
    _apply_provider_history_rows(
        organization,
        rows,
        source=_provider_source(organization, provider),
        provider_priorities=_priorities(),
    )


def load_history_from_providers(organization, provider_names=None, *, history_cache=None):
    """Import available provider history and return processed providers and errors."""
    capable = _history_capable_providers(organization, provider_names)
    if not capable:
        return {
            "processed": [],
            "errors": ["No applicable providers support organization history"],
        }
    processed = []
    errors = []
    for provider in capable:
        try:
            rows = _load_provider_history_rows(organization, provider, history_cache)
            if rows:
                _apply_provider_history(organization, provider, rows)
            processed.append(provider.name)
        except Exception as exc:
            logger.exception(
                "History import failed for organization %s and provider %s",
                organization.pk,
                provider.name,
            )
            errors.append(_provider_failure(provider.name, "history import failed", exc))
    return {"processed": processed, "errors": errors}
