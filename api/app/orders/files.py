"""Reading uploaded orders files (CSV or Excel .xlsx) into header + rows of strings.

- CSV: UTF-8 (with or without BOM), falling back to Windows-1252 (Excel's "CSV" on Windows).
  The delimiter (comma, semicolon, tab, pipe) is sniffed from the first lines.
- XLSX: the first sheet, read-only. Numbers that are whole come back without ".0"; dates as
  ISO dates (the date parser accepts them).
- Blank rows are dropped (but row numbers still count them, as a spreadsheet would).
"""

from __future__ import annotations

import csv
import io
import zipfile
from dataclasses import dataclass
from datetime import date, datetime

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 5000
MAX_COLUMNS = 60


class FileError(ValueError):
    """The file can't be read at all (wrong type, empty, too big)."""


@dataclass(frozen=True)
class Table:
    headers: list[str]
    # (row_number, cells): row_number counts the header as row 1, like the spreadsheet.
    rows: list[tuple[int, list[str]]]


def kind_of(filename: str) -> str:
    name = filename.lower()
    if name.endswith((".csv", ".txt")):
        return "csv"
    if name.endswith(".xlsx"):
        return "xlsx"
    if name.endswith(".xls"):
        raise FileError("old .xls files aren't supported: save it as .xlsx or .csv")
    raise FileError("upload a .csv or .xlsx file")


def read_table(data: bytes, filename: str) -> Table:
    if not data:
        raise FileError("the file is empty")
    if len(data) > MAX_BYTES:
        raise FileError("the file is larger than 5 MB: split it into smaller files")
    kind = kind_of(filename)
    raw_rows = _read_xlsx(data) if kind == "xlsx" else _read_csv(data)

    numbered = [(i + 1, row) for i, row in enumerate(raw_rows)]
    numbered = [(n, row) for n, row in numbered if any(c.strip() for c in row)]
    if not numbered:
        raise FileError("the file has no rows")
    (_, header), *body = numbered
    if len(body) > MAX_ROWS:
        raise FileError(f"the file has {len(body)} rows; the limit is {MAX_ROWS} per upload")
    width = min(MAX_COLUMNS, max(len(header), *(len(r) for _, r in body)) if body else len(header))
    headers = [h.strip() for h in _pad(header, width)]
    rows = [(n, [c.strip() for c in _pad(r, width)]) for n, r in body]
    if not body:
        raise FileError("the file has a header row but no orders")
    return Table(headers, rows)


def _pad(row: list[str], width: int) -> list[str]:
    return (row + [""] * width)[:width]


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _read_csv(data: bytes) -> list[list[str]]:
    text = _decode(data)
    sample = "\n".join(text.splitlines()[:20])
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    return [list(r) for r in csv.reader(io.StringIO(text, newline=""), dialect)]


def _cell(v: object) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.date().isoformat() if v.time() == datetime.min.time() else v.isoformat(" ")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _read_xlsx(data: bytes) -> list[list[str]]:
    from openpyxl import load_workbook  # imported lazily: only needed for Excel uploads
    from openpyxl.utils.exceptions import InvalidFileException

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except (zipfile.BadZipFile, InvalidFileException, KeyError, OSError, ValueError):
        raise FileError("this doesn't look like a valid .xlsx file") from None
    try:
        ws = wb.worksheets[0]
        rows = []
        for row in ws.iter_rows(values_only=True):
            rows.append([_cell(v) for v in row[:MAX_COLUMNS]])
            if len(rows) > MAX_ROWS + 50:
                break
        return rows
    finally:
        wb.close()
