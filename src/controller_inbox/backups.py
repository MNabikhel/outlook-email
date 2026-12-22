"""Copies of CloseDesk's database, so that a damaged one can be put back.

- By itself, once a day (``daily``): when CloseDesk starts, or at the end of the day's first run. The copy is made with
  SQLite's own backup, which gives one moment of the database while CloseDesk works on it, and is checked before it
  counts. The newest ``KEEP`` stay in ``backups`` in the data folder. A copy that fails (the disk is full, say) stops
  nothing and removes nothing.
- Settings → Backups → Back up now (``make_zip``): one zip to keep somewhere else, with the settings and the AP cost
  codes.
- A damaged database (``check``): the self-check names the newest copy in order, and the double-click launcher asks
  whether to put it back (``ask``, ``put_back``). The damaged one is kept beside it, never deleted.

Everything stays on this computer. A copy holds what the database holds: mail held as possible payment fraud is held in
it too, and deleting the data folder deletes the copies with it.
"""

from __future__ import annotations

import logging
import os
import re
import secrets
import shutil
import sqlite3
import sys
import threading
import time
import zipfile
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

from controller_inbox.clock import format_when
from controller_inbox.config import Settings
from controller_inbox.store import Store

log = logging.getLogger(__name__)

FOLDER = "backups"
KEEP = 7
# Room left on the disk after a copy: one that would fill it isn't made (CloseDesk itself needs to write too).
SPARE = 200 * 1024 * 1024
# A copy that failed isn't tried again at every sync of the day.
TRY_AGAIN_AFTER = 60 * 60

# Only files named exactly so are ever listed, replaced or removed: they are this module's own.
_DAILY = re.compile(r"closedesk-(\d{4}-\d{2}-\d{2})\.db")
_ZIP = re.compile(r"closedesk-backup-\d{4}-\d{2}-\d{2}-\d{6}\.zip")
_PART = re.compile(r"closedesk-[0-9-]+\.db\.[0-9a-f]{8}\.part|closedesk-backup-[0-9-]+\.zip\.[0-9a-f]{8}\.part")

# Left in the folder when a copy finds the database damaged while CloseDesk still runs: the next start looks at the
# whole database (which takes too long to do at every start) and asks.
_NOTE = "database-damaged.txt"
# The last try that didn't work, for Settings.
PROBLEM_KEY = "backup_problem"

_one_at_a_time = threading.Lock()
_failed_at: dict[str, float] = {}


class Damaged(sqlite3.DatabaseError):
    """The database can be opened, and SQLite's own check finds it isn't in order."""


class NoRoom(OSError):
    """There isn't room for a copy on the disk."""


def folder(settings: Settings) -> Path:
    return settings.data_dir / FOLDER


def copies(settings: Settings) -> list[Path]:
    """The daily copies, newest first. One dated past tomorrow was made while the computer's clock was ahead: when is
    not known, so it counts as the oldest, and goes first (tomorrow's can be real: the time zone may have changed)."""
    try:
        found = [path for path in folder(settings).iterdir() if _day(path) and path.is_file()]
    except OSError:
        return []
    latest = datetime.now(settings.tz).date() + timedelta(days=1)
    return sorted(found, key=lambda path: (_day(path) <= latest, path.name), reverse=True)


def _day(path: Path) -> date | None:
    """The day a daily copy was made; None for any other file."""
    named = _DAILY.fullmatch(path.name)
    try:
        return date.fromisoformat(named.group(1)) if named else None
    except ValueError:
        return None


def said_day(path: Path) -> str:
    day = _day(path)
    return f"{day:%a %b} {day.day}, {day.year}" if day else path.name


def launcher() -> str:
    """The file a person double-clicks to open CloseDesk with its window that can ask."""
    return "CloseDesk.bat" if sys.platform == "win32" else "CloseDesk.command"


# Whether the database is in order ---------------------------------------------------------------------------


def is_damage(exc: BaseException) -> bool:
    """Whether the file itself is damaged ("malformed", "not a database"), rather than in use, out of reach or on a
    full disk: only then is a copy of any use."""
    return isinstance(exc, Damaged) or (getattr(exc, "sqlite_errorcode", None) or 0) & 0xFF in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)


def check(path: Path) -> None:
    """Have SQLite look the whole file over. Raises what is wrong with it."""
    with closing(sqlite3.connect(path, timeout=30)) as conn:
        verdict = conn.execute("PRAGMA quick_check(1)").fetchone()[0]
    if verdict != "ok":
        raise Damaged(str(verdict))


def opens(settings: Settings) -> None:
    """A quick look, for a start: raises when the database can't be opened at all."""
    if settings.db_path.is_file():
        with closing(sqlite3.connect(settings.db_path, timeout=30)) as conn:
            conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()


def look(settings: Settings) -> None:
    """``check`` the database CloseDesk uses, and leave a note for the next start when it is damaged."""
    try:
        check(settings.db_path)
    except sqlite3.Error as exc:
        if is_damage(exc):
            _leave_note(settings)
        raise
    (folder(settings) / _NOTE).unlink(missing_ok=True)


def look_if_noted(settings: Settings) -> None:
    """At a start: ``look`` only when the last copy found the database damaged. Raises what is wrong with it."""
    if (folder(settings) / _NOTE).is_file():
        look(settings)


def _leave_note(settings: Settings) -> None:
    try:
        folder(settings).mkdir(parents=True, exist_ok=True)
        (folder(settings) / _NOTE).write_text(
            f"CloseDesk's database is damaged. Close CloseDesk and open it again with {launcher()}: it asks whether to put "
            "a copy back.\nCloseDesk removes this note once the database is in order.\n",
            encoding="utf-8",
        )
    except OSError:
        log.warning("Couldn't note that the database is damaged", exc_info=True)


def newest_good(settings: Settings) -> Path | None:
    """The newest daily copy that is in order, or None."""
    for path in copies(settings):
        try:
            check(path)
            return path
        except (sqlite3.Error, OSError):
            log.warning("The copy %s isn't in order", path, exc_info=True)
    return None


# Making a copy ----------------------------------------------------------------------------------------------


def daily(store: Store, settings: Settings) -> Path | None:
    """Make today's copy when there is none yet, and remove the oldest beyond ``KEEP``. Returns it, or None when there
    was nothing to do or it didn't work: that is logged and said in Settings, and never stops what called this.
    With no mail of the user's own (an empty board, or the sample) none is made: it would push out copies that hold
    some."""
    key = str(settings.db_path)
    with _one_at_a_time:
        try:
            today = folder(settings) / f"closedesk-{datetime.now(settings.tz):%Y-%m-%d}.db"
            if today.exists() or not store.real_mail_count():
                return None
            if time.monotonic() - _failed_at.get(key, float("-inf")) < TRY_AGAIN_AFTER:
                return None
            _tidy(settings)
            made = _copy(settings, today)
            for old in [path for path in copies(settings) if path != made][KEEP - 1:]:
                old.unlink(missing_ok=True)
            _failed_at.pop(key, None)
            _remember(store, "")
            return made
        except Exception as exc:
            _failed_at[key] = time.monotonic()
            log.warning("Today's copy of the database wasn't made", exc_info=True)
            _failed(store, settings, exc)
            return None


def fresh(store: Store, settings: Settings) -> Path:
    """A copy of the database as it is now, before something changes much of it (sort_again.py): the day's copy, made
    again when there is one from earlier today. Raises ``RuntimeError`` with why it couldn't be made, in words; the
    earlier copy is kept then."""
    with _one_at_a_time:
        try:
            _tidy(settings)
            made = _copy(settings, folder(settings) / f"closedesk-{datetime.now(settings.tz):%Y-%m-%d}.db")
            for old in [path for path in copies(settings) if path != made][KEEP - 1:]:
                old.unlink(missing_ok=True)
            _failed_at.pop(str(settings.db_path), None)
            _remember(store, "")
            return made
        except Exception as exc:
            log.warning("The copy of the database wasn't made", exc_info=True)
            raise RuntimeError(_failed(store, settings, exc)) from exc


def make_zip(store: Store, settings: Settings) -> tuple[Path, str]:
    """Settings → Back up now: one zip with the database, the settings file and the AP cost codes, laid out as they are
    in CloseDesk's folder, and how to put them back. Returns it (it is removed once it was downloaded) and what to say.
    Raises ``RuntimeError`` with why it couldn't be made, in words."""
    with _one_at_a_time:
        target = folder(settings) / f"closedesk-backup-{datetime.now(settings.tz):%Y-%m-%d-%H%M%S}.zip"
        part = _part(target)
        database = None
        try:
            _tidy(settings)
            database = _copy(settings, _part(folder(settings) / f"closedesk-{datetime.now(settings.tz):%Y-%m-%d}.db"), times=2)
            left_out = []
            with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as bundle:
                bundle.write(database, f"data/{settings.db_path.name}")
                for path, name in _beside(settings):
                    try:
                        bundle.write(path, name)
                    except OSError:  # open in Excel, on some computers
                        log.warning("%s isn't in the backup", path, exc_info=True)
                        left_out.append(name.rsplit("/", 1)[-1])
                bundle.writestr("How to put this back.txt", _how_to(settings, left_out))
            os.replace(part, target)
            _remember(store, "")
        except Exception as exc:
            log.warning("The backup wasn't made", exc_info=True)
            raise RuntimeError(_failed(store, settings, exc)) from exc
        finally:
            for leftover in (part, database):
                if leftover is not None:
                    leftover.unlink(missing_ok=True)
    said = f"{target.name} is made. Keep it where you would keep your mail."
    if left_out:
        said += f" {' and '.join(left_out)} couldn't be read, so it isn't in it: close it in Excel, then back up again."
    return target, said


def made_zip(settings: Settings, name: str) -> Path | None:
    """The zip ``make_zip`` made, by its name, while it is still there; None for any other name."""
    path = folder(settings) / name
    return path if _ZIP.fullmatch(name) and path.is_file() else None


def _beside(settings: Settings) -> list[tuple[Path, str]]:
    """What goes in the zip beside the database, and its name in it: as in CloseDesk's folder."""
    from controller_inbox.cost_codes import _workbooks

    settings_file = Path(".env")  # where Settings reads it: CloseDesk runs in its own folder
    found = [(settings_file, ".env")] if settings_file.is_file() else []
    return found + [(path, f"AP cost codes/{path.name}") for path in _workbooks(settings.cost_codes_folder)]


def _how_to(settings: Settings, left_out: list[str]) -> str:
    name = settings.db_path.name
    lines = [
        f"A copy of CloseDesk, made {datetime.now(settings.tz):%Y-%m-%d %H:%M}.",
        "",
        f"data/{name}: your mail as CloseDesk filed it, tasks, corrections, conversations and most settings.",
        ".env: the settings file from CloseDesk's folder, with any keys in it (only when there is one).",
        "AP cost codes: your cost code workbooks.",
        "",
        "It holds your mail: keep it where you would keep your mail. Mail held as possible payment fraud is held in it",
        "too. The messages and attachments themselves aren't in it: they are in the inbox folder in CloseDesk's folder.",
        "",
        "To put it back:",
        "1. Close CloseDesk.",
        f"2. In CloseDesk's folder open the data folder, and move {name} out of it, for example to your Desktop.",
        f"   If {name}-wal and {name}-shm are there too, move them with it.",
        f"3. Copy {name} from this zip's data folder there.",
        "4. On a new computer, copy .env (its name starts with a dot, so a Mac hides it: Command+Shift+. shows it) and",
        "   the AP cost codes folder into CloseDesk's folder too.",
        "5. Open CloseDesk.",
        "",
    ]
    if left_out:
        lines += [f"Couldn't be read, so not in this copy: {', '.join(left_out)}.", ""]
    return "\r\n".join(lines)


def _copy(settings: Settings, target: Path, *, times: int = 1) -> Path:
    """Copy the database to ``target`` and check the copy; ``target`` is there only once it is good. ``times``: how many
    of its size the disk needs room for."""
    source = settings.db_path
    if not source.is_file():
        raise FileNotFoundError(f"{source} isn't there")
    target.parent.mkdir(parents=True, exist_ok=True)
    needed = times * sum(path.stat().st_size for path in (source, _side(source, "-wal")) if path.exists())
    free = shutil.disk_usage(target.parent).free
    if free - needed < SPARE:
        raise NoRoom(f"the disk is almost full: a copy needs {_megabytes(needed)} and {_megabytes(free)} is free")
    part = _part(target)
    try:
        with closing(sqlite3.connect(source, timeout=30)) as from_, closing(sqlite3.connect(part)) as to:
            from_.backup(to)  # in one step: one moment of the database, while CloseDesk goes on reading and writing
            to.execute("PRAGMA journal_mode = DELETE")  # the copy is this one file, with nothing beside it
        check(part)
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)
        for suffix in ("-wal", "-shm", "-journal"):
            _side(part, suffix).unlink(missing_ok=True)
    return target


def _part(target: Path) -> Path:
    """The name a file has while it is being made. A new one each time: the scheduled run may be making one too."""
    name = re.sub(r"[.][0-9a-f]{8}[.]part$", "", target.name)
    return target.with_name(f"{name}.{secrets.token_hex(4)}.part")


def _side(path: Path, suffix: str) -> Path:
    """SQLite's file beside a database: closedesk.db-wal."""
    return path.with_name(path.name + suffix)


def _megabytes(size: int) -> str:
    return f"{max(1, round(size / 1024 / 1024)):,} MB"


def _tidy(settings: Settings) -> None:
    """Remove what a copy left when the computer went off while it was being made, and zips nobody fetched."""
    for path in folder(settings).glob("closedesk-*") if folder(settings).is_dir() else []:
        try:
            if (_PART.fullmatch(path.name) or _ZIP.fullmatch(path.name)) and time.time() - path.stat().st_mtime > 60 * 60:
                path.unlink()
        except OSError:
            continue


def _failed(store: Store, settings: Settings, exc: Exception) -> str:
    """What to say about a copy that wasn't made, kept for Settings."""
    if is_damage(exc):
        _leave_note(settings)
        said = (
            f"The database is damaged, so it wasn't copied; the older copies are kept. Close CloseDesk and open it with {launcher()} in "
            "its folder: it asks whether to put a copy back."
        )
    elif isinstance(exc, NoRoom):
        said = f"No copy was made: {exc}. Make some room and try again; the older copies are kept."
    else:
        said = f"No copy was made ({getattr(exc, 'strerror', None) or exc}); the older copies are kept."
    _remember(store, said)
    return said


def _remember(store: Store, problem: str) -> None:
    try:
        if (store.get_state(PROBLEM_KEY) or "") != problem:
            store.set_state(PROBLEM_KEY, problem)
    except sqlite3.Error:  # the disk is full, or the database is what is damaged
        log.warning("Couldn't keep what happened with the backup", exc_info=True)


def describe(store: Store, settings: Settings) -> dict:
    """What Settings → Backups shows, in both interfaces."""
    found = copies(settings)
    last = ""
    if found:
        try:
            last = format_when(datetime.fromtimestamp(found[0].stat().st_mtime, settings.tz).isoformat(), settings.tz)
        except OSError:
            pass
    return {
        "last": last, "count": len(found), "keep": KEEP, "folder": str(folder(settings).resolve()),
        "problem": store.get_state(PROBLEM_KEY) or "",
    }


# Putting a copy back ----------------------------------------------------------------------------------------

SINCE = (
    "What came in or was done since that copy was made isn't in it. Mail from Outlook comes back with the next sync. Files "
    "you dropped in are kept in inbox/processed, by day: drop those into inbox/incoming again."
)


def by_hand(settings: Settings, copy: Path) -> str:
    """How to put ``copy`` back without being asked: the exact files."""
    name = settings.db_path.name
    return (
        f"To do it yourself: close CloseDesk, move {name} out of {settings.data_dir.resolve()} (with {name}-wal and {name}-shm, if they "
        f"are there), copy {copy.resolve()} there and name that copy {name}."
    )


def ask(settings: Settings, copy: Path, *, answer: Callable[[str], str] = input) -> bool:
    """In the launcher's window: whether to put ``copy`` back, and do it on a yes. Returns whether it was."""
    print(f"\nCloseDesk has a copy of its database from {said_day(copy)}, and that one is in order.")
    print(SINCE)
    print("The damaged database is kept too, under another name, in the same folder.\n")
    try:
        said = answer("Put the copy back? Type Y and press Enter. (Just Enter leaves everything as it is.) ")
    except (EOFError, KeyboardInterrupt):
        said = ""
    if said.strip().lower() not in {"y", "yes"}:
        print("\nNothing was changed.")
        return False
    try:
        aside = put_back(settings, copy)
    except (OSError, sqlite3.Error) as exc:
        print(f"\nThe copy couldn't be put back, and nothing was changed ({getattr(exc, 'strerror', None) or exc}).")
        print(f"Close every CloseDesk window and open {launcher()} again. {by_hand(settings, copy)}")
        return False
    print(f"\nDone: CloseDesk uses the copy from {said_day(copy)} now.")
    print(f"The damaged database is kept as {aside.resolve()}. Delete it once everything looks right.")
    return True


def put_back(settings: Settings, copy: Path) -> Path:
    """Put ``copy`` in the damaged database's place. That one is kept beside it (with SQLite's own files beside it, which
    belong to it alone); returns where. Raises, with everything as it was, when it can't be done."""
    from controller_inbox.overnight import run_lock

    database = settings.db_path
    ready = _side(database, ".part")
    aside = database.with_name(f"closedesk-damaged-{datetime.now(settings.tz):%Y-%m-%d-%H%M%S}.db")
    moved: list[tuple[Path, Path]] = []
    with run_lock(settings) as locked:
        if not locked:
            raise OSError("CloseDesk is reading mail in another window")
        try:
            shutil.copyfile(copy, ready)  # the copy itself stays with the others
            check(ready)
            for suffix in ("", "-wal", "-shm"):
                if _side(database, suffix).exists():
                    _side(database, suffix).rename(_side(aside, suffix))
                    moved.append((_side(database, suffix), _side(aside, suffix)))
            ready.rename(database)
        except BaseException:
            for before, now in reversed(moved):
                now.rename(before)
            raise
        finally:
            ready.unlink(missing_ok=True)
    (folder(settings) / _NOTE).unlink(missing_ok=True)
    return aside
