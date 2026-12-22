"""A temporary failure starting a job or filing a message must not prevent the next run."""

import sqlite3
import threading
from unittest.mock import patch

import pytest

from controller_inbox import outlook_sync, web
from test_outlook_sync import FakeOutlook, NOW, sync


@pytest.mark.parametrize("about, next_step", [(None, True), ({"kind": "sort"}, False)])
def test_a_run_that_fails_for_no_known_reason_says_what_to_do_next(about, next_step):
    job = web.ProcessJob()

    def fails(progress):
        raise RuntimeError("something odd")

    job.start(fails, about=about)
    for _ in range(200):
        if job.snapshot()["state"] != "running":
            break
        threading.Event().wait(0.02)
    said = job.snapshot()["error"]
    assert said.startswith("something odd") and ("Press Process new mail to try again." in said) is next_step, said


def test_job_can_restart_after_thread_start_fails():
    job = web.ProcessJob()
    with patch.object(threading.Thread, "start", side_effect=RuntimeError("can't start new thread")):
        with pytest.raises(RuntimeError, match="can't start new thread"):
            job.start(lambda progress: {})

    state = job.snapshot()
    assert state["state"] == "error" and state["finished_at"]
    assert "can't start new thread" in state["error"]
    ran = threading.Event()
    assert job.start(lambda progress: ran.set())
    assert ran.wait(5)


@pytest.mark.parametrize("failure", ["move", "set_source_path"])
def test_retry_repairs_an_outlook_copy_after_filing_failed(store, settings, failure):
    outlook_sync.connect(store, calendar=False, now=NOW)
    outlook = FakeOutlook()
    outlook.add("e1", "Invoice INV-7741 from Northwind")
    with patch.object(outlook_sync.shutil if failure == "move" else store, failure, side_effect=OSError("disk full")):
        assert sync(store, settings, outlook)["failed"]

    email, = store.list_emails(limit=10)
    assert not email.source_path and not store.outlook_items()
    archive = outlook_sync.copy_path(settings, email.id)
    if failure == "set_source_path":
        original = archive.read_bytes()
        # A new export could include attachments the stored email never had.
        outlook.messages["e1"]["attachments"] = [("later.txt", b"Added later", "text/plain")]
    store.set_read(email.id, True)
    report = sync(store, settings, outlook)
    # The retry adds the file the first copy didn't have.
    assert not report["failed"] and report["updated" if failure == "set_source_path" else "already"] == 1 and report["new"] == 0
    if failure == "set_source_path":
        assert [att.filename for att in store.get_email(email.id).attachments] == ["later.txt"]
    repaired, = store.list_emails(limit=10)
    assert repaired.id == email.id
    assert repaired.is_read == (failure == "move"), "read stays, but a file that wasn't there makes it new to you"
    assert repaired.source_path == str(archive) and archive.is_file()
    if failure == "set_source_path":
        assert archive.read_bytes() == original
    assert store.outlook_items()["e1"]["email_id"] == email.id
    assert not list((settings.data_dir / "outlook-copying").glob("*.msg"))
    assert not sync(store, settings, outlook)["failed"] and outlook.copies == 2


@pytest.mark.parametrize("folder", ["Inbox/Vendors", "Archive"])
def test_failed_outlook_move_keeps_the_old_tracking_id_for_retry(store, settings, folder):
    """Cover moves found in a scanned folder and those found only by Message-ID."""
    outlook_sync.connect(store, calendar=False, now=NOW)
    outlook = FakeOutlook()
    outlook.add("e1", "Northwind statement")
    sync(store, settings, outlook)
    before = store.outlook_items()
    outlook.messages["new"] = {**outlook.messages.pop("e1"), "folder": folder}
    with store.connect() as conn:
        conn.execute(
            """CREATE TRIGGER interrupt_move BEFORE INSERT ON outlook_items
               WHEN NEW.entry_id = 'new' BEGIN SELECT RAISE(ABORT, 'interrupted move'); END"""
        )

    with pytest.raises(sqlite3.IntegrityError, match="interrupted move"):
        sync(store, settings, outlook)
    assert store.outlook_items() == before

    with store.connect() as conn:
        conn.execute("DROP TRIGGER interrupt_move")
    assert sync(store, settings, outlook)["moved"] == 1
    after = store.outlook_items()
    assert set(after) == {"new"}
    assert after["new"]["email_id"] == before["e1"]["email_id"]
    assert after["new"]["folder"] == folder and outlook.copies == 1
