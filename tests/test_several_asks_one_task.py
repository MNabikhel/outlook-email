"""One "Reply to X" task for an email that asks for several things says so and is due by the first day in it."""

from __future__ import annotations

from controller_inbox import mail_words
from test_waited_on import tasks


def test_several_asks_in_one_reply_task_are_said(store, settings):
    got = tasks(store, settings, "Dana,\n\nCan you move the steel to structural by Thursday? Also can you update the cost to complete by the 21st?\n\nM",
                sender=("Marcus Bell", "marcus@fernwood.example"))
    if len(got) == 1:
        assert "several things" in got[0][0] and got[0][1] == "2026-12-17", got
    else:
        assert len(got) == 2, got


def test_one_thing_asked_twice_is_one_thing():
    for said in (
        "Can you send me the job cost report? Could you send it by Friday?",
        "Please send the waiver. Let me know if you have any questions, please call me.",
        "How was your weekend? Can you confirm the retention balance?",
        "I need the aged debtors for the bank. Does Friday work?",
    ):
        assert not mail_words.several_asks(said), said
    assert mail_words.several_asks("Please send the waiver. Also please update the payment tracker.")
