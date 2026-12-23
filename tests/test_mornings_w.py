"""A tenant who chases the same repair or question is one task, not two."""

from datetime import datetime, timezone

import pytest

from controller_inbox.models import ActionStatus, RawMessage
from controller_inbox.pipeline import process_message

NOW = datetime(2027, 3, 3, 13, 0, tzinfo=timezone.utc)
ME = "dana@maplecourtpm.example"


def mail(store, settings, name, subject, body, day, reply_to=None):
    settings.mailbox = ME
    threading = {"to": [ME]}
    if reply_to:
        threading |= {"in_reply_to": f"{reply_to}@x", "references": [f"{reply_to}@x"]}
    raw = RawMessage(
        id=name, subject=subject, sender_name="Lucy Grant", sender_email="lucy.grant@tenant.example",
        received_at=datetime(2027, 3, day, 8, 0, tzinfo=timezone.utc), body_text=body, body_preview="",
        has_attachments=False, attachments=[], internet_message_id=f"<{name}@x>", threading=threading,
    )
    process_message(raw, store, settings, now=NOW)


def still_open(store):
    return [task for email in store.get_emails(["first", "again"]).values() for task in email.actions if task.status == ActionStatus.OPEN]


ASK = "Hi Dana, the dishwasher in 5A stopped draining. Could someone look at it this week?\n\nLucy"


def test_any_update_is_said_on_the_task_already_open(store, settings):
    mail(store, settings, "first", "Dishwasher", ASK, 1)
    mail(store, settings, "again", "Re: Dishwasher", "Any update on the dishwasher?\n\nLucy", 3, reply_to="first")
    [task] = still_open(store)
    assert "Lucy Grant asked again on Wed Mar 3." in task.detail


def test_did_you_get_my_question_is_the_same_question(store, settings):
    mail(store, settings, "first", "Late rent", "Hi Dana,\n\nMy paycheck is late. Could I pay March rent on the 10th without a late fee?\n\nTom", 1)
    mail(store, settings, "again", "Re: Late rent", "Hi Dana, did you get my question about paying on the 10th? Lucy", 3, reply_to="first")
    assert len(still_open(store)) == 1


def test_a_chaser_that_asks_something_more_keeps_its_task(store, settings):
    mail(store, settings, "first", "Dishwasher", ASK, 1)
    mail(store, settings, "again", "Re: Dishwasher", "Any update on the dishwasher? Also, can I get a second parking space?\n\nLucy", 3, reply_to="first")
    assert any(task.email_id == "again" for task in still_open(store))


def test_a_chaser_after_the_task_is_done_is_work_again(store, settings):
    mail(store, settings, "first", "Dishwasher", ASK, 1)
    for task in store.get_emails(["first"])["first"].actions:
        store.settle_task(task.id, status=ActionStatus.DONE.value, detail=task.detail)
    mail(store, settings, "again", "Re: Dishwasher", "Any update on the dishwasher?\n\nLucy", 3, reply_to="first")
    assert len(still_open(store)) == 1


@pytest.mark.parametrize(
    "again",
    [
        "Any update on the dishwasher? The kitchen floor is flooding now.",
        "Any update on the dishwasher? We need it today.",
        "Any update on the dishwasher? This is urgent.",
        "Any update on the parking permit?",
        "Just checking that the $500 deposit was applied.",
        "Just checking the lease allows a cat.",
        "Just checking in, can I paint the bedroom?",
        "Just following up, please send me my lease.",
        "Any update on the dishwasher and the broken window?",
        "Any update on the dishwasher, the ceiling is dripping.",
        "Did you get my message? The heat is off.",
        "Any news? I am moving out on the 30th.",
    ],
)
def test_a_chaser_that_says_anything_new_keeps_its_task(store, settings, again):
    mail(store, settings, "first", "Dishwasher", ASK, 1)
    mail(store, settings, "again", "Re: Dishwasher", f"Hi Dana,\n\n{again}\n\nLucy", 3, reply_to="first")
    [first] = store.get_emails(["first"])["first"].actions
    assert "asked again" not in first.detail


@pytest.mark.parametrize("again", ["Any update?", "Hi Dana, just checking in. Thanks, Lucy", "Just checking on the dishwasher.\n\nThanks,\nLucy Grant"])
def test_a_bare_chaser_is_still_one_task(store, settings, again):
    mail(store, settings, "first", "Dishwasher", ASK, 1)
    mail(store, settings, "again", "Re: Dishwasher", again, 3, reply_to="first")
    [task] = still_open(store)
    assert "asked again" in task.detail


def test_a_bare_chaser_after_one_of_two_asks_is_done_is_not_folded_into_the_other(store, settings):
    mail(store, settings, "first", "Dishwasher", ASK, 1)
    mail(store, settings, "more", "Re: Dishwasher", "Hi Dana,\n\nCan you send me a copy of my lease?\n\nLucy", 2, reply_to="first")
    for task in store.get_emails(["first"])["first"].actions:
        store.settle_task(task.id, status=ActionStatus.DONE.value, detail=task.detail)
    mail(store, settings, "again", "Re: Dishwasher", "Any update?\n\nLucy", 3, reply_to="more")
    [lease] = store.get_emails(["more"])["more"].actions
    assert "asked again" not in lease.detail
