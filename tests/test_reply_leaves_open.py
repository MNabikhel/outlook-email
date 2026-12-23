"""A reply that leaves something to do closes nothing and moves nothing it shouldn't."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

WHEN = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc)
ONE = "Hi Dana,\n\nPlease send the bank reconciliation by Thursday.\n\nThanks,\nPriya"
TWO = "Hi Dana,\n\nPlease send the P&L and the balance sheet by Thursday.\n\nPriya"


def thread(store, settings, first, reply):
    settings.mailbox = "dana@harborpointgroup.example"
    for n, body in enumerate([first, reply]):
        at = WHEN + timedelta(hours=5 * n)
        headers = {"to": [settings.mailbox]} | ({"in_reply_to": "<m0@x>", "references": "<m0@x>"} if n else {})
        process_message(RawMessage(
            id=f"m{n}", subject=("Re: " if n else "") + "Bank rec", sender_name="Priya Nair", sender_email="priya@ledgerco.example",
            received_at=at, body_text=body, body_preview="", has_attachments=False, attachments=[], internet_message_id=f"<m{n}@x>",
            conversation_id="c", threading=headers,
        ), store, settings, now=at)
    return [(task.status.value, task.due_date) for task in store.get_email("m0").actions]


@pytest.mark.parametrize("first, reply", [
    (TWO, "Received the P&L, thanks. All set on that one."),
    (TWO, "The P&L can wait until Friday."),
    (ONE, "The invoice run is done. No need to reply."),
    (ONE, "Thank you for your reply. All set if it arrives by Thursday."),
    (ONE, "Got the reconciliation for operating, thank you. Savings next."),
])
def test_what_is_still_to_do_stays_as_it_was(store, settings, first, reply):
    assert thread(store, settings, first, reply) == [("open", "2026-12-17")]


def test_a_day_instead_of_another_is_said_on_the_task_which_keeps_its_own(store, settings):
    assert thread(store, settings, ONE, "Change of plan: Wednesday instead of Thursday.") == [("open", "2026-12-17")]
    assert "of another day, Wed Dec 16" in store.get_email("m0").actions[0].detail
