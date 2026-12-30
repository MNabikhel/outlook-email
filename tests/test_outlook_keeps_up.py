"""Outlook's mail keeps coming in by itself: the first reading shows the newest mail first and files it as if it had come in
order, goes on where it was cut off, and the automatic sync picks up after Outlook was closed or the computer slept."""

from __future__ import annotations

import json
import re
import sys
import threading
import time
import types
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from controller_inbox import assistant, bills, fraud, links, local_llm, outlook_desktop, outlook_found, outlook_pace, outlook_state, outlook_sync, overnight, sort_again, web, web_api
from controller_inbox.outlook_desktop import FolderInfo, OutlookError, OutlookSession, Seen
from controller_inbox.outlook_pace import Pace
from controller_inbox.store import Store
from controller_inbox.demo import make_pdf
from helpers import PAGE, only_here
from msgfactory import PDF
from outlook_standin import NOW, Mailbox, a_month_of_mail, bill
from test_outlook_desktop import ComError, Folder, Namespace, Row, Table
from test_outlook_desktop import Store as OutlookStore


@pytest.fixture(autouse=True)
def _agreed(store):
    store.set_state(outlook_sync.CONSENT_KEY, "2026-09-01T00:00:00+00:00")


@pytest.fixture
def outlook():
    return Mailbox()


def sync(store, settings, outlook, *, now=NOW, **more):
    return outlook_sync.sync(store, settings, outlook, now=now, **more)


def filed(store) -> dict:
    """What CloseDesk made of each email, by its time and subject: everything but the moment it was stored."""
    out = {}
    for email in store.list_emails(limit=-1):
        check = store.fraud_check(email.id) or {}
        out[email.received_at[:16], email.subject] = {
            "category": email.category, "folder": email.folder, "importance": email.importance, "score": email.importance_score,
            "reasons": email.importance_reasons, "flags": sorted(email.flags), "amount": email.extracted.primary_amount_text,
            "summary": email.summary, "read": email.is_read, "status": email.model_status,
            "tasks": sorted((a.title, a.detail, a.due_date or "", a.status, a.source, a.priority) for a in email.actions),
            "fraud": (check.get("level"), sorted(s.get("key") for s in check.get("signals") or [])),
        }
    return out


def pages(store, settings) -> dict:
    """What the pages say: the bills, the tasks, Today, the calendar, and each email's conversation."""
    client = TestClient(web.create_app(settings, store))
    # A task's id is drawn at random.
    said = {path: json.loads(re.sub(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", "id", client.get(path, headers=PAGE).text)) for path in
            ("/api/bills", "/api/tasks", "/api/focus", "/api/calendar?start=2026-11-01&end=2026-11-30")}
    for path in said:
        assert "detail" not in said[path], (path, said[path])
    ids = sorted(email.id for email in store.list_emails(limit=-1))
    said["with"] = {one: sorted(links.conversation_members(store, one, e.threading, e.internet_message_id, e.conversation_id))
                    for one in ids if (e := store.get_email(one))}
    return said


@pytest.mark.parametrize("how", ["as it is", "one by one"])
def test_the_newest_mail_first_is_filed_as_the_oldest_first(tmp_path, settings, store, outlook, monkeypatch, how):
    """``one by one``: the hardest order, every email before all that came before it."""
    a_month_of_mail(outlook)
    other = Store(tmp_path / "other.db")
    other.set_state(outlook_sync.CONSENT_KEY, "2026-09-01T00:00:00+00:00")
    monkeypatch.setattr(outlook_sync, "AT_ONCE", 1000)
    sync(other, settings.model_copy(update={"data_dir": tmp_path / "other"}), outlook)
    in_order = outlook.copied[:]
    outlook.copied.clear()
    monkeypatch.setattr(outlook_sync, "AT_ONCE", 5)
    if how == "one by one":
        monkeypatch.setattr(outlook_sync, "_newest_first", lambda fresh: sorted(fresh, key=lambda item: item.received, reverse=True))
    sync(store, settings, outlook)
    assert sorted(in_order) == sorted(outlook.copied) and in_order != outlook.copied
    newest = in_order[-5:]
    assert set(newest) <= set(outlook.copied[:20]), "today's mail is among the first"
    one, two = filed(other), filed(store)
    assert set(one) == set(two)
    wrong = {key: {k: (one[key][k], two[key][k]) for k in one[key] if one[key][k] != two[key][k]} for key in one if one[key] != two[key]}
    assert not wrong, "\n".join(f"{key}: {value}" for key, value in wrong.items())
    said, same = pages(other, settings), pages(store, settings)
    for path in said:
        assert same[path] == said[path], path


def test_filed_out_of_order_without_the_second_look_it_wouldnt_be_the_same(settings, store, outlook, monkeypatch):
    """The mailbox above does hold what the order decides: the second copy of an invoice isn't known for one."""
    a_month_of_mail(outlook)
    monkeypatch.setattr(outlook_sync, "AT_ONCE", 5)
    monkeypatch.setattr(outlook_sync, "_newest_first", lambda fresh: sorted(fresh, key=lambda item: item.received, reverse=True))
    monkeypatch.setattr(sort_again, "put_in_order", lambda *_, **__: None)
    sync(store, settings, outlook)
    copies = [email for email in store.list_emails(limit=-1) if email.subject == "Invoice INV-7741"]
    assert "duplicate_invoice" not in max(copies, key=lambda e: e.received_at).flags


def test_progress_counts_the_mail_there_is_to_copy(store, settings, outlook, monkeypatch):
    monkeypatch.setattr(outlook_sync, "AT_ONCE", 5)
    for n in range(12):
        outlook.mail(f"m{n}", f"Report {n}", "Attached.", days=n, sender="ap@northwind.com")
    said = []
    sync(store, settings, outlook, on_progress=lambda *step: said.append(step))
    copying = [(done, of) for _stage, done, of, note in said if note.startswith("Copying")]
    assert copying == [(n, 12) for n in range(1, 13)]
    assert said[0][3] == "Reading Outlook's folders" and said[-1] == ("outlook", 12, 12, "Putting your mail in order")


# Cut off -------------------------------------------------------------------------------------------------


def _run(store, settings, outlook, monkeypatch, *, now=NOW, **more):
    @contextmanager
    def connect(**_options):
        yield outlook

    monkeypatch.setattr(outlook_desktop, "connect", connect)
    return overnight._sync_outlook(store, settings, True, now, None, **more)


def test_a_first_reading_outlook_closed_on_goes_on_where_it_was(tmp_path, store, settings, outlook, monkeypatch):
    a_month_of_mail(outlook)
    whole = Store(tmp_path / "whole.db")
    whole.set_state(outlook_sync.CONSENT_KEY, "2026-09-01T00:00:00+00:00")
    sync(whole, settings.model_copy(update={"data_dir": tmp_path / "whole"}), outlook)
    outlook.copied.clear()
    monkeypatch.setattr(outlook_sync, "AT_ONCE", 5)
    outlook.closes_after = 9
    report = _run(store, settings, outlook, monkeypatch)
    assert report["note"] == outlook_desktop.GONE and report["new"] == 9
    assert outlook_sync.first_reading(store), "agreed, but no sync has got to its end"
    outlook.closes_after = 11
    assert _run(store, settings, outlook, monkeypatch, now=NOW + timedelta(minutes=5))["new"] == 11
    outlook.closes_after = None
    report = _run(store, settings, outlook, monkeypatch, now=NOW + timedelta(minutes=10))
    assert not report.get("note") and not outlook_sync.first_reading(store)
    assert sorted(outlook.copied) == sorted(outlook.messages), "each copied once, none left out"
    assert not store.get_state(outlook_sync.READING_KEY)
    assert filed(store) == filed(whole), "and filed as if it had never been cut off"
    assert _run(store, settings, outlook, monkeypatch, now=NOW + timedelta(minutes=20))["new"] == 0


@pytest.mark.parametrize("where", ["save_outlook_item", "set_source_path"])
def test_closedesk_closed_between_storing_an_email_and_noting_it_brings_it_once(store, settings, outlook, monkeypatch, where):
    outlook.mail("e1", "Invoice INV-1", "Please pay $10.00.", days=1, sender="ap@northwind.com")
    outlook.mail("e2", "A note with no id", "Hello.", days=2, sender="ap@northwind.com", message_id="")

    class Closed(BaseException):
        """CloseDesk was closed here."""

    with monkeypatch.context() as patch:
        patch.setattr(Store, where, lambda *_, **__: (_ for _ in ()).throw(Closed()))
        with pytest.raises(Closed):
            sync(store, settings, outlook)
    assert len(store.list_emails(limit=-1)) == 1 and outlook_sync.first_reading(store)
    sync(store, settings, outlook)
    mail = store.list_emails(limit=-1)
    assert len(mail) == 2 and set(store.outlook_items()) == {"e1", "e2"}
    assert all(row["owned"] for row in store.outlook_items().values()), "deleted in Outlook, it goes here too"
    assert all(outlook_sync.copy_path(settings, email.id).is_file() for email in mail)


def test_what_closedesk_was_closed_on_is_in_order_before_outlook_is_asked_again(store, settings, outlook, monkeypatch):
    """The next run may find Outlook closed, and then lets the model read what is here."""
    a_month_of_mail(outlook)
    monkeypatch.setattr(outlook_sync, "AT_ONCE", 5)
    with monkeypatch.context() as patch:
        patch.setattr(sort_again, "put_in_order", lambda *_, **__: (_ for _ in ()).throw(KeyboardInterrupt()))
        with pytest.raises(KeyboardInterrupt):
            sync(store, settings, outlook)

    def closed(**_options):
        raise outlook_desktop.OutlookUnavailable(outlook_desktop.CLOSED, "closed")

    asked = []
    monkeypatch.setattr(sort_again, "put_in_order", lambda *a, **k: asked.append(a))
    monkeypatch.setattr(outlook_desktop, "connect", closed)
    assert overnight._sync_outlook(store, settings, True, NOW, None)["note"] == outlook_desktop.CLOSED
    assert len(asked) == 1
    overnight._sync_outlook(store, settings, True, NOW, None)
    assert len(asked) == 1, "once is enough"


def test_what_you_did_while_the_rest_came_in_stays(store, settings, outlook, monkeypatch):
    a_month_of_mail(outlook)
    monkeypatch.setattr(outlook_sync, "AT_ONCE", 5)
    copy, ticked = outlook.save_copy, []

    def copying(entry_id, store_id, dest):
        if len(outlook.copied) == 20:
            task = next(a for e in store.list_emails(limit=-1) for a in e.actions if a.status == "open")
            store.finish_task(task.id)
            ticked.append((task.email_id, task.title))
        copy(entry_id, store_id, dest)

    outlook.save_copy = copying
    sync(store, settings, outlook)
    email_id, title = ticked[0]
    assert [a.status for a in store.get_email(email_id).actions if a.title == title] == ["done"]


# Since when, and what ----------------------------------------------------------------------------------------


def test_a_trouble_keeps_when_it_began(store):
    note, last = outlook_sync.note_failure, outlook_sync.last_failure
    note(store, "Outlook isn't open", NOW, kind="closed")
    note(store, "Outlook isn't open", NOW + timedelta(hours=1), kind="closed")
    failed = last(store)
    assert failed == {"at": (NOW + timedelta(hours=1)).isoformat(), "since": NOW.isoformat(), "error": "Outlook isn't open", "kind": "closed"}
    note(store, "Outlook is busy", NOW + timedelta(hours=2), kind="busy")
    assert last(store)["since"] == (NOW + timedelta(hours=2)).isoformat(), "another trouble began then"
    store.set_state(outlook_sync.LAST_ERROR_KEY, json.dumps({"at": "2026-10-01T00:00:00+00:00", "error": "The disk is full"}))
    assert last(store)["since"] == "2026-10-01T00:00:00+00:00" and last(store)["kind"] == "other", "kept by an earlier version"
    note(store, "The disk is full", NOW)
    assert last(store)["since"] == "2026-10-01T00:00:00+00:00"


@pytest.mark.parametrize(("code", "kind"), [(-2147418111, "busy"), (-2147417846, "busy"), (-2147023174, "gone"), (-2147221227, "offline"),
                                            (-2147467260, "blocked"), (-2147024891, "blocked"), (-2147467259, "other")])
def test_each_error_says_its_kind(code, kind):
    class Refusing(Namespace):
        def GetDefaultFolder(self, _kind):
            raise ComError(-2147352567, "Exception occurred.", (4096, "Microsoft Outlook", "No.", None, 0, code), None)

    with pytest.raises(OutlookError) as caught:
        OutlookSession(Refusing([], {}, {})).folders()
    assert caught.value.kind == kind


def _windows(monkeypatch, *, running: bool, active=None, dispatch=None):
    """A Windows with pywin32 on which Outlook answers as given (an exception, or an application)."""
    def answer(what):
        def ask(_name):
            if isinstance(what, Exception):
                raise what
            return what
        return ask

    client = types.SimpleNamespace(GetActiveObject=answer(active), Dispatch=answer(dispatch))
    monkeypatch.setitem(sys.modules, "win32com", types.SimpleNamespace(client=client))
    monkeypatch.setitem(sys.modules, "win32com.client", client)
    monkeypatch.setitem(sys.modules, "pythoncom", types.SimpleNamespace(CoInitialize=lambda: None, CoUninitialize=lambda: None))
    monkeypatch.setattr(outlook_desktop, "available", lambda: "")
    monkeypatch.setattr(outlook_desktop, "look", lambda: types.SimpleNamespace(running=running, windows=True))


NOT_THERE = ComError(-2147221021, "Operation unavailable", None, None)
WONT_COME = ComError(-2146959355, "Server execution failed", None, None)
REJECTED = ComError(-2147418111, "Call was rejected by callee.", None, None)


class _Rejecting:
    def GetNamespace(self, _name):
        raise REJECTED


@pytest.mark.parametrize(("start", "running", "answers", "kind", "said"), [
    (False, False, {"active": NOT_THERE}, "closed", "isn't open"),
    (False, True, {"active": NOT_THERE}, "blocked", "Run as administrator"),  # just started, or it runs as administrator
    (True, True, {"dispatch": WONT_COME}, "blocked", "Run as administrator"),
    (True, False, {"dispatch": WONT_COME}, "other", "didn't answer"),
    (False, True, {"active": REJECTED}, "busy", "close any window"),
    (False, True, {"active": _Rejecting()}, "busy", "close any window"),
    (True, True, {"dispatch": _Rejecting()}, "busy", "close any window"),
])
def test_why_outlook_cant_be_reached_is_said_as_it_is(monkeypatch, start, running, answers, kind, said):
    _windows(monkeypatch, running=running, **answers)
    with pytest.raises(outlook_desktop.OutlookUnavailable, match=said) as caught:
        with outlook_desktop.connect(start=start):
            pass
    assert caught.value.kind == kind


def test_a_run_keeps_the_kind(store, settings, monkeypatch):
    def closed(**_options):
        raise outlook_desktop.OutlookUnavailable(outlook_desktop.CLOSED, "closed")

    monkeypatch.setattr(outlook_desktop, "connect", closed)
    overnight._sync_outlook(store, settings, True, NOW, None)
    assert outlook_sync.last_failure(store)["kind"] == "closed"


# Offline -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("mode", "said"), [(0, ""), (100, "Work Offline"), (200, "Work Offline"), (300, "password"), (400, "password"), (500, ""), (700, ""), (800, "")])
def test_outlook_says_whether_it_is_offline(mode, said):
    ns = Namespace([], {}, {})
    object.__setattr__(ns, "ExchangeConnectionMode", mode)
    offline = OutlookSession(ns).offline()
    assert said in offline and bool(offline) == bool(said)
    assert OutlookSession(Namespace([], {}, {})).offline() == "", "an Outlook that doesn't say"


def test_mail_that_comes_in_late_with_its_old_time_isnt_missed(store, settings, outlook, monkeypatch):
    """Two weeks offline with seven days read each time: what was sent on the second day comes in on the last."""
    store.set_state(outlook_sync.DAYS_KEY, "7")
    outlook.mail("e1", "Before", "Hello.", days=1, sender="ap@northwind.com")
    sync(store, settings, outlook)
    outlook.is_offline = "Outlook is set to work offline."
    for day in range(1, 15):
        report = sync(store, settings, outlook, now=NOW + timedelta(days=day))
    assert report["offline"] and outlook_sync.last_failure(store)["kind"] == "offline"
    assert outlook_sync.last_failure(store)["since"] == (NOW + timedelta(days=1)).isoformat()
    outlook.is_offline = ""
    outlook.mail("late", "Sent on the second day", "Hello.", days=-2, sender="ap@northwind.com")
    assert sync(store, settings, outlook, now=NOW + timedelta(days=14, minutes=15))["new"] == 1
    assert not outlook_sync.last_failure(store)


def test_a_weekend_offline_brings_fridays_mail_on_monday(store, settings, outlook):
    outlook.mail("e1", "Before", "Hello.", days=1, sender="ap@northwind.com")
    sync(store, settings, outlook)
    sync(store, settings, outlook, now=NOW + timedelta(days=2))
    outlook.mail("late", "Friday's", "Hello.", days=-0.1, sender="ap@northwind.com")
    assert sync(store, settings, outlook, now=NOW + timedelta(days=3))["new"] == 1


# Times ----------------------------------------------------------------------------------------------------------


@pytest.fixture
def new_york(monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def _inbox(*rows) -> OutlookSession:
    inbox = Folder("Inbox", "F-inbox", rows=rows)
    return OutlookSession(Namespace([OutlookStore("S1", "maya@taz.com", Folder("maya@taz.com", "F-root", children=[inbox]))], {6: inbox}, {}))


def _row(entry: str, utc: datetime, clock: datetime | None = None) -> tuple:
    """A message in Outlook's table: "ReceivedTime" as the computer's clock reads (``clock``), its time by the other name in
    UTC, both labelled UTC by pywin32."""
    return (entry, (clock or utc.astimezone()).replace(tzinfo=timezone.utc), True, "IPM.Note", 1, f"<{entry}@x.com>", 0, entry, utc)


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="the time zone of a program can't be changed on Windows")
def test_the_hour_that_comes_twice_is_told_apart(new_york):
    first, second = datetime(2026, 11, 1, 5, 30, tzinfo=timezone.utc), datetime(2026, 11, 1, 6, 30, tzinfo=timezone.utc)
    assert first.astimezone().hour == second.astimezone().hour == 1
    seen = _inbox(_row("a", first), _row("b", second)).scan("Inbox", datetime(2026, 10, 30, tzinfo=timezone.utc))
    assert {s.entry_id: s.received for s in seen} == {"a": first, "b": second}


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="the time zone of a program can't be changed on Windows")
def test_a_time_zone_changed_while_closedesk_is_open_moves_no_mail(new_york):
    """Outlook reads its clock in the new zone at once; this program may go on in the old one."""
    when = datetime(2026, 10, 20, 14, 0, tzinfo=timezone.utc)
    in_berlin = datetime(2026, 10, 20, 16, 0)
    (seen,) = _inbox(_row("a", when, in_berlin)).scan("Inbox", datetime(2026, 10, 19, tzinfo=timezone.utc))
    assert seen.received == when


def test_mail_received_exactly_at_the_cutoff_is_read_and_older_mail_isnt():
    cutoff = datetime(2026, 9, 20, 15, 0, tzinfo=timezone.utc)
    second = timedelta(seconds=1)
    seen = _inbox(_row("new", cutoff + second), _row("at", cutoff), _row("old", cutoff - second), _row("older", cutoff - timedelta(days=1))).scan("Inbox", cutoff)
    assert [s.entry_id for s in seen] == ["new", "at"]


def test_a_large_mailbox_is_read_only_as_far_back_as_asked():
    cutoff = datetime(2026, 9, 20, 15, 0, tzinfo=timezone.utc)
    rows = [_row(f"m{n}", cutoff + timedelta(minutes=5 * (500 - n))) for n in range(40_000)]
    inbox, read = _inbox(*rows), []

    class Counting(Table):
        def GetNextRow(self):
            read.append(1)
            row: Row = super().GetNextRow()
            return row

    inbox.folders()
    folder = inbox._by_path["Inbox"]
    object.__setattr__(folder, "GetTable", lambda _where, _kind: Counting(rows))
    assert len(inbox.scan("Inbox", cutoff)) == 501
    assert len(read) < 560


def test_a_clock_years_behind_doesnt_copy_years_of_mail(store, settings, outlook):
    """A laptop whose battery ran out starts in 2019: every email since is newer than thirty days before that."""
    for n in range(4):
        outlook.mail(f"m{n}", f"Report {n}", "Attached.", days=n, sender="ap@northwind.com")
    sync(store, settings, outlook)
    outlook.mail("old", "From 2020", "Hello.", days=6 * 365, sender="ap@northwind.com")
    with pytest.raises(OutlookError, match="date and time"):
        sync(store, settings, outlook, now=NOW - timedelta(days=7 * 365))
    assert sync(store, settings, outlook, now=NOW + timedelta(hours=1))["new"] == 0
    assert len(store.list_emails(limit=-1)) == 4


# The same mail under other ids ----------------------------------------------------------------------------------------


def test_an_account_added_again_brings_nothing_twice_and_removes_nothing(store, settings, outlook):
    a_month_of_mail(outlook)
    outlook.mail("no-id", "A note with no id", "Hello.", days=2, sender="ap@northwind.com", message_id="")
    sync(store, settings, outlook)
    before = filed(store)
    outlook.added_again()
    report = sync(store, settings, outlook, now=NOW + timedelta(minutes=15))
    assert report["new"] == 0 and report["removed"] == 0 and filed(store) == before
    assert [row for row in store.outlook_items().values() if row["store_id"] != outlook.store_id] == []
    outlook.messages["no-id@2"]["folder"] = "Deleted Items"
    del outlook.messages["stmt@2"]
    assert sync(store, settings, outlook, now=NOW + timedelta(minutes=30))["removed"] == 2, "and it is followed as before"


def test_a_copy_in_a_closed_archive_still_keeps_the_email(store, settings, outlook):
    """A note with no Message-ID, in the Inbox and in an archive that isn't open now: deleted from the Inbox, it stays here."""
    outlook.infos.append(FolderInfo("Old mail/Inbox", "store-2", "folder-old", 2, mailbox="Old mail"))
    outlook_sync.save_config(store, auto=True, interval=15, days=30, folders=["Inbox", "Old mail/Inbox"], subfolders=True)
    outlook.mail("archived", "A note with no id", "Hello.", days=2, sender="ap@northwind.com", message_id="", folder="Old mail/Inbox")
    scan = outlook.scan

    def scanning(path, since):
        found = scan(path, since)
        for item in found:
            item.store_id = "store-2" if path.startswith("Old mail") else item.store_id
        return found

    outlook.scan = scanning
    sync(store, settings, outlook)
    outlook.infos.pop()
    outlook.mail("here", "A note with no id", "Hello.", days=2, sender="ap@northwind.com", message_id="")
    sync(store, settings, outlook, now=NOW + timedelta(minutes=15))
    assert set(store.outlook_items()) == {"archived", "here"} and len(store.list_emails(limit=-1)) == 1
    del outlook.messages["here"]
    sync(store, settings, outlook, now=NOW + timedelta(minutes=30))
    assert len(store.list_emails(limit=-1)) == 1


def test_scans_that_share_one_message_id_are_each_followed_when_they_move(store, settings, outlook):
    """A scanner gives every scan the same Message-ID: only the last one was looked for when they got new ids."""
    for n in range(3):
        outlook.mail(f"scan{n}", "Scan", f"Scan number {n}.", days=n, sender="scanner@taz.com", message_id="<scan@scanner>")
    sync(store, settings, outlook)
    copies = outlook.copies
    outlook.added_again()
    report = sync(store, settings, outlook, now=NOW + timedelta(minutes=15))
    assert report["new"] == report["already"] == 0 and outlook.copies == copies, "none was copied again"
    assert len(store.outlook_items()) == 3


def test_a_message_moved_while_the_folders_are_read_is_copied_once(store, settings, outlook):
    outlook.mail("e1", "Invoice INV-1", "Hello.", days=1, sender="ap@northwind.com")
    scan = outlook.scan

    def moving(path, since):
        found = scan(path, since)
        if path == "Inbox":
            outlook.messages["e1"]["folder"] = "Inbox/Vendors"
        return found

    outlook.scan = moving
    report = sync(store, settings, outlook)
    assert (report["new"], report["already"]) == (1, 0) and store.outlook_items()["e1"]["folder"] == "Inbox/Vendors"

    def back(path, since):
        """The other way round it is in neither list, and Outlook is asked where it is."""
        if path == "Inbox/Vendors":
            outlook.messages["e1"]["folder"] = "Inbox"
        return scan(path, since)

    outlook.scan = back
    report = sync(store, settings, outlook, now=NOW + timedelta(minutes=15))
    assert report["removed"] == 0 and report["moved"] == 1 and store.outlook_items()["e1"]["folder"] == "Inbox"


# When it looks next -----------------------------------------------------------------------------------------------------


class Clocks:
    """A computer's clocks: ``stands_still``, whether the one that runs forward stops while it sleeps."""

    def __init__(self, stands_still: bool = False) -> None:
        self.forward, self.day, self.stands_still = 1000.0, 1.8e9, stands_still

    def wait(self, seconds: float) -> None:
        self.forward += seconds
        self.day += seconds

    def sleep(self, seconds: float) -> None:
        self.day += seconds
        self.forward += 0 if self.stands_still else seconds


def looks(pace, clocks, minutes, **now) -> list[float]:
    """Half-minute looks for this long: how many minutes in it synced."""
    began, out = clocks.forward, []
    for _ in range(int(minutes * 2)):
        clocks.wait(30)
        pace.look()
        if pace.go(**{"due": True, "trouble": "", "interval": 900, "is_open": lambda: True, **now}):
            pace.tried()
            out.append((clocks.forward - began) / 60)
    return out


def _pace(clocks) -> Pace:
    return Pace(lambda: clocks.forward, lambda: clocks.day)


def test_a_sync_that_didnt_work_is_tried_again_soon_and_then_less_often():
    clocks = Clocks()
    pace = _pace(clocks)
    assert looks(pace, clocks, 60, trouble="busy") == [0.5, 1.5, 3.5, 7.5, 15.5, 30.5, 45.5]
    assert looks(pace, clocks, 5, due=False) == [], "worked: the interval counts again"
    assert looks(pace, clocks, 1.5, trouble="other") == [0.5, 1.5]


def test_a_closed_outlook_is_left_alone_until_it_opens():
    clocks = Clocks()
    pace = _pace(clocks)
    assert looks(pace, clocks, 1, trouble="") == [0.5]
    assert looks(pace, clocks, 55, trouble="closed", is_open=lambda: False) == []
    assert looks(pace, clocks, 3, trouble="closed", is_open=lambda: True)[0] == 1.5, "a minute after it opened"
    pace = _pace(clocks)
    looks(pace, clocks, 1)
    assert looks(pace, clocks, 20, trouble="closed", is_open=lambda: None) == [0.5, 2.5, 6.5, 14.5], "can't be told: tried as other troubles are"


@pytest.mark.parametrize("stands_still", [True, False])
def test_mail_is_synced_soon_after_the_computer_wakes(stands_still):
    clocks = Clocks(stands_still)
    pace = _pace(clocks)
    assert looks(pace, clocks, 1) == [0.5]
    clocks.sleep(8 * 3600)
    assert looks(pace, clocks, 5)[0] == 1.5, "a minute for Outlook to fetch its mail"


def test_setting_the_clock_changes_no_wait():
    clocks = Clocks()
    pace = _pace(clocks)
    looks(pace, clocks, 1)
    clocks.day -= 86400
    assert looks(pace, clocks, 10, due=False) == [], "back: as if nothing happened"
    clocks.day += 86400
    assert looks(pace, clocks, 2)[:1] == [1.5], "forward looks like a night's sleep"


def test_whether_outlook_is_open_is_asked_of_windows(monkeypatch):
    for windows, running, said in ((False, False, None), (True, False, False), (True, True, True)):
        monkeypatch.setattr(outlook_found, "look", lambda w=windows, r=running: types.SimpleNamespace(windows=w, running=r))
        assert outlook_pace.outlook_is_open() is said


# A request that never comes back -------------------------------------------------------------------------------------------


def test_a_request_outlook_never_answers_is_said_and_taken_back_when_it_does(store, settings, outlook, monkeypatch):
    outlook.mail("e1", "Invoice INV-1", "Hello.", days=1, sender="ap@northwind.com")
    asked, answer = threading.Event(), threading.Event()
    copy = outlook.save_copy

    def hangs(*args):
        asked.set()
        answer.wait(30)
        copy(*args)

    outlook.save_copy = hangs
    worker = threading.Thread(target=lambda: _run(store, settings, outlook, monkeypatch))
    worker.start()
    try:
        assert asked.wait(30)
        pace, said = _pace(Clocks()), []
        for _ in range(30):
            said.append(pace.stuck(outlook_sync.asking()))
        assert said.count(True) == 1 and said.index(True) == outlook_pace.STUCK_LOOKS
        outlook_sync.note_stuck(store)
        assert outlook_sync.last_failure(store)["kind"] == "busy" and "hasn't answered" in outlook_sync.last_failure(store)["error"]
    finally:
        answer.set()
        worker.join(30)
    assert outlook_sync.asking() is None and not outlook_sync.last_failure(store) and len(store.list_emails(limit=-1)) == 1


def test_requests_that_come_back_are_never_called_stuck():
    pace = _pace(Clocks())
    assert not any(pace.stuck(object()) for _ in range(50)) and not any(pace.stuck(None) for _ in range(50))


class _Stop(BaseException):
    pass


def test_the_ticker_says_a_hang_while_the_sync_goes_on(store, settings, monkeypatch):
    monkeypatch.setattr(outlook_desktop, "available", lambda: "")
    store.set_state(outlook_sync.AUTO_KEY, "1")
    targets, ticks, request = [], [], object()
    monkeypatch.setattr(web_api.threading, "Thread", lambda target, **_kw: types.SimpleNamespace(start=lambda: targets.append(target)))
    app = web.create_app(settings, store)
    app.state.start_outlook_sync()
    app.state.job.state = "running"
    monkeypatch.setattr(outlook_sync, "asking", lambda: request)

    def tick(_seconds):
        ticks.append(1)
        if len(ticks) > outlook_pace.STUCK_LOOKS + 3:
            raise _Stop

    monkeypatch.setattr(time, "sleep", only_here(tick))
    with pytest.raises(_Stop):
        targets[0]()
    assert outlook_sync.last_failure(store)["kind"] == "busy"


def test_disconnecting_part_way_leaves_what_came_in_order(store, settings, outlook, monkeypatch):
    """A reply slipped into a real conversation is told by what came before it: that isn't left for a next sync."""
    a_month_of_mail(outlook)
    monkeypatch.setattr(outlook_sync, "AT_ONCE", 5)
    ordered, put, copy = [], sort_again.put_in_order, outlook.save_copy
    monkeypatch.setattr(sort_again, "put_in_order", lambda *a, **k: ordered.append(1) or put(*a, **k))

    def copying(*args):
        copy(*args)
        if len(outlook.copied) == 9:
            outlook_sync.disconnect(store)

    outlook.save_copy = copying
    _run(store, settings, outlook, monkeypatch)
    assert len(outlook.copied) == 9 and ordered == [1] and not outlook_sync.first_reading(store)
    outlook_sync.connect(store, calendar=False)
    assert outlook_sync.first_reading(store)
    _run(store, settings, outlook, monkeypatch, now=NOW + timedelta(hours=1))
    assert sorted(outlook.copied) == sorted(outlook.messages)


def test_the_newest_come_first_with_their_conversations():
    """Each lot is copied the oldest first, and a conversation stays together."""
    def seen(name, days, subject):
        return Seen(name, "S", "Inbox", NOW - timedelta(days=days), False, False, "normal", "", subject)

    mail = [seen(f"n{n}", n, f"News {n}") for n in range(60)] + [seen("first", 200, "Lease"), seen("answer", 0.5, "RE: Lease"), seen("again", 100, "AW: RE: lease")]
    order = [item.entry_id for item in outlook_sync._newest_first(mail)]
    assert sorted(order) == sorted(item.entry_id for item in mail)
    lot = order[: outlook_sync.AT_ONCE + 3]
    assert {"n0", "n1", "first", "again", "answer"} <= set(lot) and lot.index("first") < lot.index("again") < lot.index("answer")
    assert order.index("n59") > order.index("n30") > order.index("n0"), "the oldest last"


def _cut_off_after_a_lookalikes_bill(store, settings) -> str:
    """The first reading brought a bill from a lookalike of a vendor's address, and CloseDesk was closed before the
    vendor's own older mail was in order with it: so far the bill is only odd. Returns its subject."""
    outlook = Mailbox()
    changed = make_pdf([["Northwind Supply", "Invoice INV-9001", "Total due $4,000.00", "Please note our bank details have changed.",
                         "Routing 021000021 Account 99887766"]])
    outlook.mail("odd", "Invoice INV-9001", "Please pay the attached invoice INV-9001 today.", days=0.5, sender="ap@northwlnd.com",
                 attachments=[("INV-9001.pdf", changed, PDF)])
    for n in range(30):
        outlook.mail(f"news{n}", f"Newsletter {n}", "This week in accounting.", days=1 + n / 10, sender="news@ledgerweekly.com")
    for n in range(6):
        outlook.mail(f"bill{n}", f"Invoice INV-77{n}1", "Invoice attached. Remit to routing 111000025 account 12345670.", days=10 + n,
                     sender="ap@northwind.com", attachments=[bill(f"INV-77{n}1", "4,210.00")])
    copy, copied = outlook.save_copy, []

    def save_copy(*args):
        if len(copied) == 36:
            raise KeyboardInterrupt
        copied.append(1)
        copy(*args)

    outlook.save_copy = save_copy
    with pytest.raises(KeyboardInterrupt):
        sync(store, settings, outlook)
    return "Invoice INV-9001"


@pytest.mark.parametrize("then", ["drop folder", "disconnected", "ordering fails"])
def test_no_model_reads_a_cut_off_reading_before_its_fraud_checks_are_done(store, settings, monkeypatch, then):
    subject = _cut_off_after_a_lookalikes_bill(store, settings)
    given: list[str] = []
    in_turn = overnight._in_turn
    monkeypatch.setattr(overnight, "_in_turn", lambda *a: [given.append(e.subject) or e for e in in_turn(*a)])
    if then == "disconnected":
        outlook_sync.disconnect(store)
    scans: list[int] = []
    if then == "ordering fails":
        monkeypatch.setattr(overnight, "read_waiting", lambda *_, **__: scans.append(1) or overnight.Result())
        monkeypatch.setattr(sort_again, "put_in_order", lambda *_, **__: (_ for _ in ()).throw(OSError("disk")))
    result = overnight.run_overnight(store, settings, now=NOW, sync_graph=False, sync_outlook=None if then == "disconnected" else False)
    if then == "ordering fails":
        assert given == [] and "checked for payment fraud" in str(result) and scans == []
        return
    if then == "drop folder":  # one of the vendor's own emails is still to come: read once it is here
        assert given == [] and "isn't all checked for payment fraud" in str(result)
    else:
        assert given and subject not in given
    (odd,) = [email for email in store.list_emails(limit=-1) if email.subject == subject]
    assert "do_not_process" in odd.flags and store.fraud_check(odd.id)["level"]


def test_a_message_with_no_id_of_its_own_isnt_taken_for_deleted_when_it_moved(store, settings, outlook):
    outlook.add("e1", "Scan from the copier", message_id="")
    sync(store, settings, outlook)
    outlook.messages["e1-new"] = {**outlook.messages.pop("e1"), "folder": "Archive"}
    assert sync(store, settings, outlook, now=NOW + timedelta(minutes=15))["removed"] == 0
    assert [email.subject for email in store.list_emails()] == ["Scan from the copier"]


def test_checking_outlook_keeps_nothing_when_disconnected_meanwhile(store, outlook):
    listed = outlook.folders
    outlook.folders = lambda: outlook_sync.disconnect(store) or listed()
    outlook_sync.remember_folders(store, outlook)
    assert outlook_sync.folder_list(store) == [] and not store.get_state(outlook_sync.ACCOUNT_KEY)


# Not checked for payment fraud yet -----------------------------------------------------------------------------


NEW_ACCOUNT = "99887766"


def _a_lookalikes_letter_first(outlook: Mailbox) -> None:
    """A letter from a near copy of a known vendor's address: held only once that vendor's older bills are in too."""
    for n in range(4):
        outlook.mail(f"h{n}", f"Invoice HP-10{n}", "Invoice attached. Thank you.", days=27 - n, sender="ap@harborpoint.com",
                     name="Harborpoint AP", attachments=[bill(f"HP-10{n}", "4,210.00", "Harborpoint Supply")])
    letter = ["Harborpoint Supply", "Our bank details have changed.", "Please send all payments to our new bank account.", f"Routing 021000021 account {NEW_ACCOUNT}"]
    outlook.mail("look", "Harborpoint letter for your files", "Please see the attached letter from our finance team before your next payment.", days=0.1,
                 sender="ap@harborpolnt.com", name="Harborpoint AP", attachments=[("letter.pdf", make_pdf([letter]), PDF)])
    for n in range(12):
        outlook.mail(f"news{n}", f"Industry news {n}", "This week in accounting.", days=0.5 * n + 0.5, sender="news@ledgerweekly.com")


def _while_reading(outlook: Mailbox, after: int, look) -> None:
    """``look`` at CloseDesk as it is once ``after`` messages were copied."""
    copy = outlook.save_copy

    def copying(entry_id, store_id, dest):
        if len(outlook.copied) == after:
            look()
        copy(entry_id, store_id, dest)

    outlook.save_copy = copying


def _letter(store):
    return next(email for email in store.list_emails(limit=-1) if email.subject.startswith("Harborpoint letter"))


def _file_pages(email) -> list[str]:
    return [f"/inbox/{email.id}/files/1/download", f"/inbox/{email.id}/files/1/view", f"/api/mail/{email.id}/files/1", f"/api/mail/{email.id}/files/1/pages/1.png"]


def test_files_stay_shut_until_the_mail_is_checked_for_fraud(store, settings, outlook, monkeypatch):
    monkeypatch.setattr(outlook_sync, "AT_ONCE", 5)
    _a_lookalikes_letter_first(outlook)
    client = TestClient(web.create_app(settings, store), headers=PAGE)
    seen = {}

    def look():
        email = _letter(store)
        seen["held"] = fraud.attachments_locked(email)
        seen["files"] = [client.get(path).status_code for path in _file_pages(email)]
        seen["mail"] = client.get(f"/api/mail/{email.id}").json()
        seen["pages"] = client.get("/attachments").text + client.get(f"/inbox/{email.id}").text

    _while_reading(outlook, 10, look)
    sync(store, settings, outlook)
    assert seen["held"] is False, "the vendor's own mail isn't in yet, so nothing is wrong with the letter so far"
    assert seen["files"] == [403] * 4
    card = seen["mail"]["attachments"][0]
    assert card["locked"] and "still reading your mail" in card["unchecked"] and NEW_ACCOUNT not in json.dumps(seen["mail"]["attachments"])
    assert not seen["mail"]["locked"], "it isn't said to be held: that isn't known yet"
    assert "Routing 021000021" not in seen["pages"] and "finished checking your mail" in seen["pages"]
    letter = _letter(store)
    assert fraud.attachments_locked(letter) and [client.get(path).status_code for path in _file_pages(letter)] == [403] * 4
    other = next(email for email in store.list_emails(limit=-1) if email.subject == "Invoice HP-100")
    assert client.get(_file_pages(other)[0]).status_code == 200, "the others open once it is done"
    assert client.get(f"/api/mail/{other.id}").json()["attachments"][0]["unchecked"] == ""


def test_the_model_is_asked_nothing_until_the_mail_is_checked_for_fraud(store, settings, outlook, monkeypatch):
    """Neither the chat, nor a reply, nor anything else that would send mail to it."""
    import httpx

    sent = []
    monkeypatch.setattr(httpx, "post", lambda *a, **k: sent.append(k) or (_ for _ in ()).throw(httpx.ConnectError("no")))
    monkeypatch.setattr(httpx, "stream", lambda *a, **k: sent.append(k) or (_ for _ in ()).throw(httpx.ConnectError("no")))
    settings = settings.model_copy(update={"llm": True})  # a model is on
    monkeypatch.setattr(outlook_sync, "AT_ONCE", 5)
    _a_lookalikes_letter_first(outlook)
    said = {}

    def look():
        email = _letter(store)
        said["chat"] = list(assistant.answer_stream(store, settings, "What does the Harborpoint letter say?", email_id=email.id, today="2026-10-20"))
        said["reply"] = assistant.draft_reply(settings, email, store=store)["note"]
        for call in (lambda: local_llm.complete_text(settings, [{"role": "user", "content": email.body_text}]),
                     lambda: list(local_llm.stream_text(settings, [{"role": "user", "content": email.body_text}]))):
            with pytest.raises(local_llm.NotCheckedYet):
                call()

    _while_reading(outlook, 10, look)
    sync(store, settings, outlook)
    assert not sent, said["chat"]
    notes = [event["note"] for event in said["chat"] if event["type"] == "mode"]
    assert notes, said["chat"]
    assert "still reading your mail" in notes[-1] and "looking things up" in notes[-1]
    assert "".join(event["text"] for event in said["chat"] if event["type"] == "delta")
    assert not [event for event in said["chat"] if event.get("mode") == "model"]
    assert "still reading your mail" in said["reply"]
    assert not fraud.model_waits(store)


# Outlook closed part way: what is said ------------------------------------------------------------------------------


def test_a_reading_cut_off_isnt_said_to_be_done(store, settings, outlook, monkeypatch):
    monkeypatch.setattr(outlook_sync, "AT_ONCE", 5)
    monkeypatch.setattr(outlook_found, "look", lambda: outlook_found.Found(True, True, False, False, True, True, ""))
    monkeypatch.setattr(outlook_desktop, "available", lambda: "")
    for n in range(20):
        outlook.mail(f"m{n}", f"Report {n}", "Attached.", days=n, sender="ap@northwind.com")
    outlook.closes_after = 6
    said = []

    def progress(stage, done, total, note):
        job = {"state": "running", "stage": stage, "done": done, "total": total, "note": note, "about": {"kind": "outlook"}}
        said.append((note, outlook_state.now(store, settings, job)))

    @contextmanager
    def connect(**_options):
        yield outlook

    monkeypatch.setattr(outlook_desktop, "connect", connect)
    overnight._sync_outlook(store, settings, True, NOW, progress)
    assert not [answer for _note, answer in said if "Your mail is here" in answer["said"] or answer["percent"] == 100]
    ordering = [answer for note, answer in said if note == outlook_sync.IN_ORDER_SO_FAR]
    assert ordering and all(answer["percent"] == 30 and "copied so far 6 of 20" in answer["said"] for answer in ordering)
    outlook.closes_after = None
    said.clear()
    overnight._sync_outlook(store, settings, True, NOW + timedelta(minutes=5), progress)
    shares = [answer["percent"] for _note, answer in said if answer["percent"] is not None]
    assert shares[0] >= 30 and shares == sorted(shares) and shares[-1] == 100


# A reading cut off part way: what of it can't be told yet ------------------------------------------------------------


def _outlook_closes_early(store, settings, outlook, monkeypatch):
    """Outlook closes with the lookalike's letter and bill here, and none of the real vendor's mail. The page's client."""
    monkeypatch.setattr(outlook_sync, "AT_ONCE", 5)
    monkeypatch.setattr(outlook_found, "look", lambda: outlook_found.Found(True, True, False, False, True, True, ""))
    monkeypatch.setattr(outlook_desktop, "available", lambda: "")
    _a_lookalikes_letter_first(outlook)
    outlook.mail("lookbill", "Invoice HP-105", "Invoice HP-105 is attached.", days=0.2, sender="ap@harborpolnt.com", name="Harborpoint AP",
                 attachments=[bill("HP-105", "3,300.00", "Harborpoint Supply", "November 9, 2026")])
    outlook.mail("good", "Invoice CT-9001", "Invoice attached.", days=0.3, sender="billing@contoso.com", attachments=[bill("CT-9001", "980.00", "Contoso Ltd", "November 4, 2026")])
    outlook.closes_after = 12
    client = TestClient(web.create_app(settings, store), headers=PAGE)
    _run(store, settings, outlook, monkeypatch)
    assert len(outlook.copied) == 12
    return client


def _to_pay(client) -> dict:
    return {one["invoice"]: one for group in client.get("/api/bills").json()["groups"] for one in group["bills"] if not one["locked"]}


def test_what_a_reading_outlook_closed_on_brought_waits_for_the_rest(store, settings, outlook, monkeypatch):
    client = _outlook_closes_early(store, settings, outlook, monkeypatch)
    letter = _letter(store)
    assert not fraud.attachments_locked(letter), "nothing here is like that address yet"
    assert fraud.model_waits(store) and [client.get(path).status_code for path in _file_pages(letter)] == [403] * 4
    assert "If Outlook is closed, open it" in client.get(_file_pages(letter)[0]).text
    to_pay = _to_pay(client)
    assert all("Not checked for payment fraud yet" in one["unchecked"] for one in to_pay.values()) and set(to_pay) == {"HP-105", "CT-9001"}
    # Another sync that doesn't get through changes nothing, nor does CloseDesk started again.
    outlook.closes_after = 2
    _run(store, settings, outlook, monkeypatch, now=NOW + timedelta(minutes=15))
    assert fraud.model_waits(store) and client.get(_file_pages(letter)[0]).status_code == 403
    outlook.closes_after = None
    _run(store, settings, outlook, monkeypatch, now=NOW + timedelta(minutes=30))
    assert not fraud.model_waits(store) and outlook_sync._Reading.of(store) is None
    assert fraud.attachments_locked(_letter(store)) and client.get(_file_pages(letter)[0]).status_code == 403
    to_pay = _to_pay(client)
    assert to_pay["CT-9001"]["unchecked"] == "" and to_pay["HP-105"]["caution"], "compared with the vendor's own mail now"


def test_disconnected_part_way_what_is_here_opens_and_its_bills_say_so(store, settings, outlook, monkeypatch):
    """Nothing more is coming then, so waiting for it would keep the files shut and the model off for good."""
    client = _outlook_closes_early(store, settings, outlook, monkeypatch)
    outlook_sync.disconnect(store)
    assert not fraud.model_waits(store) and client.get(_file_pages(_letter(store))[0]).status_code == 200
    assert {one["unchecked"] for one in _to_pay(client).values()} == {bills.PART_READ}
    assert "when you disconnected Outlook" in client.get("/bills").text and "when you disconnected Outlook" in client.get("/bills.csv").text
    outlook_sync.connect(store, calendar=False)
    assert fraud.model_waits(store) and client.get(_file_pages(_letter(store))[0]).status_code == 403
    outlook.closes_after = None
    _run(store, settings, outlook, monkeypatch, now=NOW + timedelta(minutes=30))
    assert fraud.attachments_locked(_letter(store)) and not fraud.model_waits(store)


def test_bills_not_checked_yet_say_so_wherever_they_are_given(store, settings, outlook, monkeypatch):
    client = _outlook_closes_early(store, settings, outlook, monkeypatch)
    said = "Not checked for payment fraud yet"
    assert client.get("/bills").text.count(said) == 2 and client.get("/bills.csv").text.count(said) == 2
    vendor = next(one["vendor_key"] for one in _to_pay(client).values() if one["invoice"] == "HP-105")
    assert said in client.get(f"/vendor/{vendor}").text

    def ask(question):
        return "".join(event["text"] for event in assistant.answer_stream(store, settings, question, today="2026-10-20") if event["type"] == "delta")

    for question in ("What bills do I have to pay?", "How much is invoice HP-105?", "What do we owe Harborpoint?", "When is HP-105 due?"):
        assert ask(question).count(said) == 1, question
    assert said not in ask("What can you do?")
    outlook.closes_after = None
    _run(store, settings, outlook, monkeypatch, now=NOW + timedelta(minutes=30))
    assert said not in client.get("/bills").text + client.get("/bills.csv").text + ask("What bills do I have to pay?")


def test_a_fraud_check_that_isnt_through_doesnt_say_nothing_is_wrong(store, settings, outlook, monkeypatch):
    client = _outlook_closes_early(store, settings, outlook, monkeypatch)
    one = next(email for email in store.list_emails(limit=-1) if email.subject == "Invoice HP-105")
    assert "still reading your mail" in client.get(f"/api/mail/{one.id}").json()["fraud"]["not_checked"]
    page = client.get(f"/inbox/{one.id}").text
    assert "not checked yet" in page and "nothing suspicious" not in page
    assert "may not be all" in client.get("/api/fraud").json()["checking"] and "may not be all" in client.get("/fraud").text
    mark = client.get("/api/day").json()["mail"], client.get("/api/state").json()["version"]
    outlook.closes_after = None
    _run(store, settings, outlook, monkeypatch, now=NOW + timedelta(minutes=30))
    good = next(email for email in store.list_emails(limit=-1) if email.subject == "Invoice CT-9001")
    assert client.get(f"/api/mail/{good.id}").json()["fraud"]["not_checked"] == "" and client.get("/api/fraud").json()["checking"] == ""
    assert "nothing suspicious" in client.get(f"/inbox/{good.id}").text and "may not be all" not in client.get("/fraud").text
    now = client.get("/api/day").json()["mail"], client.get("/api/state").json()["version"]
    assert mark[0] != now[0] and mark[1] != now[1]


def test_while_the_first_reading_is_on_nobody_is_told_to_save_emails_as_files(store, settings, outlook, monkeypatch):
    monkeypatch.setattr(outlook_found, "look", lambda: outlook_found.Found(True, True, False, False, True, True, ""))
    monkeypatch.setattr(outlook_desktop, "available", lambda: "")
    outlook_sync.connect(store, calendar=False)
    client = TestClient(web.create_app(settings, store), headers=PAGE)
    assert client.get("/api/state").json()["outlook_reading"] == "The first reading starts in a minute."
    page = client.get("/").text
    assert "Your mail comes from Outlook" in page and "Load sample mailbox" not in page
    outlook_sync.disconnect(store)
    assert client.get("/api/state").json()["outlook_reading"] == "" and "Load sample mailbox" in client.get("/").text
