"""Administrative and legal data command."""

from organizationatlas.helpers import get_administrative_data

from ._base import make_command

administrative_data_command = make_command(
    get_administrative_data,
    api_command="get_administrative_data",
    arg_name="code",
    description="Get administrative and legal data (use --code organization_code)",
)
