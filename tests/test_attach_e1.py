"""More bills read wrong or not at all, each by why."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox import invoices
from controller_inbox.extract import extract_fields

AS_OF = date(2026, 12, 22)


def _fields(text):
    return extract_fields(text, as_of=AS_OF)


@pytest.mark.parametrize("label", ["Retainage now due", "Retention now due", "Retainage now payable"])
def test_the_retainage_now_due_is_what_to_pay_not_the_contract(label):
    text = f"Invoice HB-77\n\nContract completed | $51,000.00\nPreviously paid | $45,900.00\n{label} | $5,100.00"
    assert _fields(text).payable == 5100.0


def test_a_retainage_line_on_an_application_is_not_what_is_due():
    text = "Invoice HB-78\nCurrent payment due: $8,000.00\nRetainage due: $1,200.00"
    assert _fields(text).payable == 8000.0


def test_an_application_date_is_the_bills_own_day():
    text = "APPLICATION NO: 2 PERIOD TO: 11/30/2026 APPLICATION DATE: 12/03/2026\nPayment due within 30 days of application date."
    assert invoices.invoice_date(text, AS_OF) == date(2026, 12, 3)
    assert invoices.terms_due(text, AS_OF)[0] == date(2027, 1, 2)


def test_a_day_in_the_cell_after_the_number_is_the_bills_day():
    text = "NORTHSIDE HOIST SERVICE: Lifting and rigging work | Invoice NH-204: 12/03/2026\nTerms: 2% 10 days, net 30."
    assert invoices.invoice_date(text, AS_OF, "NH-204") == date(2026, 12, 3)
    assert invoices.terms_due(text, AS_OF, "NH-204")[0] == date(2027, 1, 2)


def test_a_due_day_written_after_the_number_is_not_the_bills_day():
    text = "Please pay invoice NH-204: 12/30/2026 is the last day."
    assert invoices.invoice_date(text, AS_OF, "NH-204") is None
