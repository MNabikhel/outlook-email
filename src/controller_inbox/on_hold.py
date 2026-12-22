"""That a bill is on hold, said where its task and its line are: Today, Tasks, the digest and the statement check.

What stands is Bills to pay's to say (pay_word.py). Here it is worked out once and kept until something it depends on
changes. The task to enter a bill on hold stays, and says On hold. The task a colleague's "please hold" got is closed
once that hold is over, or its bill is done, and is open again when the hold is back (Undo)."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from typing import Any

from controller_inbox import bills, links, pay_word
from controller_inbox.config import Settings
from controller_inbox.models import ActionItem, ActionStatus
from controller_inbox.store import Store

STATE_KEY = "bills_on_hold"
SOURCE = "pay_hold"
VERSION = 2  # what is kept is worked out again after an update that changes what it holds
log = logging.getLogger(__name__)


def refresh(store: Store, settings: Settings, today: date | None = None) -> None:
    """Work out again what is on hold, when anything that can change it did."""
    from controller_inbox.services import board_day

    try:
        today = today or board_day(store, settings)
        marker = hashlib.sha256(repr([VERSION, today, settings.mailbox, store.holds_marker()]).encode()).hexdigest()
        was = _kept(store)
        if was.get("marker") == marker:
            return
        found = bills.board(store, settings, today)
        listed = [bill for group in found["groups"] for bill in group["bills"]]
        held = [bill for bill in listed if bill["hold"]]
        replaced = _entering(store, settings, [bill for bill in listed if bill["replaced"]], today, lambda bill: bill["replaced"])
        closed = _settle(store, settings, found, set(was.get("closed", [])), today)
        now = {"marker": marker, "tasks": _entering(store, settings, held, today, lambda bill: bill["hold"]["line"]), "replaced": replaced, "bills": {_name(bill["id"], bill["invoice"]): bill["hold"]["line"] for bill in held if bill["invoice"]}, "closed": sorted(closed)}
        store.set_state(STATE_KEY, json.dumps(now))
    except Exception:  # the page or digest is shown either way, and Bills to pay says what is on hold
        log.warning("Couldn't work out which bills are on hold", exc_info=True)


def titled(store: Store, tasks: list[ActionItem]) -> list[ActionItem]:
    """The tasks as they are shown: one to enter a bill on hold says so, and who stopped it; one to enter an invoice that
    a corrected one replaced says not to."""
    kept = _kept(store) if tasks else {}
    held, replaced = kept.get("tasks", {}), kept.get("replaced", {})
    tasks = [
        replace(task, title=f"Don't enter {task.title.removeprefix('Code and enter ')}: {replaced[task.id]}")
        if task.id in replaced and task.status != ActionStatus.DONE else task for task in tasks
    ]
    return [
        replace(task, title=f"On hold: {task.title}", detail=" ".join(part for part in (held[task.id], task.detail) if part))
        if task.id in held and task.status != ActionStatus.DONE else task for task in tasks
    ]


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


def _entering(store: Store, settings: Settings, listed: list[dict[str, Any]], today: date, says: Callable[[dict[str, Any]], str]) -> dict[str, str]:
    """The tasks to enter these bills, each with what is said of its bill (who stopped it, what replaced it)."""
    from controller_inbox.services import _tasks_to_enter

    by_email: dict[str, dict[str, str]] = {}
    for bill in listed:
        by_email.setdefault(bill["id"], {})[bill["key"]] = says(bill)
    tasks = {}
    for email in store.get_emails(list(by_email)).values():
        invoices = bills.of_email(store, settings, email, today)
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
    held_here, held_off = _by_note(listed), _by_note([*found["off"], *gone])
    for task in tasks:
        here = held_here.get(task.email_id, [])
        # Done after the task was there: one marked done before anybody could read it says nothing about the hold.
        since = max(pay_word._stamp(task.created_at), pay_word._stamp(received.get(task.email_id, "")))
        dealt = [bill for bill in held_off.get(task.email_id, []) if bill["mark"] == "done" and pay_word._stamp(bill["marked_at"]) > since]
        over = task.email_id not in asked and bool(here or dealt) and not any(bill["hold"] for bill in here)
        if over:
            now_closed.add(task.id)
        if over and task.status == ActionStatus.OPEN:
            store.set_action_status(task.id, "done")
        elif not over and task.status == ActionStatus.DONE:
            store.set_action_status(task.id, "open")
    return now_closed


def _by_note(bills: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """These bills by each email that asked to hold them."""
    found: dict[str, list[dict[str, Any]]] = {}
    for bill in bills:
        for note in dict.fromkeys(one["email_id"] for one in bill["said"] if one["kind"] == "hold"):
            found.setdefault(note, []).append(bill)
    return found


def _done_bills(store: Store, settings: Settings, notes: set[str], today: date) -> list[dict[str, Any]]:
    """The bills of emails marked done that these notes may be about, with what was written of them."""
    asking = store.get_emails(list(notes)).values()
    numbers = {links.number_key(number) for email in asking for number in email.extracted.invoice_numbers} - {""}
    talks = {email.conversation_id for email in asking if email.conversation_id}
    found = {email_id for number, _from, _file, email_id in store.done_invoices() if links.number_key(number) in numbers}
    found |= store.done_in(talks)
    rows = bills._marked_done(store, settings, sorted(found), today)
    pay_word.attach(store, settings, rows, today)
    times = store.done_times([bill["id"] for bill in rows])
    return [{**bill, "marked_at": times.get(bill["id"]) or bill["marked_at"]} for bill in rows]
