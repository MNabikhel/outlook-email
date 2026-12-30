"""A sum with a space or an apostrophe between its thousands is read whole where it is one sum for certain."""

from datetime import date

import pytest

from controller_inbox import money, plain_bills
from controller_inbox.extract import extract_fields
from test_plain_bills import drop, eml, rows

SENT = date(2026, 12, 30)


@pytest.mark.parametrize(
    "text, amount",
    [
        ("Total CHF 4'500.00 due 2027-01-20", 4500),
        ("Total CHF 4\u2019500.00 due 2027-01-20", 4500),
        ("Total $4'500.00 due", 4500),
        ("Total $3'200 due", 3200),
        ("Total $3 200 due Jan 9th", 3200),
        ("Total: $12 500 USD", 12500),
        ("Balance due $1 250 000.", 1250000),
        ("You owe us $4 500 by January 8", 4500),
    ],
)
def test_the_whole_sum_is_read(text, amount):
    assert extract_fields(text, as_of=SENT).amounts == [amount]
    bill = plain_bills.in_mail("Hello", f"{text}\nPlease pay.", colleague=False, as_of=SENT)
    assert bill and bill.amount == amount


@pytest.mark.parametrize(
    "text",
    [
        "Total: $24 960.00",  # 24 hours and 960.00, as likely as not
        "Total: 24 960.00",
        "Total 3 200.00",
        "Total $3 200 pcs",
        "Total $3 200 $600",
        "Total $3 200.00",
        "Total $450 300",  # an amount and a count, from a table's two columns
        "Balance: $450 300\nThank you",
        "Subtotal $3 200 units",
        "Flyers $3 200",
        "Cleaning visit $75 150.00",
        "Suite 3 200 units",
        "Please send it to $450 101 Elm Street",
        "Order: 2 $425 each",
        "A board 4'500 long",
    ],
)
def test_a_number_beside_a_sum_is_left_as_it_is(text):
    assert money.with_commas(text) == text


@pytest.mark.parametrize("beside", ["Our bond covers $1M per job.", "Win $5k in our referral draw!", "Ask about financing up to $50k."])
def test_a_bill_keeps_its_sum_beside_a_round_one_in_the_signature(store, settings, beside):
    drop(store, settings, eml("Invoice VT-2041", f"Invoice VT-2041 for $425.00 is ready. Please pay.\n\nThanks, Lou\n{beside}"))
    assert [bill["amount"] for bill in rows(store, settings)] == [425.0]


def test_a_sum_in_thousands_is_still_a_bill(store, settings):
    drop(store, settings, eml("Hello", "Hi, please pay us $5k by January 8 for the December retainer. Thanks, Lou"))
    assert len(rows(store, settings)) == 1


@pytest.mark.parametrize("piece", ["Total $3 200 ", "total $", "$3 200", "4'500", "balance ", "you owe us ", "1 000 "])
def test_a_long_text_is_read_quickly(piece):
    import time

    start = time.process_time()
    money.with_commas(piece * (200_000 // len(piece)))
    assert time.process_time() - start < 3


def test_a_bill_kept_with_a_cut_off_sum_is_put_right_when_read_again(store, settings):
    from controller_inbox import teach

    drop(store, settings, eml("Hello", "Hi, you owe us $4 500 by January 8. Please pay.\nThanks, Lou"))
    [email] = store.list_emails()
    email.extracted.payable, email.extracted.amounts = 4.0, [4.0]  # as the version before kept it
    assert teach.email_read_again(email, SENT).payable == 4500
