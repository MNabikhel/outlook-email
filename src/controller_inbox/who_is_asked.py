"""Whether an email that went to several people is put to one of the others: "Tess, can you get the quote? Copying Maren so
she knows." Whom it speaks to stands in its first words; whom it went to stands in To and Cc. A name there that is another
one's address and not the reader's makes the letter theirs, unless something in it is asked of the reader or of everybody."""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable

from controller_inbox import mail_words
from controller_inbox.for_whom import _HEADER, _NO_NAME
from controller_inbox.mail_words import sentences
from controller_inbox.patterns import when_used

_NAME = r"[A-Z][a-z]{1,20}(?:-[A-Z][a-z]{1,20})?"
_SPOKEN_TO = when_used(
    r"^[\s>*\"']{0,6}(?:(?:[Hh]i|[Hh]ello|[Hh]ey|[Dd]ear|(?:[Gg]ood\s)?[Mm]orning|[Gg]ood\safternoon|[Tt]hanks|[Tt]hank\syou|[Oo]k|[Aa]nd|[Aa]lso)[\s,]{1,3})?(?:(?:Mr|Mrs|Ms|Dr)\.?\s)?"
    r"(?P<names>" + _NAME + r"(?:(?:\s?,\s?|\s?/\s?|\sand\s|\s?&\s?|\s)" + _NAME + r"){0,3})"
    r"(?:\s?[,:!]|\s?[\u2013\u2014-]{1,2}\s|\s*$|\s(?=(?:can|could|would|will|did|do|are|is\syour|have|please|pls|here|just|I|we|you|your|need|go|call|send|get)\b))"
)
_ONE_NAME = when_used(_NAME)
_FULL_NAME = when_used(r"\b([A-Z][a-z]{1,20})[ ](?:[A-Z]\.?[ ])?([A-Z][a-z]{1,20}(?:-[A-Z][a-z]{1,20})?)\b")
# Short names that begin with another letter than the long one.
_SHORT_FOR = {
    "bob": "robert", "bobby": "robert", "bill": "william", "billy": "william", "dick": "richard", "peggy": "margaret", "jack": "john", "ted": "edward", "ned": "edward",
    "betsy": "elizabeth", "beth": "elizabeth", "betty": "elizabeth", "liz": "elizabeth", "lisa": "elizabeth", "tony": "anthony", "hank": "henry", "molly": "mary", "polly": "mary",
    "tina": "christina", "drew": "andrew", "trish": "patricia", "tricia": "patricia", "sandy": "alexandra", "sasha": "alexander", "gene": "eugene", "rick": "patrick", "nan": "ann",
}
_SHARED = frozenset("accounts accounting payable invoices invoice billing office admin info finance mail team payroll bookkeeping receivable controller contact inbox bills statements ap ar all staff everyone customers crews".split())
_EVERYBODY = when_used(r"\b(?:you\s+(?:both|all|two|guys)|both\s+of\s+you|(?:all|either|one|any)\s+of\s+you|y'all|any(?:one|body)|some(?:one|body)|every(?:one|body)|who)\b", re.IGNORECASE)
# "All, ...", "Team - ...", "please all send", "each of you": the line turns to everybody.
_TURNS_TO_ALL = when_used(r"^\W*(?:(?:hi|hello|and|also)\s+)?(?:all|team|folks|guys|everyone|everybody|todos)\s*(?:[,:!\u2013\u2014]|-\s)|\b(?:please\s+all|all\s+please|each\s+of\s+you)\b", re.IGNORECASE)
_TEXT = 20_000


def _known_as(address: str, text: str) -> set[str]:
    """The names an address is written under in the email: "Denise Kowalczyk" for dkowalczyk@."""
    local = re.sub(r"[^a-z]", "", address.partition("@")[0].lower())
    found: set[str] = set()
    for first, last in set(_FULL_NAME.findall(text)):
        one, two = first.lower(), last.lower().replace("-", "")
        if local in {one + two, one[0] + two, one + two[0], two + one, two + one[0]}:
            found |= {one, two}
    return found


class _Person:
    def __init__(self, address: str, text: str) -> None:
        local = address.partition("@")[0].lower()
        self.words = set(re.findall(r"[a-z]+", local)) - _SHARED
        self.names = _known_as(address, text)
        whole = re.sub(r"[^a-z]", "", local)
        self.whole = whole if self.words else ""

    def is_called(self, name: str) -> int:
        """2 when the name is in the address or written beside it, 1 when it may be ("Denise" for dkowalczyk@), else 0."""
        name = name.lower().replace("-", "")
        if name in self.words | self.names or _SHORT_FOR.get(name, name) in self.words | self.names:
            return 2
        if len(name) > 3 and (self.whole.startswith(name) or self.whole.endswith(name)):
            return 2
        if len(self.whole) > 2 and name.startswith(self.whole) or any(len(word) > 2 and (word.startswith(name) or name.startswith(word)) for word in self.words):
            return 1
        if self.names:
            return 0
        return int(bool(self.words) and (len(self.words) == 1 or min(map(len, self.words)) == 1) and any(word[0] == name[0] for word in self.words if len(self.words) == 1 or len(word) == 1))


def _names(line: str) -> list[str]:
    match = _SPOKEN_TO.match(line)
    names = _ONE_NAME.findall(match.group("names")) if match else []
    return [] if {name.lower() for name in names} & _NO_NAME else names


def _given(text: str, me: _Person, others: list[_Person]) -> bool:
    """Whether a sentence gives the reader something by name: "Denise will send the form", "get the number from Denise"."""
    for match in re.finditer(r"\b" + _NAME, text):
        name = match.group(0)
        if name.lower() in _NO_NAME or not (called := me.is_called(name)) or called < max((other.is_called(name) for other in others), default=0):
            continue
        if re.match(r"(?:'ll|,?\s+(?:who\s+)?(?:to|will|should|must|can|could|would|needs?|has\s+to|is\s+going\s+to|please|pls)\b|'s\s+(?:ok|okay|approval|signature|sign-?off|numbers?|part|piece|list|answer)\b)", text[match.end() : match.end() + 40]):
            return True
        if re.search(r"\b(?:needs?|wants?|ask|have|get|wait(?:ing)?\s+(?:on|for)|from|with|call|tell)\s+$", text[max(0, match.start() - 24) : match.start()], re.IGNORECASE):
            return True
    return False


def _asks(text: str) -> bool:
    return bool(mail_words.open_question(text) or mail_words.requests(text) or mail_words.asks_approval(text) or mail_words.told_to_do(text) or mail_words.leans_on_you("", text))


def _bills(subject: str, own: str) -> bool:
    """A vendor's bill, or a word about one, is the business of whoever pays the bills, whomever it is written to."""
    if re.search(r"\binvoices?\b|\bpast\s+due\b|\boverdue\b|\bremit\b|\bplease\s+pay\b", own, re.IGNORECASE) and re.search(r"[$\u20ac\u00a3]\s?\d|\d\.\d\d\b", own):
        return True
    return bool(mail_words.states_a_bill(own) or mail_words.owes_by_a_day(own) or mail_words.sends_a_bill(own) or mail_words.asks_to_be_paid(own) or mail_words.charges_you(subject, own)
                or mail_words.chases_an_invoice(subject, own) or mail_words.asks_when_paid(subject, own))


def somebody_else(subject: str, own: str, body: str, me: str, went_to: Iterable[str]) -> bool:
    """Whether the email is a letter to somebody else it went to, and asks nothing of the reader (``me``, their address)."""
    others = [address.lower() for address in went_to if address and address.lower() != me.lower()][:20]
    if not me or not others or not own.strip():
        return False
    lines = [line for line in own[:_TEXT].split("\n") if line.strip() and not _HEADER.match(line)]
    if not lines or not (greeted := _names(lines[0][:200])):
        return False
    text = (body or own)[:_TEXT]
    reader, rest = _Person(me, text), [_Person(address, text) for address in others]

    def theirs(names: Collection[str]) -> bool:
        return all(max(other.is_called(name) for other in rest) > reader.is_called(name) for name in names)

    if not theirs(greeted):
        return False
    to_reader, for_reader = [], False
    for line in lines[:200]:
        for part in sentences(line[:2000]):
            if names := _names(part[:200]):
                for_reader = not theirs(names)
            if _given(part[:500], reader, rest):  # also "Maren will send the form" at the head of a line
                return False
            if for_reader:
                to_reader.append(part)
            elif _TURNS_TO_ALL.search(part[:500]) or (_EVERYBODY.search(part) and _asks(part[:500])):
                return False
    return not (to_reader and _asks("\n".join(to_reader))) and not _bills(subject, own)
