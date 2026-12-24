"""Deterministic document extraction, with optional AI enrichment."""

from .administration import parse_administration
from .ai import enhance_extraction, prompt_fingerprint, summarize_pages
from .canonical import pages_from_representation, representation_markdown
from .engine import ENGINE_NAME, ENGINE_VERSION, extract_document, extract_text, normalize_extraction_mode
from .evaluate import compare_modes, compare_results, score_extraction, score_gold
from .text import MAX_DOCUMENT_BYTES, DocumentReadError, read_document, read_document_pages

__all__ = [
    "ENGINE_NAME",
    "ENGINE_VERSION",
    "normalize_extraction_mode",
    "MAX_DOCUMENT_BYTES",
    "DocumentReadError",
    "enhance_extraction",
    "prompt_fingerprint",
    "extract_document",
    "extract_text",
    "pages_from_representation",
    "parse_administration",
    "read_document",
    "read_document_pages",
    "representation_markdown",
    "compare_modes",
    "compare_results",
    "score_extraction",
    "score_gold",
    "summarize_pages",
]
