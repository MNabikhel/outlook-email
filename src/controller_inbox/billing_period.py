"""The time a bill says it is for: "Service period 11/01/2026 - 11/30/2026", "Period to Nov 30", "Week ending 12/5",
"November rent". Read only where the paper names it as such: a month's name on its own, a due date or a "previous
period" says nothing about what a bill is for.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta

from controller_inbox import invoices
from controller_inbox.extract import _MONTH, reads_day_first
from controller_inbox.patterns import plain_letters, when_used

_NAMES = {name.lower(): n for n, name in enumerate(calendar.month_abbr) if name}
# A day, with or without its year: "11/30/2026", "2026-11-30", "30.11.2026", "Nov 30, 2026", "30 November", "11/30".
_DAY = (
    r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}\.\d{4}|\d{1,2}/\d{1,2}(?:/\d{4}|/\d{2})?(?![\d/])|\d{1,2}-\d{1,2}-(?:\d{4}|\d{2})(?!\d)|" + _MONTH
    + r"\.?\s+\d{1,2}(?:st|nd|rd|th)?(?!\d)(?:,?\s+\d{4}(?!\d))?|\d{1,2}(?:st|nd|rd|th)?[\s-]+" + _MONTH + r"\.?(?:,?[\s-]+\d{4}(?!\d))?)"
)
_WORK = r"(?:services?|work|labou?r|rentals?|rent|usage|hours|time)"
_DONE = r"(?:\s+(?:rendered|provided|performed|completed|worked|done|supplied))?"
_GAP = r"[\s:|]{0,6}"
_LABEL = (
    r"\b(?:(?:service|billing|bill|invoice|rental|usage|lease|work|job|labou?r|charge|meter|consumption|supply)\s+(?:periods?|dates?)|(?:for\s+the\s+)?period(?:\s+(?:of\s+service|of\s+performance|covered|billed))?|"
    + _WORK + _DONE + r"\s+(?:from|between|for|dates?)|" + _WORK + _DONE + r")"
)
_RANGE = when_used(_LABEL + _GAP + r"(?:(?:from|of|between|is|covered)\b" + _GAP + r")?(?P<first>" + _DAY + r")\s*(?:-|\u2013|\u2014|\||to\b|through\b|thru\b|until\b|and\b)\s*(?:to\s+)?(?P<last>" + _DAY + r"|\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?(?![\d/.-]))", re.I)
_UP_TO = when_used(
    r"\b(?:(?P<week>week\s+end(?:ing|ed)|w/e)|(?:billing\s+|service\s+)?period\s+(?:to|ending|ended|end|thru|through)|" + _WORK + _DONE + r"\s+(?:through|thru|up\s+to)|billed\s+through)\b"
    + _GAP + r"(?P<last>" + _DAY + ")", re.I)
_OF_MONTH = when_used(
    r"\b(?:for\s+the\s+month(?:\s+of)?|(?:billing|service|rental)\s+(?:month|period)|month\s+of\s+service|" + _WORK + _DONE + r"(?:\s+(?:for|in|during)(?:\s+the\s+month\s+of)?)?|(?:fees?|retainer)\s+for)"
    + _GAP + r"(?P<month>" + _MONTH + r")\b\.?,?(?:\s+(?P<year>20\d{2}))?(?!\s*[-/,]?\s*\d)", re.I)
_MONTHS_WORK = when_used(r"\b(?P<month>" + _MONTH + r")\b\.?,?(?:\s+(?P<year>20\d{2}))?\s+(?:monthly\s+)?(?:rent(?:al)?|services?|usage|retainer|hours|cleaning|lease)\b(?!\s+(?:increase|start|begin|change))", re.I)
# "Rent - December 2026", "Charges for December 2026", "Service period: 12/2026": plainer ways to name the month. Read
# only where nothing above names a time, with the year, and only as a whole line: the same words in a sentence
# ("Thank you for your payment of charges for November 2026") or before a range say something else.
_SUM = r"(?:(?:[$\u00a3\u20ac]|(?:USD|CAD|AUD|NZD|GBP|EUR)(?![A-Za-z]))\s?\d[\d,]{0,12}(?:\.\d{2})?|\d[\d,]{0,12}\.\d{2}(?:\s?(?:USD|CAD|AUD|NZD|GBP|EUR))?)"
_PLAINLY = when_used(
    r"(?:monthly\s+)?(?P<said>(?:(?:rent(?:al)?|services?|service\s+fees?|storage|retainer|cleaning|usage|lease)\s*[-\u2013\u2014]|charges\s+for)\s*(?P<month>" + _MONTH + r")\b\.?,?\s+(?P<year>20\d{2})"
    r"|(?:service|billing|rental|usage)\s+(?:period|month)\b" + _GAP + r"(?P<number>0?[1-9]|1[0-2])\s*/\s*(?P<of>20\d{2}))"
    r"\.?(?:[\s:|\u2013\u2014-]{0,12}" + _SUM + r")?", re.I)
# A line over it that speaks of money of an earlier time: the month under it is that time's.
_EARLIER = when_used(r"\b(?:past|previous|prior|last|unpaid|overdue|outstanding|arrears|owing|owed|balance|forward(?:ed)?|brought|carried|paid|received|payment(?!\s+(?:terms|due)\b)|late\s+(?:fee|charge))\b|\bb/f\b", re.I)
_NOW = when_used(r"\b(?:current|new|this\s+(?:month|period))(?:['\u2019]s)?\s+(?:charges?|bill|invoice|activity)\b", re.I)
_RANGE_GOES_ON = when_used(r"(?:to|through|thru|until|and|&|-|\u2013|\u2014)\s*(?:" + _MONTH + r")\b", re.I)
# "Previous billing period", "payment period", "warranty period": another time than the one this bill is for.
_ANOTHER = when_used(r"\b(?:previous|prior|last|next|grace|warranty|guarantee|notice|payment|pay|trial|retention|dispute|return|discount|contract|agreement|policy|tax|same)\s+(?:year'?s\s+)?$", re.I)
# "Services rendered 12/29/2026": the one day of the work, beside those ``invoices._work_day`` knows.
_RENDERED = when_used(r"\b(?:services?|work|labou?r)\s+(?:(?:was|were)\s+)?(?:rendered|performed|provided)(?:\s+on)?" + _GAP + r"(?P<day>" + _DAY + ")", re.I)
_LONGEST = 400
_MOST = 40_000  # characters of a paper read


@dataclass(frozen=True)
class Period:
    first: date | None  # None when only its last day is said ("Period to Nov 30")
    last: date
    words: str  # as the paper says it

    def in_month(self, month: date) -> str:
        """"all", "part" or "" of it lies in the month that starts on ``month``. With no first day, its last decides."""
        end = month_last(month)
        first = self.first or self.last
        if first > end or self.last < month:
            return ""
        return "all" if first >= month and self.last <= end else "part"


UNCLEAR = Period(None, date.min, "")  # the paper names two times that don't go together


def month_last(day: date) -> date:
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def _said(raw: str) -> str:
    return " ".join(raw.replace("|", " ").split())[:90]


def _numbers(raw: str, day_first: bool) -> tuple[int, int, int] | None:
    """(year or 0, month, day) of a day as it is written."""
    if found := re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", raw):
        return int(found[1]), int(found[2]), int(found[3])
    if found := re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", raw):
        return int(found[3]), int(found[2]), int(found[1])
    if found := re.fullmatch(r"(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?", raw):
        year = int(found[3] or 0)
        one, two = int(found[1]), int(found[2])
        return (year + 2000 if 0 < year < 100 else year), *((two, one) if day_first else (one, two))
    word = re.search(r"[a-z]{3,}", plain_letters(re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", raw, flags=re.I)))
    digits = [int(n) for n in re.findall(r"\d+", raw)]
    if word is None or not digits:
        return None
    return (digits[1] if len(digits) > 1 else 0), _NAMES.get(word.group()[:3], 0), digits[0]


def _near(year: int, month: int, day: int, received: date) -> date | None:
    """The day, in the year nearest to when the bill came when it gives none."""
    try:
        if year:
            return date(year, month, day)
        return min((date(received.year + n, month, day) for n in (-1, 0, 1) if not (month == 2 and day == 29) or calendar.isleap(received.year + n)), key=lambda one: abs((one - received).days), default=None)
    except ValueError:
        return None


def _between(first: str, last: str, received: date, day_first: bool) -> tuple[date, date] | None:
    a = _numbers(first, day_first)
    if a is None:
        return None
    if short := re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?", last):  # "Nov 1 - 30, 2026"
        if not re.search(r"[A-Za-z]{3}", first):
            return None
        b = int(short[2] or a[0]), a[1], int(short[1])
    else:
        b = _numbers(last, day_first)
    if b is None:
        return None
    end = _near(b[0] or a[0], b[1], b[2], received)
    if end is None:
        return None
    try:
        start = date(a[0] or end.year, a[1], a[2])
        if not a[0] and start > end:
            start = start.replace(year=end.year - 1)
        if a[0] and not b[0] and end < start:
            end = end.replace(year=end.year + 1)
    except ValueError:
        return None
    return start, end


def _plain_lines(text: str) -> list[tuple[date, str]]:
    """The months that lines of their own name (``_PLAINLY``), with the words of each."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    found: list[tuple[date, str]] = []
    above = ""  # the last line that isn't itself one of these: what a list of them is under
    earlier = False  # under a heading that speaks of an earlier balance, until one of what is charged now
    for at, line in enumerate(lines):
        match = _PLAINLY.fullmatch(line) if len(line) <= 120 else None
        if match is None:
            above = line
            if _NOW.search(line):
                earlier = False
            elif _EARLIER.search(line) and not re.search(r"\d", line):
                earlier = True
            continue
        if earlier or _EARLIER.search(above) or (at + 1 < len(lines) and _RANGE_GOES_ON.match(lines[at + 1])):
            continue
        number = int(match["number"]) if match["number"] else _NAMES[plain_letters(match["month"][:3])]
        found.append((date(int(match["year"] or match["of"]), number, 1), _said(match["said"])))
    return found


def read(text: str, received: date) -> Period | None:
    """The time a bill's paper says it is for; None when it names none, ``UNCLEAR`` when it names several that aren't
    all in one month."""
    text = (text or "")[:_MOST]
    low = text.lower()
    if not any(word in low for word in ("period", "service", "week end", "w/e", "month", "rent", "work", "labor", "labour", "usage", "hours", "retainer", "cleaning", "lease", "through", "fee", "time", "date", "storage", "charges")):
        return None
    day_first = reads_day_first(text)
    found: list[Period] = []

    def add(match: re.Match[str], first: date | None, last: date | None) -> None:
        if last is None or _ANOTHER.search(text[max(0, match.start() - 30) : match.start()]):
            return
        if first is not None and not 0 <= (last - first).days <= _LONGEST:
            return
        if not -_LONGEST <= (last - received).days <= _LONGEST:
            return
        found.append(Period(first, last, _said(match.group(0))))

    taken: list[tuple[int, int]] = []
    for match in _RANGE.finditer(text):
        if days := _between(match["first"], match["last"], received, day_first):
            add(match, *days)
            taken.append(match.span())
    for match in _UP_TO.finditer(text):
        numbers = _numbers(match["last"], day_first)
        last = _near(*numbers, received) if numbers else None
        add(match, last - timedelta(days=6) if last and match["week"] else None, last)
    for pattern in (_OF_MONTH, _MONTHS_WORK):
        for match in pattern.finditer(text):
            if any(start < match.end() and match.start() < end for start, end in taken):
                continue
            month = _near(int(match["year"] or 0), _NAMES[plain_letters(match["month"][:3])], 15, received)
            if month:
                add(match, month.replace(day=1), month_last(month))
    plain = [] if found else _plain_lines(text)
    if len({month for month, _words in plain}) == 1:  # two months: not clear enough to say
        month, words = plain[0]
        if -_LONGEST <= (month_last(month) - received).days <= _LONGEST:
            found.append(Period(month, month_last(month), words))
    if not found:
        return None
    if len({(one.first, one.last) for one in found}) == 1:
        return found[0]
    first, last = min(one.first or one.last for one in found), max(one.last for one in found)
    if (first.year, first.month) == (last.year, last.month):  # "Service period 11/1 - 11/30" and "November rent"; four weeks of one month
        return Period(first, last, found[0].words)
    return UNCLEAR


def work_day(text: str, received: date) -> tuple[date, str] | None:
    """The one day a bill says its goods or work were delivered, and how it says it."""
    day = invoices._work_day(text, received)
    matches = [match for pattern in (invoices._WORK_DONE, invoices._FINISHED_THEN) for match in pattern.finditer(text)]
    if day is None and matches:
        return None  # it names two days, or one that hasn't been
    said = matches[0].group(0) if day is not None and matches else ""
    day_first = reads_day_first(text, received)
    for match in _RENDERED.finditer(text):
        numbers = _numbers(match["day"], day_first)
        other = _near(*numbers, received) if numbers else None
        if other is None or not 0 <= (received - other).days <= _LONGEST or day not in (None, other) or invoices._AND_ANOTHER_DAY.match(text, match.end()):
            return None
        day, said = other, said or match.group(0)
    return (day, _said(said)) if day else None
