"""A file as it looks, for the Preview tab, when the browser can't show it itself: a workbook or CSV with every sheet
and its cells shown as Excel shows them (number formats, merged cells, bold, fills, column widths); a Word document's
headings, paragraphs and tables in order; a PowerPoint deck slide by slide; a text, RTF, web page or calendar file as
its text; a zip as the list of what's in it. Read from the file as it arrived; nothing here runs a macro, a formula, a
script or anything else in it.

The JSON is small on purpose: a sheet sends at most ``MAX_ROWS`` rows of ``MAX_COLS`` columns, and says how many
more there are.
"""

from __future__ import annotations

import copy
import csv
import hashlib
import io
import itertools
import math
import re
import threading
from collections import OrderedDict
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from controller_inbox.patterns import when_used

MAX_ROWS = 1000
MAX_COLS = 52
MAX_SHEETS = 40
MAX_CELL = 2000  # characters shown in one cell
MAX_DOC_BLOCKS = 3000
MAX_BYTES = 25_000_000  # a larger workbook is downloaded, not drawn
MAX_UNZIPPED = 150_000_000  # nor one that unzips to more than this: openpyxl would need gigabytes to load it
TOO_BIG = "This file is too big to show here. Download it to open it."

SHEET_SUFFIXES = {".xlsx", ".xlsm", ".xltx", ".xltm", ".xls", ".csv", ".tsv"}
DOC_SUFFIXES = {".docx", ".docm", ".dotx", ".dotm", ".doc", ".dot"}
SLIDE_SUFFIXES = {".pptx", ".pptm", ".ppsx", ".ppsm", ".potx", ".potm"}
TEXT_SUFFIXES = {".txt", ".md", ".log", ".json", ".xml", ".rtf", ".html", ".htm", ".ics"}
ZIP_SUFFIXES = {".zip"}
MAX_TEXT = 400_000  # characters of a text file shown
MAX_SLIDES = 200
MAX_ZIP_ENTRIES = 500


def kind(filename: str) -> str:
    """"sheet", "doc", "slides", "text", "zip" or "" for a file this module shows."""
    suffix = Path(filename or "").suffix.lower()
    if suffix in SHEET_SUFFIXES:
        return "sheet"
    if suffix in DOC_SUFFIXES:
        return "doc"
    if suffix in SLIDE_SUFFIXES:
        return "slides"
    if suffix in TEXT_SUFFIXES:
        return "text"
    if suffix in ZIP_SUFFIXES:
        return "zip"
    return ""


# The previews made last, by file (its SHA-256 and name) and size asked for: an email's thumbnail and its Preview
# tab, opened again, don't read the workbook again.
CACHED = 8
_cache: OrderedDict[tuple, dict] = OrderedDict()
_cache_lock = threading.Lock()


def preview(data: bytes, filename: str, *, rows: int = MAX_ROWS, cols: int = MAX_COLS) -> dict:
    """{"kind": "sheet", "sheets": [...]} or {"kind": "doc", "blocks": [...]}. A workbook that can't be drawn says
    why in a sentence instead: {"kind": "sheet", "sheets": [], "note": "..."}."""
    key = (hashlib.sha256(data).hexdigest(), filename, rows, cols)
    with _cache_lock:
        if key in _cache:
            _cache.move_to_end(key)
            return copy.deepcopy(_cache[key])
    got = _worded(_preview(data, filename, rows=rows, cols=cols), filename)
    with _cache_lock:
        _cache[key] = copy.deepcopy(got)
        while len(_cache) > CACHED:
            _cache.popitem(last=False)
    return got


_DOWNLOAD_IT = when_used(r"Download it to (?:open it|see all of it|try it on this computer)")


def _worded(got: dict, filename: str) -> dict:
    """The preview with "Download it to …" said only of a file that downloads: a web page, a zip or a file with macros
    has no Download, so it says to open the original."""
    from controller_inbox.web_common import DOWNLOADABLE

    if Path(filename or "").suffix.lower() in DOWNLOADABLE:
        return got
    for part in (got, *got.get("sheets", [])):
        if part.get("note"):
            part["note"] = _DOWNLOAD_IT.sub("Open the original", part["note"])
    return got


def _preview(data: bytes, filename: str, *, rows: int, cols: int) -> dict:
    from controller_inbox import file_kinds

    which = kind(filename)
    if which and file_kinds.protected(data):
        return {"kind": which, "note": file_kinds.PROTECTED.strip("[]")}
    if which in ("slides", "text", "zip"):
        if len(data) > MAX_BYTES or (which == "slides" and _unzipped_size(data) > MAX_UNZIPPED):
            return {"kind": which, "note": TOO_BIG}
        if which == "slides":
            return {"kind": "slides", "slides": pptx_slides(data)}
        if which == "zip":
            return {"kind": "zip", **zip_listing(data)}
        suffix = Path(filename or "").suffix.lower()
        if suffix in (".html", ".htm"):
            from controller_inbox.documents import decode_text

            return {"kind": "doc", "blocks": html_blocks(decode_text(data))}
        if suffix == ".ics":
            from controller_inbox.documents import decode_text

            events = ics_blocks(decode_text(data))
            if events:
                return {"kind": "doc", "blocks": events, "source": file_text(data, filename)}
        return {"kind": "text", "text": file_text(data, filename)}
    if which == "doc":
        if data[:2] == b"PK" and _unzipped_size(data) > MAX_UNZIPPED:
            return {"kind": "doc", "blocks": [], "note": TOO_BIG}
        return _word_preview(data, filename)
    if which != "sheet":
        raise ValueError("This kind of file has no preview.")
    rows, cols = max(1, min(rows, MAX_ROWS)), max(1, min(cols, MAX_COLS))
    suffix = Path(filename).suffix.lower()
    if len(data) > MAX_BYTES or (data[:2] == b"PK" and _unzipped_size(data) > MAX_UNZIPPED):
        return {"kind": "sheet", "sheets": [], "note": TOO_BIG}
    if data[:2] == b"PK":
        sheets = _xlsx(data, rows, cols)
    elif data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        import xlrd

        try:
            sheets = _xls(data, rows, cols)
        except xlrd.XLRDError as exc:
            if "encrypted" in str(exc):
                return {"kind": "sheet", "sheets": [], "note": file_kinds.PROTECTED.strip("[]")}
            raise
    elif suffix == ".xls" and (_MARKUP.match(data[:512]) or file_kinds.saved_page(data)):
        # Many reporting tools save a web page or an XML spreadsheet and call it .xls; Excel opens it, this doesn't.
        note = "This .xls file is really a web page or XML file saved by another program, so it isn't drawn here. Download it to open it in Excel, or see its text."
        return {"kind": "sheet", "sheets": [], "note": note}
    else:
        sheets = [_csv(data, filename, rows, cols)]
    return {"kind": "sheet", "sheets": sheets}


def _word_preview(data: bytes, filename: str) -> dict:
    """A file called a Word document as what it is (documents.word_file_kind): many programs save RTF or a web page as
    .doc. A real Word 97-2003 one can't be read here, and the preview says so."""
    from controller_inbox import file_kinds
    from controller_inbox.documents import decode_text, word_file_kind
    from controller_inbox.extract import _rtf_text

    really = word_file_kind(data)
    if really == "rtf":
        return {"kind": "text", "text": _cut_text(_rtf_text(data, accepted=True, hidden_words="left out"))}
    if really in ("page", "saved page"):
        return {"kind": "doc", "blocks": html_blocks(decode_text(data) if really == "page" else file_kinds.saved_page(data))}
    if really in ("xml", "text"):
        text = decode_text(data)
        return {"kind": "text", "text": _cut_text(file_kinds.word_xml_text(text, hidden_words="left out") if really == "xml" else text.replace("\r\n", "\n"))}
    suffix = Path(filename).suffix.lower()
    if suffix in (".doc", ".dot") and really != "docx":
        return {"kind": "doc", "blocks": [], "note": file_kinds.cant_read(suffix).strip("[]")}
    return {"kind": "doc", "blocks": docx_blocks(data)}


_MARKUP = when_used(rb"^(?:\xef\xbb\xbf|\xff\xfe|\xfe\xff)?[\s\x00]*<")


def _unzipped_size(data: bytes) -> int:
    """What the workbook's parts add up to unzipped, as the zip says, or 0 when it isn't a zip that opens."""
    import zipfile

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return sum(info.file_size for info in archive.infolist())
    except (zipfile.BadZipFile, OSError, ValueError):
        return 0


# Excel workbooks ---------------------------------------------------------------------------------------


# A workbook that unzips to more than this is read streaming (openpyxl's read-only mode), only as far as the rows
# shown: loading it whole, twice (values and formulas), takes seconds and a gigabyte for a 5 MB ledger export.
# Streaming reads no merged cells, hidden rows or columns, widths or frozen panes, so a smaller workbook is loaded
# whole and drawn as Excel shows it.
FULL_UNZIPPED = 4_000_000
STREAMED_NOTE = (
    "A large workbook, so its cells are shown without merged cells, hidden rows and columns or column widths. "
    "Download it to open it in Excel."
)


def _xlsx(data: bytes, max_rows: int, max_cols: int) -> list[dict]:
    from openpyxl import load_workbook

    if _unzipped_size(data) > FULL_UNZIPPED:
        return _xlsx_streamed(data, max_rows, max_cols)
    values = load_workbook(io.BytesIO(data), data_only=True)
    formulas = load_workbook(io.BytesIO(data), data_only=False)
    sheets = []
    try:
        for ws in formulas.worksheets[:MAX_SHEETS]:
            sheets.append(_sheet(ws, values[ws.title], max_rows, max_cols))
    finally:
        values.close()
        formulas.close()
    return sheets


def _xlsx_streamed(data: bytes, max_rows: int, max_cols: int) -> list[dict]:
    """The first ``max_rows`` rows of each sheet of a large workbook, read streaming: values, formulas, number
    formats and cell styles, as ``_sheet`` shows them, without what only a whole load reads (merges, hidden rows
    and columns, widths, frozen panes)."""
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    values = load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    formulas = load_workbook(io.BytesIO(data), data_only=False, read_only=True)
    sheets = []
    try:
        for ws in formulas.worksheets[:MAX_SHEETS]:
            vs = values[ws.title]
            out_rows: list[dict] = []
            last_col = 0
            # Report writers other than Excel often store too small a size for a sheet (<dimension ref="A1"/>), or none,
            # and streaming stops there: it is forgotten, and the sheet's own rows say how many there are.
            ws.reset_dimensions()
            vs.reset_dimensions()
            rows = zip(ws.iter_rows(min_row=1), vs.iter_rows(min_row=1))
            for r, (row, value_row) in enumerate(rows, start=1):
                if len(out_rows) >= max_rows:
                    break
                cells = []
                for cell, value_cell in zip(row, value_row):
                    if getattr(cell, "value", None) is None:
                        continue
                    last_col = max(last_col, cell.column)
                    if cell.column > max_cols:
                        continue
                    entry = _entry(cell, cell.value, value_cell)
                    entry["c"] = cell.column
                    entry.update(_style(cell))
                    cells.append(entry)
                # An empty row still takes its place in the grid, so row numbers read as in Excel.
                out_rows.append({"n": r, "cells": cells})
            more_rows = max(0, _last_row(ws) - out_rows[-1]["n"]) if len(out_rows) >= max_rows else 0
            while out_rows and not out_rows[-1]["cells"]:
                out_rows.pop()
            shown_cols = min(last_col, max_cols)
            sheets.append({
                "name": ws.title,
                "hidden": getattr(ws, "sheet_state", "visible") != "visible",
                "cols": [{"n": c, "letter": get_column_letter(c), "w": _px(None), "hidden": False} for c in range(1, shown_cols + 1)],
                "rows": out_rows,
                "more_rows": more_rows,
                "more_cols": max(0, last_col - shown_cols),
                "hidden_rows": 0,
                "freeze": "",
                "note": STREAMED_NOTE,
            })
    finally:
        values.close()
        formulas.close()
    return sheets


_ROW_TAG = when_used(rb"<(?:\w+:)?row\b[^>]*>")
_ROW_NUMBER = when_used(rb'\br="(\d+)"')


def _last_row(sheet) -> int:
    """The number of the last row of a streamed sheet that holds a value, from the sheet's file: reading on to the end
    of a long ledger cell by cell would take seconds."""
    last = count = current = 0
    try:
        with sheet._get_source() as source:
            tail = b""
            while chunk := source.read(1 << 20):
                text = tail + chunk
                # Up to the last whole tag: a row's tag cut in two is read with the next piece.
                end = text.rfind(b">") + 1
                text, tail = text[:end], text[end:]
                # Where the piece's last value is (<v>, or <is> for text kept in the cell), and the row it is in.
                held, holds = max(text.rfind(b"v>"), text.rfind(b"is>")), current
                for tag in _ROW_TAG.finditer(text):
                    count += 1
                    number = _ROW_NUMBER.search(tag.group(0))
                    current = int(number.group(1)) if number else count
                    holds = current if tag.start() < held else holds
                last = holds if held >= 0 else last
    except Exception:  # noqa: BLE001 - a sheet whose file can't be read again
        return 0
    return last


def _entry(cell, raw, result) -> dict:
    """A cell as the grid shows it: its value as Excel shows it ("v"), its formula ("f"), and whether it's a
    number or date ("num") or shown red ("red"). ``raw`` is what the cell holds, ``result`` the cell of its saved
    result."""
    value = getattr(result, "value", None)
    formula = raw if isinstance(raw, str) and raw.startswith("=") else ""
    if not formula and type(raw).__name__ == "ArrayFormula":
        formula = str(getattr(raw, "text", "") or "")
    shown_value = value if formula else raw
    text, red = display(shown_value, cell.number_format)
    entry: dict = {"v": text[:MAX_CELL]}
    if formula:
        entry["f"] = formula[:500]
        # A formula that gave an empty text (=IF(B9="","",B9*C9)) shows an empty cell, as in Excel.
        if shown_value is None and getattr(result, "data_type", "") != "str":
            # Saved without its result (a file written by a program, not Excel): the formula, marked as such.
            entry["v"], entry["nocalc"] = formula[:MAX_CELL], True
    if isinstance(shown_value, (int, float, Decimal, datetime, date, time, timedelta)) and not isinstance(shown_value, bool):
        entry["num"] = True  # numbers and dates sit at the right of the cell, as in Excel
    if red:
        entry["red"] = True
    return entry


def _sheet(ws, vs, max_rows: int, max_cols: int) -> dict:
    from openpyxl.utils import get_column_letter

    # Only the cells the sheet holds are looked at: asking openpyxl for any other cell makes it, and a sheet
    # formatted down to row 1,048,576 would make a million of them.
    held = {key: cell for key, cell in ws._cells.items() if cell.value is not None}
    values = vs._cells
    ranges = list(ws.merged_cells.ranges)
    used = set(held) | {(rng.min_row, rng.min_col) for rng in ranges}
    # A merge reaches its far corner, though the cells there are empty: "A9:B10" at the foot of a sheet is two
    # rows and two columns.
    ends = [(rng.max_row, rng.max_col) for rng in ranges]
    last_row = max((r for r, _c in [*used, *ends]), default=0)
    last_col = max((c for _r, c in [*used, *ends]), default=0)
    shown_cols = min(last_col, max_cols)
    data_rows = sorted({r for r, _c in used})
    hidden_rows = {r for r, dim in ws.row_dimensions.items() if dim.hidden}
    columns = _columns(ws, shown_cols)
    hidden_cols = {c for c, (_width, hidden) in columns.items() if hidden}
    # A merge is drawn from its first row and column the grid shows: its top-left cell (which holds its value) can
    # be in a hidden row or column, and the merge would vanish with it.
    merged: dict[tuple[int, int], tuple[int, int]] = {}
    source: dict[tuple[int, int], tuple[int, int]] = {}
    covered: set[tuple[int, int]] = set()
    for rng in ranges:
        top = next((r for r in range(rng.min_row, min(rng.max_row, rng.min_row + max_rows) + 1) if r not in hidden_rows), None)
        left = next((c for c in range(rng.min_col, min(rng.max_col, max_cols) + 1) if c not in hidden_cols), None)
        at = (top, left) if top is not None and left is not None else (rng.min_row, rng.min_col)
        merged[at] = (rng.max_row, rng.max_col)
        source[at] = (rng.min_row, rng.min_col)
        for r in range(rng.min_row, min(rng.max_row, rng.min_row + max_rows) + 1):
            for c in range(rng.min_col, min(rng.max_col, max_cols) + 1):
                if (r, c) != at:
                    covered.add((r, c))
    last_row = max([last_row, *(r for r, _c in merged)])
    out_rows = []
    shown_last = 0
    for r in range(1, last_row + 1):
        if len(out_rows) >= max_rows:
            break
        if r in hidden_rows:
            continue
        shown_last = r
        cells = []
        for c in range(1, shown_cols + 1):
            if (r, c) in covered:
                continue
            span = merged.get((r, c))
            at = source.get((r, c), (r, c)) if span else (r, c)
            cell = held.get(at) or (ws._cells.get(at) if span else None)
            if cell is None:
                continue
            entry = {"c": c, **_entry(cell, cell.value, values.get(at))}
            if span:
                # The grid leaves hidden rows and columns out, so a merge spans only the ones it shows.
                entry["rs"] = _shown(r, span[0], hidden_rows, max_rows)
                entry["cs"] = _shown(c, min(span[1], shown_cols), hidden_cols, shown_cols)
            entry.update(_style(cell))
            cells.append(entry)
        # An empty row still takes its place in the grid, so row numbers read as in Excel.
        out_rows.append({"n": r, "cells": cells})
    while out_rows and not out_rows[-1]["cells"] and not any((out_rows[-1]["n"], c) in covered for c in range(1, shown_cols + 1)):
        out_rows.pop()
    widths = []
    for c in range(1, shown_cols + 1):
        width, hidden = columns.get(c, (None, False))
        widths.append({"n": c, "letter": get_column_letter(c), "w": _px(width), "hidden": hidden})
    freeze = ws.freeze_panes if isinstance(ws.freeze_panes, str) else ""
    return {
        "name": ws.title,
        "hidden": ws.sheet_state != "visible",
        "cols": widths,
        "rows": out_rows,
        "more_rows": sum(1 for r in data_rows if r > shown_last and r not in hidden_rows),
        "more_cols": max(0, last_col - shown_cols),
        # Rows with something in them that a filter, or a person, has hidden in Excel.
        "hidden_rows": sum(1 for r in data_rows if r in hidden_rows),
        "freeze": freeze,
    }


def _columns(ws, shown_cols: int) -> dict[int, tuple[float | None, bool]]:
    """Each column's width and whether it's hidden. One <col> can cover a range (Excel's "Hide" on B:D, or a
    collapsed group), and openpyxl files it under the range's first letter only, so every column in it is set."""
    from openpyxl.utils import column_index_from_string

    out: dict[int, tuple[float | None, bool]] = {}
    for letter, dim in ws.column_dimensions.items():
        try:
            first = int(dim.min or column_index_from_string(letter))
            last = int(dim.max or first)
        except (TypeError, ValueError):
            continue
        for c in range(max(1, first), min(last, shown_cols) + 1):
            out[c] = (dim.width or None, bool(dim.hidden))
    return out


def _shown(start: int, end: int, hidden: set[int], limit: int) -> int:
    """How many of the rows (or columns) from ``start`` to ``end`` the grid shows, counting at most ``limit``."""
    count = 0
    for n in range(start, end + 1):
        if n not in hidden:
            count += 1
            if count >= limit:
                break
    return max(1, count)


def _px(width) -> int:
    """Excel's column width (characters of the default font) in pixels, as Excel draws it."""
    if not width:
        return 64
    return max(16, min(480, round(float(width) * 7 + 5)))


_THEMELESS = when_used(r"^[0-9A-Fa-f]{8}$")


def _rgb(color) -> str:
    try:
        if color is None or getattr(color, "type", "") != "rgb":
            return ""
        value = str(color.rgb or "")
    except Exception:
        return ""
    if not _THEMELESS.match(value):
        return ""
    return "#" + value[2:].lower()


def _style(cell) -> dict:
    out: dict = {}
    font = getattr(cell, "font", None)
    if font is not None:
        if font.b:
            out["b"] = True
        if font.i:
            out["i"] = True
        if font.u and font.u != "none":
            out["u"] = True
        fg = _rgb(font.color)
        if fg and fg not in ("#000000",):
            out["fg"] = fg
    fill = getattr(cell, "fill", None)
    if fill is not None and getattr(fill, "fill_type", None) == "solid":
        bg = _rgb(fill.fgColor) or _rgb(fill.start_color)
        if bg and bg not in ("#ffffff",):
            out["bg"] = bg
    alignment = getattr(cell, "alignment", None)
    if alignment is not None:
        if alignment.horizontal in ("center", "right", "left", "centerContinuous"):
            out["al"] = "center" if alignment.horizontal == "centerContinuous" else alignment.horizontal
        if alignment.wrap_text:
            out["wrap"] = True
        if alignment.indent:
            out["ind"] = int(alignment.indent)
    border = getattr(cell, "border", None)
    if border is not None:
        lines = "".join(side[0] for side in ("top", "bottom", "left", "right") if getattr(getattr(border, side, None), "style", None))
        if lines:
            out["bd"] = lines
    return out


# Excel 97-2003 ----------------------------------------------------------------------------------------


def _xls(data: bytes, max_rows: int, max_cols: int) -> list[dict]:
    import xlrd

    try:
        book = xlrd.open_workbook(file_contents=data, formatting_info=True, on_demand=True)
    except Exception:  # noqa: BLE001 - read again without formats
        # xlrd reads formats only from some workbooks (not an Excel 2.x one, say): those show as General.
        book = xlrd.open_workbook(file_contents=data, formatting_info=False, on_demand=True)
    sheets = []
    try:
        for index in range(min(book.nsheets, MAX_SHEETS)):
            sheet = book.sheet_by_index(index)
            shown_cols = min(sheet.ncols, max_cols)
            # Merged cells (read only with formats): the top-left cell spans the rest, which aren't shown.
            spans, covered = {}, set()
            for rlo, rhi, clo, chi in getattr(sheet, "merged_cells", None) or []:
                spans[(rlo, clo)] = (min(rhi - rlo, max_rows), min(chi, shown_cols) - clo)
                covered.update((r, c) for r in range(rlo, min(rhi, max_rows)) for c in range(clo, min(chi, shown_cols)))
            out_rows = []
            nrows = max([sheet.nrows, *(r + 1 for r, _c in covered)])
            # Rows hidden in Excel, all but one a merged cell runs over: the merge would lose its place.
            in_merge = {r for r, _c in covered}
            hidden_rows = {r for r, info in (getattr(sheet, "rowinfo_map", None) or {}).items() if getattr(info, "hidden", 0) and r not in in_merge}
            hidden_rows = {r for r in hidden_rows if r < sheet.nrows and any(value not in ("", None) for value in sheet.row_values(r))}
            for r in range(nrows):
                if len(out_rows) >= max_rows:
                    break
                if r in hidden_rows:
                    continue
                cells = []
                for c in range(shown_cols):
                    if (r, c) in covered and (r, c) not in spans or r >= sheet.nrows:
                        continue
                    cell = sheet.cell(r, c)
                    if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                        continue
                    value = cell.value
                    fmt = _xls_format(book, cell)
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        if not _is_date_format(_sections(fmt)[0]):
                            # The format wasn't read: a time of day, or a date, as Excel shows one by default.
                            fmt = "h:mm:ss AM/PM" if 0 <= value < 1 else "m/d/yyyy" if float(value).is_integer() else "m/d/yyyy h:mm"
                        if getattr(book, "datemode", 0) == 1 and not re.search(r"\[[hms]", fmt.lower()):
                            value += 1462  # the 1904 date system counts from 1/1/1904
                    elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                        value = bool(value)
                    elif cell.ctype == xlrd.XL_CELL_ERROR:
                        value = xlrd.error_text_from_code.get(value, "#ERROR")
                    text, red = display(value, fmt)
                    entry = {"c": c + 1, "v": text[:MAX_CELL]}
                    if isinstance(value, float) and cell.ctype in (xlrd.XL_CELL_NUMBER, xlrd.XL_CELL_DATE):
                        entry["num"] = True
                    if red:
                        entry["red"] = True
                    if (r, c) in spans:
                        entry["rs"], entry["cs"] = (max(1, n) for n in spans[(r, c)])
                    cells.append(entry)
                out_rows.append({"n": r + 1, "cells": cells})
            shown_last = out_rows[-1]["n"] if out_rows else 0
            while out_rows and not out_rows[-1]["cells"] and not any((out_rows[-1]["n"] - 1, c) in covered for c in range(shown_cols)):
                out_rows.pop()
            more_rows = sum(1 for r in range(shown_last, sheet.nrows) if r not in hidden_rows)
            drawn = _plain(sheet.name, out_rows, shown_cols, more_rows, max(0, sheet.ncols - shown_cols), hidden=bool(getattr(sheet, "visibility", 0)))
            sheets.append({**drawn, "hidden_rows": len(hidden_rows)})
    finally:
        book.release_resources()
    return sheets


def _xls_format(book, cell) -> str:
    """The cell's number format from its XF record, or "General" when the workbook was read without formats."""
    try:
        return book.format_map[book.xf_list[cell.xf_index].format_key].format_str or "General"
    except (AttributeError, IndexError, KeyError, TypeError):
        return "General"


def _plain(name: str, rows: list[dict], ncols: int, more_rows: int, more_cols: int, *, hidden: bool = False) -> dict:
    from openpyxl.utils import get_column_letter

    return {
        "name": name,
        "hidden": hidden,
        "cols": [{"n": c, "letter": get_column_letter(c), "w": 96, "hidden": False} for c in range(1, ncols + 1)],
        "rows": rows,
        "more_rows": more_rows,
        "more_cols": more_cols,
        "hidden_rows": 0,
        "freeze": "",
    }


# CSV --------------------------------------------------------------------------------------------------


def _csv(data: bytes, filename: str, max_rows: int, max_cols: int) -> dict:
    from controller_inbox.documents import csv_dialect, decode_text

    text, dialect = csv_dialect(decode_text(data), filename)
    # Excel's CSV import quotes only with '"' and keeps the spaces after a comma; the sniffer can guess "'" (any
    # text with apostrophes) and merge fields that way.
    reader = csv.reader(io.StringIO(text), dialect, quotechar='"', doublequote=True, skipinitialspace=False)
    rows = []
    widest = 0
    more = 0
    for number, record in enumerate(reader, start=1):
        if number > max_rows:
            more += 1
            continue
        widest = max(widest, len(record))
        cells = []
        for c, value in enumerate(record[:max_cols], start=1):
            if value == "":
                continue
            entry = {"c": c, "v": value[:MAX_CELL]}
            if _looks_numeric(value):
                entry["num"] = True
            cells.append(entry)
        rows.append({"n": number, "cells": cells})
    shown = min(widest, max_cols)
    return _plain(Path(filename).stem or "Sheet1", rows, shown, more, max(0, widest - shown))


_NUMERIC = when_used(r"^\s*[-+(]?\s*[$€£¥]?\s*(?:[\d,]*\.\d+|[\d,]*\d)\s*%?\)?\s*$")


def _looks_numeric(value: str) -> bool:
    return bool(_NUMERIC.match(value.strip()))  # unstripped, a cell of thousands of spaces never finished


# How Excel shows a value ------------------------------------------------------------------------------

_COLOR = when_used(r"\[(black|blue|cyan|green|magenta|red|white|yellow|color\s*\d+)\]", re.IGNORECASE)
_CURRENCY = when_used(r"\[\$([^\]\-]*)(?:-[^\]]*)?\]")
_CONDITION = when_used(r"\[[<>=][^\]]*\]")
_DATE_TOKENS = when_used(r'(?i)"[^"]*"|\\.|_.|\*.|\[h+\]|\[m+\]|\[s+\]|yyyy|yy|mmmmm|mmmm|mmm|mm|m|dddd|ddd|dd|d|hh|h|ss|s|am/pm|a/p|\.0+|[^"\\]')
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_EPOCH = datetime(1899, 12, 30)


def display(value, number_format: str | None) -> tuple[str, bool]:
    """``value`` as Excel shows it with ``number_format``, and whether Excel shows it in red."""
    fmt = number_format if isinstance(number_format, str) else "General"
    if value is None:
        return "", False
    if isinstance(value, bool):
        return ("TRUE" if value else "FALSE"), False
    if isinstance(value, str):
        sections = _sections(fmt)
        # Text uses the fourth section, or the only one when it has an "@" in it.
        text_section = sections[3] if len(sections) >= 4 else sections[0] if len(sections) == 1 else ""
        if any(kind == "code" and ch == "@" for kind, ch in _tokens(text_section)):
            return "".join(value if kind == "code" and ch == "@" else ch for kind, ch in _tokens(text_section)), False
        return value, False
    if isinstance(value, time):
        value = datetime.combine(date(1899, 12, 30), value)
    if isinstance(value, (datetime, date)):
        if not isinstance(value, datetime):
            value = datetime.combine(value, time(0))
        return _date(value, fmt), False
    if isinstance(value, timedelta):
        value = value.total_seconds() / 86400
    if isinstance(value, Decimal):
        value = float(value)
    if not isinstance(value, (int, float)):
        return str(value), False
    if isinstance(value, float) and not math.isfinite(value):
        return "#NUM!", False
    if fmt.strip().lower() in ("general", ""):
        return _general(value), False
    sections = _sections(fmt)
    picked = _pick(value, sections)
    if picked is None:
        # No section takes the number (it fails every condition): Excel fills the cell with hashes.
        return "####", False
    section, signed = picked
    if _is_date_format(section):
        try:
            return _date(_EPOCH + timedelta(days=float(value)), section), False
        except (OverflowError, ValueError):
            return _general(value), False
    colour = _COLOR.search(section)
    red = bool(colour) and "red" in colour.group(1).lower()
    text = _number(abs(value), section)
    if signed and value < 0 and text and any(ch.isdigit() and ch != "0" for ch in text):
        text = "-" + text
    return text, red


_CONDITION_PARTS = when_used(r"\[(<=|>=|<>|<|>|=)\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\]")


def _condition(section: str):
    match = _CONDITION_PARTS.search(section)
    return (match.group(1), float(match.group(2))) if match else None


def _meets(value: float, condition) -> bool:
    op, limit = condition
    return {"<": value < limit, "<=": value <= limit, ">": value > limit, ">=": value >= limit, "=": value == limit, "<>": value != limit}[op]


def _pick(value: float, sections: list[str]) -> tuple[str, bool] | None:
    """The section Excel formats ``value`` with, and whether the number keeps its minus sign there. Without
    conditions: positive;negative;zero;text. With a condition on the first (and maybe the second) section, the
    first section whose condition holds, else the next section without one."""
    first = _condition(sections[0])
    second = _condition(sections[1]) if len(sections) > 1 else None
    if first or second:
        if first and _meets(value, first):
            return sections[0], True
        if second and _meets(value, second):
            return sections[1], True
        if not first:
            return sections[0], True
        if len(sections) > 1 and not second:
            return sections[1], True
        if len(sections) > 2:
            return sections[2], True
        return None
    if value < 0 and len(sections) >= 2:
        return sections[1], False
    if value == 0 and len(sections) >= 3:
        return sections[2], False
    return sections[0], True


def _sections(fmt: str) -> list[str]:
    out, current, quoted, escaped = [], [], False, False
    for ch in fmt:
        if escaped:
            current.append(ch)
            escaped = False
        elif ch == "\\":
            current.append(ch)
            escaped = True
        elif ch == '"':
            current.append(ch)
            quoted = not quoted
        elif ch == ";" and not quoted:
            out.append("".join(current))
            current = []
        else:
            current.append(ch)
    out.append("".join(current))
    return out


def _general(value) -> str:
    """Excel's General format: whole numbers as they are (up to 15 digits, as in a column wide enough for them),
    others in at most 11 characters, and very small or large ones in scientific form with an uppercase E
    (1.234E-05)."""
    if value == 0:
        return "0"
    if isinstance(value, int) and abs(value) < 10**15 or isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    sign, value = ("-" if value < 0 else ""), abs(float(value))
    power = math.floor(math.log10(value))
    if -5 < power < 11:
        text = f"{value:.{max(0, 10 - max(1, power + 1))}f}"
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        if len(text) <= 11:
            return sign + text
    mantissa, _, exponent = f"{value:.5E}".partition("E")
    mantissa = mantissa.rstrip("0").rstrip(".") if "." in mantissa else mantissa
    return f"{sign}{mantissa}E{exponent}"


def _tokens(section: str) -> list[tuple[str, str]]:
    """The section one character at a time, each marked "code" (a placeholder, a separator or a sign Excel
    reads) or "lit" (quoted or escaped text, and the space a "_x" leaves), with colours, conditions and fill
    characters taken out and a currency like [$€-407] turned into its symbol."""
    section = _CURRENCY.sub(lambda m: '"' + m.group(1).replace('"', "") + '"', section)
    section = _CONDITION.sub("", _COLOR.sub("", section))
    out: list[tuple[str, str]] = []
    i = 0
    while i < len(section):
        ch = section[i]
        if ch == '"':
            end = section.find('"', i + 1)
            end = len(section) if end < 0 else end
            out.extend(("lit", c) for c in section[i + 1 : end])
            i = end + 1
        elif ch == "\\" and i + 1 < len(section):
            out.append(("lit", section[i + 1]))
            i += 2
        elif ch == "_" and i + 1 < len(section):
            out.append(("lit", " "))
            i += 2
        elif ch == "*" and i + 1 < len(section):
            i += 2
        elif ch == "[" and "]" in section[i:]:
            i = section.index("]", i) + 1  # a locale or other bracketed code ([$-409], [DBNum1])
        else:
            out.append(("code", ch))
            i += 1
    return out


_DIGITS = "0#?"


def _fill_whole(digits: str, positions: list[int], code: str, fills: dict[int, str]) -> None:
    """Puts the digits of a whole number into its placeholders from the right, as Excel does across literal text
    ("000-00-0000"); a placeholder left over shows 0, a space or nothing, and digits left over go in the first."""
    left = list(digits)
    for pos in reversed(positions):
        if left:
            fills[pos] = left.pop()
        else:
            fills[pos] = {"0": "0", "?": " "}.get(code[pos], "")
    if left and positions:
        fills[positions[0]] = "".join(left) + fills[positions[0]]


def _fill_decimals(digits: str, positions: list[int], code: str, fills: dict[int, str]) -> None:
    """The digits after the point from the left; past the last one that isn't 0, "#" shows nothing and "?" a
    space."""
    last = max((k for k, d in enumerate(digits) if d != "0"), default=-1)
    for k, pos in enumerate(positions):
        digit = digits[k] if k < len(digits) else "0"
        fills[pos] = digit if k <= last or code[pos] == "0" else (" " if code[pos] == "?" else "")


def _number(value: float, section: str) -> str:
    """A number that isn't negative, laid out in one section of a number format."""
    tokens = _tokens(section)
    # One character per token; text that was quoted or escaped is masked so nothing in it is read as a placeholder.
    code = "".join(ch if kind == "code" else "\0" for kind, ch in tokens)
    general = re.search("(?i)general", code)
    places = [i for i, ch in enumerate(code) if ch in _DIGITS]
    if general or not places:
        # No digits of its own: "General" or "@" show the number as General does; otherwise only the text shows.
        shown = _general(value * 100 ** code.count("%")) if (general or "@" in code) else ""
        out = []
        for i, (_kind, ch) in enumerate(tokens):
            if general and general.start() <= i < general.end():
                out.append(shown if i == general.start() else "")
            else:
                out.append(shown if code[i] == "@" else ch)
        return "".join(out).strip()
    value *= 100 ** code.count("%")
    fills: dict[int, str] = {}
    slash = _fraction_slash(code)
    exponent = next((i for i in range(1, len(code) - 1) if code[i] in "Ee" and code[i + 1] in "+-" and any(p < i for p in places)), -1)
    if slash >= 0:
        _fraction(value, code, places, slash, fills)
    elif exponent >= 0:
        _scientific(value, code, places, exponent, fills)
    else:
        _decimal(value, code, places, fills)
    return "".join(fills.get(i, ch) for i, (_kind, ch) in enumerate(tokens)).strip()


def _decimal(value: float, code: str, places: list[int], fills: dict[int, str]) -> None:
    dot = code.find(".")
    dot = len(code) if dot < 0 else dot
    whole_at = [p for p in places if p < dot]
    decimal_at = [p for p in places if p > dot]
    grouped, scale = False, 0
    for i, ch in enumerate(code):
        if ch != ",":
            continue
        if whole_at and whole_at[0] < i < whole_at[-1]:
            grouped, fills[i] = True, ""
            continue
        # Commas after the last digit placeholder scale by a thousand each ("#,##0," shows thousands).
        j = i - 1
        while j >= 0 and code[j] == ",":
            j -= 1
        if j >= 0 and (code[j] in _DIGITS or code[j] == "."):
            scale, fills[i] = scale + 1, ""
    rounded = Decimal(repr(float(value))).scaleb(-3 * scale).quantize(Decimal(1).scaleb(-len(decimal_at)), rounding=ROUND_HALF_UP)
    whole, _, fraction = f"{rounded:f}".partition(".")
    whole = "" if whole.lstrip("0") == "" else whole.lstrip("0")
    if whole_at:
        _fill_whole(whole, whole_at, code, fills)
        if grouped:
            joined = "".join(fills[p] for p in whole_at)
            digits = joined.lstrip(" ")
            groups = [digits[max(0, k - 3) : k] for k in range(len(digits), 0, -3)][::-1]
            fills[whole_at[0]] = " " * (len(joined) - len(digits)) + ",".join(groups)
            for p in whole_at[1:]:
                fills[p] = ""
    elif whole and dot < len(code):
        fills[dot] = whole + "."
    _fill_decimals(fraction, decimal_at, code, fills)


def _scientific(value: float, code: str, places: list[int], at: int, fills: dict[int, str]) -> None:
    dot = code.find(".", 0, at)
    dot = at if dot < 0 else dot
    whole_at = [p for p in places if p < dot]
    decimal_at = [p for p in places if dot < p < at]
    power_at = [p for p in places if p > at + 1]
    width = len(whole_at)  # with none (".00E+00") the mantissa is below 1
    # "##0.0E+0" is engineering notation: the exponent is a multiple of the number of whole placeholders.
    engineering = width > 1 and "#" in "".join(code[p] for p in whole_at)
    number = Decimal(repr(float(value)))
    step = width if engineering else 1
    power = number.adjusted() if number else 0
    if number:
        power = power - power % width if engineering else power - (width - 1)
    quantum = Decimal(1).scaleb(-len(decimal_at))
    mantissa = number.scaleb(-power).quantize(quantum, rounding=ROUND_HALF_UP)
    if number and mantissa >= 10**width:
        power += step
        mantissa = number.scaleb(-power).quantize(quantum, rounding=ROUND_HALF_UP)
    whole, _, fraction = f"{mantissa:f}".partition(".")
    _fill_whole("" if whole.lstrip("0") == "" else whole.lstrip("0"), whole_at, code, fills)
    _fill_decimals(fraction, decimal_at, code, fills)
    fills[at] = "E"
    fills[at + 1] = "-" if power < 0 else ("+" if code[at + 1] == "+" else "")
    _fill_whole(str(abs(power)) if power else "", power_at, code, fills)


def _fraction_slash(code: str) -> int:
    """Where a fraction's "/" is ("# ?/?", "?/8"), or -1: a slash right after a placeholder and before one or a
    digit."""
    for i, ch in enumerate(code):
        if ch == "/" and i > 0 and code[i - 1] in _DIGITS and i + 1 < len(code) and (code[i + 1] in _DIGITS or code[i + 1].isdigit()):
            return i
    return -1


def _fraction(value: float, code: str, places: list[int], slash: int, fills: dict[int, str]) -> None:
    from fractions import Fraction

    start = slash
    while start > 0 and code[start - 1] in _DIGITS:
        start -= 1
    numerator_at = list(range(start, slash))
    end = slash + 1
    while end < len(code) and (code[end] in _DIGITS or code[end].isdigit()):
        end += 1
    denominator_at = list(range(slash + 1, end))
    whole_at = [p for p in places if p < start]
    fixed = "".join(code[p] for p in denominator_at)
    if whole_at:
        whole, part = int(value), value - int(value)
    else:
        whole, part = 0, value
    if any(ch in "123456789" for ch in fixed) and fixed.isdigit():
        bottom = int(fixed)
        top = int(Decimal(repr(part * bottom)).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    else:
        best = Fraction(repr(part)).limit_denominator(10 ** len(denominator_at) - 1)
        top, bottom = best.numerator, best.denominator
    if whole_at and top and top >= bottom:
        whole, top = whole + top // bottom, top % bottom
    if whole_at:
        _fill_whole(str(whole) if whole else ("" if top else "0"), whole_at, code, fills)
    if whole_at and top == 0:
        # A whole number: the fraction's room is left blank.
        for p in numerator_at + [slash] + denominator_at:
            fills[p] = " "
        return
    _fill_whole(str(top), numerator_at, code, fills)
    if not fixed.isdigit() or not any(ch in "123456789" for ch in fixed):
        text = str(bottom)
        pad = " " if "?" in fixed else ""
        fills[denominator_at[0]] = text + pad * max(0, len(denominator_at) - len(text))
        for p in denominator_at[1:]:
            fills[p] = ""


def _is_date_format(section: str) -> bool:
    bare = _CONDITION.sub("", _COLOR.sub("", _CURRENCY.sub("", section)))
    bare = re.sub(r'"[^"]*"|\\.|_.|\*.', "", bare).lower()
    # Bracketed codes other than elapsed time ([h], [mm], [ss]) say nothing about dates; ".00" is fractions of a second.
    bare = re.sub(r"\.0+", "", re.sub(r"\[(?![hms]+\])[^\]]*\]", "", bare))
    return bool(re.search(r"[dy]|m{1,5}|h|ss", bare)) and not re.search(r"[0#?]", bare)


def _date(value: datetime, fmt: str) -> str:
    section = _sections(fmt)[0] if fmt else ""
    if not _is_date_format(section):
        # A date in a General or number cell: shown as Excel does by default.
        if value.time() == time(0):
            return f"{value.month}/{value.day}/{value.year}"
        return f"{value.month}/{value.day}/{value.year} {value.hour}:{value.minute:02d}"
    section = _CONDITION.sub("", _COLOR.sub("", _CURRENCY.sub(lambda m: m.group(1), section)))
    tokens = [m.group(0) for m in _DATE_TOKENS.finditer(section)]
    if not any(t.startswith(".0") for t in tokens):
        # Without fractions of a second Excel rounds to the nearest second (29:59:59.6 shows as 30:00:00).
        try:
            value = (value + timedelta(microseconds=500_000)).replace(microsecond=0)
        except OverflowError:
            pass
    twelve = any(t.lower() in ("am/pm", "a/p") for t in tokens)
    # Elapsed time ([h]:mm, [mm]:ss, [ss]) counts from Excel's day 0 instead of wrapping at a day or an hour.
    elapsed = int((value - _EPOCH).total_seconds())
    out = []
    for index, token in enumerate(tokens):
        low = token.lower()
        prev = next((t.lower().lstrip("[") for t in reversed(tokens[:index]) if t.strip() and t[0] not in '"\\_*' and t.lower() not in ("/", "-", ".", ",", ":", " ")), "")
        nxt = next((t.lower().lstrip("[") for t in tokens[index + 1 :] if t.strip() and t[0] not in '"\\_*' and t.lower() not in ("/", "-", ".", ",", ":", " ")), "")
        minute = low in ("m", "mm") and (prev.startswith("h") or nxt.startswith("s"))
        hour = value.hour % 12 or 12 if twelve else value.hour
        if low.startswith("[") and len(low) > 2:
            unit = {"h": 3600, "m": 60, "s": 1}[low[1]]
            out.append(f"{elapsed // unit:0{len(low) - 2}d}")
        elif token.startswith("_"):
            out.append(" ")
        elif token.startswith("*"):
            continue
        elif token.startswith('"'):
            out.append(token[1:-1])
        elif token.startswith("\\"):
            out.append(token[1:])
        elif low == "yyyy":
            out.append(f"{value.year:04d}")
        elif low == "yy":
            out.append(f"{value.year % 100:02d}")
        elif minute:
            out.append(f"{value.minute:02d}" if low == "mm" else str(value.minute))
        elif low == "mmmmm":
            out.append(_MONTHS[value.month - 1][0])
        elif low == "mmmm":
            out.append(_MONTHS[value.month - 1])
        elif low == "mmm":
            out.append(_MONTHS[value.month - 1][:3])
        elif low == "mm":
            out.append(f"{value.month:02d}")
        elif low == "m":
            out.append(str(value.month))
        elif low == "dddd":
            out.append(_DAYS[value.weekday()])
        elif low == "ddd":
            out.append(_DAYS[value.weekday()][:3])
        elif low == "dd":
            out.append(f"{value.day:02d}")
        elif low == "d":
            out.append(str(value.day))
        elif low == "hh":
            out.append(f"{hour:02d}")
        elif low == "h":
            out.append(str(hour))
        elif low == "ss":
            out.append(f"{value.second:02d}")
        elif low == "s":
            out.append(str(value.second))
        elif low == "am/pm":
            out.append("AM" if value.hour < 12 else "PM")
        elif low == "a/p":
            out.append("A" if value.hour < 12 else "P")
        elif low.startswith(".0"):
            out.append("." + f"{value.microsecond:06d}"[: len(token) - 1])
        elif token in ("_", "*"):
            continue
        else:
            out.append(token)
    return "".join(out).strip()


# Word -------------------------------------------------------------------------------------------------


def docx_blocks(data: bytes) -> list[dict]:
    """The document's headings, paragraphs, list items and tables in order: {"t": "h1".."h4" | "p" | "li" |
    "table", ...}. Tracked changes are shown accepted (inserted and moved-to text in, deleted and moved-from text
    out); text and table cells only, no pictures. A table cell is its text, or {"v": text, "cs": n} when it spans
    n columns; a numbered list item says its number ("num": "1."). The page headers come first and the page footers
    last, each once; the footnotes and endnotes are under them all."""
    from docx.text.paragraph import Paragraph

    from controller_inbox.documents import docx_margins, docx_notes, mark_hidden, open_docx

    document = open_docx(data)
    hidden = mark_hidden(document)  # left out, as Word leaves it
    numbers = _Numbering(document)
    blocks: list[dict] = []
    top, bottom = docx_margins(document)
    for child in itertools.chain(top, _block_elements(document.element.body), bottom):
        if len(blocks) >= MAX_DOC_BLOCKS:
            blocks.append({"t": "p", "text": "[The rest of the document isn't shown here; it's in the file's text.]"})
            break
        if _tag(child) == "p":
            paragraph = Paragraph(child, document)
            text = _paragraph_text(child)
            if not text.strip():
                continue
            style = (paragraph.style.name if paragraph.style is not None else "") or ""
            level = re.match(r"(?i)heading (\d)", style)
            if style.lower() == "title":
                blocks.append({"t": "h1", "text": text})
            elif level:
                blocks.append({"t": f"h{min(4, int(level.group(1)) + 1)}", "text": text})
            elif "list" in style.lower() or child.find(".//{*}numPr") is not None:
                label = numbers.label(child, paragraph.style)
                blocks.append({"t": "li", "text": text, **({"num": label} if label else {})})
            else:
                runs = paragraph.runs
                bold = bool(runs) and all(run.bold for run in runs if run.text.strip())
                blocks.append({"t": "p", "text": text, **({"b": True} if bold else {})})
        else:
            grid = _table_rows(child)
            if grid:
                blocks.append({"t": "table", "rows": grid})
    for title, notes in docx_notes(document):
        for _number, note in notes:
            hidden(note)
        blocks.append({"t": "h4", "text": title})
        blocks += [{"t": "li", "text": text, "num": f"{number}."} for number, note in notes[:MAX_DOC_BLOCKS] if (text := _cell_text(note))]
    return blocks


def _tag(node) -> str:
    """The element's name without its namespace, or "" for a comment or processing instruction."""
    return node.tag.rsplit("}", 1)[-1] if isinstance(node.tag, str) else ""


def _children(parent, *names: str):
    """``parent``'s child elements called one of ``names``, looking through content controls (w:sdt) and custom
    XML, which wrap paragraphs, tables, rows and cells without changing what they read."""
    for child in parent.iterchildren():
        tag = _tag(child)
        if tag in names:
            yield child
        elif tag == "sdt":
            for content in child.iterchildren():
                if _tag(content) == "sdtContent":
                    yield from _children(content, *names)
        elif tag == "customXml":
            yield from _children(child, *names)


def _block_elements(parent):
    """The paragraphs and tables in a body or a table cell, in order."""
    return _children(parent, "p", "tbl")


def _val(node, path: str):
    """The w:val of the first element at ``path`` under ``node``, or None."""
    found = node.find(path) if node is not None else None
    if found is None:
        return None
    return next((v for k, v in found.attrib.items() if k.rsplit("}", 1)[-1] == "val"), None)


def _table_rows(tbl) -> list[list]:
    grid = []
    for tr in list(_children(tbl, "tr"))[:500]:
        cells: list = []
        before = _val(tr, "{*}trPr/{*}gridBefore")
        if before and before.isdecimal() and int(before) > 0:
            # The row starts further right than the others: an empty cell holds its place.
            cells.append({"v": "", "cs": int(before)} if int(before) > 1 else "")
        for tc in list(_children(tr, "tc"))[:40]:
            # A cell merged with the one above it is empty in Word's file; the text is in the top cell.
            merge = tc.find("{*}tcPr/{*}vMerge")
            text = "" if merge is not None and _val(tc, "{*}tcPr/{*}vMerge") in (None, "continue") else _cell_text(tc)
            span = _val(tc, "{*}tcPr/{*}gridSpan")
            span = int(span) if span and span.isdecimal() else 1
            cells.append({"v": text, "cs": span} if span > 1 else text)
        grid.append(cells)
    return grid


def _cell_text(tc) -> str:
    """A table cell's paragraphs, one a line, with a table inside it read row by row (its cells split by tabs)."""
    lines = []
    for block in _block_elements(tc):
        if _tag(block) == "p":
            lines.append(_paragraph_text(block))
        else:
            for row in _table_rows(block):
                lines.append("\t".join(cell if isinstance(cell, str) else cell["v"] for cell in row))
    return "\n".join(lines).strip()[:MAX_CELL]


# Parts of a paragraph that aren't read: deleted and moved-away text (tracked changes, accepted), the second copy
# of a text box Word saves for older readers (mc:Fallback), and paragraph and run properties (whose w:tab elements
# are tab stops, not tabs).
_UNREAD = {"del", "moveFrom", "Fallback", "pPr", "rPr"}


def _paragraph_text(p) -> str:
    """The paragraph as it reads with tracked changes accepted: inserted text in, deleted text out."""
    parts: list[str] = []

    def walk(node) -> None:
        for child in node.iterchildren():
            tag = _tag(child)
            if not tag or tag in _UNREAD:
                continue
            if tag == "t":
                if not (child.text or "").startswith("\ue000"):  # hidden (documents.mark_hidden)
                    parts.append(child.text or "")
            elif tag in ("tab", "ptab"):
                parts.append("\t")
            elif tag == "noBreakHyphen":
                parts.append("-")
            elif tag in ("br", "cr"):
                parts.append("\n")
            elif tag == "p":  # a paragraph of a text box, on a line of its own
                parts.append("\x00")
                walk(child)
                parts.append("\x00")
            else:
                walk(child)

    walk(p)
    text = "".join(parts)
    return re.sub(r"\s*\x00[\x00\s]*", "\n", text).strip("\n") if "\x00" in text else text


_ROMAN = ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i"))


def _count_text(n: int, kind: str) -> str:
    if kind in ("lowerLetter", "upperLetter"):
        text = chr(ord("a") + (n - 1) % 26) * ((n - 1) // 26 + 1)
        return text.upper() if kind == "upperLetter" else text
    if kind in ("lowerRoman", "upperRoman") and 0 < n < 4000:
        out = ""
        for value, letters in _ROMAN:
            while n >= value:
                out, n = out + letters, n - value
        return out.upper() if kind == "upperRoman" else out
    if kind == "decimalZero":
        return f"{n:02d}"
    return str(n)


class _Numbering:
    """The number Word shows before each numbered paragraph ("1.", "a)", "2.1"), worked out from the document's
    numbering definitions and counted in document order. Bullets and anything unreadable give no number."""

    def __init__(self, document) -> None:
        self.levels: dict[str, dict[int, tuple[str, str, int]]] = {}
        self.counts: dict[str, dict[int, int]] = {}
        try:
            numbering = document.part.numbering_part.element
        except Exception:  # noqa: BLE001 - a document without readable numbering shows bullets
            return
        abstract = {}
        for node in numbering.findall("{*}abstractNum"):
            key = next((v for k, v in node.attrib.items() if k.endswith("}abstractNumId")), None)
            abstract[key] = node
        for num in numbering.findall("{*}num"):
            num_id = next((v for k, v in num.attrib.items() if k.endswith("}numId")), None)
            definition = abstract.get(_val(num, "{*}abstractNumId"))
            if num_id is None or definition is None:
                continue
            levels = {}
            for lvl in definition.findall("{*}lvl"):
                ilvl = next((v for k, v in lvl.attrib.items() if k.endswith("}ilvl")), "0")
                start = _val(lvl, "{*}start")
                levels[int(ilvl) if ilvl.isdecimal() else 0] = (_val(lvl, "{*}numFmt") or "decimal", _val(lvl, "{*}lvlText") or "", int(start) if start and start.isdecimal() else 1)
            for override in num.findall("{*}lvlOverride"):
                ilvl = next((v for k, v in override.attrib.items() if k.endswith("}ilvl")), "0")
                start = _val(override, "{*}startOverride")
                if ilvl.isdecimal() and int(ilvl) in levels and start and start.isdecimal():
                    kind, text, _start = levels[int(ilvl)]
                    levels[int(ilvl)] = (kind, text, int(start))
            self.levels[num_id] = levels

    def label(self, p, style) -> str:
        num_pr = p.find("{*}pPr/{*}numPr")
        if num_pr is None and style is not None:
            num_pr = style.element.find("{*}pPr/{*}numPr")  # a list style ("List Number") numbers its paragraphs
        num_id = _val(num_pr, "{*}numId")
        ilvl = _val(num_pr, "{*}ilvl")
        ilvl = int(ilvl) if ilvl and ilvl.isdecimal() else 0
        levels = self.levels.get(num_id or "")
        if not levels or ilvl not in levels or levels[ilvl][0] in ("bullet", "none"):
            return ""
        counts = self.counts.setdefault(num_id, {})
        counts[ilvl] = counts.get(ilvl, levels[ilvl][2] - 1) + 1
        for deeper in [k for k in counts if k > ilvl]:
            del counts[deeper]  # a new item restarts the levels under it

        def number(match: re.Match) -> str:
            level = int(match.group(1)) - 1
            kind, _text, start = levels.get(level, ("decimal", "", 1))
            return _count_text(counts.get(level, start), kind)

        return re.sub(r"%([1-9])", number, levels[ilvl][1]).strip()


# PowerPoint ------------------------------------------------------------------------------------------


def pptx_slides(data: bytes) -> list[dict]:
    """Each slide's title, then its text boxes (top to bottom, left to right) as paragraphs and bullet points with
    their level, its tables, how many pictures and charts it has, and its speaker notes: {"n", "title", "blocks",
    "pictures", "notes", "hidden"}."""
    from pptx.util import Emu

    from controller_inbox.documents import open_pptx

    deck = open_pptx(data)
    slides = []
    for number, slide in enumerate(deck.slides, start=1):
        if number > MAX_SLIDES:
            break
        title_shape = slide.shapes.title
        title = _shape_text(title_shape).strip() if title_shape is not None else ""
        blocks: list[dict] = []
        pictures = 0
        for shape in sorted(_flat_shapes(slide.shapes), key=lambda sh: (int(sh.top or Emu(0)), int(sh.left or Emu(0)))):
            if title_shape is not None and shape.shape_id == title_shape.shape_id:
                continue
            if getattr(shape, "has_table", False) and shape.has_table:
                rows = [[cell.text.strip()[:MAX_CELL] for cell in row.cells] for row in shape.table.rows]
                if rows:
                    blocks.append({"t": "table", "rows": rows})
            elif getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                for paragraph in shape.text_frame.paragraphs:
                    text = paragraph.text.replace("\v", " ").strip()
                    if not text:
                        continue
                    level = int(paragraph.level or 0)
                    bulleted = level > 0 or len(shape.text_frame.paragraphs) > 1
                    blocks.append({"t": "li" if bulleted else "p", "text": text[:MAX_CELL], "level": level})
            elif shape.shape_type is not None and int(shape.shape_type) in (3, 13):  # chart, picture
                pictures += 1
            elif getattr(shape, "has_chart", False) and shape.has_chart:
                pictures += 1
        notes = ""
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            notes = slide.notes_slide.notes_text_frame.text.strip()[:MAX_CELL]
        hidden = slide._element.get("show") == "0"
        slides.append({"n": number, "title": title, "blocks": blocks, "pictures": pictures, "notes": notes, "hidden": hidden})
    return slides


def _flat_shapes(shapes):
    """The shapes on a slide, with those inside a group taken out of it."""
    for shape in shapes:
        if getattr(shape, "shape_type", None) is not None and int(shape.shape_type) == 6:  # a group
            yield from _flat_shapes(shape.shapes)
        else:
            yield shape


def _shape_text(shape) -> str:
    return shape.text_frame.text if getattr(shape, "has_text_frame", False) and shape.has_text_frame else ""


# Text, RTF, web pages, calendar files ----------------------------------------------------------------


def file_text(data: bytes, filename: str) -> str:
    """The file as text: a web page or RTF without its markup (never rendered), any other as written."""
    from controller_inbox.documents import decode_text
    from controller_inbox.extract import _rtf_text, html_to_text

    suffix = Path(filename or "").suffix.lower()
    if suffix == ".rtf":
        text = _rtf_text(data, accepted=True, hidden_words="left out")
    elif suffix in (".html", ".htm"):
        text = html_to_text(decode_text(data))
    else:
        text = decode_text(data)
    return _cut_text(text.replace("\r\n", "\n").replace("\x00", ""))


def _cut_text(text: str) -> str:
    if len(text) <= MAX_TEXT:
        return text
    return text[:MAX_TEXT].rsplit("\n", 1)[0] + "\n\n[The rest of the file isn't shown here. Open the original to see all of it.]"


_HIDDEN_STYLE = when_used(r"display\s*:\s*none|visibility\s*:\s*hidden|mso-hide\s*:\s*all|font-size\s*:\s*0(?![.\d]*[1-9])", re.I)
_SKIPPED_TAGS = {"script", "style", "title", "template", "noscript", "svg", "object", "iframe"}
_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
_BLOCK_TAGS = {"p", "div", "section", "article", "header", "footer", "blockquote", "pre", "address", "dd", "dt", "body"}


def html_blocks(html: str) -> list[dict]:
    """A web page as docx_blocks gives a Word document: its headings, paragraphs, list items and tables, as text
    only. Nothing of the markup is kept (no links, pictures or scripts), and what the page hides is left out."""
    from html.parser import HTMLParser

    blocks: list[dict] = []

    class Reader(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self.skip: list[str] = []  # the open tags whose content isn't shown
            self.words: list[str] = []
            self.kind = "p"
            self.tables: list[dict] = []  # open tables, innermost last: {"rows": [...], "cell": [...] or None}

        def flush(self) -> None:
            text = re.sub(r"\s+", " ", "".join(self.words)).strip()
            self.words = []
            if text and len(blocks) < MAX_DOC_BLOCKS:
                blocks.append({"t": self.kind, "text": text[:MAX_CELL * 2]})
            self.kind = "p"

        def handle_starttag(self, tag, attrs) -> None:
            if self.skip:
                if tag not in _VOID_TAGS:
                    self.skip.append(tag)
                return
            style = " ".join(value or "" for name, value in attrs if name == "style")
            if tag in _SKIPPED_TAGS or (tag not in _VOID_TAGS and _HIDDEN_STYLE.search(style)) or any(name == "hidden" for name, _v in attrs):
                if tag not in _VOID_TAGS:
                    self.skip.append(tag)
                return
            if self.tables:
                table = self.tables[-1]
                if tag == "tr":
                    self._table_words()
                    table["rows"].append([])
                elif tag in ("td", "th"):
                    if not table["rows"]:
                        table["rows"].append([])
                    span = next((value for name, value in attrs if name == "colspan"), "")
                    table["cell"] = {"words": [], "cs": int(span) if span and span.isdecimal() else 1}
                elif tag == "table":
                    self.tables.append({"rows": [], "cell": None})
                elif tag == "br" and table["cell"] is not None:
                    table["cell"]["words"].append(" ")
                elif table["cell"] is None and (tag == "br" or tag in _BLOCK_TAGS):
                    self._table_words()
                return
            if tag == "table":
                self.flush()
                self.tables.append({"rows": [], "cell": None})
            elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
                self.flush()
                self.kind = f"h{min(4, int(tag[1]) + 1)}"
            elif tag == "li":
                self.flush()
                self.kind = "li"
            elif tag == "br" or tag in _BLOCK_TAGS:
                self.flush()

        def handle_endtag(self, tag) -> None:
            if self.skip:
                if tag in self.skip:
                    while self.skip and self.skip.pop() != tag:
                        pass
                return
            if self.tables:
                table = self.tables[-1]
                if tag in ("td", "th") and table["cell"] is not None:
                    self._close_cell(table)
                elif tag == "caption" or (table["cell"] is None and tag in _BLOCK_TAGS):
                    self._table_words()
                elif tag == "table":
                    if table["cell"] is not None:
                        self._close_cell(table)
                    self._table_words()
                    self.tables.pop()
                    rows = [row for row in table["rows"] if any((c["v"] if isinstance(c, dict) else c) for c in row)]
                    if self.tables:
                        # A table inside a cell reads as that cell's text.
                        outer = self.tables[-1]
                        text = " · ".join(" ".join(c["v"] if isinstance(c, dict) else c for c in row) for row in rows)
                        if outer["cell"] is not None:
                            outer["cell"]["words"].append(f" {text} ")
                    elif rows and len(blocks) < MAX_DOC_BLOCKS:
                        blocks.append({"t": "table", "rows": rows[:MAX_ROWS]})
                return
            if tag in ("h1", "h2", "h3", "h4", "h5", "h6", "li") or tag in _BLOCK_TAGS:
                self.flush()

        def _table_words(self) -> None:
            """What a table says outside its cells (its caption) is a paragraph over it, as a browser shows it."""
            text = re.sub(r"\s+", " ", "".join(self.words)).strip()
            self.words = []
            if not text:
                return
            outer = next((table["cell"] for table in reversed(self.tables[:-1]) if table["cell"] is not None), None)
            if outer is not None:
                outer["words"].append(f" {text} ")
            elif len(blocks) < MAX_DOC_BLOCKS:
                blocks.append({"t": "p", "text": text[:MAX_CELL * 2]})

        def _close_cell(self, table) -> None:
            cell = table["cell"]
            text = re.sub(r"\s+", " ", "".join(cell["words"])).strip()[:MAX_CELL]
            table["rows"][-1].append({"v": text, "cs": cell["cs"]} if cell["cs"] > 1 else text)
            table["cell"] = None

        def handle_data(self, data) -> None:
            if self.skip:
                return
            if self.tables:
                cell = self.tables[-1]["cell"]
                if cell is not None:
                    cell["words"].append(data)
                    return
            self.words.append(data)

    reader = Reader()
    reader.feed(html[:MAX_TEXT * 4])
    reader.close()
    reader.skip.clear()  # a hidden part still open as the file ends: a closing tag is passed over inside it
    while reader.tables:
        reader.handle_endtag("table")
    reader.flush()
    return blocks


# A calendar line: its name, its parameters, and its value after the first colon that isn't in quotes, as a time zone
# called "(UTC-05:00) Eastern Time (US & Canada)" has one.
_ICS_LINE = when_used(r"\s*([\w-]+)((?:;[^:;\"]*(?:\"[^\"]*\"[^:;\"]*)*)*):(.*)")
_ICS_PARAM = when_used(r";([\w-]+)=((?:\"[^\"]*\"|[^;\"])*)")


def ics_blocks(text: str) -> list[dict]:
    """A calendar file as each event's summary, when it starts and ends, where, and who organizes it (the preview
    keeps the file as written under them). Nothing when it holds no event: then it is shown as written."""
    # A long line is folded onto the next ones, each starting with a space or tab.
    lines = re.sub(r"\r?\n[ \t]", "", text.replace("\r\n", "\n")).split("\n")
    events: list[dict[str, tuple[dict, str]]] = []
    current: dict | None = None
    inside = 0  # what is open inside the event: an alarm has a description of its own
    called_off = False  # the whole file cancels its events
    for line in lines:
        read = _ICS_LINE.match(line)
        if read is None:
            continue
        key, value = read.group(1).upper(), read.group(3)
        params = _ICS_PARAM.findall(read.group(2))
        if key == "BEGIN" and value.strip().upper() == "VEVENT":
            current, inside = {}, 0
        elif key == "END" and value.strip().upper() == "VEVENT":
            if current is not None:
                events.append(current)
            current = None
        elif key in ("BEGIN", "END") and current is not None:
            inside = max(0, inside + (1 if key == "BEGIN" else -1))
        elif key == "METHOD" and current is None:
            called_off = value.strip().upper() == "CANCEL"
        elif current is not None and not inside and key not in current:
            current[key] = ({name.upper(): said for name, said in params}, value.strip())
    blocks: list[dict] = []
    for event in events[:50]:
        title = _ics_text(event.get("SUMMARY", ({}, ""))[1]) or "Untitled event"
        blocks.append({"t": "h2", "text": title})
        if called_off or event.get("STATUS", ({}, ""))[1].upper() == "CANCELLED":
            blocks.append({"t": "p", "text": "Cancelled: this event isn't taking place.", "b": True})
        rows = []
        for key, label in (("DTSTART", "Starts"), ("DTEND", "Ends"), ("LOCATION", "Where"), ("ORGANIZER", "Organizer")):
            if key not in event:
                continue
            params, value = event[key]
            if key in ("DTSTART", "DTEND"):
                shown = _ics_when(value, params)
            elif key == "ORGANIZER":
                shown = " ".join(part for part in (_ics_text(params.get("CN", "").strip('"')), re.sub(r"(?i)^mailto:", "", value)) if part)
            else:
                shown = _ics_text(value)
            if shown:
                rows.append([label, shown])
        if rows:
            blocks.append({"t": "table", "rows": rows})
        description = _ics_text(event.get("DESCRIPTION", ({}, ""))[1])
        if description:
            blocks.append({"t": "p", "text": description[:MAX_CELL * 2]})
    return blocks


def _ics_text(value: str) -> str:
    return re.sub(r"\\([\\,;nN])", lambda m: "\n" if m.group(1) in "nN" else m.group(1), value or "").strip()


def _ics_when(value: str, params: dict) -> str:
    """"20261024T140000Z" as "Sat, Oct 24, 2026, 2:00 PM UTC"; a date alone ("20261024") as the day."""
    match = re.fullmatch(r"(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2})(\d{2})?(Z)?)?", value.strip())
    if not match:
        return value
    try:
        day = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return value
    shown = f"{day:%a}, {day:%b} {day.day}, {day.year}"
    if match.group(4) is None:
        return shown
    hour, minute = int(match.group(4)), int(match.group(5))
    clock = f"{(hour % 12) or 12}:{minute:02d} {'AM' if hour < 12 else 'PM'}"
    zone = "UTC" if match.group(7) else params.get("TZID", "").strip('"')
    return f"{shown}, {clock}" + (f" {zone}" if zone else "")


# Zip ------------------------------------------------------------------------------------------------


def zip_listing(data: bytes) -> dict:
    """What's in a zip: each file's name and size, folders left out. {"files": [...], "more": n} or a note when it
    can't be opened (damaged, or not a zip)."""
    import zipfile

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = [info for info in archive.infolist() if not info.is_dir()]
    except (zipfile.BadZipFile, OSError, ValueError):
        return {"files": [], "more": 0, "note": "This zip couldn't be opened. Download it to try it on this computer."}
    files = [{"name": info.filename[:300], "size": info.file_size, "encrypted": bool(info.flag_bits & 0x1)} for info in infos[:MAX_ZIP_ENTRIES]]
    return {"files": files, "more": max(0, len(infos) - MAX_ZIP_ENTRIES)}
