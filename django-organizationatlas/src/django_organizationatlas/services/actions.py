"""Run selected organization actions."""

import logging

from django.utils.translation import gettext as _
from organizationatlas.providers import get_zone_actions

from ..models import OrganizationAtlasOrganization
from .documents import save_zone_action_documents
from .events import save_zone_action_events
from .history import load_history_from_providers
from .persons import save_zone_action_persons
from .refresh import refresh_from_providers

logger = logging.getLogger(__name__)


def zone_action_saver(fields):
    """Return the saver for a zone action, or None when it cannot be stored."""
    fields = fields or {}
    if "event_type" in fields:
        return save_zone_action_events
    if "document_type" in fields:
        return save_zone_action_documents
    if "role" in fields or "percentage" in fields:
        return save_zone_action_persons
    return None


def organization_action_choices(country_code):
    """Actions that can be queued for one organization."""
    choices = [
        ("refresh", _("Refresh")),
        ("history", _("Load history")),
    ]
    for action in get_zone_actions(country_code):
        if zone_action_saver(action.get("fields")) is None:
            continue
        choices.append((action["name"], _(action["label"])))
    return choices


def shared_organization_action_choices(country_codes):
    """Actions available for every selected country."""
    shared = None
    for country_code in country_codes:
        current = organization_action_choices(country_code)
        if shared is None:
            shared = current
            continue
        allowed = {name for name, _label in current}
        shared = [(name, label) for name, label in shared if name in allowed]
    return shared or organization_action_choices("")


def run_organization_actions(organization_id, actions):
    """Run the selected actions for one organization and report failures."""
    organization = OrganizationAtlasOrganization.objects.get(pk=organization_id)
    selected = list(actions or [])
    allowed = {name for name, _label in organization_action_choices(organization.country_code)}
    unknown = [name for name in selected if name not in allowed]
    if not selected or unknown:
        raise ValueError(_("Choose at least one available action."))
    errors = []
    if "refresh" in selected:
        result = refresh_from_providers(organization)
        errors.extend(result["errors"])
        if not result["refreshed"] and not result["errors"]:
            errors.append(_("No provider refreshed the organization"))
        organization.refresh_from_db()
    if "history" in selected:
        result = load_history_from_providers(organization)
        errors.extend(result["errors"])
    zone_actions = {action["name"]: action for action in get_zone_actions(organization.country_code)}
    for name in selected:
        action = zone_actions.get(name)
        if action is None:
            continue
        saver = zone_action_saver(action.get("fields"))
        try:
            saver(organization, name, first=True)
        except Exception as exc:
            logger.exception("Organization %s action %s failed", organization.pk, name)
            errors.append(f"{name}: {exc}")
    if errors:
        raise RuntimeError("; ".join(errors))
    return selected
