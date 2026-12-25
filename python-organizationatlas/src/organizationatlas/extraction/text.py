"""Read text from a stored document."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import zipfile
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree

from .legacy import is_ole, is_rtf, ole_kind, read_doc, read_rtf, read_xls

MAX_DOCUMENT_BYTES = 20 * 1024 * 1024
_TEXT_SUFFIXES = {".txt", ".csv", ".md", ".xml", ".json"}
_HTML_SUFFIXES = {".html", ".htm"}
_HTML_SKIP = {"script", "style", "noscript", "template"}
_HTML_BLOCKS = {
    "p",
    "div",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "li",
    "tr",
    "table",
    "section",
    "article",
    "header",
    "footer",
    "blockquote",
    "pre",
    "ul",
    "ol",
    "br",
    "hr",
}
_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".gif", ".bmp"}
_WORD_SUFFIXES = {".docx", ".docm"}
_EXCEL_SUFFIXES = {".xlsx", ".xlsm"}
_LEGACY_WORD_SUFFIXES = {".doc", ".dot"}
_LEGACY_EXCEL_SUFFIXES = {".xls", ".xlt"}
_RTF_SUFFIXES = {".rtf"}
_WRAP_END = (".", "!", "?", ":", ";")
_INPI_BANNER = re.compile(
    r"L['’]INPI a détecté des données personnelles dans ce document\.\s*"
    r"Un masquage de ces données a été réalisé",
    flags=re.IGNORECASE,
)
_CELL_REF = re.compile(r"([A-Z]+)(\d+)", flags=re.IGNORECASE)
_XML_FORBIDDEN = re.compile(rb"<!DOCTYPE|<!ENTITY", flags=re.IGNORECASE)


class DocumentReadError(ValueError):
    """The document cannot be read."""


def read_document_pages(content: bytes, filename: str = "") -> tuple[list[str], str]:
    """Return page texts and a read status.

    Status is ``extracted``, ``needs_ocr``, ``empty`` or ``unreadable``.
    """
    pages, status, _reader = read_document(content, filename)
    return pages, status


def read_document(content: bytes, filename: str = "") -> tuple[list[str], str, str]:
    """Return page texts, a read status, and the reader that produced the text."""
    pages, status, reader, _methods = read_document_details(content, filename)
    return pages, status, reader


def _read_known_kind(content: bytes, suffix: str, kind: str | None) -> tuple[list[str], str, str, list[str]] | None:
    readers = {
        "pdf": lambda: _read_pdf(content),
        "docx": lambda: _read_docx(content),
        "xlsx": lambda: _read_xlsx(content),
        "doc": lambda: read_doc(content),
        "xls": lambda: read_xls(content),
        "rtf": lambda: read_rtf(content),
        "image": lambda: _read_image(content, suffix),
        "html": lambda: _read_html(content),
    }
    reader = readers.get(kind or "")
    return reader() if reader else None


def _read_plain_text(content: bytes) -> tuple[list[str], str, str, list[str]]:
    text = _normalize_page_text(_decode_text(content))
    if text.strip():
        return [text], "extracted", "text", ["native"]
    return [], "empty", "text", []


def read_document_details(content: bytes, filename: str = "") -> tuple[list[str], str, str, list[str]]:
    """Return page texts, status, reader name, and per-page reading methods."""
    if len(content) > MAX_DOCUMENT_BYTES:
        raise DocumentReadError("Document exceeds the size limit.")
    suffix = Path(filename).suffix.lower()
    kind = _detect_kind(content, suffix)
    known = _read_known_kind(content, suffix, kind)
    if known is not None:
        return known
    if kind == "text" or suffix in _TEXT_SUFFIXES or (not suffix and kind is None):
        return _read_plain_text(content)
    raise DocumentReadError(f"Unsupported document type: {suffix or 'unknown'}.")


def _detect_office_kind(content: bytes, suffix: str) -> str | None:
    office = _office_kind(content)
    if office:
        return office
    if suffix in _WORD_SUFFIXES:
        return "docx"
    if suffix in _EXCEL_SUFFIXES:
        return "xlsx"
    if is_ole(content):
        return ole_kind(content)
    return None


def _detect_legacy_kind(suffix: str) -> str | None:
    if suffix in _LEGACY_WORD_SUFFIXES:
        return "doc"
    if suffix in _LEGACY_EXCEL_SUFFIXES:
        return "xls"
    if suffix in _TEXT_SUFFIXES:
        return "text"
    return None


def _detect_kind(content: bytes, suffix: str) -> str | None:
    if content.startswith(b"%PDF") or suffix == ".pdf":
        return "pdf"
    if _is_image(content) or suffix in _IMAGE_SUFFIXES:
        return "image"
    office = _detect_office_kind(content, suffix)
    if office:
        return office
    if is_rtf(content) or suffix in _RTF_SUFFIXES:
        return "rtf"
    if suffix in _HTML_SUFFIXES or _looks_like_html(content):
        return "html"
    return _detect_legacy_kind(suffix)


def _looks_like_html(content: bytes) -> bool:
    start = content.lstrip()[:64].lower()
    return start.startswith((b"<!doctype html", b"<html"))


def _is_image(content: bytes) -> bool:
    return (
        content.startswith(b"\x89PNG\r\n\x1a\n")
        or content.startswith(b"\xff\xd8\xff")
        or content.startswith((b"GIF87a", b"GIF89a", b"BM"))
        or content.startswith((b"II*\x00", b"MM\x00*"))
        or (content.startswith(b"RIFF") and content[8:12] == b"WEBP")
    )


def _office_kind(content: bytes) -> str | None:
    if not content.startswith(b"PK"):
        return None
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            names = set(archive.namelist())
    except zipfile.BadZipFile:
        return None
    if "word/document.xml" in names:
        return "docx"
    if "xl/workbook.xml" in names:
        return "xlsx"
    return None


def _decode_text(content: bytes) -> str:
    for encoding in ("utf-8", "latin-1"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", errors="replace")


def _read_pdf(content: bytes) -> tuple[list[str], str, str, list[str]]:
    native_pages = _extract_pdf_pages(content)
    methods = ["native"] * len(native_pages)
    weak_pages = [index for index, page in enumerate(native_pages) if not _page_has_useful_text(page)]
    if not weak_pages:
        return native_pages, "extracted", "pypdf.layout", methods
    ocr_pages = _ocr_pdf_pages(content, pages=[index + 1 for index in weak_pages])
    pages = list(native_pages)
    if ocr_pages:
        for index in weak_pages:
            if index < len(ocr_pages) and ocr_pages[index].strip():
                pages[index] = ocr_pages[index]
                methods[index] = "ocr"
    if _has_useful_text(pages):
        reader = _reader_name(methods)
        return pages, "extracted", reader, methods
    if any(page.strip() for page in pages):
        return pages, "extracted", _reader_name(methods), methods
    return pages, "needs_ocr", "pypdf.layout", methods


def _reader_name(methods: list[str]) -> str:
    unique = {method for method in methods if method}
    if unique == {"ocr"}:
        return "ocr.tesseract"
    if "ocr" in unique and "native" in unique:
        return "mixed"
    return "pypdf.layout"


def _has_useful_text(pages: list[str]) -> bool:
    text = _INPI_BANNER.sub(" ", "\n".join(pages))
    return len("".join(text.split())) >= 40


def _page_has_useful_text(page: str) -> bool:
    text = _INPI_BANNER.sub(" ", page or "")
    if text.count("\ufffd") >= 3:
        return False
    letters = sum(1 for char in text if char.isalpha())
    visible = sum(1 for char in text if not char.isspace())
    if letters < 8:
        return False
    return not visible or letters / visible >= 0.4


def _extract_pdf_pages(content: bytes) -> list[str]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise DocumentReadError("PDF extraction requires pypdf.") from exc
    try:
        reader = PdfReader(BytesIO(content))
        return [_page_text(page) for page in reader.pages]
    except DocumentReadError:
        raise
    except Exception as exc:
        raise DocumentReadError("PDF could not be read.") from exc


def _page_text(page) -> str:
    layout = ""
    try:
        layout = page.extract_text(extraction_mode="layout") or ""
    except Exception:
        layout = ""
    plain = page.extract_text() or ""
    chosen = layout if _layout_is_usable(layout, plain) else plain
    return _normalize_page_text(chosen)


def _layout_is_usable(layout: str, plain: str) -> bool:
    layout_chars = len("".join(layout.split()))
    plain_chars = len("".join(plain.split()))
    if layout_chars == 0:
        return False
    if plain_chars == 0:
        return True
    return layout_chars >= plain_chars * 0.8


def _normalize_page_text(text: str) -> str:
    text = text.replace("\u00a0", " ").replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    return _reflow_lines(lines)


def _reflow_lines(lines: list[str]) -> str:
    merged: list[str] = []
    current = ""
    for line in lines:
        if not line:
            if current:
                merged.append(current)
                current = ""
            if merged and merged[-1] != "":
                merged.append("")
            continue
        if not current:
            current = line
            continue
        if current.endswith("-") and line[:1].islower():
            current = current[:-1] + line
            continue
        if not current.endswith(_WRAP_END) and line[:1].islower():
            current = f"{current} {line}"
            continue
        merged.append(current)
        current = line
    if current:
        merged.append(current)
    return "\n".join(merged).strip()


def _ocr_pdf_pages(content: bytes, pages: list[int] | None = None) -> list[str] | None:
    """Return OCR page texts, or None when OCR is unavailable or fails."""
    if shutil.which("tesseract") is None:
        return None
    try:
        import ocrmypdf
    except ImportError:
        return None
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "source.pdf"
        source.write_bytes(content)
        for deskew in (True, False):
            target = Path(folder) / f"ocr-{int(deskew)}.pdf"
            try:
                options = {
                    "language": ["fra"],
                    "force_ocr": True,
                    "deskew": deskew,
                    "rotate_pages": True,
                    "progress_bar": False,
                    "output_type": "pdf",
                }
                if pages:
                    options["pages"] = ",".join(str(page) for page in pages)
                ocrmypdf.ocr(source, target, **options)
                extracted = _extract_pdf_pages(target.read_bytes())
            except Exception:
                continue
            if any(page.strip() for page in extracted):
                return extracted
    return None


def _read_html(content: bytes) -> tuple[list[str], str, str, list[str]]:
    parser = _HTMLText()
    parser.feed(_decode_text(content))
    parser.close()
    text = _normalize_page_text(parser.text())
    if text.strip():
        return [text], "extracted", "html", ["native"]
    return [], "empty", "html", []


class _HTMLText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._skip = 0
        self._cell = 0

    def handle_starttag(self, tag: str, _attrs: list[tuple[str, str | None]]) -> None:
        name = tag.lower()
        if name in _HTML_SKIP:
            self._skip += 1
            return
        if self._skip:
            return
        if name in {"td", "th"}:
            if self._cell:
                self._parts.append(" | ")
            self._cell += 1
            return
        if name == "tr":
            self._parts.append("\n")
            self._cell = 0
            return
        if name in _HTML_BLOCKS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        name = tag.lower()
        if name in _HTML_SKIP and self._skip:
            self._skip -= 1
            return
        if self._skip:
            return
        if name == "tr":
            self._cell = 0
        if name in _HTML_BLOCKS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip and data:
            self._parts.append(data)

    def text(self) -> str:
        return "".join(self._parts)


def _read_docx(content: bytes) -> tuple[list[str], str, str, list[str]]:
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            xml = archive.read("word/document.xml")
    except (KeyError, zipfile.BadZipFile, OSError) as exc:
        raise DocumentReadError("Word document could not be read.") from exc
    try:
        root = _parse_xml(xml)
    except ElementTree.ParseError as exc:
        raise DocumentReadError("Word document could not be read.") from exc
    body = next((node for node in root.iter() if _local(node.tag) == "body"), root)
    lines = _docx_blocks(body)
    text = _normalize_page_text("\n".join(lines))
    if text.strip():
        return [text], "extracted", "docx", ["native"]
    return [], "empty", "docx", []


def _parse_xml(xml: bytes) -> ElementTree.Element:
    if _XML_FORBIDDEN.search(xml):
        raise ElementTree.ParseError("XML document types and entities are not allowed.")
    return ElementTree.fromstring(xml)  # nosec B314


def _docx_blocks(node: ElementTree.Element) -> list[str]:
    lines: list[str] = []
    for child in list(node):
        name = _local(child.tag)
        if name == "p":
            text = _docx_text(child)
            if text:
                lines.append(text)
        elif name == "tbl":
            lines.extend(_docx_table(child))
        elif name in {"sdt", "sdtContent"}:
            lines.extend(_docx_blocks(child))
    return lines


def _docx_table(table: ElementTree.Element) -> list[str]:
    rows = []
    for row in table:
        if _local(row.tag) != "tr":
            continue
        cells = []
        for cell in row:
            if _local(cell.tag) != "tc":
                continue
            cells.append(" ".join(_docx_blocks(cell)).strip())
        if any(cells):
            rows.append(" | ".join(cells))
    return rows


def _docx_text(node: ElementTree.Element) -> str:
    parts: list[str] = []
    for child in node.iter():
        name = _local(child.tag)
        if name == "t" and child.text:
            parts.append(child.text)
        elif name == "tab":
            parts.append(" ")
        elif name in {"br", "cr"}:
            parts.append("\n")
    return "".join(parts).strip()


def _read_xlsx(content: bytes) -> tuple[list[str], str, str, list[str]]:
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            names = set(archive.namelist())
            shared = _xlsx_shared_strings(archive, names)
            sheets = _xlsx_sheet_paths(archive, names)
            pages = [_xlsx_sheet_text(archive.read(path), shared) for path in sheets]
    except (KeyError, zipfile.BadZipFile, OSError, ElementTree.ParseError) as exc:
        raise DocumentReadError("Excel document could not be read.") from exc
    pages = [_normalize_page_text(page) for page in pages]
    if any(page.strip() for page in pages):
        return pages, "extracted", "xlsx", ["native"] * len(pages)
    return pages, "empty", "xlsx", []


def _xlsx_shared_strings(archive: zipfile.ZipFile, names: set[str]) -> list[str]:
    if "xl/sharedStrings.xml" not in names:
        return []
    root = _parse_xml(archive.read("xl/sharedStrings.xml"))
    values = []
    for item in root:
        if _local(item.tag) != "si":
            continue
        values.append("".join(node.text or "" for node in item.iter() if _local(node.tag) == "t"))
    return values


def _xlsx_rels(archive: zipfile.ZipFile, names: set[str]) -> dict[str, str]:
    rels: dict[str, str] = {}
    if "xl/_rels/workbook.xml.rels" not in names:
        return rels
    root = _parse_xml(archive.read("xl/_rels/workbook.xml.rels"))
    for rel in root:
        target = str(rel.attrib.get("Target") or "")
        rel_id = str(rel.attrib.get("Id") or "")
        if rel_id and target:
            rels[rel_id] = _xlsx_target(target)
    return rels


def _xlsx_workbook_paths(archive: zipfile.ZipFile, names: set[str], rels: dict[str, str]) -> list[str]:
    if "xl/workbook.xml" not in names:
        return []
    root = _parse_xml(archive.read("xl/workbook.xml"))
    paths = []
    for sheet in root.iter():
        if _local(sheet.tag) != "sheet":
            continue
        sheet_rel_id = sheet.attrib.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
        path = rels.get(str(sheet_rel_id or ""))
        if path and path in names:
            paths.append(path)
    return paths


def _xlsx_sheet_paths(archive: zipfile.ZipFile, names: set[str]) -> list[str]:
    paths = _xlsx_workbook_paths(archive, names, _xlsx_rels(archive, names))
    if paths:
        return paths
    return sorted(name for name in names if name.startswith("xl/worksheets/sheet") and name.endswith(".xml"))


def _xlsx_target(target: str) -> str:
    cleaned = target.lstrip("/")
    if cleaned.startswith("xl/"):
        return cleaned
    return f"xl/{cleaned}"


def _xlsx_sheet_text(xml: bytes, shared: list[str]) -> str:
    root = _parse_xml(xml)
    rows: dict[int, dict[int, str]] = {}
    for cell in root.iter():
        if _local(cell.tag) != "c":
            continue
        ref = str(cell.attrib.get("r") or "")
        match = _CELL_REF.fullmatch(ref)
        if not match:
            continue
        value = _xlsx_cell_value(cell, shared)
        if not value:
            continue
        row = int(match.group(2))
        column = _xlsx_column(match.group(1))
        rows.setdefault(row, {})[column] = value
    lines = []
    for row in sorted(rows):
        cells = rows[row]
        width = max(cells)
        lines.append(" | ".join(cells.get(index, "") for index in range(1, width + 1)).rstrip(" |"))
    return "\n".join(line for line in lines if line.strip())


def _xlsx_shared_value(raw: str, shared: list[str]) -> str:
    try:
        return shared[int(raw)].strip()
    except (ValueError, IndexError):
        return ""


def _xlsx_cell_value(cell: ElementTree.Element, shared: list[str]) -> str:
    kind = str(cell.attrib.get("t") or "")
    if kind == "inlineStr":
        return "".join(node.text or "" for node in cell.iter() if _local(node.tag) == "t").strip()
    raw = next((node.text or "" for node in cell if _local(node.tag) == "v"), "")
    if kind == "s":
        return _xlsx_shared_value(raw, shared)
    return raw.strip()


def _xlsx_column(letters: str) -> int:
    value = 0
    for char in letters.upper():
        value = value * 26 + (ord(char) - 64)
    return value


def _read_image(content: bytes, suffix: str) -> tuple[list[str], str, str, list[str]]:
    text = _ocr_image(content, suffix)
    if text is None:
        return [""], "needs_ocr", "ocr.tesseract", ["ocr"]
    if text.strip():
        return [text], "extracted", "ocr.tesseract", ["ocr"]
    return [text], "needs_ocr", "ocr.tesseract", ["ocr"]


def _ocr_image(content: bytes, suffix: str) -> str | None:
    if shutil.which("tesseract") is None:
        return None
    payload, image_suffix = _oriented_image(content, suffix)
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / f"source{image_suffix or '.png'}"
        source.write_bytes(payload)
        try:
            completed = subprocess.run(
                ["tesseract", str(source), "stdout", "-l", "fra"],
                check=False,
                capture_output=True,
                text=True,
            )
        except OSError:
            return None
    if completed.returncode != 0:
        return None
    return _normalize_page_text(completed.stdout)


def _oriented_image(content: bytes, suffix: str) -> tuple[bytes, str]:
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return content, suffix if suffix in _IMAGE_SUFFIXES else ".png"
    try:
        image = Image.open(BytesIO(content))
        transposed = ImageOps.exif_transpose(image)
        if transposed is None or transposed is image:
            return content, suffix if suffix in _IMAGE_SUFFIXES else ".png"
        buffer = BytesIO()
        transposed.save(buffer, format="PNG")
        return buffer.getvalue(), ".png"
    except Exception:
        return content, suffix if suffix in _IMAGE_SUFFIXES else ".png"


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]
