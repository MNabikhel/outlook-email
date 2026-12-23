"""Replies that change or take back what a controller was asked, and other things found at a month end."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

ASKED = datetime(2027, 2, 22, 9, 0, tzinfo=timezone.utc)  # a Monday
ME = "dana@northbeam.example"
RAJ = ("Raj Patel", "raj@northbeam.example")


def mail(store, settings, key, body, *, subject, when=ASKED, sender=RAJ, reply=""):
    settings.mailbox = ME
    threading = {"to": [ME], **({"in_reply_to": f"<{reply}@x>", "references": [f"<{reply}@x>"]} if reply else {})}
    raw = RawMessage(
        id=key, subject=subject, sender_name=sender[0], sender_email=sender[1], received_at=when, body_text=body,
        body_preview="", has_attachments=False, attachments=[], internet_message_id=f"<{key}@x>", threading=threading,
    )
    return process_message(raw, store, settings, now=when + timedelta(hours=1))


def open_tasks(store):
    return [(task.title, task.due_date) for task, _email in store.list_actions(status="open")]


def two(store, settings, then):
    mail(store, settings, "a", "Dana, please send me the P&L and balance sheet by Thursday.", subject="Board deck numbers")
    assert len(open_tasks(store)) == 1
    mail(store, settings, "b", then, subject="RE: Board deck numbers", when=ASKED + timedelta(days=1), reply="a")
    return [due for _title, due in open_tasks(store)]


@pytest.mark.parametrize("then,day", [
    ("Change of plan: I need the P&L and balance sheet by Wednesday, not Thursday.", "2027-02-24"),
    ("Actually I need it by Wednesday noon.", "2027-02-24"),
    ("Take until Friday on this, the pre-read moved.", "2027-02-26"),
    ("Dana, can you get it to me by Monday March 1 instead? Thursday is fine to skip.", "2027-03-01"),
    ("No need for Thursday on this, let's do it Friday.", "2027-02-26"),
])
def test_a_new_day_moves_the_task_and_makes_no_second_one(store, settings, then, day):
    assert two(store, settings, then) == [day]


@pytest.mark.parametrize("then", [
    "Never mind, I found it. No need to reply.",
    "Please disregard the approval, we're cancelling the order.",
    "Dana, ignore my question, Lena answered it.",
    "All sorted, you can ignore.",
    "Got the figures, thank you! All set.",
    "Signed copy received by the bank - you're all set, nothing more needed.",
])
def test_what_is_taken_back_or_had_goes(store, settings, then):
    assert two(store, settings, then) == []


@pytest.mark.parametrize("then", [
    "Got the first file, thank you. Can you also send the cash flow by Friday?",
    "No need to reply today, but I still need it by Thursday.",
    "Thanks for Monday, Dana.",
])
def test_an_ask_that_stands_stays(store, settings, then):
    assert "2027-02-25" in two(store, settings, then)


def test_a_stranger_cannot_drop_a_task(store, settings):
    mail(store, settings, "a", "Dana, please send me the P&L by Thursday.", subject="P&L")
    mail(store, settings, "b", "Never mind, please disregard my request.", subject="RE: P&L", reply="a", when=ASKED + timedelta(days=1),
         sender=("Raj Patel", "raj@northbeam-mail.example"))
    assert open_tasks(store)


def test_read_the_other_way_round_it_is_the_same(store, settings):
    mail(store, settings, "b", "Never mind, no need to reply.", subject="RE: P&L", reply="a", when=ASKED + timedelta(days=1))
    mail(store, settings, "a", "Dana, please send me the P&L by Thursday.", subject="P&L")
    assert open_tasks(store) == []
