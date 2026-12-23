"""Which sentences of an email are for the reader. One written to two people asks each of them something else ("Tasha, I
need the wine list. Dana, please approve the price."), and one that only copies the reader in asks them nothing."""

from __future__ import annotations

import re
from collections.abc import Iterable
from functools import lru_cache

from controller_inbox.mail_words import _DAY_SAID, _STARTS_WITH_WORK, sentences
from controller_inbox.patterns import when_used

# Words that open a sentence as a name does ("Thanks, ...", "Also, can you ...").
_NO_NAME = frozenset(
    "a action after again all also and any anyway are as asap at attached attn because before best both but by call can cheers client congrats congratulations could customer date dear due either either evening everybody everyone fine finally first "
    "folks for friday from good great guys happy hello here hey hi however how i if important in invoice is it job just kind kindly last lastly let monday morning my next no nope not note now ok okay on once one only or otherwise our "
    "perfect please pls project quick quickly re reminder ref regards right same saturday second see separately site so sorry still subject sunday sure team thank thanks that the then there these they third this those though thursday to "
    "today tomorrow total tuesday two unfortunately until update urgent vendor we wednesday well what when where which while who why will with would yeah yep yes yesterday you your amount account period status type approved done "
    "company hours balance employees january february march april may june july august september october november december sir madam sirs all ladies gentlemen accounting accounts payable ap ar billing finance office controller "
    "mr mrs ms dr mail phone cell fax tel sent greetings afternoon".split()
)
_VOCATIVE = when_used(
    r"^[\s>*\"'\d.)-]{0,6}(?:(?:and|also|hi|hey|hello|dear)\s+)?(?P<names>[A-Z][a-z]{1,20}(?:(?:\s*,\s*|\s*/\s*|\s+and\s+|\s*&\s*)[A-Z][a-z]{1,20}){0,3})"
    r"(?:\s*[,:]|\s+-+\s|\s*\u2013\s|\s+(?=(?:I|i|we)\s+need\b|(?:can|could|would|will)\s+you\b|(?:please|pls|plz|kindly)\b|you(?:'re|\s+are|\s+can|\s+need)\b|to\s+(?:have|send|get|do|finish|call|review)\b))"
)
# "Marcus / Andre: backlog by month", "Dana - supplier invoices all entered by Wed 30th": a line of a list of who does what.
_HIS_LINE = when_used(r"^[\s*\u2022\[\]-]{0,6}(?P<names>[A-Z][a-z]{1,20}(?:(?:\s*,\s*|\s*/\s*|\s+and\s+|\s*&\s*)[A-Z][a-z]{1,20}){0,3})(?::|\s+[-\u2013])\s+(?P<job>\S+\s+\S.*)", re.DOTALL)
# What such a line gives is work, or a thing by a day: not who is off when, who had the chicken, or what was done.
_BY_A_DAY = when_used(r"^(?!(?:out|off|away|back|here|leav\w+|arriv\w+|cc|fyi|thank\w*|see|done|finished|closed|\d\S*)\b).*?\b(?:by|due)\s+(?:the\s+)?(?:" + _DAY_SAID + ")", re.IGNORECASE | re.DOTALL)
# "What I need each of you to bring:", above such lines.
_ASKS_EACH = when_used(r"\b(?:need|bring|action\s+items?|to[\s-]?dos?|responsible)\b[^\n]{0,60}:\s*$", re.IGNORECASE | re.MULTILINE)
_NO_VERB = when_used(r"\w+\s+of\b")  # "review of August numbers": what is talked about
_HEADER = when_used(r"(?im)^[ \t>*]*(?P<head>to|cc)\s*:\s*(?P<who>[^\n]{1,300})$")
_PLACES = when_used(r"[A-Z][a-z]+")


def reader_names(readers: Iterable[str]) -> set[str]:
    """The names in the readers' addresses: "dana.reed@..." is dana and reed; a shared mailbox has none."""
    shared = {"accounts", "accounting", "payable", "invoices", "invoice", "billing", "office", "admin", "info", "finance", "mail", "team", "payroll", "bookkeeping", "receivable", "controller", "contact", "inbox", "bills", "statements"}
    return {word for address in readers for word in re.findall(r"[a-z]{3,}", (address or "").lower().partition("@")[0])} - shared


# The marks before it are on its own line: taking in the empty lines above as well was slow where there are thousands.
_OWNER = when_used(r"(?im)^[^\w\n]*(?:owner|assigned\s+to|assignee|responsible)\s*:\s*(?P<who>[a-z][^\n]{1,60})$")


def is_anothers(own: str, readers: Iterable[str]) -> bool:
    """Whether the status it tells is of somebody else's work ("Status: Not started / Owner: Lena")."""
    names, owners = reader_names(readers), [re.findall(r"[a-z]+", match.group("who").lower()) for match in _OWNER.finditer(own)]

    def may_be_the_reader(owner: list[str]) -> bool:
        # "AP" or "Accounting team" may be the reader's, and "Dana Reed" is who reads dreed@ or danar@.
        words = set(owner)
        joined = {f"{one[0]}{other}" for one in owner for other in owner if one != other} | {f"{one}{other[0]}" for one in owner for other in owner if one != other} | {f"{one}{other}" for one in owner for other in owner}
        return not words or bool(words & (names | _NO_NAME | {"me"}) or joined & names)

    return bool(names and owners) and not any(may_be_the_reader(owner) for owner in owners)


def _named(line: str) -> set[str]:
    match = _VOCATIVE.match(line)
    names = {name.lower() for name in _PLACES.findall(match.group("names"))} if match else set()
    return set() if names & _NO_NAME else names


def _copied(text: str, names: set[str]) -> bool:
    """Whether the words, or the lines at the head of an email under them, put the reader in copy."""
    who = "|".join(sorted(re.escape(name) for name in names))
    if re.search(r"(?i)\b(?:cop(?:y|ying|ied)|cc'?(?:ing|d|ed)?|adding|looping(?:\s+in)?|keeping)\b[\s:,]+(?:in\s+)?(?:you\b|(?:[a-z]+\s+(?:and|&)\s+|[a-z]+,\s*)?(?:" + who + r")\b)(?!\s*(?:,\s*)?(?:who|can|could|please|to\s+(?:approve|pay|process|help|handle|set))\b)", text):
        return True
    heads = {match.group("head").lower(): match.group("who").lower() for match in reversed(list(_HEADER.finditer(text[:3000])))}
    return bool("cc" in heads and re.search(rf"\b(?:{who})\b", heads["cc"]) and not re.search(rf"\b(?:{who})\b", heads.get("to", "")))


@lru_cache(maxsize=128)
def _split(own: str, names: frozenset[str], copied: bool) -> tuple[str, str]:
    """What is for the reader, and what is said to somebody else. A name holds to the end of its paragraph; what comes
    under a greeting to somebody else is theirs until the reader is named."""
    pieces = [piece for piece in re.split(r"(\n\s*\n)|(?<=[.!?])(\s+)|(\n)", own) if piece]
    first = next((named for piece in pieces if (named := _named(piece))), set())
    rest = copied and bool(first) and not first & names  # the letter as a whole is somebody else's
    other = rest
    ours: list[str] = []
    theirs: list[str] = []
    for piece in pieces:
        if not piece.strip():
            if piece.count("\n") > 1 and not rest:
                other = False
        elif (named := _named(piece)) & names:
            other = False
        elif named and (rest or _asks(piece)):
            other = True
        (theirs if other else ours).append(piece)
    return "".join(ours).strip(), "".join(theirs).strip()


def _asks(piece: str) -> bool:
    return bool(re.search(r"(?i)\b(?:please|pls|need|can\s+you|could\s+you|will\s+you|would\s+you)\b|\?", piece))


def for_reader(own: str, body: str, readers: Iterable[str]) -> str:
    """The sender's own words less what is put to somebody else by name. All of them when the reader's name isn't known,
    or when nothing in the email tells the reader apart from whoever it speaks to."""
    names = reader_names(readers)
    if not names or not own.strip():
        return own
    copied = _copied(body or own, names)
    if not copied and not re.search(rf"\b(?:{'|'.join(sorted(re.escape(name) for name in names))})\b", own, re.IGNORECASE):
        return own
    ours, theirs = _split(own, frozenset(names), copied)
    return ours if theirs else own


def given_to(own: str, readers: Iterable[str]) -> list[str]:
    """What a plan or a list of who does what gives the reader: "AP cutoff: Dana to have all invoices entered by Friday", or
    the reader's lines where others have theirs ("Dana: send the forecast", under "Owen: price the steel")."""
    names = reader_names(readers)
    if not names:
        return []
    given = re.compile(rf"(?i:\b(?:{'|'.join(sorted(re.escape(name) for name in names))}))\s+(?:to|will|should|needs?\s+to|must)\s+(?!be\s+(?:out|off|away|there|in)\b)[a-z]{{2,}}")
    parts = [part for part in sentences(own)[:80] if len(part) <= 400]
    asks_each = bool(_ASKS_EACH.search(own))
    lines = [(part, named, match.group("job")) for part in parts if (match := _HIS_LINE.match(part)) and (named := {name.lower() for name in _PLACES.findall(match.group("names"))}) and not named & _NO_NAME]
    shared = any(not named & names for _part, named, _job in lines)
    his = [part for part, named, job in lines if shared and named & names and (asks_each or (_STARTS_WITH_WORK.match(job) and not _NO_VERB.match(job)) or _BY_A_DAY.match(job))]
    return [part for part in parts if given.search(part) or any(part is line for line in his)]


def is_copied(own: str, body: str, readers: Iterable[str]) -> bool:
    """Whether the email says that the reader only has a copy of it ("Dana - copying you since you did it last year")."""
    names = reader_names(readers)
    return bool(names) and _copied(body or own, names)


def only_copied(own: str, body: str, readers: Iterable[str]) -> bool:
    """Whether it is a letter to somebody else, which the reader has a copy of and is asked nothing in."""
    names = reader_names(readers)
    if not names or not _copied(body or own, names):
        return False
    first = next((line for line in own.split("\n") if line.strip() and not _HEADER.match(line)), "")
    named = _named(first if len(first.split()) > 1 or first.rstrip()[-1:] in ",:-" else f"{first.strip()},")
    return bool(named) and not named & names
