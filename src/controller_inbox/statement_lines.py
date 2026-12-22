"""The lines of a vendor's statement, read from its text: which invoices it says are open, and for how much.

A reading is kept only when its lines add up to a total the statement itself prints; otherwise it says why not and
nothing is compared. Statements print running balances, aging buckets, payments and amounts already paid beside what
is open, so each way of reading the figures (each column, charges less credits, the aging buckets together) is added
up, and the one that comes to the printed total is the open amount.

Works on the stored text line by line, with no model and nothing guessed: two readings that both add up are no reading."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from decimal import ROUND_HALF_UP, Decimal

from controller_inbox import memo, tables
from controller_inbox.extract import reads_day_first
from controller_inbox.patterns import when_used
from controller_inbox.store import invoice_key
from controller_inbox.table_lookup import _number, cell_date

UNREAD, FORWARD, NO_TOTAL = "unread", "forward", "no_total"

# Past these it is no statement of open invoices (a ledger, an export), and reading on would only take time.
_MOST_ROWS, _MOST_HEADS, _MOST_TABLES, _LONGEST_LINE = 5_000, 60, 60, 4_000
_CENT = Decimal("0.01")

_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]{0,6}"
_DATE = when_used(
    rf"\b\d{{4}}-\d\d-\d\d\b|\b\d{{1,2}}/\d{{1,2}}(?:/\d{{2,4}})?\b|\b\d{{1,2}}\.\d{{1,2}}\.\d{{4}}\b"
    rf"|\b{_MONTH}\.?\s\d{{1,2}}(?:,?\s\d{{4}})?\b|\b\d{{1,2}}[\s-]{_MONTH}[\s,-]{{1,3}}\d{{2,4}}\b",
    re.I,
)
# A figure with its cents, as a statement prints one: "1,204.80", "$2,310.00", "(300.00)", "812.00-", "1.250,00 €".
_MONEY = when_used(
    r"(?<![\w.,/#-])-?[€$£]?\s?\d{1,3}(?:\.\d{3})+,\d\d(?!\d)"
    r"|(?<![\w.,/#-])[(]?-?[$€£]?\s?-?(?:\d{1,3}(?:,\d{3})+|\d+)\.\d\d(?!\d|[.,]\d)[)]?-?"
    r"|(?<![\w.,/#-])[(]?-?[$€£]?\.\d\d(?![\d.,])[)]?"
    r"|(?<![\w.,/#-])-?[€$£]?\s?\d{1,3}(?:\.\d{3})*,\d\d(?!\d)"
    r"|(?<![\w.,/#-])[(]?-?[$€£]\s?\d{1,3}(?:,?\d{3})*(?![\d,]|\.\d)[)]?"
)
# "1041.1" and "1041.2" are two invoices. With two digits after the point it can't be told from an amount: no number.
_PART = r"(?:\.(?:\d|\d{3})(?![\w.,]))?+(?![.,]\d)"
_CODE = rf"[A-Z]{{0,5}}[-\s]{{0,2}}\d[\w/-]{{0,40}}+{_PART}"
_SAID = when_used(rf"\binv(?:oice)?\b\.?\s?(?:no\.?|number|num|#)?\s?[:#]?\s?({_CODE})", re.I)
_BARE = when_used(rf"(?<![\w.-])((?:[A-Z]{{1,5}}-?\s?\d[\w-]*+|\d{{4}}-\d{{3,}}+|\d{{4,}}+[\w-]*+){_PART})", re.I)
_PO = when_used(r"\b(?:p\.?o\.?|purchase order|job|acct|account|check|ck|chk|card)\b\.?\s?(?:no\.?|number|#)?\s?[\w-]{0,30}\d[\w-]{0,30}", re.I)
# The headings a number stands under, best first. One in words ("Description: Contract 71120") counts only with letters.
_NUMBER_HEADS = (
    when_used(r"\b(?:inv|invoices?|bill)\b", re.I), when_used(r"\b(?:doc|document)\b|^(?:number|num|no\.?|#)$", re.I),
    when_used(r"\b(?:ref|reference|trans|transaction|ticket|activity|description)\b", re.I),
)
_TOTAL_ROW = when_used(r"\b(?:sub-?)?totals?\b(?!\s+(?:wine|quality))|\b(?:balance|amount)\s+due\b|\bpay\s+this\b", re.I)
_AGES = when_used(r"\bcurrent\b|\b\d+\s*-\s*\d+(?:\s*days?)?\b|\b(?:over|under)\s*\d+|\b\d+\s*(?:\+\s*)?days?\b|\b\d+\+", re.I)
_FORWARD = when_used(r"\b(?:balance\s+(?:brought\s+)?forward|(?:previous|prior|opening|beginning)\s+balance|brought\s+forward)\b", re.I)
_PAYMENT = when_used(r"\b(?:pmts?|payments?|py|paid|receipt|unapplied|ach|check|chk|ck)\b", re.I)
_CREDIT = when_used(r"\b(?:credits?(?:\s+memo)?|cm|cr|returns?|refund)\b", re.I)
_CHARGE = when_used(r"\b(?:finance|service|late|interest)\s+(?:charges?|fees?)\b|\binterest\b", re.I)
# Where a row's words are of something else: "Due on receipt" is its terms, "1200 CR 214" where the job is.
_ELSEWHERE = when_used(r"\b(?:terms?|job|project|site|location|address|ship(?:ped)?|customer|store|branch|p\.?\s?o)\b", re.I)
_TYPE_HEAD = when_used(r"\btype$", re.I)
_AN_INVOICE = when_used(r"(?:inv|invoice|bill)s?\.?", re.I)
_REFERENCE = when_used(r"\b(?:ref|reference|trans|transaction|ticket)\b", re.I)
_SERVICE_CHARGE = when_used(r"\bservice\s+(?:charges?|fees?)\b", re.I)
# The headings of a day that isn't the invoice's own.
_OTHER_DAY = when_used(r"\b(?:due|terms?|paid|pay|payment|ship\w*|service|disc\w*|age)\b", re.I)
_DUE_WORDS = when_used(r"\b(?:(?:total|balance|amount)\s+(?:now\s+)?(?:due|outstanding|open|owed|owing|balance|amount\s+due)|please\s+pay|pay\s+this|total\s+(?:open|outstanding|balance)|outstanding|account\s+shows|total)\b", re.I)
_OPEN_HEAD = when_used(r"\b(?:open|balance|remaining|outstanding|unpaid|due|owing)\b", re.I)
_AMOUNT_HEAD = when_used(r"\b(?:amounts?|amt|total|original|orig|gross|billed|charges?|debits?|net)\b", re.I)
_AWAY_HEAD = when_used(r"\b(?:credits?|payments?|paid|pmts?|discounts?|disc|retainage|retention|applied|enclosed)\b", re.I)
# "Less discount if paid by 01/10 104.18", "Net 5,104.69": what it would come to, not what is due.
_IF_PAID = when_used(r"\bdiscount\b|\bif\s+paid\b|^\W*net\b", re.I)
_DAYS_LATE = when_used(r"\bdays?\s+(?:past|late|old|open|over)|\bage\b|^days?$", re.I)


@dataclass
class Line:
    number: str  # as the statement writes it; "" for a payment, a credit without one, or a charge
    kind: str  # "invoice", "credit", "payment" or "charge"
    amount: Decimal
    date: tuple | None = None
    # What the statement also prints as its amount (billed 64,000.00 beside the 57,600.00 open).
    figures: tuple[Decimal, ...] = ()
    words: str = ""


@dataclass
class Statement:
    lines: list[Line] = field(default_factory=list)
    total: Decimal | None = None
    why: str = ""  # why nothing was read: UNREAD, FORWARD, NO_TOTAL
    forward: Decimal | None = None
    named: frozenset[str] = frozenset()  # every invoice it names (``key_of``), also one it shows as paid

    @property
    def invoices(self) -> list[Line]:
        return [line for line in self.lines if line.kind == "invoice"]


@dataclass
class _Row:
    table: int
    number: str
    kind: str
    cells: list[tuple[str, Decimal]]
    date: tuple | None
    words: str

    @property
    def key(self) -> str:
        return key_of(self.number)


def key_of(number: str) -> str:
    """An invoice number as it is compared: "INV #10231", "10231" and Sage's "0010231-IN" are one."""
    plain = re.sub(r"(?i)^inv(?:oice)?[\s#.:-]*(?=\d)", "", (number or "").strip())
    plain = re.sub(r"(?i)(?<=\d)-(?:in|inv)$", "", plain)
    return invoice_key(plain) or ""


def _money(text: str) -> list[Decimal]:
    found = []
    for match in _MONEY.finditer(text):
        value = _number(match.group(0).strip().replace("- ", "-"))
        if value is not None:
            found.append(value)
    return [value.quantize(_CENT, ROUND_HALF_UP) for value in found]


def money_in(text: str) -> set[Decimal]:
    """Every figure with its cents that a text prints."""
    return {abs(value) for value in _money(text)}


def _headed(parts: list[str]) -> bool:
    return not any(": " in part for part in parts) and bool(_DATE.search(parts[0]) or _MONEY.search(" ".join(parts)))


def _headings(raw: str) -> list[str] | None:
    """The headings of a line that is a table's heading row, taken for a row of the lines above it ("Customer: Invoice |
    Ridgeline Builders Inc: Date | Due | Balance")."""
    values = [part.partition(": ")[2] or part for part in (part.strip() for part in raw.split(" | "))]
    if len(values) < 3 or re.match(r"[A-Z]{1,3}\d+(?: \(.+?\))?: ", raw) or any(re.search(r"\d", value) for value in values):
        return None
    named = any(head.search(value) for head in _NUMBER_HEADS[:2] for value in values)
    return values if named and any(_OPEN_HEAD.search(value) or _AMOUNT_HEAD.search(value) for value in values) else None


def _cells(raw: str) -> tuple[list[tuple[str, str]], bool]:
    """(heading, value) for each cell of a line, and whether it is a workbook's. A heading keeps its last words: a scan's
    can carry the whole page's top."""
    parts = [part.strip() for part in raw.split(" | ")]
    out, workbook = [], False
    for part in parts:
        label, sep, value = part.partition(": ")
        if ref := re.match(r"^[A-Z]{1,3}\d+(?: \((.+)\))?$", label):
            workbook, label = True, ref.group(1) or ""
        if not sep or len(parts) == 1 or _MONEY.search(label) and not value:
            # The first row of a page's table taken for its headings: "Date 12/01/2026 | Invoice MW-5200 | Open Balance 100.00".
            joined = re.match(r"^([A-Za-z][A-Za-z #./-]*?)\s+(\S*\d.*)$", part) if len(parts) > 2 else None
            if len(parts) > 2 and not joined and not re.search(r"\d", part) and _headed(parts):
                continue  # a heading of that row with nothing under it
            label, value = joined.groups() if joined else ("", part)
        label = re.sub(r"\s*\(\d+\)$", "", label)
        for pattern in (_DATE, _MONEY):
            label = pattern.sub("", label)
        label = " ".join(re.sub(r"\b[A-Z]{1,5}-\d+\b", "", label).split()[-3:])
        value = value.strip()
        if value and value != tables.BLANK:
            out.append((label, value))
    return out, workbook


def _amounts(cells: list[tuple[str, str]], workbook: bool) -> list[tuple[str, Decimal]]:
    out = []
    for label, value in cells:
        if found := _money(value):
            out += [(label, amount) for amount in found]
        elif (workbook or "," in value) and label and not _DAYS_LATE.search(label) and not re.search(r"(?i)\b(?:p\.?o|job|no|number|date|#)\b", label) and (
            _OPEN_HEAD.search(label) or _AMOUNT_HEAD.search(label) or _AWAY_HEAD.search(label) or _AGES.search(label)
        ):
            # A workbook writes 4,120 for 4,120.00: a whole number is an amount only under a heading for one.
            if (amount := _number(value)) is not None:
                out.append((label, amount.quantize(_CENT, ROUND_HALF_UP)))
    return out


def _code_in(text: str) -> str:
    text = _PO.sub(" ", _DATE.sub(" ", _MONEY.sub(" ", text)))
    match = _BARE.search(text)
    return match.group(1).strip() if match else ""


def _type_of(cells: list[tuple[str, str]]) -> str:
    """What a row says it is under "Type"."""
    return next((value.strip() for label, value in cells if _TYPE_HEAD.search(label)), "")


def _said_kind(cells: list[tuple[str, str]], number: str, bare: str) -> str:
    """The words that can say whether a row is a payment, a credit or a charge: its type, or else all of them but what
    stands under a heading of something else."""
    typed = _type_of(cells)
    if typed and any(words.search(typed) for words in (_AN_INVOICE, _PAYMENT, _CREDIT, _CHARGE)):
        return typed
    if not number:
        return bare
    return _MONEY.sub(" ", _DATE.sub(" ", " ".join(value for label, value in cells if not _ELSEWHERE.search(label))))


def _own_day(days: list[tuple[str, list[tuple]]]) -> tuple | None:
    """The invoice's own date, of the dates on its row with their headings: not its due date, whichever is first."""
    own = sorted((one for one in days if not _OTHER_DAY.search(one[0])), key=lambda one: not re.search(r"(?i)\binv", one[0]))
    # Two in one cell, or on a line with no headings: an invoice is dated before it is due.
    found = own[0][1] if own else max((dates for _label, dates in days), key=len, default=[])
    if not own and len(found) < 2:
        return None
    return min(found) if all(day[0] for day in found) else found[0]


def _paid_off(rows: list[_Row], brought: Decimal) -> list[_Row] | None:
    """The rows without the payments that come to exactly what was brought forward; None when none do."""
    left, paying = brought, []
    for n, row in enumerate(rows):
        if row.kind not in ("payment", "credit") or row.number:
            continue
        paid = [abs(amount) for label, amount in row.cells if amount and _AWAY_HEAD.search(label)] or [abs(amount) for _label, amount in row.cells if amount]
        left -= paid[0] if paid else 0
        paying.append(n)
        if left <= 0:
            break
    return [row for n, row in enumerate(rows) if n not in paying] if left == 0 else None


def _number_of(cells: list[tuple[str, str]], line: str) -> str:
    said = _SAID.search(_DATE.sub(" ", " | ".join(value for _label, value in cells)))
    if said:
        # "INV-3288" is the whole number; "INV #10231" and "Invoice 7001" only name it.
        whole = re.match(r"(?i)inv-?\d[\w-]*(?:\.\d+)?", said.group(0))
        return whole.group(0) if whole else said.group(1).strip()
    ranked, typed = [], _AN_INVOICE.fullmatch(_type_of(cells))
    for label, value in cells:
        rank = next((n for n, head in enumerate(_NUMBER_HEADS, start=1) if head.search(label)), 0)
        if not rank or re.search(r"(?i)\bp\.?o\.?$", label) or cell_date(value) is not None or _MONEY.fullmatch(value):
            continue
        value = _DATE.sub(" ", value)  # "12/02 301882 01" under "Date Invoice"
        bare = re.fullmatch(rf"({_CODE}(?: \d{{1,4}})?)", value.strip(), re.I)
        code = bare.group(1) if bare and rank < 3 else _code_in(value)
        if rank == 3 and code.isdigit() and not (typed and _REFERENCE.search(label) and code == value.strip()):
            continue  # "Contract 71120": a number in words isn't an invoice's. "Invoice | 88121" under Type and Reference is.
        if code:
            ranked.append((rank, code))
    if ranked:
        return min(ranked, key=lambda item: item[0])[1]
    labelled = any(label for label, _value in cells)
    return "" if labelled else _code_in(line)


_read = memo.LRU(1000)  # more than are open: each is checked again when mail comes, and with fewer kept none was still here


def read(text: str) -> Statement:
    """What the statement ``text`` says is open, or why it can't be told."""
    return _read.get_or(text or "", lambda: _read_text(text or ""))


def _read_text(text: str) -> Statement:
    day_first = reads_day_first(text)
    named: set[str] = set()
    rows: list[_Row] = []
    outside: list[tuple[Decimal, bool]] = []  # figures printed outside the lines, and whether they are said to be due
    forward, forwards = Decimal(0), 0
    table, pending = 0, ""
    heads: list[str] = []
    misplaced = False  # the headings were taken for a row, so the rows after them are under the wrong ones
    for raw in text.splitlines():
        raw = " ".join(raw.split())
        if len(raw) > _LONGEST_LINE:
            continue  # no line of a statement: were it one, the rest wouldn't come to the total
        if raw == "[table]" or raw.startswith("[sheet"):
            table, pending, heads = table + 1, "", []
            continue
        if not raw or raw.startswith("["):
            continue
        if any(re.fullmatch(r"(?i)[a-z]{0,5}-?\d+-", part.rpartition(": ")[2].strip()) for part in raw.split(" | ")):
            return Statement(why=UNREAD)  # a number broken over two lines ("155012-", "0001"): not told apart from another
        if found := _headings(raw):
            heads, misplaced = found, ": " in raw
            continue
        if heads and raw.count(" | ") == len(heads) - 1 and (": " not in raw or misplaced):
            raw = " | ".join(f"{head}: {part.strip().partition(': ')[2] or part.strip()}" for head, part in zip(heads, raw.split(" | ")))
        cells, workbook = _cells(raw)
        amounts = _amounts(cells, workbook)
        words = raw if " | " not in raw else " ".join(part.partition(": ")[2] or part for part in raw.split(" | ") if not part.endswith(f": {tables.BLANK}"))
        if not amounts:
            if _SAID.search(words):
                pending = words
            continue
        if len(cells) == 1 and _IF_PAID.search(words):
            continue
        if _FORWARD.search(raw):
            forward, forwards = forward + amounts[-1][1], forwards + 1
            continue
        if any(re.search(r"(?i)\bstatus\b", label) and re.fullmatch(r"(?i)paid(?: in full)?|closed", value) for label, value in cells):
            named.add(key_of(_number_of(cells, raw)))
            continue
        days = [(label, found) for label, value in cells
                if (found := [day for match in _DATE.finditer(value) if (day := cell_date(match.group(0).rstrip(","), day_first=day_first))])]
        dates = [day for _label, found in days for day in found]
        bare = _MONEY.sub(" ", _DATE.sub(" ", words))
        number = "" if _TOTAL_ROW.search(bare) else _number_of(cells, raw)
        told = _said_kind(cells, number, bare)
        away = bool(_PAYMENT.search(told)) and not _SAID.search(words) and not re.search(r"(?i)\bpay(?:ment)?\s+app", bare)
        if _TOTAL_ROW.search(bare) and _SAID.search(words) and dates:
            return Statement(why=UNREAD)  # a line that is both an invoice and a total
        if (not dates and not number) or _TOTAL_ROW.search(bare) or not (dates or _number_label(cells)):
            for label, amount in amounts:
                outside.append((amount, not re.search(r"(?i)\bsub-?\s?total", bare) and bool(_DUE_WORDS.search(f"{label} {bare}"))))
            continue
        if not number and pending and not away and not _CHARGE.search(told):
            number = _number_of([("", pending)], pending)
        pending = ""
        credit = bool(_CREDIT.search(told)) or bool(re.match(r"(?i)(?:cm|cr)[-\s]?\d", number)) or bool(re.search(r"(?i)\d-?cm$", number))
        # "Service charge - elevator" on a numbered invoice is what it is for.
        numbered = bool(number) and any(_NUMBER_HEADS[0].search(label) and number in value for label, value in cells)
        charge = _CHARGE.search(_SERVICE_CHARGE.sub(" ", told) if numbered else told)
        kind = "charge" if charge else "credit" if credit else "payment" if away else "invoice"
        rows.append(_Row(table, number, kind, amounts, _own_day(days), bare.strip()))
    if forward:
        # Paid off on the statement itself, it is owed no more: the lines alone then have to come to what is due.
        rest = _paid_off(rows, forward) if forwards == 1 else None
        if rest is None:
            return Statement(why=FORWARD, forward=forward)
        rows = rest
    tables_read = sorted({row.table for row in rows})
    if not 0 < len(rows) <= _MOST_ROWS or len({label for row in rows for label, _amount in row.cells}) > _MOST_HEADS:
        return Statement(why=UNREAD)
    found = _reading(rows, outside, need_due=bool(forward))
    if found is None:
        # The same lines printed twice (a second reading of one table): one table alone, when the others add nothing to it.
        for n in tables_read if len(tables_read) <= _MOST_TABLES else ():
            mine, rest = [row for row in rows if row.table == n], [row for row in rows if row.table != n]
            keys, figures = {row.key for row in mine}, {amount for row in mine for _label, amount in row.cells}
            if rest and all(row.key in keys if row.key else {a for _l, a in row.cells} <= figures for row in rest):
                if found := _reading(mine, outside, need_due=True):
                    break
    if found is None:
        return Statement(why=UNREAD if outside else NO_TOTAL)
    found.named = frozenset(named | {row.key for row in rows if row.kind == "invoice"} | {key_of(line.number) for line in found.invoices}) - {""}
    return found


_NOT_AN_INVOICES = when_used(r"(?:cm|cr|ck|chk|pmt|py)[-\s]?\d|.*\d-?cm$", re.I)


def _number_label(cells: list[tuple[str, str]]) -> bool:
    return any(head.search(label) for head in _NUMBER_HEADS for label, _value in cells) or bool(_SAID.search(" ".join(value for _label, value in cells)))


def _reading(rows: list[_Row], outside: list[tuple[Decimal, bool]], *, need_due: bool) -> Statement | None:
    if any(row.kind == "invoice" and not row.number for row in rows):
        return None  # a line it can't name: the comparison would leave it out
    due = {abs(amount) for amount, said in outside if said}
    printed = due | ({abs(amount) for amount, _said in outside} if len(rows) > 1 and not need_due else set())
    heads = list(dict.fromkeys(label for row in rows for label, _amount in row.cells))
    ways: list[tuple[int, list[Decimal]]] = []

    def column(row: _Row, label: str) -> Decimal:
        return next((amount for name, amount in reversed(row.cells) if name == label), Decimal(0))

    ages = [label for label in heads if _AGES.search(label) and not _AMOUNT_HEAD.search(label)]
    for label in heads:
        if label and label not in ages and not _AWAY_HEAD.search(label):
            rank = 3 if _OPEN_HEAD.search(label) else 1
            if rank == 3 or all(any(name == label for name, _amount in row.cells) for row in rows):  # no line left out
                ways.append((rank, [column(row, label) for row in rows]))
    if ages:
        ways.append((3, [sum((column(row, label) for label in ages), Decimal(0)) for row in rows]))
    adds = [label for label in heads if label and label not in ages and not _OPEN_HEAD.search(label) and not _AWAY_HEAD.search(label)]
    takes = [label for label in heads if re.search(r"(?i)\b(?:credits?|payments?|pmts?)\b", label)]
    if adds and takes:
        ways.append((2, [sum((column(row, a) for a in adds), Decimal(0)) - sum((abs(column(row, t)) for t in takes), Decimal(0)) for row in rows]))
    if "" in heads or any(len([1 for name, _a in row.cells if name == label]) > 1 for row in rows for label in heads):
        # Headings run together, or none: by where the figure stands in its line.
        ways += [(3, [row.cells[-1][1] for row in rows]), (1, [row.cells[0][1] for row in rows])]
    has_open = any(rank == 3 for rank, _values in ways)
    held: list[tuple[int, dict, list[Decimal], Decimal]] = []
    for rank, values in ways:
        for signed in (values, [-abs(v) if row.kind in {"payment", "credit"} else v for row, v in zip(rows, values)]):
            total = sum(signed, Decimal(0))
            if total <= 0 or total not in printed or (total not in due and any(amount > total for amount in due)) or (rank < 3 and has_open and total not in due):
                continue
            result = {(row.key or row.words, n if not row.key else 0): Decimal(0) for n, row in enumerate(rows)}
            for n, (row, value) in enumerate(zip(rows, signed)):
                result[(row.key or row.words, n if not row.key else 0)] += value
            result = {name: value for name, value in result.items() if value}
            if all(result != other[1] for other in held):
                held.append((rank, result, signed, total))
    if not held:
        return None
    best = max(rank for rank, *_rest in held)
    top = [item for item in held if item[0] == best]
    if len(top) != 1:
        return None  # two ways to read it both add up: not told apart
    _rank, _result, values, total = top[0]
    # A payment or credit takes off what is owed. A numbered line that adds to it is an invoice, whatever it is for
    # ("Check valves 4 in", "Return air grilles").
    rows = [replace(row, kind="invoice") if row.kind in ("payment", "credit") and value > 0 and row.number and not _NOT_AN_INVOICES.match(row.number) else row
            for row, value in zip(rows, values)]
    owed: dict[str, Line] = {}
    out: list[Line] = []
    running = Decimal(0)
    for row, value in zip(rows, values):
        running += value
        if row.kind != "invoice":
            continue
        figures = _billed(row, value, running)
        if row.key in owed:  # its lines by job, or by shipment
            owed[row.key].amount += value
            owed[row.key].figures += figures
        else:
            owed[row.key] = Line(row.number, "invoice" if value >= 0 else "credit", value, row.date, figures, row.words)
            out.append(owed[row.key])
    for row, value in zip(rows, values):
        # A payment or credit against an invoice on the statement comes off that invoice.
        if row.kind != "invoice" and row.key and row.key in owed:
            owed[row.key].amount += value
        elif row.kind != "invoice":
            out.append(Line(row.number, row.kind, value, row.date, (), row.words))
    out = [line for line in out if line.amount]
    if not any(line.kind == "invoice" for line in out):
        return None
    return Statement(out, total)


def _billed(row: _Row, value: Decimal, running: Decimal) -> tuple[Decimal, ...]:
    """The figures a line prints as the invoice's own amount beside ``value``, what is open of it: not its running
    balance (``running``), what was paid or held back, or a contract's price."""
    return tuple(
        amount for label, amount in row.cells
        if amount == value
        or (_AMOUNT_HEAD.search(label) and not _AWAY_HEAD.search(label) and not _OPEN_HEAD.search(label))
        # With no heading, or a page's figures run together under the number's.
        or ((not label or _NUMBER_HEADS[0].search(label)) and amount > value and amount != running)
    )
