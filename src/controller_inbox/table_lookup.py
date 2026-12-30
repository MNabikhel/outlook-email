"""Questions about a file's tables, answered from the table's own rows.

CloseDesk writes a table one row per line, each cell named by its column:

    Vendor: Harbor Steel LLC | Vendor #: V1030 | Current: $48,500.00 | 31 - 60 Days: $22,150.00 | ...

A small model given a 40-row schedule often reads the row above, or the column beside, the one it
was asked about, and adds a column up wrong. So the question is read against the table first:

* which columns it names ("the 31-60 day bucket", "Q4 budget", "NBV", "Jul-26 through Sep-26"),
* which rows (a vendor, an asset, a date, payment 24, "not started", "Priya's" in her column),
* what it limits them to (over $30,000, more than 7 years, in 2027, after October 5, over budget),
* and what it wants: the cell, the matching rows, a total, an average, a count, the largest or
  smallest, the first or last, a difference, or a total for each category.

The rows used, and anything worked out from them (exactly, with the subtotal rows left out and the
table's own total beside it), go at the top of the file text with how the question was read, so the
model can check that reading before it answers. The model still gets the whole file.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from controller_inbox.money import MORE_CODES, SIGNS_OF
from controller_inbox import memo, tables, totals
from controller_inbox.documents import HIDDEN_ROW, MARKER_RE
from controller_inbox.patterns import plain_letters, when_used

MAX_ROWS = 6
MAX_LISTED = 25
MAX_CHARS = 1800

FOUND_HEAD = "Rows that match the question, copied from the table (the file is above):"
WORKED_HEAD = "Worked out from the table, exactly (check it is what was asked; the file is above):"
# The same two, over a table that wasn't read to its end (``Table.missing``): what is worked out covers only the rows
# that were read, and more rows may match.
# Over sheets with the same columns, when the question names none of them.
SHEETS_HEAD = "Worked out from the table on each of the sheets with these columns (say which sheets a figure covers; the file is above):"
PARTIAL_HEAD = (
    "Worked out from the first {read} rows of the table only: {missing}, "
    "so a total or count here is not the whole table's; say so (the file is above):"
)
PARTIAL_FOUND_HEAD = (
    "Rows that match the question, copied from the first {read} rows of the table only: {missing}, "
    "so other rows may match too (the file is above):"
)

# Words that carry no meaning for matching a column or a row.
_STOP = frozenset(
    """
    a an and are as at be by did do does for from had has have how i in is it its me my of on or our per
    please show tell that the their them there these they this those to was we were what when where which
    who whom why will with would you your much many each every all any some us owe owed shown listed
    list give get find see look schedule table file pdf attachment row rows column columns
    """.split()
)
# Words that say what is wanted, not which row: they never pick out a row.
_ASKING = frozenset(
    """
    total sum add added combined altogether average mean count number largest biggest highest most greatest
    maximum max top smallest lowest least fewest minimum min first earliest last latest final difference
    compare compared versus vs more less higher lower over under above below than exceed exceeds exceeding
    between after before since until through during within left remaining still again paid due
    """.split()
)
# Short forms a schedule's headings use for the words a question uses.
_SAME = {
    "pmt": "payment", "pymt": "payment", "no": "number", "#": "number", "num": "number", "amt": "amount",
    "acct": "account", "dept": "department", "qty": "quantity", "yrs": "years", "yr": "year", "mos": "months",
    "mo": "month", "bal": "balance", "beg": "beginning", "int": "interest", "prin": "principal",
    "exp": "expense", "rev": "revenue", "ytd": "ytd", "avg": "average", "pct": "percent", "%": "percent",
}
_MONTHS = {
    name: number
    for number, names in enumerate(
        [("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may",), ("jun", "june"),
         ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"), ("oct", "october"), ("nov", "november"),
         ("dec", "december")],
        start=1,
    )
    for name in names
}
_MONTH_NAMES = "|".join(sorted(_MONTHS, key=len, reverse=True))
_DAYS = (31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)

# What the question wants, tried in this order ("how many ... in total" is a count).
_OPS = [
    ("count", when_used(r"\bhow many\b|\bnumber of\b|\bcount\b", re.I)),
    ("average", when_used(r"\baverage\b|\bmean\b", re.I)),
    ("difference", when_used(r"\bdifference\b|\bhow much (?:more|less|higher|lower|bigger|smaller)\b|\bvs\.?\b|\bversus\b|\bcompared? (?:to|with)\b", re.I)),
    ("max", when_used(r"\b(?:largest|biggest|highest|most|greatest|maximum|max)\b", re.I)),
    ("min", when_used(r"\b(?:smallest|lowest|least|fewest|minimum|min)\b", re.I)),
    ("first", when_used(r"\b(?:first|earliest)\b", re.I)),
    ("last", when_used(r"\b(?:last|latest|final)\b", re.I)),
    # "How did it change from FY2024 to FY2025": the later figure less the earlier one.
    ("change", when_used(r"\b(?:chang\w*|increas\w*|decreas\w*|grow\w*|grew|growth|declin\w*|drop(?:s|ped)?|went (?:up|down))\b", re.I)),
    ("sum", when_used(r"\b(?:total|sum|add(?:ed)? up|combined|altogether|in all)\b", re.I)),
    ("list", when_used(r"\b(?:which|who|whose|list|what are|show)\b", re.I)),
]
_HOW_MUCH = when_used(r"\bhow much\b|\bwhat (?:do|did|does) (?:we|i|they|you|he|she) (?:still )?owe\b", re.I)
_TOTAL_ASKED = when_used(r"\b(?:sub-?)?totals?\b", re.I)
# "Which vendor", "what customer": the word names the column whose names are ranked.
_WHICH = when_used(r"\b(?:which|what|whose)\s+([a-z]+)", re.I)
_WHO = when_used(r"\bwho(?:m)?\b", re.I)
# A company or a person, however the column that names them is headed.
_PARTY = frozenset("vendor supplier customer client payee payer company party tenant contractor employee person name merchant carrier".split())
_RECORD = (
    r"(?:invoice|bill|payment|check|cheque|charge|purchase|transaction|order|deposit|withdrawal|line|item|entrie|entry|expense|sale|receipt|"
    r"credit|refund|po)"
)
_RECORD_WORD = when_used(_RECORD)
# "The largest invoice", "the biggest single payment": one row's figure, not what a name's rows add up to.
_ONE_RECORD = when_used(
    r"\b(?:largest|biggest|highest|greatest|maximum|max|smallest|lowest|minimum|min)\s+(?:single\s+|individual\s+|one\s+|open\s+|unpaid\s+)*"
    + _RECORD + r"s?\b|\bsingle\b", re.I)
# "The most invoices", "the fewest payments": how many rows a name has.
_MOST_ROWS = when_used(r"\b(?:most|fewest|least)\s+(?:open\s+|unpaid\s+|overdue\s+|past[- ]due\s+|late\s+)*(" + _RECORD + r")s\b", re.I)
# A change is between two periods ("from FY2024 to FY2025", "Q4 over Q3"): without them "change" or "increase"
# is a column's or a row's name ("Increase %", "Net change in cash"), or a total of one ("the total change").
_PERIOD = when_used(r"\b(?:fy\s?)?(?:19|20)\d{2}\b|\bfy\s?\d{2}\b|\b[qh][1-4]\b", re.I)
_FROM_TO = when_used(r"\bfrom\b.+\bto\b", re.I)
# Two periods named in words: "between prior year and current year", "year over year", "YoY", "this month vs last".
_COMPARED = when_used(
    r"\bbetween\b.+\band\b|\b(?:year|month|quarter|week|period)\s+(?:over|on|to)\s+(?:year|month|quarter|week|period)\b|"
    r"\b(?:yoy|mom|qoq)\b|\b(?:prior|previous|last)\b.*\b(?:current|this)\b|\b(?:current|this)\b.*\b(?:prior|previous|last)\b",
    re.I,
)
# A heading for the earlier or the later of two periods ("Prior Year", "Current Month", "Opening Balance").
_EARLIER = when_used(r"\b(?:prior|previous|last|old|opening|beginning)\b", re.I)
_LATER = when_used(r"\b(?:current|this|new|closing|ending)\b", re.I)
_LATER_FIRST = when_used(r"\b(?:over|than|vs\.?|versus|compared)\b", re.I)
_EVERY = when_used(r"\b(?:each|every|all|break(?:s|ing)? (?:it |them )?down|breakdown|itemi[sz]e)\b", re.I)
_NUM_COND = when_used(
    r"(?:\b(more than|greater than|higher than|larger than|bigger than|over|above|exceed(?:s|ing)?|at least|no less than|"
    r"less than|lower than|smaller than|fewer than|under|below|at most|no more than|up to|equal to|exactly)|(>=|<=|>|<))"
    r"\s*(?:\$\s*)?(-?\d[\d,]*(?:\.\d+)?)(?:\s*(%)|\s*(k|m|mm|thousand|million)\b)?(?![\w/.-]*\d)",
    re.I,
)
_NUM_OPS = {
    "more than": ">", "greater than": ">", "higher than": ">", "larger than": ">", "bigger than": ">", "over": ">",
    "above": ">", "exceed": ">", "exceeds": ">", "exceeding": ">", "at least": ">=", "no less than": ">=",
    "less than": "<", "lower than": "<", "smaller than": "<", "fewer than": "<", "under": "<", "below": "<",
    "at most": "<=", "no more than": "<=", "up to": "<=", "equal to": "=", "exactly": "=",
    ">": ">", ">=": ">=", "<": "<", "<=": "<=",
}
# The words that join a limit to its figure or date ("more than", "after").
_CONNECTIVES = frozenset(
    "more greater higher larger bigger than over above exceed at least no less lower smaller fewer under below most "
    "up to equal exactly on or after before since from starting until till through by prior in during within the of "
    "between and month year k m mm thousand million".split()
)
_SCALE = {"k": 1000, "thousand": 1000, "m": 1_000_000, "mm": 1_000_000, "million": 1_000_000}
_DATE_TEXT = (
    rf"(?:\d{{4}}-\d{{1,2}}-\d{{1,2}}|\d{{1,2}}/\d{{1,2}}(?:/\d{{2,4}})?|"
    rf"(?:{_MONTH_NAMES})\.?\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+\d{{4}})?(?!\d)|"
    rf"\d{{1,2}}(?:st|nd|rd|th)?\s+(?:{_MONTH_NAMES})(?:,?\s+\d{{4}})?|"
    rf"(?:{_MONTH_NAMES})\.?(?:\s+\d{{4}})?|(?:19|20)\d{{2}})"
)
_DATE_COND = when_used(
    rf"\b(?:(between)\s+({_DATE_TEXT})\s+(?:and|to)\s+({_DATE_TEXT})"
    rf"|(on or after|on or before|after|since|from|starting|before|until|till|through|by|prior to|in|during|within)"
    rf"\s+(?:the\s+(?:month|year)\s+of\s+)?({_DATE_TEXT}))\b(?![-/]\d)",
    re.I,
)
_BUDGET = when_used(r"\b(over|under|below|above|missed|beat|exceeded|within)\s+(?:\w+\s+){0,2}?budget\b", re.I)
# "Over their credit limit", "under its minimum balance": a row's amount against another of its columns.
_LIMIT = when_used(r"\b(over|above|under|below|exceed(?:s|ed|ing)?)\s+(?:their|its|his|her|the)\s+([a-z][a-z ]{2,30}?)(?=[?.,;]|\s+(?:so far|now|this|in|on|for|at)\b|$)", re.I)
_GROUP = when_used(r"\b(?:by|per|for each|for every|each)\s+([a-z][a-z#&-]*)", re.I)
_RANGE = when_used(r"^\s*(?:through|thru|to|until|-|–)\s*$", re.I)
_DATE = when_used(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?(?![\d/])")
_ISO = when_used(r"\b(\d{4})-(\d{1,2})-(\d{1,2})(?:\b|(?=T\d))")
# A date written day first with dots (01.10.2026), as in Germany and much of Europe.
_DOTTED = when_used(r"(?<![\d.])(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2})(?![\d.])")
# A time after a date ("10/31/2026 04:05 PM", "2026-10-01T00:00:00.000").
_TIME = when_used(r"(?:T|\s+)\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:\s*[ap]\.?m\.?)?(?:\s*(?:Z|[+-]\d{2}:?\d{2}))?", re.I)
_MONTH_DAY = when_used(
    rf"\b({_MONTH_NAMES})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:\s*(?:-|–|to|and|&)\s*(\d{{1,2}})(?:st|nd|rd|th)?)?(?:,?\s+(\d{{4}}))?\b",
    re.I,
)
_DAY_MONTH = when_used(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH_NAMES})\b(?:,?\s+(\d{{4}}))?", re.I)
_WEEKDAY = when_used(r"^(?:mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)[a-z]*\.?,?$", re.I)
_TOKEN = when_used(r"[a-z0-9][a-z0-9&]*|#|%")
_CELL_REF = when_used(r"^([A-Z]{1,3}\d{1,7})(?: \((.+)\))?$")
_DASHES = frozenset({"-", "–", "—", "$ -", "$-"})
# Commas group the thousands ("1,250.00"); in European style dots or spaces do and a comma marks the decimals
# ("1.234,56", "1 234,56", "1234,56", "447,15").
_EUROPEAN = when_used(r"\d{1,3}(?:\.\d{3})+,\d+|\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:,\d+)?|\d+,\d{1,2}(?![\d,])")
# A currency's code before or after the figure ("EUR 1.234,56", "1,234.56 USD"), or its sign after it ("1.250,00 €").
_CURRENCY_CODE = tables.CURRENCY_CODES
_CURRENCY_AFTER = when_used(r"[$€£¥₹₩₪₺₱₫฿₦₽]|zł|Kč|" + _CURRENCY_CODE, re.I)
# Signs typed before a figure: "HK$", "₹", "Rs.". "RM" (ringgit) and "R" (rand) only before a figure with its cents or
# thousands, as "R1" is a revision and "RM 101" a room.
_TYPED_SIGN = (
    r"(?:(?:US|CA?|MX|AU?|NZ|HK|SG?|NT|R)\$|(?:JP|CN)?¥|[$€£￥₹₩₪₺₱₫฿₦₽]|zł|Kč|Rs\.?"
    r"|(?:RM|R(?![0-9]\.[0-9]{1,2}(?![0-9])))(?=[ \u00a0]?(?:\d{1,3}(?:[., \u00a0\u202f]\d{3}){1,8}(?:[.,]\d\d)?|\d+[.,]\d\d)(?![\d.])))"
)
# Lakhs ("1,20,000.00"): only with a rupee mark, INR or cents, and never after "$", as "$10,12,100" is a list.
_LAKH_GROUPS = r"\d{1,2}(?:,\d{2}){1,6},\d{3}"
_LAKHS = (
    r"(?:(?<=₹)|(?<=₹\s)|(?<=Rs)|(?<=Rs[.\s])|(?<=Rs\.\s)|(?<=INR)|(?<=INR\s))" + _LAKH_GROUPS + r"(?:\.\d+)?|"
    + r"(?<![$€£])(?<![$€£][\s(\-])(?<!USD)(?<!USD\s)(?<!EUR)(?<!EUR\s)(?<!GBP)(?<!GBP\s)" + _LAKH_GROUPS + r"(?:\.\d+|(?=\s?INR\b))"
)
_LEADING_FIGURE = when_used(
    r"\s*(?:\+\s*)?([(\-−–])?\s*(?:(?:" + _CURRENCY_CODE + "|" + MORE_CODES + r")\s*)?(" + _TYPED_SIGN + r")?\s*([(\-−–])?\s*"
    r"(" + _LAKHS + r"|\d{1,3}(?:\.\d{3}){1,8},\d+|\d{1,3}(?:,\d{3}){1,8}(?:\.\d+)?|\d{1,3}(?:[ \u00a0\u202f]\d{3}){1,8}(?:,\d+)?(?![\d.])"
    r"|\d+,\d{1,2}(?![\d,])|\d+(?:\.\d+)?|\.\d+)"
)
# The line a sheet too long to read whole ends with ("[501 more rows not shown; ask for a range ...]").
_LEFT_OUT = when_used(r"^\[(\d+) more rows not shown\b")
# The line where the reading of a file that is very long stopped (``documents.cap``, and a PDF's pages).
_STOPPED = when_used(r"^\[CloseDesk (?:stopped reading here\b|read the first \d+ of \d+ pages\b)")
_CREDIT_DEBIT = when_used(r"(CR|DR)\.?", re.I)

When = tuple  # (year or None, month, day)


@dataclass
class Row:
    page: str
    group: str
    cells: list[tuple[str, str]]
    line: str
    # Each cell's reference in a workbook ("E10"), "" elsewhere.
    refs: list[str] = field(default_factory=list)
    # What the row is called, and whether it is a total or subtotal (set from its table, see ``_name_rows``).
    name: str = ""
    total: bool = False
    # Which line of the text it is.
    at: int = 0
    # Hidden in the sheet, by a filter or by hand.
    hidden: bool = False
    # The cells past the last heading, blank ones too, each with its reference: no column's, so no answer is worked out
    # from them, but they are shown.
    extra: list[tuple[str, str]] = field(default_factory=list)
    # A name printed once for a group of rows, for the rows under it that leave it blank: (column, name).
    carried: tuple[str, str] = ("", "")

    def named(self, label: str) -> str:
        """``value``, with the name a report prints only on the first line of its group."""
        return self.value(label) or (self.carried[1] if self.carried[0] == label else "")

    def value(self, label: str) -> str:
        for name, value in self.cells:
            if name == label:
                return "" if value == tables.BLANK else value
        return ""

    def cell(self, label: str) -> str:
        for index, (name, value) in enumerate(self.cells):
            if name == label:
                ref = self.refs[index] if index < len(self.refs) else ""
                return f"{ref} ({name}): {value}" if ref else f"{name}: {value}"
        return ""


@dataclass
class Table:
    labels: tuple[str, ...]
    rows: list[Row] = field(default_factory=list)
    kinds: dict[str, str] = field(default_factory=dict)
    # Rows of the sheet past the last one read ("[501 more rows not shown ...]"): the table is not the whole sheet.
    left_out: int = 0
    # The file is so long that its reading stopped in this table: it may go on, for how many rows isn't known.
    cut: bool = False
    # The columns whose dates are written day first (31/10/2026), as some of their cells can only be read.
    day_first: set[str] = field(default_factory=set)
    # The columns headed as a balance that were looked at, and which way each runs (see ``_running``).
    running: dict[str, str] = field(default_factory=dict)
    # What the table is when it is several sheets' rows read as one list ("all 12 sheets").
    title: str = ""
    # The last row's name when its figures are what the rows above it add up to, and nothing says whether it is a total.
    maybe_total: str = ""

    def date(self, label: str, value: str) -> When | None:
        """The date in a cell of column ``label``, read the way that column writes its dates."""
        return cell_date(value, day_first=label in self.day_first)

    @property
    def body(self) -> list[Row]:
        return [row for row in self.rows if not row.total]

    @property
    def missing(self) -> str:
        """What of the table was not read, in words, or "" when all of it was."""
        if self.left_out:
            return f"the file has {self.left_out} more rows CloseDesk did not read"
        return "the file is very long and CloseDesk stopped reading it there" if self.cut else ""

    @property
    def where(self) -> str:
        return self.title or next((row.page for row in self.rows if row.page), "")


@dataclass
class Condition:
    """A limit the question puts on the rows: amounts ("over $30,000") or dates ("in 2027", "after October 5")."""

    kind: str  # "number" or "date"
    op: str  # >, >=, <, <=, =, or for dates also "in", "between"
    value: object  # Decimal, or a (low, high) pair of dates
    phrase: str
    at: int
    column: str = ""


@dataclass
class Question:
    text: str
    words: list[str]
    op: str
    conditions: list[Condition]
    budget: str = ""  # ">" over budget, "<" under budget
    group: str = ""  # the word after "by" / "per" / "for each"
    # The column a row's amount is held against, in the question's words ("over their credit limit": credit,
    # limit), with ``budget`` saying which way.
    limit: list[str] = field(default_factory=list)
    # What is asked when its "change" word turns out to name a column or the row ("What was the Q4 change for Ads?"),
    # and when its "difference" names a column.
    plain_op: str = "find"
    other_op: str = "find"


@dataclass
class Answer:
    weight: float
    head: str
    lines: list[str]
    # What the question asks for, one point each, with the value the table gives: ("Mountain > Iris sensor:
    # FY2025 Q3", "105,949"). The answer is told to give each, and checked for them.
    points: list[tuple[str, str]] = field(default_factory=list)
    # The points are a largest, a smallest or a change worked out from the rows: an answer giving another figure
    # for them is wrong. A total is not: the table's own total row may hold more than its rows (tax on an invoice).
    exact: bool = False
    # Over a table that wasn't read to its end: how many of its rows were read, and how many more there are (0 when
    # that isn't known). ``read`` is 0 when the whole table was read.
    read: int = 0
    left: int = 0


def lookup(text: str, question: str, *, limit: int = MAX_CHARS) -> str:
    """The rows of ``text``'s tables that answer the question, and anything worked out from them, or ""."""
    found = answer(text, question)
    return render(found, limit) if found else ""


def answer(text: str, question: str) -> Answer | None:
    """The best answer any of ``text``'s tables gives, with how well it matched (``weight``), or None."""
    asked = read_question(question)
    if not asked.words and not asked.conditions:
        return None
    best: Answer | None = None
    best_named = -1
    every: list[tuple[Table, Answer, int, float]] = []
    found_in = asked_tables(text, tables_in(text), question)
    by_title = asked.op in {"sum", "average"} or (asked.op in {"max", "min"} and _ONE_RECORD.search(asked.text))
    lines = text.splitlines() if by_title and found_in else []
    title = _title_words_in(question)
    for table in found_in:
        # "Total deposits in transit" over a list with that title: its amount, though no column is named.
        found = _answer(table, asked, titled=bool(lines) and bool(_title_words(lines, table) & title))
        if not found:
            continue
        named = _rows_named(table, asked.words)
        every.append((table, Answer(found.weight, found.head, found.lines), named, found.weight))
        if table.missing:
            found.read, found.left = len(table.body), table.left_out
            if found.head == WORKED_HEAD:
                # Each point carries it too: it is listed for the model, and added to an answer that leaves it out.
                found.points = [(f"{point} (over the first {found.read} rows only, not the whole table)", value) for point, value in found.points]
                found.head = PARTIAL_HEAD.format(read=found.read, missing=table.missing)
            else:
                found.head = PARTIAL_FOUND_HEAD.format(read=found.read, missing=table.missing)
            found.exact = False
        # The table whose rows the question names more of wins ("Sales" and "travel" on a detail tab over "Sales"
        # alone on the summary); the better match breaks a tie.
        if best is None or (named, found.weight) > (best_named, best.weight):
            best, best_named, chosen = found, named, table
    if best is None:
        return None
    # The sheets like the one chosen that answer as well: "the total for the year" isn't January's.
    group = next((group for group in like_headed(found_in) if any(table is chosen for table in group)), [])
    alike = [(table, found) for table, found, named, weight in every if any(table is own for own in group) and named == best_named and abs(weight - best.weight) < 0.5]
    return _over_sheets(asked, alike) if len(alike) > 1 else best


# A sheet named for what the others add up to.
_ALL_SHEETS = when_used(r"\b(?:all|totals?|summary|consolidated|consolidation|combined|ytd|year\s*to\s*date|overview|rollup)\b", re.I)


def sheet_name(table: Table) -> str:
    """The name of the workbook sheet a table is on, "" for one that isn't on a sheet."""
    return table.where.split('"')[1] if table.where.startswith('sheet "') and table.where.count('"') > 1 else ""


def like_headed(found: list[Table]) -> list[list[Table]]:
    """The tables on different sheets with the same columns (a sheet for each month or entity), in groups of two or
    more. A sheet that adds up the others ("All", or by its own figures) isn't one of them: with it they count twice."""
    groups: dict[tuple[str, ...], list[Table]] = {}
    for table in found:
        name = sheet_name(table)
        if name and len(table.body) >= 1 and not _ALL_SHEETS.search(name):
            groups.setdefault(table.labels, []).append(table)
    out = []
    for labels, group in groups.items():
        if len({sheet_name(table) for table in group}) < len(group):
            continue  # two lists on one sheet: which of them a question means isn't by the sheet
        if len(group) > 2:
            sums = [[sum((_number(row.value(label)) or Decimal(0) for row in table.body), Decimal(0)) for label in labels if group[0].kinds.get(label) == "figure"] for table in group]
            whole = [sum(column, Decimal(0)) for column in zip(*sums)]
            group = [table for table, own in zip(group, sums) if not (any(own) and all(2 * mine == every for mine, every in zip(own, whole)))]
        if len(group) > 1:
            out.append(group)
    return out


def as_one(group: list[Table]) -> Table:
    """The rows of several sheets with the same columns as one list."""
    table = Table(group[0].labels, [row for part in group for row in part.rows], title=f"all {len(group)} sheets, \"{sheet_name(group[0])}\" to \"{sheet_name(group[-1])}\"")
    table.kinds = _kinds(table)
    return table


def _over_sheets(asked: Question, alike: list[tuple[Table, Answer]]) -> Answer:
    """What each of several sheets with the same columns says, and all of them together: the question named none, and only
    the reader knows whether they hold different records or the same list at different dates."""
    worked = all(found.head == WORKED_HEAD for _table, found in alike)
    lines: list[str] = []
    if worked:
        tables_ = [table for table, _found in alike]
        whole = as_one(tables_)
        together = _answer(whole, asked) if not any(row.hidden for row in whole.rows) else None
        told = [line for line in together.lines if line.startswith("- ")] if together and together.head == WORKED_HEAD else []
        if told and not any("running balance" in line for line in told):
            lines += [*told[:MAX_LISTED], "  (together only if the sheets hold different records, not the same list at different dates)"]
    for table, found in alike:
        said = [line for line in found.lines if not worked or line.startswith("- ")]
        lines += said[:MAX_LISTED] or found.lines[:1]
        if table.missing:
            lines.append(f"  over the first {len(table.body)} rows only: {table.missing}")
    left = [table for table, _found in alike if table.missing]
    return Answer(
        max(found.weight for _table, found in alike), SHEETS_HEAD if worked else FOUND_HEAD, lines,
        read=sum(len(table.body) for table, _found in alike) if left else 0, left=sum(table.left_out for table in left),
    )


def _rows_named(table: Table, words: list[str]) -> int:
    """How many of ``words`` name rows of ``table``: they are in its cells of words, not in its headings."""
    cells = set()
    for row in table.rows[:2000]:
        for _label, value in row.cells:
            if value and not _is_value(value):
                cells.update(_words(value))
    return sum(1 for word in set(words) if word in cells)


# Words in a table's title that say nothing about which table it is.
_TITLE_NOISE = frozenset({"sheet", "table", "page", "the", "and", "for", "with", "from", "total", "totals"})


def asked_tables(text: str, tables: list[Table], question: str) -> list[Table]:
    """The tables a question is about. When it names one by a word only some tables' titles have ("the Canada
    entity", "on the summary", "the UK"), those; otherwise every one but a hidden sheet's (an old draft, a lookup
    list), unless the question names that sheet."""
    if len(tables) < 2:
        return tables
    lines = text.splitlines()
    words = [_title_words(lines, table) for table in tables]
    asked = _title_words_in(question)
    common = set.intersection(*words) if words else set()
    named = [table for table, own in zip(tables, words) if (own - common) & asked]
    if named:
        return named
    shown = [table for table in tables if not table.where.endswith(" hidden")]
    return shown or tables


def _title_words(lines: list[str], table: Table) -> set[str]:
    """The words of a table's sheet name and the headings above it."""
    where = table.where
    sheet = where.split('"')[1] if where.startswith('sheet "') else ""
    heads: list[str] = []
    at = table.rows[0].at if table.rows else 0
    for index in range(min(at, len(lines)) - 1, -1, -1):
        line = lines[index].strip()
        if line.startswith("[sheet ") or line.startswith("[page "):
            break
        if line == "[heading]":
            heads = [text for text in lines[index + 1 : at] if text.strip() and not text.startswith("[")][:3]
            break
    return _title_words_in(" ".join([sheet, *heads]))


def _title_words_in(text: str) -> set[str]:
    """Words that can name a table: three letters or more, or a two-letter code in capitals (US, UK, IT); not a
    workbook's cell reference."""
    found = set()
    for word in re.findall(r"[A-Za-z][A-Za-z0-9&'-]*", re.sub(r"\b[A-Z]{1,3}\d+:", " ", text)):
        if len(word) >= 3 and word.lower() not in _TITLE_NOISE:
            found.add(word.lower())
        elif len(word) == 2 and word.isupper():
            found.add(word)
    return found


def render(found: Answer, limit: int = MAX_CHARS) -> str:
    out = found.head + "\n" + "\n".join(found.lines)
    if len(out) > limit:
        out = out[:limit].rsplit("\n", 1)[0] + "\n…"
    return out


# Tables ----------------------------------------------------------------------------------------


# The tables read from a text, by the text: the chat, the page view and the checks each read the same file's tables
# several times over for one question or page.
_TABLES = memo.LRU(48)
# Longer texts are read each time rather than kept.
_KEEP_CHARS = 4_000_000


def tables_in(text: str) -> list[Table]:
    """Every run of rows written as ``Label: value | Label: value`` with the same columns, with each row's page.

    Kept by the text itself, so the tables (and their rows) are shared by every caller: they are read, never
    changed, once made."""
    text = text or ""
    if len(text) > _KEEP_CHARS:
        return _tables_in(text)
    return list(_TABLES.get_or(text, lambda: _tables_in(text)))


def _tables_in(text: str) -> list[Table]:
    parsed: list[Row] = []
    # The rows that come after a heading on their page: a list under its own heading is its own table, even
    # with the same columns as the one above ("Outstanding checks - Operating", then "... - Payroll").
    headed: set[int] = set()
    page = ""
    heading = False
    # Each sheet's rows left out at its end, by its marker.
    cut: dict[str, int] = {}
    # The page or sheet the reading of the whole file stopped on, when it was too long.
    stopped: str | None = None
    for at, raw in enumerate((text or "").splitlines()):
        line = raw.strip()
        marker = MARKER_RE.match(line)
        if marker:
            page = marker.group(1)
            heading = False
            continue
        if left := _LEFT_OUT.match(line):
            cut[page] = int(left.group(1))
            continue
        if _STOPPED.match(line):
            stopped = page
            continue
        if line == "[heading]":
            heading = True
            continue
        row = _row(line, page)
        if row is not None:
            row.at = at
            if heading:
                headed.add(at)
                heading = False
            parsed.append(row)
    parsed = _with_own_headings(parsed)
    _with_colon_labels(parsed)
    found: list[Table] = []
    for row in parsed:
        labels = tuple(label for label, _value in row.cells)
        # A PDF's table runs on over its pages; a workbook's sheets with the same columns are different tables.
        new_sheet = bool(found) and row.page.startswith("sheet") and row.page != found[-1].rows[-1].page
        new_list = bool(found) and row.at in headed and row.page == found[-1].rows[-1].page
        if found and not new_sheet and not new_list and labels != found[-1].labels and _same_sheet_columns(found[-1], row):
            found[-1].rows.append(row)
            continue
        if not found or found[-1].labels != labels or new_sheet or new_list:
            found.append(Table(labels))
        found[-1].rows.append(row)
    for table in found:
        _with_row_labels(table)
        _close_sections(table)
    found = _joined_across_pages(found)
    for page, left in cut.items():
        last = next((table for table in reversed(found) if table.rows and table.rows[-1].page == page), None)
        if last is not None:
            last.left_out = left
    if stopped is not None and found and found[-1].rows[-1].page == stopped:
        found[-1].cut = True
    for table in found:
        _name_rows(table)
        table.kinds = _kinds(table)
        if _settle_totals(table):
            table.kinds = _kinds(table)
        _carry_names(table)
    return found


def _column(ref: str) -> str:
    return ref.rstrip("0123456789")


def _with_own_headings(rows: list[Row]) -> list[Row]:
    """The rows with a table's own headings on them where a small block stands right over it ("Customer | Statement date |
    Due date", then "Date | Invoice | Description | Amount | Balance"): the lines were read as more rows of the block,
    under its headings, and their last columns had none."""
    out: list[Row] = []
    under: tuple[str, ...] = ()  # the block's headings, as the rows below still carry them
    names: dict[str, str] = {}
    beyond: list[tuple[str, str]] = []  # the columns the block doesn't have: (their letters in a sheet, heading)
    page = ""
    since = 0  # where the rows with these headings began
    for index, row in enumerate(rows):
        labels = tuple(label for label, _value in row.cells)
        if out and (out[-1].page != row.page or out[-1].cells[0][0] != labels[0]):
            since = len(out)
        more = [(ref, value) for ref, value in row.extra if value]
        if under and (not _in_order(labels, under) or (page.startswith("sheet") and row.page != page)):
            under = ()
        if more and len(more) == len(row.extra) and index + 1 < len(rows):
            values = [value for _label, value in row.cells]
            below = rows[index + 1]
            above = out[-1] if out else None
            if (
                tables.names_columns([*values, *(value for _ref, value in more)])
                and above is not None and above.page == row.page and not under and not any(value for _ref, value in above.extra)
                and tuple(label for label, _value in above.cells)[: len(labels)] == labels
                and len(out) - since < tables.SMALL_BLOCK and below.page == row.page and below.cells[0][0] in labels and any(value for _ref, value in below.extra)
                and any(_is_value(value) for _label, value in [*below.cells, *below.extra])
            ):
                under, names, page = labels, dict(zip(labels, values)), row.page
                beyond = [(_column(ref), value) for ref, value in more]
                continue
        if under:
            row.cells = [(names[label], value) for label, value in row.cells]
            if row.refs and any(row.refs):
                by_column = {_column(ref): (ref, value) for ref, value in row.extra}
                for column, name in beyond:
                    if column in by_column:
                        ref, value = by_column.pop(column)
                        row.cells.append((name, value))
                        row.refs.append(ref)
                row.extra = list(by_column.values())
            elif len(row.extra) in (0, len(beyond)):
                row.cells += [(name, value or tables.BLANK) for (_column_, name), (_ref, value) in zip(beyond, row.extra or [("", "")] * len(beyond))]
                row.refs += [""] * len(beyond)
                row.extra = []
            else:  # which of them a figure is in can't be told: it is shown without a heading
                row.cells += [(name, tables.BLANK) for _column_, name in beyond]
                row.refs += [""] * len(beyond)
        if len(row.cells) >= 2:
            out.append(row)
    return out


def _carry_names(table: Table) -> None:
    """A report that prints a vendor's name on the first line of its group leaves it blank on the others: those rows are
    that vendor's. Only where that is plainly how the list is written: no name is printed again on the row under it, a
    quarter of the rows or more are blank, and each of those has a date or a code of its own. One blank in a list of names
    is a name left out, and stays blank."""
    label = next((label for label in table.labels[:3] if table.kinds.get(label) == "text"), "")
    body = table.body
    blank = [row for row in body if not row.value(label)]
    if not label or len(blank) < 2 or 4 * len(blank) < len(body) or not body[0].value(label):
        return
    if any(above.value(label) and above.value(label) == row.value(label) for above, row in zip(body, body[1:])):
        return
    others = [other for other in table.labels if other != label and table.kinds.get(other) in {"text", "date"}]
    if not all(any(row.value(other) for other in others) for row in blank):
        return
    name = ""
    for row in table.rows:
        # A group ends at its own total.
        name = "" if row.total else row.value(label) or name
        if name and not row.value(label):
            row.carried = (label, name)


def total_rows(rows: list[tuple[list[str], list[float | None]]]) -> list[bool]:
    """Which rows are totals, each given as its words and its figures: the rule the tables here go by, so a vendor
    called "Total Quality Logistics" is a row and "Subtotal Operating" isn't."""
    wide = max((len(words) for words, _figures in rows), default=0)
    count = max((len(figures) for _words, figures in rows), default=0)
    labels = tuple([f"word {n}" for n in range(wide)] + [f"figure {n}" for n in range(count)])
    table = Table(labels, kinds={label: "text" if at < wide else "figure" for at, label in enumerate(labels)})
    for words, figures in rows:
        # Four places: a workbook's figures carry the noise of their last digits (0.30000000000000004).
        shown = ["" if value is None else f"{value:.4f}".rstrip("0").rstrip(".") for value in figures]
        table.rows.append(Row("", "", list(zip(labels, [""] * (wide - len(words)) + words + shown)), ""))
    if not table.rows:
        return []
    _name_rows(table)
    # Each row that may be a vendor is tried against the whole sheet: past a few thousand rows of many, its words decide.
    if len(table.rows) * sum(row.total and not totals.is_total_word(row.name) for row in table.rows) <= _TOTAL_TRIES:
        _settle_totals(table)
    return [row.total for row in table.rows]


# Rows read again at most to tell a vendor called "Total ..." from a total: about two seconds.
_TOTAL_TRIES = 40_000


def _same_sheet_columns(table: Table, row: Row) -> bool:
    """Whether ``row`` is one more row of ``table`` on the same sheet, with a blank first or last cell. A sheet's
    rows are named from its one header row, but a row is written from its first filled cell to its last, so one
    that leaves an optional column at either end blank ("Notes", "Memo") has fewer labels. It takes the table's
    columns, the missing ones blank; a row with more columns than the table's rows so far widens the table."""
    last = table.rows[-1] if table.rows else None
    if last is None or not row.page.startswith("sheet") or row.page != last.page:
        return False
    mine = [label for label, _value in row.cells]
    # One or two optional columns left blank, and a figure of its own: a sign-off block under the table ("Prepared
    # by | J. Smith") has its first two columns' labels too, but no figures and most of the columns missing.
    if abs(len(mine) - len(table.labels)) > 2 or not any(_is_value(value) for _label, value in row.cells if value != tables.BLANK):
        return False
    if _in_order(mine, table.labels):
        _pad(row, table.labels)
        return True
    if _in_order(table.labels, mine):
        table.labels = tuple(mine)
        for earlier in table.rows:
            _pad(earlier, table.labels)
        return True
    return False


def _in_order(some, labels) -> bool:
    """Whether every one of ``some`` is in ``labels``, in the same order."""
    rest = iter(labels)
    return all(label in rest for label in some)


def _pad(row: Row, labels: tuple[str, ...]) -> None:
    """``row``'s cells under ``labels``, a column it leaves out written blank."""
    values = dict(row.cells)
    refs = dict(zip((label for label, _value in row.cells), row.refs)) if row.refs else {}
    row.cells = [(label, values.get(label, tables.BLANK)) for label in labels]
    if row.refs:
        row.refs = [refs.get(label, "") for label in labels]


@dataclass
class Verdict:
    """How a table's printed totals check out against the rows they add up."""

    matched: int = 0
    mismatched: list[str] = field(default_factory=list)
    # Of a sheet with hidden rows: how many printed totals hold with those rows counted, and how many without them.
    with_hidden: int = 0
    in_sight: int = 0

    @property
    def checked(self) -> int:
        return self.matched + len(self.mismatched)


def verify(table: Table) -> Verdict:
    """Check each printed total and subtotal of each figure column against the rows above it.

    A schedule carries its own checksums: a subtotal is the sum of the rows since the last one, a grand total
    the sum of every row or of the subtotals. A reading that put a figure in the wrong column or row, or lost
    a row, breaks them; a right reading keeps them. A percent row ("% of Total") is not a sum and is skipped.
    A filtered list's total may add up only the rows the filter shows (SUBTOTAL), or every row (SUM): either holds."""
    verdict = Verdict()
    unseen = any(row.hidden for row in table.rows)
    for label, kind in table.kinds.items():
        if kind != "figure":
            continue
        running, shown = _Running(), _Running()
        for row in table.rows:
            raw = row.value(label)
            value = _number(raw)
            if not row.total:
                running.add(value, raw)
                if unseen and not row.hidden:
                    shown.add(value, raw)
                continue
            if value is None or "%" in raw or not running.started():
                continue
            above = shown.group_sum() if unseen and "SUBTOTAL(" in raw.upper() else running.group_sum()
            held = running.close(value)
            in_sight = unseen and shown.started() and shown.close(value)
            verdict.with_hidden += held
            verdict.in_sight += in_sight
            if held or in_sight:
                verdict.matched += 1
            else:
                verdict.mismatched.append(f"{row.name} ({label}): printed {raw}, the rows above add to {_plain(above)}")
    return verdict


class _Sum:
    """A running sum and how many figures are in it."""

    __slots__ = ("total", "parts")

    def __init__(self) -> None:
        self.total = Decimal(0)
        self.parts = 0

    def add(self, value: Decimal) -> None:
        self.total += value
        self.parts += 1


class _Running:
    """For one figure column, read down the table: the sums a total row may print there. A subtotal is the sum
    of the rows since the last total; a grand total the sum of every row, or of the subtotals. The sums are kept
    as the rows go by, so a long table is read in one pass."""

    def __init__(self) -> None:
        self.group: list[Decimal] = []
        self.group_total = _Sum()
        self.body = _Sum()
        self.subtotals = _Sum()
        # The last total of a whole section ("Total liabilities"), which a statement's last line adds to the
        # sections after it ("Total liabilities and stockholders' equity").
        self.section: Decimal | None = None
        self.places = 0

    def add(self, value: Decimal | None, raw: str) -> None:
        if value is None:
            return
        # The places printed in the figure itself, not in what follows it: a workbook cell is written with its
        # formula ("33.3333 (=100/3)"), whose text would make the rounding allowance next to nothing.
        figure = _LEADING_FIGURE.match(raw)
        digits = figure.group(4) if figure else ""
        point = "," if _EUROPEAN.fullmatch(digits) else "."
        if point in digits:
            self.places = max(self.places, len(digits.rsplit(point, 1)[-1]))
        self.group.append(value)
        self.group_total.add(value)
        self.body.add(value)

    def started(self) -> bool:
        return bool(self.group or self.subtotals.parts)

    def group_sum(self) -> Decimal:
        return self.group_total.total if self.group else self.body.total

    def _near(self, total: Decimal, parts: int, value: Decimal) -> bool:
        # Each part was rounded when it was printed, and so was the total: half a unit of the last place each.
        return parts > 0 and abs(total - value) <= Decimal(1).scaleb(-self.places) * Decimal("0.5") * (parts + 1)

    def holds(self, value: Decimal, *, tail: bool = True) -> str:
        """"group" when ``value`` is the sum of the rows since the last total, "all" when it is the sum of every
        row or of the subtotals, else "". With ``tail``, a sum of the group's last rows holds too: a section's
        total under a worked-out line ("Net Operating Cash Flow", then "Total Financing" of the two rows after
        it), or a running balance's total, which is its last row."""
        group = self.group_total
        if self._near(group.total, group.parts, value):
            return "group"
        subtotals, body = self.subtotals, self.body
        candidates = [
            (body.total, body.parts),
            (subtotals.total, subtotals.parts),
            (subtotals.total + group.total, subtotals.parts + group.parts),
        ]
        if self.section is not None:
            candidates.append((self.section + subtotals.total + group.total, 1 + subtotals.parts + group.parts))
        if any(self._near(total, parts, value) for total, parts in candidates):
            return "all"
        if tail:
            total = Decimal(0)
            for parts, part in enumerate(reversed(self.group[1:]), start=1):
                total += part
                if self._near(total, parts, value):
                    return "group"
        return ""

    def close(self, value: Decimal) -> bool:
        """A total row printing ``value``: whether it holds; the next group starts after it either way."""
        held = self.holds(value)
        if held == "group":
            self.subtotals.add(value)
        elif held == "all":
            self.subtotals = _Sum()
            self.section = value
        self.group = []
        self.group_total = _Sum()
        return bool(held)


# Which row is a total is ``totals.is_total_label``, the file reader's rule too; here a "%" row ("% of budget") is one
# as well, as it is never a record to add up. A cell that is only the word for a total ("Total", or an invoice's
# "Amount Due" under its lines) makes its row a total whatever its figures (``totals.is_total_word``).
# "Total Revenue": a total of what follows, when that is the column's name or another row's value in it.
_TOTAL_OF = when_used(r"^(?:grand\s+|sub-?)?totals?\s+(.+)$", re.I)


def _figures_of(row: Row, figures: list[str]) -> dict[str, Decimal]:
    return {
        label: value for label in figures if (value := _number(row.value(label))) is not None and "%" not in row.value(label)
    }


def _held_totals(rows: list[Row], figures: list[str], as_rows: set[int]) -> dict[int, int]:
    """Read down the table with the rows in ``as_rows`` counted as ordinary rows: for each total row, how many
    of its figures add up."""
    running = {label: _Running() for label in figures}
    held: dict[int, int] = {}
    for index, row in enumerate(rows):
        total = row.total and index not in as_rows
        if total:
            held[index] = 0
        for label in figures:
            raw = row.value(label)
            if not total:
                running[label].add(_number(raw), raw)
                continue
            value = _number(raw)
            if value is not None and "%" not in raw and running[label].started():
                # A 0 under rows of 0s (an empty bucket) adds up whether or not its row is a total: it says nothing.
                empty = value == 0 and not any(running[label].group)
                held[index] += running[label].close(value) and not empty
    return held


def _settle_totals(table: Table) -> bool:
    """Decide which rows are totals by their figures as well as their words. Returns whether any row changed.

    A row of figures alone (no name, date or code) whose every figure adds up the rows above it is a total: a
    sheet often leaves its total row unlabeled. A row named "Total ..." stays a total even when its figures
    don't add up, since a misread figure above it is what the totals check is there to catch; it is an ordinary
    row only when the totals below it add up with it counted as one ("Total Quality Logistics" is a vendor)."""
    figures = [label for label, kind in table.kinds.items() if kind == "figure"]
    if not figures:
        return False
    rows = table.rows
    running = {label: _Running() for label in figures}
    changed = False
    seen = 0
    for index, row in enumerate(rows):
        filled = _figures_of(row, figures)
        bare = all(not value or value == tables.BLANK for label, value in row.cells if label not in figures)
        if (
            not row.total
            and bare
            and seen >= 2
            and any(filled.values())
            # One figure adding up the rows above can be a coincidence (5,000 after 2,500 and 2,500) unless it is the
            # table's last row.
            and (len(filled) >= 2 or index == len(rows) - 1)
            and (
                all(running[label].started() and running[label].holds(value, tail=False) for label, value in filled.items())
                # A filtered list's own total adds up only the rows in sight.
                or all("(=SUBTOTAL(" in row.value(label).upper() for label in filled)
            )
        ):
            row.total, changed = True, True
            row.name = row.name if row.name and row.name != tables.BLANK else "Total"
        if (
            not row.total and index == len(rows) - 1 and seen >= 3 and any(filled.values()) and not _is_result(row)
            and all(running[label].started() and running[label].holds(value, tail=False) for label, value in filled.items())
            and not _record_details(row, table, figures)
        ):
            # "All vendors 900" under rows that add up to 900: a total when it leaves blank what every row above it has
            # (its invoice, its date). With no such column it may be a vendor too, and that is said.
            words = [label for label in table.labels if label not in figures]
            if any(not row.value(label) and all(above.value(label) for above in rows[:index] if not above.total) for label in words):
                row.total, changed = True, True
            else:
                table.maybe_total = row.name
        for label in figures:
            raw = row.value(label)
            if row.total:
                value = _number(raw)
                if value is not None and "%" not in raw and running[label].started():
                    running[label].close(value)
            else:
                running[label].add(_number(raw), raw)
        seen += not row.total
    as_rows: set[int] = set()
    held = _held_totals(rows, figures, as_rows)
    key = _key_column(table)
    for index, row in enumerate(rows):
        if index not in held or held[index] or totals.is_total_word(row.name, percent=True):
            continue
        if not _figures_of(row, figures):
            continue
        trial = _held_totals(rows, figures, as_rows | {index})
        others = sum(count for at, count in held.items() if at != index)
        # With no total below to settle it, a row that has a record's own details ("Total Wine & More | INV-2 |
        # 10/15/2026") is a record, as long as counting it as one breaks no total.
        # With no total below at all, a row named in the key column ("Vendor: Total Quality Logistics") that ordinary
        # rows follow is a record too: a table's own total comes last.
        named = bool(key and row.value(key)) and not any(other.total for other in rows[index + 1:]) and index < len(rows) - 1
        # On the first row (the biggest vendor of a list by amount) only the totals below tell: some sheets put theirs on top.
        above = any(not other.total for other in rows[:index])
        if sum(trial.values()) > others or (above and sum(trial.values()) >= others and (_record_details(row, table, figures) or named)):
            as_rows.add(index)
            held = trial
    for index in as_rows:
        rows[index].total, changed = False, True
    return changed


def _record_details(row: Row, table: Table, figures: list[str]) -> bool:
    """A row that has a record's own details beside its name: a date, or a code in a column that gives every row
    its own ("INV-2" under "Invoice"). A total row leaves those cells blank."""
    body = [other for other in table.rows if not other.total]
    for label, value in row.cells:
        if label in figures or not value or value == tables.BLANK or totals.is_total_label(value, percent=True):
            continue
        if cell_date(value) is not None:
            return True
        codes = [other.value(label) for other in body if other.value(label)]
        if any(ch.isdigit() for ch in value) and len(codes) >= max(2, 0.8 * len(body)) and len(set(codes)) == len(codes):
            return True
    return False


def _plain(number: Decimal) -> str:
    return f"{number:,.2f}" if number != number.to_integral_value() else f"{number:,.0f}"


def _with_colon_labels(rows: list[Row]) -> None:
    """A bare row label with a colon in it ("Add: Deposits in transit | Operating: 86,412.50") reads as a
    cell named "Add". When the rows around it have bare labels and the same columns as the rest of it,
    it is a row label too, under the section it is in ("Current Assets > Less: Allowance for Doubtful Accounts")."""
    for index, row in enumerate(rows):
        if row.refs and any(row.refs) or len(row.cells) < 3:
            continue
        label, value = row.cells[0]
        # "Line: Salaries" of a table's second reading names its column of names, whatever the first reading above says.
        if len(label) > 25 or label == ROW_LABEL or not value or _is_value(value):
            continue
        rest = [name for name, _value in row.cells[1:]]
        near = rows[max(0, index - 8) : index] + rows[index + 1 : index + 9]
        if any(other.group and other.page == row.page and [name for name, _value in other.cells] == rest for other in near):
            row.group = f"{row.group} > {label}: {value}" if row.group else f"{label}: {value}"
            row.cells = row.cells[1:]
            row.refs = row.refs[1:]


# The heading a row-label column gets when the sheet left it blank.
ROW_LABEL = "Line"


def _with_row_labels(table: Table) -> None:
    """A row-label column without a heading ("Adjusted bank balance" down the side of a reconciliation)
    is written bare before the labelled cells, like a section name. A section repeats down its rows; a
    row label names one row, so it is made the table's first column."""
    leads = [row.group for row in table.rows]
    if len(leads) < 2 or not all(leads) or len(set(leads)) < 0.9 * len(leads):
        return
    table.labels = (ROW_LABEL, *table.labels)
    for row in table.rows:
        # Indented under a section ("Current assets > Cash and cash equivalents"), the row label is the last
        # name and the section stays the row's group.
        section, _sep, label = row.group.rpartition(" > ")
        row.cells.insert(0, (ROW_LABEL, label))
        if row.refs:
            row.refs.insert(0, "")
        row.group = section


def _close_sections(table: Table) -> None:
    """A section ends at its own printed total ("Total operating expenses"): the rows after it ("Operating income",
    "Net income") are not in it, though the reading carries the section's name down to the end of the table. A
    query adding up the section would otherwise add them in."""
    closed: set[str] = set()
    for row in table.rows:
        if not row.group:
            continue
        outer, _sep, section = row.group.rpartition(" > ")
        name = section.strip().rstrip(":").casefold()
        if name in closed:
            row.group = outer
            continue
        label = (row.cells[0][1] if row.cells else "").strip().rstrip(":").casefold()
        if label in (f"total {name}", f"{name} total", f"total {name.removeprefix('total ')}"):
            closed.add(name)


def _joined_across_pages(found: list[Table]) -> list[Table]:
    """A sheet too wide for its page prints its last columns on the next page, the row-name columns
    repeated ("Customer", "Region" again before "Sep-26 ... FY Total"). Those columns are the same rows:
    they are joined onto them, so a question over the whole year sees every month."""
    out: list[Table] = []
    for table in found:
        before = out[-1] if out else None
        if before is not None and before.rows and table.rows and table.rows[0].page != before.rows[-1].page:
            shared = [label for label in table.labels if label in before.labels]
            names = [tuple(row.value(label) for label in shared) for row in table.rows]
            if shared and shared == list(table.labels[: len(shared)]) and names == [
                tuple(row.value(label) for label in shared) for row in before.rows
            ] and len(set(table.labels) - set(shared)) >= 1:
                added = [label for label in table.labels if label not in shared]
                before.labels = (*before.labels, *added)
                for mine, theirs in zip(before.rows, table.rows):
                    index = {label: position for position, (label, _value) in enumerate(theirs.cells)}
                    for label in added:
                        mine.cells.append((label, theirs.cells[index[label]][1]))
                        if mine.refs:
                            mine.refs.append(theirs.refs[index[label]] if index[label] < len(theirs.refs) else "")
                continue
        out.append(table)
    return out


def _row(line: str, page: str) -> Row | None:
    """A table row, or None. A workbook row names each cell with its reference ("E10 (31 - 60 Days): 22,150");
    a workbook line of bare references ("A5: Vendor | B5: Vendor #") is its heading row, not data."""
    parts = [part.strip() for part in line.split(" | ")]
    # Every cell of a workbook row is named by its reference, all on one row ("A5", "B5"). Headings that only
    # look like references ("US01", "CA02" entity codes, "Q1" ... "Q4") are names.
    named = [_CELL_REF.match(part.partition(": ")[0].strip()) for part in parts if ": " in part]
    workbook = bool(named) and all(named) and len({re.sub(r"^[A-Z]+", "", ref.group(1)) for ref in named}) == 1
    if workbook and not any(ref.group(2) for ref in named):
        return None
    group: list[str] = []
    cells: list[tuple[str, str]] = []
    refs: list[str] = []
    extra: list[tuple[str, str]] = []
    seen: dict[str, int] = {}
    for part in parts:
        label, sep, value = part.partition(": ")
        label = label.strip()
        # Columns headed by a year or a date ("2009: $5,920", "Dec 31, 2025: 4,210") are a comparative
        # statement's figure columns.
        if sep and 0 < len(label) <= 60:
            ref = ""
            if workbook and (cell := _CELL_REF.match(label)):
                if not cell.group(2):
                    # A cell in a column with no heading: before the named cells it is the row's label ("Revenue"
                    # under a blank A1, as a PDF's row labels are); after them, a note ("Disputed"), left in the line.
                    if not cells:
                        group.append(value.strip())
                    else:
                        extra.append((cell.group(1), value.strip()))
                    continue
                ref, label = cell.group(1), cell.group(2)
            # Two columns headed alike ("Date | Amount | Date | Amount"): the second is "Amount (2)", so it is read too.
            seen[label] = seen.get(label, 0) + 1
            cells.append((f"{label} ({seen[label]})" if seen[label] > 1 else label, value.strip()))
            refs.append(ref)
        elif not cells:
            group.append(part)
        elif part != HIDDEN_ROW:
            extra.append(("", "" if part == tables.EMPTY else part))
            continue
        if not workbook:
            extra.clear()  # a bare cell between two named ones: only those past the last heading are columns of their own
    if len(cells) + len(extra) < 2 or not cells:
        return None
    return Row(page, " > ".join(group), cells, line, refs, hidden=parts[-1] == HIDDEN_ROW, extra=extra)


def _is_value(cell: str) -> bool:
    """A figure, a date or a yes or no, with or without the formula a workbook works it out with ("0 (=B5-C5)")."""
    return tables.is_value(tables.without_formula(cell)) or cell.startswith("=")


def _name_rows(table: Table) -> None:
    """Name each row by its first text cell that no other row repeats (the asset or vendor, not the category
    merged down the rows), with the next one when that is a short code ("V-302 · Ford F-150 pickup"). A row
    named "Total ...", "Grand Total", "% of ..." or "... Subtotal" is a total (see ``_is_total``)."""
    counts = _cell_counts(table)
    key = _key_column(table)
    for row in table.rows:
        texts = [(label, value) for label, value in row.cells if value and value != tables.BLANK and not _is_value(value)]
        row.total = _is_total(row, counts)
        first = row.cells[0]
        if first[1] and first[1] != tables.BLANK and counts[first] == 1 and _is_value(first[1]):
            # A row keyed by a date or a number ("Date: 10/14", "Pmt #: 24") is named by it.
            row.name = f"{first[0]} {first[1]}"
            continue
        keyed = [cell for cell in texts if cell[0] == key]
        unique = keyed + [cell for cell in texts if counts[cell] == 1 and cell not in keyed] or texts or row.cells[:1]
        name = unique[0][1]
        # A short code takes the text beside it: "V-302 · Ford F-150 pickup".
        after = [cell for cell in texts[texts.index(unique[0]) + 1:] if counts[cell] == 1] if unique[0] in texts else []
        if after and len(name) <= 8 and any(ch.isdigit() for ch in name):
            name = f"{name} · {after[0][1]}"
        row.name = name


def _is_total(row: Row, counts: dict[tuple[str, str], int]) -> bool:
    """A total or subtotal row: the row's label starts "Total", "Grand Total", "Subtotal" or "%", or ends with
    "Total" or "Subtotal". The label is its first text that no other row repeats, past a category merged down the
    rows ("Buildings", then "Total Buildings"); a description after it ("Total rewards platform fee") doesn't say.
    A cell in any column that is just "Total" or "Grand Total", or totals what its column names ("Line: Total
    Revenue" under rows of "Line: Revenue"), says so too."""
    for label, value in row.cells:
        if totals.is_total_word(value, percent=True):
            return True
        named = _TOTAL_OF.match(value)
        if named:
            what = named.group(1).strip()
            if what.casefold() == label.casefold() or any(
                counts.get((label, form)) for form in {what, what.lower(), what.title(), what.capitalize()}
            ):
                return True
    for cell in row.cells:
        value = cell[1]
        if not value or value == tables.BLANK or _is_value(value):
            continue
        if totals.is_total_label(value, percent=True):
            return True
        if counts.get(cell, 0) <= 1:
            return False
    return False


def _cell_counts(table: Table) -> dict[tuple[str, str], int]:
    counts: dict[tuple[str, str], int] = {}
    for row in table.rows:
        for cell in row.cells:
            counts[cell] = counts.get(cell, 0) + 1
    return counts


def _key_column(table: Table) -> str:
    """The column that tells the rows apart (Asset ID, Vendor, Task): the first one of text whose values
    nearly every row has and no two rows share. A category merged down the rows repeats, so it is not."""
    counts = _cell_counts(table)
    rows = [row for row in table.rows if not _is_total(row, counts)]
    for label in table.labels:
        values = [row.value(label) for row in rows if row.value(label)]
        if len(values) >= max(2, 0.8 * len(rows)) and len(set(values)) == len(values) and not all(_is_value(v) for v in values):
            return label
    return ""


def _kinds(table: Table) -> dict[str, str]:
    """Each column's kind from the cells of its ordinary rows: "date", "figure" or "text"."""
    kinds = {}
    for label in table.labels:
        cells = [row.value(label) for row in table.body if row.value(label)]
        # A "-" reads as the accounting format's zero, but a column of text can have dashes for "none" too:
        # the other cells decide.
        values = [value for value in cells if value.strip() not in _DASHES] or cells
        if not values:
            kinds[label] = "text"
            continue
        if _day_first(values):
            table.day_first.add(label)
        dates = sum(table.date(label, value) is not None for value in values)
        figures = sum(_number(value) is not None for value in values)
        kinds[label] = "date" if dates >= 0.6 * len(values) else "figure" if figures >= 0.6 * len(values) else "text"
        if kinds[label] == "figure" and codes(label, cells):
            # A department, an account or a store named by a number picks rows; it is never added up.
            kinds[label] = "text"
    return kinds


def _day_first(values: list[str]) -> bool:
    """Whether a column writes its dates day first (31/10/2026, as in the UK and Europe): one of them can only be
    read that way, and none only month first. A column that can be read either way is read month first."""
    parts = [(int(match.group(1)), int(match.group(2))) for value in values if (match := _DATE.search(value))]
    return any(first > 12 and second <= 12 for first, second in parts) and not any(second > 12 for _first, second in parts)


# The question ----------------------------------------------------------------------------------


def read_question(question: str) -> Question:
    """What the question asks for, its words, and the limits it puts on the rows."""
    text = (question or "").strip()
    found_op = next((name for name, pattern in _OPS if pattern.search(text)), "find")
    plain_op = next((name for name, pattern in _OPS if name != "change" and pattern.search(text)), "find")
    other_op = next((name for name, pattern in _OPS if name not in {"change", "difference"} and pattern.search(text)), "find")
    periods = {period.lower().replace(" ", "") for period in _PERIOD.findall(text)}
    if found_op == "change" and not _FROM_TO.search(text) and not _COMPARED.search(text) and len(periods) < 2:
        found_op = plain_op
    conditions: list[Condition] = []
    for match in _NUM_COND.finditer(text):
        word = plain_letters(match.group(1) or match.group(2))
        number = Decimal(match.group(3).replace(",", ""))
        number *= _SCALE.get(plain_letters(match.group(5) or ""), 1)
        conditions.append(Condition("number", _NUM_OPS.get(word, ">"), number, match.group(0).strip(), match.start()))
    for match in _DATE_COND.finditer(text):
        if match.group(1):
            low, high = _span(match.group(2)), _span(match.group(3))
            if low and high:
                conditions.append(Condition("date", "between", (low[0], high[1]), match.group(0).strip(), match.start()))
            continue
        word, span = match.group(4).lower(), _span(match.group(5))
        if span is None or (word in {"in", "during", "within", "by"} and _bare_number(match.group(5))):
            continue
        op = {"after": ">", "since": ">=", "from": ">=", "starting": ">=", "on or after": ">=", "before": "<",
              "prior to": "<", "until": "<=", "till": "<=", "through": "<=", "by": "<=", "on or before": "<="}.get(word, "in")
        conditions.append(Condition("date", op, span, match.group(0).strip(), match.start()))
    budget = _BUDGET.search(text)
    limit = None if budget else _LIMIT.search(text)
    group = _GROUP.search(text)
    words = [word for word in _words(text) if word not in _STOP]
    # A department or entity named by a short code in capitals ("IT", "HR", "US") is no stop word ("it", "us").
    if not text.isupper():
        words += [code.lower() for code in re.findall(r"\b[A-Z]{2,4}\b", text) if code.lower() in _STOP]
    return Question(
        text,
        list(dict.fromkeys(words + date_keys(text))),
        _op_for(found_op, text),
        conditions,
        budget=">" if (budget or limit) and (budget or limit).group(1).lower()[:4] in {"over", "abov", "exce"} else "<" if (budget or limit) else "",
        group=group.group(1).lower() if group else "",
        limit=[word for word in _words(limit.group(2)) if word not in _STOP] if limit else [],
        plain_op=_op_for(plain_op, text),
        other_op=_op_for(other_op, text),
    )


def _op_for(op: str, text: str) -> str:
    """"Which vendors have a total balance over $30,000" lists rows: there "total" names the column."""
    if op == "sum" and re.search(r"\b(?:which|who|whose|list)\b", text, re.I):
        return "list"
    return op


def _bare_number(text: str) -> bool:
    """A year alone after "in" is a year only when it looks like one ("in 2027"), not "in 30" days."""
    return text.strip().isdigit() and not re.fullmatch(r"(?:19|20)\d{2}", text.strip())


# Answering -------------------------------------------------------------------------------------


def _answer(table: Table, asked: Question, *, titled: bool = False) -> Answer | None:
    ranges = {days for label in table.labels for days in _day_buckets(label)}
    if ranges and (asked_days := _day_buckets(asked.text)) and not asked_days & ranges and not any(
        re.search(r"(?i)\b(?:days|age)\b", label) and not _day_buckets(label) for label in table.labels
    ):
        return None  # "over 90 days" of an aging that stops at 90: no column of it says, and it is no amount over 90
    columns = _columns_named(table, asked)
    conditions = _placed(table, asked, columns)
    # The question's words that named a column ("review" for "Reviewer") don't also pick out rows.
    label_words = {word for word in asked.words for label in columns for own in _label_words(label) if _matches(own, [word])}
    held = {word for condition in conditions for word in _words(condition.phrase) + date_keys(condition.phrase)}
    words = [word for word in asked.words if word not in label_words and word not in held and word not in _ASKING]

    if asked.op in {"sum", "average", "count", "max", "min"}:
        # "The total of the invoices" on a statement whose lines say what each is ("Invoice", "Payment"): those lines,
        # though a column is headed "Invoice #" too.
        kinds = [word for word in asked.words if word in label_words and _RECORD_WORD.fullmatch(word) and _is_a_kind(table, word)]
        words += kinds
        columns = {label: hits for label, hits in columns.items() if table.kinds.get(label) == "figure" or not hits & set(kinds)}

    # A word found in a named column of text limits that column ("Priya Raman" on PTO: PTO in her column).
    by_column: dict[str, list[str]] = {}
    for word in list(words):
        for label in columns:
            if table.kinds.get(label) == "text" and any(word in _cell_words(row.named(label)) for row in table.rows):
                by_column.setdefault(label, []).append(word)
                words.remove(word)
                break

    budget = _budget_pair(table, asked) if asked.budget else None
    rows = [
        row for row in table.rows
        if all(_meets(row, condition, table) for condition in conditions)
        and all(all(word in _cell_words(row.named(label)) for word in found) for label, found in by_column.items())
        and (budget is None or _over_under(row, budget, asked.budget))
    ]
    scores = {id(row): _row_score(row, words, asked.text) for row in rows}
    named = [row for row in rows if scores[id(row)][0] > 0]
    if named:
        top = max(scores[id(row)][0] for row in named)
        named = [row for row in named if scores[id(row)][0] >= top]
    limited = bool(conditions or by_column or budget or named)
    chosen = named or (rows if limited else [])
    if not limited and all(word in _WHOLE for word in words) and len(table.body) == 1 and any(table.kinds.get(label) == "figure" for label in columns):
        # "What is the 1-30 days amount?" on a statement's one-row aging: the row needs no naming.
        chosen = table.body
    figures = [label for label in columns if table.kinds.get(label) == "figure"]
    op = asked.op
    if op == "change" and not _change_asked(table, asked, named):
        op = asked.plain_op
    if op == "difference" and any("difference" in _label_words(label) for label in columns):
        # "The total difference" on a reconciliation is the total of its Difference column.
        op = asked.other_op
    if op == "count" and not limited and figures:
        # "How many vendors have a balance over 90 days": the rows with a figure in that column.
        chosen = [row for row in table.body if (_number(row.value(figures[0])) or 0) != 0]
        limited = True
        reading_extra = f", where {figures[0]} is not zero"
    else:
        reading_extra = ""
    # The table's own total rows for these rows ("Total Vehicles"), kept to check a sum against.
    totals = [row for row in (chosen if limited else table.rows) if row.total and not row.name.startswith("%")]
    if op != "find":
        chosen = [row for row in chosen if not row.total] or chosen
    if op == "find" and limited and not named:
        op = "sum" if _HOW_MUCH.search(asked.text) and figures else "list"
    reading = _reading(conditions, by_column, budget, asked.budget, named, words, scores) or reading_extra
    # How much of the question this table answered: the columns it names, the rows its words pick out, and the
    # limits it could apply. An email's other tables are weighed against it, so a table that only fell back on
    # its "Total" column doesn't win over one that has the column and the rows asked about.
    quality = (
        2 * sum(1 for hits in columns.values() if hits)
        + (max(scores[id(row)][0] for row in named) if named else 0)
        + len(conditions) + len(by_column) + (2 if budget else 0)
    )

    def done(found: Answer | None) -> Answer | None:
        if found is not None:
            found.weight = quality + found.weight / 100
        return found

    if op in {"sum", "find"} and not conditions and not by_column and not budget:
        found = _printed_total(table, asked, columns, chosen if limited else table.body if columns else [])
        if found:
            return done(found)
    who = op in {"max", "min"} and _WHO.search(asked.text) and _name_asked(table, asked)  # "who do we owe the most"
    if op != "find" and not columns and not limited and not titled and not who:
        # "Is this the latest aging?" names no column and no rows: it is not a question about the table.
        return None
    amounts = figures or _amount_columns(table, [row for row in chosen if not row.total])
    about = ""
    if op == "find" and named and amounts and _HOW_MUCH.search(asked.text):
        # "How much do we owe Acme Supply" over its nine invoices: what they add up to.
        body = [row for row in chosen if not row.total]
        name = _shared_name(table, body, scores)
        section = _shared_section(body, scores)
        if section:
            # "How much is personnel" over the lines under that heading.
            op, figures, chosen, about = "sum", amounts, body, section
        elif name and len({row.named(name) for row in body}) == 1:
            op, figures, chosen = "sum", amounts, body
            about = _about(table, body, scores)
        elif name and (found := _per_name(table, name, amounts, *_in_sight(table, body)[:1], "sum", reading)):
            return done(found)
    if op in {"sum", "average", "max", "min"} and not figures:
        figures = amounts if limited else _amount_columns(table, table.body)
    base = chosen if limited else table.body
    if op == "sum" and any(_is_result(row) for row in base):
        # A statement's lines are worked out from one another ("Gross profit", "Net income"): added up they mean
        # nothing, so they are shown as they are.
        if not limited:
            return done(_column_view(table, figures, asked))
        op = "list"
    if op in {"average", "max", "min"}:
        base = [row for row in base if not _is_result(row)] or base
    if op in {"difference", "change"}:
        found = _difference(table, asked, columns, figures, chosen, rows, words, change=op == "change")
        if found:
            return done(found)
        op = "find"
    left_out: list[Row] = []
    if op in {"sum", "average", "count", "max", "min", "first", "last"} or conditions:
        # Rows a filter hides are not in the list the reader sees: left out, and said.
        base, left_out, unseen = _in_sight(table, base)
        reading += unseen
    if asked.group and op in {"sum", "average", "count"}:
        found = _per_group(table, asked, figures, base, op, reading)
        if found:
            return done(found)
    if op in {"max", "min"} or (op in {"list", "count"} and any(condition.kind == "number" for condition in conditions)):
        found = _by_name(table, asked, figures, base, op, conditions, reading)
        if found:
            return done(found)
    if op in {"sum", "average", "count", "max", "min", "first", "last"}:
        found = _worked(table, op, figures, columns, base, totals, reading, left_out)
        if found and not limited and not titled and op in {"sum", "average"} and (strange := _not_in(table, words)):
            # "The total payroll" of a list without payroll: every row's total is not it.
            said = ", ".join(f'"{word}"' for word in strange)
            found.lines.append(f"  nothing in the table is named {said}, so this is over all its rows")
            if not any(hits - {"total"} for hits in columns.values()):
                found.points = []
        if found and about:
            found.points = [(f"{point} for {about}", value) for point, value in found.points]
        if found:
            return done(found)
        op = "list" if limited else "find"
    if not chosen:
        if columns and figures and (op == "list" or asked.op != "find"):
            return done(_column_view(table, figures, asked))
        return None
    return done(_found(table, chosen, columns, scores, figures, reading, budget, asked.text, asked_amount=asked.op == "sum" or bool(_HOW_MUCH.search(asked.text))))


def _is_a_kind(table: Table, word: str) -> bool:
    """Whether some lines of the table, and not all, are said to be this kind of record in a cell of their own."""
    lines = [any(_words(value) == [word] for label, value in row.cells if table.kinds.get(label) == "text") for row in table.body]
    return any(lines) and not all(lines)


def _in_sight(table: Table, rows: list[Row]) -> tuple[list[Row], list[Row], str]:
    """The rows a total or a count is worked out from when the sheet hides some, the ones left out, and the words
    that say so. Rows a filter hides are left out, as they are from the list the reader sees; they are counted when
    the table's own totals count them (the detail folded away under its subtotals), or when nothing else is left."""
    unseen = [row for row in rows if row.hidden and not row.total]
    if not unseen:
        return rows, [], ""
    said = f"{len(unseen)} row{'s' if len(unseen) != 1 else ''} hidden in the sheet"
    if not any(not row.hidden and not row.total for row in rows):
        return rows, [], f", in {said}"
    verdict = verify(table)
    if verdict.with_hidden > verdict.in_sight:
        return rows, [], f", with {said}"
    return [row for row in rows if not row.hidden], unseen, f", leaving out {said}"


def _printed_total(table: Table, asked: Question, columns: dict[str, set[str]], rows: list[Row]) -> Answer | None:
    """The line the table itself prints under the name asked for ("Total liabilities", "Total income"), as the answer.
    None when the question doesn't ask for a total by name, when no line has that name, or when the rows it was read
    as add up to the same: the sum then says it, with the table's own line beside it."""
    if not _TOTAL_ASKED.search(asked.text):
        return None
    bare = {"total", "subtotal", "sum", "grand"}
    # "The total due": the words that only say what is wanted name the line when there are no others.
    wanted = [word for word in asked.words if word not in _ASKING and word not in bare] or [word for word in asked.words if word not in bare]
    if not wanted:
        return None
    in_rows = {word for row in table.rows if not row.total for _label, value in row.cells if not _is_value(value) for word in _words(value)}
    in_rows |= {word for row in table.rows for word in _words(row.group)}
    in_heads = {word for label in columns for word in _label_words(label)}
    found: list[Row] = []
    most = 0
    for row in table.rows:
        if not row.total:
            continue
        name = next((value for _label, value in row.cells if value and totals.is_total_label(value)), row.name)
        own = {word for word in _words(name) if word not in _STOP and word not in bare}
        own = {word for word in own if word not in _ASKING} or own
        if not own or not all(_same_word(word, wanted) for word in own):
            continue
        # Every word of the question that names a row is in this one's name: "total travel for IT" is not "Total IT".
        if any(not _same_word(word, own) and not _same_word(word, in_heads) and _same_word(word, in_rows) for word in wanted):
            continue
        if len(own) > most:
            found, most = [], len(own)
        if len(own) == most:
            found.append(row)
    if not found or len(found) > 3:
        return None
    # A "Total" column is only the word of the row's name again when another column is asked for.
    shown = [label for label in columns if table.kinds.get(label) == "figure"]
    shown = [label for label in shown if columns[label] - {"total"}] or shown
    if not shown:
        filled = [label for label in table.labels if table.kinds.get(label) == "figure" and found[0].value(label)]
        shown = [label for label in filled if label.strip().lower() == "total"] or filled[:6]
    body = [row for row in rows if not row.total and not _is_result(row)]
    if len(found) == 1 and len(body) >= 2 and all(_adds_to(body, label, found[0]) for label in shown):
        return None
    mismatched = verify(table).mismatched
    lines, points = [], []
    for row in found:
        lines += [f"The table's own \"{row.name}\" row{_where(table)}:", *_listed([row], shown, full=True)]
        points += [(f"{_short(row)}: {label}", row.value(label)) for label in shown if row.value(label)]
        for label in shown:
            off = next((text for text in mismatched if text.startswith(f"{row.name} ({label}): printed ")), "")
            if off:
                lines.append(f"  check it against the file: {off}")
    return Answer(6, FOUND_HEAD, lines, points)


def _same_word(word: str, words) -> bool:
    return word in words or _matches(word, list(words))


def _adds_to(rows: list[Row], label: str, total: Row) -> bool:
    values = [value for row in rows if (value := _number(row.value(label))) is not None]
    return bool(values) and sum(values, Decimal(0)) == _number(total.value(label))


# A line of a statement that is worked out from the lines above it, though it isn't called a total.
_RESULT = when_used(
    r"(?:gross|net|operating|pre-?\s?tax)\s+(?:operating\s+|ordinary\s+|other\s+)?(?:profit|income|loss|margin|earnings|sales|revenue|assets|worth|cash|change|"
    r"increase|decrease)\b.*|ebitd?a?\b.*|(?:income|profit|loss|earnings)\s+(?:\(loss\)\s+)?(?:before|from\s+(?:continuing\s+)?operations|after)\b.*",
    re.I,
)


def _is_result(row: Row) -> bool:
    return bool(_RESULT.fullmatch(row.name.strip()))


# Words of a question about a whole list that say what kind of list it is, not which of its rows are meant.
_WHOLE = frozenset(
    """
    aging ageing schedule report statement workbook spreadsheet sheet register ledger summary invoice bill payment vendor supplier
    customer client account payable receivable amount balance outstanding open owed owing cost spend spent spending value
    grand overall everything entire whole column row line item entry entrie transaction record figure dollar money unpaid
    current currently today month monthly year yearly quarter week far date company business
    """.split()
)


def _not_in(table: Table, words: list[str]) -> list[str]:
    """The words that could name rows ("payroll", "acme") and are nowhere in the table's names or headings."""
    strange = [word for word in words if len(word) >= 4 and word.isalpha() and word not in _WHOLE and word not in _MONTHS]
    if not strange:
        return []
    known = {word for label in table.labels for word in _label_words(label)}
    known |= {word for row in table.rows for _label, value in row.cells if value and not _is_value(value) for word in _words(value)}
    known |= {word for row in table.rows for word in _words(row.group)}
    return [word for word in strange if not _matches(word, list(known))][:3]


def _about(table: Table, rows: list[Row], scores: dict) -> str:
    """What rows that all name the same things are about: "Acme Supply", or "Sales, Travel"."""
    hits = {word for row in rows for word in scores.get(id(row), (0, []))[1]}
    names = [
        rows[0].named(label) for label in table.labels
        if table.kinds.get(label) == "text" and len({row.named(label) for row in rows}) == 1 and _cell_words(rows[0].named(label)) & hits
    ]
    return ", ".join(dict.fromkeys(names))


def _shared_section(rows: list[Row], scores: dict) -> str:
    """The section these rows are the lines of, when it is what the question named and their own names are not."""
    if len(rows) < 2 or not rows[0].group or len({row.group for row in rows}) > 1:
        return ""
    section = rows[0].group.split(" > ")[-1]
    own = set(_words(section))
    for row in rows:
        hits = {word for word in scores.get(id(row), (0, []))[1] if not _numeric(word)}
        if not hits or not hits <= own or hits & set(_words(row.name)):
            return ""
    return section


def _shared_name(table: Table, rows: list[Row], scores: dict) -> str:
    """The column of text that has the words the question picked these rows out by ("Acme Supply" under "Vendor"),
    when some name in it is on more than one of them; "" otherwise."""
    if len(rows) < 2:
        return ""
    for label in table.labels:
        if table.kinds.get(label) != "text":
            continue
        values = [row.named(label) for row in rows]
        if len(set(values)) < len(values) and all(
            value and _cell_words(value) & set(scores.get(id(row), (0, []))[1]) for row, value in zip(rows, values)
        ):
            return label
    return ""


def _change_asked(table: Table, asked: Question, named: list[Row]) -> bool:
    """Whether the question's "change" or "increase" asks for one worked out, leaving out each such word that is
    in a heading ("Change", "Increase %") or the name of a row it picked out ("Net change in cash")."""
    pattern = next(pattern for name, pattern in _OPS if name == "change")
    own = {word for label in table.labels for word in _label_words(label)}
    own |= {word for row in named for _label, value in row.cells if not _is_value(value) for word in _words(value)}
    return any(
        not any(_matches(mine, [word]) for mine in own)
        for match in pattern.finditer(asked.text) for word in _words(match.group(0))[:1]
    )


def _columns_named(table: Table, asked: Question) -> dict[str, set[str]]:
    """The columns the question names, with the words that name them: every word of the heading, leaving out
    a date or number the question doesn't give ("net book value" for "NBV 9/30/26"), or most of them. A column
    is left out when another matches the same words and more ("Q4 budget": "Q4 2026 Budget", not "Q3 2026
    Budget"). "Jul-26 through Sep-26" names the columns between them too."""
    found: dict[str, set[str]] = {}
    scores: dict[str, float] = {}
    asked_days = _day_buckets(asked.text)
    for label in table.labels:
        if asked_days and (days := _day_buckets(label)) and not days & asked_days:
            continue  # "over 90 days" is not the 61-90 column
        own = _label_words(label)
        hits = {word for word in own if _matches(word, asked.words)}
        if not hits or (all(_numeric(word) for word in hits) and len(hits) < len(own)):
            continue
        named = [word for word in own if not _numeric(word)]
        # A date or number in the heading that the question doesn't give doesn't count against it.
        score = len(hits) / max(1, len(named) + sum(1 for word in hits if _numeric(word)))
        if score >= 0.5:
            found[label], scores[label] = hits, score
    for label in table.labels:
        # "The 90+ bucket", "over 90 days", "31-60 days past due": the aging column of those days.
        if asked_days & _day_buckets(label) and table.kinds.get(label) == "figure":
            found[label], scores[label] = found.get(label, set()) | (asked_days & _day_buckets(label)), 1.0
    every = _every_column(table, asked.text)
    if every:
        # "Each quarter of FY2024", "break down all the deductions": every column under that merged heading, the
        # heading's word first in each column's name.
        for label in table.labels:
            own = _label_words(label)
            if len(own) >= 2 and _matches(own[0], asked.words) and table.kinds.get(label) == "figure" and label not in found:
                found[label], scores[label] = {own[0]}, 0.5
    if not found:
        return {}
    best = max(scores.values())
    keep = {
        label: found[label] for label in table.labels
        if label in found and (scores[label] >= best - 0.34 or every) and not any(found[label] < found[other] for other in found)
    }
    # A question asking for several things names each ("encumbered and still available"): a column named by a word
    # no column kept so far has ("Actual Encumbered", half its heading) is asked for too.
    covered = {word for hits in keep.values() for word in hits}
    covered |= {_SHORT[word] for word in covered if word in _SHORT}
    # Not the comma in a figure ("more than 30,000").
    several = re.search(r",(?!\d{3})|\band\b|&", asked.text) is not None
    for label in table.labels if several else ():
        if label in found and label not in keep and found[label] - covered and not any(found[label] < found[other] for other in found):
            new = {word for word in found[label] - covered if not _numeric(word) and word not in _CONNECTIVES and word not in {"over", "under", "total", "totals", "sum"}}
            if new:
                keep[label] = found[label]
    keep = {label: keep[label] for label in table.labels if label in keep}
    return _with_ranges(table, asked.text, keep)


def _every_column(table: Table, question: str) -> bool:
    """Whether "each", "every", "all" or "break down" asks for every column under a heading. "All departments", "each
    vendor" name the rows (a column of names is headed by that word), not the columns."""
    rows_words = {word for label in table.labels if table.kinds.get(label) == "text" for word in _label_words(label)}
    for match in _EVERY.finditer(question):
        after = _words(question[match.end() :])[:2]
        if not any(_matches(word, after) for word in rows_words):
            return True
    return False


def _with_ranges(table: Table, question: str, columns: dict[str, set[str]]) -> dict[str, set[str]]:
    lower = question.lower()
    spots = {label: lower.find(label.lower()) for label in columns}
    named = sorted((at, label) for label, at in spots.items() if at >= 0)
    for (at_a, a), (at_b, b) in zip(named, named[1:]):
        between = lower[at_a + len(a): at_b]
        if _RANGE.match(between):
            i, j = table.labels.index(a), table.labels.index(b)
            for label in table.labels[min(i, j): max(i, j) + 1]:
                columns.setdefault(label, set())
    return {label: columns[label] for label in table.labels if label in columns}


def _placed(table: Table, asked: Question, columns: dict[str, set[str]]) -> list[Condition]:
    """The question's limits that this table can apply, each on its column. A limit that is part of a heading
    ("over 90 days" for "Over 90 Days", "in Mar-26") names the column instead."""
    placed = []
    lower = asked.text.lower()
    for condition in asked.conditions:
        if _in_heading(condition, table):
            continue
        kind = "figure" if condition.kind == "number" else "date"
        # A limit on a figure is never on a customer's or account's number ("Cust #").
        candidates = [label for label in columns if table.kinds.get(label) == kind and not (kind == "figure" and _ID_LABEL.search(label))]
        if not candidates:
            candidates = [label for label in table.labels if table.kinds.get(label) == kind]
            if kind == "figure":
                candidates = [label for label in [_default_column(table)] if label]
        if not candidates:
            continue

        def distance(label: str) -> int:
            spots = [m.start() for word in columns.get(label, set()) if not _numeric(word) for m in re.finditer(re.escape(word[:5]), lower)]
            return min((abs(spot - condition.at) for spot in spots), default=10_000)

        column = min(candidates, key=lambda label: (distance(label), table.labels.index(label)))
        if condition.kind == "date" and _whole_years(condition.value) and not _dated_with_years(table, column):
            # "In 2027" says nothing about dates written without a year ("10/14").
            continue
        placed.append(Condition(condition.kind, condition.op, condition.value, condition.phrase, condition.at, column))
    return placed


def _whole_years(span: tuple[When, When]) -> bool:
    low, high = span
    return low[0] is not None and (low[1], low[2]) == (1, 1) and (high[1], high[2]) == (12, 31)


def _dated_with_years(table: Table, label: str) -> bool:
    return any((when := table.date(label, row.value(label))) is not None and when[0] is not None for row in table.rows)


def _in_heading(condition: Condition, table: Table) -> bool:
    """The limit's words are a column's heading: "over 90" in "Over 90 Days" (its "over" too), "in 2026" in
    "FY 2026 Forecast", "over 90 days" in "Past due 90+"."""
    if condition.kind == "number" and _day_buckets(condition.phrase + " days") & {bucket for label in table.labels for bucket in _day_buckets(label)}:
        return True
    words = _words(condition.phrase) + date_keys(condition.phrase)
    content = {word for word in words if word not in _CONNECTIVES}
    if not content:
        return False
    for label in table.labels:
        own = set(_label_words(label))
        if content <= own and (condition.kind == "date" or set(words) - content <= own):
            return True
    return False


def _meets(row: Row, condition: Condition, table: Table) -> bool:
    value = row.value(condition.column)
    if condition.kind == "number":
        number = _number(value)
        if number is None:
            return False
        target = condition.value
        if "%" in condition.phrase and "%" not in value and abs(number) <= 1:
            number *= 100
        return {
            ">": number > target, ">=": number >= target, "<": number < target, "<=": number <= target, "=": number == target,
        }[condition.op]
    when = table.date(condition.column, value)
    if when is None:
        return False
    low, high = condition.value
    if condition.op in {"in", "between"}:
        return _before_or_on(low, when) and _before_or_on(when, high)
    if condition.op == ">":
        return not _before_or_on(when, high)
    if condition.op == ">=":
        return _before_or_on(low, when)
    if condition.op == "<":
        return not _before_or_on(low, when)
    return _before_or_on(when, high)


def _budget_pair(table: Table, asked: Question) -> tuple[str, str] | None:
    """The actual (or forecast) and budget columns the question compares, by the words they share with it."""
    figures = [label for label in table.labels if table.kinds.get(label) == "figure"]
    if asked.limit:
        # "Over their credit limit": the column the words name, against the row's amount (its total or balance).
        held = [label for label in figures if all(_matches(word, _label_words(label)) for word in asked.limit)]
        amount = _default_column(table)
        return (amount, held[0]) if held and amount and amount != held[0] else None
    budgets = [label for label in figures if "budget" in label.lower()]
    actuals = [label for label in figures if re.search(r"actual|forecast|spent|spend", label, re.I)]
    best = None
    for actual in actuals:
        rest = set(_label_words(actual)) - {"actual", "forecast", "spent", "spend"}
        for budget in budgets:
            if set(_label_words(budget)) - {"budget"} != rest:
                continue
            score = len(rest & set(asked.words)) + (0.5 if "actual" in actual.lower() else 0)
            if best is None or score > best[0]:
                best = (score, actual, budget)
    if best is None and budgets and actuals:
        # Headings that don't pair word for word ("Actual YTD" and "Budget Amended" under "Budget" and "Actual"):
        # the budget the question names ("amended budget"), else the last one (the amended or revised budget); the
        # first actual (to date, before what is committed).
        def named(label: str) -> int:
            return sum(1 for word in _label_words(label) if _matches(word, asked.words) and word != "budget")

        budget = max(reversed(budgets), key=named)
        actual = max(actuals, key=lambda label: (named(label), "actual" in label.lower(), -actuals.index(label)))
        return actual, budget
    return (best[1], best[2]) if best else None


def _over_under(row: Row, pair: tuple[str, str], way: str) -> bool:
    actual, budget = _number(row.value(pair[0])), _number(row.value(pair[1]))
    if actual is None or budget is None or row.total:
        return False
    return actual > budget if way == ">" else actual < budget


def _default_column(table: Table) -> str:
    """The column a question means by "balance" or "amount" when it names none: a Total, Balance, Amount,
    Net or Cost column, else the only column of figures. Never a running balance: each row's holds the rows before it."""
    figures = [label for label in table.labels if table.kinds.get(label) == "figure"]
    figures = [label for label in figures if not _running(table, label)]
    for pattern in (r"^total$", r"\btotal\b", r"balance|amount|net\b|cost|value"):
        hits = [label for label in figures if re.search(pattern, label, re.I)]
        if hits:
            return hits[-1]
    return figures[0] if len(figures) == 1 else ""


# The columns of a bank statement or a ledger that hold its amounts, money in and money out apart.
_IN_OR_OUT = when_used(
    r"\b(?:debits?|credits?|withdrawals?|deposits?|charges?|payments?|paid\s+(?:in|out)|money\s+(?:in|out)|received|receipts?|disbursements?)\b", re.I)


def _amount_columns(table: Table, rows: list[Row]) -> list[str]:
    """The columns to add up when the question names none: the default one, else a ledger's money in and money out,
    those with an amount on these rows (deposits are all credits)."""
    if label := _default_column(table):
        return [label]
    sides = [label for label in table.labels if table.kinds.get(label) == "figure" and _IN_OR_OUT.search(label) and not _running(table, label)]
    return [label for label in sides if any(_number(row.value(label)) for row in rows)]


def _running(table: Table, label: str) -> str:
    """"down" when the column is a running balance (each row's is the row above's plus or minus the row's own amount),
    "up" when it is one listed newest first, "" when it isn't one. Only a column headed as a balance is looked at."""
    if not re.search(r"\bbal(?:ance)?s?\b|\brunning\b|\bcumulative\b", label, re.I):
        return ""
    if label not in table.running:
        table.running[label] = _runs(table, label)
    return table.running[label]


def _runs(table: Table, label: str) -> str:
    body = [row for row in table.body if _number(row.value(label)) is not None]
    others = [other for other in table.labels if other != label and table.kinds.get(other) == "figure" and not _ID_LABEL.search(other)]
    near = others[-8:]
    figures = [(_number(row.value(label)), {other: _number(row.value(other)) or Decimal(0) for other in others}) for row in body]
    terms = [((a, sign),) for a in others for sign in (1, -1)] + [((a, 1), (b, -1)) for a in near for b in near if a != b]
    for order, way in ((figures, "down"), (figures[::-1], "up")):
        steps = [(after - before, own) for (before, _own), (after, own) in zip(order, order[1:])]
        allowed = len(steps) // 10
        for term in terms:
            off = moved = 0
            for step, own in steps:
                added = sum((sign * own[other] for other, sign in term), Decimal(0))
                moved += added != 0
                off += abs(step - added) > Decimal("0.015")
                if off > allowed:
                    break
            if steps and off <= allowed and moved > off and 2 * moved >= len(steps):
                return way
    if re.search(r"\brunning\b|\bcumulative\b", label, re.I):
        return "down"
    # Dated lines of money in and money out beside a balance are a ledger, though a line of it doesn't add up as read.
    sides = [other for other in others if _IN_OR_OUT.search(other)]
    return "down" if len(sides) >= 2 and any(kind == "date" for kind in table.kinds.values()) else ""


# Working it out --------------------------------------------------------------------------------


def _worked(
    table: Table, op: str, figures: list[str], columns: dict[str, set[str]], rows: list[Row], totals: list[Row], reading: str,
    left_out: list[Row] = [],  # noqa: B006 - never changed
) -> Answer | None:
    body = [row for row in rows if not row.total]
    where = _where(table)
    if op == "count":
        if not body:
            return None
        lines = [f"- Count{where}: {len(body)} row{'s' if len(body) != 1 else ''}{reading}."]
        lines += _listed(body, [label for label in columns if label in table.labels])
        return Answer(4 + bool(columns), WORKED_HEAD, lines)
    if op in {"first", "last"}:
        if not body:
            return None
        dated = [label for label in columns if table.kinds.get(label) == "date"] or [
            label for label in table.labels if table.kinds.get(label) == "date"
        ]
        # Among the rows with a date: an undated one ("Opening balance") is neither the first nor the last.
        order = [row for row in body if table.date(dated[0], row.value(dated[0]))] if dated else []
        order = sorted(order, key=lambda row: _date_key(table.date(dated[0], row.value(dated[0])))) if order else body
        row = order[0] if op == "first" else order[-1]
        shown = [label for label in columns] or figures
        lines = [f"- The {op} row{where}{reading}" + (f", by {dated[0]}" if dated else "") + ":"]
        lines += _listed([row], shown, full=True)
        return Answer(4 + bool(columns), WORKED_HEAD, lines)
    if not figures:
        return None
    if len(figures) > 1:
        # A customer or account number is not a figure to add up or rank ("customer" names "Cust #" too).
        figures = [label for label in figures if not _ID_LABEL.search(label)] or figures
    if op in {"sum", "average"} and len(body) == 1:
        # "How much is encumbered on 160-5190": one row's cells, not a total of them (the row is listed whole).
        return None
    lines: list[str] = []
    points: list[tuple[str, str]] = []
    mixed = False
    for label in figures[:3]:
        values = [(row, _number(row.value(label))) for row in body]
        values = [(row, value) for row, value in values if value is not None]
        if not values:
            continue
        if op == "sum" and _rates([row.value(label) for row, _value in values]):
            lines.append(f'- "{label}"{where} is a percent of something else on each row, so its rows are not added up{reading}: '
                         + "; ".join(f"{_short(row)}: {row.value(label)}" for row, _value in values[:MAX_LISTED]))
            continue
        if op in {"sum", "average"} and (way := _running(table, label)):
            last = values[-1 if way == "down" else 0][0]
            lines.append(f'- "{label}"{where} is a running balance, so its rows are not {"added up" if op == "sum" else "averaged"}{reading}. The latest one: {_short(last)} — {last.value(label)}')
            points.append((f"{label}, the latest", last.value(label)))
            continue
        parts = _by_currency(table, label, values)
        if len(parts) > 1:
            mixed = True
            lines.append(f'- "{label}" is in more than one currency ({", ".join(name for name, _values in parts)}), so each is taken on its own:')
        for currency, held in parts:
            samples = [row.value(label) for row, _value in held]
            of = f'"{label}" in {currency}' if currency else f'"{label}"'
            if op in {"sum", "average"}:
                total = sum((value for _row, value in held), Decimal(0))
                result = total / len(held) if op == "average" else total
                what = "Average" if op == "average" else "Total"
                shown_as = _averaged(result, samples) if op == "average" else samples
                lines.append(f'- {what} of {of}{where} over {len(held)} row{"s" if len(held) != 1 else ""}{reading}: {_format(result, shown_as)}')
                points.append((f"{what} of {label}" + (f" in {currency}" if currency else ""), _format(result, shown_as)))
                shown = "; ".join(f"{_short(row)}: {row.value(label)}" for row, _value in held[:MAX_LISTED])
                lines.append(f"  rows: {shown}" + (f"; …{len(held) - MAX_LISTED} more" if len(held) > MAX_LISTED else ""))
            else:
                ranked = sorted(held, key=lambda item: item[1], reverse=op == "max")
                what = "Largest" if op == "max" else "Smallest"
                lines.append(f'- {what} {of}{where}{reading}: {_short(ranked[0][0])} — {ranked[0][0].value(label)}')
                # Its whole row, as the table has it: the row may be in a part of the file not shown.
                lines.append(f"  row: {ranked[0][0].line}")
                points.append((f"{what} {label}" + (f" in {currency}" if currency else "") + f": {_short(ranked[0][0])}", ranked[0][0].value(label)))
                if len(ranked) > 1:
                    lines.append("  next: " + "; ".join(f"{_short(row)}: {row.value(label)}" for row, _value in ranked[1:4]))
        if op in {"sum", "average"}:
            more = [value for row in left_out if (value := _number(row.value(label))) is not None]
            if op == "sum" and more and len(parts) == 1:
                every = sum((value for _row, value in values), Decimal(0)) + sum(more, Decimal(0))
                lines.append(f"  with the {len(more)} hidden row{'s' if len(more) != 1 else ''} too: {_format(every, [row.value(label) for row in [*body, *left_out]])}")
            if op == "sum" and len(parts) == 1 and table.maybe_total and len(body) > 1 and body[-1].name == table.maybe_total and len(body) == len(table.body):
                lines.append(f'  the last row, "{table.maybe_total}", is exactly what the rows above it add up to: if it is a total, this counts them twice')
                points = []
            # The printed line with the same figure first: it is this total's own.
            for row in sorted((row for row in totals if row.value(label)), key=lambda row: _number(row.value(label)) != total)[:2]:
                lines.append(f'  the table\'s own "{row.name}" row says {label}: {row.value(label)}')
    if not lines:
        return None
    if op == "sum" and not points and all("are not added up" in line for line in lines):
        return Answer(4 + len(figures), FOUND_HEAD, lines)
    if len(figures) > 1 and op == "sum" and len(body) and not mixed and not any(_rates([row.value(label) for row in body]) for label in figures) and (_all_ranged(figures, columns) or _one_heading(figures, columns)):
        grand = sum((_number(row.value(label)) or Decimal(0) for row in body for label in figures), Decimal(0))
        samples = [row.value(label) for row in body for label in figures if row.value(label)]
        every = f"{figures[0]} {'and' if len(figures) == 2 else 'through'} {figures[-1]}"
        lines.append(f'- All of {every} together: {_format(grand, samples)}')
        points.append((f"All of {every} together", _format(grand, samples)))
    if op in {"max", "min"} and len(points) > 1 and columns and not mixed:
        # "Who earned the most overtime pay": the column the question names most nearly, not every one it touches.
        most = max(len(columns.get(label, ())) for label in figures[: len(points)])
        points = [point for point, label in zip(points, figures) if len(columns.get(label, ())) == most][:1]
    return Answer(4 + len(figures), WORKED_HEAD, lines, points, exact=op in {"max", "min"} and len(points) == 1)


# The sign or code an amount is written with, and the sign that stands for a code.
# "HK$" and "R$" are read whole: their "$" is no US dollar.
_SIGN = when_used(r"(?:US|CA?|MX|AU?|NZ|HK|SG?|NT|R)\$|[$€£¥₹₩₪₺₱₫฿₦₽]|zł|Kč|\bkr\b|(?<![A-Za-z])(?:Rs(?![A-Za-z])\.?|RM(?![A-Za-z])|R(?=[ \u00a0]?\d))|\b(?:" + tables.CURRENCY_CODES + "|" + MORE_CODES + r")\b")
_SIGNS = {"USD": "$", "US$": "$", "EUR": "€", "GBP": "£", "JPY": "¥", "CA$": "CAD", "C$": "CAD", "MX$": "MXN", "A$": "AUD", "AU$": "AUD", "NZ$": "NZD",
          **SIGNS_OF, "JP¥": "¥", "RM": "MYR", "R": "ZAR", "Rs.": "Rs"}
_CURRENCY_HEADING = when_used(r"(?:\w+\s+)?(?:currency|curr|cur|ccy)\.?(?:\s+code)?", re.I)
# A column that says it is in one currency, whatever the row's own is: "Amount (USD)", "Base amount", "Home equivalent".
_ONE_CURRENCY = when_used(r"[$€£¥]|\b(?:" + tables.CURRENCY_CODES + r"|base|home|reporting|functional|converted|equiv(?:alent)?|rate)\b", re.I)


def _sign_of(cell: str) -> str:
    """The currency sign or code a cell is written with, or "". "R" and "RM" count only when there is no other."""
    found = _SIGN.findall(tables.without_formula(cell))
    return next((sign for sign in found if sign not in ("R", "RM")), found[0] if found else "")


def _signs_in(cells: list[str]) -> set[str]:
    """The currency signs written in some cells, a code as its sign where it has one ("USD" is "$")."""
    return {_SIGNS.get(sign, sign) for cell in cells if (sign := _sign_of(cell))}


def _currency_column(table: Table) -> str:
    """The column that says which currency each row is in, or ""."""
    return next((label for label in table.labels if table.kinds.get(label) == "text" and _CURRENCY_HEADING.fullmatch(label.strip())), "")


def _currency_of(row: Row, label: str, column: str) -> str:
    """The currency of a cell: the sign or code it is written with, else what the row's Currency column (``column``)
    says; "" when neither says."""
    sign = _sign_of(row.value(label))
    code = row.value(column).strip() if column else ""
    code = code if _SIGN.fullmatch(code) else ""
    # A row that says another currency is believed over a bare "R".
    if sign and not (sign in ("R", "RM") and code and code != sign):
        return _SIGNS.get(sign, sign)
    if _ONE_CURRENCY.search(label) and not sign:
        return ""
    return _SIGNS.get(code, code)


def _by_currency(table: Table, label: str, values: list[tuple[Row, Decimal]]) -> list[tuple[str, list[tuple[Row, Decimal]]]]:
    """The cells of a column by currency, for one in more than one: euros and yen don't add up. One part, with no
    name, when they are all in one currency or don't say."""
    parts: dict[str, list[tuple[Row, Decimal]]] = {}
    column = _currency_column(table)
    for row, value in values:
        parts.setdefault(_currency_of(row, label, column), []).append((row, value))
    if len(set(parts) - {""}) < 2:
        return [("", values)]
    return [(name or "no currency shown", held) for name, held in parts.items()]


def _rates(cells: list[str]) -> bool:
    """The cells are percents of different things ("Margin": 25%, 50%), which don't add up; shares of one whole (all of
    them 100%) do."""
    shown = [cell for cell in cells if cell]
    if len(shown) < 2 or not all("%" in tables.without_formula(cell) for cell in shown):
        return False
    return abs(sum((_number(cell) or Decimal(0) for cell in shown), Decimal(0)) - 100) > Decimal("0.5")


def _one_heading(figures: list[str], columns: dict[str, set[str]]) -> bool:
    """The figures are one heading's months or quarters ("Budget Aug", "Budget Sep" for "the total budget"), which add
    up to what is asked."""
    named = columns.get(figures[0])
    rests = [set(_label_words(label)) - (named or set()) for label in figures]
    return bool(named) and all(columns.get(label) == named for label in figures) and all(
        rest and all(word in _MONTHS or re.fullmatch(r"q[1-4]|(?:fy)?\d{2,4}", word) for word in rest) for rest in rests
    ) and len({frozenset(rest) for rest in rests}) == len(rests)


def _averaged(result: Decimal, samples: list[str]) -> list[str]:
    """An average written with the column's decimals, two when it isn't whole and the column has fewer (11.25 days,
    not "11"), as ``table_query`` shows one."""
    if result == result.to_integral_value():
        return samples
    percent = bool(samples) and all("%" in sample for sample in samples)
    return [*samples, "0.00%" if percent else "0.00"]


def _all_ranged(figures: list[str], columns: dict[str, set[str]]) -> bool:
    """The figures came from a range of columns ("Jul-26 through Sep-26"): some were named by no word."""
    return any(label in columns and not columns[label] for label in figures)


def _per_group(table: Table, asked: Question, figures: list[str], rows: list[Row], op: str, reading: str) -> Answer | None:
    """A total (or average, or count) for each value of the column the question groups by ("by category")."""
    label = next((label for label in table.labels if table.kinds.get(label) == "text" and _matches(asked.group.rstrip("s"), _label_words(label))), "")
    if not label or (op != "count" and not figures):
        return None
    return _per_name(table, label, figures, rows, op, reading)


def _grouped(label: str, rows: list[Row]) -> dict[str, list[Row]]:
    """The rows by their value in column ``label``; a blank one is the value above it (a category written once)."""
    groups: dict[str, list[Row]] = {}
    current = ""
    for row in rows:
        if row.total:
            continue
        current = row.value(label) or current
        if current:
            groups.setdefault(current, []).append(row)
    return groups


def _added(table: Table, figure: str, groups: dict[str, list[Row]]) -> dict[str, list[tuple[str, Decimal, int, list[str]]]]:
    """A column's total for each group of rows, one for each currency when the column is in more than one:
    (currency, total, how many cells, the cells)."""
    values = [(row, value) for members in groups.values() for row in members if (value := _number(row.value(figure))) is not None]
    parts = _by_currency(table, figure, values)
    held = {id(row): (currency, value) for currency, rows in parts for row, value in rows}
    out: dict[str, list[tuple[str, Decimal, int, list[str]]]] = {}
    for name, members in groups.items():
        out[name] = []
        for currency, _rows in parts:
            mine = [row for row in members if held.get(id(row), ("\0",))[0] == currency]
            if mine:
                out[name].append((currency, sum((held[id(row)][1] for row in mine), Decimal(0)), len(mine), [row.value(figure) for row in mine]))
    return out


def _per_name(table: Table, label: str, figures: list[str], rows: list[Row], op: str, reading: str) -> Answer | None:
    """A total, average or count for each name in column ``label``."""
    if op == "sum":
        figures = [figure for figure in figures if not _rates([row.value(figure) for row in rows])]
        if not figures:
            return None
    groups = _grouped(label, rows)
    # "Per vendor" over one row per vendor is not a grouping: the question wants the rows themselves.
    if len(groups) < 2 or all(len(members) == 1 for members in groups.values()):
        return None
    lines = []
    added = {} if op == "count" else {figure: _added(table, figure, groups) for figure in figures[:2]}
    for name, members in groups.items():
        if op == "count":
            lines.append(f"- {name}: {len(members)} row{'s' if len(members) != 1 else ''}")
            continue
        parts = []
        for figure in figures[:2]:
            for currency, total, count, samples in added[figure][name]:
                result = total / count if op == "average" else total
                of = f"{figure} in {currency}" if currency else figure
                parts.append(f"{of} {_format(result, _averaged(result, samples) if op == 'average' else samples)}")
        lines.append(f"- {name} ({len(members)} rows): " + "; ".join(parts))
    what = {"sum": "Total", "average": "Average", "count": "Count"}[op]
    return Answer(5, WORKED_HEAD, [f"{what} for each {label}{_where(table)}{reading}:"] + lines)


# A column whose cells say nothing added up: a rate, a price, a number of days late.
_NOT_ADDED = when_used(r"%|\b(?:rate|price|percent|pct|days?|age|terms?|margin|average|avg)\b", re.I)


def _by_name(
    table: Table, asked: Question, figures: list[str], rows: list[Row], op: str, conditions: list[Condition], reading: str
) -> Answer | None:
    """"Which vendor do we owe the most?", or "which vendors do we owe over $5,000?", on a list with several rows for a
    vendor: each one's rows are added up first. None when each name has one row, or one row is asked for ("which
    vendor sent the largest invoice")."""
    label = _name_asked(table, asked)
    if not label or _ONE_RECORD.search(asked.text):
        return None
    counted = _MOST_ROWS.search(asked.text) if op in {"max", "min"} else None
    if counted and any(_matches(counted.group(1).lower(), _label_words(figure)) for figure in figures if table.kinds.get(figure) == "figure"):
        counted = None  # "the most payments" beside a Payments column is an amount
    limit = next((condition for condition in conditions if condition.kind == "number"), None)
    if limit is not None:
        if op in {"max", "min"} or _NOT_ADDED.search(limit.column) or _running(table, limit.column):
            return None
        # The limit is on what a name's rows add up to, so it picks no rows here; the others do.
        rest = [condition for condition in conditions if condition is not limit]
        base, _left, unseen = _in_sight(table, [row for row in table.body if all(_meets(row, condition, table) for condition in rest)])
        figure, rows = limit.column, base
        reading = _reading(rest, {}, None, "", [], [], {}) + unseen
    elif not counted:
        figure = next((name for name in figures if not _ID_LABEL.search(name)), "")
        if not figure or _NOT_ADDED.search(figure) or _running(table, figure) or any("%" in row.value(figure) for row in rows):
            return None
    groups = _grouped(label, rows)
    if len(groups) < 2 or all(len(members) == 1 for members in groups.values()):
        return None
    where = _where(table)

    def of(count: int) -> str:
        return f" over {count} row{'s' if count != 1 else ''}"

    if counted:
        order = sorted(groups.items(), key=lambda item: len(item[1]), reverse=op == "max")
        top = [name for name, members in order if len(members) == len(order[0][1])]
        said = "Most" if op == "max" else "Fewest"
        lines = [f"- {said} rows for a {label}{where}{reading}: {' and '.join(top)} — {len(order[0][1])}"]
        lines.append("  next: " + "; ".join(f"{name}: {len(members)}" for name, members in order[len(top) : len(top) + 3])) if len(order) > len(top) else None
        return Answer(6, WORKED_HEAD, lines, [(f"{said} rows: {name}", name) for name in top])
    sums: dict[str, list[tuple[str, Decimal, str, int]]] = {}
    for name, totals_of in _added(table, figure, groups).items():
        for currency, total, count, samples in totals_of:
            sums.setdefault(currency, []).append((name, total, _format(total, samples), count))
    if limit is not None:
        kept = [(name, shown, count) for held in sums.values() for name, total, shown, count in held if _limited(total, limit)]
        head = f"{len(kept)} of the {len(groups)} names under {label} have {figure} {limit.phrase} added up over their rows{where}{reading}:"
        lines = [head] + [f"- {name}: {shown}{of(count)}" for name, shown, count in kept[:MAX_LISTED]]
        return Answer(6, WORKED_HEAD, lines, [(name, shown) for name, shown, _count in kept[:MAX_LISTED]])
    lines, points = [], []
    what = "Largest" if op == "max" else "Smallest"
    for currency, held in sums.items():
        order = sorted(held, key=lambda item: item[1], reverse=op == "max")
        name, _total, shown, count = order[0]
        amount = f'"{figure}" in {currency}' if currency else f'"{figure}"'
        lines.append(f"- {what} total of {amount} for a {label}{where}{reading}: {name} — {shown}{of(count)}")
        points.append((f"{what} total {figure}" + (f" in {currency}" if currency else "") + f": {name}", shown))
        if len(order) > 1:
            lines.append("  next: " + "; ".join(f"{other}: {amount}" for other, _sum, amount, _count in order[1:4]))
    return Answer(6, WORKED_HEAD, lines, points, exact=len(points) == 1)


def _name_asked(table: Table, asked: Question) -> str:
    """The column of names a "which vendor" or "who" question is about, or ""."""
    names = [label for label in table.labels if table.kinds.get(label) == "text"]
    which = _WHICH.search(asked.text)
    word = _words(which.group(1))[0] if which and _words(which.group(1)) else ""
    if word:
        label = next((label for label in names if _matches(word, _label_words(label))), "")
        if label or word not in _PARTY:
            return label
    elif not _WHO.search(asked.text):
        return ""
    return next((label for label in names if _PARTY & set(_label_words(label))), "")


def _limited(number: Decimal, limit: Condition) -> bool:
    target = limit.value
    return {">": number > target, ">=": number >= target, "<": number < target, "<=": number <= target, "=": number == target}[limit.op]


def _difference(
    table: Table, asked: Question, columns: dict[str, set[str]], figures: list[str], chosen: list[Row], rows: list[Row], words: list[str],
    *, change: bool = False,
) -> Answer | None:
    """One column minus another on the same rows, or one row minus another in the same column, in the order
    the question names them; a ``change`` ("from FY2024 to FY2025") is the one named second less the first ("2025
    over 2024": the first less the second), with the change as a percent of the first. None for a change when
    the question doesn't tell which comes first: both figures are then shown as they are."""
    lower = asked.text.lower()

    if any(len(set(_by_signs(table, row, figures[:2]))) > 1 for row in chosen[:MAX_ROWS]) and len(figures) >= 2:
        return None  # dollars less euros

    def spot(words_: set[str]) -> int:
        # A year in a heading ("2025", "FY2024") is looked for whole: "FY2024" is not found at "FY2025".
        places = [lower.find(word if _numeric(word) else word[:5]) for word in words_]
        return min((place for place in places if place >= 0), default=10_000)

    def ordered(one: str | Row, other: str | Row, own) -> tuple | None:
        # Each by the words only it has: "FY2024 Total" and "FY2025 Total" are told apart by their years.
        at = {id(one): spot(own(one) - own(other) or own(one)), id(other): spot(own(other) - own(one) or own(other))}
        first, second = sorted([one, other], key=lambda item: at[id(item)])
        if not change:
            return first, second
        if at[id(first)] == at[id(second)]:
            # Neither named in the question ("year over year"): the headings say which is earlier.
            names = {id(item): item if isinstance(item, str) else item.name for item in (one, other)}
            later = [item for item in (one, other) if _LATER.search(names[id(item)]) and not _EARLIER.search(names[id(item)])]
            earlier = [item for item in (one, other) if _EARLIER.search(names[id(item)]) and not _LATER.search(names[id(item)])]
            if len(later) == 1 and len(earlier) == 1 and later[0] is not earlier[0]:
                return later[0], earlier[0]
            return None
        if _LATER_FIRST.search(lower[at[id(first)]: at[id(second)]]):
            return first, second
        return second, first

    if len(figures) >= 2 and 0 < len(chosen) <= MAX_ROWS:
        pair = ordered(figures[0], figures[1], lambda label: columns.get(label, set()))
        if pair is None:
            return None
        a, b = pair
        lines = []
        points: list[tuple[str, str]] = []
        for row in chosen:
            x, y = _number(row.value(a)), _number(row.value(b))
            if x is None or y is None:
                continue
            samples = [row.value(a), row.value(b)]
            line = f"- {_short(row)}: {a} {row.value(a)} − {b} {row.value(b)} = {_format(x - y, samples)}"
            lines.append(line + (_percent_of(x - y, y) if change else ""))
            title = _title(row, table)
            points += [(f"{title}: {b}", row.value(b)), (f"{title}: {a}", row.value(a)),
                       (f"{title}: {'change' if change else 'difference'}", _format(x - y, samples))]
        if lines:
            return Answer(5, WORKED_HEAD, lines, points, exact=True)
    figure = (figures or [_default_column(table)])[0] if (figures or _default_column(table)) else ""
    if not figure:
        return None
    scored = [(_row_score(row, words, asked.text), row) for row in rows if not row.total]
    picked = []
    for word in words:
        hits = [row for (_score, hit_words), row in scored if word in hit_words and row not in picked]
        if len(hits) == 1:
            picked.append(hits[0])
    if len(picked) != 2:
        return None
    pair = ordered(picked[0], picked[1], lambda row: _cell_words(row.name))
    if pair is None:
        return None
    first, second = pair
    x, y = _number(first.value(figure)), _number(second.value(figure))
    if x is None or y is None or len({sign for row in pair for sign in _by_signs(table, row, [figure])}) > 1:
        return None
    samples = [first.value(figure), second.value(figure)]
    line = f"- {figure}: {_short(first)} {first.value(figure)} − {_short(second)} {second.value(figure)} = {_format(x - y, samples)}"
    points = [(f"{figure}: {_short(second)}", second.value(figure)), (f"{figure}: {_short(first)}", first.value(figure)),
              (f"{figure}: {'change' if change else 'difference'}", _format(x - y, samples))]
    return Answer(5, WORKED_HEAD, [line + (_percent_of(x - y, y) if change else "")], points, exact=True)


def _by_signs(table: Table, row: Row, labels: list[str]) -> list[str]:
    column = _currency_column(table)
    return [sign for label in labels if (sign := _currency_of(row, label, column))]


def _percent_of(change: Decimal, base: Decimal) -> str:
    """A change as a percent of what it changed from: " (+2.5%)", or "" from zero."""
    if not base:
        return ""
    percent = change / abs(base) * 100
    return f" ({'+' if percent > 0 else ''}{percent:.1f}%)"


def _points(table: Table, chosen: list[Row], columns: dict[str, set[str]], budget, question: str) -> list[tuple[str, str]]:
    """What the question asks of the rows it picked: each column it names on each row (its figures, and any of its
    words the question doesn't already give, "Account" for "what is account code 160-5190"), or, for many rows
    picked by a limit ("over 500,000"), each row with the figure the limit is on."""
    asked = list(dict.fromkeys([*(budget or ()), *(label for label in columns if label in table.labels)]))
    said = set(_words(question)) | set(date_keys(question))

    def wanted(row: Row, label: str) -> bool:
        value = row.value(label)
        return bool(value) and (table.kinds.get(label) == "figure" or not _cell_words(value) <= said)

    if asked and len(chosen) <= MAX_ROWS:
        points = []
        for row in chosen:
            named = [label for label, value in row.cells if value and value != tables.BLANK and table.kinds.get(label) != "figure"]
            words = [label for label in named if not any(ch.isdigit() for ch in row.value(label))]
            if not any(_cell_words(row.value(label)) & said for label in words):
                # Picked out by a number alone ("account code 160-5190", "employee 1651"): what the row is, its
                # department and name, is part of the answer.
                asked = list(dict.fromkeys(words[:3] + asked))
            points += [(f"{_title(row, table)}: {label}", row.value(label)) for label in asked[:8] if wanted(row, label)]
        return points
    figure = next((label for label in asked if table.kinds.get(label) == "figure"), "")
    return [(_title(row, table), row.value(figure) if figure else "") for row in chosen[:MAX_LISTED]]


def _title(row: Row, table: Table) -> str:
    """A row as a person names it: its words, not its figures or dates ("Mountain · Iris sensor", "Water Utility ·
    Vehicle maintenance · 180-5160")."""
    names = [value for label, value in row.cells if value and value != tables.BLANK and table.kinds.get(label) not in {"figure", "date"}]
    names = [value for value in names if _number(value) is None and cell_date(value) is None][:3]
    return " · ".join(names) or _short(row)


def _found(
    table: Table, chosen: list[Row], columns: dict[str, set[str]], scores: dict, figures: list[str], reading: str, budget,
    question: str = "", *, asked_amount: bool = False,
) -> Answer:
    shown = [label for label in columns]
    if asked_amount and not any(table.kinds.get(label) == "figure" for label in shown):
        columns = {**columns, **{label: set() for label in _amount_columns(table, chosen)}}
        shown = list(columns)
    if len(chosen) > MAX_ROWS and not any(table.kinds.get(label) == "figure" for label in shown):
        # Too many rows to show each whole: its amount goes beside its name.
        shown += _amount_columns(table, chosen) or [label for label in table.labels if table.kinds.get(label) == "figure"][:3]
    if budget:
        shown = list(dict.fromkeys([*budget, *shown, *[label for label in table.labels if "variance" in label.lower()]]))
    lines = []
    if len(chosen) > 1:
        # A count keeps a small model from adding the row next to them ("Priya has three tasks").
        lines.append(f"{len(chosen)} of the table's {len(table.rows)} rows match{reading}:")
    elif reading:
        lines.append(f"Matching{reading}:")
    lines += _listed(chosen, shown, full=len(chosen) <= MAX_ROWS)
    top = max((scores[id(row)][0] for row in chosen), default=0)
    return Answer(top + (1 if columns else 0) + (1 if reading else 0), FOUND_HEAD, lines, _points(table, chosen, columns, budget, question))


def _column_view(table: Table, figures: list[str], asked: Question) -> Answer | None:
    """A named column for every row, those with a figure first, then the rows with none."""
    lines = []
    for label in figures[:2]:
        values = [(row, row.value(label)) for row in table.rows]
        filled = [(row, value) for row, value in values if (_number(value) or 0) != 0]
        empty = [row for row, value in values if (_number(value) or 0) == 0]
        shown = "; ".join(f"{_short(row)}: {_with_ref(row, label)}" for row, value in filled[:40])
        line = f'- "{label}" for every row{_where(table)}: {shown or "none"}.'
        if empty:
            names = ", ".join(_short(row) for row in empty[:12]) + (" …" if len(empty) > 12 else "")
            line += f" Zero or blank: {names}."
        lines.append(line)
    return Answer(0.5 + len(figures), FOUND_HEAD, lines) if lines else None


def _listed(rows: list[Row], shown: list[str], *, full: bool = True) -> list[str]:
    lines = []
    for row in rows[:MAX_LISTED]:
        picked = [row.cell(label) for label in shown if row.value(label)]
        where = f"{row.page} · " if row.page and full else ""
        head = f"- {where}{_short(row)}" + (f" → {' | '.join(picked)}" if picked else "")
        if full and not (picked and len(row.cells) <= len(picked) + 1) and len(rows) <= MAX_ROWS:
            head += f"\n  row: {row.line}"
        lines.append(head)
    if len(rows) > MAX_LISTED:
        lines.append(f"- …and {len(rows) - MAX_LISTED} more")
    return lines


def _reading(conditions: list[Condition], by_column: dict[str, list[str]], budget, way: str, named: list[Row], words: list[str], scores) -> str:
    """How the question limited the rows, for the model (and the person) to check: ", where Payment Date is in 2027"."""
    parts = []
    for condition in conditions:
        parts.append(f"{condition.column} {condition.phrase}")
    for label, found in by_column.items():
        parts.append(f'{label} says "{" ".join(found)}"')
    if budget:
        parts.append(f"{budget[0]} {'over' if way == '>' else 'under'} {budget[1]}")
    if named:
        hit = list(dict.fromkeys(word for row in named for word in scores[id(row)][1]))
        if hit:
            parts.append("the row names " + ", ".join(hit))
    return f", where {' and '.join(parts)}" if parts else ""


def _where(table: Table) -> str:
    return f" ({table.where})" if table.where else ""


def _short(row: Row) -> str:
    return f"{row.group} > {row.name}" if row.group else row.name


def _with_ref(row: Row, label: str) -> str:
    index = next((i for i, (name, _value) in enumerate(row.cells) if name == label), None)
    ref = row.refs[index] if index is not None and index < len(row.refs) else ""
    value = row.value(label)
    return f"{value} ({ref})" if ref else value


def _row_score(row: Row, words: list[str], question: str) -> tuple[float, list[str]]:
    """How many of the question's words name this row (its text cells, a code or number in its first cell, an
    account code, its group, a date in it), and which."""
    own: set[str] = set()
    for index, (_label, value) in enumerate(row.cells):
        if value == tables.BLANK:
            continue
        if not _is_value(value) or re.fullmatch(r"\d{1,6}", value) and (index == 0 or len(value) >= 3):
            own.update(_words(value))
        own.update(date_keys(value))
    own.update(_words(row.group))
    own.update(_words(row.carried[1]))
    score = 0.0
    hits = []
    for word in words:
        if word in own or (
            len(word) >= 4 and word.isalpha() and any(len(mine) >= 4 and mine.isalpha() and (mine.startswith(word) or word.startswith(mine)) for mine in own)
        ):
            score += 2 if _numeric(word) or "/" in word else 1
            hits.append(word)
    if row.total and score and not re.search(r"\btotal", question, re.I):
        score -= 0.5
    return score, hits


# Words, figures and dates ------------------------------------------------------------------------


def _label_words(label: str) -> list[str]:
    words = [word for word in _words(label) if word not in _STOP or word in {"over", "under"}]
    return list(dict.fromkeys(words + date_keys(label)))


def _cell_words(value: str) -> set[str]:
    return set(_words(value)) | set(date_keys(value))


def _words(text: str) -> list[str]:
    out = []
    for word in _TOKEN.findall((text or "").lower().replace("'s", "").replace("’s", "")):
        word = _SAME.get(word, word)
        if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        if len(word) == 1 and not word.isdigit() and word not in "#%":
            continue
        out.append(word)
    return out


def date_keys(text: str) -> list[str]:
    """Month/day keys for the dates written in ``text``: 10/14, "October 14", "Oct 3-4", 2026-10-14."""
    keys: list[str] = []
    for match in _DATE.finditer(text or ""):
        month, day = int(match.group(1)), int(match.group(2))
        if 1 <= month <= 12 and 1 <= day <= 31:
            keys.append(f"{month}/{day}")
    for match in _ISO.finditer(text or ""):
        keys.append(f"{int(match.group(2))}/{int(match.group(3))}")
    for match in _MONTH_DAY.finditer(text or ""):
        month = _MONTHS[plain_letters(match.group(1))]
        first, last = int(match.group(2)), int(match.group(3) or match.group(2))
        if 1 <= first <= last <= 31 and last - first <= 7:
            keys += [f"{month}/{day}" for day in range(first, last + 1)]
    for match in _DAY_MONTH.finditer(text or ""):
        keys.append(f"{_MONTHS[plain_letters(match.group(2))]}/{int(match.group(1))}")
    return keys


def _matches(word: str, words: list[str]) -> bool:
    """A heading word in the question: the same word, or one a short form of the other ("Amort." and
    "amortization"), or an acronym of the question's words ("NBV" for net book value)."""
    if word in words:
        return True
    if _SHORT.get(word) in words or any(_SHORT.get(other) == word for other in words):
        return True
    # The same word in another form ("earned" for "Earnings").
    if len(word) >= 5 and word.isalpha() and any(len(other) >= 5 and _stem(other) == _stem(word) for other in words):
        return True
    if len(word) >= 3 and not _numeric(word):
        if any(len(other) >= 3 and not _numeric(other) and (other.startswith(word) or word.startswith(other)) for other in words):
            return True
        if 2 <= len(word) <= 4 and word.isalpha():
            initials = "".join(other[0] for other in words if other[:1].isalpha())
            return word in initials
    return False


def _day_buckets(text: str) -> set[str]:
    """The aging buckets a heading or question names, written one way: "31-60", "90+" ("90+", "91+", "over 90 days",
    "more than 90 days", "> 90")."""
    found = {f"{int(a)}-{int(b)}" for a, b in re.findall(r"\b(\d{1,3})\s*[-–]\s*(\d{1,3})\b(?!\s*[-/]\d)", text)}
    for number in re.findall(r"\b(\d{1,3})\s*\+", text):
        found.add(f"{int(number) - (int(number) % 10 == 1)}+")
    for number in re.findall(r"(?:\b(?:over|more than|older than|past|beyond)|>)\s*(\d{1,3})\s*days?\b", text, re.I):
        found.add(f"{int(number)}+")
    over = re.search(r"\bover\s*(\d{1,3})\b", text, re.I)
    if over and re.search(r"\bover\s*\d{1,3}\s*$", text.strip(), re.I):
        # Worked out first: Python 3.11 refuses a backslash inside an f-string's braces.
        found.add(f"{int(over.group(1))}+")
    return found


def _stem(word: str) -> str:
    return re.sub(r"(?:ings?|ed|es|s)$", "", word)


_ID_LABEL = when_used(r"#|\b(?:id|no\.?|number|code|acct|account)\s*$", re.I)

# Headings of a column that names its rows by a number (a department, an account, a store), rather than counting.
_CODE_HEADING = when_used(
    r"\b(dept|department|div|division|code|id|no|nbr|num|number|entity|co|company|acct|account|gl|cost cent(er|re)|"
    r"cc|store|branch|location|loc|site|region|units?|bu|class|fund|project|job|vendor|customer|emp|employee|check|"
    r"cheque|po|ref|invoice)\b\.?|#",
    re.I,
)
# Headings that say outright they hold codes, whatever else they say ("Cost center", "Budget code", "Sales region").
_CODE_PHRASE = when_used(
    r"\b(cost cent(er|re)s?|codes?|id|ids|region|regions|business units?|dept|department|division|entity|gl|"
    r"(acct|account)\s*(no|nbr|num|number|#))\b|#",
    re.I,
)
# Headings of a quantity, however they start ("Employee count", "Customer balance", "No. of invoices"): figures.
_QUANTITY_HEADING = when_used(
    r"\b(count|counts|balance|total|amount|amt|cost|costs|sales|qty|quantity|units|hours|hrs|days|price|rate|revenue|"
    r"spend|budget|actual|value|paid|due|owed|headcount|fte|items|invoices|orders|salary|salaries|wages?|pay|gross|"
    r"fees?|rent|bonus|bonuses|expenses?|charges?|deposits?|income|payments?|cash|profit|margin|tax)\b"
    r"|\b(no|number)\.?\s+of\b",
    re.I,
)
# Headings of an identifier, unique on each row: an invoice, vendor or check number, a GL account.
_ID_HEADING = when_used(r"\b(no|nbr|num|number|id|code|acct|account|ref)\b\.?|#", re.I)


def codes(label: str, cells: list[str]) -> bool:
    """A figure column that is really a list of codes: headed like one, every cell a whole number as written
    (no separators, decimals or signs), and few of them repeated over the rows (210, 320, 410), or each an
    identifier ("Invoice No", "Vendor ID", "GL Account", "Check #"), or written with a leading zero ("00417").
    A heading's last word says what it holds: "Budget code" and "Sales region" are codes, "Dept Budget",
    "Region Revenue" and "Employee Salary" amounts."""
    if not _CODE_HEADING.search(label):
        return False
    quantity = [match.end() for match in _QUANTITY_HEADING.finditer(label)]
    if quantity and max((match.end() for match in _CODE_PHRASE.finditer(label)), default=-1) < max(quantity):
        return False
    written = [cell.strip() for cell in cells if cell and cell != tables.BLANK]
    if not written or not all(re.fullmatch(r"\d{1,10}", cell) for cell in written):
        return False
    if _ID_HEADING.search(label) or any(len(cell) > 1 and cell.startswith("0") for cell in written):
        return True
    return len(set(written)) <= max(40, len(written) // 3) and (len(written) < 4 or len(set(written)) < len(written))


# Short forms in headings that aren't the start of the word they stand for ("Hours OT" for overtime hours).
_SHORT = {"ot": "overtime", "dt": "doubletime", "pto": "leave", "qty": "quantity", "amt": "amount", "acct": "account", "dept": "department"}


def _numeric(word: str) -> bool:
    return any(ch.isdigit() for ch in word)


def _number(value: str) -> Decimal | None:
    """The figure in a cell ("(87,550)", "$(1,250.00)", "1,250.00-", "4.1%", "1,800 (=SUM(C2:C3))"), or None for a date,
    a code like "8-5" or "V-302", or text."""
    text = (value or "").strip()
    if text in _DASHES:
        # The accounting format's zero.
        return Decimal(0)
    if not text or cell_date(text) is not None:
        return None
    match = _LEADING_FIGURE.match(text)
    if not match:
        return None
    rest = text[match.end():].strip()
    if after := _CURRENCY_AFTER.match(rest):
        rest = rest[after.end():].strip()
    # SAP and Oracle reports print a negative with its minus last ("1,234.56-").
    minus_last = rest[:1] in {"-", "−"} and not (match.group(1) or match.group(3))
    if minus_last:
        rest = rest[1:].strip()
    # A ledger marks a credit "1,250.00 CR" and a debit "1,250.00 DR".
    marked = _CREDIT_DEBIT.fullmatch(rest)
    if marked:
        rest = ""
    if rest not in {"", "%", ")", "%)"} and not rest.startswith("(="):
        return None
    figure = match.group(4)
    figure = figure.replace(".", "").replace(",", ".") if _EUROPEAN.fullmatch(figure) else figure.replace(",", "")
    figure = re.sub(r"[ \u00a0\u202f]", "", figure)
    try:
        number = Decimal(figure)
    except InvalidOperation:
        return None
    credit = bool(marked) and marked.group(1).upper() == "CR"
    return -number if match.group(1) or match.group(3) or minus_last or credit else number


def _format(number: Decimal, samples: list[str]) -> str:
    """``number`` written the way the column writes its figures: "$" when they have one, their decimals, "%"."""
    places = max((_places(sample) for sample in samples), default=0)
    signs = _signs_in(samples)
    sign = signs.pop() if len(signs) == 1 else ""
    percent = bool(samples) and all("%" in sample for sample in samples)
    # Half up, as a spreadsheet rounds (1.505 is 1.51), not Python's half to even.
    text = f"{abs(Decimal(number)).quantize(Decimal(1).scaleb(-min(places, 4)), ROUND_HALF_UP):,f}"
    text = f"{sign}{' ' if len(sign) > 1 else ''}{text}"
    text = f"{text}%" if percent else text
    return f"-{text}" if number < 0 else text


def _places(sample: str) -> int:
    """The decimals a cell writes: 2 for "1,250.00", "447,15" and "1.234,56"."""
    figure = _LEADING_FIGURE.match(sample)
    if figure and _EUROPEAN.fullmatch(figure.group(4)):
        return len(figure.group(4).rsplit(",", 1)[1]) if "," in figure.group(4) else 0
    m = re.search(r"\.(\d+)", figure.group(4) if figure else sample)  # the point of "Rs." is no decimal point
    return len(m.group(1)) if m else 0


def cell_date(value: str, *, day_first: bool = False) -> When | None:
    """The date a cell holds ("01/15/2026", "Mon 09/28", "10/14", "2026-10-14", "Oct 14, 2026", "03.10.2026", with
    a time after it or not), or None. ``day_first``: its column writes 31/10/2026, so 03/11/2026 is 3 November."""
    text = (value or "").strip()
    if not text or len(text) > 40:
        return None
    for pattern in (_ISO, _DATE, _DOTTED, _MONTH_DAY, _DAY_MONTH):
        match = pattern.search(text)
        if not match:
            continue
        after = text[match.end():]
        if (time := _TIME.match(after)) and not after[time.end():].strip():
            after = ""
        rest = (text[: match.start()] + after).strip()
        if rest and not _WEEKDAY.match(rest):
            return None
        if pattern is _ISO:
            year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
        elif pattern is _DATE:
            month, day = int(match.group(1)), int(match.group(2))
            if day_first:
                month, day = day, month
            year = _year(match.group(3))
        elif pattern is _DOTTED:
            day, month, year = int(match.group(1)), int(match.group(2)), _year(match.group(3))
        elif pattern is _MONTH_DAY:
            if match.group(3):
                return None
            month, day, year = _MONTHS[plain_letters(match.group(1))], int(match.group(2)), _year(match.group(4))
        else:
            day, month, year = int(match.group(1)), _MONTHS[plain_letters(match.group(2))], _year(match.group(3))
        if 1 <= month <= 12 and 1 <= day <= _DAYS[month - 1]:
            return (year, month, day)
        return None
    return None


def _year(text: str | None) -> int | None:
    if not text:
        return None
    year = int(text)
    # Two digits: 00-69 are this century and 70-99 the last ("6/1/98" is 1998), as Python's %y reads them.
    return year + (2000 if year < 70 else 1900) if year < 100 else year


def _span(text: str) -> tuple[When, When] | None:
    """The first and last day a date in a question covers: "2027" is the year, "October" the month,
    "October 5" or "10/5" the day."""
    text = text.strip().rstrip(".,")
    if re.fullmatch(r"(?:19|20)\d{2}", text):
        year = int(text)
        return (year, 1, 1), (year, 12, 31)
    month_only = re.fullmatch(rf"({_MONTH_NAMES})\.?(?:\s+(\d{{4}}))?", text, re.I)
    if month_only:
        month, year = _MONTHS[plain_letters(month_only.group(1))], _year(month_only.group(2))
        return (year, month, 1), (year, month, _DAYS[month - 1])
    when = cell_date(text)
    return (when, when) if when else None


def _before_or_on(a: When, b: When) -> bool:
    """``a`` is on or before ``b``. A date without a year is compared by month and day only."""
    if a[0] is None or b[0] is None:
        return (a[1], a[2]) <= (b[1], b[2])
    return a <= b


def _date_key(when: When | None) -> tuple:
    if when is None:
        return (9999, 12, 31)
    return (when[0] or 0, when[1], when[2])
