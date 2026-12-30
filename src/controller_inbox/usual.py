"""A bill that is well away from what its vendor billed before: "$1,840.00. The last four were between $1,190.00 and $1,260.00."

It is a note, never a hold: it changes nothing about what is listed, held, added up or in which order, and it calls
nothing wrong. A note on an ordinary bill teaches people to stop reading it, so it stays silent whenever it isn't sure:

- A bill is compared with the vendor's own earlier ones of the same sort (``_alike``): the same currency, customer,
  account and printed company, none of them a copy, a credit, a pay application or a part of another.
- There have to be ``ENOUGH`` of those, in the last ``LONG_AGO`` days. One that comes after a long gap is a new start.
- How far is far depends on the vendor: the more its bills differ, the further off one has to be (``far``). One whose
  bills are never alike is never "unusual".
- A bill that says itself why it is another amount (a deposit, a yearly fee, two months at once) needs no note.

Mail held as possible payment fraud is neither compared nor compared with, nor is mail that passes it on."""

from __future__ import annotations

import copy
import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any

from controller_inbox import bills, company, fraud, invoices, memo, monthly_bills, vendor_page, vendors
from controller_inbox.actions import received_day
from controller_inbox.config import Settings
from controller_inbox.models import EmailRecord
from controller_inbox.money import fmt_money, parse_amount, symbol_for
from controller_inbox.patterns import when_used
from controller_inbox.store import Store, invoice_key

ENOUGH = 4  # so many earlier bills say what is usual
MOST = 24  # that a bill is compared with, the latest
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
SAME_BILL = 20  # days within which a second bill with the same number, or the same words, is the first again
MOST_READ = 60  # of one vendor's latest emails
MOST_DRAWN = 24
MOST_TEXT = 20_000  # characters of a bill read
NEW_WORDS = 3  # that the earlier bills don't have: it is for something else
_COUNTS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve")

_CHARGES = memo.LRU(8_000)
_VENDORS = memo.LRU(2_000)
_NOTES = memo.LRU(4_000)

# Words by which a bill says that it is another sort than the vendor's usual one, or why it is another amount. A sort
# counts only when the earlier bills don't have it: "a late fee of 1.5% applies" at every bill's foot says nothing.
_MONTH = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_SORTS = {
    "deposit": when_used(r"\b(?:deposit|down[ -]?payment|retainer|mobili[sz]ation|advance(?:\s+payment)?|up[ -]?front|prepa(?:id|yment)|anzahlung|vorauszahlung|acompte)\b", re.I),
    "rest": when_used(r"\b(?:final|remaining|balance\s+(?:of|after|on|for|payment|invoice|due\s+(?:on|after|upon))|close[ -]?out|completion|progress\s+(?:bill(?:ing)?|payment|invoice)|draw|milestone|retainage|retention|schluss-?rechnung|abschlags\w*|solde)\b", re.I),
    "credit": when_used(r"\b(?:credit(?:ed|s)?(?!\s+card)|refund(?:ed)?|adjust(?:ed|ment|ments)|true[ -]?up|reconcil\w+|rebate|discount(?:ed)?|corrected|revised|replaces|supersedes|gutschrift|nachzahlung|r[eé]gularisation|avoir)\b", re.I),
    "yearly": when_used(r"\b(?:annual(?:ly)?|yearly|per\s+year|(?:12|twelve)[ -]months?|one[ -]year|full\s+year|renewals?|premium|semi[ -]?annual(?:ly)?|six[ -]months?|half[ -]year(?:ly)?|year[ -]?end|common\s+area|cam|jahres\w{3,30}|steuererkl\w{2,12}|annuel(?:le)?s?|cotisation)\b", re.I),
    "quarterly": when_used(r"\b(?:quarter(?:ly)?|(?:three|3)[ -]months?|q[1-4]|quartal\w{0,12}|trimestr\w{1,8})\b", re.I),
    "part": when_used(r"\b(?:part(?:ial)?|instal?lments?|pro[ -]?rat(?:ed?|a|ion)|first\s+month|last\s+month|closed|less\s+(?:\w+\s+)?(?:payments?|paid|deposits?)|already\s+paid)\b", re.I),
    "several": when_used(r"\b(?:(?:two|2|both|double|several|four|4|five|5)[ -](?:months?|weeks?|periods?|bills?|invoices?)|catch(?:es|ing)?[ -]?up|back[ -]?bill\w*|arrears|(?:previous|prior|past[ -]due|unpaid|outstanding)\s+(?:balance|amount|charges)|missed|combined|covers\s+both|[2-9]-days?|" + _MONTH + r"\s{1,3}(?:and|&|\+|und|et)\s{1,3}" + _MONTH + r")\b", re.I),
    "late": when_used(r"\b(?:late\s+(?:fee|charge|payment)|finance\s+charge|penalty|interest\s+charge)\b", re.I),
    "extra": when_used(r"\b(?:sonder\w{3,30}|install(?:ation|ed)|set[ -]?up|one[ -]?(?:time|off)|repairs?|additional|extra|emergency|call[ -]?out|overages?|special|replacement|project|event|upgrad\w+|expan\w+|added|change\s+order|equipment|onboarding|migration|training|audit)\b", re.I),
    "price": when_used(r"\b(?:(?:price|rate|rent|fee)s?\s+(?:increase|change|adjustment)|(?:new|updated|revised)\s+(?:plan|rates?|pricing|prices?|contract|lease|tier|agreement)|increas(?:e|ed)|chang(?:e|ed)\s+(?:to|of|in)\s+(?:your\s+)?(?:plan|rate|service)|downgrad\w+|reduced|no\s+longer)\b", re.I),
}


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
    usual: bool = True  # it can stand for what is usual

    @property
    def ref(self) -> tuple[str, str]:
        return self.id, self.key


def sorts_of(text: str) -> frozenset[str]:
    return frozenset(name for name, words in _SORTS.items() if words.search(text))


_WORD = when_used(r"[^\W\d_]{4,24}")
_NO_WORDS = frozenset(
    "january february march april june july august september october november december sept monday tuesday wednesday thursday friday saturday sunday"
    " hello dear good morning afternoon thanks thank regards sincerely kind best please find attached your from this that with will have been here team invoice bill number"
    " payment payments paid received previous balance amount total subtotal date terms remit account customer customers client clients valued reminder friendly holiday holidays season wishes happy year"
    " questions question contact call email phone reply reference sincerely appreciate business would like know any feel free also hope well below above rechnung danke betrag freundlichen facture merci".split()
)
_BEFORE = when_used(r"\b(?:previous|prior|last|paid|payments?|received|balance\s+forward|brought)\b", re.I)


_ROUND_SUM = when_used(r"[$\u20ac\u00a3]\s?(\d{1,3}(?:,\d{3}){1,3}|\d{1,7})(?![\d.,]*\d)")
_NUMBER = when_used(r"(?<![\w.,$\u20ac\u00a3/-])\d{1,3}(?:,\d{3}){1,2}(?![\d,.]*\d)|(?<![\w.,$\u20ac\u00a3/-])\d{1,6}(?:\.\d{1,2})?(?![\d/]|[.,]\d)")
_SO_MANY = when_used(r"(?<![\w.,$\u20ac\u00a3/-])([2-9]|1[0-2])(?:-day\b|\s(?!(?:days?|weeks?|months?|years?|hours?|minutes?|business|calendar|working|of|to|and|or|p\.?m|a\.?m|" + _MONTH + r")\b)[^\W\d_]{3,})", re.I)


def words_of(text: str) -> frozenset[str]:
    return frozenset(word for word in map(str.casefold, _WORD.findall(text[:MOST_TEXT])) if word not in _NO_WORDS)


def parts_of(text: str, amount: float) -> frozenset[float]:
    """The sums a bill names that make it up: "Monthly service $95.00, wasp nest removal $140.00". Not what was billed or
    paid before."""
    found = set()
    for line in re.split(r"\n|(?<=[.!?])\s", text[:MOST_TEXT]):
        if not _BEFORE.search(line):
            found |= {float(sum_) for said in [*bills._CENTS.findall(line), *_ROUND_SUM.findall(line)] if (sum_ := parse_amount(said)) is not None and 0 < sum_ < amount}
    return frozenset(found)


def numbers_of(text: str) -> frozenset[float]:
    return frozenset(float(one.replace(",", "")) for one in _NUMBER.findall(text[:MOST_TEXT])[:400])


def counts_of(text: str) -> frozenset[int]:
    return frozenset(int(one) for one in _SO_MANY.findall(text[:MOST_TEXT]))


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


def _again(one: Charge, first: Charge) -> bool:
    """Whether a later bill is ``first`` again, or takes its place."""
    if one.number and first.number:
        return invoice_key(first.number) in one.replaces or invoice_key(one.number) == invoice_key(first.number) and (one.amount == first.amount or (one.day - first.day).days <= SAME_BILL)
    return bool(one.said) and one.said == first.said and one.amount == first.amount and (one.day - first.day).days <= SAME_BILL


def _alike(bill: Charge, other: Charge) -> bool:
    return (
        other.usual and other.currency == bill.currency and other.prints == bill.prints and not (bill.account and other.account and bill.account != other.account)
        and not invoices.other_customer(other.customer, bill.customer)
    )


def before(bill: Charge, every: Iterable[Charge]) -> list[Charge]:
    """The earlier bills one is to be compared with, the latest first and each once: a corrected bill stands for the one
    it corrects. None of the same bill sent before."""
    found: list[Charge] = []
    for one in sorted(every, key=lambda one: (one.day, one.received_at, one.key), reverse=True):
        if one.id == bill.id or (one.day, one.received_at) >= (bill.day, bill.received_at) or (bill.day - one.day).days > LONG_AGO:
            continue
        if _alike(bill, one) and not _again(bill, one) and not any(_again(later, one) for later in found):
            found.append(one)
    return found


def compared(bill: Charge, every: Iterable[Charge]) -> list[Charge]:
    """The earlier bills that ``bill`` is well away from, the latest first; [] when it is as usual, or that can't be told."""
    if bill.amount <= 0 or not bill.usual:
        return []
    earlier = before(bill, every)
    if len(earlier) < ENOUGH:
        return []
    earlier = earlier[:MOST]
    apart = sorted((later.day - one.day).days for later, one in zip(earlier, earlier[1:]))
    if (bill.day - earlier[0].day).days > max(NEW_START, 3 * apart[len(apart) // 2]):
        return []
    if _says_why(bill, earlier):
        return []
    if _is_far(bill, earlier):
        return [] if _more_of_the_same(bill, earlier) else earlier
    # One earlier bill of a steady vendor that was itself far off (a slip, once) doesn't make another one usual, unless
    # it was about this much.
    if len(earlier) >= MANY_BUT_ONE:
        for one in (max(earlier, key=lambda one: one.amount), min(earlier, key=lambda one: one.amount)):
            rest = [other for other in earlier if other is not one]
            if not 1 / STEADY < one.amount / bill.amount < STEADY and _differ(rest) <= HARDLY and _is_far(one, rest) and _is_far(bill, rest):
                return [] if _more_of_the_same(bill, rest) else rest
    return []


def _differ(earlier: list[Charge]) -> float:
    amounts = [one.amount for one in earlier]
    return max(amounts) / min(amounts)


def _more_of_the_same(bill: Charge, earlier: list[Charge]) -> bool:
    """Whether a bill says that it is for more, or fewer, of the usual thing: "9 permits at $110.00" at the price of the
    bills before, or "2 private offices" for twice the usual. Not for very many more from a vendor whose bills hardly
    differ: three times the hours is a thing to ask about."""
    middle = sorted(one.amount for one in earlier)[len(earlier) // 2]
    if any(abs(bill.amount - count * middle) <= 0.02 * bill.amount and sum(count in one.counts for one in earlier) * 2 < len(earlier) for count in bill.counts):
        return True
    if sum(bill.amount in one.parts for one in earlier) * 2 >= len(earlier):
        return True  # one of them
    if _differ(earlier) <= HARDLY and bill.amount >= SO_MANY_MORE * max(one.amount for one in earlier):
        return False
    whole = [bill.amount, *(part for part in bill.parts if part >= bill.amount / 1.3)]  # before tax, or shipping
    return any(
        sum(price in one.parts or price == one.amount for one in earlier) * 2 >= len(earlier) and any(abs(price * number - total) <= 0.005 * total for number in bill.numbers for total in whole if price != total)
        for price in bill.parts
    )


def _says_why(bill: Charge, earlier: list[Charge]) -> bool:
    """Whether a bill says itself why it isn't for the usual amount: it is of another sort than most of the earlier ones,
    the usual amount is one of the sums that make it up, or it is for something they never named."""
    if any(sum(sort in one.sorts for one in earlier) * 2 < len(earlier) for sort in bill.sorts):
        return True
    # The usual sum, and another that with it comes to the total: "Monthly service $95.00, wasp nest removal $140.00".
    for part in bill.parts:
        rest = [bill.amount - part, bill.amount / 1.3 - part]
        if any(abs(part - one.amount) <= one.amount * 0.02 for one in earlier) and any(rest[1] <= other <= rest[0] * 1.005 for other in (*(bill.parts - {part}), sum(bill.parts) - part)):
            return True
    new = _new_words(bill, earlier)
    each = sorted(_new_words(one, [other for other in earlier if other is not one]) for one in earlier[:7])
    typical = each[len(each) // 2]
    if typical == 0:
        return new >= NEW_WORDS - 1
    # A vendor that words each bill anew says nothing by that; but one with few bills, each for another job, has no usual.
    return new >= NEW_WORDS and new > 2 * typical or new >= NEW_WORDS - 1 and len(earlier) < MANY_BUT_ONE and _differ(earlier) > HARDLY


def _new_words(bill: Charge, others: list[Charge]) -> int:
    return len(bill.words.difference(*(one.words for one in others)))


def _is_far(bill: Charge, earlier: list[Charge]) -> bool:
    amounts = [one.amount for one in earlier]
    low, high = min(amounts), max(amounts)
    times = far(low, high, year=(bill.day - earlier[-1].day).days >= A_YEAR, many=len(earlier) >= MANY)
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
    key = (email.id, hash(monthly_bills._print_of(email)), frozenset(ours), str(settings.tz))
    return _CHARGES.get_or(key, lambda: _read(store, settings, email, near, ours, sent))


def _read(store: Store, settings: Settings, email: EmailRecord, near: Any, ours: Collection[str], sent: Collection[str]) -> tuple[tuple[str, Charge], ...]:
    came = received_day(email.received_at, settings.tz, fallback=date.min)
    own, found = bills._brought(store, email, came, near=near)
    out = []
    for one in found:
        if not one.amount:
            continue
        bill = bills._bill(own, one, came, came, settings, ours, sent)
        text = f"{own.subject or ''}\n{one.text}"
        account = monthly_bills._accounts_in(text[:MOST_TEXT].casefold())
        out.append((bill["vendor_key"], Charge(
            id=email.id, key=one.key, day=came, received_at=email.received_at or "", amount=one.amount, currency=bill["currency"], amount_label=bill["amount_label"], number=one.number,
            prints=vendors.plain(bill["prints"]), customer=bill["_for"], account=one.account or (account.pop() if len(account) == 1 else ""),
            sorts=sorts_of(text[:MOST_TEXT]), words=words_of(text), parts=parts_of(text, one.amount), numbers=numbers_of(text), counts=counts_of(text), said=bill["_sha256"] or bill["_said"], replaces=bill["_replaces"],
            usual=bill["counted"] and one.amount > 0 and not (bill["pay_app"] or bill["_part"] or bill["via"] or bill["caution"] or bill["check"] or bill["_asks"] or bill["_statement"] or _UNSURE.search(bill["note"])),
        )))
    return tuple(out)


def charged(store: Store, settings: Settings, key: str) -> list[Charge]:
    """What one vendor (vendors.py) billed, done or not, of its latest ``MOST_READ`` emails: what you marked "Not a bill" left out."""
    return _of_vendors(store, settings, [key], store.bills_word())[key]


def _of_vendors(store: Store, settings: Settings, keys: Collection[str], word: tuple[str, str]) -> dict[str, list[Charge]]:
    """``charged`` of several, read together. Kept under the database's words (``Store.bills_word``) for as long as they stay."""
    place = (str(store.path), str(settings.tz), settings.mailbox)
    found = {key: _VENDORS.get((*place, word[1], key)) if word[1] else None for key in keys}
    if new := [key for key, kept in found.items() if kept is None]:
        known, ours, near = vendor_page.index(store, settings), company.ours(store, settings), bills.held_near(store)
        ids = {key: [head.id for head in known.of_key.get(key, ()) if head.brings and head.id not in known.passed][:MOST_READ] for key in new}
        emails = store.get_emails([one for some in ids.values() for one in some])
        for key in new:
            found[key] = [one for one_id in ids[key] if one_id in emails for whose, one in _of_email(store, settings, emails[one_id], near, ours, known.sent) if whose == key]
            if word[1]:
                _VENDORS.put((*place, word[1], key), found[key])
    marks = store.bill_marks([one.id for some in found.values() for one in some])
    off = {(email_id, bill) for email_id, marked in marks.items() for bill, mark in marked.items() if mark["mark"] == "not_bill"}
    return {key: [one for one in some if not {one.ref, (one.id, invoices.WHOLE_EMAIL)} & off] for key, some in found.items()}


def attach(store: Store, settings: Settings, rows: Collection[dict[str, Any]], today: date) -> None:
    """Give each bill of Bills to pay its ``unusual``: what is said of its amount, with the earlier bills; None when there
    is nothing to say, as of one held, done, not added up or long past due."""
    done, word = store.done_ids(), store.bills_word()
    ask = []
    for bill in rows:
        bill["unusual"] = None
        if (bill["vendor_key"] and bill["amount"] and bill["counted"] and not (bill["locked"] or bill["mark"] or bill["via"] or bill["pay_app"])
                and bill["group"] != "old" and bill["id"] not in done):
            key = (str(store.path), word, str(settings.tz), settings.mailbox, today, bill["id"], bill["key"], bill["amount"])
            kept = _NOTES.get(key, ask) if word[0] else ask  # ``ask`` itself: not known yet
            if kept is ask:
                ask.append((key, bill))
            else:
                bill["unusual"] = copy.deepcopy(kept)
    every = _of_vendors(store, settings, {bill["vendor_key"] for _key, bill in ask}, word) if ask else {}
    for key, bill in ask:
        theirs = every[bill["vendor_key"]]
        mine = next((one for one in theirs if one.ref == (bill["id"], bill["key"]) and one.amount == bill["amount"]), None)
        bill["unusual"] = said(mine, theirs, today) if mine else None
        if word[0]:
            _NOTES.put(key, copy.deepcopy(bill["unusual"]))


def ready(store: Store, settings: Settings, today: date) -> None:
    """Read the earlier bills once CloseDesk is open, so that Bills to pay opens as quickly the first time."""
    attach(store, settings, [bill for group in bills.board(store, settings, today)["groups"] for bill in group["bills"]], today)


SHOWN = 6


def said(bill: Charge, every: list[Charge], today: date) -> dict[str, Any] | None:
    """What is said of a bill: ``line`` in full, ``before`` for a place where its amount stands already, and the
    earlier bills themselves."""
    earlier = compared(bill, every)
    if not earlier:
        return None
    amounts = [one.amount for one in earlier]
    low, high = (fmt_money(amount, symbol=symbol_for(bill.currency)) for amount in (min(amounts), max(amounts)))
    since = [one for one in before(bill, every)[:MOST] if one.day >= earlier[-1].day]
    left_out = [one for one in since if one not in earlier]
    # Another customer's, another account's: not compared, so not to be counted by the reader either.
    others = any(not _alike(bill, one) and earlier[-1].day <= one.day <= bill.day for one in every if one.id != bill.id)
    say = lambda count: _COUNTS[count] if count < len(_COUNTS) else str(count)  # noqa: E731
    like = " like it" if others else ""
    if left_out:
        many = f"{say(len(earlier)).capitalize()} of the last {say(len(since))}{like}"
        rest, many_before = f"; the other was {left_out[0].amount_label}", f"Of the {len(since)} bills{like} before it, {len(earlier)}"
    else:
        many, rest, many_before = f"The last {say(len(earlier))}{like}", "", f"The {len(earlier)} bills{like} before it"
    return {
        "line": f"{bill.amount_label}. {many} were {f'all {low}' if low == high and not left_out else low if low == high else f'between {low} and {high}'}{rest}.",
        "before": f"{many_before} were {f'all {low}' if low == high and not left_out else low if low == high else f'{low} to {high}'}{rest}",
        "above": bill.amount > max(amounts),
        "earlier": [_drawn(one, today) for one in since[:SHOWN]],
        "more": max(0, len(since) - SHOWN),
    }


def _drawn(one: Charge, today: date) -> dict[str, Any]:
    day = f"{one.day:%b} {one.day.day}" + ("" if one.day.year == today.year else f", {one.day.year}")
    return {"id": one.id, "day": one.day.isoformat(), "day_label": day, "number": one.number, "amount": one.amount, "amount_label": one.amount_label}


def picture(store: Store, settings: Settings, key: str, today: date) -> dict[str, Any] | None:
    """What a vendor billed over time, for its page: the bills, the first first, of the currency of the latest. None when there
    are fewer than three to see."""
    every = [one for one in charged(store, settings, key) if one.usual and one.day <= today]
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
    money = lambda amount: fmt_money(amount, symbol=symbol_for(shown[0].currency))  # noqa: E731
    span = f"all {money(top)}" if low == top else f"from {money(low)} to {money(top)}"
    return {
        "line": f"{'Their last ' + str(len(shown)) if len(once) > len(shown) else str(len(shown))} bills, {points[0]['day_label']} to {points[-1]['day_label']}: {span}.",
        "top": top, "top_label": money(top), "points": points,
        "other_currency": len({one.currency for one in every}) > 1,
    }
