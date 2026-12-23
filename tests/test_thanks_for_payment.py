"""A balance notice that thanks for the part already paid (all mail made up)."""

from __future__ import annotations

import pytest
from test_pay_word import CONCRETE, _bill, _mail, _page


def _later(store, settings, first_line):
    _bill(store, settings, "TCC-7001", "1,000.00", days=6)
    body = f"{first_line}\nInvoice number: TCC-7001\nBalance due: $600.00\nDue date: December 23, 2026"
    _mail(store, settings, "bal", "Invoice TCC-7001", body, sender=CONCRETE, days=2)
    return _page(store, settings)[0]["totals"]


@pytest.mark.parametrize("line", ["Thank you for your payment of $400.00.", "Thanks for your partial payment of $400.00."])
def test_only_the_balance_is_owed(store, settings, line):
    assert _later(store, settings, line) == ["$600.00"]


@pytest.mark.parametrize("line", ["Thank you for your payment of $150.00.", "Thank you in advance for your payment of $400.00, which we will expect."])
def test_figures_that_do_not_add_up_or_are_still_to_come_take_nothing_off(store, settings, line):
    assert _later(store, settings, line) == ["$1,600.00"]
