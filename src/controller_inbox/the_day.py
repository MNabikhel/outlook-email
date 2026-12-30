"""The day an email's work is for, when the sentence that asks for it names none: "Can you get me the margins? I have the
bank on Thursday at 10." Every day still to come that the email names is looked at with the words around it, and is a
limit ("cutoff is noon on Tuesday"), somebody's plan ("I'm back Thursday"), a choice of times, or a plain day. A limit
counts before a plain day, and two of the same weight that don't agree give none: a day is never made up."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from controller_inbox.mail_words import sentences, unwrap
from controller_inbox.patterns import plain_letters, when_used

_MONTH = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_WEEKDAY = r"(?:mon(?:day)?|tue(?:s(?:day)?)?|wed(?:s|nesday)?|thu(?:rs?(?:day)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)"
_DAY = when_used(
    r"(?<![\w/.-])(?:" + _WEEKDAY + r"\.?,?\s+(?:the\s+)?)?(?P<date>" + _MONTH + r"\.?\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?(?!\d)|\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?" + _MONTH + r"\b(?:,?\s+\d{4})?|"
    r"\d{1,2}/\d{1,2}(?:/\d{2,4})?(?![\w/])|\d{4}-\d\d-\d\d(?!\d)|\d{1,2}(?:st|nd|rd|th)\b)|"
    r"(?<![\w-])(?P<near>today|tonight|eod|cob|end\s+of\s+(?:the\s+|this\s+)?(?:day|week|month)|tomorr?ow|tmrw?|tmw|tomm?orr?ow)(?![\w-])|"
    r"(?<![\w-])(?P<weekday>(?:next\s+)?" + _WEEKDAY + r")(?![\w-])",
    re.IGNORECASE,
)
# A limit, said before the day or right behind it.
_LIMIT_BEFORE = when_used(
    r"\b(?:by|before|until|till|til|no\s+later\s+than|not\s+later\s+than|deadline|cut[\s-]?off|due|expir\w*|lapses?|ends?|closes?|locks?|latest|not\s+(?:in|here|back|done|received)\s+by|respond|reply|needs?|needed|"
    r"requires?|required|want|like|get|give\s+till|try\s+(?:again|it\s+again)|retry|release|goes?\s+out|(?:i|we|they)\s+(?:close|lock|print|submit|file|run|post|cut|process|ship|order|meet|present))\b[^.?!;\n]{0,60}$|\b(?:valid|good|open|hold\w*|current)\b[^.?!;\n]{0,30}\b(?:through|thru|to)\s*$",
    re.IGNORECASE,
)
_LIMIT_AFTER = when_used(r"^[^.?!;\n]{0,25}\b(?:deadline|cut[\s-]?off|at\s+the\s+latest|latest|or\s+(?:sooner|earlier|before))\b", re.IGNORECASE)
_HARD = when_used(
    r"\b(?:by|before|no\s+later\s+than|not\s+later\s+than|deadline|cut[\s-]?off|due|until|till|expir\w*|lapses?|locks?|latest)\W+(?:(?!to\b)\w+\W+){0,4}$|"
    r"\bbefore\s+(?:the|our|your|my)\s+(?:\w+\s+){1,4}on\s+$|(?:\b(?:not|never)|n't)\b[^.?!;\n]{0,40}\b(?:past|beyond|later\s+than)\s+(?:the\s+)?$", re.IGNORECASE
)
# What the day belongs to instead: a payment's own date, a period, something that was, a time off, something to come by itself.
_ELSEWHERE = when_used(
    r"\b(?:pay(?:ment)?\s+date|check\s+date|pay\s?day|notice\s+date|statement\s+date|dated|rejected|received|sent|posted|as\s+of|effective|period\s+ending|ending|ended|since|from|between|week\s+of|starting|starts?|begin\w*|"
    r"delivered|shipped|billed|open\s+(?:mon|tue|wed|thu|fri)|hours|office\s+(?:is\s+)?(?:open|closed)|closed|happy|wedding|birthday|vacation|pto|invoice(?:d)?|worked|came|went|was|were|been|did|"
    r"next\s+billing|renews?|printed|dates?|meeting|webinar|scheduled|arriv\w+|deliver\w*|every|each|last)\W+(?:\w+\W+){0,3}$",
    re.IGNORECASE,
)
# The writer's own plan, or a time they are away: "I'll send it Thursday", "I'm out Friday", "we will ship Monday".
_THEIR_OWN = when_used(
    r"\b(?:i|we|he|she|they|it)(?:'ll|'m|'re|\s+will|\s+am|\s+are|\s+can|\s+could|\s+may|\s+might|\s+plan\s+to|\s+should)\b(?!\s+(?:need|have\s+to|try\s+(?:again|to\s+charge)|charge|start\s+adding|start\s+charging|be\s+(?:charged|paused|suspended|closed|cancel|out\s+of\s+compliance)))[^.?!;\n]{0,80}$|"
    r"\b(?:out|away|(?<!shut )(?<!cut )(?<!turned )off|(?<!to be )back|leave|leaves|leaving|free|available)\s+(?:of\s+(?:the\s+)?office\s+)?(?:on|until|till|from|after|by|all)?\s*$",
    re.IGNORECASE,
)
_AWAY_UNTIL = when_used(r"\b(?:out|away|off|closed)\s+(?:of\s+(?:the\s+)?office\s+)?(?:until|till?)\s+(?:\w+,\s+)?$", re.IGNORECASE)
_CHOICE = when_used(r"\b(?:or|either|instead|rather|works?|move|resched\w*|free|available|options?)\b", re.IGNORECASE)
_WAS = when_used(r"\b(?:was|were|had\s+been)\s+due\W+(?:\w+\W+){0,3}$", re.IGNORECASE)
# "The October 2 payment run", "the thurs slot": the day says which run it is.
_NAMES_A_THING = when_used(r"\b(?:the|our|your|my|their|this|a|an|that)\s+$", re.IGNORECASE)
_THING = when_used(r"^\s+(?!(?:at|by|or|and|so|if|to|for|because|when|please|before|after|since|noon|morning|afternoon|evening|the|end|is|because|as|but|we|i|you|he|she|they|would|will|works|with|without|unless)\b)[a-z]{3,}", re.IGNORECASE)
# "My check Friday they took out too much", "Monday it was short": what happened that day comes right behind it.
_THEN_IT_WAS = when_used(
    r"^\s*,?\s*(?:(?:i|we|he|she|they|it|you|there|someone|the\s+\w+)\s+)?(?:took|was|were|had|came|got|did|didn't|did\s+not|went|showed|said|paid|left|sent|called|charged|changed|missed|forgot|ran|made|put|gave|told|dropped|billed|deducted)\b",
    re.IGNORECASE,
)
# "Came in the mail on Friday", "got this Saturday": a day of the week that has been.
_TOLD = r"(?:last|came|got|went|was|were|sent|called|spoke|talked|met|finished|did|had|told|asked|said|dropped|saw|received|paid|did|left|since|been|submitted|approved|emailed|signed|posted|lost|bought|spent|forgot|missed|charged|took|ordered|broke)"
_HAS_BEEN = when_used(r"\b" + _TOLD + r"\b[^.?!;\n]{0,60}$", re.IGNORECASE)

# "I spent £42 on glue on", "I paid £12 for stamps on": the day of the money, unless what follows is still to happen.
_SPENT = when_used(
    r"(?:\b(?:i|we)(?:'ve|\s+have)?\s+(?:just\s+)?(?:bought|paid|ordered)|\bspent)\b(?:(?!\b(?:is|are|will|must|can|could|should|need\w*|please|payable|due)\b)[^.?!;\n]){0,60}$", re.IGNORECASE
)
# "I spent £42 and need it back by Friday", "please repay me Friday": asked for, whatever was done before it.
_ASKED_AFTER = when_used(r"\b(?:please|pls|need\w*|can|could|must)\b(?:(?!\b" + _TOLD + r"\b)[^.?!;\n]){0,60}$", re.IGNORECASE)


# Something that happened, named before the day it did.
_AT_ONE = when_used(r"\b(?:our|the|my|your)\s+(?:\w+\s+){0,2}?(?:call|visit|meeting|chat|conversation|lunch|clean)\s+on\s+(?:the\s+)?$", re.IGNORECASE)


@dataclass(frozen=True)
class Said:
    """A day an email names, in which of its sentences, and how much it is a limit (3 a deadline, 2 a wish, 1 a day)."""

    day: str
    sentence: str
    weight: int


def _read(match: re.Match[str], as_of: date) -> str | None:
    from controller_inbox.extract import parse_due_date

    if near := match.group("near"):
        low = " ".join(plain_letters(near).split())
        words = "tomorrow" if low.startswith("t") and low not in ("today", "tonight") else "today" if low in ("today", "tonight", "eod", "cob") or low.endswith("day") else low.replace("this ", "")
        return parse_due_date(words, as_of=as_of)
    if weekday := match.group("weekday"):
        low = " ".join(plain_letters(weekday).split())
        ahead = "next " if low.startswith("next ") else ""
        name = next(day for day in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday") if day.startswith(low.removeprefix("next ")[:3]))
        return parse_due_date(f"{ahead}{name}", as_of=as_of)
    said = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", match.group("date"), flags=re.IGNORECASE) if re.search(r"[a-z]{3}", match.group("date"), re.IGNORECASE) else match.group("date")
    return parse_due_date(re.sub(r"\bof\s+", "", said, flags=re.IGNORECASE), as_of=as_of)


def days_said(own: str, *, as_of: date) -> list[Said]:
    """The days to come that the words name (today counts), each with its weight; those that belong to something else are
    left out."""
    from controller_inbox.extract import bank_holiday, meant_day

    found: list[Said] = []
    for part in sentences(unwrap((own or "").replace("\u2019", "'")))[:80]:
        if len(part) > 500:
            continue
        start = end = -1
        if holiday := bank_holiday(part, as_of):  # "chase it before the bank holiday"
            day, start, end = holiday
            found.append(Said(day, part, 3))
        matches = list(_DAY.finditer(part))[:12]
        choice = len(matches) > 1 and bool(_CHOICE.search(part))
        for match in matches:
            # "the Good Friday bank holiday", "the bank holiday on Monday 3 May": they name the holiday, not the day.
            if end >= 0 and match.end() > start and re.fullmatch(r"\W*(?:on\s+)?(?:the\s+)?", part[end : match.start()], re.IGNORECASE):
                end = max(end, match.end())
                continue
            # "sat", "sun", "mon" and "may 5" beside other words: a short name counts only with a capital or after a preposition.
            if (short := match.group("weekday")) and short.islower() and short in ("sat", "sun", "mon", "wed", "fri") and not re.search(r"\b(?:on|by|before|next|this|until|til|till)\s+$", part[: match.start()], re.IGNORECASE):
                continue
            day = _read(match, as_of)
            if day is not None:
                said = match.group("weekday") or match.group("near") or match.group("date")
                day = meant_day(day, said, part[: match.start()][-40:], part[match.end() :][:40], as_of=as_of)
            if day is None or day < as_of.isoformat() or (date.fromisoformat(day) - as_of).days > 120:
                continue
            before, after = part[: match.start()], part[match.end() :]
            if _AWAY_UNTIL.search(before):
                continue  # "I'm out until Jan 5": when they are back
            if _WAS.search(before) or (match.group("near") and re.match(r"\s*,?\s*(?:on\s+)?(?:" + _WEEKDAY + "|" + _MONTH + r")\b", after, re.IGNORECASE)):
                continue  # "end of day Wednesday"
            if re.match(r"\s*(?:-|to|through|thru|and)\s*(?:the\s+)?(?:\d|" + _MONTH + "|" + _WEEKDAY + r"\b)", after, re.IGNORECASE) and not re.search(r"\b(?:by|before)\s+$", before, re.IGNORECASE):
                continue  # "October 19 to 23": what it is about
            if re.search(r"\d\s*(?:-|to|through|thru)\s*(?:" + _WEEKDAY + r"\.?,?\s+)?$", before, re.IGNORECASE):
                continue  # the second half of "Oct 12 - Oct 14"
            if re.search(r"\b(?:i|we|he|she|they)\s+(?:just\s+)?(?:drove|went|came|stopped|swung|walked)\s+by\s+$", before, re.IGNORECASE):
                continue  # "I drove by Saturday"
            if re.search(r"\bbefore\s+you\s+(?:leave|go|head\s+out)\s*$", before, re.IGNORECASE):
                continue  # "before you leave today": as they go, no deadline
            if _NAMES_A_THING.search(before) and _THING.search(after):
                continue
            if (match.group("weekday") or re.fullmatch(r"\d{1,2}(?:st|nd|rd|th)", match.group("date") or "", re.IGNORECASE)) and _HAS_BEEN.search(re.sub(r"(?<=\d)\.(?=\d)", "", before)) and not _ASKED_AFTER.search(before):  # not ended by "£42.06"
                continue
            if match.group("weekday") and not _HARD.search(before) and _THEN_IT_WAS.search(after):
                continue
            number = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)", match.group("date") or "", re.IGNORECASE)
            if number and int(number[1]) < as_of.day and _AT_ONE.search(before):
                continue  # "following our call on the 19th": this month's, gone by
            if re.search(r"\bnot\s+(?:until|till?)\s+$", before, re.IGNORECASE):
                continue
            hard = _HARD.search(before) or _LIMIT_AFTER.search(after)
            # "I spent £42 on glue on 2 March", written that day: it tells what was done, it sets no day.
            if day == as_of.isoformat() and not hard and not match.group("near") and _SPENT.search(re.sub(r"(?<=\d)\.(?=\d)", "", before)):  # not ended by "£42.06"
                continue
            otherwise = re.search(r"\b(?:otherwise|or\s+else|will\s+have\s+to)\b", before, re.IGNORECASE)
            if not hard and not otherwise and (_THEIR_OWN.search(before) or _ELSEWHERE.search(before) or choice):
                continue
            found.append(Said(day, part, 3 if hard else 2 if _LIMIT_BEFORE.search(before) else 1))
    return found


def the_day(own: str, *, as_of: date, subject: str = "") -> str | None:
    """The one day the email's work is for, or None when it names none or several that count as much. A day in the subject
    counts only as a limit: "Inventory count Sept 30" says what the email is about."""
    said = [*days_said(own, as_of=as_of), *(one for one in days_said(subject, as_of=as_of) if one.weight > 1)]
    for weight in (3, 2, 1):
        days = {one.day for one in said if one.weight == weight}
        if days:
            return days.pop() if len(days) == 1 else None
    return None
