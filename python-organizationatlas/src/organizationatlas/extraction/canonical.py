"""Canonical document representation built from page texts."""

from __future__ import annotations

import re
from typing import Any

SCHEMA_VERSION = "1.0"
_HEADING = re.compile(r"^[A-ZÉÈÀÂÎÔÛ0-9][A-ZÉÈÀÂÎÔÛ0-9 '’:-]{2,80}$")


def build_representation(
    pages: list[str],
    *,
    status: str,
    reader: str = "",
    page_methods: list[str] | None = None,
    file_hash: str = "",
    filename: str = "",
) -> dict[str, Any]:
    """Return a versioned canonical representation of the read pages."""
    methods = list(page_methods or [])
    page_rows = []
    blocks = []
    warnings = []
    order = 1
    for index, text in enumerate(pages, start=1):
        method = methods[index - 1] if index - 1 < len(methods) else _default_method(reader)
        quality = "ok" if _page_is_readable(text, method) else "review"
        if quality == "review":
            warnings.append(f"Page {index}: text needs review")
        page_rows.append(
            {
                "number": index,
                "reading_method": method,
                "quality": quality,
                "text": text,
            }
        )
        for block in _page_blocks(text, index, order):
            blocks.append(block)
            order += 1
    representation = {
        "schema_version": SCHEMA_VERSION,
        "status": status,
        "reader": reader,
        "language": "fr",
        "pages": page_rows,
        "blocks": blocks,
        "warnings": warnings,
    }
    if file_hash:
        representation["file_hash"] = file_hash
    if filename:
        representation["filename"] = filename
    return representation


def representation_is_reusable(representation: Any, file_hash: str) -> bool:
    """Return whether a stored representation can be reused for this file."""
    if not isinstance(representation, dict):
        return False
    if representation.get("schema_version") != SCHEMA_VERSION:
        return False
    if representation.get("file_hash") != file_hash:
        return False
    if representation.get("status") != "extracted":
        return False
    return bool(pages_from_representation(representation))


def pages_from_representation(representation: dict[str, Any] | None) -> list[str]:
    """Return page texts from a canonical representation."""
    if not isinstance(representation, dict):
        return []
    pages = representation.get("pages") or []
    texts = []
    for page in pages:
        if isinstance(page, dict) and "text" in page:
            texts.append(str(page.get("text") or ""))
    if texts:
        return texts
    grouped: dict[int, list[dict[str, Any]]] = {}
    for block in representation.get("blocks") or []:
        if not isinstance(block, dict):
            continue
        for page_ref in block.get("page_refs") or []:
            grouped.setdefault(int(page_ref), []).append(block)
    rebuilt = []
    for page_number in sorted(grouped):
        ordered = sorted(grouped[page_number], key=lambda item: int(item.get("order") or 0))
        rebuilt.append("\n\n".join(str(item.get("text") or "") for item in ordered))
    return rebuilt


def representation_markdown(representation: dict[str, Any] | None) -> str:
    """Return a markdown view with block and page identifiers."""
    if not isinstance(representation, dict):
        return ""
    lines = []
    for block in representation.get("blocks") or []:
        if not isinstance(block, dict):
            continue
        pages = ",".join(str(page) for page in (block.get("page_refs") or []))
        lines.append(f"[{block.get('id')}, p.{pages}] {block.get('text') or ''}".rstrip())
    return "\n".join(lines)


def _page_blocks(text: str, page: int, start_order: int) -> list[dict[str, Any]]:
    chunks = [chunk.strip() for chunk in re.split(r"\n\s*\n", text or "") if chunk.strip()]
    if not chunks and (text or "").strip():
        chunks = [text.strip()]
    blocks = []
    order = start_order
    for chunk in chunks:
        kind = "heading" if _is_heading(chunk) else "paragraph"
        blocks.append(
            {
                "id": f"b{order}",
                "kind": kind,
                "text": chunk,
                "page_refs": [page],
                "parent_id": None,
                "order": order,
            }
        )
        order += 1
    return blocks


def _is_heading(text: str) -> bool:
    line = " ".join(text.split())
    return bool(line) and "\n" not in text.strip() and bool(_HEADING.match(line))


def _page_has_text(text: str) -> bool:
    return bool("".join((text or "").split()))


def _page_is_readable(text: str, method: str) -> bool:
    if not _page_has_text(text):
        return False
    letters = sum(1 for char in text if char.isalpha())
    visible = sum(1 for char in text if not char.isspace())
    if visible and letters / visible < 0.4:
        return False
    if method == "ocr" and letters < 20:
        return False
    return True


def _default_method(reader: str) -> str:
    if reader.startswith("ocr"):
        return "ocr"
    if reader == "text":
        return "native"
    if reader == "mixed":
        return "native"
    return "native" if reader else "unknown"
