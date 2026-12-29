"""Get the data of a person command."""

from organizationatlas.helpers import get_person_data

from ._base import make_command

person_data_command = make_command(
    get_person_data,
    api_command="get_person_data",
    arg_name="code",
    description="Get the data of a person (use --code person_code)",
)
