"""Accounting documents command."""

from organizationatlas.helpers import get_accounting_documents

from ._base import make_command

accounting_documents_command = make_command(
    get_accounting_documents,
    api_command="get_accounting_documents",
    arg_name="code",
    description="Get accounting documents (use --code organization_code)",
)
