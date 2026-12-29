"""Short ways of saying that money is owed (plain_bills.py), and what looks like one and is none."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox import plain_bills

SENT = date(2026, 10, 12)


def owed(body, subject="Hi"):
    bill = plain_bills.in_mail(subject, body, colleague=False, as_of=SENT)
    return bill.amount if bill else None


@pytest.mark.parametrize("body, amount", [
    ("Gutters cleaned Tuesday - $225. Venmo @gutterguys or drop a check in the mail.", 225),
    ("Snow plowed both lots last night - $350. Zelle to 555-0142.", 350),
    ("Replaced the two ballasts (hall and office) - $180. Please mail a check.", 180),
])
def test_a_dash_before_the_sum_is_not_a_minus(body, amount):
    assert owed(body) == amount


@pytest.mark.parametrize("body", [
    "Adjustment - $45.00. Please send the signed form back.",
    "Payment received, thank you - $500.00. Check or cash is fine next time.",
    "- $225 was taken off. Check or cash is fine.",
])
def test_a_minus_is_still_no_bill(body):
    assert owed(body) is None
