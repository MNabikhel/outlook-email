"""A school office's mail: banking asked for today has its day, and a title before a name does not end the sentence."""

from datetime import datetime, timezone

import pytest

from controller_inbox.mail_words import sentences
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

NOW = datetime(2027, 3, 9, 8, 0, tzinfo=timezone.utc)


def _tasks(store, settings, subject, body):
    raw = RawMessage(
        id=subject, subject=subject, sender_name="Fr. Tom Reilly", sender_email="frtom@stbrigid.example", received_at=NOW,
        body_text=body, body_preview="", has_attachments=False, attachments=[], internet_message_id=f"<{len(body)}@x>",
    )
    return process_message(raw, store, settings, now=NOW).actions


def test_please_bank_it_today_is_due_today(store, settings):
    body = "Marta, Sunday's collection came to $2,314.00. The counters' sheet is on your desk. Please bank it today."
    assert [task.due_date for task in _tasks(store, settings, "Sunday collection", body)] == ["2027-03-09"]


def test_mrs_does_not_end_the_sentence(store, settings):
    titles = [task.title for task in _tasks(store, settings, "Flowers", "Marta, please reimburse Mrs. Kelly $45 for the altar flowers.")]
    assert titles == ["Marta, please reimburse Mrs. Kelly $45 for the altar flowers."]


def test_please_bank_on_it_today_is_not_banking(store, settings):
    body = "Marta, the roofer says Friday. Please bank on it today."
    assert [task.due_date for task in _tasks(store, settings, "Roofer", body)] != ["2027-03-09"]


@pytest.mark.parametrize("street", ["4 Oak Dr.", "a Dr."])
def test_a_sentence_ending_in_dr_still_ends(street):
    second = "Please sign the lease by Friday."
    assert sentences(f"The keys are at {street} {second}") == [f"The keys are at {street}", second]
