"""What an open email says under its subject, and how much of its message shows at first, for both views."""

from __future__ import annotations

from datetime import date

from controller_inbox import fraud
from controller_inbox.clock import day_words
from controller_inbox.models import DOCUMENT_LABELS, DocumentType, EmailRecord

# A message of about this many lines or fewer shows whole; of a longer one the first lines show, with Show all.
MOST_LINES = 18
LINE = 100


def sent_to(email: EmailRecord) -> list[str]:
    """The addresses it went to, To and Cc. None for a file on its own, or mail read before they were kept."""
    return [address for address in (email.threading or {}).get("to") or [] if address]


def in_short(email: EmailRecord, today: date, left: dict | None = None) -> str:
    """The invoice, the amount and the day it is due, in one line. Nothing for held mail, which isn't to be paid."""
    if fraud.attachments_locked(email):
        return ""
    if left:  # some of its invoices are done, or no bill (bills.left_to_pay)
        due = f"due {day_words(left['due'], today)}" if left["due"] else ""
        return " · ".join(part for part in (left["line"].split(" · ")[0], left["amount_label"], due) if part)
    invoice = "" if email.category == DocumentType.VENDOR_STATEMENT else email.invoice_shown
    amount = email.amount_shown
    if not invoice and not amount:
        return ""
    due = day_words(email.due_day, today)
    return " · ".join(part for part in (invoice, amount, f"due {due}" if due else "") if part)


def summary(email: EmailRecord, left: dict | None = None) -> str:
    """Its summary, without the category, invoice, amount and due day at its start, which stand above it already."""
    if left:
        return left["summary"]
    said = {DOCUMENT_LABELS.get(email.category, ""), email.extracted.invoice_label, email.extracted.primary_amount_text}
    if email.due_day:
        said.add(f"due {day_words(email.due_day)}")
    parts = (email.summary or "").split(" · ")
    if not fraud.attachments_locked(email) and not email.asked_about and len(parts) > 2 and all(part in said for part in parts[:-1]):
        # "AP invoice · INV-10482 · $12,850.00 · due Oct 5, 2026. Possible duplicate": what comes after the facts stays.
        last, _, rest = parts[-1].partition(". ")
        if parts[-1] in said or last in said:
            return "" if parts[-1] in said else rest
    return email.summary or ""


def is_long(text: str) -> bool:
    """Whether only the first lines of a message show at first."""
    lines = 0
    for line in (text or "").strip().splitlines():
        lines += max(1, -(-len(line) // LINE))
        if lines > MOST_LINES:
            return True
    return False
