"""Get the identifiers of a person command."""

from organizationatlas.helpers import get_person_identifiers

from ._base import make_command

person_identifiers_command = make_command(
    get_person_identifiers,
    api_command="get_person_identifiers",
    arg_name="code",
    description="Get the identifiers of a person (use --code person_code)",
)
