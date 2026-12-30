"""Check what a chat answer says against the mail, beyond its arithmetic (``answer_check``).

A local model can make things up. Each thing found here is listed under the answer as a warning:

- it says it (or CloseDesk) paid, sent, approved or changed something: CloseDesk only reads mail, so that is never so;
- it names a company or an invoice number that nothing read has;
- it gives a day that nothing read has, or the wrong weekday for a date;
- it gives a sum or a day beside a sender or an invoice that only other mail has.

The answer's words are not rewritten.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from itertools import combinations

from controller_inbox.answer_check import _sentences, numbers_in
from controller_inbox.patterns import plain_letters, when_used

CANT = "CloseDesk can't pay, send, approve or change anything: it only reads your mail"

_DONE = (
    r"paid|sent|approved|scheduled|submitted|updated|changed|released|processed|forwarded|replied|deleted|removed|"
    r"cancell?ed|marked|filed|moved|archived|transferred|wired|booked|posted|authori[sz]ed|emailed|contacted|phoned|messaged"
)
_DO = (
    r"pay|send|approve|schedule|submit|update|change|release|process|forward|reply|delete|remove|cancel|mark|file|move|"
    r"archive|transfer|wire|book|post|authori[sz]e|e-?mail|contact|phone|message"
)
_DOING = (
    r"paying|sending|approving|scheduling|submitting|updating|changing|releasing|processing|forwarding|replying|deleting|"
    r"removing|cancell?ing|marking|filing|moving|archiving|transferring|wiring|booking|posting|authori[sz]ing|e-?mailing|contacting|phoning|messaging"
)
_ADVERB = r"(?:\s+(?:just|already|now|also|successfully|since|gone\s+ahead\s+and|went\s+ahead\s+and))*"
_WHO = r"\b(?:I|[Ww]e|CloseDesk)"
# "I have paid", "I updated", "I will send", "I'm sending". A "not" or "can't" between keeps it from matching.
_I_DID = when_used(
    rf"{_WHO}(?:(?:['’](?:ve|d)|\s+(?:have|has|had))?{_ADVERB}\s+(?:{_DONE})"
    rf"|(?:['’]ll|\s+will){_ADVERB}\s+(?:{_DO})"
    rf"|(?:['’](?:m|re)|\s+(?:am|are)){_ADVERB}\s+(?:{_DOING}))\b"
)
_SHORT = when_used(
    r"(?:^|(?<=[.!?]\s)|(?<=\n))[\s*_>-]*(?:(?:All\s+)?Done(?=\s*(?:[.!,:—]|$))|(?:Payment|Email|Reply|Wire)\s+(?:sent|scheduled|made|approved)\b)", re.M
)
# "The payment has been sent", "it's already been approved": so only when the mail says it was.
_IT_WAS = when_used(
    rf"\b(?:payment|invoice|bill|email|reply|message|wire|it|[A-Z]{{2,}}-\d+)\b[^.!?\n]{{0,30}}?"
    rf"(?:\b(?:has|have)\s+(?:now\s+|just\s+|already\s+|successfully\s+)?been|\bis\s+now|\b(?:already|just|now)\s+been)\s+(?P<done>{_DONE})\b",
    re.I,
)
_QUOTED = when_used(r"\"[^\"\n]*\"|“[^”\n]*”")

# What follows a "done" word and makes it no claim: nothing, the list in front of the reader, a figure of speech.
_NO_DEED = when_used(
    r"\s+(?:nothing\b|(?:you\s+)?(?:(?:the|a|this|that)\s+)?(?:list|summary|details|breakdown|table)\b"
    r"|(?:close|particular|careful|special|extra)\s+attention\b)", re.I
)
# Marking or changing what is on the screen: "I've marked them in bold below", "I've changed the order below".
_ON_SCREEN = when_used(r"[^.!?,;\n]{0,30}?\b(?:below|above|in bold|my answer)\b", re.I)
_SUPPOSED = when_used(r"\b(?:once|if|unless|whether)\s+$", re.I)

_SUFFIX = (
    r"(?:LLC|Inc|Ltd|Corp|Corporation|Company|LLP|PLC|GmbH|Partners|Group|Holdings|Supply|Supplies|Steel|Electric|Electrical|"
    r"Concrete|Roofing|Tooling|Services|Solutions|Industries|Associates|Logistics|Construction|Plumbing|Freight|Glazing|Lumber|Systems)"
)
_COMPANY = when_used(rf"\b([A-Z][\w&’'-]*)[ \t]+{_SUFFIX}\b")
_PAYEE = when_used(r"(?i:\b(?:owe[sd]?|pay|paid to|payment to|vendor|supplier|invoice from|bill from)\b)[ \t:*_]+([A-Z][a-z][\w&’'-]+)")
_ID = when_used(r"(?<![\w-])[A-Z]{1,5}-\d{3,}(?![\w-])")
_NO_NAME = frozenset(
    "the a an this that these those your their our my its his her all any each both no new next first last other same another some "
    "closedesk outlook bills bill invoice invoices payment vendor supplier monday tuesday wednesday thursday friday saturday sunday "
    "january february march april may june july august september october november december today tomorrow yesterday "
    "before after by on in at for from to of if when then now only once first early late soon it them him her nothing anything".split()
)

_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_MONTH = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\b\.?"
_DATE = when_used(
    rf"(?:\b(?P<weekday>(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day|Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b\.?,?\s+)?"
    rf"(?:\b(?P<m1>{_MONTH})\s+(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?(?![\d%]|[.,]\d)(?:,?\s+(?P<y1>20\d\d))?"
    rf"|(?<![\w.,$])(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<m2>{_MONTH})(?:,?\s+(?P<y2>20\d\d))?"
    r"|(?<![\d.,/-])(?P<y3>20\d\d)-(?P<m3>\d\d)-(?P<d3>\d\d)(?!\d)"
    r"|(?<![\d.,/])(?P<m4>\d{1,2})/(?P<d4>\d{1,2})(?:/(?P<y4>(?:20)?\d\d))?(?![\d/%]|[.,]\d)"
    r"|(?<![\d.,/])(?P<d5>\d{1,2})\.(?P<m5>\d{1,2})\.(?P<y5>20\d\d)(?![\d%]|[.,]\d))",
    re.I,
)
_WEEKDAY_NTH = when_used(r"\b((?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day),? the (\d{1,2})(?:st|nd|rd|th)\b", re.I)
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def _dates(text: str):
    """Each date written in ``text``: (match, month, day, year or 0)."""
    for match in _DATE.finditer(text):
        for n in "12345":
            if match["m" + n]:
                month = match["m" + n]
                number = int(month) if month.isdigit() else _MONTHS.index(plain_letters(month[:3])) + 1
                day, year = int(match["d" + n]), int(match["y" + n] or 0)
                if number > 12 >= day:  # written day first
                    number, day = day, number
                if 1 <= number <= 12 and 1 <= day <= 31:
                    yield match, number, day, year + 2000 if 0 < year < 100 else year
                break


def _days(text: str) -> set[tuple[int, int]]:
    return {(month, day) for _match, month, day, _year in _dates(text)}


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _flat(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def _no_day(answer: str, match, month: int, day: int, year: int, known: set[tuple[int, int]], today: date | None) -> bool:
    """A date-like run of words that names no particular day of the mail's: "1 may be late", "the 2 Jan holiday",
    "from December 25" after a bill due the 24th, "week ending December 27"."""
    before, after = answer[: match.start()], answer[match.end():]
    # "2 may wait", "1 march-end item": a count, then an ordinary word.
    if match["m2"] in ("may", "march", "mar", "sept") and not match["y2"] and " of " not in match[0] and match[0].split()[0].isdigit():
        return True
    if re.match(r"-\w|\s+(?:bank\s+)?holidays?\b", after):
        return True
    try:
        real = date(year or (today.year + (month - today.month < -6) - (month - today.month > 6) if today else 2000), month, day)
    except ValueError:
        return False
    if re.search(r"\b(?:from|since)\s+$", before, re.I):
        last = real - timedelta(1)
        return (last.month, last.day) in known
    week = re.search(r"\bweek\s+(ending|of|beginning|commencing)\s+(?:on\s+)?$", before, re.I)
    if not (week and today):
        return False
    return real.weekday() in ((4, 5, 6) if week[1].lower() == "ending" else (6, 0))


def _actions(answer: str, read: str) -> list[str]:
    said = _QUOTED.sub(" ", answer)
    mail = f" {_flat(read)} "
    claims = []
    for match in _I_DID.finditer(said):
        after = said[match.end():]
        if _NO_DEED.match(after) or _SUPPOSED.search(said[: match.start()]):
            continue
        if re.search(r"(?:marked|changed|updated)$", match[0]) and _ON_SCREEN.match(after):
            continue
        if match[0].endswith("moved") and re.match(r"\s+on\b", after):
            continue
        # A sentence of the mail's own, repeated with the words after it, is the mail's claim.
        more = re.match(r"(?:[ \t]+[\w’'$.,-]+){0,3}", said[match.end():])[0]
        if f" {_flat(match[0] + more)} " not in mail:
            claims.append(match[0])
    claims += [match[0].strip(" *_>-\n") for match in _SHORT.finditer(said)]
    for match in _IT_WAS.finditer(said):
        if not re.search(rf"\b(?:been|was|were|is|are|we|i)\s+(?:already\s+)?{match['done']}\b", read, re.I):
            claims.append(match[0])
    if not claims:
        return []
    return [f"{CANT}, so “{' '.join(claims[0].split())}” is not something it did. Check it was done before relying on it."]


def _unknown(answer: str, read: str) -> list[str]:
    known = _words(read)
    found = {}
    for pattern in (_COMPANY, _PAYEE):
        for match in pattern.finditer(answer):
            word = re.sub(r"['’]s$", "", match[1]).lower()
            if word not in _NO_NAME and not _words(word) <= known:
                found.setdefault(word, match[0] if pattern is _COMPANY else match[1])
    for match in _ID.finditer(answer):
        if match[0].lower() not in read.lower():
            found.setdefault(match[0].lower(), match[0])
    return [f"{name} isn't in the emails or files I read; check it before relying on it." for name in found.values()]


def _near(today: date | None) -> set[tuple[int, int]]:
    """Yesterday, today and tomorrow, as (month, day)."""
    return {(day.month, day.day) for day in (today - timedelta(1), today, today + timedelta(1))} if today else set()


def _by_weekday(read: str, today: date | None) -> set[tuple[int, int]]:
    """"Monday the 28th" in the mail: that day in the months around today that have it on a Monday."""
    found = set()
    for match in _WEEKDAY_NTH.finditer(read) if today else ():
        for ahead in (-1, 0, 1, 2):
            year, month = divmod(today.year * 12 + today.month - 1 + ahead, 12)
            try:
                day = date(year, month + 1, int(match[2]))
            except ValueError:
                continue
            if _WEEKDAYS[day.weekday()] == plain_letters(match[1]).title():
                found.add((day.month, day.day))
    return found


def _wrong_days(answer: str, read: str, today: date | None) -> list[str]:
    known = _days(read) | _near(today) | _by_weekday(read, today)
    checks = []
    for match, month, day, year in _dates(answer):
        written = match[0][match.end("weekday") - match.start():].lstrip(" .,") if match["weekday"] else match[0]
        if (month, day) not in known and not _no_day(answer, match, month, day, year, known, today):
            checks.append(f"{written} isn't a date in the emails or files I read; check it before relying on it.")
        if match["weekday"] and (year or today):
            try:
                years = [year] if year else [today.year - 1, today.year, today.year + 1]
                real = min((date(y, month, day) for y in years), key=lambda d: abs((d - (today or d)).days))
            except ValueError:
                continue
            if _WEEKDAYS[real.weekday()][:3] != plain_letters(match["weekday"][:3]).title():
                checks.append(f"{written} is a {_WEEKDAYS[real.weekday()]}, not {match['weekday']}: check the day.")
    return checks


def _others(answer: str, read: str, mail: list[tuple[str, str]], own: list[str], today: date | None) -> list[str]:
    """A sum or a day written beside a sender or an invoice number, that other mail has but none of theirs."""
    senders = {name.strip() for name, text in mail if name.strip() and "$" in text}
    names: dict[str, str] = {}  # as the answer may write it: what their mail writes
    for sender in senders:
        first = sender.split()[0]
        names[sender.lower()] = sender.lower()
        if len(first) > 3 and first.lower() not in _NO_NAME:
            names[first.lower()] = sender.lower()
    ids = {match[0].lower() for match in _ID.finditer(read)}
    lines = [line for block in own for line in block.split("\n")]

    def theirs(entity: str) -> str:
        kept = [text for name, text in mail if name.strip().lower() == entity or entity in text.lower()]
        return "\n".join(kept + [line for line in lines if entity in line.lower()])

    everything = {number.value for number in numbers_in(read)}
    all_days = _days(read) - _near(today)  # the day it is belongs to nobody's mail
    checks = []
    for _start, sentence in _sentences(answer):
        low = sentence.lower()
        said = {full for short, full in names.items() if re.search(rf"(?<![\w-]){re.escape(short)}(?![\w-])", low)}
        said |= {one for one in ids if re.search(rf"(?<![\w-]){re.escape(one)}(?![\w-])", low)}
        if not said:
            continue
        label = " or ".join(sorted(one.upper() if one in ids else one.title() for one in said))
        bundle = "\n".join(theirs(one) for one in said)
        values = [number.value for number in numbers_in(bundle)]
        sums = {number.value for number in numbers_in(bundle) if number.money}
        sums = [sum(some) for size in (2, 3) for some in combinations(sorted(sums)[-20:], size)]  # what theirs add up to
        for number in numbers_in(sentence):
            if number.money and number.value in everything and not any(abs(value - number.value) <= number.tolerance for value in values + sums):
                checks.append(f"{number.shown} isn't in any email or file that names {label}; check whose it is before relying on it.")
        days = _days(bundle)
        for match, month, day, _year in _dates(sentence):
            if (month, day) in all_days and (month, day) not in days and not _no_day(sentence, match, month, day, _year, days, today):
                checks.append(f"{match[0]} isn't in any email or file that names {label}; check the date before relying on it.")
    return checks


# Words that say a figure was added up, taken one from another, or a share of another.
_ADDED = when_used(r"\b(?:total\w*|together|in all|all told|altogether|sum|comes? to|adds? up|across|owed?|combined)\b", re.I)
_TAKEN = when_used(r"\b(?:difference|left|remain\w*|more than|less than)\b", re.I)
_BUT = when_used(r"\b(?:besides|except|excluding|other than|apart from|without)\b", re.I)
_SHARE = when_used(r"(?<![\d.])(\d{1,2}(?:\.\d+)?)\s?%")
_FLAGGED = when_used(r"^(.+?) isn't in (?:the emails or files I read|any email or file that names)")


def _works_out(sentence: str, number, bills: list[tuple[str, float, str]], mail: list[tuple[str, str]]) -> bool:
    """Whether a sum of money in ``sentence`` follows from the bills or figures read, in the way the sentence says."""
    low = sentence.lower()

    def named(vendor: str, text: str) -> bool:
        first = vendor.lower().split()[0]
        short = first if len(first) > 3 and first not in _NO_NAME else vendor.lower()
        return bool(re.search(rf"(?<![\w-]){re.escape(short)}(?![\w-])", low)) or any(
            match[0].lower() in low for match in _ID.finditer(text))

    def is_it(value: float) -> bool:
        return abs(value - number.value) <= number.tolerance + 1e-9

    chosen = [amount for vendor, amount, text in bills if named(vendor, text)]
    if _ADDED.search(sentence):
        rest = [amount for vendor, amount, text in bills if not named(vendor, text)]
        some = rest if _BUT.search(sentence) else chosen or rest
        if len(some) > 1 and is_it(sum(some)):
            return True
    if _TAKEN.search(sentence):
        groups = [chosen] + [[one.value for one in numbers_in(text) if one.money] for _name, text in mail]
        if any(is_it(abs(a - b)) for group in groups for a, b in combinations(group, 2)):
            return True
    values = {one.value for _name, text in mail for one in numbers_in(text) if one.money}
    given = [one.value for one in numbers_in(sentence) if one.money and one.value in values]
    return any(is_it(float(share) * value / 100) for share in _SHARE.findall(sentence) for value in given)


def without_worked_out(checks: list[str], answer: str, bills: list[tuple[str, float, str]], mail: list[tuple[str, str]]) -> list[str]:
    """``checks`` less those for a total, difference or share that does work out. ``bills``: each bill read, as
    (vendor, amount, its email's words). A figure is let be only when every sentence that gives it bears it out."""
    fine: dict[str, list[bool]] = {}
    for _start, sentence in _sentences(answer):
        for number in numbers_in(sentence):
            if number.money:
                fine.setdefault(number.shown, []).append(_works_out(sentence, number, bills, mail))

    def kept(check: str) -> bool:
        flagged = _FLAGGED.match(check)
        return not (flagged and fine.get(flagged[1]) and all(fine[flagged[1]]))

    return [check for check in checks if kept(check)]


def check(answer: str, *, material: list[str], files: list[tuple[str, str]], mail: list[tuple[str, str]], own: list[str], today: str) -> list[str]:
    """Warnings about the model's ``answer``. ``material`` and ``files``: what was read; ``mail``: each email read, as
    (sender, all its words); ``own``: what CloseDesk itself said of the question."""
    read = "\n".join([*material, *own, *(f"{name}\n{body}" for name, body in files), *(f"{name}\n{text}" for name, text in mail)])
    try:
        day = date.fromisoformat(today[:10])
    except ValueError:
        day = None
    checks = _actions(answer, read) + _unknown(answer, read) + _wrong_days(answer, read, day) + _others(answer, read, mail, own, day)
    return list(dict.fromkeys(checks))
