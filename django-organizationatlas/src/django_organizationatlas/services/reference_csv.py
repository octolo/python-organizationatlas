import csv
from pathlib import Path

from django.core.management.base import CommandError
from django.utils.translation import gettext as _

REFERENCE_COLUMNS = ("category", "code", "description", "country_code", "source")
# Between the variants of one cell.
VARIANT_SEPARATOR = "|"
REQUIRED_COLUMNS = set(REFERENCE_COLUMNS)
CATEGORY_COLUMNS = {"name", "country_code"}
REQUIREMENT_COLUMNS = {"integration", "field"}
_PRESENT_WHEN_COLUMN_EXISTS = (
    "default_value",
    "display_code",
    "source_category",
    "variants",
)


def _cell(row, name):
    return (row.get(name) or "").strip()


def _require_columns(fieldnames, required):
    missing = required - fieldnames
    if not missing:
        return
    missing_list = ", ".join(sorted(missing))
    raise CommandError(_("Missing required CSV columns: %(missing_list)s") % {"missing_list": missing_list})


def _open_reader(csv_file):
    reader = csv.DictReader(csv_file, delimiter=",")
    return reader, set(reader.fieldnames or [])


def _read_rows(csv_file, required, build_row):
    reader, fieldnames = _open_reader(csv_file)
    _require_columns(fieldnames, required)
    rows = []
    for row in reader:
        item = build_row(row, fieldnames)
        if item is not None:
            rows.append(item)
    return rows


def _add_optional_reference_fields(item, row, fieldnames):
    characteristics = _cell(row, "characteristics")
    if characteristics:
        item["characteristics"] = characteristics
    priority = _cell(row, "priority")
    if priority:
        item["priority"] = int(priority)
    for column in _PRESENT_WHEN_COLUMN_EXISTS:
        if column in fieldnames:
            item[column] = _cell(row, column)


def _reference_row(row, fieldnames):
    if not _cell(row, "code"):
        return None
    item = {column: _cell(row, column) for column in REFERENCE_COLUMNS}
    _add_optional_reference_fields(item, row, fieldnames)
    return item


def _bool_cell(row, name, default):
    value = _cell(row, name).lower()
    if not value:
        return default
    if value not in {"true", "false"}:
        raise CommandError(_("%(name)s must be true or false.") % {"name": name})
    return value == "true"


def _requirement_row(row, _fieldnames):
    integration = _cell(row, "integration")
    field = _cell(row, "field")
    if not integration or not field:
        return None
    order = _cell(row, "order")
    return {
        "integration": integration,
        "field": field,
        "required": _bool_cell(row, "required", True),
        "secret": _bool_cell(row, "secret", False),
        "order": int(order) if order else 0,
        "default_value": _cell(row, "default_value"),
        "country_code": _cell(row, "country_code"),
    }


def _category_row(row, _fieldnames):
    name = _cell(row, "name")
    if not name:
        return None
    item = {
        "name": name,
        "country_code": _cell(row, "country_code"),
        "description": _cell(row, "description"),
    }
    unique = _cell(row, "unique").lower()
    if unique:
        if unique not in {"true", "false"}:
            raise CommandError(_("Category unique must be true or false."))
        item["unique"] = unique == "true"
    return item


def read_csv_file(csv_file):
    return _read_rows(csv_file, REQUIRED_COLUMNS, _reference_row)


def read_category_csv_file(csv_file):
    return _read_rows(csv_file, CATEGORY_COLUMNS, _category_row)


def read_requirement_csv_file(csv_file):
    return _read_rows(csv_file, REQUIREMENT_COLUMNS, _requirement_row)


def read_csv(path):
    csv_path = Path(path)
    if not csv_path.exists():
        raise CommandError(_("CSV file not found: %(csv_path)s") % {"csv_path": csv_path})
    with csv_path.open(encoding="utf-8", newline="") as csv_file:
        return read_csv_file(csv_file)


def read_category_csv(path):
    with Path(path).open(encoding="utf-8", newline="") as csv_file:
        return read_category_csv_file(csv_file)


def read_requirement_csv(path):
    csv_path = Path(path)
    if not csv_path.exists():
        raise CommandError(_("CSV file not found: %(csv_path)s") % {"csv_path": csv_path})
    with csv_path.open(encoding="utf-8", newline="") as csv_file:
        return read_requirement_csv_file(csv_file)


def csv_fieldnames(path):
    with Path(path).open(encoding="utf-8", newline="") as csv_file:
        return set(csv.DictReader(csv_file, delimiter=",").fieldnames or [])


def has_reference_columns(path) -> bool:
    return csv_fieldnames(path) >= REQUIRED_COLUMNS


def is_category_csv(path) -> bool:
    fieldnames = csv_fieldnames(path)
    return fieldnames >= CATEGORY_COLUMNS and "code" not in fieldnames


def is_requirement_csv(path) -> bool:
    fieldnames = csv_fieldnames(path)
    return fieldnames >= REQUIREMENT_COLUMNS and "code" not in fieldnames
