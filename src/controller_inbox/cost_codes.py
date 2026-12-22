"""AP invoice cost coding against the user's own list of JDE cost codes.

The codes live in a workbook the user keeps (two columns: Description and Cost Code) in the
``AP cost codes`` folder. CloseDesk never ships codes of its own. For an AP invoice it looks
for those codes where AP writes them: stamped or typed on the invoice, or in the email.

E1 JDE codes are a business unit, an object and a subsidiary joined by periods
(``1100.6110.100``). A scan may read a period as a comma, an O for a zero, or drop the
business unit's leading zeros, so each code is matched with those slips allowed.

When no code is printed, the code you last confirmed for the same vendor comes next, then
descriptions whose words are on the invoice (its tax and freight lines aren't what was bought).
Every suggestion waits for Confirm or Revise.
"""

from __future__ import annotations

import hashlib
import re
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from functools import cached_property
from pathlib import Path

from controller_inbox.models import DocumentType, EmailRecord

WORKBOOK = "AP cost codes.xlsx"
HEADERS = ("Description", "Cost Code")
SIGNATURE_KEY = "cost_codes_signature"

ON_INVOICE = "on the invoice"
SENDER_HISTORY = "you used it for this vendor"
SAME_ADDRESS = "you used it for another invoice from this address"
DESCRIPTION = "description matches"
YOU = "chosen by you"

# A digit a scan commonly reads as a letter, and back.
_LOOKALIKE = {"0": "[0O]", "1": "[1Il|]", "5": "[5S]", "8": "[8B]"}
_SEPARATOR = r"\s?[.,·]\s?"
_BEFORE = r"(?<![\w.,$€£])"
_AFTER = r"(?![\w]|[.,]\w)"
# Any code-shaped number when the workbook gives no shapes to go by: a business unit, an
# object of four to six digits, and an optional subsidiary.
_GENERIC_SHAPE = re.compile(_BEFORE + r"\d{2,12}\.\d{4,6}(?:\.[0-9A-Z]{1,8})?" + _AFTER)
_STOP = frozenset(
    "the and for with from per inc ltd llc corp company co all any other misc general various".split()
)


@dataclass(frozen=True)
class CostCode:
    code: str
    description: str
    # Typed into a number cell, so Excel may have dropped trailing zeros (1100.6110 -> 1100.611).
    loose: bool = False

    @property
    def key(self) -> str:
        return code_key(self.code)


@dataclass
class Codebook:
    codes: list[CostCode] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # A workbook of the folder couldn't be opened just now (Excel has it, say): its codes are missing here, not gone.
    unread: bool = False

    # Worked out once for a book, not for every invoice: a list can have hundreds of codes.
    @cached_property
    def patterns(self) -> list[tuple[CostCode, str, re.Pattern]]:
        """Each code that can be looked for as it is written: the code, its characters as ``_as_read`` gives them
        (without which the invoice doesn't have it) and its pattern."""
        found = ((code, _pattern(code)) for code in self.codes)
        return [(code, _as_read(".".join(_segments(code.code))).lstrip("0"), pattern) for code, pattern in found if pattern is not None]

    @cached_property
    def shapes(self) -> list[re.Pattern]:
        return _shapes(self)

    @cached_property
    def words(self) -> list[tuple[CostCode, set[str]]]:
        return [(code, _words(code.description)) for code in self.codes]

    @property
    def signature(self) -> str:
        text = "\n".join(f"{code.code}\t{code.description}\t{code.loose}" for code in self.codes)
        return hashlib.sha256(text.encode()).hexdigest()[:16]

    def find(self, code: str) -> CostCode | None:
        key = code_key(code)
        return next((item for item in self.codes if item.key == key), None)


@dataclass
class Suggestion:
    codes: list[dict]
    others: list[dict]
    unlisted: list[str]

    @property
    def status(self) -> str:
        return "suggested" if self.codes else "unmatched"


def code_key(code: str) -> str:
    """One spelling per code: periods between segments, capitals, no leading zeros on the business unit."""
    segments = _segments(code)
    if not segments:
        return ""
    first = segments[0].lstrip("0") or "0"
    return ".".join([first, *segments[1:]]).upper()


def _segments(code: str) -> list[str]:
    return [part for part in re.split(r"[\s.,·]+", str(code).strip()) if part]


# The workbook -------------------------------------------------------------------------------


def workbook_path(settings) -> Path:
    return settings.cost_codes_folder / WORKBOOK


def _workbooks(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(
        path
        for path in folder.iterdir()
        if path.suffix.lower() in {".xlsx", ".xlsm"} and not path.name.startswith(("~$", "."))
    )


def ensure_workbook(settings) -> Path:
    """The folder, with a blank workbook to fill in when there is none yet."""
    folder = settings.cost_codes_folder
    folder.mkdir(parents=True, exist_ok=True)
    path = workbook_path(settings)
    if not _workbooks(folder):
        _write_template(path)
    return path


def _write_template(path: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    book = Workbook()
    sheet = book.active
    sheet.title = "Cost codes"
    sheet.append(list(HEADERS))
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E79")
        cell.alignment = Alignment(vertical="center")
    sheet.column_dimensions["A"].width = 52
    sheet.column_dimensions["B"].width = 24
    sheet.freeze_panes = "A2"
    # Text cells keep a code as typed. In a number cell Excel turns 1100.6110 into 1100.611.
    sheet.column_dimensions["B"].number_format = "@"
    for row in range(2, 1001):
        sheet.cell(row=row, column=2).number_format = "@"
    notes = book.create_sheet("How to use")
    notes.column_dimensions["A"].width = 110
    for line in (
        "One cost code per row on the Cost codes sheet: what it is for in Description, the JDE code in Cost Code.",
        "Write the code the way it is stamped on invoices, with its periods, for example 1100.6110.100.",
        "A good description names the spend and, where it helps, the vendor or site: Office supplies - head office.",
        "Save the file. CloseDesk reads it again by itself and checks every AP invoice against it.",
        "More rows, more sheets, or more workbooks in this folder are all read. A sheet needs the two headings.",
    ):
        notes.append([line])
    path.parent.mkdir(parents=True, exist_ok=True)
    book.save(path)


_cache_lock = threading.Lock()
_cache: dict[tuple, Codebook] = {}


def load(settings) -> Codebook:
    """Every code in the folder's workbooks. Read again only when a workbook changes, or when one couldn't be opened."""
    files = _workbooks(settings.cost_codes_folder)
    try:
        stamp = tuple((str(path), path.stat().st_mtime_ns, path.stat().st_size) for path in files)
    except OSError:  # one is being replaced
        stamp = None
    with _cache_lock:
        if stamp in _cache:
            return _cache[stamp]
    book = Codebook(files=[path.name for path in files])
    seen: set[str] = set()
    for path in files:
        try:
            _read_workbook(path, book, seen)
        except Exception as exc:  # a workbook open in Excel or damaged: say so, keep the rest
            book.unread = book.unread or isinstance(exc, OSError)
            book.warnings.append(f"{path.name} couldn't be read ({exc.__class__.__name__}). Close it in Excel and check again.")
    # One that Excel had open can be read once it is closed, with nothing in the file changed: never kept.
    if stamp is not None and not book.unread:
        with _cache_lock:
            _cache.clear()
            _cache[stamp] = book
    return book


def _read_workbook(path: Path, book: Codebook, seen: set[str]) -> None:
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        numbers = 0
        for sheet in workbook.worksheets:
            rows = sheet.iter_rows(values_only=True)
            columns = None
            for _ in range(10):
                row = next(rows, None)
                if row is None:
                    break
                columns = _header_columns(row)
                if columns:
                    break
            if not columns:
                continue
            describe, coded = columns
            for row in rows:
                value = row[coded] if coded < len(row) else None
                code, loose = _code_text(value)
                if not code or not _segments(code):
                    continue
                key = code_key(code)
                if key in seen:
                    continue
                seen.add(key)
                numbers += loose
                description = str(row[describe]).strip() if describe < len(row) and row[describe] is not None else ""
                book.codes.append(CostCode(code, description, loose))
        if numbers:
            book.warnings.append(
                f"{numbers} code{'s' if numbers != 1 else ''} in {path.name} {'are' if numbers != 1 else 'is'} stored as "
                "numbers, so Excel may have dropped trailing zeros. Format the Cost Code column as Text and retype them."
            )
    finally:
        workbook.close()


def _header_columns(row: tuple) -> tuple[int, int] | None:
    labels = [str(value).strip().lower() if value is not None else "" for value in row]
    describe = next((i for i, label in enumerate(labels) if "description" in label or label in {"desc", "name"}), None)
    # "Cost Code Description" | "Cost Code": the code column is the one that says "code" without "description".
    # A "Tax Code" column is not the account's code ("Account | Description | Tax Code").
    coded = next(
        (i for i, label in enumerate(labels) if "code" in label and "description" not in label and "tax" not in label),
        None,
    )
    if coded is None:
        coded = next((i for i, label in enumerate(labels) if "code" in label or label in {"account", "gl account"}), None)
    if describe is None or coded is None or describe == coded:
        return None
    return describe, coded


def _code_text(value) -> tuple[str, bool]:
    if value is None or isinstance(value, bool):
        return "", False
    if isinstance(value, float):
        return (f"{value:.6f}".rstrip("0").rstrip(".") if not value.is_integer() else str(int(value))), True
    if isinstance(value, int):
        return str(value), True
    return str(value).strip(), False


# Matching -----------------------------------------------------------------------------------


def _pattern(code: CostCode) -> re.Pattern | None:
    segments = _segments(code.code)
    if len(segments) == 1 and len(segments[0]) < 6:
        # A bare short number is everywhere on an invoice; only its description can match.
        return None
    parts = []
    for index, segment in enumerate(segments):
        body = segment.lstrip("0") if index == 0 else segment
        piece = "".join(_LOOKALIKE.get(ch, re.escape(ch)) for ch in body.upper())
        if index == 0:
            piece = "[0O]*" + piece if body else "[0O]+"
        if index == len(segments) - 1 and code.loose:
            piece += "0*"
        parts.append(piece)
    return re.compile(_BEFORE + _SEPARATOR.join(parts) + _AFTER, re.IGNORECASE)


_READ_AS = str.maketrans({"O": "0", "I": "1", "L": "1", "|": "1", "S": "5", "B": "8"})


def _as_read(text: str) -> str:
    """Text with every character a scan mixes up written one way, and nothing around the periods, as ``_pattern`` allows:
    a code whose characters aren't in it isn't on the invoice."""
    return re.sub(r"\s?[.,·]\s?", ".", text.upper().translate(_READ_AS))


def _sources(email: EmailRecord) -> list[tuple[str, str]]:
    """Where a code could be written: the email, then each attachment."""
    out = [("the email", f"{email.subject}\n{email.body_text or ''}")]
    out += [(att.filename, att.extracted_text or "") for att in email.attachments if att.extracted_text]
    return out


def _snippet(text: str, start: int, end: int) -> str:
    left = text.rfind("\n", 0, start)
    right = text.find("\n", end)
    line = text[left + 1 : right if right >= 0 else len(text)].strip()
    if len(line) <= 140:
        return line
    begin = max(0, start - left - 1 - 60)
    return ("…" if begin else "") + line[begin : begin + 140].strip() + "…"


def codes_on(email: EmailRecord, book: Codebook) -> list[dict]:
    """Workbook codes written on the invoice or in the email, in the order they appear."""
    hits: list[tuple[int, int, int, CostCode, str, str]] = []
    read = [(order, where, text, _as_read(text)) for order, (where, text) in enumerate(_sources(email))]
    for code, characters, pattern in book.patterns:
        for order, where, text, as_read in read:
            if characters not in as_read:
                continue
            hits += [(order, match.start(), match.end(), code, where, text) for match in pattern.finditer(text)]

    # A scan that spaces the periods ("1100.6110. 100") shows a shorter code inside a longer one: it is the longer one.
    def inside_longer(hit) -> bool:
        return any(
            other[0] == hit[0] and other[1] <= hit[1] and hit[2] <= other[2] and other[2] - other[1] > hit[2] - hit[1]
            for other in hits
        )

    found: dict[CostCode, tuple[int, int, dict]] = {}
    for order, start, end, code, where, text in sorted(hits, key=lambda item: (item[0], item[1])):
        if code in found or inside_longer((order, start, end)):
            continue
        found[code] = (order, start, {
            "code": code.code,
            "description": code.description,
            "source": ON_INVOICE,
            "where": where,
            "evidence": _snippet(text, start, end),
        })
    return [item for _order, _at, item in found.values()]


def unlisted_codes(email: EmailRecord, book: Codebook, *, limit: int = 6) -> list[str]:
    """Code-shaped numbers on the invoice that the workbook doesn't have, so a typo or a new code shows up."""
    shapes = book.shapes or [_GENERIC_SHAPE]
    known = {code.key for code in book.codes}
    # A code kept in a number cell (1100.611) is the 1100.6110 on the invoice, and "1100.6110.1OO" is 1100.6110.100
    # read with an O for a zero: codes_on already found both, so neither is a code the workbook lacks.
    out: list[str] = []
    for _where, text in _sources(email):
        for shape in shapes:
            for match in shape.finditer(text):
                code = re.sub(r"\s", "", match.group(0)).replace(",", ".")
                tail = _segments(code)[1:]
                if tail and all(set(segment) <= {"0"} for segment in tail):
                    # "Qty 2.0000", "Unit price 1250.0000": a quantity or price, not a code.
                    continue
                if code in out or code_key(code) in known:
                    continue
                as_read = _as_read(code)
                if not any(characters in as_read and pattern.fullmatch(code) for _code, characters, pattern in book.patterns):
                    out.append(code)
                if len(out) >= limit:
                    return out
    return out


def _shapes(book: Codebook) -> list[re.Pattern]:
    """The shapes the user's own codes have (segment count and widths), as patterns."""
    seen: dict[tuple, re.Pattern] = {}
    for code in book.codes:
        segments = _segments(code.code)
        if len(segments) < 2:
            continue
        widths = tuple(len(segment) for segment in segments)
        if widths in seen:
            continue
        parts = [rf"\d{{1,{widths[0]}}}"] + [rf"[0-9A-Z]{{{width}}}" for width in widths[1:]]
        seen[widths] = re.compile(_BEFORE + r"\.".join(parts) + _AFTER)
    return list(seen.values())


def _words(text: str) -> set[str]:
    return {_stem(word) for word in re.findall(r"[a-z0-9]{3,}", text.lower()) if word not in _STOP}


def _as_written(description: str, stems: set[str]) -> list[str]:
    """The description's own words that matched, as the workbook writes them ("Papyrus", not the "papyru" they were
    compared by)."""
    first: dict[str, str] = {}
    for word in re.findall(r"[A-Za-z0-9]{3,}", description):
        first.setdefault(_stem(word.lower()), word)
    return [word for stem, word in first.items() if stem in stems]


def _stem(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


# Tax, freight and handling, as an invoice's own lines call them, with what may stand beside them ("Sales tax (8.25%)",
# "Shipping & handling charges"): not what was bought.
_CHARGE_WORD = (
    r"(?:(?:sales|use|value[- ]added|excise|state|local|county|city|import|general consumption)\s+)?tax(?:es)?|v\.?a\.?t\.?|[ghpq]st|gct"
    r"|freight|shipping|handling|s\s?&\s?h|postage|delivery|courier|fuel surcharge"
)
_CHARGE = re.compile(
    rf"\W*(?:(?:estimated|plus|add|less|total)\s+)?(?:{_CHARGE_WORD})(?:\s*(?:&|and|/|\+)\s*(?:{_CHARGE_WORD}))*"
    r"(?:\s+(?:charges?|fees?|costs?|amount|rate|total|surcharge|prepaid|collect|included|exempt))*"
    r"(?:[^A-Za-z]|\b(?:on|of|at|USD|CAD|EUR|GBP|JMD|AUD|NZD)\b){0,120}",
    re.I,
)
# "Freight terms: Prepaid", "Ship via: UPS Freight", "Tax ID: 12-3456789": nothing on the bill at all.
_TERMS = re.compile(
    r"\W*(?:(?:freight|shipping|delivery|tax|vat|gst)\s+(?:terms?|method|via|id|no|number|reg\w*|date|instructions?)|(?:ship(?:ped)?|deliver(?:ed)?)\s+(?:via|by|method|date))\b",
    re.I,
)
# A cell as the reader writes it: "A5 (Item): Freight", "Item: Freight".
_CELL_REF = re.compile(r"\s*[A-Z]{1,3}\d{1,7}(?:\s?\([^)]{0,80}\))?:\s*")
_CELL_NAME = re.compile(r"\s*[A-Za-z][^:|]{0,40}:\s*(?=\S)")
# A row's cells, and the parts of a sentence ("..., freight $9.00, sales tax $17.33."); not the comma of 1,250.00.
_PARTS = re.compile(r"\||;|[,.]\s")
_FIGURE = re.compile(r"(?<![\d.,])\d[\d,]*(?:\.\d+)?(?![\d%])")
_CENTS = re.compile(r"(?<![\d.,])\d[\d,]*\.\d{2}(?!\d)")


def _figures(pattern: re.Pattern, text: str) -> list[float]:
    return [float(found.replace(",", "")) for found in pattern.findall(text)]


def _bought(text: str) -> tuple[set[str], set[str]]:
    """The words of an invoice's text, and those of its tax and freight lines alone. A charge of nothing (Freight $0.00)
    has none, and one that is at least half of the invoice's largest amount is what was bought (a carrier's invoice)."""
    largest = max(_figures(_CENTS, text), default=0.0)
    kept: list[str] = []
    charged: list[str] = []
    for line in text.split("\n"):
        ends = [*(found.start() for found in _PARTS.finditer(line)), len(line)]
        begin = 0
        for end in ends:
            part, begin = line[begin:end], end + 1
            ref = _CELL_REF.match(part)
            cell = part[ref.end():] if ref else part
            named = _CELL_NAME.match(cell)
            value = cell[named.end():] if named else cell
            if _TERMS.match(cell):
                continue
            charge = next((said for said in (cell, value) if _CHARGE.fullmatch(said.strip())), "")
            if not charge:
                kept.append(part)
                continue
            # Its amount is in the cell itself, or in another one of its row.
            amounts = _figures(_FIGURE, charge) or (_figures(_FIGURE, line[end : end + 200]) if line[end : end + 1] == "|" else [])
            if amounts and max(amounts) == 0:
                continue
            (kept if amounts and largest and max(amounts) >= largest / 2 else charged).append(charge)
    return _words("\n".join(kept)), _words("\n".join(charged))


def _described(email: EmailRecord, book: Codebook) -> tuple[list[dict], list[dict]]:
    """Codes whose description is mostly words on the invoice, best first, and those that are so only through its tax
    and freight lines."""
    bought: set[str] = set()
    charged: set[str] = set()
    for _where, text in _sources(email):
        mine, extra = _bought(text[:60_000])
        bought |= mine
        charged |= extra

    def ranked(on_invoice: set[str]) -> list[tuple]:
        out = []
        for code, wanted in book.words:
            hits = wanted & on_invoice
            if not hits or (len(hits) < 0.6 * len(wanted) if len(wanted) > 1 else len(next(iter(hits))) < 4):
                continue
            # How many of its words, and how much of it: "Office supplies - head office" without its "head" still says
            # more than the one word of "Insurance".
            out.append((len(hits) * len(hits) / len(wanted), len(hits), sum(map(len, hits)), code, hits))
        return sorted(out, key=lambda item: item[:3], reverse=True)

    def said(rows: list[tuple]) -> list[dict]:
        return [
            {"code": code.code, "description": code.description, "source": DESCRIPTION, "where": "", "evidence": "Matched: " + ", ".join(_as_written(code.description, hits))}
            for _points, _n, _length, code, hits in rows
        ]

    first = ranked(bought)
    found = {row[3] for row in first}
    return said(first), said([row for row in ranked(bought | charged) if row[3] not in found]) if charged else []


def by_description(email: EmailRecord, book: Codebook, *, limit: int = 3) -> list[dict]:
    """Codes whose description is mostly words on the invoice, best first; those of its tax and freight lines last."""
    bought, charged = _described(email, book)
    return [*bought, *charged][:limit]


# The vendor a code was confirmed for -------------------------------------------------------------------------

# Services that send many vendors' invoices from one address, under the vendor's name or their own.
_BILLING_SERVICES = frozenset(
    "intuit.com quickbooks.com bill.com xero.com freshbooks.com stripe.com squareup.com square.com paypal.com melio.com meliopayments.com waveapps.com "
    "zohoinvoice.com zohobooks.com sage.com coupahost.com ariba.com tipalti.com avidxchange.com invoicely.com invoiced.com".split()
)


@dataclass(frozen=True)
class _Vendor:
    printed: str = ""  # the name on the invoice
    sender: str = ""  # the sender's name, when the vendor sent it
    place: str = ""  # where the vendor's own mail is from, for one a colleague passed on
    stem: str = ""  # the name in the address's domain ("staples"), when the vendor sent it


def _vendor_of(email: EmailRecord, mailbox: str = "") -> _Vendor:
    """Whose invoice an email brings, as far as it can be told. A colleague's, a scanner's or a dropped file's sender is
    not the vendor, and neither is a billing service. ``mailbox``: the domain of the mailbox read, when it is known."""
    from controller_inbox import invoices
    from controller_inbox.fraud import FREEMAIL
    from controller_inbox.pipeline import _colleague

    address = (email.sender_email or "").lower()
    domain = address.rpartition("@")[2]
    own = {domain, mailbox, *(to.rpartition("@")[2].lower() for to in (email.threading or {}).get("to") or [])} - {""} - set(FREEMAIL)
    files = [att.extracted_text for att in email.attachments if att.document_type == DocumentType.AP_INVOICE and att.extracted_text]
    paper = files[0][:20_000] if files else ""  # an email's own words ("FYI", "Good morning") name nobody
    if not domain or _colleague(email) or (domain == mailbox and domain not in FREEMAIL):
        name, sent_from = invoices.forwarded_from(email.body_text or "", own)
        place = sent_from if sent_from.rpartition("@")[2] in FREEMAIL else sent_from.rpartition("@")[2]
        return _Vendor(invoices.vendor_name(paper, own, hint=sent_from), name, "" if _billing_service(place) else place)
    service = _billing_service(domain)
    name = re.split(r"\s+(?:via|through)\s+", (email.sender_name or "").strip(" \"'"), maxsplit=1, flags=re.I)[0]
    if service and ("@" in name or invoices._plain(name).startswith((service, "quickbooks"))):
        name = ""
    stem = "" if service or domain in FREEMAIL else re.sub(r"[^a-z0-9]", "", domain.rsplit(".", 2 if re.search(r"\.(?:co|com|org|net)\.[a-z]{2}$", domain) else 1)[0].rpartition(".")[2])
    return _Vendor(invoices.vendor_name(paper, set(), hint=address), name or ("" if service else address), "", stem)


def _billing_service(domain: str) -> str:
    """"bill" for hq.bill.com: the name of the billing service a domain is of, or ""."""
    return next((service.partition(".")[0] for service in _BILLING_SERVICES if domain == service or domain.endswith(f".{service}")), "")


def _same_vendor(one: _Vendor, other: _Vendor) -> bool:
    """Whether two invoices from one address are surely one vendor's."""
    from controller_inbox.invoices import _plain, _same_name

    def alike(a: str, b: str) -> bool:
        return bool(a and b) and (a.casefold() == b.casefold() or _same_name(a, b) or _same_name(b, a))

    def names_the_address(vendor: _Vendor) -> bool:
        return len(vendor.stem) >= 3 and any(_plain(name).startswith(vendor.stem) for name in (vendor.printed, vendor.sender) if "@" not in name)

    if one.printed and other.printed:
        return alike(one.printed, other.printed) or (names_the_address(one) and names_the_address(other))
    if alike(one.sender, other.sender) or (one.place and one.place == other.place):
        return True
    return names_the_address(one) or names_the_address(other)  # the address is the vendor's own


def _mailbox(settings) -> str:
    """The domain of the mailbox read, when it is known."""
    return settings.mailbox.rpartition("@")[2].strip().lower() if settings is not None else ""


class _Past:
    """The codes confirmed before for the same address, each with whose invoice it was; read once for a check of many."""

    def __init__(self, store, settings=None) -> None:
        self.store = store
        self.mailbox = _mailbox(settings)
        self._known: dict[str, list[tuple[str, list[dict], _Vendor | None]]] = {}

    def codes(self, email: EmailRecord) -> tuple[list[dict], list[dict]]:
        """The codes last confirmed for this email's vendor, and, when there are none, the last confirmed for another
        invoice from its address."""
        address = (email.sender_email or "").lower()
        if not address:
            return [], []
        if address not in self._known:
            rows = self.store.confirmed_codes(address)
            emails = self.store.get_emails([email_id for email_id, _codes, _kept in rows])
            # Of an email deleted in Outlook since, the vendor kept with its codes; none kept matches no vendor for sure.
            self._known[address] = [
                (email_id, codes, _vendor_of(emails[email_id], self.mailbox) if email_id in emails else _Vendor(**kept) if kept else None)
                for email_id, codes, kept in rows
            ]
        rows = [row for row in self._known[address] if row[0] != email.id and row[1]]
        if not rows:
            return [], []
        vendor = _vendor_of(email, self.mailbox)
        same = next((codes for _id, codes, theirs in rows if theirs and _same_vendor(vendor, theirs)), None)
        return (same, []) if same else ([], rows[0][1])


def suggest(store, email: EmailRecord, book: Codebook, *, past: _Past | None = None) -> Suggestion:
    unlisted = unlisted_codes(email, book)
    printed = codes_on(email, book)
    bought, charged = _described(email, book)
    same, address = (past or _Past(store)).codes(email) if not printed else ([], [])

    def used(items: list[dict], source: str) -> list[dict]:
        out = []
        for item in items:
            listed = book.find(item["code"])
            out.append({
                "code": listed.code if listed else item["code"],
                "description": listed.description if listed else item.get("description", ""),
                "source": source,
                "where": "",
                "evidence": "",
            })
        return out

    # A tax or freight line that matches a code is offered, never suggested: it says nothing about what was bought.
    chosen = printed or used(same, SENDER_HISTORY) or bought[:1]
    picked = {code_key(item["code"]) for item in chosen}
    others = []
    for item in [*bought, *charged][:3] + used(address, SAME_ADDRESS):
        if code_key(item["code"]) not in picked:
            picked.add(code_key(item["code"]))
            others.append(item)
    return Suggestion(chosen, others, unlisted)


def with_named(store, book: Codebook, coding: dict | None, paying: list[dict]) -> dict | None:
    """The coding of an invoice with the workbook's codes that a colleague named in the email that says OK to pay it
    (``paying``: ``bills.paying``), first of those also possible. Offered, never chosen: a person confirms it."""
    if not coding or coding["status"] == "confirmed":
        return coding
    from controller_inbox.pay_word import typed

    taken = {code_key(item["code"]) for item in coding["codes"]}
    named = []
    for said in (bill["ok"] for bill in paying):
        email = store.get_email(said["email_id"]) if said and said["by"] == "mail" else None
        text = typed(email.body_text or "")[:20_000] if email else ""
        for code in book.codes if text else ():
            # A short number alone could be anything: only right after "code".
            pattern = _pattern(code) or re.compile(rf"\bcod(?:e|ed|ing)\b[^\d\n]{{0,20}}{re.escape(code.code)}(?![\w-])", re.IGNORECASE)
            if code.key not in taken and pattern.search(text):
                taken.add(code.key)
                named.append({"code": code.code, "description": code.description, "source": f"{said['who']} named it, {said['day_label']}", "named": True})
    if not named:
        return coding
    known = {code_key(item["code"]) for item in named}
    return {**coding, "others": [*named, *(item for item in coding["others"] if code_key(item["code"]) not in known)]}


def choices(book: Codebook, coding: dict | None) -> list[dict]:
    """The workbook for the Revise list: the current codes ticked first, then likely ones, then the rest."""
    current = {code_key(item["code"]) for item in (coding or {}).get("codes", [])}
    likely = {code_key(item["code"]) for item in (coding or {}).get("others", [])}

    def rank(code: CostCode) -> int:
        return 0 if code.key in current else 1 if code.key in likely else 2

    return [
        {"code": code.code, "description": code.description, "checked": code.key in current, "likely": code.key in likely}
        for code in sorted(book.codes, key=rank)
    ]


# Keeping the store up to date ---------------------------------------------------------------


# Goes up when a suggestion or its reason comes out differently: one saved before is worked out again.
SUGGESTIONS = 3


def _stamp(book: Codebook, email: EmailRecord) -> str:
    text = "\n".join(text for _where, text in _sources(email))
    return hashlib.sha256(f"{SUGGESTIONS}\n{book.signature}\n{email.sender_email}\n{text}".encode()).hexdigest()[:16]


# Invoices read together by ``refresh``.
_BATCH = 200


def refresh(store, settings, *, email_ids: list[str] | None = None, force: bool = False) -> int:
    """Suggest codes for AP invoices that are new, changed, or checked against an older workbook.

    A coding you confirmed is never replaced. Mail that is no longer an AP invoice loses an
    unconfirmed suggestion, as does one held as possible payment fraud until it is cleared. While a workbook can't be
    opened (Excel has it), the suggestions there are stay, and what is new is checked again later. Returns how many
    invoices were checked.
    """
    from controller_inbox.fraud import attachments_locked

    book = load(settings)
    # A confirmed coding is never touched below, so a full check doesn't read those invoices at all.
    ids = store.ap_invoice_ids(unconfirmed=True) if email_ids is None else list(email_ids)
    checked = 0
    again: list[str] = []
    for start in range(0, len(ids), _BATCH):
        batch = ids[start : start + _BATCH]
        # Read a batch at a time; ``codings`` follows what is saved and deleted here, so an id listed twice is
        # seen as it is by then.
        codings = store.cost_codings_for(batch)
        emails = store.get_emails(batch)
        invoices = store.bringing_invoices(batch)
        past = _Past(store, settings)
        found = []
        for email_id in batch:
            current = codings.get(email_id)
            if current and current["status"] == "confirmed":
                continue
            email = emails.get(email_id)
            # One that passes on a held invoice has nothing to code until that is checked.
            if email is None or email_id not in invoices or attachments_locked(email) or "carries_held_mail" in email.flags:
                if current:
                    store.delete_cost_coding(email_id)
                    codings.pop(email_id, None)
                continue
            if current and book.unread:
                continue
            stamp = _stamp(book, email)
            if current and current["signature"] == stamp and not force:
                continue
            suggestion = suggest(store, email, book, past=past)
            found.append({
                "email_id": email_id,
                "status": suggestion.status,
                "codes": suggestion.codes,
                "others": suggestion.others,
                "unlisted": suggestion.unlisted,
                "signature": stamp,
                "read_as": email.read_as,
            })
            codings[email_id] = {"status": suggestion.status, "signature": stamp}
            checked += 1
        # In one write: a write for each took most of a long check's time. What it leaves out was confirmed meanwhile,
        # which stays, or was filed otherwise, and is checked as it is now.
        left = store.save_cost_codings(found)
        checked -= len(left)
        again += left
    if again:
        checked += refresh(store, settings, email_ids=again, force=force)
    if book.unread:
        if checked:  # worked out without the codes of the workbook that couldn't be opened
            store.set_state(SIGNATURE_KEY, "")
    elif email_ids is None:
        store.set_state(SIGNATURE_KEY, book.signature)
    return checked


def refresh_if_changed(store, settings) -> None:
    """Check every AP invoice again when the workbook has changed since the last check."""
    book = load(settings)
    if not book.unread and store.get_state(SIGNATURE_KEY) != book.signature:
        refresh(store, settings)


def confirm(store, settings, email_id: str, shown: list[str] | None = None) -> None:
    """Confirm the suggested codes. ``shown``: the codes the page had when Confirm was pressed. When the invoice was
    checked again since and other codes are suggested now, the ones you saw are what you agreed to."""
    current = store.cost_coding(email_id)
    if shown and [code_key(code) for code in shown] != [code_key(item["code"]) for item in (current or {}).get("codes", [])]:
        return revise(store, settings, email_id, shown)
    if not current or not current["codes"]:
        raise ValueError("There is no code to confirm yet. Choose one first.")
    store.save_cost_coding(
        email_id,
        status="confirmed",
        codes=current["codes"],
        others=current["others"],
        unlisted=current["unlisted"],
        signature=current["signature"],
        decided_at=_now(),
        vendor=_vendor_kept(store, settings, email_id),
    )
    _recheck_sender(store, settings, email_id)


def revise(store, settings, email_id: str, codes: list[str]) -> None:
    """Replace the suggestion with codes picked from the workbook, and confirm them."""
    book = load(settings)
    chosen = []
    for code in dict.fromkeys(code.strip() for code in codes if code and code.strip()):
        listed = book.find(code)
        if listed is None:
            raise ValueError(book.warnings[0] if book.unread else f"{code} is not in the cost code workbook.")
        chosen.append({"code": listed.code, "description": listed.description, "source": YOU, "where": "", "evidence": ""})
    if not chosen:
        raise ValueError("Pick at least one code.")
    current = store.cost_coding(email_id) or {}
    store.save_cost_coding(
        email_id,
        status="confirmed",
        codes=chosen,
        others=current.get("others", []),
        unlisted=current.get("unlisted", []),
        signature=current.get("signature", ""),
        decided_at=_now(),
        vendor=_vendor_kept(store, settings, email_id),
    )
    _recheck_sender(store, settings, email_id)


def _vendor_kept(store, settings, email_id: str) -> dict:
    """Whose invoice it is, kept with the codes you confirm: it is still told apart from the address's other vendors
    once its email is deleted in Outlook."""
    email = store.get_email(email_id)
    return asdict(_vendor_of(email, _mailbox(settings))) if email else {}


def _recheck_sender(store, settings, email_id: str) -> None:
    """Other open invoices from this sender may now follow what was just confirmed."""
    email = store.get_email(email_id)
    if email and email.sender_email:
        others = [other for other in store.email_ids_from(sender=email.sender_email) if other != email_id]
        refresh(store, settings, email_ids=others, force=True)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
