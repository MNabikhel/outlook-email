"""An email deleted in Outlook and later put back comes back as it was left: done, and with its ticked tasks."""

from __future__ import annotations

from test_outlook_sync import emails, outlook, sync  # noqa: F401
from controller_inbox import outlook_sync
from controller_inbox.models import ActionStatus

SUBJECT = "Please send the August job cost report"


def _agree(store):
    store.set_state(outlook_sync.CONSENT_KEY, "2026-09-01T00:00:00+00:00")


def _delete_and_restore(store, settings, outlook):  # noqa: F811
    outlook.messages["e1"]["folder"] = "Deleted Items"
    assert sync(store, settings, outlook)["removed"] == 1
    outlook.messages["e1"]["folder"] = "Inbox"
    sync(store, settings, outlook)
    return emails(store)[SUBJECT]


def test_done_and_ticks_come_back(store, settings, outlook):  # noqa: F811
    _agree(store)
    outlook.add("e1", SUBJECT, sender="lea@quarrybend.example")
    sync(store, settings, outlook)
    first = emails(store)[SUBJECT]
    assert first.actions
    store.set_done(first.id, True)
    again = _delete_and_restore(store, settings, outlook)
    assert store.is_done(again.id)
    assert [task.status for task in again.actions] == [ActionStatus.DONE] * len(first.actions)


def test_a_tick_on_an_email_not_done_comes_back(store, settings, outlook):  # noqa: F811
    _agree(store)
    outlook.add("e1", SUBJECT, sender="lea@quarrybend.example")
    sync(store, settings, outlook)
    first = emails(store)[SUBJECT]
    store.set_action_status(first.actions[0].id, ActionStatus.DONE)
    again = _delete_and_restore(store, settings, outlook)
    assert not store.is_done(again.id) and again.actions[0].status == ActionStatus.DONE


def test_one_never_touched_comes_back_open(store, settings, outlook):  # noqa: F811
    _agree(store)
    outlook.add("e1", SUBJECT, sender="lea@quarrybend.example")
    sync(store, settings, outlook)
    again = _delete_and_restore(store, settings, outlook)
    assert not store.is_done(again.id) and all(task.status == ActionStatus.OPEN for task in again.actions)
