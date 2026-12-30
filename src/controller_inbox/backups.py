"""Copies of CloseDesk's database, so that a damaged one can be put back.

- By itself, once a day (``daily``): when CloseDesk starts, or at the end of the day's first run. The copy is made with
  SQLite's own backup, which gives one moment of the database while CloseDesk works on it, and is checked before it
  counts. The newest ``KEEP`` stay in ``backups`` in the data folder, and one from before most of the mail was gone
  (``_push_out``). A copy that fails (the disk is full, say) stops nothing and removes nothing.
- Settings → Backups → Back up now (``make_zip``): one zip to keep somewhere else, with the settings and the AP cost
  codes.
- A damaged database (``check``): the self-check names the newest copy in order, and the double-click launcher asks
  whether to put it back (``ask``, ``put_back``). The damaged one is kept beside it, never deleted. A database that is
  gone or empty where CloseDesk has been used (``Gone``) is asked about before a new one is begun; with no copy in
  order, whether to begin again (``ask_start_over``).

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
from contextlib import closing, suppress
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

from controller_inbox.clock import format_when
from controller_inbox.config import Settings
from controller_inbox.patterns import when_used
from controller_inbox.store import Store

log = logging.getLogger(__name__)

FOLDER = "backups"
KEEP = 7
# Room left on the disk after a copy: one that would fill it isn't made (CloseDesk itself needs to write too).
SPARE = 200 * 1024 * 1024
# Up to this size the whole database is looked over at every start (about a second, read from a slow disk).
LOOK_AT_START = 100 * 1024 * 1024
# A copy that failed isn't tried again at every sync of the day.
TRY_AGAIN_AFTER = 60 * 60

# Only files named exactly so are ever listed, replaced or removed: they are this module's own.
_DAILY = when_used(r"closedesk-(\d{4}-\d{2}-\d{2})\.db")
_ZIP = when_used(r"closedesk-backup-\d{4}-\d{2}-\d{2}-\d{6}\.zip")
_PART = when_used(r"closedesk-[0-9-]+\.db\.[0-9a-f]{8}\.part|closedesk-backup-[0-9-]+\.zip\.[0-9a-f]{8}\.part")

# Left in the folder when a copy finds the database damaged while CloseDesk still runs: the next start looks at the
# whole database (which takes too long to do at every start) and asks.
_NOTE = "database-damaged.txt"
# The last try that didn't work, for Settings.
PROBLEM_KEY = "backup_problem"

_one_at_a_time = threading.Lock()
_failed_at: dict[str, float] = {}


class Damaged(sqlite3.DatabaseError):
    """The database can be opened, and SQLite's own check finds it isn't in order."""


class Gone(Damaged):
    """There is no database, or nothing at all in it, although CloseDesk has been used here before."""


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
        log.warning("SQLite's check of %s: %s", path, verdict)  # its own words are for whoever reads the log
        raise Damaged("part of the file can't be read")


def opens(settings: Settings) -> None:
    """A quick look, for a start: raises when the database can't be opened at all, and ``Gone`` when it isn't there or
    nothing is in it although CloseDesk has been used here. Asked before ``Store`` opens it, which would begin a new
    one."""
    finish_swap(settings)
    path = settings.db_path
    begun = False
    if not _empty(path):  # SQLite removes the -wal beside an empty file as it opens it, so it isn't opened
        with closing(sqlite3.connect(path, timeout=30)) as conn:
            begun = conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'emails'").fetchone() is not None
    if not begun and (_used_before(settings, path.is_file()) or newest_good(settings) is not None):
        raise Gone(f"{path.name} is empty" if path.is_file() else f"{path.name} isn't there")


def _empty(path: Path) -> bool:
    """Whether there is no file, or nothing in it. One that can't be looked at just now is neither."""
    try:
        return path.stat().st_size == 0
    except FileNotFoundError:
        return True


def _used_before(settings: Settings, there: bool) -> bool:
    """Whether this folder shows mail was kept here, so that no database is not a first start: a copy (in order or not),
    a database set aside, changes still beside the database, or, where an empty file is ``there``, mail that was read."""
    wal = _side(settings.db_path, "-wal")
    if copies(settings) or any(settings.data_dir.glob("closedesk-damaged-*.db")) or not _empty(wal):
        return True
    return there and any(path.is_file() and not path.name.startswith(".") for path in settings.inbox_processed.rglob("*"))


def look(settings: Settings) -> None:
    """``check`` the database CloseDesk uses, and leave a note for the next start when it is damaged."""
    if _empty(settings.db_path):
        return  # for ``opens`` to say: SQLite would make the file, or remove the -wal beside it
    try:
        check(settings.db_path)
    except sqlite3.Error as exc:
        if is_damage(exc):
            _leave_note(settings)
        raise
    (folder(settings) / _NOTE).unlink(missing_ok=True)


def look_at_start(settings: Settings) -> None:
    """At a start: ``look``, unless the database is so large that it would hold the start up; then only when damage was
    noted before. Raises what is wrong with it."""
    finish_swap(settings)  # first: what was being looked over may be missing its -wal
    path = settings.db_path
    if (folder(settings) / _NOTE).is_file() or (path.is_file() and path.stat().st_size <= LOOK_AT_START):
        look(settings)


def note_damage(settings: Settings, exc: BaseException) -> None:
    """While CloseDesk runs: when ``exc`` says the database is damaged, leave the note, so the next start looks at the
    whole of it and offers a copy. Nothing is written to the database."""
    if is_damage(exc) and not (folder(settings) / _NOTE).is_file():
        _leave_note(settings)


def damage_said(exc: BaseException | None = None) -> str:
    """What to say, anywhere in CloseDesk, when the database turns out to be damaged, emptied or removed."""
    if isinstance(exc, Gone):
        return (
            f"CloseDesk's database is empty or gone. Close CloseDesk and open it with {launcher()} in its folder: it asks "
            "what to do. Nothing is begun in its place until you say."
        )
    return (
        f"CloseDesk's database is damaged. Close CloseDesk and open it with {launcher()} in its folder: it asks whether to "
        "put back a copy from before."
    )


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
    """The newest daily copy that is in order and holds mail, or None."""
    for path in copies(settings):
        try:
            _check_copy(path)
            return path
        except (sqlite3.Error, OSError) as exc:
            log.warning("The copy %s isn't in order (%s)", path, exc)
    return None


def _check_copy(path: Path) -> None:
    """``check`` a copy, which also has mail in it: none is made without, and SQLite finds nothing wrong with an empty
    file (left by a power cut, say)."""
    check(path)
    if not _mail_in(path):
        raise Damaged("there is no mail in it")


def _mail_in(path: Path) -> int:
    """How many emails a copy holds; 0 when that can't be read."""
    try:
        with closing(sqlite3.connect(path, timeout=30)) as conn:
            return conn.execute("SELECT COUNT(*) FROM emails").fetchone()[0]
    except sqlite3.Error:
        return 0


# Making a copy ----------------------------------------------------------------------------------------------


def daily(store: Store, settings: Settings) -> Path | None:
    """Make today's copy when there is none yet, and remove the oldest beyond ``KEEP``. Returns it, or None when there
    was nothing to do or it didn't work: that is logged and said in Settings, and never stops what called this.
    With no mail of the user's own (an empty board, or the sample) none is made: it would push out copies that hold
    some."""
    key = str(settings.db_path)
    with _one_at_a_time:
        _tidy(settings)  # on days with nothing to copy too: what a stopped backup left can be as large as the mail
        try:
            today = folder(settings) / f"closedesk-{datetime.now(settings.tz):%Y-%m-%d}.db"
            if today.exists() or not store.real_mail_count():
                return None
            if time.monotonic() - _failed_at.get(key, float("-inf")) < TRY_AGAIN_AFTER:
                return None
            made = _copy(settings, today)
            _push_out(settings, made)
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
            _push_out(settings, made)
            _failed_at.pop(str(settings.db_path), None)
            _remember(store, "")
            return made
        except Exception as exc:
            log.warning("The copy of the database wasn't made", exc_info=True)
            raise RuntimeError(_failed(store, settings, exc)) from exc


# A copy with this many times the mail of today's is from before most of it was gone.
MUCH_MORE = 4


def _push_out(settings: Settings, made: Path) -> None:
    """Remove the copies beyond the newest ``KEEP``, but for one: when most of the mail is gone from today's (begun again
    with an empty board, say), the newest from before stays until CloseDesk holds about as much again."""
    others = [path for path in copies(settings) if path != made]
    kept, old = others[: KEEP - 1], others[KEEP - 1 :]
    if not old:
        return
    much = MUCH_MORE * max(1, _mail_in(made))
    stays = None
    if not any(_mail_in(path) >= much for path in kept):
        stays = next((path for path in old if _mail_in(path) >= much), None)
    for path in old:
        if path != stays:
            try:
                path.unlink(missing_ok=True)
            except OSError:  # Windows, while another program has it open: it goes another day
                log.info("The old copy %s can't be removed just now", path, exc_info=True)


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
                    with suppress(OSError):  # Windows, while an antivirus reads it: ``_tidy`` removes it later
                        leftover.unlink(missing_ok=True)
    said = f"{target.name} is made. Look for it in your Downloads folder. Keep it where you would keep your mail."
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
    needed = times * (source.stat().st_size + _size(_side(source, "-wal")))
    free = shutil.disk_usage(target.parent).free
    if free - needed < SPARE:
        raise NoRoom(f"the disk is almost full: a copy needs {_megabytes(needed)} and {_megabytes(free)} is free")
    part = _part(target)
    try:
        with closing(sqlite3.connect(source, timeout=30)) as from_, closing(sqlite3.connect(part)) as to:
            from_.backup(to)  # in one step: one moment of the database, while CloseDesk goes on reading and writing
            to.execute("PRAGMA journal_mode = DELETE")  # the copy is this one file, with nothing beside it
        check(part)
        _to_disk(part)
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)
        for suffix in ("-wal", "-shm", "-journal"):
            _side(part, suffix).unlink(missing_ok=True)
    return target


def _size(path: Path) -> int:
    """How big a file is, 0 when it isn't there. SQLite deletes its "-wal" file by itself, so it is never looked for first
    and measured after."""
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


def _to_disk(path: Path) -> None:
    """Have the computer write the file out before it gets its name: a power cut then can't leave it empty."""
    with open(path, "r+b") as handle:
        os.fsync(handle.fileno())


def _part(target: Path) -> Path:
    """The name a file has while it is being made. A new one each time: the scheduled run may be making one too."""
    name = re.sub(r"[.][0-9a-f]{8}[.]part$", "", target.name)
    return target.with_name(f"{name}.{secrets.token_hex(4)}.part")


SWAPPING = ".swapping"  # beside the database while another takes its place: the name the old one is kept under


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

SINCE_EMPTY = (
    "Mail still in the Outlook folders CloseDesk reads comes back with the next sync; files already read are in "
    "inbox/processed, to drop into inbox/incoming again."
)

SINCE = (
    "What came in or was done since that copy was made isn't in it. Mail that is still in the Outlook folders CloseDesk "
    "reads comes back with the next sync. The rest is kept as files, to drop into inbox/incoming again: mail you have since "
    "moved or deleted in Outlook is in inbox/processed/outlook, what you dropped in is in inbox/processed, by day (drop in "
    "the day's whole folder, so each message keeps its files), and what couldn't be read is in inbox/failed. Mail that is "
    "in CloseDesk already isn't added twice. Outlook, or a calendar, that you have disconnected since stays disconnected."
)


def by_hand(settings: Settings, copy: Path) -> str:
    """How to put ``copy`` back without being asked: the exact files."""
    name = settings.db_path.name
    return (
        f"To do it yourself: close CloseDesk, move {name} out of {settings.data_dir.resolve()} (with {name}-wal and {name}-shm, if they "
        f"are there), copy {copy.resolve()} there and name that copy {name}."
    )


def ask(settings: Settings, copy: Path, *, answer: Callable[[str], str] = input, gone: bool = False) -> bool:
    """In the launcher's window: whether to put ``copy`` back, and do it on a yes. Returns whether it was. ``gone``: the
    database isn't damaged but empty or not there: just Enter (or n) then begins with an empty board. Anything else that
    isn't a yes changes nothing, and it is asked again at the next start."""
    print(f"\nCloseDesk has a copy of its database from {said_day(copy)}, and that one is in order.")
    print(SINCE)
    if not gone:
        print("The damaged database is kept too, under another name, in the same folder.")
    print()
    try:
        said = answer(f"Put the copy back? Type Y and press Enter. (Just Enter {'starts with an empty board' if gone else 'leaves everything as it is'}.) ")
    except (EOFError, KeyboardInterrupt):
        said = None  # closed, not answered: asked again at the next start
    said = None if said is None else said.strip().lower()
    if said not in {"y", "yes"}:
        if not gone or said is None:
            print("\nNothing was changed.")
        elif said not in {"", "n", "no"}:  # a slip of the keys doesn't begin an empty board
            print(f"\nNothing was changed. Open {launcher()} again and type Y, or just press Enter.")
        else:
            try:
                start_over(settings)  # begun, so it isn't asked again
            except (OSError, sqlite3.Error) as exc:
                print(f"\nIt couldn't be done, and nothing was changed ({getattr(exc, 'strerror', None) or exc}).")
                print(f"Close every CloseDesk window and open {launcher()} again.")
            else:
                print("\nNothing was put back: CloseDesk starts with an empty board. The copies stay where they are.")
        return False
    try:
        aside = put_back(settings, copy)
    except (OSError, sqlite3.Error) as exc:
        print(f"\nThe copy couldn't be put back, and nothing was changed ({getattr(exc, 'strerror', None) or exc}).")
        print(f"Close every CloseDesk window and open {launcher()} again. {by_hand(settings, copy)}")
        return False
    print(f"\nDone: CloseDesk uses the copy from {said_day(copy)} now.")
    if not gone:
        print(f"The damaged database is kept as {aside.resolve()}. Delete it once everything looks right.")
    return True


def put_back(settings: Settings, copy: Path) -> Path:
    """Put ``copy`` in the damaged database's place. That one is kept beside it (with SQLite's own files beside it, which
    belong to it alone); returns where. Raises, with everything as it was, when it can't be done."""
    from controller_inbox import outlook_sync
    from controller_inbox.overnight import run_lock

    database = settings.db_path
    ready = _side(database, ".part")
    aside = _aside_name(settings)
    with run_lock(settings) as locked:
        if not locked:
            raise OSError("CloseDesk is reading mail in another window")
        try:
            _discard(ready)
            shutil.copyfile(copy, ready)  # the copy itself stays with the others
            _check_copy(ready)
            _to_disk(ready)
            _take_its_place(ready, database, aside)
        finally:
            _discard(ready)
    (folder(settings) / _NOTE).unlink(missing_ok=True)
    try:  # a Disconnect since the copy was made isn't in it; looked up at every start too (web.create_app)
        outlook_sync.keep_to_no(Store(database))
    except (sqlite3.Error, OSError):
        log.warning("Couldn't look up what was said about reading Outlook", exc_info=True)
    return aside


def ask_start_over(settings: Settings, *, answer: Callable[[str], str] = input, gone: bool = False) -> bool:
    """In the launcher's window, when no copy is in order: whether to begin with an empty board, and do it on a yes.
    Returns whether it was. Without one nothing is changed."""
    found = "empty or not there" if gone else "damaged and can't be opened"
    print(f"\nCloseDesk's database is {found}, and there is no copy of it that is in order.")
    print("If you have a zip from Settings, Back up now, or your computer keeps backups, put that back instead: close this")
    print("window and nothing is changed.")
    print("Starting with an empty board keeps every file that is there now; the database is only renamed. " + SINCE_EMPTY)
    print()
    try:
        said = answer("Start with an empty board? Type Y and press Enter. (Just Enter leaves everything as it is.) ")
    except (EOFError, KeyboardInterrupt):
        said = ""
    if said.strip().lower() not in {"y", "yes"}:
        print("\nNothing was changed.")
        return False
    try:
        aside = start_over(settings)
    except (OSError, sqlite3.Error) as exc:
        print(f"\nIt couldn't be done, and nothing was changed ({getattr(exc, 'strerror', None) or exc}).")
        print(f"Close every CloseDesk window and open {launcher()} again.")
        return False
    print("\nDone: CloseDesk starts with an empty board.")
    if aside.exists():
        print(f"The old database is kept as {aside.resolve()}.")
    return True


def start_over(settings: Settings) -> Path:
    """Begin a new database, with what is there now renamed beside it. Returns the name it got."""
    from controller_inbox.overnight import run_lock

    database = settings.db_path
    ready = _side(database, ".part")
    aside = _aside_name(settings)
    with run_lock(settings) as locked:
        if not locked:
            raise OSError("CloseDesk is reading mail in another window")
        try:
            _discard(ready)
            Store(ready)  # begun beside the old one, which stays in place until this one is whole
            _take_its_place(ready, database, aside)
        finally:
            _discard(ready)
    (folder(settings) / _NOTE).unlink(missing_ok=True)
    return aside


def _aside_name(settings: Settings) -> Path:
    """A name no file has yet: nothing set aside before is written over."""
    stem = f"closedesk-damaged-{datetime.now(settings.tz):%Y-%m-%d-%H%M%S}"
    aside, number = settings.db_path.with_name(f"{stem}.db"), 1
    while aside.exists():
        number += 1
        aside = settings.db_path.with_name(f"{stem}-{number}.db")
    return aside


def _discard(ready: Path) -> None:
    """Remove a database that was being made ready, with anything SQLite left beside it."""
    for suffix in ("", "-wal", "-shm", "-journal"):
        _side(ready, suffix).unlink(missing_ok=True)


def _take_its_place(ready: Path, database: Path, aside: Path) -> None:
    """Keep the database under the name ``aside``, then put ``ready`` in its place. The database never goes missing on
    the way: stopped at any moment (the window closed, the power off), the next start finds the old one or the new one.
    Raises, with everything as it was, when it can't be done."""
    note = _side(database, SWAPPING)
    beside = [suffix for suffix in ("-wal", "-shm") if _side(database, suffix).exists()]
    kept = [suffix for suffix in ("", *beside) if _side(database, suffix).exists()]
    try:
        for suffix in kept:
            _keep(_side(database, suffix), _side(aside, suffix))
        # Said first: stopped from here to the new file being in, the -wal goes back at the next start (finish_swap).
        note.write_text(aside.name, encoding="utf-8")
        _to_disk(note)
        for suffix in beside:  # they belong to the old database alone: the new one must not read them
            _side(database, suffix).unlink()
        os.replace(ready, database)
    except BaseException:
        if ready.exists():  # not replaced
            for suffix in beside:
                if not _side(database, suffix).exists():
                    _keep(_side(aside, suffix), _side(database, suffix))
            for suffix in kept:
                # Windows holds an open file under each of its names: that one stays, and the reason it failed is said.
                with suppress(OSError):
                    _side(aside, suffix).unlink(missing_ok=True)
        note.unlink(missing_ok=True)
        raise
    note.unlink(missing_ok=True)


def finish_swap(settings: Settings) -> None:
    """Before the database is opened: when putting a copy back (or starting over) was stopped before the new file was
    in, the old database gets its -wal back, which holds its last changes. Nothing to do otherwise."""
    from controller_inbox.overnight import run_lock

    database = settings.db_path
    note, ready = _side(database, SWAPPING), _side(database, ".part")
    if not note.exists():
        return
    with run_lock(settings) as locked:
        if not locked or not note.exists():
            return  # the one that is at it says how it ends
        aside = database.with_name(Path(note.read_text(encoding="utf-8").strip()).name)
        if ready.exists() and database.exists() and aside.is_file():  # the new file never got in
            for suffix in ("-wal", "-shm"):
                if _side(aside, suffix).exists() and not _side(database, suffix).exists():
                    _keep(_side(aside, suffix), _side(database, suffix))
            for suffix in ("", "-wal", "-shm"):
                _side(aside, suffix).unlink(missing_ok=True)
        _discard(ready)
        note.unlink(missing_ok=True)


def _keep(path: Path, under: Path) -> None:
    """Give ``path`` a second name; where the disk can't do that, a copy."""
    try:
        os.link(path, under)
    except OSError:
        shutil.copy2(path, under)
        _to_disk(under)
