"""A UK bookkeeper's mornings: customers' queries about your own invoices, UK bank holidays and written days."""

from __future__ import annotations

from datetime import date

import pytest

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
