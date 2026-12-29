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
from .person_data import person_data_command
from .person_identifiers import person_identifiers_command
from .person_roles import person_roles_command
from .regulated_financial_publications import regulated_financial_publications_command
from .search import search_command
from .search_person import search_person_command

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
    "person_data_command",
    "person_identifiers_command",
    "person_roles_command",
    "regulated_financial_publications_command",
    "search_command",
    "search_person_command",
]
