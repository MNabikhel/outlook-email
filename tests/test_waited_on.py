"""Asks made without "please": "your turn on", "I'm still short two things from your side", "your log never came in",
"we'd also like". Each was filed away, or folded into another task and lost."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from controller_inbox import mail_words
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

NOW = datetime(2026, 12, 14, 16, 0, tzinfo=timezone.utc)  # a Monday


def tasks(store, settings, body, *, subject="Library job", sender=("Luis Ortega", "luis.ortega@brookfield-build.example")):
    settings.mailbox = "dana.reed@brookfield-build.example"
    raw = RawMessage(
        id="m", subject=subject, sender_name=sender[0], sender_email=sender[1], received_at=NOW - timedelta(hours=2), body_text=body,
        body_preview="", has_attachments=False, attachments=[], internet_message_id="<m@x>", threading={"to": [settings.mailbox]},
    )
    return [(item.title, item.due_date) for item in process_message(raw, store, settings, now=NOW).actions]


def test_your_turn_is_not_filed_away(store, settings):
    got = tasks(store, settings, "Hi Dana,\n\nThe inspector bounced our certified payroll. Two apprentices are at the wrong rate.\n\n"
                "Your turn on fixing the classifications and getting it re-signed. He wants the corrected report no later than this Thursday.\n\nLuis")
    assert got and any(day == "2026-12-17" for _, day in got)


def test_a_second_want_is_its_own_task(store, settings):
    got = tasks(store, settings, "Hi Dana,\n\nCould you send over the draft VAT figures in 3 days? We'd also like the bank reconciliation for November, "
                "any time before the 23rd.\n\nOwen", sender=("Owen Clarke", "owen@fernwood.example"))
    assert sorted(day for _, day in got) == ["2026-12-17", "2026-12-23"]


def test_a_paper_that_never_came_is_asked_for(store, settings):
    got = tasks(store, settings, "Dana, I'm missing the receipts for your two fuel card charges. I have to have them by tomorrow.\n\n"
                "Also, your mileage log for November never came in. Same deal.\n\nKayla", subject="Fuel card")
    assert any("mileage log" in title for title, _ in got)


def test_look_alikes_ask_for_nothing():
    for said in (
        "Your payment never bounced, so all is well.",
        "He wants a new truck, he told me.",
        "We're missing Sam at lunch today.",
        "It's your turn to be thanked.",
    ):
        assert not mail_words.asks_for_something(said), said


def test_other_work_beside_a_bill_keeps_its_own_day(store, settings):
    got = tasks(store, settings, "Hey Dana, could you reimburse my mileage claim of $84.20 in this month's run? Also the site petty cash tin "
                "is nearly empty, can you top it up by Thursday?\n\nTa, J", subject="Petty cash + mileage", sender=("Jordan Hale", "jordan.hale@brookfield-build.example"))
    assert any("petty cash" in title and day == "2026-12-17" for title, day in got), got
    assert not any(day == "2026-12-17" and "petty" not in title.lower() for title, day in got if title.startswith(("Pay back", "Code and enter"))), got
    assert not mail_words.asks_for_something("We're chasing your order with the depot and will let you know.")
    assert not mail_words.asks_for_something("We are waiting for the crane, so your delivery is late.")
    assert mail_words.asks_for_something("I'm still waiting on your approval.")
    assert mail_words.asks_for_something("We're still short two waivers from your side.")
