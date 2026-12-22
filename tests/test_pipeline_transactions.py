"""Atomic updates during mailbox sync and re-import of a corrected message."""

import json
import sqlite3
from datetime import timedelta

import pytest

from controller_inbox import pipeline
from controller_inbox.demo import DemoMailbox, demo_messages
from controller_inbox.models import RawAttachment


def test_snooze_during_attachment_merge_survives(store, settings, as_of_now, monkeypatch):
    raw = next(m for m in demo_messages(as_of_now) if m.id == "demo-inv-10482")
    email = pipeline.process_message(raw, store, settings, now=as_of_now)
    email.model_status = "corrected"
    store.upsert_email(email)
    task_id = email.actions[0].id
    raw.attachments = [RawAttachment("note.txt", "note.txt", "text/plain", 4, b"Note")]

    # Try a dashboard write after the import's final read, just before it saves.
    # Use a zero timeout and retry after commit to simulate waiting without threads.
    monkeypatch.setattr("controller_inbox.store.BUSY_TIMEOUT_SECONDS", 0)
    save = store.upsert_email
    attempted = []

    def save_during_snooze(record, **kwargs):
        if not attempted:
            try:
                assert store.set_action_status(task_id, "snoozed")
                attempted.append("saved")
            except sqlite3.OperationalError as exc:
                assert "locked" in str(exc)
                attempted.append("waiting")
        save(record, **kwargs)

    monkeypatch.setattr(store, "upsert_email", save_during_snooze)
    pipeline.process_message(raw, store, settings, now=as_of_now)
    if attempted == ["waiting"]:
        assert store.set_action_status(task_id, "snoozed")

    after = store.get_email(raw.id)
    assert any(a.filename == "note.txt" for a in after.attachments)
    assert next(a for a in after.actions if a.id == task_id).status.value == "snoozed"


def test_cursor_and_retry_history_roll_back_together(store, settings, as_of_now, monkeypatch):
    cursor = "test_sync"
    previous = (as_of_now - timedelta(minutes=1)).isoformat()
    store.set_state(cursor, previous)
    retry = json.dumps({"cursor": previous, "until": previous, "tries": {"message": 1}})
    store.set_state(f"{cursor}_retry", retry)
    save = store.set_state

    def interrupt(key, value, **kwargs):
        if key == f"{cursor}_retry":
            raise OSError("interrupted sync")
        save(key, value, **kwargs)

    monkeypatch.setattr(store, "set_state", interrupt)
    with pytest.raises(OSError, match="interrupted sync"):
        pipeline.ingest_mailbox(DemoMailbox(as_of_now), store, settings, now=as_of_now, cursor=cursor,
                                received_after=as_of_now - timedelta(minutes=1))
    assert store.get_state(cursor) == previous
    assert store.get_state(f"{cursor}_retry") == retry
