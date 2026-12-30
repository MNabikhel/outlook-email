"""That a bill is on hold, said where its task and its line are: Today, Tasks, the digest and the statement check.

What stands is Bills to pay's to say (pay_word.py). Here it is worked out once and kept until something it depends on
changes. The task to enter a bill on hold stays, and says On hold; one to enter what Bills to pay counts as another
copy of a bill says that, so it isn't entered twice. One whose sender wrote later
that it is cancelled, or that the money came, says to check first. The digest's "Invoices to enter" marks a bill that is on hold, replaced or
cancelled. The task to enter a revised pay app or corrected invoice that gives
no due date is given the day Bills to pay has for it, so every page and list shows that day. The task a colleague's "please hold" got is closed
once that hold is over, or its bill is done, and is open again when the hold is back (Undo).

Of a part-paid invoice and the copy that asks for what is left, the second one's task says it is the one to pay, and the
task to review them as a possible duplicate is closed: which is which is known."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from typing import Any

from controller_inbox import bills, fraud, links, pay_word
from controller_inbox.clock import day_words
from controller_inbox.config import Settings
from controller_inbox.models import ASKED_FOR_BY, ActionItem, ActionStatus
from controller_inbox.store import Store

STATE_KEY = "bills_on_hold"
SOURCE = "pay_hold"
VERSION = 7  # what is kept is worked out again after an update that changes what it holds
log = logging.getLogger(__name__)


def refresh(store: Store, settings: Settings, today: date | None = None) -> None:
    """Work out again what is on hold, when anything that can change it did."""
    from controller_inbox.services import board_day

    settings = settings.model_copy()  # what is kept for the next page is all in one time zone (``bills._kept``)
    try:
        today = today or board_day(store, settings)
        marker = hashlib.sha256(repr([VERSION, today, settings.mailbox, store.holds_marker()]).encode()).hexdigest()
        was = _kept(store)
        if was.get("marker") == marker:
            # Mail read again writes its tasks afresh, with no day.
            days = was.get("days", {})
            if days and _write_days(store, days):
                store.set_state(STATE_KEY, json.dumps(was))
            return
        found = bills.board(store, settings, today)
        listed = [bill for group in found["groups"] for bill in group["bills"]]
        held = [bill for bill in listed if bill["hold"]]
        replaced = _entering(store, settings, [bill for bill in listed if bill["replaced"]], today, lambda bill: bill["replaced"])
        copied = (bills.ONE_COUNTED, bills.COPY_OF_DONE)  # not the first one, which only says its copy gives an earlier day
        copies = _entering(store, settings, [bill for bill in listed if bill["note"].startswith(copied)], today, lambda bill: bill["note"])
        statements = _entering(store, settings, [bill for bill in listed if bill["note"].startswith(bills.IS_STATEMENT)], today, lambda bill: bill["note"])
        billed = _entering(store, settings, [bill for bill in listed if bill["billed_to"]], today, lambda bill: bill["billed_to"])
        cancels = [bill for bill in listed if bill["cancelled"]]
        doubted = {email.id for email in store.get_emails([bill["id"] for bill in cancels]).values() if fraud.doubted(email)}
        cancelled = _entering(store, settings, [bill for bill in cancels if bill["id"] not in doubted], today, lambda bill: bill["cancelled"])
        paid_word = _entering(store, settings, [bill for bill in listed if bill["paid_word"]], today, lambda bill: bill["paid_word"])
        closed = _settle(store, settings, found, set(was.get("closed", [])), today)
        days = _carried_days(store, settings, listed, was.get("days", {}), today)
        rest, matched = _part_paid(store, listed)
        to_pay = _entering(store, settings, rest, today, lambda bill: True)
        matched = sorted(_settle_copies(store, matched, set(was.get("matched", []))))
        now = {"marker": marker, "tasks": _entering(store, settings, held, today, lambda bill: bill["hold"]["line"]), "replaced": replaced, "copies": copies, "statements": statements, "cancelled": cancelled, "marks": _marks(listed, doubted), "bills": {_name(bill["id"], bill["invoice"]): bill["hold"]["line"] for bill in held if bill["invoice"]}, "closed": sorted(closed), "days": days, "billed": billed, "to_pay": to_pay, "matched": matched, "paid_word": paid_word}
        store.set_state(STATE_KEY, json.dumps(now))
    except Exception:  # the page or digest is shown either way, and Bills to pay says what is on hold
        log.warning("Couldn't work out which bills are on hold", exc_info=True)


def _part_paid(store: Store, listed: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], set[str]]:
    """The listed bills that ask for what is left of a part-paid one, and the tasks to review the two as a possible
    duplicate. One with anything else to check is left out, and so is a task for an email that any other may be a copy of."""
    from controller_inbox.pipeline import repeats

    pairs: dict[str, set[str]] = {}
    for bill in listed:
        if bill["rest_on"]:
            pairs.setdefault(bill["rest_on"], {bill["rest_on"]}).add(bill["id"])
    rest = []
    for email_id in list(pairs):
        theirs = [bill for bill in listed if bill["id"] == email_id]  # none when it is marked done
        if all(bill["counted"] and not (bill["note"] or bill["hold"] or bill["cancelled"]) for bill in theirs):
            rest += theirs
        else:
            del pairs[email_id]
    tasks = store.tasks_of("duplicate_rule") if pairs else []
    matched = set()
    for emails in pairs.values():
        flagged = store.get_emails([task.email_id for task in tasks if task.email_id in emails])
        known = {email_id for email_id, email in flagged.items() if set(repeats(store, email)) <= emails}
        matched |= {task.id for task in tasks if task.email_id in known}
    return rest, matched


def _settle_copies(store: Store, matched: set[str], was: set[str]) -> set[str]:
    """Close the tasks to review a possible duplicate that are answered, and open one closed here that no longer is."""
    closed = set()
    for task_id, task in store.tasks_by_id(sorted(matched | was)).items():
        if task_id in matched and (task.status == ActionStatus.OPEN or task_id in was):
            store.set_action_status(task_id, "done")
            closed.add(task_id)
        elif task_id not in matched and task.status == ActionStatus.DONE and not store.is_done(task.email_id):
            store.set_action_status(task_id, "open")
    return closed


def _marks(listed: list[dict[str, Any]], doubted: set[str]) -> dict[str, list[str]]:
    """By email, what stands in the way of entering each of its invoices, in words for the digest's list."""
    marks: dict[str, list[str]] = {}
    for bill in listed:
        said = []
        if bill["replaced"]:
            said.append(f"{bill['replaced'][:1].upper()}{bill['replaced'][1:]}: don't enter it")
        if bill["cancelled"] and bill["id"] not in doubted:
            said.append(f"{bill['cancelled']}: check before entering")
        if bill["paid_word"]:
            said.append(f"{bill['paid_word']}: check before entering")
        if bill["hold"]:
            said.append(bill["hold"]["line"])
        for line in said:
            line = f"{bill['invoice']}: {line}" if bill["invoice"] else line
            if line not in marks.setdefault(bill["id"], []):
                marks[bill["id"]].append(line)
    return marks


def marks(store: Store) -> dict[str, str]:
    """By email, what the digest says beside it under "Invoices to enter"."""
    return {email_id: " ".join(line if line.endswith(".") else f"{line}." for line in lines) for email_id, lines in _kept(store).get("marks", {}).items()}


def _carried_days(store: Store, settings: Settings, listed: list[dict[str, Any]], was: dict[str, Any], today: date) -> dict[str, Any]:
    """Give the tasks of the bills whose day is an earlier one's (``bills._keep_earlier_day``) that day, and take it
    back from those where it no longer holds. A task that is done keeps what it has."""
    carried = [bill for bill in listed if bill["carried"]]
    says = _entering(store, settings, carried, today, lambda bill: [bill["due"], bill["due_note"]])
    days = {task_id: {**was.get(task_id, {}), "day": day, "note": note} for task_id, (day, note) in says.items()}
    over = [task_id for task_id in was if task_id not in days]
    for task_id, task in store.tasks_by_id(over).items():
        old = was[task_id]
        if task.status == ActionStatus.DONE:
            days[task_id] = old
        elif old.get("written") == [task.due_date, task.detail]:
            store.set_task_day(task_id, *old["was"])
    _write_days(store, days)
    return days


def _write_days(store: Store, days: dict[str, Any]) -> bool:
    """Write these days on their tasks, where they aren't there; whether any was written. One that its sender asks for
    sooner stays for the day they ask, and says its own day, as with a day printed on the invoice."""
    wrote = False
    for task_id, task in store.tasks_by_id(list(days)).items():
        one = days[task_id]
        current = [task.due_date, task.detail]
        # What it had before a day was put on it here.
        due, detail = one["was"] if current == one.get("written") else current
        if task.status == ActionStatus.DONE or one["note"] in detail:
            continue
        written = f"{detail.rstrip()} {one['note']}.".strip()
        if due and due < one["day"]:
            written = f"{written} Due {day_words(one['day'])}.{ASKED_FOR_BY}{day_words(due)}."
        new = [min(due or one["day"], one["day"]), written]
        one["was"], one["written"] = [due, detail], new
        if new == current:
            continue
        store.set_task_day(task_id, *new)
        wrote = True
    return wrote


def copy_title(title: str) -> str:
    return f"Another copy: {title}"


def titled(store: Store, tasks: list[ActionItem]) -> list[ActionItem]:
    """The tasks as they are shown: one to enter a bill on hold says so, and who stopped it; one to enter an invoice that
    a corrected one replaced says not to; one for an invoice its sender cancelled says to check first."""
    kept = _kept(store) if tasks else {}
    held, replaced, copies = kept.get("tasks", {}), kept.get("replaced", {}), kept.get("copies", {})
    billed = kept.get("billed", {})  # whose bill it is, where two customers are billed: the numbers can be the same
    tasks = [replace(task, title=f"{task.title} for {billed[task.id]}") if task.id in billed else task for task in tasks]
    tasks = [
        replace(task, title=copy_title(task.title))  # which one it copies stands under it, with a link (bills.copies)
        if task.id in copies and task.status != ActionStatus.DONE else task for task in tasks
    ]
    statements = kept.get("statements", {})
    tasks = [
        replace(task, title=f"Check statement: {task.title.removeprefix('Code and enter').lstrip(' :')}", detail=statements[task.id])
        if task.id in statements and task.status != ActionStatus.DONE else task for task in tasks
    ]
    tasks = [
        replace(task, title=f"Don't enter {task.title.removeprefix('Code and enter ').removeprefix('Check ')}: {replaced[task.id]}")
        if task.id in replaced and task.status != ActionStatus.DONE else task for task in tasks
    ]
    to_pay = kept.get("to_pay", {})
    tasks = [
        replace(task, title=f"{task.title}: this is the one to pay")  # the part-paid one says not to enter it
        if task.id in to_pay and task.status != ActionStatus.DONE else task for task in tasks
    ]
    cancelled = kept.get("cancelled", {})
    tasks = [
        replace(task, title=f"Cancelled, check first: {task.title}", detail=" ".join(part for part in (f"{cancelled[task.id]}.", task.detail) if part))
        if task.id in cancelled and task.status != ActionStatus.DONE else task for task in tasks
    ]
    paid_word = kept.get("paid_word", {})
    tasks = [
        replace(task, title=f"May be paid, check first: {task.title}", detail=" ".join(part for part in (f"{paid_word[task.id]}.", task.detail) if part))
        if task.id in paid_word and task.status != ActionStatus.DONE else task for task in tasks
    ]
    return [
        replace(task, title=f"On hold: {task.title}", detail=" ".join(part for part in (held[task.id], task.detail) if part))
        if task.id in held and task.status != ActionStatus.DONE else task for task in tasks
    ]


def copy_tasks(store: Store) -> set[str]:
    """The tasks to enter a bill that is another copy of one already here."""
    return set(_kept(store).get("copies", {}))


def line_of_task(store: Store) -> dict[str, str]:
    """By the task to enter it, what Bills to pay says of each bill on hold."""
    return _kept(store).get("tasks", {})


def line_of_bill(store: Store, email_id: str, number: str) -> str:
    """What Bills to pay says of the hold on this invoice of an email; "" when it is on none."""
    return _kept(store).get("bills", {}).get(_name(email_id, number), "")


def _kept(store: Store) -> dict[str, Any]:
    try:
        found = json.loads(store.get_state(STATE_KEY) or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def _name(email_id: str, number: str) -> str:
    return f"{links.number_key(number)} {email_id}"


def _entering(store: Store, settings: Settings, listed: list[dict[str, Any]], today: date, says: Callable[[dict[str, Any]], Any]) -> dict[str, Any]:
    """The tasks to enter these bills, each with what is said of its bill (who stopped it, what replaced it)."""
    from controller_inbox.services import _tasks_to_enter

    by_email: dict[str, dict[str, str]] = {}
    for bill in listed:
        by_email.setdefault(bill["id"], {})[bill["key"]] = says(bill)
    tasks = {}
    known = bills.of_the_mail(store, settings, today).setdefault("invoices", {}) if by_email else {}
    known.update({email_id: bills.of_email(store, settings, email, today) for email_id, email in store.get_emails([one for one in by_email if one not in known]).items()})
    for email in store.get_emails(list(by_email), brief=True).values():
        invoices = known.get(email.id, [])
        for invoice in invoices:
            if line := by_email[email.id].get(invoice.key):
                tasks.update(dict.fromkeys(_tasks_to_enter(email, invoice, alone=len(invoices) == 1), line))
    return tasks


def _settle(store: Store, settings: Settings, found: dict[str, Any], closed: set[str], today: date) -> set[str]:
    """Close the tasks of the holds that are over, open those closed here whose hold is back, and say which are closed.
    One stays as it is when CloseDesk can't tell which bill it is about."""
    tasks = [task for task in store.tasks_of(SOURCE) if task.status == ActionStatus.OPEN or task.id in closed]
    if not tasks:
        return set()
    asked = {ask["id"] for ask in found["asks"]}
    listed = [bill for group in found["groups"] for bill in group["bills"]]
    left = {task.email_id for task in tasks} - asked
    gone: list[dict[str, Any]] = []
    if left - {one["email_id"] for bill in [*listed, *found["off"]] for one in bill["said"] if one["kind"] == "hold"}:
        gone = _done_bills(store, settings, left, today)
    received = {email.id: email.received_at or "" for email in store.get_emails(list({task.email_id for task in tasks})).values()}
    now_closed = set()
    for task in tasks:
        def held_by(bill: dict[str, Any], note: str = task.email_id) -> bool:
            return any(one["kind"] == "hold" and one["email_id"] == note for one in bill["said"])

        here = [bill for bill in listed if held_by(bill)]
        # Done after the task was there: one marked done before anybody could read it says nothing about the hold.
        since = max(pay_word._stamp(task.created_at), pay_word._stamp(received.get(task.email_id, "")))
        dealt = [bill for bill in [*found["off"], *gone] if held_by(bill) and bill["mark"] == "done" and pay_word._stamp(bill["marked_at"]) > since]
        over = task.email_id not in asked and bool(here or dealt) and not any(bill["hold"] for bill in here)
        if over:
            now_closed.add(task.id)
        if over and task.status == ActionStatus.OPEN:
            store.set_action_status(task.id, "done")
        elif not over and task.status == ActionStatus.DONE:
            store.set_action_status(task.id, "open")
    return now_closed


def _done_bills(store: Store, settings: Settings, notes: set[str], today: date) -> list[dict[str, Any]]:
    """The bills of emails marked done that these notes may be about, with what was written of them."""
    asking = store.get_emails(list(notes)).values()
    numbers = {links.number_key(number) for email in asking for number in email.extracted.invoice_numbers} - {""}
    talks = {email.conversation_id for email in asking if email.conversation_id}
    shared, near = bills.of_the_mail(store, settings, today), bills.held_near(store)
    named = [row[3] for number, theirs in bills.numbered(store, shared).by_number.items() if links.number_key(number) in numbers for row in theirs]
    found = {email_id for email_id, how in store.done_as(named).items() if how == "done"} | store.done_in(talks)
    rows = bills._marked_done(store, settings, sorted(found), today, near=near, shared=shared)
    pay_word.attach(store, settings, rows, today, near=near, shared=shared)
    times = store.done_times([bill["id"] for bill in rows])
    return [{**bill, "marked_at": times.get(bill["id"]) or bill["marked_at"]} for bill in rows]
