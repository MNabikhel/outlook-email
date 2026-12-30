"""An email that brings more bills than CloseDesk listed from it before: what you said goes to the one you saw.

An older version listed one bill of an email that names two. You marked it done, and this version finds the second when
it reads the email again: done with its email, it would never have been to pay, and nobody had seen it. So as the email
is saved, the mark, its closed tasks and its place in a payment run go to the bill that was listed then, known by its
number and its sum, and the others are to pay. When it can't be told which one that was, none of them is done, and each
says so. A hold or an OK set on the one bill is left as it is: it goes for all of them (``pay_word._marks``)."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Collection
from datetime import date, datetime, timezone

from controller_inbox import fraud, invoices, updates
from controller_inbox.clock import parse_stamp
from controller_inbox.invoices import WHOLE_EMAIL, Invoice
from controller_inbox.models import DocumentType, EmailRecord
from controller_inbox.patterns import when_used
from controller_inbox.store import Store, _ids, invoice_key

STATE = "bills_found:"  # and the email's id: what to say of which of its bills
ASKS_TO_ENTER = when_used(r"(?i)^(?:please\s+)?(?:code|enter|post|process|record|pay|book)\b")
_NEW = "New here: CloseDesk didn't list this one when you marked its email done"
_SAID = {"done": "marked done", "not_bill": "marked not a bill"}


def settle(store: Store, conn: sqlite3.Connection, before: EmailRecord, email: EmailRecord, done_at: str) -> bool:
    """Whether ``email``, done until now, is not done any more. ``before``: as it was stored. Run inside the write that
    saves the new reading, before its tasks are saved."""
    if fraud.attachments_locked(before) or fraud.attachments_locked(email):
        return False
    rows = _listed(store, email)
    if len(rows) < 2:
        return False
    marks = {row["bill"]: dict(row) for row in conn.execute("SELECT * FROM bill_marks WHERE email_id = ?", (email.id,))}
    bills = {row["id"]: dict(row) for row in conn.execute("SELECT id, bill, title, source FROM action_items WHERE email_id = ?", (email.id,))}
    _no_undo(store, conn, email.id, list(bills))
    keys, numbers = [row.key for row in rows], {row.key: row.number for row in rows}
    seen, unsure = _seen(before, rows)
    updated = parse_stamp(updates.updated_at(store, conn=conn))
    found: dict[str, dict] = {}

    def of(marked: str) -> list[str]:
        """The bills that what went by ``marked`` may be about."""
        return [key for key in keys if marked == WHOLE_EMAIL or key.split("#")[0] == marked]

    def cant_tell(mark: str) -> dict:
        return {"says": f"You {_SAID[mark]} the one bill CloseDesk listed from this email. It brings {len(rows)}, and it can't be told which one that was: check which are still to pay", "unmarked": True}

    def give(marked: Collection[str], listed: set[str], mark: str, tasks: list[str], at: str) -> None:
        """The mark ``marked`` had goes to those ``listed`` then, and its tasks with them; one marked itself keeps that."""
        theirs = [key for key in marked if key in listed]
        others = [key for key in marked if key not in listed and key not in marks]
        again = {task for task in tasks if task in bills and _to_enter(bills[task], [numbers[key] for key in others], any(key in unsure for key in others))}
        conn.executemany("UPDATE action_items SET status = 'open' WHERE id = ?", [(task,) for task in again])
        for key in theirs:
            its = [task for task in tasks if task not in again and (bill if (bill := bills.get(task, {}).get("bill")) in theirs else theirs[0]) == key]
            row = marks.setdefault(key, {"mark": mark, "tasks": "", "at": at})
            row["tasks"] = json.dumps(list(dict.fromkeys([*_ids(row["tasks"]), *its])))
            conn.execute("INSERT OR REPLACE INTO bill_marks (email_id, bill, mark, tasks, at) VALUES (?, ?, ?, ?, ?)", (email.id, key, row["mark"], row["tasks"], row["at"]))
        beside = [key for key in theirs if marks[key]["mark"] == mark]
        named = [numbers[key] for key in beside if numbers[key]]
        named = f"invoice{'s' if len(named) > 1 else ''} {' and '.join(named)}" if named else "another bill"
        for key in others:
            if key in unsure:
                found.setdefault(key, cant_tell(mark))
            elif beside:
                found.setdefault(key, {"says": f"New here: its email also brings {named}, which you {_SAID[mark]}. CloseDesk didn't list this one then", "beside": {one: mark for one in beside}})
            else:
                found.setdefault(key, {"says": _NEW})

    if updated and before.extracted.several < 2:
        # Another bill of its done email was put back before this reading: this one stayed done as the email had been,
        # from before anyone saw it.
        for key in [key for key in keys if key not in seen and key in marks]:
            if marks[key]["mark"] == "done" and (at := parse_stamp(marks[key]["at"])) and at < updated:
                conn.execute("DELETE FROM bill_marks WHERE email_id = ? AND bill = ?", (email.id, key))
                conn.executemany("UPDATE action_items SET status = 'open' WHERE id = ?", [(task,) for task in _ids(marks.pop(key)["tasks"])])
                found[key] = cant_tell("done") if key in unsure else {"says": _NEW}
    apart = _seen_apart(before, marks, keys, done_at, updated)
    for old, row in list(marks.items()):
        if "#" in old or old in keys or row["mark"] not in _SAID or not (theirs := of(old)):
            continue
        conn.execute("DELETE FROM bill_marks WHERE email_id = ? AND bill = ?", (email.id, marks.pop(old)["bill"]))
        give(theirs, seen, row["mark"], _ids(row["tasks"]), row["at"])
    listed = set(keys) if apart else seen
    reopened = bool(done_at) and not set(keys) <= listed | set(marks)
    if reopened:
        row = conn.execute("SELECT done_tasks FROM emails WHERE id = ?", (email.id,)).fetchone()
        give(keys, listed, "done", _ids(row["done_tasks"]), done_at)
        conn.execute("UPDATE emails SET done_at = '', done_tasks = '', done_later = '' WHERE id = ?", (email.id,))
    for table in ("month_marks", "pay_run_bills"):
        for (old,) in conn.execute(f"SELECT DISTINCT bill FROM {table} WHERE email_id = ? AND bill != ''", (email.id,)).fetchall():
            if "#" not in old and old not in keys and len(theirs := [key for key in of(old) if key in seen]) == 1:
                conn.execute(f"UPDATE OR IGNORE {table} SET bill = ? WHERE email_id = ? AND bill = ?", (theirs[0], email.id, old))
    if found:
        store.set_state(f"{STATE}{email.id}", json.dumps(found), conn=conn)
    return reopened


def put_back(store: Store, conn: sqlite3.Connection, email_id: str, done_at: str, several: int) -> bool:
    """Whether an email that is back after it was deleted, done then, brings more bills than the ``several`` an older
    version listed: it stays open, and each says so."""
    updated, done = parse_stamp(updates.updated_at(store, conn=conn)), parse_stamp(done_at)
    email = store.get_email(email_id, conn=conn)
    if email is None or email.extracted.several <= max(1, several) or not updated or not done or done >= updated or len(rows := _listed(store, email)) < 2:
        return False
    says = "You marked its email done before it was deleted, and CloseDesk can't tell whether this one was listed then: check whether it is still to pay"
    store.set_state(f"{STATE}{email_id}", json.dumps({row.key: {"says": says, "unmarked": True} for row in rows}), conn=conn)
    return True


def _no_undo(store: Store, conn: sqlite3.Connection, email_id: str, tasks: list[str]) -> None:
    """An Undo that would mark the email done as it was before, or its one bill, would take the new ones with it: it is
    refused from now on, as it is after any other change since."""
    for task in tasks:
        if store.get_state(f"reopened:{task}", conn=conn):
            store.set_state(f"reopened:{task}", "", conn=conn)
    row = conn.execute("SELECT later_was FROM emails WHERE id = ?", (email_id,)).fetchone()
    try:
        was = json.loads(row["later_was"] or "{}")
    except ValueError:
        return
    if any(one.get("done_at") for one in (was, *(was.get("before") or []))):
        conn.execute("UPDATE emails SET later_was = '' WHERE id = ?", (email_id,))


def _to_enter(task: dict, numbers: list[str], any_bill: bool) -> bool:
    """Whether a closed task asks to enter one of the bills that are to pay after all: by the number it names, or
    ``any_bill`` of the email when it can't be told which was done."""
    if any_bill and task["source"] == "invoice":
        return True
    if task["source"] not in ("invoice", "bionic") or not ASKS_TO_ENTER.search(task["title"]):
        return False
    return any_bill or any(number and re.search(rf"(?<![\w-]){re.escape(number)}(?![\w-])", task["title"], re.I) for number in numbers)


def said(store: Store) -> dict[str, dict[str, dict]]:
    """What was found so, by email, then by which of its bills (``says``)."""
    with store.connect() as conn:
        rows = conn.execute("SELECT key, value FROM sync_state WHERE key LIKE ?", (f"{STATE}%",)).fetchall()
    out = {}
    for row in rows:
        try:
            out[row["key"].removeprefix(STATE)] = dict(json.loads(row["value"] or "{}"))
        except (ValueError, TypeError):
            continue
    return out


def says(found: dict | None, marks: dict[str, dict[str, str]]) -> str:
    """What to say of a bill found so, while it is still true. ``marks``: those of its email's bills."""
    if not found or found.get("unmarked") and marks:
        return ""
    if any(marks.get(key, {}).get("mark") != mark for key, mark in (found.get("beside") or {}).items()):
        return ""  # the other was put back
    return found["says"]


def _received(email: EmailRecord) -> date:
    return (parse_stamp(email.received_at) or datetime.now(timezone.utc)).date()


def _listed(store: Store, email: EmailRecord) -> list[Invoice]:
    """The bills Bills to pay lists of the email; none of one that only writes about an invoice with its own email, nor
    those of a held email it passes on."""
    from controller_inbox import pipeline

    if not any(att.document_type == DocumentType.AP_INVOICE for att in email.attachments):
        if email.category != DocumentType.AP_INVOICE or pipeline.entered_elsewhere(store, email):
            return []
    if not {"carries_held_mail", "quotes_held_mail"} & set(email.flags):
        return invoices.of_email(email, _received(email))
    own = fraud.as_model_reads(store, email)
    return [one for one in invoices.of_email(own, _received(email)) if own is email or one.amount is not None]


def _seen_apart(before: EmailRecord, marks: dict[str, dict], keys: list[str], done_at: str, updated: datetime | None) -> bool:
    """Whether they were already listed one by one when you marked their email done: this version tells some files apart
    as it lists them, before it has read them again."""
    if not (done := parse_stamp(done_at)) or not set(keys) <= {one.key for one in invoices.of_email(before, _received(before))}:
        return False
    if updated and done >= updated:
        return True
    return before.extracted.several < 2 and any("#" in key and (at := parse_stamp(row["at"])) and at <= done for key, row in marks.items())


def _seen(before: EmailRecord, rows: list[Invoice]) -> tuple[set[str], set[str]]:
    """Which of the bills were listed before, and which of them may have been."""
    files = {att.sha256 or att.id: att.extracted_fields for att in before.attachments if att.document_type == DocumentType.AP_INVOICE}
    seen: set[str] = set()
    unsure: set[str] = set()
    for base, fields in (files or {WHOLE_EMAIL: before.extracted}).items():
        theirs = [row for row in rows if row.key.split("#")[0] == base] or (rows if len(files) < 2 else [])
        numbers = {invoice_key(number) for number in fields.invoice_numbers} - {""}
        if len(theirs) <= max(fields.several, 1):
            found = theirs
        elif fields.several > 1:
            named = [row for row in theirs if invoice_key(row.number) in numbers]
            found = named if len(named) == len(numbers) == fields.several else []
        else:
            number, amount = fields.primary_invoice, fields.primary_amount
            if len(files) < 2:  # the only one: it was listed with its email's own number and sum
                amount = before.extracted.primary_amount
                if (its := before.extracted.primary_invoice) and (not numbers or invoice_key(its) in numbers):
                    number = its
            found = _the_one(theirs, invoice_key(number), amount)
        (seen if found else unsure).update(row.key for row in found or theirs)
    return seen, unsure - seen


def _the_one(rows: list[Invoice], number: str, amount: float | None) -> list[Invoice]:
    """Which of these was listed as the one bill, with this number and sum; all, when the sum was all of theirs; none
    when it can't be told."""
    sums = [row.amount for row in rows]
    if amount is not None and None not in sums and round(sum(sums), 3) == round(amount, 3):
        return rows
    named = [row for row in rows if number and invoice_key(row.number) == number]
    of_sum = [row for row in rows if amount is not None and row.amount == amount]
    if len(named) == 1:  # one's number beside another's sum is neither
        return named if named[0] in of_sum or not of_sum else []
    return of_sum if not named and len(of_sum) == 1 else []
