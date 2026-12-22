"""A store's statement is a bill, a vendor's says how many invoices it lists, a payment advice shows what reaches the
bank, and a short answer stays in an email's summary."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from controller_inbox import bills
from controller_inbox.models import DocumentType, RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.reading import lead_sentence
from pdffactory import Text, build_pdf

NOW = datetime(2026, 12, 16, 15, tzinfo=timezone.utc)
TODAY = date(2026, 12, 16)


def _pdf(name: str, *lines: str) -> RawAttachment:
    data = build_pdf([[Text(54, 740 - 16 * n, line) for n, line in enumerate(lines)]])
    return RawAttachment(id=name, filename=name, content_type="application/pdf", size_bytes=len(data), content=data)


def _mail(store, settings, subject, body, *, sender="ar@harborequip.com", name="Harbor Equipment", files=()):
    return process_message(
        RawMessage(id="m1", subject=subject, sender_name=name, sender_email=sender, received_at=NOW, body_text=body, body_preview="",
                   has_attachments=bool(files), attachments=list(files), internet_message_id="<m1@x>"),
        store, settings, now=NOW)


def test_a_stores_statement_with_a_balance_and_a_day_is_a_bill(store, settings):
    email = _mail(store, settings, "Your December statement", "Account statement\nAccount ending 4471\nBalance due $2,318.42\nDue 12/28/2026\nPay online.",
                  sender="statements@lowes.com", name="Lowes Pro")
    assert email.category == DocumentType.AP_INVOICE
    [bill] = [bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]]
    assert (bill["amount_label"], bill["due"]) == ("$2,318.42", "2026-12-28")


def test_a_banks_own_statement_is_no_bill(store, settings):
    email = _mail(store, settings, "Your December statement", "Account statement\nBeginning balance $90,000.00\nEnding balance $88,120.00\nStatement period 12/01/2026 - 12/15/2026",
                  sender="alerts@chase.com", name="Chase")
    assert email.category == DocumentType.BANK_STATEMENT


OPEN = ("Invoice 55120   11/01/2026   12/01/2026   $12,000.00", "Invoice 55163   11/10/2026   12/10/2026   $8,000.00",
        "Invoice 55170   11/15/2026   12/15/2026   $7,380.00", "Invoice 55201   12/01/2026   12/31/2026   $6,000.00")


def test_a_vendors_statement_says_how_many_invoices_and_the_balance(store, settings):
    paper = _pdf("Statement.pdf", "Harbor Equipment", "STATEMENT OF ACCOUNT", "As of 12/15/2026", *OPEN, "Total balance due $33,380.00")
    email = _mail(store, settings, "Statement of account", "Please find our statement of open invoices attached.", files=[paper])
    assert email.category == DocumentType.VENDOR_STATEMENT
    assert email.summary == "Vendor statement · 4 invoices · balance $33,380.00"


@pytest.mark.parametrize(
    "lines, reaches",
    [
        (("Invoice GC-1180 $107,400.00", "Less retainage $10,740.00", "Less backcharge $310.00", "Net paid $96,350.00"), "$96,350.00"),
        (("ACH amount: $96,350.00", "Invoice   Gross   Retainage   Net", "GC-1180   $107,400.00   $11,050.00   $96,350.00"), "$96,350.00"),
        (("Invoice GC-1180  Total $107,400.00", "Discount $1,050.00", "Check no. 4471 for $106,350.00"), "$106,350.00"),
        (("Check amount $1,000.00", "Check amount $2,000.00", "Total check amount $3,000.00"), "$3,000.00"),
    ],
)
def test_a_payment_advice_shows_what_reaches_the_bank(store, settings, lines, reaches):
    said = _mail(store, settings, "Remittance advice", "\n".join(("Remittance advice", *lines)), sender="ap@ridgeline.com", name="Ridgeline AP")
    assert said.category == DocumentType.REMITTANCE_ADVICE and said.extracted.primary_amount_text == reaches
    filed = _mail(store, settings, "Payment", "Details attached.", sender="ap@ridgeline.com", name="Ridgeline AP",
                  files=[_pdf("Remittance.pdf", "Ridgeline Builders", "REMITTANCE ADVICE", *lines)])
    assert filed.category == DocumentType.REMITTANCE_ADVICE and filed.extracted.primary_amount_text == reaches


@pytest.mark.parametrize(
    "body, said",
    [
        ("Approved. Job 2433, code 31-200.", "Approved. Job 2433, code 31-200."),
        ("Approved\n\nJob 2433, code 31-200.", "Approved. Job 2433, code 31-200."),
        ("Not yet. The crane is still on site.", "Not yet. The crane is still on site."),
        ("Yes. Thanks!", "Yes. Thanks!"),
        ("Thanks for A-1. We still need A-2.", "We still need A-2."),
        ("Thanks for A-1, but we still need A-2. Please send it.", "Thanks for A-1, but we still need A-2."),
        ("Thanks for the update!\nMaya Chen\nController", "Thanks for the update!"),
        ("Hi Maya, Tom and Priya,\nThe rent invoice is attached.", "The rent invoice is attached."),
        ("Hi Maya, Tom and Priya, the rent invoice is attached.", "The rent invoice is attached."),
        ("Maya / Tom,\n\nThe rent invoice is attached.", "The rent invoice is attached."),
        ("Hi Maya, Tom sent the rent invoice twice.", "Tom sent the rent invoice twice."),
    ],
)
def test_a_short_answer_stays_and_a_thanks_gives_way(body, said):
    assert lead_sentence(body) == said


def test_long_lists_of_names_are_read_quickly():
    import time

    start = time.monotonic()
    lead_sentence("Hi " + "Maya, " * 30_000)
    lead_sentence("Thanks " * 30_000)
    assert time.monotonic() - start < 3
