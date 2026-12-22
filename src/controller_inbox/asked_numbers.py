"""Which invoices an email that asks for its money names, and what it says each is: after "invoice" or "invoices", in a
list with a line for each, joined ("55120/55163", "55120-55122"), alone ("Following up on RC-2212"), or a pay app by its
number ("pay app 4").

A number that only might be an invoice's is marked so, and one that can't be told for one number or several has both. An
amount is taken only when it surely is that invoice's: not the sum of several, a late fee, or one of two on its line.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date

from controller_inbox import links
from controller_inbox.extract import _MONTH, _NO_ID, extract_fields
from controller_inbox.patterns import when_used
from controller_inbox.store import invoice_key

_PLAIN_PREFIX = when_used(r"^(?:invoice|inv|in|bill|no|nr)(?=\d)")
_INVOICES_WORD = when_used(r"(?<![^\W_])(?:invoices?|invs?\.?|bills?)(?![^\W_])", re.IGNORECASE)
# Between two numbers of a list, and before its first: "invoices nos. 55120 ($2,310.00), 55163 and 55170". "The invoice
# for 1420 Riverside" goes on to a place: after "for" comes only an amount.
_BETWEEN = when_used(r"(?:\s{1,9}|\([^()\n]{0,60}\)|[$€£]\s?\d[\d,]*(?:\.\d\d)?|\d[\d,]*\.\d\d(?![\d.])|[,;&+#:]|(?:and|or|nos?|numbers?)\b\.?|for(?=\s{1,3}(?:[$€£]|\d[\d,]*\.\d\d(?!\d))))", re.IGNORECASE)
_NUMBER = when_used(r"(?:[A-Z]{1,6}[-_/]?)?\d[A-Z0-9]*(?:[-_/][A-Z0-9]*\d[A-Z0-9]*)*(?![\w%]|[.,/]\d)", re.IGNORECASE)
_COUNTED = when_used(r"\s{0,9}(?:(?:calendar\s+|business\s+)?days?|weeks?|months?|hours?|hrs|units?|pcs|pieces|pages?|copies|cy|sf|lf|lbs?|tons?|am|pm|x)\b", re.IGNORECASE)
# A number that starts an address: "1420 Riverside Drive", "500 Oak St".
_STREET = when_used(
    r"\d{1,6}[ \t]+(?:[A-Z0-9][\w.'\u2019-]{0,30}[ \t]+){1,4}?(?i:boulevard|blvd|street|st|avenue|ave|road|rd|drive|dr|lane|ln|parkway|pkwy|highway|hwy|court|ct|circle|loop|plaza|place|way|terrace|trail)\b(?!-)"
)
_YEAR_OR_DAY = when_used(r"(?:19|20)\d\d(?:[-/]\d\d?(?:[-/]\d\d?)?)?")
_PHONE = when_used(r"(?:1[-.])?(?:\d{3}[-.])?\d{3}[-.]\d{4}")
_MONTH_BEFORE = when_used(r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s*$", re.IGNORECASE)
_ANOTHERS = when_used(r"\b(?:po|p\.o\.|job|project|account|acct|order|contract|ext|phone|fax|check|ck|co)\b[\s.#:]{0,4}(?:no\.?|number)?[\s#:]{0,3}$", re.IGNORECASE)
# A number with no "invoice" before it: "Following up on RC-2212", "Harbor 55120".
_LOOSE = when_used(r"(?<![\w$€£.,/-])(?:[A-Za-z]{1,6}[-#]?\d{2,10}(?:-\d+)*|\d{4,12}(?:-\d+)*)(?![\w%]|[.,/]\d)")
# A line of a list: a bullet or a day first, maybe, then the number.
_DAY = r"(?:\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{4}-\d\d-\d\d|" + _MONTH + r"\.?\s{1,3}\d{1,2}(?:,?\s{1,3}\d{4})?(?!\d))"
_LINE_START = when_used(r"[\s>*•·–|-]{0,9}(?:\(?\d{1,2}[.)]\s{1,5})?(?:" + _DAY + r"[\s|,;:–-]{1,9})?(?:#\s?)?", re.IGNORECASE)
_MONEY = when_used(r"[$€£]\s?\d[\d,]*(?:\.\d\d)?|(?<![\d.,])\d[\d,]*\.\d\d(?![\d.])")
_DAY_ON_IT = when_used(_DAY, re.IGNORECASE)
# What may stand between a number and its amount ("55120 of 11/06/2026 for $2,310.00"), and what after an amount says
# that it is another's: a fee, a part of it, or a second figure.
_SAYS = when_used(
    r"[\s,:;(|=–-]{0,9}(?:(?:dated|due|from|of|on)?\s{0,3}" + _DAY + r"[\s,:;|–-]{0,9}){0,2}"
    r"(?:(?:for|is|was|at|of|in\s+the\s+amount\s+of|(?:the\s+)?(?:amount|total)(?:\s+(?:due|of|is))?|total(?:l?ing|s))[\s:]{1,4}){0,2}([$€£])\s?(\d[\d,]*(?:\.\d\d)?)(?![\d.,]*\d)",
    re.IGNORECASE,
)
_NOT_ITS_SUM = when_used(
    r"[\s)]{0,3}(?:(?:in|of|as|for)\s+)?(?:an?\s+|the\s+)?(?:late\s+(?:fee|charge|payment)|fees?|interest|penalt|finance|service\s+charge|short|credit|discount|retain|deposit|less|off\b|each|per\b|combined|altogether|together|/)|[ \t|,;/+–-]{1,9}(?:[$€£]\s?)?\d[\d,]*\.\d\d(?!\d)|[ \t|/+–-]{1,9}[$€£]",
    re.IGNORECASE,
)
# Another number right before it in the same list, with no amount of its own.
_ONE_BEFORE = when_used(r"(?<![\w.,/$€£-])[A-Z]{0,6}[-_]?(?!(?:19|20)\d\d\b)\d{3,}[A-Z]{0,3}\s{0,3}(?:[,&/–-]|and\b|or\b|to\b|through\b|plus\b)\s{0,3}(?:and\s{1,3})?#?$", re.IGNORECASE)
_APPS = when_used(r"\b(?:pay(?:ment)?[ -]?app(?:lication)?s?|draws?(?:\s+requests?)?)\s{0,3}(?:numbers?|nos?\.?|#)?\s{0,3}#?(\d{1,3}(?:\s{0,3}(?:,|&|and|,\s?and)\s{0,3}#?\d{1,3}){0,5})(?![\w%]|[-./]\d)", re.IGNORECASE)
_RANGE_FILLED = 6  # of a range, this many between its ends are looked for


_MOST = 100  # an email names more only when it is no question


@dataclass(frozen=True)
class Named:
    """An invoice an email names, as it writes it. ``sure``: it surely is one. ``says``: the amount it gives it.
    ``pieces``: the numbers a joined one can be made of, and ``joined``, how: "list" (it surely is those), "range" (the
    ends of one, with ``between``) or "unsure"; none of it holds when the whole is a number CloseDesk has.
    ``app``: a pay app by this number."""

    number: str
    sure: bool = True
    says: tuple[str, float] | None = None
    pieces: tuple[str, ...] = ()
    joined: str = ""
    between: tuple[str, ...] = ()
    app: int = 0


def same_number(number: str | None) -> str:
    """An invoice number as two people may write it: "INV-55120" and "55120" are one."""
    return _PLAIN_PREFIX.sub("", invoice_key(number) or "")


def _may_be_one(text: str, at: int, written: str) -> bool:
    """Whether what stands at ``at`` can be an invoice's number: not a year, a day, a phone, a count or a street's."""
    return (
        sum(ch.isdigit() for ch in written) >= (2 if written[0].isalpha() else 3)
        and not (_YEAR_OR_DAY.fullmatch(written) or _NO_ID.fullmatch(written) or _PHONE.fullmatch(written))
        and not _COUNTED.match(text, at + len(written))
    )


def listed(text: str) -> list[tuple[int, str, bool]]:
    """The numbers after "invoice" or "invoices", each with where it stands and whether it surely is one: every one of
    "invoices 55120 ($2,310.00) and 55163". Not a year, a date, or what is counted ("invoices 30 days past due"); and
    "invoice 1420 Riverside Drive" can be about the house."""
    found = []
    for word in _INVOICES_WORD.finditer(text):
        at, end = word.end(), min(len(text), word.end() + 400)
        while at < end:
            if between := _BETWEEN.match(text, at, end):
                at = between.end()
                continue
            if found and text[at] == "/":  # "RC-2207/RC-2212", "55120 / 55163": of one kind, and not the job after it
                nearer = re.compile(r"/\s?").match(text, at)
                after = _NUMBER.match(text, nearer.end(), end)
                if after and shape(after.group(0)) == shape(found[-1][1]) and not re.match(r"[ \t]+[A-Z][a-z]", text[after.end() : after.end() + 9]):
                    at = nearer.end()
                else:
                    break
            number = _NUMBER.match(text, at, end)
            if number is None or _COUNTED.match(text, number.end()):
                break
            if _may_be_one(text, at, number.group(0)):
                found.append((at, number.group(0), not _STREET.match(text, at)))
            at = number.end()
    return found


def shape(number: str) -> tuple[str, int]:
    """How a number is written: its letters, and how many digits it has."""
    letters = re.match(r"[A-Za-z]*", number).group(0).lower()
    return letters, sum(ch.isdigit() for ch in number)


def _in_lines(text: str) -> list[tuple[int, str]]:
    """The numbers of a list with a line for each ("55120 11/06/2026 $2,310.00", "- 55163"), in an email that speaks of
    invoices. A table's own heading says which column has them."""
    if not _INVOICES_WORD.search(text):
        return []
    found, at, column, spoken = [], 0, None, False
    for line in text.split("\n"):
        start, at = at, at + len(line) + 1
        cells = [(cell.start(), cell.group(0)) for cell in re.finditer(r"[^\t|]+", line) if cell.group(0).strip()]
        if len(cells) > 1 and not re.search(r"\d", line):
            heads = [n for n, (_at, cell) in enumerate(cells) if re.fullmatch(r"\s*(?:our\s+)?(?:invoice|inv|bill)\.?\s*(?:number|num|no|nr|id|#)?[.:]?\s*", cell, re.IGNORECASE)]
            column = (heads[0], len(cells)) if heads else column
        if column and len(cells) == column[1] and re.search(r"\d", line):
            begins, cell = cells[column[0]]
            first = begins + len(cell) - len(cell.lstrip(" #"))
        else:
            first = _LINE_START.match(line).end()
        number = _NUMBER.match(line, first)
        if number and _may_be_one(line, first, number.group(0)) and not _STREET.match(line, first):
            rest = line[number.end() :]
            alone = not re.search(r"\w", rest) and shape(number.group(0))[1] >= 4
            if _MONEY.search(rest) or _DAY_ON_IT.search(rest) or (alone and spoken):
                found.append((start + first, number.group(0)))
        spoken = spoken or bool(_INVOICES_WORD.search(line))
    return found


def _taken_apart(written: str) -> dict:
    """What a joined number can be made of: "55120/55163" is surely two, "55120-55122" a range or one number of its own,
    "55120/63" can't be told."""
    for joint in "/", "-":
        parts = written.split(joint)
        if joint == "-" and len(parts) in (3, 4) and parts[0].isalpha():  # "RC-2207-2210", "RC-2207-RC-2210"
            parts = [f"{parts[0]}-{parts[1]}", "-".join(parts[2:])]
        if len(parts) < 2 or parts[0].isalpha():
            continue
        lead = re.match(r"[A-Za-z]*[-_]?", parts[0]).group(0)
        parts = [part if part[:1].isalpha() or not lead else lead + part for part in parts]
        likely = [part for part in parts if shape(part)[1] >= 4 and not _YEAR_OR_DAY.fullmatch(part)]
        if len(likely) == len(parts) and len({shape(part) for part in parts}) == 1:
            if joint == "/":
                return {"pieces": tuple(parts), "joined": "list"}
            low, high = (int(re.sub(r"\D", "", part)) for part in (parts[0], parts[-1]))
            if len(parts) == 2 and 0 < high - low <= 200:
                digits = shape(parts[0])[1]
                between = tuple(f"{lead}{n:0{digits}}" for n in range(low + 1, high)) if high - low <= _RANGE_FILLED else ()
                return {"pieces": tuple(parts), "joined": "range", "between": between}
        if likely and joint == "/":
            return {"pieces": tuple(likely), "joined": "unsure"}
    return {}


def _amount_of(text: str, number: str) -> tuple[str, float] | None:
    """The amount an email gives an invoice, or None when it gives none, or it isn't sure which it is."""
    sums = set()
    for place in re.finditer(rf"(?<![A-Za-z0-9]){re.escape(number)}(?![A-Za-z0-9])", text, re.IGNORECASE):
        beside = _SAYS.match(text, place.end())
        if beside is None:
            continue
        if _NOT_ITS_SUM.match(text, beside.end()) or _ONE_BEFORE.search(text[max(0, place.start() - 40) : place.start()]):
            return None
        sums.add((beside.group(1), float(beside.group(2).replace(",", ""))))
    return sums.pop() if len(sums) == 1 else None


def read(text: str, *, loose: bool = True) -> list[Named]:
    """The invoices a text names, in its order. ``loose``: also numbers with no "invoice" before them, each only maybe
    an invoice's."""
    fields = extract_fields(text, as_of=date.today())
    credit = same_number(fields.credit_number)
    orders = {links.po_key(number) for number in fields.po_numbers}
    found: list[tuple[int, Named]] = []
    seen: set[str] = {credit, ""}
    apart: set[str] = set()

    def add(at: int, number: str, sure: bool) -> None:
        key = same_number(number)
        if key in seen or (not sure and key in apart) or len(found) >= _MOST:
            return
        seen.add(key)
        made_of = _taken_apart(number)
        apart.update(same_number(one) for one in made_of.get("pieces", ()))
        found.append((at, Named(number, sure, _amount_of(text, number), **made_of)))

    for at, number, sure in listed(text):
        add(at, number, sure)
    for at, number in _in_lines(text)[: 2 * _MOST]:
        if links.po_key(number) not in orders and same_number(number) not in apart:
            add(at, number, True)
    for number in fields.invoice_numbers:
        places = [match.start() for match in re.finditer(rf"(?<![A-Za-z0-9]){re.escape(number)}(?![A-Za-z0-9])", text, re.IGNORECASE)]
        if same_number(number) not in apart and not (places and all(_COUNTED.match(text, place + len(number)) for place in places)):
            add(places[0] if places else len(text), number, not (places and all(_STREET.match(text, place) for place in places)))
    for match in _APPS.finditer(text):
        for n in re.findall(r"\d+", match.group(1)):
            if int(n) and f"app {int(n)}" not in seen:
                seen.add(f"app {int(n)}")
                found.append((match.start(1), Named(f"Pay app {int(n)}", app=int(n))))
    for match in _LOOSE.finditer(text) if loose else ():
        if len(found) >= _MOST:
            break
        number, before = match.group(0), text[max(0, match.start() - 24) : match.start()]
        if links.po_key(number) in orders or not _may_be_one(text, match.start(), number) or _STREET.match(text, match.start()) or _MONTH_BEFORE.search(before) or _ANOTHERS.search(before):
            continue
        add(match.start(), number, number[0].isalpha() and _amount_of(text, number) is not None)
    return [one for _at, one in sorted(found, key=lambda pair: pair[0])]


def alone(one: Named, number: str) -> Named:
    """One of the numbers a joined one is made of. What it was said to be was said of them all."""
    return replace(one, number=number, says=None, pieces=(), joined="", between=())


def every_number(found: list[Named]) -> list[str]:
    """Every number these can mean, whole and taken apart, to look them all up at once."""
    return list(dict.fromkeys(number for one in found if not one.app for number in (one.number, *one.pieces, *one.between)))
