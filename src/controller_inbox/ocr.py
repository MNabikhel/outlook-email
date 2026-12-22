"""Text from scanned pages and pictures, read on this computer.

RapidOCR (``pip install -e ".[ocr]"``, which the launchers do) needs no separate program.
A Tesseract install with ``pytesseract`` is used when RapidOCR isn't there.
"""

from __future__ import annotations

import importlib.util
import io
import re
import shutil
import sys
import threading

from controller_inbox.patterns import when_used

MAX_CHARS = 20_000
# A letter-size page scanned at 600 dpi is 34 million pixels. A picture far larger than any scan (a small file can
# declare a huge blank picture) would take gigabytes of memory to read, so it isn't.
MAX_PIXELS = 80_000_000

_engine = None
_engine_lock = threading.Lock()


def engine_name() -> str:
    """Which OCR engine CloseDesk can use, or "" when none is installed."""
    if importlib.util.find_spec("rapidocr_onnxruntime") is not None:
        return "RapidOCR"
    if importlib.util.find_spec("pytesseract") is not None and shutil.which("tesseract"):
        return "Tesseract"
    return ""


def missing_note(version: tuple[int, int] | None = None, *, why_only: bool = False) -> str:
    """What Settings says when no OCR engine is found: what to do, with nothing to type (``why_only``: without the
    first sentence, for a line that already says scans aren't read). The launcher adds the OCR reader where it is built
    for the Python (not yet 3.13 or newer), trying once for each set-up; a new set-up (no .venv folder) tries again."""
    version = version or sys.version_info[:2]
    if version >= (3, 13):
        why = ("The OCR reader isn't built for this version of Python yet. It works with Python 3.11 and 3.12: install "
               "Python 3.12.10 (the last 3.12 with an installer on python.org), delete the .venv folder in the CloseDesk folder and open CloseDesk again.")
    else:
        why = ("The OCR reader couldn't be added on this computer. To try again, delete the .venv folder in the "
               "CloseDesk folder and open CloseDesk again.")
    return why if why_only else f"Scanned PDFs and pictures can't be read yet. {why}"


# Pages read from one TIFF; a fax or a scanner's batch is a few, past this it is not a document to read whole.
MAX_PICTURE_PAGES = 200
NOT_WHOLE = "(this page couldn't be read: the file is damaged or cut short)"


def picture_pages(data: bytes) -> int:
    """How many pages a picture holds: a TIFF can hold several (a fax, a scanner's batch); any other picture,
    an animated GIF's frames included, is one page."""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as image:
            frames = getattr(image, "n_frames", 1) if image.format == "TIFF" else 1
    except Exception:
        return 1
    return max(1, min(frames, MAX_PICTURE_PAGES))


def picture_page(data: bytes, page: int) -> bytes:
    """Page ``page`` (from 1) of a picture, as a picture of its own (a PNG), turned as its EXIF tag says."""
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(data)) as image:
        image.seek(page - 1)
        frame = ImageOps.exif_transpose(image)
        frame = frame if frame.mode in {"1", "L", "RGB", "RGBA"} else frame.convert("RGB")
    out = io.BytesIO()
    frame.save(out, "PNG")
    return out.getvalue()


def image_text(data: bytes) -> str:
    """The text in a picture, top to bottom, or "" when it has none or no OCR engine is installed. A TIFF of
    several pages is read page by page, each under its ``[page N]`` mark, as a PDF's pages are."""
    from controller_inbox import long_scans  # here: it imports this module

    pages = picture_pages(data) if engine_name() else 1
    if pages > 1:
        read, waiting, broken = [], [], 0
        for page in range(1, pages + 1):
            if page > 1 and (waiting or long_scans.over(page - 1)):  # other mail is waiting
                waiting.append(page)
                read.append(long_scans.NOT_YET)
                continue
            try:
                read.append(_page_text(picture_page(data, page)))
            except Exception:  # cut short on its way, say: the pages before it still count
                broken += 1
                read.append(NOT_WHOLE)
        if broken == pages:
            return ""
        return "\n\n".join([*long_scans.notes(waiting, []), *(f"[page {page}]\n{text or '(no text on this page)'}" for page, text in enumerate(read, start=1))])
    return _page_text(data)


def _upright(data: bytes) -> bytes:
    """The picture turned as its EXIF tag says to view it (a phone stores the pixels as the sensor saw them), as
    vision.render turns it for the Page tab; the picture itself when it needn't be turned."""
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(data)) as image:
        if image.getexif().get(0x0112, 1) in (0, 1):
            return data
        turned = ImageOps.exif_transpose(image)
        if turned.mode not in {"1", "L", "RGB", "RGBA"}:
            turned = turned.convert("RGB")
        out = io.BytesIO()
        turned.save(out, "PNG")
    return out.getvalue()


def _page_text(data: bytes) -> str:
    name = engine_name()
    try:
        if name and _pixels(data) > MAX_PIXELS:
            return ""
        if name:
            data = _upright(data)
        if name == "RapidOCR":
            return _rapid(data)
        if name == "Tesseract":
            return _tesseract(data)
    except Exception:
        return ""
    return ""


def _pixels(data: bytes) -> int:
    """The picture's size in pixels, read from its header without unpacking it."""
    from PIL import Image

    with Image.open(io.BytesIO(data)) as image:
        return image.width * image.height


def _rapid_engine():
    """RapidOCR, its threads asleep between two pieces of work. As it comes they wait for the next one at full speed: a page
    took over three times the processor's work for the same text, and twice as long beside a busy Excel."""
    from rapidocr_onnxruntime import RapidOCR
    from rapidocr_onnxruntime.utils import infer_engine

    usual = getattr(infer_engine, "SessionOptions", None)
    if usual is None:  # a later version, made otherwise: as it comes
        return RapidOCR()

    def asleep():
        options = usual()
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        options.add_session_config_entry("session.inter_op.allow_spinning", "0")
        return options

    infer_engine.SessionOptions = asleep  # RapidOCR has no setting for it
    try:
        return RapidOCR()
    finally:
        infer_engine.SessionOptions = usual


def _read(data: bytes):
    """RapidOCR's lines for the picture (box, text, score, and each character's box), one read at a time."""
    global _engine
    with _engine_lock:
        if _engine is None:
            _engine = _rapid_engine()
        result, _elapsed = _engine(data, return_word_box=True)
    return result


def line_boxes(data: bytes) -> list[dict] | None:
    """Where on the picture each phrase was read, for showing the reading over the page: {left, top, right,
    bottom (pixels), text, score (how sure RapidOCR is, 0 to 1)}, split at column gaps as ``image_text`` splits
    them. None when RapidOCR isn't installed (Tesseract's reading keeps no score per line here)."""
    if engine_name() != "RapidOCR" or _pixels(data) > MAX_PIXELS:
        return None
    out = []
    for line in _read(data) or []:
        bottom = max(point[1] for point in line[0])
        score = float(line[2]) if len(line) > 2 and isinstance(line[2], (int, float)) else None
        for top, left, right, text in map(_prepared, _cells(line)):
            if text:
                out.append({"left": left, "top": top, "right": right, "bottom": float(bottom), "text": text, "score": score})
    # Figures read as the page's text reads them, by the column they are in.
    for region, cell in zip(out, _commas([(r["top"], r["left"], r["right"], r["text"]) for r in out])):
        region["text"] = cell[3]
    return out


def _quarters(image, lines: list) -> int:
    """How many quarter turns to the left set the page upright: a sheet fed sideways or upside down has its longest lines
    of text running that way, as RapidOCR's own check of each line tells. 0 when most of them are level."""
    import numpy as np

    crops_of, look = getattr(_engine, "get_crop_img_list", None), getattr(_engine, "text_cls", None)
    if crops_of is None or look is None or len(lines) < 4:
        return 0
    boxes = sorted((np.array(line[0], dtype=np.float32) for line in lines), key=lambda box: -max(np.ptp(box[:, 0]), np.ptp(box[:, 1])))[:15]
    crops = crops_of(np.array(image), boxes)  # each set level: a tall one by a quarter turn to the left
    turns = [(np.ptp(box[:, 1]) >= 1.5 * np.ptp(box[:, 0])) + 2 * (label == "180") for box, (label, _sure) in zip(boxes, look(crops)[1])]
    most = max(set(turns), key=turns.count)
    return int(most) if turns.count(most) > 0.6 * len(turns) else 0


def _rapid(data: bytes) -> str:
    from PIL import Image

    result = _read(data)
    image = Image.open(io.BytesIO(data)).convert("RGB")
    if turn := _quarters(image, result or []):
        image = image.rotate(90 * turn, expand=True)
        out = io.BytesIO()
        image.save(out, "PNG")
        result = _read(out.getvalue())
    hits = [cell for line in result or [] for cell in _cells(line)]
    hits += _missed_lines(_engine, image, hits)
    hits = [_reread_empty_parens(_engine, image, hit) for hit in hits]
    hits = _level(hits, result or [])
    return "\n".join(line for line in _rows(hits) if line.strip())[:MAX_CHARS]


# A sheet fed straight is within this of level (a fifth of a degree); past MOST it isn't a tilted scan.
LEVEL = 0.0035
MOST_TILT = 0.12


def _tilt(lines: list) -> float:
    """How far the page's lines of text run downhill, across against down (0 for a level page): the middle slope of
    the boxes RapidOCR drew round them, each weighed by its width. A short box says too little to count."""
    slopes = []
    for line in lines:
        (ax, ay), (bx, by), (cx, cy), (dx, dy) = line[0]
        width = bx - ax
        if width > 4 * max(1.0, dy - ay):
            slopes.append(((by - ay + cy - dy) / (2 * width), width))
    slopes.sort()
    if len(slopes) < 4:
        return 0.0
    half, seen = sum(width for _slope, width in slopes) / 2, 0.0
    middle = 0.0
    for slope, width in slopes:
        seen += width
        if seen >= half:
            middle = slope
            break
    agree = sum(width for slope, width in slopes if abs(slope - middle) <= 0.006)
    return middle if LEVEL <= abs(middle) <= MOST_TILT and agree >= 0.6 * 2 * half else 0.0


def _level(hits: list[tuple], lines: list) -> list[tuple]:
    """The cells where they would be on a sheet fed straight: a page scanned one degree off has the end of each line
    higher or lower than its start by more than a line's height, and its figures would join the next line's."""
    tilt = _tilt(lines)
    if not tilt:
        return hits
    # A box's top is its highest corner: the right one on a page that runs uphill.
    corners = {}
    for line in lines:
        for cell in _cells(line):
            corners[cell[:3]] = (line[0][0][1] + line[0][1][1] - tilt * (line[0][0][0] + line[0][1][0])) / 2
    out = []
    for top, left, right, text in hits:
        level = corners.get((top, left, right), top - tilt * (left if tilt > 0 else right))
        out.append((level, left + tilt * top, right + tilt * top, text))
    return out


# On JPEG scans RapidOCR tends to drop spaces ("Duedate:15October2026"); put back the ones that are certain.
_JOINS = when_used(r"(?<=[A-Za-z][a-z]{2})(?=\d)|(?<=\d)(?=[A-Z][a-z]{2})|(?<=[A-Za-z]:)(?=\w)")
# ...and to read the O of October as a zero once the space is gone: "150ctober", "200ct 2026".
_OCTOBER = when_used(r"(?<![\d.,$])([1-9]|[12]\d|3[01])0(?=ctober|ct\.?\s*\d{4})")


def _already(text: str, known: list[str]) -> bool:
    """True when this line is the same text already read, not a longer line that merely contains it."""
    plain = _plain(text)
    for other in known:
        if plain == other:
            return True
        short, long = sorted((plain, other), key=len)
        if len(short) > 20 and short in long and len(short) >= 0.8 * len(long):
            return True
    return False


def _usable(text: str) -> bool:
    """Drop a second-pass line that is only scattered one-letter noise."""
    words = [word for word in re.split(r"\s+", text.strip()) if word]
    if len(_plain(text)) < 8 or not words:
        return False
    return sum(len(word) >= 3 for word in words) >= max(1, len(words) // 3)


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _cells(line) -> list[tuple[float, float, float, str]]:
    """One box per phrase. A wide gap inside a line is the next column, not a word space."""
    box = line[0]
    top = min(point[1] for point in box)
    chars = line[4] if len(line) > 5 and isinstance(line[4], list) else None
    boxes = line[3] if len(line) > 4 and isinstance(line[3], list) else None
    if not (chars and boxes and len(chars) == len(boxes)):
        left = min(point[0] for point in box)
        right = max(point[0] for point in box)
        return [(top, left, right, str(line[1]))]

    def left_of(item) -> float:
        return min(point[0] for point in item)

    def right_of(item) -> float:
        return max(point[0] for point in item)

    cuts = [0]
    for index in range(1, len(chars)):
        if left_of(boxes[index]) - right_of(boxes[index - 1]) >= 28:
            cuts.append(index)
    cuts.append(len(chars))
    cells = []
    for start, end in zip(cuts, cuts[1:]):
        text = _open_gaps(chars[start:end], boxes[start:end])
        if text.strip():
            cells.append((top, left_of(boxes[start]), right_of(boxes[end - 1]), text))
    return cells or [(top, min(point[0] for point in box), max(point[0] for point in box), str(line[1]))]


def _rows(hits: list[tuple]) -> list[str]:
    """Put cells that share a baseline on one line, and name the column an amount sits in.

    A blank cell is written ``not listed`` under its own column. Leaving the slot out is what
    makes the next amount look like it belongs to the column before it. Each table on the page has
    its own columns and names: a row of headings over figures starts a new one.
    """
    cells = _commas([cell for cell in map(_prepared, hits) if cell[3]])
    ordered = sorted(cells, key=lambda hit: (hit[0], hit[1]))
    gaps = [b[0] - a[0] for a, b in zip(ordered, ordered[1:]) if 12 <= b[0] - a[0] <= 80]
    pitch = sorted(gaps)[len(gaps) // 2] if gaps else 22
    tolerance = max(6.0, pitch * 0.4)
    rows: list[list[tuple[float, float, float, str]]] = []
    anchors: list[float] = []
    for hit in ordered:
        if rows and hit[0] - anchors[-1] <= tolerance:
            rows[-1].append(hit)
        else:
            rows.append([hit])
            anchors.append(hit[0])
    rows = [_currency(row) for row in rows]
    heads = [index for index in range(len(rows)) if _heads_figures(rows, index) or _heads_values(rows, index)]
    lines = []
    for start, end in zip([0, *heads], [*heads, len(rows)]):
        head = rows[start] if start in heads else None
        block = rows[start:end]
        columns = _amount_columns(block, head)
        labels = _column_labels(rows, start, end, columns, head) if columns else []
        for index, row in enumerate(block):
            if columns:
                lines.append(_emit(row, columns, labels))
            elif index == 1 and head is not None and _heads_values(rows, start):
                lines.append(_named_values(head, row))
            else:
                lines.append(_plain_row(row))
    return lines


def _over(head: list[tuple[float, float, float, str]], cell: tuple[float, float, float, str]) -> int | None:
    """Which heading of the row ``head`` is printed over this cell: the one that shares most of its width."""
    shared = [(min(right, cell[2]) - max(left, cell[1]), index) for index, (_top, left, right, _text) in enumerate(head)]
    width, index = max(shared, default=(0.0, 0))
    return index if width > 0 else None


def _wordy(text: str) -> bool:
    """A cell that can be a heading: words, or a year; not an amount, a date, an ID or a dash."""
    text = text.strip()
    return bool(_YEAR.fullmatch(text)) or (len(re.findall(r"[A-Za-z]", text)) >= 2 and not _NIL.fullmatch(text))


def _heads_figures(rows: list[list[tuple[float, float, float, str]]], index: int) -> bool:
    """Whether a row is the headings of the figures under it: no amount of its own, and at least two of its cells
    over amounts in the next three rows ("Qty | Description | Price | Total")."""
    head = rows[index]
    if len(head) < 2 or not all(_wordy(cell[3]) for cell in head) or any(cell[3].rstrip().endswith(":") for cell in head):
        return False
    under = set()
    for row in rows[index + 1 : index + 4]:
        under |= {_over(head, cell) for cell in row if _is_amount(cell[3])}
    return len(under - {None}) >= 2


# A date with its day, as an invoice's box prints it; and a value with a figure in it (an ID, "Net 30").
_FULL_DATE = when_used(r"\d{1,4}[/.-]\d{1,2}[/.-]\d{2,4}|(?=.*[A-Za-z]{3})(?=.*\d{1,2}\b).*\b(?:19|20)\d{2}")


def _heads_values(rows: list[list[tuple[float, float, float, str]]], index: int) -> bool:
    """Whether a row is the names over one row of an invoice's details ("Invoice No. | Date | Terms | Due Date" over
    "KP-55120 | 09/01/2026 | Net 45 | 10/16/2026"): each value under a name of its own, one of them a date."""
    if index + 1 >= len(rows):
        return False
    head, row = rows[index], rows[index + 1]
    if len(head) < 3 or not 2 <= len(row) <= len(head):
        return False
    if any(re.search(r"\d", cell[3]) or not _wordy(cell[3]) or cell[3].rstrip().endswith(":") for cell in head):
        return False
    under = [_over(head, cell) for cell in row]
    if None in under or len(set(under)) != len(under):
        return False
    return any(_FULL_DATE.fullmatch(cell[3].strip()) for cell in row) and 2 * sum(bool(re.search(r"\d", cell[3])) for cell in row) >= len(row)


def _named_values(head: list[tuple[float, float, float, str]], row: list[tuple[float, float, float, str]]) -> str:
    names = sorted(head, key=lambda hit: hit[1])
    placed = {_over(names, cell): cell[3] for cell in row}
    return " | ".join(f"{name[3]}: {placed.get(index, 'not listed')}" for index, name in enumerate(names))


# A figure with one dot before its last three digits: 412.600 gallons, or 7,792 with its comma read as a dot.
_DOTTED = when_used(r"\(?[$€£]?(\d{1,3}(?:,\d{3})*)\.(\d{3})\)?")
_THOUSANDS = when_used(r"[-−]?\(?[$€£]?\d{1,3}(?:,\d{3})+\)?")


def _commas(cells: list[tuple[float, float, float, str]]) -> list[tuple[float, float, float, str]]:
    """A dot before three digits is a comma misread when the figures printed above and below it are whole thousands
    ("28,412,414" over "7.792"). A column of quantities or rates (412.600 gallons at 3.459) keeps its decimals."""
    figures = [cell for cell in cells if _is_amount(cell[3])]
    out = []
    for top, left, right, text in cells:
        if _DOTTED.fullmatch(text) and not text.lstrip("($€£").startswith("0"):
            column = [other[3] for other in figures if other[1] < right and other[2] > left]
            whole = sum(bool(_THOUSANDS.fullmatch(other)) for other in column)
            dotted = sum(bool(_DOTTED.fullmatch(other)) for other in column)
            if whole >= 2 and whole >= dotted and not any("." in other and not _DOTTED.fullmatch(other) for other in column):
                text = text.replace(".", ",")
        out.append((top, left, right, text))
    return out


def _prepared(hit: tuple) -> tuple[float, float, float, str]:
    """Polish one cell. A test hit without a right edge gets one from its text width."""
    if len(hit) == 4:
        top, left, right, text = hit
    else:
        top, left, text = hit
        right = left + max(16.0, 7.5 * len(text))
    text = _tidied(str(text)).strip()
    return float(top), float(left), float(right), text


def _plain_row(row: list[tuple[float, float, float, str]]) -> str:
    cells = sorted(row, key=lambda hit: hit[1])
    texts = [text for _top, _left, _right, text in cells if text]
    if any(any(ch.isdigit() for ch in text) for text in texts):
        texts = ["$" if text in {"S", "s"} else text for text in texts]
    return " ".join(texts)


def _currency(row: list[tuple[float, float, float, str]]) -> list[tuple[float, float, float, str]]:
    """A lone S just left of a figure is the dollar sign."""
    ordered = sorted(row, key=lambda hit: hit[1])
    out: list[tuple[float, float, float, str]] = []
    index = 0
    while index < len(ordered):
        top, left, right, text = ordered[index]
        nxt = ordered[index + 1] if index + 1 < len(ordered) else None
        if text in {"$", "S", "s"} and nxt and _is_amount(nxt[3]) and nxt[1] - right <= 36:
            mark = "$"
            amount = nxt[3] if nxt[3].startswith("$") else f"{mark}{nxt[3]}"
            out.append((nxt[0], left, nxt[2], amount))
            index += 2
            continue
        out.append((top, left, right, "$" if text in {"S", "s"} and _row_has_amount(ordered) else text))
        index += 1
    return out


def _row_has_amount(row: list[tuple[float, float, float, str]]) -> bool:
    return any(_is_amount(text) for _t, _l, _r, text in row)


_AMOUNT = when_used(r"^[-−]?[$€£]?[-−]?\(?\d[\d,.]*%?\)?$")
_YEAR = when_used(r"^(?:19|20)\d{2}$")


def _is_amount(text: str) -> bool:
    return bool(_AMOUNT.fullmatch(text.replace(" ", ""))) and not _YEAR.fullmatch(text.strip())


def _amount_columns(rows: list[list[tuple[float, float, float, str]]], head: list[tuple[float, float, float, str]] | None = None) -> list[float]:
    """Right edges where amounts stack often enough to be a column, left to right. Under a row of headings, amounts
    under two of them are two columns however close, and one or two amounts are a column when a heading is over them."""
    amounts = sorted((cell for row in rows for cell in row if _is_amount(cell[3])), key=lambda cell: cell[2])
    rights = [cell[2] for cell in amounts]
    if len(rights) < (2 if head else 6):
        return []
    gaps = [b - a for a, b in zip(rights, rights[1:]) if b > a]
    typical = sorted(gaps)[len(gaps) // 2] if gaps else 40
    cut = max(36.0, typical * 0.55)
    over = [_over(head, cell) if head else None for cell in amounts]
    clusters: list[list[int]] = [[0]]
    for index in range(1, len(rights)):
        named = {over[i] for i in clusters[-1]} - {None}
        apart = over[index] is not None and named and over[index] not in named
        if rights[index] - rights[index - 1] <= cut and not apart:
            clusters[-1].append(index)
        else:
            clusters.append([index])

    def headed(cluster: list[int]) -> bool:
        """A heading of its own over these amounts, and no words under it (a number among the descriptions)."""
        names = {over[i] for i in cluster} - {None}
        if len(names) != 1:
            return False
        name = names.pop()
        if any(name in {over[i] for i in other} for other in clusters if other is not cluster):
            return False
        return not any(_over(head, cell) == name for row in rows if row is not head for cell in row if _wordy(cell[3]) and not _YEAR.fullmatch(cell[3]))

    columns = [sum(rights[i] for i in cluster) / len(cluster) for cluster in clusters if len(cluster) >= 3 or (head and headed(cluster))]
    return columns if len(columns) >= 2 else []


# A full date, an ID or a label ending in ":" is one of a page's details, not a heading over a table's columns.
_HEAD_FIGURES = when_used(
    r"(?i)\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s*\d{0,2}\b|\b(?:19|20)\d{2}\b|\b(?:q|fy)\s?\d+\b|\b\d+(?:st|nd|rd|th)?[\s-]+(?:weeks?|months?|days?|years?|quarter)\b"
)


def _names_columns(row: list[tuple[float, float, float, str]]) -> bool:
    return all(not cell[3].rstrip().endswith(":") and not re.search(r"\d", _HEAD_FIGURES.sub(" ", cell[3])) for cell in row)


def _heading_rows(rows: list[list[tuple[float, float, float, str]]], start: int, end: int, columns: list[float], head) -> tuple[list[int], int]:
    """The rows that name the columns, top to bottom: the ones directly above the first row with an amount in a
    column, not the letterhead and the invoice's details further up. Also where the rows of figures begin."""
    ranges = _ranges(columns)

    def figures(row) -> bool:
        return any(_is_amount(text) and any(lo <= right <= hi for lo, hi in ranges) for _t, _l, right, text in row)

    first = start + 1 if head is not None else next((index for index in range(start, end) if figures(rows[index])), end)
    if first >= len(rows) or first == 0:
        return [], first
    tops = [min(cell[0] for cell in row) for row in rows]
    steps = sorted(b - a for a, b in zip(tops[first:end], tops[first + 1 : end]))
    pitch = steps[len(steps) // 2] if steps else 24.0
    above: list[int] = []
    for index in range(first - 1, max(-1, first - 5), -1):
        # The nearest line can sit further off (a rule under it), the lines of one wrapped heading sit close.
        room = 4.0 * pitch if not above else 1.6 * pitch
        if tops[index + 1] - tops[index] > room or any(_is_amount(cell[3]) or _NIL.fullmatch(cell[3]) for cell in rows[index]):
            break
        if above and not _names_columns(rows[index]):
            break
        above.append(index)
    return above[::-1], first


def _column_labels(rows: list[list[tuple[float, float, float, str]]], start: int, end: int, columns: list[float], head=None) -> list[str]:
    """The words that sit on a column: a year, or the heading above that column."""
    named, first_data = _heading_rows(rows, start, end, columns, head)
    labels = [""] * len(columns)
    band = _ranges(columns)[0][0]
    for at in named:
        headings = [
            (left, text)
            for _top, left, right, text in rows[at]
            if text and not _YEAR.fullmatch(text) and len(text) <= 48 and right >= band
        ]
        headings.sort()
        for index, center in enumerate(columns):
            # A heading covers the columns to its right, up to the next heading on that line.
            covering = [text for left, text in headings if left <= center + 8]
            if covering and covering[-1] not in labels[index]:
                labels[index] = f"{labels[index]} {covering[-1]}".strip()
    # Years over the columns, on a heading line or (with none) on the first row itself.
    for row in [rows[at] for at in named] or rows[first_data : first_data + 1]:
        for _top, _left, right, text in row:
            if not _YEAR.fullmatch(text):
                continue
            index = min(range(len(columns)), key=lambda item: abs(columns[item] - right))
            if text not in labels[index]:
                labels[index] = f"{labels[index]} {text}".strip()
    return _unique_labels(labels)


def _ranges(columns: list[float]) -> list[tuple[float, float]]:
    ranges = []
    for index, center in enumerate(columns):
        start = (columns[index - 1] + center) / 2 if index else center - (columns[1] - center) / 2
        end = (center + columns[index + 1]) / 2 if index + 1 < len(columns) else center + (center - columns[index - 1]) / 2
        ranges.append((start, end))
    return ranges


def _unique_labels(labels: list[str]) -> list[str]:
    """Two columns both named 2023 stay distinct: the later one keeps a count."""
    seen: dict[str, int] = {}
    out = []
    for label in labels:
        if not label:
            out.append("")
            continue
        seen[label] = seen.get(label, 0) + 1
        out.append(label if seen[label] == 1 else f"{label} ({seen[label]})")
    return out


_NIL = when_used(r"^(?:[-–—]+|n/?a|nil|none|free)$", re.IGNORECASE)


def _emit(row: list[tuple[float, float, float, str]], columns: list[float], labels: list[str]) -> str:
    ranges = _ranges(columns)
    placed = [""] * len(columns)
    label_parts: list[str] = []
    used = False
    for _top, left, right, text in sorted(row, key=lambda hit: hit[1]):
        if not text or text in {"$", "S", "s"}:
            continue
        slot = None
        # A dash or "N/A" printed in a column is that column's value, not a blank.
        if _is_amount(text) or _YEAR.fullmatch(text) or _NIL.fullmatch(text):
            index = min(range(len(columns)), key=lambda item: abs(columns[item] - right))
            start, end = ranges[index]
            if start <= right <= end or abs(right - columns[index]) <= (end - start) / 2:
                slot = index
        if slot is None:
            # Words among the columns (a reference, a note) stay with the row instead of vanishing.
            label_parts.append(text)
            continue
        used = used or not _NIL.fullmatch(text)
        placed[slot] = f"{placed[slot]} {text}".strip() if placed[slot] else text
    if not used or all(_YEAR.fullmatch(text) for text in placed if text):
        return _plain_row(row)
    bits = [" ".join(label_parts)] if label_parts else []
    for name, value in zip(labels, placed):
        shown = value or "not listed"
        bits.append(f"{name}: {shown}" if name else shown)
    return " | ".join(bit for bit in bits if bit)


def _read_gap(engine, image, start: int, end: int, height: int) -> list[tuple[float, str]]:
    """Words in an ink gap. Try the gap itself, then a padded crop for a bold heading."""
    for pad in (2, 16):
        crop_top = max(0, start - pad)
        crop = image.crop((0, crop_top, image.width, min(height, end + pad)))
        scaled = crop.resize((max(1, crop.width * 2), max(1, crop.height * 2)))
        kept = []
        for top, text in _engine_lines(engine, scaled):
            source_y = crop_top + top / 2
            if source_y <= end and source_y + 14 >= start and text.strip():
                kept.append((source_y, text))
        if any(_usable(text) for _y, text in kept):
            return kept
    return []


def _missed_lines(engine, image, hits: list[tuple[float, float, float, str]]) -> list[tuple[float, float, float, str]]:
    """Read a band of ink the first pass left blank, scaled up so a bold heading still resolves."""
    import numpy as np

    gray = np.array(image.convert("L"))
    ink = (gray < 170).sum(axis=1)
    height = len(ink)
    covered = np.zeros(height, dtype=bool)
    for top, _left, _right, _text in hits:
        y = int(top)
        near = [
            row
            for row in range(max(0, y - 6), min(height, y + 12))
            if ink[row] > 12
        ]
        if not near:
            continue
        y = min(near, key=lambda row: abs(row - top))
        start = y
        while start > 0 and ink[start - 1] > 12:
            start -= 1
        end = y
        while end + 1 < height and ink[end + 1] > 12:
            end += 1
        covered[start : end + 1] = True
    found = []
    y = 0
    while y < height:
        if ink[y] > 30 and not covered[y]:
            start = y
            while y < height and ink[y] > 12 and not covered[y]:
                y += 1
            if y - start >= 8:
                # A tight crop reads a short footnote. A bold heading needs padding, which also
                # pulls in the lines above and below, so those words are dropped unless they
                # sit in this gap.
                known = [_plain(text) for _top, _left, _right, text in hits]
                gap = _read_gap(engine, image, start, y, height)
                # A footnote mark is small. The crop sometimes keeps the digit and drops the parentheses.
                if any(re.fullmatch(r"\d", text.strip()) for _y, text in gap) and any(_usable(text) for _y, text in gap):
                    gap = [(gy, f"({text.strip()})" if re.fullmatch(r"\d", text.strip()) else text) for gy, text in gap]
                for source_y, text in gap:
                    if any(abs(other - source_y) < 12 for other, _left, _right, _text in hits):
                        continue
                    marker = bool(re.fullmatch(r"\(\d+\)", text.strip()))
                    if (marker or _usable(text)) and not _already(text, known):
                        # The mark sits at the left of the note. The sentence is the rest of that line.
                        left = 0.0 if marker else 24.0
                        found.append((source_y, left, left + max(16.0, 7.5 * len(text)), text))
        else:
            y += 1
    return found


def _reread_empty_parens(engine, image, hit: tuple) -> tuple:
    """A footnote marker read as () is too small. Read that line again, larger.

    Only the marker is replaced. A taller crop also contains the next footnote, and taking
    that whole line would number this note with the one below it.
    """
    top, left, right, text = hit
    if "()" not in text:
        return hit
    crop = image.crop((0, max(0, int(top) - 2), image.width, min(image.height, int(top) + 22)))
    scaled = crop.resize((max(1, crop.width * 2), max(1, crop.height * 2)))
    marker = _footnote_marker(line for _y, line in _engine_lines(engine, scaled))
    if not marker:
        return hit
    return top, left, right, text.replace("()", marker, 1)


def _footnote_marker(lines) -> str:
    """The footnote mark on this line, not a numbered note that leaked in from the next line."""
    marked = []
    for line in lines:
        found = re.search(r"\(\d+\)", line or "")
        if found:
            marked.append((found.group(0), line.strip()))
    for marker, line in marked:
        if len(line) <= len(marker) + 2:
            return marker
    return marked[0][0] if marked else ""


def _engine_lines(engine, image) -> list[tuple[float, str]]:
    """The lines in a strip of the page read again. A strip the engine can't take (on a landscape page a thin one
    shrinks to nothing when RapidOCR fits it to its size limit) has none, and the page keeps its first reading."""
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    try:
        with _engine_lock:  # the engine another scan may be reading with: one read at a time, as in _read
            result, _elapsed = engine(buffer.getvalue(), text_score=0.2, box_thresh=0.2)
    except Exception:
        return []
    return [
        (min(point[1] for point in line[0]), str(line[1]))
        for line in result or []
    ]


def _spaced(line: str) -> str:
    return _JOINS.sub(" ", _OCTOBER.sub(r"\1 O", line))


def _tidied(line: str) -> str:
    """The line with its dropped spaces and misread marks put right; an email address in it is left as it was read."""
    if "@" not in line:
        return _polish(_spaced(line))
    return "".join(part if "@" in part or part.isspace() else _polish(_spaced(part)) for part in re.split(r"(\s+)", line))


def _open_gaps(chars: list[str], boxes: list) -> str:
    """Put a space back where the letters sit further apart than the rest of the line.

    A wide gap only counts between a word and the next word ("r" then "C" in "YourCity",
    or the two groups of an account number). A wide capital inside a word ("Number") does not.
    """
    def left(box) -> float:
        return min(point[0] for point in box)

    def right(box) -> float:
        return max(point[0] for point in box)

    gaps = [left(boxes[i]) - right(boxes[i - 1]) for i in range(1, len(chars))]
    typical = sorted(gaps)[len(gaps) // 2] if gaps else 0
    # In a paragraph the space between words is wider than the space inside a word, even when
    # both letters are lowercase. 8pt keeps "September" intact and still splits "operating income".
    prose = max(8, typical + 6)
    out = [chars[0]]
    for index, gap in enumerate(gaps, start=1):
        before, after = chars[index - 1], chars[index]
        # A real word space. Letter-spacing inside a word stays under this, including a loose scan font.
        word_edge = gap >= 8 and (
            (before.islower() and after.isupper())
            or (before.isalpha() and after.isdigit())
            or (before.isdigit() and after.isalpha())
        )
        punctuation = gap >= 4 and before in "#:" and after.isalnum()
        digit_group = False
        if before.isdigit() and after.isdigit() and gap >= 4:
            left_run = index - 1
            while left_run > 0 and chars[left_run - 1].isdigit():
                left_run -= 1
            right_run = index
            while right_run + 1 < len(chars) and chars[right_run + 1].isdigit():
                right_run += 1
            # "1234 1234", not a year ("2026") and not "15" before a misread letter. The space between two groups is a
            # good part of a digit wide; the gap beside a thin 1 ("4500018872") is not.
            wide = sorted(right(box) - left(box) for box in boxes[left_run : right_run + 1])
            digit_group = (index - left_run) >= 3 and (right_run - index + 1) >= 3 and gap >= 0.35 * wide[len(wide) // 2]
        prose_space = len(chars) >= 40 and before.isalpha() and after.isalpha() and gap >= prose
        money_space = gap >= 6 and before.isalpha() and after == "$"
        if out[-1] != " " and (word_edge or punctuation or digit_group or prose_space or money_space):
            out.append(" ")
        if _divider(chars, index, gaps):
            if out[-1] != " ":
                out.append(" ")
            out.append("|")
            continue
        out.append(after)
    return re.sub(r" {2,}", " ", "".join(out))


def _divider(chars: list[str], index: int, gaps: list[float]) -> bool:
    """A lone I jammed onto the previous word is a vertical rule, not the letter I.

    The I that starts a word sits against the space before it. A rule has a gap after the
    preceding word and a gap or a space after it.
    """
    if chars[index] not in "Il|":
        return False
    if index == 0 or not chars[index - 1].isalpha() or gaps[index - 1] < 6:
        return False
    if index + 1 >= len(chars):
        return True
    return chars[index + 1] == " " or (index < len(gaps) and gaps[index] >= 6)


def _thousands(line: str) -> str:
    """A comma read as a dot inside a thousands group is still a thousands separator.

    28.412,414 and (1.097.978) are grouped in threes. A figure whose one dot comes last keeps its decimals, three
    of them too: 412.600 gallons, a price of 3.459, a rate of 1.085 (see ``_commas`` for a column of thousands).
    """

    def fix(match: re.Match) -> str:
        token = match.group(0)
        wrapped = token.startswith("(") and token.endswith(")")
        core = token[1:-1] if wrapped else token
        parts = re.split(r"[.,]", core)
        if len(parts) < 2 or not all(part.isdigit() for part in parts) or parts[0].startswith("0"):
            return token
        if any(len(part) != 3 for part in parts[1:]):
            return token
        if core.count(".") == 1 and "," not in core[core.index("."):]:
            return token
        grouped = parts[0] + "".join("," + part for part in parts[1:])
        return f"({grouped})" if wrapped else grouped

    return re.sub(r"(?<![\d.,])\(?\d{1,3}(?:[.,]\d{3})+\)?(?![\d%])", fix, line)


def _polish(line: str) -> str:
    """Break a run of words the scan glued together, and keep an ellipsis that lost its last dot."""
    line = line.translate(str.maketrans("（）【】［］｛｝", "()[][]{}"))
    line = re.sub(r"(?<=['\d])O(?=\d)", "0", line)
    line = _thousands(line)
    line = re.sub(r"[A-Za-z]{5,}", lambda match: _unglue(match.group(0)), line)
    line = re.sub(r",(?=[A-Za-z])", ", ", line)
    line = re.sub(r"(?<=\d),(?=\d{4}\b)", ", ", line)
    line = re.sub(r"(?<=[A-Za-z])(?=[(（])", " ", line)
    line = re.sub(r"(?<=[)）\]])(?=[A-Za-z])", " ", line)
    line = re.sub(r"(?<=[A-Za-z])(?=[\"“])", " ", line)
    line = re.sub(r"(?<=\d)(?=[A-Za-z]{3,})", " ", line)
    line = re.sub(r"(?<=[a-z]{2})(?=\d)", " ", line)
    line = re.sub(r"(?<=%)(?=[A-Za-z])", " ", line)
    line = re.sub(r"\.(?=[A-Z])", ". ", line)
    return re.sub(r"(?<!\.)\.\.(?!\.)", "...", line)


def _unglue(run: str) -> str:
    """Split a glued run of letters, keeping names CloseDesk has no list of.

    A small letter followed by a capital ("attributabletoNorthwind") is usually where a word
    ended. Each piece is split on its own. Two unknown capitalised pieces next to each other
    are one name ("BlackRock", "PayPal") and stay together. A capitalised unknown piece may be
    followed by known words ("Rockstockholders"), since the capital marks where the name began.
    """
    chunks = re.split(r"(?<=[a-z])(?=[A-Z])", run)
    if len(chunks) == 1:
        return _segment(run)
    read: list[tuple[str, bool]] = []
    for index, chunk in enumerate(chunks):
        words = _known_words(chunk)
        if words is None and index and len(chunk) >= 8:
            words = _name_then_words(chunk)
            read.append((" ".join(words), False) if words else (chunk, False))
            continue
        known = words is not None and (len(words) >= 2 or len(chunk) >= 3)
        read.append((" ".join(words) if words else chunk, known))
    out = read[0][0]
    for (_before, left_known), (text, right_known) in zip(read, read[1:]):
        out += (" " if left_known or right_known else "") + text
    return out


def _known_words(chunk: str) -> list[str] | None:
    """The chunk as known words, or None when any piece is unknown."""
    if (chunk.lower() in _WORDS or chunk.lower() in _WHOLE) and len(chunk) > 1:
        return [chunk]
    split = _segment(chunk)
    return split.split() if split != chunk else None


def _name_then_words(chunk: str) -> list[str] | None:
    """``Rockstockholders`` as ``Rock stockholders``: an unknown name, then at least six letters of known words.

    The longest such name wins, so "Profitattributable" is not cut into "Pr of it".
    """
    for cut in range(len(chunk) - 6, 2, -1):
        tail = _known_words(chunk[cut:])
        if tail and sum(map(len, tail)) >= 6:
            return [chunk[:cut], *tail]
    return None


def _segment(word: str) -> str:
    """Split ``Totalrevenue`` into ``Total revenue`` when every piece is a known word.

    If any piece is unknown, the whole run is left as read. That keeps "October" and
    "Northwind" intact instead of cutting them at a smaller word inside.
    """
    lower = word.lower()
    if lower in _WHOLE:
        return word

    def capital_i(at: int) -> bool:
        """The word I: a capital among small letters. Any other i is a letter ("taxation" isn't "tax at i on")."""
        return word[at] == "I" and not word.isupper()

    size = len(lower)
    cost = [10**6] * (size + 1)
    cut = [-1] * (size + 1)
    cost[0] = 0
    for start in range(size):
        if cost[start] >= 10**6:
            continue
        for end in range(start + 1, min(size, start + 22) + 1):
            piece = lower[start:end]
            if piece not in _WORDS or (end - start == 1 and piece != "a" and not capital_i(start)):
                continue
            if cost[start] + 1 < cost[end]:
                cost[end] = cost[start] + 1
                cut[end] = start
    if cut[size] < 0 or cost[size] <= 1:
        return word
    pieces: list[str] = []
    at = size
    while at > 0:
        start = cut[at]
        pieces.append(word[start:at])
        at = start
    pieces.reverse()
    return " ".join(pieces)


# Words a glued scan line is allowed to be split into. A piece that is not here stays whole.
_WORDS = frozenset(
    """
    a an and are as at be been being but by for from had has have he her his i if in into is it its of on or our
    she that the their them then there these they this to was we were what when where which who will with you your
    about above after again all also any because before both can could did do does down during each few first
    how just last like made many more most much must new no not now off old one only other out over own same see
    should so some such than too under until up very way well would
    total revenue operating income margin expense expenses less net loss losses nonoperating non operating cash dividends
    earnings diluted weighted outstanding shares share
    dividend declared paid per share book value assets under management diluted weighted average common shares
    share outstanding effective tax rate attributable controlling interests interest million millions except data
    adjusted items item described detail financial measures measure beginning quarter updated definitions definition
    exclude impact market valuation changes change certain deferred compensation plans plan which company began
    economically hedging principles principle generally accepted united states state increased increase billion
    reflected higher investment advisory administration fees fee noncash gains gain related strategic minority
    during partially offset mark seed capital portfolio hedges hedge private equity higher decreased decrease
    stockholders stockholder equity divided respective period end three months month nine ended september basis
    executive summary compared
    generally accepted principles principle reflecting advisory administration noncash gains related strategic
    minority investment partially offset revaluation seed portfolio hedges hedge private dividend network capital
    this sample description order number invoice date due your city somewhere street suite business payment
    primarily driven organic growth movement movements twelve collectively base average technology past
    service services portfolio portfolios company
    within days day late subject choosing bank from date of thanks
    today another without cannot overdue update overall overpaid underpaid overpayment underpayment areas anyone someone
    """.split()
)

# Whole words that only look like two of the words above run together ("Andover" is not "And over"). They stay as read,
# but a glued run is not cut at them: "incomeandoverhead" has no Andover in it.
_WHOLE = frozenset(
    """
    adidas adobe aftermarket afternoon alike allan allison allover allstate andover anthem anyday anyhow anymore
    anyway anywhere asana ascertain asher asunder athena atone atwell avery awesome baseless beaton behave
    benet benoit berate bookend bookended bookmark botha bothwell businesslike byway canaan canby candid candida
    cannon canon canto cashless changeover databank database dayan doorway dowell downbeat
    downpayment downstate endless foreach hasan hasina haswell heathen heather heaton heron inasmuch indoor
    ineffective inequity inherit inheritor inherits inorganic instate irate isolate justin justina lesson lessor
    lossless markdown marketshare markup moreno moreover netbook nether netsuite newmark newmarket newsome
    nonetheless nonpayment noonan noone nowadays nowell nowhere numberless offbeat offend offended orator
    orwell outdid outdo outdoes outdoor outgrowth outlast outnumber overdo overgrowth overheat overrate
    oversee overstate overstates overstreet overvaluation overvalue pasta pastor perdue seedless servicenow someday
    somehow someway somewhat sowell stateless suchlike taxis taxon thereafter thereby therefor therefrom
    therein thereof thereon thereto thereunder thereupon therewith threesome todays undergrowth underrate understate
    understates undervalue underway upbeat upend upended upmarket upmost upper uppermost upstate valueless washer
    weather weatherby welland wellbeing whatnot whereas whereby wherein whereof whereon whereupon wherewith willan
    willis
    """.split()
)


def _tesseract(data: bytes) -> str:
    import pytesseract
    from PIL import Image

    text = pytesseract.image_to_string(Image.open(io.BytesIO(data)))
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())[:MAX_CHARS]
