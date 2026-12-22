"""What the lines of a bill say by where they stand: which of them start another invoice, what a last figure adds up to, and
which of several payments is the next.

Two invoices in one file are often on one page, or in a scan whose pages aren't told apart: each has its own heading,
"Invoice 5120", mostly under the same letterhead. Read as one, the first's number stands beside the second's total. ``split``
cuts the text before each heading; invoices.py reads each piece as an invoice, and gives no amount where that can't be done.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

MOST = 60_000  # characters looked through: a longer file is a list, or one invoice with its backup

_ID = r"(?=[A-Z0-9/-]{0,20}\d)(?P<id>[A-Z0-9]{1,16}(?:[/-][A-Z0-9]{1,16}){0,5})(?![\w/-]|[.,]\d)"
_BEFORE = r"(?:(?:tax|sales|commercial|service|freight|progress|final|revised|corrected|renewal|premium|rental|replacement)[ ]{1,9}){0,2}"
_TITLE = re.compile(_BEFORE + r"(?:invoice|inv|bill)\b\.?[ ]{0,9}(?:(?:number|num|no|nr|id)\b\.?|#)?[ :#.]{0,9}" + _ID + r"(?![ ]{0,3}(?:of[ ]{0,3}\d|days?\b|pages?\b))", re.IGNORECASE)
_A_DATE = re.compile(r"\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?|\d{4}-\d{1,2}-\d{1,2}|(?:19|20)\d\d")
_CENTS = re.compile(r"(?<![\d.,/])\d[\d,. ]{0,14}[.,]\d\d(?![\d/]|[.,]\d)")
_MARKER = re.compile(r"\[(?:page \d{1,5}|table|notes|facts|columns)\]\s*$")
_NEW_PAGE = re.compile(r"\s{0,40}(?:\[page \d{1,5}\]\s*$|[-=_*\u2013\u2014 ]{0,200}\bpage\s{0,3}\d{1,4}(?![\w/]|\s{0,3}of\b))", re.IGNORECASE)
_PAGE_WORDS = re.compile(r"\[?\bpage\s{0,3}\d{1,4}\b\]?|\(\d\)", re.IGNORECASE)
_NO_VALUE = ("not listed", "(empty)", "")


def values(line: str) -> list[str]:
    """A line's cells without the headings a file's reader puts before them ("Item: Fuel | Amount: 14.50" is "Fuel", "14.50"),
    and without the empty ones."""
    cells = [cell.strip() for cell in line.split("|")]
    if len(cells) > 1:
        cells = [cell.rpartition(": ")[2].strip() for cell in cells]
    return [cell for cell in cells if cell not in _NO_VALUE]


def title(line: str) -> str:
    """The number of the invoice a line is the heading of ("INVOICE T-40917   11/25/26"), or "". Not a row of a list, which
    has a sum on it, nor a number in a sentence."""
    if len(line) > 600 or "nv" not in line.lower() and "bill" not in line.lower() or _CENTS.search(line):
        return ""
    cells = [cell.strip() for cell in line.split("|")]
    for n, cell in enumerate(cells):
        for start in dict.fromkeys((cell, cell.rpartition(": ")[2].strip())):
            beside = values(cells[n + 1])[:1] if n + 1 < len(cells) else []
            found = _TITLE.match(re.sub(r"[ \t]+", " ", " ".join([start, *beside])))
            if found and not _A_DATE.fullmatch(found.group("id")):
                return found.group("id").upper()
    return ""


def date_beside(text: str, number: str, a_date: Callable[[str], bool]) -> list[str]:
    """The dates that stand in the cell after an invoice's heading, where nothing calls them the day it is due."""
    out = []
    for line in text[:MOST].split("\n"):
        if number.upper() not in line.upper() or title(line) != number.upper() or re.search(r"(?i)\bdue\b", line):
            continue
        cells = values(line)
        at = next((n for n, cell in enumerate(cells) if number.upper() in cell.upper()), len(cells))
        out += [cell for cell in cells[at + 1 : at + 2] if a_date(cell)]
    return out


def _same(line: str) -> str:
    """A line of a letterhead as it is compared with another: its first cell, letters and figures alone."""
    return re.sub(r"[\W_]+", "", _PAGE_WORDS.sub(" ", line.split("|")[0]).lower())


@dataclass(frozen=True)
class Piece:
    number: str
    text: str
    # It starts with its own letterhead or on a new page, so what stands before it is another's.
    apart: bool


@lru_cache(maxsize=128)
def split(text: str) -> tuple[Piece, ...]:
    """The invoices of a text by their headings, each with its own lines; empty when it has one, or none. Also when a number
    comes back after another's: those are pages that name each other's."""
    if len(text) > MOST or text.lower().count("inv") + text.lower().count("bill") < 2:
        return ()
    lines = text.split("\n")
    starts: list[tuple[int, str]] = []
    for n, line in enumerate(lines):
        if (number := title(line)) and (not starts or starts[-1][1] != number):
            if any(number == other for _at, other in starts):
                return ()
            starts.append((n, number))
    if not 2 <= len(starts) <= 20:
        return ()
    head = [line for line in lines[: starts[0][0]] if line.strip() and not _MARKER.match(line)][:12]
    known = {same for line in head if len(same := _same(line)) > 3}
    cuts, apart = [0], [True]
    for (before, _number), (at, _its) in zip(starts, starts[1:]):
        cut = at
        for n in range(at - 1, max(before, at - 13), -1):
            if _CENTS.search(lines[n]):
                break
            if _NEW_PAGE.match(lines[n]) or _same(lines[n]) in known:
                cut = n
        cuts.append(cut)
        apart.append(cut < at)
    pieces = []
    for n, (_at, number) in enumerate(starts):
        own = lines[cuts[n] : cuts[n + 1] if n + 1 < len(cuts) else len(lines)]
        repeated = n == 0 or any(_same(line) in known for line in own[:12])
        pieces.append(Piece(number, "\n".join(own if repeated else [*head[:6], *own]), apart[n]))
    return tuple(pieces)


# --- What the figures come to -----------------------------------------------------------------------------------------------------

_LAST = re.compile(r"(?:^|(?<=[\s:=|]))(?P<off>-|\()?(?:(?:US|CA|C)?[$\u20ac\u00a3]\s?)?(?P<minus>-)?(?P<sum>\d{1,3}(?:,\d{3}){1,3}\.\d\d|\d{1,3}(?:[. \u00a0\u202f]\d{3}){1,3},\d\d|\d{1,9}[.,]\d\d)(?P<close>\))?(?:\s?(?:[$\u20ac\u00a3]|USD|CAD|EUR|GBP))?$")
# A line with a figure under a sum that changes it, or says what is to be paid now: with one, the sum above isn't that.
_CHANGES_IT = re.compile(r"(?i)\b(?:tax|vat|gst|hst|pst|freight|shipping|delivery|surcharge|deposit|paid|payments?|received|credits?|discount|less|retainage|due|owed|payable|balance|acompte|solde|payer|anticipo|saldo|anzahlung)\b")


def _cents(raw: str) -> int:
    return int(re.sub(r"\D", "", raw))


def _figures(text: str) -> list[tuple[int, str]]:
    """The last figure of each line in cents, one taken off with its minus, and the line."""
    out = []
    for line in text[:MOST].split("\n"):
        if len(line) > 1500 or not (cells := values(line)):
            continue
        found = _LAST.search(cells[-1][-60:])
        if found:
            away = found.group("minus") or found.group("off") == "-" or (found.group("off") == "(" and found.group("close"))
            out.append((-_cents(found.group("sum")) if away else _cents(found.group("sum")), " ".join(cells)))
    return out


def added_up(text: str) -> float | None:
    """The last figure that the lines right above it come to, whatever it is called or when it is called nothing. None when a
    tax, a payment, a deposit to pay or the like stands under it."""
    column = _figures(text)[:600]
    for n in range(len(column) - 1, 1, -1):
        total = column[n][0]
        if total <= 0:
            continue
        come_to = column[n - 1][0]
        for start in range(n - 2, max(-1, n - 41), -1):
            come_to += column[start][0]
            if come_to == total:
                changed = any(cents and _CHANGES_IT.search(line) for cents, line in column[n + 1 :])
                return None if changed else total / 100
    return None


_A_PART = re.compile(r"(?i)\b(?:deposit|balance|instal+ment|down\s+payment|(?:first|second|third|final|last|next|1st|2nd|3rd)\s+payment|remainder|rest)\b")
_ITS_DAY = re.compile(r"(?i)\b(?:due|payable|by)\b[ :]{1,3}(?:(?:on|by)[ ])?(?P<day>[^|$\n]{5,24}?)\s*$")
_ONE_SUM = re.compile(r"(?<![\d.,])\$?\s?(\d{1,3}(?:,\d{3})*\.\d\d|\d{1,7}\.\d\d)(?!\d)")


def next_part(text: str, printed: set[float], read_day: Callable[[str], str | None], today: str) -> float | None:
    """What is to be paid next on a bill in parts, each with its sum and its own day ("Deposit $444.00 due 27 November",
    "Balance $1,036.00 due 28 January"): the first of them, when its day isn't past and the parts come to a figure on it."""
    parts = []
    for line in text[:MOST].split("\n"):
        if len(line) > 400 or not _A_PART.search(line):
            continue
        joined = " ".join(values(line))
        sums = _ONE_SUM.findall(joined)
        if len(sums) == 1 and (found := _ITS_DAY.search(joined)) and (day := read_day(found.group("day"))):
            parts.append((day, float(sums[0].replace(",", ""))))
    if len(parts) < 2 or len({day for day, _sum in parts}) != len(parts) or parts != sorted(parts) or parts[0][0] < today:
        return None
    return parts[0][1] if round(sum(amount for _day, amount in parts), 2) in printed else None
