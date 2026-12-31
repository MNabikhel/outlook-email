"""Table rows as text a small model reads correctly, whatever file the table came from.

A row written as ``Maya Chen | Finance | 98,500`` only works while every cell is filled:
one blank cell and every value after it looks like it belongs to the column before.
So when a table has a header row, each row names its columns and says which are blank:

    Employee: Jonathan Alvarez | ID: E-1002 | Department: not listed | Manager: Priya Raman

and a question about one person needs nothing but that line. "not listed" rather than a
marker, because a small model repeats what it reads: "no department is listed" is right.
Without a header, empty cells are still written, as (empty), so the columns stay in place.
"""

from __future__ import annotations

import re

from controller_inbox.patterns import when_used

BLANK = "not listed"
EMPTY = "(empty)"
# The most rows a block over a list has ("Customer | Statement date | Due date" and its one line).
SMALL_BLOCK = 3

# The currencies an amount can be written with by their code ("EUR 1,234.56", "1,234.56 USD").
CURRENCY_CODES = (
    r"(?:EUR|USD|GBP|CHF|CAD|AUD|NZD|JPY|SEK|NOK|DKK|PLN|CZK|HUF|MXN|INR|CNY|HKD|SGD|ZAR|BRL|KRW|ILS|TRY|RUB|THB|PHP|VND|AED|SAR)"
)
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
# A negative figure can be "(1,250.00)", "$(1,250.00)" (a currency sign before its parentheses), "-1,250.00",
# "–1,250.00" (a typeset minus), or "1,250.00-" with its minus last, as SAP and Oracle reports print it.
_VALUE_RE = when_used(
    r"[(\-+−–]?\s*(?:[$€£¥]|" + CURRENCY_CODES + r")?\s*[(\-+−–]?\d[\d,.' ]*(?:%|k|m|bn|x|" + CURRENCY_CODES + r")?[-−]?\)?"
    r"|\d{1,4}[-/.]\d{1,2}(?:[-/.]\d{1,4})?"
    r"|\d{1,2}(?:st|nd|rd|th)?\s+" + _MONTH + r"(?:,?\s+\d{2,4})?"
    r"|" + _MONTH + r"\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{2,4})?"
    r"|" + _MONTH + r"\s+\d{4}"
    r"|(?:yes|no|true|false|n/?a|-|—|–)",
    re.I,
)

# A year, a month or a date: a value in a row, but a column's name in a row of headings.
_PERIOD_RE = when_used(
    r"(?:fy\s?)?(?:19|20)\d{2}"
    r"|\d{1,4}[-/.]\d{1,2}(?:[-/.]\d{1,4})?"
    r"|\d{1,2}(?:st|nd|rd|th)?\s+" + _MONTH + r"(?:,?\s+\d{2,4})?"
    r"|" + _MONTH + r"(?:\s+\d{1,2}(?:st|nd|rd|th)?)?(?:,?\s+\d{2,4})?",
    re.I,
)


def is_period(cell: str) -> bool:
    """A year, a month or a date: what can stand over a column of figures."""
    return bool(_PERIOD_RE.fullmatch((cell or "").strip()))


def is_value(cell: str) -> bool:
    """A number, amount, percentage, date or yes/no, the kind of cell a header row doesn't have."""
    return bool(_VALUE_RE.fullmatch((cell or "").strip()))


# A workbook cell with its formula written after its value ("1,200.00 (=SUM(B2:B5))"), or the formula alone.
_FORMULA_RE = when_used(r"(?:^|\s\()=[A-Z]")
_BUCKET_RE = when_used(r"(?i)(?:\d{1,3}\s*(?:-|–|to)\s*\d{1,3}|(?:over|>)\s*\d{1,3}|\d{1,3}\s*\+)(?:\s*days?)?")


def is_range_of_days(cell: str) -> bool:
    """An aging's column of days late: "1-30", "31-60 days", "Over 90"."""
    return bool(_BUCKET_RE.fullmatch((cell or "").strip()))


def without_formula(cell: str) -> str:
    """A workbook cell without the formula written after its value."""
    return re.sub(r"\s*\(=.*\)$", "", cell)


def has_header(rows: list[list[str | None]], *, marked: bool = False, bold_first: bool = False) -> bool:
    """Whether the first row names the columns.

    ``marked``: the file says so (a Word header row, PowerPoint's first-row style).
    ``bold_first``: the first row is bold and the rows under it aren't.
    Otherwise it takes a first row of distinct labels over at least one column of figures, with three or more
    columns, so a two-column "Amount due | $12,480.00" list isn't mistaken for one; with two columns, only labels
    over four or more rows of a name and an amount (``_names_over_amounts``).
    """
    if len(rows) < 2:
        return False
    first = [cell.strip() for cell in rows[0] if cell is not None]
    filled = [cell for cell in first if cell]
    if len(filled) < 2 or (len(set(filled)) != len(filled) and not _repeated_block(filled) and not _repeated_apart(rows)):
        return False
    # A year or a month over each column ("2026", "Oct 2026") names it when the file marks the row as headings, or
    # when a word heads the row and figures sit under two or more periods ("Account | Sep 2026 | Oct 2026").
    periods = marked or bold_first or _period_headings(rows)
    # An aging's buckets ("1-30", "61-90", "Over 90") head their columns beside words ("Vendor", "Current").
    words = sum(1 for cell in filled if not is_value(without_formula(cell)) and not _BUCKET_RE.fullmatch(cell))
    buckets = words >= 2
    if any(
        (
            is_value(without_formula(cell))
            and not (periods and _PERIOD_RE.fullmatch(cell))
            and not (buckets and _BUCKET_RE.fullmatch(cell))
            # "No" beside other headings is the line number's column ("No | Description | Qty"), not a no.
            and not (words >= 2 and _YES_NO.fullmatch(cell))
        )
        or cell.endswith(":")
        or _FORMULA_RE.search(cell)
        for cell in filled
    ):
        return False
    if marked or bold_first:
        return True
    if len(first) == 2 and len(filled) == 2:
        return _names_over_amounts(rows)
    if len(first) < 3 or len(rows) < 3:
        return False
    for column, label in enumerate(rows[0]):
        if not label:
            continue
        below = [row[column].strip() for row in rows[1:] if column < len(row) and row[column] and row[column].strip()]
        if len(below) >= 2 and sum(map(is_value, below)) >= 0.6 * len(below):
            return True
    return False


_YES_NO = when_used(r"(?i)yes|no|n/?a")


def _repeated_block(labels: list[str]) -> bool:
    """Distinct labels written twice or more side by side ("Date | Amount | Date | Amount"): two lists of one kind
    beside each other, such as a bank reconciliation's deposits in transit and outstanding checks."""
    for size in range(2, len(labels) // 2 + 1):
        block = labels[:size]
        if len(labels) % size == 0 and len(set(block)) == size and labels == block * (len(labels) // size):
            return True
    return False


def _repeated_apart(rows: list[list[str | None]]) -> bool:
    """Labels repeated only across a column that is empty all the way down ("Account | Actual | Budget", a gap,
    "Actual | Budget"): the two halves of one table, set apart to be read more easily."""
    halves: list[list[str]] = [[]]
    for column, label in enumerate(rows[0]):
        if label and label.strip():
            halves[-1].append(label.strip())
        elif halves[-1] and not any(column < len(row) and (row[column] or "").strip() for row in rows):
            halves.append([])
    return len([half for half in halves if half]) > 1 and all(len(set(half)) == len(half) for half in halves)


def _period_headings(rows: list[list[str | None]]) -> bool:
    """A first row of a word, then two or more distinct periods, each over a column of figures that are not periods
    themselves: "Account | Sep 2026 | Oct 2026 | Nov 2026" over each account's months. The word may be left out over
    the accounts' names."""
    first = [(cell or "").strip() for cell in rows[0]]
    lead = next((cell for cell in first if cell), "")
    if not lead:
        return False
    if is_value(lead):
        under = [cell for row in rows[1:] if row and (cell := (row[0] or "").strip())]
        if first[0] or len(under) < 2 or any(is_value(cell) for cell in under):
            return False
    columns = [index for index, cell in enumerate(first) if cell and _PERIOD_RE.fullmatch(cell)]
    if len(columns) < 2 or len({first[index] for index in columns}) != len(columns):
        return False
    for index in columns:
        below = [(row[index] or "").strip() for row in rows[1:] if index < len(row) and (row[index] or "").strip()]
        # A figure with decimals ("950.25") only looks like a date.
        if len(below) < 2 or not all(is_value(cell) and (not _PERIOD_RE.fullmatch(cell) or re.fullmatch(r"[\d,]*\.\d+", cell)) for cell in below):
            return False
    return True


_AMOUNT_RE = when_used(r"[(\-−–]?\s*(?:[$€£¥]|" + CURRENCY_CODES + r")?\s*[(\-−–]?\d[\d,]*(?:\.\d+)?%?\)?")
_MONEY_RE = when_used(r"[$€£¥]|\d,\d{3}|\.\d\d\b")
# A field a form fills in with a number that is not an amount: "Invoice No.", "PO Number", "Vendor #", "Tax ID".
_ID_LABEL_RE = when_used(r"(?i)(?:\b(?:no|nos|number|id|code|ref|reference)\.?|#)\s*:?$")


def is_amount(cell: str) -> bool:
    """A number or an amount of money, not a date or a word."""
    return bool(_AMOUNT_RE.fullmatch(without_formula((cell or "").strip())))


def _names_over_amounts(rows: list[list[str | None]]) -> bool:
    """Two columns headed by two labels over a name and an amount on each of four or more rows ("Department | Q3
    Budget" over each department's budget). A list of labels and values keeps its first row as a row: it is
    shorter ("Customer | Northwind", "Subtotal | 1,200"), or has dates, words or numbers not written as money
    among its values, or a field for one ("Invoice No. | 58213")."""
    body = [row for row in rows[1:] if any(cell and cell.strip() for cell in row)]
    if len(body) < 4 or any(len(row) < 2 for row in body):
        return False
    names = [(row[0] or "").strip() for row in body]
    amounts = [(row[1] or "").strip() for row in body]
    return (
        all(names) and len(set(names)) == len(names) and not any(map(is_value, names))
        and not any(_ID_LABEL_RE.search(name) for name in names)
        and all(_AMOUNT_RE.fullmatch(amount) and _MONEY_RE.search(amount) for amount in amounts)
    )


def table_lines(rows: list[list[str | None]], *, header: bool) -> list[str]:
    """One line per row. ``None`` marks a merged cell's continuation (not a blank); ``""`` is blank."""
    rows = [row for row in rows if any(cell and cell.strip() for cell in row)]
    if not rows:
        return []
    width = max(len(row) for row in rows)
    rows = [[_clean(cell) for cell in row] + [""] * (width - len(row)) for row in rows]
    if not header:
        return [_plain(row) for row in rows]
    labels = rows[0]
    return [" | ".join(label for label in labels if label)] + [labelled_row(labels, row) for row in rows[1:]]


def labelled_row(labels: list[str | None], row: list[str | None]) -> str:
    """``Label: value`` for each column, ``Label: not listed`` where the cell is empty. The cells past the last heading
    are written bare, the blank ones among them too, so each figure can be put back in its own column."""
    # A "|" or ": " in a heading, or " | " in a cell, would read as the end of a cell or of its name.
    labels = [(_clean(label) or "").replace("|", "/").replace(": ", " - ") for label in labels]
    row = [None if cell is None else cell.replace(" | ", " / ") for cell in map(_clean, row)] + [""] * (len(labels) - len(row))
    filled = [cell for cell in row if cell]
    # A lone heading ("Contractors") reads on its own; a lone figure, often a total, needs its column.
    if len(filled) == 1 and len(labels) > 2 and not is_value(filled[0]):
        return filled[0]
    cells = []
    named = max((index for index, label in enumerate(labels) if label), default=-1) + 1
    beyond = row[named:] if named else []
    if any(beyond):
        labels, row = labels[:named], row[:named]
    else:
        beyond = []
    for label, cell in zip(labels, row):
        if cell is None:
            continue
        if not label:
            if cell:
                cells.append(cell)
            continue
        cells.append(f"{label}: {cell or BLANK}")
    return " | ".join([*cells, *(cell or EMPTY for cell in beyond if cell is not None)])


def names_columns(cells: list[str]) -> bool:
    """Whether a row could be the headings of the rows under it: three or more words or phrases, no two alike."""
    return len(cells) >= 3 and all(cells) and not any(is_value(cell) or cell in (BLANK, EMPTY) for cell in cells) and len({cell.casefold() for cell in cells}) == len(cells)


def wider_heading(header: list[str], rows: list[list[str]]) -> int | None:
    """Where in ``rows`` a second table begins with headings of its own, wider than ``header``: the lines of a statement
    under its "Customer | Statement date | Due date". None when it is one table."""
    width = max((index for index, cell in enumerate(header) if cell), default=-1) + 1
    for at, row in enumerate(rows[: min(len(rows) - 1, SMALL_BLOCK + 1)]):
        filled = max((index for index, cell in enumerate(row) if cell), default=-1) + 1
        if at and filled > width and names_columns(row[:filled]) and any(is_value(cell) for cell in rows[at + 1]) and any(rows[at + 1][width:]):
            return at if not any(any(above[width:]) for above in rows[:at]) else None
    return None


def _plain(row: list[str | None]) -> str:
    cells = [cell for cell in row if cell is not None]
    while cells and not cells[-1]:
        cells.pop()
    out: list[str] = []
    for index, cell in enumerate(cells):
        if not cell and out and out[-1].endswith(":") and _value_later(cells[index + 1 :]):
            continue  # "Total due:", a blank, "$1,344.00": the label's value is further along
        if out and out[-1].endswith(":"):
            out[-1] = f"{out[-1]} {cell or BLANK}"
        else:
            out.append(cell or EMPTY)
    return " | ".join(out)


def _value_later(cells: list[str]) -> bool:
    """The next filled cell is a value, not another label."""
    later = next((cell for cell in cells if cell), "")
    return bool(later) and not later.endswith(":")


def _clean(cell: str | None) -> str | None:
    if cell is None:
        return None
    return re.sub(r"\s+", " ", cell).strip()


def unique_labels(labels: list[str]) -> list[str]:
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
