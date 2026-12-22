"""Commands for organizationatlas CLI."""

from .accounting_documents import accounting_documents_command
from .administrative_data import administrative_data_command
from .beneficial_owners import beneficial_owners_command
from .code import code_command
from .documents import documents_command
from .events import events_command
from .history import history_command
from .legal_documents import legal_documents_command
from .legal_publications import legal_publications_command
from .officers import officers_command
from .regulated_financial_publications import regulated_financial_publications_command
from .search import search_command

__all__ = [
    "accounting_documents_command",
    "administrative_data_command",
    "beneficial_owners_command",
    "code_command",
    "documents_command",
    "events_command",
    "history_command",
    "legal_documents_command",
    "legal_publications_command",
    "officers_command",
    "regulated_financial_publications_command",
    "search_command",
]
