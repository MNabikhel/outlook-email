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


def _asked_about(email: EmailRecord) -> list[str]:
    """The invoices an email that is no bill itself names, when it names several ("when are 55120 and 55163 paid?")."""
    numbers = email.extracted.invoice_numbers
    no_bill = email.category not in (DocumentType.AP_INVOICE, DocumentType.CREDIT_MEMO, DocumentType.VENDOR_STATEMENT)
    return numbers if no_bill and len(numbers) > 1 and not email.extracted.several else []


def in_short(email: EmailRecord, today: date) -> str:
    """The invoice, the amount and the day it is due, in one line. Nothing for held mail, which isn't to be paid."""
    if fraud.attachments_locked(email):
        return ""
    invoice = "" if email.category == DocumentType.VENDOR_STATEMENT else email.extracted.invoice_label
    amount = email.extracted.primary_amount_text
    numbers = _asked_about(email)
    if numbers:
        # One amount beside several invoices reads as the first one's, and may be another's.
        invoice, amount = ", ".join(numbers[:3]) + (f", +{len(numbers) - 3}" if len(numbers) > 3 else ""), ""
    if not invoice and not amount:
        return ""
    due = day_words(email.due_day, today)
    return " · ".join(part for part in (invoice, amount, f"due {due}" if due else "") if part)


def summary(email: EmailRecord) -> str:
    """Its summary, unless that is only the category, invoice, amount and due day, which stand above it already."""
    said = {DOCUMENT_LABELS.get(email.category, ""), email.extracted.invoice_label, email.extracted.primary_amount_text}
    if email.due_day:
        said.add(f"due {day_words(email.due_day)}")
    parts = (email.summary or "").split(" · ")
    if not fraud.attachments_locked(email) and not _asked_about(email) and len(parts) > 2 and all(part in said for part in parts):
        return ""
    return email.summary or ""


def is_long(text: str) -> bool:
    """Whether only the first lines of a message show at first."""
    lines = 0
    for line in (text or "").strip().splitlines():
        lines += max(1, -(-len(line) // LINE))
        if lines > MOST_LINES:
            return True
    return False
