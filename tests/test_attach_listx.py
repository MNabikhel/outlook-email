"""Bills that must stay listed, and what a bill has to say for itself (made-up data)."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox import bills, who_owes
from controller_inbox.extract import extract_fields
from test_bills import _bill, _groups, _note, _original

TODAY = date(2026, 12, 23)


@pytest.mark.parametrize(
    "body",
    [
        "HP-100 should be paid. I will confirm it is paid on Friday.",
        "I will confirm HP-100 is paid.",
        "I'll check that HP-100 has been paid.",
        "HP-100 is paid on Friday.",
        "FYI invoice HP-100 is paid Friday.",
        "HP-100 gets paid Friday.",
        "Once it's paid I will tell Ann. HP-100",
        "HP-100 will be paid tomorrow.",
        "HP-100 should have been paid.",
        "Please make sure HP-100 is paid.",
    ],
)
def test_a_colleagues_word_that_it_is_to_be_paid_keeps_the_bill(store, settings, body):
    settings.mailbox = "dana@ourco.example"
    _note(store, settings, body)
    _original(store, settings)
    assert not bills._says_paid(store, store.get_emails(["note"])["note"], ("ourco.example",))
    assert not who_owes.settled("RE: Invoice HP-100", body)


@pytest.mark.parametrize(
    "body",
    [
        "HP-100 was paid on Friday.",
        "Invoice HP-100 has been paid, I will send the remittance.",
        "I can confirm HP-100 is paid.",
        "HP-100 is paid.",
        "I checked and HP-100 has been paid.",
    ],
)
def test_a_colleagues_word_that_it_is_paid_still_counts(store, settings, body):
    settings.mailbox = "dana@ourco.example"
    _note(store, settings, body)
    _original(store, settings)
    assert bills._says_paid(store, store.get_emails(["note"])["note"], ("ourco.example",))


def _bills(store, settings):
    return {bill["id"]: bill for group in _groups(store, settings)[0]["groups"] for bill in group["bills"]}


@pytest.mark.parametrize("first, second, said", [("2027-01-20", "2027-01-05", True), ("2027-01-05", "2027-01-20", False), ("2027-01-05", "2027-01-05", False)])
def test_an_earlier_day_on_a_later_copy_is_said(store, settings, first, second, said):
    _bill(store, settings, "HB-77", f"Amount due: $450.00\nDue date: {first}", days=3)
    _bill(store, settings, "HB-77", f"Amount due: $450.00\nDue date: {second}", days=1)
    counted = [bill for bill in _bills(store, settings).values() if bill["counted"]]
    assert len(counted) == 1 and counted[0]["due"] == first
    assert ("earlier due day, Jan 5" in counted[0]["note"]) is said


TWO_DAYS = "Invoice number: HB-78\nAmount due: $450.00\nDue date: January 20, 2027\nThank you\nDue date: January 5, 2027"


def _only_note(store, settings, body):
    _bill(store, settings, "HB-78", body, days=1)
    (bill,) = _bills(store, settings).values()
    return bill["note"]


def test_two_due_dates_on_one_bill_are_said(store, settings):
    assert "two due days, Jan 5 and Jan 20" in _only_note(store, settings, TWO_DAYS)


@pytest.mark.parametrize(
    "body",
    [
        TWO_DAYS + "\nPayable in two instalments.",
        TWO_DAYS + "\n2% discount if paid early.",
        TWO_DAYS.replace("January 5", "January 20"),
        TWO_DAYS.replace("\nDue date: January 5", "\nOriginal due date: January 5"),
    ],
)
def test_instalments_discounts_and_the_same_day_twice_get_no_note(store, settings, body):
    assert "two due days" not in _only_note(store, settings, body)


def _read(text):
    return extract_fields(text, as_of=TODAY)


@pytest.mark.parametrize("text", ["2 100 200,00 €", "Conseil 2 100 200,00 €", "Services\n2 100 200,00 €"])
def test_a_figure_that_may_start_with_a_quantity_gives_no_amount(text):
    assert _read(text).amounts == []


@pytest.mark.parametrize(
    "text, amount",
    [("Total 2 100 200,00 €", 2100200.0), ("Montant à payer : 2 100 200,00 €", 2100200.0), ("Total TTC\n2 100 200,00 €", 2100200.0), ("Conseil 3 500,00 €", 3500.0)],
)
def test_a_large_sum_by_its_name_still_reads(text, amount):
    assert amount in _read(text).amounts


@pytest.mark.parametrize(
    "text",
    ["Total 3 500 €", "Total 3 500 EUR", "Total TTC : 3 500 €", "Montant total\n3 500 €", "Total TTC | 3 500 €", "Net à payer 3 500 EUR"],
)
def test_a_total_without_cents_is_read(text):
    assert _read(text).amounts == [3500.0]


@pytest.mark.parametrize("text", ["Total 3 500 pcs", "Commande de 3 500 €uros en stock", "Qty Price Total\n3 500 €", "Lot 3 500 €"])
def test_other_figures_without_cents_are_left(text):
    assert 3500.0 not in _read(text).amounts


@pytest.mark.parametrize(
    "text",
    [
        "Invoice Date | Due Date\n12/01/2026 | Dec 15\nTotal: $50.00",
        "Invoice Date    Due Date\n12/01/2026    Dec 15\nInvoice INV-5\nTotal: $50.00",
        "Invoice Date\tDue Date\nDecember 1, 2026\tDecember 15\nTotal $50.00",
    ],
)
def test_the_day_under_a_heading_goes_by_the_invoice_date_beside_it(text):
    assert _read(text).due_dates == ["2026-12-15"]
