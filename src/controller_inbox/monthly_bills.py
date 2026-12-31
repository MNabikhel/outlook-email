"""Who sends a bill, or a statement, once a month, and hasn't yet: the first list on the Month-end page (month_end.py).

A vendor named here wrongly is worse than one left out, so being "monthly" is judged strictly and "it is here" loosely:

- Its last three bills (four when the amounts differ much) came one a month, each within ``NEAR`` days of the same day
  of the month. By that day and not by the calendar: rent that comes Oct 31, Dec 1 and Jan 2 is on time each month. A
  bill every week, two a month, one a quarter or a year has no such day, and is left out.
- The next is looked for in the month its day falls in, and is late only after ``GRACE`` more days, or as many as it
  has been late before; until then it is "not due yet".
- Any bill of the vendor's counts as here, done or not. Copies, credit memos and mail that only asks when an invoice is
  paid count neither way.
- What makes it doubtful (a file of theirs that couldn't be read, their bill notice, another's invoice that prints their
  name, days without any mail) sets the vendor apart, with the reason, and never calls the bill missing.

The amounts are the ones the earlier bills print. None is worked out."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal
from functools import lru_cache

from controller_inbox import bills, billing_period, company, fraud, invoices, memo, senders, trouble
from controller_inbox.actions import received_day
from controller_inbox.billing_period import Period
from controller_inbox.classify import own_words
from controller_inbox.clock import month_day
from controller_inbox.config import Settings
from controller_inbox.models import DocumentType, EmailRecord
from controller_inbox.patterns import when_used
from controller_inbox.store import Store, invoice_key

NEAR = 5  # days a bill may come before or after its usual day
GRACE = 7  # days after that day before it is called missing
STILL_THIS = 24  # a bill this long after the day is still that month's, not the next one's
NO_MAIL = 10  # days in a row without any mail around the day: it may have come and not been read
ENOUGH, ENOUGH_IF_UNEVEN = 3, 4
ALIKE = 0.25  # how far amounts may be from the middle one for three bills to be enough
_AGAIN = 20  # days within which a bill with the same number or words is a copy

# "Account number: RW-100112", "account ****4471", "account ending 4471", "acct 5521-8830-2"
_ACCOUNT = when_used(r"\b(?:account|acct)\b\.?[ \t]*(?:number\b|no\b\.?|#)?[ \t]*(?:ending(?:[ \t]+in)?\b)?[ \t]*[:#]?[ \t]*(?:[x*\u2022]+[ -]?)?((?:[a-z]{1,4}-?)?\d[\d-]{2,}\d)\b")

# Sender names that are a desk, not a company.
_DESK = frozenset("accounts account accounting receivable receivables payable billing bill bills invoice invoices invoicing ar ap noreply no reply do not donotreply support admin office info customer service services dept department team payments payment finance statements statement notifications notification the of mail email".split())
_ENDS = when_used(r"\bfinal\s+(?:bill|invoice|statement|payment\s+app\w*|pay\s+app\w*)\b|\baccount\s+(?:has\s+been\s+|is\s+(?:now\s+)?)?closed\b|\bservice\s+(?:has\s+been\s+)?(?:cancelled|canceled|terminated)\b", re.I)
_INSTALLMENT = when_used(r"\b(?:instal?lment|payment)\s+(?:no\.?\s*|#\s*)?(\d{1,2})\s+of\s+(\d{1,2})\b", re.I)
_ABOUT_A_BILL = when_used(r"\b(?:inv|invoices?|e?bill|billing|statement|receipt|payment|autopay|amount\s+due|balance)\b", re.I)

# A vendor's own words that the next bill may not come the usual way, or at all. Not a footer that only offers autopay.
_THING = r"(?:service|account|subscription|contract|plan|agreement|policy)"
_PAPERS = r"(?:invoices?|bills?|statements?)"
_CHANGE = when_used("|".join((
    rf"\bwe\s+(?:have\s+)?(?:cancell?ed|closed|terminated)\s+(?:your|the|this)\s+(?:\w+\s+){{0,2}}{_THING}\b",
    rf"\b(?:your|the|this|our)\s+(?:\w+\s+){{0,2}}{_THING}\s+(?:has\s+been|have\s+been|is\s+now|was|will\s+be)\s+(?:cancell?ed|closed|terminated|ended|discontinued)\b",
    r"\bcancell?ation\s+(?:confirmation|confirmed|of\s+your\s+(?:service|account|subscription))\b",
    r"\b(?:(?:now|been)\s+(?:enrolled|set\s+up|switched|moved|placed)\s+(?:in|on|to|for)|(?:you\s+are|you're|your\s+account\s+is)\s+(?:now\s+)?on)\s+(?:our\s+)?auto[\s-]?(?:pay|billing)\b",
    rf"\b(?:no\s+longer|will\s+not|won't|stop(?:ping)?)\s+(?:be\s+)?(?:e-?mail|send|mail|issu|post)\w*\s+(?:you\s+)?(?:(?:any|paper|monthly|our)\s+)*{_PAPERS}\b",
    rf"\bno\s+(?:more\s+)?{_PAPERS}\s+will\s+be\s+(?:e-?mailed|sent|mailed|issued)\b|\b{_PAPERS}\s+will\s+no\s+longer\b",
    rf"\b{_PAPERS}\s+(?:are|is|will)\s+(?:now\s+)?(?:be\s+)?(?:(?:available|posted|found|viewed|moved|moving)\s+)?(?:only\s+)?(?:on|in|through|via|to)\s+(?:our\s+|the\s+)?(?:(?:new|customer|online|billing)\s+)*portal\b",
    r"\b(?:will|going\s+to|now)\s+(?:be\s+)?(?:bill(?:ed|ing)?|invoic(?:e|ed|ing))\s+(?:you\s+)?(?:quarterly|annually|yearly)\b",
    r"\b(?:this\s+(?:is|was|will\s+be)|that\s+was)\s+(?:our|the|your)\s+(?:last|final)\s+(?:invoice|bill)\b",
    r"\b(?:charged|charge\s+was\s+run|run|billed)\s+(?:to|on)\s+(?:your|the)\s+card\s+on\s+file\b",
    r"\b(?:moved|moving|switch(?:ed|ing))\s+to\s+(?:a\s+|our\s+)?(?:(?:new|online)\s+)*(?:billing|invoicing)\b",
    r"\bauto[\s-]?pay\s+(?:is\s+now|has\s+been)\s+(?:set\s+up|activated|enabled|turned\s+on|active)\b",
    rf"\b{_PAPERS}\s+(?:are\s+now|will\s+now\s+be)\s+(?:sent|issued|delivered)\s+(?:through|via|from|by)\b|\bdiscontinu\w+\s+(?:(?:paper|e-?mailed|monthly)\s+)*{_PAPERS}\b",
    rf"\b(?:paus|suspend)(?:ed|ing)\s+(?:your|the)\s+(?:\w+\s+){{0,2}}{_THING}\b",
    r"\bno\s+charge\s+(?:for|in)\s+(?:january|february|march|april|may|june|july|august|september|october|november|december)\b",
    rf"\b{_PAPERS}\s+(?:is|are|will|may|might)\s+(?:be\s+)?(?:going\s+to\s+be\s+)?(?:running\s+)?(?:late|delayed)\b",
)), re.I)
_CANCEL_OR_MOVE = when_used(r"\b(?:cancell?(?:ed|ing|ation)?|portal|auto[\s-]?pay)\b", re.I)
_MONEY = when_used(r"[$\u20ac\u00a3]\s?\d")
_RECEIVED = when_used(r"\b(?:received\s+your\s+payment|thank\s+you\s+for\s+(?:your\s+)?(?:\w+\s+)?payment|payment\s+(?:was\s+)?received|receipt\s+for\s+your\s+payment)\b", re.I)
_CALENDAR = when_used(r"\b(?:january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec|mon|tue|wed|thu|fri|sat|sun|(?:mon|tues|wednes|thurs|fri|satur|sun)day|re|fwd?|week\s+of)\b|[\W\d_]+", re.I)


@dataclass(frozen=True)
class Bill:
    """What this page needs of one bill, or of one statement."""

    id: str
    key: str
    day: date  # it came
    received_at: str
    vendor: str
    goes_by: frozenset[str]  # its vendor's names and address; empty when whose it is couldn't be told
    amount: float | None
    currency: str
    amount_label: str
    number: str
    dated: date | None
    period: Period | None
    work: tuple[date, str] | None
    paper: str  # its text, small letters
    sha256: str = ""
    said: str = ""
    conversation: str = ""
    subject: str = ""
    statement: bool = False
    asks: bool = False  # it only asks when an invoice is paid, or reminds of one
    counts: bool = True  # it asks for money, and isn't the backup of a pay application
    ends: bool = False  # it says it is the last one
    corrects: bool = False  # it says it takes the place of one sent before
    not_bill: bool = field(default=False, compare=False)
    not_again: bool = False  # its words couldn't be gone through again (bills.as_it_came)
    # What Bills to pay goes by to tell a part payment (``bills._pays_part``).
    sender: str = ""
    paid: tuple[Decimal, ...] = ()
    in_parts: bool = False  # one part of a bill payable in parts, or a pay application

    @property
    def ref(self) -> tuple[str, str]:
        return self.id, self.key


# Whose it is -----------------------------------------------------------------------------------------------------


def _is_desk(name: str) -> bool:
    words = re.findall(r"[a-z]+", name.lower())
    return not words or all(word in _DESK for word in words)


def _goes_by(name: str, address: str) -> frozenset[str]:
    """What a vendor goes by: its name, and where its own mail is from (never a free mail service or a billing service)."""
    out = set()
    if name and "@" not in name and not _is_desk(name):
        out.add(invoices._plain(name) or name.casefold())
    address = address.strip().lower()
    domain = address.rpartition("@")[2]
    if domain and not senders.billing_service(domain):
        if domain not in fraud.FREEMAIL:
            out.add("@" + "".join(fraud._name_and_ending(domain)))  # "billing.harbor.com" is harbor.com
        elif "@" in address:
            out.add(address)
    return frozenset(out)


def mailbox_of(address: str) -> str:
    """Where mail is from: the company's domain, or the whole address at a free mail service."""
    address = address.strip().lower()
    domain = address.rpartition("@")[2]
    return address if domain in fraud.FREEMAIL else domain


def held_goes_by(name: str, address: str, seen: Collection[str]) -> frozenset[str]:
    """What the sender of held mail goes by. Nothing when no other mail came from there (``seen``): an address that only
    looks like a company's (a 1 for an l) isn't theirs, and mustn't take them off the list."""
    return _goes_by(name, address) if mailbox_of(address) in seen else frozenset()


def _whose(email: EmailRecord, name: str, via: bool, place: str, ours: Collection[str]) -> tuple[str, frozenset[str]]:
    """The vendor's name as it is shown, and what it goes by."""
    if name.startswith("Vendor not read"):
        return name, frozenset()
    if via:  # passed on by a colleague or dropped in: the name on it, and where it first came from
        theirs = place and place not in {fraud.domain_of(email.sender_email), (email.sender_email or "").lower()} and place not in ours
        return name, _goes_by(name, place if theirs else "")
    if senders.many_senders(email, ours) == "service":
        vendor = senders.vendor_of(email, ours)
        name = vendor.printed or ("" if "@" in vendor.sender else vendor.sender)
        return (name, _goes_by(name, "")) if name and not _is_desk(name) else ("Vendor not read", frozenset())
    domain = fraud.domain_of(email.sender_email)
    shown = name
    if _is_desk(name) or "@" in name:
        shown = domain if domain and domain not in fraud.FREEMAIL else email.sender_email or name
    return shown, _goes_by(name, email.sender_email or "")


# Reading what is stored ------------------------------------------------------------------------------------------

_FACTS = memo.LRU(6_000)


def _print_of(email: EmailRecord) -> tuple:
    return (
        email.id, email.category, tuple(email.flags), email.subject, email.sender_name, email.sender_email, email.reply_to, email.received_at, email.body_text, repr(email.extracted), repr(email.threading),
        tuple((att.filename, att.sha256, att.document_type, hash(att.extracted_text or ""), repr(att.extracted_fields)) for att in email.attachments),
    )


def of_email(store: Store, settings: Settings, email: EmailRecord, today: date, *, near: fraud.HeldNear, ours: Collection[str]) -> tuple[Bill, ...]:
    """The bills an email brings; none of held mail. Kept while the email stays as it was read, unless it is in a held
    email's conversation."""
    if fraud.attachments_locked(email):
        return ()
    try:
        own = fraud.as_model_reads(store, email, near=near)
        key = (email.id, (hash(_print_of(own)), own is email, frozenset(ours), str(settings.tz), settings.mailbox))
    except Exception as exc:
        trouble.in_one_email(email.id, exc)
        return _read(store, settings, email, today, near, ours)
    if (kept := _FACTS.get(key)) is None:
        kept = _read(store, settings, email, today, near, ours)
        if not any(one.not_again for one in kept):  # those go by what you marked too
            _FACTS.put(key, kept)
    return kept


def _read(store: Store, settings: Settings, email: EmailRecord, today: date, near: fraud.HeldNear, ours: Collection[str]) -> tuple[Bill, ...]:
    from controller_inbox.pipeline import only_asks_when_paid

    came = received_day(email.received_at, settings.tz, fallback=today)
    own, found = bills._brought(store, email, came, near=near)
    bare = not any(att.document_type == DocumentType.AP_INVOICE for att in email.attachments)
    out = []
    for one in found:
        try:
            out.append(_facts(settings, email, own, one, came, today, ours, bare and only_asks_when_paid(email)))
        except Exception as exc:
            trouble.in_one_email(email.id, exc)
            out.append(_facts(settings, bills.emptied(email), bills.emptied(own), bills.in_short(one), came, today, ours, False))
    return tuple(out)


def _facts(settings: Settings, email: EmailRecord, own: EmailRecord, one: invoices.Invoice, came: date, today: date, ours: Collection[str], asks: bool) -> Bill:
    bill = bills._bill(own, one, came, today, settings, ours, bare=True)
    short = bool(bill.get("_short"))  # as Bills to pay has it: none of its words, and it is here all the same
    if short:
        one, email, own = bills.in_short(one), bills.emptied(email), bills.emptied(own)
    text = one.text if one.file is not None else own_words(own.body_text or "")
    dated = invoices.invoice_date(text, came, one.number)
    # A file dropped in the folder on its own came when it was dropped: its own date says more.
    day = dated if dated and not email.sender_email and dated < came else came
    vendor, goes_by = _whose(email, bill["vendor"], bool(bill["via"]), bill["_from"], ours)
    # A person, or an address that isn't the company's, sends the invoice: the company it prints is the vendor too.
    if not bill["via"] and goes_by and (printed := bills._printed_name(own, one, settings)):
        goes_by |= {invoices._plain(printed) or printed.casefold()}
        if not invoices.goes_with(email.sender_name or "", fraud.domain_of(email.sender_email)):
            vendor = printed
    ends = one.pay_app.get("period") if one.pay_app else ""
    period = Period(None, date.fromisoformat(ends), f"Period to {date.fromisoformat(ends):%b} {date.fromisoformat(ends).day}") if ends else billing_period.read(text, came)
    return Bill(
        id=email.id, key=one.key, day=day, received_at=email.received_at, vendor=vendor, goes_by=goes_by, amount=bill["amount"], currency=bill["currency"], amount_label=bill["amount_label"],
        number=one.number, dated=dated, period=period, work=billing_period.work_day(text, came), paper=text[:20_000].casefold(), sha256=bill["_sha256"], said=bill["_said"],
        conversation=bill["_conversation"], subject=own.subject or "", asks=asks or (bill["_reminds"] and one.file is None), counts=bill["counted"] or short, ends=_is_last(f"{own.subject}\n{one.file_name}\n{text[:3000]}"),
        corrects=bill["_corrects"], sender=bill["_from"], paid=bill["_paid"], in_parts=bool(bill["_part"] or bill["pay_app"]), not_again=short,
    )


def _is_last(said: str) -> bool:
    """Whether a bill says no other comes after it: a final bill, or the last of its installments."""
    return bool(_ENDS.search(said)) or any(number == of for number, of in _INSTALLMENT.findall(said))


def statement_of(store: Store, settings: Settings, email: EmailRecord, today: date, *, near: fraud.HeldNear, ours: Collection[str]) -> Bill | None:
    """A vendor's statement, sent by the vendor itself."""
    if fraud.attachments_locked(email) or company.colleague(email, ours) is not False or not email.sender_email:
        return None
    try:
        own = fraud.as_model_reads(store, email, near=near)
        vendor, goes_by = _whose(email, email.sender_name or email.sender_email, False, "", ours)
    except Exception as exc:
        trouble.in_one_email(email.id, exc)
        own = email = bills.emptied(email)  # that a statement came is all that is known
        vendor, goes_by = _whose(email, email.sender_name or email.sender_email, False, "", ours)
    if not goes_by:
        return None
    paper = "\n".join(att.extracted_text or "" for att in own.attachments if att.document_type == DocumentType.VENDOR_STATEMENT and att.extracted_text != fraud.HELD_FILE)
    return Bill(
        id=email.id, key=invoices.WHOLE_EMAIL, day=received_day(email.received_at, settings.tz, fallback=today), received_at=email.received_at, vendor=vendor, goes_by=goes_by, amount=None, currency="", amount_label="", number="",
        dated=None, period=None, work=None, paper=paper[:20_000].casefold(), subject=own.subject or "", statement=True, ends=bool(_ENDS.search(own.subject or "")),
    )


# Vendors ---------------------------------------------------------------------------------------------------------


@dataclass
class Vendor:
    names: set[str]
    bills: list[Bill]
    statements: list[Bill]
    account: str = ""  # the last four digits, for one of the several accounts a vendor bills (``by_account``)

    @property
    def shown(self) -> str:
        name = max([*self.bills, *self.statements], key=lambda one: one.received_at).vendor
        return f"{name}, account ending {self.account}" if self.account else name


def by_vendor(every: Iterable[Bill]) -> list[Vendor]:
    """The bills and statements of each vendor, together: one name, or mail from one company's own address. Two that are
    joined wrongly hide a missing bill; two kept apart could name one that is here."""
    parent: dict[str, str] = {}

    def top(name: str) -> str:
        while parent.setdefault(name, name) != name:
            parent[name] = parent[parent[name]]
            name = parent[name]
        return name

    every = [one for one in every if one.goes_by]
    for one in every:
        first, *rest = sorted(one.goes_by)
        for other in rest:
            parent[top(other)] = top(first)
    found: dict[str, Vendor] = {}
    for one in every:
        vendor = found.setdefault(top(min(one.goes_by)), Vendor(set(), [], []))
        vendor.names |= one.goes_by
        (vendor.statements if one.statement else vendor.bills).append(one)
    # "Harbor Steel" and "Harbor Steel Supply": one name begins with the other.
    vendors = sorted(found.values(), key=lambda vendor: min(vendor.names))
    named = sorted((name, n) for n, vendor in enumerate(vendors) for name in vendor.names if "@" not in name and len(name) >= 6)
    joined = list(range(len(vendors)))

    def root(n: int) -> int:
        while joined[n] != n:
            n = joined[n]
        return n

    for at, (name, n) in enumerate(named):
        for longer, other in named[at + 1 :]:
            if not longer.startswith(name):
                break
            joined[root(other)] = root(n)
    out: dict[int, Vendor] = {}
    for n, vendor in enumerate(vendors):
        whole = out.setdefault(root(n), Vendor(set(), [], []))
        whole.names |= vendor.names
        whole.bills += vendor.bills
        whole.statements += vendor.statements
    return list(out.values())


def account_of(one: Bill) -> str:
    """The last four digits of the one account a bill names; "" when it names none, or more than one."""
    try:
        found = _accounts_in(one.paper)
    except Exception as exc:
        trouble.in_one_email(one.id, exc)
        return ""
    return found.pop() if len(found) == 1 else ""


def _accounts_in(text: str) -> set[str]:
    return {re.sub(r"\D", "", number)[-4:] for number in _ACCOUNT.findall(text)}


def by_account(vendor: Vendor) -> list[Vendor]:
    """A vendor with an account for each building, or each meter, split into one for each, so that one bill that didn't
    come isn't hidden by the others. Only when every bill names its account and two of them bill in the same months: an
    account number that only changes is still one."""
    counted = [one for one in vendor.bills if not one.asks and one.counts and not one.not_bill]
    found = {one.ref: account_of(one) for one in vendor.bills}
    if not counted or not all(found[one.ref] for one in counted):
        return [vendor]
    months: dict[str, set[tuple[int, int]]] = defaultdict(set)
    for one in counted:
        months[found[one.ref]].add((one.day.year, one.day.month))
    together = {account for account, when in months.items() if any(len(when & other) >= 2 for name, other in months.items() if name != account)}
    if len(together) < 2:
        return [vendor]
    return [Vendor(vendor.names, [one for one in vendor.bills if found[one.ref] in (account, "")], [], account) for account in sorted(months)] + (
        [Vendor(vendor.names, [], vendor.statements)] if vendor.statements else []
    )


def unlike(one: Bill, others: Iterable[Bill]) -> str:
    """What wasn't read in this one that the vendor's other bills have: it may only write of a bill ("your invoice is
    delayed", "from January it will be $240.00"). "" when it is a bill as the others are."""
    others = [other for other in others if other.ref != one.ref and not other.statement]
    if one.statement or one.number or not others:
        return ""
    if one.amount is None:
        return "number or amount" if any(other.number or other.amount is not None for other in others) else ""
    numbered = sum(1 for other in others if other.number)
    return "invoice number" if numbered >= 2 and numbered >= len(others) - 1 else ""


def is_copy(one: Bill, first: Bill) -> bool:
    """Whether a later bill is surely ``first`` again."""
    if one.statement or first.statement:
        return False
    if one.id == first.id:
        return one.key == first.key
    if one.dated and first.dated and one.dated != first.dated and (one.day - first.day).days > _AGAIN:
        return False  # the account's number stands for the invoice's on some: another month's bill
    same = (one.amount, one.currency) == (first.amount, first.currency) or None in (one.amount, first.amount)
    if one.number and first.number:
        return invoice_key(one.number) == invoice_key(first.number) and (same or (one.day - first.day).days <= _AGAIN)
    if one.sha256 and one.sha256 == first.sha256:
        return True
    return same and (one.day - first.day).days <= _AGAIN and (one.said == first.said or bool(one.conversation and one.conversation == first.conversation))


def _once(found: Iterable[Bill]) -> list[Bill]:
    """Each bill once, the first that came, in the order they came."""
    kept: list[Bill] = []
    by: dict[tuple[str, str], list[Bill]] = defaultdict(list)  # only what has something in common can be a copy (``is_copy``)
    for one in sorted(found, key=lambda one: (one.day, one.received_at, one.key)):
        marks = [("id", one.id), ("number", invoice_key(one.number) or ""), ("file", one.sha256), ("said", one.said), ("talk", one.conversation)]
        marks = [mark for mark in marks if mark[1] or mark[0] == "said"]
        if any(is_copy(one, first) for mark in marks for first in by[mark]):
            continue
        kept.append(one)
        for mark in marks:
            by[mark].append(one)
    return kept


# The day it comes ------------------------------------------------------------------------------------------------


def _add_months(year: int, month: int, n: int) -> tuple[int, int]:
    at = year * 12 + month - 1 + n
    return at // 12, at % 12 + 1


def _slot(year: int, month: int, day: int) -> date:
    return date(year, month, min(day, billing_period.month_last(date(year, month, 1)).day))


@lru_cache(maxsize=40_000)  # the same days are weighed for every vendor
def _nearest(came: date, day: int) -> tuple[date, tuple[int, int]]:
    """The usual ``day`` nearest to one a bill came on, and its month."""
    near = [_add_months(came.year, came.month, n) for n in (-1, 0, 1)]
    return min(((_slot(*month, day), month) for month in near), key=lambda one: (abs((one[0] - came).days), one[0]))


@dataclass(frozen=True)
class Rhythm:
    due: date  # when the next is usually here
    late: int  # how many days after its usual day one of them came, at most
    bills: tuple[Bill, ...]  # those it is judged by


def rhythm(history: list[Bill]) -> Rhythm | None:
    """The day of the month a vendor's bills come on, by its last ones, and the next such day; None when they don't come
    once a month."""
    if len(history) < ENOUGH:
        return None
    last = history[-ENOUGH:]
    if not last[0].statement and not _amounts_alike(last):
        if len(history) < ENOUGH_IF_UNEVEN:
            return None
        last = history[-ENOUGH_IF_UNEVEN:]
    best = None
    for day in range(1, 32):
        slots = [_nearest(one.day, day) for one in last]
        months = [year * 12 + month for _slot_day, (year, month) in slots]
        if any(b - a != 1 for a, b in zip(months, months[1:])):
            continue
        off = [(one.day - at).days for one, (at, _month) in zip(last, slots)]
        worst = max(map(abs, off))
        if worst > NEAR:
            continue
        score = (worst, sum(map(abs, off)), -day)
        if best is None or score < best[0]:
            best = score, day, slots[-1][1], max(0, *off)
    if best is None:
        return None
    _score, day, month, late = best
    # Bills before those that don't fit: one may be an extra, more is a vendor that bills when there is work.
    earlier: dict[int, int] = defaultdict(int)
    odd = 0
    for one in history[: -len(last)]:
        at, (year, number) = _nearest(one.day, day)
        earlier[year * 12 + number] += 1
        odd += abs((one.day - at).days) > NEAR or earlier[year * 12 + number] > 1
    if odd > 1:
        return None
    return Rhythm(_slot(*_add_months(*month, 1), day), late, tuple(last))


def _amounts_alike(found: list[Bill]) -> bool:
    amounts = sorted(one.amount for one in found if one.amount is not None)
    if len(amounts) < len(found) or len({one.currency for one in found}) > 1:
        return False
    middle = amounts[len(amounts) // 2]
    return middle > 0 and all(abs(amount - middle) <= middle * ALIKE for amount in amounts)


# Whether it is here ----------------------------------------------------------------------------------------------


@dataclass
class Mail:
    """The mail around the month, for what a missing bill may be in."""

    days: list[date]  # with any mail, in order
    others: list[dict]  # the mail that brings no bill: id, day, sender_name, sender_email, subject, unread (a file couldn't be read), statement
    held: list[tuple[date, frozenset[str]]]  # when held mail came, and what its sender goes by
    every: list[Bill]  # the bills of everyone
    known: set[str]  # what the vendors with an earlier bill go by
    loose: list[tuple[date, str, str]] = field(default_factory=list)  # bills passed on beside a file that couldn't be read: day, when, id
    sent: list[dict] = field(default_factory=list)  # all the mail, a bill's too: goes_by, day, subject, body


@dataclass
class Expected:
    """A vendor whose bill, or statement, of the month isn't here."""

    vendor: str
    names: set[str]
    due: date
    state: str  # "missing", "waiting" (not due yet) or "unsure"
    why: str
    based_on: tuple[Bill, ...]
    statement: bool = False
    unread: bool = False  # "waiting" only because no mail has been read since: by today it would be late


def expected(vendor: Vendor, month: date, today: date, mail: Mail, *, statement: bool = False) -> Expected | None:
    """The bill (or statement) of ``month`` that a vendor who sends one every month hasn't sent; None when it is here,
    isn't due in that month, or the vendor has no such day."""
    end = billing_period.month_last(month)
    every = vendor.statements if statement else [one for one in vendor.bills if not one.asks and one.counts]
    found = _once(one for one in every if not one.not_bill)
    history = [one for one in found if one.day < month]
    later = [one for one in found if one.day >= month]
    beat = rhythm(history)
    while beat is not None and beat.due < month:  # last month's came after the month began: the next is counted from it
        on_time = next((one for one in later if one.day <= beat.due + timedelta(days=STILL_THIS)), None)
        if on_time is None:
            return None
        later.remove(on_time)
        history.append(on_time)
        beat = rhythm(history)
    if beat is None or not month <= beat.due <= end or beat.bills[-1].ends:
        return None
    last, until = history[-1], beat.due + timedelta(days=STILL_THIS)
    known = [one for one in history if one is not last] + [last]

    def is_new(one: Bill) -> bool:
        return not any(is_copy(one, first) for first in known)

    # Anything of theirs that isn't surely a copy counts: also one that says nothing is due, or that came with a pay app.
    new = [one for one in (vendor.statements if statement else vendor.bills) if last.received_at < one.received_at and is_new(one) and not one.not_bill and not one.asks and (one.day <= until or _is_for(one, month))]
    if any(not unlike(one, history) for one in new):
        return None
    if any(day >= last.day and day <= until and _same(names, vendor.names) for day, names in mail.held):
        return None  # it may be the held one: Fraud check has it, and nothing is said of it here
    late = beat.due + timedelta(days=max(GRACE, beat.late + NEAR))
    read_to = min(today, mail.days[-1]) if mail.days else today
    make = lambda state, why="": Expected(vendor.shown, vendor.names, beat.due, state, why, beat.bills, statement)  # noqa: E731
    if new:
        return make("unsure", f"No {unlike(new[-1], history)} was read in what they sent on {month_day(new[-1].day)}")
    if why := _doubt(vendor, month, last, until, history, mail, statement):
        return make("unsure", why)
    if read_to <= late:
        return replace(make("waiting"), unread=today > late)
    for before, after in zip(mail.days, mail.days[1:]):
        if (after - before).days > NO_MAIL and after > beat.due - timedelta(days=NEAR) and before < beat.due + timedelta(days=NEAR):
            return make("unsure", f"No mail at all was read between {month_day(before)} and {month_day(after)}")
    return make("missing")


def _is_for(one: Bill, month: date) -> bool:
    if one.period is not None and one.period is not billing_period.UNCLEAR:
        return bool(one.period.in_month(month))
    return one.dated is not None and (one.dated.year, one.dated.month) == (month.year, month.month)


def _same(names: Collection[str], other: Collection[str]) -> bool:
    """Whether two that go by these are, or may be, one."""
    if set(names) & set(other):
        return True
    plain, theirs = ([name for name in both if "@" not in name and len(name) >= 5] for both in (names, other))
    return any(a.startswith(b) or b.startswith(a) for a in plain for b in theirs)


def printed_as(history: Iterable[Bill]) -> set[str]:
    """A vendor's name as others' papers would print it."""
    words = {one.vendor.casefold() for one in history if one.vendor and "@" not in one.vendor}
    words = {re.sub(r"(?:[\s,.]+(?:inc|llc|ltd|co|corp|corporation|company|gmbh|plc|lp|llp|services?)\.?)+$", "", name).strip() for name in words}
    return {name for name in words if len(name) >= 6}


def _sort_of(subject: str) -> str:
    """A subject without its dates and numbers: what the same sort of mail is called each time."""
    return " ".join(_CALENDAR.sub(" ", subject.lower()).split())


def _routine(vendor: Vendor, last: Bill, mail: Mail) -> set[str]:
    """The sorts of mail with a file that is no bill (a job report, a photo) that they sent in two earlier months, and
    more than once in one of them: what comes once a month may be the bill itself."""
    months: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for other in mail.others:
        if (other["unread"] or other.get("unknown")) and other["day"] < last.day and _same(other["goes_by"], vendor.names):
            months[_sort_of(other["subject"])].append((other["day"].year, other["day"].month))
    return {sort for sort, when in months.items() if sort and len(set(when)) >= 2 and len(when) > len(set(when))}


def _change_said(vendor: Vendor, since: date, until: date, mail: Mail) -> str:
    """Their notice, from the bill before last on, that they cancelled, moved how they bill, or will be late."""
    for one in mail.sent:
        if since <= one["day"] <= until and _same(one["goes_by"], vendor.names):
            said = f"{one['subject']}\n{one['body']}".replace("\u2019", "'")
            if _CHANGE.search(said) and _CHANGE.search(f"{one['subject']}\n{own_words(one['body'])}".replace("\u2019", "'")):
                return f"They wrote on {month_day(one['day'])} that their billing may have changed: \u201c{one['subject'][:80]}\u201d"
    return ""


def _new_account(vendor: Vendor, last: Bill, until: date, mail: Mail) -> Bill | None:
    """A bill of theirs since the last of this account, for an account that none before it named."""
    theirs = [(one, account_of(one)) for one in mail.every if one.goes_by and one.goes_by <= vendor.names]
    before = {account for one, account in theirs if one.day <= last.day}
    return next((one for one, account in theirs if account and account not in before and last.day < one.day <= until), None)


def _doubt(vendor: Vendor, month: date, last: Bill, until: date, history: list[Bill], mail: Mail, statement: bool) -> str:
    """Why the bill may be here all the same, in words; "" when nothing says so."""
    numbers = [invoice_key(one.number) for one in history if one.number]
    own_bill = [number for number in numbers if numbers.count(number) == 1]  # one on every bill is the account's
    words = printed_as(history)
    for one in vendor.bills:
        if one.not_bill and not statement and last.day < one.day <= until:
            return f"You marked what they sent on {month_day(one.day)} not a bill"
    for one in vendor.bills:
        if one.asks and not statement and one.number and last.day <= one.day <= until and one.received_at > last.received_at and invoice_key(one.number) not in numbers:
            return f"They wrote about {one.number}"
    if why := _change_said(vendor, history[-2].day, until, mail):
        return why
    if vendor.account and (new := _new_account(vendor, last, until, mail)):
        return f"Their bill of {month_day(new.day)} is for an account not billed before, ending {account_of(new)}: this one may have a new number"
    elsewhere: set[str] = set()  # for one account of several: their mail that is about another one
    if vendor.account:
        elsewhere = {one.id for one in mail.every if one.goes_by and one.goes_by <= vendor.names and account_of(one) not in ("", vendor.account)}
        elsewhere |= {one["id"] for one in mail.sent if "id" in one and _same(one["goes_by"], vendor.names) and _accounts_in(f"{one['subject']}\n{one['body']}".casefold()) - {vendor.account}
                      and vendor.account not in _accounts_in(f"{one['subject']}\n{one['body']}".casefold())}
    for one in mail.sent:
        if one.get("id") in elsewhere:
            continue
        if statement or not (last.day <= one["day"] <= until and one["received_at"] > last.received_at and _same(one["goes_by"], vendor.names)):
            continue
        said = own_words(one["body"])
        if f"{month:%B}" in said and _MONEY.search(said) and not _RECEIVED.search(said):
            return f"They wrote on {month_day(one['day'])} with an amount for {month:%B}"
    usual_statement = any(one.day <= last.day for one in vendor.statements)
    routine = _routine(vendor, last, mail)
    for other in mail.others:
        if not last.day <= other["day"] <= until or other["received_at"] <= last.received_at:
            continue
        when = month_day(other["day"])
        if other.get("ours") and not statement:
            said = other["text"]
            if (_ABOUT_A_BILL.search(said) or _CANCEL_OR_MOVE.search(said)) and any(name in said for name in words):
                return f"{other['from']} wrote on {when} and names them"
        if not _same(other["goes_by"], vendor.names) or other.get("id") in elsewhere:
            continue
        usual = _sort_of(other["subject"]) in routine and not _ABOUT_A_BILL.search(other["subject"])
        if other["unread"] and not usual:
            return f"A file they sent on {when} couldn't be read"
        if other["statement"]:
            if statement or not usual_statement:
                return f"They sent a statement on {when}"
            continue
        if other.get("unknown") and not usual:
            return f"A file they sent on {when} wasn't read as a bill"
        plain = re.sub(r"[^a-z0-9]", "", other["subject"].lower())
        if _ABOUT_A_BILL.search(other["subject"]) and not any(number and re.sub(r"[^a-z0-9]", "", number) in plain for number in own_bill):
            return f"They wrote on {when}" if other.get("answers") else f"They wrote on {when}: \u201c{other['subject'][:80]}\u201d"
    if statement:
        return ""
    amounts = [one.amount for one in history[-ENOUGH_IF_UNEVEN:] if one.amount]
    mine = {one.ref for one in vendor.bills}
    theirs = {one.id for one in vendor.bills}
    if vendor.account:  # their bills for the other accounts say nothing of this one
        mine |= {one.ref for one in mail.every if one.goes_by and one.goes_by <= vendor.names and account_of(one) != vendor.account}
        theirs |= {one.id for one in mail.every if one.goes_by and one.goes_by <= vendor.names}
    for day, received_at, email_id in mail.loose:
        if email_id not in theirs and last.day <= day <= until and received_at > last.received_at:
            return f"A file that came {month_day(day)} couldn't be read: it may be theirs"
    for one in mail.every:
        if one.ref in mine or not last.day <= one.day <= until or one.received_at <= last.received_at:
            continue
        what = f"The invoice{f' {one.number}' if one.number else ''} that came {month_day(one.day)}"
        if any(name in one.paper for name in words):
            return f"{what} from {one.vendor} names them" if one.goes_by else f"{what} names them"
        if not one.goes_by and (one.amount is None or any(amount / 2 <= one.amount <= amount * 2 for amount in amounts)):
            return f"{what} may be theirs: CloseDesk couldn't read whose it is"
        if one.goes_by and one.amount and not one.goes_by & mail.known and any(abs(one.amount - amount) <= amount * 0.05 for amount in amounts):
            return f"{what} from {one.vendor}, who never billed before, is for about the same amount"
    return ""
