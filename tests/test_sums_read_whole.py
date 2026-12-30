"""A sum with a space or an apostrophe between its thousands is read whole, or not at all: never a part of it."""

from datetime import date

import pytest

from controller_inbox import invoices, money, plain_bills
from controller_inbox.extract import extract_fields
from test_plain_bills import drop, eml, rows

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


@pytest.mark.parametrize(
    "body",
    [
        "Hi, please pay us $5k by January 8 for the December retainer. Thanks, Lou",
        "The balance of $12k is due January 8. Please send payment.",
        "You owe us $2 million, due January 8.",
        "Total $1,200 000 due. Please pay.",
        "Total $1 ,200 due. Please pay.",
        "Please pay $3, 200.00 by January 8.",
        "Please pay us $3 200.",
        "Widgets $3 200.00\nPlease pay.",
    ],
)
def test_a_bill_whose_sum_is_cut_short_is_listed_with_no_sum(body):
    bill = plain_bills.in_mail("Hello", body, colleague=False, as_of=SENT)
    assert bill is not None and bill.amount is None
    fields = plain_bills.with_bill(extract_fields(body, as_of=SENT), bill, body, as_of=SENT)
    assert fields.primary_amount is None


def test_a_bill_whose_sum_is_cut_short_is_on_the_bills_page(store, settings):
    drop(store, settings, eml("Hello", "Hi, please pay us $5k by January 8 for the December retainer. Thanks, Lou"), eml("Hi", "The balance of $12k is due January 8. Please send payment.", n=1))
    assert [bill["amount"] for bill in rows(store, settings)] == [None, None]


def test_a_file_whose_sum_is_cut_short_is_still_a_bill():
    bill = plain_bills.of_paper("Bill", "Bill's attached, please pay.", "bill.pdf", "Retainer\nBalance due $5k\nMake check to Varga")
    assert bill is not None and bill.amount is None


def test_a_sum_read_whole_beside_one_cut_short_stands():
    assert _in_words("Balance due $400. Our fund passed $2 million.") == 400


@pytest.mark.parametrize(
    "text",
    [
        "Cleaning visit $75 150.00",
        "Two visits for $75 150.00",
    ],
)
def test_a_count_or_rate_is_not_joined_to_the_amount(text):
    assert money.with_commas(text) == text


@pytest.mark.parametrize("text", ["Hi,\n\n$12 500.00 is due.", "Widgets $3 200.00", "Total: 8 680.00", "Total: 8 680.00 for 8 hours."])
def test_an_unnamed_figure_that_may_be_one_sum_gives_no_part(text):
    assert money.UNREAD in money.with_commas(text)


@pytest.mark.parametrize("text, amount", [("$12 500.00", 12500), ("($3 200.00)", -3200)])
def test_a_figure_by_itself_is_one_sum(text, amount):
    assert money.parse_amount(text) == amount


def test_hours_before_a_total_are_not_joined_to_it():
    for text in ("Total: 8 680.00", "Total: 8 680.00 for 8 hours. $680.00 due."):
        bill = plain_bills.in_mail("Hello", f"{text}\nPlease pay.", colleague=False, as_of=SENT)
        assert bill is None or bill.amount is None


def test_an_invoice_email_gives_no_other_figure_for_a_sum_cut_short():
    body = "Invoice 4471. Total $5k due. We had your $200.00 deposit and the $30.00 for shipping."
    fields = invoices.of_words(extract_fields(body, as_of=SENT), "Invoice 4471", body, SENT)
    assert fields.primary_amount is None
