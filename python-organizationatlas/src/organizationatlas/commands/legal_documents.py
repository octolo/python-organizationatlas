"""Legal documents command."""

from organizationatlas.helpers import get_legal_documents

from ._base import make_command

legal_documents_command = make_command(
    get_legal_documents,
    api_command="get_legal_documents",
    arg_name="code",
    description="Get legal documents (use --code organization_code)",
)
