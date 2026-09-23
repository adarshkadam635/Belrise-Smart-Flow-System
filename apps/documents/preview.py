"""
In-browser previews for uploaded documents.

PDFs and images are shown by the browser itself.  Word files (.docx) and plain
text are read here on the server and shown inline.  Spreadsheets (.xlsx, .xls,
.csv) are converted to PDF when uploaded (:mod:`apps.documents.pdf_convert`,
which reads them whole through :func:`load_sheets`) and preview as that PDF.
Anything else (.doc, .dwg, .dxf) falls back to a file card with a download
button.

Everything is capped - a preview is for reading on the shop floor, not a
replacement for the file.
"""
from __future__ import annotations

import csv
import io
import os
import zipfile
from xml.etree import ElementTree

MAX_ROWS = 300
MAX_COLS = 40
MAX_SHEETS = 12
# The PDF conversion takes the whole workbook - Excel's own limits.  The
# 25 MB upload cap is what keeps a file (and this) to a sensible size.
VIEWER_ROWS = 1_048_576
VIEWER_COLS = 16_384
MAX_TEXT_CHARS = 200_000

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
SHEET_EXTS = {".xlsx", ".xlsm", ".xls", ".csv"}
TEXT_EXTS = {".txt"}
WORD_EXTS = {".docx"}

PREVIEWABLE = {".pdf"} | IMAGE_EXTS | SHEET_EXTS | TEXT_EXTS | WORD_EXTS


def preview_kind(extension: str) -> str:
    ext = (extension or "").lower()
    if ext == ".pdf":
        return "pdf"
    if ext in IMAGE_EXTS:
        return "image"
    if ext in SHEET_EXTS:
        return "sheet"
    if ext in WORD_EXTS:
        return "word"
    if ext in TEXT_EXTS:
        return "text"
    return "none"


def build_preview(file_field, file_name: str = "") -> dict:
    """
    Describe how to preview ``file_field``.

    Returns a dict with ``kind`` (pdf / image / sheet / word / text / none) and,
    for server-rendered kinds, the content: ``blocks`` (Word) or ``text``.
    Spreadsheets carry no content here - they preview as their PDF.  A file that cannot
    be read comes back as ``kind="none"`` with an ``error`` - a corrupt upload
    must never break the page around it.
    """
    name = file_name or getattr(file_field, "name", "") or ""
    ext = os.path.splitext(name)[1].lower()
    kind = preview_kind(ext)
    result = {"kind": kind, "extension": ext}
    if kind in {"pdf", "image", "sheet", "none"} or not file_field:
        return result

    try:
        data = _read(file_field)
        if kind == "word":
            result["blocks"] = _docx_blocks(data)
        else:
            result["text"] = _decode(data)[:MAX_TEXT_CHARS]
    except Exception as exc:  # noqa: BLE001 - any parse failure degrades to download
        return {"kind": "none", "extension": ext,
                "error": f"This file could not be previewed ({exc.__class__.__name__})."}
    return result


def load_sheets(file_field, file_name: str = "") -> list[dict]:
    """
    Every sheet of a spreadsheet, whole, for the PDF conversion.

    Each sheet is ``{name, columns, rows, truncated}``, with ``columns`` the
    Excel letters (A, B, ... AA).  Raises on an unreadable file.
    """
    name = file_name or getattr(file_field, "name", "") or ""
    ext = os.path.splitext(name)[1].lower()
    if ext not in SHEET_EXTS:
        raise ValueError(f"{ext or 'This file'} is not a spreadsheet.")
    sheets = _sheets(_read(file_field), ext, max_rows=VIEWER_ROWS, max_cols=VIEWER_COLS,
                     max_sheets=None)
    for sheet in sheets:
        width = len(sheet["rows"][0]) if sheet["rows"] else 0
        sheet["columns"] = [column_letter(i) for i in range(width)]
    return sheets


def column_letter(index: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA."""
    letters = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


# --------------------------------------------------------------------------
def _read(file_field) -> bytes:
    file_field.open("rb")
    try:
        return file_field.read()
    finally:
        file_field.close()


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if hasattr(value, "strftime"):
        return value.strftime("%d/%m/%Y %H:%M").replace(" 00:00", "")
    return str(value)


def _trim(rows: list[list[str]], max_rows: int = MAX_ROWS,
          max_cols: int = MAX_COLS) -> tuple[list[list[str]], bool]:
    """Drop empty trailing rows/columns and cap the grid."""
    rows = [r for r in rows]
    while rows and not any(c.strip() for c in rows[-1]):
        rows.pop()
    truncated = len(rows) > max_rows
    rows = rows[:max_rows]
    width = max((max((i + 1 for i, c in enumerate(r) if c.strip()), default=0)
                 for r in rows), default=0)
    if width > max_cols:
        width, truncated = max_cols, True
    return [(r + [""] * width)[:width] for r in rows], truncated


def _sheets(data: bytes, ext: str, *, max_rows: int = MAX_ROWS,
            max_cols: int = MAX_COLS, max_sheets: int | None = MAX_SHEETS) -> list[dict]:
    if ext == ".csv":
        text = _decode(data)
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        rows = []
        for row in csv.reader(io.StringIO(text), dialect):
            rows.append(row)
            if len(rows) > max_rows:
                break
        rows, truncated = _trim(rows, max_rows, max_cols)
        return [{"name": "CSV", "rows": rows, "truncated": truncated}]

    if ext == ".xls":
        import xlrd

        book = xlrd.open_workbook(file_contents=data)
        sheets = []
        for sheet in book.sheets()[:max_sheets]:
            rows = [
                [_xls_cell(sheet.cell(r, c), book.datemode) for c in range(min(sheet.ncols, max_cols + 1))]
                for r in range(min(sheet.nrows, max_rows + 1))
            ]
            rows, truncated = _trim(rows, max_rows, max_cols)
            sheets.append({"name": sheet.name, "rows": rows,
                           "truncated": truncated or sheet.nrows > max_rows})
        return sheets

    from openpyxl import load_workbook

    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        sheets = []
        for ws in book.worksheets[:max_sheets]:
            rows = []
            for row in ws.iter_rows(values_only=True, max_col=max_cols + 1):
                rows.append([_cell(v) for v in row])
                if len(rows) > max_rows:
                    break
            rows, truncated = _trim(rows, max_rows, max_cols)
            sheets.append({"name": ws.title, "rows": rows, "truncated": truncated})
        return sheets
    finally:
        book.close()


def _xls_cell(cell, datemode) -> str:
    import xlrd

    if cell.ctype == xlrd.XL_CELL_DATE:
        try:
            return _cell(xlrd.xldate.xldate_as_datetime(cell.value, datemode))
        except Exception:  # noqa: BLE001
            return str(cell.value)
    if cell.ctype == xlrd.XL_CELL_BOOLEAN:
        return "TRUE" if cell.value else "FALSE"
    return _cell(cell.value)


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _docx_blocks(data: bytes) -> list[dict]:
    """Paragraphs and tables of a .docx, in document order."""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        root = ElementTree.fromstring(zf.read("word/document.xml"))
    body = root.find(f"{_W}body")
    blocks, chars = [], 0
    for el in list(body) if body is not None else []:
        if el.tag == f"{_W}p":
            text = _docx_text(el)
            style = el.find(f"{_W}pPr/{_W}pStyle")
            heading = style is not None and "heading" in (style.get(f"{_W}val") or "").lower()
            if text.strip():
                blocks.append({"type": "heading" if heading else "p", "text": text})
                chars += len(text)
        elif el.tag == f"{_W}tbl":
            rows = [[_docx_text(tc) for tc in tr.findall(f"{_W}tc")]
                    for tr in el.findall(f"{_W}tr")]
            rows, truncated = _trim(rows)
            blocks.append({"type": "table", "rows": rows, "truncated": truncated})
            chars += sum(len(c) for r in rows for c in r)
        if chars > MAX_TEXT_CHARS:
            break
    return blocks


def _docx_text(el) -> str:
    parts = []
    for node in el.iter():
        if node.tag == f"{_W}t" and node.text:
            parts.append(node.text)
        elif node.tag == f"{_W}tab":
            parts.append("\t")
        elif node.tag in {f"{_W}br", f"{_W}cr"}:
            parts.append("\n")
        elif node.tag == f"{_W}p" and parts and node is not el:
            parts.append("\n")
    return "".join(parts)
