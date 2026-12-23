"""One bill sent twice must not become two because of how its copies say who it is made out to."""

from __future__ import annotations

from datetime import timedelta

import pytest

from controller_inbox import on_hold, vendor_page
from controller_inbox.demo import make_pdf
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from test_mornings_a import BAKERY, DENTAL, NOW, TODAY, _listed


def _copy(store, settings, key, who, *, days=1, number="2001", to=()):
    lines = ["Greenpoint Waste", "INVOICE", f"Invoice number: {number}", "Due date: October 6, 2026", *who, "Total due $145.00"]
    raw = RawMessage(
        id=key, subject=f"Invoice {number} from Greenpoint Waste", sender_name="Greenpoint Waste", sender_email="ar@greenpointwaste.com",
        received_at=NOW - timedelta(days=days), body_text=f"Attached is invoice {number} for $145.00, due October 6, 2026.", body_preview="", has_attachments=True,
        attachments=[RawAttachment(f"{key}-a", f"{number}-{key}.pdf", "application/pdf", 900, make_pdf([lines]))], internet_message_id=f"<{key}@x>",
        threading={"to": list(to)},
    )
    return process_message(raw, store, settings, now=NOW)


@pytest.mark.parametrize("who", [
    [["Bill to", "Ship to"], ["Bluebell Bakery Ltd", "Bluebell warehouse"]],
    ["Bill to:", "Attn Pat Jones", "Bluebell Bakery Ltd"],
    ["Bill to:", "Accounts Department"],
    ["Bill to: Same as above"],
    ["Thank you for being our customer", "Greenpoint Waste"],
    ["Visit our customer Portal"],
    ["Customer: Pat Jones", "Bill to: Bluebell Bakery Ltd"],
    ["Bill to: B1uebell Bakery Ltd"],
])
def test_a_copy_that_says_it_another_way_is_still_the_same_bill(store, settings, who):
    _copy(store, settings, "first", ["Bill to:", BAKERY], days=2)
    again = _copy(store, settings, "again", who)
    assert not _listed(store, settings)[again.id]["counted"]
    assert "duplicate_invoice" in again.flags


def test_two_customers_in_two_columns_are_still_two(store, settings):
    first = _copy(store, settings, "one", [["Bill to", "Ship to"], [BAKERY, "Back door"]], days=2)
    second = _copy(store, settings, "two", [["Bill to", "Ship to"], [DENTAL, "Front desk"]])
    found = _listed(store, settings)
    assert [found[one.id]["billed_to"] for one in (first, second)] == [BAKERY, DENTAL]


def test_the_users_own_company_is_no_customer(store, settings):
    """The firm's name on one copy and the client's on the other: one bill. And no task "for" the firm itself."""
    mine = ["me@ledgerline.com"]
    client = _copy(store, settings, "client", ["Bill to:", BAKERY], days=2, to=mine)
    firm = _copy(store, settings, "firm", ["Bill to:", "Ledgerline Bookkeeping"], to=mine)
    assert "duplicate_invoice" in firm.flags
    assert not _listed(store, settings)[firm.id]["counted"]
    on_hold.refresh(store, settings, TODAY)
    assert "Ledgerline" not in on_hold.titled(store, firm.actions)[0].title
    assert client.id in _listed(store, settings)


def test_a_vendors_page_says_one_customers_bill_came_twice_however_its_name_is_written(store, settings):
    _copy(store, settings, "a", ["Bill to:", BAKERY], days=3)
    _copy(store, settings, "b", ["Bill to:", "Bluebell Bakery Limited"], days=2)
    _copy(store, settings, "c", ["Bill to:", DENTAL])
    key = next(bill["vendor_key"] for bill in _listed(store, settings).values())
    said = [one["text"] for one in vendor_page.page(store, settings, key, TODAY)["twice"]]
    assert len(said) == 1 and said[0].startswith("2001 came twice"), said
