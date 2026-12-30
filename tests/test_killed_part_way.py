"""CloseDesk killed, not closed, part way through its work: what is found when it is opened again."""

from __future__ import annotations

import os
import shutil
import time
from email.message import EmailMessage
from pathlib import Path

import pytest
import test_bills
from test_held_passed_on import CASCADE, CP_FILE, NOW, _cascade, _jamies_forward, _known, _olsen, _put, _waits
from test_long_scans import drop as drop_scan, read, scan  # noqa: F401
from test_sort_again import NOW as SORT_NOW, RECEIPT, as_a_bill, drop  # noqa: F401
from helpers import unwatched

from controller_inbox import backups, calendar_events, chats, cost_codes, folder_mail, fraud, learn, long_scans, ocr, overnight, payapp, pipeline, services, sort_again, statements
from controller_inbox import store as storage
from controller_inbox.digest import write_digest_files
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import finish_filing
from controller_inbox.store import Store

pytestmark = pytest.mark.opens_for_real  # about the database's files, or how it is opened (conftest.py)


class Killed(BaseException):
    """Nothing catches it, as nothing runs after a kill."""


def _killed(*args, **kwargs):
    raise Killed


def test_mail_that_passes_on_a_held_one_is_checked_after_a_kill(store, settings, monkeypatch):
    _known(store, settings)
    _put(store, settings, "j1", subject="Cascade invoice", sender="jamie@taz.com", name="Jamie Ortiz", body="Pat, here it is.",
         files=[("CP-20931 corrected.txt", CP_FILE)], minutes=30)
    assert "invoice" in {task.source for task in store.get_email("j1").actions}
    with monkeypatch.context() as patch:
        patch.setattr(cost_codes, "refresh", _killed)  # just after the held email is stored
        with pytest.raises(Killed):
            _cascade(store, settings)
    finish_filing(Store(settings.db_path), settings)
    email = store.get_email("j1")
    assert "carries_held_mail" in email.flags and "invoice" not in {task.source for task in email.actions}


def _drop(settings, *, beside: bool = False, ending: str = "txt"):
    settings.ensure_data_dir()
    message = EmailMessage()
    message["Subject"], message["From"], message["To"] = "Q4 accruals", "Dana <dana@taz.com>", "pat@taz.com"
    message["Date"], message["Message-ID"] = "Mon, 21 Dec 2026 10:00:00 -0500", "<q4@x>"
    message.set_content("Pat, can you send me the Q4 accrual schedule by Thursday?")
    paths = [settings.inbox_incoming / "accruals.eml"]
    paths[0].write_bytes(bytes(message))
    if beside:
        paths.append(settings.inbox_incoming / f"accruals.{ending}")
        paths[1].write_text("Accrual schedule notes: utilities $400.00")
    old = time.time() - 3600
    for path in paths:
        os.utime(path, (old, old))


@pytest.mark.parametrize("moves_done", [0, 1])
def test_a_file_beside_a_message_is_never_read_on_its_own_after_a_kill(store, settings, monkeypatch, moves_done):
    _drop(settings, beside=True)
    move, done = shutil.move, []

    def killed_between(source, target):
        if len(done) == moves_done:
            raise Killed
        done.append(move(source, target))

    with monkeypatch.context() as patch:
        patch.setattr(folder_mail.shutil, "move", killed_between)
        with pytest.raises(Killed):
            folder_mail.ingest_folder(store, settings)
    folder_mail.ingest_folder(store, settings)

    assert store.real_mail_count() == 1
    (email,) = [store.get_email(one) for one, *_ in _ids(store)]
    assert [att.filename for att in email.attachments] == ["accruals.txt"]
    assert not list(settings.inbox_incoming.glob("accruals*"))
    assert sorted(path.name for path in settings.inbox_processed.rglob("accruals*") if path.is_file()) == ["accruals.eml", "accruals.txt"]
    assert os.path.isfile(email.source_path)


@pytest.mark.parametrize("moved", [False, True])
def test_the_original_is_still_found_after_a_kill_around_its_move(store, settings, monkeypatch, moved):
    _drop(settings)
    move = shutil.move

    def killed(source, target):
        if moved:
            move(source, target)
        raise Killed

    with monkeypatch.context() as patch:
        patch.setattr(folder_mail.shutil, "move", killed)
        with pytest.raises(Killed):
            folder_mail.ingest_folder(store, settings)
    folder_mail.ingest_folder(store, settings)
    (email,) = [store.get_email(one) for one, *_ in _ids(store)]
    assert os.path.isfile(email.source_path)


def _ids(store):
    with store.connect() as conn:
        return conn.execute("SELECT id FROM emails").fetchall()


def test_a_fraud_verdict_is_carried_out_after_a_kill(store, settings, monkeypatch):
    _olsen(store, settings)
    _jamies_forward(store, settings)
    with monkeypatch.context() as patch:
        patch.setattr(fraud, "reassess_email", _killed)  # the verdict is saved, and no more
        with pytest.raises(Killed):
            services.fraud_verdict(store, settings, "o1", "fraud", now=NOW)
    again = Store(settings.db_path)
    assert fraud.attachments_locked(again.get_email("o1"))  # held from the click on, before anything else is done
    fraud.finish_rechecks(again, settings, now=NOW)
    assert fraud.attachments_locked(again.get_email("o1")) and not fraud.rechecks_waiting(again)
    assert "invoice" not in {task.source for task in again.get_email("o1").actions}
    _waits(again, settings, "j1")


@pytest.mark.parametrize("table", ["emails", "cost_codings"])
def test_an_update_of_the_database_is_done_again_in_full_after_a_kill(store, settings, monkeypatch, table):
    column = {"emails": "source_path", "cost_codings": "sender_email"}[table]
    _drop(settings)
    folder_mail.ingest_folder(store, settings)
    (email_id,) = [one for one, *_ in _ids(store)]
    with store.connect() as conn:  # the database as an older version left it
        unwatched(conn)
        conn.execute("DELETE FROM sync_state WHERE key = 'profile'")
        conn.execute("INSERT INTO cost_codings (email_id) VALUES (?)", (email_id,))
        conn.execute("DROP INDEX idx_cost_codings_sender")
        conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    add = storage._add_column

    def killed_after(conn, sql):
        added = add(conn, sql)
        if column in sql:
            raise Killed
        return added

    with monkeypatch.context() as patch:
        patch.setattr(storage, "_add_column", killed_after)
        with pytest.raises(Killed):
            Store(settings.db_path)
    with Store(settings.db_path).connect() as conn:
        if table == "emails":
            assert conn.execute("SELECT value FROM sync_state WHERE key = 'profile'").fetchone()[0] == "finance"
        else:
            assert conn.execute("SELECT sender_email FROM cost_codings").fetchone()[0] == "dana@taz.com"


def test_a_digest_file_is_never_left_half_written(tmp_path, monkeypatch):
    payload = {"markdown": "# Monday\n" * 50, "html": "<p>Monday</p>" * 50}
    write_digest_files(payload, tmp_path, "2026-12-21")
    write = Path.write_text

    def killed_half_way(path, text, **kwargs):
        write(path, text[: len(text) // 2], **kwargs)
        raise Killed

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_text", killed_half_way)
        with pytest.raises(Killed):
            write_digest_files({"markdown": "# Again\n" * 50, "html": "<p>Again</p>" * 50}, tmp_path, "2026-12-21")
    assert (tmp_path / "2026-12-21.md").read_text(encoding="utf-8") == payload["markdown"]
    assert (tmp_path / "2026-12-21.html").read_text(encoding="utf-8") == payload["html"]


def test_a_file_another_program_has_open_is_still_written(tmp_path, monkeypatch):
    """Windows doesn't let a file that is open somewhere be replaced, and often does let it be written into."""
    from controller_inbox import config

    page = tmp_path / "2026-12-23.html"
    page.write_text("yesterday's", encoding="utf-8")

    def open_elsewhere(*_):
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(config.os, "replace", open_elsewhere)
    config.write_whole(page, "today's")
    assert page.read_text(encoding="utf-8") == "today's" and [one.name for one in tmp_path.iterdir()] == [page.name]


def _dies_at(monkeypatch, store, owner, name, *, after: bool = False):
    """CloseDesk is killed at this call, or just ``after`` it: nothing it would have written from then on is written."""
    real, dead = getattr(owner, name), []
    connect = store.connect

    def no_more(*args, **kwargs):
        if dead:
            raise Killed
        return connect(*args, **kwargs)

    def killed(*args, **kwargs):
        if after:
            real(*args, **kwargs)
        dead.append(True)
        raise Killed

    monkeypatch.setattr(store, "connect", no_more)
    monkeypatch.setattr(owner, name, killed)


def test_mail_that_passes_on_one_held_by_sorting_again_is_checked_at_the_next_start(store, settings, monkeypatch):
    _known(store, settings)
    _put(store, settings, "j1", subject="Cascade invoice", sender="jamie@taz.com", name="Jamie Ortiz", body="Pat, here it is.",
         files=[("CP-20931 corrected.txt", CP_FILE)], minutes=30)
    before = store.get_email("j1")  # as it was while nothing said to hold the other
    _cascade(store, settings)
    held = store.get_email("h1")
    held.flags, held.actions = [], []  # as an older version filed it: not held
    store.upsert_email(held)
    old = store.get_email("j1")
    old.flags, old.actions, old.summary, old.folder, old.importance = before.flags, before.actions, before.summary, before.folder, before.importance
    store.upsert_email(old)
    with store.connect() as conn:
        conn.execute("UPDATE emails SET read_version = 0 WHERE id = 'h1'")
    with monkeypatch.context() as patch:
        _dies_at(patch, store, payapp, "settle")  # h1 is saved as held, and no more
        with pytest.raises(Killed):
            sort_again.run(store, settings, now=NOW)
    again = Store(settings.db_path)
    assert fraud.attachments_locked(again.get_email("h1"))
    finish_filing(again, settings, now=NOW)  # what a start does
    email = again.get_email("j1")
    assert "carries_held_mail" in email.flags and "invoice" not in {task.source for task in email.actions}


def test_bills_get_their_figures_after_a_kill_while_files_are_read_again(store, settings, monkeypatch):
    _drop(settings, beside=True, ending="csv")
    folder_mail.ingest_folder(store, settings)
    (email_id,) = [one for one, *_ in _ids(store)]
    ((attachment_id, *_),) = store.attachment_files()
    store.set_attachment_text(attachment_id, "as an older reader had it")
    store.set_state(folder_mail.READER_KEY, "1")
    store.set_state("figures_read", "8:all")
    with monkeypatch.context() as patch:
        _dies_at(patch, store, store, "set_attachment_text", after=True)
        with pytest.raises(Killed):
            folder_mail.reread_attachments(store, settings)
    again = Store(settings.db_path)
    folder_mail.reread_attachments(again, settings)
    assert "400.00" in again.get_email(email_id).attachments[0].extracted_text
    assert again.get_state("figures_read") == ""  # so the bills are read again from the better text


@pytest.mark.parametrize("steps", range(6))  # three second names, two -wal and -shm taken away, the copy moved in
def test_a_kill_while_a_copy_is_put_back_keeps_the_changes_with_their_database(store, settings, monkeypatch, steps):
    _drop(settings)
    folder_mail.ingest_folder(store, settings)
    copy = backups.daily(store, settings)
    database = settings.db_path
    for suffix in ("-wal", "-shm"):
        database.with_name(database.name + suffix).write_bytes(b"changes not yet in the file " + suffix.encode())
    old = database.read_bytes()
    left = settings.data_dir.with_name("as-the-kill-left-it")
    take, done, swapping = backups._take_its_place, [], []

    def killed_before(call):
        def step(*args, **kwargs):
            if swapping and len(done) == steps:
                swapping.clear()
                # What a kill here leaves: nothing is tidied after one. Not the lock file: Windows lets nobody read
                # one that is held, and the kill lets it go.
                shutil.copytree(settings.data_dir, left, ignore=shutil.ignore_patterns(overnight.LOCK_NAME))
                raise Killed
            if swapping:
                done.append(call)
            return call(*args, **kwargs)

        return step

    def swap(*args):
        swapping.append(True)
        return take(*args)

    with monkeypatch.context() as patch:
        patch.setattr(backups, "_take_its_place", swap)
        patch.setattr(os, "link", killed_before(os.link))
        patch.setattr(os, "replace", killed_before(os.replace))
        patch.setattr(Path, "unlink", killed_before(Path.unlink))
        with pytest.raises(Killed):
            backups.put_back(settings, copy)
    shutil.rmtree(settings.data_dir)
    left.rename(settings.data_dir)

    assert database.read_bytes() == old  # not replaced yet, and never missing
    wals = [path for path in settings.data_dir.glob("*.db-wal") if path.read_bytes().endswith(b"-wal")]
    assert wals and all(path.with_name(path.name.removesuffix("-wal")).read_bytes() == old for path in wals)
    backups.put_back(settings, copy)
    backups.opens(settings)
    assert not database.with_name(database.name + "-wal").exists()
    assert Store(database).real_mail_count() == 1


def test_a_file_added_to_a_chat_is_never_left_half_written(store, settings, monkeypatch):
    chat_id = "0123456789abcdef"
    store.create_chat(chat_id, "Notes")
    chats.add_file(store, settings, chat_id, "notes.txt", "text/plain", b"Utilities $400.00\n" * 20)
    write = Path.write_bytes

    def killed_half_way(path, data):
        write(path, data[: len(data) // 2])
        raise Killed

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_bytes", killed_half_way)
        with pytest.raises(Killed):
            chats.add_file(store, settings, chat_id, "notes.txt", "text/plain", b"Rent $900.00\n" * 20)
    assert (chats.files_dir(settings, chat_id) / "notes.txt").read_bytes() == b"Utilities $400.00\n" * 20


@pytest.mark.parametrize("step", [(learn, "_file_corrected"), (calendar_events, "follow_hold")], ids=["before the email is saved", "after"])
def test_a_category_that_says_fraud_is_carried_out_after_a_kill(store, settings, monkeypatch, step):
    _olsen(store, settings)
    _jamies_forward(store, settings)
    with monkeypatch.context() as patch:
        if step[0] is calendar_events:
            patch.setattr(pipeline, "follow_hold_change", _killed)  # the email is saved as held, and no more
        else:
            patch.setattr(*step, _killed)
        with pytest.raises(Killed):
            services.correct_category(store, settings, "o1", "payment_instruction_change", "a scam, do not pay", now=NOW)
    again = Store(settings.db_path)
    finish_filing(again, settings, now=NOW)  # what a start does
    assert fraud.attachments_locked(again.get_email("o1"))
    _waits(again, settings, "j1")


def test_a_release_cut_off_before_it_was_saved_lets_nothing_go(store, settings, monkeypatch):
    _cascade(store, settings)
    with monkeypatch.context() as patch:
        patch.setattr(learn, "_file_corrected", _killed)
        with pytest.raises(Killed):
            services.correct_category(store, settings, "h1", "ap_invoice", "it is genuine", now=NOW, release=True)
    again = Store(settings.db_path)
    finish_filing(again, settings, now=NOW)
    assert fraud.attachments_locked(again.get_email("h1"))


def test_what_follows_a_long_scan_is_done_after_a_kill(store, settings, read, monkeypatch):  # noqa: F811
    def text(data: bytes) -> str:
        if len(read) == 0:
            read.append(1)
            return "Cover sheet for the enclosed"
        return "INVOICE\nInvoice number INV-20417\nInvoice date 09/10/2026\nDue date 10/10/2026\nTotal due $4,846.75"

    monkeypatch.setattr(ocr, "_page_text", text)
    drop_scan(settings, "a", ("scan.pdf", scan(2)))
    [email] = folder_mail.ingest_folder(store, settings)
    with monkeypatch.context() as patch:
        _dies_at(patch, store, statements, "forget")  # the email is saved as a bill, and no more
        with pytest.raises(Killed):
            long_scans.read_rest(store, settings)
    again = Store(settings.db_path)
    assert again.get_email(email.id).extracted.payable == 4846.75 and not again.cost_codings_for([email.id])
    finish_filing(again, settings)  # what a start does
    assert again.cost_codings_for([email.id])


def test_mail_that_passes_on_one_held_by_a_page_read_later_is_checked_after_a_kill(store, settings, monkeypatch):
    _known(store, settings)
    scanned = [("CP-20931.txt", b"Cover sheet QUOKKAFILE")]
    held = _put(store, settings, "h1", subject="Invoice CP-20931", sender="billing@cascadepackaglng.com",
                body="Pat, please pay the attached today, it is urgent. Keep this confidential.", files=scanned, minutes=60)
    held.reply_to = "ar@cascade-payments.net"
    store.upsert_email(held)
    _put(store, settings, "j1", subject="Cascade invoice", sender="jamie@taz.com", body="Pat, here it is.", files=scanned, minutes=30)
    with monkeypatch.context() as patch:
        _dies_at(patch, store, fraud, "recheck_passed_on")  # h1 is saved as held, and no more
        with pytest.raises(Killed):
            fraud.check_read(store, settings, store.get_email("h1"), [("CP-20931.txt", CASCADE)], now=NOW)
    again = Store(settings.db_path)
    assert fraud.attachments_locked(again.get_email("h1"))
    finish_filing(again, settings, now=NOW)
    assert "payment_caution" in again.get_email("j1").flags


def _bills_to_sort_again(store, settings, drop):  # noqa: F811
    emails = [as_a_bill(store, drop(f"Payment received {n}", RECEIPT.replace("5521", f"55{n}1"), day=10 + n)) for n in range(1, 5)]
    with store.connect() as conn:
        conn.execute("UPDATE emails SET read_version = 0")
    return emails


def _said_in_a_conversation(settings, name, body, *, reply_to="", day=21, hour=9, subject="Q4 accruals"):
    settings.ensure_data_dir()
    message = EmailMessage()
    message["Subject"], message["From"], message["To"] = subject, "Dana <dana@taz.com>", "pat@taz.com"
    message["Date"], message["Message-ID"] = f"{day} Dec 2026 {hour:02d}:00:00 -0500", f"<{name}@x>"
    if reply_to:
        message["In-Reply-To"] = message["References"] = f"<{reply_to}@x>"
    message.set_content(body)
    path = settings.inbox_incoming / f"{name}.eml"
    path.write_bytes(bytes(message))
    old = time.time() - 3600
    os.utime(path, (old, old))


def _tasks(store):
    with store.connect() as conn:
        return sorted(tuple(row) for row in conn.execute("SELECT title, status, COALESCE(due_date, '') FROM action_items"))


@pytest.mark.parametrize("after", [True, False], ids=["after the task says so", "before the reply is noted"])
def test_a_reply_that_takes_back_one_ask_says_so_once_after_a_kill(store, settings, monkeypatch, after):
    _said_in_a_conversation(settings, "a1", "Please send me the Q4 accrual schedule by Thursday.")
    _said_in_a_conversation(settings, "a2", "Please send me the fixed asset rollforward by Thursday.", reply_to="a1", hour=10, subject="Re: Q4 accruals")
    folder_mail.ingest_folder(store, settings, now=NOW)
    _said_in_a_conversation(settings, "a3", "Never mind the fixed asset rollforward request, you can skip it.", reply_to="a2", day=22,
                            subject="Re: Q4 accruals")
    with monkeypatch.context() as patch:
        if after:
            _dies_at(patch, store, store, "settle_task", after=True)
        else:
            _dies_at_mark(patch, store)
        with pytest.raises(Killed):
            folder_mail.ingest_folder(store, settings, now=NOW)
    again = Store(settings.db_path)
    folder_mail.ingest_folder(again, settings, now=NOW)
    assert [(title.split()[4], status) for title, status, _due in _tasks(again)] == [("Q4", "open"), ("fixed", "open")]
    with again.connect() as conn:
        assert [row[0].count("may be settled") for row in conn.execute("SELECT detail FROM action_items ORDER BY title")] == [0, 1]


def _dies_at_mark(monkeypatch, store):
    """Killed as the reply is noted as having had its say."""
    real, connect, dead = store.set_state, store.connect, []

    def set_state(key, value, **kwargs):
        if key.startswith("followed:"):
            dead.append(True)
            raise Killed
        return real(key, value, **kwargs)

    def no_more(*args, **kwargs):
        if dead:
            raise Killed
        return connect(*args, **kwargs)

    monkeypatch.setattr(store, "set_state", set_state)
    monkeypatch.setattr(store, "connect", no_more)


def test_a_paid_reply_read_before_its_invoice_loses_its_task_after_a_kill(store, settings, monkeypatch):
    settings.mailbox = ""
    test_bills._note(store, settings, "HP-100 has been paid.", to="")  # nothing tells whose company it is yet
    with monkeypatch.context() as patch:
        _dies_at(patch, store, pipeline, "_settle_paid_word")  # the invoice is saved, and no more
        with pytest.raises(Killed):
            test_bills._original(store, settings)
    again = Store(settings.db_path)
    finish_filing(again, settings, now=test_bills.NOW)
    assert not [task for task in again.get_email("note").actions if task.source == "invoice" and task.status.value == "open"]


@pytest.mark.parametrize("read_before", [False, True], ids=["new", "read again"])
def test_a_reply_with_another_amount_brings_a_put_away_bill_back_after_a_kill(store, settings, monkeypatch, read_before):
    test_bills._original(store, settings)
    bill = "b-HP-100-3-0"
    reply = RawMessage(
        id="r", subject="Re: Invoice HP-100", sender_name="Ann Lee", sender_email="ann@harbor.example", received_at=test_bills.NOW,
        body_text="The amount due is now $500.00.", body_preview="", has_attachments=False, internet_message_id="<r@x>",
        threading={"to": ["dana@ourco.example"], "in_reply_to": "<o@x>"},
    )
    if read_before:
        pipeline.process_message(reply, store, settings, now=test_bills.NOW)
    store.set_later(bill, "2027-01-05")
    with monkeypatch.context() as patch:
        _dies_at(patch, store, cost_codes, "refresh")  # the reply is saved, and no more
        with pytest.raises(Killed):
            pipeline.process_message(reply, store, settings, now=test_bills.NOW)
    again = Store(settings.db_path)
    finish_filing(again, settings, now=test_bills.NOW)
    # Read again, it has had its say: the bill the user put away since stays away.
    assert (bill in again.later_days()) is read_before
