"""A UK bookkeeper's mornings: customers' queries about your own invoices, UK bank holidays and written days."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox import asked
from controller_inbox.extract import asked_by
from controller_inbox.models import DocumentType
from test_mail_kinds import VENDOR, bills, drop, tasks  # noqa: F401

KESTREL = "Accounts Payable <ap@kestrelhomes.co.uk>"


@pytest.mark.parametrize(
    "body",
    [
        "Hello, we cannot find a PO number on your invoice HJ-1051 (£5,760.00). Could you reissue it with PO 7781 so we can pay it on the next run? Thanks",
        "Hi, your invoice HJ-1051 for £5,760.00 has no PO number. Please add PO 7781 and send it again so that we can pay it.",
        "Could you re-issue your invoice HJ-1051 (£5,760.00) with our PO 7781 on it? Thanks",
    ],
)
def test_a_customer_asking_for_your_invoice_again_is_no_bill(drop, bills, body):  # noqa: F811
    email = drop("Query on HJ-1051", body, sender=KESTREL)
    assert email.category != DocumentType.AP_INVOICE and email.id not in bills(), (email.category, email.flags)
    assert tasks(email) and not any(task.startswith("Code and enter") for task in tasks(email))


def test_a_vendor_who_says_so_we_can_send_the_order_still_brings_a_bill(drop, bills):  # noqa: F811
    email = drop("Invoice 7719", "Attached is our invoice 7719 for £386.00, due 30 April. Please pay so we can release your order.", sender=VENDOR)
    assert email.category == DocumentType.AP_INVOICE and email.id in bills()


@pytest.mark.parametrize(
    ("said", "sent", "day"),
    [
        ("Can you chase Kestrel Homes for the retention before the bank holiday?", "2027-03-23", "2027-03-25"),  # Good Friday
        ("Please get the VAT figures to me before the bank holiday weekend.", "2027-04-28", "2027-04-30"),
        ("Can you pay the subcontractors before the Easter break?", "2027-03-23", "2027-03-25"),
        ("Please send me the timesheets before the August bank holiday.", "2027-08-24", "2027-08-27"),
        ("Can you file it before the bank holiday?", "2027-12-20", "2027-12-24"),
        ("Can you post these before the bank holiday?", "2027-10-05", None),  # none near in the UK: no day is made up
    ],
)
def test_before_the_bank_holiday_is_the_last_working_day_before_it(said, sent, day):
    assert asked_by(said, as_of=date.fromisoformat(sent)) == day


def test_the_task_for_it_has_the_day(drop):  # noqa: F811
    email = drop("Retention", "Can you chase Kestrel Homes for the retention on the Meadow job before the bank holiday?", sender="Laura Grant <laura@harborpointgroup.com>", day=21)
    assert [item.due_date for item in email.actions] == ["2026-12-24"]


@pytest.mark.parametrize(
    ("subject", "body", "sender"),
    [
        ("Direct Debit reminder", "Reminder: £642.18 will be collected by Direct Debit tomorrow.", "Severn Energy <billing@severnenergy.co.uk>"),
        ("Your electricity bill", "Your bill for February is £642.18 including VAT. We will collect it by Direct Debit on 1 April. There is nothing you need to do.", "Severn Energy <billing@severnenergy.co.uk>"),
        ("Direct Debit advance notice", "We will take £88.40 from your account by Direct Debit on or after 6 April.", "Wessex Water <ebill@wessexwater.co.uk>"),
        ("Business rates 2027/28", "Your business rates bill for 2027/28 is £9,600.00, payable in 10 monthly instalments of £960.00 by Direct Debit starting 1 April.", "Poole Council <rates@poole.example.gov.uk>"),
    ],
)
def test_a_direct_debit_notice_asks_nothing_of_you(drop, bills, subject, body, sender):  # noqa: F811
    email = drop(subject, body, sender=sender)
    assert email.id not in bills() and tasks(email) == [], (email.category, email.flags, tasks(email))


def test_a_direct_debit_that_failed_is_still_yours(drop):  # noqa: F811
    email = drop("Direct Debit failed", "We could not collect £88.40 by Direct Debit. Please pay by 30 December.", sender="Wessex Water <ebill@wessexwater.co.uk>")
    assert tasks(email)


def test_no_action_for_you_is_no_task(drop):  # noqa: F811
    email = drop("Drawings", "Hi Dana, the revised drawings are on their way to Tom. No action for you. Happy Christmas!", sender="Nadia Brown <nadia@meadowarchitects.co.uk>")
    assert tasks(email) == []


@pytest.mark.parametrize(
    ("zone", "typed", "read"),
    [
        ("Europe/London", "What's due by 03/04/2027?", "What's due by 3 April 2027?"),
        ("Europe/London", "bills due before 1/4", "bills due before 1 April"),
        ("America/Toronto", "What's due by 03/04/2027?", "What's due by 03/04/2027?"),
        ("Europe/London", "What is invoice 3/4 about?", "What is invoice 3/4 about?"),
    ],
)
def test_a_date_typed_to_the_chat_is_read_day_first_in_the_uk(zone, typed, read):
    assert asked.day_first_dates(typed, zone) == read


@pytest.mark.parametrize(
    "body",
    [
        "Dana, set up the pay run for Friday please, include anything due up to 8 January.",
        "Dana, run the payroll for Friday please.",
    ],
)
def test_a_colleague_who_says_do_it_please_gives_you_a_task(drop, body):  # noqa: F811
    email = drop("Pay run", body, sender="Laura Grant <laura@harborpointgroup.com>")
    assert tasks(email) and email.folder == "important", (email.category, email.flags)


@pytest.mark.parametrize(
    ("body", "day"),
    [
        ("Your PAYE payment of £3,210.55 for month 12 must reach us by 22 January 2027.", "2027-01-22"),
        ("Your pension contributions of £880.00 must be received by 22nd January.", "2027-01-22"),
    ],
)
def test_a_day_written_day_first_is_the_day_to_pay_by(drop, body, day):  # noqa: F811
    email = drop("Payment reminder", body, sender="HMRC <no-reply@tax.service.gov.example>")
    assert [item.due_date for item in email.actions] == [day], (email.category, email.flags, tasks(email))
