"""Dropped files that couldn't be read, named on Today with what to do, until the user says OK or takes them out of
``inbox/failed`` (where ``folder_mail`` moves them)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from controller_inbox.config import Settings
from controller_inbox.store import Store

STATE_KEY = "files_not_read"
# The newest kept, and how many of them Today names.
MOST_KEPT = 200
MOST_SHOWN = 10

# Outlook's own files of a whole mailbox: not mail to read, and often many gigabytes.
ARCHIVES = {".pst", ".ost", ".olm"}
A_WHOLE_ARCHIVE = "This is a whole Outlook archive. CloseDesk reads single emails: drag the emails themselves out of Outlook."
_EMAILS = {".msg", ".eml"}


class NotForReading(ValueError):
    """A file CloseDesk doesn't read, and why, in words for the user."""


def note(store: Store, name: str, exc: Exception, landed: Path | None) -> None:
    """Remember a file that couldn't be read. ``landed`` is where it was moved to, None when it couldn't be moved."""
    rows = [row for row in _rows(store) if row["file"] != name or row["landed"]]
    said = str(exc) if isinstance(exc, NotForReading) else ""
    rows.append({"file": name, "said": said, "landed": landed.name if landed else "", "at": datetime.now(timezone.utc).isoformat()})
    store.set_state(STATE_KEY, json.dumps(rows[-MOST_KEPT:]))


def _rows(store: Store) -> list[dict]:
    try:
        rows = json.loads(store.get_state(STATE_KEY) or "[]")
    except ValueError:
        return []
    return [row for row in rows if isinstance(row, dict) and row.get("file") and {"said", "landed", "at"} <= row.keys()] if isinstance(rows, list) else []


def _still_there(settings: Settings, row: dict) -> bool:
    return ((settings.inbox_failed / row["landed"]) if row["landed"] else (settings.inbox_incoming / row["file"])).exists()


def what_to_do(row: dict) -> str:
    if row["said"]:
        return row["said"]
    if Path(row["file"]).suffix.lower() in _EMAILS:
        return "Open it in Outlook, save it again and drop in the new copy. If it doesn't open there either, ask for it to be sent again."
    return "It may be damaged. If it opens in its own program, save it again and drop in the new copy."


def view(store: Store, settings: Settings) -> dict | None:
    """The panel on Today (``services.not_read``), or None. A file taken out of the folder has been dealt with."""
    rows = [row for row in _rows(store) if _still_there(settings, row)]
    if not rows:
        return None
    one = len(rows) == 1
    more = f" The newest {MOST_SHOWN} are listed." if len(rows) > MOST_SHOWN else ""
    stayed = sum(not row["landed"] for row in rows)
    if not stayed:
        where = f"{'It is' if one else 'They are'} kept in {settings.inbox_failed}."
    elif stayed == len(rows):
        where = f"{'It is' if one else 'They are'} still in the drop folder: CloseDesk couldn't move {'it' if one else 'them'} to {settings.inbox_failed}."
    else:
        where = f"Some are kept in {settings.inbox_failed}. The others are still in the drop folder: CloseDesk couldn't move them."
    return {
        "title": "A file couldn't be read" if one else f"{len(rows)} files couldn't be read",
        "text": f"{'It isn' if one else 'They aren'}'t in CloseDesk. {where}{more}",
        "items": [{"title": row["file"], "text": what_to_do(row)} for row in rows[::-1][:MOST_SHOWN]],
        # OK takes off the files shown here, not one that came since.
        "files_to": rows[-1]["at"],
    }


def ok(store: Store, to: str) -> None:
    """The user has seen them, up to the one noted at ``to``. The files stay where they are."""
    store.set_state(STATE_KEY, json.dumps([row for row in _rows(store) if row["at"] > to]))
