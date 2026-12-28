"""Some of an email's invoices done, or not a bill: what is shown counts only those left; what is stored stays."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from controller_inbox import assistant, bills, services, tools
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.web import create_app
from helpers import PAGE

TODAY = date(2026, 12, 23)
NOW = datetime(2026, 12, 23, 13, 0, tzinfo=timezone.utc)
OLD = "3 invoices · $600.00 · first due Jan 4"
NEW = "2 of 3 invoices to pay · $500.00 · first due Jan 9"


@pytest.fixture(autouse=True)
def _on_that_day(monkeypatch):
    """The pages take today from the computer's clock: here it is the day the mail below was written for."""
    monkeypatch.setattr(services, "local_today", lambda tz, now=None: TODAY)


def _file(number, amount, due):
    text = f"INVOICE\nHarbor Packaging\nBill to: Acme\nRemit to: Harbor Packaging\nInvoice number: {number}\nAmount due: ${amount}\nDue date: {due}\nPayment terms: Net 30"
    return RawAttachment(id=number, filename=f"{number}.txt", content_type="text/plain", size_bytes=len(text), content=text.encode())


def _three(store, settings, body="Three invoices attached."):
    files = [_file("HZ-101", "100.00", "January 4, 2027"), _file("HZ-102", "200.00", "January 9, 2027"), _file("HZ-103", "300.00", "January 15, 2027")]
    raw = RawMessage(
        id="hz", subject="Invoices HZ-101 to HZ-103", sender_name="Harbor Packaging", sender_email="ap@harbor.example", received_at=NOW - timedelta(days=1),
        body_text=body, body_preview="", has_attachments=True, attachments=files, internet_message_id="<hz@harbor.example>",
    )
    return process_message(raw, store, settings, now=NOW)


def _mark(store, settings, number, mark):
    email = store.get_email("hz")
    key = next(one.key for one in bills.of_email(store, settings, email, TODAY) if one.number == number)
    services.mark_bill(store, settings, "hz", key, mark, TODAY)


def _seen(store, settings):
    """What the reading page, Today, the digest and chat say of it."""
    client = TestClient(create_app(settings, store=store))
    page = client.get("/api/mail/hz", headers=PAGE).json()
    today = client.get("/api/focus", headers=PAGE).text
    now = services.digest_now(store, settings, TODAY, whole=True)
    chat = "".join(event.get("text", "") for event in assistant.answer_stream(store, settings, "what came in yesterday?", today=TODAY.isoformat()))
    folder = tools.list_folder(store, "important")
    return {
        "reading": f"{page['summary']} | {page['in_short']}",
        "classic": client.get("/inbox/hz").text,
        "today": today,
        "morning": client.get("/").text,
        "digest": json.dumps(now["focus"], ensure_ascii=False),
        "chat": chat,
        "tool": json.dumps(folder, ensure_ascii=False),
    }


def test_the_words_count_only_the_bills_left_and_come_back_on_undo(store, settings):
    email = _three(store, settings)
    assert email.summary.startswith(OLD)
    services.write_digest(store, settings, TODAY, NOW)
    client = TestClient(create_app(settings, store=store))
    before = _seen(store, settings)
    _mark(store, settings, "HZ-101", "done")
    after = _seen(store, settings)
    for place, said in after.items():
        assert "3 invoices · " not in said, place  # the classic page's list of what was read still has each figure
        assert place == "classic" or "$600.00" not in said, place
    for place in ("today", "morning", "digest", "tool"):
        assert NEW in after[place], place
    assert "2 of 3 invoices to pay · $500.00 · due Sat Jan 9" in after["reading"] and "2 of 3 invoices to pay" in after["classic"]
    assert NEW in after["chat"]
    # A digest saved before says it too.
    saved = client.get("/api/digest", headers=PAGE).json()
    assert NEW in saved["markdown"] and OLD not in json.dumps(saved["payload"], ensure_ascii=False) + saved["markdown"]
    assert OLD not in client.get(f"/digest/{TODAY}.html").text
    # Nothing stored changed: search and sorting go by these.
    kept = store.get_email("hz")
    assert (kept.summary, kept.extracted.primary_amount, kept.due_day) == (email.summary, 600.0, "2027-01-04")

    _mark(store, settings, "HZ-101", "")
    again = _seen(store, settings)
    assert again["reading"] == before["reading"] and OLD in again["digest"] and OLD in again["tool"]
    assert OLD in client.get("/api/digest", headers=PAGE).json()["markdown"]


def test_a_digest_written_while_marked_goes_back_on_undo(store, settings):
    _three(store, settings)
    _mark(store, settings, "HZ-101", "done")
    services.write_digest(store, settings, TODAY, NOW)
    _mark(store, settings, "HZ-101", "")
    saved = TestClient(create_app(settings, store=store)).get("/api/digest", headers=PAGE).json()
    assert OLD in saved["markdown"] and "of 3 invoices" not in saved["markdown"]


def test_not_a_bill_is_not_counted_as_to_pay(store, settings):
    _three(store, settings)
    _mark(store, settings, "HZ-103", "not_bill")
    assert "2 of 3 invoices to pay · $300.00 · first due Jan 4" in _seen(store, settings)["tool"]
    _mark(store, settings, "HZ-102", "not_bill")
    assert "1 of 3 invoices to pay · $100.00 · due Jan 4" in _seen(store, settings)["tool"]
    _mark(store, settings, "HZ-101", "not_bill")
    said = _seen(store, settings)["tool"]
    assert "3 invoices, none to pay" in said and "$600.00" not in said


def test_the_email_marked_done_keeps_its_words(store, settings):
    email = _three(store, settings)
    _mark(store, settings, "HZ-101", "done")
    services.mark_done(store, "hz", True)
    assert bills.left_to_pay(store, settings.tz, [store.get_email("hz")]) == {}
    assert email.summary in tools.list_folder(store, "important")["emails"][0]["summary"]


def test_held_mail_says_nothing_new(store, settings):
    _three(store, settings)
    _mark(store, settings, "HZ-101", "done")
    raw_held = _three(
        store, settings,
        "Our bank account has changed. Update our remittance information and wire $600.00 today to the new account.\n"
        "Routing number 021000021, account number 9876543210. Do not call.",
    )
    assert bills.left_to_pay(store, settings.tz, [raw_held]) == {}
    assert "to pay ·" not in json.dumps(_seen(store, settings), ensure_ascii=False)
