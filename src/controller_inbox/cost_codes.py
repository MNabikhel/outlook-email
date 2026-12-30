"""AP invoice cost coding against the user's own list of JDE cost codes.

The codes live in a workbook the user keeps (two columns: Description and Cost Code) in the
``AP cost codes`` folder. CloseDesk never ships codes of its own. For an AP invoice it looks
for those codes where AP writes them: stamped or typed on the invoice, or in the email.

E1 JDE codes are a business unit, an object and a subsidiary joined by periods
(``1100.6110.100``). A scan may read a period as a comma, an O for a zero, or drop the
business unit's leading zeros, so each code is matched with those slips allowed.

When no code is printed, the code you last confirmed for the same vendor comes next (on the
job the invoice names, when that is a business unit of the workbook), then descriptions whose words are on the invoice (its tax and freight lines aren't what was bought).
Every suggestion waits for Confirm or Revise.
"""

from __future__ import annotations

import hashlib
import re
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from functools import cached_property, lru_cache
from pathlib import Path

from controller_inbox import company
from controller_inbox.models import EmailRecord
from controller_inbox.patterns import when_used
from controller_inbox.senders import Vendor, same_vendor, vendor_of

WORKBOOK = "AP cost codes.xlsx"
HEADERS = ("Description", "Cost Code")
SIGNATURE_KEY = "cost_codes_signature"

ON_INVOICE = "on the invoice"
SENDER_HISTORY = "you used it for this vendor"
SAME_ADDRESS = "you used it for another invoice from this address"
SAME_ACCOUNT = "the account you used for this vendor on {unit}, under this job"
OTHER_JOB = "last used on {unit}"
DESCRIPTION = "description matches"
YOU = "chosen by you"

# A digit a scan commonly reads as a letter, and back.
_LOOKALIKE = {"0": "[0O]", "1": "[1Il|]", "5": "[5S]", "8": "[8B]"}
_SEPARATOR = r"\s?[.,·]\s?"
_BEFORE = r"(?<![\w.,$€£])"
_AFTER = r"(?![\w]|[.,]\w)"
# Any code-shaped number when the workbook gives no shapes to go by: a business unit, an
# object of four to six digits, and an optional subsidiary.
_GENERIC_SHAPE = when_used(_BEFORE + r"\d{2,12}\.\d{4,6}(?:\.[0-9A-Z]{1,8})?" + _AFTER)
# What gets typed in the code column where there is no code yet, or to add one up.
_NO_CODE = frozenset("tbd|tba|tbc|n/a|na|none|nil|pending|unknown|total|totals|subtotal|sub total|grand total".split("|"))
_STOP = frozenset(
    "the and for with from per inc ltd llc corp company co all any other misc general various".split()
)


@dataclass(frozen=True)
class CostCode:
    code: str
    description: str
    # Typed into a number cell, so Excel may have dropped trailing zeros (1100.6110 -> 1100.611).
    loose: bool = False
    # The heading it is listed under, when that names a job or a building by number ("JOB 2401 - 14 Orchard Lane").
    place: str = ""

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
    # A workbook couldn't be read, for that or any other reason (damaged, half synced): the list may not be all of it.
    failed: bool = False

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

    @cached_property
    def units(self) -> dict[str, "Codebook"]:
        """The codes of each business unit, by its number without leading zeros."""
        found: dict[str, Codebook] = {}
        for code in self.codes:
            if "." in code.key:
                found.setdefault(_unit(code.key), Codebook()).codes.append(code)
        return found

    @property
    def signature(self) -> str:
        text = "\n".join(f"{code.code}\t{code.description}\t{code.loose}\t{code.place}" for code in self.codes)
        return hashlib.sha256(text.encode()).hexdigest()[:16]

    def find(self, code: str) -> CostCode | None:
        key = code_key(code)
        return next((item for item in self.codes if item.key == key), None)

    def used_before(self, code: str) -> CostCode | None:
        """The listed code that a code used before still is. A number cell drops trailing zeros (1100.6110 to 1100.611),
        so one cut short and one typed in full are the same code, when only one can be meant."""
        if found := self.find(code):
            return found
        unit, _, last = code_key(code).partition(".")
        meant = []
        for item in self.codes:
            listed_unit, _, listed = item.key.partition(".")
            if listed_unit != unit or not last or not listed or "." in last + listed:
                continue
            if listed.rstrip("0") != last.rstrip("0"):
                continue
            if len(listed) > len(last):  # the one used before was cut short
                meant.append(item)
            elif item.loose:  # the listed one is, now: keep what was used
                meant.append(CostCode(code, item.description))
        return meant[0] if len(meant) == 1 else None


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


def _unit(code: str) -> str:
    return code_key(code).partition(".")[0]


# "Job 24-118", "Project no. 24118", "PROJECT: 24-118 Riverside", "Job #: 24-118".
_JOB = when_used(r"\b(?:job\s?site|job(?:\s?/\s?po\b)?|project)\s{0,8}(?:(?:no|number|num|id|ref)\b\.?\s{0,8})?(?:[:#|-]\s{0,8}){0,2}(\d{2,8}(?:-\d{2,6}){0,2})(?![\w.,/-]?\d)", re.IGNORECASE)
# "Job: Riverside 24-118": the job's name first, then its number written with its dash, on the same line.
_NAMED_JOB = when_used(r"\bjob(?:[ \t]?name)?[ \t]{0,8}:[ \t]{0,8}(?:(?!(?:invoice|inv|order|no)\b)[a-z][a-z'&.]{0,30}[ \t,–-]{1,4}){1,4}(\d{2}-\d{3})(?![\w.,/-]?\d)", re.IGNORECASE)


def jobs_on(email: EmailRecord) -> set[str]:
    """The jobs an invoice names, as a business unit is written: 24118 for "Job 24-118" and for PO 24-118-031 (the number
    up to one of its dashes, never a part of a group: PO 24-1187 is not job 24-118)."""
    named = {match.group(1) for _where, text in _sources(email) for pattern in (_JOB, _NAMED_JOB) for match in pattern.finditer(text)}
    out = set()
    for number in [*named, *email.extracted.po_numbers]:
        groups = number.split("-")
        out |= {"".join(groups[: n + 1]).lstrip("0").upper() for n in range(len(groups))}
    return {job for job in out if len(job) >= 4}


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


# Lists kept in a kind of file that isn't read.
_NOT_READ = {".xls", ".xlsb", ".ods", ".csv", ".tsv", ".numbers"}


def _in_folder(folder: Path) -> tuple[list[Path], list[Path], tuple | None]:
    """The workbooks of the folder, the lists in it that aren't read, and what changes when one of them does (None while
    one is being replaced)."""
    files = _workbooks(folder)
    others = sorted(path for path in folder.iterdir() if path.suffix.lower() in _NOT_READ and not path.name.startswith(("~$", "."))) if folder.is_dir() else []
    try:
        return files, others, tuple((str(path), path.stat().st_mtime_ns, path.stat().st_size) for path in [*files, *others])
    except OSError:
        return files, others, None


NO_CODES_KEY = "cost_codes_none_in"


def without_codes(store, settings) -> bool:
    """Whether the workbooks were read and list no code yet. Remembered for the very files it was found in, as every start
    asks: reading them again needs all of openpyxl, three hundred files to load before the first page."""
    stamp = _in_folder(settings.cost_codes_folder)[2]
    # And for the way they are read: an update may find codes where there were none.
    mark = hashlib.sha256(repr(stamp).encode() + _this_file()).hexdigest()
    if stamp is not None and store.get_state(NO_CODES_KEY) == mark:
        return True
    book = load(settings)
    none = not book.codes and not book.failed
    if none and stamp is not None and _in_folder(settings.cost_codes_folder)[2] == stamp:
        store.set_state(NO_CODES_KEY, mark)
    return none


@lru_cache(maxsize=1)
def _this_file() -> bytes:
    return Path(__file__).read_bytes()


def load(settings) -> Codebook:
    """Every code in the folder's workbooks. Read again only when a workbook changes, or when one couldn't be opened."""
    folder = settings.cost_codes_folder
    files, others, stamp = _in_folder(folder)
    with _cache_lock:
        if stamp in _cache:
            return _cache[stamp]
    book = Codebook(files=[path.name for path in files])
    seen: dict[str, str] = {}
    twice: dict[str, str] = {}
    for path in files:
        try:
            _read_workbook(path, book, seen, twice)
        except Exception as exc:  # a workbook open in Excel or damaged: say so, keep the rest
            book.unread = book.unread or isinstance(exc, OSError)
            book.failed = True
            # First: it says why codes are missing.
            book.warnings.insert(0, f"{path.name} couldn't be read ({exc.__class__.__name__}). Close it in Excel and check again.")
    if twice:
        said = "; ".join(list(twice.values())[:3]) + ("; and more" if len(twice) > 3 else "")
        book.warnings.append(
            f"{len(twice)} code{'s are' if len(twice) != 1 else ' is'} listed more than once with different descriptions, "
            f"and only the first of each is used: {said}."
        )
    # Only while there are no codes: once read, an old copy or an export left in the folder is no trouble.
    for path in others if not book.codes else ():
        book.warnings.append(f"{path.name} isn't read: cost codes are read from .xlsx workbooks. Open it in Excel and save it as .xlsx in this folder.")
    # One that Excel had open can be read once it is closed, with nothing in the file changed: never kept.
    if stamp is not None and not book.unread:
        with _cache_lock:
            _cache.clear()
            _cache[stamp] = book
    return book


def _read_workbook(path: Path, book: Codebook, seen: dict[str, str], twice: dict[str, str]) -> None:
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        numbers, left_out = 0, 0
        places: dict[str, str] = {}  # the heading each code is listed under
        # Whether a code was read, a sheet had the two headings, and a sheet without them had a table.
        found, headed, unheaded = False, False, False
        in_sight = False  # a sheet that isn't hidden has codes
        unread: list[str] = []  # sheets and tables that look like codes and weren't read
        hidden: list[str] = []
        # Hidden sheets last: a retired list kept out of sight is used only when nothing in sight has codes.
        for sheet in sorted(workbook.worksheets, key=lambda item: item.sheet_state != "visible"):
            out_of_sight = sheet.sheet_state != "visible"
            sheet.reset_dimensions()  # some programs write the sheet's size wrong, and only that much would be read
            rows = sheet.iter_rows()
            columns, parts = None, ()
            for _ in range(30):  # under a title, a logo and notes
                row = next(rows, None)
                if row is None:
                    break
                labels = _labels(tuple(cell.value for cell in row))
                joined = _joined_columns(labels)
                columns = (joined[0], joined[1][1]) if joined else _header_columns(tuple(cell.value for cell in row))
                if columns:
                    parts = joined[1] if joined else ()
                    break
            listed: list[tuple] = []  # code, loose, description, the row's cells
            missing = 0
            # "Object Code" is a heading of codes by itself: a row of such a list is a code without a business unit too.
            alone = bool(parts) and "code" in labels[parts[1]]
            if columns:
                headed = True
                describe, coded = columns
                heading = str(row[coded].value).strip().casefold()
                headings = [str(cell.value).strip() if cell.value is not None else "" for cell in row]
                place = ""
                rows = list(rows)
                # Whether this list writes its codes as words ("Rent"): then a word alone on a row is one of them.
                in_words = any(_filled(row) > 1 and _in_words(row, coded) for row in rows)
                for at, row in enumerate(rows):
                    values = tuple(cell.value for cell in row)
                    heading_row = _heading_row(values)
                    # "Travel" alone under Cost Code, with no description, is a code unless it plainly heads a group.
                    if heading_row and not (_bare_code(row, coded, heading, columns) and (in_words or not _above_codes(rows, at, describe, coded))):
                        place = heading_row if any(ch.isdigit() for ch in heading_row) else ""
                        continue
                    if parts:
                        pieces = [_cell_code(row, at)[0] for at in parts]
                        unit, account = pieces[0], pieces[1]
                        if not any(ch.isdigit() for ch in account):
                            continue
                        # A business unit has a number in it: "All" or a department's name is not one.
                        if not any(ch.isdigit() for ch in unit) or unit.startswith("#"):
                            if not alone:
                                missing += 1
                                continue
                            code, loose = _cell_code(row, coded)
                        else:
                            if len(_segments(account)) > 1 and _unit(account) == _unit(unit):
                                pieces = pieces[1:]  # the object cell already starts with the business unit
                            code, loose = ".".join(piece for piece in pieces if piece and not piece.startswith("#")), False
                    else:
                        code, loose = _cell_code(row, coded)
                        if not _segments(code) or not _is_code(code, heading, values, columns):
                            continue
                    said = row[describe].value if describe < len(row) else None
                    listed.append((code, loose, str(said).strip() if said is not None else "", values))
                    places.setdefault(code_key(code), place)
                # A bank's account numbers are not cost codes.
                if not parts and labels[coded] in _ACCOUNT_NUMBER and ("bank" in sheet.title.casefold() or any(_BANK_NUMBER.fullmatch(item[0]) for item in listed)):
                    columns, listed = None, []
            if not columns:
                # A table under other headings, not a sheet of notes: two cells filled side by side.
                unheaded = unheaded or any(sum(cell.value is not None for cell in row) > 1 for row in sheet.iter_rows(max_row=60))
                if not out_of_sight and _looks_like_codes(sheet):
                    unread.append(f'the sheet "{sheet.title}"')
                continue
            if out_of_sight and in_sight:
                if any(code_key(item[0]) not in seen for item in listed):
                    hidden.append(f'"{sheet.title}"')
                continue
            if _second_table(labels, columns):
                unread.append(f'the second table on the sheet "{sheet.title}"')
            left_out += missing
            if not parts and listed:
                half = _half_codes(headings, columns, listed)
                if half:
                    said = " and ".join(f'"{headings[at]}"' for at in half)
                    book.warnings.append(
                        f'The sheet "{sheet.title}" of {path.name} has {said} as well as "{headings[columns[1]]}". CloseDesk '
                        f'reads only "{headings[columns[1]]}", so the codes listed may be only part of yours. If they are, '
                        "add a column headed Full Code with each whole code written out, such as 1100.6110.100."
                    )
            for code, loose, description, _values in listed:
                found = True
                in_sight = in_sight or not out_of_sight
                key = code_key(code)
                if key in seen:
                    if description and seen[key] and description.casefold().split() != seen[key].casefold().split():
                        twice.setdefault(key, f'{code} ("{seen[key]}", not "{description}")')
                    continue
                seen[key] = description
                numbers += loose
                book.codes.append(CostCode(code, description, loose, places.get(key, "")))
        if not found and (unheaded or not headed):
            book.warnings.append(
                f"No cost codes were read from {path.name}: no sheet with codes has the headings Description and Cost Code. "
                "Put those two headings, side by side in one row, above your list and save it."
            )
        elif unread:
            book.warnings.append(
                f"Not read from {path.name}: {', '.join(unread)}. It looks like it lists codes. To have them read, put them "
                "under a Description heading and a Cost Code heading, on a sheet of their own."
            )
        if hidden:
            book.warnings.append(
                f"Codes on hidden sheets of {path.name} are not used: {', '.join(hidden)}. Unhide a sheet to use its codes."
            )
        if left_out:
            book.warnings.append(
                f"{left_out} row{'s' if left_out != 1 else ''} of {path.name} {'have' if left_out != 1 else 'has'} an Object "
                f"but no Business Unit and {'were' if left_out != 1 else 'was'} left out. Write the Business Unit on every row."
            )
        if numbers:
            book.warnings.append(
                f"{numbers} code{'s' if numbers != 1 else ''} in {path.name} {'are' if numbers != 1 else 'is'} stored as "
                "numbers, so Excel may have dropped trailing zeros. Format the Cost Code column as Text and retype them."
            )
    finally:
        workbook.close()


def _heading_row(values: tuple) -> str:
    """The words of a row that only heads a group or notes something: one cell filled, holding a few words
    ("Premises", "JOB 2401 - Miller Residence"). A code by itself on a row ("LEGAL", "2401-03-S") is not one."""
    filled = [value for value in values if value is not None and str(value).strip()]
    if len(filled) != 1 or not isinstance(filled[0], str):
        return ""
    said = filled[0].strip()
    words = [word for word in said.split() if sum(ch.isalpha() for ch in word) > 1]
    lower = not any(ch.isdigit() for ch in said) and any(ch.islower() for ch in said)
    return said if len(words) >= 3 or lower else ""


def _filled(row: tuple) -> int:
    return sum(cell.value is not None and bool(str(cell.value).strip()) for cell in row)


def _in_words(row: tuple, coded: int) -> bool:
    """Whether a row's code is written as words: no digits, and not all capitals."""
    said = _cell_code(row, coded)[0]
    return not any(ch.isdigit() for ch in said) and any(ch.islower() for ch in said)


def _bare_code(row: tuple, coded: int, heading: str, columns: tuple[int, int]) -> bool:
    """Whether a row's one cell sits under the code heading and could be a code of words alone."""
    said = _cell_code(row, coded)[0]
    return not any(ch.isdigit() for ch in said) and _is_code(said, heading, tuple(cell.value for cell in row), columns)


def _above_codes(rows: list, at: int, describe: int, coded: int) -> bool:
    """Whether the next row with anything on it has both a code and a description, as under a group's heading."""
    below = next((row for row in rows[at + 1 :] if _filled(row)), None)
    return below is not None and all(i < len(below) and str(below[i].value or "").strip() for i in (describe, coded))


def _cell_code(row: tuple, at: int) -> tuple[str, bool]:
    """A cell of a row as a code, and whether Excel may have dropped its trailing zeros."""
    cell = row[at] if at < len(row) else None
    value = cell.value if cell is not None else None
    # A number shows as its cell's format says: 1234 in a 00000 cell is the code 01234.
    shown = _as_formatted(value, cell.number_format) if type(value) in (int, float) else ""
    return (shown, False) if shown else _code_text(value)


def _labels(row: tuple) -> list[str]:
    """A row's cells as headings are compared: small letters, without dots and dashes, "#" read as "no"."""
    return [
        " ".join(re.sub(r"[._:*-]+", " ", str(value).lower().replace("#", " no ")).split()) if value is not None else ""
        for value in row
    ]


def _describes(label: str) -> bool:
    return "description" in label or label in {"desc", "name", "what it is for", "what it's for", "used for"}


# JD Edwards writes one code over two or three columns: the business unit, the object and the subsidiary.
_UNIT_HEADINGS = frozenset({"business unit", "bu", "business unit code", "bu code", "business unit no", "business unit number"})
_OBJECT_HEADINGS = frozenset({"object", "obj", "object account", "object code", "object no", "object number", "object acct"})
_SUB_HEADINGS = frozenset({"subsidiary", "sub", "subsidiary code", "sub code", "subsidiary account"})
# Headings of a list of codes that don't say "code". An account number could be a bank's: see _header_columns.
_GL_NUMBER = frozenset({"gl", "gl no", "gl number", "gl account no", "gl account number"})
_COST_CENTRE = frozenset({"cost centre", "cost center"})
_ACCOUNT_NUMBER = frozenset({"account number", "account no"})
_NOT_OUR_CODE = frozenset({"sort code", "swift code", "bank code", "zip code", "post code", "postal code"})
_BANKING = when_used(r"\b(?:bank|routing|iban|swift|bsb|sort code|transit|institution|vendor|supplier|customer|client|payee|balance)\b")
_BANK_NUMBER = when_used(r"(?:\d[ -]?){8,}|[A-Za-z]{2}\d{2}(?: ?[0-9A-Za-z]){11,}")


def _joined_columns(labels: list[str]) -> tuple[int, tuple[int, ...]] | None:
    """The description column and the columns that together make one code, when the headings leave no doubt:
    a business unit and an object, with or without a subsidiary, and no other column of codes."""
    unit, account, sub = (
        next((i for i, label in enumerate(labels) if label in names), None)
        for names in (_UNIT_HEADINGS, _OBJECT_HEADINGS, _SUB_HEADINGS)
    )
    if unit is None or account is None:
        return None
    parts = (unit, account) if sub is None else (unit, account, sub)
    other = _ACCOUNT_NUMBER | _GL_NUMBER | {"account", "gl account"}
    if any(i not in parts and (label in other or ("code" in label and "description" not in label and not _OTHER_CODE.search(label))) for i, label in enumerate(labels)):
        return None
    describing = [i for i, label in enumerate(labels) if _describes(label)]
    if not describing:
        return None
    # "Description" alone, else the object's own description, not the business unit's.
    describe = next((i for i in describing if labels[i] == "description"), None)
    if describe is None:
        describe = next((i for i in describing if "obj" in labels[i] or "account" in labels[i]), describing[0])
    return describe, parts


# A column of one of these numbers isn't the account's code ("Account | Description | Tax Code", "Job Code").
# Also written as one word ("TaxCode", "JobCode").
_OTHER_CODE = when_used(r"tax|\b(?:job|vendor|supplier|company|customer|employee)")
# "Cost Code", "JDE Cost Code #", "Cost Code (JDE)"; not "Cost Code Active" or "Cost Code Category".
_COST_CODE = when_used(r"cost code(?:s)?(?:\s*(?:no|number|\([^)]*\)))*$")


def _header_columns(row: tuple) -> tuple[int, int] | None:
    labels = [re.sub(r"cost ?code", "cost code", label) for label in _labels(row)]
    describe = next((i for i, label in enumerate(labels) if _describes(label)), None)

    def first(wanted) -> int | None:
        return next((i for i, label in enumerate(labels) if i != describe and wanted(label)), None)

    def of_codes(label: str) -> bool:
        return "code" in label and label not in _NOT_OUR_CODE and not _OTHER_CODE.search(label)

    # A column that says it holds the whole code comes before any other that says "code".
    coded = first(lambda label: label in {"full code", "full cost code"})
    # "Cost Code" itself comes first, then a heading that ends with those words, then another "code". "Cost Code
    # Description" says what the code is for, not the code.
    if coded is None:
        coded = first(lambda label: label == "cost code")
    if coded is None:
        coded = first(lambda label: _COST_CODE.search(label) and "description" not in label)
    if coded is None:
        coded = first(lambda label: of_codes(label) and "description" not in label)
    if coded is None:
        coded = first(lambda label: of_codes(label) or label in {"account", "gl account"})
    if coded is None:
        coded = first(lambda label: label in _GL_NUMBER)
    if coded is None:
        coded = first(lambda label: label in _COST_CENTRE)
    # An account number is a code only beside a Description, in a table that isn't about banks, vendors or customers.
    if coded is None and describe is not None and "desc" in labels[describe] and not any(_BANKING.search(label) for label in labels):
        coded = first(lambda label: label in _ACCOUNT_NUMBER)
    # "GL # | Account": the account's name says what the number is for.
    if describe is None or coded is None:
        return None
    return describe, coded


def _half_codes(headings: list[str], columns: tuple[int, int], listed: list[tuple]) -> list[int]:
    """The other columns that look like part of each code ("Job" beside "Cost Code", "Cost Type" beside "Phase"),
    so that what was read may be only half of it."""
    labels = _labels(tuple(headings))
    describe, coded = columns
    if labels[coded] in {"full code", "full cost code"}:
        return []
    codes = [item[0] for item in listed]
    # "1100.6110.100" is whole already.
    if sum(len(_segments(code)) > 1 and len(_segments(code)[1]) >= 4 for code in codes) * 2 > len(codes):
        return []
    names = r"(?:job|phase)(?: (?:code|no|number))?|cost type|business unit(?: code| no| number)?|bu|object(?: account| code)?|subsidiary|sub(?: code)?|cost cent(?:re|er)(?: code)?"
    if "account" in labels[coded] or labels[coded].startswith("gl"):
        names += r"|department|dept(?: code)?"
    out = []
    for at, label in enumerate(labels):
        if at in (describe, coded) or not re.fullmatch(names, label):
            continue
        pairs = [(str(values[at]).strip(), code) for code, _loose, _said, values in listed if at < len(values) and values[at] is not None]
        # Words ("Framing") only group the rows, except a cost type; a part already written in the code is no other part.
        short = [(part, code) for part, code in pairs if part and (label == "cost type" or len(part) <= 3 or any(ch.isdigit() for ch in part))]
        # A phase that starts each code ("03" of 03300) only groups them.
        if label.startswith("phase") and sum(code.startswith(part) for part, code in short) * 2 > len(short):
            continue
        # "Subcontract" beside "2401-03-S": the cost type is in the code, as its first letter.
        if label == "cost type" and sum(re.split(r"[\s./-]+", code)[-1].casefold() == part[:1].casefold() for part, code in short) * 2 > len(short):
            continue
        inside = sum(part.casefold() in re.split(r"[\s./-]+", code.casefold()) or (len(part) > 3 and part.casefold() in code.casefold()) for part, code in short)
        if short and inside * 2 <= len(short):
            out.append(at)
    return out


def _second_table(labels: list[str], columns: tuple[int, int]) -> bool:
    """Whether the heading row has another table beside the one read, past an empty column."""
    after = max(columns) + 1
    gap = next((i for i in range(after, len(labels)) if not labels[i]), None)
    return gap is not None and _header_columns(tuple(labels[gap:])) is not None


def _looks_like_codes(sheet) -> bool:
    """Whether a sheet that wasn't read holds codes: a heading such as "GL Number", or several codes with periods."""
    codes = 0
    for row in sheet.iter_rows(max_row=60):
        labels = [label for label in _labels(tuple(cell.value for cell in row)) if label]
        if len(labels) < 2:
            continue
        if any(
            label in _GL_NUMBER | _COST_CENTRE | _OBJECT_HEADINGS or (len(label.split()) <= 3 and re.search(r"\b(?:cost|gl|account|phase|jde) code\b", label))
            for label in labels
        ):
            return True
        codes += any(isinstance(cell.value, str) and re.fullmatch(r"\s*\d{3,}\.\d{4,6}(?:\.\w{1,8})?\s*", cell.value) and not re.search(r"\.0+\s*$", cell.value) for cell in row)
    return codes >= 3


def _is_code(code: str, heading: str, values: tuple, columns: tuple[int, int]) -> bool:
    """Whether a cell of the code column holds a code. Codes of letters alone count ("LEGAL", "G&A"); Excel's error
    values, placeholders, sentences and headings typed again further down don't."""
    if code.startswith("#"):
        return False
    if any(ch.isdigit() for ch in code):
        return True
    said = code.casefold()
    if said in _NO_CODE or said == heading or len(code.split()) > 3 or not any(ch.isalpha() for ch in code):
        return False
    return _header_columns(values) != columns


def _as_formatted(value: int | float, number_format: str) -> str:
    """A number as a format of zeros shows it ("00000", "00-000", "0000.0000", "0000\\.0000"), or "" for any other format and for one
    that would round it. "0.00" on a whole number is how amounts look, not part of the code."""
    # \. and "." are a period written between the digits, not a decimal point.
    shape = number_format.partition(";")[0].replace('"."', r"\.").replace(r"\-", "-").replace('"', "")
    match = re.fullmatch(r"(0+(?:(?:-|\\\.)0+)*)(?:\.(0+))?", shape)
    if not match or value < 0:
        return ""
    parts, places = re.split(r"(-|\\\.)", match.group(1)), len(match.group(2) or "")
    if round(value, places) != value or (0 < places < 3 and value == int(value)) or (places and len(parts) > 1):
        return ""
    if places:
        return f"{value:0{len(parts[0]) + places + 1}.{places}f}"
    digits = f"{int(value):0{sum(map(len, parts[::2]))}d}"
    shown = ""
    for separator, group in zip(parts[-2::-2], parts[::-2]):
        digits, shown = digits[: -len(group)], separator[-1] + digits[-len(group) :] + shown
    return digits + shown


def _code_text(value) -> tuple[str, bool]:
    if value is None or isinstance(value, bool):
        return "", False
    if isinstance(value, float):
        return (f"{value:.6f}".rstrip("0").rstrip(".") if not value.is_integer() else str(int(value))), True
    if isinstance(value, int):
        return str(value), False  # a whole number has no trailing zeros to lose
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


# What a number is when these words stand just before it: a purchase order, an account or a phone, not a code.
# "GL account", "expense account" and "Account code" are codes.
_OTHER_NUMBER = when_used(
    r"(?<!gl )(?<!g/l )(?<!cost )(?<!ledger )(?<!expense )(?<!charge to )(?<!code to )(?<![\w/])(?:p\.?o\.?|purchase order|account|acct|a/c|customer|phone|tel)\.?(?:\s*(?:number|no\.?|#))?\s*[:#]?\s*$", re.I
)


def codes_on(email: EmailRecord, book: Codebook) -> list[dict]:
    """Workbook codes written on the invoice or in the email, in the order they appear."""
    hits: list[tuple[int, int, int, CostCode, str, str]] = []
    read = [(order, where, text, _as_read(text)) for order, (where, text) in enumerate(_sources(email))]
    for code, characters, pattern in book.patterns:
        for order, where, text, as_read in read:
            if characters not in as_read:
                continue
            digits = code.code.isdigit()  # "1100.6110" is plainly a code; "30061100" after "PO" is a PO number
            hits += [
                (order, match.start(), match.end(), code, where, text)
                for match in pattern.finditer(text)
                if not (digits and _OTHER_NUMBER.search(text[max(0, match.start() - 40) : match.start()]))
            ]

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


# Words that say the next thing is a cost code: "Cost code:", "GL", "charge to", or "code" before a colon or
# starting a line. Not an account, PO, phone, zip or promo number.
_NAMING = when_used(
    r"(?:\b(?:(?:cost|job|gl|g/l|account|charge|ledger|expense|budget|phase|your)\s+cod(?:e|ing)|coding|(?:gl|g/l)(?:\s+(?:code|account|no\.?))?"
    r"|(?:charge|book)(?:\s+(?:this|it))?\s+to|please\s+charge)(?!\w)(?:\s*[#:=])?"
    # "Code" by itself starts a line or follows punctuation: a door, entry or HS code is something else.
    r"|(?:(?:\bplease|\bkindly|\band)\s+|(?:^|(?<=[.,;:(]))[ \t]*)code(?:\s+(?:this|it))?\s+to(?!\w)"
    r"|(?:^|(?<=[.(]))[ \t]*code\b(?:[ \t]*:)?|(?<=[,;|\-\u2013\u2014])[ \t]*code[ \t]*:)[ \t]*",
    re.I | re.M,
)
_TOKEN = when_used(r"[A-Za-z0-9]+(?:[-./][A-Za-z0-9]+)*")
_DATE_OR_AMOUNT = when_used(r"\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}$|\d+\.(?:\d{2}|00+)$")
# A year, a policy term ("2026-2027") or an insurance limit ("1000000") after "GL" is not a code.
_YEAR_OR_LIMIT = when_used(r"20[2-3]\d(?:[-/](?:20)?[2-3]\d)?$|[1-9]0{5,}$")


def _plain(code: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", code.upper())


def named_codes(email: EmailRecord, book: Codebook) -> tuple[list[dict], list[str]]:
    """What the invoice or email calls its cost code: those in the workbook, however they are spaced or dashed, and
    those the workbook doesn't have."""
    digit_lengths = {len(_plain(code.code)) for code in book.codes if any(ch.isdigit() for ch in code.code)}
    letters = any(not any(ch.isdigit() for ch in code.code) for code in book.codes)
    listed: dict[str, dict] = {}
    unlisted: list[str] = []
    starts = {code.code[: at.start()].upper() for code in book.codes for at in re.finditer(r"[\s./-]", code.code)}
    for where, text in _sources(email) if book.codes else ():
        for said in _NAMING.finditer(text):
            rest = text[said.end() : said.end() + 60]
            best = None
            for code in book.codes:
                plain = _plain(code.code)
                if not plain:
                    continue
                # A code of letters alone is written in capitals: "code to rent" names none.
                flags = re.I if any(ch.isdigit() for ch in plain) else 0
                found = re.match(r"[\s.\-/]?".join(plain) + r"(?![\w]|-\w)", rest, flags)
                if found and (best is None or len(plain) > len(_plain(best.code))):
                    best = code
            if best:
                listed.setdefault(best.key, {
                    "code": best.code,
                    "description": best.description,
                    "source": ON_INVOICE,
                    "where": where,
                    "evidence": _snippet(text, said.start(), said.end()),
                })
                continue
            token = _TOKEN.match(rest)
            if not token or len(_plain(token[0])) < 3 or _DATE_OR_AMOUNT.match(token[0]):
                continue
            word = token[0]
            # "TBD" or "see above" names nothing; "2401" beside 2401-06-M is the job's number, not a code of its own.
            if word.casefold() in _NO_CODE or word.casefold() in {"see", "please"} or _YEAR_OR_LIMIT.match(word) or word.upper() in starts:
                continue
            digits = any(ch.isdigit() for ch in word) and any(abs(len(_plain(word)) - size) <= 2 for size in digit_lengths)
            capitals = letters and word[0].isalpha() and word == word.upper() and ("-" in word or ":" in said[0])
            if (digits or capitals) and word not in unlisted:
                unlisted.append(word)
    return list(listed.values()), unlisted


def _places_named(email: EmailRecord, book: Codebook) -> set[str]:
    """The workbook's job or building headings that the invoice or email names, by number, name or address."""
    text = " " + " ".join(re.findall(r"[a-z0-9]+", " ".join(text for _where, text in _sources(email)).lower())) + " "
    out = set()
    for place in {code.place for code in book.codes if code.place}:
        for part in re.split(r"\s+[-\u2013\u2014]\s+|[,()|:]", place.lower()):
            words = re.findall(r"[a-z0-9]+", part)
            if len(words) > 1 and f" {' '.join(words)} " in text:
                out.add(place)
    return out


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
_CHARGE = when_used(
    rf"\W*(?:(?:estimated|plus|add|less|total)\s+)?(?:{_CHARGE_WORD})(?:\s*(?:&|and|/|\+)\s*(?:{_CHARGE_WORD}))*"
    r"(?:\s+(?:charges?|fees?|costs?|amount|rate|total|surcharge|prepaid|collect|included|exempt))*"
    r"(?:[^A-Za-z]|\b(?:on|of|at|USD|CAD|EUR|GBP|JMD|AUD|NZD)\b){0,120}",
    re.I,
)
# "Freight terms: Prepaid", "Ship via: UPS Freight", "Tax ID: 12-3456789": nothing on the bill at all.
_TERMS = when_used(
    r"\W*(?:(?:freight|shipping|delivery|tax|vat|gst)\s+(?:terms?|method|via|id|no|number|reg\w*|date|instructions?)|(?:ship(?:ped)?|deliver(?:ed)?)\s+(?:via|by|method|date))\b",
    re.I,
)
# A cell as the reader writes it: "A5 (Item): Freight", "Item: Freight".
_CELL_REF = when_used(r"\s*[A-Z]{1,3}\d{1,7}(?:\s?\([^)]{0,80}\))?:\s*")
_CELL_NAME = when_used(r"\s*[A-Za-z][^:|]{0,40}:\s*(?=\S)")
# A row's cells, and the parts of a sentence ("..., freight $9.00, sales tax $17.33."); not the comma of 1,250.00.
_PARTS = when_used(r"\||;|[,.]\s")
_FIGURE = when_used(r"(?<![\d.,])\d[\d,]*(?:\.\d+)?(?![\d%])")
_CENTS = when_used(r"(?<![\d.,])\d[\d,]*\.\d{2}(?!\d)")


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


# The codes confirmed before ----------------------------------------------------------------------------------


class _Past:
    """The codes confirmed before for the same address, each with whose invoice it was; read once for a check of many."""

    def __init__(self, store, settings=None) -> None:
        self.store = store
        self.ours = company.ours(store, settings) if settings is not None else ()
        self._known: dict[str, list[tuple[str, list[dict], EmailRecord | None, Vendor | None]]] = {}

    def codes(self, email: EmailRecord) -> tuple[list[tuple[list[dict], EmailRecord | None]], list[dict]]:
        """The codes confirmed for this email's vendor, the last first, each with its invoice, and, when there are none,
        the last confirmed for another invoice from its address."""
        address = (email.sender_email or "").lower()
        if not address:
            return [], []
        if address not in self._known:
            rows = self.store.confirmed_codes(address)
            emails = self.store.get_emails([email_id for email_id, _codes, _kept in rows])
            # Of an email deleted in Outlook since, the vendor kept with its codes; none kept matches no vendor for sure.
            self._known[address] = [
                (email_id, codes, emails.get(email_id), vendor_of(emails[email_id], self.ours) if email_id in emails else Vendor(**kept) if kept else None)
                for email_id, codes, kept in rows
            ]
        rows = [row for row in self._known[address] if row[0] != email.id and row[1]]
        if not rows:
            return [], []
        vendor = vendor_of(email, self.ours)
        same = [(codes, invoice) for _id, codes, invoice, theirs in rows if theirs and same_vendor(vendor, theirs)]
        return (same, []) if same else ([], rows[0][1])


def _on_this_job(book: Codebook, units: set[str], same: list[tuple[list[dict], EmailRecord | None]]) -> tuple[list[dict], str]:
    """The codes this vendor's invoice for a job is likely to get, all of them the job's: the last you used for it there,
    else the last account you used elsewhere, when the workbook has it under the job. With where they come from."""
    for codes, _invoice in same:
        if all(_unit(item["code"]) in units for item in codes):
            return codes, SENDER_HISTORY
    if same and len(units) == 1:
        [unit] = units
        codes = [book.used_before(".".join([unit, *_segments(item["code"])[1:]])) for item in same[0][0]]
        if all(codes):
            return [{"code": code.code} for code in codes], SAME_ACCOUNT.format(unit=_segments(same[0][0][0]["code"])[0])
    return [], ""


def _only_one(book: Codebook, bought: list[dict]) -> list[dict]:
    """The best description match, unless the workbook describes another code with the same words (one for each job, say):
    nothing on the invoice tells those apart, so they are offered and none is chosen."""
    if not bought:
        return []
    said = _words(bought[0]["description"])
    twins = [code for code, words in book.words if words == said]
    # One account typed as text and again in a number cell, where Excel dropped its last zero, is one code.
    one = len(twins) == 1 or (any(code.loose for code in twins) and len({code.key.rstrip("0") for code in twins}) == 1)
    return bought[:1] if one else []


def _spells_out_another(email: EmailRecord, bought: list[dict], last: list[dict], earlier: EmailRecord | None) -> bool:
    """The invoice has every word of another code's description, two words or more, and none that matches the codes
    used last time ("Courier and postage" from someone last coded to Freelancers). Not so when the earlier invoice had
    those words too: you saw them and picked the code anyway."""
    used = {code_key(item["code"]) for item in last}
    if not bought or any(code_key(item["code"]) in used for item in bought):
        return False
    wanted = _words(bought[0]["description"])

    def has_them(invoice: EmailRecord) -> bool:
        return wanted <= set().union(*(_bought(text[:60_000])[0] for _where, text in _sources(invoice)))

    return len(wanted) > 1 and has_them(email) and not (earlier and has_them(earlier))


def suggest(store, email: EmailRecord, book: Codebook, *, past: _Past | None = None) -> Suggestion:
    named, asked = named_codes(email, book)
    unlisted = list(dict.fromkeys([*asked, *unlisted_codes(email, book)]))[:6]
    printed = codes_on(email, book)
    printed += [item for item in named if item["code"] not in {found["code"] for found in printed}]
    history, address = (past or _Past(store)).codes(email) if not printed else ([], [])
    same, source, before = history[0][0] if history else [], SENDER_HISTORY, []
    jobs = jobs_on(email) if not printed else set()
    units = jobs & set(book.units)
    among = book
    places: set[str] = set()
    if units:
        # Only codes of the job it names: the same words are in the workbook once for every job.
        job = Codebook(codes=[code for unit in sorted(units) for code in book.units[unit].codes])
        bought, charged = _described(email, job)
        among = job
        same, source = _on_this_job(book, units, history)
    else:
        # A bill that names a job or building is never given another one's code.
        places = _places_named(email, book) if not printed else set()
        if places:
            among = Codebook(codes=[code for code in book.codes if not code.place or code.place in places])
        bought, charged = _described(email, among)
        if jobs and history and history[0][1] is not None and (last := {_unit(item["code"]) for item in same} & jobs_on(history[0][1])) and not last & jobs:
            # The last code was for the job that invoice named; this one names another, which the workbook doesn't have.
            same, bought = [], []
    if history and (units or not same):
        before = [item for item in history[0][0] if _unit(item["code"]) not in (units or jobs)]

    def used(items: list[dict], source: str) -> list[dict]:
        out = []
        for item in items:
            listed = book.used_before(item["code"])
            if listed is None and not book.failed:  # taken out of the workbook, or renumbered
                continue
            out.append({
                "code": listed.code if listed else item["code"],
                "description": listed.description if listed else item.get("description", ""),
                "source": source,
                "where": "",
                "evidence": "",
            })
        return out

    # A tax or freight line that matches a code is offered, never suggested: it says nothing about what was bought.
    again = used(same, source)
    # A split with one of its codes gone isn't suggested in part: what is left is only offered.
    whole = again if len(again) == len(same) else []
    if whole and not units and among is not book and not all(among.used_before(item["code"]) for item in whole):
        whole = []  # the last code is for another job or building than the one named
    only = _only_one(among, bought)
    # Listed under a job or building the bill never names: the words alone don't say it is that one.
    if only and not units and not places and getattr(book.used_before(only[0]["code"]), "place", ""):
        only = []
    # The bill spells out another code than last time's: both are offered and you pick.
    if whole and not printed and _spells_out_another(email, bought, whole, history[0][1]):
        whole, only = [], []
    chosen = printed or whole or only
    # The bill names a code the workbook doesn't have: nothing is chosen in its place.
    if asked and not printed:
        chosen, whole = [], []
    part = [] if whole else again
    picked = {code_key(item["code"]) for item in chosen}
    others = []
    last = [{**item, "source": OTHER_JOB.format(unit=_segments(item["code"])[0]), "named": True} for item in used(before, "")]
    for item in part + [*bought, *charged][:3] + last + used(address, SAME_ADDRESS):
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
SUGGESTIONS = 7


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
    book = load(settings)
    for item in current["codes"] if not book.failed else ():
        listed = book.used_before(item["code"])
        if listed is None or code_key(listed.code) != code_key(item["code"]):
            raise ValueError(f"{item['code']} is not in the cost code workbook. Choose another code.")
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
    return asdict(vendor_of(email, company.ours(store, settings) if settings is not None else ())) if email else {}


def _recheck_sender(store, settings, email_id: str) -> None:
    """Other open invoices from this sender may now follow what was just confirmed."""
    email = store.get_email(email_id)
    if email and email.sender_email:
        others = [other for other in store.email_ids_from(sender=email.sender_email) if other != email_id]
        refresh(store, settings, email_ids=others, force=True)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
