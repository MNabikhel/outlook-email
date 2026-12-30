"""An email that brings more bills than CloseDesk listed from it before: what you said goes to the one you saw.

An older version listed one bill of an email that names two. You marked it done, and this version finds the second when
it reads the email again: done with its email, it would never have been to pay, and nobody had seen it. So as the email
is saved, the mark, its closed tasks and its place in a payment run go to the bill that was listed then, known by its
number and its sum, and the others are to pay. When it can't be told which one that was, none of them is done, and each
says so. A hold or an OK set on the one bill is left as it is: it goes for all of them (``pay_word._marks``)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Collection
from datetime import date, datetime, timezone

from controller_inbox import fraud, invoices, updates
from controller_inbox.clock import parse_stamp
from controller_inbox.invoices import WHOLE_EMAIL, Invoice
from controller_inbox.models import DocumentType, EmailRecord
from controller_inbox.store import Store, _ids, invoice_key

STATE = "bills_found:"  # and the email's id: what to say of which of its bills
_SAID = {"done": "marked done", "not_bill": "marked not a bill"}


def settle(store: Store, conn: sqlite3.Connection, before: EmailRecord, email: EmailRecord, done_at: str) -> bool:
    """Whether ``email``, done until now, is not done any more. ``before``: as it was stored. Run inside the write that
    saves the new reading, before its tasks are saved."""
    marks = {row["bill"]: row for row in conn.execute("SELECT * FROM bill_marks WHERE email_id = ?", (email.id,))}
    if fraud.attachments_locked(before) or fraud.attachments_locked(email):
        return False
    rows = _listed(store, email)
    if len(rows) < 2:
        return False
    keys = [row.key for row in rows]
    seen, unsure = _seen(before, rows)
    if _seen_apart(store, conn, before, marks, keys, done_at):
        seen, unsure = set(keys), set()
    said: dict[str, str] = {}

    def of(marked: str) -> list[str]:
        """The bills that what went by ``marked`` may be about."""
        return [key for key in keys if marked == WHOLE_EMAIL or key.split("#")[0] == marked]

    def give(marked: Collection[str], mark: str, tasks: list[str], at: str) -> None:
        """The mark ``marked`` had goes to those that were listed, and its tasks with them."""
        theirs = [key for key in marked if key in seen]
        bills = {row["id"]: row["bill"] or "" for row in conn.execute("SELECT id, bill FROM action_items WHERE email_id = ?", (email.id,))}
        for key in theirs:
            own = [task for task in tasks if (bills.get(task) if bills.get(task) in theirs else theirs[0]) == key]
            conn.execute("INSERT OR IGNORE INTO bill_marks (email_id, bill, mark, tasks, at) VALUES (?, ?, ?, ?, ?)", (email.id, key, mark, json.dumps(own), at))
        doubtful = [key for key in marked if key in unsure]
        if doubtful:  # the task to enter it is open again with them
            conn.executemany("UPDATE action_items SET status = 'open' WHERE id = ? AND source = 'invoice'", [(task,) for task in tasks])
        numbers = [row.number for row in rows if row.key in theirs and row.number]
        named = f"invoice{'s' if len(numbers) > 1 else ''} {' and '.join(numbers)}" if numbers else "another bill"
        for key in marked:
            if key in unsure:
                said[key] = f"You {_SAID[mark]} the one bill CloseDesk listed from this email. It brings {len(rows)}, and it can't be told which one that was: check which are still to pay"
            elif key not in seen:
                said[key] = f"New here: its email also brings {named}, which you {_SAID[mark]}. CloseDesk didn't list this one then"

    reopened = bool(done_at) and not set(keys) <= seen
    if reopened:
        row = conn.execute("SELECT done_tasks FROM emails WHERE id = ?", (email.id,)).fetchone()
        give(keys, "done", _ids(row["done_tasks"]), done_at)
        conn.execute("UPDATE emails SET done_at = '', done_tasks = '', done_later = '' WHERE id = ?", (email.id,))
    for old, row in marks.items():
        if "#" in old or old in keys or row["mark"] not in _SAID or not (theirs := of(old)):
            continue
        conn.execute("DELETE FROM bill_marks WHERE email_id = ? AND bill = ?", (email.id, old))
        give(theirs, row["mark"], _ids(row["tasks"]), row["at"])
    for table in ("month_marks", "pay_run_bills"):
        for (old,) in conn.execute(f"SELECT DISTINCT bill FROM {table} WHERE email_id = ? AND bill != ''", (email.id,)).fetchall():
            if "#" not in old and old not in keys and len(theirs := [key for key in of(old) if key in seen]) == 1:
                conn.execute(f"UPDATE OR IGNORE {table} SET bill = ? WHERE email_id = ? AND bill = ?", (theirs[0], email.id, old))
    if said:
        store.set_state(f"{STATE}{email.id}", json.dumps(said), conn=conn)
    return reopened


def said(store: Store) -> dict[str, dict[str, str]]:
    """What to say of the bills that were found so, by email, then by which of its bills."""
    with store.connect() as conn:
        rows = conn.execute("SELECT key, value FROM sync_state WHERE key LIKE ?", (f"{STATE}%",)).fetchall()
    out = {}
    for row in rows:
        try:
            out[row["key"].removeprefix(STATE)] = dict(json.loads(row["value"] or "{}"))
        except (ValueError, TypeError):
            continue
    return out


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


def _seen_apart(store: Store, conn: sqlite3.Connection, before: EmailRecord, marks: Collection[str], keys: list[str], done_at: str) -> bool:
    """Whether they were already listed one by one when you marked the last: this version tells some files apart as it
    lists them, before it has read them again."""
    if not set(keys) <= {one.key for one in invoices.of_email(before, _received(before))}:
        return False
    if before.extracted.several < 2 and any("#" in one for one in marks):
        return True
    updated, done = parse_stamp(updates.updated_at(store, conn=conn)), parse_stamp(done_at)
    return bool(updated and done and done >= updated)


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
