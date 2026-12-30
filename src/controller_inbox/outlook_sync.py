"""Copy mail from classic Outlook into CloseDesk, and keep the copies in step with Outlook. Read only.

Each sync reads the chosen folders' tables (``outlook_desktop.OutlookSession.scan``) for mail received in the last
``days`` days and compares them with what was copied before (the ``outlook_items`` table):

- a message not copied yet is saved as a .msg copy and read like one dropped in the drop folder;
- a copied message that was read or unread, flagged or moved in Outlook gets the same here;
- a copied message that is gone from the chosen folders is looked up: deleted (in Deleted Items, Junk, or gone
  for good) removes CloseDesk's copy; moved to a folder that isn't synced keeps it, noting where it went.

Nothing is ever written to Outlook. A folder that can't be read this time removes nothing, and only a message
Outlook says it doesn't have any more (or that is in Deleted Items or Junk) counts as deleted, so a hiccup in
Outlook can't empty the board. Nor does a mailbox that isn't open just now: its mail stays as it is.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import tempfile
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from controller_inbox.clock import format_when
from controller_inbox.config import Settings
from controller_inbox.extract import redact_financial_secrets
from controller_inbox.mail_identity import content_id, find_existing, same_time, tidy
from controller_inbox.outlook_desktop import GONE, FolderInfo, NotInOutlook, OutlookError, Seen, gone, kind_of, trouble
from controller_inbox.patterns import when_used
from controller_inbox.store import Store
from controller_inbox.trouble import disk_full
from controller_inbox.trouble import said as computer_trouble

log = logging.getLogger(__name__)

AUTO_KEY = "outlook_auto"
INTERVAL_KEY = "outlook_interval"
DAYS_KEY = "outlook_days"
FOLDERS_KEY = "outlook_folders"
SUBFOLDERS_KEY = "outlook_subfolders"
FOLDER_LIST_KEY = "outlook_folder_list"
ACCOUNT_KEY = "outlook_account"
LAST_SYNC_KEY = "outlook_last_sync"
LAST_RESULT_KEY = "outlook_last_result"
# When each folder was last read to its end ({path: stamp}): what came since is read next, however long ago that was.
READ_TO_KEY = "outlook_read_to"
# The mail Outlook couldn't say anything about (still there? where?) in the last sync, by its ids there.
ASK_AGAIN_KEY = "outlook_ask_again"
# The last sync that didn't work (``last_failure``), shown on Settings → Sync inbox until a sync works again.
LAST_ERROR_KEY = "outlook_last_error"
# A long reading, the newest mail first, that isn't through yet (``_Reading``).
READING_KEY = "outlook_reading"
# The messages Outlook wouldn't hand over when last tried: named on Today and in Settings until they come in.
MISSING_KEY = "outlook_missing"
# Settings → Sync inbox: when the user agreed that CloseDesk reads Outlook (and the calendar, a separate yes).
CONSENT_KEY = "outlook_consent"
CALENDAR_KEY = "outlook_calendar"
CALENDAR_LAST_KEY = "outlook_calendar_last"
CALENDAR_READ_KEY = "outlook_calendar_read"  # the days it was read for (``calendar_read``)
# Why the calendar couldn't be read when last tried ({"at", "error"}), though the mail was: "" once it is read.
CALENDAR_ERROR_KEY = "outlook_calendar_error"
CALENDAR_AGAIN_KEY = "outlook_calendar_again"  # set when a version that kept private meetings' titles read it (store.py)
CALENDAR_NEAR_KEY = "outlook_calendar_near"  # when the coming days were last read (``sync_calendar``'s ``near``)
# The other mailboxes' calendars the user picked to be read too (names as in ``FolderInfo.mailbox``): none unless picked.
SHARED_CALENDARS_KEY = "outlook_shared_calendars"
SHARED_IDS_KEY = "outlook_shared_ids"  # which mailboxes they are (``_named_now``)
SHARED_READ_KEY = "outlook_shared_read"  # when each was last read, and why not (``shared_read``)
CALENDAR_EVERY = timedelta(minutes=60)
CALENDAR_NEAR = timedelta(days=14)  # read with every sync

INTERVALS = (5, 15, 30, 60)  # minutes between automatic syncs while CloseDesk is open
DAYS = (7, 30, 90, 365)  # how far back mail is copied
DEFAULT_INTERVAL = 15
DEFAULT_DAYS = 30
# More new mail than this is copied the newest first, this many at a time, so Today is of use within a minute.
AT_ONCE = 25
# How long a long reading waits for a folder or message Outlook won't hand over, before CloseDesk goes on without it.
GAP_WAIT = timedelta(hours=1)

Progress = Callable[[str, int, int, str], None]


def config(store: Store) -> dict:
    """The sync settings saved from Settings → Sync inbox."""
    interval = _int(store.get_state(INTERVAL_KEY), DEFAULT_INTERVAL)
    days = _int(store.get_state(DAYS_KEY), DEFAULT_DAYS)
    try:
        folders = [str(path) for path in json.loads(store.get_state(FOLDERS_KEY) or "[]")]
    except ValueError:
        folders = []
    consented = decided(store)
    return {
        "auto": store.get_state(AUTO_KEY) == "1",
        "interval": interval if interval in INTERVALS else DEFAULT_INTERVAL,
        "days": days if days in DAYS else DEFAULT_DAYS,
        "folders": folders,
        "subfolders": store.get_state(SUBFOLDERS_KEY) != "0",
        "consent": consented not in NO_CONSENT,
        "consented_at": consented if consented[:1].isdigit() else "",
        "calendar": store.get_state(CALENDAR_KEY) == "1",
    }


# What CONSENT_KEY holds: "" not decided yet; "none" never agreed; "revoked" disconnected; "before" agreed before
# Settings asked (it was turned on, or used); else when the user agreed (an ISO time).
NO_CONSENT = ("", "none", "revoked")


def calendar_on(store: Store, conn=None) -> bool:
    """Whether Outlook's calendar is read and shown: the user agreed to the sync and turned the calendar on. Read in
    ``conn``'s transaction when given (``sync_calendar``)."""
    consent = store.get_state(CONSENT_KEY, conn=conn) or ""
    return consent not in NO_CONSENT and store.get_state(CALENDAR_KEY, conn=conn) == "1"


@dataclass(frozen=True)
class CalendarRead:
    """What has been read of Outlook's calendar: from when to when, last at ``at``, and whether that read got all of
    it."""

    start: datetime
    end: datetime
    at: datetime
    whole: bool


def calendar_read(store: Store) -> CalendarRead | None:
    """How far Outlook's calendar has been read; None when it isn't on or hasn't been read. On a day outside it, no
    meeting says nothing."""
    from controller_inbox import calendar_events

    if not calendar_on(store):
        return None
    try:
        said = json.loads(store.get_state(CALENDAR_READ_KEY) or "{}")
        if said:
            return CalendarRead(*(datetime.fromisoformat(said[key]) for key in ("start", "end", "at")), bool(said["whole"]))
        at = datetime.fromisoformat(store.get_state(CALENDAR_LAST_KEY) or "")  # read by a version that kept only when
    except (ValueError, KeyError, TypeError):
        return None
    return CalendarRead(at - calendar_events.WINDOW_BACK, at + calendar_events.WINDOW_AHEAD, at, False)


def calendar_seen(store: Store) -> datetime | None:
    """When Outlook's calendar was last read, the coming days alone included; None when it isn't on or never was."""
    if not calendar_on(store):
        return None
    found = []
    for key in (CALENDAR_LAST_KEY, CALENDAR_NEAR_KEY):
        try:
            found.append(datetime.fromisoformat(store.get_state(key) or ""))
        except ValueError:
            continue
    return max(found, default=None)


def shared_calendars(store: Store, conn=None) -> list[str]:
    """The other mailboxes whose calendars are read too, as the user picked them; [] while the calendar is off."""
    try:
        names = json.loads(store.get_state(SHARED_CALENDARS_KEY, conn=conn) or "[]") if calendar_on(store, conn) else []
    except ValueError:
        return []
    return [name for name in names if isinstance(name, str) and name] if isinstance(names, list) else []


def set_shared_calendars(store: Store, names: list[str]) -> None:
    """Read these other mailboxes' calendars too, with the next sync. What was read of one no longer picked goes. Each
    is kept with the id Outlook has for that mailbox: another one shown under the same name isn't read for it."""
    picked = [name for name in dict.fromkeys(names) if name]
    before, ids, here = shared_calendars(store), _shared_ids(store), _open_mailboxes(store)
    _note_no(store, shared=set(before) - set(picked), shared_yes=picked)
    ids = {name: mailbox for name in picked if (mailbox := (ids.get(name) if name in before else None) or here.get(name))}
    with store.transaction() as conn:
        store.set_state(SHARED_CALENDARS_KEY, json.dumps(picked), conn=conn)
        store.set_state(SHARED_IDS_KEY, json.dumps(ids), conn=conn)
        store.forget_shared_meetings(keep=picked, conn=conn)
        store.set_state(SHARED_READ_KEY, json.dumps({name: said for name, said in shared_read(store, conn).items() if name in picked}), conn=conn)


def _shared_ids(store: Store) -> dict[str, str]:
    """The id in Outlook of each mailbox whose calendar was picked, by the name it was picked under."""
    try:
        ids = json.loads(store.get_state(SHARED_IDS_KEY) or "{}")
    except ValueError:
        return {}
    return ids if isinstance(ids, dict) else {}


def _open_mailboxes(store: Store) -> dict[str, str]:
    """The id of each mailbox Outlook had open when its folders were last listed, by its name there."""
    return {row["mailbox"]: row["store"] for row in folder_list(store) if row.get("mailbox") and row.get("store") and not row.get("away")}


def _named_now(store: Store, name: str) -> str:
    """What Outlook calls the mailbox picked as ``name`` now: two mailboxes with one name are told apart by a number,
    which goes to the other when the first is taken out of Outlook. Raises when only another one has that name."""
    ids, here = _shared_ids(store), _open_mailboxes(store)
    if name not in ids:
        if name in here:  # picked before its id was known
            store.set_state(SHARED_IDS_KEY, json.dumps(ids | {name: here[name]}))
        return name
    now = next((called for called, mailbox in here.items() if mailbox == ids[name]), "")
    if not now and name in here:
        raise OutlookError(
            f"The mailbox Outlook shows as {name} now isn't the one you ticked, so its calendar isn't read. To read this one, untick it and tick it again."
        )
    return now or name


def shared_read(store: Store, conn=None) -> dict[str, dict]:
    """For each shared calendar read or tried: ``at``, when it was last read ("" for never), and ``error``, why it
    couldn't be the last time ("" when it was)."""
    try:
        said = json.loads(store.get_state(SHARED_READ_KEY, conn=conn) or "{}")
    except ValueError:
        return {}
    return said if isinstance(said, dict) else {}


def shared_choices(store: Store) -> list[dict]:
    """The other mailboxes' calendars the user can pick: those of the mailboxes Outlook has open, and those picked
    before, each its ``name``, whether it is ``on``, and why it couldn't be read the last time (``error``). None while
    the user's own calendar isn't read."""
    if not calendar_on(store):
        return []
    picked, said = shared_calendars(store), shared_read(store)
    names = dict.fromkeys([*(row.get("mailbox") for row in folder_list(store)), *picked])
    return [{"name": name, "on": name in picked, "error": (said.get(name) or {}).get("error", "")} for name in names if name]


def _note_shared(store: Store, name: str, conn, *, at: str = "", error: str = "") -> None:
    said = shared_read(store, conn)
    said[name] = {"at": at or (said.get(name) or {}).get("at", ""), "error": error}
    store.set_state(SHARED_READ_KEY, json.dumps(said), conn=conn)


def _connected(store: Store, conn=None) -> bool:
    """Whether the user still agrees that CloseDesk reads Outlook (Disconnect may be clicked while a sync runs)."""
    return (store.get_state(CONSENT_KEY, conn=conn) or "") not in NO_CONSENT


def routes(store: Store, settings: Settings) -> list[str]:
    """How Outlook is connected, [] when it isn't: "classic" (the user agreed in Settings → Sync inbox) and "graph" (the
    Microsoft 365 sign-in an IT team sets up). What ``status``, ``watch`` and the pages' sidebar say."""
    return [name for name, on in (("classic", decided(store) not in NO_CONSENT), ("graph", settings.graph_configured)) if on]


def decided(store: Store) -> str:
    """Whether the user agreed, decided once: someone who had turned the sync on, or synced, before this version
    asked had agreed to it and isn't asked again; anyone else hasn't. Recorded the first time it is asked (when
    CloseDesk starts after the update), so turning automatic sync on later never counts as a yes."""
    value = store.get_state(CONSENT_KEY) or ""
    if value:
        return value
    value = "before" if store.get_state(AUTO_KEY) == "1" or store.get_state(LAST_SYNC_KEY) else "none"
    store.set_state(CONSENT_KEY, value)
    return value


def connect(store: Store, *, calendar: bool, now: datetime | None = None) -> None:
    """The user agreed, in the prompt, that CloseDesk reads their mail (and, with ``calendar``, their calendar) from
    Outlook and keeps it up to date: automatic sync goes on with the settings as they are (the Inbox, the last 30
    days, every 15 minutes, unless changed)."""
    if not _connected(store) and (reading := _Reading.of(store)) is not None:
        replace(reading, ended="").keep(store)  # the rest of it is on its way again
    store.set_state(CONSENT_KEY, (now or datetime.now(timezone.utc)).isoformat(timespec="seconds"))
    store.set_state(AUTO_KEY, "1")
    store.set_state(CALENDAR_KEY, "1" if calendar else "0")
    _note_no(store, mail=False, calendar=not calendar)
    for key in (LAST_ERROR_KEY, CALENDAR_ERROR_KEY):
        store.set_state(key, "")  # a sync that ended after Disconnect isn't this connection's


def disconnect(store: Store) -> None:
    """Stop reading Outlook. The mail copied stays (a long reading that was under way is still put in order); the
    meetings read from its calendar go (they would only go stale); connecting again asks again."""
    _note_no(store, mail=True, calendar=True, shared=shared_calendars(store))
    store.set_state(CONSENT_KEY, "revoked")
    if (reading := _Reading.of(store)) is not None:  # what comes in from now on is no part of it
        replace(reading, ended=reading.goes_to or datetime.now(timezone.utc).isoformat(), gaps={}, through=False).keep(store)
    for key in (CALENDAR_KEY, CALENDAR_LAST_KEY, CALENDAR_READ_KEY, CALENDAR_NEAR_KEY, CALENDAR_ERROR_KEY, SHARED_CALENDARS_KEY, SHARED_IDS_KEY, SHARED_READ_KEY, LAST_SYNC_KEY, READ_TO_KEY, ASK_AGAIN_KEY, LAST_ERROR_KEY, MISSING_KEY):
        store.set_state(key, "")
    store.set_state(AUTO_KEY, "0")
    store.forget_meetings("outlook")


# What you last said no to (Disconnect, a calendar unticked), beside the database: a copy of the database put back from
# before has the yes of that day in it. A yes takes it out again.
NO_FILE = "outlook-no.json"


def _said_no(store: Store) -> dict:
    """``mail``, ``calendar``: whether it was turned off; ``shared``: the other mailboxes' calendars that were."""
    try:
        kept = json.loads((store.path.parent / NO_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        kept = {}
    kept = kept if isinstance(kept, dict) else {}
    shared = kept.get("shared")
    return {"mail": bool(kept.get("mail")), "calendar": bool(kept.get("calendar")), "shared": shared if isinstance(shared, list) else []}


def _note_no(store: Store, *, mail: bool | None = None, calendar: bool | None = None, shared: Iterable[str] = (), shared_yes: Iterable[str] = ()) -> None:
    was = _said_no(store)
    no = {"mail": was["mail"] if mail is None else mail, "calendar": was["calendar"] if calendar is None else calendar,
          "shared": sorted({*was["shared"], *shared} - set(shared_yes))}
    if no == was:
        return
    path = store.path.parent / NO_FILE
    try:
        if not any(no.values()):
            path.unlink(missing_ok=True)
            return
        part = path.with_name(path.name + ".part")
        part.write_text(json.dumps(no), encoding="utf-8")
        part.replace(path)
    except OSError:  # said in the database too; only a copy put back wouldn't know
        log.warning("Couldn't note what was said about reading Outlook", exc_info=True)


def keep_to_no(store: Store) -> None:
    """When CloseDesk starts, and when a copy of the database is put back: what you said no to since that copy was made
    stays off, and is asked again before it is read."""
    if not _connected(store) and (reading := _Reading.of(store)) is not None and not reading.ended:
        # Disconnected half-way with a version that didn't keep when: mail from now on is no part of that reading.
        replace(reading, ended=datetime.now(timezone.utc).isoformat()).keep(store)
    no = _said_no(store)
    if not any(no.values()) or decided(store) in NO_CONSENT:
        return
    if no["mail"]:
        disconnect(store)
        return
    if no["calendar"] and calendar_on(store):
        set_calendar(store, False)
    elif set(no["shared"]) & set(names := shared_calendars(store)):
        set_shared_calendars(store, [name for name in names if name not in no["shared"]])


# What a trouble with Outlook can be (``outlook_desktop.kind_of``).
KINDS = ("closed", "busy", "gone", "offline", "blocked", "other")


def note_failure(store: Store, error: str, now: datetime | None = None, *, kind: str = "other", conn=None) -> None:
    """Keep why this sync didn't work, for Settings → Sync inbox (until the next one works), and since when it hasn't: the
    first of the failures in a row with the same trouble."""
    stamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    before = last_failure(store, conn=conn)
    same = before and before["kind"] == kind and (kind != "other" or before["error"] == error)
    said = {"at": stamp, "since": before["since"] if same else stamp, "error": error, "kind": kind}
    store.set_state(LAST_ERROR_KEY, json.dumps(said), conn=conn)


def last_failure(store: Store, *, conn=None) -> dict:
    """The last sync that didn't work: when (``at``), since when it hasn't (``since``), why (``error``) and which
    ``kind`` of trouble (``KINDS``). {} when the last one worked. "offline" is a sync that did work, of an Outlook that
    gets no new mail."""
    return _failure(store, LAST_ERROR_KEY, conn)


def calendar_failure(store: Store) -> dict:
    """Why Outlook's calendar couldn't be read in the last sync that tried, as ``last_failure`` has it; {} once it is
    read. The mail may well have been read all the same."""
    return _failure(store, CALENDAR_ERROR_KEY)


def _failure(store: Store, key: str, conn=None) -> dict:
    try:
        said = json.loads(store.get_state(key, conn=conn) or "{}")
    except ValueError:
        return {}
    if not isinstance(said, dict) or not said.get("error"):
        return {}
    at = said.get("at") or ""  # an earlier version kept only when and why
    return {"at": at, "since": said.get("since") or at, "error": said["error"], "kind": said["kind"] if said.get("kind") in KINDS else "other"}


def first_reading(store: Store) -> bool:
    """Whether the user agreed and no sync has got to its end since."""
    return _connected(store) and not store.get_state(LAST_SYNC_KEY)


def automatic(store: Store) -> bool:
    """Whether automatic sync is on, and the user agreed."""
    cfg = config(store)
    return cfg["auto"] and cfg["consent"]


def _calendar_not_read(store: Store, report: dict, error: str, now: datetime) -> None:
    report["failed"].append({"folder": "Calendar", "error": error[:300]})
    with store.transaction() as conn:
        if calendar_on(store, conn):  # else turned off while it was read: no trouble
            stamp = now.astimezone(timezone.utc).isoformat()
            store.set_state(CALENDAR_ERROR_KEY, json.dumps({"at": stamp, "error": error[:300]}), conn=conn)


def missing(store: Store) -> list[dict]:
    """The messages in Outlook's synced folders that couldn't be copied when last tried, each its ``entry_id``,
    ``folder``, ``subject``, ``received`` and why (``error``). Each is tried again with every sync."""
    try:
        return list(json.loads(store.get_state(MISSING_KEY) or "[]"))
    except ValueError:
        return []


def set_calendar(store: Store, on: bool) -> None:
    _note_no(store, calendar=not on, shared=[] if on else shared_calendars(store))
    store.set_state(CALENDAR_KEY, "1" if on else "0")
    store.set_state(CALENDAR_ERROR_KEY, "")
    if not on:
        for key in (CALENDAR_LAST_KEY, CALENDAR_READ_KEY, CALENDAR_NEAR_KEY, SHARED_CALENDARS_KEY, SHARED_IDS_KEY, SHARED_READ_KEY):
            store.set_state(key, "")
        store.forget_meetings("outlook")


def save_config(store: Store, *, auto: bool, interval: int, days: int, folders: list[str], subfolders: bool) -> None:
    if interval not in INTERVALS:
        raise ValueError(f"Choose how often to sync: every {', '.join(map(str, INTERVALS))} minutes.")
    if days not in DAYS:
        raise ValueError(f"Choose how far back to copy: {', '.join(map(str, DAYS))} days.")
    known = {row["path"] for row in folder_list(store)}
    picked = [path for path in dict.fromkeys(folders) if not known or path in known]
    # Automatic sync goes on only once the user has agreed (Connect): saving these settings is no yes.
    store.set_state(AUTO_KEY, "1" if auto and config(store)["consent"] else "0")
    store.set_state(INTERVAL_KEY, str(interval))
    store.set_state(DAYS_KEY, str(days))
    store.set_state(FOLDERS_KEY, json.dumps(picked))
    store.set_state(SUBFOLDERS_KEY, "1" if subfolders else "0")


def folder_list(store: Store) -> list[dict]:
    """Outlook's mail folders as last read (Check Outlook, or a sync)."""
    return [row for row in _folder_rows(store) if not row.get("gone")]


def _folder_rows(store: Store) -> list[dict]:
    """``folder_list``, and the picked folders renamed or deleted in Outlook since (``gone``)."""
    try:
        return list(json.loads(store.get_state(FOLDER_LIST_KEY) or "[]"))
    except ValueError:
        return []


def remember_folders(store: Store, session) -> list[FolderInfo]:
    """Read Outlook's folders and keep the list for Settings. The folders of a mailbox that isn't open just now stay in
    it, marked ``away``: all of them while a mailbox is offline, else those of a mailbox with a folder picked, so saving
    Settings meanwhile doesn't drop the pick."""
    infos = session.folders()
    if not _connected(store):
        return infos  # disconnected meanwhile: nothing is kept
    rows = [{"path": f.path, "depth": f.depth, "inbox": f.inbox, "trash": f.trash, "mailbox": f.mailbox, "store": f.store_id} for f in infos]
    here = {row["path"] for row in rows}
    before = {row["path"]: row for row in _folder_rows(store)}
    picked = config(store)["folders"]
    closed = {path: _closed_mailbox(path, before.get(path), infos) for path in (*before, *picked) if path not in here}
    offline = getattr(session, "left_out", False)
    kept = {closed[path] for path in picked if closed.get(path)}
    for path, box in closed.items():
        row = before.get(path) or {"path": path, "depth": path.count("/"), "inbox": False, "trash": False}
        if box and (offline or box in kept):
            rows.append({**row, "mailbox": box, "away": True})
        elif path in picked:
            rows.append({**row, "mailbox": "", "gone": True})
    store.set_state(FOLDER_LIST_KEY, json.dumps(rows))
    account = session.account()
    if account:
        store.set_state(ACCOUNT_KEY, account)
    return infos


def _closed_mailbox(path: str, row: dict | None, infos: list[FolderInfo]) -> str:
    """The mailbox or data file a folder is in, when Outlook doesn't have it open now; "" for a folder of the default
    mailbox, or of one that is open (a folder missing from it was renamed or deleted). ``row``: the folder as last listed,
    which says whose it is; an earlier version's list didn't, but a second mailbox's folders begin with its name."""
    if row is not None and "mailbox" in row:
        box = row["mailbox"]
    else:
        box, inside, _ = path.partition("/")
        if not inside or (row is not None and path.count("/") < row["depth"]) or any(f.path == box and not f.mailbox for f in infos):
            return ""
    return box if box and all(f.mailbox != box for f in infos) else ""


def chosen_paths(cfg: dict, infos: list[FolderInfo]) -> list[str]:
    """The folders a sync reads: the ones picked (the Inbox when none are), with their subfolders when asked.
    Deleted Items and Junk are never read."""
    picked = cfg["folders"] or [f.path for f in infos if f.inbox]
    paths = []
    for info in infos:
        if info.trash:
            continue
        under = any(info.path == path or (cfg["subfolders"] and info.path.startswith(path + "/")) for path in picked)
        if under:
            paths.append(info.path)
    return paths


def due(store: Store, now: datetime | None = None) -> bool:
    """Whether automatic sync is on and its interval has passed since the last sync."""
    cfg = config(store)
    if not automatic(store):
        return False
    last = store.get_state(LAST_SYNC_KEY)
    if not last:
        return True
    try:
        then = datetime.fromisoformat(last)
    except ValueError:
        return True
    now = now or datetime.now(timezone.utc)
    return _passed(then, now, timedelta(minutes=cfg["interval"]))


def _passed(then: datetime, now: datetime, wait: timedelta) -> bool:
    """Whether ``wait`` has passed since ``then``. A time still to come was stamped while the computer's clock was
    ahead: it counts as passed, or nothing would be read until the calendar catches up with it."""
    return not timedelta(0) <= now - then < wait


def _read_to(store: Store) -> dict[str, datetime]:
    """When each folder was last read to its end. An earlier version kept only the last sync: that is it for the folders
    with mail from it."""
    try:
        kept = json.loads(store.get_state(READ_TO_KEY) or "null")
        if kept is None:
            last = store.get_state(LAST_SYNC_KEY)
            kept = {row["folder"]: last for row in store.outlook_items().values()} if last else {}
        return {path: datetime.fromisoformat(stamp) for path, stamp in kept.items()}
    except (ValueError, AttributeError, TypeError):
        return {}


def _ask_again(store: Store) -> set[str]:
    try:
        return set(json.loads(store.get_state(ASK_AGAIN_KEY) or "[]"))
    except (ValueError, TypeError):
        return set()


@dataclass(frozen=True)
class _Reading:
    """A reading of much new mail (the first one, or after a long break), the newest first. It is kept until it is through,
    so one that was cut off goes on where it was: what was copied is known by its Outlook id, and the rest is new still.

    Each email counts as stored at the moment the reading began and, within that second, in the order Outlook received
    it (``came``), for that order decides which copy of an invoice is the first, and who began a conversation. What was
    filed before its earlier mail was here is filed again once it is (``put_in_order``).

    A folder or message Outlook wouldn't hand over is a gap in it (``gaps``): all the rest was read (``through``), but it
    isn't whole. It waits for each gap for ``GAP_WAIT``, and at least until one more sync; then CloseDesk goes on without
    it (``ended``) and says so. A gap stays until it was read, or isn't in the folders to copy any more: one that can't
    even be looked for just now is still there. When a gap comes in after all, however late, the reading's mail is put in
    order and checked again."""

    began: datetime  # to the second
    unsorted: bool = True  # mail came in since it was last put in order
    total: int = 0  # how many emails there are once it is through
    rest: bool = True  # some of them aren't here yet
    first: str = ""  # when the earliest reading with a gap still open began, when that isn't this one (a stamp)
    through: bool = False  # everything but the gaps was read
    # {a folder's path or a message's id: {"since": when it was first refused, "name", "folder", "error", "mail", and of a
    # message when it was "received", of a folder whether it was "never" read}}
    gaps: dict[str, dict] = field(default_factory=dict)
    back: bool = False  # what an earlier reading lacked is coming in: all mail since ``first`` is put in order again
    ended: str = ""  # when CloseDesk went on without the rest, or you disconnected (a stamp)

    @classmethod
    def of(cls, store: Store, conn=None) -> _Reading | None:
        try:
            kept = json.loads(store.get_state(READING_KEY, conn=conn) or "{}")
            return cls(datetime.fromisoformat(kept["began"]), bool(kept["unsorted"]), int(kept.get("total") or 0), bool(kept.get("rest", True)),
                       str(kept.get("first") or ""), bool(kept.get("through")), dict(kept.get("gaps") or {}), bool(kept.get("back")), str(kept.get("ended") or ""))
        except (ValueError, KeyError, TypeError):
            return None

    def keep(self, store: Store, conn=None) -> None:
        store.set_state(READING_KEY, json.dumps(asdict(self) | {"began": self.began.isoformat()}), conn=conn)

    @property
    def since(self) -> str:
        """Since when its mail counts as stored, and that of the earlier readings with a gap still open (a stamp)."""
        return self.first or self.began.isoformat()

    @property
    def sorts_from(self) -> str:
        """Since when mail is put in order with it (a stamp): the earlier readings' was, until a gap of theirs comes in."""
        return self.since if self.back else self.began.isoformat()

    @property
    def goes_to(self) -> str:
        """Up to when mail is compared without what it lacks (a stamp); "" while a folder that was never read is missing:
        a vendor's whole history may be in it, so that goes for new mail too."""
        return "" if any(gap.get("never") for gap in self.gaps.values()) else self.ended

    def brings(self, item: Seen, read_to: dict[str, datetime]) -> bool:
        """Whether a message that comes in is one an earlier reading lacked, or this one once it was through: from a gap,
        a folder that wasn't read before (Outlook hadn't listed it, or it was renamed), or older than the reading (moved)."""
        upto = self.began if self.through else datetime.fromisoformat(self.since)
        return item.received <= upto or item.folder not in read_to or item.folder in self.gaps or item.entry_id in self.gaps

    def lacks(self, report: dict, unlisted: list[str], paths: list[str], read: set[str], read_to: dict[str, datetime], hidden: Callable[[str], bool], now: datetime) -> dict[str, dict]:
        """Its gaps after a sync that got to its end. Once it was through, a folder that was read before and is busy
        this time is none, nor is a newer message that is refused. ``hidden``: whether a folder wasn't read because
        Outlook didn't show it this time."""
        def never(path: str) -> bool:
            return not any(one == path or one.startswith(f"{path}/") for one in read_to)

        found: dict[str, dict] = {}
        for row in report["failed"]:
            if "entry_id" not in row and (not self.through or row["folder"] in self.gaps or row["folder"] not in read_to):
                found[row["folder"]] = {"name": row["folder"], "folder": row["folder"], "error": row["error"], "mail": False, "never": never(row["folder"])}
        for path in unlisted:
            if not self.through or f"{path}/" in self.gaps or path not in read_to:
                found[f"{path}/"] = {"name": path, "folder": path, "error": f"Outlook wouldn't list the folders inside {path}.", "mail": False,
                                       "never": not any(one.startswith(f"{path}/") for one in read_to)}
        for row in report["missing"]:
            if not self.through or row["entry_id"] in self.gaps or datetime.fromisoformat(row["received"]) <= self.began:
                found[row["entry_id"]] = {"name": row["subject"], "folder": row["folder"], "error": row["error"], "mail": True, "received": row["received"]}
        for key, gap in self.gaps.items():
            if gap["folder"] not in read and (gap["mail"] and gap["folder"] in paths or hidden(gap["folder"])):
                found.setdefault(key, gap)  # its folder wasn't read this time: still not here, as far as anyone knows
        stamp = now.astimezone(timezone.utc).isoformat()
        folders = {gap["folder"]: gap["since"] for gap in self.gaps.values() if not gap["mail"]}

        def since(key: str, gap: dict) -> str:
            """Since when it is missing. A folder counts from when it, or one it is in, was first refused in any way."""
            above = [folders[path] for path in folders if not gap["mail"] and f"{gap['folder']}/".startswith(f"{path}/")]
            return min(above, default="") or self.gaps.get(key, gap).get("since") or stamp

        return {key: gap | {"since": since(key, gap)} for key, gap in found.items()}

    def without(self, gaps: dict[str, dict], now: datetime) -> _Reading:
        """It with these gaps: ended once each was waited for long enough, as of when the last of them was."""
        waits = any(not _passed(datetime.fromisoformat(gap["since"]), now, GAP_WAIT) for gap in gaps.values())
        last = max(datetime.fromisoformat(gap["since"]) for gap in gaps.values()) + GAP_WAIT
        return replace(self, gaps=gaps, rest=True, ended="" if waits else min(last, now).astimezone(timezone.utc).isoformat())

    def came(self, received: datetime) -> datetime:
        if received <= self.began:  # two years, in millionths of this second: about a minute each
            share = 1 - min((self.began - received) / timedelta(days=2 * 366), 1)
            return self.began + timedelta(microseconds=int(900_000 * share))
        since = (received - self.began) // timedelta(minutes=1)  # it came while the reading was cut off
        return self.began + timedelta(microseconds=min(900_001 + since, 999_999))


def unsorted_since(store: Store) -> str:
    """While a reading the newest first isn't through: since when its mail counts as stored (a stamp), else "". Until then
    its checks for payment fraud lack the earlier mail they compare with, so an email of it that isn't held may still
    be: ``fraud.not_checked_yet`` keeps its files shut, and the model is asked nothing (``fraud.model_waits``). So too
    when Outlook closed on the way, until the rest is in: a near copy of a vendor's address looks like any new vendor
    while that vendor's own mail isn't here. Once you disconnect nothing more is coming, and what Outlook won't hand
    over may never be: it goes by what is here then (``part_read``)."""
    if not store.get_state(READING_KEY):
        return ""
    reading = _Reading.of(store)
    return reading.sorts_from if reading is not None and (reading.unsorted or reading.rest and not reading.ended and _connected(store)) else ""


@dataclass(frozen=True)
class PartRead:
    """A reading that ended without the rest of the mail: what was stored from ``since`` to ``ended`` (stamps; "" for up to
    now) was compared only with the mail that was here. ``disconnected``: you ended it, rather than a folder or message Outlook
    wouldn't hand over."""

    since: str
    ended: str
    disconnected: bool

    def has(self, email) -> bool:
        return self.since <= (email.created_at or "") <= (self.ended or "9") and email.source != "chat" and "fraud_cleared" not in email.flags


def part_read(store: Store) -> PartRead | None:
    """The mail that was checked for payment fraud, but only against a part of your mail; None when there is none."""
    if not store.get_state(READING_KEY):
        return None
    reading, connected = _Reading.of(store), _connected(store)
    if reading is None or not reading.rest:
        return None
    if reading.unsorted or connected and not reading.ended:  # it goes on: only what an earlier one brought
        return PartRead(reading.first, reading.sorts_from, not connected) if reading.first and not reading.back else None
    return PartRead(reading.since, reading.goes_to, not connected)


def gaps(store: Store) -> list[dict]:
    """The folders and messages a reading still lacks because Outlook wouldn't hand them over, each its ``name``,
    ``folder``, why (``error``) and whether it is a message (``mail``), folders first."""
    reading = _Reading.of(store) if store.get_state(READING_KEY) and _connected(store) else None
    return sorted(reading.gaps.values(), key=lambda gap: gap["mail"]) if reading is not None else []


def gaps_said(store: Store) -> str:
    """What those mean for the checks for payment fraud, and what to do about them, in words; "" when there are none."""
    found = gaps(store)
    if not found:
        return ""
    folders, mails = [gap["name"] for gap in found if not gap["mail"]], sum(gap["mail"] for gap in found)
    names = ", ".join(folders[:3]) + (f" and {len(folders) - 3} more" if len(folders) > 3 else "")
    what = " and ".join(filter(None, [
        f"{'the folder' if len(folders) == 1 else 'the folders'} {names}" if folders else "",
        f"{mails} email{'' if mails == 1 else 's'}" if mails else "",
    ]))
    it = "it" if len(found) == 1 else "them"
    again = "CloseDesk tries again by itself." if config(store)["auto"] else "Then click Sync now."
    if folders:
        do = (f"Click {'that folder' if len(folders) == 1 else 'each of them'} in Outlook, and close any question that is open there. {again} "
              f"If you don't need {'that folder' if len(folders) == 1 else 'them'} in CloseDesk, change the folders to copy in Settings → Sync inbox → Advanced.")
    else:
        do = f"Open {it} in Outlook, so that Outlook has all of {it}. {again} If you don't need {it} in CloseDesk, move {it} to a folder that isn't copied."
    if not unsorted_since(store):
        return (f"Outlook wouldn't hand over {what}, so CloseDesk went on without {it}: your mail was checked for payment fraud, but not against "
                f"{it}. Check a vendor you don't know by phone before you pay. {do}")
    return (f"Outlook hasn't handed over {what} yet, so the checks for payment fraud aren't finished: files stay shut and the local model isn't "
            f"asked anything. {do} If it still doesn't work after an hour, CloseDesk goes on without {it} and says so.")


_REPLY = when_used(r"^(?:\s*[^\W\d_]{2,4}\s*(?:\[\d+\])?\s*[:\uff1a])+\s*")


def _newest_first(fresh: list[Seen]) -> list[Seen]:
    """New mail in the order it is copied: the newest ``AT_ONCE`` first, then the next, each lot the oldest first, and an
    email's conversation (the mail with its subject) together with it, so a reply is read after what it answers."""
    def about(item: Seen) -> str:
        return " ".join(_REPLY.sub("", item.subject).lower().split())

    together: dict[str, list[Seen]] = {}
    for item in fresh:
        together.setdefault(about(item), []).append(item)
    order: list[Seen] = []
    lot: list[Seen] = []
    placed: set[int] = set()
    for item in sorted(fresh, key=lambda item: item.received, reverse=True):
        if id(item) in placed:
            continue
        whole = together[about(item)] if item.subject.strip() else [item]
        whole = [one for one in whole if id(one) not in placed] if len(whole) <= AT_ONCE else [item]
        placed.update(map(id, whole))
        lot += whole
        if len(lot) >= AT_ONCE:
            order += sorted(lot, key=lambda one: one.received)
            lot = []
    return order + sorted(lot, key=lambda one: one.received)


def reading_of(store: Store) -> int:
    """How many emails there are to copy in the long reading under way, those copied already included; 0 for none."""
    reading = _Reading.of(store)
    return reading.total if reading is not None else 0


IN_ORDER = "Putting your mail in order"
IN_ORDER_SO_FAR = "Putting the mail copied so far in order"  # the reading was cut off: the rest comes with the next sync


def put_in_order(store: Store, settings: Settings, *, now: datetime | None = None, on_progress: Progress | None = None, whole: bool = False) -> None:
    """File what a reading the newest first brought as if it had come in its order (``sort_again.put_in_order``). Nothing is
    asked of Outlook. Called when the mail is in, when Outlook closed on the way, and, for a CloseDesk that was closed
    on the way, before the next sync: so before a model reads any of it. ``whole``: all of it is in, and its checks for
    payment fraud are done with it."""
    from controller_inbox import sort_again

    reading = _Reading.of(store)
    if reading is None:
        return
    if not reading.unsorted:
        if whole and reading.rest:  # what was left to copy isn't in Outlook any more
            replace(reading, rest=False).keep(store)
        return
    said = (lambda done, of: on_progress("outlook", done, of, IN_ORDER if whole else IN_ORDER_SO_FAR)) if on_progress else None
    sort_again.put_in_order(store, settings, reading.sorts_from, now=now or datetime.now(timezone.utc), on_progress=said)
    reading = _Reading.of(store) or reading  # you may have disconnected meanwhile
    replace(reading, unsorted=False, rest=reading.rest and not whole).keep(store)


# What Outlook is being asked just now, an object for each request; None between them. A request can hang for as long as
# a window waits for an answer in Outlook: ``outlook_pace.Pace.stuck`` notices.
_asking: object | None = None


def asking() -> object | None:
    return _asking


@contextmanager
def _asked() -> Iterator[None]:
    global _asking
    _asking = object()
    try:
        yield
    finally:
        _asking = None


@contextmanager
def listening(connection) -> Iterator:
    """An Outlook session (``outlook_desktop.connect``) whose every request can be seen to hang (``asking``), the first,
    for Outlook itself, among them."""
    with _asked():
        session = connection.__enter__()
    try:
        yield _Listened(session)
    except BaseException as exc:
        if not connection.__exit__(type(exc), exc, exc.__traceback__):
            raise
    else:
        connection.__exit__(None, None, None)


class _Listened:
    def __init__(self, session) -> None:
        self._session = session

    def __getattr__(self, name: str):
        found = getattr(self._session, name)
        if not callable(found):
            return found

        def ask(*args, **kwargs):
            with _asked():
                return found(*args, **kwargs)

        return ask


STUCK = (
    "Outlook hasn't answered for a few minutes. Look for a window or a question open in Outlook and close it. "
    "The sync goes on by itself once Outlook answers; if it doesn't, close Outlook and open it again."
)


def note_stuck(store: Store, now: datetime | None = None) -> None:
    """Outlook hasn't answered a sync under way for minutes: said, while the sync goes on waiting. It is taken back when
    the sync gets to its end."""
    if _connected(store):
        note_failure(store, STUCK, now, kind="busy")


def _clock_is_behind(tracked: dict[str, dict], now: datetime) -> bool:
    """Whether this computer's clock is days behind: several messages it copied before were received later than it says
    it is. (One could have a wrong time of its own.)"""
    ahead = (now + timedelta(days=1)).astimezone(timezone.utc).isoformat()
    return sum((row["received_at"] or "") > ahead for row in tracked.values()) >= 3


class NotConnected(RuntimeError):
    """The user hasn't agreed (Settings → Sync inbox) that CloseDesk reads Outlook."""


def sync(store: Store, settings: Settings, session, *, now: datetime | None = None, on_progress: Progress | None = None) -> dict:
    """One sync. Returns what changed: ``new``, ``updated``, ``moved``, ``removed``, ``already``, ``failed``, and
    ``meetings`` when the calendar was read. Raises ``NotConnected`` unless the user agreed to it."""
    now = now or datetime.now(timezone.utc)
    cfg = config(store)
    if not cfg["consent"]:
        raise NotConnected("Connect Outlook in Settings → Sync inbox first: CloseDesk reads Outlook only once you agree.")
    if _clock_is_behind(store.outlook_items(), now):
        # It would copy years of mail, taking all of it for the last days'.
        today = now.astimezone(settings.tz)
        raise OutlookError(
            f"This computer's clock says it is {today:%B} {today.day}, {today.year}, but you have newer mail. Set the computer's date "
            "and time; Outlook is synced after that."
        )
    if on_progress:
        on_progress("outlook", 0, 0, "Reading Outlook's folders")
    infos = remember_folders(store, session)
    offline = session.offline() if hasattr(session, "offline") else ""
    bins = [f.path for f in infos if f.trash]
    # A folder deleted in Outlook is moved into Deleted Items with its mail: everything under a bin is in the bin.
    trash = {f.path for f in infos if f.trash or any(f.path.startswith(b + "/") for b in bins)}
    paths = chosen_paths(cfg, infos)
    known = {f.path for f in infos}
    since = now - timedelta(days=cfg["days"])
    report: dict = {"new": 0, "updated": 0, "moved": 0, "removed": 0, "already": 0, "failed": [], "missing": [], "folders": paths, "new_ids": []}
    if not _connected(store):  # Disconnected while the folders were listed: their names go again
        store.set_state(FOLDER_LIST_KEY, "")
        store.set_state(ACCOUNT_KEY, "")
        return report
    away = {row["path"]: row["mailbox"] for row in folder_list(store) if row.get("away")}
    for path in cfg["folders"]:
        if path not in known:
            # Said, rather than syncing nothing in silence.
            report["failed"].append({"folder": path, "error": _why_not_there(path, away.get(path, ""), getattr(session, "left_out", False))})

    seen: list[Seen] = []
    read: set[str] = set()
    read_to = _read_to(store)
    # Closed for a while (a holiday, a night), a folder is read from as far back as the last sync looked: what came
    # meanwhile, however long ago, and what was in it then and was deleted, moved or read since.
    back_to = {path: min(since, at - timedelta(days=cfg["days"])) for path, at in read_to.items()}
    # A folder a reading hasn't read yet (Outlook closed on the way, or it wouldn't open) is read as far back as it was to be
    # when that began, days later too; one with a message that wasn't handed over, as far back as that message: older than
    # what is read one day, it would be taken for one that came.
    started = _Reading.of(store)
    begun = min(since, max(filter(None, (_when(started.since), _when(cfg["consented_at"])))) - timedelta(days=cfg["days"])) if started is not None else since
    for gap in gaps(store):
        if then := _when(gap.get("received")):
            back_to[gap["folder"]] = min(back_to.get(gap["folder"], begun), then)

    def looks_back(path: str) -> datetime:
        """How far back a folder is read. One made or renamed since, inside one that was read: as far as that one."""
        latest = since if path in read_to else begun
        while path and path not in back_to:
            path = path.rpartition("/")[0]
        return min(back_to.get(path, latest), latest)

    for path in paths:
        if not _connected(store):
            return report  # Disconnected while the folders were read: no more is read from Outlook
        try:
            seen.extend(session.scan(path, looks_back(path)))
            read.add(path)
        except OutlookError as exc:
            if gone(exc):
                return _outlook_gone(store, report, now)
            report["failed"].append({"folder": path, "error": str(exc)[:300], "kind": kind_of(exc)})
        except Exception as exc:  # one folder Outlook trips on must not stop the others
            if gone(exc):
                return _outlook_gone(store, report, now)
            log.warning("Couldn't read the Outlook folder %s", path, exc_info=True)
            report["failed"].append({"folder": path, "error": f"The folder {path} couldn't be read just now ({str(exc)[:200]}).", "kind": kind_of(exc)})
    if not paths and not report["failed"]:
        # Nothing to read in what Outlook listed: the main mailbox didn't open, and no folder of another is picked.
        report["failed"].append({"folder": "Inbox", "kind": "other", "error": "Outlook didn't show your Inbox just now. Look at Outlook: "
                                 "if it asks for a password or a question is open there, answer it. CloseDesk tries again by itself."})
    if not read and report["failed"]:
        # Not one of the folders could be read: said as a sync that didn't work, not as one that found nothing new.
        report["note"], report["kind"] = report["failed"][0]["error"], report["failed"][0].get("kind", "other")

    # Moved from one folder to another while they were read, a message was seen in both: where it is now counts.
    seen = list({item.entry_id: item for item in seen}.values())
    tracked = store.outlook_items()
    by_message: dict[str, list[dict]] = {}
    for row in tracked.values():
        if row["message_id"]:
            by_message.setdefault(row["message_id"], []).append(row)
    current = {item.entry_id for item in seen}
    fresh: list[Seen] = []
    for item in seen:
        row = tracked.get(item.entry_id)
        if row is None and item.message_id:
            # Moved where Outlook gives it a new id (another mailbox or data file): the same message, so the copy
            # is kept and follows it, unless the old id is still in Outlook too (a copy of the message).
            # Received at the same time: a move keeps that, while another message reusing the Message-ID (a scanner
            # gives every scan the same one) doesn't.
            old = next((one for one in by_message.get(item.message_id, []) if one["entry_id"] not in current and _same_time(one["received_at"], item.received)), None)
            if old is not None:
                by_message[item.message_id].remove(old)
                row = {**old, "entry_id": item.entry_id, "store_id": item.store_id}
                store.save_outlook_item(row, replaces=old["entry_id"])
                tracked.pop(old["entry_id"], None)
                tracked[item.entry_id] = row
        if row is None:
            fresh.append(item)
            continue
        if (row["folder"], bool(row["unread"]), bool(row["flagged"])) != (item.folder, item.unread, item.flagged):
            if row["folder"] != item.folder:
                report["moved"] += 1
            else:
                report["updated"] += 1
            if row["owned"] and bool(row["unread"]) != item.unread:
                store.set_read(row["email_id"], not item.unread)
            store.save_outlook_item({**row, "folder": item.folder, "unread": item.unread, "flagged": item.flagged})

    reading, much = _Reading.of(store), len(fresh) > AT_ONCE
    # The first reading of a small mailbox too, and of a folder without mail: some of the rest may not be handed over.
    if reading is None and (much or read and first_reading(store)):
        reading = _Reading(now.astimezone(timezone.utc).replace(microsecond=0))
    # Through but for its gaps, it goes on when one of them comes in. Much other mail is a reading of its own; the mail of
    # the earlier one is checked again only when it brings a gap of that one.
    late = reading is not None and any(reading.brings(item, read_to) for item in fresh)
    lacked = reading is None or not reading.through or late
    if not lacked and much:
        reading = replace(reading, first=reading.since, began=now.astimezone(timezone.utc).replace(microsecond=0))
    comes = reading if fresh and (lacked or much) else None
    if comes is not None:
        # Before the first is copied: CloseDesk may be closed at any moment.
        reading = comes = replace(comes, unsorted=True, rest=True, through=False, back=comes.back or late, ended="", total=len(store.outlook_items()) + len(fresh))
        reading.keep(store)
        fresh = _newest_first(fresh)
    else:
        fresh.sort(key=lambda item: item.received)
    # The mailboxes open in Outlook now. One added to it again has a new id.
    open_mailboxes = {f.store_id for f in infos} | {item.store_id for item in seen}
    for index, item in enumerate(fresh, start=1):
        if not _connected(store):
            return report  # Disconnected while this sync ran: nothing more is read from Outlook, and nothing stamped
        if on_progress:
            on_progress("outlook", index, len(fresh), f"Copying from {item.folder}")
        # What was sent after a reading was through, but for its gaps, comes in now.
        came = comes.came(item.received) if comes is not None and not (comes.gaps and item.received > comes.began) else None
        try:
            email_id, owned, added = _copy_in(store, settings, session, item, now=now, report=report, came=came)
        except NotInOutlook:
            continue  # deleted since its folder was read
        except Exception as exc:
            if computer_trouble(exc):
                raise  # the disk is full or the database is in use: the next message would fail too, and all are copied next time
            if gone(exc):
                return _outlook_gone(store, report, now)
            if isinstance(exc, OutlookError) and (full := disk_full(settings.data_dir)):
                raise full from None
            log.warning("Couldn't copy an Outlook message from %s", item.folder, exc_info=True)
            why = str(exc)[:300] if isinstance(exc, OutlookError) else f"It couldn't be read ({str(exc)[:200]})."
            subject = redact_financial_secrets(tidy(item.subject))[:150] or "(no subject)"
            row = {"entry_id": item.entry_id, "folder": item.folder, "subject": subject, "received": item.received.astimezone(timezone.utc).isoformat(), "error": why}
            report["missing"].append(row)
            report["failed"].append({"folder": item.folder, "entry_id": item.entry_id, "error": f"{missing_name(row, settings)}: {why}"})
            continue
        # A message with no Message-ID, in a mailbox removed from Outlook and added again: the same email, by what it says,
        # so it is followed there, and no longer where it was. (One in an archive that is closed has another folder.)
        old = next((row for row in tracked.values() if row["email_id"] == email_id and row["store_id"] not in open_mailboxes
                    and row["folder"] == item.folder and _same_time(row["received_at"], item.received)), None) if added == "already" and not item.message_id else None
        if old is not None:
            tracked.pop(old["entry_id"])
        store.save_outlook_item(
            {
                "entry_id": item.entry_id,
                "store_id": item.store_id,
                "email_id": email_id,
                "folder": item.folder,
                "message_id": item.message_id,
                "unread": item.unread,
                "flagged": item.flagged,
                "received_at": item.received.astimezone(timezone.utc).isoformat(),
                "owned": owned,
            },
            replaces=old["entry_id"] if old is not None else None,
        )
        report[added] += 1
        store.restore_dealt(email_id)  # deleted earlier and put back: left as it was
        if added == "new":
            report["new_ids"].append(email_id)

    lacks: dict[str, dict] = {}
    if reading is not None:
        picked = cfg["folders"] or [f.path for f in infos if f.inbox]
        inside = [path for path in dict.fromkeys(getattr(session, "unlisted", ()))
                  if cfg["subfolders"] and not any(path == b or path.startswith(b + "/") for b in bins) and any(path == one or path.startswith(one + "/") for one in picked)]
        shut = {row["folder"] for row in report["failed"] if "entry_id" not in row} | set(inside)
        mailboxes = {f.path.partition("/")[0] for f in infos}

        def within(path: str, tops: Iterable[str]) -> bool:
            return any(path == one or path.startswith(one + "/") for one in tops)

        def hidden(path: str) -> bool:
            """Not shown this time, though still one to copy: a folder above it is shut, or its mailbox isn't open."""
            if picked and not (path in picked or cfg["subfolders"] and within(path, picked)):
                return False
            return within(path, shut) or getattr(session, "left_out", False) and path.partition("/")[0] not in mailboxes

        lacks = reading.lacks(report, inside, paths, read, read_to, hidden, now)
        if lacks and _Reading.of(store) is None and _connected(store):  # nothing has come yet
            replace(reading, unsorted=False).keep(store)
        put_in_order(store, settings, now=now, on_progress=on_progress, whole=bool(read) and not lacks)  # else some is still to come

    # Outlook says "not found" for a message of a mailbox that isn't open (a shared mailbox gone from the profile, an
    # archive closed or offline) as it does for a deleted one, so nothing is asked about such mail: it stays as it is.
    ask_again = _ask_again(store) & (tracked.keys() - current)
    for row in list(tracked.values()):
        if row["entry_id"] in current or row["store_id"] not in open_mailboxes:
            continue
        if row["folder"] in known and row["folder"] not in read:
            # Its folder couldn't be read this time, or isn't synced (no longer picked, or the message was moved
            # out of the synced folders before): left as it is. A folder that is gone from Outlook (deleted, so now
            # inside Deleted Items, or renamed) is looked into below.
            continue
        if row["entry_id"] not in ask_again and _before(row["received_at"], looks_back(row["folder"])):
            continue  # older than the last sync looked back: no longer followed
        if not _connected(store):
            return report
        try:
            where = session.locate(row["entry_id"], row["store_id"])
        except NotInOutlook:
            where = None
        except Exception as exc:
            if gone(exc):
                return _outlook_gone(store, report, now)
            ask_again.add(row["entry_id"])  # Outlook couldn't say: ask again next sync, however old it is by then
            continue
        ask_again.discard(row["entry_id"])
        if where is None and not row["message_id"]:
            continue  # nothing to find it by where it may have been moved to: not known to be deleted, so the copy stays
        if where is None:
            # Gone under this id. A message moved to another folder can get a new id (Exchange, or another mailbox or
            # data file, such as an archive): found by its Message-ID, it was moved, not deleted.
            if not _connected(store):
                return report
            try:
                moved = _moved_copy(session.find_message(row["message_id"]), row, trash)
            except Exception as exc:
                if gone(exc):
                    return _outlook_gone(store, report, now)
                ask_again.add(row["entry_id"])
                continue
            if moved is not None:
                store.save_outlook_item(
                    {**row, "entry_id": moved.entry_id, "store_id": moved.store_id, "folder": moved.folder},
                    replaces=row["entry_id"],
                )
                report["moved"] += 1
                continue
        elif where not in trash:
            if where != row["folder"]:
                report["moved"] += 1
                store.save_outlook_item({**row, "folder": where})
            continue
        if _remove(store, settings, row):
            report["removed"] += 1

    # Disconnected (or the calendar turned off) while this sync ran: nothing more is read, and nothing is stamped.
    cfg = config(store)
    if not cfg["consent"]:
        return report
    if cfg["calendar"]:
        try:
            # The coming days with every sync, so a change in Outlook shows with the mail; all of it once an hour.
            report["meetings"] = sync_calendar(store, session, now=now, near=not calendar_due(store, now), failed=report["failed"])
        except OutlookError as exc:
            if gone(exc):
                return _outlook_gone(store, report, now)
            _calendar_not_read(store, report, str(exc), now)
        except Exception as exc:  # the calendar never undoes a mail sync that worked
            if gone(exc):
                return _outlook_gone(store, report, now)
            log.warning("Couldn't read Outlook's calendar", exc_info=True)
            _calendar_not_read(store, report, trouble("Outlook's calendar couldn't be read just now", exc), now)
    stamp = now.astimezone(timezone.utc).isoformat()
    with store.transaction() as conn:
        if not _connected(store, conn):
            return report  # disconnected while the calendar was read
        reading = _Reading.of(store, conn)
        if reading is not None and lacks:
            through = reading.through or bool(read)
            replace(reading.without(lacks, now), through=through, back=reading.back and not through).keep(store, conn)
        if report.get("note"):
            # Shown on Settings → Sync inbox until a sync works; the last one that worked stays as it was.
            note_failure(store, report["note"], now, kind=report["kind"], conn=conn)
            return report
        # Those of a folder that wasn't read this time are still missing, as far as anyone knows.
        still = [row for row in missing(store) if row["folder"] in paths and row["folder"] not in read]
        store.set_state(MISSING_KEY, json.dumps([*report["missing"], *still]), conn=conn)
        store.set_state(LAST_SYNC_KEY, stamp, conn=conn)
        # One that couldn't be read this time goes on from where it was; one no longer picked starts afresh if it is again.
        reached = {path: at.isoformat() for path, at in read_to.items() if path in paths or path in cfg["folders"]}
        # Nor is one read to its end while Outlook is offline: what was sent meanwhile comes in later, with its old time.
        reached |= {path: reached.get(path, stamp) if offline else stamp for path in read}
        store.set_state(READ_TO_KEY, json.dumps(reached), conn=conn)
        store.set_state(ASK_AGAIN_KEY, json.dumps(sorted(ask_again)) if ask_again else "", conn=conn)
        if not lacks:
            store.set_state(READING_KEY, "", conn=conn)
        if offline:
            report["offline"] = offline
            note_failure(store, offline, now, kind="offline", conn=conn)
        else:
            store.set_state(LAST_ERROR_KEY, "", conn=conn)
        # What couldn't be read is kept as a count and the first reason, for the card's "Last sync" line.
        failed = {"failed": len(report["failed"]), "problem": report["failed"][0]["error"] if report["failed"] else ""}
        store.set_state(
            LAST_RESULT_KEY,
            json.dumps({key: report[key] for key in ("new", "updated", "moved", "removed", "already")} | failed | {"at": stamp}),
            conn=conn,
        )
    return report


def _outlook_gone(store: Store, report: dict, now: datetime) -> dict:
    """Outlook closed or crashed while it was being read: the sync didn't work, said once. What was copied stays; nothing
    is stamped as read, so the next sync brings the rest, and no email is listed as one that couldn't be read."""
    log.warning("Outlook closed or stopped answering during a sync")
    report["note"], report["kind"], report["failed"], report["missing"] = GONE, "gone", [], []
    with store.transaction() as conn:
        if _connected(store, conn):
            note_failure(store, GONE, now, kind="gone", conn=conn)
    return report


def missing_name(row: dict, settings: Settings) -> str:
    """A message that couldn't be copied, as the user can find it in Outlook."""
    return f"\"{row['subject']}\" ({row['folder']}, received {format_when(row['received'], settings.tz)})"


def _why_not_there(path: str, mailbox: str, offline: bool) -> str:
    """Why a picked folder isn't among Outlook's folders: its mailbox isn't open, or it was renamed or deleted."""
    if not mailbox:
        return f"The folder {path} isn't in Outlook any more. Pick it again in Settings → Sync inbox → Advanced."
    if offline:
        return f"The mailbox {mailbox} couldn't be opened in Outlook just now, so {path} wasn't read. It is read next time; its mail here stays."
    return (
        f"The mailbox {mailbox} isn't open in Outlook, so {path} wasn't read; its mail here stays. Open the mailbox in Outlook "
        "again, or untick the folder in Settings → Sync inbox → Advanced."
    )


def calendar_due(store: Store, now: datetime) -> bool:
    """The whole calendar is read at most once an hour: reading it takes Outlook's attention while Outlook is in use.
    (The coming days, a few dozen meetings, are read with every sync.)"""
    last = store.get_state(CALENDAR_LAST_KEY)
    if store.get_state(CALENDAR_AGAIN_KEY):
        return True
    if set(shared_calendars(store)) - set(shared_read(store)):
        return True  # a shared calendar just picked isn't left for an hour
    try:
        return not last or _passed(datetime.fromisoformat(last), now, CALENDAR_EVERY)
    except ValueError:
        return True


def sync_calendar(store: Store, session, *, now: datetime | None = None, near: bool = False, failed: list | None = None) -> int:
    """Read Outlook's calendar for the window around now and keep it: a meeting moved or deleted in Outlook
    follows. Returns how many meetings are kept: none when the user disconnected or turned the calendar off while it
    was read (checked in the same transaction the meetings are written in, so Disconnect's clearing comes after).
    ``near``: only the coming two weeks are read; the others stay as they were, and so does what is said of when the
    whole was read. When one of those days' meetings is gone, it may have moved further on: the whole is read then. The
    shared calendars the user picked are read after their own; one that couldn't be is added to ``failed``, and keeps
    what was read of it."""
    from controller_inbox import calendar_events

    now = now or datetime.now(timezone.utc)
    if near:
        start, end = now - timedelta(days=1), now + CALENDAR_NEAR
        # Read a day further than what is replaced: an all-day meeting is kept by its date, which may begin after ``end``.
        found = session.calendar(start - timedelta(days=1), end + timedelta(days=1))
        meetings, declined, partly = _calendar_meetings(found)
        unread = _unread_meetings(found)
        window = {"start": _stamp(start), "end": _stamp(end)}
        if not partly and not store.meetings_kept("outlook", **window, spare=unread) <= {meeting.id for meeting in meetings}:
            return sync_calendar(store, session, now=now, failed=failed)
        with store.transaction() as conn:
            if not calendar_on(store, conn):
                return 0
            kept = store.replace_meetings("outlook", meetings, **(window | ({"end": ""} if partly else {})), declined=declined, spare=unread, conn=conn)
            store.set_state(CALENDAR_NEAR_KEY, now.astimezone(timezone.utc).isoformat(), conn=conn)
            store.set_state(CALENDAR_ERROR_KEY, "", conn=conn)
        return kept

    start, end = now - calendar_events.WINDOW_BACK, now + calendar_events.WINDOW_AHEAD
    found = session.calendar(start, end)
    meetings, declined, _partly = _calendar_meetings(found)
    upto = _removed_upto(found, meetings, end)
    whole = upto == end.isoformat() and not getattr(found, "unreadable", 0)
    was = calendar_read(store)
    # The days before this window stay as they were read, when that read reached this one's.
    reached = CalendarRead(was.start if was and was.start <= start <= was.end else start,
                           datetime.fromisoformat(upto) if upto and not whole else end if whole or getattr(found, "unreadable", 0) else now, now, whole)
    # From the window's start to the second: only meetings ending after it are read, so one that ended before it
    # on its first day is kept, as the days before are.
    since = _stamp(start)
    with store.transaction() as conn:
        if not calendar_on(store, conn):
            return 0
        kept = store.replace_meetings("outlook", meetings, start=since, end=upto, declined=declined, spare=_unread_meetings(found), conn=conn)
        store.set_state(CALENDAR_LAST_KEY, now.astimezone(timezone.utc).isoformat(), conn=conn)
        store.set_state(CALENDAR_ERROR_KEY, "", conn=conn)
        said = {key: getattr(reached, key).astimezone(timezone.utc).isoformat() for key in ("start", "end", "at")}
        store.set_state(CALENDAR_READ_KEY, json.dumps(said | {"whole": whole}), conn=conn)
        if whole:
            store.set_state(CALENDAR_AGAIN_KEY, "", conn=conn)
    for name in shared_calendars(store):
        if name not in shared_calendars(store):
            continue  # disconnected, or turned off, while the others were read: not read any more
        try:
            found = session.calendar(start, end, mailbox=_named_now(store, name))
        except Exception as exc:  # that mailbox is offline, or shared no more: the others are still read
            if gone(exc):
                raise
            log.warning("Couldn't read a shared calendar", exc_info=True)
            why = (str(exc) if isinstance(exc, OutlookError) else trouble(f"The calendar of {name} couldn't be read just now", exc))[:300]
            if failed is not None:
                failed.append({"folder": f"Calendar of {name}", "error": why})
            with store.transaction() as conn:
                if name in shared_calendars(store, conn):
                    _note_shared(store, name, conn, error=why)
            continue
        theirs, _declined, _partly = _calendar_meetings(found, name)
        with store.transaction() as conn:
            if name not in shared_calendars(store, conn):
                continue  # turned off while it was read
            kept += store.replace_meetings("outlook", theirs, start=since, end=_removed_upto(found, theirs, end), calendar=name, spare=_unread_meetings(found), conn=conn)
            _note_shared(store, name, conn, at=now.astimezone(timezone.utc).isoformat())
    return kept


def _stamp(when: datetime) -> str:
    return when.astimezone(timezone.utc).isoformat(timespec="seconds")


def _calendar_meetings(found, calendar: str = "") -> tuple[list, list[str], bool]:
    """What ``session.calendar`` read, as meetings to keep; the ids of the declined ones; whether it wasn't all read."""
    from controller_inbox import calendar_events

    meetings = [
        calendar_events.Meeting(**{**item, "uid": calendar_events.series_uid(item["uid"]), "occurrence": calendar_events.outlook_occurrence(item["uid"])},
                                source="outlook", calendar=calendar)
        for item in found
    ]
    declined = [calendar_events.series_uid(uid) for uid in getattr(found, "declined", ())]
    return meetings, declined, bool(_some_unknown(found) or getattr(found, "cut_short", False))


def _unread_meetings(found) -> list[str]:
    """The ids of the meetings Outlook wouldn't hand over, but named: they stay as they were."""
    from controller_inbox import calendar_events

    return [calendar_events.series_uid(uid) for uid in getattr(found, "unread", ())]


def _some_unknown(found) -> bool:
    """Whether Outlook wouldn't even say which meeting one was that it wouldn't hand over: any not read may be it."""
    return getattr(found, "unreadable", 0) > len(getattr(found, "unread", ()))


def _removed_upto(found, meetings: list, end: datetime) -> str:
    """Up to when a kept meeting that wasn't read is taken for deleted. What wasn't read is kept as it was: all of them
    when Outlook wouldn't say which one it didn't hand over (one it named is spared by ``_unread_meetings``), and those past where a read of a very busy calendar stopped at
    Outlook's limit (``cut_short``; the meetings it read and left out, ended before the window, count to its limit)."""
    if _some_unknown(found):
        return ""  # none removed
    if not getattr(found, "cut_short", False):
        return end.isoformat()
    # Removed up to two days before the last one read: another at that time may not have been reached, and Outlook
    # lists an all-day meeting at local midnight, up to a day away from its date in UTC.
    last = max((m.start for m in meetings), default="")  # none read in the window: none removed
    return f"{date.fromisoformat(last[:10]) - timedelta(days=2)}T23:59:59+00:00" if last else ""


def _same_time(stamp: str, when: datetime) -> bool:
    """A message keeps its received time when moved (``mail_identity.SAME_MESSAGE_SLACK``)."""
    try:
        then = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return False
    return same_time(then, when)


def _moved_copy(found: list[Seen], row: dict, trash: set[str]) -> Seen | None:
    """The message ``row`` follows, found by its Message-ID in a folder that isn't Deleted Items or Junk, and
    received when it was: it was moved and given a new id. None when it was deleted."""
    if not row.get("message_id"):
        return None
    for item in found:
        if item.message_id == row["message_id"] and item.folder not in trash and _same_time(row["received_at"], item.received):
            return item
    return None


def changed(report: dict) -> bool:
    return any(report.get(key) for key in ("new", "updated", "moved", "removed"))


def describe(report: dict) -> str:
    """"3 new, 1 removed in Outlook" — what a sync did, for a message on screen. ``report`` is a sync's own (its
    ``failed`` a list) or the one kept for Settings (``failed`` a count, ``problem`` the first reason)."""
    parts = [
        f"{report['new']} new" if report.get("new") else "",
        f"{report['removed']} deleted in Outlook" if report.get("removed") else "",
        f"{report['moved']} moved" if report.get("moved") else "",
        f"{report['updated']} updated" if report.get("updated") else "",
    ]
    said = ", ".join(part for part in parts if part) or "nothing new"
    failed = report.get("failed") or 0
    count = failed if isinstance(failed, int) else len(failed)
    if count:
        first = str(report.get("problem") or "")
        if not first and isinstance(failed, list) and isinstance(failed[0], dict):
            first = str(failed[0].get("error") or "")
        said += f"; {count} couldn't be read" + (f": {first.rstrip('.')}" if first else "")
    return said


def _copy_in(store: Store, settings: Settings, session, item: Seen, *, now: datetime, report: dict, came: datetime | None = None) -> tuple[str, bool, str]:
    """Save a copy of the message, read it, and file it. Returns its email id, whether CloseDesk filed it from
    Outlook (``owned``: a deletion in Outlook removes it) and whether it is "new" here, "updated" (another copy of a
    message, with a file that wasn't here) or "already" here."""
    from controller_inbox.folder_mail import _new_files, parse_msg, remove_sample, restore_sample, unique_attachments, without_quoted, write_extracted
    from controller_inbox.pipeline import process_message

    key = hashlib.sha256(f"{item.store_id}:{item.entry_id}".encode()).hexdigest()[:24]
    staging = settings.data_dir / "outlook-copying" / f"{key}.msg"
    session.save_copy(item.entry_id, item.store_id, staging)
    try:
        raw = parse_msg(staging)
        raw.source = "outlook"
        raw.is_read = not item.unread
        raw.outlook_importance = item.importance
        if "subject" in raw.from_file:
            # No subject of its own: the staging copy's name stands in for one, and that name is no subject (nor
            # the same for two copies), so it is left empty, as the drop folder leaves such a subject out of its ids.
            raw.subject = ""
        if "sent" in raw.from_file:
            # No sent time of its own: the time Outlook shows for it, not the time of this copy.
            raw.received_at = item.received
            raw.from_file = tuple(part for part in raw.from_file if part != "sent")
        if not raw.internet_message_id:
            # No Message-ID: named by what it says, so a copy of it in another synced folder (or the same message
            # under a new Outlook id) is the same email, and two different messages are two.
            # The drop folder names a copy of it saved there the same way (mail_identity.content_id).
            raw.id = content_id(raw)
        # Found as the drop folder finds it: under its id, the id a reused Message-ID gives it, or read from
        # Microsoft 365 under Microsoft's id.
        existing = find_existing(store, raw)
        raw.attachments = without_quoted(store, existing.id if existing is not None else raw.id, raw.attachments)
        if existing is not None:
            # Already here: dropped in by hand, read from Microsoft 365, or the same message in two synced folders.
            # A previous sync can have stored the email but failed to file the original or record its path.
            # Finish just that step on retry so the tasks and corrections on it stay.
            if existing.source == "outlook" and not existing.source_path:
                _file_copy(store, settings, staging, existing.id, retry=True)
            # A scanner can give every scan the same Message-ID: one sent a minute later brings its own file.
            raw.attachments = _new_files(settings, raw, existing)
            if raw.attachments:
                raw.id, raw.source = existing.id, existing.source
                write_extracted(settings, raw)
                process_message(raw, store, settings, now=now)
            return existing.id, existing.source == "outlook", "updated" if raw.attachments else "already"
        cleared = 0
        if not store.real_mail_count():
            cleared = remove_sample(store, settings)
            report["sample_cleared"] = cleared
        try:
            # Two files with one name ("Invoice.pdf" twice) are kept apart, as the drop folder keeps them.
            raw.attachments = unique_attachments(raw.attachments)
            write_extracted(settings, raw)
            record = process_message(raw, store, settings, now=now, came=came)
        except Exception:
            if cleared:
                restore_sample(store, settings, report, now)  # a message that couldn't be read never empties the board
            raise
        _file_copy(store, settings, staging, record.id)
        return record.id, True, "new"
    finally:
        staging.unlink(missing_ok=True)


def _file_copy(store: Store, settings: Settings, staging: Path, email_id: str, *, retry: bool = False) -> None:
    dest = copy_path(settings, email_id)
    # The archive may already be complete if only saving its path failed. Keep that original.
    # Move through the destination volume so even a cross-drive copy can't leave a partial .msg there.
    if not (retry and dest.is_file()):
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dest.parent) as folder:
            pending = Path(folder) / "copy.part"
            shutil.move(str(staging), pending)
            pending.replace(dest)
    store.set_source_path(email_id, str(dest))


def copy_path(settings: Settings, email_id: str) -> Path:
    """Where the .msg copy of a synced message is kept (under the processed folder, so Open in Outlook opens it)."""
    return settings.inbox_processed / "outlook" / f"{email_id}.msg"


def _remove(store: Store, settings: Settings, row: dict) -> bool:
    """Stop following a message deleted in Outlook, and remove CloseDesk's copy. Returns whether the copy went: one
    the user dropped in by hand stays, and so does one still in another synced folder."""
    from controller_inbox.folder_mail import kept_folder

    # Forgotten and removed together: a removal that fails leaves the message followed, so the next sync tries again.
    with store.transaction() as conn:
        store.forget_outlook_item(row["entry_id"], conn=conn)
        if not row["owned"]:
            return False  # dropped in by hand: the user's own copy stays
        if store.outlook_follows(row["email_id"], conn=conn):
            return False  # the same message is still in another synced folder
        store.remember_dealt(row["email_id"], conn=conn)
        store.delete_emails([row["email_id"]], conn=conn)
    copy_path(settings, row["email_id"]).unlink(missing_ok=True)
    shutil.rmtree(kept_folder(settings, row["email_id"]), ignore_errors=True)
    from controller_inbox.fraud import held_email_gone

    held_email_gone(store, settings, row["email_id"])
    return True


def _when(stamp: str | None) -> datetime | None:
    try:
        when = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _before(stamp: str, since: datetime) -> bool:
    when = _when(stamp)
    return when is not None and when < since


def _int(value: str | None, default: int) -> int:
    try:
        return int(value or default)
    except ValueError:
        return default
