"""Read legacy Word, Excel and RTF documents."""

from __future__ import annotations

import struct

_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_MAXREGSECT = 0xFFFFFFFA
_MAX_SECTORS = 1_000_000
_WORD_MIN_FIB = 0x00C1
_FC_CLX_INDEX = 33
_BIFF_BOF = 0x0809
_BIFF_EOF = 0x000A
_BIFF_BOUNDSHEET = 0x0085
_BIFF_SST = 0x00FC
_BIFF_CONTINUE = 0x003C
_BIFF_LABELSST = 0x00FD
_BIFF_LABEL = 0x0204
_BIFF_NUMBER = 0x0203
_BIFF_RK = 0x027E
_BIFF_MULRK = 0x00BD
_BIFF_FORMULA = 0x0006
_BIFF_STRING = 0x0207
_BIFF_BOOLERR = 0x0205
_RTF_SKIP_DESTINATIONS = {
    "fonttbl",
    "colortbl",
    "stylesheet",
    "info",
    "pict",
    "object",
    "header",
    "footer",
    "headerl",
    "headerr",
    "footerl",
    "footerr",
}


def is_ole(content: bytes) -> bool:
    return content.startswith(_OLE_MAGIC)


def is_rtf(content: bytes) -> bool:
    return content.lstrip().startswith(b"{\\rtf")


def ole_kind(content: bytes) -> str | None:
    try:
        streams = ole_streams(content)
    except Exception:
        return None
    if "WordDocument" in streams:
        return "doc"
    if "Workbook" in streams or "Book" in streams:
        return "xls"
    return None


def read_doc(content: bytes) -> tuple[list[str], str, str, list[str]]:
    from .text import DocumentReadError, _normalize_page_text

    try:
        streams = ole_streams(content)
        text = _normalize_page_text(_doc_text(streams))
    except DocumentReadError:
        raise
    except Exception as exc:
        raise DocumentReadError("Word document could not be read.") from exc
    if text.strip():
        return [text], "extracted", "doc", ["native"]
    return [], "empty", "doc", []


def read_xls(content: bytes) -> tuple[list[str], str, str, list[str]]:
    from .text import DocumentReadError, _normalize_page_text

    try:
        streams = ole_streams(content)
        workbook = streams.get("Workbook") or streams.get("Book")
        if not workbook:
            raise DocumentReadError("Excel document could not be read.")
        pages = [_normalize_page_text(page) for page in _xls_pages(workbook)]
    except DocumentReadError:
        raise
    except Exception as exc:
        raise DocumentReadError("Excel document could not be read.") from exc
    if any(page.strip() for page in pages):
        return pages, "extracted", "xls", ["native"] * len(pages)
    return pages, "empty", "xls", []


def read_rtf(content: bytes) -> tuple[list[str], str, str, list[str]]:
    from .text import _normalize_page_text

    text = _normalize_page_text(_rtf_text(content))
    if text.strip():
        return [text], "extracted", "rtf", ["native"]
    return [], "empty", "rtf", []


def ole_streams(content: bytes) -> dict[str, bytes]:
    from .text import DocumentReadError

    if not is_ole(content) or len(content) < 512:
        raise DocumentReadError("Office document could not be read.")
    sector_size = 1 << struct.unpack_from("<H", content, 0x1E)[0]
    mini_size = 1 << struct.unpack_from("<H", content, 0x20)[0]
    if sector_size not in {512, 4096} or mini_size <= 0:
        raise DocumentReadError("Office document could not be read.")
    fat_count = struct.unpack_from("<I", content, 0x2C)[0]
    directory_start = struct.unpack_from("<I", content, 0x30)[0]
    mini_cutoff = struct.unpack_from("<I", content, 0x38)[0]
    minifat_start = struct.unpack_from("<I", content, 0x3C)[0]
    minifat_count = struct.unpack_from("<I", content, 0x40)[0]
    difat_start = struct.unpack_from("<I", content, 0x44)[0]
    difat_count = struct.unpack_from("<I", content, 0x48)[0]
    fat_sectors = _fat_sectors(content, sector_size, fat_count, difat_start, difat_count)
    fat = _read_fat(content, sector_size, fat_sectors)
    directory = _read_fat_stream(content, sector_size, fat, directory_start, None)
    entries = _directory_entries(directory)
    root = next((entry for entry in entries if entry[1] == 5), None)
    if root is None:
        raise DocumentReadError("Office document could not be read.")
    ministream = _read_fat_stream(content, sector_size, fat, root[2], root[3]) if root[3] else b""
    minifat = _read_minifat(content, sector_size, fat, minifat_start, minifat_count)
    streams: dict[str, bytes] = {}
    for name, kind, start, size in entries:
        if kind != 2 or not name:
            continue
        if size < mini_cutoff:
            streams[name] = _read_mini_stream(ministream, mini_size, minifat, start, size)
        else:
            streams[name] = _read_fat_stream(content, sector_size, fat, start, size)
    return streams


def _fat_sectors(
    content: bytes,
    sector_size: int,
    fat_count: int,
    difat_start: int,
    difat_count: int,
) -> list[int]:
    from .text import DocumentReadError

    entries = list(struct.unpack_from("<109I", content, 0x4C))
    sector = difat_start
    seen: set[int] = set()
    for _ in range(difat_count):
        if sector >= _MAXREGSECT or sector in seen:
            break
        seen.add(sector)
        blob = _sector(content, sector_size, sector)
        count = sector_size // 4
        values = struct.unpack("<" + "I" * count, blob)
        entries.extend(values[:-1])
        sector = values[-1]
    fat_sectors = [value for value in entries if value < _MAXREGSECT][:fat_count]
    if len(fat_sectors) != fat_count:
        raise DocumentReadError("Office document could not be read.")
    return fat_sectors


def _read_fat(content: bytes, sector_size: int, fat_sectors: list[int]) -> list[int]:
    fat: list[int] = []
    width = sector_size // 4
    for sector in fat_sectors:
        fat.extend(struct.unpack("<" + "I" * width, _sector(content, sector_size, sector)))
    return fat


def _read_minifat(
    content: bytes,
    sector_size: int,
    fat: list[int],
    start: int,
    count: int,
) -> list[int]:
    if count <= 0 or start >= _MAXREGSECT:
        return []
    blob = _read_fat_stream(content, sector_size, fat, start, count * sector_size)
    width = len(blob) // 4
    return list(struct.unpack("<" + "I" * width, blob[: width * 4]))


def _directory_entries(directory: bytes) -> list[tuple[str, int, int, int]]:
    entries = []
    for offset in range(0, len(directory), 128):
        entry = directory[offset : offset + 128]
        if len(entry) < 128:
            break
        name_length = struct.unpack_from("<H", entry, 64)[0]
        name = entry[: max(name_length - 2, 0)].decode("utf-16le", "replace")
        kind = entry[66]
        start = struct.unpack_from("<I", entry, 116)[0]
        size = struct.unpack_from("<I", entry, 120)[0]
        entries.append((name, kind, start, size))
    return entries


def _read_fat_stream(
    content: bytes,
    sector_size: int,
    fat: list[int],
    start: int,
    size: int | None,
) -> bytes:
    blob = b"".join(_sector(content, sector_size, sector) for sector in _chain(fat, start))
    return blob if size is None else blob[:size]


def _read_mini_stream(
    ministream: bytes,
    mini_size: int,
    minifat: list[int],
    start: int,
    size: int,
) -> bytes:
    parts = []
    for sector in _chain(minifat, start):
        offset = sector * mini_size
        parts.append(ministream[offset : offset + mini_size])
        if sum(len(part) for part in parts) >= size:
            break
    return b"".join(parts)[:size]


def _chain(table: list[int], start: int) -> list[int]:
    from .text import DocumentReadError

    chain: list[int] = []
    seen: set[int] = set()
    current = start
    while current < _MAXREGSECT:
        if current in seen or current >= len(table) or len(chain) > _MAX_SECTORS:
            raise DocumentReadError("Office document could not be read.")
        seen.add(current)
        chain.append(current)
        current = table[current]
    return chain


def _sector(content: bytes, sector_size: int, index: int) -> bytes:
    from .text import DocumentReadError

    start = 512 + index * sector_size
    end = start + sector_size
    if index < 0 or end > len(content):
        raise DocumentReadError("Office document could not be read.")
    return content[start:end]


def _doc_text(streams: dict[str, bytes]) -> str:
    from .text import DocumentReadError

    word = streams.get("WordDocument")
    if not word or len(word) < 34:
        raise DocumentReadError("Word document could not be read.")
    ident, n_fib = struct.unpack_from("<HH", word, 0)
    if ident not in {0xA5EC, 0xA5DC} or n_fib < _WORD_MIN_FIB:
        raise DocumentReadError("Word document could not be read.")
    flags = struct.unpack_from("<H", word, 0x0A)[0]
    if flags & 0x0100:
        raise DocumentReadError("Word document could not be read.")
    table_name = "1Table" if flags & 0x0200 else "0Table"
    table = streams.get(table_name) or streams.get("0Table") or streams.get("1Table")
    if not table:
        raise DocumentReadError("Word document could not be read.")
    ccp_text, fc_clx, lcb_clx = _fib_clx(word)
    if lcb_clx <= 0:
        raise DocumentReadError("Word document could not be read.")
    pieces = _piece_table(table[fc_clx : fc_clx + lcb_clx])
    parts = []
    for start_cp, end_cp, fc, compressed in pieces:
        if ccp_text and start_cp >= ccp_text:
            break
        stop_cp = min(end_cp, ccp_text) if ccp_text else end_cp
        count = max(stop_cp - start_cp, 0)
        if compressed:
            offset = fc // 2
            raw = word[offset : offset + count]
            parts.append(raw.decode("cp1252", "replace"))
        else:
            raw = word[fc : fc + count * 2]
            parts.append(raw.decode("utf-16le", "replace"))
    return _clean_doc_text("".join(parts))


def _fib_clx(word: bytes) -> tuple[int, int, int]:
    from .text import DocumentReadError

    csw = struct.unpack_from("<H", word, 32)[0]
    offset = 34 + csw * 2
    if offset + 2 > len(word):
        raise DocumentReadError("Word document could not be read.")
    cslw = struct.unpack_from("<H", word, offset)[0]
    longs = offset + 2
    ccp_text = struct.unpack_from("<i", word, longs + 12)[0] if cslw >= 4 else 0
    offset = longs + cslw * 4
    if offset + 2 > len(word):
        raise DocumentReadError("Word document could not be read.")
    pair_count = struct.unpack_from("<H", word, offset)[0]
    blob = offset + 2
    if pair_count <= _FC_CLX_INDEX or blob + (_FC_CLX_INDEX + 1) * 8 > len(word):
        raise DocumentReadError("Word document could not be read.")
    fc_clx, lcb_clx = struct.unpack_from("<II", word, blob + _FC_CLX_INDEX * 8)
    return max(ccp_text, 0), fc_clx, lcb_clx


def _piece_table(clx: bytes) -> list[tuple[int, int, int, bool]]:
    from .text import DocumentReadError

    offset = 0
    while offset < len(clx) and clx[offset] == 1:
        if offset + 3 > len(clx):
            raise DocumentReadError("Word document could not be read.")
        size = struct.unpack_from("<H", clx, offset + 1)[0]
        offset += 3 + size
    if offset >= len(clx) or clx[offset] != 2 or offset + 5 > len(clx):
        raise DocumentReadError("Word document could not be read.")
    size = struct.unpack_from("<I", clx, offset + 1)[0]
    plc = clx[offset + 5 : offset + 5 + size]
    if size < 16 or (size - 4) % 12:
        raise DocumentReadError("Word document could not be read.")
    count = (size - 4) // 12
    cps = [struct.unpack_from("<i", plc, index * 4)[0] for index in range(count + 1)]
    pieces = []
    pcd_start = (count + 1) * 4
    for index in range(count):
        fc_compressed = struct.unpack_from("<I", plc, pcd_start + index * 8 + 2)[0]
        pieces.append(
            (
                cps[index],
                cps[index + 1],
                fc_compressed & 0x3FFFFFFF,
                bool(fc_compressed & 0x40000000),
            )
        )
    return pieces


def _clean_doc_text(text: str) -> str:
    parts: list[str] = []
    skip_instruction = False
    for char in text:
        code = ord(char)
        if code == 0x13:
            skip_instruction = True
            continue
        if code == 0x14:
            skip_instruction = False
            continue
        if code == 0x15:
            skip_instruction = False
            continue
        if skip_instruction:
            continue
        if char in {"\r", "\x0b", "\x0c"}:
            parts.append("\n")
            continue
        if char == "\x07":
            parts.append(" | ")
            continue
        if code < 32 and char not in {"\t", "\n"}:
            continue
        parts.append(char)
    return "".join(parts)


def _xls_pages(workbook: bytes) -> list[str]:
    records = list(_biff_records(workbook))
    shared = _xls_shared_strings(records)
    sheets = _xls_sheet_offsets(records)
    if not sheets:
        sheets = _xls_bof_offsets(workbook)
    pages = [_xls_sheet_text(workbook, offset, shared) for offset in sheets]
    if any(page.strip() for page in pages):
        return pages
    return [_xls_sheet_text(workbook, offset, shared) for offset in _xls_bof_offsets(workbook)]


def _biff_records(data: bytes, start: int = 0) -> list[tuple[int, int, bytes]]:
    records = []
    offset = start
    while offset + 4 <= len(data):
        kind, size = struct.unpack_from("<HH", data, offset)
        offset += 4
        if offset + size > len(data):
            break
        payload = data[offset : offset + size]
        records.append((kind, offset - 4, payload))
        offset += size
        if kind == 0 and size == 0:
            break
    return records


def _xls_shared_strings(records: list[tuple[int, int, bytes]]) -> list[str]:
    chunks: list[bytes] = []
    collecting = False
    for kind, _offset, payload in records:
        if kind == _BIFF_SST:
            chunks = [payload]
            collecting = True
            continue
        if collecting and kind == _BIFF_CONTINUE:
            chunks.append(payload)
            continue
        if collecting:
            break
    if not chunks:
        return []
    unique = struct.unpack_from("<i", chunks[0], 4)[0] if len(chunks[0]) >= 8 else 0
    reader = _SstReader(chunks)
    reader.skip(8)
    strings = []
    for _ in range(max(unique, 0)):
        strings.append(reader.read_rich_string())
    return strings


def _xls_sheet_offsets(records: list[tuple[int, int, bytes]]) -> list[int]:
    offsets = []
    for kind, _offset, payload in records:
        if kind == _BIFF_EOF:
            break
        if kind == _BIFF_BOUNDSHEET and len(payload) >= 6:
            offsets.append(struct.unpack_from("<I", payload, 0)[0])
    return offsets


def _xls_bof_offsets(workbook: bytes) -> list[int]:
    offsets = []
    for kind, offset, payload in _biff_records(workbook):
        if kind != _BIFF_BOF or len(payload) < 4:
            continue
        doc_type = struct.unpack_from("<H", payload, 2)[0]
        if doc_type == 0x0010:
            offsets.append(offset)
    return offsets


def _xls_sheet_text(workbook: bytes, start: int, shared: list[str]) -> str:
    cells: dict[int, dict[int, str]] = {}
    pending_formula: tuple[int, int] | None = None
    started = False
    for kind, _offset, payload in _biff_records(workbook, start):
        if kind == _BIFF_BOF:
            started = True
            continue
        if not started:
            continue
        if kind == _BIFF_EOF:
            break
        pending_formula = _xls_apply_record(kind, payload, shared, cells, pending_formula)
    return _xls_cells_text(cells)


def _xls_apply_record(
    kind: int,
    payload: bytes,
    shared: list[str],
    cells: dict[int, dict[int, str]],
    pending_formula: tuple[int, int] | None,
) -> tuple[int, int] | None:
    if kind == _BIFF_STRING and pending_formula is not None:
        row, column = pending_formula
        cells.setdefault(row, {})[column] = _xls_unicode_string(payload)
        return None
    if kind == _BIFF_MULRK:
        for row, column, value in _xls_mulrk(payload):
            if value:
                cells.setdefault(row, {})[column] = value
        return pending_formula
    parsed = _xls_cell(kind, payload, shared)
    if parsed is None:
        return pending_formula
    row, column, value, formula = parsed
    if formula:
        pending_formula = (row, column)
    if value:
        cells.setdefault(row, {})[column] = value
    return pending_formula


def _xls_cells_text(cells: dict[int, dict[int, str]]) -> str:
    lines = []
    for row in sorted(cells):
        values = cells[row]
        width = max(values)
        line = " | ".join(values.get(index, "") for index in range(width + 1)).rstrip(" |")
        if line.strip():
            lines.append(line)
    return "\n".join(lines)


def _xls_labelsst(payload: bytes, shared: list[str]) -> tuple[int, int, str, bool] | None:
    if len(payload) < 10:
        return None
    row, column = struct.unpack_from("<HH", payload, 0)
    index = struct.unpack_from("<I", payload, 6)[0]
    value = shared[index] if 0 <= index < len(shared) else ""
    return row, column, value, False


def _xls_label(payload: bytes) -> tuple[int, int, str, bool] | None:
    if len(payload) < 8:
        return None
    row, column = struct.unpack_from("<HH", payload, 0)
    return row, column, _xls_unicode_string(payload[6:]), False


def _xls_number(payload: bytes) -> tuple[int, int, str, bool] | None:
    if len(payload) < 14:
        return None
    row, column = struct.unpack_from("<HH", payload, 0)
    number = struct.unpack_from("<d", payload, 6)[0]
    return row, column, _format_number(number), False


def _xls_rk(payload: bytes) -> tuple[int, int, str, bool] | None:
    if len(payload) < 10:
        return None
    row, column = struct.unpack_from("<HH", payload, 0)
    return row, column, _format_number(_rk_value(struct.unpack_from("<I", payload, 6)[0])), False


def _xls_boolerr(payload: bytes) -> tuple[int, int, str, bool] | None:
    if len(payload) < 8:
        return None
    row, column = struct.unpack_from("<HH", payload, 0)
    if payload[7] == 0:
        return row, column, "TRUE" if payload[6] else "FALSE", False
    return row, column, "", False


def _xls_formula(payload: bytes) -> tuple[int, int, str, bool] | None:
    if len(payload) < 14:
        return None
    row, column = struct.unpack_from("<HH", payload, 0)
    cached = payload[6:14]
    if cached[:2] == b"\xff\xff":
        if cached[2] == 0:
            return row, column, "", True
        if cached[2] == 1:
            return row, column, "TRUE" if cached[3] else "FALSE", False
        return row, column, "", False
    number = struct.unpack_from("<d", cached, 0)[0]
    return row, column, _format_number(number), False


def _xls_cell(
    kind: int,
    payload: bytes,
    shared: list[str],
) -> tuple[int, int, str, bool] | None:
    if kind == _BIFF_LABELSST:
        return _xls_labelsst(payload, shared)
    if kind == _BIFF_LABEL:
        return _xls_label(payload)
    if kind == _BIFF_NUMBER:
        return _xls_number(payload)
    if kind == _BIFF_RK:
        return _xls_rk(payload)
    if kind == _BIFF_BOOLERR:
        return _xls_boolerr(payload)
    if kind == _BIFF_FORMULA:
        return _xls_formula(payload)
    return None


def _xls_mulrk(payload: bytes) -> list[tuple[int, int, str]]:
    if len(payload) < 6:
        return []
    row, column = struct.unpack_from("<HH", payload, 0)
    values = []
    offset = 4
    while offset + 6 <= len(payload) - 2:
        rk = struct.unpack_from("<I", payload, offset + 2)[0]
        values.append((row, column, _format_number(_rk_value(rk))))
        column += 1
        offset += 6
    return values


def _xls_unicode_string(payload: bytes) -> str:
    if len(payload) < 3:
        return ""
    count = struct.unpack_from("<H", payload, 0)[0]
    flags = payload[2]
    data = payload[3:]
    if flags & 0x01:
        return data[: count * 2].decode("utf-16le", "replace")
    return data[:count].decode("latin-1", "replace")


def _rk_value(rk: int) -> float:
    if rk & 0x02:
        value = rk >> 2
        if value & 0x20000000:
            value -= 0x40000000
        number = float(value)
    else:
        packed = b"\x00\x00\x00\x00" + struct.pack("<I", rk & 0xFFFFFFFC)
        number = struct.unpack("<d", packed)[0]
    if rk & 0x01:
        number /= 100.0
    return number


def _format_number(value: float) -> str:
    if value.is_integer():
        return str(int(value))
    return format(value, "g")


def _rtf_text(content: bytes) -> str:
    text = content.decode("latin-1", "replace")
    parts: list[str] = []
    index = 0
    skip_depth = 0
    depth = 0
    while index < len(text):
        char = text[index]
        if char == "{":
            depth += 1
            destination = _rtf_destination(text, index + 1)
            if skip_depth or destination in _RTF_SKIP_DESTINATIONS or text[index + 1 : index + 3] == "\\*":
                skip_depth = skip_depth or depth
            index += 1
            continue
        if char == "}":
            if skip_depth and depth == skip_depth:
                skip_depth = 0
            depth = max(depth - 1, 0)
            index += 1
            continue
        if char == "\\":
            token, index = _rtf_control(text, index)
            if skip_depth:
                continue
            _append_rtf_token(parts, token)
            continue
        if not skip_depth and char not in {"\r", "\n"}:
            parts.append(char)
        index += 1
    return "".join(parts)


def _append_rtf_token(parts: list[str], token: str) -> None:
    if token in {"par", "line", "page"}:
        parts.append("\n")
        return
    if token == "tab":
        parts.append("\t")
        return
    if token.startswith("'") and len(token) == 3:
        try:
            parts.append(bytes.fromhex(token[1:]).decode("cp1252", "replace"))
        except ValueError:
            pass
        return
    if token in {"\\", "{", "}"}:
        parts.append(token)


def _rtf_destination(text: str, index: int) -> str:
    if index < len(text) and text[index] == "\\":
        token, _end = _rtf_control(text, index)
        return token
    return ""


def _rtf_control(text: str, index: int) -> tuple[str, int]:
    index += 1
    if index >= len(text):
        return "", index
    if text[index] in "\\{}":
        return text[index], index + 1
    if text[index] == "'":
        return text[index : index + 3], min(index + 3, len(text))
    start = index
    while index < len(text) and text[index].isalpha():
        index += 1
    token = text[start:index]
    if index < len(text) and (text[index] == "-" or text[index].isdigit()):
        index += 1
        while index < len(text) and text[index].isdigit():
            index += 1
    if index < len(text) and text[index] == " ":
        index += 1
    return token, index


class _SstReader:
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks
        self._chunk = 0
        self._offset = 0

    def skip(self, size: int) -> None:
        remaining = size
        while remaining:
            available = len(self._current()) - self._offset
            if available <= 0:
                self._next_chunk()
                continue
            take = min(available, remaining)
            self._offset += take
            remaining -= take

    def read_rich_string(self) -> str:
        count = self._read_u16()
        flags = self._read_u8()
        rich = flags & 0x08
        extended = flags & 0x04
        runs = self._read_u16() if rich else 0
        extra = self._read_u32() if extended else 0
        text = self._read_chars(count, bool(flags & 0x01))
        self.skip(runs * 4 + extra)
        return text

    def _read_chars(self, count: int, wide: bool) -> str:
        chars: list[str] = []
        remaining = count
        while remaining:
            if self._offset >= len(self._current()):
                self._next_chunk()
                wide = bool(self._read_u8() & 0x01)
            width = 2 if wide else 1
            available = (len(self._current()) - self._offset) // width
            if available <= 0:
                self._next_chunk()
                wide = bool(self._read_u8() & 0x01)
                continue
            take = min(available, remaining)
            raw = self._current()[self._offset : self._offset + take * width]
            chars.append(raw.decode("utf-16le" if wide else "latin-1", "replace"))
            self._offset += take * width
            remaining -= take
        return "".join(chars)

    def _read_u8(self) -> int:
        return self._read(1)[0]

    def _read_u16(self) -> int:
        return struct.unpack("<H", self._read(2))[0]

    def _read_u32(self) -> int:
        return struct.unpack("<I", self._read(4))[0]

    def _read(self, size: int) -> bytes:
        data = bytearray()
        while len(data) < size:
            if self._offset >= len(self._current()):
                self._next_chunk()
            take = min(size - len(data), len(self._current()) - self._offset)
            data.extend(self._current()[self._offset : self._offset + take])
            self._offset += take
        return bytes(data)

    def _current(self) -> bytes:
        if self._chunk >= len(self._chunks):
            return b""
        return self._chunks[self._chunk]

    def _next_chunk(self) -> None:
        self._chunk += 1
        self._offset = 0
        if self._chunk >= len(self._chunks):
            from .text import DocumentReadError

            raise DocumentReadError("Excel document could not be read.")
