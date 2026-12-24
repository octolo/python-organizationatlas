"""Organization action tasks."""

from ..services.actions import run_organization_actions
from . import get_task_backend


def enqueue_run_organization_actions(organization_id, actions):
    """Enqueue the selected actions for one organization."""
    return get_task_backend().enqueue(
        run_organization_actions,
        organization_id,
        list(actions),
    )
