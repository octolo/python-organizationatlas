import shutil
import struct
import subprocess
import tempfile
import zipfile
from io import BytesIO
from pathlib import Path

import pytest

from organizationatlas.extraction import extract_document
from organizationatlas.extraction.text import DocumentReadError, read_document_details


def _docx(*paragraphs: str, table: list[list[str]] | None = None) -> bytes:
    body = "".join(f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>" for text in paragraphs)
    if table:
        rows = []
        for row in table:
            cells = "".join(f"<w:tc><w:p><w:r><w:t>{cell}</w:t></w:r></w:p></w:tc>" for cell in row)
            rows.append(f"<w:tr>{cells}</w:tr>")
        body += f"<w:tbl>{''.join(rows)}</w:tbl>"
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", xml)
    return buffer.getvalue()


def _xlsx(rows: list[list[str]], sheet_name: str = "Participants") -> bytes:
    strings = []
    index = {}
    for row in rows:
        for cell in row:
            if cell not in index:
                index[cell] = len(strings)
                strings.append(cell)
    shared = "".join(f"<si><t>{value}</t></si>" for value in strings)
    sheet_rows = []
    for row_number, row in enumerate(rows, start=1):
        cells = []
        for column, value in enumerate(row, start=1):
            ref = f"{chr(64 + column)}{row_number}"
            cells.append(f'<c r="{ref}" t="s"><v>{index[value]}</v></c>')
        sheet_rows.append(f'<row r="{row_number}">{"".join(cells)}</row>')
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "xl/workbook.xml",
            '<workbook xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets><sheet name="{sheet_name}" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
        )
        archive.writestr(
            "xl/sharedStrings.xml",
            f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">{shared}</sst>',
        )
        archive.writestr(
            "xl/worksheets/sheet1.xml",
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f"<sheetData>{''.join(sheet_rows)}</sheetData></worksheet>",
        )
    return buffer.getvalue()


def _png(text: str) -> bytes:
    if shutil.which("gs") is None:
        pytest.skip("Ghostscript is required to build a text image")
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "text.pdf"
        image = Path(folder) / "page.png"
        stream = f"BT /F1 18 Tf 20 80 Td ({text}) Tj ET".encode("latin-1")
        objects = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 144] "
                b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>"
            ),
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        ]
        parts = [b"%PDF-1.1\n"]
        offsets = [0]
        for index, body in enumerate(objects, start=1):
            offsets.append(sum(len(part) for part in parts))
            parts.append(f"{index} 0 obj\n".encode() + body + b"\nendobj\n")
        xref = sum(len(part) for part in parts)
        parts.append(f"xref\n0 {len(objects) + 1}\n".encode())
        parts.append(b"0000000000 65535 f \n")
        for offset in offsets[1:]:
            parts.append(f"{offset:010d} 00000 n \n".encode())
        parts.append(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
        source.write_bytes(b"".join(parts))
        subprocess.check_call(
            [
                "gs",
                "-dSAFER",
                "-dBATCH",
                "-dNOPAUSE",
                "-sDEVICE=png16m",
                "-r200",
                f"-sOutputFile={image}",
                str(source),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return image.read_bytes()


def test_word_document_keeps_paragraphs_and_tables():
    content = _docx(
        "M. Jean Dupont, president, a signe le proces-verbal.",
        table=[["Nom", "Role"], ["Marie Martin", "President"]],
    )

    pages, status, reader, methods = read_document_details(content, "decision.docx")
    result = extract_document(content, "decision.docx")

    assert status == "extracted"
    assert reader == "docx"
    assert methods == ["native"]
    assert "Jean Dupont" in pages[0]
    assert "Marie Martin | President" in pages[0]
    assert "Jean Dupont" in result["names"]
    assert result["reader"] == "docx"


def test_word_document_rejects_xml_entities():
    xml = (
        '<?xml version="1.0"?>'
        '<!DOCTYPE foo [<!ENTITY xxe "boom">]>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>&xxe;</w:t></w:r></w:p></w:body></w:document>"
    )
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", xml)

    with pytest.raises(DocumentReadError, match="Word document could not be read"):
        read_document_details(buffer.getvalue(), "decision.docx")


def test_word_document_is_detected_without_a_suffix():
    content = _docx("Assemblee generale du 15 juin 2024.")

    pages, status, reader, _methods = read_document_details(content, "notice")

    assert status == "extracted"
    assert reader == "docx"
    assert "Assemblee generale" in pages[0]


def test_excel_workbook_keeps_sheet_rows():
    content = _xlsx(
        [
            ["Nom", "Role"],
            ["M. Jean Dupont", "President"],
            ["Mme Marie Martin", "Associee"],
        ]
    )

    pages, status, reader, methods = read_document_details(content, "participants.xlsx")
    result = extract_document(content, "participants.xlsx")

    assert status == "extracted"
    assert reader == "xlsx"
    assert methods == ["native"]
    assert "M. Jean Dupont | President" in pages[0]
    assert "Marie Martin" in pages[0]
    assert "Jean Dupont" in result["names"]
    assert any(item.get("name") == "Jean Dupont" for item in result["officers"])


def test_image_is_read_with_ocr():
    if shutil.which("tesseract") is None:
        pytest.skip("Tesseract is required for OCR")
    content = _png("FUSION ACME 2026-03-01")

    result = extract_document(content, "scan.png")

    assert result["status"] == "extracted"
    assert result["reader"] == "ocr.tesseract"
    assert "2026-03-01" in result["dates"]
    assert "fusion" in result["events"]


def test_image_without_ocr_needs_ocr(monkeypatch):
    monkeypatch.setattr("organizationatlas.extraction.text._ocr_image", lambda content, suffix: None)

    pages, status, reader, methods = read_document_details(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16, "scan.png")

    assert pages == [""]
    assert status == "needs_ocr"
    assert reader == "ocr.tesseract"
    assert methods == ["ocr"]


def test_html_document_keeps_structure_and_drops_scripts():
    content = (
        "<html><head><script>secret()</script><style>p{color:red}</style></head>"
        "<body><h1>PROCES-VERBAL</h1>"
        "<p>M. Jean Dupont, president, a signe.</p>"
        "<table><tr><td>M. Jean Dupont</td><td>President</td></tr>"
        "<tr><td>Mme Marie Martin</td><td>Associee</td></tr></table>"
        "</body></html>"
    ).encode()

    pages, status, reader, methods = read_document_details(content, "notice.html")
    result = extract_document(content, "notice.html")

    assert status == "extracted"
    assert reader == "html"
    assert methods == ["native"]
    assert "secret()" not in pages[0]
    assert "<p>" not in pages[0]
    assert "M. Jean Dupont | President" in pages[0]
    assert "Jean Dupont" in result["names"]
    assert result["reader"] == "html"


def test_html_document_is_detected_without_a_suffix():
    content = b"<!DOCTYPE html><html><body><p>Assemblee generale du 15 juin 2024.</p></body></html>"

    pages, status, reader, _methods = read_document_details(content, "notice")

    assert status == "extracted"
    assert reader == "html"
    assert "Assemblee generale" in pages[0]


def _ole_fat(streams: dict[str, bytes]) -> bytes:
    sector_size = 512
    blobs = {name: data.ljust(4096, b"\x00") for name, data in streams.items()}
    fat = [0xFFFFFFFF] * 128
    fat[0] = 0xFFFFFFFD
    fat[1] = 0xFFFFFFFE
    sector = 2
    starts = {}
    body = bytearray()
    for name, blob in blobs.items():
        starts[name] = sector
        count = len(blob) // sector_size
        for index in range(count):
            fat[sector + index] = sector + index + 1 if index + 1 < count else 0xFFFFFFFE
        sector += count
        body.extend(blob)
    if sector > 128:
        raise AssertionError("legacy fixture is too large")
    header = bytearray(512)
    header[0:8] = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    struct.pack_into("<H", header, 0x18, 0x003E)
    struct.pack_into("<H", header, 0x1A, 0x0003)
    struct.pack_into("<H", header, 0x1C, 0xFFFE)
    struct.pack_into("<H", header, 0x1E, 9)
    struct.pack_into("<H", header, 0x20, 6)
    struct.pack_into("<I", header, 0x2C, 1)
    struct.pack_into("<I", header, 0x30, 1)
    struct.pack_into("<I", header, 0x38, 4096)
    struct.pack_into("<I", header, 0x3C, 0xFFFFFFFE)
    struct.pack_into("<I", header, 0x44, 0xFFFFFFFE)
    struct.pack_into("<I", header, 0x4C, 0)
    for index in range(1, 109):
        struct.pack_into("<I", header, 0x4C + index * 4, 0xFFFFFFFF)
    directory = bytearray(sector_size)
    _ole_entry(directory, 0, "Root Entry", 5, 0xFFFFFFFE, 0)
    for index, name in enumerate(blobs, start=1):
        _ole_entry(directory, index, name, 2, starts[name], len(blob))
    fat_bytes = b"".join(struct.pack("<I", value) for value in fat)
    return bytes(header) + fat_bytes + bytes(directory) + bytes(body)


def _ole_entry(directory: bytearray, index: int, name: str, kind: int, start: int, size: int) -> None:
    offset = index * 128
    encoded = name.encode("utf-16le") + b"\x00\x00"
    directory[offset : offset + len(encoded)] = encoded
    struct.pack_into("<H", directory, offset + 64, len(encoded))
    directory[offset + 66] = kind
    directory[offset + 67] = 1
    struct.pack_into("<III", directory, offset + 68, 0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFF)
    struct.pack_into("<I", directory, offset + 116, start)
    struct.pack_into("<I", directory, offset + 120, size)


def _doc(text: str) -> bytes:
    payload = text.replace("\n", "\r").encode("utf-16le")
    word = bytearray(1536) + payload
    struct.pack_into("<H", word, 0, 0xA5EC)
    struct.pack_into("<H", word, 2, 0x00C1)
    struct.pack_into("<H", word, 0x0A, 0x0200)
    struct.pack_into("<H", word, 32, 14)
    struct.pack_into("<H", word, 62, 22)
    struct.pack_into("<i", word, 64 + 12, len(text.replace("\n", "\r")))
    struct.pack_into("<H", word, 152, 34)
    table = bytearray(512)
    clx = bytearray()
    chars = len(text.replace("\n", "\r"))
    plc = struct.pack("<ii", 0, chars) + struct.pack("<HIH", 0, 1536, 0)
    clx.extend(b"\x02" + struct.pack("<I", len(plc)) + plc)
    struct.pack_into("<II", word, 154 + 33 * 8, 0, len(clx))
    table[: len(clx)] = clx
    return _ole_fat({"WordDocument": bytes(word), "1Table": bytes(table)})


def _xls(rows: list[list[str]]) -> bytes:
    strings = []
    index = {}
    for row in rows:
        for cell in row:
            if cell not in index:
                index[cell] = len(strings)
                strings.append(cell)
    sst = struct.pack("<ii", len(strings), len(strings))
    for value in strings:
        encoded = value.encode("latin-1")
        sst += struct.pack("<HB", len(value), 0) + encoded
    sheet = _biff(0x0809, struct.pack("<HHHHII", 0x0600, 0x0010, 0, 0, 0, 0))
    for row_number, row in enumerate(rows):
        for column, value in enumerate(row):
            sheet += _biff(0x00FD, struct.pack("<HHHI", row_number, column, 0, index[value]))
    sheet += _biff(0x000A, b"")
    globals_head = _biff(0x0809, struct.pack("<HHHHII", 0x0600, 0x0005, 0, 0, 0, 0))
    sst_record = _biff(0x00FC, sst)
    eof = _biff(0x000A, b"")
    name = b"Participants"
    boundsheet = _biff(0x0085, struct.pack("<IBB", 0, 0, 0) + struct.pack("<BB", len(name), 0) + name)
    sheet_offset = len(globals_head) + len(boundsheet) + len(sst_record) + len(eof)
    boundsheet = _biff(0x0085, struct.pack("<IBB", sheet_offset, 0, 0) + struct.pack("<BB", len(name), 0) + name)
    workbook = globals_head + boundsheet + sst_record + eof + sheet
    return _ole_fat({"Workbook": workbook})


def _biff(kind: int, payload: bytes) -> bytes:
    return struct.pack("<HH", kind, len(payload)) + payload


def test_legacy_word_document_keeps_text():
    content = _doc("M. Jean Dupont, president.\nAssemblee generale du 15 juin 2024.")

    pages, status, reader, methods = read_document_details(content, "decision.doc")
    result = extract_document(content, "decision.doc")

    assert status == "extracted"
    assert reader == "doc"
    assert methods == ["native"]
    assert "Jean Dupont" in pages[0]
    assert "Jean Dupont" in result["names"]
    assert result["reader"] == "doc"


def test_legacy_excel_workbook_keeps_sheet_rows():
    content = _xls(
        [
            ["Nom", "Role"],
            ["M. Jean Dupont", "President"],
            ["Mme Marie Martin", "Associee"],
        ]
    )

    pages, status, reader, methods = read_document_details(content, "participants.xls")
    result = extract_document(content, "participants.xls")

    assert status == "extracted"
    assert reader == "xls"
    assert methods == ["native"]
    assert "M. Jean Dupont | President" in pages[0]
    assert "Jean Dupont" in result["names"]
    assert any(item.get("name") == "Jean Dupont" for item in result["officers"])


def test_rtf_document_keeps_text_and_drops_fonts():
    content = rb"{\rtf1\ansi{\fonttbl{\f0 Arial;}}\pard M. Jean Dupont, president.\par}"

    pages, status, reader, _methods = read_document_details(content, "notice.rtf")

    assert status == "extracted"
    assert reader == "rtf"
    assert "Jean Dupont" in pages[0]
    assert "Arial" not in pages[0]


def test_invalid_legacy_office_file_cannot_be_read():
    with pytest.raises(DocumentReadError, match="could not be read"):
        read_document_details(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 600, "notice.doc")


def test_textutil_word_document_is_read():
    if shutil.which("textutil") is None:
        pytest.skip("textutil is required to build a real .doc file")
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "notice.txt"
        target = Path(folder) / "notice.doc"
        source.write_text("M. Jean Dupont, president.\n", encoding="utf-8")
        subprocess.check_call(
            ["textutil", "-convert", "doc", str(source), "-output", str(target)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        pages, status, reader, _methods = read_document_details(target.read_bytes(), "notice.doc")

    assert status == "extracted"
    assert reader == "doc"
    assert "Jean Dupont" in pages[0]
