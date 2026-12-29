"""Year-end mail that was read as a bill and is none, and days and numbers that were read wrongly."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message

NOW = datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)


def read(store, settings, body, subject="Note", sender="ar@brightwell.example", files=()):
    attachments = [RawAttachment(id=f"a{n}", filename=name, content_type=kind, content=data, size_bytes=len(data)) for n, (name, kind, data) in enumerate(files)]
    raw = RawMessage(
        id="m", subject=subject, sender_name="Moira Bell", sender_email=sender, received_at=NOW, body_text=body, body_preview="",
        has_attachments=bool(attachments), attachments=attachments, internet_message_id="<m@x>", threading={},
    )
    return process_message(raw, store, settings, now=NOW)


def bills(email):
    return [task.title for task in email.actions if task.title.startswith("Code and enter")]


@pytest.mark.parametrize("body", [
    "Our auditors are carrying out the year-end audit. Our records show a balance of $12,450.00 owing by you to us as at 31 December 2026. "
    "Please confirm this balance to our auditors directly. This is not a request for payment.",
    "Please confirm the balance on your account at 31 December 2026:\n\nInvoice 4411  $2,000.00\nInvoice 4420  $3,150.00\nTotal balance due: $5,150.00\n\n"
    "This is not a request for payment. Please sign and return to our auditors.",
    "For audit purposes only: our ledger shows $7,900.00 due from you at year end. This confirmation is not a request for payment.",
    "Our auditors, Kemp LLP, request that you confirm the balance owed to us at 12/31/2026 of $9,870.00. Please reply directly to them. Do not send payment to the auditors.",
    "Please verify the open balance of $15,000.00 as of December 31. This is for audit purposes only.",
])
def test_a_balance_confirmation_is_no_bill(store, settings, body):
    email = read(store, settings, body, subject="Year-end balance confirmation")
    assert bills(email) == []
    assert email.category.value != "ap_invoice"


@pytest.mark.parametrize("body", [
    "Please find our invoice 4411 for $2,000.00, due January 15, 2027. Please remit by that date.",
    "Invoice 4411: amount due $2,000.00 by January 15, 2027. If you have already paid, this is not a request for payment.",
    "Invoice 4411: amount due $2,000.00 by January 15, 2027. This is not a request for payment if you have already paid.",
])
def test_a_real_bill_beside_those_words_is_still_a_bill(store, settings, body):
    assert bills(read(store, settings, body, subject="Invoice 4411"))


def test_a_sum_to_accrue_before_the_invoice_arrives_is_no_bill(store, settings):
    body = "Please accrue $4,200.00 for the December legal fees; the invoice will arrive in January."
    assert bills(read(store, settings, body, subject="December accrual", sender="dana@brightwell.example")) == []


@pytest.mark.parametrize("body", [
    "Invoice 9001 for $4,200.00 is attached, due January 15. Our auditors may ask you to confirm it.",
])
def test_an_invoice_with_its_auditors_named_is_still_a_bill(store, settings, body):
    assert bills(read(store, settings, body, subject="December services"))


TEAMS = (
    "Let's review the invoice backlog and the amount due to each vendor before year end.\n\nMicrosoft Teams meeting\n"
    "Join on your computer\nMeeting ID: 222 333 444\nPasscode: ab12"
)
ICS = (
    b"BEGIN:VCALENDAR\r\nMETHOD:REQUEST\r\nBEGIN:VEVENT\r\nUID:1@x\r\nSUMMARY:Invoice review\r\nDTSTART:20261230T190000Z\r\n"
    b"DTEND:20261230T200000Z\r\nORGANIZER:mailto:dana@brightwell.example\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
)
INVITE = ("invite.ics", "text/calendar", ICS)


@pytest.mark.parametrize("files", [(), (INVITE,), (INVITE, ("agenda.txt", "text/plain", b"Agenda\n1. Open invoices\n2. Accruals\n")), (INVITE, ("logo.png", "image/png", b"\x89PNG\r\n"))])
def test_a_meeting_about_invoices_adds_no_empty_bill(store, settings, files):
    email = read(store, settings, TEAMS, subject="Invoice review", files=files)
    assert bills(email) == []
    assert email.category.value == "meeting"


def test_an_invoice_sent_with_an_invitation_is_still_a_bill(store, settings):
    paper = ("Invoice_4411.txt", "text/plain", b"INVOICE 4411\nTotal due: $2,000.00\nDue date: January 15, 2027\n")
    assert bills(read(store, settings, TEAMS, subject="Invoice review", files=(INVITE, paper)))


def test_a_bill_in_words_with_a_meeting_link_is_still_a_bill(store, settings):
    body = "Invoice 4411 for $2,000.00 is due January 15, 2027.\n\nTo go through it, join the Microsoft Teams meeting."
    assert bills(read(store, settings, body, subject="Invoice 4411"))
