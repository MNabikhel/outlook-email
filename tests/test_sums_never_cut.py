"""A sum written with a space between its thousands and with its cents ("USD 1 250.00") is read whole where one sum is meant,
and where it may be a count and a sum, no part of it is shown as the amount."""

from datetime import date

import pytest

from controller_inbox import money, plain_bills
from controller_inbox.extract import extract_fields
from test_plain_bills import drop, eml, rows

SENT = date(2026, 12, 30)


@pytest.mark.parametrize(
    "words, amount",
    [
        ("Amount due: USD 1 250.00", 1250),
        ("Amount due USD 1 250.00", 1250),
        ("Total due: $ 1 250.00", 1250),
        ("Total due: 1 250.00 USD", 1250),
        ("Amount due: 12 480.00", 12480),
        ("Amount due: 1 250 000.00", 1250000),
        ("Amount due: CAD 12 480.00", 12480),
        ("Total: ZAR 12 480.00", 12480),
        ("Total due: R 12 480.00", 12480),
        ("Total due £1 250.00", 1250),
        ("Amount due: $1, 250.00", 1250),
        ("Amount due (USD): 1 250.00", 1250),
        ("Amount due\n1 250.00", 1250),
        ("Balance due USD 1 250", 1250),
        ("Please pay USD 1 250.00 by January 20.", 1250),
        ("Subtotal USD 1 000.00\nVAT USD 250.00\nAmount due USD 1 250.00", 1250),
    ],
)
def test_a_sum_with_a_space_and_cents_is_read_whole(store, settings, words, amount):
    drop(store, settings, eml("Invoice 9001", f"Invoice number: 9001\nDue date: 01/20/2027\n{words}\n"))
    [bill] = rows(store, settings)
    assert bill["amount"] == amount and bill["counted"]
    said = plain_bills.in_mail("Hello", f"{words}\nPlease pay.", colleague=False, as_of=SENT)
    assert said and said.amount == amount


@pytest.mark.parametrize(
    "words",
    ["Total: $24 960.00", "Total: 24 960.00", "Total: 1 250.00 USD", "Total $3 200.00", "Subtotal: 1 000.00\nTax: 250.00\nTotal: 1 250.00"],
)
def test_where_it_may_be_a_count_and_a_sum_no_part_is_shown(store, settings, words):
    drop(store, settings, eml("Invoice 9001", f"Invoice number: 9001\nDue date: 01/20/2027\n{words}\n"))
    [bill] = rows(store, settings)
    assert bill["amount"] is None and "Couldn't tell which figure is its total" in bill["note"]
    assert plain_bills.amount_owed(f"{words}\nPlease pay.") is None


@pytest.mark.parametrize(
    "text",
    [
        "Amount due 30 450.00 60 200.00",  # an aging's columns
        "Cleaning visit $75 150.00",
        "Unit price USD 75 150.00",
        "Total 3 200.00\nWidgets 3 200.00",
        "Amount due by 30 250.00",
        "Invoice 30 450.00",
    ],
)
def test_two_figures_beside_each_other_stay_two(text):
    assert money.with_commas(text) == text


def test_a_total_printed_again_is_still_read():
    fields = extract_fields("Invoice number: 9001\nWidgets 200.00\nTotal due: $200.00\nTotal 3 200.00", as_of=SENT)
    assert fields.payable == 200


def test_a_pdf_reads_it_whole_too(store, settings):
    page = "INVOICE\nInvoice number: 9001\nDue date: 01/20/2027\nAmount due: USD 1 250.00"
    drop(store, settings, eml("Invoice 9001", "Attached.", files=[("i.pdf", page)]))
    assert [bill["amount"] for bill in rows(store, settings)] == [1250]


@pytest.mark.parametrize("piece", ["Amount due 1 250", "total 1 250.00 ", "1 250.00 ", "total ", "please pay 9 999 ", "invoice for ", "qty amount 1 250.00 ", "Total: $1 250 ", "total is "])
def test_a_long_text_is_read_quickly(piece):
    import time

    text = piece * (200_000 // len(piece))
    start = time.process_time()
    money.cut_sums(money.with_commas(text))
    assert time.process_time() - start < 3


@pytest.mark.parametrize(
    "words",
    ["Your balance is 1 250.00 USD.", "The total is USD 1 250.00", "Your bill comes to $1 250.00", "Total USD: 1 250.00", "Amount (USD) 1 250.00", "Net due: 1 250.00"],
)
def test_other_ways_of_naming_the_sum_are_read_whole_too(store, settings, words):
    drop(store, settings, eml("Invoice 9001", f"Invoice number: 9001\nDue date: 01/20/2027\n{words}\n"))
    assert [bill["amount"] for bill in rows(store, settings)] == [1250]


@pytest.mark.parametrize(
    "words",
    [
        "Net due 30 450.00",  # its terms, or one sum
        "Total: $ 1 250",
        # Its lines have figures of their own, or the count is printed again: none of them stands for the total.
        "Description Amount\nBoxes 1 250.00\nTape 2 500.00\nTotal 3 750.00",
        "Description  Qty  Amount\nPaper  120  500.00\nTotal 120 500.00",
    ],
)
def test_no_other_figure_stands_for_a_total_that_cant_be_told(store, settings, words):
    drop(store, settings, eml("Invoice 9001", f"Invoice number: 9001\nDue date: 01/20/2027\n{words}\n"))
    [bill] = rows(store, settings)
    assert bill["amount"] is None and "Couldn't tell which figure is its total" in bill["note"]


@pytest.mark.parametrize("total", ["Total due 5 300.00", "Total 5 300.00"])
def test_a_count_under_its_heading_is_no_part_of_the_sum(store, settings, total):
    """As a scan prints it: "Qty Amount" over "Total due 5 300.00" is five and 300.00."""
    page = f"INVOICE\nInvoice number: 9001\nDue date: 01/20/2027\nItem Qty Amount\nWidgets 3 200.00\nPens 2 100.00\n{total}"
    drop(store, settings, eml("Invoice 9001", "Attached.", files=[("i.pdf", page)]))
    assert [bill["amount"] for bill in rows(store, settings)] == [300]


@pytest.mark.parametrize("words", ["Total: $12 500.00", "Total: 24 960.00", "Total: $12 500"])
def test_a_bill_in_plain_words_stays_a_bill_when_its_total_cant_be_told(store, settings, words):
    drop(store, settings, eml("Job finished", f"Hi Pat,\n\nThe job is finished. {words}\n\nPlease send payment.\n\nLou"))
    [bill] = rows(store, settings)
    assert bill["amount"] is None and "Couldn't tell which figure is its total" in bill["note"]
