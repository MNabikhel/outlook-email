"""What people at the user's own company wrote about paying a bill, and the holds and OKs the user set (Bills to pay).

``pay_sentences.read`` finds in one email the words that say to pay, to hold, or that a hold is over. ``attach`` ties what
was read to the bills of the page and works out what stands for each: who wrote what, and when. CloseDesk itself never
says that a bill is approved.

A wrong "OK to pay" is worse than none, so an OK counts only when all of this is so, and is otherwise shown as "wrote
about this" with the words:
- it is from the user's own company (``home``), not from mail held or doubted as payment fraud, nor in the conversation
  of such mail, and no Reply-To points elsewhere;
- the sender typed it as their own: not quoted, not passed on from someone else, not signed by another;
- the sentence says nothing besides the OK, the invoice, a job or code, names and thanks, and no word of doubt stands
  anywhere in the email;
- it is clear which bill is meant: no other vendor, number or pay app is named, it came after that bill, and an amount in
  it is the bill's.
A hold needs less: missing one costs more than showing one too many, and its words are there to read. One that names no
bill of the page is asked about ("Which bill is this about?"), never guessed. What only may be a stop holds nothing, but
an OK from before it doesn't stand any more.

A hold stands until the person who wrote it says OK, anyone at the company writes that it is lifted, or the user lifts
it or notes an OK. It is also on every copy of the bill and on a revised one, and says of which it was said.
"""

from __future__ import annotations

import re
from copy import copy
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from functools import cached_property, lru_cache
from collections.abc import Callable, Collection, Iterable
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote

from controller_inbox import company, fraud, invoices, links, trouble
from controller_inbox.clock import aware_utc
from controller_inbox.classify import normalize_text
from controller_inbox.config import Settings
from controller_inbox.extract import extract_fields
from controller_inbox.invoices import WHOLE_EMAIL
from controller_inbox.models import DocumentType
from controller_inbox.money import fmt_money, symbol_for
from controller_inbox.patterns import plain_letters, when_used
from controller_inbox.pay_sentences import HOLD, MOST_FOR_OK, MOST_TEXT, PLAIN, Said, all_paid, clauses, plainly_paid, read, sentences, typed, without_footers
from controller_inbox.store import Store

MOST_DAYS = 120  # older mail says nothing about a bill still to pay
MOST_NOTES = 1500  # emails from the company looked at, the newest
ASK_DAYS = 45  # a hold that names no bill here is asked about this long
STATES = ("hold", "ok", "lifted", "not", "undo")
FOOT = "Read from emails sent by your own company. CloseDesk doesn't approve or pay anything."
NOTHING = "No one has written about paying this bill in the mail CloseDesk has read."


_I = re.I
_AUTOMATIC = when_used(r"\s*(?:automatic\s+reply|auto[- ]?reply|out\s+of\s+(?:the\s+)?office)\b", _I)


# --- Whose mail counts -------------------------------------------------------------------------------------------


def home(store: Store, settings: Settings) -> str:
    """The user's own company, as a mail domain (company.py); "" when it can't be told."""
    return company.home(store, settings)


@dataclass
class Note:
    """An email from the user's own company, and what it says about paying."""

    id: str
    who: str
    sender: str
    at: datetime
    stored: datetime
    day: date
    subject: str
    own: str
    said: tuple[Said, ...]
    # Not one to take an OK from: it passes on or answers mail held as possible payment fraud.
    doubted: bool = False
    talk: set[str] = field(default_factory=set)  # the emails with a bill in its conversation
    unread: bool = False  # its words couldn't be gone through: it is said on the page, and nothing is taken from it

    @cached_property
    def text(self) -> str:
        """What its sender wrote: its own words, and its subject."""
        return f"{self.subject}\n{self.own}"

    @cached_property
    def _signs(self) -> re.Pattern[str] | None:
        """Its writer's own name as they sign with it: "Mike", "Mike Reyes", the address. Not "Mike's"."""
        names = {word for word in re.findall(r"[a-z]{3,}", f"{self.who} {self.sender.partition('@')[0]}".lower())}
        names |= {short for short, whole in _SHORT_FOR.items() if whole in names} | {_SHORT_FOR[name] for name in names if name in _SHORT_FOR}
        if not names:
            return None
        one = f"(?i:{'|'.join(sorted(names))})"
        return re.compile(rf"(?i:{re.escape(self.sender)})|(?<![\w@.])(?<!\w-){one}(?:[ ]+(?:[A-Z]\.?[ ]+)?{one}){{0,3}}(?![\w@]|-\w|['\u2019][sS])")

    def unsigned(self, text: str, bills: Iterable[dict[str, Any]]) -> str:
        """The text without its writer's own name, which names no vendor: Mike, about India Tile, isn't Mike's Masonry.
        It stays before the next word of a vendor's name ("Reyes Supply"), not before anything else ("Mike Reyes PM")."""
        def left(match: re.Match[str]) -> str:
            last = re.findall(r"\w+", match.group(0))[-1]
            after = _NEXT_WORD.match(text, match.end())
            if after is None or not (after[1].lower() in _COMPANY_ENDS or any({last.lower(), after[1].lower()} <= _name_words(bill["vendor"]) for bill in bills)):
                return " "
            return f" {last}"

        return self._signs.sub(left, text) if self._signs else text


_NEXT_WORD = when_used(r"[ ]+(?:(?:&|and)[ ]+)?(\w+)", re.I)
_COMPANY_ENDS = {"inc", "llc", "ltd", "co", "corp", "company", "sons", "bros"}


@lru_cache(maxsize=4000)
def _name_words(vendor: str) -> frozenset[str]:
    return frozenset(re.findall(r"\w+", vendor.lower()))


def _counts(row: Any, own: Collection[str]) -> bool:
    """Whether an email from one of the company's own domains is to be taken at its word: not one the fraud check doubts, nor one
    whose answers go elsewhere."""
    if {"fraud_risk", "fraud_confirmed", "reported_sender", "payment_caution", "bank_change_caution"} & set(row["flags"]):
        return False
    return not row["reply_to"] or fraud.domain_of(row["reply_to"]) in own


def notes(store: Store, settings: Settings, today: date, *, near: Any = None, ours: Collection[str] | None = None, shared: dict[str, Any] | None = None) -> list[Note]:
    """The latest emails from the user's own company that wrote something of their own, the oldest first. ``shared``: kept for
    as long as the mail stays as it is (``bills.of_the_mail``). Each caller fills in the conversations of its own copies."""
    shared = {} if shared is None else shared
    if (kept := shared.get("notes")) is None:
        kept = shared["notes"] = _read_notes(store, settings, today, near, ours)
    found = [copy(note) for note in kept]
    for note in found:
        note.talk = set()
    return found


def _read_notes(store: Store, settings: Settings, today: date, near: Any, ours: Collection[str] | None) -> list[Note]:
    from controller_inbox.actions import received_day

    domains = company.ours(store, settings) if ours is None else ours
    if not domains:
        return []
    near = near if near is not None else fraud.held_neighbours(store)
    found = []
    since = (today - timedelta(days=MOST_DAYS)).isoformat()
    for row in (row for domain in sorted(domains) for row in store.mail_from_domain(domain, since, MOST_NOTES)):
        if not _counts(row, domains) or _AUTOMATIC.match(row["subject"]):
            continue
        unread = False
        try:
            own, said = _own(row["body_text"]), read(row["subject"], row["body_text"])
        except Exception as exc:
            trouble.in_one_email(row["id"], exc)
            own, said, unread = "", (), True
        if not own and not said and not unread:
            continue
        found.append(Note(
            id=row["id"], who=row["sender_name"] or row["sender_email"], sender=row["sender_email"].lower(), at=_stamp(row["received_at"]),
            stored=_stamp(row["created_at"]), day=received_day(row["received_at"], settings.tz, fallback=today), subject=row["subject"], own=own, said=said,
            doubted=row["id"] in near.ids or bool({"carries_held_mail", "quotes_held_mail"} & set(row["flags"])), unread=unread,
        ))
    for note in found:
        try:
            _ = note.text, note._signs  # made once, for every copy
        except Exception as exc:
            trouble.in_one_email(note.id, exc)
            note.own, note.said, note.unread = "", (), True
    return sorted(found, key=lambda note: note.at)


@lru_cache(maxsize=2000)
def _own(body: str) -> str:
    """What the sender typed, without the footers."""
    return without_footers(typed(body)[:MOST_TEXT])


def _stamp(text: str) -> datetime:
    from controller_inbox.clock import parse_stamp

    return parse_stamp(text) or aware_utc(datetime(1970, 1, 1))


# --- Which bill --------------------------------------------------------------------------------------------------

_LABELLED = when_used(
    r"\b(?:job|project|check|cheque|ck|phase|acct|account|p\.?o\.?|cod(?:e|ed|ing)(?:\s+(?:it|this))?(?:\s+(?:to|as|against))?)\s{0,3}(?:#|no\.?|number)?\s{0,3}[\w-]{0,20}\d[\w-]{0,20}(?:\s\d{2,3}-\d{2,6})?"
    r"|(?<![\w-])\d{3,6}\s(?:job|account)\b",
    _I,
)
_WRITTEN_CHECK = when_used(r"\bvoid\b|\b(?:check|cheque|ck)\s{0,3}(?:#|no\.?|number)?\s{0,3}\d{3,}", _I)
_MONEY = when_used(r"(?:US\$|CA\$|[$\u20ac\u00a3])\s?\d[\d,]*(?:\.\d+)?|(?<![\w-])\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![\w.-])\d+\.\d{2}(?![\w.-])")
_DAY = when_used(
    r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]{0,6}\.?\s\d{1,2}(?:st|nd|rd|th)?(?:,?\s\d{4})?\b|(?<![\w/-])\d{1,2}/\d{1,2}(?:/\d{2,4})?(?![\w/-])|\b\d{1,2}(?:st|nd|rd|th)\b", _I
)
_COST_CODE = when_used(r"(?<![\w-])(?:\d{3,5}\s)?\d{2,3}-\d{2,6}(?![\w-])")
_TOKEN = when_used(r"(?<![\w-])[\w-]{0,30}\d[\w-]{0,30}")
_LETTERED = when_used(r"[A-Za-z]{1,8}-?[\w-]*\d{3}[\w-]*")  # "HM-3318": an invoice's number, also with no word for it beside it
_EVERY = when_used(r"\b(?:both|all|these|those|them|invoices|bills|everything)\b", _I)
_ABOUT_PAYING = when_used(r"\b(?:invoices?|inv|bills?|checks?|payments?|pay(?:ing)?|pay\s+app|release)\b", _I)
# Words of many vendors' names, which name none.
_ANY_VENDOR = frozenset(
    "the inc llc ltd company corp corporation supply supplies services service group and accounts account receivable billing invoices invoice payable vendor read file dropped from office national general "
    "international american city county state north south east west first products systems solutions materials construction builders contractors payment payments check checks bill bills hold credit".split()
)
_NUMBER_WORDS = {word: n for n, word in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}
# "pay app 4", "application no. 4", "Pay Apps 3 and 4", "draw #4", "4th pay app".
_APP = when_used(
    r"\b(?:pay(?:ment)?\s?(?:app(?:lication)?s?|req(?:uest|uisition)?s?|est(?:imate)?s?)|app(?:lication)?s?(?:\s+for\s+payment)?|draws?(?:\s+request)?|requisition|(?-i:PA))\b\.?\s{0,3}(?:(?:no|num|number)\b\.?\s{0,3})?#?\s{0,3}"
    r"(\d{1,3}(?:\s{0,3}(?:,|&|and)\s{0,3}#?\d{1,3}(?![\w%-]|[.,/]\d)){0,9}|" + "|".join(_NUMBER_WORDS) + r")(?![\w%-]|[.,/]\d)"
    r"|(?<![\w-])(\d{1,3})(?:st|nd|rd|th)\s+(?:pay\s?app(?:lication)?|application|draw)\b",
    _I,
)
_HASH = when_used(r"(?<![\w#])#\s?(\d{1,3})(?![\w-]|[.,/]\d)")
# What a stop waits for is about something else: "until we have the waiver for pay app 3".
_REASON = when_used(r"\b(?:until|till|because|since|pending|once|unless|before|as\s+(?:we|they|the)|for\s+(?:lack|the\s+waiver))\b", _I)
# What is always so is not what to do now: "we usually hold all Cobalt payments".
_AS_A_RULE = when_used(r"\b(?:usually|normally|typically|generally)\b", _I)
# A part of the one bill is paid: "pay $40,000 only and hold the rest". Not "the rest of the invoices".
_PART_PAID = when_used(
    r"\bpay(?:ing)?\b[^.!?]{0,80}?(?:\$\s?\d|\b(?:part|half|portion)\s+of\b)[^!?]{0,80}?\bhold(?:ing)?\s+(?:off\s+on\s+)?(?:the\s+)?(?:rest|remainder|balance|remaining)\b"
    r"(?=\s*(?:of\s+(?:it|that|this)\b|$|[.!;]|until|till|because|since|pending|for\s+now))", _I
)
_REST = when_used(r"\b(?:the\s+)?(?:others?|rest|remaining|everything\s+else)\b", _I)


@lru_cache(maxsize=8000)
def _apps_in(text: str) -> frozenset[int]:
    """The pay apps a text names, by number."""
    found = set()
    for match in _APP.finditer(text):
        said = plain_letters(match.group(1) or match.group(2))
        found |= {_NUMBER_WORDS[said]} if said in _NUMBER_WORDS else {int(n) for n in re.findall(r"\d+", said)}
    return frozenset(found)


# "invoice PO-4007", "inv no. PO-4007": a vendor whose own invoice numbers start "PO". "the invoice for PO-4007" is not.
_CALLED_INVOICE = when_used(r"\b(?:invoice|inv|bill)\b\.?\s{0,3}(?:(?:no\.?|number)\s{0,3})?#?\s{0,3}$", _I)
_PO_AS_ONE_WORD = when_used(r"po-?\d[\w-]*", _I)


def _unlabelled(text: str) -> str:
    """The text without the numbers that are no invoice's: jobs, POs, codes, amounts and days."""
    def no_invoices(match: re.Match[str]) -> str:
        own = _PO_AS_ONE_WORD.fullmatch(match.group(0)) and _CALLED_INVOICE.search(match.string, max(0, match.start() - 24), match.start())
        return match.group(0) if own else " "

    text = _MONEY.sub(" ", text)
    text = _LABELLED.sub(no_invoices, text)
    for pattern in (_DAY, _APP):
        text = pattern.sub(" ", text)
    return text


@lru_cache(maxsize=4000)
def _numbers_of(text: str) -> tuple[str, frozenset[str], frozenset[str]]:
    """The text ``_unlabelled``, the numbers written in it, and those of four digits or more that stand alone."""
    left = _unlabelled(text)
    return left, frozenset(links._numbers_written(left)), frozenset(digits.lstrip("0") for digits in re.findall(r"(?<![\w-])\d{4,}(?![\w-])", left))


@lru_cache(maxsize=8000)
def _digits_of(key: str) -> str:
    """The digits a number with letters may be called by: "20418" for TCC-20418; "" for one too short, or without letters."""
    tail = None if key.isdigit() else re.search(r"\d{4,}$", key)
    return tail.group(0).lstrip("0") if tail else ""


def _names(key: str, written: frozenset[str], digits: frozenset[str]) -> str:
    """How a text (``_numbers_of``) names an invoice number: "whole", "part" for its digits alone ("20418" for
    TCC-20418), or ""."""
    if key in written:
        return "whole"
    return "part" if (tail := _digits_of(key)) and tail in digits else ""


def _vendor_words(bill: dict[str, Any], least: int = 4) -> frozenset[str]:
    """The words that name a bill's vendor. Not those of a colleague who passed it on."""
    names = "" if bill["vendor"].startswith("Vendor not read") else bill["vendor"]
    return _words_in_names(names if bill["via"] else f"{names} {bill['sender']}", bill["vendor_email"], least)


@lru_cache(maxsize=4000)
def _words_in_names(names: str, address: str, least: int) -> frozenset[str]:
    words = {word for word in re.findall(rf"[a-z0-9]{{{least},}}", names.lower()) if word not in _ANY_VENDOR and not word.isdigit()}
    words |= {word.lower() for word in re.findall(r"\b[A-Z]{3}\b", names) if word.lower() not in _ANY_VENDOR}
    domain = fraud.domain_of(address)
    if domain and domain not in fraud.FREEMAIL and len(label := domain.split(".")[0]) > 3:
        words.add(label)
    return frozenset(words)


class _Pool(list):
    """The bills that what was written may be about, with whose name each word is: worked out once, as every sentence
    of every note is looked at."""

    @cached_property
    def of_email(self) -> dict[str, list[int]]:
        """Where in the pool each email's bills are."""
        found: dict[str, list[int]] = {}
        for at, bill in enumerate(self):
            found.setdefault(bill["id"], []).append(at)
        return found

    def of_emails(self, ids: Collection[str]) -> list[dict[str, Any]]:
        """The bills of these emails, in the order of the pool."""
        return [self[at] for at in sorted(at for one in ids for at in self.of_email.get(one, ()))]

    def in_talk(self, note: Note) -> list[dict[str, Any]]:
        """The bills the note is in the conversation of, or brings itself (``_in_talk``)."""
        return self.of_emails({note.id, *note.talk})

    @cached_property
    def named_by(self) -> dict[str, set[str]]:
        """The vendors (in lower case) that each word names."""
        found: dict[str, set[str]] = {}
        for bill in self:
            for word in _vendor_words(bill):
                found.setdefault(word, set()).add(bill["vendor"].casefold())
        return found

    @cached_property
    def numbered(self) -> dict[str, list[int]]:
        """Where in the pool the bills are that a number, whole or by its digits alone, may name."""
        found: dict[str, list[int]] = {}
        for at, bill in enumerate(self):
            for number in {bill["_number"], _digits_of(bill["_number"])} - {""}:
                found.setdefault(number, []).append(at)
        return found

    def with_number(self, written: Collection[str]) -> list[dict[str, Any]]:
        """The bills that one of these numbers may name, in the order of the pool."""
        return [self[at] for at in sorted({at for number in written for at in self.numbered.get(number, ())})]


@lru_cache(maxsize=8000)
def _words_in(text: str) -> frozenset[str]:
    return frozenset(re.findall(r"[a-z0-9]{3,}", text.lower()))


def _vendor_named(bill: dict[str, Any], text: str) -> bool:
    return bool(_vendor_words(bill) & _words_in(text))


def _vendors_in(text: str, pool: _Pool) -> set[str]:
    """The vendors of ``pool`` a text names (their names, in lower case). A word that several have ("concrete") names one
    of them only when no other word tells which."""
    named = [pool.named_by[word] for word in _words_in(text) if word in pool.named_by]
    return set().union(*(vendors for vendors in named if len(vendors) == 1)) or set().union(*named)


def _from_them(bills: list[dict[str, Any]], vendors: set[str]) -> list[dict[str, Any]]:
    return [bill for bill in bills if not vendors or bill["vendor"].casefold() in vendors]


@lru_cache(maxsize=2000)
def _fields(text: str, today: date):
    return extract_fields(text[:MOST_FOR_OK], as_of=today)


def _in_talk(note: Note, bill: dict[str, Any]) -> bool:
    """Whether the note is in the bill's conversation, or brings the bill itself."""
    return bill["id"] == note.id or bill["id"] in note.talk


def _same(bill: dict[str, Any]) -> tuple[str, str]:
    """Which bill it is: another copy of one is that one."""
    return bill["_copy_of"] or (bill["id"], bill["key"])


def _several(found: list[dict[str, Any]]) -> bool:
    return len({_same(bill) for bill in found}) > 1


def _with_its_letters(bill: dict[str, Any], text: str, pool: list[dict[str, Any]]) -> bool:
    """Whether a text writes a number just as the invoice prints it, letters and all ("NO-1604", not "no. 1604"), and no
    other vendor here has one like it."""
    number = bill["invoice"].strip()
    return bool(re.match(r"[A-Za-z]+-?\d", number) and re.search(rf"(?<![\w-]){re.escape(number)}(?![\w-])", text, _I)) and not any(
        other["_number"] == bill["_number"] and other["vendor"].casefold() != bill["vendor"].casefold() for other in pool)


def _named_in(text: str, note: Note, pool: _Pool, today: date) -> list[dict[str, Any]]:
    """The bills whose number, or pay app, ``text`` names. A number of digits alone could be anyone's: it is this bill's
    when it is written as an invoice's or with the letters it has, or the note is in the bill's conversation or names its vendor or amount. With a
    vendor's name beside it, it is that vendor's only."""
    left, written, digits_alone = _numbers_of(text)
    apps = _apps_in(text)
    if not written and not digits_alone and not apps:
        return []
    numbered = pool.with_number(written | digits_alone)
    if not numbered and not apps:
        return []
    vendors = _vendors_in(note.unsigned(text, pool), pool)
    by_number: dict[str, list[dict[str, Any]]] = {}
    for bill in numbered:
        key = bill["_number"]
        if not key or not (how := _names(key, written, digits_alone)):
            continue
        if how == "part" or links.one_senders(bill["invoice"]):
            if vendors and bill["vendor"].casefold() not in vendors:
                continue
            borne_out = _in_talk(note, bill) or (how == "whole" and _with_its_letters(bill, text, pool)) or _vendor_named(bill, note.unsigned(note.text, pool)) or (bill["amount"] is not None and bill["amount"] in _fields(note.text, today).amounts)
            digits = re.sub(r"\D", "", key)
            if not borne_out and not (how == "whole" and re.search(rf"\b(?:invoices?|inv|bill)\b\W{{0,3}}(?:no\.?|number)?\W{{0,3}}0*{digits}(?![\w-])", left, _I)):
                continue
        by_number.setdefault(key, []).append(bill)
    for bill in pool if apps else ():
        if bill["_app"] in apps and not any(bill is one for same in by_number.values() for one in same):
            by_vendor = _from_them([bill], vendors or _vendors_in(note.unsigned(note.text, pool), pool))
            if by_vendor and (vendors or _in_talk(note, bill) or _vendor_named(bill, note.unsigned(note.text, pool))):
                by_number.setdefault(f"app {bill['_app']}", []).append(bill)
    found = []
    for same in by_number.values():
        if _several(same):  # one number of two vendors, or of two amounts: the one it is about, when the note tells
            same = (vendors and _from_them(same, vendors)) or [bill for bill in same if _in_talk(note, bill)] or [bill for bill in same if _vendor_named(bill, note.unsigned(note.text, pool))] or same
        found += same
    return found


def _numbers_beside(words: str, known: list[dict[str, Any]]) -> list[str]:
    """The numbers in a sentence that are none of the bills it names, nor a job, a code, an amount or a day."""
    keys = {bill["_number"] for bill in known}
    left = _COST_CODE.sub(lambda code: code.group(0) if links.number_key(code.group(0)) in keys else " ", _unlabelled(words))
    return [token for token in _TOKEN.findall(left) if not any(key.endswith(links.number_key(token)) for key in keys if key)]


def _another_invoice(text: str, known: list[dict[str, Any]], today: date) -> set[str]:
    """The invoice numbers ``text`` names that are none of the bills ``known``."""
    keys = {bill["_number"] for bill in known}
    named = {links.number_key(number) for number in _fields(text, today).invoice_numbers}
    return {number for number in named if not any(key.endswith(number) or number.endswith(key) for key in keys if key)}


_TITLE_WORD = when_used(r"[A-Z][A-Za-z&'-]+")
# A word with a figure in it, looked for from its start only: a long run with no break took minutes.
_WITH_FIGURE = when_used(r"(?<!\S)\S*\d\S*")
_OPENS = when_used(r"\W*(?:(?:hi|hey|hello|yes|yep|thanks|thank\s+you)\b[\s,]*)?(?:[A-Z][\w.'-]*(?:\s+[A-Z][\w.'-]*)?\s*[,:\u2013\u2014-]+\s+)?", _I)
_CLOSES = when_used(r"(?:\b(?:thanks|thank\s+you|thx|regards|cheers)\W*|[,\u2013\u2014-]\s*)(?:[A-Z][\w.'-]*\s*){0,2}\W*$", _I)
_CODED = when_used(r"\b(?:cod(?:e|ed|ing)|job|project|phase|p\.?o\.?)\b.*$", _I | re.S)
_IS_FOR = when_used(r"\b(?:this|that|it)\s*(?:is|was|'s)\s+(?:for|about|on|regarding)\s+[^\n.]{1,80}", _I)
_PHONE = when_used(r"\(?\b\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}\b")
_SIGNED = when_used(r"[A-Z][a-z'-]+(?:\s+[A-Z]\.?)?(?:\s+[A-Z][A-Za-z'-]+){0,2}[,.]?")
_THANKS = when_used(r"\W*(?:thanks|thank\s+you|thx|many\s+thanks|regards|best(?:\s+regards)?|kind\s+regards|cheers|sincerely)\b[\s\w]{0,20}[,.!]*", _I)
_SHORT_FOR = {"mike": "michael", "bob": "robert", "bobby": "robert", "bill": "william", "billy": "william", "jim": "james", "jimmy": "james", "jack": "john", "chuck": "charles", "ted": "edward", "ned": "edward", "peggy": "margaret", "tony": "anthony",
              "betty": "elizabeth", "beth": "elizabeth", "liz": "elizabeth", "lisa": "elizabeth", "drew": "andrew", "hank": "henry", "sandy": "alexandra", "dick": "richard", "gene": "eugene", "alex": "alejandro", "pepe": "jose", "kate": "catherine"}


def _strangers(text: str, bill: dict[str, Any], note: Note) -> set[str]:
    """The names in a sentence about paying that aren't this bill's: another vendor's, perhaps, or a job's. A greeting,
    thanks, and what follows a code or a job say nothing of whose bill it is."""
    text = _CODED.sub(" ", _CLOSES.sub(" ", text[_OPENS.match(text).end():]))
    its = _vendor_words(bill, 2) | set(re.findall(r"[a-z]{2,}", f"{bill['subject']} {bill['invoice']} {bill['pay_app']} {note.who}".lower()))
    names = {word.lower().removesuffix("'s") for word in _TITLE_WORD.findall(_WITH_FIGURE.sub(" ", text))}
    return {name for name in names if name not in PLAIN and name not in its}


def _someone_elses(said: Said, note: Note) -> bool:
    """Whether the words of an OK may be another person's: the text before it greets the sender themselves, or the text
    after it is signed with another name."""
    own = note.own
    at = max(own.find(said.words), 0)
    names = set(re.findall(r"[a-z]{2,}", f"{note.who} {note.sender.rpartition('@')[0]}".lower()))
    first = next(iter(re.findall(r"[a-z]{2,}", note.who.lower())), "")
    if first and re.search(rf"^\W{{0,200}}(?:(?:hi|hey|hello|dear)\s+{re.escape(first)}\b|{re.escape(first)}\s*[,:\u2013\u2014-])", own[: at + len(said.words)], _I | re.M):
        return True
    lines = [line.strip() for line in own[at + len(said.words):].splitlines() if line.strip()]
    signed = [line for n, line in enumerate(lines) if _SIGNED.fullmatch(line) and not _THANKS.fullmatch(line) and (len(line.split()) > 1 or n == 0 or _THANKS.fullmatch(lines[n - 1]))
              and not all(word.lower().strip(",.") in PLAIN for word in line.split())]
    if not signed:
        return False
    name = set(re.findall(r"[a-z]{2,}", signed[0].lower()))
    if name & names or (len(name) == 1 and any(one[0] == other[0] or _SHORT_FOR.get(one) == other or _SHORT_FOR.get(other) == one for one in name for other in names)):
        return False
    return not any(set(re.findall(r"[a-z]{2,}", line.lower())) & names for line in signed)


def _beside_it(note: Note, said: Said, bills: list[dict[str, Any]]) -> bool:
    """Whether a short line next to an OK names something that isn't among ``bills``: "Approved. #3", "This is 90234."."""
    for sentence in sentences(note.own):
        if sentence in said.words or len(sentence.split()) > 6 or _PHONE.search(sentence):
            continue
        words = re.findall(r"[A-Za-z][A-Za-z']*", _WITH_FIGURE.sub(" ", sentence))
        if not all(word.lower() in PLAIN for word in words):
            continue
        hashes = {int(n) for n in _HASH.findall(sentence)}
        if hashes - {bill["_app"] for bill in bills} or [token for token in _numbers_beside(_HASH.sub(" ", sentence), bills) if len(re.sub(r"\D", "", token)) >= 3 and not re.fullmatch(r"20[2-4]\d", token)]:
            return True
    return False


def _to_pay(said: Said, note: Note, pool: list[dict[str, Any]], today: date, talked: dict[str, set[str]]) -> list[dict[str, Any]]:
    """The bills an OK is for: those it names, or the only one its email can be about. None when that isn't clear, when
    it came before the bill, or when a name, a pay app or a figure in the email isn't the bill's."""
    if note.doubted or _someone_elses(said, note):
        return []
    named = _named_in(said.clause, note, pool, today)
    if _numbers_beside(_HASH.sub(" ", said.words), _named_in(said.words, note, pool, today)):
        return []
    if not named:
        named = pool.in_talk(note)
        seen = {id(bill) for bill in named}
        named += [bill for bill in _named_in(note.text, note, pool, today) if id(bill) not in seen]
        if _several(named) or _EVERY.search(said.words) or _another_invoice(note.text, named, today) or any(_LETTERED.fullmatch(token) for token in _numbers_beside(note.own, named)):
            return []
        if talked.get(note.id, set()) - {bill["_number"] for bill in named if bill["_number"]}:
            return []  # its conversation has another invoice, dealt with already
        if _beside_it(note, said, named):
            return []
    figures = {bill["amount"] for bill in named}
    amounts = {*_fields(note.text, today).amounts, *(float(re.sub(r"[^\d.]", "", money).strip(".") or 0) for money in _MONEY.findall(note.text))}
    if amounts - figures:
        return []
    marks = {mark: currency for mark, currency in (("\u20ac", "EUR"), ("\u00a3", "GBP")) if mark in note.text}
    # What it says it is about: this sentence, the subject, and "This is for ...".
    about = " . ".join([said.words, *_IS_FOR.findall(note.own)])
    vendors = _vendors_in(note.unsigned(f"{about} . {note.subject}", pool), pool)
    apps = _apps_in(note.text) | {int(n) for n in _HASH.findall(about)}
    out = []
    for bill in named:
        same = [other for other in named if other["_number"] == bill["_number"] and other["_app"] == bill["_app"]]
        # The parts of one invoice (a deposit and a balance) are one invoice: the OK is for each, or the one whose sum it says.
        parts = len({other["id"] for other in same}) == 1 and all("#part" in other["key"] for other in same)
        if (_several([other for other in same if other.get("counted")] or same) and not parts) or (parts and len(same) > 1 and amounts & figures and bill["amount"] not in amounts):
            continue
        if bill["id"] != note.id and _stamp(bill["received_at"]) > note.at:
            continue
        if any(currency != bill["currency"] for currency in marks.values()):
            continue
        if (vendors and bill["vendor"].casefold() not in vendors) or apps - {other["_app"] for other in named}:
            continue
        if any(_strangers(normalize_text(part), bill, note) for part in (said.words, *_IS_FOR.findall(note.own))):
            continue
        out.append(bill)
    return out


def _ok_to_vendor(said: Said, note: Note, held: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """The held bills of the one vendor an OK names with no number, sum or anything narrower."""
    if not held or note.doubted or _someone_elses(said, note) or _MONEY.search(note.text) or _fields(note.text, today).amounts:
        return []
    vendors = {bill["vendor"].casefold() for bill in held if _vendor_named(bill, said.clause)}
    theirs = [bill for bill in held if bill["vendor"].casefold() in vendors and _stamp(bill["received_at"]) <= note.at]
    if len(vendors) != 1 or not theirs:
        return []
    plain = rf"\W*(?:(?:ok|okay|good)\s+(?:to|for)\s+pay(?:ment)?)\s+(?:(?:all|the)\s+)*{_their_name(theirs)}\s*(?:{_THEIR_PAPER}\s*)?(?:(?:now|today|again)\b)?(?:\W+(?:thanks|thank\s+you))?\W*"
    return theirs if re.fullmatch(plain, said.clause, _I) else []


# "Hold Bayou's check", "Hold Bayou invoice 1001", "Put Riverside on hold": whose bill it is, as it is named.
_WHOSE = when_used(r"\b(?i:hold(?:ing)?(?:\s+off)?(?:\s+on)?|put|pay(?:ing)?|release|releasing|payment\s+to|check\s+to|pull)\s+(?i:the\s+)?((?:[A-Z][\w&.-]*\s?){1,4})(?=(?:'s)?(?:\s|\W*$))")


def _on_hold(said: Said, note: Note, pool: list[dict[str, Any]], today: date) -> tuple[list[dict[str, Any]], bool]:
    """The bills a hold (its end, or a doubt) is for, and whether which one has to be asked: then those it may be for."""
    head = _REASON.split(said.clause, maxsplit=1)[0]
    around = pool.of_emails([note.id]) or pool.of_emails(note.talk)
    if _REST.search(head) and (others := _named_in(said.words, note, pool, today)):
        # "On app 4 pay $40,000 only and hold the rest": the rest of that bill's money, not the other bills.
        paid = [float(re.sub(r"[^\d.]", "", money).strip(".") or 0) for money in _MONEY.findall(said.words)]
        if len({bill["_kin"] for bill in others}) == 1 and _PART_PAID.search(said.words) and not any(
                bill["amount"] in paid for bill in pool if bill["vendor"].casefold() == others[0]["vendor"].casefold()) and all(bill["amount"] is not None for bill in others) and max(paid, default=0) < max(bill["amount"] for bill in others):
            return others, False
        left = {_same(bill) for bill in others}
        rest = [bill for bill in around if _same(bill) not in left]
        return rest, not rest
    named = _named_in(head, note, pool, today) or _named_in(said.clause, note, pool, today)
    vendors, apps = _vendors_in(note.unsigned(head, pool), pool), _apps_in(head)
    whose = {word.lower() for match in _WHOSE.findall(normalize_text(head)) for word in re.findall(r"[A-Za-z]{2,}", match)} - PLAIN - {"pay", "app", "payment", "do", "not", "friday", "monday"}

    def strange(bill: dict[str, Any]) -> bool:
        """Whether it names someone who isn't this bill's vendor."""
        its = _vendor_words(bill, 2) | set(re.findall(r"[a-z]{2,}", f"{bill['subject']} {bill['invoice']} {bill['pay_app']}".lower()))
        return bool(whose) and not whose & its

    if named:
        # "Hold Bayou 1001", when the only 1001 here is another vendor's.
        doubted = [bill for bill in named if links.one_senders(bill["invoice"]) and strange(bill)]
        return named, bool(doubted)
    if _unknown_number(said.clause, today):
        return [], True
    if len(vendors) == 1 and _all_of_theirs(head, theirs := _from_them(pool, vendors)):
        return theirs, False  # "Hold all Cobalt payments": every bill of theirs, with nothing to ask
    if said.kind == "lift" and len(vendors) == 1 and _lifts_theirs(said.clause, theirs := _from_them(pool, vendors)):
        return theirs, False  # "Harbor Rental is off hold"
    if vendors or whose:
        fits = [bill for bill in (_from_them(around, vendors) if vendors else around) if not strange(bill) or vendors]
        if apps:
            fits = [bill for bill in fits if bill["_app"] is None or bill["_app"] in apps]
        if fits:
            return fits, _several(fits)
        return _from_them(pool, vendors) if vendors else [], True
    if apps:  # "hold pay app 3", in the conversation of another
        fits = [bill for bill in around if bill["_app"] is None]
        return fits, not fits or _several(fits)
    if said.before and (named := _before(said, note, pool, today)):  # "7703 is wrong, don't pay it"
        return named, False
    if named := _named_in(note.text, note, pool, today):
        return named, _several(named)
    if around and not _another_invoice(note.text, around, today):
        return around, _several(around)
    return [], True


_THEIR_PAPER = r"(?:(?:payments?|checks?|invoices?|bills?|pay\s?apps?)\b)"


def _their_name(theirs: list[dict[str, Any]]) -> str:
    words = {word for bill in theirs for word in {*re.findall(r"\w+", bill["vendor"].lower()), *_vendor_words(bill)}} | _COMPANY_ENDS
    return rf"(?:(?:{'|'.join(map(re.escape, sorted(words, key=len, reverse=True)))})\b\.?(?:['\u2019]s)?[\s,&]*)+"


def _lifts_theirs(clause: str, theirs: list[dict[str, Any]]) -> bool:
    """Whether the words are only that the hold on a vendor is over: not "the Harbor account is off hold"."""
    if not theirs:
        return False
    name = rf"(?:(?:all|the)\s+)*{_their_name(theirs)}\s*(?:{_THEIR_PAPER}\s*)?"
    over = r"(?:lifted|released|removed|off|over|cleared)"
    return bool(re.fullmatch(
        rf"\W*(?:(?:the\s+)?holds?\s+on\s+{name}(?:(?:is|are|was|has\s+been|have\s+been)\s+)?(?:now\s+)?{over}"
        rf"|{name}(?:(?:is|are)\s+)?(?:now\s+)?(?:off|no\s+longer\s+on)\s+hold"
        rf"|(?:(?:please|pls)\s+)?(?:(?:lift|release|remove)\s+the\s+hold\s+on\s+{name}|take\s+{name}off\s+hold))"
        rf"(?:\s+(?:now|today|again))?(?:\W+(?:thanks|thank\s+you))?\W*", clause, _I))


def _all_of_theirs(head: str, theirs: list[dict[str, Any]]) -> bool:
    """Whether the words say all of one vendor's and nothing narrower: not "for all the June work", "on the Cobalt View job"."""
    if not theirs or _AS_A_RULE.search(head):
        return False
    name, what = _their_name(theirs), _THEIR_PAPER
    end = r"(?=\s*(?:$|[.!;:)\u2014-]|(?:please|pls|on\s+hold|for\s+now|right\s+now|today|now|this\s+week|for\s+the\s+(?:moment|time\s+being)|and)\b))"
    return bool(re.search(
        rf"\b(?:all|every|any)\s+(?:of\s+)?(?:(?:the|their|our)\s+)?{name}\s*(?:{what})?{end}"
        rf"|\b(?:all|everything|anything|any)\s+(?:{what}\s+)?(?:to|for|from)\s+{name}{end}"
        rf"|\b(?:pay|send)\s+{name}(?:anything|any\s+more)\b{end}", head, _I))


# --- One number, two vendors -------------------------------------------------------------------------------------

_SAID_NOT = when_used(r"\b(?:not|except|but|excluding)\b|n't\b", _I)
_TWO_VENDORS = "Two vendors use this number: check which"


def _one_vendor(bill: dict[str, Any], other: dict[str, Any]) -> bool:
    """Whether two bills with one number may be one vendor's: under one name, from one place, the same file, one of
    them a copy, or one whose vendor couldn't be read, which can't be told apart."""
    from controller_inbox.bills import _same_name_on, _same_source

    unread = any(one["vendor"].startswith("Vendor not read") for one in (bill, other))
    return unread or _same(bill) == _same(other) or _same_name_on(bill, other) or _same_source(bill, other)


def _name_said(vendor: str, other_names: list[str], words: str) -> bool:
    """Whether a text writes this vendor's whole name, without a "not" before it, and the name isn't just part of
    another's ("Granite" says nothing against "Granite Rentals")."""
    def name_words(name: str) -> list[str]:
        return [word for word in re.findall(r"[a-z0-9]+", name.lower()) if word not in _COMPANY_ENDS - {"sons", "bros"} and word != "the"]

    mine = name_words(vendor)
    if not mine or any(set(mine) <= set(name_words(name)) for name in other_names):
        return False
    found = re.search(r"(?<![a-z0-9])" + r"[^a-z0-9]+".join(mine) + r"(?![a-z0-9])", words.lower())
    return bool(found) and not _SAID_NOT.search(words[: found.start()])


def _which_vendor(about: list[dict[str, Any]], said: Said, note: Note, pool: _Pool) -> tuple[list[dict[str, Any]], set[tuple[str, str]], set[tuple[str, str]]]:
    """For a hold (or its end) on a number that two vendors use: the bills it is for, those of the other vendor that
    it must not reach, and those it is put on without being able to tell. It is one vendor's when the note is in the
    conversation of their invoice, or the part that says so writes their whole name and no other's."""
    head = normalize_text(_REASON.split(said.clause, maxsplit=1)[0])
    written = _numbers_of(note.text)[1]
    spared: set[tuple[str, str]] = set()
    unsure: set[tuple[str, str]] = set()
    for number in {bill["_number"] for bill in about if bill["_number"] in written and not links.one_senders(bill["invoice"])}:
        theirs: list[list[dict[str, Any]]] = []
        for bill in (one for one in pool if one["_number"] == number):
            joined = [group for group in theirs if any(_one_vendor(bill, other) for other in group)]
            theirs = [group for group in theirs if group not in joined] + [[bill, *(one for group in joined for one in group)]]
        if len(theirs) < 2:
            continue
        sure = [group for group in theirs if any(_in_talk(note, bill) for bill in group)]
        if len(sure) != 1:
            sure = [
                group for group in theirs
                if any(_name_said(bill["vendor"], [one["vendor"] for rest in theirs if rest is not group for one in rest], head) for bill in group)
            ]
        kept = [bill for bill in about if bill["_number"] != number]
        if len(sure) == 1:
            about = kept + sure[0]
            spared |= {(bill["id"], bill["key"]) for group in theirs if group is not sure[0] for bill in group}
        elif said.kind == "hold":
            every = [bill for group in theirs for bill in group]
            about = kept + every
            unsure |= {(bill["id"], bill["key"]) for bill in every}
    return about, spared, unsure


def _before(said: Said, note: Note, pool: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """The bills named last before a part of a sentence that names none."""
    for part in reversed(clauses(said.before)):
        if named := _named_in(part, note, pool, today):
            return named
    return []


def _by_sum(note: Note, pool: _Pool, today: date) -> list[dict[str, Any]]:
    """The bills an email names by their vendor and their exact amount, with no number: "Falcon's release of $23,780.00"."""
    vendors = _vendors_in(note.unsigned(note.text, pool), pool)
    amounts = set(_fields(note.text, today).amounts) if vendors else set()
    found = [bill for bill in _from_them(pool, vendors) if bill["amount"] in amounts and _stamp(bill["received_at"]) <= note.at] if amounts else []
    return [] if _several(found) else found  # two bills of that sum: which one can't be told


def _unknown_number(words: str, today: date) -> set[str]:
    """What reads as an invoice's number in a sentence that names no bill here."""
    long = {links.number_key(token) for token in _numbers_beside(words, []) if len(re.sub(r"\D", "", token)) >= 4 and not re.fullmatch(r"20[2-4]\d", token)}
    return long | _another_invoice(words, [], today)


# --- What stands -------------------------------------------------------------------------------------------------


def attach(store: Store, settings: Settings, bills: list[dict[str, Any]], today: date, *, dealt: list[dict[str, Any]] = (), gone: list[dict[str, Any]] = (), near: Any = None, shared: dict[str, Any] | None = None, ours: Collection[str] | None = None) -> dict[str, Any]:
    """Give each bill what was written about paying it and what stands: ``said`` (all of it, the oldest first),
    ``hold``, ``ok``, ``wrote`` (the latest that says neither) and ``credit``. ``bills`` are those to pay, ``dealt``
    the others an email can be about, ``gone`` those of emails marked done that are one of ``bills`` again (``_kin``):
    only a hold on them counts here. ``shared``: what the mail alone says, kept for the next page (``bills.of_the_mail``). What
    is left to ask, and whether the office's OKs are seen here at all."""
    if not (bills or dealt or gone):
        return {"asks": [], "any_ok": False}
    shared = {} if shared is None else shared
    found = notes(store, settings, today, near=near, ours=ours, shared=shared)
    every = [*bills, *dealt, *gone]

    def said(some: list[Note], plain: list[dict[str, Any]]) -> dict[str, Any]:
        """``_attached``, with ``plain`` taken for bills of which only the number is known."""
        stands = {id(bill): bill | {"vendor": "Vendor not read", **dict.fromkeys(_ITS_WORDS, "")} for bill in plain}
        given = _attached(store, settings, *([stands.get(id(bill), bill) for bill in these] for these in (bills, dealt, gone)), today, some, shared)
        for bill in plain:
            bill.update({name: stands[id(bill)][name] for name in _GIVEN})
        return given

    try:
        return said(found, [])
    except Exception:
        # One bill or one email can't be gone through, for whatever reason: which? It takes nothing from the others.
        # An email is unread when it fails also where only the number of each bill is known.
        for note in _that_fail(found, lambda some: said(some, every)):
            note.unread = True
        # What still fails is a bill, unless it is on many of them and only a few emails do it, while others that write
        # about paying go through: then it is those emails, on every bill they may be about. In doubt it is the bills, as
        # an email that is unread holds nothing, and one that names a bill by its number still does.
        odd = _that_fail(every, lambda some: said(found, [bill for bill in every if not any(bill is one for one in some)]), _MOST_ODD)
        if len(odd) > 3 or 1 < len(odd) == len(every):
            left = [note for note in found if not note.unread]
            theirs = {note.id for note in _that_fail(left, lambda some: said(some, []), 3)}
            if len(theirs) <= 3 and any(note.said and note.id not in theirs for note in left):
                odd = []
                for note in left:
                    note.unread = note.id in theirs
            elif len(odd) > _MOST_ODD:
                odd = every
    try:
        given = said(found, odd)
    except Exception:
        odd, given = every, said(found, every)
    for bill in odd:
        bill["_says"] = ". ".join(part for part in (bill["_says"], NOT_COMPARED) if part)
    return given


NOT_COMPARED = "CloseDesk couldn't compare it with what your colleagues wrote about paying: look whether one of them asks to hold it"
_MOST_ODD = 12  # with more bills than this that can't be compared, all are matched by their numbers: looking for each takes long
# What of a bill is words, to be compared with an email's; and what ``_attached`` gives it.
_ITS_WORDS = ("sender", "vendor_email", "via", "subject", "file", "pay_app")
_GIVEN = ("said", "hold", "ok", "wrote", "credit", "undo", "label", "_number", "_app")


def _that_fail(some: list[Any], work: Callable[[list[Any]], Any], most: int = 10**6) -> list[Any]:
    """Which of these bills or emails ``work`` fails on: half of them at a time, and only the half that fails is halved
    again. It stops looking when they are more than ``most``."""
    look, found = [some], []
    while look and len(found) <= most:
        half = look.pop()
        try:
            work(half)
        except Exception as exc:
            if len(half) > 1:
                look += [half[: len(half) // 2], half[len(half) // 2 :]]
            elif half:
                trouble.in_one_email(getattr(half[0], "id", "") or half[0]["id"], exc)
                found += half
    return found


def _attached(store: Store, settings: Settings, bills: list[dict[str, Any]], dealt: list[dict[str, Any]], gone: list[dict[str, Any]], today: date, found: list[Note], shared: dict[str, Any]) -> dict[str, Any]:
    """``attach``, with the emails that wrote about paying (``found``)."""
    pool = _Pool([*bills, *dealt, *gone])
    for bill in pool:
        bill["_number"] = links.number_key(bill["invoice"])
        # Which pay app it is: as it was read, or as its subject says.
        apps = _apps_in(bill["pay_app"]) or _apps_in(bill["subject"])
        bill["_app"] = next(iter(apps)) if len(apps) == 1 else None
        bill["label"] = " \u00b7 ".join(part for part in (bill["invoice"] or bill["file"] or bill["subject"], bill["vendor"], bill["amount_label"]) if part)
        bill.update(said=[], hold=None, ok=None, wrote=None, credit=None, undo=None)
    if not pool:
        return {"asks": [], "any_ok": False}
    marks = store.pay_marks()
    unread, found = [note for note in found if note.unread], [note for note in found if not note.unread]
    talked = _conversations(store, found, pool, shared.setdefault("talks", {}))
    events: dict[int, list[dict[str, Any]]] = {id(bill): [] for bill in pool}
    by_bill = {id(bill): bill for bill in pool}
    asks: list[tuple[Note, Said, list[dict[str, Any]]]] = []
    settled = {mark["note_id"] for mark in marks if mark["note_id"]}
    by_note = {note.id: note for note in found}
    any_ok = any(mark["state"] == "ok" for mark in marks)
    for note in found:
        any_ok = any_ok or any(said.kind == "ok" for said in note.said)
        kinds: dict[int, tuple[int, Said | None]] = {}  # the strongest thing it says of each bill
        spared: set[tuple[str, str]] = set()  # the other vendor's bills with a number it names (_which_vendor)
        unsure: set[tuple[str, str]] = set()

        def tell(bills: list[dict[str, Any]], said: Said | None, rank: int) -> None:
            for bill in bills:
                if rank > kinds.get(id(bill), (0, None))[0]:
                    kinds[id(bill)] = (rank, said)

        unplaced = None
        paid: list[tuple[list[dict[str, Any]], Said, bool]] = []  # the bills it says are paid, and whether it says no more
        for said in note.said:
            if said.kind == "ok":
                # "OK to pay Harbor Rental", from the one who holds their bills: an OK for each they hold.
                held_by_them = [bill for bill in pool if any(event["kind"] == "hold" and event["person"] == note.sender for event in events[id(bill)])]
                held_by_them = [bill for bill in held_by_them if not _held_by_number(bill, pool, events, by_note, marks, today)]
                tell(_to_pay(said, note, pool, today, talked) or _ok_to_vendor(said, note, held_by_them, today), said, _RANKS["ok"])
            elif said.kind in ("hold", "lift"):
                about, ask = _on_hold(said, note, pool, today)
                if said.kind == "lift" and _lifts_theirs(said.clause, about):
                    about = [bill for bill in about if not _held_by_number(bill, pool, events, by_note, marks, today)]
                if not ask:
                    about, not_these, either = _which_vendor(about, said, note, pool)
                    spared |= not_these
                    unsure |= either
                    tell(about, said, _RANKS[said.kind])
                elif said.kind == "hold":
                    unplaced = unplaced or (note, said, about)
                    # It may be this bill: no OK from before it stands.
                    tell([*about, *pool.in_talk(note)], said, _RANKS["doubt"])
            elif said.doubt:
                tell(_on_hold(said, note, pool, today)[0] or pool.in_talk(note), said, _RANKS["doubt"])
            elif said.paid:
                about = _on_hold(said, note, pool, today)[0] or pool.in_talk(note)
                # "TCC-20418 has been paid, TCC-20419 is approved": the part that names this bill is all that is about it.
                named = _named_in(said.clause, note, pool, today)
                part = said.clause if named else said.words
                if (named and all_paid(part)) or (not _another_invoice(part, about, today) and not any(_LETTERED.fullmatch(token) for token in _numbers_beside(_HASH.sub(" ", part), about))):
                    paid.append((about, said, plainly_paid(part)))
            elif said.kind == "wrote":
                tell(_named_in(said.clause, note, pool, today) or _by_sum(note, pool, today), said, _RANKS["wrote"])
        for about, said, plain in paid:
            # It takes back an OK from an earlier email, not the one this email gives the bill; and only where it is plain.
            tell([bill for bill in about if kinds.get(id(bill), (0, None))[0] != _RANKS["ok"]], said, _RANKS["doubt" if plain else "wrote"])
        if unplaced and not any(rank == _RANKS["hold"] for rank, _said in kinds.values()) and note.id not in settled:
            asks.append(unplaced)
        if note.own:
            about = pool.of_emails(note.talk) + _named_in(note.text, note, pool, today)
            # Of the bill it brings itself, only what it says about paying: "See attached" is no word on it.
            tell([bill for bill in about if bill["id"] != note.id], None, 1)
            if note.said:
                tell(pool.of_emails([note.id]), None, 1)
        for its_id, (rank, said) in kinds.items():
            kind = next(kind for kind, its in _RANKS.items() if its == rank)
            words = said.words if said else next((one.words for one in note.said), "") or _words_of(note, by_bill[its_id], today)
            its = by_bill[its_id]
            events[its_id].append(dict(spared=frozenset(spared) if kind in ("hold", "lift") else frozenset(), unsure=kind == "hold" and (its["id"], its["key"]) in unsure, kind="wrote" if kind == "doubt" else kind, doubt=kind == "doubt", by="mail", who=note.who, person=note.sender, at=note.at, stored=note.stored, day=note.day, words=words, email_id=note.id, how=""))
    held = set(store.held_ids()) if marks else set()
    by_id = {note.id: note for note in found}
    marked: dict[str, list[dict[str, Any]]] = {}
    for mark in marks:
        marked.setdefault(mark["email_id"], []).append(mark)
    for bill in pool:
        for mark in marked.get(bill["id"], ()):
            if mark["state"] == "not" or not _marks(mark["bill"], bill["key"]):
                continue
            if mark["note_id"] in held:
                continue  # the email it was taken from is held as possible payment fraud since
            events[id(bill)].append(_marked(mark, by_id.get(mark["note_id"])))
    copies: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for bill in pool:
        copies.setdefault(_same(bill), []).append(bill)
    credits = _credits(store, settings, pool, today, shared)
    heard: dict[tuple[str, str], list[dict[str, Any]]] = {}
    kin: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for which, same in copies.items():
        everything = sorted((event for bill in same for event in events[id(bill)]), key=_order)
        # One email about two copies of a bill says it once, by its strongest word.
        heard[which] = [event for n, event in enumerate(everything) if event["by"] == "you" or not any(event["email_id"] == before["email_id"] and event["at"] == before["at"] for before in everything[:n])]
        for root in {bill["_kin"] for bill in same}:
            kin.setdefault(root, []).append(which)
    # The vendors behind each number: two can use one number, and what you set on one's bill says nothing of the other's.
    vendors: dict[str, list[list[dict[str, Any]]]] = {}
    for bill in pool:
        if bill["_number"]:
            theirs = vendors.setdefault(bill["_number"], [])
            joined = [group for group in theirs if any(_one_vendor(bill, other) for other in group)]
            vendors[bill["_number"]] = [group for group in theirs if group not in joined] + [[bill, *(one for group in joined for one in group)]]
    of_vendor = {id(bill): n for theirs in vendors.values() for n, group in enumerate(theirs) for bill in group}

    def another_vendors(here: list[dict[str, Any]], there: list[dict[str, Any]]) -> bool:
        pairs = [(bill, other) for bill in here for other in there]
        return bool(pairs) and all(bill["_number"] and bill["_number"] == other["_number"] and of_vendor[id(bill)] != of_vendor[id(other)] for bill, other in pairs)

    def another_clients(here: list[dict[str, Any]], there: list[dict[str, Any]]) -> bool:
        return all(invoices.other_customer(bill["_for"], other["_for"]) for bill in here for other in there)

    # A hold on one of them is on its revised one, and on the one it was revised from, for as long as it stands there;
    # lifted on one, it is over on all.
    def taken(which: tuple[str, str], kinds: str, events_of) -> list[dict[str, Any]]:
        others = [other for other in kin.get(copies[which][0]["_kin"], ()) if other != which]
        if not others:
            return []
        said_here = {(event["email_id"], event["at"]) for event in heard[which] if event["by"] == "mail"}
        return [
            {**event, "on": _which(copies[other][0], today)}
            for other in others
            for event in events_of(other) if event["kind"] == kinds and (event["by"] == "you" or (event["email_id"], event["at"]) not in said_here)
            # What you set on a bill's own row stays with that vendor's.
            # Nor to another client's: a third bill with the number, which names no client, can make the two kin.
            and not ("mark" in event and (another_vendors(copies[which], copies[other]) or another_clients(copies[which], copies[other])))
            # Not to the other vendor's bill with the same number, when the note says whose it is about.
            and not any((bill["id"], bill["key"]) in event.get("spared", ()) for bill in copies[which])
        ]

    stands = {}
    for which, once in heard.items():
        # Every one, those alone too: copies of one bill need not be kin, and another may ask what stands on any of them.
        stands[which] = _after(sorted([*once, *taken(which, "lift", heard.get)], key=_order))[0].values()
    for which, same in copies.items():
        theirs = [*taken(which, "lift", heard.get), *taken(which, "hold", stands.get)]
        freed = [(e["person"], e["at"]) for root in {bill["_kin"] for bill in same} if len(kin.get(root, ())) > 1 for other in kin[root] for e in heard[other] if e["kind"] == "ok" and e["by"] == "mail"]
        state = _standing(sorted([e for e in [*heard[which], *theirs] if not (e["kind"] == "hold" and any(e["person"] == who and at >= e["at"] for who, at in freed))], key=_order), today)
        for bill in same:
            bill.update(state)
            bill["credit"] = _credit(bill, credits, state["hold"], today)
    return {"asks": [*_asked(store, asks, bills, today, shared), *_couldnt_read([note for note in unread if note.id not in settled], today)], "any_ok": any_ok}


def _held_by_number(bill: dict[str, Any], pool: list[dict[str, Any]], events: dict[int, list[dict[str, Any]]], by_note: dict[str, Note], marks: list, today: date) -> bool:
    """Whether this bill was held on its own, by its number or by hand: the vendor's name alone doesn't end that."""
    its = _same(bill)
    copies = [other for other in pool if _same(other) == its]
    if any(mark["state"] == "hold" and not mark["note_id"] and mark["email_id"] == other["id"] and _marks(mark["bill"], other["key"]) for mark in marks for other in copies):
        return True
    return any(
        event["kind"] == "hold" and _named_in(event["words"], by_note[event["email_id"]], _Pool([other]), today)
        for other in copies for event in events[id(other)])


def _order(event: dict[str, Any]) -> tuple[datetime, int]:
    return event["at"], -_RANKS["doubt" if event.get("doubt") else event["kind"]]


def _which(bill: dict[str, Any], today: date) -> str:
    """Another version of a bill, as a hold taken over from it names it: "the $38,700.00 one that came Dec 15"."""
    came = _day(date.fromisoformat(bill["received_on"]), today)
    return f"the {bill['amount_label'] + ' ' if bill['amount_label'] else ''}one that came {came}{', which you marked done' if bill['_gone'] or bill['mark'] == 'done' else ''}"


def _marks(marked: str, key: str) -> bool:
    """Whether a mark is this bill's: also one made before its email's file was read, or before (or while) the file
    was read as several invoices."""
    return marked in (key, WHOLE_EMAIL) or (marked.split("#")[0] == key.split("#")[0] and not ("#" in marked and "#" in key))


_RANKS = {"hold": 5, "lift": 4, "doubt": 3, "ok": 2, "wrote": 1}


_AT_ONCE = 50  # bills whose conversations are looked for together


def _conversations(store: Store, found: list[Note], pool: list[dict[str, Any]], known: dict[str, set[str]]) -> dict[str, set[str]]:
    """Fills each note's ``talk``, and tells which other invoices its conversation has ("?" for one with no number):
    those of mail that isn't in ``pool``. ``known``: the conversations looked up before, by the emails in them."""
    by_id = {note.id: note for note in found}
    if not by_id:
        return {}
    emails = {bill["id"]: bill["_conversation"] for bill in pool}
    new = [email_id for email_id in emails if email_id not in known]
    known.update({email_id: {email_id} for email_id in store.alone(new)})
    waiting = [email_id for email_id in new if email_id not in known]
    while waiting:
        # So many at a time: those in a conversation of one before them needn't be looked for.
        members = links.members_of_each(store, [SimpleNamespace(**vars(head), conversation_id=emails[head.id]) for head in store.email_heads(waiting[:_AT_ONCE])])
        for email_id, others in members.items():
            if email_id not in known:
                talk = others | {email_id}
                known.update(dict.fromkeys(talk, talk))
        waiting = [email_id for email_id in waiting[_AT_ONCE:] if email_id not in known]
    talks = list({id(talk): talk for email_id in emails if (talk := known.get(email_id)) and talk & by_id.keys()}.values())
    beside: dict[str, set[str]] = {}
    heads = {head.id: head for head in store.email_heads(sorted(set().union(*talks) - emails.keys()))} if talks else {}
    for talk in talks:
        others = {links.number_key(heads[one].invoice_key) or "?" for one in talk if one in heads and heads[one].invoice_file}
        for one in talk & by_id.keys():
            by_id[one].talk |= (talk & emails.keys()) - {one}
            beside.setdefault(one, set()).update(others)
    return beside


def _first_words(text: str) -> str:
    """The first sentence with something in it, past a greeting."""
    parts = sentences(text)
    said = [part for part in parts if not re.fullmatch(r"(?:hi|hey|hello|dear|good\s+\w+)?[\s,]{0,3}[\w.' -]{0,30}[,:!.-]{0,2}", part, _I)]
    return (said or parts or [""])[0]


def _words_of(note: Note, bill: dict[str, Any], today: date) -> str:
    """The sentence of a colleague's email that names the bill, else its first."""
    return next((part for part in sentences(note.own) if _named_in(part, note, _Pool([bill]), today)), "") or _first_words(note.own)


def _marked(mark: dict[str, Any], note: Note | None) -> dict[str, Any]:
    """What the user set, as an event. A hold set with a colleague's words (``note``, when it is still read) is that
    colleague's, from when it was written."""
    at = stored = _stamp(mark["at"])
    try:
        day = date.fromisoformat(mark["said_on"])
    except ValueError:
        day = at.date()
    kind = {"lifted": "lift"}.get(mark["state"], mark["state"])
    theirs = bool(mark["note_id"])
    if theirs:
        at = note.at if note else _stamp(mark["said_on"])
    return dict(kind=kind, by="mail" if theirs else "you", who=mark["who"], person=mark["address"] if theirs else "you", at=at, stored=stored, day=day, words=mark["reason"], email_id=mark["note_id"],
                how="" if theirs else mark["reason"], mark={"id": mark["email_id"], "bill": mark["bill"]}, n=mark["n"])


def _after(events: list[dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None]:
    """The holds, the OK, the last word that is neither, and the doubt left after all that was said, the oldest first: a
    hold until the one who wrote it says OK, anyone writes that it is lifted, or the user lifts it or notes an OK. An OK
    from before a hold is over, and so is one from before what may be a stop."""
    holds: dict[str, dict[str, Any]] = {}
    ok = wrote = look = None
    for event in events:
        if event["kind"] == "hold":
            holds[event["person"]] = event
            ok = look = None
        elif event["kind"] == "ok":
            holds = _later_known(holds, event) if event["by"] == "you" else {who: hold for who, hold in holds.items() if who != event["person"]}
            # A doubt you can't have known when you noted it, as CloseDesk read it later, stands.
            ok = event if event["by"] == "mail" or look is None or look["stored"] <= event["at"] else None
            look = None if ok else look
        elif event["kind"] == "lift":
            holds = _later_known(holds, event)
        elif event.get("doubt"):
            wrote = look = event
            event["over"], ok = ok, None
        else:
            wrote = event
    if look is not None:
        wrote = look  # what may be a stop isn't hidden behind a later "Thanks"
    return holds, ok, wrote, look


def _standing(events: list[dict[str, Any]], today: date) -> dict[str, Any]:
    """What a bill says after all that was said of it (``_after``), and each thing that was."""
    holds, ok, wrote, look = _after(events)
    hold = max(holds.values(), key=lambda event: event["at"]) if holds else None
    said = []
    for event in events:
        one = {
            "kind": event["kind"], "who": event["who"], "day": event["day"].isoformat(), "day_label": _day(event["day"], today), "words": event["words"],
            "email_id": event["email_id"], "by": event["by"], "how": event["how"], "line": _line(event, today),
        }
        if event is ok and hold is not None:
            until = "you lift it" if hold["by"] == "you" else f"{hold['who']} says OK or you lift it"
            whose = "your hold" if hold["by"] == "you" else f"{hold['who']}'s hold"
            one["line"] += f" That is after {whose}: still on hold until {until}." if ok["at"] >= hold["at"] else ""
        if event["kind"] == "hold" and event["by"] == "mail" and _PART_PAID.search(event["words"]):
            one["line"] += " Part of it is to be paid: the whole bill is left out of the total, so pay that part yourself."
        if event.get("on"):
            one["line"] = f"{one['line'].rstrip('.')}. It was said of {event['on']}, and {'ends the hold on' if event['kind'] == 'lift' else 'holds'} this one too."
        if event.get("unsure"):
            one["line"] = f"{one['line'].rstrip('.')}. {_TWO_VENDORS}."
        if event.get("over"):
            one["line"] += " That may take back the OK before it, so there is none now: look before you pay."
        said.append(one)
        event["shown"] = one
    latest = events[-1] if events else None
    return {
        "said": said,
        "hold": hold and hold["shown"],
        "ok": ok["shown"] if ok and hold is None else None,
        "wrote": wrote["shown"] if wrote and (wrote is latest or wrote is look or not (hold or ok)) else None,
        # The last thing the user set, which Undo takes back.
        "undo": max((event for event in events if "mark" in event), key=lambda event: event["n"], default={}).get("mark"),
    }


def _later_known(holds: dict[str, dict[str, Any]], event: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The holds the user can't have known when they set this: written before, but read by CloseDesk after it."""
    return {who: hold for who, hold in holds.items() if event["by"] == "you" and hold["stored"] > event["at"]}


def _day(day: date, today: date) -> str:
    said = f"{day:%b} {day.day}"
    return said if day.year == today.year else f"{said}, {day.year}"


def _quoted(words: str, most: int = 200) -> str:
    words = " ".join((words or "").split())
    return words if len(words) <= most else words[: most - 1].rstrip() + "\u2026"


def _line(event: dict[str, Any], today: date) -> str:
    """One thing that was said, as every page shows it."""
    day, words, who = _day(event["day"], today), _quoted(event["words"]), event["who"]
    if event["by"] == "you":
        note = f": {words}" if words else ""
        return {"hold": f"On hold: you, {day}{note}", "lift": f"You lifted the hold, {day}{note}", "ok": f"You noted an OK from {who}, {day}{note}"}[event["kind"]]
    note = f': "{words}"' if words else ""
    return {
        "hold": f"On hold: {who}, {day}{note}",
        "lift": f"{who} wrote that the hold is over, {day}{note}",
        "ok": f"{who} said OK in an email, {day}{note}",
        "wrote": f"{who} wrote about this, {day}{note}",
    }[event["kind"]]


# "Grady 1177 is approved, my fault for sitting on it": an approval in so many words. It is shown as it was written, and
# is no OK for that: only ``pay_sentences`` says what is one.
_APPROVAL = when_used(r"\bapproved\b|\bi\s+(?:hereby\s+)?approve\b|\bok(?:'?e?d|ayed)\b|\bsigned\s+off\b|\b(?:ok|okay|good|fine|clear(?:ed)?)\s+to\s+(?:pay|go|release)\b", _I)

# "Grady 1177 is not approved yet", "approved once we have the waiver", "needs to be approved": no approval as it stands.
_NOT_APPROVED = when_used(
    r"\b(?:not|never|cannot|nobody|none|nothing|neither|without|until|till|once|unless|if|before|after|when|whenever|assuming|provided|providing|pending|awaiting|waiting\s+(?:for|to|on)|subject\s+to|as\s+(?:soon|long)\s+as)\b"
    r"|n['\u2019]t\b|\b(?:is|are|was|were|has|have|do|does|did|ca|wo|should|would|could)nt\b|\bno\s+(?:one\b|(?:\w+\s+){0,2}?approv)"
    r"|\b(?:to|will|should|must|can|may|might|would|could)\s+(?:be|get|have)\b[^.\n]{0,20}\b(?:approved|signed|ok|okayed|cleared|good|clear|fine)\b|\b(?:need|get|getting|want)s?\b[^.\n]{0,40}\bapproved\b|\b(?:almost|nearly|un|dis)-?\s?approved\b", _I)


def approvals(store: Store, settings: Settings, rows: list[dict[str, Any]], board: dict[str, Any], today: date) -> dict[str, list[dict[str, Any]]]:
    """What colleagues wrote that reads as an approval of each of ``rows`` with no OK, by the bill's id and key, the
    latest last: by its number, else by its vendor or its exact amount. Not a question, nor an email that isn't taken at
    its word (``notes``, ``Note.doubted``). One that isn't given, or only on a condition, is no approval, and what was
    written before it isn't quoted either: it may take that back."""

    def read_as(bill: dict[str, Any]) -> dict[str, Any]:
        apps = _apps_in(bill["pay_app"]) or _apps_in(bill["subject"])
        return {**bill, "_number": links.number_key(bill["invoice"]), "_app": next(iter(apps)) if len(apps) == 1 else None, "_copy_of": None}

    pool = _Pool(read_as(bill) for bill in [*(bill for group in board["groups"] for bill in group["bills"]), *board["extra"]] if not bill["locked"])
    asked = [read_as(row) for row in rows if not row["ok"] and not row["locked"]]
    out: dict[str, list[dict[str, Any]]] = {}
    for note in notes(store, settings, today) if asked else ():
        if note.doubted:
            continue
        for sentence in sentences(note.own):
            if "?" in sentence or not _APPROVAL.search(normalize_text(sentence)):
                continue
            numbered = {(bill["id"], bill["key"]) for bill in _named_in(sentence, note, pool, today)}
            if not numbered and _another_invoice(sentence, [], today):
                continue  # one that isn't here
            vendors = _vendors_in(note.unsigned(sentence, pool), pool)
            for bill in asked:
                if numbered:
                    fits = (bill["id"], bill["key"]) in numbered
                else:
                    fits = bill["id"] == note.id or bill["vendor"].casefold() in vendors or bill["amount"] is not None and bill["amount"] in _fields(sentence, today).amounts or (
                        not vendors and any(one["email_id"] == note.id for one in bill["said"]))
                if fits and _NOT_APPROVED.search(normalize_text(sentence)):
                    out.pop(f"{bill['id']}|{bill['key']}", None)
                elif fits:
                    out.setdefault(f"{bill['id']}|{bill['key']}", []).append({"line": f'{note.who} wrote, {_day(note.day, today)}: "{_quoted(sentence)}"', "email_id": note.id})
    return out


# --- Credits -----------------------------------------------------------------------------------------------------


def _credits(store: Store, settings: Settings, pool: list[dict[str, Any]], today: date, shared: dict[str, Any]) -> list[dict[str, Any]]:
    """The credit memos of the last months that name an invoice: whose they are, their number and amount."""
    wanted = {bill["_number"] for bill in pool if bill["_number"]}
    if not wanted:
        return []
    if (kept := shared.get("credits")) is None:
        kept = shared["credits"] = _read_credits(store, settings, today)
    found = [{**credit, "named": named} for credit in kept if (named := (credit["read"] | (wanted & credit["written"])) - {credit["own"], ""})]
    return sorted(found, key=lambda credit: credit["at"])


def _read_credits(store: Store, settings: Settings, today: date) -> list[dict[str, Any]]:
    """The credit memos of the last months: the invoice numbers read in each (``read``) and those ``written`` in it."""
    from controller_inbox.actions import received_day
    from controller_inbox.bills import _place

    found = []
    ids = store.credit_memo_ids((today - timedelta(days=MOST_DAYS)).isoformat())
    domains = company.ours(store, settings) if ids else frozenset()
    for email in store.get_emails(ids).values():
        if fraud.attachments_locked(email) or {"payment_caution", "bank_change_caution", "carries_held_mail"} & set(email.flags):
            continue
        if email.category == DocumentType.CREDIT_MEMO:
            brought = [(email.extracted, "\n".join([email.subject, typed(email.body_text or ""), *(att.extracted_text or "" for att in email.attachments)])[:60_000])]
        else:  # an invoice with its credit memo beside it: each such file is a credit
            brought = [(att.extracted_fields, (att.extracted_text or "")[:60_000]) for att in email.attachments if att.document_type == DocumentType.CREDIT_MEMO]
        for fields, text in brought:
            try:
                written = frozenset(links._numbers_written(_unlabelled(text)))
            except Exception as exc:
                trouble.in_one_email(email.id, exc)
                written = frozenset()  # the numbers read as it came are still known
            found.append({
                "email_id": email.id, "number": fields.credit_number or "", "amount": abs(fields.primary_amount) if fields.primary_amount else None, "currency": fields.currency_of(fields.primary_amount), "at": _stamp(email.received_at),
                "day": received_day(email.received_at, settings.tz, fallback=today), "from": _place(email.sender_email), "ours": fraud.domain_of(email.sender_email) in domains,
                "own": links.number_key(fields.credit_number), "read": {links.number_key(number) for number in fields.invoice_numbers},
                "written": written, "text": text,
            })
    return found


def _credit(bill: dict[str, Any], credits: list[dict[str, Any]], hold: dict[str, Any] | None, today: date) -> dict[str, Any] | None:
    """The credits that name a bill, and what would be left of it: said, never taken off, as CloseDesk can't tell
    whether they were used already."""
    if not bill["_number"]:
        return None
    mine: dict[str, list[dict[str, Any]]] = {}
    for credit in credits:
        if bill["_number"] in credit["named"] and (
            credit["from"] == bill["_from"] or (credit["ours"] and (not links.one_senders(bill["invoice"]) or _vendor_named(bill, credit["text"])))
        ):
            mine.setdefault(links.number_key(credit["number"]) or credit["email_id"], []).append(credit)
    if not mine:
        return None
    every = [same[-1] for same in mine.values()]
    amounts = [(credit["amount"], credit["currency"]) for credit in every]
    # One sent again for another amount, or one that may be another of these with its number unread: no sum is certain.
    sure = all(len({(credit["amount"], credit["currency"]) for credit in same}) == 1 for same in mine.values()) and not any(
        not credit["number"] and amounts.count((credit["amount"], credit["currency"])) > 1 for credit in every)
    numbers = [credit["number"] for credit in every if credit["number"]]
    unread = len(every) - len(numbers)
    name = f"Credit{'' if len(every) == 1 else 's'} {' and '.join([*numbers, *([f'{unread} with no number read'] if unread and numbers else [])])}".strip()
    plain = sure and all(credit["amount"] and credit["currency"] == bill["currency"] and len(credit["named"]) == 1 for credit in every)
    total = round(sum(credit["amount"] or 0 for credit in every), 3)
    last = max(every, key=lambda credit: credit["at"])
    after = hold is not None and last["day"].isoformat() > hold["day"]
    arrived = f", arrived {_day(last['day'], today)}" + (", after this hold" if after else "")
    if plain and bill["amount"] is not None and total <= bill["amount"]:
        mark = symbol_for(bill["currency"])
        left = fmt_money(round(bill["amount"] - total, 3), symbol=mark)
        line = f"{name}, {fmt_money(total, symbol=mark)}{' together' if len(every) > 1 else ''}{arrived}: {left} would be left"
        return {"numbers": numbers, "amount_label": fmt_money(total, symbol=mark), "left_label": left, "after_hold": after, "email_id": last["email_id"], "line": line}
    line = f"{name} name{'s' if len(every) == 1 else ''} this invoice{arrived}"
    return {"numbers": numbers, "amount_label": "", "left_label": "", "after_hold": after, "email_id": last["email_id"], "line": line}


# --- A hold that names no bill here ------------------------------------------------------------------------------


def _couldnt_read(unread: list[Note], today: date) -> list[dict[str, Any]]:
    """An email of a colleague's whose words couldn't be gone through may hold a payment: it is said, after the holds that
    fit no bill, for you to open: every one of ``notes``, as a hold counts whether its email is done or not, until you say
    it is about none of the bills."""
    said = "CloseDesk couldn't go through this email. Open it to see whether it holds a payment"
    return [
        {"id": note.id, "who": note.who, "day": note.day.isoformat(), "day_label": _day(note.day, today), "words": said, "line": f"{note.who}, {_day(note.day, today)}: {said}", "bills": [], "all": [], "unread": True}
        for note in reversed(unread)
    ]


def _asked(store: Store, asks: list[tuple[Note, Said, list[dict[str, Any]]]], bills: list[dict[str, Any]], today: date, shared: dict[str, Any]) -> list[dict[str, Any]]:
    """"Which bill is this about?": the holds that fit no bill, or several, the newest first, each with the bills it may
    mean. Not one from long ago, one marked done, one that only speaks of a dispute, or one about a bill dealt with."""
    out = []
    asks = [ask for ask in asks if (today - ask[0].day).days <= ASK_DAYS]
    done = store.done_as([note.id for note, _said, _about in asks]) if asks else {}
    for note, said, about in reversed(asks):
        if note.id in done:
            continue
        if _not_a_bills(said):
            continue
        said_by_them = note.unsigned(note.text, bills)
        offered = about or [bill for bill in bills if _vendor_named(bill, said_by_them) or (bill["amount"] is not None and bill["amount"] in _fields(note.text, today).amounts)]
        numbers = set() if about else _unknown_number(said.words, today) or _another_invoice(note.text, [], today)
        if numbers:
            named = shared.get("named") or shared.setdefault("named", _emails_naming(store))
            if theirs := [email_id for number in numbers for email_id in named.get(number, ())]:
                if store.done_as(theirs):
                    continue
            offered = [bill for bill in offered if not bill["_number"]]  # the others have a number, and it isn't this one
        elif not offered and not _ABOUT_PAYING.search(f"{note.subject}\n{said.words}"):
            continue
        offered = [bill for bill in offered if any(bill is one for one in bills)]
        out.append({
            "id": note.id, "who": note.who, "day": note.day.isoformat(), "day_label": _day(note.day, today), "words": said.words, "line": f'{note.who}, {_day(note.day, today)}: "{_quoted(said.words, 300)}"',
            "bills": [{"id": bill["id"], "key": bill["key"], "label": bill["label"]} for bill in _one_of_each(offered)[:3]],
            # "Hold off paying Lakeside" may be about every bill of theirs: one answer puts them all on hold.
            "all": [{"id": bill["id"], "key": bill["key"], "label": bill["label"]} for bill in fits] if len(fits := _one_of_each(offered)) > 1 else [],
            "unread": False,
        })
    return out


def _emails_naming(store: Store) -> dict[str, list[str]]:
    """By invoice number, the emails that name it."""
    found: dict[str, list[str]] = {}
    for email_id, numbers in store.named_invoices():
        for number in numbers:
            found.setdefault(links.number_key(number), []).append(email_id)
    return found


def _not_a_bills(said: Said) -> bool:
    """Whether it asks for no bill to be held: its only word of a hold is that something is disputed, or it is about a
    check that is written already ("void check 10502 and stop payment on it")."""
    return bool(_WRITTEN_CHECK.search(said.words)) or {match.group(0).lower() for match in HOLD.finditer(normalize_text(said.words)[:1000])} <= {"dispute", "disputed", "disputing"}


# "I put it on hold and asked them for a credit": done, by the one who writes.
_HELD_ALREADY = when_used(r"\b(?:i|we)(?:'ve|\s+have|\s+already)?\b[^.?!\n]{0,80}?\b(?:put|placed|got|have)\b[^.?!\n]{0,40}\bon\s+hold\b", _I)


# "Copying Dana so she knows why the invoice is on hold": it is held, and someone else is told the reason. No ask to
# hold it, unless it names the invoice or asks for something of its own.
_WHY_IT_IS_HELD = when_used(
    r"\bso\s+(?:that\s+)?(?:she|he|they)\s+(?:knows?|can\s+see|understands?|(?:is|are)\s+aware)\s+why\b[^.?!\n]{0,60}?\b(?:is|are|was|has\s+been)\s+(?:(?:still|currently|already)\s+)?(?:on\s+hold|being\s+held|held)\b", _I
)
_ASKS_IT_TOO = when_used(r"\bplease\b|\b(?:don't|do\s+not)\s+(?:pay|release)\b|\b(?:keep|hold|stop)\b", _I)


# "GS-102" in an email about paying: an invoice's, short as it is.
_SHORT_NUMBER = when_used(r"[A-Z]{2,8}-\d{3}")


# "Anything not approved gets paid on the following check": how it goes with whatever is late, and no bill to hold.
_WHAT_HAPPENS = when_used(r"^\W*(?:any(?:thing|one|\s+\w+)|whatever|whoever|those|all\s+\w+)\s+(?:that\s+(?:is|are)\s+|who\s+(?:is|are)\s+)?(?:not|un)\s?\w+\s+(?:gets?|will|is|are|goes|go|rolls?|won't)\b", _I)


def holds_asked(subject: str, body: str, numbers: list[str] = ()) -> list[tuple[str, str]]:
    """What an email asks to hold: each invoice's number ("" when it gives none) and the sentence. ``numbers`` are the
    invoice numbers read in it."""
    found: dict[str, tuple[str, str]] = {}
    paying = bool(_ABOUT_PAYING.search(f"{subject}\n{typed(body or '')[:MOST_TEXT]}"))
    for said in read(subject, body or ""):
        if said.kind != "hold" or _not_a_bills(said):
            continue
        if _WHAT_HAPPENS.search(said.words) and not re.search(r"\bplease\b|\b(?:hold|stop)\b[^.?!\n]{0,30}\d", said.words, _I):
            continue
        if _HELD_ALREADY.search(said.words) and not re.search(r"\byou\b[^.?!\n]{0,30}\b(?:put|hold|keep)\b|\bplease\b", said.words, _I):
            continue
        written = links._numbers_written(_unlabelled(said.words))
        named = [number for number in numbers if links.number_key(number) in written] or [
            token for token in _numbers_beside(said.words, [])
            if (len(re.sub(r"\D", "", token)) >= 4 and not re.fullmatch(r"20[2-4]\d", token)) or (paying and _SHORT_NUMBER.fullmatch(token))
        ]
        if not named and _WHY_IT_IS_HELD.search(said.words) and not _ASKS_IT_TOO.search(_WHY_IT_IS_HELD.sub(" ", said.words)):
            continue
        if not named and not _ABOUT_PAYING.search(f"{subject}\n{said.words}"):
            continue  # "Please hold this Thursday for the close meeting."
        for number in named or ([numbers[0]] if len(numbers) == 1 else [""]):
            found.setdefault(links.number_key(number), (number, said.words))
    if len(found) > 1:
        found.pop("", None)  # "Don't pay RC-2207. Hold it until we hear back." is one
    return list(found.values())


def _one_of_each(bills: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return list({_same(bill): bill for bill in reversed(bills)}.values())[::-1]


# --- Asking for an OK --------------------------------------------------------------------------------------------


def ask_draft(bill: dict[str, Any]) -> str:
    """A mail to ask a colleague for an OK, opened in the mail app: with what is known of the bill, and nothing of
    where to pay it. The user picks whom it goes to."""
    name = bill["invoice"] or "this bill"
    facts = [("Vendor", bill["vendor"]), ("Invoice", bill["invoice"]), ("Amount", bill["amount_label"]), ("Due", bill["due_label"]), ("PO", bill["po"]), ("About", bill["subject"])]
    known = "\n".join(f"{label}: {value}" for label, value in facts if value)
    subject = "OK to pay? " + ", ".join(part for part in (bill["invoice"], bill["vendor"], bill["amount_label"]) if part)
    reply = f'A reply with "OK to pay {name}", or "Hold {name}" and why, is enough.' if bill["invoice"] else 'A reply with "OK to pay", or "Hold this" and why, is enough.'
    body = f"Hi,\n\nIs this one OK to pay?\n\n{known}\n\n{reply}\n\nThanks\n"
    return f"mailto:?subject={quote(subject)}&body={quote(body.replace(chr(10), chr(13) + chr(10)))}"


def said_in(store: Store, settings: Settings, email: Any) -> list[str]:
    """The sentences of one email that were read as an OK or a hold, to be marked in it: none of mail that doesn't
    count."""
    if fraud.attachments_locked(email) or fraud.domain_of(email.sender_email) not in (domains := company.ours(store, settings)):
        return []
    if not _counts({"flags": email.flags, "reply_to": email.reply_to}, domains):
        return []
    return [said.words for said in read(email.subject, email.body_text or "") if said.words in (email.body_text or "")]


def with_said(body: str | None, said: list[str]) -> list[tuple[str, int]]:
    """A message in pieces, for the page to mark the sentences ``said_in`` gives: 0 for the rest, 1 for the first."""
    body, out, at = body or "", [], 0
    for words in said:
        start = body.find(words, at)
        if start >= 0:
            out += [(body[at:start], 0), (words, 1 if not any(n for _part, n in out) else 2)]
            at = start + len(words)
    return [*out, (body[at:], 0)]
