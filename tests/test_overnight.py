"""Overnight runs and watch (overnight.py, cli.py): one run at a time, the digest window and sending it once."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
import textwrap
import time
from datetime import date, datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from helpers import only_here

from controller_inbox import cli
from controller_inbox.cli import watch_tick
from controller_inbox.config import Settings
from controller_inbox.digest import build_digest, digest_window
from controller_inbox.overnight import RunBusy, run_lock, run_overnight
from controller_inbox.store import Store


def test_the_digest_counts_every_email_in_its_window_past_a_thousand(loaded: Store, settings: Settings):
    base = loaded.list_emails(limit=1)[0]
    for i in range(1005):
        email = copy.deepcopy(base)
        email.id, email.flags, email.attachments, email.actions = f"busy-{i}", [], [], []
        email.received_at = f"2030-01-08T{10 + i // 3600:02d}:{i // 60 % 60:02d}:{i % 60:02d}+00:00"
        loaded.upsert_email(email)
    morning = datetime(2030, 1, 9, 7, 0, tzinfo=timezone.utc)
    payload = build_digest(loaded, as_of=date(2030, 1, 9), generated_at=morning, tz=timezone.utc, save=False)
    assert payload["kpis"]["emails"] == 1005


NY = ZoneInfo("America/New_York")


def _eml(path: Path, *, subject: str, body: str) -> None:
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = "Dana <dana@vendor.example>"
    message["Date"] = "Tue, 22 Sep 2026 09:00:00 -0400"
    message.set_content(body)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(message.as_bytes())


# watch rebuilds today's digest after new mail, even when another run saved it first; it sends nothing.
def test_watch_rebuilds_the_digest_after_new_mail_and_sends_nothing(settings: Settings, store: Store, monkeypatch):
    settings.ensure_data_dir()
    settings.azure_client_id, settings.digest_hour = "client-id", 7
    monkeypatch.setattr(cli, "_graph_mailbox", lambda _settings: object())
    monkeypatch.setattr(cli, "ingest_mailbox", lambda *a, **k: [])
    morning = datetime(2026, 9, 22, 8, 0, tzinfo=settings.tz)
    build_digest(store, as_of=morning.date(), generated_at=morning, tz=settings.tz)  # the 06:30 overnight run

    quiet = watch_tick(settings, store, now=morning.replace(hour=9))
    assert quiet["digest"] is None and "send" not in quiet

    _eml(settings.inbox_incoming / "late.eml", subject="Late invoice", body="Invoice INV-77 for $90.00.")
    later = watch_tick(settings, store, now=morning.replace(hour=10))
    assert later["digest"] is not None, "new mail rebuilds today's digest"
    assert "Late invoice" in store.get_digest(morning.date().isoformat())["markdown"]


def test_digest_send_no_longer_sends_and_says_so(settings: Settings, store: Store, monkeypatch, capsys):
    # A scheduled "digest --send" from before still runs: it writes the digest and says it isn't emailed.
    monkeypatch.setattr(cli, "load_settings", lambda *a, **k: settings)
    settings.ensure_data_dir()
    assert cli.main(["digest", "--send", "--date", "2026-09-22"]) == 0
    said = capsys.readouterr().out
    assert "no longer emailed" in said and "sends nothing" in said
    assert not hasattr(cli, "_send_digest")


def test_the_overnight_summary_is_written_in_full_to_a_windows_log(settings: Settings, store: Store, monkeypatch):
    """The scheduled run on Windows writes to a log file in the Windows code page (cp1252): a file name it has no
    letters for is written with "?" in their place, and the rest of the summary still follows."""
    import io

    from controller_inbox import overnight

    monkeypatch.setattr(cli, "load_settings", lambda *a, **k: settings)
    monkeypatch.setattr(overnight, "run_overnight", lambda *a, **k: {
        "headline": "3 of 5 emails need you.", "ingested": 2, "read_by_bionic": 0, "folders": {"important": 1, "informational": 1, "reference": 1},
        "failed_files": [{"file": "发票 ✅.msg", "error": "Not a valid .msg"}], "waiting_on_bionic": 0, "digest_path": "d.md", "log_path": "l.md"})
    log = io.BytesIO()
    for name in ("stdout", "stderr"):
        monkeypatch.setattr(sys, name, io.TextIOWrapper(log, encoding="cp1252", write_through=True))
    assert cli.main(["overnight"]) == 0
    written = log.getvalue().decode("cp1252")
    assert "Could not read ?? ?.msg" in written and written.rstrip().endswith("Log: l.md")


# One failing check does not stop watch.
def test_watch_keeps_running_after_a_failed_check(settings: Settings, store: Store, monkeypatch, capsys):
    calls = []

    def tick(*_a, **_k):
        calls.append(1)
        if len(calls) == 1:
            raise ConnectionError("graph is down")
        return {"records": [], "read": 0, "digest": None, "send": False, "busy": False}

    class Stop(Exception):
        pass

    def sleep(_seconds):
        if len(calls) >= 3:
            raise Stop

    monkeypatch.setattr(cli, "watch_tick", tick)
    monkeypatch.setattr(cli.time, "sleep", only_here(sleep))
    with pytest.raises(Stop):
        cli._watch(settings, store, once=False)
    assert len(calls) == 3
    assert "this check failed (ConnectionError" in capsys.readouterr().out
    calls.clear()
    assert cli._watch(settings, store, once=True) == 1


# One run at a time across processes; WAL and a busy timeout on every connection.
def test_a_second_run_is_skipped_while_one_holds_the_lock(settings: Settings, store: Store, capsys, monkeypatch):
    settings.ensure_data_dir()
    _eml(settings.inbox_incoming / "one.eml", subject="Vendor call", body="Can we talk tomorrow?")
    with run_lock(settings) as first:
        assert first
        with run_lock(settings) as second:
            assert not second
        with pytest.raises(RunBusy):
            run_overnight(store, settings, sync_graph=False)
        busy = watch_tick(settings, store)
        assert busy["busy"] and busy["records"] == []
        assert store.counts()["emails"] == 0
    assert watch_tick(settings, store)["records"]


def test_the_lock_holds_across_processes(settings: Settings):
    settings.ensure_data_dir()
    ready = settings.data_dir / "ready"
    release = settings.data_dir / "release"
    # The other process holds the lock until this test has tried it and says to let go.
    script = textwrap.dedent(
        f"""
        import time
        from pathlib import Path
        from controller_inbox.config import Settings
        from controller_inbox.overnight import run_lock
        settings = Settings(data_dir={str(settings.data_dir)!r}, inbox_dir={str(settings.inbox_dir)!r}, _env_file=None)
        with run_lock(settings) as got:
            Path({str(ready)!r}).write_text(str(got))
            deadline = time.monotonic() + 60
            while not Path({str(release)!r}).exists() and time.monotonic() < deadline:
                time.sleep(0.02)
        """
    )
    child = subprocess.Popen([sys.executable, "-c", script])
    try:
        # Starting a second Python can take several seconds on a slow machine (CI's Windows).
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if ready.exists() and ready.read_text():
                break
            time.sleep(0.05)
        assert ready.read_text() == "True"
        with run_lock(settings) as got:
            assert not got
    finally:
        release.write_text("go")
        child.wait(timeout=20)
    with run_lock(settings) as got:
        assert got, "released when the other process finished"


# Working-day lookback, literal LIKE patterns, and a complete sample clear-out.
def test_lookback_counts_working_days():
    monday = date(2026, 9, 21)
    assert digest_window(monday, NY, 1)[0].date() == date(2026, 9, 18)
    assert digest_window(monday, NY, 2)[0].date() == date(2026, 9, 17)
    assert digest_window(date(2026, 9, 23), NY, 3)[0].date() == date(2026, 9, 18)


def test_a_weekly_meeting_with_no_end_is_still_on_the_calendar_months_later(store: Store, settings: Settings):
    """A repeating invitation is expanded over the months around when it was read; the overnight run expands it
    again once those months run short, from the invitation kept with the email (its text, or its file)."""
    from datetime import timedelta

    from controller_inbox import calendar_events as cal
    from controller_inbox.models import AttachmentRecord, DocumentType, ExtractedFields
    from controller_inbox.extract import sha256_bytes
    from test_links import _record

    read_at = datetime(2026, 10, 5, 12, 0, tzinfo=timezone.utc)
    later = read_at + timedelta(days=200)
    settings.ensure_data_dir()

    def weekly(uid: str) -> str:
        return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nMETHOD:REQUEST\r\nBEGIN:VEVENT\r\n"
                f"UID:{uid}\r\nSUMMARY:Close sync {uid}\r\nDTSTART:20261005T140000Z\r\nDTEND:20261005T143000Z\r\nRRULE:FREQ=WEEKLY\r\n"
                "ORGANIZER:mailto:maya@taz.com\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")

    for email_id, uid, kept_as, flags in (("text", "W1", "text", ()), ("file", "W2", "file", ()), ("held", "W3", "text", ("fraud_risk",))):
        data = weekly(uid)
        record = _record(email_id, sender="maya@taz.com", flags=flags)
        record.attachments = [AttachmentRecord(id=f"{email_id}:0", email_id=email_id, filename="invite.ics", content_type="text/calendar",
                                               size_bytes=len(data), sha256=sha256_bytes(data.encode()),
                                               extracted_text=data if kept_as == "text" else "Close sync (calendar invitation)",
                                               document_type=DocumentType.OTHER, document_confidence=0, extracted_fields=ExtractedFields())]
        store.upsert_email(record)
        if kept_as == "file":
            (settings.inbox_extracted / email_id).mkdir(parents=True)
            (settings.inbox_extracted / email_id / "invite.ics").write_text(data, encoding="utf-8", newline="")
        store.save_invites(email_id, cal.from_ics(data, email_id=email_id, now=read_at), sender="maya@taz.com", received=record.received_at,
                           expanded=read_at.isoformat())

    week = (later.isoformat(), (later + timedelta(days=7)).isoformat())
    assert store.meetings_between(*week) == [], "past the months it was expanded over"
    assert cal.refresh_invites(store, settings, now=read_at + timedelta(days=10)) == 0, "expanded recently: left as it is"
    assert cal.refresh_invites(store, settings, now=later, limit=1) == 1, "a few at a time"
    summary = run_overnight(store, settings, now=later, sync_graph=False)
    assert summary["meetings_refreshed"] == 1
    assert sorted(m["uid"] for m in store.meetings_between(*week)) == ["W1", "W2"], "held mail is never read again"
    assert cal.refresh_invites(store, settings, now=later) == 0


def test_the_watcher_and_the_tools_date_the_samples_digest_on_its_own_day(loaded: Store, settings: Settings):
    """As the pages do: not a digest of a day in December with every task of the sample's overdue."""
    from controller_inbox import cli, tools

    settings.ensure_data_dir()
    result = cli.watch_tick(settings, loaded, force_digest=True, now=datetime(2026, 12, 21, 9, 0, tzinfo=settings.tz))
    assert result["digest"]["date"] == "2026-09-22" and loaded.get_digest("2026-12-21") is None
    assert tools.build_digest_tool(loaded, settings)["date"] == "2026-09-22"


def test_a_run_on_the_sample_alone_writes_the_digest_of_the_samples_day(loaded: Store, settings: Settings):
    """Processed on a real day in December, the sample's digest is of its own day in September, as Today is: not one of
    the real day with every task overdue. With mail of the person's own, it is the real day's."""
    december = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)
    settings.ensure_data_dir()
    run = run_overnight(loaded, settings, sync_graph=False, now=december)
    assert [row["period_date"] for row in loaded.list_digests()] == ["2026-09-22"]
    payload = json.loads(loaded.get_digest("2026-09-22")["payload"])
    assert payload["kpis"]["overdue_actions"] == 0 and "overdue" not in payload["headline"]
    assert Path(run["digest_path"]).name == "2026-09-22.md"

    with loaded.connect() as conn:
        conn.execute("UPDATE emails SET source = 'folder' WHERE id = 'demo-newsletter'")
    run_overnight(loaded, settings, sync_graph=False, now=december)
    assert [row["period_date"] for row in loaded.list_digests()] == ["2026-12-21", "2026-09-22"]
