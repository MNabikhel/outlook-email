"""The note about a second total or due day must not cry wolf: another invoice the email mentions, or another
thing that is due, is no second reading of this bill. All made up."""

import pytest
from test_attach_silent import DUE, bill

PAPER = DUE + "Total Due: $1,250.00"


@pytest.mark.parametrize("body", [
    "Invoice 5521 is attached. Invoice 1188 for $75.00 is also still open.",
    "Invoice 5521 is attached. We still show invoice #1188 in the amount of $75.00.",
    "Invoice 5521 is attached. Total balance due: $4,410.00 on all open invoices.",
])
def test_a_sum_for_another_invoice_in_the_email_is_no_second_total(store, settings, body):
    assert not bill(store, settings, PAPER, body)["note"]


@pytest.mark.parametrize("line", [
    "Returns are due by 12/08/2026",
    "Damage claims are due by 12/08/2026",
    "Next payment due date: 01/31/2027",
    "Your next bill will be due by 02/01/2027",
    "Autopay: payment due by 01/03/2027 is drafted for you",
])
def test_another_thing_that_is_due_is_no_second_due_day(store, settings, line):
    assert not bill(store, settings, f"{PAPER}\n{line}")["note"]


def test_this_invoice_named_with_another_sum_is_still_said(store, settings):
    note = bill(store, settings, PAPER, "Invoice 5521 for $1,520.00 is attached.")["note"]
    assert "The email says 1,520.00" in note
