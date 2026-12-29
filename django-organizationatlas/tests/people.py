"""People of the tests."""

from django_organizationatlas.managers.party_role import BENEFICIAL_OWNER, OFFICER
from django_organizationatlas.models import OrganizationAtlasPartyRole

_ROLE_FIELDS = {"organization", "title", "valid_from", "valid_to", "source", "country_code"}


def create_role(*, owner=False, **values):
    """Create a person with one role, and return the role."""
    person = {name: value for name, value in values.items() if name not in _ROLE_FIELDS}
    role = {name: value for name, value in values.items() if name in _ROLE_FIELDS}
    return OrganizationAtlasPartyRole.objects.create_with_person(
        person=person, role=BENEFICIAL_OWNER if owner else OFFICER, **role
    )
