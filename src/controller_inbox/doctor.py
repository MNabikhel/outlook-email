"""``controller_inbox doctor`` (and ``CloseDesk --check``): what is and isn't in order on this computer, in plain
words, with what to do about each thing that isn't. The launchers put the set-up right on their own (Python, the
packages); this looks at the rest: the settings, the folders, the database, the port, and what is optional.
"""

from __future__ import annotations

import errno
import os
import platform
import shutil
import socket
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

from controller_inbox import app_log, shared_folder, trouble, version

OK, NOTE, PROBLEM = "ok", "note", "problem"
# The newest Python CloseDesk's tests run on. A newer one is tried all the same.
TESTED_UP_TO = (3, 14)


@dataclass
class Check:
    state: str
    text: str
    todo: str = ""
    copy: Path | None = None  # a damaged database: the copy that can be put back (backups.py)
    gone: bool = False  # it isn't damaged but empty or not there
    start_over: bool = False  # it can't be opened and no copy is in order: a new one can be begun, asked first


def listening(host: str, port: int) -> bool:
    """Whether something answers on the port."""
    target = "127.0.0.1" if host in ("0.0.0.0", "", "::") else host
    try:
        with socket.create_connection((target, port), timeout=0.5):
            return True
    except OSError:
        return False


def can_open(host: str, port: int) -> bool:
    """Whether a program may open the port. Another can hold it with nothing answering there, and Windows keeps whole
    ranges back (for Hyper-V, WSL or Docker): CloseDesk couldn't start there, every time."""
    try:
        places = socket.getaddrinfo(host or None, port, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE)
    except (OSError, UnicodeError):
        return True  # not the port's doing: said as CloseDesk starts
    for family, kind, protocol, _name, address in places:
        try:
            with socket.socket(family, kind, protocol) as sock:
                if os.name != "nt":  # as the server opens it: a port just closed is free (Windows means another thing by it)
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                if family == getattr(socket, "AF_INET6", None):
                    sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                sock.bind(address)
        except OSError as exc:
            if exc.errno in (errno.EADDRINUSE, errno.EACCES):
                return False
    return True


def port_free(host: str, port: int) -> bool:
    """Whether CloseDesk can open on the port: nothing answers there, and it can be opened."""
    return not listening(host, port) and can_open(host, port)


def health_on(host: str, port: int) -> dict:
    """What the CloseDesk on the port says of itself (its /health); {} when no CloseDesk answers there."""
    import httpx

    target = "127.0.0.1" if host in ("0.0.0.0", "", "::") else host
    try:
        # Asked directly, never through a proxy the computer is set to use: Windows' Internet Options proxy reaches
        # Python without its list of addresses to skip, and the proxy would answer for CloseDesk.
        reply = httpx.get(f"http://{target}:{port}/health", timeout=3.0, trust_env=False)
        body = reply.json()
    except (httpx.HTTPError, ValueError):
        return {}
    # "app" since this check was added; an older CloseDesk still running answers with these three.
    if not (isinstance(body, dict) and (body.get("app") == "closedesk" or {"ok", "emails", "graph"} <= set(body))):
        return {}
    return body


def closedesk_on(host: str, port: int) -> str:
    """What answers on the port: "mine" (this folder's CloseDesk, run by this person), "other" (another CloseDesk:
    another folder's, or another person's on a shared computer), or "" (no CloseDesk)."""
    body = health_on(host, port)
    if not body:
        return ""
    return "mine" if version.is_mine(body) else "other"


def opened_before_update(host: str, port: int) -> str:
    """The version of the CloseDesk open on the port when this folder holds another by now ("CloseDesk 2026.11.16
    (e8926db)"): it was open while CloseDesk-Update ran, and stays that version until it is closed. "" when it is this
    folder's version, or either can't be told (a developer's copy)."""
    here = version.installed()[0]
    body = health_on(host, port)
    there = str(body.get("commit") or "")
    if not here or not there or here == there:
        return ""
    return str(body.get("version") or "an older version")


def _close_the_older(host: str, port: int) -> str:
    """What to do about a CloseDesk that was open while CloseDesk-Update ran: its pages can fail until it is closed."""
    older = opened_before_update(host, port)
    if not older:
        return ""
    return (
        f"That one is still {older}, from before the update. Close it (its window, or the black window it runs in), then "
        "open CloseDesk again: until then some of its pages can't be shown."
    )


def is_closedesk(host: str, port: int) -> bool:
    """Whether what answers on the port is this CloseDesk's dashboard (this folder's, run by this person)."""
    return closedesk_on(host, port) == "mine"


def free_port(host: str, port: int, *, span: int = 20) -> int:
    """``port`` when it is free, else the next one free (0 when none of the next ``span`` is)."""
    for candidate in range(port, port + span + 1):
        if port_free(host, candidate):
            return candidate
    return 0


def next_port(host: str, port: int, *, span: int = 20) -> tuple[int, bool]:
    """``port`` is another program's: (the next one free, False), or (the next one this CloseDesk already answers on,
    True: it moved there before, and is shown rather than started again). (0, False) when the next ``span`` + 1 are
    all another's."""
    for candidate in range(port + 1, port + span + 2):
        if port_free(host, candidate):
            return candidate, False
        if is_closedesk(host, candidate):
            return candidate, True
    return 0, False


def open_here() -> bool:
    """Whether this folder's CloseDesk is running now, on its port or one it moved to (the launchers ask before they
    replace the environment it runs from: exit 3 is a yes)."""
    from controller_inbox.config import Settings

    settings = Settings()
    host, port = settings.host, settings.port
    if not listening(host, port) and can_open(host, port):
        return False
    return closedesk_on(host, port) == "mine" or next_port(host, port)[1]


# Nothing answers on CloseDesk's port, and it can't be opened (``can_open``), as it is said.
KEPT_BACK = "Port {port} can't be opened (another program, or Windows itself, keeps it)"
# What answers on CloseDesk's port, as it is said ("Another program is using port 8765").
ANOTHER = {"other": "Another CloseDesk (another folder's, or another person's on this computer)", "": "Another program"}


def _settings() -> tuple[object | None, Check]:
    from pydantic import ValidationError

    from controller_inbox.config import Settings

    try:
        settings = Settings()
    except ValidationError as exc:
        lines = "; ".join(
            f"CONTROLLER_INBOX_{str(error['loc'][0]).upper()}: {error['msg']}" if error.get("loc") else error["msg"]
            for error in exc.errors()[:4]
        )
        return None, Check(PROBLEM, f"Settings: a line in .env isn't valid ({lines})", "Correct that line in .env, or delete it to use the default.")
    except UnicodeDecodeError:
        return None, Check(
            PROBLEM,
            "Settings: .env can't be read, because it wasn't saved as UTF-8",
            "Open .env in Notepad (TextEdit on a Mac), choose File, Save As, set Encoding to UTF-8, and save it over the "
            "same file. The name stays .env, with no .txt after it.",
        )
    except ValueError as exc:
        return None, Check(PROBLEM, f"Settings: {exc}", "Correct that line in .env.")
    return settings, Check(OK, "Settings: read")


NO_ROOM = "Free some space on the disk (empty the Recycle Bin or the Trash, say), and open CloseDesk again. Your mail is safe."


def _folders(settings) -> Check:
    try:
        settings.ensure_data_dir()
        for folder in (settings.data_dir, settings.inbox_incoming):
            probe = folder / ".closedesk-write-test"
            try:
                probe.write_text("ok", encoding="utf-8")
            finally:
                probe.unlink(missing_ok=True)
    except OSError as exc:
        if trouble.said(exc) == trouble.FULL:
            return Check(PROBLEM, "Folders: this computer's disk is full, so CloseDesk can't save anything", NO_ROOM)
        return Check(
            PROBLEM,
            f"Folders: CloseDesk can't write in {settings.data_dir.resolve()} or {settings.inbox_incoming.resolve()}",
            "Move the CloseDesk folder somewhere you can write, such as your home folder, and open it again.",
        )
    return Check(OK, f"Folders: mail goes in {settings.inbox_incoming.resolve()}")


def _database(settings) -> Check:
    from controller_inbox import backups
    from controller_inbox.store import Store

    store = None
    try:
        backups.opens(settings)  # first: Store would begin a new database where there is none
        store = Store(settings.db_path)
        backups.look(settings)
        emails = store.counts()["emails"]
    except (sqlite3.Error, OSError) as exc:
        if trouble.said(exc, settings.data_dir) == trouble.FULL:
            return Check(PROBLEM, "Database: this computer's disk is full, so it can't be opened", NO_ROOM)
        if not backups.is_damage(exc):  # in use, out of reach, no room on the disk
            return Check(
                PROBLEM,
                f"Database: {settings.db_path} can't be read just now",
                "Restart the computer, then open CloseDesk again. Your mail is still there.",
            )
        copy = backups.newest_good(settings)
        if isinstance(exc, backups.Gone) and copy is not None:
            return Check(
                PROBLEM,
                f"Database: there is no mail in CloseDesk ({settings.db_path}: {exc}), but a copy from {backups.said_day(copy)} holds some",
                f"The copy is {copy.name}. Close CloseDesk, then double-click {backups.launcher()} in its folder: it asks whether to "
                f"put that copy back or start with an empty board. {backups.by_hand(settings, copy)}",
                copy,
                gone=True,
            )
        if copy is None:
            gone = isinstance(exc, backups.Gone)
            none = f"there is no copy of it in {backups.folder(settings)}" + (" that is in order" if backups.copies(settings) else "")
            what = f"there is no mail in CloseDesk ({settings.db_path}: {exc})" if gone else f"{settings.db_path} is damaged ({exc})"
            todo = "Put back a backup of your own if you have one (a zip from Settings → Backups, say)."
            if store is None:  # it can't be opened: the launcher offers to begin again
                todo += (
                    f" Or close CloseDesk and double-click {backups.launcher()} in its folder: it asks whether to start with an "
                    "empty board. The files that are there now are kept."
                )
            return Check(PROBLEM, f"Database: {what}, and {none}", todo, gone=gone, start_over=store is None)
        return Check(
            PROBLEM,
            f"Database: {settings.db_path} is damaged ({exc})",
            f"The newest copy in order is {copy.name}, from {backups.said_day(copy)}. Close CloseDesk, then double-click "
            f"{backups.launcher()} in its folder: it asks whether to put that copy back. {backups.by_hand(settings, copy)}",
            copy,
        )
    return Check(OK, f"Database: in order, {emails} email{'' if emails == 1 else 's'}")


def _port(settings) -> Check:
    host, port = settings.host, settings.port
    answers = listening(host, port)
    if not answers and can_open(host, port):
        return Check(OK, f"Dashboard: will open at http://{host}:{port}/")
    found = closedesk_on(host, port) if answers else ""
    if found == "mine":
        return Check(NOTE, f"Dashboard: CloseDesk is already running at http://{host}:{port}/", _close_the_older(host, port))
    other, running = next_port(host, port)
    if running:
        return Check(
            NOTE, f"Dashboard: CloseDesk is already running at http://{host}:{other}/ (port {port} is another program's)", _close_the_older(host, other)
        )
    if not other:
        return Check(PROBLEM, f"Dashboard: port {port} and the twenty after it are all in use", "Restart the computer, then open CloseDesk again.")
    if found == "other":
        return Check(
            NOTE,
            f"Dashboard: {ANOTHER['other'][0].lower()}{ANOTHER['other'][1:]} uses port {port}, so this one will use {other}",
            f"To keep this one on a port of its own, set CONTROLLER_INBOX_PORT={other} in .env.",
        )
    if not answers:
        return Check(
            NOTE,
            f"Dashboard: {KEPT_BACK[0].lower()}{KEPT_BACK[1:].format(port=port)}, so CloseDesk will use {other}",
            f"To keep it on one port, set CONTROLLER_INBOX_PORT={other} in .env.",
        )
    return Check(
        NOTE,
        f"Dashboard: another program uses port {port}, so CloseDesk will use {other}",
        f"If that program is LM Studio's server, set it back to its own port (1234). Or set CONTROLLER_INBOX_PORT={other} in .env.",
    )


# The Microsoft Store's Python: what it writes in AppData only it sees (app_log.store_python).
STORE_PYTHON = (
    "Windows keeps what this Python writes in your AppData folder to it alone: the CloseDesk shortcut can't be put in "
    "your Start menu, and CloseDesk's log is in this Python's own folder (in %LOCALAPPDATA%\\Packages). Install Python "
    "from python.org (Install for me only needs no admin rights), delete the .venv folder in CloseDesk's folder and "
    "double-click CloseDesk.bat again."
)


def _python() -> Check:
    found = sys.version_info[:2]
    text = f"Python {platform.python_version()}"
    if app_log.store_python():
        return Check(NOTE, f"{text}, from the Microsoft Store", STORE_PYTHON)
    if found > TESTED_UP_TO:
        return Check(NOTE, f"{text}: newer than CloseDesk has been tried on ({TESTED_UP_TO[0]}.{TESTED_UP_TO[1]})")
    return Check(OK, text)


def _optional(settings, *, database: bool = True) -> list[Check]:
    import importlib.util

    from controller_inbox import ocr, outlook_desktop, outlook_found, vision

    found = []
    engine = ocr.engine_name()
    if engine:
        found.append(Check(OK, f"Scanned pages and pictures: read with {engine}"))
    elif sys.version_info[:2] >= (3, 13):
        found.append(
            Check(
                NOTE,
                "Scanned pages and pictures: not read (the OCR add-on isn't built for this Python yet)",
                "It works on Python 3.11 and 3.12: install Python 3.12.10 (the last 3.12 with an installer on python.org), delete the .venv folder and open CloseDesk again. Or install Tesseract.",
            )
        )
    elif ocr.on_its_way():
        found.append(Check(NOTE, "Scanned pages and pictures: not read yet (the OCR add-on's download didn't get through: CloseDesk tries again by itself)"))
    else:
        found.append(Check(NOTE, "Scanned pages and pictures: not read (the OCR add-on couldn't be installed here)"))
    if not vision.can_render():
        found.append(Check(NOTE, "Page pictures: not drawn (pypdfium2 or Pillow is missing)"))
    if importlib.util.find_spec("camelot") is None:
        found.append(Check(NOTE, "PDF tables: read by the built-in reader only (the second reader, Camelot, isn't installed)"))
    if sys.platform == "win32":
        here = outlook_found.look()  # looked up in Windows: Outlook isn't opened
        why = outlook_desktop.available()
        if here.windows and (not here.classic or here.blocked or here.set_up is False):
            why = " ".join(filter(None, outlook_found.say(here)))
        if why or database:  # when it was last synced is read from the database
            found.append(Check(NOTE, f"Classic Outlook: {why}") if why else _outlook_sync(settings))
    try:
        from controller_inbox.local_llm import check_model

        status = check_model(settings, timeout=2, use_cache=False)
        if status.active and status.elsewhere:
            found.append(Check(NOTE, f"Local model: {status.model}. Mail text is sent to {status.elsewhere}, which is not this computer"))
        else:
            found.append(Check(OK, f"Local model: {status.model}") if status.active else Check(NOTE, "Local model: none running (optional; CloseDesk files mail without one)"))
    except Exception:  # a model server answering oddly is not a set-up problem
        found.append(Check(NOTE, "Local model: couldn't be asked (optional)"))
    try:
        free = shutil.disk_usage(settings.data_dir).free
        if free < 1_000_000_000:
            found.append(Check(NOTE, f"Disk: only {free // 1_000_000} MB free", "Free some space: attachments are kept as they came."))
    except OSError:
        pass
    return found


def _outlook_sync(settings) -> Check:
    """Classic Outlook can be read here: whether it is connected (Settings → Sync inbox), its calendar too, and when
    it was last synced."""
    from controller_inbox import backups, outlook_sync
    from controller_inbox.clock import apply_saved_timezone, format_when
    from controller_inbox.store import Store

    try:
        backups.opens(settings)  # not a new database, before the person was asked about a copy
        store = Store(settings.db_path)
        apply_saved_timezone(settings, store)  # the time zone chosen in Setup, as the app shows times
        cfg = outlook_sync.config(store)
        last = store.get_state(outlook_sync.LAST_SYNC_KEY) or ""
        seen = outlook_sync.calendar_seen(store)
        calendar = seen.isoformat() if seen else ""
        failed = outlook_sync.last_failure(store)
    except Exception:
        return Check(OK, "Classic Outlook: can be read on this computer")
    if not cfg["consent"]:
        return Check(OK, "Classic Outlook: can be read on this computer; not connected (Settings, Sync inbox)")
    if failed and failed["kind"] == "offline":  # the sync did work; Outlook itself gets no new mail
        return Check(NOTE, f"Classic Outlook: connected, last synced {format_when(last, settings.tz)}. {failed['error']}")
    if failed:
        # As Settings, Sync inbox says it: the syncs keep not working, and the time given is of the last that did.
        worked = f"last worked {format_when(last, settings.tz)}" if last else "no sync has worked yet"
        return Check(NOTE, f"Classic Outlook: connected, but the last sync didn't work ({failed['error']}); {worked}",
                     "Open classic Outlook, then click Sync now in Settings, Sync inbox.")
    said = f"connected, last synced {format_when(last, settings.tz)}" if last else "connected, not synced yet"
    if cfg["calendar"]:
        said += f"; calendar read {format_when(calendar, settings.tz)}" if calendar else "; calendar on, not read yet"
    return Check(OK, f"Classic Outlook: {said}")


def checks(*, port: bool = True, settings=None) -> list[Check]:
    """Everything looked at, in order. Asked from the dashboard itself (Settings), ``settings`` are the ones it
    runs with, and ``port`` False leaves its port out: it would only find itself there."""
    found = [Check(OK, version.label()), _python()]
    if settings is None:
        settings, read = _settings()
        found.append(read)
        if settings is None:
            return found
    else:
        found.append(Check(OK, "Settings: read"))
    folders = _folders(settings)
    found.append(folders)
    other = ""
    if folders.state != PROBLEM:
        found.extend(Check(NOTE, warning) for warning in shared_folder.warnings(settings))
        other = shared_folder.held_elsewhere(settings.data_dir)
        if other:  # its database is left alone: opening it writes to it
            found.append(Check(PROBLEM, shared_folder.refusal(other)))
        else:
            found.append(_database(settings))
    if port:
        found.append(_port(settings))
    found.extend(_optional(settings, database=not other))
    return found


def report(found: list[Check]) -> str:
    marks = {OK: "  ok   ", NOTE: "  note ", PROBLEM: "  FIX  "}
    lines = []
    for check in found:
        lines.append(marks[check.state] + check.text)
        if check.todo:
            lines.append("         -> " + check.todo)
    problems = sum(1 for check in found if check.state == PROBLEM)
    lines.append("")
    lines.append("Everything CloseDesk needs is in order." if not problems else f"{problems} thing{'' if problems == 1 else 's'} to put right (marked FIX).")
    return "\n".join(lines)


def main(*, ask: bool = True) -> int:
    """Say what was found. A damaged database that has a copy: with ``ask``, and a person at the window, whether to put
    the copy back is asked, and what is found after that is said."""
    found = checks()
    # A Windows console writes in its own code page: a character it lacks is shown as "?" rather than stopping the
    # check with an error.
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        try:
            reconfigure(errors="replace")
        except (ValueError, OSError):
            pass
    print(report(found))
    lost = next((check for check in found if check.copy or check.start_over), None)
    if ask and lost and _someone_there() and _put_back(lost.copy, gone=lost.gone):
        found = checks()
        print()
        print(report(found))
    return 1 if any(check.state == PROBLEM for check in found) else 0


def _someone_there() -> bool:
    """Whether there is a window a person can answer in (the scheduled run and the CloseDesk window have none)."""
    try:
        return bool(sys.stdin and sys.stdin.isatty() and sys.stdout.isatty())
    except (ValueError, AttributeError):  # closed
        return False


def _put_back(copy: Path | None, *, gone: bool = False) -> bool:
    from controller_inbox import backups

    settings, _read = _settings()
    if settings is None:
        return False
    host, port = settings.host, settings.port
    if listening(host, port) and (closedesk_on(host, port) == "mine" or next_port(host, port)[1]):
        print("\nCloseDesk is open: close it first, then open it again here.")
        return False
    if copy is None:
        return backups.ask_start_over(settings, gone=gone)
    return backups.ask(settings, copy, gone=gone)
