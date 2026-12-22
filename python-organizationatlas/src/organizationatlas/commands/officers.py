"""Organization officers command."""

from organizationatlas.helpers import get_organization_officers

from ._base import make_command

officers_command = make_command(
    get_organization_officers,
    api_command="get_organization_officers",
    arg_name="code",
    description="Get organization officers (use --code organization_code)",
)
