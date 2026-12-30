"""The Month-end page: what to look at before a month is closed, from the mail that was read.

- "Expected but not here": vendors who send a bill once a month and haven't yet (monthly_bills.py), each with its last
  bills. No amount is worked out.
- "Came later": bills that came after the month ended and say they are for it (billing_period.py), with the words they
  say it in. The first that a bill has decides: the time it is for, the day of the work, its own date.
- "Still open": what came in the month and waits. Bills on hold, with no amount or no due date; statements that don't
  agree; approvals asked for; what is left of a request list; questions not answered. What is on hold from before stands apart. A bill that only waits to
  be paid is not listed: the page says how many, and that they are in Bills to pay.

Each row can be ticked and noted, for its month alone. That changes nothing in Bills to pay, the tasks or Outlook. A row
that goes off the page (the bill came, the hold is over) stays below with what it said, once it was ticked or noted. One
whose amount changed since is no longer ticked, and says so.

Mail held as possible payment fraud is only counted: nothing of it is shown, nor of a row whose email is held later."""

from __future__ import annotations

import csv
import hashlib
import io
import logging
import pickle
import re
import threading
from collections.abc import Callable, Collection
from datetime import date, datetime, timedelta, timezone
from typing import Any

from controller_inbox import billing_period, bills, company, fraud, memo, monthly_bills, payapp, statements, trouble
from controller_inbox.actions import received_day
from controller_inbox.clock import day_words
from controller_inbox.config import Settings
from controller_inbox.models import DocumentType
from controller_inbox.money import in_figures
from controller_inbox.monthly_bills import Bill
from controller_inbox.patterns import when_used
from controller_inbox.services import Invalid, board_day
from controller_inbox.store import Store, invoice_key

log = logging.getLogger(__name__)

OPENS_ON_LAST = 20  # through this day of the month the page opens on the month before: closing takes that long
BACK = 6  # months of bills a vendor's usual day is told from
LATER = 45  # days after a month's end in which a bill for it is looked for
MOST_NOTE = 1_000  # characters of a note
MOST_SHOWN = 12  # rows of a group shown before the rest is folded away
KINDS = ("missing", "statement", "late", "open")
_ANSWERS = when_used(r"\s*(?:re|fwd?|aw|wg|rv|tr|sv|antw)\s*:", re.I)
_MONTH = when_used(r"(20\d{2})-(0[1-9]|1[0-2])")
OPEN_GROUPS = (
    ("hold", "On hold"),
    ("no_amount", "No amount read"),
    ("no_due", "No due date"),
    ("statements", "Statements that don't agree"),
    ("approvals", "Approvals asked for"),
    ("lists", "On a request list or close calendar"),
    ("questions", "Questions not answered"),
    ("before", "On hold from before"),
)

_PAGES = memo.LRU(8)
# What a mark that isn't about a bill or a statement (done, on hold, put away) leaves as it was, each under the word the
# mail had then (``Store.bills_word``) and everything else it goes by: who is missing and what came later, and what the
# check of each statement found.
_FROM_MAIL = memo.LRU(4)
_CHECKS = memo.LRU(1_000)
_WORKING = threading.RLock()
_MARKING = threading.Lock()
HELD_NAMES = "A held email names them"
CHECKING = f"{fraud.STILL_CHECKING}: what is missing, late or open here may still change."


def opens_on(today: date) -> date:
    """The month the page opens on: the one before, until this one's ``OPENS_ON_LAST``."""
    first = today.replace(day=1)
    return first if today.day > OPENS_ON_LAST else (first - timedelta(days=1)).replace(day=1)


def month_of(said: str | None, today: date) -> date | None:
    """The month an address names ("2026-11"), never one to come; None when it names none."""
    match = _MONTH.fullmatch((said or "").strip())
    if match is None:
        return None
    return min(date(int(match[1]), int(match[2]), 1), today.replace(day=1))


def _next(month: date) -> date:
    return billing_period.month_last(month) + timedelta(days=1)


def _back(month: date, n: int) -> date:
    for _ in range(n):
        month = (month - timedelta(days=1)).replace(day=1)
    return month


def _short(day: date) -> str:
    return f"{day:%b} {day.day}"


# The page --------------------------------------------------------------------------------------------------------


def board(store: Store, settings: Settings, today: date, month: date | None = None) -> dict[str, Any]:
    """The page of a month, with your ticks and notes. What it goes by is worked out once, and kept until the mail, a mark,
    a setting or the day changes (as ``bills.board``); ticking and noting changes none of it."""
    settings = settings.model_copy()  # a time zone chosen while it is worked out is for the next one (``bills._kept``)
    if month is None:
        month, days = opens_on(today), store.received_days()
        if days and days[-1][0] >= f"{_next(month):%Y-%m-%d}":  # the mail starts after it: nothing of it to show
            month = today.replace(day=1)
    word, mail = store.bills_word()
    key = (str(store.path), word, today, month, settings.model_dump_json())
    kept = _PAGES.get(key) if word else None
    if kept is None:
        with _WORKING:
            kept = _PAGES.get(key) if word else None
            if kept is None:
                kept = pickle.dumps(_worked_out(store, settings, today, month, word, mail), pickle.HIGHEST_PROTOCOL)
                if word:
                    _PAGES.put(key, kept)
    page = pickle.loads(kept)
    _as_they_stand(store, page)
    _with_marks(store, page)
    return page


def _as_they_stand(store: Store, page: dict[str, Any]) -> None:
    """What no change of the mail or of a mark tells, looked up each time the page is asked for: ``stands`` of a bill or an
    email that isn't checked for payment fraud yet, or is in an open payment run, and the same of the bills only counted."""
    runs, only_to_pay = bills.in_runs(store), page.pop("only_to_pay")
    rows = [row for _section, row in rows_of(page) if row["kind"] in ("late", "open")]
    unchecked = bills.said_unchecked(store, {*(row["email_id"] for row in rows), *(email_id for email_id, _bill in only_to_pay)})
    for row in rows:
        in_run = runs.get((row["email_id"], row["bill"]), 0) if row["bill"] else 0
        row["stands"] = ". ".join(part for part in (bills.run_said(in_run), unchecked.get(row["email_id"], "")) if part)
    page["to_pay_in_run"] = sum(1 for one in only_to_pay if one in runs)
    page["to_pay_unchecked"] = sum(1 for email_id, _bill in only_to_pay if email_id in unchecked)
    page["checking"] = CHECKING if fraud.model_waits(store) else ""


def ready(store: Store, settings: Settings, today: date) -> None:
    """Work the page out before it is asked for (after mail came in, as CloseDesk starts). Failing at it is no matter."""
    try:
        if store.received_days():
            board(store, settings, today)
    except Exception:
        log.warning("Couldn't work out the month-end page ahead", exc_info=True)


def _worked_out(store: Store, settings: Settings, today: date, month: date, word: str, mail: str) -> dict[str, Any]:
    """The page without your ticks. ``word`` and ``mail``: ``Store.bills_word`` as the page was asked for, "" when it can't
    be told."""
    ours = company.ours(store, settings)
    goes_by = (str(store.path), mail, today, month, ours, str(settings.tz), settings.model_dump_json(), store.not_bills(), store.different_pairs())
    make = lambda: pickle.dumps(_from_mail(store, settings, today, month, ours), pickle.HIGHEST_PROTOCOL)  # noqa: E731
    page, sent = pickle.loads(kept(store, _FROM_MAIL, goes_by, word, make))
    if not page["empty"]:
        end = billing_period.month_last(month)
        page["open"], page["only_to_pay"], page["to_pay_said"] = _open(store, settings, month, end, today, sent, bills.held_near(store), mail, word)
        page["to_pay"] = len(page["only_to_pay"])
    return page


def kept(store: Store, cache: memo.LRU, key: tuple, word: str, make: Callable[[], Any]) -> Any:
    """What is kept under ``key``, else what ``make`` works out; that is kept only when nothing changed since ``word``
    was read: a mark made meanwhile and taken back would find it under the marks from before."""
    nothing = object()
    found = cache.get(key, nothing) if word else nothing
    if found is nothing:
        found = make()
        if word and store.bills_word()[0] == word:
            cache.put(key, found)
    return found


def _from_mail(store: Store, settings: Settings, today: date, month: date, ours: Collection[str]) -> tuple[dict[str, Any], list[str]]:
    """What of the page only the mail, the settings, and what you said is no bill or another bill say: all but what is
    still open. With the emails that bring a statement and no bill."""
    end = billing_period.month_last(month)
    now = today.replace(day=1)
    days = [date.fromisoformat(said) for said, _first in reversed(store.received_days())]
    page: dict[str, Any] = {
        "month": f"{month:%Y-%m}", "label": f"{month:%B} {month.year}", "name": f"{month:%B}", "over": today > end,
        "before": f"{_back(month, 1):%Y-%m}", "before_label": f"{_back(month, 1):%B}",
        "after": f"{_next(month):%Y-%m}" if month < now else "", "after_label": f"{_next(month):%B}" if month < now else "",
        "empty": not days, "read_to": "", "held": 0, "too_little": "", "stops": "", "not_yet": "", "unread": [],
        "expected": [], "waiting": [], "unsure": [], "statements": [], "late": [],
        "open": [], "only_to_pay": [], "to_pay": 0, "to_pay_said": 0, "off": [], "later": f"{_short(end + timedelta(days=1))}",
    }
    if not days:
        return page, []
    # The days kept are UTC ones. The first and the last are said on the page, so those are the days the mail came here.
    first_came, last_came = (received_day(stamp, settings.tz, fallback=today) for stamp in store.mail_span())
    days = sorted({first_came, *days[1:-1], last_came})
    near = bills.held_near(store)
    first, last = _back(month, BACK), min(today, end + timedelta(days=LATER))
    # A day more at each end: the database has the time in UTC.
    ids = store.invoice_ids_between((first - timedelta(days=1)).isoformat(), (last + timedelta(days=2)).isoformat())
    every = _read_bills(store, settings, ids, today, near, ours)
    others = store.mail_between((first - timedelta(days=1)).isoformat(), (last + timedelta(days=2)).isoformat())
    billing = {one.id for one in every}
    sent = [row["id"] for row in others if row["statement"] and row["id"] not in billing]
    told = [one for email in store.get_emails(sent).values() if (one := monthly_bills.statement_of(store, settings, email, today, near=near, ours=ours))]
    page["held"] = len(store.held_ids()) and sum(1 for _ in store.list_emails(held=True, limit=-1, brief=True))
    page["read_to"] = day_words(days[-1].isoformat(), today) if days[-1].year == today.year else day_words(days[-1].isoformat())
    _expected(store, settings, page, month, today, days, every, told, others, billing, near, ours)
    page["late"] = _late(_not_replaced(store, settings, every, near), month, end)
    return page, sent


def _read_bills(store: Store, settings: Settings, ids: list[str], today: date, near: Any, ours: Collection[str]) -> list[Bill]:
    """The bills of these emails, done or not, each with whether you took it off as no bill."""
    from dataclasses import replace

    from controller_inbox.invoices import WHOLE_EMAIL
    from controller_inbox.pipeline import entered_elsewhere

    emails = store.get_emails(ids)
    marks = store.bill_marks(ids)
    bare = [email.id for email in emails.values() if not any(att.document_type == DocumentType.AP_INVOICE for att in email.attachments)]
    heads = {head.id: head for head in store.email_heads(bare)}

    out = []
    for email in emails.values():
        found = monthly_bills.of_email(store, settings, email, today, near=near, ours=ours)
        try:
            if found and email.id in heads and entered_elsewhere(store, email, head=heads[email.id]):
                continue  # it only writes about an invoice that has its own email
        except Exception as exc:
            trouble.in_one_email(email.id, exc)
        marked = marks.get(email.id, {})
        for one in found:
            mark = marked.get(one.key) or marked.get(WHOLE_EMAIL) or {}
            out.append(replace(one, not_bill=True) if mark.get("mark") == "not_bill" else one)
    return out


# Expected but not here -------------------------------------------------------------------------------------------


def _expected(store: Store, settings: Settings, page: dict[str, Any], month: date, today: date, days: list[date], every: list[Bill], told: list[Bill], others: list[Any], billing: set[str], near: Any, ours: Collection[str]) -> None:
    rows, names, loose, said = [], {}, [], []
    own_marks = {f"@{''.join(fraud._name_and_ending(domain))}" for domain in ours}
    tz = settings.tz  # once: asked of the computer each time, and there is a row for every email
    for row in others:
        who = (row["sender_email"] or "", row["sender_name"] or "")
        if who not in names:
            names[who] = monthly_bills._goes_by(who[1], who[0])
        day, colleague = received_day(row["received_at"], tz, fallback=today), bool(names[who] & own_marks)
        said.append({"id": row["id"], "goes_by": names[who], "day": day, "received_at": row["received_at"] or "", "subject": row["subject"] or "", "body": row["body"] or ""})
        if row["id"] in billing:
            # A bill passed on or dropped in, with another file that couldn't be read: that one may be anyone's.
            if row["unread"] and (colleague or not names[who]):
                loose.append((day, row["received_at"] or "", row["id"]))
            continue
        rows.append({
            "id": row["id"], "goes_by": names[who], "day": day, "received_at": row["received_at"] or "",
            "subject": row["subject"] or "", "unread": row["unread"] or "", "unknown": row["unknown"] or "", "statement": bool(row["statement"]),
            "ours": colleague, "from": row["sender_name"] or row["sender_email"] or "A colleague", "text": f"{row['subject'] or ''}\n{row['body'] or ''}".casefold() if colleague else "",
        })
    _without_passed_on(store, rows, _back(month, 2), near)
    seen = {monthly_bills.mailbox_of(row["sender_email"] or "") for row in others}
    held = [(received_day(row["received_at"], tz, fallback=today), monthly_bills.held_goes_by(row["sender_name"] or "", row["sender_email"] or "", seen)) for row in store.held_mail()]
    known = {name for one in every if one.day < month for name in one.goes_by}
    mail = monthly_bills.Mail(days, rows, held, every, known, loose, said)
    vendors = monthly_bills.by_vendor([*every, *told])
    for vendor in [one for whole in vendors for one in monthly_bills.by_account(whole)]:
        found = monthly_bills.expected(vendor, month, today, mail)
        if found is None:
            found = monthly_bills.expected(vendor, month, today, mail, statement=True)
            if found is None or found.state == "unsure":
                continue  # that a statement may have come is no news
        where = {"missing": "statements" if found.statement else "expected", "waiting": "waiting", "unsure": "unsure"}[found.state]
        page[where].append(_expected_row(found, today))
    _say_held(store, page, vendors)
    for where in ("expected", "waiting", "unsure", "statements"):
        page[where].sort(key=lambda row: (row["due"], row["vendor"].casefold()))
    if not any(monthly_bills.rhythm(monthly_bills._once(one for one in vendor.bills if one.day < month)) for whole in vendors for vendor in monthly_bills.by_account(whole)) and days[0] > _back(month, 3):
        page["too_little"] = f"CloseDesk needs three months of mail before {page['name']} to tell who is missing. The mail here starts {day_words(days[0].isoformat())}."
    elif days[-1] < min(today, billing_period.month_last(month) + timedelta(days=monthly_bills.GRACE)) - timedelta(days=3):
        page["stops"] = f"The mail here ends {_short(days[-1])}. Read new mail to see who is missing after that."
    if page["waiting"] and page["over"]:
        page["not_yet"] = _not_yet(page["waiting"], today, days[-1])
    # A file nobody can place (from the scanner, a colleague, or dropped in) may be any of these bills.
    if page["expected"]:
        since = min(date.fromisoformat(row["due"]) for row in page["expected"]) - timedelta(days=15)
        until = billing_period.month_last(month) + timedelta(days=monthly_bills.STILL_THIS)
        page["unread"] = [
            {"email_id": row["id"], "label": row["unread"], "day": _short(row["day"])} for row in rows
            if row["unread"] and since <= row["day"] <= until and (not row["goes_by"] or row["goes_by"] & own_marks)
        ][:5]


def _not_yet(rows: list[dict[str, Any]], today: date, read_to: date) -> str:
    """The month is over, and bills that haven't come aren't late enough to be called missing: said, so that nobody
    reads that none is missing. When it is only that no mail was read since, that is the reason given."""
    one = len(rows) == 1
    if any(row["late_unread"] for row in rows):
        return (
            f"{len(rows)} monthly bill{'' if one else 's'} {'isn' if one else 'aren'}'t in your mail yet: see Not due yet. "
            f"The mail here ends {_short(read_to)}. Read new mail to see whether {'it' if one else 'they'} came."
        )
    a_week = all((today - date.fromisoformat(row["due"])).days <= monthly_bills.GRACE for row in rows)
    late = "a week late" if a_week else "late enough to be called missing"  # a vendor often late has longer
    not_yet = "isn't" if one else "aren't"
    return f"{len(rows)} monthly bill{'' if one else 's'} {not_yet} in your mail yet and {not_yet} {late}: see Not due yet."


def _without_passed_on(store: Store, rows: list[dict[str, Any]], since: date, near: Any) -> None:
    """A reply or forward that passes on held mail counts for what its sender wrote and for their own files alone: the
    quoted words say nothing of a vendor, a held file's name isn't listed, nor the held subject it answers."""
    if not store.held_ids():
        return
    emails = store.get_emails([row["id"] for row in rows if row["day"] >= since])
    for row in rows:
        email = emails.get(row["id"])
        if email is None:
            continue
        try:
            own = fraud.as_model_reads(store, email, near=near)
        except Exception as exc:
            trouble.in_one_email(email.id, exc)
            row["unread"], row["unknown"], row["text"], row["answers"] = "", "", "", True  # any of it may be held mail's
            continue
        if own is email:
            continue
        files = {att.filename for att in own.attachments}
        row["unread"], row["unknown"] = (name if name in files else "" for name in (row["unread"], row["unknown"]))
        row["answers"] = bool(_ANSWERS.match(row["subject"]))  # its subject is the one of what it answers
        if row["ours"]:
            row["text"] = f"{'' if row['answers'] else row['subject']}\n{own.body_text or ''}".casefold()


def _say_held(store: Store, page: dict[str, Any], vendors: list[Any]) -> None:
    """A held email that names a vendor listed here: only that there is one is said, never a word of it."""
    rows = [row for where in ("expected", "waiting", "unsure", "statements") for row in page[where]]
    if not rows or not (held := store.held_ids()):
        return
    said = [(f"{email.received_at}", f"{email.sender_name}\n{email.subject}\n{(email.body_text or '')[:20_000]}".casefold()) for email in store.get_emails(held).values()]
    for row in rows:
        vendor = next((one for one in vendors if set(row["names"]) & one.names), None)
        if vendor is None:
            continue
        words = monthly_bills.printed_as(vendor.bills)
        since = row["earlier"][-1]["date"]
        row["held_names"] = any(came[:10] >= since and any(name in text for name in words) for came, text in said)


def _expected_row(found: monthly_bills.Expected, today: date) -> dict[str, Any]:
    last = found.based_on[-1]
    what = "statement" if found.statement else "bill"
    return _row(
        "statement" if found.statement else "missing", last.id, last.key, found.vendor,
        due=found.due.isoformat(), usual=f"usually here around {_short(found.due)}", why=found.why, what=what,
        refs=[one.id for one in found.based_on],
        earlier=[{"email_id": one.id, "label": (one.amount_label or "amount not read") if not found.statement else _short(one.day), "day": _short(one.day), "date": one.day.isoformat(), "number": one.number} for one in found.based_on],
        names=sorted(found.names), late_unread=found.unread,
    )


def _row(kind: str, email_id: str, bill: str, vendor: str, **more: Any) -> dict[str, Any]:
    return {
        "kind": kind, "email_id": email_id, "bill": bill, "vendor": vendor, "number": "", "amount": None, "amount_label": "", "currency": "", "day": "", "came": "", "why": "", "usual": "", "due": "",
        "earlier": [], "refs": [], "names": [], "told_by": [], "held_names": False, "stands": "", "ticked": False, "ticked_at": "", "note": "", "changed": "", **more,
    }


# Came later, for the month ---------------------------------------------------------------------------------------


def _not_replaced(store: Store, settings: Settings, every: list[Bill], near: Any) -> list[Bill]:
    """The bills without those a later one took the place of, as Bills to pay tells it: a revised pay application, a
    corrected invoice from the same sender for another amount or with an ending on its number ("55120-A"), or what is
    left of a part-paid one."""
    apps = payapp.known(store, settings, near=near)
    gone = {(one.email_id, one.key) for one in apps if payapp.replaced_by(one, apps)}
    by_number: dict[str, list[Bill]] = {}
    for one in every:
        if key := invoice_key(one.number):
            by_number.setdefault(key, []).append(one)
    for newer in every:
        if not newer.corrects or newer.not_bill or newer.amount is None:
            continue
        for old in by_number.get(invoice_key(newer.number), []):
            if old.received_at < newer.received_at and old.amount not in (None, newer.amount) and old.currency == newer.currency and old.goes_by & newer.goes_by and newer.id not in store.different_bills(old.id):
                gone.add(old.ref)
        for number, olds in by_number.items():
            if not bills._made_from(invoice_key(newer.number) or "", number):
                continue
            gone.update(old.ref for old in olds if old.received_at < newer.received_at and old.amount is not None and old.currency == newer.currency and old.sender and old.sender == newer.sender
                        and newer.id not in store.different_bills(old.id))
    for newer in every:
        if newer.not_bill or not newer.paid:
            continue
        for old in by_number.get(invoice_key(newer.number), []):
            if bills._pays_part(_as_paid(newer), _as_paid(old), store.different_bills(old.id)):
                gone.add(old.ref)
    return [one for one in every if one.ref not in gone]


def _as_paid(one: Bill) -> dict[str, Any]:
    """A bill as ``bills._pays_part`` reads it."""
    return {
        "id": one.id, "received_at": one.received_at, "amount": one.amount, "currency": one.currency,
        "_from": one.sender, "_paid": one.paid, "_part": one.in_parts, "pay_app": "",
    }


def _late(every: list[Bill], month: date, end: date) -> list[dict[str, Any]]:
    """The bills that came after the month and are for it, the surest first."""
    rows = []
    for one in monthly_bills._once(one for one in every if not one.not_bill and not one.asks and one.counts):
        if not end < one.day <= end + timedelta(days=LATER):
            continue
        rank, why = _for_month(one, month, end)
        if why:
            rows.append((rank, one.day, _row(
                "late", one.id, one.key, one.vendor, number=one.number, amount=one.amount, amount_label=one.amount_label, currency=one.currency, day=one.day.isoformat(), came=_short(one.day), why=why, names=sorted(one.goes_by))))
    return [row for _rank, _day, row in sorted(rows, key=lambda one: one[:2])]


def _for_month(one: Bill, month: date, end: date) -> tuple[int, str]:
    if one.period is not None:
        if one.period is billing_period.UNCLEAR:
            return 0, ""
        how = one.period.in_month(month)
        said = f"It says \u201c{one.period.words}\u201d"
        return (0, said) if how == "all" else (1, f"Partly {month:%B}. {said}") if how else (0, "")
    if one.work is not None:
        day, words = one.work
        return 0, f"It says \u201c{words}\u201d" if month <= day <= end else ""
    if one.dated is not None and month <= one.dated <= end:
        return 2, f"Dated {_short(one.dated)}"  # no words on its time were found, which isn't to say that it has none
    return 0, ""


# Still open ------------------------------------------------------------------------------------------------------


def _open(store: Store, settings: Settings, month: date, end: date, today: date, sent: list[str], near: Any, mail: str, word: str) -> tuple[list[dict[str, Any]], list[tuple[str, str]], int]:
    """The groups of what still waits, and which bills of the month only wait to be paid, and of how many of those
    something was written that may mean they are paid, credited, cancelled or replaced. ``mail`` and ``word`` as in
    ``_worked_out``."""
    to_pay: list[tuple[str, str]] = []
    written = 0
    groups: dict[str, list[dict[str, Any]]] = {key: [] for key, _label in OPEN_GROUPS}
    shown: set[str] = set()
    for group in bills.board(store, settings, today)["groups"]:
        for bill in group["bills"]:
            came = date.fromisoformat(bill["received_on"])
            if came > end or not (bill["counted"] or bills.NOT_READ_AGAIN in bill["note"]):  # one of those is still open to check
                continue
            missing = [said for said, lacks in (("No amount read", bill["amount"] is None), ("No due date", not bill["due"])) if lacks]
            if came < month:
                if bill["hold"]:
                    groups["before"].append(_bill_row(bill, bill["hold"]["line"]))
                    shown.add(bill["id"])
                continue
            shown.add(bill["id"])  # its own email's tasks are about it
            if bill["hold"] or missing:
                where = "hold" if bill["hold"] else "no_amount" if bill["amount"] is None else "no_due"
                groups[where].append(_bill_row(bill, ". ".join([*([bill["hold"]["line"]] if bill["hold"] else []), *missing])))
            else:
                to_pay.append((bill["id"], bill["key"]))
                written += bool(bill["credit"] or bill["wrote"] or bill.get("cancelled") or bill.get("paid_word") or bills.REPLACES in bill["note"])
    waiting = [task for task in store.statement_tasks()]
    mine = {task["email_id"] for task in waiting}
    looked_up = statements._Mail(store, settings, kept={})  # every statement looks at the held mail, and a vendor's: once
    # The checks go by Bills to pay as of the board's day: its page is there already when that is this one's day too. On
    # another day (tests ask for one) nothing is kept.
    keeps = word if mine.intersection(sent) and board_day(store, settings) == today else ""
    said_of = check_goes_by(store, settings, today, mail, looked_up) if keeps else ()
    for email_id, received_at in store.received_times([email_id for email_id in sent if email_id in mine]).items():
        came = received_day(received_at, settings.tz, fallback=today)
        if not month <= came <= end:
            continue
        try:
            said, vendor = kept(store, _CHECKS, (email_id, said_of), keeps, lambda: _disagrees(store, settings, email_id, today, looked_up))  # noqa: B023
        except Exception as exc:
            trouble.in_one_email(email_id, exc)
            email = store.get_email(email_id)
            groups["statements"].append(_row("open", email_id, "statement", email.sender_name or email.sender_email, day=came.isoformat(), came=_short(came), why="Couldn't be compared: open it to check"))
            shown.add(email_id)
            continue
        if said:
            who, _, what = said.partition(": ")
            shown.add(email_id)
            groups["statements"].append(_row("open", email_id, "statement", vendor or who, day=came.isoformat(), came=_short(came), why=what[:1].upper() + what[1:]))
    tasks = [task for task in store.asked_between((month - timedelta(days=1)).isoformat(), (end + timedelta(days=2)).isoformat()) if task.email_id not in shown]
    emails = store.get_emails([task.email_id for task in tasks])
    for task in tasks:
        email = emails.get(task.email_id)
        if email is None or (task.email_id in shown and task.source != "list") or fraud.attachments_locked(email):
            continue
        came = received_day(email.received_at, settings.tz, fallback=today)
        if not month <= came <= end:
            continue
        try:
            own = fraud.as_model_reads(store, email, near=near)
        except Exception as exc:
            trouble.in_one_email(email.id, exc)  # what it asks may be a held email's words: only that it is here is said
            groups["questions"].append(_row("open", email.id, "", email.sender_name or email.sender_email or "(unknown sender)", day=came.isoformat(), came=_short(came), why="CloseDesk couldn't go through this email again: open it to check"))
            shown.add(task.email_id)
            continue
        if own is not email and not any(one.id == task.id for one in own.actions):
            continue  # only the held email's words asked for it
        if task.source == "list":  # each line is its own thing to do, with its own day
            groups["lists"].append(
                _row("open", email.id, f"list-{task.id}", email.sender_name or email.sender_email, day=came.isoformat(), came=_short(came), why=f"{task.title}, due {day_words(task.due_date, today)}" if task.due_date else task.title))
            shown.add(task.email_id)
            continue
        # "Review and approve expense report" is an approval asked for; receipts to record are not.
        approval = task.source == "approval" or (task.source == "expense" and "receipts" not in own.flags)
        where = "approvals" if approval or own.category == DocumentType.APPROVAL_REQUEST else "questions" if task.source == "reply" or own.category == DocumentType.REPLY_NEEDED else ""
        if not where:
            continue
        title = next((one.title for one in own.actions if one.id == task.id), task.title)
        shown.add(task.email_id)
        groups[where].append(
            _row("open", email.id, "", email.sender_name or email.sender_email or "(unknown sender)", day=came.isoformat(), came=_short(came), why=title))
    out = []
    for key, label in OPEN_GROUPS:
        rows = sorted(groups[key], key=lambda row: (row["day"], row["vendor"].casefold()))
        if rows:
            out.append({"key": key, "label": f"{label} {month:%B}" if key == "before" else label, "rows": rows, "fold": key == "before" or len(rows) > MOST_SHOWN})
    return out, to_pay, written


def check_goes_by(store: Store, settings: Settings, today: date, mail: str, looked_up: statements._Mail) -> tuple:
    """What the check of a statement goes by, but for the words beside each invoice: those say also what is marked done or
    on hold. ``mail``: the word the mail has (``Store.bills_word``)."""
    replaced, copies = looked_up.superseded
    return (str(store.path), mail, today, company.ours(store, settings), str(settings.tz), settings.model_dump_json(), store.not_bills(), store.all_statement_haves(), frozenset(replaced), frozenset(copies))


def _disagrees(store: Store, settings: Settings, email_id: str, today: date, looked_up: statements._Mail) -> tuple[str, str]:
    """What the check of a statement says when something on it is to look at, and whose it is; two empty ones otherwise.
    Whether an invoice on it is marked done changes only the words beside that invoice, not this."""
    email = looked_up.emails([email_id]).get(email_id)
    found = statements.check(store, settings, email, today, mail=looked_up, bills_too=False) if email is not None else None
    if not found or found["why"] or not (found["missing"] or found["different"] or found["to_look_at"]):
        return "", ""
    return statements.title(found)[0], found["vendor"]


def _bill_row(bill: dict[str, Any], why: str) -> dict[str, Any]:
    came = date.fromisoformat(bill["received_on"])
    return _row("open", bill["id"], bill["key"], bill["vendor"], number=bill["pay_app"] or bill["invoice"], amount=bill["amount"], amount_label=bill["amount_label"], currency=bill["currency"], day=came.isoformat(), came=_short(came), why=why, told_by=[bill["hold"]["email_id"]] if bill["hold"] else [])


# Ticks and notes ---------------------------------------------------------------------------------------------------


def rows_of(page: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Every row of the page, in its order, each with the section it is in."""
    out = [(label, row) for key, label in (
        ("expected", "Expected but not here"), ("statements", "Statement not here"), ("waiting", "Not due yet"), ("unsure", "Couldn't tell"), ("late", f"Came later, for {page['name']}"),
    ) for row in page[key]]
    out += [(f"Still open: {group['label']}", row) for group in page["open"] for row in group["rows"]]
    return out + [("No longer on the list", row) for row in page["off"]]


def place(which: str) -> str:
    """Where a row is on the classic page, for the address a form goes back to."""
    return f"row-{hashlib.sha256(which.encode()).hexdigest()[:12]}"


def item(row: dict[str, Any]) -> str:
    """What a row is ticked and noted by, in a form or a request."""
    return "|".join((row["kind"], row["email_id"], row["bill"]))


def _find(mark: dict[str, Any], rows: dict[tuple[str, str], list[dict[str, Any]]], kind: str) -> dict[str, Any] | None:
    """The row a tick or note is of. A vendor is found by any of its bills the row is based on. A bill read again may go by
    another key: when its email has only the one row, it is that."""
    same = rows.get((kind, mark["email_id"]), [])
    if found := next((row for row in same if row["bill"] == mark["bill"]), None):
        return found
    if len(same) != 1 or (kind == "open" and bool(same[0]["bill"]) != bool(mark["bill"])):
        return None
    row, said = same[0], mark["said"]
    if kind in ("missing", "statement"):
        theirs = _account_shown(said.get("vendor", ""))  # one account's tick never goes to another of the vendor's
        return row if set(row["names"]) & set(said.get("names", [])) and theirs in ("", _account_shown(row["vendor"])) else None
    return row if row["number"] == said.get("number", "") else None


def _account_shown(vendor: str) -> str:
    """The account a row's vendor is said with ("…, account ending 0107"); "" when it names none."""
    return vendor.rpartition(", account ending ")[2] if ", account ending " in vendor else ""


def _with_marks(store: Store, page: dict[str, Any]) -> None:
    rows: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for _section, row in rows_of(page):
        row["item"] = item(row)
        for email_id in dict.fromkeys([row["email_id"], *row["refs"]]):
            rows.setdefault((row["kind"], email_id), []).append(row)
    marks = store.month_marks(page["month"])
    held = set(store.held_ids()) if marks else set()
    if held:
        near = bills.held_near(store)
        held |= {one.id for one in store.get_emails([mark["email_id"] for mark in marks]).values() if fraud.as_model_reads(store, one, near=near) is not one}
        theirs = [((one["received_at"] or "")[:10], monthly_bills._goes_by(one["sender_name"] or "", one["sender_email"] or "")) for one in store.held_mail()]
    for mark in marks:
        said = mark["said"]
        row = _find(mark, rows, mark["kind"])
        if row is not None:
            row["note"] = mark["note"]
            row["item"] = "|".join((mark["kind"], mark["email_id"], mark["bill"]))  # the tick it has is the one to change
            if mark["ticked_at"]:
                was, is_now = said.get("amount_label", ""), row["amount_label"]
                if was != is_now:
                    row["changed"] = "Its amount changed since you ticked it" if mark["email_id"] in held else f"You ticked this at {was or 'no amount'}. It is {is_now or 'no amount'} now"
                else:
                    row["ticked"], row["ticked_at"] = True, mark["ticked_at"][:10]
        elif not held & {mark["email_id"], *said.get("refs", []), *said.get("told_by", [])} and not (
            held and mark["kind"] in ("missing", "statement") and _may_be_held(said, theirs)
        ):
            page["off"].append(_row(**{key: said.get(key, "") for key in ("vendor", "number", "amount_label", "currency", "why", "usual", "due", "came", "day")}, kind=mark["kind"], email_id=mark["email_id"], bill=mark["bill"],
                                    amount=said.get("amount"), earlier=said.get("earlier", []), refs=said.get("refs", []), ticked=bool(mark["ticked_at"]), ticked_at=mark["ticked_at"][:10], note=mark["note"],
                                    item="|".join((mark["kind"], mark["email_id"], mark["bill"]))))
    if page["off"]:
        _say_what_came(page, marks)
    every = [row for _section, row in rows_of(page)]
    page["count"], page["ticked"] = len(every), sum(1 for row in every if row["ticked"])


def _may_be_held(said: dict[str, Any], theirs: list[tuple[str, frozenset[str]]]) -> bool:
    """Whether a vendor's bill may be a held one: held mail of theirs since its last bill, as ``monthly_bills.expected``
    goes by. One from before that says nothing of a row that was on the page."""
    since = said.get("earlier", [{}])[-1].get("date", "") if said.get("earlier") else ""
    until = (date.fromisoformat(said["due"]) + timedelta(days=monthly_bills.STILL_THIS)).isoformat() if said.get("due") else "9999"
    return any(since <= came <= until and monthly_bills._same(names, said.get("names", [])) for came, names in theirs)


def _say_what_came(page: dict[str, Any], marks: list[dict[str, Any]]) -> None:
    """A vendor's bill that came after you ticked it as missing: which one, when it is on the page."""
    late = page["late"]
    for row in page["off"]:
        said = next((mark["said"].get("names", []) for mark in marks if row["kind"] == mark["kind"] == "missing" and mark["email_id"] == row["email_id"]), [])
        came = next((one for one in late if set(one["names"]) & set(said)), None)
        row["changed"] = f"Came {came['came']}: {came['amount_label'] or 'no amount read'}" if came else ""


def mark(store: Store, settings: Settings, today: date, month: str, which: str, *, ticked: bool | None = None, note: str | None = None, amount: str | None = None, was: str | None = None) -> dict[str, Any]:
    """Tick or note a row of a month's page (None leaves that as it is). What the row has now, and how many are ticked.
    ``amount`` is the one the page showed: a row that has another by now isn't ticked unseen.
    ``was`` is the note the writing started from: a note changed since then elsewhere isn't written over unseen."""
    with _MARKING:  # a tick and a note sent at once: each reads what the other saved
        return _mark(store, settings, today, month, which, ticked=ticked, note=note, amount=amount, was=was)


def _as_kept(note: str) -> str:
    return note.replace("\r", "").strip()[:MOST_NOTE]


def _mark(store: Store, settings: Settings, today: date, month: str, which: str, *, ticked: bool | None, note: str | None, amount: str | None, was: str | None) -> dict[str, Any]:
    if _MONTH.fullmatch(month or "") is None:
        raise Invalid(notice="month-gone")
    page = board(store, settings, today, month_of(month, today))
    row = next((row for _section, row in rows_of(page) if row["item"] == which), None)
    if row is None or page["month"] != month:
        raise Invalid(notice="month-gone")
    if ticked and amount is not None and amount != row["amount_label"]:
        raise Invalid(notice="month-changed")
    if note is not None and was is not None and _as_kept(row["note"]) not in (_as_kept(was), _as_kept(note)):
        raise Invalid(notice="month-note-taken")
    note = row["note"] if note is None else _as_kept(note)
    ticked = row["ticked"] if ticked is None else ticked
    at = datetime.now(timezone.utc).astimezone(settings.tz).isoformat(timespec="seconds")  # its day is the one here
    kind, email_id, bill = which.split("|", 2)
    old = next((one for one in store.month_marks(month) if (one["kind"], one["email_id"], one["bill"]) == (kind, email_id, bill)), None)
    off = row in page["off"]
    if old and old["ticked_at"] and ticked and row["ticked"]:
        at = old["ticked_at"]
    said = old["said"] if old and off else {key: row[key] for key in ("vendor", "number", "amount", "amount_label", "currency", "why", "usual", "due", "came", "day", "earlier", "refs", "names", "told_by")}
    if old and old["ticked_at"] and row["changed"] and not ticked and not off:
        at, ticked, said = old["ticked_at"], True, old["said"]  # a note on a changed row: what it was ticked at stays said
    store.set_month_mark(month, kind, email_id, bill, ticked_at=at if ticked else "", note=note, said=said)
    page = board(store, settings, today, month_of(month, today))
    now = next((one for _section, one in rows_of(page) if one["item"] == which), {"ticked": False, "note": "", "changed": ""})
    return {**{key: now[key] for key in ("ticked", "note", "changed")}, "count": page["count"], "done": page["ticked"]}


# How it is shown -----------------------------------------------------------------------------------------------------


def view(page: dict[str, Any]) -> dict[str, Any]:
    """The page as both views show it: its lines, and its sections with their rows and what is folded under them."""
    name = page["name"]
    top = [said for said in (page["checking"], page["stops"]) if said]
    unread = [{"email_id": one["email_id"], "label": one["label"], "day": one["day"]} for one in page["unread"]]
    expected = {
        "key": "expected", "title": "Expected but not here", "rows": _shown(page["expected"]),
        "about": "Each sent a bill about once a month, at least three months running, and none was found this time. It may have come by post or on a website." if page["expected"] else "",
        "empty": page["too_little"] or ("" if page["stops"] else page["not_yet"] or "No monthly vendor is missing."), "unread": unread,
        "folds": [
            _fold("waiting", "Not due yet", "Monthly vendors whose bill isn't late yet, going by the mail read so far.", page["waiting"]),
            _fold("unsure", "Couldn't tell", "Their bill may be here: each says why.", page["unsure"]),
            _fold("statements", "Statements not here", "Vendors who send a statement every month, and no monthly bill.", page["statements"]),
        ],
    }
    late = {
        "key": "late", "title": f"Came later, for {name}", "rows": _shown(page["late"]), "unread": [], "folds": [],
        "about": f"Bills that came after {name} ended and say they are for it or are dated in it, paid or not." if page["late"] else "",
        "empty": f"No later bill is for {name}." if page["over"] else f"Starts {page['later']}, when {name} is over.",
    }
    n = page["to_pay"]
    to_pay = f"{n} bill{'' if n == 1 else 's'} that came in {name} only {'waits' if n == 1 else 'wait'} to be paid, and {'is' if n == 1 else 'are'} not listed here." if n else ""
    if said := page["to_pay_said"]:
        to_pay += f" Mail about {said} of them speaks of paying, a credit, a cancellation or a replacement: check {'it' if said == 1 else 'those'} first."
    if some := page["to_pay_in_run"]:
        to_pay += f" {some} of them {'is' if some == 1 else 'are'} in a payment run that isn't marked paid."
    if some := page["to_pay_unchecked"]:
        to_pay += f" {some} of them {'is' if some == 1 else 'are'} not checked for payment fraud against all your mail: Bills to pay says which."
    still = {
        "key": "open", "title": "Still open", "rows": [], "about": f"What came in {name} and waits." if page["open"] else "", "empty": f"Nothing {'else ' if n else ''}from {name} is still open.", "unread": [], "to_pay": to_pay,
        "folds": [{**_fold(group["key"], group["label"], "", group["rows"]), "open": not group["fold"]} for group in page["open"]],
    }
    off = {
        "key": "off", "title": "No longer on the list", "rows": [], "about": "", "empty": "", "unread": [],
        "folds": [_fold("gone", "What you ticked or noted, and has gone since", "In the words it had then.", page["off"])],
    }
    sections = [expected, late, still, *([off] if page["off"] else [])]
    for section in sections:
        section["folds"] = [fold for fold in section["folds"] if fold["rows"]]
        section["count"] = len(section["rows"]) + (sum(len(fold["rows"]) for fold in section["folds"]) if section["key"] in ("open", "off") else 0)
    keep = ("month", "label", "name", "before", "before_label", "after", "after_label", "empty", "read_to", "held", "count", "ticked")
    return {**{key: page[key] for key in keep}, "notes": top, "sections": sections}


def _fold(key: str, title: str, about: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {"key": key, "title": title, "about": about, "rows": _shown(rows), "open": False}


def _shown(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        one = row["kind"] in ("late", "open")  # the row is of one email, which its name opens
        facts = [row["number"], f"came {row['came']}" if row["came"] else "", row["usual"]]
        name = " ".join(part for part in (row["vendor"], row["number"]) if part)
        out.append({
            "item": row["item"], "place": place(row["item"]), "vendor": row["vendor"], "email_id": row["email_id"] if one else "", "facts": " \u00b7 ".join(part for part in facts if part), "amount": row["amount_label"], "why": row["why"], "stands": row["stands"], "changed": row["changed"],
            "held_names": HELD_NAMES if row["held_names"] else "", "earlier": row["earlier"], "earlier_said": {3: "Last three", 4: "Last four"}.get(len(row["earlier"]), "Last ones") + (" came" if row["kind"] == "statement" else ""),
            "ticked": row["ticked"], "note": row["note"], "said": f"{name}, {row['why'][:1].lower() + row['why'][1:]}" if one and row["why"] else f"{name}, not here" if not one else name,
        })
    return out


# The spreadsheet --------------------------------------------------------------------------------------------------


def as_csv(page: dict[str, Any]) -> str:
    """The page as a spreadsheet, for the month's file: a row each, the amount left empty where nothing came."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["month", "section", "vendor", "invoice", "amount", "currency", "received", "usually_here", "earlier_bills", "why", "ticked", "ticked_on", "note", "email_id"])
    cell = fraud._cell
    for section, row in rows_of(page):
        earlier = "; ".join(f"{one['date']} {one['label']}" if one["label"] != one["day"] else one["date"] for one in row["earlier"])
        writer.writerow([
            page["month"], section, cell(row["vendor"]), cell(row["number"]), "" if row["amount"] is None else in_figures(row["amount"], row["currency"]), (row["currency"] or "USD") if row["amount"] is not None else "",
            row["day"], row["due"], cell(earlier), cell(". ".join(part for part in (row["why"], row["stands"], row["changed"], HELD_NAMES if row["held_names"] else "") if part)), "yes" if row["ticked"] else "no", row["ticked_at"], cell(row["note"]), row["email_id"],
        ])
    return buf.getvalue()
