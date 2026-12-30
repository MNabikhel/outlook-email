"""Read attachments into text a small model can navigate, and let it go back for more.

Every document becomes plain text with section markers:

    [page 3]                      PDF pages
    [sheet "Budget" A1:F40]       workbook sheets, one line per row, cells named A5, B5 …
    [slide 2]                     PowerPoint slides
    [part 4]                      long text without natural sections

Rows keep their cell references, and a formula is shown next to its value
(``C7: 45,000 (=SUM(C2:C6))``), so the model can follow a workbook's logic.
``split_parts`` cuts that text back into sections, ``search_parts`` finds the
ones that match a question, and ``read_cells`` / ``trace_cell`` open the
original workbook for exact ranges and formula precedents.
"""

from __future__ import annotations

import csv
import io
import logging
import math
import re
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from controller_inbox import file_kinds, long_scans, ocr, pdf_layout, tables
from controller_inbox.patterns import when_used

# pypdf and pdfminer warn on the small defects many real PDFs have ("EOF marker not found") and
# still read them; with no logging set up, those warnings land in the user's terminal.
logging.getLogger("pypdf").setLevel(logging.ERROR)
logging.getLogger("pdfminer").setLevel(logging.ERROR)

# Raise when attachments read differently, so text stored by an older reader is read again.
READER_VERSION = "25"
MAX_TEXT = 400_000
MAX_PDF_PAGES = 300
MAX_SHEETS = 40
MAX_ROWS = 1_000
MAX_COLUMNS = 60
PART_SIZE = 1_800

SPREADSHEET_SUFFIXES = (".xlsx", ".xlsm", ".xltx", ".xltm")
WORD_SUFFIXES = (".docx", ".docm", ".dotx", ".dotm", ".doc", ".dot")
SLIDE_SUFFIXES = (".pptx", ".pptm", ".ppsx", ".ppsm", ".potx", ".potm")
# The line that starts each page, sheet, slide or part of a file's text ("[page 3]", "[sheet "AP" (A1:F40)]").
MARKER_RE = when_used(r"^\[(page \d+|sheet \"[^\"\n]*\"[^\]\n]*|slide \d+|part \d+)\]\s*$", re.M)
# A page's own marker, with its number.
PAGE_MARKER_RE = when_used(r"^\[page (\d+)\]\s*$", re.M)


@dataclass
class Part:
    label: str
    text: str


def extract_document(filename: str, content_type: str, data: bytes) -> str:
    """Structured text for one attachment, or '' when the file type has no text to read."""
    name = (filename or "").lower()
    ctype = (content_type or "").lower()
    if name.endswith(".pdf") or "pdf" in ctype:
        return cap(pdf_text(data))
    if file_kinds.protected(data):
        return file_kinds.PROTECTED
    named_other = name.endswith((*SPREADSHEET_SUFFIXES, ".xls", *SLIDE_SUFFIXES, ".csv", ".tsv"))
    if name.endswith(WORD_SUFFIXES) or (not named_other and ("wordprocessingml" in ctype or ctype == "application/msword")):
        return cap(_word_named_text(data, name))
    if name.endswith(SPREADSHEET_SUFFIXES) or "spreadsheetml" in ctype:
        return cap(xlsx_text(data))
    if name.endswith(".xls") or ctype == "application/vnd.ms-excel":
        return cap(_excel_named_text(data, filename or "table.csv"))
    if name.endswith(SLIDE_SUFFIXES) or "presentationml" in ctype:
        return cap(pptx_text(data))
    if name.endswith((".csv", ".tsv")) or ctype in {"text/csv", "application/csv", "text/tab-separated-values"}:
        return cap(csv_text(data, filename or "table.csv"))
    return ""


# The last line of a file's text that is longer than is kept.
STOPPED = "[CloseDesk stopped reading here: the file is very long.]"
# The line after a sheet's last row that says how many more it has.
_ROWS_LEFT = when_used(r"\[(\d+) more rows not shown(; ask for a range such as rows )?.*\]")
# Room kept in a sheet cut short for the lines that say what was left out.
_NOTES_ROOM = 250


def cap(text: str) -> str:
    """A file's text cut to ``MAX_TEXT`` characters, saying so where it stops. A workbook is cut sheet by sheet, so
    every sheet is there and one that is cut says how many of its rows are missing (``_cut_sheets``)."""
    if len(text) <= MAX_TEXT:
        return text
    text = _cut_sheets(text)
    if len(text) <= MAX_TEXT:
        return text
    text = _cut_pages(text)
    if len(text) <= MAX_TEXT:
        return text
    return text[: MAX_TEXT - len(STOPPED) - 1].rsplit("\n", 1)[0] + "\n" + STOPPED


# A page that asks for money: a total or an amount due with its figure.
_ASKS_FOR_MONEY = when_used(r"(?i)\b(?:total\s+due|(?:amount|balance)\s+(?:now\s+)?due|invoice\s+total|total\s+amount\s+due)\b[^\n\d]{0,30}\d")


def _cut_pages(text: str) -> str:
    """A very long PDF's first pages, and the later ones that ask for money: an invoice behind a long booklet is
    still read."""
    starts = [marker.start() for marker in PAGE_MARKER_RE.finditer(text)]
    if not starts:
        return text
    pages = [text[start:end].rstrip() for start, end in zip(starts, [*starts[1:], len(text)])]
    head = text[: starts[0]]
    room = MAX_TEXT - len(head) - len(STOPPED) - 2
    asking: list[int] = []
    spare = room // 2
    for index, page in enumerate(pages):
        if len(page) + 2 <= spare and _ASKS_FOR_MONEY.search(page):
            asking.append(index)
            spare -= len(page) + 2
    room -= sum(len(pages[index]) + 2 for index in asking)
    first = 0
    while first < len(pages) and len(pages[first]) + 2 <= room:
        room -= len(pages[first]) + 2
        first += 1
    later = [pages[index] for index in asking if index >= first]
    if not later:
        return text
    return head + "\n\n".join([*pages[:first], STOPPED, *later])


def _cut_sheets(text: str) -> str:
    """The first sheets whole, as many as fit, and at least the first rows of every other one."""
    starts = [marker.start() for marker in MARKER_RE.finditer(text) if marker.group(1).startswith("sheet")]
    if not starts:
        return text
    head = text[: starts[0]]
    sheets = [text[start:end] for start, end in zip(starts, [*starts[1:], len(text)])]
    room = MAX_TEXT - len(head)
    least = [min(len(sheet), max(0, room) // (4 * len(sheets))) for sheet in sheets]
    spare = room - sum(least)
    out = [head]
    for sheet, given in zip(sheets, least):
        more = max(0, min(len(sheet) - given, spare))
        spare -= more
        out.append(sheet if given + more >= len(sheet) else _cut_sheet(sheet, given + more))
    return "".join(out).strip()


def _cut_sheet(sheet: str, room: int) -> str:
    """One sheet's text cut after a row, to ``room`` characters, with how many rows of it were left out."""
    lines = sheet.rstrip().split("\n")
    notes: list[str] = []
    while len(lines) > 1 and lines[-1].startswith("["):
        notes.insert(0, lines.pop())
    size, kept = _NOTES_ROOM, 0
    while kept < len(lines) and (kept == 0 or size + len(lines[kept]) + 1 <= room):
        size += len(lines[kept]) + 1
        kept += 1
    dropped = [line for line in lines[kept:] if line and not line.startswith("[")]
    out = lines[:kept]
    while len(out) > 1 and out[-1] in {"", "[heading]"}:
        out.pop()
    ask = False
    left = len(dropped)
    for note in notes:
        if rows := _ROWS_LEFT.fullmatch(note):
            left += int(rows.group(1))
            ask = bool(rows.group(2))
    first = re.match(r"[A-Z]{1,3}(\d+)\b", dropped[0]) if ask and dropped else None
    where = f"; ask for a range such as rows {first.group(1)}–{int(first.group(1)) + 199}" if first else ""
    out.append(f"[{left} more rows not shown{where}.]")
    out += [note for note in notes if not _ROWS_LEFT.fullmatch(note)]
    return "\n".join(out) + "\n\n"


# PDF -----------------------------------------------------------------------------------------


def pdf_text(data: bytes) -> str:
    from pypdf import PdfReader

    from controller_inbox import vision  # here: it imports this module

    failure: Exception | None = None
    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as exc:
        # pypdf gives up on small defects (no "%%EOF" at the end) that pdfminer reads past.
        reader, failure = None, exc
    if reader is not None and reader.is_encrypted:
        try:
            if not reader.decrypt(""):
                return "[This PDF is password-protected, so CloseDesk can't read it.]"
        except Exception:
            return "[This PDF is password-protected, so CloseDesk can't read it.]"
    listed = None
    if reader is not None:
        try:
            total = len(reader.pages)
            listed = reader.pages[:MAX_PDF_PAGES]
        except Exception as exc:
            failure = exc
    # pdfminer unpacks a page's drawing instructions whole, with no limit (pypdf stops at its own). A file whose
    # pages unpack to far more than any page of text needs (a "PDF bomb") is read with pypdf alone.
    heavy = listed is not None and not _content_fits(listed)
    miner = None if heavy else _Miner.open(data)
    if listed is None:
        # pypdf can't read the file: pdfminer's pages alone, when it can.
        if miner is None or not miner.pages:
            raise failure or ValueError("not a readable PDF")
        total = len(miner.pages)
        pairs = [(None, mined) for mined in miner.pages]
    else:
        pairs = [(page, miner.page_for(page, index) if miner else None) for index, page in enumerate(listed)]
    if not total:
        return "[This PDF has no pages.]"
    pages = []
    words = 0
    scanned = []
    tried = 0
    waiting: list[int] = []  # the pictures left until the other mail is in (long_scans.py), and those not read at all
    left: list[int] = []
    previous: list[pdf_layout.Table] = []
    laid_pages: dict[int, str] = {}  # the pages read from their own text, by number
    scans: set[int] | None = None  # the pages that are scans with a few words typed on them, once asked for
    for number, (page, mined) in enumerate(pairs, start=1):
        layout = miner.layout(mined) if miner is not None and mined is not None else None
        text = ""
        if layout is not None:
            turn = pdf_layout.page_turn(layout)
            laid_out = pdf_layout.page_text(pdf_layout.glyphs_of(layout, turn), previous, pdf_layout.rules_of(layout, turn))
            text, previous = laid_out.text, laid_out.tables
            if text.strip():
                laid_pages[number] = text.strip()
        if not text.strip() and page is not None:
            text = _pdf_page(page)
        typed = text.strip()
        if page is not None and len(typed.split()) < vision.TYPED_WORDS and _has_images(page):
            if typed and scans is None:
                scans = set(vision.scanned_pages(data))
            if (not typed or number in scans) and (tried >= MAX_OCR_PAGES or long_scans.over(tried)):
                # Other mail is waiting, or it is far longer than a document to read whole: it says so.
                if ocr.engine_name():
                    later, mark = (left, long_scans.LEFT) if tried >= MAX_OCR_PAGES else (waiting, long_scans.NOT_YET)
                    later.append(number)
                    text = f"{mark}\n{typed}"
                    laid_pages.pop(number, None)
            elif not typed or number in scans:
                tried += 1
                read = _ocr_page(data, number, page)
                if read.strip() or (ocr.engine_name() and not typed):
                    scanned.append(number)
                if read.strip():
                    # The words typed on the scan (a scanning app's name, an envelope's ID) stay, once.
                    seen = _letters(read)
                    text = "\n".join([read.strip(), *(line for line in typed.splitlines() if _letters(line) not in seen)])
                    laid_pages.pop(number, None)
        if page is not None and (filled := _pdf_form_values(page)):
            # A filled form's values are its fields', not text on the page: read them too.
            text = (text.strip() + "\n\n" if text.strip() else "") + "Filled-in form fields:\n" + "\n".join(filled)
        words += len(text.split())
        pages.append(f"[page {number}]\n{text.strip() or '(no text on this page)'}")
    from controller_inbox import camelot_tables  # here: it imports vision, which imports this module

    if laid_pages and camelot_tables.available():
        # A second reading of the tables, where the page has figures: kept where it read more (camelot_tables.py).
        wanted = [
            number for number, body in laid_pages.items()
            if len(_FIGURES.findall(body)) >= camelot_tables.MIN_FIGURES or len(_LINE_ENDS_IN_NUMBER.findall(body)) >= camelot_tables.MIN_FIGURES
        ]
        found = camelot_tables.read(data, wanted) if wanted else {}
        for number, grids in found.items():
            if number in laid_pages:
                at = number - 1
                pages[at] = f"[page {number}]\n{camelot_tables.combine(laid_pages[number], grids)}"
    if total > MAX_PDF_PAGES:
        pages.append(f"[CloseDesk read the first {MAX_PDF_PAGES} of {total} pages.]")
    if heavy:
        pages.insert(0, _HEAVY_NOTE)
    elif waiting or left:
        pages[:0] = [*long_scans.notes(waiting, left), *([long_scans.read_with_ocr(scanned)] if scanned else [])]
    elif total and words < 5 * len(pairs):
        pages.insert(0, _SCANNED_NOTE if ocr.engine_name() else f"{_SCANNED_NOTE} [{ocr.missing_note(why_only=True)}]")
    elif scanned:
        pages.insert(0, long_scans.read_with_ocr(scanned))
    return "\n\n".join(pages)


# A figure on a page: an amount with a thousands comma or decimals, or a number of three digits or more.
_FIGURES = when_used(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d+|\d{3,}")
# A line ending in a number, as a table of contents' lines end in their page numbers.
_LINE_ENDS_IN_NUMBER = when_used(r"(?m)\b[A-Z]?-?\d{1,4}\s*$")


def _page_list(numbers: list[int], more: int = 0) -> str:
    more += max(0, len(numbers) - 8)
    return ", ".join(map(str, numbers[:8])) + (f" and {more} more" if more else "")


_SCANNED_NOTE = (
    "[This PDF looks scanned: its pages are pictures with little or no text layer. "
    "Text from it may be missing; open the file to read it.]"
)
MAX_OCR_PAGES = 40
# A page of dense text or a detailed drawing is a few MB of drawing instructions; this is far past any real file.
MAX_PDF_CONTENT = 100_000_000
_HEAVY_NOTE = (
    "[This PDF unpacks to far more than its pages need, as a damaged or malicious file does, so CloseDesk read "
    "only the text it could get safely. Open the file to check it.]"
)


def _content_fits(pages) -> bool:
    """Whether the pages' drawing instructions (their content streams, and the forms they draw) unpack to less
    than ``MAX_PDF_CONTENT`` in all, with none past pypdf's own limit for one stream."""
    from pypdf.errors import LimitReachedError

    total = 0
    for page in pages:
        try:
            resources = page.get("/Resources")
            xobjects = resources.get_object().get("/XObject") if resources is not None else None
            forms = [item.get_object() for item in (xobjects.get_object().values() if xobjects is not None else [])]
            contents = page.get("/Contents")
            contents = contents.get_object() if contents is not None else None
            streams = list(contents) if isinstance(contents, list) else [contents] if contents is not None else []
            streams += [form for form in forms if form.get("/Subtype") == "/Form"]
            for stream in streams:
                total += len(stream.get_object().get_data())
        except LimitReachedError:
            return False
        except Exception:
            continue
        if total > MAX_PDF_CONTENT:
            return False
    return True


class _Miner:
    """pdfminer's pages of a PDF, each read on request into its characters' positions.

    pdfminer is asked for the characters only: its layout analysis (grouping them into text
    boxes) takes many times longer, and ``pdf_layout`` does that work itself.

    Pages are matched to pypdf's by object number, not by position. pdfminer's walk of the page
    tree passes over a page whose dictionary lacks ``/Type /Page`` and visits a page listed twice
    only once; matched by position, every page after it would get the wrong page's text.
    """

    def __init__(self, document, pages: list) -> None:
        from pdfminer.converter import PDFPageAggregator
        from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager

        pdf_layout.know_euro_width()
        self.document = document
        self.pages = pages
        self.by_id = {page.pageid: page for page in pages}
        manager = PDFResourceManager()
        self.device = PDFPageAggregator(manager, laparams=None)
        self.interpreter = PDFPageInterpreter(manager, self.device)

    @classmethod
    def open(cls, data: bytes) -> _Miner | None:
        """None when pdfminer can't open the file at all."""
        try:
            from pdfminer.pdfdocument import PDFDocument
            from pdfminer.pdfpage import PDFPage
            from pdfminer.pdfparser import PDFParser

            # In a damaged file it looks for the end again and again: longer than anyone waits, in a large one.
            held = long_scans.Timed(data, long_scans.OPEN_SECONDS)
            document = PDFDocument(PDFParser(held))
        except Exception:
            return None
        pages: list = []
        try:
            for page in PDFPage.create_pages(document):
                pages.append(page)
                if len(pages) >= MAX_PDF_PAGES:
                    break
        except Exception:
            pass
        held.until = None
        return cls(document, pages)

    def page_for(self, page, index: int):
        """pdfminer's page for one of pypdf's (the same object), built from the page's own dictionary
        when pdfminer's walk passed it over; by position when pypdf has no object number for it."""
        objid = getattr(getattr(page, "indirect_reference", None), "idnum", None)
        if objid is None:
            return self.pages[index] if index < len(self.pages) else None
        if objid not in self.by_id:
            self.by_id[objid] = self._build(objid)
        return self.by_id[objid]

    def _build(self, objid: int):
        from pdfminer.pdfpage import PDFPage
        from pdfminer.pdftypes import dict_value, resolve1

        try:
            attrs = dict(dict_value(self.document.getobj(objid)))
            parent, steps = attrs.get("Parent"), 0
            # The fonts and the page size can be set on the page tree above the page.
            while parent is not None and steps < 32:
                node = dict_value(resolve1(parent))
                for key in PDFPage.INHERITABLE_ATTRS:
                    if key not in attrs and key in node:
                        attrs[key] = node[key]
                parent, steps = node.get("Parent"), steps + 1
            return PDFPage(self.document, objid, attrs)
        except Exception:
            return None

    def layout(self, page):
        """The page's characters and drawn lines (pdfminer's ``LTPage``), or None when it can't be read."""
        try:
            self.interpreter.process_page(page)
            return self.device.get_result()
        except Exception:
            return None


def _pdf_page(page) -> str:
    """pypdf's text for a page, for the files pdfminer can't lay out."""
    try:
        text = page.extract_text(extraction_mode="layout")
    except Exception:
        text = ""
    if not text.strip():
        try:
            return page.extract_text() or ""
        except Exception:
            return ""
    lines = []
    for line in text.splitlines():
        line = re.sub(r" {3,}", " | ", line.rstrip()).strip(" |")
        lines.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _pdf_form_values(page) -> list[str]:
    """The values filled in the page's form fields (its widgets), one "<field>: <value>" line each. A field's name is
    its tooltip when it has one ("Amount due"), else its name with "_" read as spaces. An empty, hidden or unticked
    field isn't listed."""
    try:
        annots = page.get("/Annots")
        annots = annots.get_object() if annots is not None else []
    except Exception:
        return []
    out: list[str] = []
    for ref in list(annots or [])[:500]:
        try:
            widget = ref.get_object()
            if widget.get("/Subtype") != "/Widget" or int(widget.get("/F", 0)) & 2:
                continue
            field, value, name = widget, None, None
            for _depth in range(8):  # a widget's value and name can be its parent field's
                if value is None and "/V" in field:
                    value = field["/V"]
                if name is None and ("/TU" in field or "/T" in field):
                    name = str(field.get("/TU") or field.get("/T"))
                if (value is not None and name is not None) or "/Parent" not in field:
                    break
                field = field["/Parent"].get_object()
            if value is None:
                continue
            value = value.get_object()
            if isinstance(value, list):
                value = ", ".join(str(item) for item in value)
            value = str(value).strip()
            if value.startswith("/"):  # a tick box or radio button: its state's name
                value = value[1:]
                if value in ("Off", ""):
                    continue
            if not value:
                continue
            label = re.sub(r"[_\s]+", " ", name or "Field").strip()
            out.append(f"{label[:1].upper()}{label[1:]}: {value}")
        except Exception:
            continue
    return out


def _has_images(page) -> bool:
    try:
        return len(page.images) > 0
    except Exception:
        return False


def _letters(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _ocr_page(data: bytes, number: int, page) -> str:
    """OCR a scanned page as a viewer shows it. A page that is one picture is read from that picture, turned upright
    when the page is: its own pixels read better than a drawing of them. Any other (a scan saved in strips) is drawn
    whole. Only when the page can't be drawn are its pictures read as they are stored."""
    from controller_inbox import vision

    if not ocr.engine_name():
        return ""
    turn = vision.picture_turn(data, number) if vision.can_render() else 0
    if turn != 0 and _pictures_fit(page):
        try:
            text = ocr.image_text(vision.render(data, "scan.pdf", number, reader=vision.OCR_VIEW) if turn is None else _turned(page.images[0].data, turn))
        except Exception:
            text = ""
        if text.strip():
            return text
    return _ocr_page_images(page)


def _turned(picture: bytes, turn: int) -> bytes:
    """The picture turned ``turn`` degrees counter-clockwise (90, 180 or 270)."""
    from PIL import Image

    with Image.open(io.BytesIO(picture)) as image:
        turned = image.transpose({90: Image.Transpose.ROTATE_90, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_270}[turn])
    out = io.BytesIO()
    turned.save(out, "PNG")
    return out.getvalue()


def _pictures_fit(page) -> bool:
    """Whether each of the page's pictures is one OCR would read (``ocr.MAX_PIXELS``), by the size it declares: a
    small file can declare a huge blank one, which would take gigabytes of memory to draw."""
    try:
        resources = page.get("/Resources")
        xobjects = resources.get_object().get("/XObject") if resources is not None else None
        for item in xobjects.get_object().values() if xobjects is not None else []:
            item = item.get_object()
            if int(item.get("/Width", 0)) * int(item.get("/Height", 0)) > ocr.MAX_PIXELS:
                return False
    except Exception:
        return False
    return True


def _ocr_page_images(page) -> str:
    """OCR a scanned page's pictures when an OCR engine is installed; otherwise nothing."""
    texts = []
    try:
        for image in page.images[:4]:
            texts.append(ocr.image_text(image.data))
    except Exception:
        return ""
    return "\n".join(t for t in texts if t)


# Office files are zips of XML parts ---------------------------------------------------------------


def _office_refusal(data: bytes, *, workbook: bool = False) -> str:
    """A note saying why an Office file is not opened, or "" when it can be.

    A Word, Excel or PowerPoint file is a zip of XML parts, and a few hundred KB can unpack to gigabytes (a "zip
    bomb"); Word and PowerPoint files are read into memory whole. As with zip attachments, a file whose parts
    unpack to more than ``MAX_UNZIPPED`` (a workbook, read row by row, four times that), or a large part packed
    tighter than ``MAX_ZIP_RATIO``, is not opened.
    """
    import zipfile

    from controller_inbox.extract import MAX_UNZIPPED, MAX_ZIP_RATIO

    try:
        parts = zipfile.ZipFile(io.BytesIO(data)).infolist()
    except Exception:
        return ""  # not a zip: the reader says what is wrong with it
    limit, large = (4 * MAX_UNZIPPED, 25_000_000) if workbook else (MAX_UNZIPPED, 1_000_000)
    unpacked = sum(part.file_size for part in parts if part.filename.lower().endswith((".xml", ".rels", ".vml")))
    tight = any(part.file_size > large and part.file_size > MAX_ZIP_RATIO * max(1, part.compress_size) for part in parts)
    if unpacked <= limit and not tight:
        return ""
    return (
        f"[CloseDesk didn't open this file: it unpacks to {max(unpacked, 1_000_000) // 1_000_000:,} MB or more, "
        "far more than a real document holds, as a damaged or malicious file does. Open it only if you trust the sender.]"
    )


# Word ----------------------------------------------------------------------------------------

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def word_file_kind(data: bytes) -> str:
    """What a file named as a Word document is, by its first bytes, as Word itself opens it: "docx", "rtf", "page" (a
    web page), "saved page" (one kept in a single file), "xml", "old" (Word 97-2003) or "text"; "" for anything else."""
    if data[:2] == b"PK":
        return "docx"
    if data.startswith(file_kinds.OLE):
        return "old"
    if data.lstrip()[:5] == b"{\\rtf":
        return "rtf"
    start = decode_text(data[:4096]).lstrip("\ufeff")
    if "<w:wordDocument" in start or "<pkg:package" in start:
        return "xml"
    if file_kinds.is_page(start):
        return "page"
    if file_kinds.saved_page(data):
        return "saved page"
    return "text" if start.strip() and all(char.isprintable() or char in "\r\n\t\f" for char in start) else ""


def _word_named_text(data: bytes, name: str) -> str:
    """A file called a Word document, by its name or its type, read as what it is. Many programs save RTF or a web page
    as .doc; a real Word 97-2003 document isn't read here, and its text says so."""
    from controller_inbox.extract import _rtf_text, html_to_text

    kind = word_file_kind(data)
    if kind == "rtf":
        return _rtf_text(data, hidden_words="marked")
    if kind == "page":
        return html_to_text(decode_text(data))
    if kind == "saved page":
        return html_to_text(file_kinds.saved_page(data))
    if kind == "xml":
        return file_kinds.word_xml_text(decode_text(data))
    if kind == "docx" or (not kind and name.endswith((".docx", ".docm", ".dotx", ".dotm"))):
        return docx_text(data)
    if kind == "text":
        return decode_text(data)
    return file_kinds.cant_read(".dot" if name.endswith(".dot") else ".doc")


def open_docx(data: bytes):
    """A Word document, or a template or a document with macros, which hold the same (no macro is run)."""
    from docx.opc.part import PartFactory
    from docx.package import Package
    from docx.parts.document import DocumentPart

    for kind in ("openxmlformats-officedocument.wordprocessingml.template", "ms-word.document.macroEnabled", "ms-word.template.macroEnabledTemplate"):
        PartFactory.part_type_for.setdefault(f"application/vnd.{kind}.main+xml", DocumentPart)
    part = Package.open(io.BytesIO(data)).main_document_part
    if not isinstance(part, DocumentPart):
        raise ValueError("not a Word document")
    return part.document


TRACKED = "[This draft has tracked changes: inserted text is shown, deletions are marked [deleted: …].]"


def docx_text(data: bytes) -> str:
    """Paragraphs and tables in reading order, with headings, tracked insertions, footnotes and comments."""
    if refused := _office_refusal(data):
        return refused
    document = open_docx(data)
    hidden = mark_hidden(document)
    top, bottom = docx_margins(document)
    lines = _docx_lines(top)
    lines += [""] if lines else []
    lines += _docx_lines(_docx_blocks(document.element.body))
    foot = _docx_lines(bottom)
    lines += ["", *foot] if foot else []
    for title, notes in docx_notes(document):
        for _number, note in notes:
            hidden(note)
        said = [" ".join(_docx_lines(_docx_blocks(note))).strip() for _number, note in notes]
        lines += ["", f"{title} in the document:"] + [f"- {text}" for text in said if text]
    comments = _docx_comments(document)
    if comments:
        lines += ["", "Comments in the document:"] + [f"- {item}" for item in comments]
    if any("[deleted:" in line for line in lines):
        lines.insert(0, TRACKED)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


# Put round the text of a run Word doesn't show, until its paragraph is put together.
_UNSEEN, _SEEN = "\ue000", "\ue001"
_UNSEEN_RE = when_used("\ue000([^\ue000\ue001]*)\ue001")
# How a .docx's text says that words are hidden in the document. As with a hidden sheet, they are no amount, day or
# number of it (``extract.on_show``), and are still checked for fraud.
HIDDEN_TEXT = "[hidden text: "
HIDDEN_TEXT_RE = when_used(r"\[hidden text: ([^\]\n]*)\]")


def _said_hidden(text: str) -> str:
    """``text`` with its hidden runs, which ``mark_hidden`` marked, said as ``[hidden text: …]``."""
    if _UNSEEN not in text:
        return text
    text = re.sub(f"{_SEEN}([ \t]*){_UNSEEN}", r"\1", text)  # runs side by side are one
    return _UNSEEN_RE.sub(lambda m: "\n".join(f"{HIDDEN_TEXT}{line.replace(']', ')')}]" if line.strip() else line for line in m[1].split("\n")), text)


def mark_hidden(document):
    """Mark the text of every run Word doesn't show (its "Hidden" mark, set on the run or by its style), in the body,
    headers and footers. Returns the function that does the same for another part, such as a footnote."""
    styles = {}
    defaults = False
    normal = {}
    try:
        root = document.styles.element
        for style in root.iterchildren(f"{_W}style"):
            styles[style.get(f"{_W}styleId")] = style
            if style.get(f"{_W}default") in ("1", "true", "on"):
                normal[style.get(f"{_W}type")] = style.get(f"{_W}styleId")
        defaults = bool(_vanish(root.find(f"{_W}docDefaults/{_W}rPrDefault/{_W}rPr")))
    except Exception:  # noqa: BLE001 - a file without its styles part
        pass

    def of_style(name) -> bool | None:
        seen = set()
        while name in styles and name not in seen:  # the nearest style that says so, up what each is based on
            seen.add(name)
            if (said := _vanish(styles[name].find(f"{_W}rPr"))) is not None:
                return said
            based = styles[name].find(f"{_W}basedOn")
            name = based.get(f"{_W}val") if based is not None else None
        return None

    def named(element, path: str, kind: str):
        found = element.find(path) if element is not None else None
        return found.get(f"{_W}val") if found is not None else normal.get(kind)

    def hides(run) -> bool:
        if (said := _vanish(run.find(f"{_W}rPr"))) is not None:
            return said
        paragraph = next(run.iterancestors(f"{_W}p"), None)
        table = next(run.iterancestors(f"{_W}tbl"), None)
        said = [
            of_style(named(run, f"{_W}rPr/{_W}rStyle", "character")),
            of_style(named(paragraph, f"{_W}pPr/{_W}pStyle", "paragraph")),
            of_style(named(table, f"{_W}tblPr/{_W}tblStyle", "table")) if table is not None else None,
        ]
        if all(one is None for one in said):
            return defaults
        return sum(one is True for one in said) % 2 == 1  # two styles that both hide show it again, as in Word

    def mark(element) -> None:
        for run in element.iter(f"{_W}r"):
            if hides(run):
                for text in run.iter(f"{_W}t"):  # a text box in a hidden run is hidden with it
                    if text.text and not text.text.startswith(_UNSEEN):
                        text.text = f"{_UNSEEN}{text.text}{_SEEN}"

    mark(document.element.body)
    for section in document.sections:
        for name in ("header", "footer", "first_page_header", "first_page_footer", "even_page_header", "even_page_footer"):
            part = getattr(section, name)
            if not part.is_linked_to_previous:
                mark(part._element)
    return mark


def _vanish(properties) -> bool | None:
    """What run properties say of hiding: True, False, or None when they don't say."""
    found = properties.find(f"{_W}vanish") if properties is not None else None
    return None if found is None else found.get(f"{_W}val", "true") not in ("0", "false", "off")


def _docx_lines(blocks) -> list[str]:
    """Paragraphs and tables of the body, or of a page header or footer, in order."""
    lines: list[str] = []
    for block in blocks:
        if block.tag == f"{_W}p":
            line = _docx_paragraph(block)
            if line:
                lines.append(line)
        elif block.tag == f"{_W}tbl":
            lines.extend(_docx_table(block))
            lines.append("")
    return lines


# A line of a page header or footer that is only the page's number: "Page 1 of 3", "- 2 -".
_PAGE_NUMBER = when_used(r"(?i)\W*(?:page\b\s*)?\d{0,4}\s*(?:(?:of|/)\s*\d{0,4})?\W*")


def docx_margins(document) -> tuple[list, list]:
    """The paragraphs and tables of the document's page headers, and of its footers, each once however many sections
    print it: an invoice's number, its due date and where to send the money are often only there. The page's number
    is left out."""
    kept: tuple[list, list] = ([], [])
    said: set[str] = set()
    try:
        other_even = document.settings.odd_and_even_pages_header_footer
    except Exception:  # noqa: BLE001 - a file without its settings part
        other_even = False
    for section in document.sections:
        kinds = ["first_page_{}"] if section.different_first_page_header_footer else []
        kinds += ["{}"] + (["even_page_{}"] if other_even else [])
        for kind in kinds:
            for place, name in enumerate(("header", "footer")):
                part = getattr(section, kind.format(name))
                if part.is_linked_to_previous:
                    continue
                for block in _docx_blocks(part._element):
                    text = " ".join("".join(t.text or "" for t in block.iter(f"{_W}t")).split())
                    if text and text not in said and not _PAGE_NUMBER.fullmatch(text):
                        said.add(text)
                        kept[place].append(block)
    return kept


def docx_notes(document) -> list[tuple[str, list[tuple[int, Any]]]]:
    """The document's footnotes, then its endnotes, each kind as [(its number, its element)] in the order the text calls
    them. The rules Word keeps among them (the line over the notes) are left out."""
    from docx.oxml import parse_xml

    found = []
    for title, kind in (("Footnotes", "footnote"), ("Endnotes", "endnote")):
        called = list(dict.fromkeys(mark.get(f"{_W}id") for mark in document.element.body.iter(f"{_W}{kind}Reference")))
        part = next((rel.target_part for rel in document.part.rels.values() if not rel.is_external and rel.reltype.endswith(f"/{kind}s")), None)
        if not called or part is None:
            continue
        try:
            held = {note.get(f"{_W}id"): note for note in parse_xml(part.blob).iter(f"{_W}{kind}")}
        except Exception:  # noqa: BLE001 - the rest of the document is still read
            found.append((title, [(1, parse_xml(f'<w:footnote xmlns:w="{_W[1:-1]}"><w:p><w:r><w:t>(they couldn\'t be read: open the file to see them)</w:t></w:r></w:p></w:footnote>'))]))
            continue
        notes = [(number, held[key]) for number, key in enumerate(called, start=1) if key in held]
        if notes:
            found.append((title, notes))
    return found


_DELETED = when_used(r"\[deleted: [^\]\n]*\]")


def without_deletions(text: str) -> str:
    """``text`` without what a Word draft's tracked changes deleted (``[deleted: …]``, as docx_text marks it). The
    note stays in the file's text for reading it, but a figure struck out is never a field: "Total due:
    [deleted: $12,500.00]$10,250.00" is due $10,250.00. Words hidden in the document are taken out too."""
    if HIDDEN_TEXT in text:
        text = HIDDEN_TEXT_RE.sub("", text)
    return _DELETED.sub("", text) if "[deleted: " in text else text


def _docx_blocks(parent):
    """Paragraphs and tables in order, including those inside content controls (``w:sdt``), which
    templates use for cover pages, form fields and amounts."""
    for child in parent.iterchildren():
        if child.tag == f"{_W}sdt":
            content = child.find(f"{_W}sdtContent")
            if content is not None:
                yield from _docx_blocks(content)
        elif child.tag == f"{_W}customXml":
            yield from _docx_blocks(child)
        else:
            yield child


_MC_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"


def _docx_runs(element, parts: list[str]) -> None:
    """The text under ``element``. A text box is stored twice (a drawing, then an older VML copy as the
    ``mc:Fallback``), so the copy is skipped; its paragraphs go on lines of their own. Text a tracked change
    moved is kept at its old place too (``w:moveFrom``, as plain ``w:t``); it is read where it went (``w:moveTo``)."""
    for node in element:
        if node.tag in (_MC_FALLBACK, f"{_W}pPr", f"{_W}moveFrom"):
            continue
        if node.tag == f"{_W}p":
            parts.append("\x00")
            _docx_runs(node, parts)
            parts.append("\x00")
        elif node.tag == f"{_W}t" and node.text:
            parts.append(node.text)
        elif node.tag == f"{_W}delText" and node.text:
            parts.append(f"[deleted: {node.text}]")
        elif node.tag in {f"{_W}tab", f"{_W}ptab"}:
            parts.append("\t")
        elif node.tag == f"{_W}noBreakHyphen":
            parts.append("-")
        elif node.tag in {f"{_W}br", f"{_W}cr"}:
            parts.append("\n")
        else:
            _docx_runs(node, parts)


def _docx_paragraph(element) -> str:
    parts: list[str] = []
    _docx_runs(element, parts)
    text = _said_hidden(re.sub(r"\s*\x00[\x00\s]*", "\n", "".join(parts)).strip())
    if not text:
        return ""
    style = element.find(f"{_W}pPr/{_W}pStyle")
    name = (style.get(f"{_W}val") if style is not None else "") or ""
    level = re.match(r"(?i)heading\s*(\d)", name) or re.match(r"(?i)^title$", name)
    if level:
        depth = int(level.group(1)) if level.groups() else 1
        return "#" * min(depth, 4) + " " + text
    if element.find(f"{_W}pPr/{_W}numPr") is not None or re.match(r"(?i)list", name):
        return "- " + text
    return text


def _docx_table(element) -> list[str]:
    """Rows through ``tables``: a cell spanning columns is one cell, a vertically merged cell repeats
    the value above it, and the header row is the one Word marks as repeating, or a bold first row."""
    grid: list[list[str | None]] = []
    marked = False
    bold: list[bool] = []
    for number, row in enumerate(row for row in _docx_blocks(element) if row.tag == f"{_W}tr"):
        if number == 0:
            marked = row.find(f"{_W}trPr/{_W}tblHeader") is not None
        # A row that starts further right (Word's "grid before") has no cells for the columns it skips.
        cells: list[str | None] = [""] * _docx_count(row.find(f"{_W}trPr/{_W}gridBefore"), 0)
        for cell in _docx_cells(row):
            text = " ".join(filter(None, (_docx_paragraph(p) for p in cell.iter(f"{_W}p") if _docx_own(p, cell)))).strip()
            properties = cell.find(f"{_W}tcPr")
            span = properties.find(f"{_W}gridSpan") if properties is not None else None
            merge = properties.find(f"{_W}vMerge") if properties is not None else None
            if merge is not None and merge.get(f"{_W}val", "continue") == "continue":
                above = grid[-1] if grid else []
                text = next((c for c in reversed(above[: len(cells) + 1]) if c is not None), "") if len(cells) < len(above) else ""
            cells.append(text)
            cells.extend([None] * (_docx_count(span, 1) - 1))
        grid.append(cells)
        if number == 0:
            runs = [r for r in row.iter(f"{_W}r") if "".join(t.text or "" for t in r.iter(f"{_W}t")).strip()]
            bold.append(bool(runs) and all(_docx_bold(r) for r in runs))
    header = tables.has_header(grid, marked=marked, bold_first=bool(bold and bold[0]))
    return tables.table_lines(_one_heading_row(grid) if header else grid, header=header)


def _one_heading_row(grid: list[list[str | None]]) -> list[list[str | None]]:
    """A Word or slide table whose headings take two rows ("Actual" and "Budget" over "Aug | Sep | Aug | Sep"), with
    the two joined into one ("Actual Aug", "Actual Sep"), as a workbook's are. Any other table is as it was."""
    if len(grid) < 3:
        return grid
    width = max(len(row) for row in grid[:2])
    # A heading merged down both rows ("Department") is repeated in the second: there it is no heading of its own.
    top, under = ([*row, *[None] * (width - len(row))] for row in grid[:2])
    rows = [SheetRow(number, {c: v for c, v in enumerate(row, start=1) if v}) for number, row in enumerate(grid[:8], start=1)]
    rows[1].cells = {c: v for c, v in enumerate(under, start=1) if v and v != top[c - 1]}
    if not rows[0].cells or _second_heading_row(rows, 0) is None:
        return grid
    labels = _two_row_labels(rows[0].cells, rows[1].cells)
    return [[labels.get(column, "") for column in range(1, width + 1)], *grid[2:]]


def _docx_count(element, default: int) -> int:
    """A column count such as ``w:gridSpan``: the default when it is missing or unreadable, and no more
    columns than a Word table can have."""
    value = (element.get(f"{_W}val") or "") if element is not None else ""
    return min(int(value), 63) if value.isdecimal() else default


def _docx_own(paragraph, cell) -> bool:
    """Whether a paragraph is the cell's own (or a nested table's), not one in a text box, which the
    paragraph holding the box already reads."""
    for parent in paragraph.iterancestors():
        if parent is cell:
            return True
        if parent.tag in (f"{_W}p", _MC_FALLBACK):
            return False
    return True


def _docx_cells(row):
    """A row's own cells, including those inside content controls, not those of a table nested in one."""
    return (child for child in _docx_blocks(row) if child.tag == f"{_W}tc")


def _docx_bold(run) -> bool:
    mark = run.find(f"{_W}rPr/{_W}b")
    return mark is not None and mark.get(f"{_W}val", "true") not in ("0", "false", "off")


def _docx_comments(document) -> list[str]:
    try:
        comments = list(document.comments)
    except Exception:
        return []
    out = []
    for comment in comments[:50]:
        text = " ".join(p.text for p in comment.paragraphs).strip()
        if text:
            who = (getattr(comment, "author", "") or "").strip()
            out.append(f"{who}: {text}" if who else text)
    return out


# Workbooks -----------------------------------------------------------------------------------


def xlsx_text(data: bytes) -> str:
    from openpyxl import load_workbook

    if refused := _office_refusal(data, workbook=True):
        return refused
    values = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    formulas = load_workbook(io.BytesIO(data), read_only=True, data_only=False)
    lines: list[str] = []
    try:
        names = _defined_names(formulas)
        sheets = formulas.worksheets
        if len(sheets) > MAX_SHEETS:
            lines.append(f"[The workbook has {len(sheets)} sheets; CloseDesk read the first {MAX_SHEETS}.]")
        summary = ", ".join(f'"{ws.title}"' + (" (hidden)" if ws.sheet_state != "visible" else "") for ws in sheets)
        lines.append(f"Workbook with {len(sheets)} sheet{'s' if len(sheets) != 1 else ''}: {summary}")
        if names:
            lines.append("Named ranges: " + "; ".join(f"{k} = {v}" for k, v in names[:30]))
        read = [_read_sheet(ws, values[ws.title], formulas.epoch) for ws in sheets[:MAX_SHEETS]]
        # One formula with a result of its own, on any sheet, says the results in the file are Excel's.
        worked_out = any(sheet.worked_out for sheet in read)
        for sheet in read:
            lines.append("")
            lines.extend(_sheet_lines(sheet, worked_out=worked_out))
    finally:
        values.close()
        formulas.close()
    return "\n".join(lines).strip()


def _defined_names(book) -> list[tuple[str, str]]:
    try:
        return [(name, str(item.attr_text)) for name, item in book.defined_names.items()]
    except Exception:
        return []


# How many of a sheet's first rows are looked at for its headings: a report can have many lines of notes over them.
_HEADER_SEARCH = 50
# How far under a two-cell title the wider heading row it stands over is looked for.
_TITLE_SEARCH = 10
# Headings of a column of numbers that name something rather than count it: an invoice or account number, a year.
_ID_COLUMN = when_used(
    r"(?i)(?:\b(?:no|nos|nbr|num|number|id|code|ref|reference|acct|account|gl|year|fy|period|dept|department|store|"
    r"branch|site|entity|cost cent(?:er|re)|cc|po|check|cheque|invoice|zip|postal code)\.?|#)\s*$"
)
_GROUPED_WHOLE = when_used(r"\d{1,3}(?:,\d{3})+")


def _label(heading) -> str:
    """A heading as it is written before each cell ("C5 (Budget - FY26): 120,000"): a "|" or ": " in it would read
    as the end of the cell or of its name."""
    return str(heading).replace("|", "/").replace(": ", " - ")


@dataclass
class SheetRow:
    number: int
    cells: dict[int, str]
    bold: bool = False
    # Hidden in the sheet, by a filter or by hand.
    hidden: bool = False
    # The cells that would read otherwise as headings (``_as_heading``): "2025" for a year written "2,025".
    periods: dict[int, str] = field(default_factory=dict)
    # Cells that hold a plain whole number that could be a day as Excel counts them, with that day.
    days: dict[int, date] = field(default_factory=dict)


# What names a day. "Due" alone doesn't: under it can stand the amount due.
_DAY_HEADING = when_used(
    r"(?i)(?:(?:invoice|inv\.?|bill(?:ing)?|issued?|statement|order|ship(?:ping|ped)?|service|posting)[ \t]+)?date|"
    r"(?:payment[ \t]+|net[ \t]+)?due[ \t]+date|date[ \t]+due|(?:pay(?:able)?|due)[ \t]+(?:by|on)"
)
_FIRST_YEAR, _LAST_YEAR = 2015, 2040


def _as_day(value, number_format, epoch) -> date | None:
    """The day an unformatted whole number is in Excel's count (46374), within the years a bill could name."""
    from openpyxl.utils.datetime import from_excel

    if not _is_figure(value) or number_format not in (None, "General", "0") or not 30000 < value < 60000 or value != int(value):
        return None
    day = from_excel(int(value), epoch)
    return day.date() if _FIRST_YEAR <= day.year <= _LAST_YEAR else None


def _write_days(rows: list[SheetRow]) -> None:
    """Write as a day each such number that stands beside or under a label saying it is one. The label beside it
    decides; only a cell with no words beside it takes the heading over its column."""

    def names_day(text: str) -> bool:
        return _DAY_HEADING.fullmatch(text.strip().rstrip(" :")) is not None

    # Each column's heading so far: the last words in it, forgotten at a blank row.
    over: dict[int, str] = {}
    last = 0
    for row in rows:
        if row.number > last + 1:
            over = {}
        last = row.number
        for column, day in row.days.items():
            beside = row.cells.get(column - 1, "") if column - 1 not in row.days else ""
            worded = any(c.isalpha() for c in beside)
            if names_day(beside) or ((not worded or column - 1 not in over) and names_day(over.get(column, ""))):
                row.cells[column] = day.isoformat()
                row.periods.pop(column, None)
        for column, value in row.cells.items():
            if column not in row.days and any(c.isalpha() for c in value):
                over[column] = value


# What ends a row that is hidden in the sheet.
HIDDEN_ROW = "(hidden row)"


def _headed(row: SheetRow) -> dict[int, str]:
    """The row's cells read as headings: a year typed as a number is the year ("2025", not the amount "2,025"), and
    a month or year a formula works out is itself, without the formula. Figures that only look like years, far apart
    ("2,000 | 2,050"), stay figures."""
    if not row.periods:
        return row.cells
    years = sorted({int(year) for year in row.periods.values() if year.isdecimal()})
    if any(later - year > 5 for year, later in zip(years, years[1:])):
        return row.cells
    return {**row.cells, **row.periods}


def sheet_row_lines(rows: list[SheetRow], *, first_names_columns: bool = False, headed: bool = False) -> list[str]:
    """``A5: value | C5: value`` for each row. Under a header row each cell also names its column,
    ``C5 (Department): Finance``, and a blank between filled cells is written ``C5 (Department): not listed``,
    so a row about one person or account reads on its own. ``first_names_columns``: a CSV, whose first row
    is its header whenever it holds distinct labels, even over columns of names only. ``headed``: one of the lists
    side by side, whose first row is known to be its header."""
    from openpyxl.utils import get_column_letter

    if not headed and (beside := _lists_beside(rows)) is not None:
        top, lists = beside
        out = sheet_row_lines(rows[:top])
        for title, list_rows in lists:
            out += ["[heading]", *([title] if title else []), "", *sheet_row_lines(list_rows, headed=True)]
        return out
    header = 0 if headed else _sheet_header(rows, first_names_columns=first_names_columns)
    # Each table's heading rows, by the index of its first: (the index of its last, its labels). Tables stacked on one
    # sheet (an aging per entity, open invoices over credits) each have their own.
    heads: dict[int, tuple[int, dict[int, str]]] = {}
    if header is not None:
        heads[header] = _headings(rows, header)
        top, (last, labels) = header, heads[header]
        index = last + 1
        while index < len(rows):
            # The same heading rows again (both of a two-row heading) start another table with the same columns.
            same = all(index + step < len(rows) and rows[index + step].cells == rows[top + step].cells for step in range(last - top + 1))
            if same:
                heads[index] = (index + last - top, labels)
                index += last - top + 1
                continue
            # After a blank row, other headings over rows of their own (a one-cell title above them or not) start
            # another table with other columns: the credits under the open invoices.
            start = index + 1 if _title_row(rows[index]) and index + 1 < len(rows) else index
            gap = rows[index].number > rows[index - 1].number + 1
            if gap and len(rows[start].cells) >= 2 and _heads_at(rows, start):
                own = _headings(rows, start)
                if set(own[1].values()) != set(labels.values()):
                    heads[start] = own
                    top, (last, labels) = start, own
                    index = last + 1
                    continue
            index += 1
    heading_rows = {row for first, (last, _labels) in heads.items() for row in range(first, last + 1)}
    stacked = len(heads) > 1
    # The title just above each table's heading rows ("Canada entity (CAD)", "Entity: | CA02 (CAD)") is its title,
    # not one of the rows of the table before it.
    titles = {first - 1 for first in heads if first > 0 and first - 1 not in heading_rows and _title_row(rows[first - 1])}
    out = []
    labels: dict[int, str] = {}
    end = len(rows)
    for index, row in enumerate(rows):
        if index in heads:
            end, labels = heads[index]
        named = index > end and index not in heading_rows and index not in titles
        columns = sorted(row.cells)
        if named and len(columns) >= 2:
            columns = sorted(set(columns) | {c for c in labels if columns[0] < c < columns[-1]})
        cells = []
        written = row.cells
        if index in heading_rows and (as_labels := _headed(row)) is not row.cells:
            written = {c: as_labels[c] if as_labels[c] == v else as_labels[c] + _formula_of(v) for c, v in row.cells.items()}
        for column in columns:
            ref = f"{get_column_letter(column)}{row.number}"
            label = f" ({labels[column]})" if named and column in labels else ""
            value = (written.get(column) or tables.BLANK).replace(" | ", " / ")
            if label and _ID_COLUMN.search(labels[column]) and _GROUPED_WHOLE.fullmatch(value):
                # A number typed into an invoice-number, account or year column reads as Excel shows it (100235,
                # 2026), not as an amount (100,235), so it matches the number on the invoice.
                value = value.replace(",", "")
            cells.append(f"{ref}{label}: {value}")
        line = " | ".join(cells + [HIDDEN_ROW] if row.hidden else cells)
        # Each stacked table's title is a heading over its rows, so its rows are a table of their own, told apart
        # by the title ("Canada entity (CAD)"), not added to the table above.
        out.extend(["[heading]", line, ""] if stacked and index in titles else [line])
    return out


def _formula_of(cell: str) -> str:
    """The formula written after a cell's value (" (=B1+1)"), or ""."""
    at = cell.find(" (=")
    return cell[at:] if at >= 0 else ""


def _lists_beside(rows: list[SheetRow]) -> tuple[int, list[tuple[str, list[SheetRow]]]] | None:
    """Two or more lists side by side with an empty column between them ("Deposits in transit" beside "Outstanding
    checks"): the index of the row they start at, and each one's title and rows. They are lists of their own when
    each starts with a name, a date or a number that names its row, and they have a heading in common ("Amount")
    or a title each; the two halves of one table ("Account | Actual | Budget", a gap, "Actual | Budget") are not."""
    from openpyxl.utils import get_column_letter

    for index, row in enumerate(rows[:_HEADER_SEARCH]):
        columns = sorted(row.cells)
        if len(columns) < 4:
            continue
        starts = [0] + [at for at in range(1, len(columns)) if columns[at] > columns[at - 1] + 1]
        spans = [(columns[first], columns[after - 1]) for first, after in zip(starts, [*starts[1:], len(columns)])]
        if len(spans) < 2 or any(first == last for first, last in spans) or index + 1 >= len(rows):
            continue
        between = [column for (_first, last), (following, _last) in zip(spans, spans[1:]) for column in range(last + 1, following)]
        if any(column in later.cells for later in rows[index + 1 :] for column in between):
            continue
        # Cells past a list's last heading (a note) go with it.
        widest = max(max(later.cells) for later in rows[index:])
        ends = [following - 1 for (following, _last) in spans[1:]] + [widest]
        lists = [_columns_of(rows[index:], first, end) for (first, _last), end in zip(spans, ends)]
        if not all(_heads_a_list(part) and _names_rows(part) for part in lists):
            continue
        titles = _titles_over(rows[index - 1], spans) if index else []
        labels = [set(part[0].cells.values()) for part in lists]
        if not titles and not any(one & other for at, one in enumerate(labels) for other in labels[at + 1 :]):
            continue
        written = [f"{get_column_letter(column)}{rows[index - 1].number}: {title}" for column, title in titles]
        return index - bool(titles), list(zip(written or [""] * len(lists), lists))
    return None


def _columns_of(rows: list[SheetRow], first: int, last: int) -> list[SheetRow]:
    """The rows' cells from column ``first`` to ``last``, without the rows that have none there."""
    part = [
        replace(row, cells={c: v for c, v in row.cells.items() if first <= c <= last}, periods={c: v for c, v in row.periods.items() if first <= c <= last})
        for row in rows
    ]
    return [row for row in part if row.cells]


def _heads_a_list(rows: list[SheetRow]) -> bool:
    """Whether the first row is headings ("Check #", "Amount") over a list that has a column of figures or dates."""
    labels = list(rows[0].cells.values())
    if len(rows) < 2 or len(set(labels)) < len(labels) or any(tables.is_value(label) or label.endswith(":") or " (=" in label for label in labels):
        return False
    for column in rows[0].cells:
        below = [tables.without_formula(row.cells[column]) for row in rows[1:] if column in row.cells]
        if below and sum(map(tables.is_value, below)) >= 0.6 * len(below):
            return True
    return False


def _names_rows(rows: list[SheetRow]) -> bool:
    """Whether the first column under the headings names its rows (a vendor, a date, a check number) rather than
    counting something."""
    column = min(rows[0].cells)
    if _ID_COLUMN.search(rows[0].cells[column]):
        return True
    below = [row.cells[column] for row in rows[1:] if column in row.cells]
    return bool(below) and sum(tables.is_amount(cell) for cell in below) < 0.5 * len(below)


def _titles_over(row: SheetRow, spans: list[tuple[int, int]]) -> list[tuple[int, str]]:
    """The title over each of the lists side by side, when the row above their headings has one for each."""
    titles = sorted(row.cells.items())
    if len(titles) == len(spans) and all(first <= column <= last for (column, _title), (first, last) in zip(titles, spans)):
        return titles
    return []


def _headings(rows: list[SheetRow], header: int) -> tuple[int, dict[int, str]]:
    """The heading rows starting at ``header``: the index of the last (a second row under "Actual" merged over Jul,
    Aug, Sep), and each column's label."""
    labels = {c: _label(v) for c, v in _headed(rows[header]).items()}
    second = _second_heading_row(rows, header)
    if second is None:
        return header, labels
    return second, _two_row_labels(labels, _headed(rows[second]))


def _title_row(row: SheetRow) -> bool:
    """A table's title over its headings: one cell ("Credits"), or a label and its value ("Entity: | CA02 (CAD)")."""
    values = [str(value) for _column, value in sorted(row.cells.items())]
    return len(values) == 1 or (len(values) == 2 and values[0].rstrip().endswith(":"))


def _second_heading_row(rows: list[SheetRow], header: int | None) -> int | None:
    """The row under the header row that finishes its headings: "Actual" merged over three columns, with "Jul",
    "Aug", "Sep" under it. It holds labels only, and only under a label of the row above or in the empty cells to
    a label's right (the columns the label is merged over)."""
    if header is None or header + 1 >= len(rows):
        return None
    top, under = _headed(rows[header]), rows[header + 1]
    if under.number != rows[header].number + 1 or len(under.cells) < 2 or not top:
        return None
    values = {column: str(value) for column, value in _headed(under).items()}
    if any(tables.is_value(value) and not _MONTH_HEADING.fullmatch(value) for value in values.values()):
        return None
    if len(set(values.values())) != len(values):
        # "Aug | Sep | Aug | Sep" under "Actual" and "Budget": the headings over them tell them apart.
        named = _two_row_labels({c: _label(v) for c, v in top.items()}, values)
        if len({named[column] for column in values}) != len(values):
            return None
    # Its own columns sit under a heading merged across them ("Actual" over Jul, Aug, Sep). Told from a list's first
    # row with a note past the last heading ("Called twice"): a heading row leaves a heading merged down empty under
    # it ("Department", "Q3"), or has its own cells between two headings; that row fills every heading's column.
    spanned = [column for column in under.cells if column not in top]
    # Columns left of every heading above ("Account", "Description" beside "Q3 2026" merged over the months) name
    # themselves, when the row above heads later columns of this one.
    lead = [column for column in spanned if column < min(top)]
    if not spanned or (lead and len(lead) == len(spanned)):
        return None
    merged_down = any(column not in under.cells for column in top)
    between = any(any(c > column for c in top) for column in spanned)
    if not merged_down and not between:
        return None
    if not merged_down and _shaped_like(under, rows[header + 2 : header + 7]):
        # A list's first row filling a column left without a heading ("Acme | Jane Roe | Primary | Active" under
        # "Vendor | Contact | | Status"): the rows under it are text in the same columns, as a row of the list is.
        return None
    return header + 1


def _shaped_like(under: SheetRow, later: list[SheetRow]) -> bool:
    """Whether one of the rows after ``under`` fills every one of its columns with text, as a row of a list does;
    under a second heading row there are figures ("Jul", "Aug" over amounts)."""
    columns = set(under.cells)
    return any(
        columns <= set(row.cells) and not any(tables.is_value(str(row.cells[column])) for column in columns)
        for row in later
    )


_MONTH_HEADING = when_used(r"(?i)(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?(\s*[-' ]?\s*\d{2,4})?|q[1-4](\s*\d{2,4})?|(19|20)\d\d")


def _two_row_labels(top: dict[int, str], under: dict[int, object]) -> dict[int, str]:
    """Each column's heading from both rows: the label over it (or the nearest one to its left, merged across)
    and its own ("Actual Jul"). A column with nothing under its label keeps the label alone ("Q3", "Budget")."""
    labels = dict(top)
    for column in sorted(under):
        own = _label(under[column])
        left = [c for c in top if c <= column]
        if not left:
            # Left of every heading above: its own label alone ("Account" beside "Q3 2026").
            labels[column] = own
            continue
        over = top.get(column) or top[max(left)]
        labels[column] = f"{over} {own}" if over != own else own
    return labels


def _sheet_header(rows: list[SheetRow], *, first_names_columns: bool = False) -> int | None:
    """The index of the row naming the columns: one of the first rows, with two or more distinct labels,
    bold over rows that aren't, or over a column of figures. A title of two cells over wider rows (the company
    in A1, "As of 10/31/2026" in D1) is not the header when a row of more labels under it is."""

    def heads(index: int) -> bool:
        return _heads_at(rows, index, marked=first_names_columns and index == 0 and rows[index].number == 1)

    for index, row in enumerate(rows[:_HEADER_SEARCH]):
        if len(row.cells) < 2 or not heads(index):
            continue
        if len(row.cells) == 2:
            wider = next(
                (later for later in range(index + 1, min(len(rows), index + _TITLE_SEARCH)) if len(rows[later].cells) >= 3 and heads(later)),
                None,
            )
            if wider is not None:
                # "September" and "Year to date" over "Actual | Budget | Actual | Budget" tell them apart: they are
                # headings too, not a title.
                labels = list(rows[wider].cells.values())
                return index if len(set(labels)) < len(labels) and _second_heading_row(rows, index) == wider else wider
        return index
    return None


def _heads_at(rows: list[SheetRow], index: int, *, marked: bool = False) -> bool:
    """Whether the row at ``index`` names the columns of the rows under it (``tables.has_header``)."""
    row = rows[index]
    below = rows[index + 1 : index + 31]
    columns = range(min(row.cells), max(max(r.cells) for r in [row, *below]) + 1)
    grid = [[cells.get(c, "") for c in columns] for cells in [_headed(row), *(r.cells for r in below)]]
    bold = row.bold and not all(r.bold for r in below)
    if tables.has_header(grid, bold_first=bold, marked=marked):
        return True
    # A statement's months or years with nothing over its accounts' names: the corner is blank.
    names = min((min(r.cells) for r in below), default=columns[0])
    if names >= columns[0]:
        return False
    corner = [[cells.get(names, "")] + [cells.get(c, "") for c in columns] for cells in [_headed(row), *(r.cells for r in below)]]
    return tables.has_header(corner)


@dataclass
class _SheetRead:
    """A sheet's rows as read, and what is said of them when they are written out."""

    title: str
    extent: str
    hidden: bool
    rows: list[SheetRow]
    more: int
    widest: int
    formulas: int
    # Whether the sheet has figures typed into it, and a formula with a result other than 0 or none.
    figures: bool
    worked_out: bool
    # The formulas whose saved result is a 0 that nothing bears out: their row's cells, the column and the formula.
    zeros: list[tuple[dict[int, str], int, str]]


def _read_sheet(formula_sheet, value_sheet, epoch) -> _SheetRead:
    from openpyxl.utils import get_column_letter, range_boundaries

    try:
        declared = formula_sheet.calculate_dimension()
    except Exception:
        declared = ""
    # Writers other than Excel often store too small a size (<dimension ref="A1"/>), and read-only mode
    # stops there; forget it, so every row in the file is read.
    formula_sheet.reset_dimensions()
    value_sheet.reset_dimensions()
    merged, hidden_rows = _sheet_marks(formula_sheet)
    rows: list[SheetRow] = []
    more = 0
    formula_count = 0
    zeros: list[tuple[dict[int, str], int, str]] = []
    figures = worked_out = False
    first_col = first_row = last_col = last_row = 0
    for index, (frow, vrow) in enumerate(zip(formula_sheet.iter_rows(max_col=MAX_COLUMNS), value_sheet.iter_rows(max_col=MAX_COLUMNS))):
        cells: dict[int, str] = {}
        periods: dict[int, str] = {}
        days: dict[int, date] = {}
        bold = len(rows) < _HEADER_SEARCH
        for column, cell in enumerate(frow):
            raw = getattr(cell, "value", None)
            result = vrow[column] if column < len(vrow) else None
            value = getattr(result, "value", None)
            if raw is None and value is None:
                continue
            first_col, last_col = min(first_col or column + 1, column + 1), max(last_col, column + 1)
            first_row, last_row = (first_row or index + 1), index + 1
            number_format = getattr(cell, "number_format", None)
            formula = _formula(raw)
            if formula:
                formula_count += 1
                # A formula that gave an empty text (=IF(B9="","",B9*C9)) shows an empty cell; one with no result
                # saved shows as itself.
                empty = value is None and getattr(result, "data_type", "") == "str"
                shown = "" if empty else f"{_formatted(value, number_format)} ({formula})" if value is not None else formula
                if empty or (value is not None and not _is_zero(value)):
                    worked_out = True
                elif value is not None and not _borne_out(formula, index + 1, vrow):
                    zeros.append((cells, column + 1, formula))
            else:
                value = value if value is not None else raw
                shown = _formatted(value, number_format)
                figures = figures or (_is_figure(value) and value != 0)
                if day := _as_day(value, number_format, epoch):
                    days[column + 1] = day
            if shown:
                cells[column + 1] = shown
                bold = bold and bool(getattr(getattr(cell, "font", None), "b", False))
                if period := _as_heading(value, shown, number_format):
                    periods[column + 1] = period
        if not cells:
            continue
        if len(rows) >= MAX_ROWS:
            more += 1
            continue
        number = next((cell.row for cell in frow if getattr(cell, "row", None)), index + 1)
        rows.append(SheetRow(number, cells, bold, number in hidden_rows, periods, days))
    _write_days(rows)
    _fill_merged_down(rows, merged)
    try:
        min_col, min_row, max_col, max_row = range_boundaries(declared)
        fits = min_col <= first_col and min_row <= first_row and last_col <= max_col and last_row <= max_row
        widest = max_col or 0
    except (ValueError, TypeError):
        fits, widest = False, 0
    extent = declared or "A1:A1"
    if last_row and not fits:
        extent = f"{get_column_letter(first_col)}{first_row}:{get_column_letter(last_col)}{last_row}"
    return _SheetRead(
        formula_sheet.title, extent, formula_sheet.sheet_state != "visible", rows, more, widest, formula_count, figures, worked_out, zeros
    )


def _is_figure(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_zero(value) -> bool:
    return _is_figure(value) and value == 0


_DIFFERENCE = when_used(r"=\+?\$?([A-Z]{1,3})\$?(\d+)-\$?([A-Z]{1,3})\$?(\d+)")


def _borne_out(formula: str, row: int, values) -> bool:
    """Whether a 0 is what its formula gives: the difference of two cells of its row (=B5-C5) that hold the same
    figure, as on every line of a reconciliation that ties out."""
    from openpyxl.utils import column_index_from_string

    match = _DIFFERENCE.fullmatch(formula)
    if not match or int(match.group(2)) != row or int(match.group(4)) != row:
        return False
    one, other = (
        getattr(values[at - 1], "value", None) if (at := column_index_from_string(match.group(part))) <= len(values) else None for part in (1, 3)
    )
    return _is_figure(one) and one != 0 and one == other


def _sheet_lines(sheet: _SheetRead, *, worked_out: bool) -> list[str]:
    # A file saved by a reporting tool (or XlsxWriter) holds its formulas without their results, which Excel works out
    # when it opens the file: their 0s are not figures. Each such cell is written as its formula alone. With any
    # formula in the workbook worked out, its 0s are what Excel worked out too (a reconciliation that ties out).
    # Said in the text only where a 0 was taken away: a formula shown alone already reads as no figure.
    saved_without = sheet.formulas >= 2 and not worked_out and sheet.figures and bool(sheet.zeros)
    if saved_without:
        for cells_of_row, column, formula in sheet.zeros:
            if column in cells_of_row:
                cells_of_row[column] = formula
    count = len(sheet.rows) + sheet.more
    unseen = sum(row.hidden for row in sheet.rows)
    note = ", ".join([
        f"{count} row{'s' if count != 1 else ''} with data",
        *([f"{unseen} of them hidden"] if unseen else []),
        *([f"{sheet.formulas} formula{'s' if sheet.formulas != 1 else ''}"] if sheet.formulas else []),
    ])
    out = [f'[sheet "{sheet.title}" {sheet.extent}{" hidden" if sheet.hidden else ""}]', f"({note})"]
    if saved_without:
        out.append(f"[{_SAVED_WITHOUT_RESULTS}]")
    out += sheet_row_lines(sheet.rows)
    if sheet.more:
        out.append(f"[{sheet.more} more rows not shown; ask for a range such as rows {MAX_ROWS + 1}–{MAX_ROWS + 200}.]")
    if sheet.widest > MAX_COLUMNS:
        out.append(_columns_left_out(MAX_COLUMNS + 1, sheet.widest))
    return out


# Short: it is read with every question about the sheet.
_SAVED_WITHOUT_RESULTS = "Formulas saved without their results: such a cell shows its formula, not the figure Excel shows"


def _columns_left_out(first: int, last: int, *, workbook: bool = True) -> str:
    """The note for a sheet wider than is read: its last columns (often its totals) are not in the text."""
    from openpyxl.utils import get_column_letter

    left, right = get_column_letter(first), get_column_letter(last)
    if not workbook:
        return f"[Columns {left}–{right} not shown.]"
    return f"[Columns {left}–{right} not shown; ask read_cells for them, such as {left}1:{right}40.]"


_MERGE_CELL = when_used(rb'<(?:\w+:)?mergeCell\b[^>]*?\bref="([A-Z]{1,3})(\d+):([A-Z]{1,3})(\d+)"')


_ROW_TAG = when_used(rb'<(?:\w+:)?row\b[^>]*>')
_ROW_NUMBER = when_used(rb'\br="(\d+)"')
_HIDDEN = when_used(rb'\bhidden="(?:1|true)"')


def _sheet_marks(sheet) -> tuple[list[tuple[int, int, int, int]], set[int]]:
    """The sheet's merged ranges as (first column, first row, last column, last row), and the numbers of its hidden
    rows. Read-only mode doesn't load them, so the sheet's file is scanned for them, not parsed again."""
    from openpyxl.utils import column_index_from_string

    found: list[tuple[int, int, int, int]] = []
    hidden: set[int] = set()
    try:
        with sheet._get_source() as source:
            tail = b""
            while chunk := source.read(1 << 20):
                text = tail + chunk
                if b' hidden="' in text:
                    for tag in _ROW_TAG.findall(text):
                        if _HIDDEN.search(tag) and (number := _ROW_NUMBER.search(tag)):
                            hidden.add(int(number.group(1)))
                if b"mergeCell" in text:
                    ends = 0
                    for match in _MERGE_CELL.finditer(text):
                        first, top, last, bottom = match.groups()
                        found.append((column_index_from_string(first.decode()), int(top), column_index_from_string(last.decode()), int(bottom)))
                        ends = match.end()
                    tail = text[max(ends, len(text) - 200):]
                else:
                    tail = text[-200:]
    except Exception:
        return [], set()
    return found, hidden


def _fill_merged_down(rows: list[SheetRow], merged: list[tuple[int, int, int, int]]) -> None:
    """A value merged down a column (a department over its vendors' rows) is held only by its top cell; the
    rows under it get it too, as Word's merged table cells do, so each row reads on its own. A figure merged
    down is left on its top row. Only below the
    header row: a merge across a heading, or over a title, stays as it is."""
    tall = [area for area in merged if area[3] > area[1]]
    if not tall or not rows:
        return
    header = _sheet_header(rows)
    below = rows[header].number if header is not None else 0
    by_number = {row.number: row for row in rows}
    for column, top, _last, bottom in tall:
        start = by_number.get(top)
        value = start.cells.get(column) if start is not None and top > below else None
        # Names only: an amount merged over two lines is one amount, and repeated it would be counted twice.
        if not value or isinstance(value, (int, float)) or tables.is_value(str(value)):
            continue
        for number in range(top + 1, min(bottom, top + MAX_ROWS) + 1):
            row = by_number.get(number)
            if row is not None and column not in row.cells:
                row.cells[column] = value


def _formula(raw) -> str:
    """A cell's formula as Excel writes it ("=SUM(B2:B3)"), or "" when the cell holds a value. An array formula
    (entered with Ctrl+Shift+Enter, or a dynamic array) and a what-if data table come from openpyxl as objects,
    not text."""
    from openpyxl.worksheet.formula import ArrayFormula, DataTableFormula

    if isinstance(raw, str):
        return raw if raw.startswith("=") else ""
    if isinstance(raw, ArrayFormula):
        text = str(raw.text or "")
        return text if text.startswith("=") else f"={text}"
    if isinstance(raw, DataTableFormula):
        return f"=TABLE({raw.r1 or ''},{raw.r2 or ''})"
    return ""


def xls_text(data: bytes) -> str:
    """An Excel 97-2003 workbook, read as ``xlsx_text`` reads a new one: number formats, merged cells, bold headings,
    hidden sheets and rows."""
    import xlrd
    from openpyxl.utils import get_column_letter
    from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900

    from controller_inbox.sheet_preview import _xls_format

    try:
        book = xlrd.open_workbook(file_contents=data, formatting_info=True)
    except Exception:  # noqa: BLE001 - read again without formats, as the preview does (an Excel 2.x workbook)
        book = xlrd.open_workbook(file_contents=data)
    sheets = book.sheets()
    unseen = [bool(getattr(sheet, "visibility", 0)) for sheet in sheets]
    lines = [
        f"Workbook with {book.nsheets} sheet{'s' if book.nsheets != 1 else ''}: "
        + ", ".join(f'"{sheet.name}"' + (" (hidden)" if hidden else "") for sheet, hidden in zip(sheets, unseen))
    ]
    for sheet, hidden in list(zip(sheets, unseen))[:MAX_SHEETS]:
        lines.append("")
        last = get_column_letter(max(1, min(sheet.ncols, MAX_COLUMNS)))
        lines.append(f'[sheet "{sheet.name}" A1:{last}{max(sheet.nrows, 1)}{" hidden" if hidden else ""}]')
        rows: list[SheetRow] = []
        rows_left = 0
        row_marks = getattr(sheet, "rowinfo_map", None) or {}
        for r in range(sheet.nrows):
            cells: dict[int, str] = {}
            periods: dict[int, str] = {}
            days: dict[int, date] = {}
            bold = len(rows) < _HEADER_SEARCH
            for c in range(min(sheet.ncols, MAX_COLUMNS)):
                cell = sheet.cell(r, c)
                if cell.value in ("", None):
                    continue
                value, number_format = _xls_value(cell, book.datemode), _xls_format(book, cell)
                shown = _formatted(value, number_format)
                if shown:
                    cells[c + 1] = shown
                    bold = bold and _xls_bold(book, cell)
                    if period := _as_heading(value, shown, number_format):
                        periods[c + 1] = period
                    if day := _as_day(value, number_format, CALENDAR_MAC_1904 if book.datemode else CALENDAR_WINDOWS_1900):
                        days[c + 1] = day
            if cells:
                if len(rows) >= MAX_ROWS:
                    rows_left = sheet.nrows - r
                    break
                rows.append(SheetRow(r + 1, cells, bold, bool(getattr(row_marks.get(r), "hidden", 0)), periods, days))
        _write_days(rows)
        # xlrd gives a merged range as its first row, the row after its last, and the same for its columns.
        merged = getattr(sheet, "merged_cells", None) or []
        _fill_merged_down(rows, [(first + 1, top + 1, after, below) for top, below, first, after in merged])
        lines.extend(sheet_row_lines(rows))
        if rows_left:
            lines.append(f"[{rows_left} more rows not shown.]")
        if sheet.ncols > MAX_COLUMNS:
            lines.append(_columns_left_out(MAX_COLUMNS + 1, sheet.ncols))
    return "\n".join(lines).strip()


def _xls_bold(book, cell) -> bool:
    try:
        return bool(book.font_list[book.xf_list[cell.xf_index].font_index].bold)
    except (AttributeError, IndexError, TypeError):
        return False


def _xls_value(cell, datemode: int):
    """An Excel 97-2003 cell's value as the sheet shows it. xlrd gives an error such as #N/A as its code
    (42) and TRUE as 1, which would read as figures."""
    import xlrd

    if cell.ctype == xlrd.XL_CELL_ERROR:
        return xlrd.error_text_from_code.get(cell.value, "#ERROR")
    if cell.ctype == xlrd.XL_CELL_BOOLEAN:
        return bool(cell.value)
    if cell.ctype == xlrd.XL_CELL_DATE:
        try:
            return xlrd.xldate.xldate_as_datetime(cell.value, datemode)
        except Exception:
            pass
    return cell.value


def _excel_named_text(data: bytes, filename: str) -> str:
    """A file called a workbook, by its name or by the type Windows gives every .csv, read as what it
    is: an Excel 97-2003 workbook, an .xlsx renamed, a web page table saved as .xls, or delimited text."""
    if data[:4] == b"\xd0\xcf\x11\xe0":
        import xlrd

        try:
            return xls_text(data)
        except xlrd.XLRDError as exc:
            if "encrypted" in str(exc):
                return file_kinds.PROTECTED
            raise
    if data[:4] == b"PK\x03\x04":
        return xlsx_text(data)
    text = decode_text(data[:4096]).lstrip("﻿ \t\r\n")
    if text.lower().startswith("<?xml") or file_kinds.is_page(text):
        return markup_table_text(data, filename)
    if page := file_kinds.saved_page(data):
        return markup_table_text(page.encode("utf-8", "replace"), filename)
    # Text has next to no control characters; a damaged workbook's noise is full of them, and is no rows to show.
    if sum(char < " " and char not in "\t\r\n\x0b\x0c\x1a" for char in text) > len(text) // 50:
        raise ValueError("neither a workbook nor text")
    return csv_text(data, filename)


def markup_table_text(data: bytes, filename: str) -> str:
    """The rows of the tables in a web page, as a sheet. "Export to Excel" in many web apps sends one
    named .xls; an Excel 2003 XML workbook has the same shape (``Row`` and ``Cell``). Each table, or each
    worksheet of an XML workbook, is a sheet of its own: its rows are under its own headers. What a web page says
    around its tables (the invoice's number over them, the total and where to pay under them) keeps its place, a line
    each; in an XML workbook that is only the file's own settings, and is left out."""
    from html.parser import HTMLParser

    # (sheet name, rows) for each table; the rows of the one being read are ``state["rows"]``.
    sections: list[tuple[str, list[list[str]]]] = []
    loose: list[str] = []  # the words outside the cells of the line being read
    around: list[tuple[int, str]] = []  # each such line, with how many tables come before it
    cell: list[str] = []
    state: dict = {"book": False, "in_cell": False, "span": 1, "down": 0, "start": 0, "skip": 0, "rows": [], "carry": {}}

    def new_section(name: str = "") -> None:
        # A table nested in a cell, or the Table inside a Worksheet, goes on in the section it opens in until
        # that one has rows.
        if sections and not any(any(row) for row in state["rows"]):
            sections[-1] = (name or sections[-1][0], state["rows"])
            return
        state["rows"], state["carry"] = [], {}
        sections.append((name, state["rows"]))

    def pad_to(width: int) -> None:
        """Fill the row up to ``width`` cells: with the value of a cell merged down from a row above (rowspan,
        ss:MergeDown), which the rows under it leave out, else blank."""
        row, carry = state["rows"][-1], state["carry"]
        while len(row) < width:
            held = carry.get(len(row))
            row.append(held[1] if held else "")
            if held:
                held[0] -= 1
                if held[0] <= 0:
                    del carry[len(row) - 1]

    def merged_here() -> None:
        while len(state["rows"][-1]) in state["carry"]:
            pad_to(len(state["rows"][-1]) + 1)

    def end_row() -> None:
        if state["rows"] and state["carry"]:
            ahead = [column for column in state["carry"] if column >= len(state["rows"][-1])]
            if ahead:
                pad_to(max(ahead) + 1)

    def end_line() -> None:
        line = re.sub(r"\s+", " ", "".join(loose)).strip()
        loose.clear()
        if line:
            # A table's caption is inside it, before its first row.
            unread = bool(sections) and not any(any(row) for row in state["rows"])
            around.append((len(sections) - unread, line))

    def end_cell() -> None:
        if state["in_cell"]:
            row = state["rows"][-1]
            text = re.sub(r"\s+", " ", "".join(cell)).strip()
            row.append(text)
            row.extend([""] * (state["span"] - 1))
            if state["down"]:
                for column in range(state["start"], state["start"] + state["span"]):
                    state["carry"][column] = [state["down"], text if column == state["start"] else ""]
            cell.clear()
            state["in_cell"] = False

    class Reader(HTMLParser):
        def handle_starttag(self, tag, attrs):
            tag = tag.rsplit(":", 1)[-1]
            found = {name.rsplit(":", 1)[-1]: value or "" for name, value in attrs}
            if tag not in _INLINE:
                end_line()
            if tag in ("workbook", "worksheet"):
                state["book"] = True
            if tag in _UNSHOWN:
                state["skip"] += 1
            elif tag == "body":
                state["skip"] = 0
            elif tag in ("table", "worksheet"):
                end_cell()
                end_row()
                new_section(found.get("name", "") if tag == "worksheet" else "")
            elif tag in ("tr", "row"):
                end_cell()
                end_row()
                if not sections:
                    new_section()
                state["rows"].append([])
            elif tag in ("td", "th", "cell"):
                end_cell()
                if not sections:
                    new_section()
                if not state["rows"]:
                    state["rows"].append([])
                merged_here()
                # An XML workbook leaves out empty cells and gives the next one's column.
                if found.get("index", "").isdecimal():
                    pad_to(min(int(found["index"]), MAX_COLUMNS) - 1)
                    merged_here()
                span, across = found.get("colspan", ""), found.get("mergeacross", "")
                span = int(span) if span.isdecimal() else int(across) + 1 if across.isdecimal() else 1
                state["span"] = max(1, min(span, MAX_COLUMNS))
                down, below = found.get("rowspan", ""), found.get("mergedown", "")
                down = int(down) - 1 if down.isdecimal() and int(down) > 0 else int(below) if below.isdecimal() else 0
                state["down"] = max(0, min(down, MAX_ROWS))
                state["start"] = len(state["rows"][-1])
                state["in_cell"] = True
            elif tag in ("br", "p", "div") and state["in_cell"]:
                cell.append(" ")

        def handle_endtag(self, tag):
            tag = tag.rsplit(":", 1)[-1]
            if tag not in _INLINE:
                end_line()
            if tag in _UNSHOWN:
                state["skip"] = max(0, state["skip"] - 1)
            elif tag in ("td", "th", "cell"):
                end_cell()
            elif tag in ("tr", "row", "table"):
                end_cell()
                end_row()

        def handle_data(self, text):
            if state["skip"]:
                return
            (cell if state["in_cell"] else loose).append(text)

    reader = Reader(convert_charrefs=True)
    reader.feed(decode_text(data))
    reader.close()
    end_cell()
    end_line()
    if state["book"]:
        around = []
    # The tables with rows, in runs with nothing written between them, and the lines before each run.
    runs: list[tuple[list[str], list[tuple[str, list[list[str]]]]]] = [([], [])]
    said = 0
    for index in range(len(sections) + 1):
        while said < len(around) and around[said][0] <= index:
            if runs[-1][1]:
                runs.append(([], []))
            runs[-1][0].append(around[said][1])
            said += 1
        if index < len(sections) and any(any(row) for row in sections[index][1]):
            runs[-1][1].append(sections[index])
    joined = [(lines, _joined_headers(tables_here)) for lines, tables_here in runs]
    several = sum(len(filled) for _lines, filled in joined) > 1
    out: list[str] = []
    number = 0
    for lines, filled in joined:
        if lines:
            out.append("\n".join(lines))
        for name, rows in filled:
            number += 1
            out.append(_rows_text(rows, (name or f"{filename} table {number}").replace('"', "'") if several else filename))
    return "\n\n".join(out).strip()


# Tags that go on in the line they are in, and those whose text a web page doesn't show.
_INLINE = {
    "a", "abbr", "b", "bdi", "bdo", "big", "cite", "code", "del", "dfn", "em", "font", "i", "ins", "kbd", "label", "mark", "nobr", "q", "s",
    "samp", "small", "span", "strike", "strong", "sub", "sup", "time", "tt", "u", "var", "wbr",
}
_UNSHOWN = {"script", "style", "title", "xml"}


def _joined_headers(sections: list[tuple[str, list[list[str]]]]) -> list[tuple[str, list[list[str]]]]:
    """Many web apps' grids print their column names in a table of their own over the table of rows: a table of
    one row of names, as wide as the table after it, is that table's header."""
    out: list[tuple[str, list[list[str]]]] = []
    for name, rows in sections:
        if out:
            head_name, head = out[-1]
            filled = [cell for cell in head[0] if cell.strip()] if len(head) == 1 else []
            width = max((len(row) for row in rows), default=0)
            if filled and len(filled) >= 2 and not any(tables.is_value(cell) for cell in filled) and len(head[0]) == width:
                out[-1] = (head_name or name, head + rows)
                continue
        out.append((name, rows))
    return out


def csv_dialect(text: str, filename: str):
    """What parts a CSV's cells, with its text without Excel's own line for it. Its preview asks here too, so both cut alike."""
    # Excel's own line naming the delimiter ("sep=;"), written first so Excel opens the file right.
    named = re.match(r"sep=(.)[ \t]*(?:\r\n|\n|\r|$)", text)
    if named:
        return text[named.end():], type("Named", (csv.excel,), {"delimiter": named.group(1)})
    if filename.lower().endswith(".tsv") and "\t" in text[:4096]:
        return text, csv.excel_tab  # named for its tabs: the commas are its names' and amounts' own
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        # The sniffer turns doubled quotes off when its sample has none, and a quote written twice further down
        # ('"Pipe 3"" PVC, schedule 40"') would then end the cell at its comma. Every spreadsheet writes them.
        dialect.doublequote = True
    except csv.Error:
        dialect = csv.excel_tab if filename.lower().endswith(".tsv") else csv.excel
    return text, dialect


def csv_text(data: bytes, filename: str) -> str:
    text, dialect = csv_dialect(decode_text(data).replace("\x00", ""), filename)
    quote = getattr(dialect, "quotechar", None) or '"'
    try:
        rows = list(csv.reader(io.StringIO(text), dialect))
        broken = _swallowed(rows, text, dialect)
    except csv.Error:  # a cell over 128 KB, as one opened by a stray quote can be
        broken = True
    if broken:
        rows = [_csv_line(line, dialect, quote) for line in text.splitlines()]
    return _rows_text(rows, filename)


def _swallowed(rows: list[list[str]], text: str, dialect) -> bool:
    """Whether a stray quote ran one cell over the rows below it: it never closed, or it closed only at a
    quote further on that isn't the end of a cell ('Desk,"1"'). A cell whose quotes pair up properly around
    lines of its own (a remit-to address: "PO Box 1200 / Suite 4, Building B") is one cell, unless lines shaped
    like the file's rows in it clearly outnumber the rows read."""
    cells = [cell for row in rows for cell in row if "\n" in cell]
    if not cells:
        return False
    try:
        # A quote inside a quoted cell is written twice: a lone one ends the cell, so a delimiter must follow it.
        for _row in csv.reader(io.StringIO(text), dialect, strict=True, doublequote=True):
            pass
    except csv.Error:
        return True
    width = len(rows[0]) - 1
    shaped = max(sum(line.count(dialect.delimiter) == width for line in cell.split("\n")[1:]) for cell in cells)
    return width >= 1 and shaped >= max(3, 2 * len(rows))


def _csv_line(line: str, dialect, quote: str) -> list[str]:
    """One line of a file whose quotes don't pair up. Quoted cells on a line with whole pairs still read as
    one cell each; a line with a stray quote is split at every delimiter, the quote kept as a character."""
    try:
        if line.count(quote) % 2 == 0:
            return next(csv.reader([line], dialect), [])
        return next(csv.reader([line], dialect, quoting=csv.QUOTE_NONE), [])
    except csv.Error:
        return line.split(dialect.delimiter)


def _rows_text(rows: list[list[str]], filename: str) -> str:
    """Rows of text cells as one sheet named after the file; the first row is its header when it names the columns."""
    from openpyxl.utils import get_column_letter

    width = max((len(r) for r in rows), default=1)
    lines = [f'[sheet "{filename}" A1:{get_column_letter(max(1, min(width, MAX_COLUMNS)))}{max(len(rows), 1)}]']
    sheet = [
        SheetRow(number, {c + 1: _fmt(v) for c, v in enumerate(row[:MAX_COLUMNS]) if v.strip()})
        for number, row in enumerate(rows[:MAX_ROWS], start=1)
    ]
    lines.extend(sheet_row_lines([row for row in sheet if row.cells], first_names_columns=True))
    if len(rows) > MAX_ROWS:
        lines.append(f"[{len(rows) - MAX_ROWS} more rows not shown.]")
    if width > MAX_COLUMNS:
        lines.append(_columns_left_out(MAX_COLUMNS + 1, width, workbook=False))
    return "\n".join(lines)


def decode_text(data: bytes) -> str:
    """Text from a file of unknown encoding: UTF-16 with a byte-order mark (or the NUL pattern
    of one without), UTF-8, then Windows-1252."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    head = data[:4096]
    if len(head) >= 4 and head.count(b"\x00") >= len(head) // 3:
        odd, even = head[1::2].count(b"\x00"), head[0::2].count(b"\x00")
        return data.decode("utf-16-le" if odd >= even else "utf-16-be", errors="replace")
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
_DATE_PART = when_used(r'(?i)"([^"]*)"|\\(.)|mmmm|mmm|mm|m|yyyy|yy|[^a-z]')


# The signs a currency format can show, as they are written here: the four a figure is read with anywhere, else the
# currency's code, so an amount in Canadian dollars isn't added to one in rupees.
_CURRENCY_SIGNS = {
    "$": "$", "US$": "$", "€": "€", "£": "£", "¥": "¥", "￥": "¥", "CA$": "CAD ", "C$": "CAD ", "A$": "AUD ", "AU$": "AUD ", "NZ$": "NZD ",
    "HK$": "HKD ", "S$": "SGD ", "MX$": "MXN ", "R$": "BRL ", "CN¥": "CNY ", "₹": "INR ", "₩": "KRW ", "₪": "ILS ", "₺": "TRY ", "₽": "RUB ",
    "฿": "THB ", "₱": "PHP ", "₫": "VND ", "zł": "PLN ", "Kč": "CZK ", "Ft": "HUF ",
}
_KRONER = {"41d": "SEK ", "414": "NOK ", "406": "DKK "}
_BRACKET_CURRENCY = when_used(r"\[\$([^\]\-]*)(?:-([0-9A-Fa-f]*)[^\]]*)?\]")
_LITERAL = when_used(r'"([^"]*)"|\\(.)|([$€£¥])')
_SCALED = when_used(r"[0#?](,+)(?![0#?,])")


def _currency(section: str) -> tuple[str, str]:
    """The currency a number format shows ("$", "€", "CHF "), or "", and the format without it."""
    for match in _BRACKET_CURRENCY.finditer(section):
        sign, region = match.group(1).strip(), (match.group(2) or "").lower()
        if found := _sign_of(sign) or (_KRONER.get(region, "") if sign.lower() == "kr" else ""):
            return found, section[: match.start()] + section[match.end() :]
    for match in _LITERAL.finditer(section):
        if found := _sign_of((match.group(1) or match.group(2) or match.group(3) or "").strip()):
            return found, section[: match.start()] + section[match.end() :]
    return "", section


def _sign_of(text: str) -> str:
    return _CURRENCY_SIGNS.get(text, "") or (f"{text} " if re.fullmatch(tables.CURRENCY_CODES, text) else "")


def _formatted(value, number_format) -> str:
    """A workbook value as the sheet shows it where that reads differently from the value itself: a
    percentage (0.15 formatted 0.0% is 15.0%) and a month (a date formatted mmm-yy is Mar-26, not the
    first of the month), a number whose format has no thousands separator ("0": invoice 100235, year 2026,
    not 100,235), an amount's currency (€1,234.50), and a figure shown in thousands or millions (1,235 under
    "$000" for 1,234,567). Other numbers, and dates with a day, keep the plain form ``_fmt`` gives them."""
    if not isinstance(number_format, str) or number_format == "General":
        return _fmt(value)
    # The format for positive values, without its colour or locale, padding and fill; then without its literal text.
    first = number_format.split(";")[0]
    section = re.sub(r"\[[^\]]*\]|[_*].", "", first)
    bare = re.sub(r'"[^"]*"|\\.', "", section)
    numeric = _is_figure(value) and math.isfinite(value)
    if numeric and "%" in bare:
        decimals = re.search(r"\.([0#?]+)", bare)
        # Rounded half up, as Excel shows it (0.125 as 0% is 13%), from the value as written, not its binary form.
        places = len(decimals.group(1)) if decimals else 0
        shown = (Decimal(str(value)) * 100).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
        return f"{shown:,.{places}f}%"
    if isinstance(value, (datetime, date)) and "m" in bare.lower() and "y" in bare.lower():
        parts = list(_DATE_PART.finditer(section))
        if "".join(part.group(0) for part in parts) == section:
            month, year = _MONTHS[value.month - 1], value.year
            words = {"mmmm": month, "mmm": month[:3], "mm": f"{value.month:02d}", "m": str(value.month), "yyyy": f"{year:04d}", "yy": f"{year % 100:02d}"}
            shown = []
            for part in parts:
                literal = part.group(1) if part.group(1) is not None else part.group(2)
                shown.append(literal if literal is not None else words.get(part.group(0).lower(), part.group(0)))
            return "".join(shown).strip()
    padded = re.fullmatch(r"(0+)(?:\.(0+))?", bare)
    if numeric and padded and len(padded.group(1)) > 1 and value >= 0:
        # A zero-padded format ("00000"): vendor 417 is 00417, a ZIP code 02134, as Excel shows them.
        places = len(padded.group(2) or "")
        whole, _point, fraction = f"{value:.{places}f}".partition(".")
        return whole.zfill(len(padded.group(1))) + (f".{fraction}" if fraction else "")
    if numeric and re.search(r"[0#?]", bare):
        sign, rest = _currency(first)
        decimals = re.search(r"\.(0+)", bare)
        places = len(decimals.group(1)) if decimals else 0
        scaled = _SCALED.search(bare)
        # A format that says its unit itself (1,235K), or picks one by the size of the figure, is written in full.
        said = re.search(r"(?i)[kmbt]", re.sub(r"\[[^\]]*\]", "", rest)) or re.search(r"\[[<>=]", first)
        if scaled and not said:
            value = Decimal(repr(value)).scaleb(-3 * len(scaled.group(1))).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
            figure = f"{abs(value):,.{places}f}"
        elif isinstance(value, float) and places > 4:
            # More decimals than the four a figure is written with (an exchange rate formatted 0.000000).
            rounded = abs(Decimal(repr(value)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))
            figure = f"{rounded:,.{places}f}" if "," in bare else f"{rounded:.{places}f}"
        else:
            figure = _fmt(abs(value), grouped="," in bare)
            if places == 2 and isinstance(value, float) and abs(value) >= 100 and ("," in bare or sign):
                # A total its formula works out to 1,336.4112 (a tax on it) is $1,336.41, as Excel shows it. A price of
                # $0.0375 keeps its digits.
                figure = f"{abs(Decimal(repr(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)):{',' if ',' in bare else ''}.2f}"
            if places and (sign or places == 2):
                # As Excel shows it: $1,234.50, not $1,234.5, and 1,500.50 where the format has two decimals and no $.
                whole, _point, cents = figure.partition(".")
                figure = f"{whole}.{cents.ljust(places, '0')}"
        return f"{'-' if value < 0 else ''}{sign}{figure}"
    if numeric and "," not in bare:
        return _fmt(value, grouped=False)
    return _fmt(value)


_YEAR_NUMBERS = range(1900, 2101)


def _as_heading(value, shown: str, number_format) -> str:
    """How a cell would read as a heading, when that isn't how it is written: a year Excel shows without a comma
    (2025, written "2,025" as an amount is), and a year or a month its formula works out, without the formula."""
    plain = tables.without_formula(shown)
    if _is_figure(value) and value in _YEAR_NUMBERS and (not isinstance(number_format, str) or "," not in number_format):
        plain = str(int(value))
    return plain if plain != shown and (tables.is_period(plain) or isinstance(value, (datetime, date))) else ""


def _fmt(value, *, grouped: bool = True) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time() == time(0) else value.isoformat(sep=" ", timespec="minutes")
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        # A duration ([h]:mm on a timesheet) as hours and minutes: 37:30, not "1 day, 13:30:00".
        seconds = round(value.total_seconds())
        hours, rest = divmod(abs(seconds), 3600)
        minutes, seconds = divmod(rest, 60)
        return f"{'-' if value < timedelta(0) else ''}{hours}:{minutes:02d}" + (f":{seconds:02d}" if seconds else "")
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return str(value)
        if value.is_integer():
            return f"{int(value):,}" if grouped else str(int(value))
        # Four decimals, or four figures of a small one (an exchange rate of 0.006712, 0.0000637).
        places = 4 if abs(value) >= 1 else min(12, max(4, 3 - math.floor(math.log10(abs(value)))))
        return (f"{value:,.{places}f}" if grouped else f"{value:.{places}f}").rstrip("0").rstrip(".")
    if isinstance(value, int):
        return f"{value:,}" if grouped else str(value)
    return re.sub(r"\s+", " ", str(value)).strip()


# PowerPoint ----------------------------------------------------------------------------------


def open_pptx(data: bytes):
    """A PowerPoint deck, or a show (.ppsx) or template (.potx), which hold the same slides."""
    import pptx  # noqa: F401 - its parts are known once it is imported
    from pptx.package import Package
    from pptx.parts.presentation import PresentationPart

    part = Package.open(io.BytesIO(data)).main_document_part
    if not isinstance(part, PresentationPart):
        raise ValueError("not a PowerPoint deck")
    return part.presentation


def pptx_text(data: bytes) -> str:
    if refused := _office_refusal(data):
        return refused
    deck = open_pptx(data)
    parts: list[str] = []
    for index, slide in enumerate(deck.slides, start=1):
        if index > 150:
            parts.append("[More slides not shown.]")
            break
        lines = [f"[slide {index}]"]
        title = slide.shapes.title.text.strip() if slide.shapes.title is not None and slide.shapes.title.has_text_frame else ""
        if title:
            lines.append(f"# {title}")
        for shape in _pptx_shapes(slide.shapes):
            if shape == slide.shapes.title:
                continue
            if getattr(shape, "has_table", False) and shape.has_table:
                lines.extend(["", *_pptx_table(shape.table), ""])
            elif getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                text = shape.text_frame.text.strip()
                if text:
                    lines.append(text)
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip() if slide.notes_slide.notes_text_frame else ""
            if notes:
                lines.append(f"Speaker notes: {notes}")
        parts.append(re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip())
    return "\n\n".join(parts)


def _pptx_shapes(shapes):
    """Every shape on a slide, including those inside groups, in drawing order."""
    for shape in shapes:
        inner = getattr(shape, "shapes", None) if getattr(shape, "shape_type", None) == 6 else None  # MSO_SHAPE_TYPE.GROUP
        if inner is not None:
            yield from _pptx_shapes(inner)
        else:
            yield shape


def _pptx_table(table) -> list[str]:
    """Rows through ``tables``; the header is the first row when the table is styled with one."""
    grid: list[list[str | None]] = []
    for row in table.rows:
        cells: list[str | None] = []
        for column, cell in enumerate(row.cells):
            if cell._tc.get("hMerge") in ("1", "true"):
                cells.append(None)
            elif cell._tc.get("vMerge") in ("1", "true"):
                cells.append(grid[-1][column] if grid and column < len(grid[-1]) else "")
            else:
                cells.append(cell.text.strip())
        grid.append(cells)
    marked = bool(getattr(table, "first_row", False))
    header = tables.has_header(grid, marked=marked)
    return tables.table_lines(_one_heading_row(grid) if header else grid, header=header)


# Navigating the text -------------------------------------------------------------------------


def split_parts(text: str, *, size: int = PART_SIZE) -> list[Part]:
    """The document's sections, each no longer than ``size`` characters."""
    text = text or ""
    marks = list(MARKER_RE.finditer(text))
    sections: list[tuple[str, str]] = []
    if not marks:
        sections.append(("", text))
    else:
        head = text[: marks[0].start()].strip()
        if head:
            sections.append(("start", head))
        for i, mark in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
            sections.append((mark.group(1), text[mark.end() : end].strip()))
    parts: list[Part] = []
    for label, body in sections:
        pieces = _pieces(body, size)
        for n, piece in enumerate(pieces, start=1):
            name = label or f"part {len(parts) + 1}"
            if len(pieces) > 1:
                name = _sub_label(label, piece, n) if label else f"part {len(parts) + 1}"
            parts.append(Part(name, piece))
    return [p for p in parts if p.text.strip()] or [Part("part 1", "")]


def _pieces(body: str, size: int) -> list[str]:
    if len(body) <= size:
        return [body]
    out, current = [], []
    length = 0
    for line in body.split("\n"):
        while len(line) > size:
            if current:
                out.append("\n".join(current))
                current, length = [], 0
            cut = line[:size].rfind(" ")
            cut = cut if cut > size // 2 else size
            out.append(line[:cut])
            line = line[cut:].lstrip()
        if length + len(line) + 1 > size and current:
            out.append("\n".join(current))
            current, length = [], 0
        current.append(line)
        length += len(line) + 1
    if current:
        out.append("\n".join(current))
    return out


def _sub_label(label: str, piece: str, n: int) -> str:
    if label.startswith("sheet"):
        name = re.match(r'sheet "([^"]*)"', label)
        refs = re.findall(r"(?m)^[A-Z]{1,3}(\d+)(?::| \()", piece)
        if name and refs:
            return f'sheet "{name.group(1)}" rows {refs[0]}–{refs[-1]}'
    return f"{label} (cont. {n})"


# A page's layout label on a line of its own ("[notes]", "[facts]", "[table]"): where a part of the page starts, with
# nothing in it to read.
LAYOUT_MARK_RE = when_used(r"^\s*\[(?:heading|facts|table|notes|columns)(?: [^\]\n]{0,40})?\]\s*$", re.I)


def without_marks(text: str) -> str:
    """The text of a file as a person reads it: none of the labels its page was read with."""
    return "\n".join(line for line in text.split("\n") if not LAYOUT_MARK_RE.match(line))


def opening(text: str, limit: int) -> str:
    """How a file starts, for the card that shows it: its words, without the labels its page was read with."""
    lines = [line for line in text[: limit * 3].splitlines() if not LAYOUT_MARK_RE.match(line)]
    if lines and lines[0].strip() == "[page 1]":
        lines = lines[1:]
    lines = [_SHEET_MARK_RE.sub(lambda m: _sheet_said(m[1], m[2].endswith(" hidden")), line) for line in lines]
    return "\n".join(lines).strip()[:limit]


# A workbook sheet's marker line, and the same words as the label of one of its sections.
_SHEET_MARK_RE = when_used(r'^\[sheet "([^"\n]*)"([^\]\n]*)\]\s*$')
_SHEET_LABEL_RE = when_used(r'^sheet "([^"]*)"(.*)$')


def _sheet_said(name: str, hidden: bool, more: str = "") -> str:
    return f"Sheet: {name}{more}{' (hidden)' if hidden else ''}"


def shown_parts(text: str) -> list[dict[str, str]]:
    """The sections as a person reads them (the file page's Text tab): no layout labels, and a sheet by its name."""
    hidden = {m[1] for m in (_SHEET_MARK_RE.match(line) for line in text.splitlines()) if m and m[2].endswith(" hidden")}
    shown = []
    for part in split_parts(text):
        label = part.label
        sheet = _SHEET_LABEL_RE.match(label)
        if sheet:
            more = re.search(r" (?:rows \d+–\d+|\(cont\. \d+\))$", sheet[2])
            label = _sheet_said(sheet[1], sheet[1] in hidden, more[0] if more else "")
        shown.append({"label": label, "text": without_marks(part.text)})
    return shown


def outline(text: str, *, limit: int = 40) -> list[str]:
    """One line per section: its label and how it starts (its first line of text, not a layout label)."""
    rows = []
    for part in split_parts(text):
        first = next(
            (line.strip() for line in part.text.splitlines() if line.strip() and not line.startswith("(") and not LAYOUT_MARK_RE.match(line)),
            "",
        )
        rows.append(f"{part.label}: {first[:90]}")
    if len(rows) > limit:
        rows = rows[:limit] + [f"… {len(rows) - limit} more sections"]
    return rows


# A word as the questions, the mail search, the passage search and past answers all read it: letters and figures,
# with the marks inside a name, a code, an address or a figure ("F-150", "ap@vendor.com", "12.5%", "AT&T", "5,000").
_TERM = when_used(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![\d%A-Za-z]|,\d)|[A-Za-z0-9][A-Za-z0-9.@$%&'-]*[A-Za-z0-9%]|[A-Za-z0-9]")
# A possessive or a contraction's ending: "Reyes's" is "reyes", "don't" is "don".
_ENDING = when_used(r"'(?:s|t|ll|re|ve|d|m)$")
# The words every question has that say nothing about what it is after; each caller adds its own.
STOP_WORDS = frozenset(
    """
    a about an and any are be can could did do does for from have how i in is it me my of on or our please show
    tell that the their them there this to was we what when where which who why will with you your
    """.split()
)


def singular(word: str) -> str:
    """A plural folded to its word ("invoices" is "invoice"), not a word that ends "ss" or a code ("Q4s" stays)."""
    if len(word) > 4 and word.endswith("s") and not word.endswith("ss") and not word[-2].isdigit():
        return word[:-1]
    return word


def terms(text: str, *, stop: set[str] | frozenset[str] = frozenset(), fold_plurals: bool = True) -> list[str]:
    """The words of ``text`` that carry meaning, lower case, each once in order: no ``stop`` words, nothing under
    three letters but one with a figure in it ("12", "Q4", "H1"), a possessive dropped, and with ``fold_plurals`` a
    plural read as its word."""
    words = []
    for match in _TERM.findall(text or ""):
        word = _ENDING.sub("", match.lower().strip(".'-"))
        if (len(word) < 3 and not any(ch.isdigit() for ch in word)) or word in stop:
            continue
        words.append(singular(word) if fold_plurals else word)
    return list(dict.fromkeys(words))


def search_parts(text: str, query: str, *, limit: int | None = 3, stop: set[str] | frozenset[str] = frozenset()) -> list[Part]:
    """The sections that best match ``query`` (rarer words count more), or with no ``limit`` all that match."""
    parts = split_parts(text)
    words = terms(query, stop=stop)
    if not words:
        return []
    lowered = [p.text.lower() + "\n" + p.label.lower() for p in parts]
    scored = []
    for index, body in enumerate(lowered):
        score = 0.0
        for word in words:
            hits = body.count(word)
            if hits:
                spread = sum(1 for other in lowered if word in other)
                score += (1 + math.log(hits)) * math.log(1 + len(parts) / spread)
        if score:
            scored.append((score, -index, parts[index]))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in scored[:limit]]


_TYPED_AMOUNT = when_used(r"[-(]?(?:US\$|[$€£])?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?\)?", re.I)
# Letters whose mark isn't a separate accent, and the quotation marks and dashes Word types by itself.
_LETTER_TYPED_AS = dict(zip("łŁøØđĐħĦı’‘ʼ“”–—‑", "lLoOdDhHi'''\"\"---"))
_NOT_ASCII = when_used(r"[^\x00-\x7f]")
# The lines a file's text has where part of the file was not read.
_LEFT_OUT = when_used(
    r"^\[(?:CloseDesk stopped reading here|CloseDesk (?:hasn't|didn't) read scanned|CloseDesk read the first \d|\d+ more rows not shown|More slides not shown"
    r"|The workbook has \d+ sheets; CloseDesk read|Columns [A-Z]+–[A-Z]+ not shown)", re.M
)


def read_in_part(text: str) -> bool:
    """Whether the file has more than CloseDesk read of it: rows, columns, sheets, slides, pages or its end."""
    return bool(_LEFT_OUT.search(text or ""))


@dataclass
class Found:
    """What "Find in this file" found: the sections (their numbers in ``split_parts``) that hold what was typed as it is
    or, when none does (``whole`` false), every word of it; and the pattern of what to mark in them."""

    hits: list[int]
    whole: bool
    pattern: re.Pattern

    def pieces(self, text: str) -> list[tuple[str, bool]]:
        """``text`` in pieces, each with whether it is one to mark."""
        pieces, at = [], 0
        for match in self.pattern.finditer(_plain(text)):
            pieces += [(text[at : match.start()], False), (text[match.start() : match.end()], True)]
            at = match.end()
        return [(piece, hit) for piece, hit in [*pieces, (text[at:], False)] if piece]


def _plain_letter(letter: str) -> str:
    if letter in _LETTER_TYPED_AS:
        return _LETTER_TYPED_AS[letter]
    base = "".join(c for c in unicodedata.normalize("NFKD", letter) if not unicodedata.combining(c)) if letter.isalpha() else ""
    return base if len(base) == 1 else letter


def _plain(text: str) -> str:
    """Text as a find compares it: "Muller" finds "Müller" and "O'Brien" finds "O’Brien". A letter for a letter, so what
    is found is marked in the text as it is."""
    return text if text.isascii() else _NOT_ASCII.sub(lambda m: _plain_letter(m[0]), text)


def find_in_parts(parts: list[Part], typed: str) -> Found | None:
    """Find what was typed in a file's sections: a find, not a search by meaning, so every section that holds it and no
    other. The workspace's reader finds the same way (static/ui/find.js). None when nothing was typed."""
    words = _plain(typed).split()
    if not words:
        return None
    patterns = [_word_pattern(word) for word in words]
    # The heading of a section counts too ("page 3", a sheet's name), but figures alone aren't its cell range.
    named = any(ch.isalpha() for ch in typed)
    texts = [(_plain(part.text), _plain(part.label) if named else "") for part in parts]

    def having(tests: list[str]) -> list[int]:
        found = [re.compile(test, re.I) for test in tests]
        return [i for i, (text, label) in enumerate(texts) if all(test.search(text) or test.search(label) for test in found)]

    phrase = r"[\s|]+".join(patterns)
    hits = having([phrase])
    if hits or len(words) == 1:
        return Found(hits, True, re.compile(phrase, re.I))
    return Found(having(patterns), False, re.compile("|".join(patterns), re.I))


def _word_pattern(word: str) -> str:
    """A word as a pattern. An amount is found however it is written: 12850, 12,850 and $12,850.00 are one; typed
    without cents, with any cents. Figures alone may also be part of a longer number (an invoice's)."""
    amount = _TYPED_AMOUNT.fullmatch(word)
    if not amount:
        return re.escape(word)
    whole, cents = amount.group(1).replace(",", ""), amount.group(2)
    grouped = re.sub(r"\B(?=(?:\d{3})+$)", "[,.'\u00a0\u202f]?", whole)
    if cents is None:
        after = r"(?:[.,]\d{1,2})?"
    elif cents.strip("0"):
        after = rf"[.,]{cents[0] + cents[1:].rstrip('0')}0?"
    else:
        after = "(?:[.,]00?)?"
    written = rf"(?<!\d)(?<!\d[.,]){grouped}{after}(?!\d)(?![.,]\d)"
    return f"(?:{written}|{re.escape(word)})" if word == whole else written


def excerpt(text: str, query: str, size: int) -> str:
    """At most ``size`` characters: the whole text if it fits, else its section list, its opening, and the matching sections."""
    text = (text or "").strip()
    if len(text) <= size:
        return text
    parts = split_parts(text)
    lines = []
    if len(parts) > 1:
        labels = [part.label for part in parts[:12]] + ([f"… {len(parts) - 12} more"] if len(parts) > 12 else [])
        lines.append("Sections: " + " / ".join(labels))
    room = size - sum(len(line) + 1 for line in lines)
    matches = [part for part in search_parts(text, query, limit=3) if part.label != parts[0].label]
    opening_cap = room // 3 if matches else room
    shown: dict[str, str] = {}
    for part in matches:
        shown[part.label] = _clip(part, (room - opening_cap) // len(matches))
    used = sum(len(block) + 1 for block in shown.values())
    shown[parts[0].label] = _clip(parts[0], room - used)
    order = {part.label: index for index, part in enumerate(parts)}
    lines += [block for label, block in sorted(shown.items(), key=lambda item: order[item[0]]) if block]
    return "\n".join(lines)


def skim(parts: list[Part], room: int, *, tag: str = "", line_size: int = 240) -> str:
    """The lines that stand out from ``parts``, labelled by section, within ``room`` characters.

    Lines whose shape repeats (page headers, boilerplate, "Section 3.2: no exceptions…") are dropped, so what is
    left is what differs from page to page: findings, totals, names, dates. Sections take turns so a long file is
    covered end to end instead of only its first pages.
    """

    def shape(line: str) -> str:
        return re.sub(r"\d+", "#", line.lower()).strip()

    counts: dict[str, int] = {}
    for part in parts:
        for line in part.text.splitlines():
            counts[shape(line)] = counts.get(shape(line), 0) + 1
    standout = [
        [line.strip()[:line_size] for line in part.text.splitlines() if len(line.split()) >= 3 and counts[shape(line)] < 3]
        for part in parts
    ]
    chosen: list[list[str]] = [[] for _ in parts]
    used = 0
    for depth in range(max((len(lines) for lines in standout), default=0)):
        for index, lines in enumerate(standout):
            if depth >= len(lines):
                continue
            cost = len(lines[depth]) + 1 + (0 if chosen[index] else len(tag) + len(parts[index].label) + 3)
            if used + cost > room:
                return _skim_text(parts, chosen, tag)
            chosen[index].append(lines[depth])
            used += cost
    return _skim_text(parts, chosen, tag)


def _skim_text(parts: list[Part], chosen: list[list[str]], tag: str) -> str:
    return "\n".join(f"[{tag}{part.label}]\n" + "\n".join(lines) for part, lines in zip(parts, chosen) if lines)


def _clip(part: Part, room: int) -> str:
    head = f"[{part.label}]\n"
    if room - len(head) < 100:
        return ""
    if len(head) + len(part.text) <= room:
        return head + part.text
    return head + part.text[: room - len(head) - 2].rsplit(" ", 1)[0] + " …"


def locate(parts: list[Part], at: str) -> tuple[int, str] | None:
    """Where a citation points: the index of the section for "page 3", "slide 2", 'sheet "Staff"', a cell
    such as "Staff!C5" or "C5", and the line holding that cell ("" when the whole section is meant)."""
    at = re.sub(r"\s+", " ", (at or "").strip())[:120]
    if not at:
        return None
    cell = re.fullmatch(r"(?:['\"]?([^'\"!]+?)['\"]?!)?\$?([A-Za-z]{1,3})\$?(\d{1,6})", at)
    if cell and not re.fullmatch(r"(?i)(?:page|slide|part)\d+", at):
        sheet, ref = cell.group(1), f"{cell.group(2).upper()}{cell.group(3)}"
        holds = re.compile(rf"(?:^|\| ){ref}(?: \(|:)")
        for index, part in enumerate(parts):
            if sheet and not part.label.lower().startswith(f'sheet "{sheet.lower()}"'):
                continue
            line = next((line for line in part.text.splitlines() if holds.search(line)), None)
            if line is not None:
                return index, line
    wanted = at.lower()
    number = re.fullmatch(r"(page|slide|part) ?(\d+)", wanted)
    for index, part in enumerate(parts):
        label = part.label.lower()
        if label == wanted or (number and re.match(rf"{number.group(1)} {number.group(2)}\b", label)):
            return index, ""
    for index, part in enumerate(parts):
        if wanted in part.label.lower():
            return index, ""
    return None


def read_part(text: str, label: str) -> Part | None:
    """A section by its label ("page 3", "slide 2", "Budget", "part 4"), matched loosely."""
    parts = split_parts(text)
    wanted = re.sub(r"\s+", " ", (label or "").strip().lower())
    if len(wanted) > 1 and wanted[0] == wanted[-1] == '"':
        wanted = wanted[1:-1]
    if not wanted:
        return parts[0] if parts else None
    for part in parts:
        if part.label.lower() == wanted:
            return part
    number = re.fullmatch(r"(?:(page|slide|part)\s*)?(\d+)", wanted)
    if number:
        kind = number.group(1)
        for part in parts:
            if re.match(rf"(?:{kind or 'page|slide|part'}) {number.group(2)}\b", part.label.lower()):
                return part
        index = int(number.group(2)) - 1
        if not kind and 0 <= index < len(parts):
            return parts[index]
    # "Budget" or 'sheet "Budget"' is that sheet, not "Budget 2025" that merely starts the same way.
    for part in parts:
        name = part.label.lower()
        if name.startswith((wanted + " ", f'sheet "{wanted}"', f'{wanted}"')):
            return part
    for part in parts:
        if wanted in part.label.lower():
            return part
    return None


# Exact cells from the original workbook ------------------------------------------------------

# Not part of a longer name (LOG10, ATAN2, 1.5E10) or of a link to another workbook ([1]Sheet1!B2),
# and not a function's name (LOG10( ).
_FORMULA_REF = when_used(
    r"(?<![\w.\]!$'])(?:'((?:[^']|'')+)'!|([A-Za-z0-9_.]+)!)?\$?([A-Z]{1,3})\$?(\d+)(?::\$?([A-Z]{1,3})\$?(\d+))?(?![\w(!])"
)
_FORMULA_TEXT = when_used(r'"(?:[^"]|"")*"')
_FORMULA_LINK = when_used(r"'?\[[^\[\]]+\][^\[\]!(),;+\-*/^&=<>]*!\$?[A-Za-z_]*\$?\d*(?::\$?[A-Z]{1,3}\$?\d+)?")


class Books:
    """A workbook's values and formulas, loaded once for the tool calls of one question. ``read_cells`` only reads
    them; ``trace_cell`` and ``compare_columns`` make cells as they look (openpyxl does), so after one of them the
    next call loads the workbook afresh, as each call did on its own."""

    def __init__(self, data: bytes):
        self.data = data
        self._books: dict[bool, Any] = {}

    def book(self, *, values: bool):
        """The workbook with its saved values (``values``) or with its formulas."""
        if values not in self._books:
            from openpyxl import load_workbook

            self._books[values] = load_workbook(io.BytesIO(self.data), data_only=values)
        return self._books[values]

    def pair(self):
        return self.book(values=True), self.book(values=False)

    def used(self) -> None:
        """The workbooks were changed by looking: dropped."""
        for book in self._books.values():
            book.close()
        self._books.clear()


def read_cells(data: bytes, sheet: str, cells: str, *, limit: int = 200, books: Books | None = None) -> str:
    """Values and formulas for a range such as ``B2:D20`` on ``sheet`` (name or 1-based number). ``books``: the
    workbook already loaded for ``data``."""
    from openpyxl.utils import get_column_letter, range_boundaries

    if refused := _office_refusal(data, workbook=True):
        return refused
    held_books = books if books is not None else Books(data)
    values, formulas = held_books.pair()
    try:
        ws = _find_sheet(formulas, sheet)
        if ws is None:
            return f"No sheet called {sheet!r}. Sheets: " + ", ".join(f'"{s}"' for s in formulas.sheetnames)
        vs = values[ws.title]
        try:
            min_col, min_row, max_col, max_row = range_boundaries((cells or "A1:J40").replace("$", "").upper())
        except (ValueError, TypeError):
            return f"{cells!r} isn't a cell range. Use something like A1:F20."
        min_col, min_row = min_col or 1, min_row or 1
        asked = max_col or ws.max_column
        max_col = min(asked, min_col + MAX_COLUMNS - 1)
        max_row = min(max_row or ws.max_row, ws.max_row)
        lines = [f'Sheet "{ws.title}" {get_column_letter(min_col)}{min_row}:{get_column_letter(max_col)}{max_row}']
        if asked > max_col:
            lines.append(_columns_left_out(max_col + 1, asked))
        shown = 0
        held = _held(ws, min_col, min_row, max_col, max_row)
        held_values = _held(vs, min_col, min_row, max_col, max_row)
        for r in sorted({r for r, _c in held} | {r for r, _c in held_values}):
            row = []
            for c in range(min_col, max_col + 1):
                raw = getattr(held.get((r, c)), "value", None)
                value = getattr(held_values.get((r, c)), "value", None)
                if raw is None and value is None:
                    continue
                ref = f"{get_column_letter(c)}{r}"
                if formula := _formula(raw):
                    row.append(f"{ref}: {_fmt(value)} ({formula})" if value is not None else f"{ref}: {formula}")
                else:
                    row.append(f"{ref}: {_fmt(value if value is not None else raw)}")
            if row:
                lines.append(" | ".join(row))
                shown += 1
                if shown >= limit:
                    lines.append(f"[Stopped at row {r}; ask for the next range.]")
                    break
        if shown == 0:
            lines.append("(these cells are empty)")
        return "\n".join(lines)
    finally:
        if books is None:
            held_books.used()


def _held(ws, min_col: int, min_row: int, max_col: int, max_row: int) -> dict:
    """The cells of a range the sheet holds, by (row, column) in order, without making a cell for every
    empty address in it as ``ws.cell`` does: a sheet formatted down to row 1,048,576 would take minutes."""
    return {
        key: cell
        for key, cell in sorted(ws._cells.items())
        if min_row <= key[0] <= max_row and min_col <= key[1] <= max_col
    }


MAX_TRACED = 80  # lines


def trace_cell(data: bytes, sheet: str, cell: str, *, depth: int = 2, books: Books | None = None) -> str:
    """A cell's formula and the cells it depends on, ``depth`` levels down. ``books``: as for ``read_cells``."""
    if refused := _office_refusal(data, workbook=True):
        return refused
    held_books = books if books is not None else Books(data)
    values, formulas = held_books.pair()
    try:
        ws = _find_sheet(formulas, sheet)
        if ws is None:
            return f"No sheet called {sheet!r}. Sheets: " + ", ".join(f'"{s}"' for s in formulas.sheetnames)
        ref = (cell or "").replace("$", "").upper().strip()
        if not re.fullmatch(r"[A-Z]{1,3}\d+", ref):
            return f"{cell!r} isn't a single cell. Use something like C12."
        for levels in range(max(1, depth), 0, -1):
            lines: list[str] = []
            _trace(formulas, values, ws.title, ref, levels, 0, lines, set())
            if len(lines) <= MAX_TRACED:
                break
        # Every input of one level, rather than all that feeds the first ones and nothing of the last.
        if len(lines) > MAX_TRACED:
            lines = [*lines[:MAX_TRACED], f"[Stopped here: {ws.title}!{ref} uses more cells than these. Read its formula for the rest.]"]
        elif levels < depth:
            lines.append("[Only the cells it uses itself are listed: with what feeds each of them it is too long. Trace one of them to see its own.]")
        return "\n".join(lines)
    finally:
        held_books.used()


def compare_columns(data: bytes, sheet: str, first: str, second: str, *, limit: int = 40, books: Books | None = None) -> str:
    """How each row changes from column ``first`` to ``second`` (letters or header text), biggest increase first.
    A new or dropped line, blank in one of them, counts from or to 0; a row that can't be compared is named.
    ``books``: as for ``read_cells``."""
    from openpyxl.utils import get_column_letter

    from controller_inbox import table_lookup  # which reads this module's text

    if refused := _office_refusal(data, workbook=True):
        return refused
    held_books = books if books is not None else Books(data)
    book = held_books.book(values=True)
    try:
        ws = _find_sheet(book, sheet)
        if ws is None:
            return f"No sheet called {sheet!r}. Sheets: " + ", ".join(f'"{s}"' for s in book.sheetnames)
        found = _columns(ws, first, second)
        if isinstance(found, str):
            return found
        header, a, b = found
        both: list[tuple[int, list[str], Any, Any]] = []
        left_out: list[str] = []
        for r in range(header + 1, ws.max_row + 1):
            old, new = ws.cell(r, a).value, ws.cell(r, b).value
            if not (_is_number(old) or _is_number(new)):
                continue
            words = [str(ws.cell(r, c).value).strip() for c in range(1, min(a, b)) if isinstance(ws.cell(r, c).value, str)]
            words = [word for word in words if word]
            unread = next((c for c, value in ((a, old), (b, new)) if not _is_number(value) and not _is_blank(value)), None)
            unsaved = next((c for c, value in ((a, old), (b, new)) if value is None and _formula_at(held_books, ws.title, r, c)), None)
            if unread or unsaved:
                why = f"{_fmt(ws.cell(r, unread).value)[:40]!r} in {get_column_letter(unread)}" if unread else f"a formula saved without its value in {get_column_letter(unsaved)}"
                left_out.append(f"{' · '.join(words) or f'row {r}'} (row {r}): {why}")
                continue
            both.append((r, words, None if _is_blank(old) else old, None if _is_blank(new) else new))
        if not both:
            return (
                f"No rows on \"{ws.title}\" have numbers in both {get_column_letter(a)} and {get_column_letter(b)}. "
                "If they are formulas, the file may have been saved without values: open and save it in Excel."
            )
        are_totals = table_lookup.total_rows([(words, [old, new]) for _r, words, old, new in both])
        rows, totals = [], []
        for (r, words, old, new), total in zip(both, are_totals):
            (totals if total else rows).append(((new or 0) - (old or 0), r, " · ".join(words) or f"row {r}", old, new))

        def name(col: int) -> str:
            head = ws.cell(header, col).value if header else None
            return f"{get_column_letter(col)} “{_fmt(head)}”" if head is not None else get_column_letter(col)

        rows.sort(key=lambda row: row[0], reverse=True)
        lines = [f'Sheet "{ws.title}": {name(a)} → {name(b)}, {len(rows)} {"row" if len(rows) == 1 else "rows"}, biggest increase first']
        if rows:
            up = f"Biggest increase: {rows[0][2]}." if rows[0][0] > 0 else "Nothing went up."
            down = f"Biggest decrease: {rows[-1][2]}." if rows[-1][0] < 0 else "Nothing went down."
            lines.append(f"{up} {down}")
        if one_sided := sum(old is None or new is None for _diff, _r, _label, old, new in rows):
            lines.append(f"{one_sided} {'row is' if one_sided == 1 else 'rows are'} blank in one of the two columns; the blank counts as 0.")
        if left_out:
            shown = "; ".join(left_out[:5]) + (f"; and {len(left_out) - 5} more" if len(left_out) > 5 else "")
            lines.append(f"Not compared, for want of a number in both: {shown}.")
        lines += [_change_line(*row) for row in rows[:limit]]
        if len(rows) > limit:
            lines.append(f"… {len(rows) - limit} more rows")
        if totals:
            lines += ["Total rows:"] + [_change_line(*row) for row in totals]
        return "\n".join(lines)
    finally:
        held_books.used()


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_blank(value) -> bool:
    """An empty cell, or the dash typed in for "none"."""
    return value is None or (isinstance(value, str) and value.strip() in {"", "-", "–", "—"})


def _formula_at(books: Books, sheet: str, row: int, col: int) -> bool:
    raw = books.book(values=False)[sheet].cell(row, col).value
    return bool(_formula(raw)) or (isinstance(raw, str) and raw.startswith("="))


def _columns(ws, first: str, second: str):
    """(header row, first column, second column) from letters or header text, or a message saying what's there."""
    from openpyxl.utils import column_index_from_string

    headers: dict[str, tuple[int, int]] = {}
    in_row: dict[int, dict[str, tuple[int, int]]] = {}
    for r in range(1, min(ws.max_row, 10) + 1):
        for c in range(1, min(ws.max_column, 60) + 1):
            value = ws.cell(r, c).value
            if isinstance(value, str) and value.strip():
                headers.setdefault(value.strip().lower(), (r, c))
                in_row.setdefault(r, {}).setdefault(value.strip().lower(), (r, c))
    # The row that has both names in two columns is the header, not a title above it ("FY26 Budget vs Actual").
    asked = [(wanted or "").strip().strip("'\"").lower() for wanted in (first, second)]

    def letters(text: str) -> bool:
        """Whether ``text`` names one of the sheet's columns by its letters: "C", not "Jan" on a sheet of ten."""
        return bool(re.fullmatch(r"[a-z]{1,3}", text)) and column_index_from_string(text.upper()) <= max(ws.max_column, 26)

    for exact in (True, False):
        for heads in in_row.values():
            hits = [heads.get(text) if exact or letters(text) else _header_like(heads, text) for text in asked]
            if all(hits) and hits[0] != hits[1]:
                return hits[0][0], hits[0][1], hits[1][1]
    picked = []
    for wanted in (first, second):
        text = (wanted or "").strip().strip("'\"")
        # A header that is exactly this text wins over reading it as column letters ("Jan", "Qty", "Net").
        hit = headers.get(text.lower())
        if hit is None and letters(text.lower()):
            picked.append((None, column_index_from_string(text.upper())))
            continue
        hit = hit or _header_like(headers, text.lower())
        if hit is None:
            shown = ", ".join(f'"{head}"' for head in list(headers)[:20])
            return f"No column called {wanted!r}. Give column letters like C and D, or one of these headers: {shown}"
        picked.append(hit)
    rows = [r for r, _c in picked if r is not None]
    if rows:
        header = max(rows)
    else:
        header = next((r for r in range(1, min(ws.max_row, 10) + 1) if all(isinstance(ws.cell(r, c).value, str) for _r, c in picked)), 0)
    return header, picked[0][1], picked[1][1]


def _header_like(heads: dict[str, tuple[int, int]], text: str) -> tuple[int, int] | None:
    return heads.get(text) or next((spot for head, spot in heads.items() if text and text in head), None)


def _change_line(diff, row: int, label: str, old, new) -> str:
    sign = "+" if diff >= 0 else "−"
    pct = f" ({sign}{abs(diff / old * 100):.1f}%)" if old else ""
    was, now = ("blank" if value is None else _fmt(value) for value in (old, new))
    return f"{label} (row {row}): {was} → {now}, {sign}{_fmt(abs(diff))}{pct}"


def _trace(formulas, values, sheet: str, ref: str, depth: int, level: int, lines: list[str], seen: set) -> None:
    from openpyxl.utils import range_boundaries, get_column_letter

    key = (sheet, ref)
    if key in seen or len(lines) > MAX_TRACED:
        return
    seen.add(key)
    raw = _formula(formulas[sheet][ref].value) or formulas[sheet][ref].value
    value = values[sheet][ref].value
    indent = "  " * level
    where = f"{sheet}!{ref}"
    if isinstance(raw, str) and raw.startswith("="):
        shown = f" = {_fmt(value)}" if value is not None else ""
        lines.append(f"{indent}{where}{shown} ← {raw}")
        if level >= depth:
            return
        formula = _FORMULA_TEXT.sub('""', raw[1:])
        for link in dict.fromkeys(_FORMULA_LINK.findall(formula)):
            lines.append(f"{indent}  {link}: in another workbook, not in this file")
        for match in _FORMULA_REF.finditer(formula):
            target = (match.group(1) or match.group(2) or sheet).replace("''", "'")
            if target not in formulas.sheetnames:
                continue
            start = f"{match.group(3)}{match.group(4)}"
            if match.group(5):
                end = f"{match.group(5)}{match.group(6)}"
                min_col, min_row, max_col, max_row = range_boundaries(f"{start}:{end}")
                # Only the part the sheet uses: an old lookup's A1:Z65536 is a few hundred cells, not 1.7 million.
                used = values[target]
                max_col, max_row = min(max_col, used.max_column), min(max_row, used.max_row)
                count = max(0, max_col - min_col + 1) * max(0, max_row - min_row + 1)
                if count > 12:
                    filled = [c.value for c in _held(used, min_col, min_row, max_col, max_row).values() if c.value is not None]
                    numbers = [v for v in filled if isinstance(v, (int, float)) and not isinstance(v, bool)]
                    lines.append(
                        f"{indent}  {target}!{start}:{end}: {len(filled)} filled cells"
                        + (f", {len(numbers)} numbers adding to {_fmt(sum(numbers))}" if numbers else "")
                    )
                    continue
                for r in range(min_row, max_row + 1):
                    for c in range(min_col, max_col + 1):
                        _trace(formulas, values, target, f"{get_column_letter(c)}{r}", depth, level + 1, lines, seen)
            else:
                _trace(formulas, values, target, start, depth, level + 1, lines, seen)
    else:
        lines.append(f"{indent}{where} = {_fmt(value if value is not None else raw) or '(empty)'}")


def _find_sheet(book, sheet: str):
    name = (sheet or "").strip().strip("'\"")
    if not name:
        return book.worksheets[0]
    for ws in book.worksheets:
        if ws.title.lower() == name.lower():
            return ws
    if name.isdecimal() and 1 <= int(name) <= len(book.worksheets):
        return book.worksheets[int(name) - 1]
    for ws in book.worksheets:
        if name.lower() in ws.title.lower():
            return ws
    return None
