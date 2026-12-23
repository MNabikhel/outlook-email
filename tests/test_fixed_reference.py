"""A biller that prints the same "Invoice Reference" every month (an account number really). All mail made up."""

from __future__ import annotations

import pytest
from test_pay_word import _mail, _page

SENDER = ("Harbor Water", "billing@harborwater.example")


def _month(store, settings, name, printed, *, days):
    body = f"Invoice Reference: HW-55810\nInvoice date: {printed}\nAmount due: $64.00\nDue date: January 20, 2027"
    _mail(store, settings, name, "Your water bill", body, sender=SENDER, days=days)


def test_two_months_with_their_own_dates_are_both_owed(store, settings):
    _month(store, settings, "november", "November 18, 2026", days=-30)
    _month(store, settings, "december", "December 18, 2026", days=0)
    found = _page(store, settings)[0]
    rows = [bill for group in found["groups"] for bill in group["bills"]]
    assert found["totals"] == ["$128.00"]
    assert all("Same number as another bill: check" in bill["note"] for bill in rows)


@pytest.mark.parametrize("again", ["December 18, 2026", "December 21, 2026"])
def test_a_second_notice_stays_a_copy(store, settings, again):
    _month(store, settings, "first", "December 18, 2026", days=-3)
    _month(store, settings, "second", again, days=0)
    assert _page(store, settings)[0]["totals"] == ["$64.00"]
