"""Regulated financial publications command."""

from organizationatlas.helpers import get_regulated_financial_publications

from ._base import make_command

regulated_financial_publications_command = make_command(
    get_regulated_financial_publications,
    api_command="get_regulated_financial_publications",
    arg_name="code",
    description="Get regulated financial publications (use --code organization_code)",
)
