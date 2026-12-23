"""The second look at the UK mornings: what broke in them."""

from __future__ import annotations

from datetime import date

import pytest


from controller_inbox import asked, mail_words
from controller_inbox.models import DocumentType
from controller_inbox.the_day import the_day

from test_mail_kinds import VENDOR, bills, drop, tasks  # noqa: F401


def test_bills_to_pay_opens_when_one_bill_has_several_copies_and_versions(drop, bills):  # noqa: F811
    for subject, body in [
        ("Invoice 55 overdue", "Your invoice 55 for £500.00 is now overdue. We have no PO number on your order. Can you send it so we can close this out? Please pay."),
        ("Invoice 55", "Your invoice INV-55 (£500.00) was due on 1 December and remains unpaid. We cannot find a PO number on file for your order; could you let us have it with your payment? Please pay."),
        ("Invoice INV-55", "Hi, the invoice for your order PO 7781 is attached: INV-55, £500.00, due 30 December. Let us know if there is no PO number on your copy. Please pay."),
        ("Overdue account", "Your invoice 55 (£500.00) is overdue. We were asked for a PO: there is a missing PO on our side, so we have re-sent your invoice with your PO 7781. Kindly settle. Please pay."),
    ]:
        drop(subject, body, sender=VENDOR)
    assert bills()


@pytest.mark.parametrize(
    "body",
    [
        "Your invoice 55 for £500.00 is now overdue. We have no PO number on your order. Can you send it so we can close this out?",
        "Your invoice 55 for £500.00 is overdue. There is no PO number on it, please confirm the PO and arrange payment.",
        "Your invoice INV-55 (£500.00) was due on 1 December and remains unpaid. We cannot find a PO number on file for your order; could you let us have it with your payment?",
        "Your invoice 55 (£500.00) is overdue. There was a missing PO on our side, so we have added your PO 7781. Kindly settle.",
        "We will re-send with the PO number if that helps. Your invoice 55 for £500.00 is now overdue.",
        "Please send us the PO number for invoice 55, payment of £500.00 is overdue.",
    ],
)
def test_a_supplier_who_wants_a_po_number_and_their_money_stays_on_bills(drop, bills, body):  # noqa: F811
    email = drop("Invoice 55", body, sender=VENDOR)
    assert email.category == DocumentType.AP_INVOICE and email.id in bills(), (email.category, tasks(email))


@pytest.mark.parametrize(
    ("said", "sent", "day"),
    [
        ("Can you chase it before the bank holiday Monday?", "2027-04-28", "2027-04-30"),
        ("Please pay it before the bank holiday on Monday 3 May.", "2027-04-28", "2027-04-30"),
        ("Can you do it before the Good Friday bank holiday?", "2027-03-22", "2027-03-25"),
        ("Can you do it before the Spring bank holiday?", "2027-05-20", "2027-05-28"),
        ("Can you do it before the summer bank holiday?", "2027-08-24", "2027-08-27"),
        ("Can you do it before the New Year bank holiday?", "2027-12-29", "2027-12-31"),
        ("I sent it before the bank holiday.", "2027-05-12", None),
        ("We paid them before the bank holiday.", "2027-12-29", None),
        ("Can you make sure it is paid before the bank holiday?", "2027-05-25", "2027-05-28"),
    ],
)
def test_the_day_before_a_bank_holiday_that_is_named(said, sent, day):
    assert the_day(said, as_of=date.fromisoformat(sent)) == day


@pytest.mark.parametrize(
    "body",
    [
        "Your payment of £88.40 will be taken by Direct Debit again on 6 January. The first attempt was returned unpaid.",
        "Your Direct Debit for £88.40 was returned unpaid. We will collect £88.40 by Direct Debit on 6 January, plus a £12 charge.",
        "We will take £88.40 by Direct Debit on 6 April. Please check your bank details are up to date and confirm them by 30 March.",
    ],
)
def test_a_direct_debit_that_bounced_or_wants_something_of_you_is_still_yours(drop, body):  # noqa: F811
    email = drop("Direct Debit", body, sender="Severn Energy <billing@severnenergy.co.uk>")
    assert tasks(email), (email.category, email.flags)


@pytest.mark.parametrize("typed", ["Who sent the offer of 1/2 price toner?", "What did we order of 3/4 inch pipe?"])
def test_a_fraction_typed_to_the_chat_in_the_uk_is_not_a_date(typed):
    assert asked.day_first_dates(typed, "Europe/London") == typed


def test_a_version_number_before_a_month_is_no_day():
    assert mail_words.duty_day("The licence is due, see the version 2.5 May release notes.", as_of=date(2027, 3, 10)) is None
    assert mail_words.duty_day("The licence is due 5 May.", as_of=date(2027, 3, 10)) == "2027-05-05"
