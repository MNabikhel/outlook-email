"""A bookkeeper's clients all write to one box: whose each bill is."""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta, timezone

from fastapi.testclient import TestClient

from controller_inbox import bills, on_hold, services, vendor_page, web
from controller_inbox.demo import make_pdf
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from test_chat_everyday import Talk

TODAY = date(2026, 9, 22)
NOW = datetime(2026, 9, 22, 13, 0, tzinfo=timezone.utc)
BAKERY, DENTAL = "Bluebell Bakery Ltd", "Harbor Street Dental"


def _waste(store, settings, client, number="2001", amount="$145.00", days=1, key=""):
    lines = ["Greenpoint Waste", "INVOICE", f"Invoice number: {number}", "Due date: October 6, 2026", "Bill to:", client, f"Total due {amount}"]
    raw = RawMessage(
        id=key or client, subject=f"Invoice {number} from Greenpoint Waste", sender_name="Greenpoint Waste", sender_email="ar@greenpointwaste.com",
        received_at=NOW - timedelta(days=days), body_text=f"Attached is invoice {number} for {amount}, due October 6, 2026.", body_preview="", has_attachments=True,
        attachments=[RawAttachment(f"{key or client}-a", f"{number}.pdf", "application/pdf", 900, make_pdf([lines]))], internet_message_id=f"<{key or client}@x>",
    )
    return process_message(raw, store, settings, now=NOW)


def _listed(store, settings):
    return {bill["id"]: bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]}


def test_two_clients_bills_with_one_number_and_amount_are_two_bills(store, settings):
    first = _waste(store, settings, BAKERY, days=2)
    second = _waste(store, settings, DENTAL)
    found = _listed(store, settings)
    assert [found[one.id]["counted"] for one in (first, second)] == [True, True]
    assert [found[one.id]["copy"] for one in (first, second)] == [None, None]
    assert "duplicate_invoice" not in second.flags and not any("duplicate" in action.title for action in second.actions)


def test_marking_one_clients_bill_done_leaves_the_others_as_it_was(store, settings):
    first = _waste(store, settings, BAKERY, days=2)
    second = _waste(store, settings, DENTAL)
    services.mark_done(store, first.id, True)
    left = _listed(store, settings)[second.id]
    assert left["counted"] and left["note"] == ""


def test_the_same_clients_bill_sent_again_is_still_counted_once(store, settings):
    _waste(store, settings, BAKERY, days=2)
    again = _waste(store, settings, "Bluebell Bakery", key="again")
    assert not _listed(store, settings)[again.id]["counted"]


def test_the_bills_page_says_whose_each_bill_is_once_two_customers_are_billed(store, settings):
    _waste(store, settings, BAKERY, days=2)
    one = _listed(store, settings)
    assert [bill["billed_to"] for bill in one.values()] == [""]  # one company's own bills: nothing to tell apart
    _waste(store, settings, DENTAL)
    found = bills.board(store, settings, TODAY)
    assert sorted(bill["billed_to"] for group in found["groups"] for bill in group["bills"]) == [BAKERY, DENTAL]
    assert sorted(row["billed_to"] for row in csv.DictReader(io.StringIO(bills.as_csv(found).lstrip("\ufeff")))) == [BAKERY, DENTAL]


def test_the_chat_says_what_is_to_pay_for_one_customer(store, settings, monkeypatch):
    _waste(store, settings, BAKERY, number="2001", days=2)
    _waste(store, settings, DENTAL, number="2002", amount="$90.00")
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    said = Talk(TestClient(web.create_app(settings, store)))("what do we owe for Harbor Street Dental?")
    assert "Billed to “Harbor Street Dental”: $90.00 to pay" in said and "$145.00" not in said


def test_tasks_to_enter_two_customers_bills_say_whose_each_is(store, settings):
    first = _waste(store, settings, BAKERY, days=2)
    second = _waste(store, settings, DENTAL)
    on_hold.refresh(store, settings, TODAY)
    said = [on_hold.titled(store, email.actions)[0].title for email in (first, second)]
    assert said == [f"Code and enter invoice 2001 ($145.00) for {name}" for name in (BAKERY, DENTAL)]


def test_a_question_asked_in_the_subject_keeps_its_own_punctuation(store, settings):
    raw = RawMessage(
        id="pl", subject="Can you send the February P&L?", sender_name="Tom Reyes", sender_email="tom@harborstreetdental.com", received_at=NOW,
        body_text="Hi Nora,\n\nCould you send me the February profit and loss by Thursday?\n\nTom", body_preview="", has_attachments=False, attachments=[], internet_message_id="<pl@x>",
    )
    titles = [action.title for action in process_message(raw, store, settings, now=NOW).actions]
    assert titles and not any("?." in title for title in titles)


def test_a_customer_with_and_in_its_name_is_still_a_customer(store, settings, monkeypatch):
    _waste(store, settings, BAKERY, number="2001", days=2)
    _waste(store, settings, "Cedar and Finch Studio", number="2002", amount="$90.00")
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    said = Talk(TestClient(web.create_app(settings, store)))("what do we owe for Cedar and Finch Studio?")
    assert "Billed to" in said and "$90.00 to pay" in said


def test_the_vendors_page_does_not_say_two_customers_bills_came_twice(store, settings):
    _waste(store, settings, BAKERY, days=2)
    _waste(store, settings, DENTAL)
    page = vendor_page.page(store, settings, "greenpointwaste.com", TODAY)
    assert page["twice"] == []
    assert sorted(row["number"] for row in page["bills"]) == [f"2001, billed to {name}" for name in (BAKERY, DENTAL)]
