"""People of the tests."""

from django_organizationatlas.models import OrganizationAtlasPersonRole

_ROLE_FIELDS = {"organization", "officer_or_owner", "role", "valid_from", "valid_to", "source", "country_code"}


def create_role(**values):
    """Create a person with one role, and return the role."""
    person = {name: value for name, value in values.items() if name not in _ROLE_FIELDS}
    role = {name: value for name, value in values.items() if name in _ROLE_FIELDS}
    return OrganizationAtlasPersonRole.objects.create_with_person(person=person, **role)
