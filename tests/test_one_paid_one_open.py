"""An email that says one invoice is paid and another is still open: the open one is the bill, with its own number and day."""

from datetime import date

import pytest

from controller_inbox import mail_words
from test_plain_bills import drop, eml, rows

PAID = "Invoice 3301\nTotal: $108.00\nPAID"
OPEN = "Invoice 3309\nTotal due: $216.00\nDue date: 10/15/2026"
THIRD = "Invoice 3310\nTotal due: $50.00\nDue date: 10/20/2026"


def shown(store, settings, body):
    drop(store, settings, eml("Invoices", body))
    return [(bill["invoice"], bill["amount"], bill["due"]) for bill in rows(store, settings, today=date(2026, 9, 22))]


@pytest.mark.parametrize(
    "body",
    [
        "Invoice 3301 for $108.00 has been paid, thank you. Invoice 3309 for $216.00 is due October 15, 2026.",
        "Invoice 3301 for $108.00 has been paid, thank you.\nInvoice 3309 for $216.00 is due October 15, 2026.",
        "Invoice 3301 was paid on 9/2, thank you. Invoice 3309 for $216.00 is due October 15, 2026.",
        "Invoice 3301\nAmount: $108.00\nPaid 09/02/2026, thank you\n\n" + OPEN,
        f"{PAID}\n\n{OPEN}",
        f"{PAID}\n{OPEN}",
        f"{OPEN}\n\n{PAID}",
        f"{PAID} 09/02/2026\n\n{OPEN}",
        PAID.replace("PAID", "PAID IN FULL") + f"\n\n{OPEN}",
        PAID.replace("PAID", "Paid by check 1042") + f"\n\n{OPEN}",
        PAID.replace("PAID", "Status: Paid") + f"\n\n{OPEN}",
    ],
)
def test_the_open_one_is_the_bill_with_its_own_number(store, settings, body):
    assert shown(store, settings, body) == [("3309", 216, "2026-10-15")]


def test_the_two_that_are_open_beside_a_paid_one_are_both_bills(store, settings):
    assert shown(store, settings, f"{PAID}\n\n{OPEN}\n\n{THIRD}") == [("3309", 216, "2026-10-15"), ("3310", 50, "2026-10-20")]


@pytest.mark.parametrize("body", [PAID, f"{PAID}\n\n{PAID.replace('3301', '3302')}", f"{OPEN}\n\n{PAID.replace(chr(10) + 'PAID', '')}\n\nPAID"])
def test_where_all_are_paid_there_is_no_bill(store, settings, body):
    assert mail_words.stamped_paid(body) and shown(store, settings, body) == []


def test_a_payment_on_account_settles_nothing(store, settings):
    [*_, last] = shown(store, settings, f"Invoice 3301\nTotal: $108.00\nPaid $50.00 on account\n\n{OPEN}")
    assert last[0] != "3301" or last[1] != 216


@pytest.mark.parametrize(
    "words",
    ["*** PAID ***", "Paid: 09/02/2026", "Paid date: 09/02/2026", "Date paid: 09/02/2026", "Paid: yes", "This invoice has been paid", "Payment received 09/02/2026", "Will be paid by check"],
)
def test_other_ways_of_saying_so_never_put_the_paid_ones_number_beside_the_others_sum(store, settings, words):
    assert shown(store, settings, f"{PAID.replace('PAID', words)}\n\n{OPEN}") == [("3309", 216, "2026-10-15")]


@pytest.mark.parametrize("words", ["Unpaid", "Not yet paid", "Status: Open", "Status: Unpaid", "This invoice is unpaid"])
def test_one_that_is_said_to_be_open_is_a_bill_beside_the_next(store, settings, words):
    assert sorted(shown(store, settings, f"{PAID.replace('PAID', words)}\n\n{OPEN}")) == [("3301", 108, ""), ("3309", 216, "2026-10-15")]


@pytest.mark.parametrize("first", ["Payment of $108.00 for invoice 3301 was received.", "Invoice 3301 was never paid."])
def test_a_sum_keeps_the_number_of_its_own_sentence(store, settings, first):
    assert shown(store, settings, f"{first} Invoice 3309 for $216.00 is due October 15, 2026.") == [("3309", 216, "2026-10-15")]
