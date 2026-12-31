"""Read Outlook .msg / .eml files, and loose attachments, from a drop folder."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import logging
import mimetypes
import os
import quopri
import re
import shutil
import sqlite3
import time
import zipfile
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone
from email.header import decode_header, make_header
from email.parser import BytesParser
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path

from controller_inbox import backups, config, links, long_scans, mail_headers, mail_parts, sealed, tnef, trouble, unread_files
from controller_inbox.actions import local_today
from controller_inbox.body_pictures import BodyPictures, is_picture
from controller_inbox.config import Settings, plain_form
from controller_inbox.digest import write_digest_files
from controller_inbox.documents import decode_text
from controller_inbox.extract import _rtf_text, explode_archives, extraction_failed, html_to_text, sha256_bytes
from controller_inbox.mail_identity import file_id, find_existing, stable_id, tidy
from controller_inbox.models import AttachmentRecord, RawAttachment, RawMessage, Reading
from controller_inbox.patterns import when_used
from controller_inbox.pipeline import attachment_text, process_message
from controller_inbox.store import Store


# extract-msg logs every Outlook property it doesn't know, and every attachment it can't make out (``_msg_attachments``
# says which those are); the email still reads fine.
logging.getLogger("extract_msg").setLevel(logging.CRITICAL)
log = logging.getLogger(__name__)

MESSAGE_SUFFIXES = {".msg", ".eml"}
# Compared in lower case. Windows writes desktop.ini and Thumbs.db into folders; Office's "~$" lock files are
# skipped by their prefix (``_files``).
SKIP_NAMES = {".gitkeep", ".ds_store", "desktop.ini", "thumbs.db"}
# What browsers call a file while they save it into the folder: left alone until it has its own name.
HALF_SAVED = {".crdownload", ".part", ".partial", ".download", ".opdownload"}


def ingest_folder(
    store: Store,
    settings: Settings,
    *,
    now: datetime | None = None,
    report: dict | None = None,
    on_progress: Callable[[int, int, str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> list:
    """Read everything in the drop folder. Returns the records that were read.

    ``report`` (when given) is filled with ``read``, ``already_read`` (same mail
    dropped again; only files it brings that aren't stored yet are added), ``failed`` rows, and ``waiting``
    (names of files left for a later run: still being copied in, or waiting for their message), which ``left``
    says in words for the pages (``left_said``). ``calendar`` says what a calendar file dropped in brought.
    A file that cannot be read moves to ``inbox/failed`` with a note, so it is
    not retried on every run. ``should_stop``: asked before each file, and before each page of a scan; the files left
    stay where they are for the next run.
    """
    settings.ensure_data_dir()
    report = report if report is not None else {}
    report.update({"read": 0, "already_read": 0, "failed": [], "waiting": [], "left": "", "calendar": ""})
    from controller_inbox import mail_zip
    from controller_inbox.pipeline import finish_filing

    finish_filing(store, settings, now=now)
    records = []
    seen: set[str] = set()
    blocked: list[str] = []  # why CloseDesk couldn't keep a message's files, one for each message
    stuck_read: list[str] = []  # read, and still in the drop folder: the move didn't happen
    in_use = _half_saved(settings.inbox_incoming)  # being downloaded, or a zip still being copied in
    dealt_with: list[Path] = []  # read, or named as unreadable: no longer waiting, wherever they are
    whole = _take_zips_apart(store, settings, report, should_stop, in_use=in_use, blocked=blocked, stuck=stuck_read, dealt_with=dealt_with)
    batches = [batch for batch in collect_batches(settings, report["waiting"]) if batch[0] not in whole]
    alone = list(report["waiting"])  # waiting for their message; what is added below is still in use
    report["waiting"] += in_use
    reading = _BeingRead(store, settings)
    batches.sort(key=reading.last)  # what may take long comes after the rest, which stays in its order
    busy = _still_copying([file for path, sidecars in batches for file in (path, *sidecars)])
    sample_checked = False
    stopped = ""
    calendars: list[tuple[str, int]] = []  # each calendar file dropped in by itself, and how many meetings it put there
    stuck_unread: list[str] = []  # the same, for files that couldn't be read
    for index, (path, sidecars) in enumerate(batches, start=1):
        if should_stop and should_stop():
            stopped = _stopped_said(len(batches) - index + 1, "You clicked Stop.")
            break
        if on_progress:
            on_progress(index, len(batches), path.name)
        owned = [path, *sidecars] if path.suffix.lower() in MESSAGE_SUFFIXES else [path]
        if any(file in busy for file in owned):
            # Still being copied in: leave it for the next run instead of reading half a file.
            report["waiting"].append(path.name)
            continue
        cleared = 0
        try:
            if not reading.begin(path):
                raise unread_files.NotForReading(KEEPS_CLOSING)
            raw = _read_batch(path, sidecars)
            existing = find_existing(store, raw)
            # Of another copy of a stored message only files it doesn't hold yet are read and added.
            keep_new_files(store, settings, raw, existing)
            if existing is not None:
                if existing.source == "outlook":
                    # Synced from Outlook first, and now dropped in by hand too: the user's own copy, which a deletion
                    # in Outlook no longer removes.
                    store.keep_outlook_copy(existing.id)
            # A copy that brings no new file is already read, however it was filed: reading it again would put
            # back the tasks the user snoozed, and a copy without a subject or date would rename and redate it.
            if not raw.brings_files and (raw.id in seen or existing is not None):
                report["already_read"] += 1
                # A path that leads nowhere was noted just before CloseDesk was closed, ahead of the move.
                unplaced = existing is not None and not (existing.source_path and os.path.exists(existing.source_path))
                _file_away(store, settings, path, owned, raw.id if unplaced else "")
                stuck_read += _still_in_place(owned)
                dealt_with += owned
                _note_calendar(store, path, existing.id if existing is not None else raw.id, calendars, now)
                continue
            if raw.id in seen:
                records = [item for item in records if item.id != raw.id]
            seen.add(raw.id)
            if not sample_checked:
                # Only once a real message has parsed, so a bad file cannot empty the board.
                sample_checked = True
                if not store.real_mail_count():
                    cleared = remove_sample(store, settings)
                    report["sample_cleared"] = cleared
            # The files are saved first: an email is only stored once everything that came with it is.
            write_extracted(settings, raw)
            with long_scans.stopped_by(should_stop):
                record = process_message(raw, store, settings, now=now)
        except PermissionError as exc:
            if _closedesks_own(exc, settings):
                # A file CloseDesk writes itself: nothing is being copied, and it says so until someone puts it right.
                log.warning("Couldn't keep what %s holds", path.name, exc_info=True)
                blocked.append(trouble.not_allowed(exc))
            else:
                # Windows: another program (Outlook, Explorer's copy) still holds the file open.
                log.info("%s is in use; it will be read on the next run", path)
                report["waiting"].append(path.name)
            if cleared:
                sample_checked = restore_sample(store, settings, report, now)
            continue
        except Exception as exc:
            why = trouble.said(exc, settings.data_dir)
            if why:
                backups.note_damage(settings, exc)
                # The disk is full, or the database is in use or damaged: nothing is wrong with the file, and the next ones would
                # fail the same way. They all stay where they are for the next run.
                log.warning("Stopped at %s", path.name, exc_info=True)
                stopped = _stopped_said(len(batches) - index + 1, why)
                if cleared:
                    restore_sample(store, settings, report, now)
                break
            log.warning("Couldn't read %s", path.name, exc_info=True)
            unread_files.note(store, path.name, exc, _quarantine(settings, owned, exc))
            stayed = _still_in_place(owned)
            stuck_unread += stayed
            dealt_with += owned
            report["failed"].append({"file": path.name, "error": str(exc)[:300], "moved": path.name not in stayed})
            if cleared:
                sample_checked = restore_sample(store, settings, report, now)
            continue
        # Stored, so on the board: what goes wrong from here is logged, and the file isn't reported unreadable.
        archived = _file_away(store, settings, path, owned, record.id)
        stuck_read += _still_in_place(owned)
        dealt_with += owned
        if archived:
            record.source_path = str(archived)
        records.append(record)
        _note_calendar(store, path, record.id, calendars, now)
        if existing is None:
            report["read"] += 1
        else:
            report["already_read"] += 1
    reading.end(whole=not stopped)
    _keep_stayed(store, dealt_with)
    mail_zip.tidy(settings.inbox_incoming)
    report["calendar"] = calendar_said(calendars, now)
    kept_out = _stopped_said(len(blocked), blocked[0]) if blocked else ""
    stuck = stuck_said(settings, stuck_read, stuck_unread)
    report["left"] = " ".join(filter(None, [kept_out, stopped, stuck, left_said(alone, report["waiting"][len(alone):])]))
    if not stopped:
        stamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
        # Not ``last_sync_at``: that is the Graph cursor, and a folder import must not move it.
        store.set_state("last_folder_ingest", stamp)
    return records


def _take_zips_apart(
    store: Store, settings: Settings, report: dict, should_stop: Callable[[], bool] | None, *, in_use: list[str], blocked: list[str], stuck: list[str],
    dealt_with: list[Path],
) -> set[Path]:
    """Zips of saved emails become those emails (mail_zip.py). Returns the zips this run leaves where they are, each
    named in one of the lists: still in use, kept out by the computer's own trouble, or taken apart and not moved (those
    are ``dealt_with``: they don't wait to be read)."""
    from controller_inbox import mail_zip

    batches = collect_batches(settings)
    zips = [path for path, beside in batches if path.suffix.lower() == ".zip" and not beside and path.is_relative_to(settings.inbox_incoming)]
    if not zips:
        return set()
    taken = {path.stem.casefold() for path, _beside in batches if path.suffix.lower() in MESSAGE_SUFFIXES}
    whole = _still_copying(zips)
    in_use += sorted(path.name for path in whole)
    for path in zips:
        if path in whole:
            continue
        try:
            left = mail_zip.unpack(path, settings.inbox_incoming, taken, should_stop)
        except mail_zip.Stopped:
            break  # the run stops at its first file, and says what is left
        except OSError as exc:
            log.warning("Couldn't take %s apart", path.name, exc_info=True)
            whole.add(path)
            if exc.filename == str(path) and isinstance(exc, PermissionError):
                in_use.append(path.name)
            else:
                blocked.append(trouble.said(exc, settings.data_dir) or trouble.not_allowed(exc) or "Its emails couldn't be saved in the drop folder.")
            continue
        if left is None:
            continue
        if not left:
            _archive(settings, [path])
        else:
            said = unread_files.NotForReading(mail_zip.left_said(left))
            unread_files.note(store, path.name, said, _quarantine(settings, [path], said))
            report["failed"].append({"file": path.name, "error": str(said)[:300], "moved": not path.exists()})
        if path.exists():
            whole.add(path)  # taken apart: not read as one file as well
            dealt_with.append(path)
            if not left:
                stuck.append(path.name)
    return whole


def _half_saved(folder: Path) -> list[str]:
    return [path.name for path in folder.glob("*") if path.suffix.lower() in HALF_SAVED and not path.name.startswith(".")]


def _calendar_days(now: datetime | None) -> tuple[datetime, datetime]:
    from controller_inbox import calendar_events

    today = now or datetime.now(timezone.utc)
    return today - calendar_events.WINDOW_BACK, today + calendar_events.WINDOW_AHEAD


def _note_calendar(store: Store, path: Path, email_id: str, calendars: list[tuple[str, int]], now: datetime | None) -> None:
    """How many meetings a calendar file has in the days around today: a repeating one counts once."""
    from controller_inbox.fraud import attachments_locked

    if path.suffix.lower() not in (".ics", ".vcs"):
        return
    try:
        email = store.get_email(email_id)
        if email is not None and not attachments_locked(email):
            first, last = (f"{day:%Y-%m-%d}" for day in _calendar_days(now))
            shown = {meeting.uid for meeting in store.email_meetings(email_id) if not meeting.cancelled and first <= meeting.start[:10] <= last}
            calendars.append((path.name, len(shown)))
    except sqlite3.Error:  # the calendar itself is read; only this line about it is missing
        log.warning("Couldn't count the meetings of %s", path.name, exc_info=True)


def calendar_said(calendars: list[tuple[str, int]], now: datetime | None = None) -> str:
    """What the calendar files dropped in brought: "12 meetings from calendar.ics are on your calendar." """
    said = []
    if count := sum(found for _name, found in calendars):
        said.append(f"{count:,} meeting{'' if count == 1 else 's'} from {_named_few([name for name, found in calendars if found])} "
                    f"{'is' if count == 1 else 'are'} on your calendar.")
    if none := [name for name, found in calendars if not found]:
        first, last = _calendar_days(now)
        said.append(f"{_named_few(none)} {'has' if len(none) == 1 else 'have'} no meeting from {first:%B} {first.day}, {first.year} to "
                    f"{last:%B} {last.day}, {last.year}, so your calendar shows nothing new for those days.")
    return " ".join(said)


def _closedesks_own(exc: PermissionError, settings: Settings) -> bool:
    """Whether what was refused is a file CloseDesk keeps for itself, not one in the drop folder."""
    if not exc.filename:
        return False
    refused = Path(plain_form(str(exc.filename)))  # Windows gives it as it was opened (config.long_path)
    if any(refused.is_relative_to(folder) for folder in (settings.inbox_incoming, settings.inbox_attachments)):
        return False  # also when a settings file puts the drop folder inside the data folder
    return any(refused.is_relative_to(folder) for folder in (settings.inbox_extracted, settings.data_dir))


# Files of this size are read after the others: a long scan, or something damaged.
LARGE_BYTES = 20_000_000
# Times CloseDesk may be closed while it reads one file before the file is set aside.
CLOSED_MOST = 3
KEEPS_CLOSING = (
    f"CloseDesk was closed {CLOSED_MOST} times while it was reading this file, so it reads your other mail without it. Open the file in "
    "its own program to see what it says. To have CloseDesk try again, put it back in the drop folder."
)


class _BeingRead:
    """Which dropped file is being read, kept in the database: one CloseDesk was closed on (or that made it stop) isn't
    the first it reads when it is opened again, and one that keeps doing so is set aside."""

    KEY = "folder_file_being_read"  # {"now": the file, "closed": {file: times CloseDesk was closed on it}}

    def __init__(self, store: Store, settings: Settings) -> None:
        self.store, self.root = store, settings.inbox_incoming.parent
        kept = _kept_state(store, self.KEY)
        self.closed: dict[str, int] = kept.get("closed") or {}
        if was := kept.get("now"):
            self.closed[was] = self.closed.get(was, 0) + 1
        self.now = ""

    def _name(self, path: Path) -> str:
        """The file as it is now: another one saved under its name isn't it."""
        try:
            return f"{path.relative_to(self.root)}:{path.stat().st_size}"
        except (OSError, ValueError):
            return str(path)

    def last(self, batch: tuple[Path, list[Path]]) -> tuple[int, bool]:
        path, sidecars = batch
        try:
            size = sum(file.stat().st_size for file in (path, *sidecars))
        except OSError:
            size = 0
        return self.closed.get(self._name(path), 0), size >= LARGE_BYTES

    def begin(self, path: Path) -> bool:
        """Whether to read this file, which is kept as being read now."""
        self.closed.pop(self.now, None)  # the one before was read, or set aside
        self.now = self._name(path)
        if self.closed.get(self.now, 0) >= CLOSED_MOST:
            self.closed.pop(self.now)
            self.now = ""
            self._keep()
            return False
        self._keep()
        return True

    def end(self, *, whole: bool) -> None:
        """The run is over, and no file is being read. ``whole``: it got to the last file."""
        self.closed.pop(self.now, None)
        if self.now or self.closed:
            self.now, self.closed = "", {} if whole else self.closed
            try:
                self._keep()
            except sqlite3.Error:  # what stopped the run (the disk is full, say) stops this too; the run says so
                log.warning("Couldn't note that the run ended", exc_info=True)

    def _keep(self) -> None:
        self.store.set_state(self.KEY, json.dumps({"now": self.now, "closed": self.closed}))


def _stopped_said(count: int, why: str) -> str:
    """What a run says when the computer's own trouble (trouble.py) stopped it before the last file."""
    left = "1 file wasn't read and stays" if count == 1 else f"{count} files weren't read and stay"
    return f"{left} in the drop folder. {why} {'It is' if count == 1 else 'They are'} read on the next run."


def left_said(alone: list[str], in_use: list[str]) -> str:
    """The files a run left where they are, and what becomes of them: those waiting for their message, and those
    another program still has open or is still copying."""
    said = []
    if alone:
        one = len(alone) == 1
        said.append(
            f"{_named_few(alone)} {'is' if one else 'are'} waiting for {'its' if one else 'their'} message: name "
            f"{'its' if one else 'their'} folder exactly like the message, or leave {'it' if one else 'them'} there and "
            f"{'it is' if one else 'they are'} read without it after a day."
        )
    if in_use:
        one = len(in_use) == 1
        said.append(f"{_named_few(in_use)} {'is' if one else 'are'} still being copied or open in another program, and {'is' if one else 'are'} read next time.")
    return " ".join(said)


def _still_in_place(paths: list[Path]) -> list[str]:
    """The names of the files that are still where they were after they should have been moved."""
    return [path.name for path in paths if os.path.exists(path)]


_STAYED_KEY = "drop_folder_stayed"


def _file_mark(path: Path) -> str:
    """A file by its place, size and time: saved again under its name, it is another one. "" when it isn't there."""
    try:
        stat = path.stat()
    except OSError:
        return ""
    return f"{path}|{stat.st_size}|{stat.st_mtime_ns}"


def _stayed(store: Store) -> list[str]:
    try:
        marks = json.loads(store.get_state(_STAYED_KEY) or "[]")
    except ValueError:
        return []
    return marks if isinstance(marks, list) else []


def _keep_stayed(store: Store, paths: list[Path]) -> None:
    """Note the files this run dealt with that couldn't be moved out of the drop folder, beside those of earlier runs."""
    before = _stayed(store)
    here = {mark for path in paths if (mark := _file_mark(path))}
    here |= {mark for mark in before if isinstance(mark, str) and _file_mark(Path(mark.rsplit("|", 2)[0])) == mark}
    if sorted(here) != before:
        store.set_state(_STAYED_KEY, json.dumps(sorted(here)))


def waiting_files(store: Store, settings: Settings) -> int:
    """How many dropped files the next run has to read, a message and the files beside it being one. Asked every few
    seconds by the open pages: the folder is only listed, and no file is opened. One that was read, or named as
    unreadable, and couldn't be moved away isn't counted."""
    try:
        batches = collect_batches(settings)
    except OSError:
        return 0
    stuck = stuck_files(store)
    return sum(1 for path, _sidecars in batches if not stuck(path))


def stuck_files(store: Store) -> Callable[[Path], bool]:
    """Whether a file was dealt with already and couldn't be moved out of the drop folder: asked of each in turn."""
    stayed = set(_stayed(store))
    return lambda path: bool(stayed) and _file_mark(path) in stayed


def stuck_said(settings: Settings, read: list[str], unread: list[str]) -> str:
    """The files a run couldn't move out of the drop folder, and what to check, or ""."""
    if not read and not unread:
        return ""
    said, folders = [], []
    if read:
        said.append(f"CloseDesk read {_named_few(read)} but couldn't move {'it' if len(read) == 1 else 'them'} out of the drop folder.")
        folders.append(settings.inbox_processed)
    if unread:
        one = len(unread) == 1
        said.append(
            f"{_named_few(unread)} couldn't be read and couldn't be moved to the folder for such files either: "
            f"{'it is' if one else 'they are'} still in the drop folder."
        )
        folders.append(settings.inbox_failed)
    them = "it" if len(read) + len(unread) == 1 else "them"
    checked = ", ".join(map(str, [settings.inbox_incoming, *folders]))
    said.append(
        f"Check that these folders and the files in them aren't read-only ({checked}), that no other program has {them} open and that "
        f"your security software isn't blocking CloseDesk. CloseDesk tries again on the next run."
    )
    return " ".join(said)


def _named_few(names: list[str], most: int = 3) -> str:
    """ "a.pdf", "a.pdf and b.pdf", "a.pdf, b.pdf, c.pdf and 4 more"."""
    shown = names[:most]
    rest = [f"{len(names) - most} more"] if len(names) > most else []
    parts = shown + rest
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"


def remove_sample(store: Store, settings: Settings) -> int:
    """Remove the sample mailbox and the files CloseDesk wrote for it: its emails' kept files, and the digest files that
    tell of sample mail only. Anything else in those folders stays, and so does a file another program has open."""
    sample = store.sample_files()
    cleared = store.clear_sample()
    if not cleared:
        return 0
    for email_id, files in sample.items():
        folder = kept_folder(settings, email_id)
        for filename, fingerprint in files:
            path = folder / safe_filename(filename)
            try:
                # Only as CloseDesk wrote it: one saved over since is someone's own.
                if sha256_bytes(path.read_bytes()) == fingerprint:
                    path.unlink()
            except OSError:
                log.info("%s was left where it is", path, exc_info=True)
        with contextlib.suppress(OSError):
            folder.rmdir()  # only when nothing is left in it
    for told in settings.digest_dir.glob("*.json"):
        try:
            named = set(_emails_named(json.loads(told.read_text(encoding="utf-8"))))
            if named and named <= sample.keys():
                for kind in (".md", ".html", ".json"):
                    told.with_suffix(kind).unlink(missing_ok=True)
        except (OSError, ValueError):
            log.info("%s was left where it is", told, exc_info=True)
    return cleared


def _emails_named(part):
    """The ids of the emails a digest's saved figures name."""
    if isinstance(part, dict):
        # A task's row has its own "id" beside the email's: an email's row has only "id".
        email_id = part.get("email_id") or part.get("id")
        if isinstance(email_id, str) and email_id:
            yield email_id
        part = list(part.values())
    if isinstance(part, list):
        for one in part:
            yield from _emails_named(one)


def restore_sample(store: Store, settings: Settings, report: dict, now: datetime | None) -> bool:
    """The first real message failed after the sample was cleared: put the sample back, so a bad
    file never leaves an empty board. Returns whether the sample check is still done."""
    if store.real_mail_count():
        return True
    from controller_inbox.cli import DEMO_NOW, make_digest
    from controller_inbox.pipeline import ingest_demo

    try:
        ingest_demo(store, settings, now=now)
        # Its digest went with it too (``remove_sample``), so it is written again, as loading the sample writes it.
        as_of = local_today(settings.tz, DEMO_NOW)
        write_digest_files(make_digest(store, settings, as_of=as_of, now=DEMO_NOW.astimezone(settings.tz)), settings.digest_dir, as_of.isoformat())
    except Exception:
        log.warning("Couldn't restore the sample mailbox", exc_info=True)
    report.pop("sample_cleared", None)
    return False


def _read_batch(path: Path, sidecars: list[Path]) -> RawMessage:
    """One message (with its sidecar files) or one loose file, with attachment names made unique."""
    if path.suffix.lower() in MESSAGE_SUFFIXES:
        raw = _parse_message(path)
        for extra in sidecars:
            raw.attachments.append(_file_attachment(extra))
            raw.has_attachments = True
        if raw.before is not None:
            raw.before.files = unique_attachments([*raw.before.files, *map(_file_attachment, sidecars)])
    else:
        raw = _standalone(path)
    raw.attachments = unique_attachments(raw.attachments)
    return raw


SETTLE_SECONDS = 2.0
SETTLE_PROBE_SECONDS = 0.25
# A program can make a file first and write it a while later: one this new with nothing in it yet is left for the next
# run, not reported as empty.
EMPTY_WAIT_SECONDS = 60.0


def _still_copying(paths: list[Path]) -> set[Path]:
    """Files written in the last couple of seconds that are still growing or still locked.

    One short pause covers every fresh file at once; a file that has finished copying is read now.
    """
    fresh: dict[Path, tuple[int, int]] = {}
    busy: set[Path] = set()
    now = time.time()
    for path in paths:
        try:
            stat = path.stat()
        except OSError:
            continue
        if now - stat.st_mtime < SETTLE_SECONDS:
            fresh[path] = (stat.st_size, stat.st_mtime_ns)
        elif not stat.st_size and now - stat.st_mtime < EMPTY_WAIT_SECONDS:
            busy.add(path)
    if not fresh:
        return busy
    time.sleep(SETTLE_PROBE_SECONDS)
    for path, before in fresh.items():
        try:
            stat = path.stat()
            with path.open("rb"):
                pass
        except OSError:
            busy.add(path)
            continue
        if (stat.st_size, stat.st_mtime_ns) != before or not stat.st_size:
            busy.add(path)
    return busy


def collect_messages(settings: Settings) -> list[tuple[RawMessage, list[Path]]]:
    """Backwards-compatible helper used by tests that inspect parsed messages."""
    parsed = []
    for path, sidecars in collect_batches(settings):
        owned = [path, *sidecars] if path.suffix.lower() in MESSAGE_SUFFIXES else [path]
        parsed.append((_read_batch(path, sidecars), owned))
    return parsed


def collect_batches(settings: Settings, waiting: list[str] | None = None) -> list[tuple[Path, list[Path]]]:
    """Each message with the files that belong to it, then the loose files. Files left for a later run (an
    attachments folder still waiting for its message) are named in ``waiting``."""
    incoming = [p for p in _files(settings.inbox_incoming)]
    attachment_files = [p for p in _files(settings.inbox_attachments)]
    messages = [p for p in incoming if p.suffix.lower() in MESSAGE_SUFFIXES]
    loose = [p for p in incoming if p.suffix.lower() not in MESSAGE_SUFFIXES]
    batches: list[tuple[Path, list[Path]]] = []

    files = _FilesOfMessages(loose + attachment_files, {settings.inbox_incoming.resolve(), settings.inbox_attachments.resolve()})
    for path in messages:
        sidecars = files.take(path)
        batches.append((path, sidecars))

    # A file in inbox/attachments/<name>/ whose message isn't here (read on an earlier run, or named otherwise)
    # is read as a loose file, so it still reaches the board. The folder is often copied in before its message
    # is saved, so it is only read on its own once nothing in it has changed for a day; until then it waits.
    orphans: dict[Path, list[Path]] = {}
    attachments_root = settings.inbox_attachments
    for path in loose + attachment_files:
        if files.took(path):
            continue
        if path.parent != settings.inbox_incoming and path.parent != attachments_root:
            try:
                folder = attachments_root / path.relative_to(attachments_root).parts[0]
            except ValueError:
                folder = None
            if folder is not None:
                orphans.setdefault(folder, []).append(path)
                continue
        batches.append((path, []))
    now = time.time()
    for folder, files in orphans.items():
        if now - _newest_mtime(files) < ORPHAN_WAIT_SECONDS:
            if waiting is not None:
                waiting.extend(path.name for path in files)
            continue
        batches.extend((path, []) for path in files)
    return batches


# How long files in inbox/attachments/<name>/ wait for their message before they are read without it.
ORPHAN_WAIT_SECONDS = 24 * 60 * 60


def _newest_mtime(paths: list[Path]) -> float:
    newest = 0.0
    for path in paths:
        try:
            stat = path.stat()
            # A copy keeps its old modified time (Explorer, robocopy): when it arrived is the later of the two.
            newest = max(newest, stat.st_mtime, stat.st_ctime)
        except OSError:
            continue
    return newest


class _FilesOfMessages:
    """The loose files, looked up by the message they belong to: "<stem>.pdf" beside it, or anything in a folder named
    "<stem>". The drop folders themselves (``roots``) never count as such a folder, so "incoming.eml" doesn't take every
    loose file. Hundreds of emails and files dropped together are paired in one pass over each."""

    def __init__(self, files: list[Path], roots: set[Path]) -> None:
        self._files = files
        self._real_folders: dict[Path, Path] = {}
        self._beside: dict[tuple[Path, str], list[int]] = {}
        self._inside: dict[str, list[int]] = {}
        self._taken: set[int] = set()
        self._gone: set[Path] = set()
        for number, path in enumerate(files):
            folder = self._folder(path)
            self._beside.setdefault((folder, path.stem.casefold()), []).append(number)
            if folder not in roots:
                self._inside.setdefault(path.parent.name.casefold(), []).append(number)

    def _folder(self, path: Path) -> Path:
        if path.parent not in self._real_folders:
            self._real_folders[path.parent] = path.parent.resolve()
        return self._real_folders[path.parent]

    def took(self, path: Path) -> bool:
        return path in self._gone

    def take(self, message: Path) -> list[Path]:
        """The message's files that no message before it took."""
        stem = message.stem.casefold()
        found = {*self._beside.pop((self._folder(message), stem), []), *self._inside.pop(stem, [])} - self._taken
        self._taken |= found
        taken = [self._files[number] for number in sorted(found)]
        self._gone.update(taken)
        return taken


def _parse_message(path: Path) -> RawMessage:
    if path.suffix.lower() == ".eml":
        return _parse_eml(path)
    return parse_msg(path)


EMPTY_FILE = "This file is empty: nothing was saved in it. Save it again and drop the new copy in."

DAMAGED_MSG = "This Outlook message couldn't be opened: it is damaged or cut short, or isn't a message at all."
NOT_AN_EMAIL = "This file is not an email: it may be another kind of file named .eml, or damaged."
_MAIL_HEADERS = {"from", "to", "subject", "date", "message-id", "received", "content-type", "mime-version"}


def parsed_mail(data: bytes, *, headers_only: bool = False):
    """A MIME message from its bytes. A file can hold more than the message as it was sent: a byte-order mark or blank
    lines first, UTF-16 letters, line ends doubled by a program that copied it. The headers would then be taken for text
    and the files never read."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        data = data.decode("utf-16", errors="replace").encode("utf-8", errors="replace")
    data = data.removeprefix(b"\xef\xbb\xbf").lstrip()
    if b"\r\r\n" in data[:2000]:
        data = data.replace(b"\r\r\n", b"\r\n")

    def read():
        return BytesParser(policy=mail_headers.MailPolicy()).parsebytes(data, headersonly=headers_only)

    message = read()
    if not headers_only:
        try:
            mail_parts.find_parts(message, data)
        except Exception:  # Python fails on a header it was not asked for before ("boundary*=undefined''x")
            log.warning("Couldn't divide an email anew: it is read as it came", exc_info=True)
            mail_parts.anew()
            message = read()
    return message


def _parse_eml(path: Path) -> RawMessage:
    data = path.read_bytes()
    if not data.strip():
        raise unread_files.NotForReading(EMPTY_FILE)

    def read():
        parsed = parsed_mail(data)
        # Read as it came, noise or a PDF would be listed as an email with no sender and nonsense for words.
        if (b"\x00" in data or data.startswith((b"%PDF-", b"PK\x03\x04"))) and not _MAIL_HEADERS & {key.lower() for key in parsed.keys()}:
            raise ValueError(NOT_AN_EMAIL)
        return parsed, _eml_content(parsed)

    (parsed, (body, attachments)), before = mail_parts.both_ways(read)
    subject = _header(parsed, "subject")
    sender_name, sender_email = _split_address(_address_header(parsed, "from"))
    received = _email_date(parsed.get("date"))
    message_id = _header(parsed, "message-id").strip()
    raw = _raw_message(path, data, subject, sender_name, sender_email, received, body, attachments, message_id)
    raw.reply_to = _reply_address(_address_header(parsed, "reply-to"))
    raw.threading = eml_threading(parsed)
    raw.before = _reading(before[1] if before else None)
    return raw


def _reading(said: tuple[str, list[RawAttachment]] | None) -> Reading | None:
    return Reading(_stored_words(said[0]), said[1]) if said else None


def eml_threading(message) -> dict:
    """What a MIME message's headers say about its conversation (``links.threading``)."""
    return links.threading(
        in_reply_to=_header(message, "in-reply-to"),
        references=_header(message, "references"),
        thread_index=_header(message, "thread-index"),
        to=links.addresses(_recipients(message, "to"), _recipients(message, "cc")),
    )


def _recipients(message, name: str) -> str:
    """A To or Cc header, for its addresses. Python gives up a whole list over one name with a comma in it, so of a long
    one only the addresses are handed on."""
    raw = next((str(raw) for key, raw in message.raw_items() if key.lower() == name), "")
    return mail_headers.addresses_alone(raw) if len(raw) > mail_headers.LONG else _address_header(message, name)


def _address_header(message, name: str) -> str:
    """A From or Reply-To header as written, encoded words decoded. The parsed header keeps only the name when it
    looks like an address ("ap@taz.com <ap@evil-pay.net>" reads as ap@taz.com), so ``_split_address`` reads this."""
    for key, raw in message.raw_items():
        if key.lower() == name and len(raw) > mail_headers.LONG:
            return mail_headers.words(raw)
        if key.lower() == name and not any("\udc80" <= char <= "\udcff" for char in raw):
            try:
                return tidy(str(make_header(decode_header(raw))))
            except Exception:
                break
    return _header(message, name)


def _header(message, name: str) -> str:
    """A header's text. One sent as raw 8-bit bytes instead of an encoded word (=?utf-8?...?=), as some older mail
    systems do, is read as UTF-8 or Windows-1252 rather than losing its accented letters. One the standard parser
    can't read ("Message-ID: <>" from some scanners makes it raise) is taken as written."""
    try:
        value = str(message.get(name) or "")
    except Exception:
        return next((str(raw) for key, raw in message.raw_items() if key.lower() == name), "")
    if "\ufffd" not in value:
        return value
    for key, raw in message.raw_items():
        if key.lower() == name and any("\udc80" <= char <= "\udcff" for char in raw):
            return tidy(decode_text(raw.encode("ascii", "surrogateescape")))
    return value


def _eml_content(message, prefix: str = "", depth: int = 0) -> tuple[str, list[RawAttachment]]:
    """A MIME message's body text and files. An email attached to it (``message/rfc822``) is kept
    apart, as the .msg reader keeps one: its text as "<name>.txt", its files as "<name> › file"."""
    body_parts: list[str] = []
    html_parts: list[str] = []
    asides: list[str] = []  # text beside the parts of an email that was divided anew (mail_parts)
    garbled = False
    attachments: list[RawAttachment] = []
    calendar = b""
    ics_attached = False
    html = "\n".join(
        _decode_text_part(part, part.get_payload(decode=True) or b"")
        for part in _eml_leaves(message)
        if part.get_content_type() == "text/html" and not _part_name(part)
    )
    pictures = BodyPictures(html, _split_address(_address_header(message, "from"))[0], bulk=_sent_to_a_list(message))
    for part in _eml_leaves(message):
        if hasattr(part, "aside") or hasattr(part, "garbled"):
            text = _decode_text_part(part, part.get_payload(decode=True) or b"")
            if hasattr(part, "garbled"):
                # What can be read of it is checked and shown. Encoded letters, which no check can read, are given to nobody.
                text, left_out = mail_parts.readable(text)
                garbled = garbled or left_out or not text
                text = fuller_body(text, html_to_text(text)) if "text/html" in text.lower() else text
            asides.append(text)
            continue
        filename = _part_name(part)
        ctype = part.get_content_type()
        if ctype in _MAIL_TYPES:
            attachments.extend(_attached_email(part, filename, prefix, depth))
            continue
        if ctype in _SIGNATURE_TYPES or ctype in _MAIL_PROGRAMS_OWN:
            continue
        disposition = (part.get_content_disposition() or "").lower()
        payload = part.get_payload(decode=True) or b""
        cid = _header(part, "content-id").strip().strip("<>")
        # A picture is shown inside the body only when the HTML refers to its Content-ID, as the .msg reader checks.
        shown = disposition != "attachment" and is_picture(ctype, filename) and pictures.shows(cid)
        # One the body doesn't show and nobody named is told from decoration by its size.
        nameless = disposition != "attachment" and is_picture(ctype, filename) and not filename
        if (shown or nameless) and not pictures.keeps(filename, payload, cid):
            continue
        broken = ctype.startswith("multipart/")  # one whose parts can't be told apart: all it holds is its text
        if not filename and disposition != "attachment" and (ctype in _BODY_TYPES or broken):
            if ctype == "text/plain" or broken:
                body_parts.append(_decode_text_part(part, payload))
            elif ctype == "text/html":
                html_parts.append(html_to_text(_decode_text_part(part, payload)))
            else:
                calendar = calendar or payload
            continue
        if not filename and not payload and disposition != "attachment":
            continue
        given = filename or _USUAL_NAMES.get(ctype, "")
        name = typed_name(given or f"attachment-{len(attachments) + 1}", ctype, payload)
        mail = mail_file_attachments(name if given else "", ctype, payload, prefix, depth)  # an email without a name has its subject's
        if mail is not None:
            attachments.extend(mail)
            continue
        attachments.append(replace(_attachment(prefix + name, ctype, payload), quoted=shown and pictures.quotes(cid)))
        ics_attached = ics_attached or name.lower().endswith(".ics")
    if calendar and not ics_attached:
        # An invitation can carry its calendar inline, with no file name; it is kept as the invite file it is.
        attachments.append(_attachment(f"{prefix}invite.ics", "text/calendar", calendar))
    # A program that puts a file in the middle of a message sends its text in several parts.
    body = fuller_body("\n".join(p for p in body_parts if p).strip(), "\n".join(dict.fromkeys(p for p in html_parts if p)))
    body = "\n\n".join(text for text in (body, *asides) if text) if asides else body
    if garbled:
        body = f"{sealed.GARBLED}\n\n{body}".strip()
    return unsealed(body, attachments, prefix, depth)


_UNQUOTED_NAME = when_used(r"(?i)(?:^|[;\s])(?:file)?name ?= ?([^\"';][^\";]*)")


def _part_name(part) -> str:
    """The name of a file on an email, "" for a part without one. A name with spaces that isn't in quotes, as some
    programs write it (filename=Invoice 7741.pdf), is taken whole rather than to its first space."""
    name = part.get_filename() or ""
    for header in ("content-disposition", "content-type"):
        found = _UNQUOTED_NAME.search(_as_written(part, header))
        whole = found.group(1).strip() if found else ""
        if " " in whole and "=?" not in whole and (not name or whole.startswith(name)):
            return whole
    if not name:
        # Named only in its description, as some scanners do.
        said = _header(part, "content-description").strip()
        name = said if _split_suffix(said)[1] and kind_by_name(said) else ""
    return name


def _as_written(part, name: str) -> str:
    """A header before the parser reads it, on one line."""
    raw = next((str(value) for key, value in part.raw_items() if key.lower() == name), "")
    return " ".join(decode_text(raw.encode("utf-8", "surrogateescape")).split())


def unsealed(body: str, files: list[RawAttachment], prefix: str = "", depth: int = 0) -> tuple[str, list[RawAttachment]]:
    """An email's text and files, with what came sealed in one file read from it: a signed email can be wrapped whole
    in its "smime.p7m". An encrypted one says so in its text (``sealed``). ``files``: named with ``prefix`` first."""
    body = sealed.without_armor(body or "")
    alone = not body.strip()
    out: list[RawAttachment] = []
    for att in files:
        name, data = att.filename.removeprefix(prefix), att.content or b""
        why = "" if " › " in name else sealed.why_sealed(name, att.content_type, data, alone=alone)
        inner = sealed.signed_content(data) if why and depth < MAX_NESTING else None
        message = parsed_mail(inner) if inner is not None else None
        if message is not None and (message.get("content-type") or name.lower() == "smime.p7m"):
            text, inside = _eml_content(message, prefix, depth + 1)
            body = "\n\n".join(part for part in (body, text) if part)
            out.extend(inside)
            continue
        out.append(att)
        if why and message is None and not sealed.not_opened(body):
            body = f"{why}\n\n{body}".strip()
    return body, out


def fuller_body(plain: str, html_text: str) -> str:
    """The plain-text part, unless the HTML part (as text) says much more. Mail programs show the HTML, and a
    plain alternative can be a stub ("View this message in HTML") or a cut-down copy: a bank-change request
    written only in the HTML must still reach the fraud check and the fields. The plain part is kept when it
    holds at least half the HTML's words, so a signature or a footer in the HTML alone doesn't swap it, unless the
    HTML asks to change bank details or buy gift cards and the plain part doesn't: then what is checked, checked
    again later and shown is what the mail program shows."""
    from controller_inbox.fraud import asks_for_more

    if not plain:
        return html_text
    if not html_text:
        return plain
    plain_words, html_words = len(plain.split()), len(html_text.split())
    if html_words >= 12 and plain_words * 2 < html_words:
        return html_text
    return html_text if asks_for_more(html_text, plain) else plain


def _eml_leaves(part):
    """The parts that hold content, without descending into an attached email."""
    if part.get_content_type() in _MAIL_TYPES:
        yield part
    elif part.is_multipart():
        for sub in part.get_payload() or []:
            yield from _eml_leaves(sub)
    else:
        yield part


def _attached_email(part, filename: str, prefix: str, depth: int) -> list[RawAttachment]:
    payload = part.get_payload()
    inner = payload[0] if isinstance(payload, list) and payload else None
    encoding = str(part.get("content-transfer-encoding") or "").strip().lower()
    if inner is not None and encoding in ("base64", "quoted-printable"):
        # Some mail programs encode an attached email, which the standard doesn't allow; the parser then reads the
        # encoded text as the email, and its subject, text and files would be lost. It is decoded and read again.
        try:
            encoded = inner.as_bytes()
            inner = parsed_mail(base64.b64decode(encoded) if encoding == "base64" else quopri.decodestring(encoded))
        except Exception:
            log.warning("Couldn't decode an attached email", exc_info=True)
    if inner is None:
        data = part.as_bytes() if hasattr(part, "as_bytes") else b""
        return [_attachment(prefix + (filename or "forwarded message.eml"), "message/rfc822", data)]
    return forwarded_attachments(inner, filename, prefix, depth)


def forwarded_attachments(inner, filename: str = "", prefix: str = "", depth: int = 0) -> list[RawAttachment]:
    """A forwarded email (a parsed MIME message) as attachments: its text, then the files it carried.

    Used for .eml files and for Graph item attachments, so both read like a forwarded .msg.
    """
    subject = tidy(_said_above(inner, "subject"))
    stem = _forward_stem(filename, subject)
    body, files = _eml_content(inner, f"{prefix}{stem} › ", depth + 1)
    text = _forward_text(
        subject,
        tidy(_said_above(inner, "from")),
        tidy(_said_above(inner, "date")),
        [att.filename.rsplit(" › ", 1)[-1] for att in files],
        body,
    )
    found = [_attachment(f"{prefix}{stem}.txt", "text/plain", text.encode("utf-8"))]
    if depth < MAX_NESTING:
        found.extend(files)
    return found


def _said_above(inner, name: str) -> str:
    """A header of an attached email, its accented letters kept as those of the email itself are (``_header``). One that Python
    fails on ("From: Sales: Acme; North <...>") is taken as it is written, and so is one of which a newer Python keeps
    "Sales: Acme;, <>" and drops the address."""
    try:
        said = str(inner.get(name) or "")
    except Exception:
        if not mail_parts.anew():
            raise
        return _header(inner, name)
    better = _address_header(inner, name) if "<>" in said else _header(inner, name)
    return better if better != said and mail_parts.anew() else said


def _forward_stem(filename: str, subject: str) -> str:
    """A forwarded email's name for its files: its file name without a .eml/.msg extension, else its subject.
    Names are often the subject itself ("Statement 09/30", "Q3 accruals v2.1 final"), so only a real mail
    extension is cut, and slashes are replaced rather than read as folders."""
    stem = re.sub(r"\.(eml|msg)$", "", tidy(filename), flags=re.IGNORECASE)
    stem = stem or tidy(subject) or "forwarded message"
    return re.sub(r"[\\/]", "_", stem).strip()[:80] or "forwarded message"


def open_msg(source: str | bytes):
    """An Outlook .msg, by its path or its bytes. A part of it that extract-msg can't make out (a file shared as a link,
    an embedded Excel object, a damaged entry) is then left for ``_msg_attachments`` to say, instead of failing the
    whole email."""
    try:
        import extract_msg
        from extract_msg.enums import ErrorBehavior
    except ImportError as exc:
        raise RuntimeError("Reading .msg files requires the extract-msg package.") from exc
    return extract_msg.Message(source, errorBehavior=ErrorBehavior.SUPPRESS_ALL)


def _open_dropped_msg(path: Path):
    """``open_msg`` for a dropped file, with plain words for one that is empty or not a whole message."""
    if not path.stat().st_size:
        raise unread_files.NotForReading(EMPTY_FILE)
    try:
        return open_msg(str(path))
    except (PermissionError, MemoryError, RuntimeError):
        raise
    except Exception as exc:
        if getattr(exc, "errno", None):  # the disk or the folder, not what the file holds
            raise
        raise ValueError(DAMAGED_MSG) from exc


def parse_msg(path: Path) -> RawMessage:
    message = _open_dropped_msg(path)
    try:
        subject = message.subject or ""
        sender_name, sender_email = _split_address(message.sender or "")
        if "@" not in sender_email:
            sender_email = _msg_smtp_address(message) or ""
            sender_name = sender_name if sender_name and "/o=" not in sender_name.lower() else sender_email
        body = _msg_body(message)
        received = _coerce_date(getattr(message, "date", None))
        (body, attachments), before = mail_parts.both_ways(lambda: unsealed(body, _msg_attachments(message)))
        header = _msg_property(message, "header")
        # A message without the time it was sent (imported mail, one marked unsent) has the Date in its headers, or
        # the time it was delivered.
        received = received or _email_date(header.get("Date") if header is not None else None) or _coerce_date(_msg_property(message, "receivedTime"))
        reply_to = _reply_address(str(header.get("Reply-To") or "")) if header is not None else ""
        message_id = str(getattr(message, "messageId", None) or "").strip()
        threading = msg_threading(message)
        meeting = str(_msg_property(message, "classType") or "").lower().startswith("ipm.schedule.meeting")
    finally:
        message.close()
    data = path.read_bytes()
    raw = _raw_message(path, data, subject, sender_name, sender_email, received, body, attachments, message_id)
    raw.reply_to = reply_to
    raw.threading = threading
    raw.before = _reading(before)
    if meeting:
        from controller_inbox import calendar_events

        raw.meetings = calendar_events.from_msg(path)
    return raw


def msg_threading(message) -> dict:
    """What a .msg says about its conversation (``links.threading``). Mail inside one Exchange organization often
    has no internet headers, so the message's own properties are read when the headers don't say."""
    header = getattr(message, "header", None)

    def from_header(name: str) -> str:
        try:
            return str(header.get(name) or "") if header is not None else ""
        except Exception:
            return ""

    def stream(name: str):
        try:
            return message.getStream(name)
        except Exception:
            return None

    def text(name: str) -> str:
        try:
            return str(message.getStringStream(name) or "")
        except Exception:
            return ""

    in_reply_to = from_header("In-Reply-To") or str(_msg_property(message, "inReplyTo") or "")
    references = from_header("References") or text("__substg1.0_1039")  # PR_INTERNET_REFERENCES
    index = from_header("Thread-Index") or stream("__substg1.0_00710102")  # PR_CONVERSATION_INDEX
    to = links.addresses(from_header("To"), from_header("Cc"))
    if not to:
        for recipient in _msg_property(message, "recipients") or []:
            try:
                address = str(getattr(recipient, "email", "") or "")
                kind = int(getattr(recipient, "type", 1) or 1)
            except (TypeError, ValueError):
                continue
            if "@" in address and kind in (1, 2):  # To, Cc (not Bcc)
                to.append(address.lower())
    return links.threading(in_reply_to=in_reply_to, references=references, thread_index=index, to=to)


MAX_NESTING = 3


def _msg_body(message) -> str:
    """A .msg's text: its plain body, else (or when the plain body is a stub, see ``fuller_body``) its HTML
    body, else its RTF body (mail written in Outlook's Rich Text format may keep only that). A body extract-msg
    fails to convert is left out, not the whole email."""
    body = _msg_property(message, "body")
    plain = (body if isinstance(body, str) else decode_text(body)) if body else ""
    html = _msg_html(message)
    if plain or html:
        return fuller_body(plain, html_to_text(html) if html else "")
    rtf = _msg_property(message, "rtfBody")
    return _rtf_text(rtf) if isinstance(rtf, (bytes, bytearray)) and rtf else ""


def _msg_property(message, name: str):
    """One of extract-msg's properties, read when asked; None when reading it fails (its RTF converter
    raises on some bodies)."""
    try:
        return getattr(message, name, None)
    except Exception:
        log.warning("Couldn't read the %s of a .msg file", name, exc_info=True)
        return None


def _msg_html(message) -> str:
    """A .msg's HTML body. Outlook saves it in the code page its <meta> tag names, often Windows-1252."""
    html = _msg_property(message, "htmlBody") or b""
    return html if isinstance(html, str) else _decode_html(bytes(html), None)


def _decode_html(data: bytes, charset: str | None) -> str:
    """HTML in the character set its email part declares, else the one its <meta> tag names, else UTF-8 or
    Windows-1252, so "€" and "é" aren't lost."""
    if not charset:
        named = re.search(rb"""charset\s*=\s*["']?([\w.:-]+)""", data[:4096], re.IGNORECASE)
        charset = named.group(1).decode("ascii") if named else None
    return _decode_with(data, charset)


# Character set names Outlook and other mail programs use that Python doesn't know.
_CHARSET_ALIASES = {
    "windows-874": "cp874",
    "iso-8859-8-i": "iso-8859-8",
    "iso-8859-8-e": "iso-8859-8",
    "iso-8859-6-i": "iso-8859-6",
    "iso-8859-6-e": "iso-8859-6",
    "x-sjis": "shift_jis",
    "x-gbk": "gbk",
}


def _decode_with(data: bytes, charset: str | None) -> str:
    """Text in its declared character set. Undeclared, or declared ASCII while it holds other bytes (as many
    mail programs send it), it is read as UTF-8, else Windows-1252."""
    name = (charset or "").strip().lower()
    name = _CHARSET_ALIASES.get(name, name)
    if name in ("", "us-ascii", "ascii", "ansi_x3.4-1968"):
        return decode_text(data)
    try:
        text = data.decode(name, errors="replace")
        # utf-7 can give half a character pair alone, which nothing can store.
        return text.encode("utf-16", "surrogatepass").decode("utf-16", errors="replace")
    except LookupError:
        return decode_text(data)
    except ValueError:  # one Python knows and can't read with ("undefined")
        if not mail_parts.anew():
            raise
        return decode_text(data)


def _sent_to_a_list(headers) -> bool:
    """Whether an email's headers say it is a newsletter or another mailing. ``headers``: a MIME message, or a .msg's."""
    try:
        return bool(headers.get("List-Unsubscribe") or str(headers.get("Precedence") or "").strip().lower() in {"bulk", "list"})
    except Exception:
        return False


def _msg_attachments(message, prefix: str = "", depth: int = 0) -> list[RawAttachment]:
    """Files on a .msg, and the files inside any email attached to it (named "forwarded › file.pdf"). One that can't be
    read is listed as a note that says so (``_not_read``): it never fails the email, and is never left out unsaid."""
    files = _msg_files(message)
    if not files:
        return []
    sender = _split_address(str(_msg_property(message, "sender") or ""))[0]
    pictures = BodyPictures(_msg_html(message), sender, bulk=_sent_to_a_list(_msg_property(message, "header")))
    found: list[RawAttachment] = []
    for att in files:
        try:
            found.extend(_msg_attachment(message, att, pictures, prefix, depth))
        except Exception:
            log.warning("Couldn't read an attachment of a .msg file", exc_info=True)
            found.append(_not_read(att, prefix))
    return found


def _msg_files(message) -> list:
    """The attachments extract-msg lists for a .msg, [] when it can't list them (which is logged)."""
    return list(_msg_property(message, "attachments") or [])


def _msg_name(att) -> str:
    return tidy(att.longFilename or att.shortFilename or getattr(att, "displayName", None))


def _msg_attachment(message, att, pictures: BodyPictures, prefix: str, depth: int) -> list[RawAttachment]:
    """One attachment of a .msg: the file, [] for a picture that is only decoration, or an attached email's text and
    files."""
    filename = _msg_name(att) or "attachment"
    held = "__substg1.0_3701000D"  # where a .msg keeps an attached item or an embedded object
    try:
        payload = att.data
    except NotImplementedError:  # a link shared from OneDrive or SharePoint
        payload = None
    if payload is None and att.exists(f"{held}/__properties_version1.0"):
        payload = _attached_mail(message, att, held)
    if payload is None and att.exists(f"{held}/Package"):
        payload = att.getStream(f"{held}/Package")  # an Excel sheet or Word page put in the email: its own file
    if payload is None:
        return [_not_read(att, prefix)]
    if isinstance(payload, str):
        payload = payload.encode("utf-8", errors="replace")
    if isinstance(payload, (bytes, bytearray)):
        payload = bytes(payload)
        filename = typed_name(filename, "", payload)
        content_type = kind_by_name(filename) or "application/octet-stream"
        mail = mail_file_attachments(filename, content_type, payload, prefix, depth)
        if mail is not None:
            return mail
        cid = str(getattr(att, "cid", None) or getattr(att, "contentId", None) or "")
        file = _attachment(prefix + filename, content_type, payload)
        if is_picture(content_type, filename) and (getattr(att, "hidden", False) or pictures.shows(cid)):
            if not pictures.keeps(filename, payload, cid):
                return []
            file.quoted = pictures.quotes(cid)
        return [file]
    # A forwarded email attached as an item: keep its text, then the files it carried.
    return _forwarded_msg(payload, _forward_stem(filename, ""), prefix, depth)


def _forwarded_msg(message, stem: str, prefix: str, depth: int) -> list[RawAttachment]:
    """An Outlook email attached to another, as attachments: its text, then the files it carried."""
    inner = f"{prefix}{stem} › "
    names = [_msg_name(att) for att in _msg_files(message)]
    body, files = unsealed(_msg_body(message), _msg_attachments(message, inner, depth + 1) if depth < MAX_NESTING else [], inner, depth + 1)
    text = _embedded_message_text(message, names, body)
    return [_attachment(f"{prefix}{stem}.txt", "text/plain", text.encode("utf-8")), *files]


def _attached_mail(message, att, held: str):
    """An Outlook item attached to a .msg of a kind extract-msg has no reader for (a shared calendar, a posted file, a
    recall), opened as the message it is."""
    return type(message)(message.path, prefix=message.prefix / att.dir / held, parentMsg=message, treePath=att.treePath, **message.kwargs)


def _not_read(att, prefix: str) -> RawAttachment:
    where = tidy(_msg_property(att, "longPathname"))
    return not_read_note(_msg_name(att), where, link=where.lower().startswith(("http://", "https://")), prefix=prefix)


def not_read_note(name: str, where: str = "", *, link: bool = False, prefix: str = "") -> RawAttachment:
    """A note in the place of an attachment CloseDesk couldn't read: its name, and where it is kept when the email says.
    ``link``: the email only links to it (shared from OneDrive or SharePoint)."""
    name = name or "attachment"
    if link:
        title = f"Link to {name}"
        said = f"This email has a link to a file, not the file itself, so CloseDesk couldn't read it. Open it from the email in Outlook.\nFile: {name}"
        said += f"\nLink: {where}" if where else ""
    else:
        title = f"{name} (not read)"
        said = f"CloseDesk couldn't read this file: the email doesn't hold it, or holds it in a form only Outlook opens. Open the email in Outlook to see it.\nFile: {name}"
        said += f"\nKept at: {where}" if where and where != name else ""
    return _attachment(f"{prefix}{title}.txt", "text/plain", said.encode("utf-8"))


_OLE_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_MAIL_TYPES = {"message/rfc822", "message/global"}
_BODY_TYPES = {"text/plain", "text/html", "text/calendar"}
# A signature (smime.p7s, signature.asc): not a file anyone sent.
_SIGNATURE_TYPES = {"application/pkcs7-signature", "application/x-pkcs7-signature", "application/pgp-signature"}
# What mail programs add for one another: the same text written another way, the headers of a returned email, the
# opening part of one encrypted with PGP, a Mac's notes on a file.
_MAIL_PROGRAMS_OWN = {"text/x-amp-html", "text/watch-html", "text/enriched", "text/richtext", "text/rfc822-headers",
                      "message/global-headers", "application/pgp-encrypted", "application/applefile"}
_TNEF_TYPES = {"application/ms-tnef", "application/vnd.ms-tnef"}
_USUAL_NAMES = {**dict.fromkeys(_TNEF_TYPES, "winmail.dat"), **dict.fromkeys(sealed.SMIME_TYPES, "smime.p7m")}


def mail_file_attachments(
    filename: str, content_type: str, data: bytes, prefix: str = "", depth: int = 0
) -> list[RawAttachment] | None:
    """An email attached as a file, read as a forwarded email is: an Outlook .msg dragged into another mail
    program, an .eml attached to a .msg, either one in a zip. Its text comes as "<name>.txt" and its files as
    "<name> › file". A message Outlook signed (S/MIME) keeps its files in one "smime.p7m"; they are read from it.
    None when the file isn't an email CloseDesk can read, so it is kept as it came."""
    lower = (filename or "").lower()
    ctype = (content_type or "").lower()
    if not data or depth >= MAX_NESTING:
        return None
    try:
        if (lower.endswith(".msg") or ctype == "application/vnd.ms-outlook") and data.startswith(_OLE_SIGNATURE):
            message = open_msg(data)
            try:
                return _forwarded_msg(message, _forward_stem(filename, tidy(_msg_property(message, "subject"))), prefix, depth)
            finally:
                message.close()
        if lower.endswith(".eml") or ctype in _MAIL_TYPES:
            parsed = parsed_mail(data)
            if any(_header(parsed, name) for name in ("from", "subject", "date", "message-id")):
                return forwarded_attachments(parsed, filename, prefix, depth)
        if lower == "smime.p7m" or ctype == "multipart/signed":
            parsed = parsed_mail(data)
            if parsed.get_content_type() == "multipart/signed":
                _body, files = _eml_content(parsed, prefix, depth)
                return [att for att in files if att.content_type not in _SIGNATURE_TYPES]
        if (lower == "winmail.dat" or ctype in _TNEF_TYPES) and tnef.is_tnef(data):
            # Outlook packs a Rich Text email's files into one winmail.dat; they are read from it, each as
            # "winmail.dat › file".
            return _winmail_files(tnef.attached(data), f"{prefix}{filename or 'winmail.dat'} › ", depth + 1) or None
    except Exception:
        log.warning("Couldn't read the email %s attached as a file", filename, exc_info=True)
    return None


def _winmail_files(items: list[tnef.Item], prefix: str, depth: int) -> list[RawAttachment]:
    """What a winmail.dat holds: its files, each email among them as a forwarded one (its text, then its files), and a
    note for what it only names."""
    found: list[RawAttachment] = []
    for number, item in enumerate(items, start=1):
        if item.message is not None:
            message = item.message
            stem = _forward_stem(item.name, message.subject)
            rtf = _unpacked_rtf(message.rtf) if not message.body and not message.html else b""
            text = fuller_body(message.body, html_to_text(_decode_html(message.html, None)) if message.html else "") or (_rtf_text(rtf) if rtf else "")
            text = _forward_text(tidy(message.subject), tidy(message.sender), message.sent or "", [inner.name for inner in message.items], text)
            found.append(_attachment(f"{prefix}{stem}.txt", "text/plain", text.encode("utf-8")))
            found.extend(_winmail_files(message.items, f"{prefix}{stem} › ", depth + 1))
            continue
        if not item.data:
            found.append(not_read_note(item.name, prefix=prefix))
            continue
        name = typed_name(item.name or f"attachment-{number}", "", item.data)
        ctype = kind_by_name(name) or "application/octet-stream"
        mail = mail_file_attachments(name, ctype, item.data, prefix, depth)
        found.extend(mail if mail is not None else [_attachment(prefix + name, ctype, item.data)])
    return found


def _unpacked_rtf(data: bytes) -> bytes:
    """Outlook's compressed Rich Text, unpacked by the package that reads .msg files; b"" when it can't be."""
    try:
        import compressed_rtf

        return compressed_rtf.decompress(data) if data else b""
    except Exception:
        log.warning("Couldn't read the Rich Text of an email in a winmail.dat", exc_info=True)
        return b""


# The endings of the kinds of file mail carries. Not ``mimetypes.guess_extension`` alone: on Windows that reads the
# computer's own list, where a program can have put anything.
_ENDINGS = {
    "application/pdf": ".pdf", "image/png": ".png", "image/jpeg": ".jpg", "image/jpg": ".jpg", "image/gif": ".gif", "image/tiff": ".tif",
    "image/bmp": ".bmp", "image/webp": ".webp", "image/heic": ".heic", "text/plain": ".txt", "text/csv": ".csv", "text/html": ".html",
    "text/calendar": ".ics", "application/ics": ".ics", "application/zip": ".zip", "application/x-zip-compressed": ".zip", "application/rtf": ".rtf", "text/rtf": ".rtf",
    "application/msword": ".doc", "application/vnd.ms-excel": ".xls", "application/vnd.ms-outlook": ".msg", "message/rfc822": ".eml",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/xml": ".xml", "text/xml": ".xml", "application/json": ".json",
}
# What a name's ending says the file is: a computer without Office doesn't know ".xlsx" by itself, and a workbook was
# then called "Budget.xlsx.xlsx".
_KINDS = {ending: kind for kind, ending in reversed(_ENDINGS.items())} | {
    ".jpeg": "image/jpeg", ".tiff": "image/tiff", ".htm": "text/html", ".heif": "image/heif", ".vcs": "text/calendar",
    ".xlsm": "application/vnd.ms-excel.sheet.macroEnabled.12", ".xlsb": "application/vnd.ms-excel.sheet.binary.macroEnabled.12",
    ".docm": "application/vnd.ms-word.document.macroEnabled.12", ".pptm": "application/vnd.ms-powerpoint.presentation.macroEnabled.12",
    ".ppt": "application/vnd.ms-powerpoint",
}


def kind_by_name(filename: str) -> str:
    """The kind of file a name says it is ("application/pdf"), the same on every computer; "" when it says none."""
    return _KINDS.get(_split_suffix(filename)[1].lower()) or mimetypes.guess_type(filename)[0] or ""


_FIRST_BYTES = {b"%PDF-": ".pdf", b"\x89PNG\r\n": ".png", b"\xff\xd8\xff": ".jpg", b"GIF8": ".gif", b"II*\x00": ".tif", b"MM\x00*": ".tif"}


def typed_name(filename: str, content_type: str, data: bytes) -> str:
    """A file's name with the ending of what it is ("Invoice" that is a PDF is "Invoice.pdf"), so it is read, shown and
    opened as one. A name that ends as some kind of file already is left alone."""
    if kind_by_name(filename) or _split_suffix(filename)[1].lower() in {".msg", ".eml", ".dat", ".p7m", ".p7s", ".asc"}:
        return filename
    ending = next((suffix for first, suffix in _FIRST_BYTES.items() if data.startswith(first)), "")
    if not ending and data.startswith(b"PK\x03\x04"):
        ending = _office_ending(data)
    return filename + (ending or ("" if _split_suffix(filename)[1] else _ENDINGS.get((content_type or "").lower(), "")))


def _office_ending(data: bytes) -> str:
    """What a file that is a zip inside is: a workbook, a document, slides, or a zip."""
    try:
        names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    except Exception:
        return ""
    kinds = {"xl/": ".xlsx", "word/": ".docx", "ppt/": ".pptx"}
    return next((ending for folder, ending in kinds.items() if any(name.startswith(folder) for name in names)), ".zip")


def _attachment(filename: str, content_type: str, payload: bytes) -> RawAttachment:
    return RawAttachment(id=filename, filename=filename, content_type=content_type, size_bytes=len(payload), content=payload)


def without_quoted(store: Store, email_id: str, files: list[RawAttachment]) -> list[RawAttachment]:
    """An email's files without the pictures it only quotes from an earlier email that has them here: a reply to a photo
    of an invoice brings no second one. One quoted from mail held as possible payment fraud stays, so what the email
    passes on is checked."""
    hashes = {sha256_bytes(att.content): att for att in files if att.quoted and att.content}
    if not hashes:
        return files
    rows = [row for row in store.mail_with_files(hashes) if row["id"] != email_id]
    held = {row["sha256"] for row in rows if row["held"]}
    here = {row["sha256"] for row in rows} - held
    return [att for att in files if not (att.quoted and att.content and sha256_bytes(att.content) in here)]


def _msg_smtp_address(message) -> str:
    """Exchange stores internal senders as /O=EXCHANGELABS/…; the SMTP address is kept in other fields."""
    read = getattr(message, "getStringStream", None)
    if read is None:
        return ""
    for stream in ("__substg1.0_5D01", "__substg1.0_5D02", "__substg1.0_0C1F", "__substg1.0_0065", "__substg1.0_39FE"):
        try:
            value = read(stream)
        except Exception:
            continue
        if value and "@" in str(value):
            return tidy(value)
    header = getattr(message, "header", None)
    if header is not None:
        _name, address = _split_address(str(header.get("From") or ""))
        if "@" in address:
            return address
    return ""


def _reply_address(raw: str) -> str:
    _name, address = _split_address(raw)
    return tidy(address).lower() if "@" in address else ""


def _embedded_message_text(item, filenames: list[str], body: str) -> str:
    subject = getattr(item, "subject", "") or ""
    sender = getattr(item, "sender", "") or ""
    date = getattr(item, "date", "") or ""
    header = getattr(item, "header", None)
    if not date and header is not None:
        date = tidy(str(header.get("Date") or ""))
    return _forward_text(subject, sender, date, filenames, body)


def _forward_text(subject, sender, date, filenames: list[str], body: str) -> str:
    files = [name for name in filenames if name]
    attached = f"\nAttachments: {', '.join(files)}" if files else ""
    return f"Forwarded message\nSubject: {subject}\nFrom: {sender}\nDate: {date}{attached}\n\n{body}".strip()


def _standalone(path: Path) -> RawMessage:
    if path.suffix.lower() in unread_files.ARCHIVES:
        raise unread_files.NotForReading(unread_files.A_WHOLE_ARCHIVE)
    data = path.read_bytes()
    if not data:
        raise unread_files.NotForReading(EMPTY_FILE)
    received = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
    attachment = _file_attachment(path)
    subject = path.stem
    if path.suffix.lower() in (".ics", ".vcs"):
        # An invitation dropped on its own is its meeting: titled by it ("AP standup"), not by the file's name.
        from controller_inbox import calendar_events

        try:
            meetings = calendar_events.from_ics(data)
        except Exception:
            meetings = []
        # A whole calendar, saved or exported, is titled by its own name.
        whole = next((meeting.calendar for meeting in meetings if meeting.calendar), "") if len({meeting.uid for meeting in meetings}) > 1 else ""
        subject = whole or next((meeting.subject for meeting in meetings if meeting.subject and not meeting.private), "") or calendar_events.title_of(data) or subject
    return RawMessage(
        id=file_id(data),
        subject=subject,
        sender_name="Dropped file",
        sender_email="",
        received_at=received,
        body_text=f"File dropped in the inbox folder: {path.name}",
        body_preview=path.name,
        has_attachments=True,
        source="folder",
        attachments=[attachment],
    )


def _stored_words(body: str) -> str:
    return (body or "").replace("\x00", "").strip()


def _raw_message(
    path, data, subject, sender_name, sender_email, received, body, attachments, message_id: str = ""
) -> RawMessage:
    """A message without a subject is named after its file, and one without a sent time (``received`` None) is
    dated by its file; ``from_file`` says which, as two saved copies of one message differ in those."""
    from_file = tuple(part for part, missing in (("subject", not tidy(subject)), ("sent", received is None)) if missing)
    subject = tidy(subject) or tidy(path.stem)
    if received is None:
        received = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
    sender_name, sender_email = tidy(sender_name), tidy(sender_email)
    body = _stored_words(body)
    message_id = tidy(message_id)
    return RawMessage(
        id=stable_id(message_id) if message_id else file_id(data),
        internet_message_id=message_id,
        subject=subject,
        sender_name=sender_name or ("" if sender_email else "Unknown sender"),
        sender_email=sender_email,
        received_at=received,
        body_text=body,
        body_preview=(body or subject)[:240],
        has_attachments=bool(attachments),
        source="folder",
        attachments=attachments,
        from_file=from_file,
    )


def _file_attachment(path: Path) -> RawAttachment:
    data = path.read_bytes()
    return RawAttachment(
        id=path.name,
        filename=path.name,
        content_type=kind_by_name(path.name) or "application/octet-stream",
        size_bytes=len(data),
        content=data,
    )


def _files(folder: Path) -> list[Path]:
    if not folder.exists():
        return []
    found = []
    for path in folder.rglob("*"):
        if path.is_file() and path.name.lower() not in SKIP_NAMES and not path.name.startswith((".", "~$")) and not _being_saved(path, folder):
            found.append(path)
    return sorted(found)


def _being_saved(path: Path, folder: Path) -> bool:
    """Whether a browser is still saving this file. Firefox keeps an empty file of its name beside "<name>.part", and
    Safari a folder "<name>.download" with the file in it."""
    if any(Path(part).suffix.lower() in HALF_SAVED for part in path.relative_to(folder).parts):
        return True
    return path.with_name(path.name + ".part").exists()


def _split_address(raw: str) -> tuple[str, str]:
    """(name, address) from a From or Reply-To header. The address is the one after any quoted name, as mail
    programs read it: a name can itself look like an address ("Acme Billing <billing@acme.com>" <x@acme-pay.net>),
    and taking that one would pass a lookalike sender off as a trusted one."""
    raw = (raw or "").strip()
    name, email = parseaddr(raw)
    if "@" not in email:
        # A header the strict parser gives up on ("Chen, Maya <maya@x.com>"): the last <...> is the address.
        brackets = list(re.finditer(r"<([^<>]+)>", raw))
        if not brackets:
            # Several addresses ("a@evil.com, b@taz.com"): the first, so a trusted one listed after it isn't taken.
            first = re.search(r"(?<![^\s,;<>\"])[^\s,;<>\"]+@[^\s,;<>\"]+", raw)
            return (raw, first.group(0)) if first else (raw, "")
        email = brackets[-1].group(1).strip()
        name = raw[: brackets[-1].start()].strip().strip('"')
    return name.strip() or email, email


def _email_date(value) -> datetime | None:
    """A Date header's time, or None when there is none that can be read."""
    if value:
        try:
            parsed = parsedate_to_datetime(str(value))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            # A date such as 31 Dec 9999 west of UTC has no UTC time; it is no date, not a reason to set the email aside.
            parsed.astimezone(timezone.utc)
            return parsed
        except (TypeError, ValueError, IndexError, OverflowError):
            pass
    return None


def _coerce_date(value) -> datetime | None:
    if isinstance(value, datetime):
        value = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        try:
            value.astimezone(timezone.utc)
        except OverflowError:
            return None
        return value
    return _email_date(value)


def _decode_text_part(part, payload: bytes) -> str:
    if part.get_content_type() == "text/html":
        return _decode_html(payload, part.get_content_charset())
    return _decode_with(payload, part.get_content_charset())


def keep_new_files(store: Store, settings: Settings, raw: RawMessage, existing) -> None:
    """Leave on a message only the files that count: not the pictures it quotes from mail that is here
    (``without_quoted``), and of another copy of a stored message (``existing``) those that aren't stored with it yet.
    These are renamed when a kept file under inbox/extracted already has the name, so none replaces it."""
    email_id = existing.id if existing is not None else raw.id
    raw.attachments = without_quoted(store, email_id, raw.attachments)
    if raw.before is not None:
        raw.before.files = without_quoted(store, email_id, raw.before.files)
    if existing is None:
        return
    other = store.other_reading(existing.id)

    def new() -> list[RawAttachment]:
        as_it_came = mail_parts.as_before()
        return _not_stored(raw.before.files if raw.before and as_it_came else raw.attachments, other.files if other and as_it_came else existing.attachments)

    raw.attachments, before = mail_parts.both_ways(new, always=raw.before is not None or other is not None)
    if before is not None:
        raw.before = Reading(raw.before.text if raw.before else raw.body_text, before)
    taken = {safe_filename(att.filename).casefold() for att in existing.attachments}
    folder = kept_folder(settings, raw.id)
    if folder.is_dir():
        taken |= {path.name.casefold() for path in folder.iterdir()}
    for files in (raw.attachments, before or []):
        for att in files:
            att.id = att.filename
        unique_attachments(files, taken=taken)


def _not_stored(files: list[RawAttachment], stored: list[AttachmentRecord]) -> list[RawAttachment]:
    """Those of an email's files that aren't among those stored with it (the same bytes under any name are).

    pipeline._unstored asks the same of files already taken out of their zips; this one asks it of the files as they
    came (a zip is stored when every file in it is), because what is kept of them is written to disk as it came."""
    hashes = {att.sha256 for att in stored if att.sha256}
    names = {att.filename for att in stored}
    return [att for att in files if not all(sha256_bytes(part.content) in hashes if part.content else part.filename in names for part in explode_archives([att]))]


def _same(att: RawAttachment) -> str:
    return sha256_bytes(att.content) if att.content else f"empty: {att.filename}"


def only_as_it_came(came: list[RawAttachment], text: str, files: list[RawAttachment]) -> list[RawAttachment]:
    """The files that an email has only as it came, when it is read as ``text`` and ``files`` now. Not one that is only the
    letters of what is there in words now: every word in it stands there, and so does all that its encoded letters say."""
    here = {_same(att) for att in files} if came else set()
    if not (came := [att for att in came if _same(att) not in here]):
        return []
    said = mail_parts.words_in(text).union(*(mail_parts.words_in(f"{att.filename}\n{_plain(att)}") for att in files))

    def only_letters(att: RawAttachment) -> bool:
        if not (letters := _plain(att, any_name=True)) or not mail_parts.words_in(letters, coded=True) <= said:
            return False
        for head in (b"Content-Type: multipart/mixed\r\n\r\n", b""):
            (body, parts), before = mail_parts.both_ways(lambda head=head: _eml_content(parsed_mail(head + att.content)))
            if before is not None and not sealed.not_opened(body) and mail_parts.words_in(body) <= said and all(
                    _same(part) in here or ((words := mail_parts.words_in(_plain(part))) and words <= said) for part in parts):
                return True
        return False

    def kept(att: RawAttachment) -> bool:
        try:
            return not only_letters(att)
        except Exception:
            return True  # Python fails on it: it can be anything

    return [att for att in came if kept(att)]


def _plain(att: RawAttachment, *, any_name: bool = False) -> str:
    """What a file of plain text says; "" for any other. ``any_name``: whatever it is called, as long as it is text."""
    if not att.content or b"\x00" in att.content or not (any_name or att.content_type.startswith("text/") or att.filename.lower().endswith((".txt", ".csv"))):
        return ""
    return decode_text(att.content)


def kept_folder(settings: Settings, email_id: str = "") -> Path:
    """Where an email's files are kept as they came (inbox/extracted/<email id>), or the folder all of those are in."""
    return config.long_path(settings.inbox_extracted / email_id)


def write_extracted(settings: Settings, raw: RawMessage) -> None:
    """Keep a message's files under inbox/extracted/<email id>, by the names ``unique_attachments`` gave them. Those of one
    that was read in two ways are kept by the pipeline, which puts them together."""
    if not raw.attachments or raw.before is not None:
        return
    dest = kept_folder(settings, raw.id)
    dest.mkdir(parents=True, exist_ok=True)
    for att in raw.attachments:
        (dest / safe_filename(att.filename)).write_bytes(att.content or b"")




READER_KEY = "attachment_reader"
# What version 22 of the reader reads that no older one did, or reads differently.
_NEW_IN_22 = {
    ".docx", ".docm", ".dotx", ".doc", ".rtf", ".pptm", ".ppsx", ".ppsm", ".potx", ".xml", ".json", ".log", ".ods", ".odt", ".odp",
    ".xlsb", ".ppt", ".heic", ".heif", ".rar", ".7z",
}
_REREAD = {".pdf", ".pptx", ".xlsx", ".xlsm", ".xls", ".csv", ".tsv"} | _NEW_IN_22
# What version 24 reads differently: words a Word file hides, and a workbook's days that were numbers (2015 to 2040).
_HIDES_WORDS = {".docx", ".docm", ".dotx"}
_HIDES_WORDS_TOO = {".rtf", ".doc", ".xml"}  # from version 25
_A_DAY_AS_A_NUMBER = when_used(r"(?<![\d.,])(?:4[2-9]|5[01]),?\d{3}(?![.,]?\d)")
_MAX_REREAD_BYTES = 40_000_000


# Which files a new reader version reads again ({"version", "ids"}), and how many of those are done: kept, so CloseDesk
# closed on the way goes on from there.
REREAD_LIST_KEY = "attachment_reader_list"
REREAD_DONE_KEY = "attachment_reader_done"
# Files that couldn't be read this time, though an earlier version could: {attachment id: [days tried, last day]}.
REREAD_LATER_KEY = "attachment_reader_later"
_REREAD_DAYS = 5


def list_rereads(store: Store, settings: Settings) -> list[str]:
    """The attachments a new version of the attachment reader (``documents.READER_VERSION``) is still to read again.
    Listed once per version, before new mail comes in: that is read with this version already."""
    from controller_inbox.documents import READER_VERSION

    before = store.get_state(READER_KEY)
    if before == READER_VERSION:
        return []
    listed = _kept_state(store, REREAD_LIST_KEY)
    if listed.get("version") == READER_VERSION:
        return listed["ids"][int(store.get_state(REREAD_DONE_KEY) or 0) :]
    ids = []
    for attachment_id, email_id, filename, sha, text in store.attachment_files():
        if Path(filename).suffix.lower() not in _REREAD or "read with OCR" in text[:400] or text.startswith("[This PDF looks scanned") or long_scans.waits(text):
            continue
        if _reads_the_same(before, filename, text):
            continue
        if sha and kept_folder(settings, email_id).is_dir():
            ids.append(attachment_id)
    if not ids:
        store.set_state(READER_KEY, READER_VERSION)
        return []
    store.set_state(REREAD_DONE_KEY, "0")
    store.set_state(REREAD_LIST_KEY, json.dumps({"version": READER_VERSION, "ids": ids}))
    return ids


def reread_attachments(
    store: Store,
    settings: Settings,
    *,
    now: datetime | None = None,
    on_progress: Callable[[int, int, str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> int:
    """Once per new version of the attachment reader, read the kept originals again so files already in the inbox get the
    better text too (``list_rereads``). Scanned PDFs keep their OCR text, and classifications stay as they are. Stopped
    partway, the next run goes on from there. A file that can't be read now keeps the text it has, and is tried again on
    a few later days. Returns how many files changed."""
    from controller_inbox import fraud
    from controller_inbox.documents import READER_VERSION

    todo = list_rereads(store, settings)
    later = _kept_state(store, REREAD_LATER_KEY)
    today = f"{(now or datetime.now(timezone.utc)).astimezone(settings.tz):%Y-%m-%d}"
    listed = set(todo)
    again = [attachment_id for attachment_id, (_days, last) in later.items() if last != today and attachment_id not in listed]
    if not todo and not again:
        return 0
    order = again + todo
    wanted = set(order)
    files = {row[0]: row[1:] for row in store.attachment_files() if row[0] in wanted}
    changed, tried = 0, dict(later)
    done = begun = len(_kept_state(store, REREAD_LIST_KEY).get("ids", [])) - len(todo) if todo else 0
    zipped: tuple[Path | None, dict[str, bytes]] = (None, {})
    saved = time.monotonic()

    def keep() -> None:
        if done != begun:
            store.set_state(REREAD_DONE_KEY, str(done))
        if tried != later:
            store.set_state(REREAD_LATER_KEY, json.dumps(tried) if tried else "")

    finished = False
    ctx = None
    try:
        for index, attachment_id in enumerate(order, start=1):
            if should_stop and should_stop():
                break
            email_id, filename, sha, old = files.get(attachment_id, ("", "", "", ""))
            if on_progress:
                on_progress(index, len(order), filename)
            new = None
            if sha:  # still there
                folder = kept_folder(settings, email_id)
                try:
                    # Only the attachment's own bytes: a file that came in a zip is read from the zip, never from
                    # another attachment that has its name ("invoice.pdf" beside "older.zip" holding an "invoice.pdf").
                    data = _kept_file(folder / safe_filename(filename), sha)
                    if data is None:
                        if zipped[0] != folder:
                            zipped = (folder, _zipped_files(folder))
                        data = zipped[1].get(sha)
                    new = attachment_text(filename, "", data) if data is not None else ""
                except Exception:
                    log.warning("Couldn't read %s again", folder / filename, exc_info=True)
            if sha and (new is None or extraction_failed(new)) and old.strip() and not extraction_failed(old):
                days = (tried.get(attachment_id) or [0, ""])[0] + 1
                if days < _REREAD_DAYS:
                    tried[attachment_id] = [days, today]
                else:
                    tried.pop(attachment_id, None)
            else:
                tried.pop(attachment_id, None)
                if new and new.strip() and new != old:
                    email = store.get_email(email_id)
                    if email is not None:  # what the better reader found may be a reason to hold it
                        ctx = ctx or fraud.trust_context(store, settings)
                        fraud.check_read(store, settings, email, [(filename, new)], ctx=ctx)
                    if not changed:
                        store.set_state("figures_read", "")  # said first: after a kill nothing below is run
                    store.set_attachment_text(attachment_id, new)
                    changed += 1
            if index > len(again):
                done += 1
            if time.monotonic() - saved > 2:
                keep()
                saved = time.monotonic()
        else:
            finished = True
    finally:
        if changed:
            store.set_state("figures_read", "")  # the bills get their amounts from the better text (teach.bills_read_again)
        keep()
    if finished and todo:
        store.set_state(READER_KEY, READER_VERSION)
        store.set_state(REREAD_LIST_KEY, "")
    return changed


def _kept_state(store: Store, key: str) -> dict:
    try:
        kept = json.loads(store.get_state(key) or "{}")
    except ValueError:
        kept = {}
    return kept if isinstance(kept, dict) else {}


def _reads_the_same(before: str | None, filename: str, text: str) -> bool:
    """Whether a file read by version ``before`` of the reader reads the same now, so it isn't read again: reading every
    file can take an hour. Version 20 only cuts a very long file elsewhere (sheet by sheet); version 21 only reads the
    euro sign that was lost from some PDFs, whose figures then had no sign at all; version 22 only reads Word files, web
    pages saved as .xls and the kinds in ``_NEW_IN_22`` differently; version 23 only parts the cells of a .tsv elsewhere
    (and reads turned pages, which a file's old text can't tell); version 24 says which words a Word file hides, and writes
    a day that a workbook has as a number ("46374") as a day; version 25 says which words the older kinds of Word file
    hide, and keeps the later pages of a very long PDF that ask for money. A later version that reads files differently must leave this
    out."""
    from controller_inbox.documents import MAX_TEXT, READER_VERSION, STOPPED

    if READER_VERSION != "25" or before not in ("19", "20", "21", "22", "23", "24"):
        return False
    suffix = Path(filename).suffix.lower()
    if suffix in _HIDES_WORDS_TOO or (suffix == ".pdf" and STOPPED in text[-200:]):
        return False
    if before == "24":
        return True
    if suffix in _HIDES_WORDS or (suffix in (".xlsx", ".xlsm", ".xls") and _A_DAY_AS_A_NUMBER.search(text)):
        return False
    if before == "23":
        return True
    if suffix == ".tsv":
        return False
    if before == "22":
        return True
    if suffix in _NEW_IN_22 or (suffix == ".xls" and not text.startswith("Workbook with")):
        return False
    if before == "21":
        return True
    if before == "19" and (len(text) >= 0.9 * MAX_TEXT or STOPPED in text[-200:]):
        return False
    return not (filename.lower().endswith(".pdf") and not re.search(r"[$£€]", text) and re.search(r"\d[.,]\d\d(?!\d)", text))


def _kept_file(path: Path, sha: str) -> bytes | None:
    """The file kept under inbox/extracted, when it holds these bytes."""
    if not path.is_file() or path.stat().st_size > _MAX_REREAD_BYTES:
        return None
    data = path.read_bytes()
    return data if sha256_bytes(data) == sha else None


def _zipped_files(folder: Path) -> dict[str, bytes]:
    """The files inside the zips kept for one email, by SHA-256, as the email's attachments were stored."""
    found: dict[str, bytes] = {}
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() != ".zip" or not path.is_file() or path.stat().st_size > _MAX_REREAD_BYTES:
            continue
        archive = _attachment(path.name, "application/zip", path.read_bytes())
        parts, before = mail_parts.both_ways(lambda archive=archive: explode_archives([archive]))
        for part in [*parts, *(before or [])]:
            if part.content:
                found.setdefault(sha256_bytes(part.content), part.content)
    return found


MAX_NAME_CHARS = 150
# The longest path the other programs on Windows open; None: no limit.
LONGEST_PATH = 259 if os.name == "nt" else None
# Windows keeps these names for devices, with any ending: "AUX.pdf" can't be saved.
_DEVICES = when_used(r"(?i)(?:con|prn|aux|nul|com[1-9]|lpt[1-9])\s*(?:\.|$)")
# Most file systems take 255 bytes in a file name; a Japanese or Cyrillic name reaches that well before 150 characters.
MAX_NAME_BYTES = 255


def safe_filename(name: str) -> str:
    """Windows refuses : * ? " < > | in file names; forwarded-mail subjects often have them.

    Names are cut to 150 characters, and a name still over 255 bytes in UTF-8 is cut to fit, keeping its extension.
    """
    base = re.split(r"[\\/]", name or "")[-1]
    cleaned = re.sub(r'[<>:"|?*\x00-\x1f]', "_", base).strip(" .")
    if _DEVICES.match(cleaned):
        cleaned = f"_{cleaned}"
    short = cleaned[:MAX_NAME_CHARS]
    if len(short.encode("utf-8")) > MAX_NAME_BYTES:
        stem, suffix = _split_suffix(cleaned)
        short = _shorten(stem, MAX_NAME_CHARS - len(suffix), MAX_NAME_BYTES - len(suffix.encode("utf-8"))).rstrip(" .") + suffix
    return short or "attachment"


def _split_suffix(name: str) -> tuple[str, str]:
    """("invoice", ".pdf") from "invoice.pdf"; a name without a short extension has none."""
    dot = name.rfind(".")
    if 0 < dot and len(name) - dot <= 10 and " " not in name[dot:]:
        return name[:dot], name[dot:]
    return name, ""


def _shorten(text: str, chars: int, size: int) -> str:
    """``text`` cut to ``chars`` characters and ``size`` bytes of UTF-8, never inside a character."""
    return text[: max(0, chars)].encode("utf-8")[: max(0, size)].decode("utf-8", errors="ignore")


def unique_attachments(attachments: list[RawAttachment], *, taken: set[str] = frozenset()) -> list[RawAttachment]:
    """Give a repeated file name a number ("invoice.pdf", "invoice (2).pdf"), in order.

    Two attachments with one name would share an attachment id and a file under inbox/extracted.
    Names are compared as saved on disk (``safe_filename``, any case), and a name that is not
    repeated keeps its name and id, so files already stored still match. ``taken`` are names
    (as saved on disk, casefolded) that are already used.

    pipeline._unique_ids numbers repeated attachment *ids* after the extension instead ("invoice.pdf (2)"), for
    files that share a name inside zips or with files already stored. That scheme stays: those ids key stored
    attachments (their page readings, fixes and search index), and reading a message again must give the same ids.
    This one names files on disk, where the extension has to stay last.
    """
    taken = set(taken)
    for att in attachments:
        key = safe_filename(att.filename).casefold()
        if key in taken:
            base, suffix = _split_suffix(att.filename)
            number = 2
            while True:
                tail = f" ({number}){suffix}"
                # Cut to fit as ``safe_filename`` would, so the number is never cut off.
                candidate = _shorten(base, MAX_NAME_CHARS - len(tail), MAX_NAME_BYTES - len(tail.encode("utf-8"))) + tail
                if safe_filename(candidate).casefold() not in taken:
                    break
                number += 1
            if att.id == att.filename:
                att.id = candidate
            att.filename = candidate
            key = safe_filename(candidate).casefold()
        taken.add(key)
    return attachments


def _quarantine(settings: Settings, paths: list[Path], exc: Exception) -> Path | None:
    """Move an unreadable file to inbox/failed with a note, and return where it went. One that can't be moved (locked)
    stays put (None)."""
    landed: list[Path | None] = []
    dest_root = settings.inbox_failed
    try:
        dest_root.mkdir(parents=True, exist_ok=True)
        landed = _move_all(dest_root, paths)
        if paths:
            # Named after where the file landed: a second file of the same name gets a new name, and its own note.
            note = dest_root / f"{(landed[0] or paths[0]).name}.why.txt"
            note.write_text(
                "CloseDesk could not read this file.\n"
                f"Reason: {exc}\n"
                + ("" if isinstance(exc, unread_files.NotForReading) else "\nIf it is an Outlook message, save it again as .msg or .eml and drop it back in inbox/incoming.\n"),
                encoding="utf-8",
            )
    except OSError:
        log.warning("Couldn't move %s to the failed folder", paths[0] if paths else dest_root, exc_info=True)
    return landed[0] if landed else None


def _file_away(store: Store, settings: Settings, path: Path, owned: list[Path], email_id: str) -> Path | None:
    """Archive a read message's files, noting where it went on ``email_id`` (when given). Returns where it went.
    Its email is on the board by now, so a failure here is logged rather than reported as an unreadable file."""
    try:
        note = (lambda target: store.set_source_path(email_id, str(target.resolve()))) if email_id else None
        archived = _archive(settings, owned, note)
        if archived and archived[0]:
            if email_id:
                store.set_source_path(email_id, str(archived[0]))
            return archived[0]
    except Exception:
        log.warning("Read %s, but couldn't move it to the processed folder", path.name, exc_info=True)
    return None


def _archive(settings: Settings, paths: list[Path], note: Callable[[Path], None] | None = None) -> list[Path | None]:
    """Move a read message and its files to the processed folder; where each landed, the message first. ``note``: told
    where the message is about to go. The files beside it go first: CloseDesk closed on the way leaves the message in
    the drop folder, to be read and moved again, and never a file there without it, to be read as a second bill."""
    day = datetime.now(settings.tz).strftime("%Y-%m-%d")
    dest_root = settings.inbox_processed / day
    dest_root.mkdir(parents=True, exist_ok=True)
    target = _target_in(dest_root, paths[0])
    if note is not None:
        note(target)
    # The files that came beside a message go in a folder with its name, as the drop folder takes them: dropped in again
    # (after a copy of the database was put back), the message brings them along.
    beside = dest_root
    if len(paths) > 1:
        named = dest_root / target.stem
        if LONGEST_PATH is None or len(os.path.abspath(named)) < LONGEST_PATH - ROOM_FOR_A_NAME:
            try:
                named.mkdir(exist_ok=True)
                beside = named
            except OSError:  # a file has that name: they go beside the message
                log.warning("Couldn't make the folder %s", named, exc_info=True)
    beside_it = _move_all(beside, paths[1:])
    return _move_all(dest_root, paths[:1]) + beside_it


ROOM_FOR_A_NAME = 40


def _that_fits(folder: Path, stem: str, suffix: str) -> str:
    """A file's name (without its ending), cut to what Windows opens in this folder, with room for the "-1a2b3c4d" of a
    second file of that name and the ".why.txt" of one that couldn't be read."""
    if LONGEST_PATH is None:
        return stem
    room = LONGEST_PATH - len(os.path.abspath(folder)) - len(suffix) - 1 - 17
    return stem if len(stem) <= room else stem[: max(8, room)].rstrip(" .")


def _target_in(dest_root: Path, path: Path) -> Path:
    """The name ``path`` gets when it is moved into ``dest_root``: its own, or with a mark when that one is taken."""
    stem, suffix = _that_fits(dest_root, path.stem, path.suffix), path.suffix
    target = dest_root / f"{stem}{suffix}"
    if target.exists():
        # Not a huge file (an Outlook archive) by its content: that would be read whole into memory.
        huge = path.stat().st_size > _MAX_REREAD_BYTES
        mark = str(path.stat().st_mtime_ns) if huge else sha256_bytes(path.read_bytes())[:8]
        target = dest_root / f"{stem}-{mark}{suffix}"
    return target


def _move_all(dest_root: Path, paths: list[Path]) -> list[Path | None]:
    """Move files into ``dest_root``; returns where each one landed, in order (None when it could not move)."""
    moved: list[Path | None] = []
    for path in paths:
        if not path.exists():
            moved.append(None)
            continue
        try:
            target = _target_in(dest_root, path)
            shutil.move(str(path), str(target))
        except OSError:
            log.warning("Couldn't move %s to %s", path, dest_root, exc_info=True)
            moved.append(None)
            continue
        moved.append(target.resolve())
    return moved
