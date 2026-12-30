"""Several invoices written out in one email, or on one page, each under its own heading:

    Invoice 3301                 Invoice No. 3301. Total due $4,480.00. Due by 09/30/2026.
    Amount due: $4,480.00        Invoice No. 3309. Total due $2,275.00. Due by 10/15/2026.
    Due date: 09/30/2026

Read as one text, only one of them was found: one's number stood beside another's sum, and a bill was missing. ``told_apart``
gives each its own sum and day, and gives none unless it is sure of all of them: no two sums under one heading, nothing said to
be paid, replaced or an earlier one, and no other sum beside them that they don't come to. ``named`` says which invoices have
a sum of their own, sure or not, so the page can say there are several where they can't be listed one by one.

Invoices named in one sentence are read by ``invoices.said_apart``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from functools import lru_cache

from controller_inbox import cancelled
from controller_inbox.extract import extract_fields, in_english
from controller_inbox.models import ExtractedFields
from controller_inbox.money import parse_amount
from controller_inbox.patterns import when_used
from controller_inbox.store import invoice_key

MOST = 12_000  # characters read: invoices written out one by one stand well before that
MOST_BLOCKS = 20

# "Invoice 3301", "2) Invoice no. 3301:", "INV-3301", at the start of a line or of a sentence, and "Invoice number" with 3301 alone on
# the line under it, as a page's cells come. "Bill 9/30" is a day.
_HEADING = when_used(
    r"(?:^|(?<=[.!?;][ ]))[ \t]{0,20}(?:\#{1,6}[ \t]{1,5})?(?:(?:[-*\u2022\u2013]|\(?\d{1,2}[.)])[ \t]{1,5})?(?:(?:our|your|the|tax|sales)[ \t]{1,5}){0,2}"
    r"(?:(?:invoice|inv|bill)\b\.?[ \t]{0,5}(?:(?:number|num|no|nr)\b\.?(?P<under>[ \t:]{0,6}\n(?=[ \t]{0,20}\S{1,40}[ \t]{0,20}$))?|#)?[ \t:#]{0,20}(?=[A-Z0-9/-]{0,24}\d)(?!\d{1,2}[/-]\d{1,2}(?![\d/-])|\d{1,4}[/-]\d{1,2}[/-]\d{1,4}(?!\d)|\d{1,3}(?:,\d{3})|\d{1,9}\.\d\d(?!\d))"
    r"(?P<number>[A-Z0-9]{1,16}(?:[/-][A-Z0-9]{1,16}){0,5})|(?P<alone>INV[-_]?\d{2,12}(?:-\d{1,10}){0,3}))(?![\w/-])(?![ \t]{0,3}(?:of[ \t]{0,3}\d|days?\b|pages?\b))",
    re.IGNORECASE | re.MULTILINE,
)
# "Must be received by October 1", "please have these paid", "we take credit cards", "if you have already paid, thank you": said of any bill.
_OF_ANY_BILL = when_used(
    r"\b(?:to|must|should|can|may|get|have\s+(?:it|this|these|them|both|all))\s+(?:be\s+)?(?:paid|received|settled)\b|\bcredit\s+(?:cards?|terms|department|dept|control)\b|\bnot\s+(?:yet\s+)?(?:been\s+)?(?:paid|received|settled)\b|"
    r"\b(?:if|unless|once|when)\b[^.\n]{0,60}\b(?:paid|received|settled|disput\w*|sent|error)\b|\b(?:once|when|until)\s+we\s+have\s+your\b|\b(?:ignore|disregard)\s+(?:(?:this|it)\b(?!\s+(?:invoice|bill|one)\b)|(?:the|our)\s+(?:\w+\s+)?(?:reminder|notice|message|e-?mail|letter)\b)|\b(?:goods|services|work)\s+received\b",
    re.IGNORECASE,
)
# What makes it unsure that each of them is still to pay, or is one of its own.
_UNSURE = when_used(
    r"\b(?:paid|payments?\s+received|received|credit\w*|refund\w*|void\w*|replac\w*|supersed\w*|instead|cancel\w*|correct(?:ed|s|ion)|duplicate|revised|applied|settled|cleared|on\s+hold|(?:do\s+not|don['\u2019]t)\s+pay|not\s+due|disput\w*|"
    r"taken\s+care|got\s+your|statement(?!\s+of\s+work)|quot(?:e|ation)|estimate|pro[\s-]?forma|includ(?:es|ed|ing)\s+(?:in\s+)?(?:invoice|inv)|consolidat\w*|covers|history|ageing|aging|open\s+items|"
    r"(?:previous|prior|earlier|past|older|other|last\s+(?:month|year|quarter)['\u2019]?s?)\s+(?:open\s+|unpaid\s+)?(?:invoices?|bills?|balance|charges)|balance\s+(?:brought\s+)?forward|for\s+(?:your\s+)?(?:records?|reference|information|files?))\b",
    re.IGNORECASE,
)
# One of them is meant and not the other, the money is on its way already, or nobody is asked for it.
_NOT_ALL_TO_PAY = when_used(
    r"\b(?:(?:pay|only|just)\s+(?:only|pay|the\s+(?:first|second|last)|for\s+the)|the\s+(?:first|second|last|other)\s+(?:one|(?:invoice|bill)(?!\s+of\b))|test\s+(?:invoice|bill)|zeroed|"
    r"(?:have|got)\s+your\s+(?:check|cheque|payment)|(?:thank\s+you|thanks)\s+for\s+(?:your|the)\s+(?:payment|check|cheque)|no\s+(?:payment|action)\s+(?:is\s+)?(?:needed|required|due|necessary)|"
    r"will\s+be\s+(?:automatically\s+)?(?:charged\s+to|(?:drafted|debited|taken|withdrawn|deducted|collected)\s+(?:from|automatically))|we(?:\s+will|\s+shall|['\u2019]ll|\s+are\s+going\s+to)\s+(?:pay|charge\s+your|debit)|"
    r"(?:check|cheque|payment)\b[^.\n]{0,60}\b(?:went|goes|going)\s+out|went\s+to\s+your\s+bank)\b",
    re.IGNORECASE,
)
_IGNORE = when_used(r"\b(?:ignore|disregard|by\s+mistake|in\s+error)\b", re.IGNORECASE)

# "Earlier invoices:", "For reference, previous bills:" over a list of them. Not "previous unpaid invoices:".
EARLIER = when_used(r"\b(?:earlier|previous|prior|past)[ \t]{1,5}(?:invoices|bills)[ \t]{0,5}:", re.IGNORECASE)
_OF_THEM_ALL = when_used(r"\b(?:both|all|these|they)\b[^.\n]{0,40}\b(?:due|payable|paid)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Block:
    number: str
    amount: float
    due: str
    fields: ExtractedFields
    text: str


# A table of them: "Invoice | Date | Amount | Due" and a row for each, its cells apart by a tab, a bar or some spaces.
_CELLS_APART = when_used(r"[ ]?\t[ \t]*|[ \t]*\|[ \t]*|[ ]{2,}")
_INVOICE_COLUMN = when_used(r"(?:invoice|inv)\b\.?\s*(?:number|num|no|nr|#)?\.?", re.IGNORECASE)
_SUM_COLUMN = when_used(r"(?:invoice\s+|open\s+)?(?:amount|balance|total|sum)(?:\s+(?:due|open|owed|owing|to\s+pay))?", re.IGNORECASE)
# What is left of each, beside what it came to at first or what was paid of it: "Invoice | Amount | Paid | Balance".
_LEFT_COLUMN = when_used(r"(?:open|remaining|outstanding)(?:\s+(?:amount|balance))?|(?:balance|amount)(?:\s+(?:due|open|owed|owing|remaining|outstanding|to\s+pay))|balance", re.IGNORECASE)
_BEFORE_COLUMN = when_used(r"(?:(?:original|invoice|total|billed)\s+)?(?:amount|amt\.?|total)|original|billed|(?:amount\s+)?paid|payments?|received|credits?", re.IGNORECASE)
_PAID_COLUMN = when_used(r"(?:amount\s+)?paid|payments?|received|credits?", re.IGNORECASE)
_NOTHING_PAID = when_used(r"[-\u2013\u2014]?|\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}")  # left empty, a dash, or the day of a payment
_TOTAL_CELL = when_used(r"(?:grand\s+)?totals?:?", re.IGNORECASE)
_DUE_COLUMN = when_used(r"(?:due|pay\s+by)(?:\s+(?:date|by|on))?", re.IGNORECASE)
_INVOICE_OVER = when_used(r"(?:^|\t|\||[ ]{2})[ ]?(?:invoice|inv)\b[^\n\t|]{0,12}(?:\t|\||$)|^[ ]{0,20}(?:invoice|inv)\b[^\n]{0,12}[ ]{2}|[ ]{2}(?:invoice|inv)\b[^\n]{0,12}[ ]{2}", re.IGNORECASE | re.MULTILINE)
_NUMBER_CELL = when_used(r"#?(?=[A-Z0-9/-]*\d)[A-Z0-9]{1,16}(?:[/-][A-Z0-9]{1,16}){0,5}", re.IGNORECASE)
_SUM_CELL = when_used(r"(?:[$\u20ac\u00a3]|(?:USD|EUR|GBP|CAD)\b)\s?\d[\d.,]*|\d[\d.,]*[.,]\d\d", re.IGNORECASE)
_A_SUM = when_used(r"(?:[$\u20ac\u00a3]|\b(?:USD|EUR|GBP|CAD)\b)\s?\d|\d[.,]\d\d\s?(?:\u20ac|EUR|USD|GBP|CAD)", re.IGNORECASE)
_LABELLED_SUM = when_used(r"^[ \t]{0,20}([A-Z][A-Z \t]{1,30}):?[ \t]{0,20}(?:[$\u20ac\u00a3]|(?:USD|EUR|GBP|CAD)\b)\s?\d", re.IGNORECASE | re.MULTILINE)
_BOLD = when_used(r"(?<![\w*])(\*{1,2})(?=[^\s*])([^*\n]{1,80})\1(?![\w*])")


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in _CELLS_APART.split(line.strip().strip("|").strip())]


def _sum_columns(heads: list[str]) -> tuple[int, list[int]] | None:
    """Which column says what each row is to pay, and the others of sums, which say something else: what it came to at first,
    what was paid. None when that can't be told."""
    sums = [at for at, head in enumerate(heads) if _SUM_COLUMN.fullmatch(head)]
    before = [at for at, head in enumerate(heads) if _BEFORE_COLUMN.fullmatch(head)]
    left = [at for at, head in enumerate(heads) if _LEFT_COLUMN.fullmatch(head)]
    if len(left) == 1 and before:
        return left[0], before
    return (sums[0], []) if len(sums) == 1 else None


def _in_a_cell(cell: str) -> float:
    return float(parse_amount(cell) or 0) if _SUM_CELL.fullmatch(cell) else 0.0


def _is_a_row(cells: list[str], heads: list[str], number: int) -> bool:
    """Whether a line under the heading is another invoice of the table, also when what it says can't be read."""
    return len(cells) > number and bool(_NUMBER_CELL.fullmatch(cells[number])) and (len(cells) == len(heads) or any(_SUM_CELL.fullmatch(cell) for cell in cells))


def _table_at(lines: list[str], n: int) -> tuple[list[str], int, str]:
    """The rows of a table of invoices headed by line ``n``, each as a block of its own, the line after them, and what its last
    line says they come to where that is right. No rows when it is none, or when one of them can't be read for certain."""
    heads = _cells(lines[n]) if len(lines[n]) < 400 else []
    named = [at for at, head in enumerate(heads) if _INVOICE_COLUMN.fullmatch(head)]
    if len(heads) < 2 or len(named) != 1 or (columns := _sum_columns(heads)) is None:
        return [], n + 1, ""
    (number,), (left, before) = named, columns
    paid = [at for at in before if _PAID_COLUMN.fullmatch(heads[at])]
    came_to = [at for at in before if at not in paid]
    end, blocks, sums, total = n + 1, [], [], ""
    while end < len(lines):
        cells = _cells(lines[end])
        if len(cells) == len(heads) and _NUMBER_CELL.fullmatch(cells[number]) and all(_SUM_CELL.fullmatch(cells[at]) or (at in paid and _NOTHING_PAID.fullmatch(cells[at])) for at in (left, *before)):
            values = [_in_a_cell(cells[at]) for at in (left, *before)]
            if came_to and values[0] > max(_in_a_cell(cells[at]) for at in came_to):
                return [], n + 1, ""  # more left than there was: the columns say something else
            said = [f"{'Due date' if _DUE_COLUMN.fullmatch(head) else 'Amount due' if at == left and before else head}: {cell}" for at, (head, cell) in enumerate(zip(heads, cells, strict=True)) if at != number and at not in before]
            if values[0] or not before:  # one with nothing left is paid
                blocks.append("\n".join([f"Invoice {cells[number].lstrip('#')}", *said, ""]))
            sums.append(values)
        elif before and sums and _TOTAL_CELL.fullmatch(cells[0]):
            printed = [_in_a_cell(cell) for cell in cells[1:] if _SUM_CELL.fullmatch(cell)]
            comes_to = dict(zip((left, *before), (round(sum(column), 2) for column in zip(*sums, strict=True)), strict=True))
            if printed not in ([comes_to[at] for at in sorted(comes_to)], [comes_to[at] for at in sorted(comes_to) if at not in paid or comes_to[at]]):
                break
            total = f"Total due: {comes_to[left]:,.2f}"
            end += 1
            break
        elif lines[end].strip(" \t|-=+"):
            if _is_a_row(cells, heads, number):
                return [], n + 1, ""  # the rows above it would be told apart, and it would be gone without a word
            break
        end += 1
    return blocks, end, total


def _rows_as_blocks(text: str, *, least: int = 2) -> str:
    """The text with a table of invoices written as one block for each row, when every row has a number and one sum to pay."""
    lines, out, n = text.split("\n"), [], 0
    while n < len(lines):
        blocks, end, total = _table_at(lines, n)
        if len(blocks) < least:
            out.append(lines[n])
            n += 1
            continue
        out += ["", *blocks, *([total, ""] if total else [])]
        n = end
    return "\n".join(out)


def rows_written_out(text: str) -> str:
    """The text with each table of invoices written row by row, one row too, and without the heading of one that can't be."""
    return without_their_headings(_rows_as_blocks(text, least=1)) if _INVOICE_OVER.search(text) else text


def of_rows(text: str) -> set[float]:
    """What is left to pay of each invoice of a table that says so beside its amount. Empty for one row, and for no such table."""
    if not _INVOICE_OVER.search(text):
        return set()
    lines = text.split("\n")
    tables = (_table_at(lines, n)[0] for n in range(len(lines)))
    return {_in_a_cell(row.partition("Amount due: ")[2].partition("\n")[0]) for rows in tables if len(rows) > 1 for row in rows if "Amount due: " in row}


def without_their_headings(text: str) -> str:
    """The text without the headings of its tables of invoices: read as one line, "Balance  Due" over "3301  $4,480.00" would
    say that 3,301 is due."""
    if not _INVOICE_OVER.search(text):
        return text
    lines = text.split("\n")
    for n, line in enumerate(lines[:-1]):
        heads = _cells(line) if len(line) < 400 else []
        named = [at for at, head in enumerate(heads) if _INVOICE_COLUMN.fullmatch(head)]
        if len(heads) < 3 or len(named) != 1 or not any(_SUM_COLUMN.fullmatch(head) or _LEFT_COLUMN.fullmatch(head) for head in heads):
            continue
        below = _cells(next((one for one in lines[n + 1 :] if one.strip(" \t|-=+")), ""))
        if len(below) > named[0] and _NUMBER_CELL.fullmatch(below[named[0]]):
            lines[n] = ""
    return "\n".join(lines)


def _number_last(text: str, starts: list[tuple[int, str]]) -> tuple[str, list[tuple[str, str]], str] | None:
    """The same for invoices that give their number under their sum ("Amount due: $310.00 / Invoice number: 5551"): each number
    ends a paragraph of its own that has the sum, or stands under the same label each time where no lines are left empty, as in
    a file. None when they aren't all written so."""
    pieces, first = [], 0
    for at, number in starts:
        begins = text.rfind("\n\n", 0, at) + 2 if "\n\n" in text[:at] else 0
        line = text.find("\n", at)
        line = len(text) if line < 0 else line
        if text[line : line + 2].strip() or not _A_SUM.search(text, begins, at):
            return _number_under_its_label(text, starts)
        first = first if pieces else begins
        pieces.append((number, text[begins:line]))
    return text[:first], pieces, text[line:]


def _number_under_its_label(text: str, starts: list[tuple[int, str]]) -> tuple[str, list[tuple[str, str]], str] | None:
    ends = [end if (end := text.find("\n", at)) >= 0 else len(text) for at, _number in starts]
    pieces = [text[begin:end].strip("\n") for begin, end in zip([0, *ends[:-1]], ends, strict=True)]
    head = pieces[0].split("\n")
    most = pieces[1].count("\n") + 1  # above the first one stand the sender's name and the like
    pieces[0] = "\n".join(head[-most:])
    labels = [{match.group(1).strip().lower() for match in _LABELLED_SUM.finditer(piece)} for piece in pieces]
    if not (same := set.intersection(*labels)) or any(match.group(1).strip().lower() in same for match in _LABELLED_SUM.finditer(text, ends[-1])):
        return None
    return "\n".join(head[:-most]), [(number, piece) for (_at, number), piece in zip(starts, pieces, strict=True)], text[ends[-1] :]


def _pieces(text: str) -> tuple[str, list[tuple[str, str]], str, bool]:
    """What stands before the first heading, each invoice's number with its own lines, what stands after the last, and whether
    one comes back after another. The last one has no more paragraphs than the ones before it: what follows is about them all."""
    starts: list[tuple[int, str]] = []
    for match in _HEADING.finditer(text):
        number = match.group("number") or match.group("alone")
        if not starts or invoice_key(starts[-1][1]) != invoice_key(number):
            starts.append((match.start(), number))
            if len(starts) > MOST_BLOCKS:
                return text, [], "", False
    firsts = {invoice_key(number): number for _at, number in reversed(starts)}
    if len(firsts) < 2:
        return text, [], "", False
    again = len(firsts) < len(starts)  # they name each other
    if not again and (last := _number_last(text, starts)):
        return *last, False
    ends = [at for at, _number in starts[1:]] + [len(text)]
    own = [text[at:end] for (at, _number), end in zip(starts, ends, strict=True)]
    most = max(len(re.split(r"\n[ \t]*\n", piece.strip())) for piece in own[:-1])
    last = re.split(r"(\n[ \t]*\n)", own[-1].strip())
    own[-1], after = "".join(last[: 2 * most - 1]), "".join(last[2 * most - 1 :])
    return text[: starts[0][0]], [(number, piece) for (_at, number), piece in zip(starts, own, strict=True)], after, again


def _sum(fields: ExtractedFields) -> float | None:
    """What one of them comes to: the sum called so, or the only one there is."""
    if fields.payable is not None:
        return fields.payable
    sums = {amount for amount in fields.amounts if amount not in fields.not_owed}
    return sums.pop() if len(sums) == 1 else None


def _sums(pieces: tuple[tuple[str, str, ExtractedFields], ...]) -> list[float | None]:
    """What each comes to. "Total for both: $6,755.00" right under the last one is what they come to together, not its own."""
    sums = [_sum(fields) for _number, _piece, fields in pieces]
    if sums and None not in sums:
        others = round(sum(sums[:-1]), 3)
        sums[-1] = next((amount for amount in pieces[-1][2].amounts if round(others + amount, 3) == sums[-1]), sums[-1])
    return sums


@lru_cache(maxsize=64)
def _read(text: str, received: date) -> tuple[str, tuple[tuple[str, str, ExtractedFields], ...], str, bool]:
    text = _BOLD.sub(r"\2", in_english(text[:MOST].replace("\r\n", "\n")))
    text = _rows_as_blocks(text)
    if len(re.findall(r"(?i)inv|bill", text)) < 2:
        return text, (), "", False
    before, pieces, after, again = _pieces(re.sub(r"\n[ \t]+(?=\n)", "\n", text))
    return before, tuple((number, piece, extract_fields(piece, as_of=received)) for number, piece in pieces), after, again


def named(text: str, received: date, *, still_open: bool = False) -> list[str]:
    """The numbers of the invoices that each have a heading and a sum under it, whatever is said of them; with ``still_open``,
    without those said to be paid, replaced or the like."""
    found = {invoice_key(number): number for number, piece, fields in reversed(_read(text, received)[1]) if fields.amounts and not (still_open and _UNSURE.search(_OF_ANY_BILL.sub(" ", piece)))}
    return list(found.values())[::-1]


# The line over the number of an invoice that is only named: what is taken off or was paid, the one this one replaces or
# repeats, or a list of the account's.
_NAMES_ANOTHER = when_used(
    r"\b(?:less|credit\w*|payments?|paid|deposits?|retain\w*|retention|appl(?:y|ied)|prior|previous\w*|earlier|past|open|outstanding|unpaid|balances?|history|statement|account|activity|references?|related|original|"
    r"cop(?:y|ies)|replac\w*|supersed\w*|correct\w*|cancel\w*|void\w*|refund\w*|adjust\w*|revis\w*|reissu\w*|duplicat\w*|already|received|same\s+as)\b", re.IGNORECASE)


# "Paid 09/02/2026, thank you", or "Status: Open", right under an invoice's sum or its day due: said of that one, not of the next. With a colon only
# before a day or a yes: "Already paid:" is said of what comes under it.
_PAID_ABOVE = when_used(
    r"\d[^\n]{0,40}\n[ \t*=|<>~-]{0,20}(?:status[ \t]*:[ \t]*)?(?:this[ \t]+(?:invoice|bill|one)[ \t]+)?(?:(?:already|is|was|has[ \t]been)[ \t]+)?"
    r"(?:(?<=:[ \t])(?:open|(?:past[ \t]+|over)due|outstanding)\b|unpaid\b(?![ \t]*(?:invoices?|bills?)\b)|(?:not[ \t]+(?:yet[ \t]+)?(?:been[ \t]+)?|(?:to|will|must)[ \t]+be[ \t]+)paid\b|paid\b(?![ \t]*(?:invoices?|bills?)\b)(?:[ \t]*(?:on|date)?[ \t]*:[ \t]*(?=\d|yes\b))?|(?:date[ \t]+paid|payment[ \t]+(?:received|date))\b[ \t]*:?[ \t]*(?:on[ \t]+)?(?=\d|\s*$|[,.!]))[^\n:]{0,60}\s*$", re.IGNORECASE)


def others(text: str, received: date) -> set[str]:
    """The invoices that have a heading and are only named, as ``invoice_key`` writes them: "Less credit memo:" stands right
    over it. Not a line with a sum, nor one printed over each invoice ("ORIGINAL")."""
    before, pieces, _after, _again = _read(text, received)
    found, above = set(), before
    for n, (number, piece, _fields) in enumerate(pieces):
        lines = [line.strip() for line in above.splitlines() if line.strip()]
        over = lines[-1] if lines else ""
        its = n and pieces[n - 1][2].amounts and _PAID_ABOVE.search(above[-400:])
        if n and not its and len(over) <= 80 and _NAMES_ANOTHER.search(over) and not _A_SUM.search(over) and over not in (line.strip() for line in before.splitlines()):
            found.add(invoice_key(number))
        above = piece
    return found


# The whole line, so neither "Paid $50.00 on account" nor "Paid by 10/15 it is $200" is one.
_SAYS_PAID = when_used(r"[\s*=<>~-]{0,20}(?:status\s*:\s*)?(?:already\s+)?paid(?:\s+in\s+full)?(?:\s*[,-]?\s*(?:on\s+)?(?:\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{4}-\d\d-\d\d|[a-z]{3,9}\.?\s+\d{1,2}(?:,?\s+\d{4})?))?(?:\s*[,.!-]*\s*(?:with\s+)?thanks?(?:\s+you)?)?[\s*=<>~.!-]{0,20}", re.IGNORECASE)


def _is_settled(piece: str) -> bool:
    """Whether the lines of one invoice end in the word that it is paid ("PAID", "Paid by check 1042") and it has a sum. One
    set off by an empty line may be said of them all."""
    from controller_inbox.mail_words import stamp_line

    above, _line, last = piece.rstrip().rpartition("\n")
    if not above.strip() or not above.rpartition("\n")[2].strip() or not _A_SUM.search(above):
        return False
    return _SAYS_PAID.fullmatch(last) is not None or stamp_line(piece)[0] == last.strip(" \t*=|<>~-") != ""


def paid_alone(text: str) -> bool:
    """Whether "PAID" is said under some of the invoices written out one by one, and another has a sum and isn't: it settles
    its own alone."""
    text = _BOLD.sub(r"\2", text[:MOST].replace("\r\n", "\n"))
    if len(re.findall(r"(?i)inv|bill", text)) < 2:
        return False
    _before, pieces, _after, again = _pieces(re.sub(r"\n[ \t]+(?=\n)", "\n", text))
    paid = [_is_settled(piece) for _number, piece in pieces]
    return not again and any(paid) and any(_A_SUM.search(piece) and not its and not re.search(r"(?i)\bpaid\b", piece) for (_number, piece), its in zip(pieces, paid, strict=True))


def whose(text: str, received: date, amount: float) -> tuple[str, list[str]] | None:
    """The number and the days of the one invoice that comes to ``amount``; None when it is no one's, or more than one's."""
    _before, pieces, _after, again = _read(text, received)
    if again or others(text, received):
        return None
    found = [(number, list(fields.due_dates)) for (number, _piece, fields), its in zip(pieces, _sums(pieces), strict=True) if its == amount]
    return found[0] if len(found) == 1 else None


def _apart_from_its_lines(piece: str, received: date) -> bool:
    """Whether the last one's day stands in a paragraph after its own lines ("Net 30"): it is said of them all."""
    from controller_inbox.invoices import terms_due

    lines, _gap, below = piece.strip().rpartition("\n\n")
    return bool(lines) and not extract_fields(lines, as_of=received).primary_due and not terms_due(lines, received)[0] and not extract_fields(below, as_of=received).amounts


def told_apart(text: str, received: date) -> list[Block]:
    """The invoices of a text, each with its own sum and day. Empty when that can't be said of every one of them."""
    from controller_inbox.invoices import terms_due

    before, pieces, after, again = _read(text, received)
    if again or others(text, received):
        return []
    still_open = tuple(one for one in pieces if not _is_settled(one[1]))
    pieces = still_open if len(still_open) > 1 else pieces  # one stamped "PAID" is settled alone, and the others are bills
    said = _OF_ANY_BILL.sub(" ", "\n".join([before, *(piece for _number, piece, _fields in pieces), after])) if pieces else ""
    if not pieces or _UNSURE.search(said) or _NOT_ALL_TO_PAY.search(said):
        return []
    if _IGNORE.search(said) and not any(cancelled.takes_back(number, "", text, []) for number, _piece, _fields in pieces):
        return []  # which one to leave out isn't clear; one that is clearly taken back says so on its own row
    sums = _sums(pieces)
    if any(not amount or amount < 0 for amount in sums):
        return []
    if len(sums) > 2 and sums[-1 if sums[-1] > sums[0] else 0] == round(sum(sums) / 2, 3) or any(amount in pieces[0][2].amounts and amount != sums[0] for amount in sums[1:]):
        return []  # the last, or the first, is what the others come to, or a later one is a line of the first: its backup
    total = round(sum(sums), 3)
    around = extract_fields(f"{before}\n\n{after}", as_of=received)
    if any(amount != total for amount in around.amounts):
        return []  # another sum beside them, which they don't come to
    days = [fields.primary_due or "" for _number, _piece, fields in pieces]
    for n, (_number, piece, _fields) in enumerate(pieces):
        if not days[n] and (net := terms_due(piece, received)[0]):
            days[n] = net.isoformat()
    if days[-1] and not any(days[:-1]) and (_OF_THEM_ALL.search(pieces[-1][1]) or _apart_from_its_lines(pieces[-1][1], received)):
        days = [days[-1]] * len(days)
    if not any(days):  # "Both are due October 15" is said of them all
        said = around.due_dates if len(around.due_dates) == 1 else [net.isoformat()] if (net := terms_due(f"{before}\n\n{after}", received)[0]) else []
        days = [said[0] if said else ""] * len(days)
    return [Block(number, amount, day, fields, f"{before}{piece}\n\n{after}") for (number, piece, fields), amount, day in zip(pieces, sums, days, strict=True)]
