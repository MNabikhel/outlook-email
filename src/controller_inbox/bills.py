"""Bills to pay: the AP invoices not dealt with yet, by the day they are due, with what each week adds up to.

A bill is an email filed as an AP invoice (or bringing one), until it is marked done; an email that brings several
invoices is one bill for each (invoices.py), and each is marked done on its own. CloseDesk can't see what has been
paid, so the page says to mark a bill done once it is, and what was due more than ``OLD_DAYS`` ago is set apart rather
than counted as owed. One that is no bill at all (a receipt, a quote, an invoice of our own) is taken off with "Not a
bill" and listed last, from where it can be put back.

What the totals leave out, and the page says so on the bill: mail held as possible payment fraud (listed on its own),
another copy of a bill already counted (the same invoice number and amount), one that a corrected invoice replaced, an invoice that says nothing is due, and an
invoice that came with a pay application of another amount.
Amounts in different currencies are never added together.

An invoice that prints no due date but does print its terms ("Net 30") is given the day they come to, said as such.
One that a colleague passed on, or dropped in the folder, goes by the vendor's name on the invoice.

A bill says what someone at the user's own company wrote about paying it (pay_word.py). One on hold is in the group
"On hold" whatever its day, with a sum of its own, and in no other total.
"""

from __future__ import annotations

import csv
import hashlib
import io
import pickle
import re
import threading
from collections import Counter, defaultdict
from collections.abc import Callable, Collection
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from decimal import Decimal
from functools import cache
from typing import Any

from controller_inbox import cancelled, company, discounts, fraud, invoices, links, memo, money, now_apart, part_payments, pay_sentences, pay_word, payapp, plain_bills, second_reading, to_pay, trick_shapes, trouble, vendors, who_owes
from controller_inbox.actions import marked_fraud, received_day
from controller_inbox.classify import own_words
from controller_inbox.clock import clock_time, day_words
from controller_inbox.config import Settings
from controller_inbox.documents import read_in_part
from controller_inbox.extract import on_show, parse_due_date, reads_day_first
from controller_inbox.later import day_label
from controller_inbox.models import ActionItem, ActionStatus, DocumentType, EmailRecord, ExtractedFields
from controller_inbox.money import fmt_money, in_figures, symbol_for
from controller_inbox.patterns import when_used
from controller_inbox.reading import names_not_read
from controller_inbox.store import Store, invoice_key
from controller_inbox.to_pay import NOTHING_DUE as _NOTHING_DUE  # noqa: F401
from controller_inbox.to_pay import nothing_due as _nothing_due  # noqa: F401

# Due longer ago than this (or, with no due date, received longer ago than twice this): most likely paid already.
OLD_DAYS = 30
DROPPED = "Dropped file"  # the sender of a file dropped in the folder on its own (folder_mail)
GROUPS = (
    ("overdue", "Overdue"),
    ("this_week", "This week"),
    ("next_week", "Next week"),
    ("after", "After that"),
    ("undated", "No due date"),
    ("hold", "On hold"),
    ("old", f"Due more than {OLD_DAYS} days ago"),
)

APART = ("hold", "old")  # not in the total owed: each has its own sum

# Its email came with a reading of Outlook that isn't through (``fraud.not_checked_yet``): it may be held by the end of it.
UNCHECKED = f"Not checked for payment fraud yet: {fraud.STILL_CHECKING}. Don't pay it before that is done"
# Or with one that ended without the rest of the mail (``outlook_sync.part_read``): by your disconnecting, or because Outlook
# wouldn't hand it over.
PART_READ = "Compared only with the mail that was here when you disconnected Outlook: check a vendor you don't know by phone"
PART_READ_GAPS = "Compared only with the mail Outlook handed over, not with all of it: check a vendor you don't know by phone"
WARNED = "A held email names this invoice: don't use bank details from it"
# A colleague's copy of an email held as possible payment fraud: what it asks to be paid is what the held one asks.
PASSES_HELD = "It passes on an email held as possible payment fraud: not added up"
# A vendor's "when is this paid?" about an invoice that isn't here: what they say is owed is not lost.
ONLY_ASKED = "They ask when it is paid, and this email doesn't bring the invoice"
DIFFERENT_AMOUNT = "Same invoice number as another bill, with a different amount"
SAME_NUMBER = "Same number as another bill: check"
ONE_COUNTED = "Another copy, counted once"
COPY_OF_DONE = "Another copy of one you marked done: not added up"
# In every note that says a bill may be paid already: nothing is to hurry it.
CHECK_PAID = "check it isn't paid already"
REPLACES = "says it replaces this one"
# Of one that came after you marked the other done: it is added up, as it may ask for the money again.
CAME_AFTER_DONE = "You marked an email with this invoice number done: check it isn't paid already"
MARKS = ("done", "not_bill")
MOST_FOR_NAME = 20_000  # characters of an invoice read for whose it is
_FROM_A_VENDOR = {DocumentType.AP_INVOICE, DocumentType.CREDIT_MEMO, DocumentType.VENDOR_STATEMENT, DocumentType.PURCHASE_ORDER}
# What the total leaves out: each bill says which it is.
# A total written as a credit: listed, as it may need entering, and never added to what is owed.
IS_CREDIT = "It reads as a credit, not money to pay: not added up"
NOT_YET = "Not added up yet"
# The email that only says an invoice is cancelled.
IS_CANCELLED = "It says this invoice is cancelled: not added up"
# A statement in words only adds up what their invoices already say: listed, and never added on top of them.
IS_STATEMENT = "A statement of what they say you owe: not added up with their invoices"
_CALLS_ITSELF_STATEMENT = when_used(r"(?i)\bstatement\s+of\s+(?:your\s+)?account\b|\baccount\s+statement\b|\byour\s+(?:monthly\s+)?statement\b|\bstatement\s+is\s+attached\b")
UNCOUNTED = "another copy of a bill, or one that says nothing is due"
UNCOUNTED_WITH_REPLACED = "another copy of a bill, one that a corrected invoice replaces, or one that says nothing is due"
UNCOUNTED_WITH_PAY_APPS = "another copy of a bill, one that a newer pay app replaces or that came with a pay app, or one that says nothing is due"
# A word with a figure in it, looked for from its start only.
_NUMBERED_WORD = when_used(r"(?<![\w/-])[\w/-]*\d[\w/-]*")
# An invoice number with letters at its end, as ``invoice_key`` writes it, and what it is without them.
# A corrected invoice may keep the number and add an ending: "-R", "A", "-R2", "Rev 2", and "-R-R" when corrected again.
_WITH_ENDING = when_used(r"(.*\d)(?:-?(?:(?:r|rev)-?\d{1,2}|[a-z]{1,3})){1,3}")
# A sentence that says money came in ("We received your payment of $400.00", "Less deposit paid: $400.00"), and one
# that only asks for it or supposes it.
_CAME_IN = when_used(r"\b(?:received|paid|less\s+(?:payment|deposit)|thank(?:s|\s+you)\s+for\s+(?:your|the)\s+(?:\w{1,20}\s+)?payment)\b", re.I)
_NOT_IN = when_used(r"\b(?:if|not|once|when|until|unless|will|should|please|to\s+be)\b|n't\b|\?", re.I)
# A figure with cents, written either way: "1,400.00", "1.400,00", "1 400,00", "400,00".
_CENTS = when_used(r"(?<![\d.,])(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+,\d\d|\d{1,3}(?:\.\d{3})+,\d\d|\d[\d,]*\.\d\d|\d+,\d\d)(?![.,]?\d)")
# "CORRECTED INVOICE", "Revised invoice TC-20431", "Invoice TC-20431 (corrected)": the invoice that takes another's place.
_CORRECTED = when_used(
    r"\b(?:corrected|revised|amended)\s+(?:copy\s+of\s+(?:the\s+|our\s+)?)?(?:invoice|bill)\b(?!\s+(?:is|was|will|to\s+follow|follows|on\s+request))"
    r"|\b(?:invoice|bill)\s+(?:(?:no\.?|number|#)\s{0,3})?[\w-]{0,30}\d[\w-]{0,30}\s{0,3}[-,(]{0,2}\s{0,3}(?:corrected|revised|amended)\b"
    r"|\b(?:replaces|supersedes)\s+(?:(?:no\.?|\#)\s{0,3})?(?!(?:po|so|wo)-?\d)[a-z]{0,4}-?\d{3}|\b(?:replaces|supersedes|in\s+place\s+of|to\s+replace)\s+(?:the\s+|our\s+|your\s+)?(?:\w{1,20}\s+){0,2}?(?:invoice|bill|one|copy|version)\b",
    re.I,
)
_SAYS_CORRECTED = when_used(r"corrected|revised|amended", re.I)
# One that is asked for, promised or ruled out: "if you need a corrected invoice", "this is not a corrected invoice".
_NOT_YET = when_used(r"\b(?:if|when|once|unless|until|not|never|no|need\w*|request\w*|require\w*|will|would|can|could|should|may|ask\w*|wait\w*|any)\b|n't\b|\?", re.I)
_RETAINAGE = when_used(r"\b(?:retainage|retention)\b", re.I)
# The number in "this invoice replaces HS-4042": the one whose place it takes.
_REPLACES = when_used(
    r"\b(?:replaces|supersedes|in\s+place\s+of|to\s+replace)\s+(?:(?:the|our|your)\s+)?(?:(?:original|earlier|previous|cancell?ed)\s+)?"
    r"(?:(?:invoice|bill)\s+)?(?:(?:number\b|\#)\s{0,3})?((?<![\w-])[a-z]{0,8}-?\d[\w-]{1,30})",
    re.I,
)
# A sentence that may say so of any number, however short: enough for a warning, not to take a bill off the total.
_IN_PLACE_OF = when_used(r"\b(?:replac(?:es?|ed|ing|ement)|supersed(?:es?|ed|ing)|in\s+(?:place|lieu)\s+of|instead\s+of|correct(?:s|ed|ion|ing))\b", re.I)
MOST_SET_ASIDE = 50  # how many of those taken off are listed
LATELY_DAYS = 14  # how far back the bills marked done are listed, to put one back
MOST_LATELY = 20

# "Amount due: $0.00", "Balance due 0.00": a receipt, or an invoice already paid.


# The page as it was worked out last (and for one email that is done), and what each email brought to it, each under the
# word the database had then (``Store.bills_word``): any change to the mail, a mark or a setting makes the page another's,
# and one to the mail or a setting also what it was made from.
_BOARDS = memo.LRU(12)
_SHARED = memo.LRU(2)
_NEAR = memo.LRU(2)
_COPIES = memo.LRU(4)
_LATELY = memo.LRU(4)
_ONE_BILL = memo.LRU(8_000)
_WORKING = threading.RLock()


def board(store: Store, settings: Settings, today: date, *, also: EmailRecord | None = None, only: set[str] | None = None) -> dict[str, Any]:
    """``_board``, which says what is in it, kept until something it goes by changes: the mail, what you marked, the
    settings or the day. The caller's own to change."""
    found = _kept(store, settings, today, also, only)
    del found["apart"], found["from"], found["leaving"]
    _as_it_stands(store, [*(bill for group in found["groups"] for bill in group["bills"]), *found["extra"]])
    return found


def _as_it_stands(store: Store, bills: list[dict[str, Any]]) -> None:
    """What of a bill no change of the mail or of a mark tells, looked up for each page: ``unchecked``, and ``in_run``, the
    open payment run it is in, or 0 (pay_run.py)."""
    unchecked, runs = said_unchecked(store, {bill["id"] for bill in bills}), in_runs(store) if bills else {}
    for bill in bills:
        bill["unchecked"], bill["in_run"] = unchecked.get(bill["id"], ""), runs.get((bill["id"], bill["key"]), 0)


def in_runs(store: Store) -> dict[tuple[str, str], int]:
    """The open payment run each bill is in, by its email and which bill of it."""
    return {(one["email_id"], one["bill"]): run["n"] for run in store.pay_runs("open") for one in run["bills"]}


def said_unchecked(store: Store, ids: Collection[str]) -> dict[str, str]:
    """What to say of a bill whose email isn't checked for payment fraud against all your mail, for those of ``ids`` that
    aren't. Never kept: it goes by how far the reading of Outlook is, not by the mail that is here."""
    from controller_inbox import outlook_sync

    if not ids or not store.get_state(outlook_sync.READING_KEY):
        return {}
    waiting = fraud.unchecked_among(store, ids)
    ended = outlook_sync.part_read(store)
    part = [one for one, email in store.get_emails(list(ids), brief=True).items() if ended.has(email)] if ended else ()
    return {**dict.fromkeys(part, PART_READ if ended and ended.disconnected else PART_READ_GAPS), **dict.fromkeys(waiting, UNCHECKED)}


def run_said(n: int) -> str:
    """Of a bill in an open payment run, wherever it is shown; "" for one in none."""
    return f"In payment run {n}, not paid yet" if n else ""


def leaving(store: Store, settings: Settings, email_id: str, today: date) -> int:
    """How many bills are no longer to pay once this email is marked done."""
    return _kept(store, settings, today)["leaving"].get(email_id, 0)


def taken_off(store: Store, settings: Settings, today: date) -> list[dict[str, Any]]:
    """The bills marked done or not a bill on their own, of emails that aren't done: every one of them."""
    return _kept(store, settings, today)["apart"]


class _OnePage:
    """The store, as the bills of one page ask it: which bills you said are different ones is read once for all of them."""

    def __init__(self, store: Store):
        self._store, self._different = store, store.different_answers()

    def different_bills(self, email_id: str) -> Collection[str]:
        return self._different.get(email_id, frozenset())

    def __getattr__(self, name: str) -> Any:
        return getattr(self._store, name)


def of_the_mail(store: Store, settings: Settings, today: date) -> dict[str, Any]:
    """What ``_board`` worked out from the mail alone (``shared``), for whoever works out more bills beside it. Marks, tasks
    and what is done are never in it. One of the caller's own when it can't be told whether the mail changed."""
    mail = store.bills_word()[1]
    now = (str(store.path), today, company.ours(store, settings), str(settings.tz), settings.model_dump_json())
    return _SHARED.get_or((mail, now), dict) if mail else {}


def _kept(store: Store, settings: Settings, today: date, also: EmailRecord | None = None, only: set[str] | None = None) -> dict[str, Any]:
    word, mail = store.bills_word()  # before it is worked out: what changes meanwhile is for the next one
    settings = settings.model_copy()  # so is another time zone chosen meanwhile: this page is all in one
    ours = company.ours(store, settings)
    now = (str(store.path), today, ours, str(settings.tz), settings.model_dump_json())
    key = (word, now, also.id if also is not None else None, frozenset(only) if only is not None else None)
    kept = _BOARDS.get(key) if word else None
    if kept is None:
        with _WORKING:  # two pages asking at once wait for one answer
            kept = _BOARDS.get(key) if word else None
            if kept is None:
                shared = _SHARED.get_or((mail, now), dict) if word else {}
                kept = pickle.dumps(_board(store, settings, today, also, only, ours, shared, mail), pickle.HIGHEST_PROTOCOL)
                if word:
                    _BOARDS.put(key, kept)
    return pickle.loads(kept)


def _board(store: Store, settings: Settings, today: date, also: EmailRecord | None, only: set[str] | None, ours: Collection[str], shared: dict[str, Any], mail: str) -> dict[str, Any]:
    """The page: its groups (each with its bills, first due first, and what they add up to), the bills held as
    possible fraud, the total owed (what is long past due isn't in it), and what was taken off. ``also``: an
    email whose bills are wanted as well when it is done (``paying``), listed apart. ``only``: from these emails
    alone. ``shared``: what is the same for every ``also``, kept for as long as the mail stays as it is."""
    from controller_inbox.actions import received_day

    ids = dict.fromkeys(email_id for email_id in store.unpaid_invoice_ids() if only is None or email_id in only)
    # Held mail that names an invoice is shown too, whatever it is filed as: "our bank details changed" about a bill
    # here is the reason not to pay it as that email says.
    open_held = store.list_emails(held=True, done=False, limit=-1, brief=True)
    warnings = [email for email in open_held if email.extracted.primary_invoice and email.id not in ids]
    # Marking a held email done doesn't make it safe: what it says of a bill here is still not to be followed.
    done_held = store.list_emails(held=True, done=True, limit=-1, brief=True)
    put_aside = [email for email in done_held if email.extracted.primary_invoice]
    away = store.later_days()
    coded = store.cost_codings_for(list(ids))
    marks = store.bill_marks(list(ids))
    found_since = now_apart.said(store)
    bills: list[dict[str, Any]] = []
    dealt: list[dict[str, Any]] = []  # marked done one by one, of emails that bring another
    aside: list[dict[str, Any]] = []
    held = [_held_bill(email, received_day(email.received_at, settings.tz, fallback=today), today, settings) for email in warnings]
    near = held_near(store)
    extra: list[dict[str, Any]] = []  # of an email marked done
    sent = vendors.sending(store, mail)
    if also is not None and also.id not in ids and not fraud.attachments_locked(also):
        received = received_day(also.received_at, settings.tz, fallback=today)
        own, found = _brought(store, also, received, near=near)
        extra = [_bill(own, invoice, received, today, settings, ours, sent) for invoice in found]
    brought = shared.setdefault("brought", {})
    brought.update(_bring(store, settings, [email_id for email_id in ids if email_id not in brought], today, near, ours, sent))
    locked = [email for email_id in ids if (email := brought.get(email_id, (None, ()))[0]) is not None]
    held += [_held_bill(email, received_day(email.received_at, settings.tz, fallback=today), today, settings) for email in locked]
    for email_id in ids:
        marked = marks.get(email_id, {})
        for kept in brought.get(email_id, (None, ()))[1]:
            bill = dict(kept)  # what is made of it below is this page's
            bill["later"] = day_label(date.fromisoformat(away[email_id]), today) if email_id in away else ""
            bill["codes"] = [item.get("code", "") for item in coded.get(email_id, {}).get("codes", [])]
            bill["codes_status"] = coded[email_id].get("status", "") if bill["codes"] else ""
            mark = marked.get(bill["key"]) or marked.get(invoices.WHOLE_EMAIL) or {}
            bill["mark"], bill["marked_at"] = mark.get("mark", ""), mark.get("at", "")
            if not mark and (more := now_apart.says(found_since.get(email_id, {}).get(bill["key"]), marked)):
                bill["_says"] = ". ".join(part for part in (bill["_says"], more) if part)
            {"done": dealt, "not_bill": aside}.get(mark.get("mark"), bills).append(bill)
    for email_id in [email_id for email_id, (_held, kept) in brought.items() if any(bill.get("_short") for bill in kept)]:
        del brought[email_id]  # what it lists goes by your marks too (as_it_came), which this isn't kept by
    every = payapp.known(store, settings, near=near)
    store = _OnePage(store)
    done = _mark_copies(store, bills, dealt, ours, shared)
    _mark_alike(store, settings, bills, dealt, today, ours, near=near, shared=shared)
    # What later mail says of a bill, asked for once and only if a bill wants it.
    spoken = cache(lambda: shared.get("spoken") or shared.setdefault("spoken", _Spoken.of(store.emails_speaking_of((*cancelled.WORDS, "received", "thank you for your payment"), subject=True))))
    _mark_rests_with_no_number(store, settings, bills, today, spoken, near=near, shared=shared)
    _mark_pay_apps(bills, every, done={*store.done_as([one.email_id for one in every])} | {bill["id"] for bill in dealt})
    # What was marked done and is the same bill, or an older one of it: a hold on it is on this one too.
    gone = _marked_done(store, settings, [email_id for email_id in _same_app_done(store, bills, every) | done if email_id not in ids and (also is None or email_id != also.id)], today, near=near, shared=shared)
    _mark_done_copies(store, bills, [*dealt, *gone])
    _mark_behind_not_bills(store, bills, aside)
    _keep_earlier_day(store, [*bills, *dealt, *extra], [*dealt, *gone], every, today)
    _give_asked_day([*bills, *dealt, *extra], today)
    _leave_out_statements(bills)
    _say_copies(bills)
    _mark_kin(store, [*bills, *dealt, *extra, *gone], every)
    _mark_asked_of_held(bills, [*warnings, *put_aside, *locked])
    said = pay_word.attach(store, settings, bills, today, dealt=[*dealt, *aside, *extra], gone=gone, near=near, shared=shared, ours=ours)
    for bill in bills:
        if bill["_beside"] is not None and bill["_beside"]["hold"] and not bill["hold"]:
            bill["note"] += ". That one is on hold"
        if bill["hold"]:
            bill["group"] = "hold"
        bill["no_ok"] = said["any_ok"] and not bill["hold"] and not bill["ok"] and is_owed(bill)
    _say_cancelled(store, settings, bills, today, spoken)
    _say_received(store, settings, bills, today, spoken, shared.setdefault("figures", {}))
    leaves = _leaving(store, bills)
    counted = {(bill["id"], bill["key"]): bill for bill in bills}
    for bill in bills:
        first = counted.get(bill["_copy_of"])
        bill["done_copy"] = bill["_done_copy"][:2] if bill["_done_copy"] and bill["_done_copy"][2] == COPY_OF_DONE else None
        if first and not bill["done_copy"] and first["_done_copy"] and first["_done_copy"][2] == COPY_OF_DONE:
            bill["done_copy"] = first["_done_copy"][:2]
        bill["copy_of"] = {"id": first["id"], "vendor": first["vendor"], "vendor_key": first["vendor_key"]} if first else None
    # Whose each is, said only when two customers are billed: a company's own bills all name the company.
    named = {bill["_for"] for bill in (*bills, *dealt, *aside, *extra) if bill["_for"]}
    several = any(invoices.other_customer(one, two) for one in named for two in named)
    scams = [*warnings, *put_aside, *locked]
    doubted = {number for email in scams for number in ([email.extracted.primary_invoice] + (email.extracted.invoice_numbers if email.extracted.several else [])) if number}
    keys, named = {invoice_key(number) for number in doubted} - {""}, [cancelled.pattern(number) for number in doubted if len(number) >= 3]
    for bill in bills:
        bill["warned"] = _names_doubted(bill, keys, named)
    for bill in [*bills, *dealt, *aside, *held, *extra]:
        bill["billed_to"] = bill.get("_for", "") if several else ""
        if bill["_says"] not in bill["note"]:  # another note took its place: it is still so
            bill["note"] = ". ".join(part for part in (bill["note"], bill["_says"]) if part)
        for name in [name for name in bill if name.startswith("_")]:
            bill.pop(name)  # only to tell copies by, and what is written about it
    _say_which([*bills, *dealt, *aside], settings, today)
    _no_hurry(store, [*bills, *dealt, *aside, *held, *extra], [*open_held, *done_held, *locked])
    groups = []
    for key, label in GROUPS:
        rows = sorted((bill for bill in bills if bill["group"] == key), key=lambda bill: (bill["due"] or "9999", bill["vendor"].lower(), bill["received_at"]))
        groups.append({"key": key, "label": label, "bills": rows, "totals": totals(rows), "count": len(rows), "owed": sum(1 for bill in rows if bill["counted"])})
    owed = [bill for bill in bills if bill["group"] not in APART]
    on_hold = next(group for group in groups if group["key"] == "hold")
    return {
        "groups": groups,
        "held": sorted(held, key=lambda bill: bill["received_at"], reverse=True),
        # Taken off the list one by one, the last first: what is no bill, and done bills of emails with more to pay.
        "retainage": payapp.retainage(every, today),
        "off": sorted([*aside, *dealt], key=lambda bill: bill["marked_at"], reverse=True)[:MOST_SET_ASIDE],
        "on_hold": {"count": on_hold["owed"], "totals": on_hold["totals"]},
        # What a colleague asked to hold without it being clear which bill is meant.
        "asks": said["asks"],
        # What is marked off on its own, of every email here: ``paying`` finds its bills there.
        "apart": [*dealt, *aside],
        "from": sorted(ids),
        "leaving": leaves,
        "extra": [*extra, *(bill for bill in (*dealt, *aside) if also is not None and bill["id"] == also.id)],
        "totals": totals(owed),
        "count": len(owed),
        "discounts": _open_discounts(bills),
        "old": sum(1 for bill in bills if bill["group"] == "old"),
        # Those "Mark all done" takes: not one you put away until later (services.clear_old_bills).
        "old_to_clear": sum(1 for bill in bills if bill["group"] == "old" and not bill["later"]),
        "uncounted": sum(1 for bill in owed if not bill["counted"]),
        "uncounted_said": ("one to check first, " if any(bill["to_check"] for bill in owed) else "") + ("one that is part paid, " if any(bill["replaced"].startswith("part paid") for bill in owed) else "") + ("a cancelled one, " if any(bill["note"].startswith(IS_CANCELLED) for bill in owed) else "") + ("a credit, " if any(bill["note"].startswith(IS_CREDIT) for bill in owed) else "") + ("a statement of account, " if any(bill["note"].startswith(IS_STATEMENT) for bill in owed) else "") + (UNCOUNTED_WITH_PAY_APPS if any(bill["pay_app"] for bill in owed) else UNCOUNTED_WITH_REPLACED if any(bill["replaced"] for bill in owed) else UNCOUNTED),
        "no_amount": sum(1 for bill in owed if bill["counted"] and bill["amount"] is None),
    }


def _bring(store: Store, settings: Settings, ids: list[str], today: date, near: Any, ours: Collection[str], sent: Collection[str]) -> dict[str, tuple[EmailRecord | None, list[dict[str, Any]]]]:
    """What each of these emails brings to the page, before any mark: the email when it is held as possible payment fraud,
    and its bills else (none, when it only writes about an invoice that has its own email)."""
    from controller_inbox.actions import received_day
    from controller_inbox.pipeline import entered_elsewhere, only_asks_when_paid

    emails = store.get_emails(ids)
    # The ones that bring no invoice file: a reply about an invoice that has its own email is no bill.
    bare = [email.id for email in emails.values() if not any(att.document_type == DocumentType.AP_INVOICE for att in email.attachments)]
    heads = {head.id: head for head in store.email_heads(bare)}
    out: dict[str, tuple[EmailRecord | None, list[dict[str, Any]]]] = {}

    for email in emails.values():
        if fraud.attachments_locked(email):
            out[email.id] = email, []
            continue
        rows = out.setdefault(email.id, (None, []))[1]
        received = received_day(email.received_at, settings.tz, fallback=today)
        own, found = _brought(store, email, received, near=near)
        asks = False
        if email.id in heads:
            try:
                if entered_elsewhere(store, email, head=heads[email.id]) or _says_paid(store, email, ours):
                    continue
                asks = only_asks_when_paid(email)
            except Exception as exc:
                trouble.in_one_email(email.id, exc)
                found = [in_short(one) for one in found]
        for invoice in found:
            bill = _bill(own, invoice, received, today, settings, ours, sent)
            if len(found) == 1:
                bill["file"] = ""  # its email's subject says it; of several, the file does
            if asks:
                bill["note"] = ". ".join(part for part in (bill["note"], ONLY_ASKED) if part)
                bill["_asks"] = True
            rows.append(bill)
    return out


# --- An email that can't be read again -------------------------------------------------------------------------------

# One email whose words can't be gone through, for whatever reason, takes no page with it. Each of its bills is listed under
# the key it always had, so what you marked or held stays with it and its buttons work, and says so. ``_brought`` and
# ``_bill`` see to it, for every page and every button.
NOT_READ_AGAIN = "CloseDesk couldn't go through this bill's words again: open it to check"


def emptied(email: EmailRecord) -> EmailRecord:
    """The email with none of its words: who sent it and when is all that is gone by."""
    return replace(email, subject="", body_text="", body_preview="", attachments=[])


def in_short(invoice: invoices.Invoice) -> invoices.Invoice:
    """An invoice with none of its words, only its file's name. It never has an amount: the words may have said that it is
    paid, corrected or for nothing."""
    file = replace(invoice.file, extracted_text="", extracted_fields=ExtractedFields(), classification_reasons=[]) if invoice.file is not None else None
    fields = ExtractedFields(invoice_numbers=[invoice.number] if invoice.number else [])
    return replace(invoice, file=file, fields=fields, text="", amount=None, due_note="", other_total=None, unclear="", holds="", not_again=True)


def as_it_came(store: Store, email: EmailRecord, own: EmailRecord | None) -> list[invoices.Invoice]:
    """The invoices of an email that can't be read again, from what was read of it when it came: its files, their numbers and
    days, and what you marked. ``own``: the email without what it has of held mail, or None when even that couldn't be told.

    None has an amount (``in_short``). One that passes on held mail is listed only for what is its own; when it can't be told
    whether it does, only that it is here."""
    from controller_inbox.classify import is_data_file

    kept = own or email
    files = [att for att in kept.attachments if att.document_type == DocumentType.AP_INVOICE and att.extracted_text != fraud.HELD_FILE]
    if own is not None and own is not email and not files and kept.extracted.primary_amount is None:
        return []
    known = [*store.bill_marks([email.id]).get(email.id, {}), *(mark["bill"] for mark in store.pay_marks() if mark["email_id"] == email.id and mark["bill"])]

    def under(base: str) -> list[str]:
        return [key for key in dict.fromkeys(known) if key.startswith((f"{base}#", f"{base}-"))]

    several = kept.extracted.several
    out: list[invoices.Invoice] = []

    def add(base: str, fields: ExtractedFields, apart: list[str], file: Any = None) -> None:
        """The bill under ``base``, or those it holds: the ones it was told ``apart`` into, and any you marked."""
        named = {invoice_key(number): number for number in fields.invoice_numbers} if own is not None else {}
        marked = under(base)
        for key in dict.fromkeys([*(apart or [base]), *marked]):
            part = key != base
            number = named.get(key[len(base) + 1 :], "") if part else fields.primary_invoice or "" if len(named) == 1 else ""
            due = "" if part or marked or own is None else fields.primary_due or ""
            out.append(in_short(invoices.Invoice(key, file if own is not None else None, fields, "", number, None, due)))

    if not files:
        numbers = list(dict.fromkeys(invoice_key(number) for number in kept.extracted.invoice_numbers))
        apart = [] if several < 2 else [f"{invoices.WHOLE_EMAIL}#{number}" for number in numbers] if len(numbers) == several else [f"{invoices.WHOLE_EMAIL}-{n}" for n in range(1, several + 1)]
        add(invoices.WHOLE_EMAIL, kept.extracted, apart)
        return out
    listed: dict[str, Any] = {}
    seen: set[Any] = set()
    # Two files with one number are one invoice: the one you marked, or else the one its total was read from.
    for att in sorted(files, key=lambda att: (not ((att.sha256 or att.id) in known or under(att.sha256 or att.id)), att.extracted_fields.payable is None, is_data_file(att.filename, att.content_type))):
        same = frozenset(invoice_key(number) for number in att.extracted_fields.invoice_numbers)
        if len(same) > 1 and is_data_file(att.filename, att.content_type) or same and same in seen:
            continue  # a list of invoices, or another copy
        seen.add(same)
        listed.setdefault(att.sha256 or att.id, att)
    for att in files:
        if listed.get(key := att.sha256 or att.id) is not att:
            continue
        numbers = list(dict.fromkeys(invoice_key(number) for number in att.extracted_fields.invoice_numbers))
        inside = len(numbers) > 1 and several > len(listed) and not att.extracted_fields.pay_app
        add(key, att.extracted_fields, [f"{key}#{number}" for number in numbers] if inside else [], att)
    return out


def _bill_in_short(email: EmailRecord, invoice: invoices.Invoice, received: date, today: date, settings: Settings, ours: Collection[str], sent: Collection[str]) -> dict[str, Any]:
    """The bill of an invoice ``in_short``, from none of the email's words. It isn't added up: you open it to check."""
    bill = _work_out_bill(emptied(email), invoice, received, today, settings, ours, sent)
    note = ". ".join(part for part in (bill["note"], NOT_READ_AGAIN) if part)
    return bill | {"subject": email.subject or "(no subject)", "note": note, "_says": NOT_READ_AGAIN, "_short": True, "counted": False, "to_check": True}


# A part of it paid, or more still asked for.
_ONLY_PART = when_used(r"\b(?:part(?:ly|ial|ially)?|half|deposit|balance|remain\w*|except)\b|\?", re.I)


# "HP-100 has been paid", "we paid it last week".
_REPLY_SAYS_PAID = when_used(r"\b(?:(?:is|was|has\s+been|have\s+been|been)\s+(?:already\s+|now\s+)?paid|(?:we|i)(?:\s+have|'ve)?\s+(?:already\s+)?paid)\b", re.I)
_REPLY_NOT_PAID = when_used(r"\b(?:not|never|if|once|when|until|unless|yet|should|will)\b|n't\b", re.I)


def _says_paid(store: Store, email: EmailRecord, ours: Collection[str]) -> bool:
    """Whether a colleague's reply with no invoice file only says it is paid: that is no bill. A colleague is someone at
    the user's company; with that unknown, at a domain another email with this invoice number was sent to."""
    subject, own = email.subject or "", own_words(email.body_text or "")
    if not re.match(r"(?i)\s*(?:re|fw|fwd):", subject) or _ONLY_PART.search(own) or who_owes.asks_for_money(own):
        return False
    said = any(not who_owes.still_to_come(own, one) for one in _REPLY_SAYS_PAID.finditer(own))
    if not (who_owes.settled(subject, own) or who_owes.note_says_paid(subject, own, email.sender_name) or said and not _REPLY_NOT_PAID.search(own)):
        return False
    theirs = company.colleague(email, ours)
    if ours or theirs:
        return bool(theirs)
    domain = fraud.domain_of(email.sender_email)
    if not domain or domain in fraud.FREEMAIL:
        return False
    number = email.extracted.primary_invoice
    others = store.email_heads([one for one in (store.find_duplicate_invoices(number, email.id) if number else [])])
    return any(
        fraud.domain_of(head.sender_email) != domain and domain in {fraud.domain_of(address) for address in (head.threading or {}).get("to") or []}
        for head in others
    )


def _mark_asked_of_held(bills: list[dict[str, Any]], held: list[EmailRecord]) -> None:
    """A reminder about an invoice that is held as possible payment fraud, from the address that sent it, is that money
    asked for again: it is not to pay either. From another address it stays: a lookalike may have copied its number."""
    numbers = {(email.sender_email.lower(), invoice_key(number)) for email in held for number in email.extracted.invoice_numbers if number}
    for bill in bills:
        if bill["_asks"] and bill["invoice"] and (bill["vendor_email"].lower(), invoice_key(bill["invoice"])) in numbers:
            bill["counted"] = False
            bill["note"] = "The invoice it asks about is held as possible fraud: not added up"


def _names_doubted(bill: dict[str, Any], doubted: set[str], named: list[re.Pattern[str]]) -> bool:
    """Whether a bill is about an invoice that a held email names (``doubted``, as ``invoice_key`` writes them): it has
    its number, or that number with an ending ("BAD-1A"), says it takes its place, or has no number of its own and names
    it ("Re: Invoice BAD-1")."""
    number = invoice_key(bill["invoice"]) if bill["invoice"] else ""
    if number in doubted or bill["_replaces"] & doubted or number and any(len(one) >= 3 and _made_from(number, one) for one in doubted):
        return True
    words = [bill["_words"]] if not number else [one for one in re.split(r"(?<=[.!?])\s+|\n", bill["_words"]) if _IN_PLACE_OF.search(one)] if named else []
    return any(one.search(said) for said in words for one in named)


def _brought(store: Store, email: EmailRecord, received: date, *, near=None) -> tuple[EmailRecord, list[invoices.Invoice]]:
    """The invoices an email brings to pay, and the email as they were read from. A held email's invoice that a
    colleague forwards is still the held email's: only their own is to pay."""
    own = None
    try:
        own = fraud.as_model_reads(store, email, near=near)
        return own, [one for one in invoices.of_email(own, received) if own is email or one.amount is not None]
    except Exception as exc:
        trouble.in_one_email(email.id, exc)
        return own or email, as_it_came(store, email, own)


def held_near(store: Store) -> fraud.HeldNear:
    """``fraud.held_neighbours``, kept for as long as the mail stays as it is."""
    mail = store.bills_word()[1]
    return _NEAR.get_or((str(store.path), mail), lambda: fraud.held_neighbours(store)) if mail else fraud.held_neighbours(store)


def of_email(store: Store, settings: Settings, email: EmailRecord, today: date) -> list[invoices.Invoice]:
    """The invoices an email brings to pay, marked or not (``services.mark_bill``)."""
    from controller_inbox.actions import received_day

    return _brought(store, email, received_day(email.received_at, settings.tz, fallback=today), near=held_near(store))[1]


def left_to_pay(store: Store, tz: tzinfo, emails: Collection[EmailRecord]) -> dict[str, dict[str, Any]]:
    """What to show of each email with several invoices of which some are marked done or not a bill, in place of the
    figures for all of them: its ``summary``, the ``line`` that starts it, and ``amount``, ``amount_label`` and ``due``
    of those left. Nothing is stored: search and sorting go by what the email says. Emails marked done, and mail held
    as possible payment fraud, aren't in it."""
    from controller_inbox.actions import received_day

    several = {email.id: email for email in emails if email.extracted.several and not fraud.attachments_locked(email)}
    marks = store.bill_marks(list(several)) if several else {}
    done = store.done_ids() if marks else ()
    shown: dict[str, dict[str, Any]] = {}
    for email_id, marked in marks.items():
        email = None if email_id in done else store.get_email(email_id)
        if email is None or fraud.attachments_locked(email):
            continue
        found = _brought(store, email, received_day(email.received_at, tz, fallback=date.today()), near=held_near(store))[1]
        left = [one for one in found if one.key not in marked and invoices.WHOLE_EMAIL not in marked]
        if len(found) < 2 or len(left) == len(found):
            continue
        what = "bills" if email.extracted.pay_app else "invoices"
        amount, label = None, ""
        if left and all(one.amount is not None for one in left):
            sums: dict[str, float] = defaultdict(float)
            for one in left:
                sums[symbol_for(one.fields.currency_of(one.amount))] += one.amount
            label = " + ".join(fmt_money(value, symbol=symbol) for symbol, value in sums.items())
            amount = sum(sums.values()) if len(sums) == 1 else None
        due = min((one.due for one in left if one.due), default="")
        line = f"{len(left)} of {len(found)} {what} to pay" if left else f"{len(found)} {what}, none to pay"
        line = " · ".join(part for part in (line, label, f"{'first due' if len(left) > 1 else 'due'} {day_words(due)}" if due else "") if part)
        # The words it has for all of them give way; anything after them stays.
        whole = email.extracted
        said = " · ".join(part for part in (
            whole.invoice_label, "" if email.amount_unclear else whole.primary_amount_text, f"first due {day_words(email.due_day)}" if email.due_day else "",
        ) if part)
        rest = email.summary[len(said):] if email.summary.startswith(said) else f". {email.summary}" if email.summary else ""
        shown[email_id] = {"summary": line + rest, "was": email.summary, "line": line, "amount": amount, "amount_label": label, "due": due or None}
    return shown


def as_shown(store: Store, tz: tzinfo, emails: list[EmailRecord]) -> list[EmailRecord]:
    """The emails with the summary ``left_to_pay`` gives, as copies: only to show, never to save."""
    left = left_to_pay(store, tz, emails)
    return [replace(email, summary=left[email.id]["summary"]) if email.id in left else email for email in emails]


def as_asked(store: Store, tz: tzinfo, emails: list[EmailRecord], question: str) -> list[EmailRecord]:
    """The emails that bring several invoices, of which ``question`` names some by their number, with those first in the
    summary: the sum and day of each, and whether it is marked done. As copies: only to show, never to save. ``emails``: as they are shown."""
    from controller_inbox.actions import received_day

    asked = {invoice_key(word.strip("/-")) for word in _NUMBERED_WORD.findall(question)} - {None, ""}
    several = [email for email in emails if email.extracted.several and not fraud.attachments_locked(email)] if asked else []
    if not several:
        return emails
    marks, done, said = store.bill_marks([email.id for email in several]), store.done_ids(), {}
    for email in several:
        found = _brought(store, email, received_day(email.received_at, tz, fallback=date.today()), near=held_near(store))[1]
        named = [one for one in found if one.number and invoice_key(one.number) in asked]
        if not named or len(found) < 2:
            continue
        lines = []
        for one in named:
            marked = marks.get(email.id, {})
            mark = "" if email.id in done else (marked.get(one.key) or marked.get(invoices.WHOLE_EMAIL) or {}).get("mark", "")
            state = {"done": "marked done: no longer on Bills to pay", "not_bill": "marked as not a bill"}.get(mark, "")
            lines.append(" · ".join(part for part in (f"Invoice {one.number}", "" if one.unclear else one.amount_text, f"due {day_words(one.due)}" if one.due else "", state) if part))
        whole = f". The whole email: {email.summary}" if len(named) < len(found) else ""
        said[email.id] = "; ".join(lines[:6]) + whole
    return [replace(email, summary=said[email.id]) if email.id in said else email for email in emails]


def of_one(store: Store, settings: Settings, email: EmailRecord, today: date, *, near=None) -> list[dict[str, Any]]:
    """The bills of one email as the page has them, each with its mark: all are "done" when the email is."""
    from controller_inbox.actions import received_day

    received = received_day(email.received_at, settings.tz, fallback=today)
    own, found = _brought(store, email, received, near=near)
    marked, done = store.bill_marks([email.id]).get(email.id, {}), store.done_day(email.id)
    rows, ours, sent = [], company.ours(store, settings) if found else (), vendors.sending(store) if found else ()
    for invoice in found:
        rows.append(_with_mark(_bill(own, invoice, received, today, settings, ours, sent), marked, done))
    return rows


def _with_mark(bill: dict[str, Any], marked: dict[str, dict[str, str]], done: str) -> dict[str, Any]:
    """A bill with what its email's marks say of it: "done" when the email is, since ``done``."""
    mark = marked.get(bill["key"]) or marked.get(invoices.WHOLE_EMAIL) or ({"mark": "done", "at": done} if done else {})
    bill["mark"], bill["marked_at"] = mark.get("mark", ""), mark.get("at", "")
    return bill


def _held_bill(email: EmailRecord, received: date, today: date, settings: Settings) -> dict[str, Any]:
    """A bill held as possible payment fraud, as the held email has it: nothing is worked out from its text.
    One with several invoices has all their numbers and no amount: what was read is their sum, and no one's."""
    fields = email.extracted
    if not fields.several:
        return _bill(email, invoices.Invoice("", None, fields, "", fields.primary_invoice or "", fields.primary_amount, fields.primary_due or ""), received, today, settings)
    numbers = fields.invoice_numbers
    named = ", ".join(numbers[:4]) + (f" and {len(numbers) - 4} more" if len(numbers) > 4 else "")
    bill = _bill(email, invoices.Invoice("", None, fields, "", named, None, ""), received, today, settings)
    bill["note"] = f"It brings {fields.several} invoices"
    return bill


# "Due date: 01/20/2027" on a line of its own. Not an "Original due date:".
_DUE_LINE = when_used(r"(?im)^[ \t]*(?:payment[ \t]+)?due[ \t]+date[ \t]*:[ \t]*(?P<day>[^\n|]{6,30})")
# More than one day is as it should be: parts, or a lower sum for paying early.
_MORE_DAYS = when_used(r"(?i)\b(?:instal+ments?|deposit|stages?|in\s+(?:\w+\s+)?parts|discount|early|balance\s+due\s+(?:on|after|upon))\b|\d\s?%")


def _two_days(invoice: invoices.Invoice, received: date) -> str:
    """What to say of a bill that gives two different due dates."""
    text = on_show(invoice.text)[:20_000]
    found = _DUE_LINE.findall(text)
    if len(found) < 2 or len(invoice.fields.invoice_numbers) > 1 or _MORE_DAYS.search(text) or part_payments.whole(text, received):
        return ""
    day_first = reads_day_first(text, received)
    days = sorted({day for raw in found if (day := parse_due_date(raw.strip(), as_of=received, day_first=day_first))})
    if len(days) < 2:
        return ""
    said = [f"{day:%b} {day.day}" for day in map(date.fromisoformat, days[:3])]
    return f"It gives two due days, {said[0]} and {said[1]}: check which is right" if len(days) == 2 else "It gives several due days: check which is right"


def _bill(email: EmailRecord, invoice: invoices.Invoice, received: date, today: date, settings: Settings, ours: Collection[str] = (), sent: Collection[str] = (), *, bare: bool = False) -> dict[str, Any]:
    """``_work_out_bill``, kept: reading new mail lists every bill again, and nearly all of them are as they were. The key
    is everything it is worked out from, the whole email included, and each caller gets a copy of its own. One whose words
    can't be gone through is ``_bill_in_short``. ``bare``: without its ``_SHOWN_ONLY``, for a caller that shows neither; kept
    apart, so nobody who shows them is given one without."""
    if not invoice.not_again:
        try:
            return _kept_bill(email, invoice, received, today, settings, ours, sent, bare)
        except Exception as exc:
            trouble.in_one_email(email.id, exc)
            invoice = in_short(invoice)
    return _bill_in_short(email, invoice, received, today, settings, ours, sent)


def _kept_bill(email: EmailRecord, invoice: invoices.Invoice, received: date, today: date, settings: Settings, ours: Collection[str], sent: Collection[str], bare: bool) -> dict[str, Any]:
    given = (email, invoice, received, today, settings.model_dump_json(), ours)
    key = hashlib.sha256(pickle.dumps(given, pickle.HIGHEST_PROTOCOL)).digest()
    for its in (key, (key, "bare")) if bare else (key,):
        kept = _ONE_BILL.get(its)
        # Of the domains that write here (``sent``), a bill goes by the few it asked about: a new one elsewhere changes nothing.
        if kept is not None and all((domain in sent) == was for domain, was in kept[0].items()):
            return _as_asked(kept[1], bare)
    asked = _Asked(sent)
    bill = pickle.dumps(_work_out_bill(email, invoice, received, today, settings, ours, asked, bare), pickle.HIGHEST_PROTOCOL)
    _ONE_BILL.put((key, "bare") if bare else key, (asked.answers, bill))
    return _as_asked(bill, bare)


# What takes longest to work out of a bill and is only for showing it.
_SHOWN_ONLY = ("note", "discount")


def _as_asked(kept: bytes, bare: bool) -> dict[str, Any]:
    bill = pickle.loads(kept)
    return {name: value for name, value in bill.items() if name not in _SHOWN_ONLY} if bare else bill


class _Asked:
    """The domains that write here, noting each one asked about and the answer. ``in`` is all it can be asked."""

    def __init__(self, sent: Collection[str]):
        self.sent, self.answers = sent, {}

    def __contains__(self, domain: str) -> bool:
        self.answers[domain] = found = domain in self.sent
        return found


def _work_out_bill(email: EmailRecord, invoice: invoices.Invoice, received: date, today: date, settings: Settings, ours: Collection[str], sent: Collection[str], bare: bool = False) -> dict[str, Any]:
    try:
        day = date.fromisoformat(invoice.due)
    except ValueError:
        day = None
    fields = invoice.fields
    app = invoice.pay_app
    paying = to_pay.answer(invoice.text, invoice.amount, today, pay_app=bool(app), in_words=invoice.file is None)
    credited = paying.credit
    # The email that says an invoice is cancelled, and brings no file: nothing is to be paid by it.
    voided = invoice.file is None and not app and cancelled.takes_back(invoice.number, email.subject or "", email.body_text or "", email.flags)
    # A charge or a fee that may be the trick itself (trick_shapes.py): listed, so it isn't hidden, and not added up.
    scam = trick_shapes.NOT_A_BILL & set(email.flags)
    if credited or voided or scam:
        day = None  # nothing is to be paid by it
    settled = paying.settled
    # A statement's sum is due on no one day, which its note says already.
    asked = None if day or credited or voided or scam or invoice.due_note or fraud.attachments_locked(email) else _asked_day(email, invoice.key, received)
    locked = fraud.attachments_locked(email)
    sender = email.sender_name or email.sender_email or "(unknown sender)"
    vendor, via, source, vendor_key = (sender, "", "", "") if locked else _vendor(email, invoice, ours, sent)
    # The company as the invoice prints it stands first when it goes with who sent it; else the sender does, and the
    # invoice's name is only quoted: anyone can print a vendor's name.
    printed = "" if locked or via or not email.sender_email else _printed_name(email, invoice, settings)
    who, pictured = via, ""
    if printed and (invoices.goes_with(printed, fraud.domain_of(email.sender_email)) or invoices.same_name(printed, vendor)):
        vendor, who = printed, f"from {sender}"
    elif printed and _a_persons_picture(email, invoice, printed):
        vendor, who, pictured = printed, f"from {sender}", f"A picture sent from a personal address: check that the bill is from {printed}"
    elif printed:
        who = f"the invoice says {printed}"
    # The name you showed on the file stands for it. What it was read as still tells its copies.
    read_as = "" if vendor.startswith("Vendor not read") else vendor
    taught = fields.taught.get("vendor") or {}
    shown = " ".join(str(taught.get("value") or "").split()) if not locked and taught.get("by") == "you" else ""
    if shown:
        vendor = shown
        who = via or (f"from {sender}" if email.sender_email and not invoices.same_name(shown, sender) else "")
        if not vendor_key or vendor_key.startswith(f"{vendors.PAPER}~"):
            vendor_key = vendors.of_paper(email, ours, ("", ""), shown)
    notes = ["It says nothing is due"] if settled else []
    passes_held = not locked and "carries_held_mail" in email.flags
    if passes_held:
        notes.append(PASSES_HELD)
    if pictured:
        notes.append(pictured)
    if not (settled or credited or voided) and _BY_DEBIT.search(invoice.text):
        notes.append("It says it is collected by Direct Debit: don't pay it by hand")
    if paying.maybe and not voided:
        notes.append(paying.maybe)
    if credited:
        notes.append(IS_CREDIT)
    if voided:
        notes.append(IS_CANCELLED)
    if not (app or settled or credited or voided) and (unsure := invoices.credit_due_note(on_show(invoice.text))):
        notes.append(unsure)
    if not (app or settled or credited or voided or scam) and (two := _two_days(invoice, received)):
        notes.append(two)
    if not (app or settled or credited or voided or scam or locked or fields.taught.get("total")) and (other := money.read_the_other_way(invoice.text, invoice.amount, fields.currency_of(invoice.amount))):
        notes.append(f"Its total could also be read as {fmt_money(other, symbol=symbol_for(fields.currency_of(invoice.amount)))}: check the amount")
    if "call_this_number" in email.flags:
        notes.append("Don't pay from this: check your card or bank statement, and don't call its number")
    elif scam:
        notes.append(f"{NOT_YET}: {trick_shapes.words_for(email.flags).title}")
    # Of several invoices in one email, each has the PO it prints itself: the email's may be another's.
    orders = fields.po_numbers or ([] if email.extracted.several else email.extracted.po_numbers)
    if invoice.unread:
        notes.append(f"Another file of this email may be an invoice that couldn't be read: {', '.join(invoice.unread)}")
    if app.get("several"):
        notes.append(f"This file holds {app['several']} pay apps: open it to see what each asks for")
    elif app and app["read"] not in ("all", "wrong"):
        notes.append("Couldn't read all the lines: check the amount")
    elif invoice.holds:
        notes.append(invoice.holds)
    elif invoice.amount is None and fields.amounts and not settled and not credited and not voided:
        notes.append("Couldn't tell which figure is its total")
    # The sum stands, but from the email or another file: the one that wasn't read may say otherwise.
    unread = [] if locked or invoice.amount is None else [name for name in names_not_read(email) if name not in invoice.unread]
    if unread and (invoice.file is None or invoice.file.filename in unread):
        notes.append(f"Couldn't read {', '.join(unread)}: check the amount against it")
    if invoice.other_total is not None and not fields.taught.get("total"):
        low, high = sorted((invoice.amount, invoice.other_total))
        notes.append(f"Its files give different totals, {fields.amount_text(low)} and {fields.amount_text(high)}: open them to check")
    if invoice.amount is None and invoice.file is not None and (why := _not_read(invoice.file.extracted_text or "")):
        notes.append(why)
    if invoice.unclear:
        notes.append(invoice.unclear)
    if invoice.more and not (settled or credited or voided or scam or locked):
        notes.append(invoice.more)
    # Another reading of the total or the day, on the same paper or in the email.
    if not (bare or app or settled or credited or voided or scam or locked or invoice.part or invoice.file is None) and len(set(invoice.file.extracted_fields.invoice_numbers)) <= 1:
        # The file's own words: the invoice's text has the email's after them.
        said, printed_on_it = own_words(email.body_text or ""), on_show(invoice.file.extracted_text or "")
        if said and len(invoices.of_email(email, today)) > 1:
            said = ""  # the email speaks of several bills: its sums and days aren't this one's alone
        if invoice.amount is not None and not fields.taught.get("total") and invoice.other_total is None:
            notes += second_reading.total_notes(printed_on_it, said, invoice.amount, today, received, invoice.amount_text, invoice.number)
        if day and not fields.taught.get("due_date"):
            notes += second_reading.day_notes(printed_on_it, said, day, received, invoice.number)
    if invoice.came_with:
        notes.append(f"Came with {invoice.came_with}: its backup, or a bill of its own? Not added up")
    return {
        "id": email.id,
        "key": invoice.key,
        "_part": invoice.part,
        # Which of the email's files it is, when it brings several.
        "file": invoice.file_name,
        "vendor": vendor,
        "_read_as": (read_as or vendor).casefold(),
        "_named": bool(shown),
        # The name it is made out to: a bookkeeper's clients each get their own.
        "_for": "" if locked else invoices.made_out_to(invoice.text, ours),
        "vendor_email": "" if via else email.sender_email,
        # Whose bill it is, whatever name stands on it (vendors.py); "" when that can't be told. And the company it prints.
        "vendor_key": vendor_key,
        "prints": printed or vendor,
        # Who passed it on, when the vendor's name is the one on the invoice.
        "via": via,
        # What stands under the vendor: who sent or passed it on, or the other name the invoice prints.
        "who": who,
        "sender": sender,
        "subject": email.subject or "(no subject)",
        "invoice": invoice.number,
        # A pay application: which one, what it says is held back, and what doesn't match (payapp.py).
        "pay_app": payapp.titled(app),
        "retainage_label": payapp.retainage_label(app, fields.currency_of(invoice.amount)),
        # And what a scan that was read two ways has to be checked for.
        "check": "" if locked else invoice.reading_note,
        "po": orders[0] if orders else "",
        # As it is shown: "PO 24118-44", "PO 24118-44 and 1 more".
        "po_label": _po_said(orders),
        "amount": invoice.amount,
        "currency": fields.currency_of(invoice.amount),
        "amount_label": invoice.amount_text,
        "due": day.isoformat() if day else "",
        "due_label": day_label(day, today) if day else "",
        "due_in": _due_in(day, today),
        "due_note": "" if credited or voided or scam else invoice.due_note,
        "_asked": asked,  # the day the email asks for one that has no day of its own (_give_asked_day)
        # "21 days past due" is said of one still to pay, however long ago that was.
        "group": "overdue" if day and invoice.due_note.startswith("They say") and day < today and (today - received).days <= OLD_DAYS else _group(day, received, today),
        "received_at": email.received_at,
        "received_on": received.isoformat(),
        "caution": "payment_caution" in email.flags or "bank_change_caution" in email.flags,
        "importance": email.importance.value,
        "locked": locked,
        "said_fraud": locked and marked_fraud(email.flags),
        "later": "",
        # What was written about paying it (pay_word.attach): nothing for a held one.
        "said": [],
        "hold": None,
        "ok": None,
        "wrote": None,
        "credit": None,
        "undo": None,
        "no_ok": False,
        # What was done with it on its own: "done", "not_bill", or "" for one to pay.
        "mark": "",
        "marked_at": "",
        "codes": [],
        # "suggested" until the code is confirmed in AP coding.
        "codes_status": "",
        "passes_held": passes_held,  # it passes on mail held as possible payment fraud
        # Another email about this invoice is held as possible payment fraud (new bank details, say).
        "warned": False,
        # Whether it is in the totals, and why not (or what to look at) in a few words.
        "counted": not settled and not credited and not voided and not invoice.came_with and not scam and not paying.maybe and not passes_held,
        "note": ". ".join(notes),
        "copy_of": None,  # the bill that is counted instead, when this is another copy of it
        "done_copy": None,  # the one marked done (its email and key) that keeps this copy of it out of the total
        # What comes off for paying early (discounts.py), when it can still be had.
        "discount": None if bare or locked or app or settled or credited or voided or scam or paying.maybe else _discount(invoice, email.body_text or "", received, today),
        "cancelled": "",  # that its sender wrote later it is cancelled
        "paid_word": "",  # that its sender wrote later they received the money
        "replaced": "",  # by which corrected invoice
        "replaced_by": None,  # and its email and which it is there
        "rest_on": "",  # part paid: the email whose bill asks for what is left
        "to_check": bool(scam),
        "_statement": not locked and invoice.file is None and not invoice.number and bool(_CALLS_ITSELF_STATEMENT.search(f"{email.subject}\n{own_words(email.body_text or '')}")),
        "carried": False,  # its day is the one of the invoice or pay app it takes the place of (_keep_earlier_day)
        # What it says whatever is found about it later (``_board``).
        "_says": "" if app else invoice.holds,
        "_retainage": _holds_back(invoice.text),
        "_from": source or _place(email.sender_email),
        "_sha256": invoice.file.sha256 if invoice.file is not None else "",
        # The date the bill prints of itself (_printed_weeks_apart).
        "_dated": None if locked else invoices.invoice_date(invoice.text, received, invoice.number),
        "_conversation": email.conversation_id,
        # For a bill with no number: the same words again, and whether it only asks again for an earlier one.
        "_said": hashlib.sha1(" ".join(invoice.text.split()).encode("utf-8", "replace")).hexdigest(),
        "_reminds": not locked and plain_bills.reminds(email.subject or "", own_words(email.body_text or "")),
        "_words": "" if locked else f"{email.subject or ''}\n{own_words(email.body_text or '')}",
        "_copy_of": None,
        "_done_copy": None,  # the one marked done that this is another copy of, and the words for it
        # Said on its task: {"words", "id" of the other email}, or None (``copies``).
        "copy": None,
        "_corrects": not locked and not app and _corrects(email, invoice, not via),
        "_asks": False,  # it only asks when the invoice is paid
        "_replaces": frozenset() if locked or app else _replaced_numbers(email, invoice),
        # The bills that are this one in another copy or for another amount have the same (``_mark_kin``).
        "_kin": (email.id, invoice.key),
        "_beside": None,
        "_gone": False,
        "_doubted": bool(_DOUBTED & set(email.flags)),
        # What it says was paid already: with what it asks, it may make up an earlier bill's amount (``_pays_part``).
        "_paid": () if locked or app else _paid_figures(email, invoice),
    }


def _give_asked_day(bills: list[dict[str, Any]], today: date) -> None:
    """The day asked for, on a bill that still has none: neither its own nor one carried from the one it replaces."""
    for bill in bills:
        day = bill["_asked"]
        if bill["due"] or day is None:
            continue
        received = date.fromisoformat(bill["received_on"])
        group = _group(day, received, today)
        if group == "old" and (today - received).days <= 2 * OLD_DAYS:
            group = "overdue"  # undated it was still counted: it stays in the total
        bill.update(due=day.isoformat(), due_label=day_label(day, today), due_in=_due_in(day, today), due_note="They ask for it by then", group=group)


def _asked_day(email: EmailRecord, key: str, received: date) -> date | None:
    """For an invoice that prints no day: the day its task to enter it was given (actions.py), which the email asks for
    ("please pay today"), so that every page says the same. Never a day before the email came: that is no day to pay by.
    Before it came anywhere, that is: the task keeps the day of the time zone it was read in, and after a move east the
    same moment is the next day."""
    received = received_day(email.received_at, _FURTHEST_WEST, fallback=received)
    for task in email.actions:
        if task.source == "invoice" and task.bill == key and task.due_date:
            try:
                day = date.fromisoformat(task.due_date[:10])
            except ValueError:
                continue
            if day >= received:
                return day
    return None


_FURTHEST_WEST = timezone(timedelta(hours=-12))

# What a file's text says when it was locked.
_LOCKED_FILE = when_used(r"^\[This (?:PDF|file) is password-protected|^- .*\(password-protected\)$", re.M)


def _not_read(text: str) -> str:
    """Why a bill's file may hold the amount that isn't shown: it is locked, or wasn't read to its end."""
    if _LOCKED_FILE.search(text):
        return "Its file is password-protected: open it for the amount"
    if read_in_part(text):
        return "CloseDesk didn't read the whole file: open it for the amount"
    return ""


# A discount whose last day can't be told is kept no longer than this after the bill came in.
_NO_DAY_FOR = 45
# Its last day within this many days: said on Today too.
SOON_DAYS = 7


def _discount(invoice: invoices.Invoice, body: str, received: date, today: date) -> dict[str, Any] | None:
    # Of one email's text for several invoices, none of its terms is any one's.
    if (invoice.file is None and "#" in invoice.key) or not discounts.mentions(invoice.text):
        return None
    # The terms of an earlier email quoted below this one aren't this bill's.
    text = invoice.text.replace(body, own_words(body)) if body else invoice.text
    offer = discounts.read(text, received=received, dated=invoices.invoice_date(text, received, invoice.number), total=invoice.amount)
    if offer is None or (offer.day and offer.day < today) or (not offer.day and (today - received).days > _NO_DAY_FOR):
        return None
    pct = f"{offer.pct:g}%" if offer.pct is not None else ""
    money = fmt_money(offer.saving, symbol=symbol_for(invoice.fields.currency_of(invoice.amount))) if offer.saving is not None else ""
    if money and offer.up_to:
        what = f"Up to {money} off ({pct})"
    else:
        what = f"{money or pct} off"
    when = f" if paid by {'today' if offer.day == today else day_label(offer.day, today)}" if offer.day else " for paying early"
    return {
        "line": what + when,
        "how": offer.how[:1].upper() + offer.how[1:],
        "quote": offer.quote,
        "day": offer.day.isoformat() if offer.day else "",
        "day_label": day_label(offer.day, today) if offer.day else "",
        "saving": offer.saving,
        "up_to": offer.up_to,
        "currency": invoice.fields.currency_of(invoice.amount),
        "soon": bool(offer.day) and (offer.day - today).days <= SOON_DAYS,
    }


# What an email says of an invoice that is no longer to pay. "If already paid, disregard" says nothing of it.
_SAID_PAID = when_used(
    r"\b(?:(?:has|have|had|was|were|been|is|we|i|already|it['’]s)\s+(?:\w+\s+)?paid|paid\s+in\s+full|voided|is\s+void|cancell?ed|disregard|"
    r"received\s+(?:(?:your|a|the)\s+)?(?:(?:partial|part)\s+)?payment|payment\s+(?:has\s+been\s+|was\s+)?received|credit\s+(?:memo|note))\b", re.I)
_NOT_PAID = when_used(r"(?i)(?:\bnot|n['’]t|\bnever)\s+(?:\w+\s+){0,2}?(?:paid|received)\b")


def _no_hurry(store: Store, bills: list[dict[str, Any]], held: list[EmailRecord]) -> None:
    """Take the discount off every bill that shouldn't be paid as it stands: nothing is to hurry it."""
    addresses = {(email.sender_email or "").lower() for email in held} - {""}
    domains = {domain for address in addresses if (domain := fraud.domain_of(address)) and domain not in fraud.FREEMAIL}
    for bill in bills:
        sender = bill["vendor_email"].lower()
        if bill["discount"] and (
            bill["hold"] or bill["locked"] or bill["warned"] or bill["caution"] or not bill["counted"] or bill["group"] == "old" or bill["mark"]
            or bill["wrote"] or bill["credit"] or bill.get("paid_word") or CHECK_PAID in bill["note"] or sender in addresses or (sender and fraud.domain_of(sender) in domains)
        ):
            bill["discount"] = None
    wanted: dict[str, list[dict[str, Any]]] = defaultdict(list)  # every bill with the number: which is meant can't be told
    for bill in bills:
        if bill["discount"] and len(bill["invoice"]) >= 3:
            wanted[invoice_key(bill["invoice"])].append(bill)
    if not wanted:
        return
    for email_id, text in store.emails_speaking_of(("paid", "void", "cancel", "disregard", "received", "credit")):
        for sentence in re.split(r"(?<=[.!?])\s+|\n", own_words(text)):
            if _SAID_PAID.search(_NOT_PAID.sub("", sentence)) and not re.search(r"(?i)\bif\b", sentence):
                for word in _NUMBERED_WORD.findall(sentence) or _NUMBERED_WORD.findall(text):
                    for bill in wanted.get(invoice_key(word), ()):
                        if bill["id"] != email_id:
                            bill["discount"] = None


class _Spoken:
    """What later mail may say of a bill, made ready once for all of them: that it is cancelled, that the money came, or
    what is left of it."""

    def __init__(self, cancels: list[tuple[str, str]], received: list[tuple[str, str]], balances: list[str]):
        self.cancels, self.received, self.balances = cancels, received, balances

    @classmethod
    def of(cls, texts: list[tuple[str, str]]) -> _Spoken:
        """From each email's id and text: its text in small letters where it has a word of cancelling, and without its
        commas, for the figures in it, where it says a payment came. ``balances``: the ids of those with a word for what is left."""
        return cls(
            [(email_id, low) for email_id, text in texts if any(word in (low := text.casefold()) for word in cancelled.WORDS)],
            [(email_id, text.replace(",", "")) for email_id, text in texts if _GOT_PAYMENT.search(text)],
            [email_id for email_id, text in texts if _BALANCE_WORD.search(text)],
        )


def _say_look_at(bill: dict[str, Any], email: EmailRecord, settings: Settings, today: date) -> None:
    """That a later email of the bill's own sender may say it was cancelled or paid, but couldn't be gone through."""
    from controller_inbox.actions import received_day

    came = received_day(email.received_at, settings.tz, fallback=today)
    said = f"CloseDesk couldn't go through their email of {came:%b} {came.day}, which may be about this bill: open it before paying"
    if said not in bill["note"]:
        bill["note"] = ". ".join(part for part in (bill["note"], said) if part)


def _say_cancelled(store: Store, settings: Settings, bills: list[dict[str, Any]], today: date, spoken_of: Callable[[], _Spoken]) -> None:
    """A bill its own sender wrote later is cancelled says so. It stays on the list and in the total: you decide."""
    from controller_inbox.actions import received_day

    wanted = [bill for bill in bills if bill["counted"] and bill["_from"] and len(bill["invoice"]) >= 3]
    if not wanted:
        return
    spoken, about = spoken_of().cancels, []
    for bill in wanted:
        core = cancelled.core(bill["invoice"]).casefold()
        if ids := [email_id for email_id, text in spoken if core in text and email_id != bill["id"]]:
            about.append((bill, ids))
    emails = store.get_emails([email_id for _its, ids in about for email_id in ids])
    for bill, ids in about:
        number, last = cancelled.pattern(bill["invoice"]), None
        for email in sorted((emails[one] for one in ids if one in emails), key=lambda one: (one.received_at or "", one.id)):
            if fraud.attachments_locked(email) or _place(email.sender_email) != bill["_from"] or (email.received_at or "") <= (bill["received_at"] or ""):
                continue
            try:
                said = cancelled.says(number, email)
            except Exception as exc:
                trouble.in_one_email(email.id, exc)
                _say_look_at(bill, email, settings, today)
                continue
            if said is not None:
                last = email if said else None
        if last is not None:
            came = received_day(last.received_at, settings.tz, fallback=today)
            bill["cancelled"] = f"They wrote on {came:%b} {came.day} that it was cancelled"  # said on its task too (on_hold.py)
            bill["note"] = ". ".join(part for part in (bill["note"], f"{bill['cancelled']}: check before paying") if part)


# The biller's own word that money came: "We received your payment of $337.09".
_GOT_PAYMENT = when_used(
    r"\b(?:received\s+(?:(?:your|a|the)\s+)?payment|payment\b(?:[^.!?\n]|\.(?=\d)){0,60}?\b(?:has\s+been|was)\s+received|thank\s+you\s+for\s+your\s+payment|we(?:\'ve|\s+have)?\s+received\s+(?:your\s+(?:check|cheque)\s+(?:for\s+)?)?\$\s?\d)", re.I)
_ACCOUNT = when_used(r"\b(?:account|acct)\b[^0-9\n]{0,20}(\d[\d-]{3,}\d)", re.I)


# A sum in such a sentence that is not the whole of the bill paid: part of it, or what is still left.
_NOT_ALL = when_used(r"\b(?:part(?:ial(?:ly)?)?|balance|remain\w*|outstanding|towards?|deposit|still\s+(?:due|owed|owing))\b", re.I)


# The money didn't stay, or was for another bill while this one is still open.
_DIDNT_CLEAR = when_used(r"\b(?:bounced|returned|nsf|insufficient\s+funds|declined|reversed|unpaid|not\s+(?:yet\s+)?(?:been\s+)?(?:paid|cleared|honou?red)|didn't\s+clear|stopped)\b", re.I)


_MONTH_NAMED = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_A_DATE = when_used(
    r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}(?:/\d{2,4})?|" + _MONTH_NAMED + r"\s+\d{1,2}(?:st|nd|rd|th)?\b(?:,?\s+\d{4})?|\d{1,2}(?:st|nd|rd|th)?\s+"
    + _MONTH_NAMED + r"(?:\s+\d{4})?)\b", re.I)


def _says_got(sentence: str, figure: str, received: date, came: date) -> bool:
    """Whether this sentence says the money for this bill came: the whole figure, and not a payment dated before the bill."""
    plain = sentence.replace(",", "")
    if not (_GOT_PAYMENT.search(sentence) and re.search(rf"(?<![\d.]){re.escape(figure)}(?!\d)", plain)):
        return False
    if _NOT_IN.search(sentence) or _NOT_ALL.search(sentence):
        return False
    days = (parse_due_date(raw, as_of=came, past=True) for raw in _A_DATE.findall(sentence))
    return not any(day and day < received.isoformat() for day in days)


def _say_received(store: Store, settings: Settings, bills: list[dict[str, Any]], today: date, spoken_of: Callable[[], _Spoken], figures: dict[str, list[str]]) -> None:
    """A bill whose own sender wrote later that they received its sum, for its invoice or account, says so. It stays on
    the list and in the total: a receipt closes nothing, you check it. ``figures``: the emails each sum was found in, kept
    as ``_Spoken`` is."""
    from controller_inbox.actions import received_day

    wanted = [bill for bill in bills if bill["counted"] and bill["_from"] and bill["amount"] and not bill["locked"]]
    if not wanted:
        return
    spoken, about = spoken_of().received, []
    for bill in wanted:
        figure = in_figures(bill["amount"], bill["currency"])
        if figure not in figures:
            figures[figure] = [email_id for email_id, text in spoken if figure in text]
        if ids := [email_id for email_id in figures[figure] if email_id != bill["id"]]:
            about.append((bill, figure, ids))
    emails = store.get_emails([email_id for bill, _figure, ids in about for email_id in (bill["id"], *ids)])
    for bill, figure, ids in about:
        own = emails.get(bill["id"])
        ours = "\n".join([own.subject or "", own.body_text or "", *(file.extracted_text or "" for file in own.attachments)]) if own else ""
        for email in sorted((emails[one] for one in ids if one in emails), key=lambda one: (one.received_at or "", one.id)):
            if (fraud.attachments_locked(email) or cancelled._DOUBTED & set(email.flags) or _place(email.sender_email) != bill["_from"]
                    or (email.reply_to and _place(email.reply_to) != bill["_from"]) or (email.received_at or "") <= (bill["received_at"] or "")):
                continue
            try:
                typed = own_words(email.body_text or "")
                if _DIDNT_CLEAR.search(typed):
                    continue
                came = received_day(email.received_at, settings.tz, fallback=today)
                received = date.fromisoformat(bill["received_on"])
                said = any(_says_got(one, figure, received, came) for one in re.split(r"(?<=[.!?])\s+|\n", typed))
                named = len(bill["invoice"]) >= 3 and cancelled.pattern(bill["invoice"]).search(typed)
                # By the account alone, with the same sum billed a while before: it may well be that one they were paid.
                earlier = any(
                    one["counted"] and one["_from"] == bill["_from"] and one["amount"] == bill["amount"]
                    and (received - date.fromisoformat(one["received_on"])).days >= 20 for one in bills
                )
                about = named or (not earlier and any(
                    re.search(rf"(?<![\d-]){number}(?![\d-])", ours) for number in _ACCOUNT.findall(typed)))
            except Exception as exc:
                trouble.in_one_email(email.id, exc)
                _say_look_at(bill, email, settings, today)
                continue
            if said and about:
                money = fmt_money(bill["amount"], symbol=symbol_for(bill["currency"]))
                bill["paid_word"] = f"They wrote on {came:%b} {came.day} that they received {money}"  # on its task too (on_hold.py)
                bill["note"] = ". ".join(part for part in (bill["note"], f"{bill['paid_word']}: check before paying") if part)
                break


def _open_discounts(bills: list[dict[str, Any]]) -> dict[str, Any]:
    """The line over Bills to pay: how many discounts are open, what they come to and when the first ends."""
    open_ones = sorted((bill["discount"] for bill in bills if bill["discount"] and bill["discount"]["day"]), key=lambda one: one["day"])
    if not open_ones:
        return {"count": 0, "line": ""}
    sums: dict[str, Decimal] = defaultdict(Decimal)
    for one in open_ones:
        if one["saving"] is not None:
            sums[one["currency"]] += Decimal(str(one["saving"]))
    money = " + ".join(fmt_money(sums[currency], symbol=symbol_for(currency)) for currency in sorted(sums))
    unsure = "up to " if any(one["up_to"] for one in open_ones) else ""
    if money and any(one["saving"] is None for one in open_ones):
        unsure = "at least "  if not unsure else unsure
    n = len(open_ones)
    worth = f", {unsure}{money}" if money else ""
    ends = f"it ends {open_ones[0]['day_label']}" if n == 1 else f"the first ends {open_ones[0]['day_label']}"
    return {"count": n, "line": f"{n} early-payment discount{'s' if n > 1 else ''} open{worth}; {ends}."}


def _holds_back(text: str) -> bool:
    """Whether an invoice speaks of retainage; the plain words are looked for first, as most have neither."""
    low = text.lower()
    return ("retainage" in low or "retention" in low) and bool(_RETAINAGE.search(text))


def _first_number(number: str) -> str:
    """The number without its endings: "cp5521-r-r" and "cp5521-r2" were both made from "cp5521"."""
    while plain := _WITH_ENDING.fullmatch(number):
        number = plain.group(1)
    return number


def _made_from(number: str, older: str) -> bool:
    """Whether a number with an ending can be the corrected one of ``older``: the number it was made from, or an earlier
    correction of it."""
    first = _first_number(number)
    return number != older and number != first and first == _first_number(older)


def _corrects(email: EmailRecord, invoice: invoices.Invoice, own: bool) -> bool:
    """Whether an invoice says that it takes the place of one sent before: at its top, in its file's name, in the
    subject, or in what its sender wrote (``own``: not in a colleague's words, who passed it on)."""
    if _DOUBTED & set(email.flags):
        return False  # a mail that is doubted takes no bill off the total
    paper = invoice.text[:600].splitlines() if invoice.file is not None else []
    said = [invoice.file_name.replace("_", " "), *(line for line in paper if len(line) <= 80)]
    if not email.extracted.several:  # else which of them it is about can't be told
        said += [email.subject, *(pay_sentences.sentences(pay_sentences.typed(email.body_text or "")[:4000]) if own else ())]
    if any(_CORRECTED.search(one) and not _NOT_YET.search(one) for one in said):
        return True
    return len(invoice.number) >= 3 and any(_presents(one, invoice.number) for one in said if _SAID_CORRECTED.search(one))


# In every sentence ``_presents`` says yes to: making a pattern of each invoice's number takes far longer than looking for these.
_SAID_CORRECTED = when_used(r"corrected|revised|amended", re.I)


def _presents(sentence: str, number: str) -> bool:
    """Whether a sentence puts this invoice forward as the corrected one by its number alone: "Corrected TC-101",
    "Here is the revised TC-101", "corrected TC-101 attached", and nothing more. One that goes on ("... attached was sent
    in error", "... schedule for the second draw") may say anything of it, and takes no bill off the total."""
    if not _SAYS_CORRECTED.search(sentence):
        return False  # nearly every sentence: no pattern is made for them
    named = rf"(?:corrected|revised|amended)\s+(?:#\s?)?(?:{cancelled.pattern(number).pattern})"
    opening = r"\W*(?:(?:hi|hello|hey)\b[^,.!?\n]{0,30},\s*)?(?:(?:attached\s+is|here\s+is|here['\u2019]s)\s+(?:(?:the|a|an|our|your)\s+)?)?"
    return bool(re.fullmatch(rf"{opening}{named}(?:\s+(?:is\s+)?attached)?(?:,?\s+(?:thanks|thank\s+you))?[\s.!)]*", sentence, re.I))


# One of these is in all that ``_REPLACES`` finds: most bills have none, and aren't gone through a sentence at a time.
_REPLACE_WORD = when_used(r"replace|supersedes|place", re.I)


def _replaced_numbers(email: EmailRecord, invoice: invoices.Invoice) -> frozenset[str]:
    """The numbers of the invoices this one says it takes the place of (as ``invoice_key`` writes them)."""
    found = set()
    for text in (on_show(invoice.text)[:4000], email.subject or "", own_words(email.body_text or "")[:4000]):
        if not _REPLACE_WORD.search(text):
            continue
        for sentence in re.split(r"(?<=[.!?])\s+|\n", text):
            if not _NOT_YET.search(sentence):
                found |= {invoice_key(number) for number in _REPLACES.findall(sentence)}
    return frozenset(found)


# A mail that is doubted, or has a held one's words in it, takes no bill off the total.
_DOUBTED = {"payment_caution", "bank_change_caution", "carries_held_mail", "quotes_held_mail"}


def _paid_figures(email: EmailRecord, invoice: invoices.Invoice) -> tuple[Decimal, ...]:
    """The amounts an invoice, or what its sender wrote, says have come in. None from a mail that is doubted."""
    if _DOUBTED & set(email.flags):
        return ()
    found = []
    for text in (on_show(invoice.text), own_words(email.body_text or "")):
        for sentence in re.split(r"(?<=[.!?])\s+|\n", text[:4000]):
            if _CAME_IN.search(sentence) and not _NOT_IN.search(sentence):
                found += [Decimal(re.sub(r"\D", "", figure)).scaleb(-2) for figure in _CENTS.findall(sentence)]
    return tuple(found)


_A_MONTH = when_used(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)(?:uary|ruary|ch|il|e|y|ust|t|tember|ober|ember)?\b(?!\.?\s*\d{1,2}\b)", re.I)


def _months_of(words: str) -> set[str]:
    """The months some words name as such ("the November visits"), not those of a day ("by November 5"), nor the word may."""
    return {found[1].lower() for found in _A_MONTH.finditer(_A_DATE.sub(" ", words)) if found[0] != "may"}


def _pays_part(newer: dict[str, Any], bill: dict[str, Any], apart: Collection[str]) -> bool:
    """Whether a later bill with the same number asks for what is left of this one: from the same sender, and what it
    says was paid makes up the difference to the cent."""
    if not (newer["_paid"] and newer["received_at"] > bill["received_at"] and newer["_from"] and newer["_from"] == bill["_from"] and newer["id"] not in apart):
        return False
    if None in (newer["amount"], bill["amount"]) or newer["currency"] != bill["currency"] or newer["_part"] or bill["_part"] or bill["pay_app"]:
        return False
    if _months_of(newer.get("_words", "")) - _months_of(bill.get("_words", "")):
        return False  # "November, less $500.00 paid in advance": another month's bill under the same number, and both are owed
    left, whole = Decimal(str(newer["amount"])), Decimal(str(bill["amount"]))
    return 0 < left < whole and whole - left in newer["_paid"]


def _mark_part_paid(bill: dict[str, Any], by: dict[str, Any], done: str = "") -> None:
    came = date.fromisoformat(by["received_on"])
    bill["counted"], bill["replaced"] = False, f"part paid: what is left is on the one of {came:%b} {came.day}{done}"
    bill["rest_on"] = by["id"]  # the email with what is left
    bill["note"] = f"{bill['replaced'][:1].upper()}{bill['replaced'][1:]}: not added up"


def _po_said(orders: list[str]) -> str:
    if not orders:
        return ""
    first = orders[0] if orders[0].upper().startswith("PO") else f"PO {orders[0]}"
    return f"{first} and {len(orders) - 1} more" if len(orders) > 1 else first


def _place(address: str) -> str:
    """Where an address is from: its domain, or the address itself at a free mail service."""
    domain = (address or "").rpartition("@")[2].lower()
    return (address or "").lower() if domain in fraud.FREEMAIL else domain


def _printed_name(email: EmailRecord, invoice: invoices.Invoice, settings: Settings) -> str:
    """The company an outside sender's invoice prints as the vendor, when that isn't the sender's own name; else ""."""
    paper = invoice.text if "#" in invoice.key else on_show(invoice.file.extracted_text or "") if invoice.file is not None else ""
    if not paper:
        return ""
    domains = [settings.mailbox, *((email.threading or {}).get("to") or [])]
    own = {address.rpartition("@")[2].strip().lower() for address in domains} - {"", fraud.domain_of(email.sender_email)} - set(fraud.FREEMAIL)
    name = invoice.pay_app.get("by") or invoices.vendor_name(paper[:MOST_FOR_NAME], own, hint=email.sender_email)
    return "" if not name or invoices.same_name(name, email.sender_name) else name


NO_FACTS: dict[str, Any] = {"to_pay": False, "amount": "", "also": [], "due_note": "", "vendors": []}


def read_facts(email: EmailRecord, paying: list[dict[str, Any]], ours: Collection[str] = ()) -> dict[str, Any]:
    """What an open email shows of its figures, day and vendor, in both views. ``paying`` is ``paying`` of it. A bill's
    amount to pay comes first and is called so; the other figures are only also on it. The vendor is the one you
    showed, the one read from its files, or the sender of a bill, never whoever writes about something else, nor one who may be a colleague. ``ours``: the user's own company's
    domains (company.py)."""

    fields = email.extracted
    locked = fraud.attachments_locked(email)
    main = fields.primary_amount
    if locked:
        vendors: list[str] = []
    elif paying:
        vendors = [bill["vendor"] for bill in paying if not bill["vendor"].startswith("Vendor not read")]
    else:
        vendors = [name for att in email.attachments for name in att.extracted_fields.vendor_candidates if name != email.sender_name]
        if not vendors and email.category in _FROM_A_VENDOR and company.colleague(email, ours) is False:
            vendors = [email.sender_name or email.sender_email]
    if taught := (fields.taught.get("vendor") or {}).get("value"):
        vendors = [taught, *vendors]
    return {
        "to_pay": email.category == DocumentType.AP_INVOICE and not locked and main is not None,
        "amount": email.amount_shown,
        "also": [fields.amount_text(amount) for amount in fields.amounts if amount != main or email.amount_unclear],
        "due_note": next((bill["due_note"] for bill in paying if bill["due"] and bill["due"] == email.due_day), ""),
        "vendors": [name for name in dict.fromkeys(vendors) if name][:3],
    }


def _vendor(email: EmailRecord, invoice: invoices.Invoice, ours: Collection[str], sent: Collection[str]) -> tuple[str, str, str, str]:
    """The vendor's name, who passed the invoice on, where the vendor's mail is from, and its key (vendors.py): the sender, unless a
    colleague forwarded it or it was dropped in the folder on its own. Then it is the name on the invoice, or the
    sender of the email that was forwarded, and "Vendor not read" when neither can be told."""
    dropped = not email.sender_email
    colleague = company.colleague(email, ours)
    if not dropped and colleague is False:
        if vendor := _passed_on_by_the_customer(email, invoice, ours) or _made_out_to_the_sender(email, invoice, ours):
            return vendor, f"from {email.sender_name or email.sender_email}", "", vendors.of_paper(email, ours, ("", ""), vendor)
        return _as_printed(email, invoice, ours) or email.sender_name or email.sender_email, "", "", vendors.of_sender(email, sent)
    if dropped and email.sender_name not in ("", DROPPED, "Unknown sender"):
        return email.sender_name or "(unknown sender)", "", "", vendors.of_paper(email, ours, ("", ""), email.sender_name)
    # One who only may be a colleague: the name on the invoice says whose it is, theirs too, or that it can't be told.
    own = company.own_names(email, ours)
    sent_by, address = quoted = vendors.passed_on(email, ours)
    # Its own pages, of a file that holds several.
    paper = invoice.text if "#" in invoice.key else on_show(invoice.file.extracted_text or "") if invoice.file is not None else ""
    printed = invoice.pay_app.get("by") or invoices.vendor_name(paper, own, hint=address)
    who = "dropped file" if dropped else f"from {email.sender_name or email.sender_email}"
    key = vendors.of_paper(email, ours, quoted, printed, sent)
    if name := printed or sent_by:
        return name, who, _place(address), key
    return f"Vendor not read ({who})", "", _place(address), key


# "The amount will be collected by Direct Debit": paying it by hand would pay it twice.
_BY_DEBIT = when_used(r"(?i)\b(?:(?:will|to)[ \t]+be|is)[ \t]+(?:collected|debited|taken)\b[^.\n]{0,40}?\bby[ \t]+direct[ \t]+debit\b|\bdirect[ \t]+debit[ \t]+date\b")
_PICTURE = when_used(r"(?i)\.(?:jpe?g|png|heic|gif|bmp|tiff?|webp)$")


def _a_persons_picture(email: EmailRecord, invoice: invoices.Invoice, printed: str) -> bool:
    """Whether the bill is a photo sent from a free mail address whose name has no word of the company it shows."""
    if fraud.domain_of(email.sender_email) not in fraud.FREEMAIL or invoice.file is None or not _PICTURE.search(invoice.file_name or invoice.file.filename or ""):
        return False
    theirs = f"{email.sender_name or ''} {email.sender_email.rpartition('@')[0]}".lower()
    return not any(word in theirs for word in re.findall(r"[a-z0-9]+", printed.lower()) if len(word) > 3)


# A scan can run it into the word before: "FixturesLLC".
_ADDRESSEE_ENDING = when_used(r"(?:Inc|LLC|Ltd|Limited|GmbH|LLP|PLC|Corp|B\.V)\.?$")
# A sender's name that is a desk or a machine, not who the bill is from.
_DESK = when_used(r"(?i)\b(?:accounts?|accounting|billing|ar|invoic\w+|factur\w+|rechnung\w*|buchhaltung|boekhouding|comptabilit\w+|contabil\w+|scan(?:ner)?|copier|printer|mfp)\b")
_MACHINE = when_used(r"(?i)\b(?:scan(?:ner)?|copier|printer|mfp)\b")


def _as_printed(email: EmailRecord, invoice: invoices.Invoice, ours: Collection[str]) -> str:
    """The company an invoice's file prints, shown where the sender's name is a person's or a desk's: when the email
    came from that company's own address, or from a scanner. "" otherwise."""
    sender = email.sender_name or ""
    domain = fraud.domain_of(email.sender_email)
    if invoice.file is None or not sender or not domain or domain in fraud.FREEMAIL:
        return ""
    paper = invoice.text if "#" in invoice.key else on_show(invoice.file.extracted_text or "")
    name = invoices.vendor_name(paper[:MOST_FOR_NAME], company.own_names(email, ours), hint=email.sender_email)
    if not name or invoices.same_name(name, sender):
        return ""
    if _MACHINE.search(sender):
        return name
    words = [word for word in re.findall(r"[a-z0-9]+", name.lower()) if len(word) > 2]
    theirs = set(re.findall(r"[a-z0-9]+", sender.lower()))
    # The address starts with the name's first word, and the sender's name is a desk's or shares no word with it.
    own_address = len(words) > 1 and len(words[0]) >= 5 and domain.startswith(words[0]) or _initials_address(name, domain)
    return name if own_address and (_DESK.search(sender) or not theirs & set(words)) else ""


def _initials_address(name: str, domain: str) -> bool:
    """Whether an address is the initials of a name's first words and then its last words in full: "jdv-houtwerken" for
    "Jan de Vries Houtwerken"."""
    words = [word for word in re.findall(r"[a-z0-9]+", name.lower()) if word not in ("b", "v", "bv", "gmbh", "inc", "llc", "ltd", "co", "sa", "srl")]
    stem = re.sub(r"[^a-z0-9]", "", domain.split(".")[0])
    return any(len(words[at]) >= 6 and stem == "".join(word[0] for word in words[:at]) + "".join(words[at:]) for at in range(2, len(words)))


def _addressed_to(paper: str, domain: str) -> bool:
    """Whether a company that goes with ``domain`` is named under the top of a paper whose "Bill To" a scan didn't read: a
    line of its own with the company's ending, on a paper that nowhere gives that domain as its own."""
    lines = [line.strip() for line in paper[:1500].split("\n") if line.strip() and not line.startswith("[")][:8]
    return domain not in paper.lower() and any(_ADDRESSEE_ENDING.search(line) and len(line) <= 60 and invoices.goes_with(line, domain) for line in lines[1:])


def _made_out_to_the_sender(email: EmailRecord, invoice: invoices.Invoice, ours: Collection[str]) -> str:
    """The vendor's name on an invoice that is made out to the sender's own company: whoever sends it is passing on a bill
    they were given, such as a photo of one left on site. "" for any other."""
    domain = fraud.domain_of(email.sender_email)
    paper = invoice.text if "#" in invoice.key else on_show(invoice.file.extracted_text or "") if invoice.file is not None else ""
    if not paper or domain in fraud.FREEMAIL or not (invoices.billed_to(paper, domain) or _addressed_to(paper, domain)):
        return ""
    name = invoices.vendor_name(paper[:MOST_FOR_NAME], company.own_names(email, ours) - {domain}, hint=email.sender_email)
    return "" if not name or invoices.goes_with(name, domain) else name


def _passed_on_by_the_customer(email: EmailRecord, invoice: invoices.Invoice, ours: Collection[str]) -> str:
    """The vendor's name on an invoice that somebody outside sends on to be paid for them, as a client does to their
    bookkeeper: it is made out to the sender's own company, and the email quotes the one it came in, whose sender goes with the
    name on it. "" for any other."""
    domain = fraud.domain_of(email.sender_email)
    paper = invoice.text if "#" in invoice.key else invoice.file.extracted_text or "" if invoice.file is not None else ""
    if not paper or "rom:" not in (email.body_text or ""):
        return ""
    _name, address = invoices.forwarded_from(email.body_text or "", {*ours, domain})
    if not address or not invoices.billed_to(paper, domain):
        return ""
    name = invoices.vendor_name(paper[:MOST_FOR_NAME], company.own_names(email, ours) | {domain}, hint=address)
    return name if name and invoices.goes_with(name, fraud.domain_of(address)) else ""


def _due_in(day: date | None, today: date) -> str:
    if day is None:
        return ""
    days = (day - today).days
    if days < 0:
        return f"{-days} day{'' if days == -1 else 's'} late"
    return {0: "today", 1: "tomorrow"}.get(days, f"in {days} days")


def _group(day: date | None, received: date, today: date) -> str:
    if day is None:
        return "old" if (today - received).days > 2 * OLD_DAYS else "undated"
    if day < today:
        return "old" if (today - day).days > OLD_DAYS else "overdue"
    monday = today + timedelta(days=7 - today.weekday())
    if day < monday:
        return "this_week"
    return "next_week" if day < monday + timedelta(days=7) else "after"


def _other_part(bill: dict[str, Any], other: dict[str, Any]) -> bool:
    """Whether two bills are two parts of one bill payable in parts (part_payments.py), and so neither is a copy of the
    other, though they have one number and may be for one sum: two of one email, or a deposit and a balance of its copy
    sent again. Parts named differently but due the same day are taken for one. Nor are two made out to two different
    customers, whatever their number."""
    if invoices.other_customer(bill.get("_for", ""), other.get("_for", "")):
        return True
    if not (bill.get("_part") and other.get("_part")):
        return False
    return bill["id"] == other["id"] and bill["key"] != other["key"] or bill["_part"] != other["_part"] and bill["due"] != other["due"]


def _same_name_on(bill: dict[str, Any], other: dict[str, Any]) -> bool:
    """Whether two bills are under one vendor's name, as shown now or as first read. When you showed a name on each,
    those names say it: two you named apart are not one vendor's, however their senders are called."""
    return bill["vendor"].casefold() == other["vendor"].casefold() or bill["_read_as"] == other["_read_as"] and not (bill["_named"] and other["_named"])


class _Numbered:
    """The invoices of every bill in the mail (``Store.bill_invoices``), by their number and by the one it was made from."""

    def __init__(self, rows: list[tuple[str, str, str, str]]):
        self.by_number: dict[str, list[tuple[str, str, str, str]]] = defaultdict(list)
        self.by_first: dict[str, list[tuple[str, str, str, str]]] = defaultdict(list)
        for row in rows:
            self.by_number[row[0]].append(row)
            self.by_first[_first_number(row[0])].append(row)


def numbered(store: Store, shared: dict[str, Any]) -> _Numbered:
    return shared.get("numbered") or shared.setdefault("numbered", _Numbered(store.bill_invoices()))


def _copies_known(store: Store, ids: list[str], ours: Collection[str], shared: dict[str, Any]) -> dict[str, set[str] | None]:
    """The names on the files of each of these emails, or None for one that only writes about an invoice (``_only_about_one``)."""
    known = shared.setdefault("copies", {})
    if new := [email_id for email_id in dict.fromkeys(ids) if email_id not in known]:
        talk = _only_about_one(store, new)
        for one in store.get_emails(new).values():
            try:
                known[one.id] = None if one.id in talk else {name for att in one.attachments if (name := invoices.made_out_to(att.extracted_text or "", ours))}
            except Exception as exc:
                trouble.in_one_email(one.id, exc)
                known[one.id] = set()  # done all the same, and nobody knows whose
    return known


def _mark_copies(store: Store, bills: list[dict[str, Any]], dealt: list[dict[str, Any]], ours: Collection[str], shared: dict[str, Any]) -> set[str]:
    """Another copy of a bill (the same number and amount) is counted once: the first received is the bill, or, when
    that one is from too long ago to be in the total, the first that is ("Second notice", with a new day). With the same number and another amount both count
    and say so, unless the later says it is the corrected one (``_corrects``) and is from the same sender: then the one before isn't added up. One says so, too, whose invoice was marked done already (an email, or one
    bill of it: ``dealt``). A number of digits alone is one sender's (``links.one_senders``): two vendors' invoice 1001
    are two bills, unless it is the same file. The emails marked done or closed as a copy that have a
    number of these bills."""
    by_number: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for bill in bills:
        if key := invoice_key(bill["invoice"]):
            by_number[key].append(bill)
    done: dict[str, list[tuple[str, str]]] = defaultdict(list)  # by number, where each done one came from and its file
    before = {_first_number(number) for bill in bills if bill["_corrects"] and (number := invoice_key(bill["invoice"]) or "") != _first_number(number)}
    before |= {number for bill in bills if bill["_corrects"] for number in bill["_replaces"]}
    every = numbered(store, shared) if by_number else _Numbered([])
    families: dict[str, list[str]] = defaultdict(list)
    for key in by_number:
        families[_first_number(key)].append(key)
    same_number = [row for number in {*by_number, *before} for row in every.by_number.get(number, ())] + [row for first in before for row in every.by_first.get(first, ())]
    with_ending = [row for first, older in families.items() for row in every.by_first.get(first, ()) if any(_made_from(row[0], one) for one in older)]
    is_done = store.done_as([row[3] for row in (*same_number, *with_ending)])
    known = [row for row in dict.fromkeys(same_number) if is_done.get(row[3]) == "done"]
    named = _copies_known(store, [row[3] for row in known], ours, shared)
    for number, address, sha256, email_id in known:
        if (names := named.get(email_id, set())) is not None:
            done[number].append((_place(address), sha256, names))
    for key, same in by_number.items():
        same.sort(key=lambda bill: (bill["group"] == "old", bill["_asks"], bill["received_at"] or ""))
        anyones = not links.one_senders(same[0]["invoice"])

        apart = {bill["id"]: store.different_bills(bill["id"]) for bill in same} if len(same) > 1 else {}

        def alike(bill: dict[str, Any], place: str, sha256: str) -> bool:
            return anyones or bill["_from"] == place or bool(sha256 and sha256 == bill["_sha256"])

        kept: list[dict[str, Any]] = []
        for bill in same:
            if not bill["counted"]:
                continue
            what = (bill["amount"], bill["currency"])
            others = [other for other in kept if other["id"] not in apart.get(bill["id"], ()) and not _other_part(bill, other)]  # not those you said are another bill
            theirs = [other for other in others if alike(bill, other["_from"], other["_sha256"]) or _same_name_on(bill, other)]
            matching = [other for other in theirs if (other["amount"], other["currency"]) == what]
            if first := next((other for other in matching if not _printed_weeks_apart(bill, other)), None):
                bill["counted"], bill["note"], bill["_copy_of"] = False, ONE_COUNTED, (first["id"], first["key"])
                continue
            # Their own mail that names the number again, with no file and no amount ("did you get it?"), is that bill:
            # as a second one, an OK or the end of a hold had two to choose from, and was for neither.
            if bill["amount"] is None and not bill["_sha256"] and not bill["_corrects"] and (first := next((other for other in others if other["amount"] is not None and _same_source(bill, other)), None)):
                bill["counted"], bill["note"], bill["_copy_of"] = False, "Only names this invoice again, counted once", (first["id"], first["key"])
                continue
            if matching and bill["amount"] is not None:
                # A number that stays the same every month is an account number: each month's bill is owed.
                for other in (bill, *matching):
                    other["note"] = other["note"] or SAME_NUMBER
            elif filed := next((other for other in theirs if _gives_a_lower_balance(bill, other)), None):
                _say_the_balance(bill, filed)
            elif theirs and None in (bill["amount"], *(other["amount"] for other in theirs)):
                bill["note"] = "Same invoice number as another bill: check it isn't the same one"
            elif theirs:
                bill["note"] = DIFFERENT_AMOUNT
                for other in theirs:
                    other["note"] = other["note"] or DIFFERENT_AMOUNT
            elif bill["amount"] is not None and any((other["amount"], other["currency"]) == what for other in others):
                bill["note"] = "Another sender has a bill with this number and amount: check it isn't the same one"
            kept.append(bill)
        for bill in same:
            newer = [other for other in same if _takes_the_place(other, bill, apart.get(bill["id"], ())) and (other["group"] != "old" or bill["group"] == "old")]
            if newer and bill["counted"]:
                _mark_replaced(bill, max(newer, key=lambda other: other["received_at"]))
            rest = [other for other in same if _pays_part(other, bill, apart.get(bill["id"], ())) and (other["group"] != "old" or bill["group"] == "old")]
            if rest and bill["counted"]:
                _mark_part_paid(bill, max(rest, key=lambda other: other["received_at"]))
        # What only a replaced one differs from is no question any more.
        for bill in same:
            if bill["counted"] and bill["note"] == DIFFERENT_AMOUNT and not any(
                other is not bill and other["counted"] and (other["note"] == DIFFERENT_AMOUNT or other["_from"] == bill["_from"] and other["amount"] != bill["amount"]) for other in same
            ):
                bill["note"] = ""
        _say_earlier_day(same)
        for bill in same:
            marked = [(one["_from"], one["_sha256"], {one["_for"]} - {""}) for one in dealt if invoice_key(one["invoice"]) == key and not _other_part(bill, one)]
            if bill["counted"] and any(alike(bill, place, sha256) and not (names and all(invoices.other_customer(bill["_for"], name) for name in names)) for place, sha256, names in [*done.get(key, []), *marked]):
                bill["note"] = ". ".join(part for part in (CAME_AFTER_DONE, bill["_earlier"]) if part)
            made = bill["counted"] and bill["_corrects"] and not bill["note"]
            if made and any(bill["_from"] and bill["_from"] == place for number, found in done.items() if _made_from(key, number) for place, _sha256, _names in found):
                bill["note"] = "You marked the invoice this one corrects done: check it isn't paid already"
    _say_replaced_by_another_number(store, bills, by_number)
    # "GC-1180R" beside "GC-1180": the retainage on it, or GC-1180 again, corrected. The invoice says which, or nobody does.
    _mark_balances_that_only_mention(store, bills)
    for key, same in by_number.items():
        plain = _WITH_ENDING.fullmatch(key)
        earlier = [number for number in families[_first_number(key)] if _made_from(key, number)] if plain else []
        for number, other in ((number, other) for number in earlier for other in by_number[number]):
            for bill in same:
                if bill["_corrects"] and bill["counted"] and other["counted"] and _replaces(bill, other, store.different_bills(other["id"])):
                    _mark_replaced(other, bill)
                    continue
                beside = number == plain.group(1) and bill["counted"] and other["counted"]
                if beside and not bill["note"] and bill["_from"] == other["_from"] and not bill["_retainage"]:
                    bill["note"], bill["_beside"] = f"{other['invoice']} is on this list too: check this isn't a corrected copy of it", other
    closed = {row[3] for row in same_number if row[0] in by_number and is_done.get(row[3]) == "copy"}
    # "CP-5521-R" marked done: it is read too, to tell whether it took the place of the CP-5521 on the list.
    ended = {row[3] for row in with_ending if is_done.get(row[3]) == "done"}
    return {row[3] for row in known if named.get(row[3], ()) is not None} | closed | ended


# A new charge under the same number, whose words may speak of a balance too: "Phase 2 of 6051 ... contract balance after this".
_A_NEW_CHARGE = when_used(
    r"\b(?:instal?lments?|draws?|phases?|shipments?|deliver\w+|additional|extra|freight|retainage|retention|progress|monthly|(?:this|next|new)\s+(?:month|period|charges?)|second|third|next|"
    + _MONTH_NAMED + r"\s+(?:charges?|services?|rent|bill|invoice))\b", re.I)
_NOT_ITS_BALANCE = r"(?<!contract )(?<!order )(?<!account )(?<!previous )(?<!prior )(?<!opening )(?<!last )"
_A_CLIENT = when_used(r"\b((?:[A-Z][\w&'.-]*\s+){1,4}(?:LLC|Inc|Ltd|Corp|LP|LLP|Co)\b)|\bbill(?:ed)?\s+to\s*:?\s*([^\n,]{3,60})")

_FOR_A_CLIENT = when_used(r"\b[Ff]or\s+(?:[A-Z][\w&'.-]*\s+){1,4}(?:LLC|Inc|Ltd|Corp|LP|LLP|Co)\b")


def _states_as_the_balance(bill: dict[str, Any], *, new_charges: bool = False) -> bool:
    """Whether the words give this very sum as what is left: "the balance is $8,000.00", "$400.00 is still outstanding". Not
    a footer's "pay your balance online", nor "balance forward: $0.00" beside a new charge. ``new_charges``: also where
    the words may speak of a new charge."""
    words = plain_bills.THAT_INVOICE.sub(r"\1", bill["_words"])
    if not new_charges and _A_NEW_CHARGE.search(words):
        return False
    if bill["currency"] in money.THREE_DECIMALS:
        words = money.with_thousandths(words)
        figure = rf"(?:{bill['currency']}\s?)?" + f"{bill['amount']:.3f}".replace(".", money.POINT) + rf"(?:\s?{bill['currency']})?"
    else:
        whole, cents = f"{bill['amount']:,.2f}".split(".")
        figure = r"(?:US)?[$€£]?\s?" + whole.replace(",", ",?") + (r"(?:\.00)?" if cents == "00" else rf"\.{cents}") + r"(?![\d,.]*\d)"
    return bool(
        re.search(_NOT_ITS_BALANCE + r"\bbalance\b(?!\s+(?:forward|carried|of\s+(?:your|the)\s+order))[^.!?\n$€£]{0,45}?" + figure, words, re.I)
        or re.search(r"(?<![\d,.])" + figure + r"\s+(?:is\s+|are\s+)?(?:still\s+)?(?:outstanding|remaining|remains|unpaid|left|still\s+(?:due|owed|open))\b", words, re.I)
    )


def _gives_a_lower_balance(bill: dict[str, Any], filed: dict[str, Any]) -> bool:
    """Whether a later mail with no file, that reminds or names a balance, gives less than the invoice on file under the
    same number: which sum holds is for you to check. Not a corrected invoice, and not the
    rest after a part payment that adds up (_pays_part)."""
    return bool(
        filed["_sha256"] and not bill["_sha256"] and not bill["_corrects"] and bill["amount"] and _states_as_the_balance(bill)
        and bill["_from"] and bill["_from"] == filed["_from"] and bill["received_at"] > filed["received_at"] and bill["currency"] == filed["currency"]
        and None not in (bill["amount"], filed["amount"]) and 0 < bill["amount"] < filed["amount"]
        and not _for_another_client(bill, filed) and not _pays_part(bill, filed, ())
    )


def _for_another_client(bill: dict[str, Any], filed: dict[str, Any]) -> bool:
    """Whether a later mail is about another client's bill than this one."""
    return bool(
        invoices.other_customer(bill["_for"], filed["_for"])
        # "Reminder for Maple Court LLC": a client named in the words only.
        or any(invoices.other_customer(one or two, filed["_for"]) for one, two in _A_CLIENT.findall(bill["_words"]))
        or not filed["_for"] and _FOR_A_CLIENT.search(bill["_words"])
    )


def _say_the_balance(bill: dict[str, Any], filed: dict[str, Any]) -> None:
    said = f"They give {fmt_money(bill['amount'], symbol=symbol_for(bill['currency']))} as the balance: check which holds"
    # Both are added up: which holds is for you to say, and a sum too many is seen where one too few isn't.
    if said not in bill["note"]:
        bill["note"] = said if bill["note"] == DIFFERENT_AMOUNT or not bill["note"] else f"{bill['note']}. {said}"
    if said not in filed["note"]:
        filed["note"] = ". ".join(part for part in (filed["note"], said) if part)


def _mark_balances_that_only_mention(store: Store, bills: list[dict[str, Any]]) -> None:
    """The same of a reminder whose words name the invoice ("LS-4471 is due Monday") with no number read from them."""
    by_sender: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for filed in bills:
        if filed["counted"] and filed["_from"] and filed["_sha256"] and len(filed["invoice"]) >= 4:
            by_sender[filed["_from"]].append(filed)
    for bill in bills:
        if not bill["counted"] or bill["invoice"] or bill["_sha256"] or not bill["_from"]:
            continue
        words = bill["_words"].lower()
        named = [
            filed for filed in by_sender.get(bill["_from"], ())
            if filed["counted"] and filed["invoice"].lower() in words and re.search(rf"(?<![\w-]){re.escape(filed['invoice'])}(?![\w-])", bill["_words"], re.I)
        ]
        if len(named) == 1 and named[0]["id"] not in store.different_bills(bill["id"]) and _gives_a_lower_balance(bill, named[0]):
            _say_the_balance(bill, named[0])


_BALANCE_WORD = when_used(r"\b(?:balance|remain\w{0,5}|outstanding|unpaid|left|still\s+(?:due|owed|open))\b", re.I)
# A sum in a sentence about money that came in: "$400", "$400.00", "\u20ac1.400,00", "KWD 10.125" (as with_thousandths writes it).
_CAME_SUM = when_used(
    r"(?<![\d.,])(?:[$€£]\s?(?:\d{1,3}(?:[,.]\d{3}){1,4}(?:[.,]\d\d)?|\d{1,9}(?:[.,]\d\d)?)|\d{1,3}(?:,\d{3}){1,4}\.\d\d|\d{1,3}(?:\.\d{3}){1,4},\d\d|\d{1,9}[.,]\d\d|\d{1,12}" + money.POINT + r"\d{3})(?![.,]?\d)"
)
# What a balance is said to be of or for: "for the kitchen job", "on the Maple Street project".
_IS_ABOUT = when_used(r"\b(?:for|on|of|from)\s+(?:the|your|our|this|that|a)\s+([^.,;:!?\n$€£]{3,60})", re.I)
# "Job 2231", "PO #4471", "order no. 88120": what a number is given for.
_NUMBERED_THING = when_used(r"(?:\#[ \t]?|\b(?:job|project|order|po|quote|estimate|contract|invoice|bill|account|unit|lot|site|no\.?|number)[ \t:]{1,3}(?:(?:no\.?|number|\#)[ \t]{0,2})?)((?=[\w-]{0,30}\d)[\w-]{2,31})", re.I)
# Words that name no work or goods: they say nothing of which bill is meant.
_SAYS_NOTHING = frozenset(
    "account accounting accounts amount applied appreciate appreciated arrived attached attention balance been bill billing bills books brings business came cheque check checks clear cleared "
    "company continued cooperation cordially credited customer date days dear deposit down dollars due email euros final follow following friendly from full gentle have hello help hope inbox "
    "invoice invoices into just kindly know leaves leaving left letter mail makes message much news note notice office open original outstanding overdue owed owing paid part partial past patience "
    "payable payment payments please posted pounds processed prompt question quick receipt received recently record records reminder remainder remaining remains remittance reply rest safely "
    "second settle shows soon statement status still sum support team thank thanks that their this today total transfer unpaid update vendor very week well were which will wire with yesterday your "
    "monday tuesday wednesday thursday friday saturday sunday".split()
)
_GREETING = when_used(r"\A\s{0,9}(?:hi|hello|hey|dear|good\s+(?:morning|afternoon|evening|day))\b[^,.!:;\n$€£]{0,40}(?:[,.!:;]|\n|\Z)", re.I)
# "Job: Henderson house" on a line of its own.
_LABELLED = when_used(r"^[ \t]{0,9}(?:job|project|property|site|location|address|customer|client|re|subject|work|service|description)[ \t]{0,3}:[ \t]{0,3}([^\n]{3,60})", re.I | re.M)
# "On last month's invoice", "for the earlier bill": not the one that is known here.
_ANOTHER_ONE = when_used(r"\b(?:last|previous|prior|earlier|older?|other|another|next|new)\b", re.I)
_LONG_WORD = when_used(r"[^\W\d_]{4,30}")


def _only_one_bill(store: Store, rest: dict[str, Any], theirs: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The one bill that a mail with no invoice number asks for the rest of, when its words leave no doubt: they call the
    sum a balance, what they say was paid makes up the difference to the cent (or they say "the balance on your $1,000.00 invoice"),
    that fits one bill alone, and they speak of no other work, month or client, nor of money that came before the bill did.
    Else None."""
    if rest["_doubted"] or not _states_as_the_balance(rest):
        return None
    words = money.with_thousandths(rest["_words"])
    left, paid, dated, says = Decimal(str(rest["amount"])), set(), set(), []
    subject, _, typed = words[:4000].partition("\n")
    sentences = re.split(r"(?<=[.!?])\s+|\n", _GREETING.sub("", typed))
    for at, sentence in enumerate([subject, *sentences]):
        sums = {money.parse_amount(found[0]) for found in _CAME_SUM.finditer(sentence)}
        if _CAME_IN.search(sentence) and not _NOT_IN.search(sentence):
            paid |= sums
            dated |= {day for raw in _A_DATE.findall(sentence) if (day := parse_due_date(raw, as_of=date.fromisoformat(rest["received_on"]), past=True))}
        if at and (sums & paid or left in sums):
            says = sentences[:at]  # all that is said up to the sums, whatever it is called there
    wholes = {money.parse_amount((found["a"] or found["b"]).rstrip(".,")) for found in plain_bills.THAT_INVOICE.finditer(words[:4000])}
    fits = [one for one in theirs if (whole := Decimal(str(one["amount"]))) - left in paid or whole in wholes]
    # Another bill of theirs for just this sum may be the one that is meant.
    if len(fits) != 1 or any(one["amount"] == rest["amount"] for one in theirs) or (fits[0]["group"] != "old" and rest["group"] == "old"):
        return None
    bill = fits[0]
    if any(day < bill["received_on"] for day in dated) or any(_ANOTHER_ONE.search(sentence) for sentence in says):
        return None
    if bill["amount"] <= rest["amount"] or _months_of(rest["_words"]) - _months_of(bill["_words"]):
        return None
    email = store.get_email(bill["id"])
    if email is None:
        return None
    text_of_it = "\n".join([bill["vendor"], rest["vendor"], rest["sender"], email.subject or "", *((text or "")[:MOST_FOR_NAME] for text in (email.body_text, *(file.extracted_text for file in email.attachments)))]).lower()
    if any(number.lower() not in text_of_it for number in _NUMBERED_THING.findall(rest["_words"][:4000])):
        return None
    known = set(_LONG_WORD.findall(text_of_it))
    about = [rest["subject"], *says, *_LABELLED.findall(typed), *(found[1] for found in _IS_ABOUT.finditer(rest["_words"].partition("\n")[2][:4000]))]
    named = {word.lower() for text in about for word in _LONG_WORD.findall(_A_DATE.sub(" ", text))} - _SAYS_NOTHING
    return None if named - known else bill


def _mark_rests_with_no_number(store: Store, settings: Settings, bills: list[dict[str, Any]], today: date, spoken_of: Callable[[], _Spoken], *, near: Any, shared: dict[str, Any]) -> None:
    """"Thank you for your payment of $400.00. The remaining balance is $600.00", with no invoice number: what is left of
    the $1,000.00 bill from the same sender is counted once, on the later mail. When it isn't certain which bill is meant,
    or that one is, both stay in the total and say to check: a bill too many is seen where one too few isn't."""
    def asks_for_a_rest(one: dict[str, Any]) -> bool:
        return bool(one["amount"] and one["_from"] and not (one["invoice"] or one["_sha256"] or one["_statement"] or one["pay_app"] or one["_part"] or one["locked"]))

    rests = [bill for bill in bills if bill["counted"] and asks_for_a_rest(bill)]
    places = {bill["_from"] for bill in bills if bill["counted"] and bill["_from"]}
    # One you marked done still stands for the bill it was the rest of.
    here = {bill["id"] for bill in bills}
    said = [email_id for email_id in spoken_of().balances if email_id not in here] if places else []
    if said:
        times = store.done_times(said)
        rests += [bill for bill in _marked_done(store, settings, list(times)[:_MOST_DONE], today, near=near, shared=shared) if asks_for_a_rest(bill) and bill["_from"] in places]
    for rest in sorted(rests, key=lambda one: one["received_at"] or ""):
        apart = store.different_bills(rest["id"])
        theirs = [
            one for one in bills
            if one["counted"] and one["id"] != rest["id"] and one["id"] not in apart and one["_from"] == rest["_from"] and one["received_at"] < rest["received_at"]
            and one["amount"] is not None and one["amount"] >= rest["amount"] and one["currency"] == rest["currency"] and not (one["pay_app"] or one["_part"])
            # One address may send the bills of many vendors.
            and (one["vendor_key"] == rest["vendor_key"] or invoices.same_name(one["vendor"], rest["vendor"])) and not _for_another_client(rest, one)
        ]
        if not theirs or not (rest["_gone"] or rest["counted"]):
            continue
        if bill := _only_one_bill(store, rest, theirs):
            _mark_part_paid(bill, rest, ", which you marked done" if rest["_gone"] else "")
        elif not rest["_gone"] and (larger := [one for one in theirs if one["amount"] > rest["amount"]]) and _states_as_the_balance(rest, new_charges=True):
            _say_the_balance(rest, larger[0] if len(larger) == 1 else rest)


def _printed_weeks_apart(bill: dict[str, Any], other: dict[str, Any]) -> bool:
    """Whether two bills with one number and amount each print their own date, weeks apart. The same file, or a reminder,
    is still another copy."""
    if bill["_reminds"] or other["_reminds"] or (bill["_sha256"] and bill["_sha256"] == other["_sha256"]):
        return False
    return bool(bill["_dated"] and other["_dated"]) and abs((bill["_dated"] - other["_dated"]).days) >= 20


def _say_earlier_day(same: list[dict[str, Any]]) -> None:
    """A later copy of a bill that gives an earlier day than the one counted: the one counted says so. Its day isn't
    moved, as which of the two is right can't be told."""
    for first in same:
        first["_earlier"] = ""
        days = [
            bill["due"] for bill in same
            if bill["_copy_of"] == (first["id"], first["key"]) and bill["due"] and first["due"] and bill["due"] < first["due"] and _same_source(bill, first)
        ]
        if first["counted"] and days:
            day = date.fromisoformat(min(days))
            first["_earlier"] = f"Another copy gives an earlier due day, {day:%b} {day.day}: check which is right"
            first["note"] = ". ".join(part for part in (first["note"], first["_earlier"]) if part)


def _say_copies(bills: list[dict[str, Any]]) -> None:
    """What each copy's task says, and which email it is a copy of, from what was found above. A copy of a copy of one
    marked done is a copy of that one too, and a copy of one that a corrected invoice replaced is replaced with it: neither
    is said to be counted. Nothing of one from another sending place, whatever it is counted as."""
    known = {(bill["id"], bill["key"]): bill for bill in bills}
    for bill in bills:
        first = known.get(bill["_copy_of"])
        if first and not _same_source(bill, first):
            continue
        if first and first["note"] == COPY_OF_DONE:
            bill["note"] = COPY_OF_DONE
        if done := bill["_done_copy"] or (first and first["_done_copy"]):
            other, _key, words = done
        elif first and first["replaced"]:
            bill["replaced"], bill["note"] = first["replaced"], first["note"]
            other, words = first["id"], "Another copy of a bill that a corrected invoice replaced: not added up"
        elif first:
            who = first["sender"] if first["vendor"].startswith("Vendor not read") else first["vendor"]
            other, words = first["id"], f"Another copy of the bill from {who}: counted once"
        else:
            continue
        if other != bill["id"]:
            bill["copy"] = {"words": words, "id": other}


def _say_which(bills: list[dict[str, Any]], settings: Settings, today: date) -> None:
    """``which``: for rows that show the same vendor and number (a bill that came twice), what its buttons add to their
    names to say which row they are on: the subject when that tells them apart, else when its email came. Never of held
    mail, which isn't among them."""
    from controller_inbox.actions import aware_utc, parse_stamp

    alike: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for bill in bills:
        bill["which"] = ""
        alike[bill["vendor"].lower(), (bill["pay_app"] or bill["invoice"] or bill["file"] or bill["subject"]).lower()].append(bill)
    for same in alike.values():
        if len(same) < 2:
            continue
        for bill in same:
            came = parse_stamp(bill["received_at"])
            came = aware_utc(came).astimezone(settings.tz) if came else None
            when = f"email of {day_label(came.date(), today)} {clock_time(came)}" if came else "email with no date"
            alone = sum(other["subject"] == bill["subject"] for other in same) == 1
            bill["which"] = bill["subject"] if alone else when
        said = [bill["which"] for bill in same]
        for n, bill in enumerate(sorted(same, key=lambda one: (one["received_at"] or "", one["id"], one["key"])), 1):
            if said.count(bill["which"]) > 1:
                bill["which"] += f", {n} of {len(same)}"


def copies(store: Store, settings: Settings, today: date, actions: Collection[ActionItem]) -> dict[str, dict[str, str]]:
    """By task id, what an open task to enter a bill says when its bill is another copy: {"words", "id"} of the other
    email (``_say_copies``). Nothing is closed: the copy could be a corrected bill, or a trick."""
    asked = [action for action in actions if action.source == "invoice" and action.status == ActionStatus.OPEN]
    if not asked:
        return {}
    found = _copy_bills(store, settings, today)
    return {action.id: found[action.email_id, action.bill] for action in asked if (action.email_id, action.bill) in found}


def _copy_bills(store: Store, settings: Settings, today: date) -> dict[tuple[str, str], dict[str, str]]:
    """The copies on the page, by email and bill: kept on their own, so Today and Tasks don't unpack the whole page."""
    word, settings = store.bills_word()[0], settings.model_copy()  # as in ``_kept``
    key = (word, str(store.path), today, company.ours(store, settings), settings.model_dump_json())
    found = _COPIES.get(key) if word else None
    if found is None:
        found = {(bill["id"], bill["key"]): bill["copy"] for group in _kept(store, settings, today)["groups"] for bill in group["bills"] if bill["copy"]}
        if word:
            _COPIES.put(key, found)
    return found


def copies_by_email(store: Store, settings: Settings, today: date) -> dict[str, dict[str, str]]:
    """``copies`` by email, for a list with a row each (AP coding)."""
    return {email_id: copy for (email_id, _key), copy in _copy_bills(store, settings, today).items()}


def copy_emails(store: Store, settings: Settings, today: date) -> set[str]:
    """The emails that bring a bill that is another copy: the only ones whose tasks ``copies`` says anything of."""
    return {email_id for email_id, _key in _copy_bills(store, settings, today)}


def _say_replaced_by_another_number(store: Store, bills: list[dict[str, Any]], by_number: dict[str, list[dict[str, Any]]]) -> None:
    """"This replaces invoice TC-100" on TC-101: TC-100 says so. Both stay in the total, as which one is owed is yours
    to check."""
    for newer in bills:
        if not (newer["_corrects"] and newer["counted"] and newer["_from"]):
            continue
        mine = invoice_key(newer["invoice"]) or ""
        for number in newer["_replaces"]:
            if not mine or number == mine or _made_from(mine, number):
                continue  # the same number, or an ending on it, is said below
            for bill in by_number.get(number, ()):
                if (bill["counted"] and bill["_from"] == newer["_from"] and bill["received_at"] < newer["received_at"] and not invoices.other_customer(newer["_for"], bill["_for"])
                        and bill["id"] not in store.different_bills(newer["id"])):
                    came = date.fromisoformat(newer["received_on"])
                    said = f"{newer['invoice']} of {came:%b} {came.day} {REPLACES}: check which to pay"
                    bill["note"] = ". ".join(part for part in (bill["note"], said) if part)


def _takes_the_place(newer: dict[str, Any], bill: dict[str, Any], apart: Collection[str]) -> bool:
    """Whether a bill with the same number says that it is this one corrected: from the same sender, sent later, for
    another amount, and not one you said is a different bill (``apart``)."""
    return bool(
        not invoices.other_customer(newer["_for"], bill["_for"])
        and newer["_corrects"] and newer["received_at"] > bill["received_at"] and newer["_from"] and newer["_from"] == bill["_from"] and None not in (newer["amount"], bill["amount"])
        and newer["amount"] != bill["amount"] and newer["currency"] == bill["currency"] and newer["id"] not in apart
    )


def _replaces(newer: dict[str, Any], bill: dict[str, Any], apart: Collection[str]) -> bool:
    """Whether "55120-A", which says that it is a corrected invoice, takes the place of "55120": from the same sender, sent
    later. For the same amount too, as with another number it is no copy of it. Not the retainage on it."""
    return bool(
        not invoices.other_customer(newer["_for"], bill["_for"])
        and newer["received_at"] > bill["received_at"] and newer["_from"] and newer["_from"] == bill["_from"] and None not in (newer["amount"], bill["amount"])
        and newer["currency"] == bill["currency"] and newer["id"] not in apart and not newer["_retainage"]
    )


def _mark_replaced(bill: dict[str, Any], by: dict[str, Any], done: str = "") -> None:
    came = date.fromisoformat(by["received_on"])
    bill["counted"], bill["replaced"] = False, f"replaced by the corrected one of {came:%b} {came.day}{done}"
    bill["replaced_by"] = by["id"], by["key"]
    bill["note"] = f"{bill['replaced'][:1].upper()}{bill['replaced'][1:]}: not added up"


def lately(store: Store, settings: Settings, today: date) -> dict[str, Any]:
    """The bills whose email was marked done in the last days, the last first, each to put back, and ``said``: how far
    back they go. None of held mail, and none that was marked not a bill. A bill that came twice is one row; and a
    reminder, or another copy, marked done while its bill is still to pay took none off, so it isn't here. Kept as the
    page itself is (``board``)."""
    word, settings = store.bills_word()[0], settings.model_copy()  # as in ``_kept``
    key = (word, str(store.path), today, company.ours(store, settings), str(settings.tz), settings.model_dump_json())
    kept = _LATELY.get(key) if word else None
    if kept is None:
        kept = pickle.dumps(_lately(store, settings, today), pickle.HIGHEST_PROTOCOL)
        if word:
            _LATELY.put(key, kept)
    return pickle.loads(kept)


def _lately(store: Store, settings: Settings, today: date) -> dict[str, Any]:
    first = today - timedelta(days=LATELY_DAYS)
    since = datetime.combine(first, time.min, settings.tz).astimezone(timezone.utc).isoformat(timespec="seconds")
    done = store.done_bills_since(since, MOST_LATELY + 1)
    ids = [email_id for email_id, _at in done]
    brought = _bring(store, settings, ids, today, held_near(store), company.ours(store, settings), vendors.sending(store, store.bills_word()[1])) if ids else {}
    marks = store.bill_marks(ids)
    rows = []
    for email_id, at in done:
        marked = marks.get(email_id, {})
        for kept in brought.get(email_id, (None, ()))[1]:
            mark = marked.get(kept["key"]) or marked.get(invoices.WHOLE_EMAIL) or {}
            if mark.get("mark") != "not_bill":
                rows.append({**kept, "mark": "done", "marked_at": mark.get("at") or at})
    rows.sort(key=lambda bill: pay_word._stamp(bill["marked_at"]), reverse=True)
    standing = _standing(store, settings, rows, today)
    rows = _each_once(store, [row for row in rows if not _still_to_pay(store, row, standing)])
    rows = [{name: value for name, value in row.items() if not name.startswith("_")} for row in rows]
    _say_which(rows, settings, today)
    if len(rows) > MOST_LATELY or len(done) > MOST_LATELY:
        rows = rows[:MOST_LATELY]
        first = pay_word._stamp(rows[-1]["marked_at"]).astimezone(settings.tz).date() if rows else first
        return {"bills": rows, "said": f"The last {len(rows)} you marked done, back to {day_label(first, today)}. None is in the totals."}
    return {"bills": rows, "said": f"What you marked done since {day_label(first, today)}. None is in the totals."}


def _standing(store: Store, settings: Settings, rows: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """The bills counted on Bills to pay that could be one of these marked done: of the same amount or number."""
    if not rows:
        return []
    sums, numbers = {(row["amount"], row["currency"]) for row in rows}, {invoice_key(row["invoice"]) for row in rows if row["invoice"]}
    shown = [bill for group in _kept(store, settings, today)["groups"] for bill in group["bills"] if bill["counted"]]
    wanted = {(bill["id"], bill["key"]) for bill in shown if (bill["amount"], bill["currency"]) in sums or bill["invoice"] and invoice_key(bill["invoice"]) in numbers}
    ids = list(dict.fromkeys(email_id for email_id, _key in wanted))
    brought = _bring(store, settings, ids, today, held_near(store), company.ours(store, settings), vendors.sending(store, store.bills_word()[1])) if ids else {}
    return [bill for _held, found in brought.values() for bill in found if (bill["id"], bill["key"]) in wanted]


def _one_bill(store: Store, bill: dict[str, Any], other: dict[str, Any]) -> bool:
    """Whether two bills, each as its email brings it, are one that came twice, as the page tells it (``_mark_copies``,
    ``_mark_alike``): the same number and sum, or, with a number missing, the same asked for again."""
    if bill["currency"] != other["currency"] or _other_part(bill, other) or _printed_weeks_apart(bill, other) or bill["id"] == other["id"]:
        return False
    first, later = sorted((bill, other), key=lambda one: one["received_at"] or "")
    if bill["invoice"] and other["invoice"]:
        if invoice_key(bill["invoice"]) != invoice_key(other["invoice"]):
            return False
        # Their own mail that only names the number, with no file and no amount, is that bill too.
        names = later["amount"] is None and not later["_sha256"] and not later["_corrects"]
        same = _same_source(bill, other) or bill["amount"] == other["amount"] and (not links.one_senders(bill["invoice"]) or _same_name_on(bill, other))
        alike = same and (bill["amount"] == other["amount"] or names)
    else:
        alike = bill["amount"] == other["amount"] and bool(bill["amount"]) and bool(bill["_from"]) and bill["_from"] == other["_from"] and _asks_again(later, first)
    return alike and other["id"] not in store.different_bills(bill["id"])


def _still_to_pay(store: Store, done: dict[str, Any], standing: list[dict[str, Any]]) -> bool:
    """Whether the bill of an email marked done was on the list then and is still counted there. One that came after
    asks for the money again: what was marked done was done."""
    at = pay_word._stamp(done["marked_at"])
    return any(pay_word._stamp(bill["received_at"]) <= at and _one_bill(store, done, bill) for bill in standing)


def _each_once(store: Store, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A bill whose copies were all marked done is one row, where the last of them stood, and says so: Put back brings
    back every copy (``services.mark_bill``), as one still done would keep it out of the total."""
    kept: list[dict[str, Any]] = []
    for row in rows:
        first = next((one for one in kept if _one_bill(store, one, row)), None)
        if first is None:
            kept.append({**row, "came": 1})
        else:
            first["came"] += 1
            first["note"] = f"Came {first['came']} times: one bill, put back together"
    return kept


def _marked_done(store: Store, settings: Settings, email_ids: list[str], today: date, *, near=None, shared: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """The bills of emails marked done, only to know what was written about paying them. None of held mail."""
    if not email_ids:
        return []
    known = {} if shared is None else shared.setdefault("gone", {})  # by email, its bills before any mark
    if new := [email_id for email_id in email_ids if email_id not in known]:
        ours, sent = company.ours(store, settings), vendors.sending(store)
        for email in store.get_emails(new).values():
            if fraud.attachments_locked(email):
                known[email.id] = []
                continue
            received = received_day(email.received_at, settings.tz, fallback=today)
            own, found = _brought(store, email, received, near=near)
            known[email.id] = [_bill(own, invoice, received, today, settings, ours, sent) for invoice in found]
    marks = store.bill_marks(email_ids)
    bills = [_with_mark({**bill, "_gone": True}, marks.get(email_id, {}), at) for email_id, at in store.done_days(email_ids).items() for bill in known.get(email_id, ())]
    for email_id in [email_id for email_id in new if any(bill.get("_short") for bill in known.get(email_id, ()))]:
        del known[email_id]  # as in ``_board``: these go by your marks too
    return [bill for bill in bills if bill["mark"] != "not_bill"]


def _leaving(store: Store, bills: list[dict[str, Any]]) -> dict[str, int]:
    """By email, how many bills are no longer to pay once it is marked done: its own, and one it has only a copy of, whose
    other copy isn't added up any more then (``_mark_done_copies``). Not one that another copy still has to pay."""
    by_number: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for bill in bills:
        if bill["invoice"]:
            by_number[invoice_key(bill["invoice"])].append(bill)
    out: dict[str, set[Any]] = defaultdict(set)
    counted: dict[Any, list[dict[str, Any]]] = defaultdict(list)  # looked up, so each bill doesn't go through all the others
    for bill in bills:
        if bill["counted"]:
            counted[bill["id"], bill["key"]].append(bill)
    for bill in bills:
        if not bill["counted"] and bill["_copy_of"] is None and not bill.get("_short"):  # one to open and check is still to pay
            continue
        key, what = invoice_key(bill["invoice"]) if bill["invoice"] else "", (bill["amount"], bill["currency"])
        copies = [other for other in by_number.get(key, ()) if other["id"] != bill["id"] and (other["amount"], other["currency"]) == what and not _other_part(bill, other)]
        if copies:
            apart = store.different_bills(bill["id"])
            copies = [other for other in copies if other["id"] not in apart]
        stays = counted.get(bill["_copy_of"], []) + [other for other in copies if other["counted"]]
        if not bill["counted"] and any(_only_asked_again(bill, other) for other in stays):
            continue  # a reminder marked done: the bill it asks about stays
        if all(_same_source(bill, other) for other in copies if other["counted"] or other["_copy_of"] == (bill["id"], bill["key"])):
            out[bill["id"]].add((key, *what) if key else bill["key"])
    return {email_id: len(found) for email_id, found in out.items()}


def _only_asked_again(done: dict[str, Any], bill: dict[str, Any]) -> bool:
    """Whether what was marked done, a later mail about this bill, says nothing of it being dealt with, so that the bill
    stays until it is marked done itself: a reminder without the same invoice file, and, under the same invoice number,
    a mail that brings no file where the bill has one, or one that gives another due day (it may be another charge).
    Not a bill set apart as long past due: the later one stood for it in the total."""
    same_file = bool(bill["_sha256"] and bill["_sha256"] == done["_sha256"])
    if same_file or bill["group"] == "old" or pay_word._stamp(done["received_at"]) <= pay_word._stamp(bill["received_at"]):
        return False
    if done.get("_reminds"):
        return True
    if not (done["invoice"] and bill["invoice"]):
        return False
    return bool(bill["_sha256"] and not done["_sha256"]) or bool(done["due"] and bill["due"] and done["due"] != bill["due"])


def _same_source(bill: dict[str, Any], other: dict[str, Any]) -> bool:
    """Whether two bills came from the same sender or are the same file."""
    return bool(bill["_from"] and bill["_from"] == other["_from"] or bill["_sha256"] and bill["_sha256"] == other["_sha256"])


# Two emails further apart than this are two months' rent, unless the later one says that it asks again.
_SAME_MONTH = 20
_MOST_DONE = 200  # done emails looked through for one asked for again, the newest first
ALIKE = "Same sender and amount as another bill: check it isn't the same one"


def _asks_again(bill: dict[str, Any], first: dict[str, Any]) -> bool:
    """Whether a later bill, one of the two without a number, is the earlier one again: the same email or file, or a reminder.
    Never with another day due (next month's rent is a bill of its own), but for a reminder that names the earlier one's
    number: "we have not received rent KP-4471" asks for that one, by a day near its own. A month on, it is next month's bill."""
    number = first["invoice"]
    soon = not (bill["due"] and first["due"]) or abs((date.fromisoformat(bill["due"]) - date.fromisoformat(first["due"])).days) <= 20
    if soon and bill["_reminds"] and len(number) > 3 and re.search(r"\d", number) and re.search(rf"(?<![\w-]){re.escape(number)}(?![\w-])", bill["_words"], re.IGNORECASE):
        return True
    if bill["due"] and first["due"] and bill["due"] != first["due"]:
        return False
    near = (date.fromisoformat(bill["received_on"]) - date.fromisoformat(first["received_on"])).days <= _SAME_MONTH
    same = bill["_said"] == first["_said"] or bool(bill["_sha256"] and bill["_sha256"] == first["_sha256"]) or bool(bill["_conversation"] and bill["_conversation"] == first["_conversation"])
    return (same and (near or bool(bill["due"]))) or bill["_reminds"]


def _mark_alike(store: Store, settings: Settings, bills: list[dict[str, Any]], dealt: list[dict[str, Any]], today: date, ours: Collection[str], *, near: Any, shared: dict[str, Any]) -> None:
    """The copies of a bill that has no number, which ``_mark_copies`` tells by it: the same sender and amount, and the same
    email again or a reminder of it. When only the sender and the amount are the same, both count and the later says so. One
    asked for again after you marked it done counts too, and says that you did."""
    by_sum: dict[tuple[str, float, str], list[dict[str, Any]]] = defaultdict(list)
    for bill in bills:
        if bill["amount"] and bill["_from"] and bill["counted"] and not bill["pay_app"]:
            by_sum[bill["_from"], bill["amount"], bill["currency"]].append(bill)
    by_sum = {key: rows for key, rows in by_sum.items() if not all(bill["invoice"] for bill in rows)}
    if not by_sum:
        return
    done: dict[tuple[str, float, str], list[dict[str, Any]]] = defaultdict(list)
    places = {place for place, _amount, _currency in by_sum}
    ids = [email_id for email_id, address in store.done_bill_senders() if _place(address) in places][:_MOST_DONE]
    gone = _marked_done(store, settings, ids, today, near=near, shared=shared)
    times = store.done_times([bill["id"] for bill in gone]) if gone else {}
    for bill in [*dealt, *gone]:
        done[bill["_from"], bill["amount"], bill["currency"]].append(bill)
    for key, rows in by_sum.items():
        rows.sort(key=lambda bill: (bill["group"] == "old", bill["received_at"] or ""))
        kept: list[dict[str, Any]] = []
        for bill in rows:
            apart = store.different_bills(bill["id"]) if len(rows) > 1 or done.get(key) else set()
            others = [one for one in kept if one["id"] not in apart | {bill["id"]} and not (bill["invoice"] and one["invoice"]) and not _other_part(bill, one)]
            if first := next((one for one in others if _asks_again(bill, one)), None):
                bill["counted"], bill["note"], bill["_copy_of"] = False, ONE_COUNTED, (first["id"], first["key"])
                continue
            paid = [
                one for one in done.get(key, ())
                if one["id"] not in apart and not (bill["invoice"] and one["invoice"]) and not _other_part(bill, one) and _asks_again(*sorted((bill, one), key=lambda row: row["received_at"] or "", reverse=True))
            ]
            if before := next((one for one in paid if not _only_asked_again(one, bill) for at in [one["marked_at"] if not one["_gone"] or one["id"] in times else None] if at and pay_word._stamp(bill["received_at"]) <= pay_word._stamp(at)), None):
                bill["counted"], bill["note"], bill["_done_copy"] = False, COPY_OF_DONE, (before["id"], before["key"], COPY_OF_DONE)
                continue
            if not bill["note"]:
                if paid:
                    bill["note"] = "You marked a bill from this sender for this amount done: check it isn't paid already"
                elif any(not (one["due"] and bill["due"] and one["due"] != bill["due"]) and (date.fromisoformat(bill["received_on"]) - date.fromisoformat(one["received_on"])).days <= _SAME_MONTH for one in others):
                    bill["note"] = ALIKE
            kept.append(bill)


def _mark_done_copies(store: Store, bills: list[dict[str, Any]], done: list[dict[str, Any]]) -> None:
    """A copy of a bill marked done, the same amount from the same sender, isn't to pay when it was here already then,
    and neither is the one that a corrected invoice you marked done replaced.
    One that came later is counted, and says that you marked one done: it may ask for the money again."""
    counted = {invoice_key(bill["invoice"]) for bill in bills if bill["counted"] and bill["invoice"]}
    _mark_replaced_by_an_ending(store, bills, done)
    done = [bill for bill in done if bill["mark"] == "done" and invoice_key(bill["invoice"]) in counted]
    if not done:
        return
    times = store.done_times([bill["id"] for bill in done if bill["_gone"]])
    by_number: dict[str, list[tuple[dict[str, Any], str]]] = defaultdict(list)
    for bill in done:
        if (at := bill["marked_at"] if not bill["_gone"] or bill["id"] in times else None):  # none for one closed as a copy
            by_number[invoice_key(bill["invoice"])].append((bill, at))
    for bill in bills:
        if not bill["counted"] or not (others := by_number.get(invoice_key(bill["invoice"]))):
            continue
        apart = store.different_bills(bill["id"])
        for other, at in others:
            if _other_part(bill, other):
                continue
            # Another month's bill under an account number, dated weeks from the one marked done, is still owed.
            same = _same_source(bill, other) and (bill["amount"], bill["currency"]) == (other["amount"], other["currency"]) and other["id"] not in apart and not _printed_weeks_apart(bill, other)
            # The same amount again, or their mail that only names it (no file, no amount).
            names = _same_source(bill, other) and other["id"] not in apart and bill["amount"] is None and not bill["_sha256"] and not bill["_corrects"]
            if (same or names) and pay_word._stamp(bill["received_at"]) <= pay_word._stamp(at) and not _only_asked_again(other, bill):
                bill["counted"], bill["note"], bill["_done_copy"] = False, COPY_OF_DONE, (other["id"], other["key"], COPY_OF_DONE)
                if bill["amount"] is None:
                    bill["_copy_of"] = (other["id"], other["key"])  # what was written about paying it is about this
                break
            if same and bill["amount"] is not None:
                bill["_done_copy"] = other["id"], other["key"], CAME_AFTER_DONE
            if other["id"] not in apart and _gives_a_lower_balance(bill, other):
                bill["note"] = f"Gives {fmt_money(bill['amount'], symbol=symbol_for(bill['currency']))} as the balance of one you marked done: check it isn't paid"
            if _takes_the_place(other, bill, apart):
                _mark_replaced(bill, other, ", which you marked done")
                break
            if _pays_part(other, bill, apart):
                _mark_part_paid(bill, other, ", which you marked done")
                break


def _mark_behind_not_bills(store: Store, bills: list[dict[str, Any]], aside: list[dict[str, Any]]) -> None:
    """"Not a bill" on the email with what is left, or with the corrected figure, says that email isn't one to pay. It
    doesn't bring the earlier figure back: what was paid stays paid. The earlier bill says so and isn't added up."""
    said = ", which you said is not a bill"
    for newer in aside:
        if newer["pay_app"] or not (number := invoice_key(newer["invoice"])):
            continue
        for bill in bills:
            if not bill["counted"] or bill["pay_app"] or bill["id"] == newer["id"]:
                continue
            key, apart = invoice_key(bill["invoice"]), store.different_bills(bill["id"])
            if key == number and _pays_part(newer, bill, apart):
                _mark_part_paid(bill, newer, said)
            elif key == number and _takes_the_place(newer, bill, apart):
                _mark_replaced(bill, newer, said)
            elif newer["_corrects"] and _made_from(number, key or "") and _replaces(newer, bill, apart):
                _mark_replaced(bill, newer, said)
            else:
                continue
            bill["note"] += ". If you still owe it, put that one back"


def _mark_replaced_by_an_ending(store: Store, bills: list[dict[str, Any]], done: list[dict[str, Any]]) -> None:
    """"55120-A", a corrected invoice you marked done, still takes the place of "55120"."""
    for newer in done:
        if newer["mark"] != "done" or not newer["_corrects"] or not (number := invoice_key(newer["invoice"])):
            continue
        for bill in bills:
            if bill["counted"] and _made_from(number, invoice_key(bill["invoice"]) or "") and _replaces(newer, bill, store.different_bills(bill["id"])):
                _mark_replaced(bill, newer, ", which you marked done")


def _same_app_done(store: Store, bills: list[dict[str, Any]], every: list[payapp.PayApp]) -> set[str]:
    """The emails with the pay app of one of these bills that aren't on the list."""
    here = {bill["id"] for bill in bills if bill["pay_app"]}
    mine = [one for one in every if one.email_id in here and one.n]
    return {one.email_id for one in every if one.email_id not in here and any(one.n == other.n and payapp.same_contract(one, other) for other in mine)}


def _mark_kin(store: Store, bills: list[dict[str, Any]], every: list[payapp.PayApp]) -> None:
    """Which bills are one: copies, one sent again for another amount, and the versions of a pay app. ``_kin`` is the
    same on them. Not those you said are different bills."""
    apps = {(one.email_id, one.key): one for one in every}
    by_number: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_app: dict[int, list[tuple[dict[str, Any], payapp.PayApp]]] = defaultdict(list)

    def join(bill: dict[str, Any], other: dict[str, Any]) -> None:
        if bill["_kin"] != other["_kin"]:
            old, new = bill["_kin"], other["_kin"]
            for one in bills:
                if one["_kin"] == old:
                    one["_kin"] = new

    for bill in bills:
        if key := invoice_key(bill["invoice"]):
            apart = store.different_bills(bill["id"]) if by_number[key] else ()
            for other in by_number[key]:
                if other["id"] in apart or invoices.other_customer(bill["_for"], other["_for"]):
                    continue
                if (not links.one_senders(bill["invoice"]) or bill["_from"] == other["_from"] or (bill["_sha256"] and bill["_sha256"] == other["_sha256"])
                        or _same_name_on(bill, other)):
                    join(bill, other)
            by_number[key].append(bill)
        if bill["pay_app"] and (one := apps.get((bill["id"], bill["key"]))) and one.n:
            for other, theirs in by_app[one.n]:
                if payapp.same_contract(one, theirs):
                    join(bill, other)
            by_app[one.n].append((bill, one))
    # What is left of a bill, asked for with no number (``_mark_rests_with_no_number``).
    for bill in bills:
        for other in bills if bill["rest_on"] else ():
            if other["id"] == bill["rest_on"] and not other["invoice"]:
                join(bill, other)
    # One sent in another's place under a new number is that bill too: what was written about the old one is about it.
    for bill in bills:
        if not (bill["_corrects"] and bill["_from"]):
            continue
        mine = invoice_key(bill["invoice"]) or ""
        old = bill["_replaces"] | {number for number in by_number if _made_from(mine, number)}
        for number in old:
            for other in by_number.get(number, ()):
                if (other["_from"] == bill["_from"] and other["received_at"] < bill["received_at"] and not invoices.other_customer(bill["_for"], other["_for"])
                        and other["id"] not in store.different_bills(bill["id"])):
                    join(bill, other)


def _mark_pay_apps(bills: list[dict[str, Any]], every: list[payapp.PayApp], *, done: set[str]) -> None:
    """The same pay app again (its number and contract) is counted once: with the same amount, the first received is the
    bill; with another, only the newest, which replaces it. One whose figures don't match says which."""
    apps = {(one.email_id, one.key): one for one in every}
    mine = [(bill, one) for bill in bills if bill["pay_app"] and (one := apps.get((bill["id"], bill["key"])))]
    kept: list[tuple[dict[str, Any], payapp.PayApp]] = []
    for bill, one in sorted(mine, key=lambda pair: (pair[0]["group"] == "old", pair[1].received_at)):
        if (newer := payapp.replaced_by(one, every)) is not None:
            came = f" of {date.fromisoformat(newer.day):%b} {date.fromisoformat(newer.day).day}" if newer.day else ""
            bill["counted"], bill["note"] = False, f"Replaced by the {payapp.label(newer.app)}{came}: not added up"
            bill["replaced_by"] = newer.email_id, newer.key
            continue
        failed = next((check for check in payapp.checks(one, every) if check["level"] == "wrong"), None)
        bill["check"] = ". ".join(part for part in (failed["short"][:1].upper() + failed["short"][1:] if failed else "", bill["check"]) if part)
        if not bill["counted"]:
            continue
        same = [(first, other) for first, other in kept if one.n and other.n == one.n]
        copy = next((first for first, other in same if other.lines.get("due") == one.lines.get("due") and (payapp.same_contract(one, other) or other.key == one.key)), None)
        if copy is not None:
            bill["counted"], bill["note"], bill["_copy_of"] = False, ONE_COUNTED, (copy["id"], copy["key"])
            continue
        if any(other.n == one.n and other.email_id in done and other.email_id != one.email_id and one.n and payapp.same_contract(one, other) for other in every):
            bill["note"] = ". ".join(part for part in (bill["note"], f"You marked {payapp.label(one.app)} done already: check it isn't paid") if part)
        kept.append((bill, one))


def _leave_out_statements(bills: list[dict[str, Any]]) -> None:
    """A statement of account in words only, from a sending place whose invoices (with numbers) are on the list, says
    what they add up to: adding it up too would count them twice. Where it is their only paper, it stays in the total."""
    invoiced = {bill["_from"] for bill in bills if bill["invoice"] and bill["counted"] and bill["_from"]}
    for bill in bills:
        if bill["_statement"] and bill["counted"] and bill["_from"] in invoiced:
            bill["counted"], bill["discount"] = False, None
            bill["note"] = ". ".join(part for part in (IS_STATEMENT, bill["note"]) if part)


def _keep_earlier_day(store: Store, bills: list[dict[str, Any]], done: list[dict[str, Any]], every: list[payapp.PayApp], today: date) -> None:
    """A revised pay app or corrected invoice that gives no due date keeps the date of the one it replaces, and says
    where the date is from. The last one sent that has a date of its own gives it, marked done or not.

    This is the one place that says so: what is shown elsewhere goes by the bill's task, which is given this day
    (``on_hold.refresh``)."""
    apps = {(one.email_id, one.key): one for one in every}
    dated = [(bill, bill["due"]) for bill in [*bills, *done] if bill["due"]]  # their own, not one taken from another here
    for bill in bills:
        if bill["due"] or not bill["counted"]:
            continue
        apart = store.different_bills(bill["id"])
        mine = apps.get((bill["id"], bill["key"])) if bill["pay_app"] else None
        number = invoice_key(bill["invoice"])

        def replaces(old: dict[str, Any]) -> bool:
            if old["id"] in apart or old["received_at"] >= bill["received_at"]:
                return False
            if mine is not None:
                theirs = apps.get((old["id"], old["key"]))
                return bool(theirs and mine.n and theirs.n == mine.n and payapp.same_contract(mine, theirs))
            if not bill["_corrects"] or old["pay_app"] or not number:
                return False
            if invoice_key(old["invoice"]) == number:
                return _takes_the_place(bill, old, apart)
            return _made_from(number, invoice_key(old["invoice"]) or "") and _replaces(bill, old, apart)

        earlier = [pair for pair in dated if replaces(pair[0])]
        if not earlier:
            continue
        old, due = max(earlier, key=lambda pair: pair[0]["received_at"])
        day, received, came = date.fromisoformat(due), date.fromisoformat(bill["received_on"]), date.fromisoformat(old["received_on"])
        which, how = (old["pay_app"].replace("Pay app", "pay app"), "replaces") if mine is not None else ("the invoice", "corrects")
        bill["due"], bill["due_label"], bill["due_in"] = due, day_label(day, today), _due_in(day, today)
        bill["carried"] = True
        bill["due_note"] = f"The date on {which} of {came:%b} {came.day}, which this one {how}. This one gives none"
        # An old date puts nothing that has just come out of the total.
        bill["group"] = "overdue" if day < today and (today - received).days <= OLD_DAYS else _group(day, received, today)


def is_owed(bill: dict[str, Any]) -> bool:
    """Whether a bill is in the page's total: not another copy, not one that says nothing is due, not one on hold, and
    not one due (or received) so long ago that it is most likely paid."""
    return bill["counted"] and bill["group"] not in APART


def paying(store: Store, settings: Settings, email: EmailRecord, today: date) -> list[dict[str, Any]]:
    """The bills an email brings, each with what was written about paying it, as Bills to pay has them: also the ones
    marked done, whose OK may be looked up later. None for mail held as possible payment fraud."""
    if fraud.attachments_locked(email) or not store.bringing_invoices([email.id]):
        return []
    found = None if store.is_done(email.id) else _kept(store, settings, today)
    if found is not None and email.id in found["from"]:
        found["extra"] = found["apart"]
    else:  # done: its bills are on no list
        found = _kept(store, settings, today, also=email)
    rows = [bill for group in found["groups"] for bill in group["bills"]] + found["extra"]
    if store.is_done(email.id):
        rows = [{**bill, "discount": None} for bill in rows]
    order = {one.key: n for n, one in enumerate(of_email(store, settings, email, today))}
    return sorted(({**bill, "ask": pay_word.ask_draft(bill)} for bill in rows if bill["id"] == email.id), key=lambda bill: order.get(bill["key"], 99))


def _only_about_one(store: Store, email_ids: list[str]) -> set[str]:
    """Which of these emails write about an invoice that has its own email ("when will ACM-1001 be paid?"), as ``board``
    leaves them out, or only ask when it is paid: marked done, they say nothing about the bill."""
    from controller_inbox.pipeline import entered_elsewhere, only_asks_when_paid

    heads = {head.id: head for head in store.email_heads(email_ids) if not head.invoice_file}
    about = set()
    for email in store.get_emails(list(heads)).values() if heads else ():
        try:
            if only_asks_when_paid(email) or entered_elsewhere(store, email, head=heads[email.id]):
                about.add(email.id)
        except Exception as exc:
            trouble.in_one_email(email.id, exc)
    return about


def totals(bills: list[dict[str, Any]]) -> list[str]:
    """What the counted bills add up to, a sum for each currency: "$4,210.00", "€980.00"; none when none has an amount."""
    sums: dict[str, Decimal] = defaultdict(Decimal)
    for bill in bills:
        if bill["counted"] and bill["amount"] is not None:
            sums[bill["currency"]] += Decimal(str(bill["amount"]))
    return [fmt_money(sums[currency], symbol=symbol_for(currency)) for currency in sorted(sums)]


def by_vendor(bills: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """The bills of each vendor, together: those from one place (vendors.py), never those that only bear one name, which
    anyone can type. A bill whose vendor couldn't be told is with no other."""
    found: dict[Any, list[dict[str, Any]]] = {}
    for bill in bills:
        found.setdefault(bill["vendor_key"] or (bill["id"], bill["key"]), []).append(bill)
    return list(found.values())


def vendor_named(theirs: list[dict[str, Any]]) -> str:
    """The name on most of one vendor's bills, the newest's among equals; "" when none could be read."""
    names = [bill["vendor"] for bill in sorted(theirs, key=lambda bill: bill["received_at"] or "", reverse=True) if not bill["vendor"].startswith("Vendor not read")]
    return max(names, key=names.count) if names else ""


def _by_name(every: list[list[dict[str, Any]]]) -> dict[str, set[str]]:
    """The vendors that go by each name."""
    found: dict[str, set[str]] = defaultdict(set)
    for theirs in every:
        found[vendors.plain(vendor_named(theirs))].add(theirs[0]["vendor_key"])
    return found


def vendor_said(theirs: list[dict[str, Any]], every: list[list[dict[str, Any]]], names: dict[str, set[str]] | None = None) -> str:
    """The name of one of the vendors in ``every``, with where its mail is from when another there has the same.
    ``names``: ``_by_name(every)``, for whoever asks it of all of them."""
    name, key = vendor_named(theirs), theirs[0]["vendor_key"]
    if not name or not key:
        return name or theirs[0]["vendor"]
    twins = (_by_name(every) if names is None else names).get(vendors.plain(name), set()) - {key}
    return f"{name} ({vendors.where(key)})" if twins else name


def owed_to(found: dict[str, Any]) -> list[dict[str, Any]]:
    """What is owed to each vendor, of the bills in the page's total (``found``: ``board``): the biggest sum first, those
    in the currency most of the bills are in before the others. ``id``: the bill due first, for a vendor with no page."""
    rows = [bill for group in found["groups"] for bill in group["bills"] if is_owed(bill)]
    often = Counter(bill["currency"] for bill in rows if bill["amount"] is not None)
    every = by_vendor(rows)
    said, names = [], _by_name(every)
    for theirs in every:
        read = [bill for bill in theirs if bill["amount"] is not None]
        most = min((bill["currency"] for bill in read), key=lambda one: (-often[one], one), default="")
        dated = sorted((bill for bill in theirs if bill["due"]), key=lambda bill: bill["due"])
        said.append({
            "name": vendor_said(theirs, every, names), "key": theirs[0]["vendor_key"], "id": (dated or theirs)[0]["id"],
            "count": len(theirs), "totals": totals(theirs), "unread": len(theirs) - len(read),
            "due_label": dated[0]["due_label"] if dated else "", "late": any(bill["group"] == "overdue" for bill in theirs),
            "check": any(bill["caution"] or bill["warned"] for bill in theirs),
            "_rank": (not read, -often[most], most, -sum(bill["amount"] for bill in read if bill["currency"] == most)),
        })
    said.sort(key=lambda one: one["_rank"])
    return [{name: value for name, value in one.items() if name != "_rank"} for one in said]


def _said_cells(bill: dict[str, Any]) -> list[str]:
    """What was written about paying a bill, for the spreadsheet: who said OK, when and how, what holds it, and a credit."""
    ok, hold, credit = bill["ok"], bill["hold"], bill["credit"]
    how = "" if not ok else "email" if ok["by"] == "mail" else ": ".join(part for part in ("noted by you", ok["how"]) if part)
    held = "" if not hold else ": ".join(part for part in (f"{hold['who'] if hold['by'] == 'mail' else 'you'}, {hold['day']}", hold["words"]) if part)
    return [fraud._cell(value) for value in (ok["who"] if ok else "", ok["day"] if ok else "", how, held, credit["line"] if credit else "")]


def as_csv(found: dict[str, Any]) -> str:
    """The page as a spreadsheet: one row a bill, the held ones last."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["due", "when", "vendor", "vendor_email", "invoice", "po", "amount", "currency", "in_total", "cost_codes", "cost_code_status", "ok_from", "ok_on", "ok_how", "hold", "credit", "note", "subject", "received", "email_id", "pay_app", "retainage_held", "discount", "discount_until", "discount_as_the_bill_says", "billed_to", "payment_run"])
    held = [{**bill, "counted": False, "note": fraud.MARKED_NOTE if bill.get("said_fraud") else fraud.HELD_NOTE} for bill in found["held"]]
    for label, bills in [*((group["label"], group["bills"]) for group in found["groups"]), ("Held", held)]:
        for bill in bills:
            cell = fraud._cell
            writer.writerow([
                bill["due"], label, cell(bill["vendor"]), cell(bill["vendor_email"]), cell(bill["invoice"]), cell(bill["po"]),
                "" if bill["amount"] is None else in_figures(bill["amount"], bill["currency"]), bill["currency"] or "USD", "yes" if is_owed(bill) else "no",
                "; ".join(bill["codes"]), bill["codes_status"], *_said_cells(bill), cell("; ".join(part for part in (bill.get("unchecked", ""), bill["who"], bill["due_note"], bill["note"], bill["check"], WARNED if bill["warned"] else "", fraud.CHECK_FIRST if bill["caution"] else "") if part)), cell(bill["subject"]),
                bill["received_on"] if bill["received_at"] else "", bill["id"], bill["pay_app"], bill["retainage_label"],
                *((cell(bill["discount"]["line"]), bill["discount"]["day"], cell(bill["discount"]["quote"])) if bill["discount"] else ("", "", "")),
                cell(bill["billed_to"]), bill.get("in_run") or "",
            ])
    return buf.getvalue()
