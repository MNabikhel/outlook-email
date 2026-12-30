"""The days and the figures a question names: "on Friday", "due by September 30", "over $5,000".

``days`` reads the days a question about the calendar names, ``due`` the days something is to fall due in, and
``amount`` what a figure is to be. ``without_due`` and ``without_amount`` give the question less those words: what is
left says which mail is meant, and is what gets searched for.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta

from controller_inbox.money import DINARS, MORE_CODES, SIGNS_OF, VAGUE, by_code
from controller_inbox.patterns import plain_letters, when_used

# A month as a question writes it ("Oct", "Sept.", "October"), not a word that starts the same ("marketing", "decision").
_A_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|"
    r"nov(?:ember)?|dec(?:ember)?)\.?(?![a-z])"
)
MONTH = _A_MONTH.replace("(?:jan", "(jan", 1)  # the same, as a group
WEEKDAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
# "What meetings did I have", "what was on my calendar": a date gone by is this year's, a weekday the last one.
_PAST = when_used(r"\b(?:did|was|were|had|yesterday|last)\b", re.I)

# "What did we have due in September?": the past tense is of the deadline itself, as "what was due" is (_WAS_DUE).
_HAD_DUE = when_used(r"\b(?:did\s+(?:we|i)\s+(?:have|owe)|had)\b(?:\s+(?!(?:a|an|is|are|will)\b)\w+){0,3}?\s+(?:over)?due\b", re.I)
# "Did Acme say what is due in September?", "I had a question: which bills are due?": past words, but what is asked
# about is still to come.
_DUE_AHEAD = when_used(r"(?:\b(?:is|are|will\s+(?:be|fall|come))|['\u2019]s)\s+(?:\w+\s+){0,2}?(?:over)?due\b", re.I)


def _looks_back(question: str) -> bool:
    return bool(_PAST.search(question)) and not _DUE_AHEAD.search(question)


MONTH_NAMES = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
MONTHS_ALL = "january february march april may june july august september october november december".split()
DAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_DATE_PATTERNS = (
    when_used(r"\b(\d{4})-(\d{2})-(\d{2})\b"),  # 2026-12-01
    when_used(rf"\b{MONTH}\s*(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(20\d\d)\b)?", re.I),  # Nov 23, December 1st, Dec 1, 2026
    when_used(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{MONTH}(?:,?\s+(20\d\d)\b)?", re.I),  # 23 November, the 23rd of November
    when_used(r"\b(\d{1,2})/(\d{1,2})\b(?:/(\d{4}|\d{2})\b)?"),  # 12/1, 12/1/26
    when_used(r"\bthe\s+(\d{1,2})(?:st|nd|rd|th)\b", re.I),  # the 23rd
)
MONTHS_BACK = 3  # a month named with no year that is this short a time gone by is that one
DAYS_BACK = 7  # a date gone by this recently is that one, not next year's


# What is typed in a hurry, as the word it stands for.
_SHORTHAND = {
    "tomorrow": "tmrw|tmr|tmrow|2mrw|2moro|tomorow|tommorow|tommorrow|tomorrrow|tomorro",
    "yesterday": "yday|yest|yestarday|yesteday|yesterdy|yesturday|ysterday", "monday": "monady|mondya", "tuesday": "tuseday|teusday|tuesady",
    "wednesday": "wensday|wednsday|wendsday|wedensday", "thursday": "thurdsay|thrusday|thurday|thursady", "friday": "firday|friady|fridya",
    "invoice": "invocie|invioce|invoce|inovice", "invoices": "invocies|invioces|invoces|inovices", "received": "recieved|recived",
    "receive": "recieve", "overdue": "over-due|ovedue|overdeu|overdu|overdew", "what": "wat|wut|waht", "what's": "wats|wuts", "discount": "discont|discout|disocunt", "statement": "stmt|statment", "statements": "stmts|statments", "approved": "aproved|approvd",
}
_SHORT = {short: word for word, shorts in _SHORTHAND.items() for short in shorts.split("|")}
# Not in a number or a file's name: "STMT-1101", "stmt.pdf".
_SHORT_WORD = when_used(rf"(?<![\w.#/-])(?:{'|'.join(sorted(_SHORT, key=len, reverse=True))})(?![\w#/-]|\.\w)", re.I)
_WK = when_used(r"\b(this|next|last)(\s+)wk\b", re.I)
_NXT = when_used(r"\bnxt(?=\s+(?:wk|week|month|quarter|year|mon|tue|wed|thu|fri|sat|sun))", re.I)  # "NXT Logistics" stays
_BEFORE_DAY = when_used(r"\bb4(?=\s+(?:the\s+)?(?:next|this|end|tomorrow|today|noon|\d|(?:mon|tue|wed|thu|fri|sat|sun|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|christmas|xmas|new\s+year)))")
_NTH_MOST = when_used(r"\b(?:2nd|3rd)(?=\s+(?:most\s+expensive|biggest|largest|highest|smallest|lowest|cheapest)\b)", re.I)  # no day of the month
# A holiday where a question names a day by it: "due after new years", not "the Christmas party".
_HOLIDAYS = tuple(
    (when_used(rf"\b(on|by|before|after|until|till|due|since|over)(\s+)(?:{name})(?=\W*(?:$|(?:and|or|to|in|at|from)\b))", re.I), rf"\1\2{day}")
    for name, day in (
        (r"(?:xmas|christmas)\s+eve", "December 24"), (r"(?:xmas|christmas)(?:\s+day)?", "December 25"),
        (r"new\s+year['\u2019]?s?\s+eve", "December 31"), (r"(?:the\s+)?new\s+year['\u2019]?s?(?:\s+day)?", "January 1"),
    )
)


def spelled_out(question: str) -> str:
    """The question with its shorthand and its commonest slips written out: "whats due tmrw" as "whats due tomorrow",
    "due b4 friday" as "due before friday", "due after new years" as "due after January 1". A cell ("B4") and what is
    called after a holiday ("the xmas party") stay."""
    text = _SHORT_WORD.sub(lambda match: _SHORT[plain_letters(match.group(0))], question or "")
    text = _WK.sub(r"\1\2week", _NXT.sub("next", _BEFORE_DAY.sub("before", text)))
    text = _NTH_MOST.sub(lambda match: {"2nd": "second", "3rd": "third"}[match.group(0).lower()], text)
    for pattern, day in _HOLIDAYS:
        text = pattern.sub(day, text)
    return text


# Where 03/04 is 3 April: the time zones of the UK, Ireland, Europe, Australia and New Zealand.
_DAY_FIRST_ZONES = ("Europe/", "Australia/", "Pacific/Auckland", "GB")
_TYPED_DAY = when_used(
    r"(?i)\b(?P<before>(?:by|on|before|after|since|until|till|due|from|to|through|between|and|of|week\s+of)\s+)(?P<first>\d{1,2})/(?P<second>\d{1,2})(?:/(?P<year>\d{4}|\d{2}))?(?![\d/])(?!\s*(?:price\b|off\b|inch\b|[%\"]))"
)


def day_first_dates(question: str, zone: str) -> str:
    """The question with each date typed as 03/04/2027 written out as "3 April 2027", where the computer's time zone
    puts the day first. Elsewhere as typed."""
    if not zone.startswith(_DAY_FIRST_ZONES):
        return question

    def words(match: re.Match) -> str:
        day, month = int(match["first"]), int(match["second"])
        if not (1 <= day <= 31 and 1 <= month <= 12):
            return match[0]
        year = match["year"]
        return f"{match['before']}{day} {MONTHS_ALL[month - 1].capitalize()}" + (f" {int(year) + (2000 if len(year) == 2 else 0)}" if year else "")

    return _TYPED_DAY.sub(words, question or "")


def named_day(question: str, today: date, *, deadline: bool = False) -> date | None:
    """The date a question names ("Nov 23", "December 1st", "23 November", "12/1", "the 23rd", "2026-12-01"); None
    when it names none. Without a year it is the nearest one: this year's (or this month's) when it is still to
    come, gone by within the calendar's week back, or asked of in the past tense ("what did I have on Sep 21?");
    else the next one ("the 31st" asked in September is October 31). A weekday beside a date ("Monday Nov 23") is
    that date.

    ``deadline``: a date something is due by. One gone by is the nearer of the last and the next ("by September 10"
    asked on the 22nd is this year's), and "the 15th" the one still to come."""
    past = bool(_PAST.search(question or ""))

    def nearest(candidates: list[date], *, monthly: bool = False) -> date | None:
        gone = [found for found in candidates if found <= today]
        coming = [found for found in candidates if found >= today]
        if deadline and not past and coming:
            return max(gone) if gone and not monthly and today - max(gone) < min(coming) - today else min(coming)
        if gone and (past or (today - max(gone)).days <= DAYS_BACK):
            return max(gone)
        return min(coming) if coming else None

    def dated(month: int, day: int, year: str | None) -> date | None:
        if year:
            return date(int(year) + (2000 if len(year) == 2 else 0), month, day)
        candidates = []
        for each in range(today.year - 1, today.year + 5):
            try:
                candidates.append(date(each, month, day))
            except ValueError:
                continue
        return nearest(candidates)

    text = question or ""
    for index, pattern in enumerate(_DATE_PATTERNS):
        match = pattern.search(text)
        if not match:
            continue
        try:
            if index == 0:
                return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
            if index == 1:
                return dated(MONTH_NAMES.index(plain_letters(match.group(1))[:3]) + 1, int(match.group(2)), match.group(3))
            if index == 2:
                return dated(MONTH_NAMES.index(plain_letters(match.group(2))[:3]) + 1, int(match.group(1)), match.group(3))
            if index == 3:
                first, second = int(match.group(1)), int(match.group(2))
                # Month first, as Outlook in the US writes it, unless that can't be a month ("23/11").
                month, day = (second, first) if first > 12 else (first, second)
                return dated(month, day, match.group(3))
            day = int(match.group(1))
            candidates = []
            for step in range(-1, 13):  # last month, this month, and the months after it that have that day
                year, month = today.year + (today.month - 1 + step) // 12, (today.month - 1 + step) % 12 + 1
                try:
                    candidates.append(date(year, month, day))
                except ValueError:
                    continue
            return nearest(candidates, monthly=True)
        except ValueError:
            return None
    return None


def month_end(day: date) -> date:
    return date(day.year + day.month // 12, day.month % 12 + 1, 1) - timedelta(days=1)


def period(question: str, today: date) -> tuple[list[date], str] | None:
    """The days a calendar question asks about, and how to say them: a date it names, today, tomorrow, the day after
    tomorrow, yesterday, a weekday (the coming one, a week on after "next" when it is today, the last one in the past
    tense), this, next or last week, this weekend, this or next month, or a month by name ("in October"). None when it
    names none."""
    lower = " ".join((question or "").lower().split())
    past = _looks_back(lower)

    def one(day: date) -> tuple[list[date], str]:
        return [day], f"on {day:%A %B} {day.day}"

    def span(first: date, last: date, said: str) -> tuple[list[date], str]:
        return [first + timedelta(days=i) for i in range((last - first).days + 1)], said

    if (named := named_day(question, today)) is not None:
        return one(named)  # a date beats a weekday word ("Monday Nov 23" is November 23)
    if re.search(r"\bday after tomorrow\b", lower):
        return one(today + timedelta(days=2))
    if re.search(r"\btomorrow\b", lower):
        return one(today + timedelta(days=1))
    if re.search(r"\byesterday\b", lower):
        return one(today - timedelta(days=1))
    if re.search(r"\b(?:today|tonight|this (?:morning|afternoon|evening))\b", lower):
        return one(today)
    monday = today - timedelta(days=today.weekday())
    if re.search(r"\bnext weekend\b", lower):
        return span(monday + timedelta(days=12), monday + timedelta(days=13), "next weekend")
    if re.search(r"\bweekend\b", lower):
        return span(monday + timedelta(days=5), monday + timedelta(days=6), "this weekend")
    if re.search(r"\bweek after next\b", lower):
        return span(monday + timedelta(days=14), monday + timedelta(days=20), "the week after next")
    if weekly := re.search(rf"\b(first|last) week (?:of|in) {MONTH}", lower):
        number = MONTH_NAMES.index(weekly.group(2)[:3]) + 1
        year = today.year + (1 if number < today.month and not past else 0)
        if number > today.month and re.search(r"\b(?:did|was|were|had)\b", lower):
            year -= 1
        first = date(year, number, 1) if weekly.group(1) == "first" else month_end(date(year, number, 1)) - timedelta(days=6)
        return span(first, first + timedelta(days=6), f"in the {weekly.group(1)} week of {MONTHS_ALL[number - 1].capitalize()}")
    if re.search(r"\blast week\b", lower):
        return span(monday - timedelta(days=7), monday - timedelta(days=1), "last week")
    if re.search(r"\bnext week\b", lower):
        return span(monday + timedelta(days=7), monday + timedelta(days=13), "next week")
    if re.search(r"\b(?:this|the) week\b", lower):
        return span(monday, today, "this week") if past else span(today, monday + timedelta(days=6), "this week")
    if re.search(r"\bnext month\b", lower):
        first = month_end(today) + timedelta(days=1)
        return span(first, month_end(first), "next month")
    if re.search(r"\b(?:this|the) month\b", lower):
        return span(today.replace(day=1), today, "this month") if past else span(today, month_end(today), "this month")
    if month := re.search(rf"\b(?:in|during|for|through|throughout)\s+(?:(next|this)\s+)?{MONTH}(?:\s+(20\d\d)\b)?", lower):
        which, number, year = month.group(1), MONTH_NAMES.index(month.group(2)[:3]) + 1, month.group(3)
        said = f"in {MONTHS_ALL[number - 1].capitalize()}{f' {year}' if year else ''}"
        if year:
            year = int(year)
        elif which:
            year = today.year + (which == "next" and number <= today.month)
        else:
            year = today.year + (1 if number < today.month and not past else 0)
            if number > today.month and past and re.search(r"\b(?:did|was|were|had)\b", lower):  # "what did I have in September?", in January
                year -= 1
        first = date(year, number, 1)
        return span(first, month_end(first), said)
    if (named := next((i for i, name in enumerate(DAY_NAMES) if re.search(rf"\b{name}s?\b", lower)), None)) is not None:
        last = bool(re.search(rf"\blast {DAY_NAMES[named]}\b", lower))
        if past or last:
            return one(today - timedelta(days=(today.weekday() - named) % 7 or (7 if last else 0)))
        ahead = (named - today.weekday()) % 7 or (7 if re.search(rf"\bnext {DAY_NAMES[named]}\b", lower) else 0)
        return one(today + timedelta(days=ahead))
    return None


# What falls due ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Due:
    """The days something is to fall due in, and how to say it ("due by Friday September 25", "overdue").

    ``spans``: the days, as (first, last) pairs with both ends in ("tomorrow or Friday" is two). ``up_to``: asked by a
    day ("by Friday"), or of what is still to come of a period ("this month", from today on), so what is overdue
    already is worth a word. ``other``: asked for what falls due on any day but those ("not overdue"), or on none.
    ``undated``: asked for what has no due date at all."""

    spans: tuple[tuple[date, date], ...]
    said: str
    up_to: bool = False
    other: bool = False
    undated: bool = False

    def holds(self, day: date) -> bool:
        return any(first <= day <= last for first, last in self.spans) is not self.other


_COUNTS = {
    "a": 1, "an": 1, "one": 1, "couple": 2, "two": 2, "three": 3, "few": 5, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "fourteen": 14, "fifteen": 15, "twenty": 20, "thirty": 30, "sixty": 60, "ninety": 90,
}
_COUNT = rf"(?:a\s+(?:couple(?:\s+of)?|few)|couple\s+of|{'|'.join(sorted(_COUNTS, key=len, reverse=True))}|\d{{1,3}})"
_COUNTED = rf"{_COUNT}\s+(?:(?:business|working)\s+)?(?:days?|weeks?|months?)\b"
_SHORT_DAY = r"(?:mon|tues?|weds?|thu(?:rs?)?|fri|sat|sun)\b\.?"
_A_DATE = (
    rf"(?:\d{{4}}-\d{{2}}-\d{{2}}\b|{_A_MONTH}\s*\d{{1,2}}(?:st|nd|rd|th)?\b(?:,?\s+20\d\d\b)?|"
    rf"(?:the\s+)?\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_A_MONTH}(?:,?\s+20\d\d\b)?|\d{{1,2}}/\d{{1,2}}(?:/(?:\d{{4}}|\d{{2}}))?\b|"
    r"(?:the\s+)?\d{1,2}(?:st|nd|rd|th)\b)"
)
# "5pm Friday", "end of day tomorrow", "noon on the 15th": the day is what counts.
_CLOCK = r"(?:(?:\d{1,2}(?::\d\d)?\s*(?:am|pm)|noon|midnight|eod|cob|(?:the\s+)?(?:end|close)\s+of\s+(?:the\s+)?(?:day|business))\s+(?:on\s+)?)"
_UNIT = r"(?:week(?:end)?|month|quarter|year)"
_A_PERIOD = (
    rf"(?:{_CLOCK}?(?:"
    r"(?:the\s+)?day\s+after\s+tomorrow\b|today\b|tonight\b|tomorrow\b|yesterday\b|"
    rf"(?:(?:this|next|last|coming|this\s+coming)\s+)?(?:{WEEKDAY}s?\b|{_SHORT_DAY})(?:,?\s+(?:the\s+)?{_A_DATE})?|{_A_DATE})|"
    rf"(?:the\s+)?(?:very\s+)?end\s+of\s+(?:(?:the|this|next)\s+)?(?:{_UNIT}\b|{_A_MONTH}(?:\s+20\d\d\b)?|(?:day|business)\b)|"
    r"(?:month|quarter|year|week)[\s-]+end\b|(?:eod|cob|eow|eom|eoq|eoy|close\s+of\s+business)\b|"
    rf"(?:the\s+)?(?:next|coming|following)\s+{_COUNTED}|{_COUNTED}(?:\s+from\s+(?:now|today))?|"
    rf"(?:the\s+)?(?:first|last)\s+week\s+(?:of|in)\s+{_A_MONTH}(?:\s+20\d\d\b)?|"
    rf"the\s+week\s+of\s+{_A_DATE}|"
    rf"the\s+week\s+after(?:\s+(?:next|that)\b|\s+{_A_DATE}|(?=\s*(?:$|[?.!,;]|(?:and|or|from|for)\b)))|"
    rf"(?:this|the\s+next|next|the\s+coming|this\s+coming|the\s+current|current|the|last)\s+{_UNIT}\b|"
    rf"(?:(?:next|this)\s+)?{_A_MONTH}(?:\s+20\d\d\b)?|q[1-4]\b(?:\s+20\d\d\b)?)"
)
_UP_TO = (
    r"(?:by|before|until|till|up\s+to|through|thru|prior\s+to|ahead\s+of|no\s+later\s+than|not\s+later\s+than|on\s+or\s+before|"
    r"at\s+the\s+latest\s+by)"
)
_PREP = rf"(?:{_UP_TO}|on\s+or\s+after|on|in|within|during|over|for|after|later\s+than|from|starting|since|at)"
_NTH = r"(?:st|nd|rd|th)?"
# "Oct 5-9", "between October 5 and 9", "from Oct 5th to 9th", and "5-9 October".
_MONTH_DAYS = (
    rf"(?:(?:from\s+)?{_A_MONTH}\s*\d{{1,2}}{_NTH}(?:\s*[-–—]\s*|\s+(?:to|through|thru|until|till)\s+)\d{{1,2}}{_NTH}|"
    rf"between\s+{_A_MONTH}\s*\d{{1,2}}{_NTH}\s+and\s+\d{{1,2}}{_NTH})(?:,?\s+20\d\d)?\b(?![/\d])"
)
_DAYS_MONTH = (
    rf"(?:(?:from\s+)?(?:the\s+)?\d{{1,2}}{_NTH}(?:\s*[-–—]\s*|\s+(?:to|through|thru|until|till)\s+)(?:the\s+)?|"
    rf"between\s+(?:the\s+)?\d{{1,2}}{_NTH}\s+and\s+(?:the\s+)?)\d{{1,2}}{_NTH}\s+(?:of\s+)?{_A_MONTH}(?:,?\s+20\d\d\b)?(?!\s*\d)"
)
_RANGE = (
    rf"(?:between\s+{_A_PERIOD}\s+and\s+{_A_PERIOD}|(?:from\s+)?{_A_PERIOD}(?:\s+(?:to|through|thru|until|till)\s+|\s*[-–—]\s*){_A_PERIOD}|"
    rf"{_MONTH_DAYS}|{_DAYS_MONTH})"
)
_ONE = rf"(?:{_RANGE}|(?:{_PREP}\s+)?{_A_PERIOD})"
_NEXT_ONE = r"\s*(?:,\s*(?:(?:or|and|and/or)\s+)?|\s(?:or|and|and/or|&)\s+)(?:due\s+)?"
_LIST = rf"{_ONE}(?:{_NEXT_ONE}{_ONE})*"

_DUE = r"(?<!past\s)(?<!past-)\b(?:due(?:\s+dates?)?|payable)\b"
_ANCHOR = rf"(?P<anchor>{_DUE}|\bdeadlines?\b)"
_JOINING = (
    r"(?:\s+(?:for\s+(?:payment|review|approval)|to\s+be\s+(?:paid|done|filed|sent)|back|in\s+full|or\s+payable|and\s+payable|up|"
    r"are|is|do|we|i|have|has|got|there|coming|falling|set|sometime|any\s*time|either)\b)*"
)
# Someone did something on the day named, so it isn't a deadline: "due on the invoice Maya sent on Friday".
_DONE_THEN = when_used(r"\b(?:sent|received|got|came|dated|e-?mailed|wrote|arrived|issued|asked|said|mentioned)\b", re.I)
_NAMED_DUE = (
    # "due Friday", "due for payment next week", "deadlines this month"
    when_used(rf"{_ANCHOR}{_JOINING}\s+(?P<when>{_LIST})", re.I),
    # "due to the auditors by Friday", "due from Maya this week"
    when_used(rf"{_ANCHOR}(?P<between>[^.?!;]{{0,60}}?)\s(?P<when>(?=(?:{_UP_TO}|within|between|in\s+the\s+next)\s){_LIST})", re.I),
    when_used(rf"{_ANCHOR}(?P<between>\s+(?:from|to|for)(?:\s+[^\s.?!;]+){{1,4}}?)\s+(?P<when>{_LIST})", re.I),
    # "By Friday, what is due?"
    when_used(rf"^\W*(?:and\s+|so\s+|what\s+about\s+)?(?P<when>{_LIST})[\s,:]+(?P<between>[^.?!;]{{0,60}}?){_ANCHOR}", re.I),
)
# "What do we owe by Friday?", "what do I need to do before Thursday?": a deadline without the word.
_MEANT_DUE = (
    when_used(
        r"\b(?P<anchor>pay|paid|owe[ds]?|do|done|finish(?:ed)?|completed?|submit(?:ted)?|filed?|send|handled?|reply|approved?|signed?|need(?:s|ed)?)\b"
        rf"(?P<between>[^.?!;]{{0,40}}?)\s(?P<when>(?={_UP_TO}\s){_LIST})",
        re.I,
    ),
    when_used(rf"\b(?P<anchor>(?:to|must|should\s+(?:i|we)|(?:i|we)\s+(?:must|should))\s+pay|(?:i|we)\s+owe)\s+(?P<when>{_LIST})", re.I),
    # "My tasks for Thursday", "any to-dos tomorrow?", "what's on my plate Friday": all that is due then.
    when_used(
        rf"\b(?P<anchor>(?:(?:my|our|any)\s+)?(?:tasks|to-?dos)|on\s+my\s+plate)\b"
        rf"(?P<between>(?:\s+(?:do\s+(?:i|we)\s+have|are\s+there|have\s+(?:i|we)\s+got))?)\s+(?P<when>{_LIST})",
        re.I,
    ),
)
_LATE = when_used(
    rf"\b(?P<late>(?:(?P<how>(?:more|longer)\s+than|over|at\s+least)\s+(?P<days>{_COUNT})\s+days?\s+)?(?:overdue|past[\s-]+due)|"
    rf"(?:(?P<how_late>(?:more|longer)\s+than|over|at\s+least)\s+(?P<days_late>{_COUNT})\s+days?\s+late)|"
    r"(?<!too\s)(?<!as\s)(?<!running\s)(?<!of\s)late(?!\s+(?:fees?|charges?|penalt\w+|interest|notices?|"
    rf"payment\s+(?:fees?|penalt\w+)|night|afternoon|morning|evening|last|this|in|as|{_A_MONTH})))\b",
    re.I,
)
# "What is overdue on this statement?": the document's own lines, not the mail that falls due.
_ON_A_DOCUMENT = when_used(
    r"\b(?:on|in|from|per|of)\s+(?:this|that|these|those|the|my|our|their|its|his|her|an?)\b[^?.!,;]{0,60}?(?<!to-do )(?<!to do )(?<!todo )"
    r"\b(?:statement|aging|ageing|report|ledger|schedule|register|list(?:ing)?|file|workbook|spreadsheet|sheet|attachment|document|pdf|table|tab|"
    r"letter|contract|memo)s?\b",
    re.I,
)
_WHEN_IS_IT = when_used(r"\bwhen(?:['’]?s| is| are| was| were| do| does| will)?\b[^?.!]*\b(?:due|payable|deadlines?|pay)\b", re.I)
_OR_NEXT = when_used(r"\b(this|last)(\s+)(week|month|quarter|year)(\s+(?:or|and)\s+(?:the\s+)?next)\b(?!\s+\w)", re.I)


def on_a_document(question: str) -> bool:
    """"What is overdue on this statement?", "which invoices are late on the aging?": what a document's own lines say."""
    return bool(_ON_A_DOCUMENT.search(question or ""))


def _plain(question: str) -> str:
    """The question for reading a deadline: "this week or next" as "this week or next week", and no amounts ("due over
    $5,000 by Friday")."""
    return _OR_NEXT.sub(r"\1\2\3\4 \3", without_amount(question))


def _due_found(text: str) -> tuple[re.Match | None, re.Match | None]:
    """The words of ``text`` (a ``_plain`` question) that name a deadline's days, and those that say overdue."""
    if on_a_document(text) or _WHEN_IS_IT.search(text):  # a document's own lines, or it asks for the day itself
        return None, None
    for pattern in _NAMED_DUE + (() if _PAST.search(text) else _MEANT_DUE):  # not "what did we pay by Friday?"
        for match in pattern.finditer(text):
            if not _DONE_THEN.search(match.groupdict().get("between") or ""):
                return match, _LATE.search(text)
    return None, _LATE.search(text)


# "Which are not overdue?", "the ones that aren't due this week"; not "not due by Friday" nor "not due until May", which mean days after.
_NOT_THEN = when_used(r"(?:\bnot|n['\u2019]t)\s+(?:(?:yet|already|currently)\s+)?$", re.I)
_NOT_BEFORE = when_used(r"(?:until|till?|before|prior\s+to)\s+", re.I)


def _not_until(text: str, match: re.Match, piece: str, today: date) -> date | None:
    """The first day of "not due until January": what isn't due before it, where "due until January" is up to it."""
    if not (said := _NOT_BEFORE.match(piece)) or not _NOT_THEN.search(text[max(0, match.start("anchor") - 30) : match.start("anchor")]) or _IS_ONE.match(text):
        return None
    period = _days(piece[said.end() :], today, past=False, to_come=True)
    return period[0] if period and period[0] > today else None


_IS_ONE = when_used(r"\W*is\s+(?!any|there\b)", re.I)  # "is TC-20418 not overdue?": whether that one is


# "Which bills don't have a due date?", "bills with no due date".
_NO_DATE = when_used(r"(?:\b(?:no|without(?:\s+an?y?)?|missing(?:\s+an?|\s+the(?:ir)?)?|lack\w*(?:\s+an?)?)|(?:n['\u2019]?t|\bnot)\s+(?:have|show|say|list|got)(?:\s+(?:an?y?|the(?:ir)?))?)\s+due\s+dates?\b", re.I)


def _undated(text: str) -> re.Match | None:
    return None if on_a_document(text) or not re.search(r"\b(?:bills?|invoices?)\b", text, re.I) else _NO_DATE.search(text)


def due(question: str, today: date) -> Due | None:
    """The days a question asks what falls due in: "by" a day (from today to it), "on" one, a week, a month, "in the
    next 7 days", "between" two days, "after" one, several of them ("tomorrow or Friday"), or overdue; None when it
    names none ("what's due?"), asks for the day itself ("when is it due?"), or asks about a document's own lines."""
    text = _plain(question)
    if _undated(text):
        return Due((), "without a due date", undated=True)
    match, late = _due_found(text)
    parts: list[tuple[date, date, str, bool]] = []
    if match is not None:
        past, prep = bool(re.search(r"\b(?:was|were|did|had)\b", text, re.I)) and not _DUE_AHEAD.search(text), ""
        to_come = bool(re.search(r"\b(?:will|(?:coming|falling)\s+due|upcoming)\b", text, re.I))
        for piece in _pieces(match.group("when")):
            if (found := _part(piece, today, prep, past=past, to_come=to_come)) is None:
                return None
            first, last, said, up_to, prep = found
            if (up_to or first == today or first == date.min) and (starts := _not_until(text, match, piece, today)):
                first, last, said, up_to = starts, date.max, f"from {_day(starts)} on", False
            if first > today and (_WAS_DUE.search(text) or _HAD_DUE.search(text)) and not re.search(r"\b(?:next|this|20\d\d)\b", piece, re.I):
                first, last, said = _a_year_back(first, last, said)
            parts.append((first, last, said, up_to))
    words = f"due {' or '.join(part[2] for part in parts)}" if parts else ""
    spans = [part[:2] for part in parts]
    if late is not None:
        typed = " ".join((late.group("days") or late.group("days_late") or "").lower().split())
        long = int(typed) if typed.isdigit() else _COUNTS.get(re.sub(r"^a (?=couple|few)| of$", "", typed), 0)
        least = (late.group("how") or late.group("how_late") or "").lower().startswith("at")
        spans.insert(0, (date.min, today - timedelta(days=long + (0 if least and long else 1))))
        how = f"{'at least' if least else 'more than'} {long} day{'' if long == 1 else 's'} overdue" if long else "overdue"
        words = f"{how} or {words}" if words else how
    if spans and (match is None or late is None):
        begins = late.start("late") if late is not None else match.start("anchor")
        if _NOT_THEN.search(text[max(0, begins - 30): begins]) and not _IS_ONE.match(text) and (late is not None or not re.search(rf"\b(?:{_UP_TO}|after|since)\b", match.group("when"), re.I)):
            return Due(tuple(spans), f"not {words}", other=True)
    return Due(tuple(spans), words, up_to=late is None and any(up_to or first == today and (first < last or said.startswith("this ")) for first, last, said, up_to in parts)) if spans else None


# "What was due in September?", asked in January: the September gone by. "Did they send the invoice due in March?"
# may well mean the March to come.
_WAS_DUE = when_used(r"\b(?:was|were)\b(?:\s+\w+){0,3}?\s+(?:over)?due\b", re.I)


def _a_year_back(first: date, last: date, said: str) -> tuple[date, date, str]:
    """A month or a quarter still to come, as the one a year before; anything else as it is."""
    if found := re.fullmatch(r"(?P<how>(?:due )?in (?:the (?:first|last) week of )?(?:Q[1-4]|[A-Z][a-z]+))(?: \d{4})?", said):
        first = first.replace(year=first.year - 1)
        end = month_end(date(last.year - 1, last.month, 1))  # February's, in a year of either length
        return first, end if last == month_end(last) else last.replace(year=last.year - 1), f"{found['how']} {first.year}"
    if last == date.max and first.day == 1:  # "since September"
        first = first.replace(year=first.year - 1)
        return first, last, f"from {_day(first)} {first.year} on"
    return first, last, said


_EACH = when_used(rf"(?:{_NEXT_ONE})?(?P<one>{_ONE})", re.I)


def _pieces(text: str) -> Iterator[str]:
    """The periods named one after the other: "tomorrow or on Thursday" is "tomorrow" and "on Thursday"."""
    at = 0
    while (match := _EACH.match(text, at)) is not None:
        yield match.group("one")
        at = match.end()


_WEEKS_END = when_used(r"eow|week[\s-]+end|(?:the\s+)?(?:very\s+)?end\s+of\s+(?:(?:the|this)\s+)?week", re.I)


def _day(day: date) -> str:
    return f"{day:%A %B} {day.day}"


def _part(text: str, today: date, before: str, *, past: bool, to_come: bool = False) -> tuple[date, date, str, bool, str] | None:
    """One period as (first day, last day, how it is said, whether it was asked "by" a day, its preposition).
    ``before``: the preposition of the period before it, which "by Thursday or Friday" says once. ``to_come``: it asks about
    what will fall due, as "by" and "before" a month do too."""
    text = " ".join(text.lower().split())
    if ends := _range(text, today):
        return *ends, f"from {_day(ends[0])} to {_day(ends[1])}", False, ""
    match = re.fullmatch(rf"(?:(?P<prep>{_PREP})\s+)?(?P<when>{_A_PERIOD})", text, re.I)
    if match is None or (text == "may" and not before):  # "is anything due, may I ask"
        return None
    prep, when = match.group("prep") or before or "", match.group("when")
    if not past and prep in {"", "at"} and _WEEKS_END.fullmatch(when):
        prep = "by"  # "due end of week" is all of it up to then, not what falls on the Sunday
    ahead = to_come or prep in {"before", "prior to", "ahead of"} or bool(re.fullmatch(_UP_TO, prep))
    if (found := _days(when, today, past=past, to_come=ahead)) is None:
        return None
    first, last, said, one_day = found
    if prep in {"after", "later than"}:
        return last + timedelta(days=1), date.max, f"after {_day(last) if one_day else said.removeprefix('in ')}", False, prep
    if prep in {"from", "on or after", "starting", "since"}:
        return first, date.max, f"from {_day(first)} on", False, prep
    if prep in {"before", "prior to", "ahead of"} and not re.search(r"\bend\b|^eo|^cob", when):
        last = first - timedelta(days=1)
        return today if last >= today else date.min, last, f"before {_day(first)}", last >= today, prep
    if re.fullmatch(_UP_TO, prep):
        said = {"today": "today", "tomorrow": "by tomorrow"}.get(said, f"by {_day(last)}")
        return today if last >= today else date.min, last, said, last >= today, prep
    return first, last, said, False, prep


def _range(text: str, today: date, *, past: bool = False) -> tuple[date, date] | None:
    """"Between Monday and Friday", "Sep 24 to Oct 2", "Sep 24-30": the first and the last day; the last ones gone by
    when ``past``."""
    if re.fullmatch(rf"{_MONTH_DAYS}|{_DAYS_MONTH}", text, re.I):
        month, year = re.search(MONTH, text, re.I), re.search(r"\b20\d\d\b", text)
        start, end = re.findall(r"\d+", re.sub(r"\b20\d\d\b", " ", text))[:2]
        first = named_day(f"{'was ' if past else ''}{month.group(1)} {start}{f', {year.group(0)}' if year else ''}", today, deadline=True)
        try:
            last = first.replace(day=int(end)) if first else None
        except ValueError:
            return None
        return (first, last) if last and last >= first else None
    match = re.fullmatch(rf"between\s+({_A_PERIOD})\s+and\s+({_A_PERIOD})", text, re.I) or re.fullmatch(
        rf"(?:from\s+)?({_A_PERIOD})(?:\s+(?:to|through|thru|until|till)\s+|\s*[-–—]\s*)({_A_PERIOD})", text, re.I
    )
    if match is None:
        return None
    start, end = (_days(match.group(n), today, past=past) for n in (1, 2))
    if start is None or end is None:
        return None
    first, last = start[0], end[1]
    # "What came in from Dec 28 to Jan 3?", asked on January 1: the Jan 3 to come, not the one a year ago.
    if past and last < first and (first - last).days >= 7 and (ahead := _days(match.group(2), today, past=False)):
        if first <= ahead[1] <= first + timedelta(days=92):
            last = ahead[1]
    if past and last < first and (first - last).days < 7:  # "Monday to Wednesday" of the week gone by
        first -= timedelta(days=7)
    if last < first and (first - last).days < 7:  # "Monday to Friday" asked on a Tuesday: next week's Friday
        last += timedelta(days=7)
    return (first, last) if first <= last else None


def _days(text: str, today: date, *, past: bool, to_come: bool = False) -> tuple[date, date, str, bool] | None:
    """A period on its own, as (first day, last day, how it is said with its preposition, whether it is one day)."""
    text = re.sub(rf"^{_CLOCK}(?=\S)", "", re.sub(r"\s+", " ", text.lower()).strip(" ."))
    sunday = today + timedelta(days=6 - today.weekday())

    def one(day: date, said: str = "") -> tuple[date, date, str, bool]:
        return day, day, said or f"on {_day(day)}", True

    def quarter(day: date) -> tuple[date, date]:
        first = date(day.year, (day.month - 1) // 3 * 3 + 1, 1)
        return first, month_end(first.replace(month=first.month + 2))

    if text in {"today", "tonight", "eod", "cob", "close of business"} or re.fullmatch(r"(?:the )?(?:very )?end of (?:the )?(?:day|business)", text):
        return one(today, "today")
    if text == "tomorrow":
        return one(today + timedelta(days=1), "tomorrow")
    if text.endswith("day after tomorrow"):
        return one(today + timedelta(days=2))
    if text == "yesterday":
        return one(today - timedelta(days=1), "yesterday")
    if ended := re.fullmatch(rf"(?:the )?(?:very )?end of (?:(?:the|this|(next)) )?({_UNIT}|{_A_MONTH}(?: 20\d\d)?)", text):
        named = f"{ended.group(1) or 'this'} {ended.group(2)}" if re.fullmatch(_UNIT, ended.group(2)) else ended.group(2)
        whole = _days(named, today, past=False)
        if not whole:
            return None
        return one(_end_gone_by(ended.group(2), whole[1], today) if past and not ended.group(1) else whole[1])
    short = {"eow": "week", "eom": "month", "eoq": "quarter", "eoy": "year"}.get(text)
    if short or (named := re.fullmatch(r"(week|month|quarter|year)[ -]+end", text)):
        unit = short or named.group(1)
        last = _days(f"this {unit}", today, past=False)[1]
        return one(_end_gone_by(unit, last, today) if past else last)
    counted = re.fullmatch(rf"(?:(?:the )?(?:next|coming|following) )?({_COUNT}) (?:(business|working) )?(days?|weeks?|months?)(?: from (?:now|today))?", text)
    if counted or (rolling := re.fullmatch(r"the next (?:(week)|(month)|(quarter)|(year))", text)):
        if counted:
            words = re.sub(r"^a (?=couple|few)| of$", "", counted.group(1))
            count, unit, working = int(words) if words.isdigit() else _COUNTS[words], counted.group(3).rstrip("s"), bool(counted.group(2))
        else:
            count, unit, working = 1, rolling.group(0).split()[-1], False
        if unit == "day":
            last = _working_days_on(today, count) if working else today + timedelta(days=count)
        else:
            last = today + timedelta(days=7 * count) if unit == "week" else _months_on(today, count * {"month": 1, "quarter": 3, "year": 12}[unit])
        kind = f"{'business ' if working and unit == 'day' else ''}{unit}{'' if count == 1 else 's'}"
        return today, last, f"in the next {'' if count == 1 else f'{count} '}{kind}, through {_day(last)}", False
    if weekly := re.fullmatch(rf"(?:the )?(first|last) week (?:of|in) ({_A_MONTH}(?: 20\d\d)?)", text):
        if (whole := _days(weekly.group(2), today, past=past, to_come=to_come)) is None:
            return None
        first, last = (whole[0], whole[0] + timedelta(days=6)) if weekly.group(1) == "first" else (whole[1] - timedelta(days=6), whole[1])
        return first, last, f"in the {weekly.group(1)} week of {whole[2].removeprefix('in ')}", False
    if text.startswith("the week of "):
        if (day := named_day(re.sub(r"(?<= )(?=\d{1,2}(?:st|nd|rd|th)$)", "the ", text), today, deadline=True)) is None:
            return None
        first = day - timedelta(days=day.weekday())
        return first, first + timedelta(days=6), f"in the week of {_day(first)}", False
    if text.startswith("the week after"):  # next week's, or a date's: "the week after Christmas"
        if (dated := re.sub(r"^the week after ?(?:next|that)?", "", text)) and (day := named_day(dated, today, deadline=True)):
            return day + timedelta(days=1), day + timedelta(days=7), f"in the week after {_day(day)}", False
        return sunday + timedelta(days=8), sunday + timedelta(days=14), f"in the week of {_day(sunday + timedelta(days=8))}", False
    if unit := re.fullmatch(rf"(this|next|the|last|the coming|this coming|current|the current) ({_UNIT})", text):
        which = unit.group(1) if unit.group(1) in {"next", "last"} else "this"
        step = {"last": -1, "this": 0, "next": 1}[which]
        if unit.group(2) == "week":
            first = sunday + timedelta(days=7 * step - 6)
            last = first + timedelta(days=6)
        elif unit.group(2) == "weekend":
            last = sunday + timedelta(days=7 * step)
            first = last - timedelta(days=1)
        elif unit.group(2) == "month":
            first = _months_on(today.replace(day=1), step)
            last = month_end(first)
        elif unit.group(2) == "quarter":
            first, last = quarter(_months_on(quarter(today)[0], 3 * step))
        else:
            first, last = date(today.year + step, 1, 1), date(today.year + step, 12, 31)
        # What is still to come of it, unless it is asked about as gone by: "what was due this week?".
        return first if step or past else max(first, today), last, f"{which} {unit.group(2)}", False
    if quartered := re.fullmatch(r"q([1-4])(?: (20\d\d))?", text):
        first, last = quarter(date(int(quartered.group(2) or today.year), int(quartered.group(1)) * 3, 1))
        if not quartered.group(2) and past and first > today:  # "what came in Q4?", asked in January
            first, last = quarter(first.replace(year=first.year - 1))
        elif not quartered.group(2) and not past:
            # A quarter only just closed is still the one meant: "what's due in Q4?" asked in January.
            before = quarter(first.replace(year=first.year - 1))
            if (today - before[1]).days <= 92:
                first, last = before
            elif (today - last).days > 92:
                first, last = quarter(first.replace(year=first.year + 1))
        return first, last, f"in Q{quartered.group(1)} {first.year}", False
    if month := re.fullmatch(rf"(?:(next|this) )?{MONTH}(?: (20\d\d))?", text):
        which, number = month.group(1), MONTH_NAMES.index(month.group(2)[:3]) + 1
        if month.group(3):
            year = int(month.group(3))
        elif which:
            year = today.year + (which == "next" and number <= today.month)
        else:
            # "Who do we owe for November?", asked in December: the month just gone by, not the one eleven months off.
            back = 0 if to_come and not past else MONTHS_BACK
            ahead = number < today.month and today.month - number > back and not past
            year = today.year + (1 if ahead else 0) - (1 if number - today.month >= 12 - back else 0)
        first = date(year, number, 1)
        return first, month_end(first), f"in {MONTHS_ALL[number - 1].capitalize()}{'' if first.year == today.year else f' {first.year}'}", False
    # "15th" as "the 15th", and a day gone by when that is what is asked about ("what was due on March 3?").
    dated = re.sub(r"^(?=\d{1,2}(?:st|nd|rd|th)$)", "the ", text)
    if (day := named_day(f"was {dated}" if past else dated, today, deadline=True)) is not None:
        return one(day)
    if named := re.fullmatch(rf"(?:(this|next|last|coming|this coming) )?({WEEKDAY}s?|{_SHORT_DAY})", text):
        number = next(i for i, full in enumerate(DAY_NAMES) if full.startswith(named.group(2)[:3]))
        if past or named.group(1) == "last":
            return one(today - timedelta(days=(today.weekday() - number) % 7 or 7))
        return one(today + timedelta(days=(number - today.weekday()) % 7 or (7 if named.group(1) == "next" else 0)))
    return None


def _end_gone_by(unit: str, end: date, today: date) -> date:
    """The end of a month, quarter or year that has been, for "what was due at year end?" asked in January."""
    months = {"month": 1, "quarter": 3, "year": 12}.get(unit)
    return month_end(_months_on(end.replace(day=1), -months)) if months and end > today else end


def _months_on(day: date, count: int) -> date:
    months = day.year * 12 + day.month - 1 + count
    first = date(months // 12, months % 12 + 1, 1)
    return first.replace(day=min(day.day, month_end(first).day))


def _working_days_on(day: date, count: int) -> date:
    while count:
        day += timedelta(days=1)
        count -= day.weekday() < 5
    return day


# The days a question about the calendar names ---------------------------------------------------------------------


@dataclass(frozen=True)
class Days:
    """The days a question about the calendar names: ``parts``, the earliest first, each as (first day, last day, how
    it is said: "on Friday September 25", "next week")."""

    parts: tuple[tuple[date, date, str], ...]


def said_together(said: list[str], joint: str = "and") -> str:
    """"on Thursday September 24 and Friday September 25", of what each part says."""
    words = [part.removeprefix("on ") if index and said[index - 1].startswith("on ") else part for index, part in enumerate(said)]
    return f"{', '.join(words[:-1])} {joint} {words[-1]}" if len(words) > 1 else "".join(words)


_THIS_DAY = when_used(r"\bthis\s+(?:morning|afternoon|evening)\b", re.I)
# "Oct 5 and 6": the second one's month is the first one's.
_AND_THE_DAY = when_used(rf"\b({_A_MONTH})(\s*\d{{1,2}}{_NTH})(\s+(?:and|or|&)\s+)(?=\d{{1,2}}{_NTH}\s*(?:[?!.;,]|$))", re.I)
_GONE_BY = when_used(rf"\b(?:last|past|previous)\s+(?P<count>{_COUNT}\s+(?P<unit>day|week|month)s?)\b", re.I)
_NAMED_DAYS = when_used(rf"(?<![\w$€£/.-]){_LIST}(?!\w|-[a-z])", re.I)
_A_WEEKDAY = when_used(rf"(?:(?P<which>this|next|last|coming|this coming)\s+)?(?P<day>{WEEKDAY})s?", re.I)
_THE_WEEK = when_used(r"(?:this|next|last|the|the coming|this coming|the current|current)\s+week|the\s+week\s+of\s.+", re.I)
# "Tuesday or Wednesday next week", "next week on Monday": the days of that week.
_DAY_OF_WEEK = when_used(rf"\b{WEEKDAY}s?\s+(?:(?:in|of)\s+)?(?:this|next|last|the)\s+week\b|\b(?:this|next|last)\s+week\s+(?:on\s+)?{WEEKDAY}\b", re.I)


def days(question: str, today: date) -> Days | None:
    """The days a question about the calendar names, every one of them: "Thursday or Friday", "today and tomorrow", "Oct
    5-9", "between Monday and Wednesday", "the next two weeks", "until Friday". One day, week or month on its own is
    read by ``period``. None when it names none."""
    text = _THIS_DAY.sub("today", _OR_NEXT.sub(r"\1\2\3\4 \3", " ".join((question or "")[:2000].split())))
    text = _AND_THE_DAY.sub(r"\1\2\3\1 ", text)
    past = _looks_back(text)
    found: list[tuple[str, date, date, str, bool]] = []  # the words, the days, how they are said, and if they are several
    if gone := _GONE_BY.search(text):
        count = " ".join(gone.group("count").lower().split())
        if ahead := _days(f"next {count}", today, past=False):
            found.append((count, today - (ahead[1] - today), today, f"in the last {count}", True))
        text = f"{text[: gone.start()]} {text[gone.end():]}"
    for match in _NAMED_DAYS.finditer(text):
        prep, several = "", len(list(_pieces(match.group()))) > 1
        alone = re.match(r"\s*(?:[?!.;,]|$)", text[match.end():]) is not None  # "before Friday?", not "before Friday's call"
        for piece in _pieces(match.group()):
            words = " ".join(piece.lower().split())
            split = re.fullmatch(rf"(?:(?P<prep>{_PREP})\s+)?(?P<when>.+)", words)
            prep = split.group("prep") or prep
            if part := _asked(words, split.group("when"), prep, today, past=past, several=several, alone=alone):
                found.append((split.group("when"), *part))
    if _DAY_OF_WEEK.search(text) and (week := next((part for part in found if _THE_WEEK.fullmatch(part[0])), None)):
        monday = week[2] - timedelta(days=6)
        of_it = [_A_WEEKDAY.fullmatch(part[0]) for part in found]
        found = [
            (part[0], day := monday + timedelta(days=DAY_NAMES.index(plain_letters(named.group("day")))), day, f"on {_day(day)}", True)
            for part, named in zip(found, of_it) if named
        ] + [part for part, named in zip(found, of_it) if not named and part is not week]
    # A weekday beside a date it is ("Nov 23 (Monday)") is that date.
    dated = {first.weekday() for words, first, last, _said, _wide in found if first == last and re.search(r"\d", words)}
    parts: dict[tuple[date, date], str] = {}
    for words, first, last, said, _wide in found:
        weekday = _A_WEEKDAY.fullmatch(words)
        if weekday and first.weekday() in dated and (first, last) not in parts:
            continue
        if weekday and (weekday.group("which") or "").lower() == "next" and (first, last) in parts:  # "this Friday or next Friday"
            first = last = first + timedelta(days=7)
            said = f"on {_day(first)}"
        parts.setdefault((first, last), said)
    if len(parts) > 1:
        return Days(tuple((first, last, parts[first, last]) for first, last in sorted(parts)))
    if any(wide for *_rest, wide in found):
        return Days(tuple((first, last, said) for (first, last), said in parts.items()))
    if one := period(question, today):
        return Days(((one[0][0], one[0][-1], one[1]),))
    return Days(tuple((first, last, said) for (first, last), said in parts.items())) if parts else None  # "in Q4"


def _asked(words: str, when: str, prep: str, today: date, *, past: bool, several: bool, alone: bool) -> tuple[date, date, str, bool] | None:
    """One period of a calendar question as (first day, last day, how it is said, whether it is several days ``period``
    wouldn't read); None for words that only look like one ("the 5th meeting", "a month-end call", "the March close", a
    meeting of "two days")."""
    if ends := _range(words, today, past=past):
        first, last = ends
        return first, last, f"on {_day(first)}" if first == last else f"from {_day(first)} to {_day(last)}", True
    counted = re.search(rf"{_COUNTED}", when)
    if counted:
        if (past or not re.match(r"(?:the )?(?:next|coming|following)\b", when)) and (past or prep not in {"in", "within"}):
            return None
    elif re.search(r"\bend\b|-end\b|^(?:eo[wmqy]|eod|cob|close of business)$", when):
        if not re.fullmatch(_UP_TO, prep):  # "a month-end call"
            return None
    elif re.fullmatch(rf"(?:(?:next|this) )?(?:{_A_MONTH}|q[1-4])(?: 20\d\d)?", when):
        if prep not in {"in", "during", "for", "over", "through", "within"}:
            return None
    elif re.fullmatch(rf"\d{{1,2}}(?:st|nd|rd|th)|{_SHORT_DAY}", when) and not (several or prep in {"on", "from", "until", "by"}):
        return None
    if (read := _days(when, today, past=past)) is None:
        return None
    first, last, said, one_day = read
    if counted and "week" in when:  # to the end of that week: whichever way "the next two weeks" is meant, all of it
        last += timedelta(days=6 - last.weekday())
        said = re.sub(r", through .*", f", through {_day(last)}", said)
    if prep in {"before", "prior to", "ahead of"}:
        if alone and first > today and not past:
            return today, first - timedelta(days=1), f"before {_day(first)}", True
    elif re.fullmatch(_UP_TO, prep) and last > today and not past:
        return today, last, f"through {_day(last)}", True
    elif prep == "after" and alone and not past:  # three weeks of it, as a question that names no day gets
        return last + timedelta(days=1), last + timedelta(days=21), f"from {_day(last + timedelta(days=1))} to {_day(last + timedelta(days=21))}", True
    return first, last, said, bool(counted) or when.startswith("the week of")


def names_due(question: str) -> str:
    """How a question names a deadline: "due" ("due by Friday", "overdue"), "meant" ("what do I need to do by
    Friday?", which only counts when it names no mail of its own), or "" when it names none."""
    if _undated(text := _plain(question)):
        return "due"
    match, late = _due_found(text)
    if match is not None and match.re in _MEANT_DUE:
        return "meant" if late is None else "due"
    return "due" if match is not None or late is not None else ""


def deadline(question: str) -> tuple[str, str]:
    """The days a question names as when something is due, said or not ("due by Friday", "the January bills", "overdue"),
    and the question less them; ("", the question) when it names none, or says more of them than that."""
    text = re.sub(r"\b(week|month|quarter|year)['\u2019]?s\b", r"\1", _plain(question), flags=re.I)
    match, late = _due_found(text)
    if match is not None and late is not None:
        return "", question
    when = match.group("when") if match is not None else late.group("late") if late is not None else ""
    if not when and (found := _NAMED_DAYS.search(text)):
        when, text = found.group(0), _cut(text, [found.span()])
    elif when:
        text = without_due(text)
    if re.match(r"over\s+\d+\s+days\b", when, re.I):
        return f"{when} overdue", text  # "bills over 60 days"
    return re.sub(r"^(?:for|on|in|of|over|during)\s+(?:the\s+(?=next|coming))?", "", when.strip(), flags=re.I), text if when else question


def without_due(question: str) -> str:
    """The question less the days its deadline names, and the "due", "overdue" or "deadline" they go with."""
    text = _plain(question)
    if (none := _undated(text)) is not None:
        return _cut(text, [none.span()])
    match, late = _due_found(text)
    cut = [match.span("anchor"), match.span("when")] if match is not None else []
    return _cut(text, cut + ([late.span("late")] if late is not None else [])) if match is not None or late is not None else question or ""


def _cut(text: str, spans: list[tuple[int, int]]) -> str:
    for start, end in sorted(spans, reverse=True):
        text = f"{text[:start]} {text[end:]}"
    return text


# What a figure is to be -----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Amount:
    """What a figure is to be: over ``low`` and under ``high`` (either can be missing), the limit itself counted when
    ``low_in`` / ``high_in``. ``currency``: "" for dollars, "EUR" and so on; None when the question names none, and a
    figure is compared in whatever it is in. ``said``: "over $5,000", "between $1,000 and $5,000"."""

    low: float | None
    high: float | None
    low_in: bool
    high_in: bool
    currency: str | None
    said: str

    def holds(self, value: float | None) -> bool:
        if value is None:
            return False
        above = self.low is None or value > self.low or (self.low_in and value == self.low)
        return above and (self.high is None or value < self.high or (self.high_in and value == self.high))

    def compares(self, currency: str) -> bool:
        """Whether a figure in ``currency`` can be held against it: €900 is not over or under $1,000."""
        if self.currency is None or self.currency == currency:
            return True
        # "¥" on a bill may be the yen asked about, and "kr" the Danish ones.
        # "Dinars" with no country are any of them.
        return (self.currency == "dinars" and currency in DINARS) or currency in VAGUE.get(self.currency, ()) or self.currency in VAGUE.get(currency, ())


_SIGNS = {"$": "", "us$": "", "usd": "", "ca$": "CAD", "cad": "CAD", "€": "EUR", "eur": "EUR", "£": "GBP", "gbp": "GBP",
          "a$": "AUD", "nz$": "NZD", "mx$": "MXN", "aud": "AUD", "nzd": "NZD", "mxn": "MXN", "chf": "CHF", "yen": "JPY", "yuan": "CNY", "rand": "ZAR", "dinar": "dinars", "dinars": "dinars", "¥": "¥",
          **{code.lower(): "CNY" if code == "RMB" else code for code in MORE_CODES.split("|")}, **{sign.lower(): code for sign, code in SIGNS_OF.items()}}
# The signs and codes a question's figure can be written with, the longest first ("HK$" before "$").
_SIGNED = "|".join(sorted((re.escape(sign) for sign in _SIGNS if not sign.isalpha() or not sign.isascii()), key=len, reverse=True))
_CODED = "USD|CAD|EUR|GBP|AUD|NZD|MXN|CHF|" + MORE_CODES
_NUMBER = r"\d+(?:,\d{3})*(?:\.\d+)?(?![\d,]*\d)"
_TIMES = r"\s?(?:k|m|mm|thousand|million|grand)\b"
_FIGURE = (
    rf"(?:(?:{_SIGNED}|(?:{_CODED})\b)\s*{_NUMBER}(?:{_TIMES})?(?![a-z]|\s*%)|"
    rf"{_NUMBER}(?:{_TIMES})?\s*(?:dollars|bucks|euros?|pounds|yen|yuan|rand|(?:(?:kuwaiti|bahraini|jordanian|tunisian|libyan|iraqi)\s+)?dinars?|omani\s+rials?|{_CODED})\b|{_NUMBER}{_TIMES}|"
    # Not "over 30 days", "more than 100 emails", "under 10%", "above 2/3" or a code that starts with figures.
    rf"{_NUMBER}"
    r"(?![a-z]|/\d|-\d+-|\s*(?:%|percent\b|(?:business\s+|working\s+)?(?:days?|weeks?|months?|years?|hours?|hrs?|minutes?|mins?|seconds?|e-?mails?|messages?|pages?|"
    r"items?|units?|people|employees|rows?|lines?|files?|attachments?|invoices?|bills?|vendors?|times)\b)))"
)
_MORE, _LESS = r"(?:more|greater|larger|bigger|higher|older)", r"(?:less|smaller|lower|fewer|cheaper)"
_OVER = rf"(?:over|above|{_MORE}\s+than|exceed(?:s|ing|ed)?|in\s+excess\s+of|north\s+of|upwards?\s+of|beyond|>)"
_UNDER = rf"(?:under|below|{_LESS}\s+than|beneath|<)"
_NOT = r"(?:not|no|isn['’]?t|aren['’]?t|don['’]?t|doesn['’]?t)"
_AT_LEAST = rf"(?:at\s+least|{_NOT}\s+{_UNDER}|(?:a\s+)?minimum\s+(?:of\s+)?|starting\s+(?:at|from)|>=|≥)"
_AT_MOST = rf"(?:at\s+most|up\s+to|{_NOT}\s+{_OVER}|(?:a\s+)?max(?:imum)?\s+(?:of\s+)?|<=|≤)"
# Not the "under" of "over 10k and under 50k", which goes with the next figure.
_OR_MORE = r"(?:\s*\+|\s+(?:or|and)\s+(?:more|up|upwards?|over|above|higher|greater)\b(?!\s+(?:than\s+)?(?:[$€£]|[A-Z]{2,3}\$?\s*\d|\d))|\s+plus\b)"
_OR_LESS = r"(?:\s+(?:or|and)\s+(?:less|under|below|lower|smaller)\b(?!\s+(?:than\s+)?(?:[$€£]|[A-Z]{2,3}\$?\s*\d|\d)))"
_LIMITS = (
    ("between", when_used(rf"\b(?:between|from)\s+(?P<a>{_FIGURE})\s+(?:and|to)\s+(?P<b>{_FIGURE})", re.I)),
    ("between", when_used(rf"(?<![\w.,/-])(?P<a>{_FIGURE})\s*(?:[-–—]|\sto\s)\s*(?P<b>{_FIGURE})", re.I)),
    ("at most", when_used(rf"(?<!\w){_AT_MOST}\s*(?P<a>{_FIGURE})", re.I)),
    ("at least", when_used(rf"(?<!\w){_AT_LEAST}\s*(?P<a>{_FIGURE})", re.I)),
    ("at least", when_used(rf"(?<![\w.,/-])(?:from\s+)?(?P<a>{_FIGURE}){_OR_MORE}", re.I)),
    ("at most", when_used(rf"(?<![\w.,/-])(?P<a>{_FIGURE}){_OR_LESS}", re.I)),
    ("over", when_used(rf"(?<!\w){_OVER}\s*(?P<a>{_FIGURE})", re.I)),
    ("under", when_used(rf"(?<!\w){_UNDER}\s*(?P<a>{_FIGURE})", re.I)),
)
# Something a sum is told of: beside one of these a bare "over 500" is an amount.
_MONEY_WORDS = when_used(
    r"\b(?:invoices?|bills?|payments?|amounts?|expenses?|charges?|purchases?|balances?|totals?|costs?|prices?|wires?|vendors?|statements?|receipts?|"
    r"remittances?|orders?|POs?|refunds?|credits?|owe[ds]?|pay|spend|spent|money|overdue|past\s+due)\b",
    re.I,
)


def _figure(text: str, question: str) -> tuple[float, str | None, str] | None:
    """A figure as (its value, its currency, its "k" or "million"): "$5,000", "5k", "10,000", "2.5 million"; None for
    one that isn't money: a small bare number, or a year."""
    match = re.fullmatch(r"(?P<sign>\D*?)\s*(?P<number>\d[\d,]*(?:\.\d+)?)\s*(?P<times>(?:k|mm?|thousand|million|grand)\b)?\s*(?P<word>[a-z]+)?", by_code(text).strip(), re.I)
    if match is None:
        return None
    number, times = match.group("number"), (match.group("times") or "").lower()
    word = (match.group("word") or "").lower()
    sign = match.group("sign").lower() or {"dollars": "$", "bucks": "$", "euro": "€", "euros": "€", "pounds": "£"}.get(word, word)
    value = float(number.replace(",", "")) * {"": 1, "k": 1_000, "thousand": 1_000, "grand": 1_000}.get(times, 1_000_000)
    if not sign and not times and "," not in number:
        year = re.fullmatch(r"(?:19|20)\d\d", number) is not None
        if value < 100 or not _MONEY_WORDS.search(question) or (year and not re.search(r"\b(?:invoices?|bills?|payments?|amounts?)\b", question, re.I)):
            return None
    return value, _SIGNS.get(sign) if sign else None, times


def _limits(question: str) -> Iterator[tuple[str, re.Match, list[tuple[float, str | None, str]]]]:
    """Each limit a question puts on an amount: its kind, its words, and its figure or two; no word is read twice."""
    taken: list[tuple[int, int]] = []
    for kind, pattern in _LIMITS:
        for match in pattern.finditer(question or ""):
            if any(match.start() < end and start < match.end() for start, end in taken):
                continue
            typed = [match.group("a"), *([match.group("b")] if kind == "between" else [])]
            figures = [_figure(one, question) for one in typed]
            if kind == "between" and figures[1] is not None and figures[1][2] and re.fullmatch(r"[$€£]?\s?\d{1,3}(?:\.\d+)?", typed[0]):
                figures[0] = _figure(f"{typed[0]}{figures[1][2]}", question)  # "between 5 and 10k"
            if any(figure is None for figure in figures):
                continue
            if kind == "between" and not re.search(r"\b(?:between|from)\b|[$€£,]|\d\s?k\b", match.group(0), re.I):
                continue  # "invoices 1001-1002": numbers, not sums
            taken.append(match.span())
            yield kind, match, figures


def amount(question: str) -> Amount | None:
    """What a question asks an amount to be: "over $10,000", "at least 5k", "under $2,000", "between $1,000 and $5,000",
    "$5,000 or more", or two limits together ("over $1,000 but under $5,000"). None when it names no limit."""
    low = high = None
    low_in = high_in = False
    currencies, said = [], []
    for kind, _match, figures in sorted(_limits(question), key=lambda limit: limit[1].start()):
        values = sorted(value for value, _currency, _times in figures)
        currency = next((one for _value, one, _times in figures if one is not None), None)
        currencies.append(currency)
        shown = [_shown(value, currency) for value in values]
        if kind == "between":
            low, high, low_in, high_in = values[0], values[1], True, True
            said.append(f"between {shown[0]} and {shown[1]}")
        elif kind in {"over", "at least"}:
            low, low_in = values[0], kind == "at least"
            said.append(f"{kind} {shown[0]}")
        else:
            high, high_in = values[0], kind == "at most"
            said.append(f"{kind} {shown[0]}")
    if not said:
        return None
    return Amount(low, high, low_in, high_in, next((one for one in currencies if one is not None), None), " and ".join(said))


def _shown(value: float, currency: str | None) -> str:
    from controller_inbox.money import fmt_money, symbol_for

    if currency == "dinars":
        return fmt_money(value, symbol="").removesuffix(".00") + " dinars"
    return fmt_money(value, symbol=symbol_for(currency or "")).removesuffix(".000").removesuffix(".00")


def limits_typed(question: str) -> str:
    """The limits a question puts on an amount, as it has them: "over 10000"."""
    return " and ".join(match.group(0) for _kind, match, _figures in sorted(_limits(question), key=lambda limit: limit[1].start()))


def without_amount(question: str) -> str:
    """The question less the limits it puts on an amount."""
    return _cut(question or "", [match.span() for _kind, match, _figures in _limits(question)])


# The largest and the smallest -----------------------------------------------------------------------------------

_HOW_FEW = r"(?:\d{1,2}|two|three|four|five|six|seven|eight|nine|ten|second|2nd|third|3rd)"  # "the second biggest": the two biggest, in order
_ORDER = (
    ("smallest", when_used(rf"\b(?:(?P<few>{_HOW_FEW})\s+)?(?:smallest|lowest|cheapest|littlest|least\s+expensive)\b(?:\s+(?P<few2>{_HOW_FEW})\b)?", re.I)),
    ("largest", when_used(
        rf"\btop\s+(?:(?P<few3>{_HOW_FEW})\b|(?=bills?\b|invoices?\b|payments?\b))(?:\s+(?:biggest|largest|highest))?|"
        rf"\b(?:(?P<few>{_HOW_FEW})\s+)?(?:biggest|largest|highest|greatest|costliest|priciest|(?:the\s+)?most\s+expensive)\b(?:\s+(?P<few2>{_HOW_FEW})\b)?|"
        r"\bthe\s+most\s+(?=(?:we|i)\s+(?:still\s+)?(?:owe|have\s+to\s+pay|need\s+to\s+pay|must\s+pay)\b)|\b(?:sorted\s+|ordered\s+|ranked\s+)?by\s+(?:amount|size)\b", re.I)),
)


def order(question: str) -> tuple[str, int]:
    """Whether a question asks for the "largest" or the "smallest" of something ("our biggest bill", "the 3 cheapest"),
    and how many of them (0: it doesn't say); ("", 0) when it asks for neither."""
    for which, pattern in _ORDER:
        if match := pattern.search(question or ""):
            few = plain_letters(next((value for key, value in match.groupdict().items() if value), ""))
            return which, int(few) if few.isdigit() else {"second": 2, "2nd": 2, "third": 3, "3rd": 3}.get(few) or _COUNTS.get(few, 0)
    return "", 0


def without_order(question: str) -> str:
    """The question less the words that ask for the largest or the smallest."""
    for _which, pattern in _ORDER:
        question = pattern.sub(" ", question or "")
    return question


# The days mail came ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Came:
    """The days a question asks what came in: ``spans``, as (first, last) pairs with both ends in, and how it is said
    ("last week", "since Friday December 18"). ``rest``: the question less those words."""

    spans: tuple[tuple[date, date], ...]
    said: str
    rest: str


# "What did I miss yesterday?": what came in then. Not "did we miss a payment?", "did I miss any deadlines?" nor "which bills did we miss paying?".
_MISSED = (
    r"\b(?:i|we)(?:['\u2019]ve)?\s+(?:(?:might\s+|may\s+)?have\s+)?miss(?:ed)?\b(?!\s+(?!(?:any|some|every)thing\b|during\b|morning\b|evening\b)\w+ing\b)"
    r"(?!\s+(?:(?:an?|the|any|my|our|some|this|that)\s+)+(?!(?:(?:new|important)\s+)?(?:e-?mails?|mail|messages?|invoices?|bills)\b|(?:week|month|morning|afternoon|evening|weekend)\b|(?:last|past)\b))"
)
_MISSED_THINGS = when_used(r"\b(?:deadlines?|due\s+dates?|tasks?|to-?dos?|calls?|discounts?|appointments?|visits?|events?)\s+(?:that\s+)?(?:(?:did|have)\s+)?(?:i|we)(?:['\u2019]ve)?\s+(?:have\s+)?miss", re.I)
_MISSED_WHAT = when_used(r"\b(miss(?:ed)?\s+(?:any|some)thing)\s+(?:important|urgent)\b", re.I)
_WHILE_OUT = r"(?:while|when)\s+(?:(?:i|we)\s+(?:was|were)\s+)?(?:out\s+(?:sick|of\s+(?:the\s+)?office)|(?:(?:out|away|off|gone)\s+)?on\s+(?:vacation|holiday|leave|pto)|out|away|off|gone|sick)\b"
_WHAT_I_MISSED = when_used(
    r"\W*(?:(?:hi|hello|hey|so|and|ok|okay|please|show\s+me|tell\s+me|catch\s+me\s+up\s+on)\W+)*"
    r"(?:(?:(?:what|which)(?:\s+(?:all|e-?mails?|mail|messages?))?|(?:is\s+there\s+)?anything|everything)\s+(?:that\s+)?(?:(?:did|have)\s+)?(?:i|we)(?:['\u2019]ve)?(?:\s+have)?\s+miss(?:ed)?|"
    r"(?:did|have)\s+(?:i|we)\s+miss(?:ed)?\s+(?:anything|something|much|any\s+(?:e-?mails?|mail|messages?)))"
    rf"(?:\s+{_WHILE_OUT})?\W*",
    re.I,
)
_CAME_IN = when_used(
    rf"{_MISSED}|"
    r"\b(?:c[ao]me|arrived?|received|landed)(?:\s+(?:in|through))?\b|\b(?:did|have|has)\s+(?:i|we|you)\s+(?:\w+\s+)?(?:get|got|gotten|receive)\b|\b(?:i|we)(?:['\u2019]ve)?\s+(?:just\s+)?got(?:ten)?\b",
    re.I,
)
# "What did Lakeside send last week?", not what we sent.
THEY = when_used(r"\b(?:did|have|has)\s+(?:they|he|she)\b", re.I)  # whoever sent the open email
THEY_SENT = when_used(r"\bdid\s+(?!(?:i|we|you)\b)[^?.!]{1,60}?\s(?:send|e-?mail|write|forward)\b|(?<!\bi\s)(?<!\bwe\s)(?<!\byou\s)(?<!['\u2019]ve\s)(?<!\bi\shave\s)(?<!\bwe\shave\s)\b(?:sent|e-?mailed)(?:\s+(?:me|us|in|over))?\b", re.I)
_THE_MAIL = r"(?:e-?mails?|mail|messages?)"
# "Email Dana that the gloves come Jan 11": something to tell her, and a day still to come. No mail is asked for.
_SAID_TO = when_used(r"^\W*(?:(?:please|pls|can\s+you|could\s+you)\s+){0,3}(?:e-?mail|message|text|write|tell|remind|let)\s+(?!from\b|to\s+me\b|me\b|us\b)(?:[\w'’.-]+\s+){1,4}?(?:that\s+(?!(?:came|come|arrived?|was|were|is|are|got|has|have)\b)|saying\b|to\s+say\b)", re.I)
_STILL_TO_COME = when_used(r"(?<!\bto\s)\b(?:come|arrive)\b(?!\s+(?:in|through)\b)", re.I)
_ASKS_WHAT_CAME = when_used(r"\b(?:did|didn['’]?t|has|have|hasn['’]?t|haven['’]?t|had|came|arrived|received|got|sent|e-?mailed)\b|['’]ve\b|^\W*(?:(?:and|so|ok|okay)\W+){0,3}(?:what|which|any|anything|how\s+many|show|list|find|all)\b", re.I)
_THE_BILLS = r"(?:invoices?|bills)"
_NEW_SINCE = when_used(r"\b(?:new|anything|everything|what['\u2019]?s\s+(?:new|come))\b", re.I)
# "How much did we receive last week?" and "payments received" ask for money, "did this come yesterday?" for one email.
_NOT_MAIL = when_used(r"\b(?:how\s+much|payments?|money|cash|deposits?|checks?|cheques?|goods|deliver(?:y|ies))\b|\b(?:sent|send|write|wrote|e-?mail(?:ed)?)\s+to\b", re.I)
# "The November aging", "the December 13 invoice", "the pay app for November", "mail from April Jones": a month or a day
# that says which paper or who is meant, not when mail came. After the day mail came there is nothing, or one of these.
_AFTER_THE_DAY = when_used(
    r"\s*(?:$|[^\w\s]|(?:from|about|with|without|that|which|who|and|or|in|on|over|under|above|below|more|less|by|regarding|concerning|is|are|was|were|do|does|did|has|have|had|not|but|so|please|"
    r"sent|early|late|morning|afternoon|evening|night|we|i|you|they|it|still|yet|then|at|as|only|any|all|e-?mails|messages|mail)\b)",
    re.I,
)
_A_MONTH_OR_DAY = when_used(rf"\b(?:{_A_MONTH}|{WEEKDAY}s?|q[1-4]|quarter)|\d[/.-]\d", re.I)
_LAST_NIGHT = when_used(r"\b(?:last\s+night|overnight)\b", re.I)
_THE_PAST = when_used(r"\b(?:in|over|during|within|from)?\s*(?:the\s+past|the\s+last|past)\s+(week|month)\b(?!\s+(?:of|in)\s+[a-z])", re.I)
_OF_THE_DAY = when_used(rf"\b(today|yesterday|{WEEKDAY}|(?:this|last)\s+(?:week|month|{WEEKDAY}))['\u2019]?s\s+(?:new\s+)?(?={_THE_MAIL}\b|{_THE_BILLS}\b)", re.I)


# "December 1 to December 10", read as "from December 1 to December 10".
_DAY_TO_DAY = when_used(rf"(?<!from\s)(?<!between\s)\b(?={_A_MONTH}\s*\d{{1,2}}{_NTH}\s+(?:to|through|thru|until|till)\s+{_A_MONTH}\s*\d)", re.I)
_WEEKEND_GONE = when_used(r"\b(?:(?:over|during|on|at|in|from)\s+)?(?P<which>the\s+past|the\s+last|past|last|the|this)\s+weekend\b(?!\s+(?!from\b|about\b|and\b|that\b)\w)", re.I)


def _weekend(match: re.Match, today: date) -> str:
    """"Over the weekend" as its two days: the last one gone by, or the one today is in."""
    first = today - timedelta(days=(today.weekday() - 5) % 7)
    if today.weekday() >= 5 and re.search(r"last|past", match.group("which"), re.I):
        first -= timedelta(days=7)
    last = first + timedelta(days=1)
    return f"from {first:%B} {first.day} to {last:%B} {last.day}"


def _names_a_paper(text: str, start: int, end: int, *, of_day: bool) -> bool:
    """Whether the day at ``start`` to ``end`` of a question says which paper it means ("the November aging", "the invoice
    dated December 13"), not when mail came."""
    if not _A_MONTH_OR_DAY.search(text[start:end]) or of_day:
        return False
    before = text[:start].rstrip()
    if re.match(r"for\b", text[start:end], re.I) or (re.search(r"\bdated$", before, re.I) and not re.search(rf"\b{_THE_MAIL}\s+dated$", before, re.I)):
        return True
    # "The AR aging November": a month alone is when mail came only beside the mail or its coming ("emails November").
    if re.fullmatch(_A_MONTH + r"(?:\s+20\d\d)?", text[start:end].strip(), re.I) and not re.search(rf"\b(?:{_THE_MAIL}|c[ao]me(?:\s+in)?|arrived|received)$", before, re.I):
        return True
    return not _AFTER_THE_DAY.match(text, end)


def missed(question: str) -> str:
    """"What did I miss?", with no day named, as "what did I miss yesterday?"; any other question as it is. Which mail is
    important isn't known of what came in, so "did I miss anything important?" is answered with all of it."""
    question = _MISSED_WHAT.sub(r"\1", question or "")
    text = " ".join(question[:200].split())
    return f"{text.rstrip('?.! ')} yesterday?" if _WHAT_I_MISSED.fullmatch(text) else question


_NAME_WORD = (
    r"(?!(?:when|how|why|where|what|who|which|we|i|you|say|says|said|ask|asks|asked|tell|told|and|or|if|about|to|that|did|does|do|"
    r"is|are|was|were|bill|billed|us|me)\b)[\w&.'\u2019-]+"
)
_A_DAY_WORD = (
    rf"(?:in|on|since|for|over|during|from|until|till|through|to|between|and|the|this|last|past|so|far|year|quarter|month|week|weekend|"
    rf"days?|weeks|months|date|ytd|today|yesterday|morning|afternoon|couple|few|of|one|two|three|four|five|six|{WEEKDAY}|{_A_MONTH}|q[1-4]|"
    r"\d{1,4}(?:st|nd|rd|th)?)\b"
)
# Nothing but days from here to the end.
_ONLY_DAYS = rf"(?=(?:\W+{_A_DAY_WORD}){{0,8}}\W*$)"
_EVERY_VENDOR = r"(?:(?:all|our|the)\s+)?(?:vendors|suppliers|they|everyone|everybody|people|anyone|anybody)"
# "How much were we billed in November?" asks for the bills that came in then, whatever day they fall due. Only days, or
# "by" and a name written with a capital, may follow "billed": "were we billed a late fee?" looks for the words, and
# "did we bill" is what we billed others.
_BY_WORD = rf"(?!(?:{_A_DAY_WORD}|(?:for|with|about|at|as|after|before|but|than|not|by|per|vs|mistake|accident|error|e-?mail|post)\b)){_NAME_WORD}"
_WE_WERE_BILLED = when_used(
    r"\b(?:(?:how\s+much|what)\s+)?(?:(?:were|was|are)\s+(?:i|we)|(?:(?:have|has)\s+(?:i|we)\s+been)|(?:did|have)\s+(?:i|we)\s+(?:get|got|gotten))\s+billed\b"
    rf"(?:\s+by\s+(?P<by>{_EVERY_VENDOR}\b|(?!(?:the|a|an|our|my|that|this|each)\b)(?-i:(?=[A-Z0-9])){_BY_WORD}(?:\s+{_BY_WORD}){{0,4}}))?"
    rf"{_ONLY_DAYS}|"
    r"\b(?:how\s+much|what)\s+did\s+(?:i|we)\s+(?:get|receive)\s+in\s+(?:invoices|bills)\b",
    re.I,
)
# "What did Harbor Steel bill us in November?": a name of a few words, then nothing but days. A longer question ("what did
# they say when we asked how they bill us", "... and did we pay it?") asks something else.
_BILLED_US = when_used(
    rf"\b(?:how\s+much|what)\s+(?:did|has|have)\s+(?P<who>{_EVERY_VENDOR}|(?!(?:the|a|an|our|my|that|this|each)\b){_NAME_WORD}(?:\s+{_NAME_WORD}){{0,4}})\s+bill(?:ed)?\s+(?:us|me)\b"
    rf"{_ONLY_DAYS}",
    re.I,
)
# "How much were we billed altogether?": not a word to look for in the mail.
_BILLED_FILLER = when_used(r"\s{0,4}\b(?:altogether|all\s+together|in\s+total|in\s+all(?!\s+of\b)|overall)\b", re.I)


def _billed(match: re.Match) -> str:
    who = match.group("by")
    return "what bills came in" if who is None or re.fullmatch(_EVERY_VENDOR, who, re.I) else f"what bills came in from {who}"


def _billed_by(match: re.Match) -> str:
    who = match.group("who")
    if re.fullmatch(_EVERY_VENDOR, who, re.I):
        return "what bills came in"
    return f"what bills did {who} send"


# "Year to date", "YTD", "so far this quarter": since the first day of it. "What came in for year to date" too. Read only
# where the question then names the days mail came; anywhere else the words stay as typed. Not a bare
# "MTD" or "QTD": MTD is Making Tax Digital. "Year to date" and "YTD" end the question or go on to say whose ("from
# Acme"): before another word they name a paper ("the YTD report").
_TO_DATE = when_used(
    r"(?:\b(?:for|in|over|during)\s+(?:the\s+)?)?\b(?:(?:(?P<unit>year|quarter|month)[\s-]+to[\s-]+date|(?P<short>y)td)\b(?=\s*(?:$|[?.!,;]|(?:from|did|has|have)\b))|"
    r"(?:so\s+far\s+this\s+(?P<far>year|quarter|month)|this\s+(?P<this>year|quarter|month)\s+so\s+far)\b)",
    re.I,
)
# "Last year to date", "fiscal YTD", "YTD 2025", "about YTD": not the days of this year, quarter or month.
_ANOTHER_BEFORE = when_used(r"\b(?:last|prior|previous|fiscal|financial|tax|fy\s?\d{0,4}|20\d\d|about|re|regarding|the|a|an|our|my)(?:['\u2019]s)?[\s-]*$", re.I)


def _since_it_began(match: re.Match, today: date) -> str:
    if _ANOTHER_BEFORE.search(match.string, max(0, match.start() - 20), match.start()):
        return match.group(0)
    unit = next(filter(None, match.group("unit", "short", "far", "this")))[0].lower()
    month = {"y": 1, "q": (today.month - 1) // 3 * 3 + 1, "m": today.month}[unit]
    return f"since {MONTHS_ALL[month - 1].capitalize()} 1"


def came(question: str, today: date) -> Came | None:
    """The days a question asks what mail came in on: "emails from last week", "what bills came in yesterday?",
    "anything new since Friday?", "what did Lakeside send this week?". Always days gone by, or today. None when it asks
    for something else, or for days to come."""
    text = " ".join((question or "")[:600].split())
    plain = _BILLED_FILLER.sub("", text)
    if (billed := _BILLED_US.sub(_billed_by, _WE_WERE_BILLED.sub(_billed, plain))) != plain:
        text = billed
    since = _TO_DATE.sub(lambda match: _since_it_began(match, today), text)
    if since != text and (found := _came_as_read(since, today)) is not None:
        return found
    return _came_as_read(text, today)


def _came_as_read(text: str, today: date) -> Came | None:
    """``came`` of a question in the words it is read by."""
    if _SAID_TO.match(text) or _STILL_TO_COME.search(text) and not _ASKS_WHAT_CAME.search(text):
        return None
    if on_a_document(text) or names_due(text) or _MISSED_THINGS.search(text) or (_NOT_MAIL.search(text) and not re.search(rf"\b{_THE_MAIL}\b", text, re.I)):
        return None
    text = _OF_THE_DAY.sub(lambda match: f"{text_of(match)} ", text) if (of_day := _OF_THE_DAY.search(text)) else text
    text = _LAST_NIGHT.sub("since yesterday", _THIS_DAY.sub("today", text))
    text = _THE_PAST.sub(lambda match: f" last {'7 days' if match.group(1).lower() == 'week' else '1 month'}", text)
    text = _DAY_TO_DAY.sub("from ", _WEEKEND_GONE.sub(lambda match: _weekend(match, today), text))
    if gone := _GONE_BY.search(text):
        start = re.search(r"(?:\b(?:in|over|during|within|from)\s+)?(?:\bthe\s+)?$", text[: gone.start()], re.I).start()
        found = (start, gone.end())
    elif match := next((day for day in _NAMED_DAYS.finditer(text) if not _names_a_paper(text, *day.span(), of_day=of_day is not None)), None):
        found = match.span()
    else:
        return None
    if re.match(r"['\u2019]s\b", text[found[1]:]):  # "the email about Friday's meeting"
        return None
    before = text[: found[0]].rstrip()
    prep = text[found[0]: found[1]].split()[0].lower()
    if not (
        of_day or _CAME_IN.search(text) or THEY_SENT.search(text) or re.search(rf"\b{_THE_MAIL}(?:\s+(?:sent|dated))?$", before, re.I)
        or (re.search(rf"\b{_THE_BILLS}(?:\s+dated)?$", before, re.I) and prep in {"from", "on", "since", "after", "starting"})
        or (re.search(rf"\b{_THE_MAIL}\s+from\s+[^?.!]{{1,60}}$", before, re.I)) or (_NEW_SINCE.search(before) and prep in {"since", "after", "today", "yesterday", "this", "last"})
    ):
        return None
    spans, said = [], []
    if gone:
        count = " ".join(gone.group("count").lower().split())
        ahead = _days(f"next {count}", today, past=False)
        if ahead is None:
            return None
        spans, said = [(today - (ahead[1] - today), today)], ["in the last month" if count == "1 month" else f"in the last {count}"]
    else:
        for piece in _pieces(text[found[0]: found[1]]):
            if (part := _gone_by(piece, today)) is None:
                return None
            spans.append(part[:2])
            said.append(part[2])
    if spans[0][0].year < today.year and re.search(r"\b(?:this|next|coming)$", before, re.I) and re.match(r"q[1-4]\b(?!\s+20)", text[found[0]:], re.I):
        return None  # "What came in this Q4?", asked in May: not last year's
    rest = f"{text[: found[0]]} {text[found[1]:]}"
    rest = THEY_SENT.sub(lambda match: re.sub(r"\b(?:send|sent|e-?mail(?:ed)?|write|forward|me|us)\b", " ", match.group(0), flags=re.I), rest)
    rest = re.sub(_WHILE_OUT, " ", rest, flags=re.I)
    return Came(tuple(spans), said_together(said), " ".join(_CAME_IN.sub(" ", rest).split()))


def text_of(match: re.Match) -> str:
    """The day of "yesterday's emails", put as "emails from yesterday" would have it."""
    return f"from {match.group(1)}"


def _gone_by(piece: str, today: date) -> tuple[date, date, str] | None:
    """One period mail came in, as (first day, last day, how it is said); None for days still to come."""
    text = " ".join(piece.lower().split())
    if ends := _range(text, today, past=True):
        first, last, said = *ends, f"from {_day(ends[0])} to {_day(ends[1])}"
    else:
        match = re.fullmatch(rf"(?:(?P<prep>{_PREP})\s+)?(?P<when>.+)", text)
        prep, when = match.group("prep") or "", match.group("when")
        if (found := _days(when, today, past=True)) is None:
            return None
        first, last, said, one_day = found
        if first > today and re.search(MONTH, when, re.I) and not re.search(r"\d{4}", when):  # "November", asked in March
            first, last = first.replace(year=first.year - 1), last.replace(year=last.year - 1)
            said = f"{said} {first.year}"
        named = (_day(first) if when not in {"today", "yesterday"} else when) if one_day else said.removeprefix("in ")
        if prep in {"since", "starting", "on or after"}:
            last, said = today, f"since {named}"
        elif prep in {"after", "later than"}:
            first, last, said = last + timedelta(days=1), today, f"after {named}"
        elif prep in {"before", "prior to", "ahead of"}:
            first, last, said = date.min, first - timedelta(days=1), f"before {named}"
        elif re.fullmatch(_UP_TO, prep):
            first, said = date.min, f"up to {named}"
    return (first, min(last, today), said) if first <= today else None


def names_came(question: str) -> bool:
    """Whether a question asks what mail came in on some day (``came``)."""
    return came(question, date.today()) is not None


# A short question that goes on from the one before -----------------------------------------------------------------

# What may stand beside the new day or amount of "and Friday?", "what about the ones under $1,000?", "only over $4,000".
_GOING_ON = when_used(
    r"\W*(?:(?:and|or|so|but|ok|okay|then|now|only|just|also|instead|please|again|what\s+about|how\s+about|what\s+if|the\s+ones?|ones?|the|"
    r"(?:that|which|they)(?:\s+are|['\u2019]re)|due|payable|for|which(?:\s+one)?\s+is(?:\s+the)?(?=\W*$))\b\W*)*",
    re.I,
)
_A_LONGER_TIME = when_used(r"\b(?:week|month|quarter|year|q[1-4])|" + _A_MONTH + r"\s*(?:20\d\d)?$", re.I)


# The day a question about what came in names.
_CAME_WHEN = when_used(r"\b(?:this\s+(?:morning|afternoon)|today|yesterday|(?:this|last)\s+(?:week|month))\b", re.I)


def goes_on(last: str, question: str, *, listing: bool = False) -> str:
    """A question that only names other days, another amount, or the largest ("and Friday?", "what about under $5,000?",
    "only the overdue ones"), as the whole of it: ``last``, the question before it, with its day or amount replaced, or
    the new one added. "" when it says anything more, or when ``last`` asked for nothing by its day or amount.
    ``listing``: ``last`` asked for bills, or for what is on days of its own (a calendar's)."""
    text = " ".join((question or "").split())
    last = " ".join((last or "").split()).rstrip("?.! ")
    if not text or not last or len(text) > 100 or len(last) > 400 or on_a_document(last):
        return ""
    limits = [match for _kind, match, _figures in _limits(f"{text} amount")]  # "and under 5000?": of an amount, too
    amounts = " and ".join(match.group(0) for match in sorted(limits, key=re.Match.start))
    rest = _cut(text, [match.span() for match in limits])
    wanted, few = order(rest)
    rest = without_order(rest) if wanted else rest
    when = _LATE.search(rest) or _GONE_BY.search(rest) or _NAMED_DAYS.search(rest)
    rest = _cut(rest, [when.span()]) if when else rest
    if not (amounts or wanted or when) or not _GOING_ON.fullmatch(rest):
        return ""
    if when is not None and not (amounts or wanted) and names_came(last):
        # "And yesterday?" after "what came in this morning?": the mail of that day, not what is due on it.
        swapped, count = _CAME_WHEN.subn(when.group(0).strip(), _plain(last), count=1)
        if count:
            return f"{swapped}?"
    before = limits_typed(last)
    if not (listing or before or names_due(last) or order(last)[0]):
        return ""
    whole = re.sub(r"\s*,\s*the\s+(?:\d+\s+)?(?:largest|smallest)\s+first\b", "", _plain(last), flags=re.I) if wanted else _plain(last)
    if when is not None:
        named, late = _due_found(whole)
        day = when.group(0).strip()
        if when.re is _LATE:
            whole = f"{_cut(whole, [named.span('anchor'), named.span('when')] if named else [late.span('late')] if late else [])} {day}"
        elif named is not None:
            up_to = re.match(_UP_TO, named.group("when"), re.I)
            if up_to and not re.match(_PREP + r"\b", day, re.I) and not _A_LONGER_TIME.search(day):
                day = f"{up_to.group(0)} {day}"  # "bills due by Friday", "and Monday?"
            whole = f"{whole[:named.start('when')]}{day}{whole[named.end('when'):]}"
        elif late is not None or before or order(last)[0] or not (days_of := _GONE_BY.search(whole) or _NAMED_DAYS.search(whole)):
            whole = f"{_cut(whole, [late.span('late')] if late else [])} due {day}"
        else:
            whole = f"{whole[:days_of.start()]}{day}{whole[days_of.end():]}"
    if wanted:
        whole = f"{without_order(whole)}, the {f'{few} ' if few else ''}{wanted} first"
    return " ".join(f"{whole} {amounts or before}".split()).replace(" ,", ",") + "?"
