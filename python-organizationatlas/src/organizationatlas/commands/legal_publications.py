"""Legal publications command."""

from organizationatlas.helpers import get_legal_publications

from ._base import make_command

legal_publications_command = make_command(
    get_legal_publications,
    api_command="get_legal_publications",
    arg_name="code",
    description="Get legal publications (use --code organization_code)",
)
