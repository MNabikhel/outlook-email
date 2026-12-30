"""What one sentence of an email doesn't say: the day an ask is for when another sentence gives it, whether an answer is
one the reader was waiting for, whom the email speaks to, a bill or receipts that someone passes on. ``classify.py`` and
``actions.py`` use these beside ``mail_words.py``, which reads a sentence at a time."""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date, timedelta

from controller_inbox import mail_words
from controller_inbox.mail_words import sentences, unwrap
from controller_inbox.patterns import plain_letters, when_used

_WEEKDAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
_ANY_DAY = (
    r"(?:today|tomorrow|(?:(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?\.?,?\s+)?(?:the\s+\d{1,2}(?:st|nd|rd|th)\b|(?:jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]*\.?\s+\d{1,2}\b(?:,?\s+\d{4})?|"
    r"\d{1,2}/\d{1,2}(?:/\d{2,4})?)|" + _WEEKDAY + r")"
)
_DAY = when_used(r"\b" + _ANY_DAY, re.IGNORECASE)
_REST = r"(?:[^.?!\n]|\.(?=\d))"


def _straight(text: str) -> str:
    return (text or "").replace("\u2019", "'").replace("\u2018", "'")


def _day(words: str, as_of: date) -> str | None:
    from controller_inbox.extract import parse_due_date

    bare = re.sub(r"^(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?\.?,?\s+(?=\S)", "", words.strip(), flags=re.IGNORECASE)
    day = parse_due_date(bare, as_of=as_of)
    return day if day and day >= as_of.isoformat() else None


# The day an ask is for -------------------------------------------------------------------------------------------------

# "Get it over to me today or tomorrow": the later one is the last day.
_EITHER_DAY = when_used(r"\b(" + _ANY_DAY + r")\s+or\s+(?:at\s+the\s+latest\s+)?(" + _ANY_DAY + ")", re.IGNORECASE)
# What the asker needs the answer for, and when: "I'm trying to finish the card recon today", "we want to pay him Friday",
# "before I see them Thursday", "he is holding it for me until Saturday".
_THEIR_PLAN = when_used(
    r"\b(?:i|we)(?:'m|'re|'d|\s+am|\s+are|\s+would)?\s+(?:(?:really|just|also)\s+)?(?:trying|hoping|want|like|need|have|hope|supposed)\s+to\s+(?!(?:know|see|let|say|thank|be|hear|talk|start|meet|move|come|visit|join|remind|catch)\b)" + _REST + r"{0,80}?\b(?P<plan>" + _ANY_DAY + r")|"
    r"\bbefore\s+(?!(?:mon|tues|wednes|thurs|fri|satur|sun)day\b|noon\b|\d)[a-z]" + _REST + r"{0,60}?\b(?P<before>" + _ANY_DAY + r")|"
    r"\b(?:hold\w*|open|good|valid)\b" + _REST + r"{0,40}?\b(?:until|till|til)\s+(?P<until>" + _ANY_DAY + ")",
    re.IGNORECASE,
)
# A question about a time has to be answered before it: "Do you have 20 minutes Thursday?"
_FREE_THEN = when_used(
    r"\b(?:do\s+you\s+have\s+(?:(?:a|any|some)\s+)?(?:\w+\s+)?(?:time|min(?:ute)?s?\b|moment|hour)|are\s+you\s+(?:free|around|available|in)|(?:does|would|will)\b" + _REST + r"{0,40}?\bwork|"
    r"can\s+(?:we|you)\s+(?:meet|talk|chat|call|get\s+together|do))\b" + _REST + r"{0,60}?\b(?P<free>" + _ANY_DAY + ")",
    re.IGNORECASE,
)
# "Would like these by Monday", "we do need it in hand before October 5": what was asked for in the sentence before.
_OF_IT = when_used(r"\b(?:it|this|these|those|them|that|both|all\s+(?:of\s+(?:it|them|these)|two|three|four|five|six)|answer|response|records?|documents?|items?)\b", re.IGNORECASE)
_WANTED = when_used(r"\b(?:need\w*|want|like|have|get|send|back|receiv\w*|in\s+hand|please|due|must)\b", re.IGNORECASE)
# "Before that date", "before they start": the day stands in an earlier sentence.
_BEFORE_THAT = when_used(r"\b(?:before|by)\s+(?:then|that(?:\s+(?:date|day|time))?)\b(?!\s+\w+\s+(?:is|was|will)\b)", re.IGNORECASE)
_BEFORE_IT_HAPPENS = when_used(r"\bbefore\s+(?:they|he|she|it|we|you|the\s+\w+|that)\s+(start|arriv|com|go|open|clos|begin|leav|ship|expir)\w*\b", re.IGNORECASE)


# "I need it by Thursday so I can file on Friday": the day is that of what was asked for before.
_NEEDS_IT = when_used(r"\W*(?:(?:and|but|so)\s+)?(?:i|we)(?:'ll|\s+will|'d)?\s+(?:(?:really|just|only|do)\s+)?(?:need|like)\s+(?:it|this|these|those|them|that|both|everything|all\s+of\s+(?:it|them|this))\b", re.IGNORECASE)
# "Send me your piece the day before": the day before the one the email is about.
_DAY_BEFORE = when_used(r"\bthe\s+(?:day|afternoon|evening|night)\s+before\b(?=\W*$|[,;]|\s+(?:so|and|if|please|to|at|by|the\s+(?:meeting|call|visit|closing|count|kickoff|session|review)))", re.IGNORECASE)


# "Renew at least 14 days before it expires", "we need them two days before that".
_FEW = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "seven": 7, "ten": 10, "fifteen": 15, "thirty": 30, "sixty": 60, "ninety": 90}
_DAYS_BEFORE = when_used(
    r"\b(?P<count>\d{1,2}|" + "|".join(_FEW) + r")\s+(?:\(\d{1,2}\)\s+)?(?P<kind>calendar\s+|business\s+|working\s+)?(?P<unit>day|week)s?\s+(?:before|prior\s+to|ahead\s+of)\s+"
    r"(?:that|then|it\b|this|(?:the|your|its)\s+(?:\w+\s+)?(?:date|expiration|renewal|meeting|visit|closing|deadline|end|start))\b", re.IGNORECASE)
_MUST = when_used(r"^\W*(?:renew|file|send|submit|return|cancel|pay|call|apply|respond|complete|register|give|let|post|upload)\b", re.IGNORECASE)


def _so_long_before(day: date, said: re.Match) -> date:
    if "count" not in said.groupdict():
        return day - timedelta(days=1)
    count = int(said.group("count")) if said.group("count").isdigit() else _FEW[plain_letters(said.group("count"))]
    if plain_letters(said.group("kind") or "").strip() in ("business", "working"):
        while count:
            day -= timedelta(days=1)
            count -= day.weekday() < 5
        return day
    return day - timedelta(days=count * (7 if plain_letters(said.group("unit")) == "week" else 1))


def last_of_two_days(sentence: str, *, as_of: date) -> str | None:
    """ "Today or tomorrow": tomorrow."""
    match = _EITHER_DAY.search(_straight(sentence))
    return max((day for words in match.groups() if (day := _day(words, as_of))), default=None) if match else None


# "October 19 to 23", "from Monday to Friday": what an email is about, not when it is wanted.
_FROM_TO = when_used(r"(?:\b(?:jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]*\.?\s+\d{1,2}|\b(?:mon|tues|wednes|thurs|fri|satur|sun)day)\s*(?:-|to|through|thru)\s*(?:the\s+)?(?:\d|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|mon|tue|wed|thu|fri|sat|sun)[a-z]*\b)", re.IGNORECASE)


# "The March 12 pay run is Wednesday March 10": the first day says which payroll, not by when.
_NAMES_A_RUN = when_used(r"\s+(?:pay(?:roll)?(?:\s+run)?|pay\s+date|pay\s+period|run)\b", re.IGNORECASE)


def _day_meant(before: str) -> re.Match[str] | None:
    """The day "before then" points back to: the first named, passing over one that only says which pay run."""
    days = list(_DAY.finditer(before))
    return next((day for day in days if not _NAMES_A_RUN.match(before, day.end())), days[0] if days else None)


def day_for_it(own: str, *, as_of: date, asked: Iterable[str] = (), written: date | None = None) -> str | None:
    """The day what an email asks for is needed, when the asking sentence doesn't say it and another one does. None when
    they give more than one. ``asked``: the sentences that ask for something, whose own days are their own. ``written``: the letter's
    own date, where its days count from that."""
    from controller_inbox.extract import asked_by, within_days

    parts = [_straight(part) for part in sentences(own)][:60]
    own_day = {" ".join(_straight(part).split()) for part in asked}
    found: list[str] = []
    for n, part in enumerate(parts):
        if len(part) > 400 or _FROM_TO.search(part):
            continue
        if day := last_of_two_days(part, as_of=as_of) or within_days(part, as_of=as_of, written=written):
            found.append(day)
            continue
        happens = _BEFORE_IT_HAPPENS.search(part)
        sooner = _DAY_BEFORE.search(part) or _DAYS_BEFORE.search(part)
        if sooner and (_WANTED.search(part) or _MUST.search(part)):
            earlier = next((match for before in (part[: sooner.start()], *reversed(parts[:n])) if (match := _DAY.search(before))), None)
            if earlier and (day := _day(earlier.group(0), as_of)) and (day := _so_long_before(date.fromisoformat(day), sooner)) >= as_of:
                found.append(day.isoformat())
                continue
        then = _BEFORE_THAT.search(part) or happens
        if then:
            said = re.compile(rf"\b{happens.group(1)}\w*\b", re.IGNORECASE) if happens else None
            earlier = next((match for before in (part[: then.start()], *reversed(parts[:n])) if (said is None or said.search(before)) and (match := _day_meant(before))), None)
            if earlier and (day := _day(earlier.group(0), as_of)):
                found.append(day)
                continue
        if " ".join(part.split()) in own_day and not _NEEDS_IT.match(part):
            continue
        if _WANTED.search(part) and _OF_IT.search(part) and (day := asked_by(part, as_of=as_of)):
            found.append(day)
        elif match := _THEIR_PLAN.search(part) or (_FREE_THEN.search(part) if part.rstrip().endswith("?") else None):
            if day := _day(next(words for words in match.groupdict().values() if words), as_of):
                found.append(day)
    return found[0] if len(set(found)) == 1 else None


# The answer the reader waited for ---------------------------------------------------------------------------------------

_WAITS = when_used(
    r"\b(?:need|waiting\s+(?:for|on))\b" + _REST + r"{0,160}?\bbefore\s+(?:i|we)\s+(?:can|could|will|am\s+able|are\s+able)\b|"
    r"\b(?:once|as\s+soon\s+as|when)\s+(?:(?:i|we)\s+(?:hear|have|get|receive)|you\s+(?:confirm|approve|send|reply|answer|sign|tell))\b" + _REST + r"{0,120}?\b(?:i|we)(?:'ll|\s+will|\s+can)\b|"
    r"\b(?:i|we)(?:'ll|\s+will|\s+can)\b" + _REST + r"{0,120}?\b(?:once|as\s+soon\s+as|when)\s+(?:(?:i|we)\s+(?:hear|have|get|receive)|you\s+(?:confirm|approve|send|reply|answer|sign|tell))\b|"
    r"\b(?:can't|cannot|can\s+not|won't)\b" + _REST + r"{0,120}?\b(?:until|till|without)\b|\bholding\s+(?:it|this|them|off|(?:the|their|your)\s+\w+)\b" + _REST + r"{0,60}?\b(?:until|till|for)\b|\bon\s+hold\s+(?:until|till|for)\b",
    re.IGNORECASE,
)
# An answer that isn't one yet, or only says that some work was done: "I'll look tomorrow", "Done, posted this morning".
_NO_ANSWER_YET = when_used(
    r"^\W*(?:(?:thanks|thank\s+you|thx)\W*$|(?:got\s+it|noted|will\s+do|received|sounds\s+good|(?:all\s+)?done|posted|booked|entered|finished|completed?|working\s+on|on\s+it)\b)|"
    r"\b(?:i|we)(?:'ll|\s+will)\s+(?:look|check|get\s+back|let\s+you|send|review|try|ask|find|see|have|do|be)\b|\b(?:tomorrow|later|next\s+week|not\s+yet|still\s+(?:waiting|working|looking))\b",
    re.IGNORECASE,
)


def names_of(addresses: Iterable[str]) -> set[str]:
    """The names in the readers' addresses: "dana.reed@..." is dana and reed."""
    return {word for address in addresses for word in re.findall(r"[a-z]{3,}", (address or "").lower().partition("@")[0])}


def answers_what_waits(body: str, own: str, readers: Iterable[str]) -> str:
    """The sentence of the reader's own quoted email that says what waits for this answer ("I need your approval before I
    can put it in this week's run"), or "". ``readers``: the addresses it was sent to at the reader's company. Nothing when
    the email under it isn't the reader's, or when this one gives no answer yet."""
    from controller_inbox.classify import QUOTE_START_RE

    readers = [address.lower() for address in readers if address]
    text = _straight((body or "").replace("\r\n", "\n"))
    quote = QUOTE_START_RE.search(text)
    if not quote or not readers or not own.strip() or _NO_ANSWER_YET.search(_straight(own)):
        return ""
    under = re.sub(r"(?m)^[ \t]*>[ \t]?", "", text[quote.start() : quote.start() + 6000])
    head = re.sub(r"(?im)^\W*to:.*$|^\W*cc:.*$", "", under[:500])
    wrote = re.search(r"(?im)^\W*from:[^\n]{1,200}|^\W*on\b[^\n]{1,250}(?:\n[^\n]{1,120})?\bwrote:", head)
    if not wrote or not any(address in wrote.group(0).lower() or names_of([address]) and names_of([address]) <= set(re.findall(r"[a-z]+", wrote.group(0).lower())) for address in readers):
        return ""
    said = under[under.find(wrote.group(0)) + len(wrote.group(0)) :]
    if again := QUOTE_START_RE.search(re.sub(r"(?im)^\W*(?:sent|date|to|cc|subject):.*$", lambda line: " " * len(line.group(0)), said)):
        said = said[: again.start()]
    return next((" ".join(part.split()) for part in sentences(said)[:40] if len(part) <= 400 and _WAITS.search(part)), "")


# Whom it speaks to --------------------------------------------------------------------------------------------------------

_GREETS = when_used(r"\A\W*(?:(?:hi|hello|hey|dear|good\s+(?:morning|afternoon))\s+)?([A-Z][a-z]{1,20})\b\s*(?:[,:\u2013\u2014-]|\n)")
_COPIES = r"\b(?:cop(?:ying|ied)|cc'?(?:ing|d|ed)?|adding|keeping)\s+(?:in\s+)?(?:{names})\b(?!\s*(?:,\s*)?(?:who|can|could|please|for|to\s+(?:approve|pay|process|help|handle|set))\b)"


def speaks_to_another(own: str, readers: Iterable[str]) -> bool:
    """Whether an email is a letter to someone else that the reader gets a copy of, and says so: "Gwen - the 5th works.
    Please send your crew list. Copying Dana so she knows." What it asks, it asks of Gwen."""
    text = _straight(own)
    names = names_of(readers)
    greets = _GREETS.match(text)
    if not greets or not names or greets.group(1).lower() in names:
        return False
    return bool(re.search(_COPIES.format(names="|".join(sorted(names))), text, re.IGNORECASE))


# Passed on ----------------------------------------------------------------------------------------------------------------

_FORWARD = when_used(r"^\s*(?:(?:\[[^\]\n]{1,30}\]|ext(?:ernal)?\s*:)\s*){0,2}(?:fw|fwd|wg|tr|rv|enc)\s*:", re.IGNORECASE)
_HAND_ON = when_used(
    r"\b(?:put\s+(?:this|it|that)(?:\s+one)?\s+through|(?:pay|handle|process|enter|code|take\s+care\s+of|deal\s+with|cover|set\s+up\s+(?:the\s+)?payment|schedule)\b)|\b(?:needs?|has)\s+to\s+(?:be\s+paid|get\s+paid|go\s+out)\b|"
    r"\b(?:good|ok(?:ay)?)\s+to\s+pay\b|\bget\s+(?:it|this|that|them|him|her)\s+paid\b",
    re.IGNORECASE,
)
_NOT_TO_PAY = when_used(r"\b(?:don't|do\s+not|dont|already|not|never|was|paid|hold)\b", re.IGNORECASE)


def handed_on(subject: str, body: str) -> str:
    """The email under a forward, or ""."""
    from controller_inbox.classify import QUOTE_START_RE

    text = _straight((body or "").replace("\r\n", "\n"))
    quote = QUOTE_START_RE.search(text)
    return text[quote.start() : quote.start() + 20_000] if quote and _FORWARD.match(subject or "") else ""


def hands_on(subject: str, body: str, own: str) -> bool:
    """Whether someone passes an email on with a word or two and doesn't say it is for information or dealt with ("got this
    in the mail", "one for you"), and it is one that asks, bills or gives a day: then that is the reader's now."""
    under = handed_on(subject, body)
    said = _straight(own)
    if not under or len(said.split()) > 30 or _NOT_TO_PAY.search(said) or mail_words.says_nothing_is_wanted("", said):
        return False
    under = re.sub(r"(?im)^\W{0,200}(?:from|to|cc|sent|date|subject|begin forwarded.*|-+\s*(?:forwarded|original).*)\b.*$", "", under)
    return bool(mail_words.requests(under) or mail_words.open_question(under) or mail_words.duty("", under) or mail_words.owes_by_a_day(under) or mail_words.states_a_bill(under))


def wants_it_paid(subject: str, body: str, own: str) -> bool:
    """Whether whoever passes an email on wants it dealt with ("can you put this through?", or nothing but "one for you"),
    and doesn't say that it isn't to be paid."""
    asked = [part for part in sentences(_straight(own)) if _HAND_ON.search(part)]
    said = re.sub(r"(?i)\b(?:to\s+(?:be|get)|get\s+\w+)\s+paid\b|\bbeen\s+paid\b(?=[^.!\n]{0,20}\?)", " ", _straight(own))
    return not _NOT_TO_PAY.search(said) and (bool(asked) or hands_on(subject, body, own))


def passes_on_a_bill(subject: str, body: str, own: str) -> bool:
    """Whether someone forwards a bill that is only words ("Amount due: $342.67, Due date: October 8") and asks to have it
    paid: "Can you put this one through please?" """
    under = handed_on(subject, body)
    if not under or not own.strip():
        return False
    asked = [part for part in sentences(_straight(own)) if _HAND_ON.search(part)]
    if not asked and hands_on(subject, body, own):  # nothing said about it: it is for the reader all the same
        return (mail_words.owes_by_a_day(under) or mail_words.states_a_bill(under)) and not (mail_words.pays_itself(under) or mail_words.paid_already("", under))
    return bool(asked) and not any(_NOT_TO_PAY.search(part) for part in asked) and mail_words.owes_by_a_day(under) and not mail_words.pays_itself(under)


_RECEIPTS = when_used(r"\breceipts\b|\b(?:my|the|a|this|their|his|her)\s+(?:[\w-]+\s+){0,2}?receipt\b(?!\s+of\b)", re.IGNORECASE)
_HERE_THEY_ARE = when_used(r"\b(?:here(?:'?s|\s+(?:is|are|you\s+go))|attached|attaching|enclosed|these\s+are|this\s+is|sending|for\s+you)\b", re.IGNORECASE)
_THEIRS = when_used(r"\b(?:your|payment|sales|order)\s+receipts?\b|\b(?:received|thank\s+you\s+for)\s+your\s+(?:\w+\s+)?payment\b|\bdelivery\b", re.IGNORECASE)


def hands_over_receipts(subject: str, own: str, names: Iterable[str]) -> bool:
    """Whether a person sends the receipts of what they bought, to be recorded: "here are the ones from the truck" with
    "receipts_sept.pdf". Not a seller's receipt for a payment."""
    text = _straight(unwrap(own))
    named = re.sub(r"[_\W\d]+", " ", " ".join(names))
    said = f"{subject}\n{named}\n{text}"
    return bool(_RECEIPTS.search(said) and _HERE_THEY_ARE.search(text)) and not _THEIRS.search(f"{subject}\n{text}")


# The reader's file, not one that is missing ---------------------------------------------------------------------------------

_TO_BE_ATTACHED = when_used(
    r"\b(?:reply|respond|return|send|e-?mail|submit|answer|write)\b[^.\n]{0,60}\bwith\b[^.\n]{0,50}\b(?:attached|enclosed)\b|\bif\b[^.\n]{0,40}\b(?:attached|enclosed)\b", re.IGNORECASE
)


# "notes attached to the shared drive": put somewhere else, not on this email.
_ATTACHED_ELSEWHERE = when_used(
    r"\battached\s+(?:(?:it|them|this|that)\s+)?(?:to|in|on)\s+(?:(?:the|our|your)\s+)?(?:(?:shared|team|project|job|network)\s+(?:drive|folder|site)|sharepoint|procore|workday|onedrive|teams\s+(?:channel|folder)"
    r"|(?:(?:hr|payroll|hris|erp|accounting|document|ap)\s+)?(?:system|portal))\b", re.IGNORECASE
)


def without_your_file(text: str) -> str:
    """The text without what asks the reader to attach something: "reply to this email with the form attached" is no file
    that didn't arrive. Nor is one put somewhere else."""
    return _ATTACHED_ELSEWHERE.sub(" ", _TO_BE_ATTACHED.sub(" ", text or ""))
