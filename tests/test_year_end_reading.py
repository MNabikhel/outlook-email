"""Year-end mail that was read as a bill and is none, and days and numbers that were read wrongly."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from controller_inbox.extract import extract_fields
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message

NOW = datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)
JAN = date(2027, 1, 4)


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


@pytest.mark.parametrize("files", [(), (INVITE,), (INVITE, ("agenda.txt", "text/plain", b"Agenda\n1. Open invoices\n2. Accruals\n")), (INVITE, ("logo.png", "image/png", b"\x89PNG\r\n")),
    (INVITE, ("agenda.txt", "text/plain", b"Agenda\n1. Total: 3 open invoices\n2. Remit to address changes\n"))])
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


@pytest.mark.parametrize("balance", ["Balance due: $0.00", "Closing balance: $0.00", "Current balance due 0.00"])
def test_a_statement_at_nothing_shows_no_sum_as_owed(store, settings, balance):
    body = (
        "Statement of account for 2026\n\nDate  Invoice  Amount\n01/15/2026  1001  $4,000.00\n06/15/2026  1002  $4,000.00\n"
        f"Payments received  -$8,000.00\nTotal invoiced 2026: $8,000.00\n{balance}"
    )
    email = read(store, settings, body, subject="Your 2026 statement")
    assert email.extracted.primary_amount is None
    assert bills(email) == []


def test_a_statement_with_something_left_shows_it():
    text = "Statement of account\nBalance brought forward: $0.00\nInvoice 1002 $4,000.00\nBalance due: $4,000.00"
    assert extract_fields(text, as_of=JAN).primary_amount == 4000.0


@pytest.mark.parametrize(("when", "day"), [
    ("was due at the end of December", "2026-12-31"),
    ("was due at end of December", "2026-12-31"),
    ("was due at the end of Dec", "2026-12-31"),
    ("was payable at the end of December", "2026-12-31"),
    ("was due at year end", "2026-12-31"),
    ("was due at the end of the year", "2026-12-31"),
    ("was due at the end of last month", "2026-12-31"),
    ("was due by the end of last year", "2026-12-31"),
    ("is due at the end of January", "2027-01-31"),
])
def test_due_at_the_end_of_a_month_has_that_day(when, day):
    assert extract_fields(f"Invoice 7712 for $900.00 {when}. Please pay.", as_of=JAN).due_dates == [day]


@pytest.mark.parametrize(("line", "number"), [
    ("Invoice Number: R#2026/045", "R#2026/045"),
    ("Invoice No: R#2026/045", "R#2026/045"),
    ("Invoice R#2026/045", "R#2026/045"),
    ("Invoice GC-118/2", "GC-118/2"),
    ("Invoice INV-1042/2", "INV-1042/2"),
    ("Invoice: GC-118/2 attached", "GC-118/2"),
    ("Please pay invoice GC-118/2 for $5.00", "GC-118/2"),
])
def test_a_number_with_a_slash_or_a_hash_is_read_whole(line, number):
    assert extract_fields(f"{line}\nAmount due: $800.00", as_of=JAN).invoice_numbers == [number]


def test_two_listed_numbers_with_a_slash_are_two():
    assert extract_fields("Invoices GC-118/2 and GC-119/1 are attached.", as_of=JAN).invoice_numbers == ["GC-118/2", "GC-119/1"]


@pytest.mark.parametrize(("line", "numbers"), [("Invoices 10482/10483 are attached.", ["10482", "10483"]), ("Invoice INV-1001/1002", ["INV-1001"])])
def test_two_numbers_with_a_slash_between_stay_as_before(line, numbers):
    assert extract_fields(line, as_of=JAN).invoice_numbers == numbers


@pytest.mark.parametrize("body, said", [
    ("Invoice 991 for $700.00 is due Jan 10. This is not a demand. Please do not send payment to our auditors, pay the usual account.", "991"),
    ("Please pay invoice 992, $700.00, by Jan 10.\nThis letter is not a request for payment of any other amounts.", "992"),
    ("Invoice 12: $350.00 due Jan 5. Note: the enclosed statement; this is sent for audit purposes only.", "$350.00"),
    ("Invoice 994 for $700.00, payable within 30 days. The enclosed statement is separate: it is for audit purposes only.", "994"),
    ("Invoice 993 attached for $700.00, please pay. Also accrue $100.00 for travel; that invoice will follow.", "993"),
])
def test_a_bill_asked_for_beside_a_side_note_is_kept(store, settings, body, said):
    assert any(said in title for title in bills(read(store, settings, body, subject="Payment")))


@pytest.mark.parametrize("body", [
    "Invoice 4411 attached. Balance due: $2,000.00.\nThe timesheets enclosed: this is for audit purposes only.",
    "Invoice 4411. Amount due $2,000.00. Payment terms: 30 days.\nThe backup is attached; it is for audit purposes only.",
    "Invoice 4411. Amount due $2,000.00. Pay by January 15.\nThe backup is attached; it is for audit purposes only.",
    "Attached is invoice 4411 for $2,000.00. Do not send payments to our auditors; remit to the lockbox.",
    "Invoice 4411: $2,000.00 amount due. Already paid? Then this is not a request for payment.",
    "Amount due for November is $2,000.00. Please accrue $900 for December; the invoice will follow.",
    "Please remit $2,000.00 for November by January 10. Please also accrue $900 for December; the invoice will follow.",
    "Invoice 4411 for services, $2,000.00 due January 15, 2027. See our statement of work.\nAccount balance: $0.00 (before this invoice)",
    "Invoice 4411. Total $2,000.00. Please confirm receipt; amount due as shown.\nThis is sent for audit purposes only.",
    "Invoice 4411. Total $2,000.00. Please verify the GL account before coding.\nThe backup is attached; it is for audit purposes only.",
    "Our November total is $2,000.00, due January 10. Please accrue $900 for December; the invoice will follow.",
    "The November fee of $2,000.00 is payable on receipt. Accrue $900 for December, the invoice should follow.",
    "Statement and invoice. Invoice 4411 $2,000.00 due Jan 15.\nAccount balance: $0.00",
    "Billing statement\nAmount: $2,000.00\nDue January 15, 2027\nCurrent balance: $0.00\nThis invoice: $2,000.00",
    "Invoice 4411 for services, $2,000.00 due January 15, 2027. Your monthly statement follows.\nOutstanding balance 0.00",
])
def test_a_real_bill_keeps_its_task_and_its_sum(store, settings, body):
    assert any("$2,000.00" in title for title in bills(read(store, settings, body, subject="December services")))


REVIEW = "Let's review the invoice before our meeting.\n\nMicrosoft Teams meeting\nJoin on your computer\nMeeting ID: 222 333 444"


@pytest.mark.parametrize(("body", "paper"), [
    (REVIEW, ("Brightwell_4411.txt", "text/plain", b"TAX INVOICE\nBill To: Acme\nTotal 2000\n")),
    (REVIEW, ("scan0001.txt", "text/plain", b"Services rendered for December\nAmount: 2000\nPlease remit to Brightwell\n")),
    (REVIEW, ("scan.txt", "text/plain", b"Invoice\nConsulting 2000\n")),
    (REVIEW, ("scan.txt", "text/plain", b"Net 30\nConsulting 2000\n")),
    (REVIEW, ("scan.txt", "text/plain", b"Fee for December: 2000 dollars\n")),
    (REVIEW, ("scan.txt", "text/plain", b"Statement\nPrevious 2000\nDue now 2000\n")),
    ("See our December invoice. Can we meet Thursday?\n\nMicrosoft Teams meeting\nMeeting ID: 222 333 444", ("scan.png", "image/png", b"\x89PNG\r\n")),
    ("I've sent the invoice. Can we meet Thursday to go through it?\n\nMicrosoft Teams meeting\nMeeting ID: 222 333 444", ("scan.png", "image/png", b"\x89PNG\r\n")),
])
def test_a_bill_sent_with_a_meeting_is_kept(store, settings, body, paper):
    assert bills(read(store, settings, body, subject="Invoice review", files=(INVITE, paper)))


@pytest.mark.parametrize("subject", ["Statement and invoice 4411", "Your December statement and invoice"])
def test_a_bill_under_a_subject_that_says_statement_keeps_its_sum(store, settings, subject):
    body = "Invoice 4411 $2,000.00 due Jan 15. Your monthly statement follows.\nOutstanding balance 0.00"
    assert any("$2,000.00" in title for title in bills(read(store, settings, body, subject=subject)))


@pytest.mark.parametrize(("today", "said", "day"), [
    (date(2027, 2, 10), "by the end of December", "2027-12-31"),
    (date(2027, 1, 20), "by the end of November", "2027-11-30"),
    (date(2027, 1, 20), "by the end of December", "2026-12-31"),
])
def test_the_end_of_a_month_is_last_years_only_when_it_has_just_been(today, said, day):
    assert extract_fields(f"Invoice 7712 for $900.00 is due {said}.", as_of=today).due_dates == [day]


def test_an_accrual_beside_a_sum_with_no_dollar_sign_brings_no_word_that_the_bill_is_to_come():
    from controller_inbox.mail_words import invoice_to_come

    assert not invoice_to_come("November comes to 2,000.00. Please accrue 900.00 for December; the invoice will arrive in January.")
    assert not invoice_to_come("November comes to 2,000 dollars. Please accrue $900 for December; the invoice will follow.")
    assert invoice_to_come("Please accrue 900.00 for December; the invoice will arrive in January.")


@pytest.mark.parametrize("asked", ["due upon receipt", "due in 30 days", "due 15 January", "please pay by Friday"])
def test_a_monthly_statement_that_bills_one_invoice_keeps_its_sum(store, settings, asked):
    body = f"Monthly statement\nInvoice 4412 $2,000.00 {asked}\nCurrent balance $0.00"
    assert any("$2,000.00" in title for title in bills(read(store, settings, body, subject="Your statement")))


@pytest.mark.parametrize("name", [
    "image001.png", "Icon_Electric_4411.pdf", "Banner Supply Dec.pdf", "Logo Works 4411.pdf", "Invoice for signature.pdf", "invoice_4411_signature.pdf", "Minutes.pdf",
])
def test_a_scan_sent_with_a_meeting_is_a_bill_whatever_its_name(store, settings, name):
    assert bills(read(store, settings, REVIEW, subject="Invoice review", files=(INVITE, (name, "application/pdf", b"%PDF-1.4 scan"))))


@pytest.mark.parametrize("beside", [
    "Please confirm receipt and that the balance will be paid this month.", "Please verify the balance on your end before paying.",
    "Please keep this confirmation for your records.", "A balance confirmation was sent separately.",
])
def test_a_numbered_bill_is_kept_beside_a_word_of_confirming(store, settings, beside):
    body = f"Invoice 4411. Total $2,000.00.\n{beside}\nThe backup is attached; it is for audit purposes only."
    assert any("4411" in title for title in bills(read(store, settings, body, subject="December services")))
