"""What an open email says under its subject, and how much of its message shows at first, for both views."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import date
from typing import Any

from controller_inbox import fraud, trouble
from controller_inbox.clock import day_words
from controller_inbox.models import DOCUMENT_LABELS, DocumentType, EmailRecord, ExtractedFields

PART_LEFT_OUT = "CloseDesk couldn't go through this email again, so part of what this page shows of it is missing. Its message is below, whole."
MAY_BE_HELD = (
    "CloseDesk couldn't tell whether this email passes on one held as possible payment fraud, so it is shown as if it were held "
    "itself. Verify by phone before paying anything it asks for, and open its files from Outlook once you have."
)


def _with_no_figure(email: EmailRecord) -> EmailRecord:
    """The email with none of what was read from it when it came."""
    return replace(email, extracted=ExtractedFields(), summary="", importance_reasons=[], attachments=[replace(att, extracted_fields=ExtractedFields()) for att in email.attachments])


class Page:
    """An email's own page, which opens whatever fails beside the email: Bills to pay says "open it to check" of just that
    one. ``part`` works out one part of it, and leaves it out when that fails; ``note`` says so on the page. ``email`` is the
    email as the page has it: as held mail, with none of what was read from it, when it can't be told whether that is a held one's.
    ``paying``: the bills it brings. When one can't be gone through again the page gives no figure either, as Bills to pay doesn't."""

    def __init__(self, store, settings, email: EmailRecord, today: date):
        from controller_inbox import bills, cost_codes, pay_run, usual

        self.email, self.note = email, ""
        try:
            fraud.held_files(store, email)
            if store.fraud_check(email.id) is None:  # stored before checks were
                fraud.assess_email(store, fraud.trust_context(store, settings), email)
        except Exception as exc:
            trouble.in_one_email(email.id, exc)
            self.note = MAY_BE_HELD
            self.email = replace(_with_no_figure(email), flags=[*(flag for flag in email.flags if flag != "fraud_cleared"), "fraud_risk"])
        self.part(lambda: cost_codes.refresh(store, settings, email_ids=[email.id]))
        paying = self.part(lambda: bills.paying(store, settings, self.email, today))
        if paying is None or any(bills.NOT_READ_AGAIN in bill["note"] for bill in paying):
            self.email, self.note = _with_no_figure(self.email), self.note or PART_LEFT_OUT
        self.paying: list[dict[str, Any]] = paying or []
        # The payment run each is in, and what the vendor's bills before say of it. A bill is shown without either too.
        self.paying = self.part(lambda: pay_run.with_runs(store, self.paying), self.paying)
        self.part(lambda: usual.attach(store, settings, self.paying, today))

    def part(self, work: Callable[[], Any], instead: Any = None) -> Any:
        try:
            return work()
        except Exception as exc:
            trouble.in_one_email(self.email.id, exc)
            self.note = self.note or PART_LEFT_OUT
            return instead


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
