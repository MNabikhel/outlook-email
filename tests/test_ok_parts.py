"""A colleague's OK to pay an invoice that is in parts is for the invoice: each of its parts, or the one whose sum is said."""

from __future__ import annotations

import pytest

from test_pay_word import _mail, _page, CONCRETE


def _parts(store, settings):
    _mail(store, settings, "order", "Invoice TCC-20418", "Invoice TCC-20418, total $9,000. A deposit of $4,000 is due by December 23 and the balance of $5,000 on January 8.",
          sender=CONCRETE, days=5)


def _marks(store, settings):
    rows = [row for group in _page(store, settings)[0]["groups"] for row in group["bills"]]
    return sorted((row["amount"], bool(row["ok"])) for row in rows)


@pytest.mark.parametrize("said, marks", [
    ("OK to pay TCC-20418.", [(4000.0, True), (5000.0, True)]),
    ("OK to pay TCC-20418 $4,000.", [(4000.0, True), (5000.0, False)]),
    ("OK to pay TCC-99999.", [(4000.0, False), (5000.0, False)]),
])
def test_an_ok_for_an_invoice_in_parts(store, settings, said, marks):
    _parts(store, settings)
    assert [amount for amount, _ok in _marks(store, settings)] == [4000.0, 5000.0]
    _mail(store, settings, "ok", "Payment run", said, days=3)
    assert _marks(store, settings) == marks
