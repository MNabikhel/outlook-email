"""A vendor's offer at the foot of its own bill says nothing of who owes whom."""

from __future__ import annotations

import pytest

from controller_inbox.models import DocumentType
from controller_inbox.who_owes import owed_to_you
from test_same_bill import read

BILL = "Invoice number: CP-5521\nAmount due: $945.00\nDue date: October 15, 2026\n"
OFFERS = [
    "If you need a corrected invoice, call us.",
    "Please call us if you need a corrected invoice.",
    "If you have any questions about your invoice, call us.",
    "Questions about your invoice? Call 555-0142.",
    "For questions about your invoice CP-5521, email billing@coastalprint.com.",
    "Should you have questions on your invoice, we are glad to help.",
    "Any questions on your invoice, please contact Pat.",
    "If your invoice doesn't match your order, let us know.",
    "Your invoice is ready. We have it on file if you need a new copy.",
]


@pytest.mark.parametrize("offer", OFFERS)
def test_a_bill_with_a_vendors_offer_on_it_is_still_a_bill(store, settings, offer):
    for name, body in (("a", f"{offer}\n{BILL}"), ("b", f"{BILL}\n{offer}\nCoastal Print")):
        email = store.get_email(read(store, settings, name, hours=ord(name) - 97, body=body))
        assert email.category == DocumentType.AP_INVOICE, (name, email.category)
        assert "invoice" in [task.source for task in email.actions]


@pytest.mark.parametrize("offer", OFFERS)
def test_the_offer_alone_doesnt_turn_the_debt_around(offer):
    assert not owed_to_you("Invoice CP-5521", offer)


@pytest.mark.parametrize("said", [
    "We can't release payment on your invoice 7702 until it shows the PO. Please send a corrected invoice.",
    "Your invoice 1182 doesn't match our PO, it is $400 more than we agreed.",
    "We got your bill for the September work but the hours look high. Happy to pay once we sort that out.",
    "I have a question about your invoice 1182: what is the $45 fee?",
])
def test_a_customers_doubt_about_our_bill_is_still_theirs_to_pay(said):
    assert owed_to_you("Your invoice", said)
