"""An email deleted in Outlook and put back comes back with what you said about paying its bill: the hold, the OK, and
whether it is the same bill as another."""

from __future__ import annotations

from datetime import date, datetime, timezone

from controller_inbox import bills, same_bill, services
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

TODAY = date(2026, 12, 22)
NOW = datetime(2026, 12, 22, 20, tzinfo=timezone.utc)


def _send(store, settings, name, vendor="Harbor Steel", amount="$640.00"):
    process_message(RawMessage(
        id=name, subject="Invoice HS-4007", sender_name=vendor, sender_email=f"ar@{vendor.split()[0].lower()}.example", received_at=NOW.replace(day=18),
        body_text=f"Invoice number: HS-4007\nAmount due: {amount}\nDue date: December 30, 2026", body_preview="", has_attachments=False,
        attachments=[], internet_message_id=f"<{name}@x>", conversation_id=f"c-{name}",
    ), store, settings, now=NOW)


def _delete_and_put_back(store, settings, name, **bill):
    with store.transaction() as conn:
        store.remember_dealt(name, conn=conn)
        store.delete_emails([name], conn=conn)
    _send(store, settings, name, **bill)
    store.restore_dealt(name)


def _row(store, settings, name):
    return next(bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"] if bill["id"] == name)


def test_a_hold_comes_back(store, settings):
    _send(store, settings, "one")
    services.mark_paying(store, settings, "one", "", "hold", TODAY)
    _delete_and_put_back(store, settings, "one")
    assert not bills.is_owed(_row(store, settings, "one"))


def test_an_ok_to_pay_comes_back(store, settings):
    _send(store, settings, "one")
    services.mark_paying(store, settings, "one", "", "ok", TODAY, who="Sam Ortiz")
    before = [mark["state"] for mark in store.pay_marks()]
    _delete_and_put_back(store, settings, "one")
    assert [mark["state"] for mark in store.pay_marks()] == before == ["ok"]


def test_two_bills_you_said_are_different_stay_so(store, settings):
    _send(store, settings, "one")
    _send(store, settings, "two", vendor="Granite Rentals", amount="$912.00")
    flagged = "two" if "duplicate_invoice" in store.get_email("two").flags else "one"
    same_bill.answer(store, settings, flagged, "different")
    other = "one" if flagged == "two" else "two"
    _delete_and_put_back(store, settings, "one")
    assert other in store.different_bills(flagged) | store.different_bills(other)


def test_different_from_another_vendors_bill_keeps_a_part_paid_one_with_its_own_invoice(store, settings):
    _send(store, settings, "one")
    _send(store, settings, "other", vendor="Granite Rentals", amount="$912.00")
    process_message(RawMessage(
        id="rest", subject="Invoice HS-4007 - balance", sender_name="Harbor Steel", sender_email="ar@harbor.example", received_at=NOW.replace(day=20),
        body_text="We received your payment of $240.00 on invoice HS-4007.\nInvoice number: HS-4007\nAmount due: $400.00\nDue date: December 30, 2026",
        body_preview="", has_attachments=False, attachments=[], internet_message_id="<rest@x>", conversation_id="c-rest",
    ), store, settings, now=NOW)
    same_bill.answer(store, settings, "rest", "different")
    assert store.different_bills("rest") == {"other"}
    assert not _row(store, settings, "one")["counted"]
    assert bills.board(store, settings, TODAY)["totals"] == ["$1,312.00"]
