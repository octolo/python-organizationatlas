"""Ultimate beneficial owners command."""

from organizationatlas.helpers import get_ultimate_beneficial_owners

from ._base import make_command

beneficial_owners_command = make_command(
    get_ultimate_beneficial_owners,
    api_command="get_ultimate_beneficial_owners",
    arg_name="code",
    description="Get ultimate beneficial owners (use --code organization_code)",
)
