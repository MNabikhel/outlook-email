"""A table of open invoices in an email: what is left of each is what is to pay, and an invoice's number is no money."""

from dataclasses import replace
from datetime import date

import pytest

from controller_inbox import bills_in_blocks, plain_bills, teach
from helpers import in_time
from test_plain_bills import drop, eml, rows

SENT = date(2026, 9, 22)
SAID = "Hi,\n\nThese are still open, please pay:\n\n{}\n\nThanks\nLou"
OPEN = [
    ["Invoice", "Amount", "Balance", "Due"],
    ["3301", "$4,480.00", "$480.00", "09/30/2026"],
    ["3309", "$2,275.00", "$2,275.00", "10/15/2026"],
]


def table(lines, apart):
    return "\n".join(apart.join(cell.ljust(12) if apart == "  " else cell for cell in line).rstrip() for line in lines)


def shown(store, settings, body):
    drop(store, settings, eml("Open invoices", SAID.format(body)))
    return [(bill["invoice"], bill["amount"], bill["due"]) for bill in rows(store, settings)]


@pytest.mark.parametrize("apart", ["  ", "\t", " | "])
def test_what_is_left_of_each_is_what_is_to_pay(store, settings, apart):
    assert shown(store, settings, table(OPEN, apart)) == [("3301", 480, "2026-09-30"), ("3309", 2275, "2026-10-15")]


def test_with_a_date_a_paid_column_and_a_total_line(store, settings):
    lines = [
        ["Invoice", "Date", "Amount", "Paid", "Balance due"],
        ["3301", "09/01/2026", "$4,480.00", "$4,000.00", "$480.00"],
        ["3309", "09/10/2026", "$2,275.00", "$0.00", "$2,275.00"],
        ["Total", "", "$6,755.00", "$4,000.00", "$2,755.00"],
    ]
    assert [(number, amount) for number, amount, _due in shown(store, settings, table(lines, "\t"))] == [("3301", 480), ("3309", 2275)]


def test_one_row_is_what_is_left_of_it(store, settings):
    [(_number, amount, due)] = shown(store, settings, table(OPEN[:2], "  "))
    assert (amount, due) == (480, "2026-09-30")


def test_the_number_may_stand_in_another_column(store, settings):
    lines = [["Date", "Invoice", "Due", "Amount"], ["09/01/2026", "3301", "09/30/2026", "$4,480.00"], ["09/10/2026", "3309", "10/15/2026", "$2,275.00"]]
    assert shown(store, settings, table(lines, "  ")) == [("3301", 4480, "2026-09-30"), ("3309", 2275, "2026-10-15")]


@pytest.mark.parametrize(
    "lines",
    [
        # More left than it came to, and a row with no balance: nothing is said of each.
        [OPEN[0], ["3301", "$480.00", "$4,480.00", "09/30/2026"], OPEN[2]],
        [OPEN[0], ["3301", "$4,480.00", "", "09/30/2026"], OPEN[2]],
    ],
)
def test_where_it_cant_be_told_no_number_is_money(store, settings, lines):
    text = SAID.format(table(lines, "\t"))
    assert bills_in_blocks.told_apart(text, SENT) == []
    assert plain_bills.amount_owed(text) not in (3301, 3309, 4480)
    drop(store, settings, eml("Open invoices", text))
    assert all(bill["amount"] is None for bill in rows(store, settings))


def test_a_total_that_isnt_what_they_come_to_tells_none_apart():
    assert bills_in_blocks.told_apart(SAID.format(table([*OPEN, ["Total", "$6,755.00", "$2,000.00", ""]], "\t")), SENT) == []


@pytest.mark.parametrize("piece", ["Invoice  Amount  Balance\n", "3301  $1.00  $1.00\n", "Invoice  ", "|", "a | invoice | b\n1 | 2 | 3\n"])
def test_a_long_text_is_read_quickly(piece):
    in_time(lambda size: bills_in_blocks.rows_written_out((piece * (size // len(piece) + 1))[:size]), 12_000, 1)


def test_what_a_statement_calls_the_balance_is_still_what_is_owed():
    table = "Statement as of 12/18/2026\n\nInvoice   Date        Due         Amount\n3391      11/18/2026  12/18/2026  $240.00\n3420      12/02/2026  01/01/2027  $4,910.00\n\nBalance $5,150.00"
    assert plain_bills.amount_said(table) == (5150, "owed")


@pytest.mark.parametrize("said", ["The following invoices are due:", "Please pay the open balances:"])
def test_a_table_that_writes_no_sign_of_a_currency(store, settings, said):
    lines = [["Invoice", "Amount", "Balance"], ["3301", "4,480.00", "480.00"], ["3309", "2,275.00", "2,275.00"]]
    drop(store, settings, eml("Open invoices", f"Hi,\n\n{said}\n\n{table(lines, '  ')}\n\nThanks\nLou"))
    assert [(bill["invoice"], bill["amount"]) for bill in rows(store, settings)] == [("3301", 480), ("3309", 2275)]


def test_a_row_with_nothing_left_is_no_bill_and_the_others_are(store, settings):
    lines = [*OPEN, ["3310", "$90.00", "$0.00", "09/01/2026"]]
    assert shown(store, settings, table(lines, "\t")) == [("3301", 480, "2026-09-30"), ("3309", 2275, "2026-10-15")]


def test_what_is_left_of_one_row_is_never_what_they_all_come_to(store, settings):
    """A statement's rows aren't told apart, and the largest is printed twice: as its amount and as what is left of it."""
    lines = [["Invoice", "Date", "Amount", "Balance"], ["3301", "09/01/2026", "$480.00", "$480.00"], ["3309", "09/05/2026", "$2,275.00", "$2,275.00"]]
    drop(store, settings, eml("Statement", f"Your statement:\n\n{table(lines, '  ')}\n\nPlease pay the open balances."))
    assert [bill["amount"] for bill in rows(store, settings)] == [None]


def test_a_table_nobody_is_asked_to_pay_is_no_bill(store, settings):
    drop(store, settings, eml("Invoices", "We will pay these on Friday:\n\nInvoice  Amount\n3301  480.00\n3309  2,275.00\n"))
    assert rows(store, settings) == []


@pytest.mark.parametrize("said", ["The following invoices are due:", "Please pay the open balances:"])
def test_one_that_an_older_version_stored_with_its_number_as_the_amount_is_mended_unasked(store, settings, said):
    [email] = drop(store, settings, eml("Open invoices", f"Hi,\n\n{said}\n\n{table(OPEN, '  ')}\n\nThanks\nLou"))
    email.extracted = replace(email.extracted, payable=3301.0, amounts=[3301.0, 4480.0, 480.0, 2275.0], invoice_numbers=[], several=0)
    store.upsert_email(email)
    store.set_state("figures_read", "14:all")
    assert [bill["amount"] for bill in rows(store, settings)] == [3301]
    while teach.bills_read_again(store, settings):
        pass
    assert [(bill["invoice"], bill["amount"]) for bill in rows(store, settings)] == [("3301", 480), ("3309", 2275)]


@pytest.mark.parametrize("paid", [("$0.00", "$0.00"), ("", ""), ("-", "-"), ("$100.00", "09/02/2026")])
@pytest.mark.parametrize("over", ["Paid", "Payments", "Credits"])
def test_what_was_paid_alone_beside_the_balance(store, settings, over, paid):
    """More is left than was paid of a bill nobody has paid yet, and nothing or a dash says that too."""
    lines = [["Invoice", over, "Balance due"], ["3301", paid[0], "$900.00"], ["3309", paid[1], "$450.00"]]
    assert [(number, amount) for number, amount, _due in shown(store, settings, table(lines, " | "))] == [("3301", 900), ("3309", 450)]


@pytest.mark.parametrize("sign", ["", "$"])
def test_a_dash_for_nothing_paid_loses_no_row(store, settings, sign):
    lines = [["Invoice", "Amount", "Paid", "Balance"], *([number, f"{sign}{sum_}", "-" if number == "3310" else f"{sign}0.00", f"{sign}{sum_}"] for number, sum_ in (("3301", "900.00"), ("3309", "450.00"), ("3310", "90.00")))]
    assert [(number, amount) for number, amount, _due in shown(store, settings, table(lines, " | "))] == [("3301", 900), ("3309", 450), ("3310", 90)]


@pytest.mark.parametrize("last", [["3310", "90.00", "Yes", "90.00"], ["3310", "90.00", "0.00", "?"], ["3310", "", "", "see note"]])
def test_a_row_that_cant_be_read_leaves_none_of_them_out_unsaid(last):
    """The rows above it became bills of their own, and that one was gone without a word."""
    lines = [["Invoice", "Amount", "Paid", "Balance"], ["3301", "900.00", "0.00", "900.00"], ["3309", "450.00", "0.00", "450.00"], last]
    text = table(lines, " | ")
    assert bills_in_blocks._rows_as_blocks(text) == text
