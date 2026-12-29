"""Get the roles of a person command."""

from organizationatlas.helpers import get_person_roles

from ._base import make_command

person_roles_command = make_command(
    get_person_roles,
    api_command="get_person_roles",
    arg_name="code",
    description="Get the roles of a person (use --code person_code)",
)
