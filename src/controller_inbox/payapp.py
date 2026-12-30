"""A subcontractor's pay application (the AIA G702 with its G703, or a form of their own that says the same).

It is a bill for one month, and most of its figures are something else: the contract sum, the work done since the job
began, what was paid before. ``read`` finds its lines in a file's text and re-adds them; ``with_pay_app`` makes the
payment it asks for the file's amount; ``checks`` compares it with the pay app before it in the user's mail.

Nothing is guessed. The lines count as read only when they fit the form's own sums in exactly one way (completed, less
retainage, less previous certificates, is the payment due). A form is said not to add up only when it is the file's own
text, in the form's own words, with one figure printed on the row of every line. Anything else couldn't be read, and is
said to be. ``kept`` says what the retainage is of: a form of the sub's own can print this bill's beside gross billings.

Held mail is never read, compared or counted here (``known``).
"""

from __future__ import annotations

import copy
import re
from collections import defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from controller_inbox import company, trouble
from controller_inbox.documents import HIDDEN_TEXT_RE
from controller_inbox.models import ActionItem, ActionStatus, DocumentType, EmailRecord, ExtractedFields, Importance
from controller_inbox.money import fmt_money, symbol_for
from controller_inbox.patterns import plain_letters, when_used

if TYPE_CHECKING:
    from controller_inbox.config import Settings
    from controller_inbox.store import Store

SOURCE = "pay_app_rule"  # of the task to check one before it is paid

# --- Its lines ---------------------------------------------------------------------------------------------------

# The form's line number and how it is shown. The words are matched with spaces and cell bars taken out: OCR runs words
# together, and a narrow column breaks them over two rows.
LINES = (
    ("original", "1", "Original contract sum",
     r"original(?:sub)?contract(?:sum|amount|price|value)|(?<!revised)(?<!current)(?<!adjusted)(?<!original)(?:sub)?contractamount(?!todate)"),
    ("changes", "2", "Change orders", r"netchanges?by(?:changeorders?)?|approvedchange(?:order)?s?|changeorderstodate"),
    ("contract", "3", "Contract sum to date",
     r"contract(?:sum|amount|value|price)todate|(?:revised|adjusted|current)(?:sub)?contract(?:sum|amount|value|price)?"),
    ("done", "4", "Completed to date", r"totalcompleted(?:&|and)?(?:storedtodate|storedto|stored|todate)?|(?:total)?workcompletedtodate|completedtodate"),
    ("retainage", "5", "Retainage", r"(?:total)?ret(?:ainage|ention)"),
    ("earned", "6", "Earned less retainage", r"totalearnedless(?:total)?(?:ret(?:ainage|ention))?|(?:net|total)earned(?!less)|earnedlessret(?:ainage|ention)"),
    ("previous", "7", "Previous certificates",
     r"(?:less)?previous(?:certificate|payment|billing|application|lybilled|lypaid|lyinvoiced|lycertified)s?(?!(?:s?forpayment)?wereissued)"
     r"|lessprior(?:certificate|payment|billing|application)s?"),
    ("due", "8", "Current payment due",
     r"currentpaymentdue|currentamountdue|(?:total|amount|payment)due(?:for)?this(?:application|period|billing)|this(?:billing|payment)(?!period|application)"),
    ("balance", "9", "Balance to finish", r"balancetofinish(?:,?including)?(?:ret(?:ainage|ention))?"),
)
WORDS = tuple((key, number, label, when_used(words)) for key, number, label, words in LINES)
LABELS = {key: (number, label) for key, number, label, _words in LINES}
_SUMS = ("done", "retainage", "earned", "previous", "due")
_OF_THE_CONTRACT = ("original", "changes", "contract")
# "This billing" can be before the retainage: taken for the payment due only when the sums say so.
_DUE_ITSELF = when_used(r"currentpaymentdue|currentamountdue|due(?:for)?this")
# The words of the form itself. A form of the sub's own may mean another thing by "previously billed" (with the
# retainage, say): one of those is never said not to add up.
_FORM_WORDS = {
    "done": when_used(r"totalcompleted"), "retainage": when_used(r"ret(?:ainage|ention)"), "earned": when_used(r"earnedlessret(?:ainage|ention)|totalearnedlesstotal"),
    "previous": when_used(r"(?:previous|prior)certificate"), "due": when_used(r"currentpaymentdue"),
    "original": when_used(r"originalcontractsum"), "changes": when_used(r"netchange"), "contract": when_used(r"contractsumtodate"),
}
# What the words beside a retainage say it is of: this bill alone, or all the work so far.
_THIS_BILLS = when_used(r"this|current")
_ALL_HELD = when_used(r"todate|held")
_RATE = when_used(r"(?<![\d.])(\d{1,2}(?:\.\d{1,3})?) ?%")
# A workbook's text has the value behind the cell, 26800.055 where the sheet shows 26,800.06.
_PAST_CENTS = when_used(r"(?<![\w.,/-])\d{1,3}(?:,\d{3})+\.\d{3,}(?![\d%]| ?%)|(?<![\w.,/-])\d{1,12}\.\d{3,}(?![\d%]| ?%)")
_WORKBOOK = when_used(r"^\[sheet \"", re.M)

_NAMED = when_used(
    r"applicationforpayment|certificateforpayment|applicationandcertificate|(?:pay|payment)application|payapp(?![a-z])|g702|"
    r"progressbilling|currentpaymentdue|contractsumtodate|subcontractorinvoice"
)
_WAIVER = when_used(r"conditionalwaiver|waiverandrelease|waiveroflien|releaseoflien|releaseorwaiver")
_CONTINUED = when_used(r"\n[^\n]{0,30}continuation[ \t]{0,3}sheet[^\n]{0,80}\n", re.I)
_PAGE = when_used(r"^\[(?:page (\d{1,5})|sheet \"[^\"\n]*\"[^\]\n]*)\][ \t]*$", re.M)
_AS_SCAN = "read with OCR"  # how ``ocr`` heads the text of a scan
_PAGE_CHARS = 20_000  # the summary is one page; a page longer than this is something else, and only its start is looked at

_FIGURE = when_used(
    r"(?<![\w.,/-])(?P<sign>\(? ?[-\u2212]? ?\$? ?[-(\u2212]? ?)(?P<n>\d{1,3}(?:,\d{3})+(?:\.\d\d)?|\d{1,12}\.\d\d|0)(?![\w%/-]| ?%|[.,]\d)"
    r"|(?<=\|) ?\$? ?(?P<none>[-\u2013\u2014]) ?(?=\||\n|$)|(?P<nil>\$ ?[-\u2013\u2014](?=[ \n|]|$))"
)
# A whole number alone in its cell, as a workbook without cents has it.
_WHOLE = when_used(r"(?<=[|$])(?P<sign> ?\$? ?[-(\u2212]? ?)(?P<n>\d{1,9}) ?\)? ?(?=\||\n|$)")
_CELL = when_used(r"(?m)(^| \| )[A-Z]{1,3}\d{1,7}: ")
_PART_OF_RETAINAGE = when_used(r"\bstored\b|\bcompleted\b|^\W*[ab][.)]", re.I)

ZERO, CENT, ROUNDING = Decimal(0), Decimal("0.01"), Decimal(1)
# How far figures that were each rounded to the cent can be from each other's sums.
_CENTS_OFF = 2 * CENT


@dataclass
class _Label:
    key: str
    start: int
    end: int
    words: str
    figures: list[Decimal]  # after it, up to the next line's label
    row: list[Decimal]  # those on its own row
    beside: str  # what is printed around it, up to its first figure


def _squeezed(text: str) -> tuple[str, list[int]]:
    """The text in lower case without spaces and cell bars, and where each of its characters was."""
    kept = [(char, at) for at, char in enumerate(text.lower()) if not char.isspace() and char != "|"]
    return "".join(char for char, _at in kept), [at for _char, at in kept]


def _plain_rows(text: str) -> str:
    """A page's text with one space where there were several, without the names of cells ("D5: "), and without the
    column's name a table repeats before each of its values ("Summary: Current Payment Due")."""
    text = _CELL.sub(r"\1", re.sub(r"[ \t\xa0]+", " ", text.replace("(empty)", "").replace(": not listed", ": ")))
    heads: set[str] = set()
    rows = []
    for line in text.split("\n"):
        cells = line.split(" | ")
        for n, cell in enumerate(cells):
            while (at := cell.find(": ")) > 0 and cell[:at] in heads:
                cell = cell[at + 2 :]
            cells[n] = cell
        rows.append(" | ".join(cells))
        if len(cells) > 1 and len(heads) < 200:
            heads.update(cell for cell in line.split(" | ") if 1 < len(cell) < 90 and ": " not in cell)
    return "\n".join(rows)


def _less(sign: str, after: str) -> bool:
    """Whether a figure is below zero: "-5.00", "$-5.00", "(5.00)". A dash with a space after it only parts two things."""
    return bool(re.search(r"[-\u2212](?=\$|$)", sign)) or ("(" in sign and after.lstrip(" ")[:1] == ")")


def _figures(text: str) -> list[tuple[int, Decimal]]:
    found: dict[int, Decimal] = {}
    for match in _FIGURE.finditer(text):
        if match["n"] is None:
            found[match.start()] = ZERO
            continue
        value = Decimal(match["n"].replace(",", ""))
        found[match.start("n")] = -value if _less(match["sign"], text[match.end() : match.end() + 3]) else value
    for match in _WHOLE.finditer(text):
        value = Decimal(match["n"])
        found.setdefault(match.start("n"), -value if _less(match["sign"], text[match.end("n") : match.end("n") + 3]) else value)
    return sorted(found.items())


def _labels(text: str) -> list[_Label]:
    """The form's lines in a page, in the order they are printed, each with the figures that can be its own."""
    squeezed, at = _squeezed(text)
    spots = []
    for key, _number, _label, words in WORDS:
        for n, match in enumerate(words.finditer(squeezed)):
            if n == 12:
                break  # a page with more of them is no summary
            spots.append((at[match.start()], at[match.end() - 1] + 1, key, match.group()))
    # "Retainage" inside "total earned less retainage" is that line's word.
    spots = sorted(one for one in spots if not any(other[0] <= one[0] and one[1] <= other[1] and other[1] - other[0] > one[1] - one[0] for other in spots))
    figures = _figures(text)
    out = []
    for n, (start, end, key, words) in enumerate(spots):
        until = next((other[0] for other in spots[n + 1 :] if other[2] != key), len(text))
        row_end = text.find("\n", end) % (len(text) + 1)
        # "Less previous certificates (202,500.00)": what is taken off, not a figure below zero.
        mine = [(place, abs(value) if key in ("retainage", "previous") else value) for place, value in figures if end <= place < until]
        first = min(row_end, mine[0][0] if mine else row_end)
        beside = text[max(text.rfind("\n", 0, start) + 1, start - 12) : first]
        out.append(_Label(key, start, end, words, [value for _place, value in mine[:8]], [value for place, value in mine if place < row_end], beside))
    if any(one.key == "retainage" and one.words.startswith("total") and one.figures for one in out):
        out = [one for one in out if one.key != "retainage" or one.words.startswith("total")]
    return out


def _to_the_cent(text: str) -> str:
    """A workbook's text with its figures as the sheet shows them."""
    return _PAST_CENTS.sub(lambda match: f"{Decimal(match.group().replace(',', '')).quantize(CENT, ROUND_HALF_UP):,}", text)


def _is_a_waiver(text: str) -> bool:
    """Whether a page is the lien waiver that goes with a pay application, which names it and its sum: the waiver's words
    come before the form's own. "Enclosed: conditional waiver" under the payment due is the form."""
    head = re.sub(r"[\s|]+", "", text[:900].lower())
    waiver = _WAIVER.search(head)
    if waiver is None:
        return False
    before = {key for key, _number, _label, words in WORDS if words.search(head[: waiver.start()])}
    return not ("due" in before and len(before) > 2)


def _page(text: str, scan: bool) -> dict[str, Any] | None:
    """The form's lines on one page, or None when it holds no pay application's summary."""
    if not _NAMED.search(re.sub(r"[\s|]+", "", text.lower())) or _is_a_waiver(text):
        return None
    text = _plain_rows(_CONTINUED.split(f"\n{text}\n", maxsplit=1)[0])
    labels = _labels(text)
    by: dict[str, list[_Label]] = defaultdict(list)
    for one in labels:
        by[one.key].append(one)
    filled = {key for key, ones in by.items() if any(one.figures for one in ones)}
    # The payment due and another line; or, with the payment due unreadable, enough of the others.
    if not ("due" in filled and len(filled) > 1) and not (len(filled & {"contract", "done", "retainage", "earned", "previous"}) > 2):
        return None

    def values(key: str) -> list[Decimal]:
        # Any figure up to the next label can be the line's, but a zero only right after it: they are all over the form.
        return list(dict.fromkeys(value for one in by[key] for n, value in enumerate(one.figures) if value or not n))[:12]

    asked = list(dict.fromkeys(one.figures[0] for one in by["due"] if one.figures))
    itself = [one for one in by["due"] if one.figures and _DUE_ITSELF.search(one.words)]
    asked = asked if not itself else list(dict.fromkeys(one.figures[0] for one in itself))
    fits = _fits(by, asked, values) or ([] if scan else _fits(by, asked, values, _CENTS_OFF))
    three = _contract(values, by)
    summed = _summed(three, values, by, scan)
    if len(fits) == 1:
        lines = fits.pop()
        kept = _kept(lines, by, {value for _place, value in _figures(text)})
        if kept != "all" and lines.get("retainage"):
            lines.pop("earned")  # it isn't printed, and this isn't what it would come to
        return {"read": "all", "kept": kept, "summed": summed, "lines": {**three, **lines}}

    # One figure on a line's own row, wherever that line is printed.
    alone = {}
    for key, ones in by.items():
        rows = {value for one in ones for value in one.row}
        if len(rows) == 1 and all(len(one.row) == 1 or not one.figures for one in ones):
            alone[key] = rows.pop()
    if "due" in alone and not itself:
        alone.pop("due")
    read = "some"
    if alone.keys() >= set(_SUMS):
        short = _off(alone)
        if scan:
            read = "scan"
        elif all(_FORM_WORDS[key].search(one.words) for key in _SUMS for one in by[key]) and not _more_rows(text, by):
            read = "all" if short <= ROUNDING else "wrong"
    return {"read": read, "kept": "all" if read in ("all", "wrong") else "", "summed": summed, "lines": {key: value for key, value in alone.items() if key != "balance"}}


def _fits(by: dict[str, list[_Label]], asked: list[Decimal], values, off: Decimal = ZERO) -> list[dict[str, Decimal]]:
    """The ways the figures fit the form's sums, to within ``off``: completed less retainage is the earned, less previous
    the due."""
    found = []

    def printed(amount: Decimal, among: list[Decimal]) -> Decimal | None:
        return min((one for one in among if abs(one - amount) <= off), key=lambda one: abs(one - amount), default=None)

    earned = values("earned")
    for done in values("done"):
        for kept in values("retainage") or ([ZERO] if "retainage" not in by else []):
            left = printed(done - kept, earned) if earned else done - kept
            if abs(kept) > abs(done) or left is None:
                continue
            # Left blank, nothing was paid before. With no such line at all, that would be a guess.
            for before in values("previous") or ([ZERO] if "previous" in by else []):
                if (due := printed(left - before, asked)) is not None:
                    lines = {"done": done, "retainage": kept, "earned": left, "previous": before, "due": due}
                    if "retainage" not in by:
                        lines.pop("retainage")
                    if lines not in found:
                        found.append(lines)
    return found


def _kept(lines: dict[str, Decimal], by: dict[str, list[_Label]], printed: set[Decimal]) -> str:
    """Whether the retainage is "all" that is held so far or this "month"'s alone, beside gross billings before it: what
    was billed then has no retainage taken off. "" when the form doesn't tell."""
    kept, done, before = lines.get("retainage", ZERO), lines["done"], lines["previous"]
    if by["earned"] and any(one.figures for one in by["earned"]) or ("retainage" in lines and not before):
        return "all"
    if not kept:
        return ""
    if done - before in printed:  # "This billing 43,000.00": nobody takes a net figure from a gross one
        return "month"
    beside = [re.sub(r"[\s|]+", "", one.beside.lower()) for one in by["retainage"] if kept in one.figures]
    for said, words in (("month", _THIS_BILLS), ("all", _ALL_HELD)):
        if beside and all(words.search(one) for one in beside):
            return said
    rates = {Decimal(rate) / 100 for one in by["retainage"] if kept in one.figures for rate in _RATE.findall(one.beside)}
    fits = {said for rate in rates for said, of in (("month", done - before), ("all", done)) if abs(of * rate - kept) <= ROUNDING}
    return fits.pop() if len(fits) == 1 else ""


def _summed(three: dict[str, Decimal], values, by: dict[str, list[_Label]], scan: bool) -> str:
    """Whether line 1 plus line 2 is line 3: "ok", "wrong" (each was read for certain, and it isn't), "unread", or "" for
    a form that doesn't have them."""
    if not by["original"] or not by["contract"]:
        return ""
    if "original" not in three or "contract" not in three:
        return "unread"
    first, total = three["original"], three["contract"]
    if "changes" not in three:  # left blank, or not on the form: there was no change order
        return "ok" if first == total and not values("changes") else "unread"
    change = three["changes"]
    if abs(first + change - total) <= ROUNDING or abs(first - change - total) <= ROUNDING:  # "Deduct 2,000.00"
        return "ok"
    certain = not scan and all(len(values(key)) == 1 and all(_FORM_WORDS[key].search(one.words) for one in by[key]) for key in _OF_THE_CONTRACT)
    return "wrong" if certain else "unread"


def _contract(values, by: dict[str, list[_Label]]) -> dict[str, Decimal]:
    """Lines 1 to 3: the ones that add up, or else each that has only one figure beside it."""
    three = {(one, change, one + change) for one in values("original") for change in values("changes") if one + change in values("contract")}
    if len(three) == 1:
        return dict(zip(_OF_THE_CONTRACT, three.pop()))
    return {key: found.pop() for key in _OF_THE_CONTRACT if len(found := {value for one in by[key] for value in one.row}) == 1}


def _off(lines: dict[str, Any]) -> Decimal:
    """By how much the form's sums are out, the larger of the two."""
    done, kept, earned, before, due = (_exact(lines[key]) for key in _SUMS)
    return max(abs(done - kept - earned), abs(earned - before - due))


def _more_rows(text: str, by: dict[str, list[_Label]]) -> bool:
    """Whether a row between the work done and the payment due has a figure that is none of the lines (a tax, a charge
    back): the form's sum is then more than theirs."""
    start, end = by["done"][0].start, by["due"][-1].start
    spots = [(one.start, one.end) for ones in by.values() for one in ones]
    place = text.rfind("\n", 0, start) + 1
    for row in text[place:end].split("\n"):
        after = place + len(row) + 1
        if not any(a < after and b > place for a, b in spots) and _figures(row) and not _PART_OF_RETAINAGE.search(row):
            return True
        place = after
    return False


def _exact(value: Any) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


# --- What it says of itself --------------------------------------------------------------------------------------

_NUMBER_END = r"(?!\d|[/.,-]\d| ?%| days?\b)"
_NUMBER = when_used(
    r"(?<!this )\b(?:application|app\.?|billing|draw|requisition|subcontractor ?invoice)(?: ?for ?payment)? ?(?:number|num|no\.?|#)?[ :#|]{0,6}(?:no\.? ?)?0{0,3}(\d{1,3})" + _NUMBER_END,
    re.I,
)
# In a file's name or a subject: "Summit_PayApp-04.pdf", "Pay App #4", "PA2". Not a date ("Pay App 11-30-26").
_IN_NAME = when_used(
    r"(?<![a-z])(?:pay(?:ment)?[ _-]?app(?:lication)?s?|progress[ _-]?billing|pa)[ _-]{0,3}(?:number|num|no\.?|#)?[ _#-]{0,3}0{0,3}(\d{1,3})(?!\d|[-_./]\d|[ _]20\d\d)", re.I
)
_CONTRACT_NO = when_used(
    r"\b(?:(?:sub)?contract ?(?:number|no\.?|#)|(?:subcontract|commitment)(?: ?(?:number|no\.?|#))?)[ :#|]{1,6}(?=[\w.-]{0,20}\d)([A-Z0-9][\w.-]{2,20})(?![/\w,])", re.I
)
_JOB_NO = when_used(r"\b(?:project|job) ?(?:numbers?|nos?\.?|#)?[ :#|]{1,6}(\d{2,6}(?:-\d{2,5})?)(?![\d,./-])", re.I)
# Not "To contractor: Hollis Build": that is whom the subcontractor asks.
_BY = when_used(r"\b(?<!to )(?<!to \()(?:from(?: ?\(? ?(?:sub)?contractor ?\)?)?|(?:sub)?contractor) ?[:|][ :|]{0,4}([A-Z][^|\n:]{2,60})", re.I)
_BY_ENDS = when_used(r"\b(?:via\b|application|project|period|architect|by\b)", re.I)
_PERIOD = when_used(
    r"\bperiod ?(?:to|ending|end|thru|through)[ :|]{0,6}(?:(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?!\d)|(\d{4})-(\d{2})-(\d{2})|([A-Z][a-z]{2,8})\.? (\d{1,2}),? (\d{4}))", re.I
)
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def _period(text: str) -> str:
    match = _PERIOD.search(text)
    if match is None:
        return ""
    month, day, year, iso_year, iso_month, iso_day, name, name_day, name_year = match.groups()
    try:
        if iso_year:
            return date(int(iso_year), int(iso_month), int(iso_day)).isoformat()
        if name:
            return date(int(name_year), _MONTHS.index(plain_letters(name[:3])) + 1, int(name_day)).isoformat()
        return date(int(year) + (2000 if len(year) == 2 else 0), int(month), int(day)).isoformat()
    except ValueError:
        return ""


def _by(text: str) -> str:
    """The subcontractor's name, as the form prints it beside "From" or "Contractor"."""
    from controller_inbox.invoices import _name

    for match in _BY.finditer(text):
        if name := _name(_BY_ENDS.split(match.group(1))[0]):
            return name
    return ""


def number_in(name: str) -> int | None:
    """The pay app's number in a file's name or a subject."""
    match = _IN_NAME.search(name or "")
    return int(match.group(1)) or None if match else None


@lru_cache(maxsize=48)
def _read(text: str) -> dict[str, Any] | None:
    if not _NAMED.search(re.sub(r"[\s|]+", "", text.lower())):
        return None
    marks = list(_PAGE.finditer(text))
    pages = [(mark.group(1), text[mark.end() : after.start() if after else len(text)]) for mark, after in zip(marks, [*marks[1:], None])] or [(None, text)]
    scan, workbook = _AS_SCAN in text[:400], bool(_WORKBOOK.search(text))
    found = []
    for number, page in pages[:200]:
        page = _to_the_cent(page[:_PAGE_CHARS]) if workbook else page[:_PAGE_CHARS]
        if (one := _page(page, scan)) is None:
            continue
        head = _plain_rows(page[:6000])
        numbered = _NUMBER.search(head)
        found.append({
            "n": int(numbered.group(1)) or None if numbered else None, "named": None, "period": _period(head), "by": _by(head),
            "contract": next((match.group(1).rstrip(".-") for match in _CONTRACT_NO.finditer(head)), ""),
            "job": list(dict.fromkeys(match.group(1) for match in _JOB_NO.finditer(head)))[:3],
            "page": int(number) if number else None, "scan": scan, "several": 0,
            "read": one["read"], "kept": one["kept"], "summed": one["summed"], "lines": {key: float(value) for key, value in one["lines"].items()},
        })
    if not found:
        return None
    best = min(found, key=lambda one: ("all", "wrong", "scan", "some").index(one["read"]))
    asks = {one["lines"]["due"] for one in found if "due" in one["lines"]}
    if len(asks) > 1:  # two subcontractors' in one file, or last month's behind this one's
        return {**best, "n": None, "page": None, "period": "", "read": "some", "kept": "", "summed": "", "lines": {}, "several": len(asks)}
    return best


def read(text: str) -> dict[str, Any] | None:
    """The pay application in a file's text, or None when it holds none (a lien waiver, a blank form, an invoice that
    names one). ``read`` says how well its lines were read: "all" (they fit the form's sums), "wrong" (each was read for
    certain and they don't), "scan" (a scan whose figures don't fit as read) or "some"."""
    found = _read(HIDDEN_TEXT_RE.sub("", text or ""))  # words hidden in a Word document are no figures of it
    return copy.deepcopy(found) if found else None


_ONLY_WHICH = when_used(r"(?:pay|app(?:lication)?|pa|no|[-_#. ])*0{0,6}(\d{1,3})", re.I)


def with_pay_app(fields: ExtractedFields, filename: str, text: str) -> ExtractedFields:
    """A file's fields, with the payment it asks for as its amount when it is a pay application. No figure is given
    when that line couldn't be read: its largest one is the contract."""
    app = read(text)
    if app is None:
        return replace(fields, pay_app={}) if fields.pay_app else fields
    name = number_in(filename)
    if app["n"] is None and not app["several"]:
        app["n"] = name
    elif name and name != app["n"]:
        app["named"] = name
    due = app["lines"].get("due")
    own = {str(app["n"]), str(name)}
    return replace(
        fields,
        pay_app=app,
        payable=due,
        amounts=fields.amounts if due is None else [due, *(amount for amount in fields.amounts if amount != due)][:8],
        not_owed=[amount for amount in fields.amounts if amount != due],
        # "Subcontractor Invoice #4": which month's it is, not an invoice's own number.
        invoice_numbers=[number for number in fields.invoice_numbers if not ((only := _ONLY_WHICH.fullmatch(number)) and only.group(1) in own)],
        credit_number="",
    )


def label(app: dict[str, Any] | None) -> str:
    """"pay app 4", or "pay app" with no number read; "" for no pay app."""
    return "" if not app else f"pay app {app['n']}" if app.get("n") else "pay app"


def titled(app: dict[str, Any] | None) -> str:
    said = label(app)
    return said[:1].upper() + said[1:]


def percent(app: dict[str, Any]) -> str:
    """The retainage held as a share of the work done: "10%", "7.5%". "" when it is this bill's alone, or that can't be told."""
    share = _share(app)
    return "" if share is None else f"{share:.1f}".removesuffix(".0") + "%"


def _share(app: dict[str, Any]) -> Decimal | None:
    lines = app.get("lines") or {}
    if app.get("read") not in ("all", "wrong") or app.get("kept", "all") != "all" or "retainage" not in lines or not lines.get("done"):
        return None
    return _exact(lines["retainage"]) / _exact(lines["done"]) * 100


def is_ours(app: dict[str, Any] | None, domains: Iterable[str]) -> bool:
    """Whether the contractor who asks to be paid is the user's own company (its mail domains), whose pay app to the
    owner is no bill. Only on six letters or more: "Summit Electrical" isn't summitbuilders.example."""
    name = _plain(app["by"]) if app else ""
    stems = (re.sub(r"[^a-z0-9]", "", domain.lower().split(".")[0]) for domain in domains)
    return any(min(len(name), len(stem)) >= 6 and (name.startswith(stem) or stem.startswith(name)) for stem in stems)


def _plain(name: str) -> str:
    from controller_inbox.invoices import _plain as plain

    return plain(name or "")


# --- The one before it -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class PayApp:
    """One pay application of a stored email."""

    email_id: str
    file: int  # which of the email's files it is, from 1
    key: str  # its file's contents
    name: str
    sender: str
    from_us: bool  # a colleague passed it on: whose it is, only the form says
    who: str
    received_at: str
    day: str  # the day that was, here
    currency: str
    app: dict[str, Any]

    @property
    def n(self) -> int | None:
        return self.app.get("n")

    @property
    def lines(self) -> dict[str, float]:
        return self.app.get("lines") or {}

    @property
    def sure(self) -> bool:
        return self.app.get("read") in ("all", "wrong")

    @property
    def holds(self) -> bool:
        """Whether its retainage is known to be all that is held so far."""
        return self.sure and self.app.get("kept", "all") == "all" and "retainage" in self.lines

    @property
    def came(self) -> str:
        """"Dec 21"."""
        return f"{date.fromisoformat(self.day):%b} {date.fromisoformat(self.day).day}" if self.day else ""

    def money(self, amount: Any) -> str:
        return fmt_money(amount, symbol=symbol_for(self.currency))


# Services that send many subcontractors' pay apps from one address.
_SENT_FOR_OTHERS = when_used(r"(?:^|[@.])(?:procore|procoretech|texturacorp|textura|gcpay|docusign|buildertrend|bill|sitecapture|dropbox|adobesign|echosign)\.(?:com|net)$")


def of(email: EmailRecord, settings: Settings, *, ours: Collection[str], hidden: Iterable[str] = ()) -> list[PayApp]:
    """The pay applications an email brings, without the files ``hidden`` (those of a held email it passes on).
    ``ours``: the user's own company's domains (company.py)."""
    from controller_inbox.actions import received_day

    out = []
    day = received_day(email.received_at, settings.tz, fallback=None) if email.received_at else None
    for n, att in enumerate(email.attachments, start=1):
        app = att.extracted_fields.pay_app
        if not app or att.document_type != DocumentType.AP_INVOICE or att.id in hidden:
            continue
        if app.get("n") is None and not app.get("several"):
            app = {**app, "n": number_in(email.subject)}
        sender = (email.sender_email or "").lower()
        out.append(PayApp(
            email.id, n, att.sha256 or att.id, att.filename.rsplit(" › ", 1)[-1], sender,
            not sender or company.colleague(email, ours) is not False,  # or may be one: then only the form says, too
            app.get("by") or email.sender_name or sender or "Not read", email.received_at or "",
            day.isoformat() if day else "", att.extracted_fields.currency_of(app["lines"].get("due")), app,
        ))
    return out


def known(store: Store, settings: Settings, *, near=None) -> list[PayApp]:
    """Every pay application in the mail, done or not, newest first. Mail held as possible payment fraud isn't read, nor
    its files where another email passes them on."""
    from controller_inbox import fraud

    out: list[PayApp] = []
    emails = store.get_emails(store.pay_app_emails())
    near = near or (fraud.held_neighbours(store) if emails else None)
    marks = store.bill_marks(list(emails))
    ours = company.ours(store, settings) if emails else ()
    for email in emails.values():
        try:
            if fraud.attachments_locked(email) or _no_bill(email):
                continue
            mine = of(email, settings, ours=ours, hidden=fraud.held_files(store, email, near=near))
        except Exception as exc:
            trouble.in_one_email(email.id, exc)
            continue  # its files may be a held email's: none of them is taken for a pay app
        out += [one for one in mine if marks.get(email.id, {}).get(one.key, {}).get("mark") != "not_bill"]
    return sorted(out, key=lambda one: one.received_at, reverse=True)


def _no_bill(email: EmailRecord) -> bool:
    """Whether you said yourself that the email is something else ("our own pay app")."""
    from controller_inbox.reading import is_corrected

    return is_corrected(email) and email.category not in (
        DocumentType.AP_INVOICE, DocumentType.MIXED, DocumentType.APPROVAL_REQUEST, DocumentType.WIRE_ACH_REQUEST
    )


def _same_sender(a: PayApp, b: PayApp) -> bool:
    """Whether two are one subcontractor's: the name on both forms, or, with none on one of them, where they came from."""
    from controller_inbox import fraud

    one, other = sorted((_plain(a.app.get("by") or ""), _plain(b.app.get("by") or "")), key=len)
    if one and other:
        return one == other or (len(one) >= 6 and other.startswith(one))
    if a.from_us or b.from_us or _SENT_FOR_OTHERS.search(a.sender):
        return False
    domain = a.sender.rpartition("@")[2]
    return a.sender == b.sender or (domain not in fraud.FREEMAIL and domain == b.sender.rpartition("@")[2])


def same_contract(a: PayApp, b: PayApp) -> bool:
    """Whether two pay apps are for one contract: its number on both, or its original sum to the cent, or, when that
    isn't read on one, the job's number. Change orders can be rolled into line 1: for the same job, one's original sum is
    then the other's sum to date. Anything that says otherwise, or nothing to go by, is no."""
    if a.currency != b.currency or not _same_sender(a, b):
        return False
    numbers = [re.sub(r"[^a-z0-9]", "", (one.app.get("contract") or "").lower()) for one in (a, b)]
    if all(numbers):
        return numbers[0] == numbers[1]
    jobs = [set(one.app.get("job") or []) for one in (a, b)]
    if all(jobs) and not jobs[0] & jobs[1]:
        return False
    sums = [one.lines.get("original") for one in (a, b)]
    if None not in sums:
        either = [{amount for key in ("original", "contract") if (amount := one.lines.get(key))} for one in (a, b)]
        return sums[0] == sums[1] or bool(all(jobs) and either[0] & either[1])
    return bool(all(jobs))


def _same_job(a: PayApp, b: PayApp) -> bool:
    """Whether two are the same subcontractor's for the same job, whatever contract each is for."""
    return a.currency == b.currency and bool(set(a.app.get("job") or []) & set(b.app.get("job") or [])) and _same_sender(a, b)


def replaced_by(mine: PayApp, others: list[PayApp]) -> PayApp | None:
    """The newest pay app of the same number and contract that asks for another amount, sent after this one: a revised
    one takes its place. None when there is none."""
    later = [one for one in others if mine.n and one.n == mine.n and one.received_at > mine.received_at and "due" in one.lines
             and one.lines["due"] != mine.lines.get("due") and same_contract(mine, one)]
    return max(later, key=lambda one: one.received_at, default=None)


def checks(mine: PayApp, others: list[PayApp]) -> list[dict[str, Any]]:
    """What re-adding a pay app and comparing it with the one before says, what fails first: {"level", "text"} with
    "wrong" (to check before it is paid), "look", "ok" or "none" (nothing to compare with). "short" says a wrong one in a
    few words, "note" adds to it, and "email_id" is the pay app it was compared with (named as in "named")."""
    app, lines = mine.app, mine.lines
    if not mine.sure:
        return []
    out: list[dict[str, Any]] = []

    def say(level: str, text: str, **more: Any) -> None:
        out.append({"level": level, "text": text, "short": "", "note": "", "email_id": "", "named": "", **more})

    if (newer := replaced_by(mine, others)) is not None:
        named = f"{label(newer.app)}{f' of {newer.came}' if newer.came else ''}"
        say("wrong", f"Replaced by the {named}, which asks for {newer.money(newer.lines['due'])}", short="a newer one replaced it", email_id=newer.email_id, named=named)
    value = {key: _exact(amount) for key, amount in lines.items()}
    summed = app.get("summed", "")
    if summed == "wrong":
        say("wrong", f"Doesn't add up: line 1 plus line 2 comes to {mine.money(value['original'] + value['changes'])}, but line 3 says {mine.money(value['contract'])}.",
            short="it doesn't add up")
    off = _off(value) if value.keys() >= set(_SUMS) else ZERO
    if app["read"] == "wrong":
        for less, second, total in (("done", "retainage", "earned"), ("earned", "previous", "due")):
            if abs(value[less] - value[second] - value[total]) > ROUNDING:
                say("wrong", f"Doesn't add up: line {LABELS[less][0]} less line {LABELS[second][0]} comes to {mine.money(value[less] - value[second])}, "
                    f"but line {LABELS[total][0]} says {mine.money(value[total])}.", short="it doesn't add up")
    else:
        say("ok", ("Lines 4 to 8 add up" if summed in ("wrong", "unread") else "Adds up") + (f", but for {mine.money(off)} of rounding" if off else ""))
    if summed == "unread":
        say("none", "Lines 1 to 3 couldn't be read for certain, so whether line 1 plus line 2 is line 3 wasn't checked.")

    before = [one for one in others if one.n and mine.n and one.n == mine.n - 1 and one.key != mine.key and same_contract(mine, one)]
    if app.get("named"):
        say("none", f"The form says pay app {mine.n or '(no number)'} and its file name says {app['named']}, so it wasn't compared with an earlier one.")
    elif not mine.n:
        say("none", "No number was read on this pay app, so it wasn't compared with an earlier one.")
    elif mine.n == 1:
        say("none", "This is pay app 1, so there is none before it to compare with.")
    elif not before:
        text, link = f"Pay app {mine.n - 1} for this contract wasn't found in your mail, so line 7 wasn't compared.", {}
        if near := next((one for one in others if one.n == mine.n - 1 and "original" in one.lines and _same_job(mine, one)), None):
            text += f" There is a pay app {near.n} for the same job, with another original contract sum ({near.money(near.lines['original'])})."
            link = {"email_id": near.email_id, "named": f"a pay app {near.n} for the same job"}
        say("none", text, **link)
    elif "previous" in value:
        _compare(mine, value, before, say)
    if app["read"] == "all" and "contract" in value and value["done"] > value["contract"]:
        say("look", f"Completed to date is {mine.money(value['done'] - value['contract'])} more than the contract sum")
    return sorted(out, key=lambda one: ("wrong", "look", "ok", "none").index(one["level"]))


def _compare(mine: PayApp, value: dict[str, Decimal], before: list[PayApp], say) -> None:
    """Line 7 against line 6 of the pay app before, the newest of them when it was sent more than once (revised)."""
    from controller_inbox.clock import day_words

    name = f"pay app {mine.n - 1}"
    read = [one for one in before if one.app["read"] == "all"]
    if not read:
        why = "doesn't add up itself" if any(one.app["read"] == "wrong" for one in before) else "is in your mail, but its lines couldn't be read"
        say("none", f"Pay app {mine.n - 1} {why}, so line 7 wasn't compared.", email_id=before[0].email_id, named=f"Pay app {mine.n - 1}")
        return
    last = max(read, key=lambda one: one.received_at)
    link = {"email_id": last.email_id, "named": name}
    # With no retainage on either, what was billed before is the same before and after it.
    doubted = next((one for one in (mine, last) if one.app.get("kept", "all") != "all"), None)
    if doubted is not None and (mine.lines.get("retainage") or last.lines.get("retainage")):
        whose = "this form" if doubted is mine else name
        why = f"What {whose} says was billed is before retainage" if doubted.app.get("kept") == "month" else f"It can't be told whether what {whose} says was billed is before or after retainage"
        say("none", f"{why}, so line 7 wasn't compared{f' with {name}' if doubted is mine else ''}.", **link)
    else:
        differs = value["previous"] - _exact(last.lines["earned"])
        if abs(differs) <= ROUNDING:
            when = day_words(last.day) if last.day else ""
            say("ok", f"Line 7 matches {name}{f' ({when})' if when else ''}{f', but for {mine.money(abs(differs))} of rounding' if differs else ''}", **link)
        else:
            older = any(abs(value["previous"] - _exact(one.lines["earned"])) <= ROUNDING for one in read if "earned" in one.lines)
            say("wrong", f"Line 7 says {mine.money(value['previous'])} was certified before, but {name} came to {mine.money(last.lines['earned'])} (its line 6). "
                f"This payment may be {mine.money(abs(differs))} too {'high' if differs < 0 else 'low'}.", short=f"line 7 doesn't match {name}",
                note=f"Line 7 is what {name} came to before it was revised." if older else f"If {name} was cut or revised, line 7 can still be right.", **link)
    share, was = _share(mine.app), _share(last.app)
    if share is not None and was is not None and was - share >= Decimal("0.5"):
        say("look", f"Retainage went from {percent(last.app)} to {percent(mine.app)} since {name}", **link)
    if "contract" in value and "contract" in last.lines and (change := value["contract"] - _exact(last.lines["contract"])):
        say("look", f"Contract sum is {'up' if change > 0 else 'down'} {mine.money(abs(change))} since {name}", **link)


# --- The email's card --------------------------------------------------------------------------------------------


def _day(iso: str) -> str:
    try:
        day = date.fromisoformat(iso)
    except ValueError:
        return ""
    return f"{day:%b} {day.day}, {day.year}"


def view(store: Store, settings: Settings, email: EmailRecord) -> list[dict[str, Any]]:
    """The email's pay apps as both views show them; none for held mail, or a held file inside another email."""
    from controller_inbox import fraud

    if fraud.attachments_locked(email) or not any(att.extracted_fields.pay_app for att in email.attachments):
        return []
    mine = of(email, settings, ours=company.ours(store, settings), hidden=fraud.held_files(store, email))
    others = known(store, settings) if mine else []
    return [_card(one, others, email.attachments[one.file - 1].extracted_fields, len(mine) > 1) for one in mine]


def _card(one: PayApp, others: list[PayApp], fields: ExtractedFields, several: bool) -> dict[str, Any]:
    app = one.app
    said = []
    if one.sure:
        said.append(f"This payment {one.money(one.lines['due'])}")
        if held := retainage_label(app, one.currency):
            said.append(f"r{held[1:]}")
    trouble, notes = "", []
    if one.sure and one.lines.get("retainage") and not one.holds:
        notes.append("The retainage is only what this bill holds back, so the retainage held in all isn't shown." if app.get("kept") == "month"
                     else "It can't be told whether the retainage is this bill's alone or all that is held, so it isn't counted as held.")
    if app.get("several"):
        trouble = f"This file holds {app['several']} pay apps with different amounts, so none was taken. Open it to see."
    elif app["read"] == "scan":
        trouble = "The lines don't add up as read. This is a scan, so a digit may be misread: check it on the page."
    elif app["read"] == "some":
        trouble = "Couldn't read all the lines, so nothing was checked."
        missing = [LABELS[key][1].lower() for key in ("done", "retainage", "previous", "due") if key not in one.lines]
        if missing:
            notes.append(f"Not read: {', '.join(missing)}.")
    if trouble and not app.get("several"):
        notes.append("Fix a figure on the page, or use Teach a field to show the total. The checks then run again.")
    shown = (fields.taught.get("total") or {}).get("value")
    if shown and "due" in one.lines and _exact(shown) != _exact(one.lines["due"]):
        notes.append(f"You showed {one.money(float(shown))} as the total; line 8 reads {one.money(one.lines['due'])}.")
    rows = [
        {"key": key, "line": number, "label": name + (" on this bill" if key == "retainage" and app.get("kept") == "month" else "") + (f" ({percent(app)})" if key == "retainage" and percent(app) else ""), "value": one.money(one.lines[key])}
        for key, number, name, _words in LINES
        if key in one.lines
    ]
    return {
        "title": titled(app) + (f" · {app.get('contract') or (app.get('job') or [''])[0]}".rstrip(" ·") if several else ""),
        "file": one.file, "name": one.name, "several": several, "period": f"Period to {day}" if (day := _day(app.get("period") or "")) else "",
        "page": app.get("page"), "said": " · ".join(said), "lines": rows, "trouble": trouble, "notes": notes, "checks": checks(one, others),
    }


def retainage_label(app: dict[str, Any] | None, currency: str = "") -> str:
    """"Retainage held $26,800.00 (10%)"; "" when none is, or it wasn't read for certain."""
    kept = (app or {}).get("lines", {}).get("retainage")
    return f"Retainage held {fmt_money(kept, symbol=symbol_for(currency))} ({percent(app)})" if app and kept and percent(app) else ""


# --- The task to check one ---------------------------------------------------------------------------------------


def _wrong(one: PayApp, others: list[PayApp]) -> tuple[str, str] | None:
    """The task a pay app that fails a check gets: its title, and why."""
    if replaced_by(one, others) is not None:
        return None
    failed = [check for check in checks(one, others) if check["level"] == "wrong"]
    if not failed:
        return None
    shorts = list(dict.fromkeys(check["short"] for check in failed))
    return f"Check {label(one.app)} before paying: {' and '.join(shorts)}", " ".join(part for check in failed for part in (check["text"], check["note"]) if part)


def settle(store: Store, settings: Settings, email: EmailRecord, *, now: datetime | None = None) -> None:
    """Make, or take away, the task to check a pay app, on this email and on those with the next pay app of the same
    contract: the mail isn't always read in the order it was sent. What the user did with such a task stays."""
    pay_app = any(att.extracted_fields.pay_app for att in email.attachments)
    mine = of(email, settings, ours=company.ours(store, settings)) if pay_app else []  # held or not: the ones after it follow a hold too
    if not mine:
        if any(item.source == SOURCE and item.status == ActionStatus.OPEN for item in email.actions):
            store.drop_open_tasks(email.id, source=SOURCE)
        return
    now = now or datetime.now(timezone.utc)
    while True:
        said = store.said_by_user()
        every = known(store, settings)
        # Those with the next pay app, and another copy of this one: what it was compared with, or what replaces it, is here now.
        after = {one.email_id for one in every if one.n and any(own.n in (one.n - 1, one.n) and same_contract(own, one) for own in mine if own.n)}
        for email_id in {email.id, *after}:
            here = [one for one in every if one.email_id == email_id]
            wanted = [(one.key, *task) for one in here if (task := _wrong(one, every))]
            newer = {one.key: by for one in here if (by := replaced_by(one, every)) is not None}
            if not _set_tasks(store, email_id, wanted, newer, now, now.astimezone(settings.tz).date(), said):
                break
        else:
            return


_NOT_THIS = when_used(r"Don't enter (.*): replaced by the one of [A-Z][a-z]{2} \d{1,2}")
_WHICH_NEWER = when_used(r"^Replaced by [^\n]{1,80}? for [^\n]{1,40}? \(it came [A-Z][a-z]{2} \d{1,2}\)\. ")


def _entered(item: ActionItem, newer: PayApp | None) -> tuple[str, str]:
    """The title and detail of the task to enter a pay app: that a newer one replaced it, for as long as one does."""
    was = _NOT_THIS.fullmatch(item.title)
    title, detail = f"Code and enter {was.group(1)}" if was else item.title, _WHICH_NEWER.sub("", item.detail or "")
    if newer is None or not newer.came or not title.startswith("Code and enter "):
        return title, detail
    title = f"Don't enter {title.removeprefix('Code and enter ')[:130]}: replaced by the one of {newer.came}"
    return title, f"Replaced by {label(newer.app)} for {newer.money(newer.lines['due'])} (it came {newer.came}). {detail}"[:500]


def _set_tasks(store: Store, email_id: str, wanted: list[tuple[str, str, str]], newer: dict[str, PayApp], now: datetime, today: date, said: str) -> bool:
    """False, with nothing changed, when the user reported, trusted or corrected something since ``said``: what is wanted
    was worked out before that, and an email held meanwhile must get no task to pay by."""
    from controller_inbox.fraud import attachments_locked

    with store.transaction() as conn:
        if store.said_by_user(conn=conn) != said:
            return False
        email = store.get_email(email_id, conn=conn)
        if email is None:
            return True
        done = store.bill_marks([email_id]).get(email_id, {})
        wanted = [one for one in wanted if one[0] not in done]
        if attachments_locked(email):  # held since: nothing to check before paying it
            wanted = []
        had = [item for item in email.actions if item.source == SOURCE]
        titles = {title.lower() for _key, title, _why in wanted}
        kept = [item for item in had if item.status != ActionStatus.OPEN or item.title.lower() in titles]
        there = {item.title.lower() for item in kept}
        new = [] if store.is_done(email_id) else [
            ActionItem(
                id=f"{email_id}:payapp:{n}:{now.timestamp():.0f}", email_id=email_id, title=title[:180], detail=why[:500], due_date=today.isoformat(),
                priority=Importance.HIGH, status=ActionStatus.OPEN, source=SOURCE, created_at=now.replace(microsecond=0).isoformat(),
                bill=key,  # closed with the bill, and opened again with it
            )
            for n, (key, title, why) in enumerate(wanted)
            if title.lower() not in there
        ]
        said_anew = False
        for item in email.actions:
            if item.source == "invoice" and item.bill and item.status == ActionStatus.OPEN and (now_said := _entered(item, newer.get(item.bill))) != (item.title, item.detail):
                (item.title, item.detail), said_anew = now_said, True
        if len(kept) == len(had) and not new and not said_anew:
            return True
        email.actions = [*kept, *new, *(item for item in email.actions if item.source != SOURCE)]
        store.upsert_email(email, conn=conn)
        return True


# --- Retainage held ----------------------------------------------------------------------------------------------

RETAINAGE_DAYS = 365


def _newest(apps: list[PayApp]) -> PayApp:
    """The newest pay app of a contract: the highest number, and of one number the last sent. One without a number
    ("FINAL") is the newest when it came after that, unless its own period ended before."""
    numbered = max((one for one in apps if one.n), key=lambda one: (one.n, one.received_at), default=None)
    loose = max((one for one in apps if not one.n), key=lambda one: one.received_at, default=None)
    if numbered is None or loose is None:
        return numbered or loose
    ended = [one.app.get("period") or "" for one in (loose, numbered)]
    return loose if loose.received_at > numbered.received_at and not (all(ended) and ended[0] < ended[1]) else numbered


def _older(after: PayApp, newest: PayApp) -> str:
    """Why the retainage is not from the newest pay app, ``after``."""
    why = "couldn't be read" if not after.sure else "only says what that bill holds back" if after.lines.get("retainage") else "says nothing of what is held"
    return f"{titled(after.app) if after.n else 'A newer pay app without a number'} {why}, so this is from {label(newest.app)}"


def retainage(every: list[PayApp], today: date) -> dict[str, Any]:
    """What the pay apps of the last 12 months say is held back, from the newest read one of each contract. One that
    says nothing of which contract it is for is left out and counted (``left_out``): it may be another month of one here.
    So is a contract whose pay apps only say what each bill holds back (``by_bill``)."""
    since = (today - timedelta(days=RETAINAGE_DAYS)).isoformat()
    groups: list[list[PayApp]] = []
    left_out = by_bill = 0
    for one in every:  # newest first
        if one.day < since:
            continue
        if not (one.app.get("contract") or one.app.get("job") or "original" in one.lines):
            left_out += bool(one.sure and one.lines.get("retainage"))
            continue
        group = next((group for group in groups if any(same_contract(one, other) for other in group[:6])), None)
        if group is None:
            groups.append([one])
        else:
            group.append(one)
    rows, sums = [], defaultdict(Decimal)
    for group in groups:
        read = [one for one in group if one.holds]
        if not read:
            by_bill += any(one.sure and one.lines.get("retainage") for one in group)
            continue
        newest = _newest(read)
        if not newest.lines["retainage"]:
            continue
        after = next((one for one in group if not one.holds and one is _newest([one, newest]) and (one.n != newest.n or one.n is None)), None)
        sums[newest.currency] += _exact(newest.lines["retainage"])
        rows.append({
            "id": newest.email_id, "vendor": newest.who, "contract": newest.app.get("contract") or (newest.app.get("job") or [""])[0],
            "pay_app": titled(newest.app), "period": day if (day := _day(newest.app.get("period") or "")) else "",
            "amount": newest.lines["retainage"], "amount_label": newest.money(newest.lines["retainage"]), "percent": percent(newest.app),
            "note": _older(after, newest) if after is not None else "",
            "_one": newest,
        })
    rows.sort(key=lambda row: (-row["amount"], row["vendor"].lower()))
    for row in rows:  # said once the rows are all here, and told apart from them again
        twin = next((other for other in rows if other is not row and _same_job(row["_one"], other["_one"])), None)
        if twin is not None and not row["note"]:
            row["note"] = f"Another contract sum than {label(twin['_one'].app)} for the same job: look whether both are one contract"
    for row in rows:
        row.pop("_one")
    subs = len({_plain(row["vendor"]) for row in rows})
    total = " + ".join(fmt_money(sums[currency], symbol=symbol_for(currency)) for currency in sorted(sums))
    left = f" {left_out} more {'does' if left_out == 1 else 'do'}n't say which contract {'it is' if left_out == 1 else 'they are'} for, so {'it is' if left_out == 1 else 'they are'} left out." if left_out else ""
    if by_bill:
        left += f" {by_bill} more only {'says' if by_bill == 1 else 'say'} what each bill holds back, so {'it is' if by_bill == 1 else 'they are'} left out."
    return {
        "rows": rows,
        "title": f"Retainage held: {total} from {subs} subcontractor{'' if subs == 1 else 's'}" if rows else "",
        "about": f"From each one's newest pay app in your mail in the last 12 months. It is what the pay apps say, not your ledger.{left}",
    }
