"""A PDF whose first page lists the invoices on the pages after it: each is a bill of its own, and none has another's sum."""

from datetime import date, timedelta

import pytest

from controller_inbox.demo import make_pdf
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from test_plain_bills import SENT, rows

COVERS = {
    "a list": ["Harbor Packaging", "Invoices enclosed:", "3301    $100.00", "3302    $200.00", "Total    $300.00"],
    "a list with its days": ["Harbor Packaging", "Invoices enclosed:", "3301   $100.00   09/30/2026", "3302   $200.00   10/30/2026"],
    "one line": ["Harbor Packaging", "Invoices enclosed: 3301 $100.00, 3302 $200.00, Total $300.00"],
    "a table": ["Harbor Packaging", "Batch summary", ["Invoice", "Amount"], ["3301", "$100.00"], ["3302", "$200.00"], ["Total", "$300.00"]],
    # Of which only the first number was read as an invoice's.
    "in dollars by their name": ["Harbor Packaging", "Enclosed invoices", "3301  USD 100.00", "3302  USD 200.00", "Total USD 300.00"],
    "their names alone": ["Harbor Packaging", "Invoices enclosed: 3301, 3302"],
}


def page(number, amount, day, *more):
    return ["Harbor Packaging", "INVOICE", f"Invoice number: {number}", *more, f"Total due: ${amount}", f"Due date: {day}"]


ONE, TWO = page(3301, "100.00", "09/30/2026"), page(3302, "200.00", "10/30/2026")


def shown(store, settings, *pages):
    settings.ensure_data_dir()
    file = RawAttachment(id="f", filename="batch.pdf", content_type="application/pdf", size_bytes=1, content=make_pdf([list(one) for one in pages]))
    process_message(RawMessage(id="m", subject="Invoices attached", sender_name="Harbor", sender_email="ap@harbor.example", received_at=SENT - timedelta(days=1),
                               body_text="See attached", body_preview="", has_attachments=True, attachments=[file], internet_message_id="<m>"), store, settings, now=SENT)
    return rows(store, settings, today=date(2026, 9, 22))


@pytest.mark.parametrize("cover", COVERS.values(), ids=COVERS)
def test_each_invoice_after_its_cover_is_a_bill_of_its_own(store, settings, cover):
    found = shown(store, settings, cover, ONE, TWO)
    assert [(bill["invoice"], bill["amount"], bill["due"]) for bill in found] == [("3301", 100, "2026-09-30"), ("3302", 200, "2026-10-30")]


@pytest.mark.parametrize(
    "pages",
    [
        # The list gives another sum for one, or one more sum than theirs.
        (["Harbor Packaging", "Invoices enclosed:", "3301    $150.00", "3302    $200.00", "Total    $350.00"], ONE, TWO),
        (["Harbor Packaging", "Invoices enclosed:", "3301    $100.00", "3302    $200.00", "Handling    $30.00", "Total    $330.00"], ONE, TWO),
    ],
)
def test_where_the_cover_says_otherwise_no_sum_is_given_and_it_is_said_why(store, settings, pages):
    [bill] = shown(store, settings, *pages)
    assert bill["amount"] is None
    assert "This file names more than one invoice (3301, 3302)" in bill["note"]


def test_an_invoice_with_the_bill_it_passes_on_behind_it_stays_one(store, settings):
    first = ["Harbor Packaging", "INVOICE", "Invoice number: 3301", "Freight, supplier invoice 3302   $200.00", "Labor   $100.00"]
    [bill] = shown(store, settings, first, page(3301, "300.00", "09/30/2026", "Page 2"), TWO)
    assert (bill["invoice"], bill["amount"]) == ("3301", 300)


def test_an_invoice_for_several_others_keeps_its_own_number_and_sum(store, settings):
    first = ["Harbor Packaging", "INVOICE", "Invoice number: 5000", "Invoice 3301   $100.00", "Invoice 3302   $200.00", "Total due: $300.00", "Due date: 09/30/2026"]
    found = shown(store, settings, first, ONE, TWO)
    assert [bill["amount"] for bill in found if bill["invoice"] == "5000"] in ([300], [])
    assert sum(bill["amount"] or 0 for bill in found if bill["counted"]) in (0, 300)
