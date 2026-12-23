"""A "never mind" is said on the task it is about, which stays open: only you close a task."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

NOW = datetime(2027, 2, 22, 15, 0, tzinfo=timezone.utc)
ASK = "Dana, please send me the P&L by Thursday."


def after(store, settings, *replies, ask=ASK):
    settings = settings.model_copy(update={"mailbox": "dana@alderquay.example"})
    for n, body in enumerate((ask, *replies)):
        raw = RawMessage(
            id=f"m{n}", subject="RE: Numbers" if n else "Numbers", sender_name="Raj Patel", sender_email="raj@alderquay.example", received_at=NOW + timedelta(days=n),
            body_text=body, body_preview="", has_attachments=False, attachments=[], internet_message_id=f"<m{n}@x>", conversation_id="c1",
            threading={"to": ["dana@alderquay.example"], **({"in_reply_to": "<m0@x>"} if n else {})},
        )
        process_message(raw, store, settings, now=NOW + timedelta(days=n))
    assert all(task.status.value == "open" for task in store.get_email("m0").actions)  # whatever the reply says
    return [("said" if "may be settled" in task.detail else "open", task.due_date) for task in store.get_email("m0").actions]


@pytest.mark.parametrize("reply", [
    "Never mind, Lena is out so it's all yours.", "You can skip this, the P&L is what matters.", "You can disregard that - the deadline is unchanged.",
    "Never mind, I figured out the login.", "Never mind - that was about the balance sheet.", "You can ignore this, it was about the lunch order.",
    "Never mind, I'll come by your desk about it.", "Oh, and never mind: found the login.", "Payroll question is sorted. Never mind that one.",
    "Never mind, we need it after all.", "Never mind, I need it from you.", "Never mind, I figured out Concur.", "Never mind, I fixed QuickBooks.",
    "Never mind, found the Deloitte one.", "Never mind, I reset your password. You're all set.",
    "Never mind. Found the W-9 I was after.", "Never mind, wrong person.", "No need to reply.",
])
def test_words_about_something_else_leave_it_open(store, settings, reply):
    assert after(store, settings, reply) == [("open", "2027-02-25")]


@pytest.mark.parametrize("reply", [
    "Never mind, I found it. No need to reply.", "Never mind, thanks!", "Never mind.", "Never mind, Lena sent it to me.", "You can skip this, I found it.",
    "Never mind, got the P&L from Lena.", "Never mind, we're cancelling the order.", "Dana, you can disregard this. Thank you, Raj", "Never mind, all sorted.",
    "Never mind, I got it from Priya.", "Never mind, I found it. You're all set.", "Please disregard my last email.",
])
def test_words_that_only_take_it_back_are_said_on_the_task(store, settings, reply):
    assert after(store, settings, reply) == [("said", "2027-02-25")]


def test_what_the_figures_cover_is_no_new_day(store, settings):
    assert after(store, settings, "For the P&L, show it through Friday instead of month end.") == [("open", "2027-02-25")]


def test_got_the_file_does_not_say_it_was_reviewed(store, settings):
    assert after(store, settings, "Got the payroll file, thanks.", ask="Dana, please review the payroll file by Thursday.") == [("open", "2027-02-25")]


@pytest.mark.parametrize("line", ["March 5 is the deadline.", "It closes on March 5."])
def test_a_deadline_said_first_is_still_the_day(store, settings, line):
    raw = RawMessage(id="b", subject="Invoice 5521", sender_name="Acme", sender_email="billing@acmesupply.example", received_at=NOW, body_text=f"Invoice 5521 for $500.00. {line}",
                     body_preview="", has_attachments=False, attachments=[], internet_message_id="<b@x>", threading={})
    due = [task.due_date for task in process_message(raw, store, settings, now=NOW).actions if task.source == "invoice"]
    assert due == (["2027-03-05"] if "closes" not in line else [None])  # what closes isn't said


@pytest.mark.parametrize("reply", ["Never mind, I found the P&L.", "I have the P&L now, never mind.", "Never mind, Lee sent the P&L.", "Never mind, got the P&L from Lee.", "Never mind, I found the balance sheet."])
def test_half_of_an_ask_taken_back_says_nothing(store, settings, reply):
    assert after(store, settings, reply, ask="Dana, please send me the P&L and the balance sheet by Thursday.") == [("open", "2027-02-25")]


@pytest.mark.parametrize("replies, ask", [
    (["Never mind.", "We need it after all. No need to rush."], ASK), (["Never mind, I found it.", "The one I found is incomplete, so I'm back to needing yours."], ASK),
    (["Got the trial balance, thanks!"], "Dana, please send me the trial balance plus the bank letter by Thursday."),
    (["Got the trial balance, thanks!"], "Dana, please send me the trial balance by Thursday. The bank letter too."),
    (["Got the deposit slip, thank you."], "Dana, what was the final Harbor retainer balance? Please send me the deposit slip by Thursday."),
])
def test_an_ask_is_never_lost_to_a_reply(store, settings, replies, ask):
    assert after(store, settings, *replies, ask=ask)
