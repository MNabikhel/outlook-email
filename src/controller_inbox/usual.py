"""A bill that is well away from what its vendor billed before: "$1,840.00. The last four were between $1,190.00 and $1,260.00."

It is a note, never a hold: it changes nothing about what is listed, held, added up or in which order, and it calls
nothing wrong. A note on an ordinary bill teaches people to stop reading it, so it stays silent whenever it isn't sure:

- A bill is compared with the vendor's own earlier ones of the same sort (``_alike``): the same currency, customer,
  account and printed company, none of them a copy, a credit, a pay application or a part of another.
- There have to be ``ENOUGH`` of those, in the last ``LONG_AGO`` days. One that comes after a long gap is a new start.
- How far is far depends on the vendor: the more its bills differ, the further off one has to be (``far``). One whose
  bills are never alike is never "unusual".
- A bill that says itself why it is another amount (a deposit, a yearly fee, two months at once) needs no note. Only
  what is said of the bill counts (``_of_the_bill``), not "Our office is closed Monday", and only for as much as it can
  explain (``_SORTS``): two months are not ten times a month. A sentence of news ("Maria has taken over from Steve") says
  nothing of what a bill is for (``_what_for``).
- Each bill counts once. A letter that asks for the rest of one, or for it with a late fee, is not another bill.

Mail held as possible payment fraud is neither compared nor compared with, nor is mail that passes it on. A bill whose
number such mail names is no ground to call another one usual, whoever sent it. Nor is one whose email isn't checked for
payment fraud yet, while your mail is still being read from Outlook, or was only checked against a part of it."""

from __future__ import annotations

import copy
import logging
import re
import threading
import time
from collections.abc import Collection, Iterable
from dataclasses import dataclass, replace
from datetime import date
from functools import lru_cache
from typing import Any

from controller_inbox import bills, company, fraud, invoices, memo, monthly_bills, pages_first, trouble, vendor_page, vendors
from controller_inbox.actions import received_day
from controller_inbox.config import Settings
from controller_inbox.models import EmailRecord
from controller_inbox.money import POINT, fmt_money, parse_amount, symbol_for, with_thousandths
from controller_inbox.patterns import when_used
from controller_inbox.store import Store, invoice_key

log = logging.getLogger(__name__)

ENOUGH = 4  # so many earlier bills say what is usual
MOST = 60  # that a bill is compared with, the latest: a year of weekly ones, or it would never be known what a year brings
LONG_AGO = 400  # days: a year, and the bill of the same month
ABOUT_THE_SAME = 1.12  # the highest over the lowest, of a vendor that always bills about the same
STEADY = 1.3  # how far over the highest (or under the lowest) is far, for such a vendor
UNSEEN = 3.0  # the same for one whose bills differ and don't go back a year
BEYOND_ANY = 4.0  # and beyond this times the highest of a year's bills, however they differ
A_YEAR = 330  # days
NEW_START = 90  # days with no bill, and three times as long as they usually are apart: what comes after is a new start
MANY = 12
MANY_BUT_ONE = 8  # that one bill far off can be left out of
HARDLY = 1.5  # the highest over the lowest, of a vendor whose bills hardly differ
SO_MANY_MORE = 2.75  # times: a steady vendor's bill for so many more hours or seats is said, though it says how many
SMALL = 75  # a difference of less than this is nobody's question
LATE_FEE = 1.25  # times: what a bill comes to at most with a late fee on it
SAME_BILL = 20  # days within which a second bill with the same number, or the same words, is the first again
MOST_READ = 90  # of one vendor's latest emails
MOST_DRAWN = 24
MOST_TEXT = 20_000  # characters of a bill read
NEW_WORDS = 3  # that the earlier bills don't have: it is for something else
ANOTHER_JOB = 8.0  # times: what a bill for something else may come to. Ten times is asked about, whatever it is for
PATIENCE = 2.0  # seconds a page of many vendors waits for the earlier bills to be read
_COUNTS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve")

_CHARGES = memo.LRU(8_000)
_VENDORS = memo.LRU(2_000)
_NOTES = memo.LRU(4_000)

# Words by which a bill says that it is another sort than the vendor's usual one, or why it is another amount, and how
# many times the usual amount they can explain: over the highest, and under the lowest. A sort counts only when the
# earlier bills don't have it: "a late fee of 1.5% applies" at every bill's foot says nothing.
_MONTH = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_ANY = float("inf")
_SORTS: dict[str, tuple[Any, float, float]] = {
    "deposit": (when_used(r"\b(?:(?<!direct )deposit(?!\s+(?:slips?|accounts?|to|into)\b)|down[ -]?payment|retainer|mobili[sz]ation|(?<!in )advance(?:\s+payment)?|up[ -]?front|prepa(?:id|yment)|anzahlung|vorauszahlung|acompte)\b", re.I), _ANY, _ANY),
    "rest": (when_used(r"\b(?:final(?!\s+(?:reminder|notice|request|call|warning|demand|date|day))|remaining|balance\s+(?:(?:of|on|for)(?!\s+(?:(?:your|this|the|our)\s+)?account)|after|payment|invoice|due\s+(?:on|after|upon)\s+(?:completion|delivery|installation|signing|final|approval))"
        r"|close[ -]?out|completion|progress\s+(?:bill(?:ing)?|payment|invoice)|draw|milestone|retainage|retention|schluss-?rechnung|abschlags\w*|solde)\b", re.I), _ANY, _ANY),
    # Money back makes a bill smaller, never larger.
    "credit": (when_used(r"\b(?:credit(?:ed|s)?(?!\s+(?:cards?|departments?|terms|applications?|limits?|managers?|team|control|unions?|checks?|scores?)\b)|refund(?:ed)?|rebate|gutschrift|avoir)\b", re.I), 1.0, _ANY),
    "discount": (when_used(r"\bdiscount(?:ed)?\b", re.I), 1.0, BEYOND_ANY),
    "settled": (when_used(r"\b(?:adjust(?:ed|ment|ments)|true[ -]?up|reconcil(?:ed|iation)|nachzahlung|r[eé]gularisation)\b", re.I), ANOTHER_JOB, _ANY),
    "corrected": (when_used(r"\b(?:corrected|revised|replaces|supersedes)\b", re.I), BEYOND_ANY, BEYOND_ANY),
    "yearly": (when_used(r"\b(?:annual(?:ly)?|yearly|per\s+year|(?:12|twelve)[ -]months?(?!\s+(?:warranty|guarantee))|one[ -]year(?!\s+(?:warranty|guarantee))|full\s+year|renewals?|semi[ -]?annual(?:ly)?"
        r"|six[ -]months?|half[ -]year(?:ly)?|year[ -]?end|common\s+area|cam|jahres\w{3,30}|steuererkl\w{2,12}|annuel(?:le)?s?|cotisation)\b", re.I), 14.0, _ANY),
    "premium": (when_used(r"\bpremium(?!\s+(?!due|for|pay|amount|notice|inst|total|period)[^\W\d_]{3,24})\b", re.I), 14.0, _ANY),
    "quarterly": (when_used(r"\b(?:quarter(?:ly)?|(?:three|3)[ -]months?|q[1-4]|quartal\w{0,12}|trimestr\w{1,8})\b", re.I), 4.5, _ANY),
    "part": (when_used(r"\b(?:part(?:ial)?(?!\s+(?:of|no|num|number)\b)|instal?lments?|pro[ -]?rat(?:ed?|a|ion)|first\s+month|last\s+month|less\s+(?:\w+\s+)?(?:payments?|paid|deposits?)|already\s+paid)\b", re.I), SO_MANY_MORE, _ANY),
    "closed": (when_used(r"\bclosed\b", re.I), 1.0, SO_MANY_MORE),
    # The amount before tax or a rise can make two months a little more than twice.
    "double": (when_used(r"\b(?:(?:two|2|both|double)[ -](?:months?|weeks?|periods?|bills?|invoices?)|(?:past[ -]due|unpaid|outstanding)\s+(?:balance|amount|charges)(?!\s+(?:is|of)\b)|covers\s+both|" + _MONTH + r"\s{1,3}(?:and|&|\+|und|et)\s{1,3}" + _MONTH + r")\b", re.I), 3.0, 3.0),
    "several": (when_used(r"\b(?:(?:several|four|4|five|5)[ -](?:months?|weeks?|periods?|bills?|invoices?)|catch(?:es|ing)?[ -]?up|back[ -]?bill\w*|arrears|(?:previous|prior)\s+(?:balance|amount|charges)|missed(?!\s+you)|combined|[2-9]-days?)\b", re.I), 6.0, 6.0),
    "late": (when_used(r"\b(?:late\s+(?:fee|charge|payment)|finance\s+charge|penalty|interest\s+charge)\b", re.I), 1.6, 1.0),
    "extra": (when_used(r"\b(?:sonder\w{3,30}|install(?:ation|ed)|set[ -]?up|one[ -]?(?:time|off)(?!\s+(?:pass|code))|repairs?|emergency(?!\s+(?:contact|number|line|phone))|call[ -]?out|overages?|replacement|project(?!\s+manager)|change\s+order|equipment|onboarding|migration|training|audit)\b", re.I), _ANY, _ANY),
    # The usual thing and more of it, or another.
    "added": (when_used(r"\b(?:additional(?!\s+(?:information|questions?|details|help|copies))|extra|special|event|upgrad\w+|expan\w+|added)\b", re.I), BEYOND_ANY, BEYOND_ANY),
    "price": (when_used(r"\b(?:(?:price|rate|rent|fee)s?\s+(?:increase|change|adjustment)|(?:new|updated|revised)\s+(?:rates?|pricing|prices?)|increas(?:e|ed))\b", re.I), 2.0, 2.0),
    "plan": (when_used(r"\b(?:(?:new|updated|revised)\s+(?:plan|contract|lease|tier|agreement)|chang(?:e|ed)\s+(?:to|of|in)\s+(?:your\s+)?(?:plan|rate|service)|downgrad\w+|reduced|no\s+longer)\b", re.I), BEYOND_ANY, BEYOND_ANY),
}
# What a vendor sells more of in one season, and how many times over or under it can come to before a year of its bills is
# known: four summer months of gas say nothing about January.
_SEASONS = (
    (when_used(r"\b(?:natural\s+gas|propane|therms|(?:heating|fuel)\s+oil|gas\s+(?:service|usage|supply|delivery|charges?)|snow\s+(?:removal|plow\w{0,4}|clearing))\b", re.I), ANOTHER_JOB),
    (when_used(r"\b(?:kwh|electricity)\b", re.I), UNSEEN),
)
# A sentence that is about the vendor or the reader, not about what is billed: "Our office is closed Monday", "Join us".
_TALK = when_used(
    r"\b(?:we\s+hope|hope\s+(?:you|your|this|the|all|everyone|to)|congratulations|hoping|wish(?:es|ing)?|thanks?|thankful|appreciate|enjoy|welcome|proud|sorry|apologi[sz]\w{1,3}|pleased|glad|happy|looking\s+forward|look\s+forward|linkedin|instagram|facebook|twitter|youtube|newsletter|web\s?site|webinar|mailing\s+address"
    r"|(?:account|sales|project|office)\s+(?:manager|rep(?:resentative)?)|did\s+you\s+know|(?:join|follow|call|visit|contact|reach|email|write|tell|find|like|with|for|at|to|from)\s+us"
    r"|our\s+(?:\w{1,20}\s+){0,2}(?:offices?|web|site|team|staff|events?|address|hours|customers|clients|family|company|name|phone|number|page|blog|app|portal|training|courses?|classes|catalog(?:ue)?|store|shop|showroom|holidays?|party|picnic|open\s+house|anniversary|warehouse|system)"
    r"|offices?\s+(?:is|are|will\s+be|hours)|(?:approved|prepared)\s+by|ship(?:ped)?\s+via|remit(?:tance)?\s+to|sent\s+from\s+my|certified\s+(?:small|woman|women|minority|veteran|by)|licensed\s+(?:and|&)|we\s+(?:value|now|accept|no\s+longer\s+(?:accept|take)|(?:have\s+)?(?:(?:also|just|now|recently|finally)\s+)?moved|have\s+a\s+new|are\s+(?:moving|hiring|closed|open)|will\s+be\s+(?:closed|open)|can)|you\s+can"
    r"|please\s+(?:\w{2,12}ly\s+)?(?:call|contact|send|remit|visit|update|let|make|mail|e-?mail|see|find|feel|reach|join|do\s+not|don['’]t|reply|respond|use|pay|allow|share|refer|submit|direct|forward|be\s+advised|disregard))\b", re.I)
_CHARGED = when_used(
    r"[$\u20ac\u00a3]\s?\d|\b(?:invoiced?|bill(?:s|ed|ing)?|charg(?:e|es|ed|ing)|cover(?:s|ed|ing)?|includ(?:e|es|ed|ing)|fees?|rates?|pric(?:e|es|ing)|rent|amounts?|costs?|(?<!direct )deposit|retainer|premium|installed|ordered|change\s+order|(?:two|three|four|five|six|twelve|\d{1,2})\s+months)\b", re.I)
# What could be bought besides: "Refer a friend and you both get $50 off", "Ask us about our spring plans, from $99".
_OFFER = when_used(r"\b(?:refer\s+(?:a|your)\s+friends?|(?:ask|call|contact|talk\s+to|e-?mail)\s+(?:us\s+)?(?:about|for)\s+(?:our|a|an)|special\s+offers?|limited[ -]time|save\s+up\s+to|get\s+[$\u20ac\u00a3]?\d{1,5}%?\s+off)\b", re.I)
# A whole sentence, not a line that names a thing ("Office move and furniture assembly"): it says of someone or something
# that it is or does something, or tells the reader to.
_TELLS = when_used(
    r"\b(?:is|are|am|was|were|has|have|had|will|would|can|could|makes?|says?|ends?|opens?|starts?|went|got|you|we|he|she|they|our|there['\u2019]s|it['\u2019]s|\w{1,20}['\u2019](?:re|ve|ll))\b"
    r"|(?<!\w)[^\W\d_]{2,20}\s+(?:\w{3,20}ly\s+)?[^\W\d_]{2,20}ed\s+(?:in|on|at|to|the|a|an|us|from|for|with|by|off|out|his|her|their)\b"
    r"|^\W{0,5}(?:remember|beware|please|safe\s+travels|watch|don['\u2019]t|mark|check|stay|come|look|stop|be|note|see)\b", re.I)
# What was done for the reader, in a sentence: "We replaced the pump on the roof".
_WORK = when_used(
    r"^\W{0,5}[^\W\d_]{2,20}ed\s|\b(?:(?:re|un)?(?:paired|placed|built|wired|painted|sealed|clogged|loaded|stored|tiled|plastered|carpeted|roofed)|installed|fixed|cleaned|delivered|removed|hauled|mowed|trimmed|planted|felled|cut\s+down"
    r"|tested|inspected|serviced|cleared|jetted|pumped|emptied|patched|drained|treated|sprayed|assembled|supplied|provided|performed|completed|finished|designed|printed|translated|catered|photographed|filmed|edited|drafted|prepared|filed|dug|poured|laid"
    r"|swapped|handled|hung|put\s+in|(?:took|taken)\s+(?:down|out|apart|away)|drew\s+up|set\s+up|your\s+(?:\w{1,20}\s+){1,4}(?:was|were)\s+\w{2,20}ed|visits?|(?:the|this|extra|your)\s+(?:work|job)|worked)\b", re.I)
_ONLY_IF = when_used(r"\b(?:if|unless|should\s+you|in\s+case)\b", re.I)
_CAN_COME = when_used(r"\b(?:may|might|can|will|would|appl(?:y|ies))\b", re.I)
_WRAPPED = when_used(r"(?<=[a-z,])[ \t]*\r?\n[ \t]*(?=[a-z])")
_SENTENCE = when_used(r"\r?\n|(?<=[.!?;])\s+")


@dataclass(frozen=True)
class Charge:
    """What a comparison needs of one bill."""

    id: str
    key: str
    day: date
    received_at: str
    amount: float
    currency: str
    amount_label: str
    number: str
    prints: str = ""  # the company it prints, for comparing
    customer: str = ""  # who it is made out to
    account: str = ""  # the last digits of the one account it names
    sorts: frozenset[str] = frozenset()  # of ``_SORTS``
    words: frozenset[str] = frozenset()  # that say what it is for (``words_of``)
    parts: frozenset[float] = frozenset()  # the sums it names beside its own (``parts_of``)
    numbers: frozenset[float] = frozenset()  # the plain numbers in it, how many of a thing among them
    counts: frozenset[int] = frozenset()  # "2 private offices", "a 3-day shoot"
    said: str = ""  # its words, or its file, to tell the same bill again
    replaces: frozenset[str] = frozenset()  # the numbers it says it takes the place of
    whole: float = 0.0  # what the bill came to before a payment it takes off (``whole_of``); 0: it takes none off
    season: float = 0.0  # how many times over the season alone can explain (``_SEASONS``)
    unread: bool = False  # it has a number and no sum that could be read: another bill of theirs, which only the words go by
    usual: bool = True  # it can stand for what is usual
    passed: bool = False  # it would, but a colleague passed it on: who sent it isn't known
    doubted: bool = False  # held mail names its number: it is compared, but no other bill with it
    unchecked: bool = False  # so too while its email isn't checked for payment fraud against all your mail
    not_again: bool = False  # its words couldn't be gone through again (bills.py: ``as_it_came``): ``unread``

    @property
    def ref(self) -> tuple[str, str]:
        return self.id, self.key


@lru_cache(maxsize=4)  # a bill is asked three things of it in a row
def _of_the_bill(text: str) -> str:
    """The sentences that can say something of what is billed: not the vendor's greetings and news, nor what would only
    be if something else were ("If you add a seat, a set-up fee applies")."""
    kept = []
    for one in _SENTENCE.split(_WRAPPED.sub(" ", text[:MOST_TEXT])):
        if condition := _ONLY_IF.search(one):
            one = "" if _CAN_COME.search(one) else one[: condition.start()]
        if one.strip() and not _OFFER.search(one) and (not _TALK.search(one) or _CHARGED.search(one)):
            kept.append(one)
    return "\n".join(kept)


def sorts_of(text: str) -> frozenset[str]:
    text = _of_the_bill(text)
    return frozenset(name for name, (words, _more, _less) in _SORTS.items() if words.search(text))


def season_of(text: str) -> float:
    return next((times for words, times in _SEASONS if words.search(text[:MOST_TEXT])), 0.0)


def _what_for(text: str) -> str:
    """The lines and sentences that can name what a bill is for: a sentence only when it speaks of a charge or of work done.
    "Maria has taken over from Steve on the front desk" is news, however many new words it brings."""
    return "\n".join(one for one in _of_the_bill(text).split("\n") if len(one.split()) < 4 or _CHARGED.search(one) or _WORK.search(one) or not _TELLS.search(one))


_WORD = when_used(r"[^\W\d_]{4,24}")
_NO_WORDS = frozenset(
    "january february march april june july august september october november december sept monday tuesday wednesday thursday friday saturday sunday"
    " hello dear good morning afternoon thanks thank regards sincerely kind best please find attached your from this that with will have been here team invoice bill number"
    " payment payments paid received previous balance amount total subtotal date terms remit account customer customers client clients valued reminder friendly holiday holidays season wishes happy year"
    " questions question contact call email phone reply reference sincerely appreciate business would like know any feel free also hope well below above rechnung danke betrag freundlichen facture merci"
    " second third final notice overdue remains urgent immediately kindly rendered provided performed".split()
)
_BEFORE = when_used(r"\b(?:previous|prior|last|paid|payments?|received|balance\s+forward|brought)\b", re.I)


_ROUND_SUM = when_used(r"[$\u20ac\u00a3]\s?(\d{1,3}(?:,\d{3}){1,3}|\d{1,7})(?![\d.,]*\d)")
# A sum in a currency counted in thousandths, as ``with_thousandths`` writes it: none of the plain numbers.
_THOUSANDTHS = when_used(r"(?<!\d)\d{1,15}" + POINT + r"\d{3}")
_NUMBER = when_used(r"(?<![\w.,$\u20ac\u00a3/" + POINT + r"-])\d{1,3}(?:,\d{3}){1,2}(?![\d,.]*\d)|(?<![\w.,$\u20ac\u00a3/" + POINT + r"-])\d{1,6}(?:\.\d{1,2})?(?![\d/" + POINT + r"]|[.,]\d)")
_SO_MANY = when_used(r"(?<![\w.,$\u20ac\u00a3/-])([2-9]|1[0-2])(?:-day\b|\s(?!(?:days?|weeks?|months?|years?|hours?|minutes?|business|calendar|working|of|to|and|or|p\.?m|a\.?m|" + _MONTH + r")\b)[^\W\d_]{3,})", re.I)


def words_of(text: str) -> frozenset[str]:
    return frozenset(word for word in map(str.casefold, _WORD.findall(_what_for(text))) if word not in _NO_WORDS)


def _sums_in(text: str) -> list[str]:
    """The figures with cents, or with thousandths."""
    return [*bills._CENTS.findall(text), *(_THOUSANDTHS.findall(text) if POINT in text else ())]


def parts_of(text: str, amount: float) -> frozenset[float]:
    """The sums a bill names that make it up: "Monthly service $95.00, wasp nest removal $140.00". Not what was billed or
    paid before."""
    found = set()
    for line in re.split(r"\n|(?<=[.!?])\s", text[:MOST_TEXT]):
        if not _BEFORE.search(line):
            found |= {float(sum_) for said in [*_sums_in(line), *_ROUND_SUM.findall(line)] if (sum_ := parse_amount(said)) is not None and 0 < sum_ < amount}
    return frozenset(found)


_PAID = when_used(r"\b(?:paid|payments?|deposits?|prepa(?:id|yment)s?)\b", re.I)


def whole_of(text: str, amount: float) -> float:
    """What a bill came to before a payment it takes off: "Total $1,000.00, payment $900.00, balance due $100.00". Only when
    the bill prints that total too: a payment of last month's bill isn't taken off this one."""
    text = text[:MOST_TEXT]
    found = {round(float(sum_), 3) for said in _sums_in(text) if (sum_ := parse_amount(said)) is not None}
    for line in text.splitlines():
        if _PAID.search(line):
            for said in _sums_in(line):
                paid = parse_amount(said)
                if paid is not None and paid > 0 and (whole := round(amount + float(paid), 3)) in found:
                    return whole
    return 0.0


def numbers_of(text: str) -> frozenset[float]:
    return frozenset(float(one.replace(",", "")) for one in _NUMBER.findall(text[:MOST_TEXT])[:400])


def counts_of(text: str) -> frozenset[int]:
    return frozenset(int(one) for one in _SO_MANY.findall(_of_the_bill(text)))


# The rule ----------------------------------------------------------------------------------------------------------


def far(low: float, high: float, *, year: bool, many: bool) -> float:
    """How many times over the highest, or under the lowest, a bill has to be before it is said: the more the earlier
    ones differ among themselves, the further. ``year``: they go back a year, so every season is among them. Until they
    do, a vendor whose bills differ at all may have a winter still to come. ``many``: enough of them to know the range."""
    differ = high / low
    if differ <= ABOUT_THE_SAME:
        return STEADY
    if not year:
        return max(UNSEEN, differ)
    return max(STEADY, min(differ, BEYOND_ANY) if many else differ)


_number = lru_cache(maxsize=8_000)(invoice_key)


def _asks_for(one: Charge, first: Charge) -> bool:
    """Whether a later mail only asks for ``first``, of the same number: for what a payment left of it ("Total $1,200.00,
    paid $700.00, balance due $500.00"), or for it with a late fee. It is no bill of its own, however long after it comes."""
    if not (one.number and first.number and one.id != first.id and one.currency == first.currency and (one.day, one.received_at) > (first.day, first.received_at) and _number(one.number) == _number(first.number)):
        return False
    if one.unread:
        return True
    if one.whole:
        return one.whole in (first.amount, first.whole)
    if one.amount < first.amount:
        return "rest" in one.sorts - first.sorts
    return first.amount < one.amount <= first.amount * LATE_FEE and "late" in one.sorts - first.sorts


def _bills_only(every: Iterable[Charge]) -> list[Charge]:
    """Without the mails that only ask for an earlier bill that is here too: that bill stands for them."""
    every = list(every)
    numbered: dict[str | None, list[Charge]] = {}
    for one in every:
        if one.number:
            numbered.setdefault(_number(one.number), []).append(one)
    return [one for one in every if not one.number or not any(_asks_for(one, other) for other in numbered[_number(one.number)])]


def _again(one: Charge, first: Charge) -> bool:
    """Whether a later bill is ``first`` again, or takes its place."""
    if one.number and first.number:
        return (_number(first.number) in one.replaces
                or _number(one.number) == _number(first.number) and (one.amount == first.amount or (one.day - first.day).days <= SAME_BILL or _asks_for(one, first)))
    return bool(one.said) and one.said == first.said and one.amount == first.amount and (one.day - first.day).days <= SAME_BILL


def _alike(bill: Charge, other: Charge) -> bool:
    return (
        other.usual and not (other.doubted or other.unchecked) and other.currency == bill.currency and other.prints == bill.prints and not (bill.account and other.account and bill.account != other.account)
        and not invoices.other_customer(other.customer, bill.customer)
    )


def before(bill: Charge, every: Iterable[Charge]) -> list[Charge]:
    """The earlier bills one is to be compared with, the latest first and each once, ``MOST`` at most: a corrected bill
    stands for the one it corrects, and a bill for the letters that ask for it. None of the same bill sent before. What is
    left of one that isn't here is not what they billed, unless they take a payment off most of theirs."""
    found: list[Charge] = []
    for one in sorted(_bills_only(every), key=lambda one: (one.day, one.received_at, one.key), reverse=True):
        if one.id == bill.id or (one.day, one.received_at) >= (bill.day, bill.received_at) or (bill.day - one.day).days > LONG_AGO:
            continue
        if _alike(bill, one) and not _again(bill, one) and not any(_again(later, one) for later in found):
            found.append(one)
            if len(found) == MOST:
                break
    whole = [one for one in found if not one.whole]
    return found if bill.whole or len(whole) * 2 <= len(found) else whole


def compared(bill: Charge, every: Iterable[Charge]) -> list[Charge]:
    """The earlier bills that ``bill`` is well away from, the latest first; [] when it is as usual, or that can't be told."""
    if bill.amount <= 0 or not bill.usual:
        return []
    earlier = before(bill, every)
    if len(earlier) < ENOUGH:
        return []
    apart = sorted((later.day - one.day).days for later, one in zip(earlier, earlier[1:]))
    if (bill.day - earlier[0].day).days > max(NEW_START, 3 * apart[len(apart) // 2]):
        return []
    if _is_far(bill, earlier):
        return [] if _explained(bill, earlier) else earlier
    # One earlier bill of a steady vendor that was itself far off (a slip, once) doesn't make another one usual, unless
    # it was about this much.
    if len(earlier) >= MANY_BUT_ONE:
        for one in (max(earlier, key=lambda one: one.amount), min(earlier, key=lambda one: one.amount)):
            rest = [other for other in earlier if other is not one]
            if not 1 / STEADY < one.amount / bill.amount < STEADY and _differ(rest) <= HARDLY and _is_far(one, rest) and _is_far(bill, rest):
                return [] if _explained(bill, rest) else rest
    return []


def _explained(bill: Charge, earlier: list[Charge]) -> bool:
    """Whether an amount far from the earlier ones needs no note: the bill says why, it is for more of the same, a payment
    was taken off an ordinary one, or it is the first cold month of a vendor that is known only in summer."""
    if bill.whole and not _is_far(replace(bill, amount=bill.whole), earlier):
        return True
    if (bill.season and not _a_year(bill, earlier) and _times(bill, earlier) <= bill.season
            and sum(bool(one.season) for one in earlier) * 2 >= len(earlier)):
        return True
    return _says_why(bill, earlier) or _more_of_the_same(bill, earlier)


def _times(bill: Charge, earlier: list[Charge]) -> float:
    """How many times over the highest a bill is, or under the lowest."""
    return max(bill.amount / max(one.amount for one in earlier), min(one.amount for one in earlier) / bill.amount)


def _so_many_more(earlier: list[Charge]) -> float:
    """How many times over, or under, a bill for the usual thing is said, though it counts or adds something."""
    return SO_MANY_MORE if _differ(earlier) <= HARDLY else BEYOND_ANY


def _differ(earlier: list[Charge]) -> float:
    amounts = [one.amount for one in earlier]
    return max(amounts) / min(amounts)


def _more_of_the_same(bill: Charge, earlier: list[Charge]) -> bool:
    """Whether a bill says that it is for more, or fewer, of the usual thing: "9 permits at $110.00" at the price of the
    bills before, or "2 private offices" for twice the usual. Not for very many more: three times the hours of a vendor
    whose bills hardly differ is a thing to ask about, and so is a slipped digit in the hours of any other."""
    middle = sorted(one.amount for one in earlier)[len(earlier) // 2]
    if any(abs(bill.amount - count * middle) <= 0.02 * bill.amount and sum(count in one.counts for one in earlier) * 2 < len(earlier) for count in bill.counts):
        return True
    if sum(bill.amount in one.parts for one in earlier) * 2 >= len(earlier):
        return True  # one of them
    if bill.amount >= _so_many_more(earlier) * max(one.amount for one in earlier):
        return False
    whole = [bill.amount, *(part for part in bill.parts if part >= bill.amount / 1.3)]  # before tax, or shipping
    return any(
        sum(price in one.parts or price == one.amount for one in earlier) * 2 >= len(earlier) and any(abs(price * number - total) <= 0.005 * total for number in bill.numbers for total in whole if price != total)
        for price in bill.parts
    )


def _says_why(bill: Charge, earlier: list[Charge]) -> bool:
    """Whether a bill says itself why it isn't for the usual amount: it is of another sort than most of the earlier ones,
    the usual amount is one of the sums that make it up, or it is for something they never named."""
    above, times = bill.amount > max(one.amount for one in earlier), _times(bill, earlier)
    if any(times <= _SORTS[sort][1 if above else 2] and sum(sort in one.sorts for one in earlier) * 2 < len(earlier) for sort in bill.sorts):
        return True
    # The usual sum, and another that with it comes to the total: "Monthly service $95.00, wasp nest removal $140.00".
    for part in bill.parts:
        rest = [bill.amount - part, bill.amount / 1.3 - part]
        if any(abs(part - one.amount) <= one.amount * 0.02 for one in earlier) and any(rest[1] <= other <= rest[0] * 1.005 for other in (*(bill.parts - {part}), sum(bill.parts) - part)):
            return True
    new = _new_words(bill, earlier)
    each = sorted(_new_words(one, [other for other in earlier if other is not one]) for one in earlier[:7])
    typical = each[len(each) // 2]
    # New words beside all the usual ones say that something was added, or nothing at all. One that lacks some of the
    # usual words, or a vendor's that words each bill anew, is for something else, which may be small.
    usually = [word for word in set().union(*(one.words for one in earlier)) if sum(word in one.words for one in earlier) * 4 >= len(earlier) * 3]
    if typical == 0 and bill.words.issuperset(usually):
        if times >= _so_many_more(earlier):
            return False
    elif above and times >= ANOTHER_JOB:
        return False
    if typical == 0:
        return new >= NEW_WORDS - 1
    # A vendor that words each bill anew says nothing by that; but one with few bills, each for another job, has no usual.
    return new >= NEW_WORDS and new > 2 * typical or new >= NEW_WORDS - 1 and len(earlier) < MANY_BUT_ONE and _differ(earlier) > HARDLY


def _new_words(bill: Charge, others: list[Charge]) -> int:
    return len(bill.words.difference(*(one.words for one in others)))


def _a_year(bill: Charge, earlier: list[Charge]) -> bool:
    return (bill.day - earlier[-1].day).days >= A_YEAR


def _is_far(bill: Charge, earlier: list[Charge]) -> bool:
    amounts = [one.amount for one in earlier]
    low, high = min(amounts), max(amounts)
    times = far(low, high, year=_a_year(bill, earlier), many=len(earlier) >= MANY)
    return bill.amount >= high * times and bill.amount - high >= SMALL or bill.amount * times <= low and low - bill.amount >= SMALL


# From the mail -----------------------------------------------------------------------------------------------------

# A note on a bill that its amount isn't sure: said there, and no ground to call another one unusual, or this one.
_UNSURE = when_used(r"\b(?:totals?|amount|sum|figure|parts|asks|lines?|add\s+up|paid\s+already)\b", re.I)


def _of_email(store: Store, settings: Settings, email: EmailRecord, near: Any, ours: Collection[str], sent: Collection[str]) -> tuple[tuple[str, Charge], ...]:
    """The bills an email brings that have an amount, each with whose it is. None of held mail, nor of mail that passes some on."""
    if fraud.attachments_locked(email) or vendor_page._PASSES_HELD & set(email.flags):
        return ()
    if email.id in near.ids:  # what is kept of it hangs on the held mail beside it
        return _read(store, settings, email, near, ours, sent)
    try:
        key = (email.id, hash(monthly_bills._print_of(email)), frozenset(ours), str(settings.tz), settings.mailbox)
    except Exception as exc:
        trouble.in_one_email(email.id, exc)
        return _read(store, settings, email, near, ours, sent)
    kept = _CHARGES.get(key)
    # Whose a bill is goes by which domains write here (``bills._bill``): billing.harborsteel.example becomes
    # harborsteel.example with the first mail from there.
    if kept is not None and all((domain in sent) == was for domain, was in kept[0].items()):
        return kept[1]
    asked = bills._Asked(sent)
    found = _read(store, settings, email, near, ours, asked)
    if not any(one.not_again for _whose, one in found):  # those go by what you marked too
        _CHARGES.put(key, (asked.answers, found))
    return found


def _read(store: Store, settings: Settings, email: EmailRecord, near: Any, ours: Collection[str], sent: Collection[str]) -> tuple[tuple[str, Charge], ...]:
    came = received_day(email.received_at, settings.tz, fallback=date.min)
    own, found = bills._brought(store, email, came, near=near)
    out = []
    for one in found:
        try:
            its = _charge(settings, email, own, one, came, ours, sent)
        except Exception as exc:
            trouble.in_one_email(email.id, exc)
            its = _charge(settings, bills.emptied(email), bills.emptied(own), bills.in_short(one), came, ours, sent)
        if its is not None:
            out.append(its)
    return tuple(out)


def _charge(settings: Settings, email: EmailRecord, own: EmailRecord, one: invoices.Invoice, came: date, ours: Collection[str], sent: Collection[str]) -> tuple[str, Charge] | None:
    """One bill and whose it is; None for one without a sum, unless it has a number or couldn't be gone through again: then
    it is a bill of theirs that nothing is compared with."""
    if not one.not_again and not one.amount and (one.amount is not None or not one.number):
        return None
    bill = bills._bill(own, one, came, came, settings, ours, sent)
    if short := bool(bill.get("_short")):  # as Bills to pay has it: none of its words
        one, own = bills.in_short(one), bills.emptied(own)
    if (unread := one.amount is None) and not bill["counted"] and not short:
        return None
    text = with_thousandths(f"{own.subject or ''}\n{one.text}"[:MOST_TEXT])
    surely = bill["counted"] and (one.amount or 0) > 0 and not (bill["pay_app"] or bill["_part"] or bill["caution"] or bill["check"] or bill["_asks"] or bill["_statement"] or _UNSURE.search(bill["note"]) or one.more)
    account = monthly_bills._accounts_in(text.casefold())
    return bill["vendor_key"], Charge(
        id=email.id, key=one.key, day=came, received_at=email.received_at or "", amount=one.amount or 0.0, currency=bill["currency"], amount_label=bill["amount_label"], number=one.number,
        prints=vendors.plain(bill["prints"]), customer=bill["_for"], account=one.account or (account.pop() if len(account) == 1 else ""),
        sorts=sorts_of(text), words=words_of(text), parts=parts_of(text, one.amount or 0.0), numbers=numbers_of(text), counts=counts_of(text), said=bill["_sha256"] or bill["_said"], replaces=bill["_replaces"],
        whole=whole_of(text, one.amount) if one.amount else 0.0, season=season_of(text), unread=unread, usual=surely and not bill["via"], passed=surely and bool(bill["via"]), not_again=short,
    )


_A_NUMBER = when_used(r"(?<![\w$\u20ac\u00a3.,-])[^\W_][\w/-]{2,29}(?![\w-])")


def _named_in_held(store: Store) -> frozenset[str]:
    """The numbers that mail held as possible payment fraud names, one deleted in Outlook since included."""
    found = {number for email in store.list_emails(held=True, limit=-1, brief=True) for number in (email.extracted.primary_invoice, *email.extracted.invoice_numbers) if number}
    for row in store.held_mail():
        found |= {word for word in _A_NUMBER.findall(f"{row['subject'] or ''}\n{row['body_text'] or ''}"[:MOST_TEXT]) if any(sign.isdigit() for sign in word)}
    return frozenset(key for number in found if (key := invoice_key(number)))


def charged(store: Store, settings: Settings, key: str, of: str = "") -> list[Charge]:
    """What one vendor (vendors.py) billed, done or not, of its latest ``MOST_READ`` emails, and of as many before the email
    ``of`` when that is an older one: what you marked "Not a bill" left out."""
    return _of_vendors(store, settings.model_copy(), {key: {of}}, store.bills_word())[key]  # all in one time zone (``bills._kept``)


_READING = threading.Lock()  # one vendor at a time: a page asked for meanwhile takes what was read, and reads the next


def _of_vendors(store: Store, settings: Settings, wanted: dict[str, Collection[str]], word: tuple[str, str], *, until: float | None = None, beside: bool = False) -> dict[str, list[Charge]]:
    """``charged`` of several vendors, each with the emails asked about. Kept under the database's words
    (``Store.bills_word``), and which company is yours, for as long as they stay. ``until``: those not read by then are left out.
    ``beside``: nobody waits for these, so a page asked for meanwhile goes before the next vendor (pages_first.py)."""
    known, ours = vendor_page.index(store, settings), company.ours(store, settings)
    near = doubted = None
    found: dict[str, list[Charge]] = {}
    for key, ids in wanted.items():
        bring = [head.id for head in known.of_key.get(key, ()) if head.brings]
        starts = [0, *sorted({at for at, email_id in enumerate(bring) if at >= MOST_READ - MOST and email_id in ids})]
        place = (str(store.path), str(settings.tz), settings.mailbox, frozenset(ours), word[1], key, tuple(bring[at] for at in starts[1:]))
        kept = _VENDORS.get(place) if word[1] else None
        if kept is None:
            if beside:
                pages_first.give_way()
            if not _READING.acquire(timeout=-1 if until is None else max(0.0, until - time.monotonic())):
                continue
            try:
                kept = _VENDORS.get(place) if word[1] else None
                if kept is None:
                    if until is not None and time.monotonic() >= until:
                        continue
                    if near is None:
                        near, doubted = bills.held_near(store), _named_in_held(store)
                    emails = store.get_emails(list(dict.fromkeys(one for at in starts for one in bring[at : at + MOST_READ])))
                    kept = [
                        replace(one, doubted=True) if one.number and invoice_key(one.number) in doubted else one
                        for email in emails.values() for whose, one in _of_email(store, settings, email, near, ours, known.sent) if whose == key
                    ]
                    if word[1] and not any(one.not_again for one in kept):
                        _VENDORS.put(place, kept)
            finally:
                _READING.release()
        found[key] = kept
    marks = store.bill_marks([one.id for some in found.values() for one in some])
    off = {(email_id, bill) for email_id, marked in marks.items() for bill, mark in marked.items() if mark["mark"] == "not_bill"}
    # Not among what is kept: how far the reading of Outlook is changes neither the mail nor its word.
    waits = bills.said_unchecked(store, {one.id for some in found.values() for one in some})
    return {key: [replace(one, unchecked=True) if one.id in waits else one for one in some if not {one.ref, (one.id, invoices.WHOLE_EMAIL)} & off] for key, some in found.items()}


def attach(store: Store, settings: Settings, rows: Collection[dict[str, Any]], today: date, *, wait: float | None = None, beside: bool = False) -> bool:
    """Give each bill of Bills to pay its ``unusual``: what is said of its amount, with the earlier bills; None when there
    is nothing to say, as of one held, done, not added up or long past due. ``wait``: for so many seconds at most, in the
    order of ``rows``. ``beside``: as in ``_of_vendors``. Whether every bill was compared."""
    done, word = store.done_ids(), store.bills_word()
    settings = settings.model_copy()  # a time zone chosen meanwhile is for the next page (``bills._kept``)
    ours, ask = company.ours(store, settings), []
    for bill in rows:
        bill["unusual"] = None
        if (bill["vendor_key"] and bill["amount"] and bill["counted"] and not (bill["locked"] or bill["mark"] or bill["via"] or bill["pay_app"])
                and bill["group"] != "old" and bill["id"] not in done):
            key = (str(store.path), word, str(settings.tz), settings.mailbox, ours, today, bill["id"], bill["key"], bill["amount"])
            kept = _NOTES.get(key, ask) if word[0] else ask  # ``ask`` itself: not known yet
            if kept is ask:
                ask.append((key, bill))
            else:
                bill["unusual"] = copy.deepcopy(kept)
    wanted: dict[str, set[str]] = {}
    for _key, bill in ask:
        wanted.setdefault(bill["vendor_key"], set()).add(bill["id"])
    until = time.monotonic() + wait if wait is not None and word[1] else None
    every = _of_vendors(store, settings, wanted, word, until=until, beside=beside) if ask else {}
    for key, bill in ask:
        theirs = every.get(bill["vendor_key"])
        if theirs is None:
            continue
        mine = next((one for one in theirs if one.ref == (bill["id"], bill["key"]) and one.amount == bill["amount"]), None)
        bill["unusual"] = said(mine, theirs, today) if mine else None
        if word[0]:
            _NOTES.put(key, copy.deepcopy(bill["unusual"]))
    return len(every) == len(wanted)


_AT_WORK: set[str] = set()  # the databases whose earlier bills are being read


def attach_in_time(store: Store, settings: Settings, rows: Collection[dict[str, Any]], today: date) -> bool:
    """``attach`` for the whole list, which isn't kept waiting: with very many earlier bills not read yet, just after
    CloseDesk was started, they are read on beside it. Whether every bill was compared: the page says so when not."""
    if attach(store, settings, rows, today, wait=PATIENCE):
        return True
    path = str(store.path)

    def read_on() -> None:
        try:
            ready(store, settings, today)
        finally:
            _AT_WORK.discard(path)

    if path not in _AT_WORK:
        _AT_WORK.add(path)
        threading.Thread(target=read_on, name="usual-bills", daemon=True).start()
    return False


def ready(store: Store, settings: Settings, today: date) -> None:
    """Read the earlier bills before they are asked for (after mail came in, as CloseDesk starts), so that Bills to pay
    opens as quickly the first time. Failing at it is no matter."""
    try:
        attach(store, settings, [bill for group in bills.board(store, settings, today)["groups"] for bill in group["bills"]], today, beside=True)
    except Exception:
        log.warning("Couldn't compare the bills with the earlier ones yet", exc_info=True)


SHOWN = 6


def _say(count: int) -> str:
    return _COUNTS[count] if count < len(_COUNTS) else str(count)


def _others(bill: Charge, earlier: list[Charge], every: list[Charge]) -> bool:
    """Whether the vendor sent bills among these that weren't compared: another customer's or account's, one that a
    colleague passed on, one whose sum couldn't be read. The reader may count them. Not a copy of one that was."""
    return any(
        (one.whole and one not in earlier and (one.day, one.received_at) < (bill.day, bill.received_at) or not _alike(bill, one)) and earlier[-1].day <= one.day <= bill.day and not any(_again(one, other) or _again(other, one) for other in (*earlier, bill))
        for one in every if one.id != bill.id
    )


def _newer(bill: Charge, every: list[Charge]) -> bool:
    """Whether the vendor has billed since, so that those before this one aren't its last."""
    return any(_alike(bill, one) and one.id != bill.id and (one.day, one.received_at) > (bill.day, bill.received_at) and not _again(one, bill) for one in every)


def the_last(bill: Charge, earlier: list[Charge], every: list[Charge]) -> str:
    """The earlier bills as they are spoken of: "The last four", "The last four like it", "The four bills before it"."""
    like = " like it" if _others(bill, earlier, every) else ""
    return f"The {_say(len(earlier))} bills{like} before it" if _newer(bill, every) else f"The last {_say(len(earlier))}{like}"


def said(bill: Charge, every: list[Charge], today: date) -> dict[str, Any] | None:
    """What is said of a bill: ``line`` in full, ``before`` for a place where its amount stands already, and the
    earlier bills themselves."""
    earlier = compared(bill, every)
    if not earlier:
        return None
    amounts = [one.amount for one in earlier]
    low, high = (fmt_money(amount, symbol=symbol_for(bill.currency)) for amount in (min(amounts), max(amounts)))
    since = [one for one in before(bill, every) if one.day >= earlier[-1].day]
    left_out = [one for one in since if one not in earlier]
    like = " like it" if _others(bill, since, every) else ""
    if left_out:
        among = f"the {_say(len(since))} bills{like} before it" if _newer(bill, every) else f"the last {_say(len(since))}{like}"
        many = f"{_say(len(earlier)).capitalize()} of {among}"
        rest, many_before = f"; the other was {left_out[0].amount_label}", f"Of the {len(since)} bills{like} before it, {len(earlier)}"
    else:
        many, rest, many_before = the_last(bill, earlier, every), "", f"The {len(earlier)} bills{like} before it"
    return {
        "line": f"{bill.amount_label}. {many} were {f'all {low}' if low == high and not left_out else low if low == high else f'between {low} and {high}'}{rest}.",
        "before": f"{many_before} were {f'all {low}' if low == high and not left_out else low if low == high else f'{low} to {high}'}{rest}",
        "above": bill.amount > max(amounts),
        "compared": [one.id for one in since],  # every one of them, also those the page doesn't list
        "earlier": [_drawn(one, today) for one in since[:SHOWN]],
        "more": max(0, len(since) - SHOWN),
    }


def _drawn(one: Charge, today: date) -> dict[str, Any]:
    day = f"{one.day:%b} {one.day.day}" + ("" if one.day.year == today.year else f", {one.day.year}")
    return {"id": one.id, "day": one.day.isoformat(), "day_label": day, "number": one.number, "amount": one.amount, "amount_label": one.amount_label}


def picture(store: Store, settings: Settings, key: str, today: date) -> dict[str, Any] | None:
    """What a vendor billed over time, for its page: the bills, the first first, of the currency of the latest. None when there
    are fewer than three to see. One that held mail names isn't drawn as if it were theirs for certain, nor one a colleague
    passed on, or one not checked for payment fraud yet: the line says so."""
    all_of = [one for one in charged(store, settings, key) if one.day <= today]
    every = _bills_only(one for one in all_of if one.usual and not (one.doubted or one.unchecked))
    every.sort(key=lambda one: (one.day, one.received_at, one.key), reverse=True)
    once: list[Charge] = []
    for one in every:
        if one.currency == every[0].currency and not any(_again(later, one) for later in once):
            once.append(one)
    if len(once) < 3:
        return None
    shown = once[:MOST_DRAWN][::-1]
    points = [{**_drawn(one, today), "unusual": bool(compared(one, every))} for one in shown]
    top = max(one.amount for one in shown)
    low = min(one.amount for one in shown)
    apart: list[Charge] = []
    for one in all_of:
        if (one.passed or one.unread or one.usual and (one.doubted or one.unchecked)) and one.day >= shown[0].day and not any(_again(one, other) or _again(other, one) for other in (*once, *apart)):
            apart.append(one)
    why = " or ".join(part for part, some in (("held mail names it" if len(apart) == 1 else "held mail names them", any(one.doubted for one in apart)),
                                              ("it isn't checked for payment fraud against all your mail" if len(apart) == 1 else "they aren't checked for payment fraud against all your mail", any(one.unchecked and not one.doubted for one in apart)),
                                              ("its sum couldn't be read" if len(apart) == 1 else "their sum couldn't be read", any(one.unread and not (one.doubted or one.unchecked) for one in apart)),
                                              ("a colleague passed it on" if len(apart) == 1 else "a colleague passed them on", any(one.passed and not (one.doubted or one.unchecked) for one in apart))) if some)
    left = f" {_say(len(apart)).capitalize()} more {'is' if len(apart) == 1 else 'are'} not drawn: {why}." if apart else ""
    money = lambda amount: fmt_money(amount, symbol=symbol_for(shown[0].currency))  # noqa: E731
    span = f"all {money(top)}" if low == top else f"from {money(low)} to {money(top)}"
    return {
        "line": f"{'Their last ' + str(len(shown)) if len(once) > len(shown) else str(len(shown))} bills, {points[0]['day_label']} to {points[-1]['day_label']}: {span}.{left}",
        "top": top, "top_label": money(top), "points": points,
        "other_currency": len({one.currency for one in every}) > 1,
    }
