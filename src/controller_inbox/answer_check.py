"""Check a chat answer's numbers and page/cell citations against what the model was given.

Small local models copy most figures correctly but get arithmetic and page numbers wrong
now and then. After the answer is written:

- a number that isn't in the emails, files, tool results or question is flagged, unless it works
  out from figures that are (the budget and actual on the lines above it, a list or a table column);
  when the sentence says it was worked out from the figures beside it, it is recomputed and
  corrected. A number that is in that material is never changed;
- "page N" or a cell like Summary!B12 or "cell B12" is corrected when the figures in that
  sentence are not on the cited page or in the cited cell but on one other page or cell.

Each correction and flag is listed under the answer, marked as a warning or not (``check_items``).
"""

from __future__ import annotations

import bisect
import itertools
import re
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any

from controller_inbox import memo, totals
from controller_inbox.documents import PAGE_MARKER_RE
from controller_inbox.patterns import plain_letters, when_used

# "€1.234,56" is European style: dots group the thousands and a comma marks the decimals.
_EUROPEAN = r"\d{1,3}(?:\.\d{3})+,\d{1,2}(?!\d)"
# Under a thousand only the comma shows it, so only beside a euro sign: "€447,15", "447,15 €" (a plain "3,12" is a list).
_EURO_CENTS = r"(?:(?<=€)|(?<=€ ))\d{1,3},\d{2}(?!\d)|\d{1,3},\d{2}(?=\s?€)"
# "12.480 €", "12.480 euros": whole euros with dots for the thousands. Two dot groups ("1.234.567") are so anywhere.
_DOTTED = r"\d{1,3}(?:\.\d{3})+"
_EURO_WHOLE = (
    r"(?:(?<=€)|(?<=€ ))" + _DOTTED + r"(?![\d,]|\.\d)|" + _DOTTED + r"(?=\s?(?:€|EUR\b|euros?\b))|\d{1,3}(?:\.\d{3}){2,}(?![\d,]|\.\d)"
)
# French spaces the thousands: "1 250,00 €", "12 480 €". A no-break space (plain or narrow) shows it anywhere before the
# cents; an ordinary space only beside a euro sign, as it may as well part two figures.
_SPACED = (
    r"\d{1,3}(?:[\u00a0\u202f]\d{3})+,\d{2}(?!\d)"
    r"|(?:(?<=€)|(?<=€ )|(?<=€\u00a0)|(?<=€\u202f))\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:,\d{2})?(?![\d,]|\.\d)"
    r"|\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:,\d{2})?(?=[ \u00a0\u202f]?(?:€|EUR\b|euros?\b))"
)
_SPACED_RE = when_used(r"\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:,\d{2})?")
# Chinese, Japanese and Korean are written without spaces, so their characters end a figure as a space does.
_CJK = r"\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af"
NUMBER_RE = when_used(
    rf"(?:(?<![^\W{_CJK}])|(?<=\bUSD)|(?<=\bEUR)|(?<=\bGBP))(?<![.,\[])(?P<cur>[$€£])?(?P<num>" + _SPACED + "|" + _EUROPEAN + "|" + _EURO_CENTS + "|" + _EURO_WHOLE
    + r"|\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?P<suf>%| ?percent\b| ?(?:k|K|m|M|bn)\b| (?:thousand|million|billion)\b| ?[万萬亿億])?" + rf"(?![^\W{_CJK}])(?!\])"
)
_EUROPEAN_RE = when_used(_EUROPEAN)
_SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "bn": 1e9, "billion": 1e9, "万": 1e4, "萬": 1e4, "亿": 1e8, "億": 1e8}
_REFERENCE_BEFORE = when_used(r"(?:\bpages?|\bp\.|\bsections?|\brows?|\bsheets?|\bsteps?|\bitems?|\bfinding|#|\bno\.|第)\s*$", re.I)
# "invoice #77123", "PO no. 4471": a document's number, which can be made up like any figure.
_DOCUMENT_NUMBER_BEFORE = when_used(r"\b(?:invoice|inv|bill|po|purchase order|order|check|cheque)\s*(?:#|no\.)\s*$", re.I)
# The number in "INV-77010" or "INV77010", as an answer may give it on its own.
_IN_A_NAME = when_used(r"(?<=[A-Za-z_])\d{4,}(?!\d)")
# "am 16. Oktober" is one sentence: that full stop is how German writes "16th".
_GERMAN_NTH = (
    r"(?:(?<=\bam \d)|(?<=\bam \d\d)|(?<=\bden \d)|(?<=\bden \d\d)|(?<=\bzum \d)|(?<=\bzum \d\d)|(?<=\bbis \d)|(?<=\bbis \d\d)|"
    r"(?<=\bab \d)|(?<=\bab \d\d)|(?<=\bvom \d)|(?<=\bvom \d\d))"
    r"\.(?=\s+(?:Januar|Februar|März|April|Mai|Juni|Juli|August|September|Oktober|November|Dezember)\b)"
)
_SENTENCE_RE = when_used(r"(?:[^\n.!?]|[.!?](?!\s|$)|" + _GERMAN_NTH + r")+(?:[.!?]+|\n|$)")
PAGE_RE = when_used(r"\b(?P<word>pages?|p\.)\s?(?P<page>\d{1,4})\b", re.I)
CELL_RE = when_used(r"(?:(?P<sheet>'[^'\n]+'|\"[^\"\n]+\"|[A-Za-z][\w]*)!)?\b(?P<cell>[A-Z]{1,3}\d{1,6})\b")
_SHEET_SPLIT = when_used(r'^\[sheet "([^"]+)"[^\]]*\]\s*$', re.M)
_CELL_VALUE = when_used(r"(?:^|\| )([A-Z]{1,3}\d{1,6})(?: \((?:[^()\n]|\([^()\n]*\))*\))?: ([^|\n]*)")
_WORKED_OUT_BEFORE = when_used(
    r"\b(?:increas(?:e|es|ed|ing)|decreas(?:e|es|ed|ing)|difference|chang(?:e|es|ed)|total(?:s|ed|led|ing|ling)?|sum(?:med)?|"
    r"gap|variance|ris(?:e|es|en|ing)|drop(?:s|ped|ping)?|fall(?:s|en|ing)?|growth|grow(?:s|n)?|up|down|rose|fell|grew|"
    r"shr(?:ank|unk)|more|less|higher|lower)\b(?: \w+){0,2}\s*(?:of|by|is|was|=|:)?\s*[−-]?$",
    re.I,
)
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_MONTH_AFTER = when_used(r"^(?:st|nd|rd|th)?\s+(?:of\s+)?" + _MONTH + r"\b", re.I)
_MONTH_BEFORE = when_used(r"\b" + _MONTH + r"\s+$", re.I)
# "16. Oktober", "16 de octubre": a German or Spanish day, as above.
_FOREIGN_MONTH_AFTER = when_used(
    r"^(?:\.?\s+|\s+de\s+)(?:januar|februar|märz|mai|juni|juli|oktober|dezember|enero|febrero|marzo|abril|mayo|junio|julio|agosto|"
    r"septiembre|octubre|noviembre|diciembre)\b", re.I,
)
_DAY_NEXT = when_used(r"/\d{1,2}(?![\d/%.,]\d|[\d/%])")
_DAY_BEFORE = when_used(r"(?<![\d/])(?:1[3-9]|2\d|3[01])/$")
_WORD_RE = when_used(r"[A-Za-z][A-Za-z-]{5,}")
# 2026-10-05, 11/14/2026, 14.11.2026
_DATE = when_used(r"(?<![\d.,/])(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}([/.])\d{1,2}\1(?:\d{4}|\d{2}))(?![\d]|[.,/]\d)")
# When something is or came, in what was read: such a date, or a clock time ("14:45", "2pm"). Its day, year and minutes
# are no money and no percentage.
_DAY = r"\d{1,2}(?:st|nd|rd|th)?"
_MONTH_NAME = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|"
    r"dec(?:ember)?)\b\.?"
)
_WHEN = when_used(
    _DATE.pattern + rf"|\b{_MONTH_NAME}\s+(?:{_DAY}(?:,?\s+(?:19|20)\d\d)?|(?:19|20)\d\d)(?![\d%]|[.,/]\d|\s?%)"
    rf"|(?<![\w.,$€£]){_DAY}\s+(?:of\s+)?{_MONTH_NAME}(?:,?\s+(?:19|20)\d\d(?![\d,.]\d))?"
    r"|(?<![\d:.,])\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?!\d|[.,]\d)"
    r"|(?<![\w.,$€£])\d{1,2}\s?[ap]\.?m\b",
    re.I,
)
_RELATIVE = 0.15
# "about $12,600" for $12,640: a sum said to be a round one.
_ROUGHLY = when_used(r"(?:\b(?:about|around|roughly|approximately|approx\.?|nearly|almost|some|just (?:over|under)|a little (?:over|under))|~)[ \t*_]*(?:USD )?$", re.I)


@dataclass
class Number:
    shown: str
    value: float
    tolerance: float
    start: int
    end: int
    percent: bool = False
    money: bool = False
    rough: bool = False  # said to be a round figure ("about $12,600")


@dataclass
class Review:
    text: str
    checks: list[str] = field(default_factory=list)

    def changed(self, original: str) -> bool:
        return self.text != original


# A check that put something right in the answer starts so ("Corrected 31,200 to 31,500 (115,500 − 84,000).").
_CORRECTED = "Corrected "


def check_items(checks: list) -> list[dict[str, Any]]:
    """The checks under an answer as the chat pages show and keep them: each one's words, and whether it is a warning.
    A correction the check made is a confirmation, shown with a tick; every other check asks for a figure to be checked
    before it is relied on ("$12,480 isn't in the emails or files I read; check it before relying on it.") and is a
    warning. Also used on a saved conversation: a check kept as plain words, from before checks were marked, is marked
    the same way, and one already marked is kept as it is."""
    items = []
    for check in checks or []:
        said = check if isinstance(check, dict) else {"text": check}
        text = str(said.get("text") or "")
        if text:
            warning = said["warning"] if "warning" in said else not text.startswith(_CORRECTED)
            items.append({"text": text, "warning": bool(warning)})
    return items


_DOUBTED = when_used(r"^(.+?) (?:isn't in the emails or files I read|leaves out|isn't what the rows above it add up to)\b")


def doubted(checks: list[str]) -> set[str]:
    """The figures the checks don't stand behind, as the answer writes them: not found, or a total that isn't one."""
    return {match[1] for check in checks if (match := _DOUBTED.match(check))}


def numbers_in(text: str) -> list[Number]:
    found = []
    for match in NUMBER_RE.finditer(text):
        digits = _plain_digits(match["num"])
        if re.fullmatch(_DOTTED, match["num"]) and (
            match["num"].count(".") > 1 or re.search(r"€ ?$", text[: match.start("num")]) or re.match(r"\s?(?:€|EUR\b|euros?\b)", text[match.end("num"):])
        ):
            digits = match["num"].replace(".", "")
        decimals = len(digits.split(".")[1]) if "." in digits else 0
        suffix = (match["suf"] or "").strip().lower()
        scale = _SCALE.get(suffix, 1.0)
        value = float(digits) * scale
        slack = 0.5 * 10 ** (-decimals) * scale
        rough = bool(
            (match["cur"] or suffix or text.endswith("USD ", 0, match.start()))
            and suffix not in {"%", "percent"}
            and _ROUGHLY.search(text, max(0, match.start() - 24), match.start())
        )
        if rough and not decimals:
            # Half of the last place it is written to ("$12,600": 50), and never more than 3 in 100 of it. A figure
            # written with decimals ("$12,600.00") is already as close as it says, rough word or not.
            place = 10 ** (len(digits) - len(digits.rstrip("0"))) * scale
            slack = max(slack, min(0.5 * place, 0.03 * value))
        found.append(
            Number(
                shown=match.group(0),
                value=value,
                tolerance=slack,
                start=match.start(),
                end=match.end(),
                percent=suffix in {"%", "percent"},
                money=bool(match["cur"]),
                rough=rough,
            )
        )
    return found


def _plain_digits(num: str) -> str:
    """The figure as Python reads it: "1,234.56", "1.234,56" and "1 234,56" are all 1234.56."""
    if _SPACED_RE.fullmatch(num):
        return re.sub(r"\s", "", num).replace(",", ".")
    if _EUROPEAN_RE.fullmatch(num) or re.fullmatch(r"\d{1,3},\d{2}", num):
        return num.replace(".", "").replace(",", ".")
    return num.replace(",", "")


class Grounding:
    """Every number in the material the model was given, for quick "is this figure there?" checks. A percentage or an
    amount of money is not there for being the day in a date or the minutes of a time ("22%" on September 22)."""

    def __init__(self, texts: list[str]):
        values: set[float] = set()
        undated: set[float] = set()
        names: set[float] = set()
        for text in texts:
            names.update(float(found) for found in _IN_A_NAME.findall(text or ""))
            every, outside_dates = _values_in(text or "")
            values |= every
            undated |= outside_dates
        self.values = sorted(values)
        self.undated = sorted(undated)
        self.names = names

    def has(self, number: Number) -> bool:
        if not (number.money or number.percent) and number.value in self.names:
            return True
        values = self.undated if number.percent or number.money else self.values
        low, high = number.value - number.tolerance, number.value + number.tolerance
        if self._any(values, low, high):
            return True
        return number.percent and self._any(values, low / 100, high / 100)

    @staticmethod
    def _any(values: list[float], low: float, high: float) -> bool:
        index = bisect.bisect_left(values, low - 1e-9)
        return index < len(values) and values[index] <= high + 1e-9


# The figures of a long text (a file, what a tool read), by the text: an answer is checked against the same files
# more than once for a question (the draft, then the answer), and each page of a file again for a citation.
_VALUES = memo.LRU(256)


def _values_in(text: str) -> tuple[frozenset[float], frozenset[float]]:
    """Every figure in ``text``, and those that are no part of a date or a time."""
    return _read_values(text) if len(text) < 1_000 else _VALUES.get_or(text, lambda: _read_values(text))


def _read_values(text: str) -> tuple[frozenset[float], frozenset[float]]:
    every, undated = set(), set()
    whens = iter(_WHEN.finditer(text))
    when = next(whens, None)
    for number in numbers_in(text):
        every.add(number.value)
        while when is not None and when.end() <= number.start:
            when = next(whens, None)
        if when is None or not when.start() <= number.start < when.end():
            undated.add(number.value)
    return frozenset(every), frozenset(undated)


def _is_claim(text: str, number: Number) -> bool:
    """Figures worth checking: money, percentages, decimals, and whole numbers from 10 up that aren't years or references."""
    if len(number.shown) >= 4 and _DOCUMENT_NUMBER_BEFORE.search(text[max(0, number.start - 24): number.start]):
        return True
    if _REFERENCE_BEFORE.search(text[max(0, number.start - 12): number.start]):
        return False
    after = text[number.end: number.end + 1]
    if after and after in "年月日号號时時点分页頁" and not (number.money or number.percent):
        return False  # "10月29日": a day or a time, checked as a date
    if after and after in "元€":
        return True
    if any(m.start() <= number.start and number.end <= m.end() for m in _DATE.finditer(text, max(0, number.start - 10), number.end + 11)):
        return False  # a piece of a date such as 2026-10-05 or 11/14/2026, not a figure
    if number.value <= 12 and not number.percent and (_DAY_NEXT.match(text, number.end) or _DAY_BEFORE.search(text, 0, number.start)):
        return False  # the month in "10/15", which the mail may write "October 15": its day is looked for
    if number.value <= 31 and not (number.money or number.percent) and (
        _MONTH_AFTER.search(text[number.end: number.end + 16]) or _MONTH_BEFORE.search(text[max(0, number.start - 12): number.start])
        or _FOREIGN_MONTH_AFTER.match(text[number.end: number.end + 16])
    ):
        return False
    line_start = text.rfind("\n", 0, number.start) + 1
    if not text[line_start: number.start].strip(" -*•") and text[number.end: number.end + 1] in {".", ")"}:
        return False
    if number.money or number.percent or "." in number.shown or "," in number.shown:
        return True
    return number.value >= 10 and not 1900 <= number.value <= 2100


def _format_like(value: float, like: Number) -> str:
    shown = like.shown
    spaced = _SPACED_RE.search(shown)
    european = bool(spaced or _EUROPEAN_RE.search(shown))
    digits = _plain_digits(spaced[0] if spaced else re.sub(r"[^\d.,]", "", shown))
    decimals = len(digits.split(".")[1]) if "." in digits else 0
    suffix = re.search(r"(%| ?percent| ?(?:k|K|m|M|bn)| (?:thousand|million|billion)| ?[万萬亿億])$", shown)
    scale = _SCALE.get(plain_letters(suffix.group(1)).strip(), 1.0) if suffix else 1.0
    if like.percent and round(value, decimals) != round(value, max(decimals, 1)):
        decimals = max(decimals, 1)
    body = f"{value / scale:,.{decimals}f}" if "," in shown or value / scale >= 10_000 else f"{value / scale:.{decimals}f}"
    if spaced:
        body = f"{value / scale:,.{decimals}f}".translate(str.maketrans(",.", re.search(r"\s", spaced[0])[0] + ","))
    elif european:
        body = body.translate(str.maketrans(",.", ".,"))
    return (shown[0] if shown[0] in "$€£" else "") + body + (suffix.group(1) if suffix else "")


_FALL = when_used(r"\b(?:fell|fall(?:s|en|ing)?|drop(?:s|ped|ping)?|decreas(?:e|es|ed|ing)|declin(?:e|es|ed|ing)|down|lower|less|"
                   r"shr(?:ank|unk|ink|inks)|reduc(?:e|es|ed|ing|tion))\b", re.I)
_RISE = when_used(r"\b(?:rose|ris(?:e|es|en|ing)|increas(?:e|es|ed|ing)|up|grew|grow(?:s|n|th)?|higher|more|gain(?:s|ed)?|"
                   r"jump(?:s|ed)?)\b", re.I)


def _direction(chunk: str) -> str | None:
    """"fall" or "rise" when the sentence says which way the change went, else None."""
    fall, rise = bool(_FALL.search(chunk)), bool(_RISE.search(chunk))
    return "fall" if fall and not rise else "rise" if rise and not fall else None


def _changes_from(x: Number, y: Number, direction: str | None) -> bool:
    """Whether a change between ``x`` and ``y`` is measured from ``y``: a fall from the larger figure, a rise from the
    smaller one. With no direction either could be meant."""
    return direction is None or (y.value > x.value if direction == "fall" else y.value < x.value)


def _worked_out(target: Number, x: Number, y: Number, direction: str | None = None) -> tuple[float, str] | None:
    """The one sum, difference or percentage of the sentence's two other figures that ``target`` was meant to be, if
    clear."""
    near: dict[float, str] = {}
    for x, y in ((x, y), (y, x)):
        candidates = [(x.value + y.value, f"{x.shown} + {y.shown}"), (x.value - y.value, f"{x.shown} − {y.shown}")]
        if y.value and target.percent:
            candidates.append((100 * x.value / y.value, f"{x.shown} ÷ {y.shown}"))
            # A fall is written as a positive percentage ("fell 10%"): its size is what is compared. Which figure it
            # is measured from depends on which way it went; with no word for that, it isn't rewritten.
            change = abs(100 * (x.value - y.value) / y.value)
            if direction is None and abs(change - target.value) <= _RELATIVE * max(target.value, 1e-9):
                return None
            if _changes_from(x, y, direction):
                candidates.append((change, f"({x.shown} − {y.shown}) ÷ {y.shown}"))
        for value, how in candidates:
            if value <= 0 and target.value > 0:
                continue
            if _is(target, value):
                return None
            if abs(value - target.value) <= _RELATIVE * max(abs(target.value), 1e-9):
                near.setdefault(round(value, 6), how)
    return next(iter(near.items())) if len(near) == 1 else None


def _is(target: Number, value: float) -> bool:
    """Whether ``target`` is ``value``, as closely as it is written."""
    return abs(value - target.value) <= target.tolerance + 1e-9


def _amount_like(number: Number) -> bool:
    return not number.percent and (number.money or "," in number.shown or "." in number.shown)


def _beside(target: Number, others: list[Number]) -> list[Number]:
    """The sentence's other figures ``target`` may have been worked out from: amounts for an amount or a percentage,
    without a count beside them ("the 12 invoices total $9,300")."""
    amounts = [n for n in others if not n.percent] or others
    if len(amounts) > 2 and (_amount_like(target) or target.percent):
        amounts = [n for n in amounts if _amount_like(n)]
    return amounts


@dataclass
class _Said:
    """A figure of the answer worth checking: where it is, the sentence or line it is in, and what was found."""

    number: Number
    at: int  # where it starts in the answer
    line: int  # which sentence or line it is in
    chunk: str
    known: bool = False  # it is in what was read, or it works out from figures that are
    fix: tuple[float, str] | None = None  # what it should have been, and how that was worked out
    warning: str = ""


# A day the answer gives for when something is due or must be done: it can be made up like an amount.
_DUE_SAID = when_used(
    r"\b(?:due|deadline|overdue|pay(?:able|ment)?\b[^.\n]{0,20}?\b(?:by|on|date)|expir\w+|venc\w+|antes del|fällig\w*|frist|bis (?:zum|spätestens))\b"
    r"|到期|截止|之前|支付|付款",
    re.I,
)
# Months by their first three letters: English, then what differs in German and Spanish.
_MONTHS = {
    **{name: at for at, name in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)},
    "mär": 3, "mai": 5, "okt": 10, "dez": 12, "ene": 1, "abr": 4, "ago": 8, "dic": 12,
}
_A_MONTH = (
    r"(?:jan(?:uary?|uar)?|feb(?:ruary?|ruar|rero)?|mar(?:ch|zo)?|märz|apr(?:il)?|abr(?:il)?|may(?:o)?|mai|june?|juni|junio|july?|juli|julio|"
    r"aug(?:ust)?|agosto|sept?(?:ember|iembre)?|oct(?:ober|ubre)?|oktober|nov(?:ember|iembre)?|dec(?:ember)?|dezember|diciembre|enero)\b\.?"
)
_DAY_MONTH = when_used(
    rf"(?<![\w.,])(?P<d1>\d{{1,2}})(?:st|nd|rd|th|\.)?[\s-]+(?:of\s+|de\s+)?(?P<m1>{_A_MONTH})"
    rf"|\b(?P<m2>{_A_MONTH})[\s-]*(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?(?![\d%]|[.,]\d)"
    r"|(?<!\d)(?:19|20)\d\d-(?P<m3>\d{1,2})-(?P<d3>\d{1,2})(?!\d)"
    r"|(?<!\d)(?P<m4>\d{1,2})月(?P<d4>\d{1,2})[日号號]",
    re.I,
)
# "10/17", "10/17/2026", "17.10.2026". With dots only with the year: "Section 17.1" is no day.
_FIGURE_DATE = when_used(
    r"(?<![\d.,/])(\d{1,2})(?:/(\d{1,2})(?:/(?:\d{4}|\d{2}))?|\.(\d{1,2})\.(?:\d{4}|\d{2})?)(?![\d/]|[.,]\d)"
)
_THE_NTH = when_used(r"\bthe (\d{1,2})(?:st|nd|rd|th)\b", re.I)


def _day_of(match: re.Match) -> tuple[int, int]:
    """The (month, day) of a ``_DAY_MONTH`` match."""
    month = next(match[name] for name in ("m1", "m2", "m3", "m4") if match[name])
    day = next(match[name] for name in ("d1", "d2", "d3", "d4") if match[name])
    return int(month) if month.isdigit() else _MONTHS[plain_letters(month[:3])], int(day)


# "net 30", "within 14 days", "14 Tage", "30 días": payment terms, from which a day can be worked out. From a week up.
_TERMS = when_used(r"\bnet\s+(\d{1,3})\b|\b(\d{1,3})[\s-]+(?:calendar\s+)?(?:days?\b|tagen?\b|días\b)", re.I)
# "this week, which ends Sunday, December 27": the week's end, not a due day.
_WEEK_END_BEFORE = when_used(r"\bweek\b[^.\n]{0,12}?\bend(?:s|ing)\b[\s,]*(?:on\s+)?(?:[a-z]+day,?\s+)?$", re.I)


def _not_a_due_day(chunk: str, match: re.Match, days: set[tuple[int, int]]) -> bool:
    """A day that is named but isn't given as when something is due."""
    before, after = chunk[: match.start()], chunk[match.end():]
    if _is_verb(match) or _WEEK_END_BEFORE.search(before) or re.match(r"\s+(?:holiday|break)\b", after, re.I):
        return True
    # "no late fee from December 25", the day after a deadline that was read.
    month, day = _day_of(match)
    if not re.search(r"\bfrom\s+$", before, re.I):
        return False
    try:
        eve = date(2027, month, day) - timedelta(days=1)
    except ValueError:
        return False
    return (eve.month, eve.day) in days


def _is_verb(match: re.Match) -> bool:
    """"2 may need a check": the verb after a count, not 2 May."""
    return bool(match["m1"]) and match["m1"] in ("may", "march") and match.group(0).split() == [match["d1"], match["m1"]]


def _after_terms(days: set[tuple[int, int]], texts: list[str]) -> set[tuple[int, int]]:
    """The days that come the terms' number of days after a day that was read."""
    spans = {int(a or b) for text in texts for a, b in _TERMS.findall(text or "")}
    later = set()
    for month, day in days:
        for span in (n for n in spans if n >= 7):
            # A common year and a leap year, as the day read may come without one.
            for year in (2027, 2028):
                try:
                    then = date(year, month, day) + timedelta(days=span)
                except ValueError:
                    continue
                later.add((then.month, then.day))
    return later


def check_days(answer: str, texts: list[str]) -> list[str]:
    """Notes on days given as due dates that nothing read has, in whichever way it writes them."""
    said = []
    for _start, chunk in _sentences(answer):
        # "Due tomorrow, December 24" is counted from today, which needn't be written anywhere.
        if _DUE_SAID.search(chunk) and not re.search(r"\b(?:tomorrow|yesterday|morgen|gestern|mañana|ayer)\b|明天|昨天", chunk, re.I):
            said += [(chunk, match) for match in _DAY_MONTH.finditer(chunk)]
    if not said:
        return []
    days: set[tuple[int, int]] = set()
    of_any_month: set[int] = set()
    for text in texts:
        days.update(_day_of(match) for match in _DAY_MONTH.finditer(text or ""))
        for first, slashed, dotted in _FIGURE_DATE.findall(text or ""):
            second = slashed or dotted
            days.update({(int(first), int(second)), (int(second), int(first))})
        of_any_month.update(int(day) for day in _THE_NTH.findall(text or ""))
    if not days and not of_any_month:
        return []  # nothing read has a day at all, so there is nothing to hold it against (a chat always has today's)
    days |= _after_terms(days, texts)
    return list(dict.fromkeys(
        f"{match.group(0).strip()} isn't in the emails or files I read; check it before relying on it."
        for chunk, match in said
        if _day_of(match) not in days and _day_of(match)[1] not in of_any_month and not _not_a_due_day(chunk, match, days)
    ))


# A sentence that gives what is owed in all: only such a figure is held against the bills.
_OWED_IN_ALL = when_used(
    r"\b(?:total\w*|sum|altogether|combined|together|in all|add(?:s|ed)? up|comes? to|came to|owe[ds]?|owing|outstanding|to pay|"
    r"insgesamt|gesamt\w*|en total)\b",
    re.I,
)
_COMPANY_ENDING = when_used(r"[\s,]+(?:llc|llp|inc|ltd|limited|co|corp|company|gmbh|sarl|sas|plc)\.?$", re.I)
# First words of a company's name that are also everyday words, so they don't name it on their own.
_EVERYDAY_FIRST = {"the", "all", "a", "first", "new", "total", "city", "national", "american", "united", "general", "office"}
_CURRENCY_SIGNS = {"$": "USD", "€": "EUR", "£": "GBP"}


def _says_word(text: str, word: str) -> bool:
    return bool(word) and re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text, re.I) is not None


def _names_vendor(text: str, vendor: str) -> bool:
    """Whether the words name this company: its name as written, or the first word of it with its capital
    ("Summit" for Summit Electrical Supply)."""
    name = _COMPANY_ENDING.sub("", vendor)
    if _says_word(text, name):
        return True
    first = name.split()[0].strip(",.") if name.split() else ""
    return (
        len(first) > 2
        and first[0].isupper()
        and first.lower() not in _EVERYDAY_FIRST
        and re.search(rf"(?<!\w){re.escape(first)}(?!\w)", text) is not None
    )


def _bills_total(one: _Said, answer: str, bills: list[dict], grounding: Grounding) -> bool:
    """Whether a figure is the total of a set of open bills that the words around it name, every one of them read:
    the bills of the vendors it names; with no vendor named, all of them or all the overdue ones; or the bills whose
    numbers the answer gives. Never some other choice of bills, which could make almost any figure."""
    number = one.number
    if not bills or number.percent or not _amount_like(number) or not _OWED_IN_ALL.search(one.chunk):
        return False
    currency = _CURRENCY_SIGNS.get(number.shown[:1]) or ("EUR" if re.match(r"\s?(?:€|EUR\b|euros?\b)", answer[one.at + len(number.shown):]) else "")

    def vendors_in(text: str) -> set[str]:
        return {bill["vendor"] for bill in bills if _names_vendor(text, bill["vendor"])}

    named = vendors_in(one.chunk)
    sets = []
    if named:
        sets.append([bill for bill in bills if bill["vendor"] in named])
    else:
        sets.append(bills)
        if earlier := vendors_in(answer):
            sets.append([bill for bill in bills if bill["vendor"] in earlier])
    sets += [[bill for bill in chosen if bill["overdue"]] for chosen in sets if re.search(r"overdue|past due", one.chunk, re.I)]
    sets.append([bill for bill in bills if _says_word(answer, bill["invoice"])])
    for chosen in sets:
        for code in {currency} if currency else {bill["currency"] for bill in chosen}:
            parts = [bill["amount"] for bill in chosen if bill["currency"] in (code, "")]  # "": no currency was printed
            if (
                len(parts) > 1
                and _is(number, sum(parts))
                and all(grounding.has(Number("", part, 0.005, 0, 0, money=True)) for part in parts)
            ):
                return True
    return False


def _under_list(one: _Said, answer: str) -> bool:
    """Whether the figure is on a "Total" line under a list: that list is what it has to add up."""
    start, _end = _line_of(answer, one.at)
    above = answer[:start].rstrip().rsplit("\n", 1)[-1]
    return bool(_TOTAL_LINE.match(answer[start: one.at]) and _ITEM_LINE.match(above))


def check_numbers(answer: str, grounding: Grounding, bills: list[dict] | None = None) -> Review:
    said: list[_Said] = []
    for line, (start, chunk) in enumerate(_sentences(answer)):
        for number in numbers_in(chunk):
            if _is_claim(chunk, number):
                said.append(_Said(number, start + number.start, line, chunk, known=grounding.has(number)))
    # Figures that work out from the ones read: a total of those can be right too, so it is looked at again after.
    worked: list[Number] = []

    def known(number: Number) -> bool:
        return grounding.has(number) or any(_same(number, other) for other in worked)

    # A figure that is in what the model read is never rewritten, even beside words like "total":
    # "$10,800 total from $9,000 and $1,750" may leave out a fee the file adds.
    open_ = [one for one in said if not one.known]
    for _round in range(3):
        before = len(open_)
        for one in open_:
            _look_at(one, said, answer, known)
            if one.known:
                worked.append(one.number)
            elif one.fix:
                worked.append(replace(one.number, value=one.fix[0]))
        open_ = [one for one in open_ if not (one.known or one.fix or one.warning)]
        if not open_ or len(open_) == before:
            break
    for one in said:
        # A true total of bills, whose parts the answer doesn't write out: not flagged, nor "corrected".
        if not one.known and not _under_list(one, answer) and _bills_total(one, answer, bills or [], grounding):
            one.known, one.fix, one.warning = True, None, ""
    text, checks = answer, []
    for one in said:
        if one.fix:
            right = _format_like(one.fix[0], one.number)
            if right != one.number.shown:
                checks.append(f"Corrected {one.number.shown} to {right} ({one.fix[1]}).")
        elif one.warning:
            checks.append(one.warning)
        elif not one.known and not any(_same(one.number, other) for other in worked):
            checks.append(f"{one.number.shown} isn't in the emails or files I read; check it before relying on it.")
    for one in reversed(said):
        if one.fix:
            text = text[: one.at] + _format_like(one.fix[0], one.number) + text[one.at + len(one.number.shown):]
    # A figure the answer gives three times is said once.
    return Review(text=text, checks=list(dict.fromkeys(checks)))


def _same(one: Number, other: Number) -> bool:
    """Whether ``one`` is ``other`` said again. A rough figure that was let pass doesn't vouch for an exact one."""
    if other.rough and not one.rough:
        return False
    return one.percent == other.percent and abs(one.value - other.value) <= max(one.tolerance, other.tolerance) + 1e-9


def _look_at(one: _Said, said: list[_Said], answer: str, known) -> None:
    """Whether a figure that isn't in what was read works out from figures that are: from its own sentence, the list
    or table it totals, or the lines around it. It is corrected only where the sentence or the list leaves no doubt
    what it is the sum, difference or percentage of; one that leaves a line out of its total is said."""
    number, chunk = one.number, one.chunk
    here = [other.number for other in said if other.line == one.line and other is not one]
    grounded = [n for n in here if known(n)]
    before = chunk[max(0, number.start - 30): number.start]
    # Only a figure the sentence says was worked out ("an increase of", "rose", "total") is recomputed.
    worked_out = bool(_WORKED_OUT_BEFORE.search(before))
    addends, plus = _addends(chunk, number, here)
    if len(addends) > 2 and all(known(n) for n in addends) and (plus or worked_out):
        # "$9,300 ($5,000 + $4,200 + $100)", "a total of $9,300: $5,000, $4,200 and $100".
        _against_sum(one, addends, "the amounts beside it", near=True)
        if one.known or one.fix or one.warning:
            return
    direction = _direction(chunk)
    if worked_out:
        if _sum_of_some(number, grounded):
            # "The three open invoices total $5,800, with $500, $2,500 and $2,800 due": more than two figures.
            one.known = True
            return
        beside = _beside(number, here)
        # From two figures only when the sentence has no third: a total of three is not the sum of two of them.
        if len(beside) == 2 and all(known(n) for n in beside):
            one.fix = _worked_out(number, beside[0], beside[1], direction)
    if one.fix is None:
        _list_total(one, answer, known)
    if one.fix is None and not one.warning and not one.known:
        _table_total(one, answer, known)
    if one.fix is None and not one.warning:
        one.known = one.known or _derivable(number, grounded, direction) or _works_out_nearby(one, said, answer, known)


def _addends(chunk: str, target: Number, others: list[Number]) -> tuple[list[Number], bool]:
    """The figures the sentence writes ``target`` as the total of, and whether it writes them with plus signs: "$9,300
    ($5,000 + $4,200 + $100)", "a total of $9,300: $5,000 for steel, $4,200 for freight and $100 for the permit"."""
    after = [n for n in others if n.start > target.start]
    if after:
        between = chunk[target.end: after[0].start]
        opened = re.match(r"[^\d(:=;]{0,24}([(:=])", between)
        if opened:
            end = chunk.find(")", target.end) if opened[1] == "(" else -1
            listed = [n for n in after if _amount_like(n) or not _amount_like(target)]
            if end >= 0:
                listed = [n for n in listed if n.start < end]
            return listed, len(listed) > 1 and _joined_by_plus(chunk, listed)
    # "$5,000 + $4,200 + $100 = $9,300"
    first = [n for n in others if n.end <= target.start]
    if len(first) > 1 and "=" in chunk[first[-1].end: target.start] and _joined_by_plus(chunk, first):
        return first, True
    return [], False


def _joined_by_plus(chunk: str, figures: list[Number]) -> bool:
    return all(chunk[x.end: y.start].count("+") == 1 for x, y in zip(figures, figures[1:]))


def _against_sum(one: _Said, amounts: list[Number], where: str, *, near: bool = False, signed: list[float] | None = None) -> None:
    """What a total is, held against all the ``amounts`` it is given for: right, the sum of all but some of them (the
    commonest slip in adding up, so it is said), or another sum, corrected. With ``near``, corrected only when close."""
    values = signed if signed is not None else [n.value for n in amounts]
    total = sum(values)
    if _is(one.number, total):
        one.known = True
    elif left := _left_out(one.number, values):
        one.warning = _leaves_out(one.number, [amounts[index].shown for index in left], where, total)
    elif not near or abs(total - one.number.value) <= _RELATIVE * abs(one.number.value):
        how = " + ".join(n.shown for n in amounts) if near and len(amounts) <= 4 else f"the sum of the {len(amounts)} amounts {'listed above it' if not near else 'beside it'}"
        one.fix = (total, how)


def _leaves_out(number: Number, left: list[str], where: str, total: float | None = None) -> str:
    named = " and ".join([", ".join(left[:-1]), left[-1]] if len(left) > 1 else left) if len(left) <= 3 else f"{len(left)} of {where}"
    of = f": {where} add up to {_format_like(total, number)}. Check" if total is not None else f" of {where}; check"
    return f"{number.shown} leaves out {named}{of} it before relying on it."


def _left_out(target: Number, values: list[float]) -> tuple[int, ...]:
    """Which of ``values`` a total leaves out, the fewest that explain it; () when leaving some out doesn't."""
    if not _amount_like(target):
        return ()  # small counts add up to anything
    missing = sum(values) - target.value
    most = len(values) - 1 if len(values) <= _MAX_ITEMS else 3 if len(values) <= 30 else 1
    for size in range(1, most + 1):
        for chosen in itertools.combinations(range(len(values)), size):
            if abs(sum(values[index] for index in chosen) - missing) <= target.tolerance + 1e-9:
                return chosen
    return ()


# A line of an answer that starts "Total", whatever follows; a table's total row is totals.py's.
_TOTAL_LINE = when_used(r"^[\s*_#>|-]*(?:grand\s+)?total\b[^\n]*$", re.I)
# "Total:", "**Total Due:**", "Grand total owed:": a total of the list itself. "Total owed to all four vendors:" can be
# a total of more than the lines listed (the top three of four), so a sum that differs is flagged, not rewritten.
_PLAIN_TOTAL = when_used(
    r"^[\s*_#>|-]*(?:grand\s+)?total(?:\s+(?:due|owed|outstanding|amount|payable|balance|cost|costs|spend|value)){0,2}\W*$", re.I
)
_ITEM_LINE = when_used(r"^\s*(?:[-*•]|\d{1,2}[.)])\s+")
_MAX_ITEMS = 8  # up to here every choice of a list's lines is tried
_CREDIT_SIGN = when_used(r"[-−(][$€£]?$")
# A line that may take away from the total though it has no minus ("Less payment received 10/2: $300.00"). A line
# that merely names a payment ("Payment to Harbor Steel LLC: $48,500.00") adds up like any other.
_CREDIT_WORD = when_used(
    r"^\s*(?:less|credits?|refunds?|discounts?|payments?\s+received)\b|\b(?:less|minus)\s", re.I
)


def _line_of(answer: str, at: int) -> tuple[int, int]:
    """Where the line holding ``at`` starts and ends."""
    end = answer.find("\n", at)
    return answer.rfind("\n", 0, at) + 1, len(answer) if end < 0 else end


def _figures_of(text: str, target: Number) -> list[tuple[float, Number]]:
    """The figures of a list's line or a table's cell that a total like ``target`` adds up, each with its sign. A credit
    is listed as "-$300.00" or "($300.00)": it takes away from the total. A dash with a space after it separates the
    name from the amount ("Harbor Steel LLC - $48,500.00")."""
    found = []
    for n in numbers_in(text):
        counted = n.money if target.money else _amount_like(n) if _amount_like(target) else n.percent == target.percent
        if counted and not any(when.start() <= n.start < when.end() for when in _WHEN.finditer(text)):
            found.append((-n.value if _CREDIT_SIGN.search(text[: n.start]) else n.value, n))
    return found


def _list_total(one: _Said, answer: str, known) -> None:
    """A "Total" line under a list of amounts: its total is the sum of the amounts listed above it.

    It is right when it is the sum of all of them. The sum of only some is said to leave the others out, unless its
    label may mean a part ("Total due this week"). Any other sum is corrected, where it is clear which sum the total
    is; else it is left to be flagged, as when one of the amounts wasn't in what was read."""
    target = one.number
    line_start, _end = _line_of(answer, one.at)
    label = answer[line_start: one.at]
    # Only the line's first figure is its total ("Total: $63,330.00, leaving $36,670.00 of the budget").
    if not _TOTAL_LINE.match(label) or numbers_in(label):
        return
    lines = answer[:line_start].split("\n")[:-1]
    while lines and not lines[-1].strip():
        lines.pop()
    rows: list[list[tuple[float, Number]]] = []
    credits: list[bool] = []
    while lines and _ITEM_LINE.match(lines[-1]):
        line = lines.pop()
        body = line[_ITEM_LINE.match(line).end():]
        figures = _figures_of(body, target)
        if not figures or not known(figures[0][1]):
            return
        credits.insert(0, figures[0][0] > 0 and bool(_CREDIT_WORD.search(body[: figures[0][1].start])))
        rows.insert(0, figures)
    if len(rows) < 2:
        return
    # A line with two figures ("Ads: $1,000 → $1,500") leaves open which of them the total adds up: each column is tried.
    width = max(len(row) for row in rows)
    columns = [[row[column] for row in rows if len(row) > column] for column in range(width)]
    if any(_is(target, sum(value for value, _n in column)) for column in columns):
        one.known = True
        return
    if any(credits):
        # A payment or credit listed without a minus: the total may take it away. It is right when some lines added
        # and the others taken away make it; otherwise it is flagged, never rewritten to the gross sum.
        choices = [(1, -1) if credit or len(rows) <= _MAX_ITEMS else (1,) for credit in credits]
        if sum(credits) <= _MAX_ITEMS and any(
            _is(target, sum(sign * row[0][0] for sign, row in zip(signs, rows))) for signs in itertools.product(*choices)
        ):
            one.known = True
            return
    lefts = [(column, left) for column in columns if len(column) > 1 and (left := _left_out(target, [value for value, _n in column]))]
    if lefts:
        column, left = min(lefts, key=lambda found: len(found[1]))
        if not _PLAIN_TOTAL.match(label):
            one.known = True
            return
        total = None if any(credits) else sum(value for value, _n in column)
        one.warning = _leaves_out(target, [column[index][1].shown for index in left], f"the {len(column)} amounts listed above it", total)
    elif width == 1 and _PLAIN_TOTAL.match(label) and not any(credits):
        _against_sum(one, [row[0][1] for row in rows], "", signed=[row[0][0] for row in rows])


def _cells(line: str) -> list[str]:
    return line.strip().removeprefix("|").removesuffix("|").split("|")


_RULE_LINE = when_used(r"^[\s|:-]+$")


def _table_total(one: _Said, answer: str, known) -> None:
    """A figure on the total row of a table the answer draws: the sum of its column. One that isn't is said, with what
    the rows add up to."""
    start, end = _line_of(answer, one.at)
    if not answer[start:end].lstrip().startswith("|"):
        return
    column = answer.count("|", start, one.at) - 1
    name = _cells(answer[start:end])[0].strip(" *_")
    if column < 1 or not totals.is_total_label(name):
        return
    values = []
    for line in reversed(answer[:start].split("\n")[:-1]):
        if _RULE_LINE.match(line) or not line.lstrip().startswith("|"):
            break  # the headings are above the rule
        cells = _cells(line)
        if totals.is_total_label(cells[0].strip(" *_")):
            continue
        figures = _figures_of(cells[column], one.number) if column < len(cells) else []
        if figures and not known(figures[0][1]):
            return
        values += [figure[0] for figure in figures[:1]]
    if len(values) < 2:
        return
    if _is(one.number, sum(values)) or _is(one.number, -sum(values)):
        one.known = True
    elif totals.is_total_word(name) and _amount_like(one.number):
        total = _format_like(abs(sum(values)), one.number)
        one.warning = f"{one.number.shown} isn't what the rows above it add up to ({total}); check it before relying on it."


def _sum_of_some(target: Number, operands: list[Number]) -> bool:
    """Whether ``target`` is the sum of all of ``operands``, or of three or more of the first eight."""
    if len(operands) >= 3 and _is(target, sum(n.value for n in operands)):
        return True
    values = [n.value for n in operands[:_MAX_ITEMS]]
    return any(_is(target, sum(chosen)) for size in range(3, len(values)) for chosen in itertools.combinations(values, size))


def _derivable(target: Number, operands: list[Number], direction: str | None = None) -> bool:
    """Whether ``target`` is the sum, difference or percentage of two of ``operands``, or the sum of them all."""
    pairs = itertools.permutations(operands[:6], 2)
    return any(_made_of(target, x, y, direction) for x, y in pairs) or _sum_of_some(target, operands)


def _made_of(target: Number, x: Number, y: Number, direction: str | None) -> bool:
    values = [x.value + y.value, x.value - y.value]
    if y.value:
        values.append(100 * x.value / y.value)
        if _changes_from(x, y, direction):
            values.append(abs(100 * (x.value - y.value) / y.value))
    return any(_is(target, value) for value in values)


# A sentence that gives a figure worked out from others: "Over by: $31,500", "that is 37.5% more", "together $9,300".
_ADDS = when_used(r"\b(?:total(?:s|led|ed|ling|ing)?|sum|add(?:s|ed)?|altogether|combined|together|both|comes? to|came to|plus|in all)\b", re.I)
_COMPARES = when_used(
    r"\b(?:over|under|above|below|more|less|higher|lower|short|differ\w*|chang\w*|increas\w*|decreas\w*|variance|gap|ris(?:e|es|en|ing)|"
    r"rose|fell|fall\w*|drop\w*|grew|grow\w*|up|down|left|leaves|leaving|remain\w*|balance|net|sav\w+|margin|minus|reduc\w*|overrun|overspend|excess)\b",
    re.I,
)
_NEAR_BEFORE, _NEAR_AFTER = 4, 2


def _works_out_nearby(one: _Said, said: list[_Said], answer: str, known) -> bool:
    """Whether a figure its sentence says was worked out is the difference, the sum or the percentage of figures on the
    lines around it ("- Budget: $84,000", "- Actual: $115,500", "- Over by: $31,500 (37.5%)"), or the sum of the list
    or the sentence beside it. Only the nearest figures: among many, some two would make almost any number."""
    target = one.number
    adds, compares = bool(_ADDS.search(one.chunk)), bool(_COMPARES.search(one.chunk))
    if not (adds or compares or (target.percent and one.chunk[: target.start].rstrip()[-1:] == "(")):
        return False
    index = said.index(one)

    def near(others: list[_Said], most: int) -> list[Number]:
        picked = []
        for other in others:
            if len(picked) == most:
                break
            n = other.number
            if known(n) and not n.percent and (_amount_like(n) or not (_amount_like(target) or target.percent)) and not any(_same(n, p) for p in picked):
                picked.append(n)
        return picked

    around = near(said[index - 1:: -1] if index else [], _NEAR_BEFORE)[::-1] + near(said[index + 1:], _NEAR_AFTER)
    pairs = list(zip(around, around[1:])) if target.percent else list(itertools.combinations(around, 2))
    direction = _direction(one.chunk)
    if any(_made_of(target, x, y, direction) or _made_of(target, y, x, direction) for x, y in pairs):
        return True
    if not adds or target.percent:
        return False
    # "They come to $9,300 in all." after a sentence with the amounts, or over or under a list of them.
    before = [other.number for other in said if other.line == one.line - 1 and not other.number.percent]
    if len(before) > 1 and all(known(n) for n in before) and _is(target, sum(n.value for n in before)):
        return True
    start, end = _line_of(answer, one.at)
    return any(_list_makes(target, lines, known) for lines in (reversed(answer[:start].split("\n")[:-1]), answer[end + 1:].split("\n")))


def _list_makes(target: Number, lines, known) -> bool:
    """Whether the amounts of the list ``lines`` start with (past empty lines), or one column of them, add up to
    ``target``."""
    rows = []
    for line in lines:
        item = _ITEM_LINE.match(line)
        if not line.strip() and not rows:
            continue
        if not item:
            break
        if figures := _figures_of(line[item.end():], target):
            rows.append(figures)
    if len(rows) < 2:
        return False
    for column in range(max(len(row) for row in rows)):
        cells = [row[column] for row in rows if len(row) > column]
        if len(cells) > 1 and all(known(n) for _value, n in cells) and _is(target, sum(value for value, _n in cells)):
            return True
    return False


def _sentences(text: str):
    for match in _SENTENCE_RE.finditer(text):
        if match.group(0).strip():
            yield match.start(), match.group(0)


# Citations ------------------------------------------------------------------------------------


def pages_of(text: str) -> dict[int, str]:
    pieces = PAGE_MARKER_RE.split(text or "")
    return {int(pieces[i]): pieces[i + 1] for i in range(1, len(pieces) - 1, 2)}


def cells_of(text: str) -> dict[tuple[str, str], str]:
    cells: dict[tuple[str, str], str] = {}
    pieces = _SHEET_SPLIT.split(text or "")
    for i in range(1, len(pieces) - 1, 2):
        sheet = pieces[i]
        for line in pieces[i + 1].splitlines():
            for cell, value in _CELL_VALUE.findall(line):
                cells.setdefault((sheet, cell), value.split(" (=")[0].strip())
    return cells


def check_citations(answer: str, files: list[tuple[str, str]]) -> Review:
    text = answer
    checks: list[str] = []
    paged = [(name, pages_of(body)) for name, body in files]
    paged = [(name, pages) for name, pages in paged if pages]
    books = [(name, cells_of(body)) for name, body in files]
    books = [(name, cells) for name, cells in books if cells]
    names = [name for name, _body in files]
    for start, chunk in reversed(list(_sentences(answer))):
        fixed = _fix_page(chunk, paged, names) or _fix_cell(chunk, books, names)
        if fixed:
            new_chunk, note = fixed
            text = text[:start] + new_chunk + text[start + len(chunk):]
            checks.insert(0, note)
        elif note := _other_file(chunk, paged, files):
            checks.insert(0, note)
    return Review(text=text, checks=checks)


def _other_file(chunk: str, paged: list[tuple[str, dict[int, str]]], files: list[tuple[str, str]]) -> str:
    """A page of one file cited for figures that are only in another file."""
    named = _named(chunk, paged)
    if len(list(PAGE_RE.finditer(chunk))) != 1 or len(named) != 1:
        return ""
    name, pages = named[0]
    figures = [n for n in numbers_in(chunk) if _is_claim(chunk, n)]
    if not figures or any(Grounding(list(pages.values())).has(figure) for figure in figures):
        return ""
    holders = [other for other, body in files if other != name and all(Grounding([body]).has(figure) for figure in figures)]
    if len(holders) != 1:
        return ""
    shown = ", ".join(figure.shown for figure in figures)
    return f"{shown} is in {holders[0]}, not {name}: check where that figure comes from."


def _named(chunk: str, files: list[tuple[str, object]], others: list[str] | None = None):
    """The files the sentence names, or the only one there is. ``others``: every file read; a sentence that names
    one of them ("contract.docx, page 2", a file with no pages marked) is not about the only file with pages."""
    lowered = chunk.lower()

    def says(name: str) -> bool:
        return name.lower() in lowered or name.rsplit(".", 1)[0].lower() in lowered

    named = [item for item in files if says(item[0])]
    if named or (others and any(says(name) for name in others)):
        return named
    return files if len(files) == 1 else []


def _without_names(chunk: str, names: list[str]) -> str:
    """The sentence with each file's name it writes ("Ridgeview Invoice 58213.pdf", or without ".pdf") blanked out, the
    length kept: a figure or word in a file's name says nothing about which page or cell holds the answer."""
    for name in names:
        for form in sorted({name, name.rsplit(".", 1)[0]}, key=len, reverse=True):
            if len(form) < 3:
                continue
            # The name standing on its own, not part of a figure ("100.pdf" in "$4,100.00") or a longer word.
            pattern = re.compile(rf"(?<![\w$.,]){re.escape(form)}(?![\w]|[.,]\d)", re.I)
            chunk = pattern.sub(lambda match: " " * len(match.group(0)), chunk)
    return chunk


def _fix_page(chunk: str, paged: list[tuple[str, dict[int, str]]], others: list[str] | None = None):
    cited = list(PAGE_RE.finditer(chunk))
    named = _named(chunk, paged, others)
    if len(cited) != 1 or len(named) != 1 or _PAGE_RANGE_AFTER.match(chunk, cited[0].end()):
        return None
    name, pages = named[0]
    page = int(cited[0]["page"])
    plain = _without_names(chunk, [name, *(others or [])])
    figures = [n.shown.lstrip("$€£") for n in numbers_in(plain) if _is_claim(plain, n)]
    # A figure standing on its own: "500.00" is not in "$2,500.00". A whole figure may be written with zero
    # cents on the page: "$1,300" is "1,300.00".
    patterns = [
        re.compile(rf"(?<![\d.,]){re.escape(f)}{'0*' if '.' in f else r'(?:[.]0+)?'}(?!\d|[.,]\d)") for f in figures
    ]
    words = {w.lower() for w in _WORD_RE.findall(plain)} - {name.lower()}
    if not figures:
        right = _page_with_wording(plain, pages)
        return _moved(chunk, cited[0], name, page, right) if right is not None and right != page else None

    def score(body: str) -> tuple[int, int]:
        lowered = body.lower()
        return sum(bool(p.search(body)) for p in patterns), sum(w in lowered for w in words)

    # Not a contents page: the page numbers it lists are in many a sentence ("30 days notice").
    scores = {number: score(body) for number, body in pages.items() if not _is_contents(body)}
    if not scores:
        return None
    best = max(scores.values())
    leaders = [number for number, value in scores.items() if value == best]
    here = scores.get(page, (0, 0))
    if len(leaders) != 1 or leaders[0] == page:
        return None
    if best[0] < len(figures) or here[0] >= len(figures):
        # No page has every figure; or the cited page has, and is a right citation even if another page repeats them.
        return None
    return _moved(chunk, cited[0], name, page, leaders[0])


def _moved(chunk: str, cited: re.Match, name: str, page: int, right: int) -> tuple[str, str]:
    new = chunk[: cited.start()] + f"{cited['word']} {right}" + chunk[cited.end():]
    return new, f"Corrected the page for {name}: that is on page {right}, not page {page}."


_WORDING = 6  # words in a row that say a page's text was copied, not told in other words


def _page_with_wording(plain: str, pages: dict[int, str]) -> int | None:
    """The one page a sentence with no figure copies its wording from. Words it only shares with a page don't tell
    which page it means: "termination for convenience" is on the contents page too."""
    said = _in_words(plain)
    runs = [f" {' '.join(said[at: at + _WORDING])} " for at in range(len(said) - _WORDING + 1)]
    if not runs:
        return None
    holders = []
    for number, body in pages.items():
        text = f" {' '.join(_in_words(body))} "
        if any(run in text for run in runs):
            holders.append(number)
    return holders[0] if len(holders) == 1 and not _is_contents(pages[holders[0]]) else None


def _in_words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _is_contents(body: str) -> bool:
    """A contents page: headed so, or lines of titles with dots up to a page number."""
    lines = [line.strip() for line in body.splitlines()]
    led = sum(1 for line in lines if re.search(r"(?:\.\s?){3}\d{1,3}$", line))
    return led >= 3 or any(re.fullmatch(r"(?:table of )?contents", line, re.I) for line in lines[:12])


# "pages 1-2", "pages 2 to 3", "pages 1, 2": a range or list of pages, which a one-page correction would break.
_PAGE_RANGE_AFTER = when_used(r"\s*(?:[-–—,]|to|through|and)\s*\d", re.I)
_CELL_WORD_BEFORE = when_used(r"\bcells?\s+(?:[A-Z]{1,3}\d{1,6}\s*(?:,|and|to|:)\s*)*$", re.I)


def _is_cell_ref(chunk: str, match: re.Match) -> bool:
    """A cell reference, not a word shaped like one ("H1 revenue", "Q3 actual"): it has a sheet
    prefix (Summary!D2) or the word "cell" before it (cell D2, cells B2 and C2)."""
    return bool(match["sheet"]) or bool(_CELL_WORD_BEFORE.search(chunk[max(0, match.start() - 40): match.start()]))


def _fix_cell(chunk: str, books: list[tuple[str, dict[tuple[str, str], str]]], others: list[str] | None = None):
    named = _named(chunk, books, others)
    if not named or len(named) > 1:
        return None
    name, cells = named[0]
    refs = [
        m for m in CELL_RE.finditer(chunk)
        if _is_cell_ref(chunk, m) and any(cell == m["cell"] for _sheet, cell in cells)
    ]
    if len(refs) != 1:
        return None
    ref = refs[0]
    sheet = ref["sheet"].strip("'\"") if ref["sheet"] else None
    plain = _without_names(chunk, [name, *(others or [])])
    figures = [n for n in numbers_in(plain) if _is_claim(plain, n) and not (ref.start() <= n.start < ref.end())]
    if not figures:
        return None
    sheets = list(dict.fromkeys(key[0] for key in cells))
    # "Summary sheet, cell B3": the cell is on the sheet the sentence names.
    said = [name for name in sheets if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", plain, re.I)] if sheet is None else []
    cited = sheet or (said[0] if len(said) == 1 else None)
    in_scope = {key: value for key, value in cells.items() if sheet is None or key[0] == sheet}
    current = [value for (on, cell), value in in_scope.items() if cell == ref["cell"] and (cited is None or on == cited)]
    if any(Grounding([value]).has(figure) for value in current for figure in figures):
        return None
    figure = min(figures, key=lambda n: min(abs(n.start - ref.end()), abs(ref.start() - n.end)))
    holders = [key for key, value in in_scope.items() if Grounding([value]).has(figure)]
    if cited is not None and any(on == cited for on, _cell in holders):
        holders = [key for key in holders if key[0] == cited]
    if len(holders) != 1:
        return None
    right_sheet, right_cell = holders[0]
    label = ref.group(0).replace(ref["cell"], right_cell)
    on_sheets = {on for on, cell in cells if cell == ref["cell"]}
    if not ref["sheet"] and ((cited or right_sheet) != right_sheet or (cited is None and on_sheets != {right_sheet})):
        # The figure is on another sheet than the one cited, or the cell is on several: the sheet is written too.
        shown = right_sheet if re.fullmatch(r"[A-Za-z]\w*", right_sheet) else "'" + right_sheet.replace("'", "''") + "'"
        label = f"{shown}!{right_cell}"
    new = chunk[: ref.start()] + label + chunk[ref.end():]
    where = f"{right_sheet}!{right_cell}"
    return new, f"Corrected the cell for {figure.shown} in {name}: it is in {where}, not {ref['cell']}."


def review(answer: str, *, material: list[str], files: list[tuple[str, str]], bills: list[dict] | None = None) -> Review:
    """The answer with clear corrections made, and notes on figures that couldn't be found."""
    texts = material + [body for _name, body in files]
    numbers = check_numbers(answer, Grounding(texts), bills)
    cited = check_citations(numbers.text, files)
    return Review(text=cited.text, checks=numbers.checks + check_days(cited.text, texts) + cited.checks + _seen_once(cited.text, files))


def _seen_once(answer: str, files: list[tuple[str, str]]) -> list[str]:
    """A figure in the answer that, on a page read two ways, only the vision model read: it is right as often as
    not, so the answer says to check it against the page."""
    if not any("[Read two ways" in body for _name, body in files):
        return []
    from controller_inbox.vision import dates, unconfirmed, unconfirmed_dates

    doubtful, days = {}, {}
    for _name, body in files:
        doubtful.update(unconfirmed(body))
        days.update(unconfirmed_dates(body))
    checks, said = [], set()
    for day, written in dates(answer).items():
        if day in days:
            checks.append(f"{written[0]} was read from the page by the vision model only ({days[day]}): check it against the file.")
    for number in numbers_in(answer):
        for value, other in doubtful.items():
            if abs(abs(float(value)) - number.value) <= number.tolerance + 1e-9 and value not in said:
                said.add(value)
                where = f" ({other})" if other else ""
                checks.append(f"{number.shown} was read from the page by the vision model only{where}: check it against the file.")
                break
    return checks
