"""Bills to pay: the AP invoices not dealt with yet, by the day they are due, with what each week adds up to.

A bill is an email filed as an AP invoice (or bringing one), until it is marked done; an email that brings several
invoices is one bill for each. CloseDesk can't see what has been paid, so the page says to mark a bill done once it
is, and what was due more than ``OLD_DAYS`` ago is set apart rather than counted as owed.

What the totals leave out, and the page says so on the bill: mail held as possible payment fraud (listed on its own),
another copy of a bill already counted (the same invoice number and amount), and an invoice that says nothing is due.
Amounts in different currencies are never added together.

An invoice that prints no due date but does print its terms ("Net 30") is given the day they come to, said as such.
"""

from __future__ import annotations

import csv
import io
import re
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from controller_inbox import fraud
from controller_inbox.config import Settings
from controller_inbox.extract import parse_due_date
from controller_inbox.later import day_label
from controller_inbox.models import DocumentType, EmailRecord, ExtractedFields
from controller_inbox.money import fmt_money, symbol_for
from controller_inbox.store import Store, invoice_key

# Due longer ago than this (or, with no due date, received longer ago than twice this): most likely paid already.
OLD_DAYS = 30
GROUPS = (
    ("overdue", "Overdue"),
    ("this_week", "This week"),
    ("next_week", "Next week"),
    ("after", "After that"),
    ("undated", "No due date"),
    ("old", f"Due more than {OLD_DAYS} days ago"),
)

WARNED = "A held email names this invoice: don't use bank details from it"

# "Net 30", "NET-45 days". Only the terms businesses use: "net 118" is a weight or a figure, not terms.
_NET = re.compile(r"\bnet[\s-]*(7|10|14|15|20|21|25|28|30|35|40|45|50|60|75|90|120)\b(?![.,]?\d|\s*(?:%|kgs?\b|lbs?\b|tons?\b|t\b|\$))", re.I)
_ON_RECEIPT = re.compile(r"\b(?:due|payable|payment)\s+(?:(?:up)?on|immediately\s+(?:up)?on)\s+receipt\b", re.I)
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
_INVOICE_DATE = re.compile(
    r"\binvoice\s+date\s*[:|\-]?\s*(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4}|" + _MONTH + r"\.?\s+\d{1,2},?\s+\d{4}|\d{1,2}[\s-]" + _MONTH + r"[\s,-]+\d{4})",
    re.I,
)
# "Amount due: $0.00", "Balance due 0.00": a receipt, or an invoice already paid.
_NOTHING_DUE = re.compile(r"\b(?:amount|balance|total)\s+(?:now\s+)?due\s*[:|\-]?\s*(?:US\$|CA\$|[$€£]|USD|CAD|EUR|GBP)?\s*0[.,]00\b(?!\d)", re.I)


def board(store: Store, settings: Settings, today: date) -> dict[str, Any]:
    """The page: its groups (each with its bills, first due first, and what they add up to), the bills held as
    possible fraud, and the total owed (what is long past due isn't in it)."""
    from controller_inbox.actions import received_day
    from controller_inbox.pipeline import entered_elsewhere

    emails = store.get_emails(store.unpaid_invoice_ids())
    # Held mail that names an invoice is shown too, whatever it is filed as: "our bank details changed" about a bill
    # here is the reason not to pay it as that email says.
    warnings = [email for email in store.list_emails(held=True, done=False, limit=200) if email.extracted.primary_invoice and email.id not in emails]
    away = store.later_days()
    coded = store.cost_codings_for(list(emails))
    done = store.done_ids()
    bills: list[dict[str, Any]] = []
    held = [_bill(email, None, email.extracted, "", today, today) for email in warnings]
    near = fraud.held_neighbours(store)
    for email in emails.values():
        received = received_day(email.received_at, settings.tz, fallback=today)
        if fraud.attachments_locked(email):
            held.append(_bill(email, None, email.extracted, "", received, today))
            continue
        own_file = any(att.document_type == DocumentType.AP_INVOICE for att in email.attachments)
        if not own_file and entered_elsewhere(store, email):
            continue  # a reply about an invoice that has its own email
        # A held email's invoice that a colleague forwards is still the held email's: only their own is to pay.
        own = fraud.as_model_reads(store, email, near=near)
        for file, fields, text in _invoices_in(own):
            if own is not email and fields.primary_amount is None:
                continue
            bill = _bill(own, file, fields, text, received, today)
            bill["later"] = day_label(date.fromisoformat(away[email.id]), today) if email.id in away else ""
            bill["codes"] = [item.get("code", "") for item in coded.get(email.id, {}).get("codes", [])]
            bills.append(bill)
    _mark_copies(store, bills, done)
    doubted = {invoice_key(bill["invoice"]) for bill in held if bill["invoice"]}
    for bill in bills:
        bill["warned"] = bool(bill["invoice"]) and invoice_key(bill["invoice"]) in doubted
    groups = []
    for key, label in GROUPS:
        rows = sorted((bill for bill in bills if bill["group"] == key), key=lambda bill: (bill["due"] or "9999", bill["vendor"].lower(), bill["received_at"]))
        groups.append({"key": key, "label": label, "bills": rows, "totals": _totals(rows), "count": len(rows), "owed": sum(1 for bill in rows if bill["counted"])})
    owed = [bill for bill in bills if bill["group"] != "old"]
    return {
        "groups": groups,
        "held": sorted(held, key=lambda bill: bill["received_at"], reverse=True),
        "totals": _totals(owed),
        "count": len(owed),
        "old": sum(1 for bill in bills if bill["group"] == "old"),
        "uncounted": sum(1 for bill in owed if not bill["counted"]),
        "no_amount": sum(1 for bill in owed if bill["counted"] and bill["amount"] is None),
    }


def _invoices_in(email: EmailRecord) -> list[tuple[Any, ExtractedFields, str]]:
    """The invoices an email brings, each (its file, its fields, its text). One for the whole email (no file named),
    unless its files are invoices with different numbers."""
    by_number: dict[str, Any] = {}
    for att in email.attachments:
        if att.document_type != DocumentType.AP_INVOICE:
            continue
        number, amount = invoice_key(att.extracted_fields.primary_invoice), att.extracted_fields.primary_amount
        if number and amount is not None and (number not in by_number or amount > by_number[number].extracted_fields.primary_amount):
            by_number[number] = att
    if len(by_number) > 1:
        return [(att, att.extracted_fields, att.extracted_text or "") for att in by_number.values()]
    texts = [email.body_text or "", *(att.extracted_text or "" for att in email.attachments)]
    return [(None, email.extracted, "\n".join(texts))]


def _bill(email: EmailRecord, file, fields: ExtractedFields, text: str, received: date, today: date) -> dict[str, Any]:
    due = fields.primary_due or (email.extracted.primary_due if file is not None else None)
    note = ""
    try:
        day = date.fromisoformat(due or "")
    except ValueError:
        day, note = _due_from_terms(fields, text, received)
    amount = fields.primary_amount
    settled = bool(_NOTHING_DUE.search(text))
    return {
        "id": email.id,
        "file": file.filename.rsplit(" › ", 1)[-1] if file is not None else "",
        "vendor": email.sender_name or email.sender_email or "(unknown sender)",
        "vendor_email": email.sender_email,
        "subject": email.subject or "(no subject)",
        "invoice": fields.primary_invoice or "",
        "po": (fields.po_numbers or email.extracted.po_numbers or [""])[0],
        "amount": amount,
        "currency": fields.currency_of(amount),
        "amount_label": fields.amount_text(amount),
        "due": day.isoformat() if day else "",
        "due_label": day_label(day, today) if day else "",
        "due_in": _due_in(day, today),
        "due_note": note,
        "group": _group(day, received, today),
        "received_at": email.received_at,
        "caution": "payment_caution" in email.flags or "bank_change_caution" in email.flags,
        "importance": email.importance.value,
        "locked": fraud.attachments_locked(email),
        "later": "",
        "codes": [],
        # Another email about this invoice is held as possible payment fraud (new bank details, say).
        "warned": False,
        # Whether it is in the totals, and why not (or what to look at) in a few words.
        "counted": not settled,
        "note": "It says nothing is due" if settled else "",
    }


def _due_from_terms(fields: ExtractedFields, text: str, received: date) -> tuple[date | None, str]:
    """The day the invoice's terms come to when it prints no due date, and how it was worked out."""
    days = {int(match.group(1)) for match in _NET.finditer(text)}
    if len(days) == 1:
        printed = str((fields.taught.get("invoice_date") or {}).get("value") or "")
        if not printed and (match := _INVOICE_DATE.search(text)):
            printed = parse_due_date(match.group(1), as_of=received) or ""
        try:
            start = date.fromisoformat(printed)
        except ValueError:
            start = received
        # A date misread years away says nothing about when it is due.
        if abs((start - received).days) > 366:
            start = received
        net = days.pop()
        return start + timedelta(days=net), f"Net {net} from {start:%b} {start.day}"
    if not days and _ON_RECEIPT.search(text):
        return received, "Due on receipt"
    return None, ""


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


def _mark_copies(store: Store, bills: list[dict[str, Any]], done: set[str]) -> None:
    """Another copy of a bill (the same number and amount) is counted once: the first received is the bill. One with
    the same number and another amount says so, and so does one whose invoice was marked done already."""
    by_number: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for bill in bills:
        if key := invoice_key(bill["invoice"]):
            by_number[key].append(bill)
    for key, same in by_number.items():
        same.sort(key=lambda bill: bill["received_at"] or "")
        kept: dict[tuple, dict[str, Any]] = {}
        for bill in same:
            if not bill["counted"]:
                continue
            what = (bill["amount"], bill["currency"])
            if what in kept:
                bill["counted"], bill["note"] = False, "Another copy, counted once"
            else:
                if kept:
                    bill["note"] = "Same invoice number as another bill, with a different amount"
                kept[what] = bill
        paid = [other for other in store.find_duplicate_invoices(same[0]["invoice"], "") if other in done]
        if paid:
            for bill in same:
                if bill["counted"]:
                    bill["note"] = "You marked an email with this invoice number done: check it isn't paid already"


def _totals(bills: list[dict[str, Any]]) -> list[str]:
    """What the counted bills add up to, a sum for each currency: "$4,210.00", "€980.00"; none when none has an amount."""
    sums: dict[str, Decimal] = defaultdict(Decimal)
    for bill in bills:
        if bill["counted"] and bill["amount"] is not None:
            sums[bill["currency"]] += Decimal(str(bill["amount"]))
    return [fmt_money(sums[currency], symbol=symbol_for(currency)) for currency in sorted(sums)]


def as_csv(found: dict[str, Any]) -> str:
    """The page as a spreadsheet: one row a bill, the held ones last."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["due", "when", "vendor", "vendor_email", "invoice", "po", "amount", "currency", "in_total", "cost_codes", "note", "subject", "received", "email_id"])
    held = [{**bill, "counted": False, "note": "Held as possible payment fraud: verify by phone"} for bill in found["held"]]
    for label, bills in [*((group["label"], group["bills"]) for group in found["groups"]), ("Held", held)]:
        for bill in bills:
            cell = fraud._cell
            writer.writerow([
                bill["due"], label, cell(bill["vendor"]), cell(bill["vendor_email"]), cell(bill["invoice"]), cell(bill["po"]),
                "" if bill["amount"] is None else f"{bill['amount']:.2f}", bill["currency"] or "USD", "yes" if bill["counted"] and bill["group"] != "old" else "no",
                "; ".join(bill["codes"]), cell("; ".join(part for part in (bill["due_note"], bill["note"], WARNED if bill["warned"] else "") if part)), cell(bill["subject"]),
                (bill["received_at"] or "")[:10], bill["id"],
            ])
    return buf.getvalue()
