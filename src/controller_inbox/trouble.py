"""What is wrong with the computer, not with an email or a file: its disk is full, another program holds the database,
the database can't be written to, or it is damaged. Said in plain words wherever it shows, and never taken for a file that can't be read."""

from __future__ import annotations

import errno
import logging
import shutil
import sqlite3
from pathlib import Path

from controller_inbox.config import plain_form

log = logging.getLogger(__name__)

FULL = "This computer's disk is full. Free some space and try again. The mail already in CloseDesk is safe."
BUSY = "Another program is using CloseDesk's database. Try again in a moment."
READ_ONLY = (
    "CloseDesk can't write to its database: the file or its folder is read-only, so nothing new can be saved. Check "
    "that the CloseDesk data folder isn't set to read-only, then try again."
)
NOT_ANSWERING = (
    "CloseDesk couldn't reach its database on the disk just now. Try again in a moment; if it stays, restart the "
    "computer and check that its disk isn't full."
)
UPDATED_UNDER = (
    "CloseDesk was updated while it was open, and this needs the new version. Close CloseDesk (its window, or the black "
    "window it runs in), then open it again. Your mail and settings are kept."
)
OWN_FAULT = (
    "Something went wrong in CloseDesk itself, so this couldn't be shown or done. Your mail is safe. Try again; if it "
    "stays, close CloseDesk and open it again."
)

_NO_ROOM = {errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)}
_NO_ROOM_WINDOWS = {39, 112}  # ERROR_HANDLE_DISK_FULL, ERROR_DISK_FULL
_LITTLE = 1024 * 1024  # with less than this free, a database that can't be opened or written is out of room


def said(exc: BaseException, folder: Path | None = None) -> str:
    """What to tell the user when ``exc`` is the computer's trouble, or "" when it is something else. ``folder``: the
    data folder, to tell a full disk from one that doesn't answer."""
    from controller_inbox import backups

    if backups.is_damage(exc):
        return backups.damage_said(exc)
    if isinstance(exc, sqlite3.OperationalError):
        text = str(exc).lower()
        if "disk is full" in text:
            return FULL
        if "is locked" in text:
            return BUSY
        if "readonly database" in text:
            return READ_ONLY
        # On a full disk SQLite can't make the files it keeps beside the database, and says one of these instead.
        if "disk i/o error" in text or "unable to open database file" in text:
            return FULL if _no_room(folder) else NOT_ANSWERING
        return ""
    if isinstance(exc, OSError) and (exc.errno in _NO_ROOM or getattr(exc, "winerror", None) in _NO_ROOM_WINDOWS):
        return FULL
    if isinstance(exc, OSError) and exc.errno == errno.EROFS:
        return READ_ONLY
    return ""


def not_allowed(exc: BaseException) -> str:
    """What to say when the computer wouldn't let CloseDesk open or change a file (a folder set to read-only, security
    software, another program that has it open), or "" when it is something else."""
    if not isinstance(exc, PermissionError) or not exc.filename:
        return ""
    return (
        f"CloseDesk wasn't allowed to open or change this file: {plain_form(str(exc.filename))}. Check that it and its folder aren't "
        "read-only, that no other program has it open and that your security software isn't blocking CloseDesk."
    )


def disk_full(folder: Path) -> OSError | None:
    """The error to raise when the disk under ``folder`` is out of room, else None. For a failure that doesn't say so
    itself: Outlook writes a message's copy, and on a full disk only says that the operation failed."""
    return OSError(errno.ENOSPC, "No room on the disk") if _no_room(folder) else None


def folder_blocked(exc: BaseException) -> str:
    """What to say when a folder CloseDesk needs can't be made because a file has its name, or "" otherwise."""
    if not isinstance(exc, (NotADirectoryError, FileExistsError)) or not exc.filename:
        return ""
    wanted = Path(exc.filename)
    # A folder's name has no ending: an ending means it was a file that was in the way of another file.
    blocker = next((one for one in (wanted, *wanted.parents) if one.is_file()), None)
    if blocker is None or blocker.suffix:
        return ""
    return f"CloseDesk needs a folder here and there is a file by that name instead: {blocker}. Rename that file, then try again."


def _no_room(folder: Path | None) -> bool:
    try:
        return folder is not None and shutil.disk_usage(folder).free < _LITTLE
    except OSError:
        return False


def in_one_email(email_id: str, exc: Exception) -> None:
    """Note an email whose words couldn't be gone through, so the others still are. A full disk or a damaged database is
    no fault of the email: that is raised again."""
    if isinstance(exc, sqlite3.Error) or said(exc):
        raise exc
    log.warning("Couldn't go through the words of %s", email_id, exc_info=exc)
