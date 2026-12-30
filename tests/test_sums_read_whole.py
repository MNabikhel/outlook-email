"""A sum with a space or an apostrophe between its thousands is read whole, or not at all: never a part of it."""

from datetime import date

import pytest

from controller_inbox import money, plain_bills
from controller_inbox.extract import extract_fields

SENT = date(2026, 12, 30)


def _listed(text):
    return extract_fields(text, as_of=SENT).amounts


def _in_words(text):
    bill = plain_bills.in_mail("Hello", f"{text}\nPlease pay.", colleague=False, as_of=SENT)
    return bill and bill.amount


@pytest.mark.parametrize(
    "text, amount",
    [
        ("Total CHF 4'500.00 due 2027-01-20", 4500),
        ("Total CHF 4\u2019500.00 due 2027-01-20", 4500),
        ("Total $4'500.00 due", 4500),
        ("Total $3'200 due", 3200),
        ("Total $3 200 due Jan 9th", 3200),
        ("Total $3 200.00 due Jan 9th", 3200),
        ("Total: $12 500", 12500),
        ("Total $4 500.50 is due", 4500.5),
        ("Balance due $1 250 000", 1250000),
        ("Total CHF 4 500.00 due", 4500),
        ("Total: $4 500.00 (incl. VAT)", 4500),
        ("Amount due: 1 250.00", 1250),
        ("Total: 12 500.00", 12500),
        ("You owe 4 500.00 CHF", 4500),
        ("Amount due: 1\u2019250.50", 1250.5),
    ],
)
def test_the_whole_sum_is_read(text, amount):
    assert _listed(text) == [amount]
    assert _in_words(text) == amount


@pytest.mark.parametrize(
    "text",
    [
        "Flyers $3 200.",  # 200 at $3, or $3,200
        "Total $1,200 000 due",
        "Total $1 ,200 due",
        "Total $ 3, 200.00 due",
        "Total $5k due",
        "Total $2 million",
        "Total 4'500 due",
    ],
)
def test_no_part_of_a_sum_that_cannot_be_read_whole(text):
    assert _listed(text) == []
    assert _in_words(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "Suite 3 200 units",
        "$3 200 pcs",
        "Order: 2 $425 each",
        "Widgets $3 200 $600.00",
        "Price $3 200.00 $600.00",
        "Total 3 200.00",  # a count of 3 and a total of 200.00, as likely as not
        "Please send it to $450 101 Elm Street",
        "Paid $5, 100 units",
        "Due Jan 9 2027, $40.00",
        "Invoice $425 2027-01-20",
    ],
)
def test_a_number_beside_a_sum_is_left_as_it_is(text):
    assert money.with_commas(text) == text


def test_a_sum_worked_out_on_one_line_is_read_whole():
    assert _listed("3 x $400 = $1 200 total") == [400, 1200]
    assert _listed("Deposit $1 000 and balance $2 500 due Jan 20") == [1000, 2500]
