"""A tenant who chases the same repair or question is one task, not two."""

from datetime import datetime, timezone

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
    mail(store, settings, "again", "Re: Late rent", "Hi Dana, did you get my question about paying on the 10th? Tom", 3, reply_to="first")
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
