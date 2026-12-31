from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import secrets
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from email.message import EmailMessage
from email.utils import formataddr, format_datetime
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote, urlencode, urlsplit

from jinja2 import pass_context
from markupsafe import Markup
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from controller_inbox import (
    agent, answers, appearance, backups, bills, chats, company, connections, cost_codes, documents, drop_watch, first_setup, fraud, graph_sign_in, later, learn, links, local_llm, mail_drop, model_choice, model_fit, model_ready, model_roles, month_end, ocr,
    on_hold, outlook_state, outlook_sync, pay_run, pay_word, payapp, open_email, pages_first, payment_questions, same_bill, semantic, services, sheet_preview, shared_folder, shortcut, sort_again, statements, table_finder, trouble, under_way, unread_files, updates, usual, vendor_page, version, vision, waiting_questions,
)
from controller_inbox import calendar_events
from controller_inbox import today as today_page
from controller_inbox.assistant import MAX_QUESTION, answer_stream, draft_reply
from controller_inbox.cli import DEMO_NOW, RealMail, export_actions_csv, files_read_said, load_sample
from controller_inbox.clock import (
    AUTO,
    apply_saved_timezone,
    computer_timezone,
    day_of_24_hours,
    day_words,
    effective_timezone,
    format_when,
    now_words,
    offset_label,
    on_daylight_time,
    set_timezone,
    zone_choices,
    zone_name,
    zone_option,
)
from controller_inbox.config import PROFILES, Settings
from controller_inbox.digest import alerts_title, FOCUS_LIMIT, more_said, page_to_show, show_left
from controller_inbox.local_llm import check_model, set_min_context, use_chat_model
from controller_inbox.models import DOCUMENT_LABELS, FOLDER_LABELS, IMPORTANCE_LABELS, ActionStatus, DocumentType, Importance
from controller_inbox.overnight import GRAPH_NOTE_KEY
from controller_inbox.profile import active_profile, set_profile
from controller_inbox.services import Invalid, Missing
from controller_inbox.store import Store
from controller_inbox.web_api import UI_DIR, UI_VERSION, page_only, register_workspace, ui_import_map, written_at
from controller_inbox.web_common import (
    EMPTY,
    DOWNLOADABLE,
    MAIL_FILES,
    NOTICES,
    attachment_or_404,
    doing,
    host_name,
    json_body,
    nearest_step,
    no_text_said,
    why_blocked,
    why_unreadable,
    original_downloads,
    require_page,
    same_origin,
)

PACKAGE_DIR = Path(__file__).parent
templates = Jinja2Templates(directory=str(PACKAGE_DIR / "templates"))
# Changes whenever the stylesheet does, so browsers never keep an old copy after an update.
templates.env.globals["static_version"] = hashlib.sha256(
    b"".join((PACKAGE_DIR / "static" / name).read_bytes() for name in ("app.css", "app.js"))
).hexdigest()[:10]


class PageFiles(StaticFiles):
    """The pages' scripts and styles. An address with this version in it (``?v=``) always gives the same bytes, so the
    browser keeps them and doesn't ask again on every page whether they changed; an update gives them new addresses.
    Not when CloseDesk-Update has put another version's file in the folder of the one still open."""

    def __init__(self, directory: Path) -> None:
        super().__init__(directory=str(directory))
        self.folder = directory
        versions = {path: UI_VERSION for path in UI_DIR.glob("*")} | {directory / name: templates.env.globals["static_version"] for name in ("app.css", "app.js")}
        self.as_started = {path: (version, self._mark(path)) for path, version in versions.items() if path.is_file()}

    @staticmethod
    def _mark(path: Path) -> tuple[int, int]:
        found = path.stat()
        return found.st_mtime_ns, found.st_size

    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        file = self.folder / path
        version, mark = self.as_started.get(file, ("", None))
        if version and scope.get("query_string") == f"v={version}".encode() and response.status_code in (200, 304) and self._mark(file) == mark:
            response.headers["Cache-Control"] = "max-age=31536000, immutable"
        return response


@pass_context
def _shortdt(context, value) -> str:
    """A stamp in the zone of the app rendering this page, which ``ctx`` passes as ``display_tz``, with its year when
    it isn't the year of the page's own "today" (the sample's, while only the sample is loaded)."""
    today = context.get("today")
    return format_when(value or "", context.get("display_tz"), date.fromisoformat(today) if today else None)


templates.env.filters["shortdt"] = _shortdt
templates.env.filters["opening"] = documents.opening
templates.env.filters["without_marks"] = documents.without_marks
# A vendor's key in a link: a "/" of its own is encoded too, or a browser drops "/./" and opens another vendor.
templates.env.filters["key_in_path"] = lambda key: quote(key, safe="~@")


@pass_context
def _shortday(context, value) -> str:
    """A due date as the workspace says it: "Mon Dec 28", with its year when it isn't the page's own."""
    today = context.get("today")
    return day_words(value, date.fromisoformat(today) if today else None)


templates.env.filters["shortday"] = _shortday


@pass_context
def _task_day(context, action, plain: str = "") -> str:
    """The day of a task: "Mon Dec 28", "Overdue · Fri Sep 25" for an open one past it, or "Asked for by Tue Dec 22"
    for a bill its sender asks for before it falls due."""
    today = context.get("today")
    if today and action.status == ActionStatus.OPEN and (day := action.asked_for(today)):
        late = action.late(today)
        said = f"{'asked' if plain or late else 'Asked'} for by {_shortday(context, day)}"
        return f"{'overdue' if plain else 'Overdue'} · {said}" if late else said
    due = action.due_on(today) if today else action.due_date
    if today and due and due < today and action.status == ActionStatus.OPEN:
        return f"{'overdue' if plain else 'Overdue'} · {_shortday(context, due)}"
    return f"{plain}{_shortday(context, due) or ('unspecified' if plain else '—')}"


templates.env.filters["task_day"] = _task_day


@pass_context
def _appearance_attrs(context) -> str:
    """The colors and importance words chosen in Settings, on <html> (``ctx`` and the workspace pass ``appearance``);
    nothing for a page rendered without them. And whether this computer's clock has 24 hours, for the times a page
    writes itself."""
    return appearance.html_attrs(context.get("appearance")) + (Markup(' data-hours="24"') if day_of_24_hours() else "")


templates.env.globals["appearance_attrs"] = _appearance_attrs

# The classic chat formats answers with the workspace's own module (static/ui/classic.js loads it).
templates.env.globals["ui_import_map"] = ui_import_map()
templates.env.globals["coding_choices"] = cost_codes.choices
templates.env.globals["alerts_title"] = alerts_title
templates.env.filters["with_said"] = pay_word.with_said
templates.env.filters["money"] = lambda value: "" if value is None else f"${value:,.2f}"
templates.env.filters["files_read"] = files_read_said
templates.env.tests["held"] = fraud.attachments_locked
templates.env.tests["doubted"] = fraud.doubted
templates.env.tests["corrected_by_you"] = learn.corrected_by_you
templates.env.filters["label_doc"] = lambda value: DOCUMENT_LABELS.get(
    value if isinstance(value, DocumentType) else DocumentType(value), value
)
templates.env.filters["label_imp"] = lambda value: IMPORTANCE_LABELS.get(
    value if isinstance(value, Importance) else Importance(value), value
)

MIN_CONTEXT_KEY = "min_context_tokens"

LOCAL_CLIENTS = {"127.0.0.1", "::1", "localhost", "testclient"}
# Most rows a classic mail list shows at once; past that, search narrows it.
MAX_PAGE_ROWS = 2000


# How long a button waits for the computer to take a file. Past that it is most likely asking something of its own
# (which program to use), and the page is told to look for it.
OPEN_WAIT = 3.0
STILL_WAITING = (
    "CloseDesk asked this computer to open it and is still waiting. If it asks which program to use, look for that "
    "question: it may be behind this window."
)
_opening: set[str] = set()  # asked for and not yet taken: pressing again doesn't ask twice
_opening_lock = threading.Lock()


def _hand_over(path: Path) -> None:
    """Give the file to the computer's default app; OSError when it can't open it."""
    if sys.platform.startswith("win"):
        os.startfile(str(path))  # type: ignore[attr-defined]
        return
    if sys.platform == "darwin":
        opener = subprocess.Popen(["open", str(path)])
    else:
        opener = subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        code = opener.wait(timeout=OPEN_WAIT)
    except subprocess.TimeoutExpired:
        return  # still running: on some desktops it lasts as long as the program it opened
    if code:  # no program for this kind of file, or none could be started
        raise OSError(f"the computer couldn't open {path.name}")


def open_file(path: Path) -> bool:
    """Open a file with the computer's default app (Outlook for .msg/.eml on most work laptops). True when the
    computer hasn't answered yet. It is asked on a thread of its own, one that closing CloseDesk doesn't wait for:
    on Windows the call can stay until a question is answered, and each press would hold one of the server's threads
    until none were left to answer with."""
    key = str(path)
    with _opening_lock:
        if key in _opening:
            return True
        _opening.add(key)
    done = threading.Event()
    failed: list[BaseException] = []

    def ask() -> None:
        try:
            _hand_over(path)
        except BaseException as exc:  # handed to the request that asked
            failed.append(exc)
        finally:
            with _opening_lock:
                _opening.discard(key)
            done.set()

    threading.Thread(target=ask, name="open-file", daemon=True).start()
    # A little longer than the opener itself is given, so that its answer is heard.
    if not done.wait(OPEN_WAIT + 0.5):
        return True
    if failed:
        raise failed[0]
    return False


class LocalHostOnly:
    """Refuse requests addressed to another hostname, so a web page cannot rebind its own domain to this server."""

    def __init__(self, app, allowed: set[str]) -> None:
        self.app = app
        self.allowed = allowed

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http":
            headers = dict(scope.get("headers") or [])
            host = headers.get(b"host", b"").decode("latin-1")
            if "*" not in self.allowed and host_name(host) not in self.allowed:
                await PlainTextResponse("CloseDesk only answers on this computer's own address.", status_code=400)(scope, receive, send)
                return
            send = _no_framing(send)
            if scope.get("method") == "POST" and not same_origin(headers, host, self.allowed):
                await PlainTextResponse("Use the CloseDesk page for this.", status_code=403)(scope, receive, send)
                return
        await self.app(scope, receive, send)


class DatabaseKept:
    """One request asks the database dozens of questions: it stays open from the first to the last. And the page goes
    before what CloseDesk does beside it (pages_first.py)."""

    def __init__(self, app, store: Store) -> None:
        self.app = app
        self.store = store

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or scope["path"].startswith("/static/"):
            await self.app(scope, receive, send)
            return
        made = pages_first.begin()
        late = asyncio.get_running_loop().call_later(pages_first.LONGEST, made)
        try:
            with self.store.kept_open():
                await self.app(scope, receive, send)
        finally:
            late.cancel()
            made()


def _no_framing(send):
    """No other site's page may frame CloseDesk (clickjacking). A response with a framing rule of its own (the
    original PDF, shown in CloseDesk's own Preview tab) keeps it."""

    async def framed(message) -> None:
        if message["type"] == "http.response.start":
            headers = list(message.get("headers") or [])
            names = {name.lower() for name, _value in headers}
            if b"x-frame-options" not in names:
                headers.append((b"x-frame-options", b"DENY"))
            if b"content-security-policy" not in names:
                headers.append((b"content-security-policy", b"frame-ancestors 'none'"))
            message = {**message, "headers": headers}
        await send(message)

    return framed


LOOPBACK_NAMES = {"127.0.0.1", "localhost", "::1", "[::1]", "testserver"}
WILDCARD_BINDS = {"", "0.0.0.0", "::", "[::]", "*"}


def is_loopback(bind_host: str) -> bool:
    bind = (bind_host or "").strip().lower().strip("[]")
    return bind == "localhost" or bind == "::1" or bind.startswith("127.")


def _bracketed(name: str) -> set[str]:
    # "http://closedesk.lan:8765/" and "closedesk.lan:8765" both mean the host closedesk.lan
    name = host_name(name.strip().lower().split("://", 1)[-1].split("/", 1)[0])
    if not name or name == "*":
        return set()
    if ":" in name and not name.startswith("["):
        return {f"[{name}]"}
    return {name}


# How long the start waits for the network to say this computer's names. Most say it at once; some take half a minute for
# each question, and nobody should look at a window that doesn't open meanwhile.
NAMES_WAIT = 2.0


def _known_at_once() -> set[str]:
    """This computer's own name and network addresses, as far as it knows them itself."""
    found: set[str] = set()
    try:
        found.add(socket.gethostname())
    except OSError:
        pass
    for family, probe in ((socket.AF_INET, ("192.0.2.1", 9)), (socket.AF_INET6, ("2001:db8::1", 9))):
        try:  # the address used to reach the network; connecting a UDP socket sends nothing
            with socket.socket(family, socket.SOCK_DGRAM) as sock:
                sock.connect(probe)
                found.add(sock.getsockname()[0].split("%", 1)[0])
        except OSError:
            pass
    return found


def _full_name() -> set[str]:
    return {socket.getfqdn()}


def _addresses() -> set[str]:
    return {str(info[4][0]).split("%", 1)[0] for info in socket.getaddrinfo(socket.gethostname(), None)}


def allowed_hosts(bind_host: str, extra: str = "", asking: list[threading.Thread] | None = None) -> set[str]:
    """Names the dashboard answers to. Never everything: a page could otherwise rebind its own domain here. Opened to the
    network, it is this computer's names too: those the network takes longer than NAMES_WAIT to say are put into the
    same set once it has, and are refused until then. ``asking`` is given the threads that ask."""
    bind = (bind_host or "").strip().lower()
    hosts = set(LOOPBACK_NAMES)
    if bind not in WILDCARD_BINDS:
        hosts |= _bracketed(bind) | {bind}
    if not is_loopback(bind):
        for name in _known_at_once():
            hosts |= _bracketed(name)
    for name in re.split(r"[,;\s]+", extra or ""):
        hosts |= _bracketed(name)
    hosts.discard("*")
    hosts.discard("")
    if not is_loopback(bind):

        def ask(question: Callable[[], set[str]]) -> None:
            try:
                for name in question():
                    hosts.update(_bracketed(name))
            except (OSError, UnicodeError):  # no answer, or a name no network can be asked for
                pass

        # Beside each other, so one that is answered at once doesn't wait for the other.
        both = [threading.Thread(target=ask, args=(question,), name="own-names", daemon=True) for question in (_full_name, _addresses)]
        for one in both:
            one.start()
        until = time.monotonic() + NAMES_WAIT
        for one in both:
            one.join(max(0.0, until - time.monotonic()))
        if asking is not None:
            asking += both
    return hosts


class BackupDownload(FileResponse):
    """The backup's zip, under way (under_way.py) until it is sent, or the page that asked for it is gone."""

    def __init__(self, path: Path, work: under_way.Work, **options) -> None:
        super().__init__(path, **options)
        self.work = work

    async def __call__(self, scope, receive, send) -> None:
        begun = self.work.begin("backup")
        try:
            await super().__call__(scope, receive, send)
        finally:
            if begun:
                self.work.end("backup")


# The steps that say how far they are with nothing in hand a page may be waiting for (the check of the statements does).
GIVES_WAY = {"importing", "rereading", "sorting"}


class ProcessJob:
    """The dashboard's 'Process new mail' run, in a background thread so the page stays usable. ``clock``: seconds, for
    how long the step being done has taken (time.monotonic)."""

    def __init__(self, *, clock=time.monotonic) -> None:
        self._lock = threading.Lock()
        self.state = "idle"
        self.stage = ""
        self.done = 0
        self.total = 0
        self.note = ""
        self.result: dict | None = None
        self.error = ""
        self.finished_at = ""
        # What a job other than Process new mail is about (a vision read: its email and file), for the pages.
        self.about: dict | None = None
        self._stop = threading.Event()
        # The model calls of the step running now that Stop hangs up on (a file's summary), if it is such a step.
        self._slot = local_llm.StopSlot()
        self.clock = clock
        self._since = clock()  # when the step being done (its stage and count) began
        # CloseDesk is stopping to update: nothing new starts, so nothing is cut off when it stops.
        self._closed = False

    @property
    def stopping(self) -> bool:
        """Asked to stop: reading scans with the vision model stops before its next page, and reading new
        mail before its next page or email (in Process new mail, whose other steps run to the end)."""
        return self._stop.is_set()

    def request_stop(self) -> bool:
        """Stop: reading scans stops before its next page; a step whose model calls can be hung up on (a file's
        summary, a related-mail question: ``local_llm.stoppable``) is hung up on now, and the run goes on without the
        model's work."""
        with self._lock:
            if self.state != "running":
                return False
        self._stop.set()
        handle = self._slot.handle
        if handle is not None:
            handle.now()
        return True

    def snapshot(self) -> dict:
        handle = self._slot.handle
        with self._lock:
            running = self.state == "running"
            return {
                "state": self.state,
                "stage": self.stage,
                "done": self.done,
                "total": self.total,
                "note": self.note,
                "result": self.result,
                "error": self.error,
                "finished_at": self.finished_at,
                "about": self.about,
                "stopping": self._stop.is_set(),
                # How long the step being done has taken: a summary can keep the same line up for many minutes.
                "step_seconds": max(0, int(self.clock() - self._since)) if running else 0,
                # Stop would hang up on the model now (the pages offer it then, as they do while scans are read), or
                # stops sorting the mail again, or reading new mail and files, after the one it is at.
                "can_stop": running and ((handle is not None and not handle.done) or ((self._sorting() or self.stage in services.STOPS_AFTER) and not self._stop.is_set())),
            }

    def _sorting(self) -> bool:
        return (self.about or {}).get("kind") == "sort" and self.stage != "digest"

    def close(self, *, stopping_automatic: bool = False) -> bool:
        """No job starts after this (CloseDesk stops to update). False, and nothing closed, while one is running;
        ``stopping_automatic``: one CloseDesk started by itself (its reading as it opens, the automatic Outlook sync) is
        asked to stop instead (``request_stop``), and what it hasn't finished is picked up when CloseDesk opens again."""
        with self._lock:
            running = self.state == "running"
            if running and not (stopping_automatic and (self.about or {}).get("auto")):
                return False
            self._closed = True
        if running:
            self.request_stop()
        return True

    def start(self, target, *, about: dict | None = None) -> bool:
        with self._lock:
            if self.state == "running" or self._closed:
                return False
            self.state, self.stage, self.done, self.total = "running", "starting", 0, 0
            self.note, self.result, self.error, self.about = "", None, "", about
            self._since = self.clock()
            self._stop.clear()
        try:
            threading.Thread(target=self._run, args=(target,), daemon=True).start()
        except Exception as exc:
            # No worker to finish the job. Leave it available for a retry.
            self._finish("error", None, str(exc))
            raise
        return True

    def progress(self, stage: str, done: int, total: int, note: str) -> None:
        with self._lock:
            if (stage, done) != (self.stage, self.done):  # a new step; a note said again (with its wait) is the same
                self._since = self.clock()
            self.stage, self.done, self.total, self.note = stage, done, total, note
        if stage in GIVES_WAY:
            pages_first.give_way()  # between two emails or files: a page asked for meanwhile is made first

    def forget(self) -> None:
        """Put the last run's result away, so no page goes on showing it."""
        with self._lock:
            if self.state != "running":
                self.state, self.stage, self.result, self.error, self.about = "idle", "", None, "", None
                self.done, self.total, self.note, self.finished_at = 0, 0, "", ""

    def _run(self, target) -> None:
        try:
            with local_llm.stop_slot(self._slot):
                result, state, error = target(self.progress), "done", ""
        except Exception as exc:  # the page shows the error instead of a dead spinner
            result, state, error = None, "error", trouble.said(exc) or trouble.folder_blocked(exc) or trouble.not_allowed(exc)
            if not error:
                error = str(exc)
                if self.about is None:  # Process new mail: the computer's known troubles say what to do, this one doesn't
                    error = f"{error.rstrip('. ')}. Press Process new mail to try again. If it stops again, close CloseDesk and open it again."
        self._finish(state, result, error)

    def _finish(self, state: str, result: dict | None, error: str) -> None:
        with self._lock:  # all at once: a page that sees the job done also sees when it finished
            self.state, self.result, self.error = state, result, error
            self.finished_at = datetime.now(timezone.utc).isoformat()


def create_app(settings: Settings | None = None, store: Store | None = None) -> FastAPI:
    settings = settings or Settings()
    settings.ensure_data_dir()
    store = store or Store(settings.db_path)
    apply_saved_timezone(settings, store)
    vision.apply_saved_mode(settings, store)
    outlook_sync.keep_to_no(store)  # a database put back by hand has the yes of the day it was copied in it
    local_llm.remember_learned(store)
    pay_run.settle_all(store)
    saved_context = store.get_state(MIN_CONTEXT_KEY)
    if saved_context and saved_context.isdecimal():
        set_min_context(settings, int(saved_context), starting=True)
    app = FastAPI(title="CloseDesk", docs_url=None, redoc_url=None)
    app.add_middleware(DatabaseKept, store=store)
    app.state.names_asked = []
    app.state.answers_to = allowed_hosts(settings.host, settings.allowed_hosts, app.state.names_asked)
    app.add_middleware(LocalHostOnly, allowed=app.state.answers_to)
    app.mount("/static", PageFiles(PACKAGE_DIR / "static"), name="static")

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        # Browsers ask for this on every page; it is the same "CD" mark the pages name in their head.
        return FileResponse(PACKAGE_DIR / "static" / "icon.svg", media_type="image/svg+xml")

    job = ProcessJob()
    app.state.job = job
    app.state.graph_sign_in = graph_sign_in.SignIn()  # the Microsoft 365 sign-in asked for in Settings
    # The local model getting ready by itself: LM Studio opened, its server started, a model loaded (begun by cli._serve).
    app.state.model_ready = model_ready.Keeper(settings, store, on_ready=lambda: services.read_with_model(store, settings, job))
    # What requests have under way (an answer, a file, a backup), which closing CloseDesk would cut off.
    work = app.state.work = under_way.Work()
    # Mail dropped on a page, and files put into the drop folder while CloseDesk is open (started by cli._serve).
    app.state.drop_watch = drop_watch.DropWatch(store, settings, job, closing=lambda: bool(getattr(app.state, "update_asked", False)))
    mail_drop.add_routes(app, settings, work, [Depends(page_only)], app.state.drop_watch.read_now)
    # This start of CloseDesk (/health says it): a page waiting for CloseDesk to start again after Update now knows a
    # start that came back as the same version (the update didn't finish) from this one, however quick it was.
    app.state.run = secrets.token_hex(8)
    # The version this CloseDesk starts as, which it is until it is closed, whatever CloseDesk-Update puts in its
    # folder meanwhile: what its pages, /health and Update now say and compare (version.running).
    version.remember_running()
    # Whether to update, asked on the first page shown each time CloseDesk opens (begun by cli._serve).
    app.state.update_question = updates.Question()
    # What was done about the CloseDesk shortcut as this one opened, for the first page that asks (cli._serve).
    app.state.shortcut_note = shortcut.Note()

    # Said on every page: the folder is synced or on a network drive; another computer has turned up (cli.py).
    app.state.mark = None
    place_warnings = shared_folder.warnings(settings)

    def folder_warnings() -> list[str]:
        other = app.state.mark.other if app.state.mark else ""
        return ([shared_folder.opened_elsewhere(other)] if other else []) + place_warnings

    app.state.folder_warnings = folder_warnings

    def board_date(sample: bool | None = None):
        """Today, or the sample's date when only the sample mailbox is loaded (``sample``: whether it is, when
        already known). What was put away until this day (later.py) is brought back before anything is shown."""
        today = services.board_day(store, settings, sample=sample)
        store.wake_later(today.isoformat())
        return today

    def board_now() -> datetime | None:
        """The sample's moment when only the sample mailbox is loaded, so a verdict's new tasks are dated on its
        board; else None (now)."""
        return DEMO_NOW if store.only_sample() else None

    def ctx(request: Request, **extra):
        sample = store.only_sample()
        today = board_date(sample)  # first: what comes back today is in the counts
        counts = store.counts()
        profile = active_profile(settings, store)
        model = check_model(settings)
        base_job = job.snapshot()
        base = {
            "request": request,
            "folder_warnings": folder_warnings(),
            "settings": settings,
            "display_tz": settings.tz,
            "counts": counts,
            # Read by the strip at the top when no model runs, which shows it in the place of what waits for one.
            "due_today": lambda: sum(1 for action, _email in store.list_actions(status="open", due_on_or_before=today.isoformat()) if action.due_on(today.isoformat()) == today.isoformat() and not action.late(today.isoformat())),
            **services.today_fields(today, sample=sample),
            "graph_configured": settings.graph_configured,
            "graph_note": (store.get_state(GRAPH_NOTE_KEY) or "") if settings.graph_configured else "",
            "outlook_connected": bool(outlook_sync.routes(store, settings)),
            "model": model,
            "standing": connections.lines(store, settings, app.state.model_ready.known(model), job.snapshot()),
            "job": base_job,
            "inbox_incoming": str(settings.inbox_incoming),
            "inbox_attachments": str(settings.inbox_attachments),
            "inbox_failed": str(settings.inbox_failed),
            "correction_count": store.correction_count(),
            "last_sync": store.get_state("last_sync_at"),
            "last_folder": store.get_state("last_folder_ingest"),
            "last_run": store.get_state("last_overnight_at"),
            "doc_labels": DOCUMENT_LABELS,
            "filter_importance": "",
            "filter_category": "",
            "query": "",
            "notice": NOTICES.get(request.query_params.get("notice", ""), ""),
            # Which notice it is: a page can say it in the section the change goes back to (notices_in_place).
            "notice_key": request.query_params.get("notice", ""),
            "workspace_url": _in_workspace(request),
            "done_said": _done_said(request.query_params),
            "take_back": _take_back(request.query_params, store),
            # The vendors' pages (vendor_page.py): of the sender of an email in a list, by its id.
            "senders_page": lambda: vendor_page.index(store, settings).sender_link,
            # Whether marking this email done takes a bill off Bills to pay.
            "brings_bill": lambda email_id: bool(services.bills_leaving(store, settings, email_id, date.fromisoformat(base["today"]))),
            # This page's own address, for a form on it to come back to: as it is now, without that notice.
            "here": _local_path(f"{request.url.path}?{request.url.query}", "/"),
            "profile": profile,
            "profiles": PROFILES,
            "finance": profile == "finance",
            "graph_sign_in": app.state.graph_sign_in.view(store, settings),
            "coding_counts": services.coding_counts(store, settings),
            "mail_mark": lambda: services.mail_mark(store, settings),
            "closedesk": updates.status(store, settings),
            "appearance": appearance.current(store),
            # Update waits for mail the person asked to be processed, not for what CloseDesk reads by itself.
            "update_waits": updates.waits_for(app.state),
            # Called by the pages that show it, so one that doesn't (the chat's own window) leaves it for the next.
            "shortcut_note": app.state.shortcut_note.take,
            # The days an email can be put away until (later.py), and the day one that is put away comes back.
            "later_choices": lambda due=None: later.choices(date.fromisoformat(base["today"]), due),
            "later_day": lambda email_id: later.shown(store, email_id, date.fromisoformat(base["today"])),
        }
        base["llm_enabled"] = base["model"].active
        base.update(extra)
        return base

    def render(request: Request, name: str, status_code: int = 200, **extra):
        # A page fetched is never kept by the browser: Back shows it as it is now (its counts, the job, the colors
        # chosen in Setup since), not the copy it was first sent as. One answering a form sent (Setup's Update) may be
        # kept: without its copy, Back has nothing to show but the browser's offer to send the form again.
        headers = {"Cache-Control": "no-store"} if request.method == "GET" else None
        return templates.TemplateResponse(request, name, ctx(request, **extra), status_code=status_code, headers=headers)

    # What a browser is sent when a page can't be shown or a form was refused: a page with the menu that says why, in
    # place of the bare JSON a script gets.
    async def refused(request: Request, exc: StarletteHTTPException):
        if not _wants_page(request):
            return await http_exception_handler(request, exc)
        if isinstance(exc, SentBack):
            return RedirectResponse(exc.back, status_code=303)
        page = await run_in_threadpool(refused_page, request, exc.status_code, _said(exc))
        page.headers.update(exc.headers or {})
        return page

    async def unreadable(request: Request, exc: RequestValidationError):
        if not _wants_page(request):
            return await request_validation_exception_handler(request, exc)
        said = "Part of that address couldn't be read." if request.method == "GET" else "Part of that form was missing or couldn't be read, so nothing was changed."
        return await run_in_threadpool(refused_page, request, 422, said)

    app.add_exception_handler(StarletteHTTPException, refused)
    app.add_exception_handler(RequestValidationError, unreadable)

    async def computer_trouble(request: Request, exc: Exception):
        """The disk is full, another program holds the database, or it is damaged: said in words (trouble.py), not as a bare 500."""
        said = trouble.said(exc, settings.data_dir) or trouble.not_allowed(exc)
        if not said:
            raise exc
        backups.note_damage(settings, exc)
        logging.getLogger(__name__).warning("Couldn't answer %s: %s", request.url.path, exc)
        return cant_show(request, said, 503)

    async def own_fault(request: Request, exc: Exception):
        """A fault of CloseDesk's own, or CloseDesk-Update put another version's files under this one: said in words, not
        as "Internal Server Error" alone on a page. (The error itself is raised again after this, and logged.)"""
        if trouble.said(exc, settings.data_dir):  # met while a page saying what was refused was made
            return await computer_trouble(request, exc)
        return cant_show(request, trouble.UPDATED_UNDER if version.replaced() else trouble.OWN_FAULT, 500)

    def cant_show(request: Request, said: str, status: int):
        if not _wants_page(request):
            return JSONResponse({"detail": said}, status_code=status)
        # The page itself reads nothing from the database. A form isn't sent again by "Try again".
        here = _local_path(f"{request.url.path}?{request.url.query}", "/") if request.method == "GET" else "/"
        html = templates.env.get_template("trouble.html").render(said=said, back=_came_from(request), again=here, pressed=request.method != "GET")
        return HTMLResponse(html, status_code=status, headers={"Cache-Control": "no-store"})

    app.add_exception_handler(sqlite3.DatabaseError, computer_trouble)
    app.add_exception_handler(OSError, computer_trouble)
    app.add_exception_handler(Exception, own_fault)

    def refused_page(request: Request, status: int, said: str):
        return render(request, "error.html", page="", status_code=status, status=status, said=said, back=_came_from(request))

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request, all: int = 0):
        if not store.list_emails(limit=1):
            return render(request, "empty.html", page="home", outlook_reading=outlook_state.first_read(store, settings, job.snapshot()), not_read=services.not_read(store, settings))
        today = board_date()
        payload = services.digest_now(store, settings, today, whole=True, wait=False)
        model = check_model(settings)
        return render(
            request,
            "morning.html",
            day=today_page.board(store, settings, today, payload, files_waiting=services.files_waiting(store, settings, job.snapshot())),
            copied=services.focus_copies(store, settings, today, payload["focus"]),
            first_rows=FOCUS_LIMIT,
            # A mailbox with thousands of open tasks made this page five megabytes: the first of them, and a link to all.
            most_rows=None if all else today_page.FOCUS_SHOWN,
            page="home",
            heading="Today",
            payload=payload,
            sort_offer=services.sort_offer(store, job.snapshot()),
            model_tip=model_choice.recommendation(settings, store),
            not_read=services.not_read(store, settings),
            setup=first_setup.reminder(
                store, settings, model_ready=model.active, model=app.state.model_ready.known(model), working=first_setup.first_reading(job.snapshot()),
            ),
        )

    @app.post("/setup/close")
    def setup_close():
        """Today stops mentioning the first set-up (Settings still has it)."""
        first_setup.close(store, settings)
        return RedirectResponse("/", status_code=303)

    @app.post("/sort-again")
    def sort_mail_again(answer: str = Form("")):
        try:
            notice = services.answer_sorting(store, settings, job, answer)
        except services.Invalid as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return RedirectResponse(f"/?notice={notice}", status_code=303)

    def more_link(request: Request, emails: list, total: int, limit: int) -> dict:
        """What the page says when a long list stops short, and the link that shows another 200, from the last row shown
        on."""
        if total <= len(emails):
            return {}
        query = {key: value for key, value in request.query_params.items() if key not in _SAID}
        query["limit"] = str(limit + 200)
        more = f"{request.url.path}?{urlencode(query)}" + (f"#mail-{quote(emails[-1].id, safe='')}" if emails else "")
        return {"total": total, "more_url": more if limit < MAX_PAGE_ROWS else ""}

    def page_links(request: Request, page: int, total: int, size: int) -> dict:
        """One page of a long list, for ``_pages.html`` to say which rows it shows and link the ones around it, with the
        list's filters kept. A page past the last (its rows were dealt with meanwhile) is the last."""
        page = max(1, min(page, (total + size - 1) // size))
        offset = (page - 1) * size
        query = {key: value for key, value in request.query_params.items() if key not in ("page", *_SAID)}

        def link(number: int) -> str:
            wanted = {**query, "page": number} if number > 1 else query
            return request.url.path + (f"?{urlencode(wanted)}" if wanted else "")

        return {
            "total": total,
            "offset": offset,
            "page_size": size,
            "previous_url": link(page - 1) if page > 1 else "",
            "more_url": link(page + 1) if offset + size < total else "",
        }

    @app.get("/folder/{name}", response_class=HTMLResponse)
    def folder_page(request: Request, name: str, done: int = 0, limit: int = 200):
        if name not in FOLDER_LABELS:
            raise HTTPException(status_code=404, detail="Unknown folder")
        blurbs = {
            "important": "Needs a decision, a reply, a payment check, or a task. Most important first.",
            "informational": "Worth knowing. Nothing is waiting on you.",
            "reference": "Notifications, receipts, statements, and files to keep. Not a task.",
        }
        limit = max(1, min(limit, MAX_PAGE_ROWS))
        board_date()  # what comes back today is back in its list, also when this is the first page opened today
        emails = store.list_emails(folder=name, order="score", done=bool(done), limit=limit, brief=True)
        return render(
            request,
            "inbox.html",
            page=name,
            emails=emails,
            heading=FOLDER_LABELS[name] + (" · done" if done else ""),
            blurb="Mail you marked done. Undo puts it back in the list." if done else blurbs[name],
            folder_name=name,
            showing_done=bool(done),
            done_count=store.done_count(name),
            **more_link(request, emails, store.count_emails(folder=name, done=bool(done)), limit),
        )

    @app.post("/inbox/{email_id}/done")
    def mark_done(email_id: str, undo: int = 0, next: str = Query("/")):
        with service_errors(invalid=400, back=lambda why: _with_notice(next, "/", why)):
            bills_off = 0 if undo else services.bills_leaving(store, settings, email_id, board_date())
            tasks = services.mark_done(store, email_id, not undo)
        # How many of its tasks were closed with it, and of its bills are off Bills to pay, goes along for the page to say
        # (app.js, and ``_done_said`` without scripts), and whether the call to make before paying is still open.
        along = f"{tasks}{f'&bills={bills_off}' if bills_off else ''}{'&call=1' if not undo and store.call_left(email_id) else ''}"
        back = _with_notice(next, "/", "back", said="last") if undo else _with_notice(next, "/", along, said="closed")
        if undo and later.shown(store, email_id, board_date()):  # as it was before it was done
            back = _with_notice(next, "/", "later-again")
        return RedirectResponse(back, status_code=303)

    @app.post("/inbox/{email_id}/later")
    def put_away(email_id: str, until: str = Form(""), next: str = Form("/"), undo: str = Form("")):
        """Put an email away until a day (later.py), or bring it back (no day). ``undo``: as it was before it was put away ("away") or brought
        back ("back")."""
        try:
            with service_errors(back=lambda why: _with_notice(next, "/", why)):
                if undo == "back" and store.later_day(email_id):
                    notice = "later-away"  # put away again since, in another tab
                else:
                    day = store.undo_later_day(email_id) if undo == "back" else until.strip()[:10]
                    notice = later.put_away(store, email_id, day, board_date(), undo=bool(undo)).notice
        except Invalid as exc:
            notice = exc.notice
        return RedirectResponse(_with_notice(next, "/", notice), status_code=303)

    @app.post("/inbox/{email_id}/copy")
    def copy_or_not(email_id: str, answer: str = Form("")):
        """Another email has its invoice number: the same bill, or a different one (same_bill.py)."""
        back = f"/inbox/{email_id}"
        try:
            with service_errors(back=lambda why: _with_notice(back, "/", why)):
                notice = same_bill.answer(store, settings, email_id, answer)
        except Invalid as exc:
            notice = exc.notice or "copy-none"
        return RedirectResponse(_with_notice(back, "/", notice), status_code=303)

    @app.post("/inbox/{email_id}/needs-me")
    def needs_me(email_id: str, next: str = Query("/"), undo: int = 0):
        """Put an email CloseDesk filed on Today, until it is dealt with (today.py), or take that back (``undo``)."""
        with service_errors(back=lambda why: _with_notice(next, "/", why)):
            today_page.needs_me(store, email_id, not undo, board_date())
        notice = "needs-me-back" if undo else f"needs-me&take={quote(email_id, safe='')}"
        return RedirectResponse(_with_notice(next, "/", notice), status_code=303)

    @app.post("/today/filed/done")
    def filed_done(id: list[str] = Form([]), undo: str = Form("")):
        """Mark done the filed emails Today showed, or put back the ones it marked today."""
        if undo:
            try:
                today_page.undo_filed(store, board_date())
            except Invalid as refused:
                return RedirectResponse(f"/?notice={refused.notice}", status_code=303)
            return RedirectResponse("/?notice=filed-back", status_code=303)
        done = today_page.mark_filed_done(store, settings, board_date(), id)
        return RedirectResponse(f"/?notice={'filed-done' if done else 'filed-none'}", status_code=303)

    @app.get("/later", response_class=HTMLResponse)
    def later_page(request: Request):
        today = board_date()
        days = store.later_days()
        emails = store.get_emails(list(days))
        rows = [(emails[key], later.day_label(date.fromisoformat(day), today)) for key, day in days.items() if key in emails]
        return render(request, "later.html", page="later", rows=rows)

    @app.get("/inbox", response_class=HTMLResponse)
    def inbox(
        request: Request,
        importance: str = "",
        category: str = "",
        flag: str = "",
        q: str = "",
        limit: int = 200,
    ):
        if q:
            cost_codes.refresh_if_changed(store, settings)
        limit = max(1, min(limit, MAX_PAGE_ROWS))
        filters = dict(importance=importance or None, category=category or None, flag=flag or None, q=q or None)
        emails = store.list_emails(**filters, limit=limit, brief=True)
        return render(
            request,
            "inbox.html",
            page="inbox",
            emails=emails,
            filter_importance=importance,
            filter_category=category,
            query=q,
            vendors_found=vendor_page.find(store, settings, q) if q else [],
            heading="Filtered mail" if any([importance, category, flag, q]) else "All mail",
            **more_link(request, emails, store.count_emails(**filters), limit),
        )

    @app.get("/inbox/{email_id}", response_class=HTMLResponse)
    def email_detail(request: Request, email_id: str):
        statements.refresh(store, settings, wait=False)  # before the email is read: its task's title may change
        on_hold.refresh(store, settings)
        email = store.get_email(email_id)
        if not email:
            raise HTTPException(status_code=404, detail="Message not found")
        shown = open_email.Page(store, settings, email, board_date())
        email, part, paying, codebook = shown.email, shown.part, shown.paying, cost_codes.load(settings)
        left = part(lambda: bills.left_to_pay(store, settings.tz, [email]).get(email.id))
        return render(
            request,
            "detail.html",
            page="inbox",
            email=email,
            done=store.is_done(email.id),
            lesson=part(lambda: learn.lesson_view(store, email)),
            known=part(lambda: payment_questions.known(store, settings, email, board_date())),
            copy=part(lambda: same_bill.view(store, settings, email, board_date())),
            sent_to=open_email.sent_to(email),
            summary=part(lambda: open_email.summary(email, left), ""),
            in_short=part(lambda: open_email.in_short(email, board_date(), left), ""),
            long=open_email.is_long(email.body_text or ""),
            coding=part(lambda: cost_codes.with_named(store, codebook, services.coding_of(store, email), paying)),
            codebook=codebook,
            pay_apps=part(lambda: payapp.view(store, settings, email), []),
            has_original=original_path(email) is not None,
            original_downloads=original_downloads(original_path(email)),
            original_locked=part(lambda: fraud.why_original_locked(store, email), fraud.LOCKED_NOT_KNOWN),
            check=fraud_view(email),
            others_held=services.held_with(store, email),
            files=part(lambda: file_cards(email), []),
            locked=fraud.attachments_locked(email),
            findings=part(lambda: services.findings(store, email), []),
            tasks=on_hold.titled(store, email.actions),
            copied=part(lambda: bills.copies(store, settings, board_date(), email.actions), {}),
            paying=paying,
            vendor_links=part(lambda: vendor_page.links_of(store, settings, email.id, paying), {}),
            read=part(lambda: bills.read_facts(email, paying, company.ours(store, settings)), bills.NO_FACTS),
            said=part(lambda: pay_word.said_in(store, settings, email), []),
            today=board_date().isoformat(),
            statement=part(lambda: statements.check(store, settings, email, board_date())),
            page_note=shown.note,  # after every part of it
            sender_domain=fraud.domain_of(email.sender_email),
            freemail=fraud.domain_of(email.sender_email) in fraud.FREEMAIL,
        )

    def fraud_view(email) -> dict:
        """The saved fraud check for the page, or a fresh one for mail stored before checks existed."""
        saved = store.fraud_check(email.id)
        if saved is None:
            try:
                check = fraud.assess_email(store, fraud.trust_context(store, settings), email)
            except Exception as exc:
                trouble.in_one_email(email.id, exc)
                check = fraud.FraudCheck(0, "none")
            saved = {"level": check.level, "score": check.score, "signals": check.signal_dicts(), "checked_at": ""}
        verdict = "safe" if "fraud_cleared" in email.flags else "fraud" if "fraud_confirmed" in email.flags else ""
        # Held by what you taught about its sender: the check may have found nothing, and the panel says so.
        taught = f"{fraud.TAUGHT_HOLD}, so this email is held." if fraud.taught_hold(email) else ""
        held, said, short = fraud.attachments_locked(email), "", ""
        if not held and fraud.not_checked_yet(store, email):
            said, short = fraud.NOTHING_FOUND_YET, "Not checked yet"
        elif not held and (part := outlook_sync.part_read(store)) and part.has(email):
            said, short = fraud.PART_CHECKED, "Not compared with all your mail"
        return {**saved, "verdict": verdict, "held": held, "held_reason": taught, "not_checked": said, "not_checked_short": short}

    def drawn(email, att) -> str:
        """How its page shows the file as it looks, as in the workspace (static/ui/preview.js): "pages" for a TIFF or
        another picture the browser can't show, "sheet" for a workbook, document, deck or zip; "" for none."""
        if why_unreadable(att):
            return ""
        name = agent.seen_name(settings, email, att)
        if vision.readable_file(name) and Path(name).suffix.lower() not in agent.VIEWABLE:
            return "pages" if vision.can_render() else ""
        return "sheet" if sheet_preview.kind(name) in ("sheet", "doc", "slides", "zip") else ""

    def file_cards(email) -> list[dict]:
        cards = []
        states = semantic.file_states(store, settings, email)
        unchecked = not fraud.attachments_locked(email) and fraud.not_checked_yet(store, email)
        locked = {att.id for att in email.attachments} if unchecked or fraud.attachments_locked(email) else fraud.held_files(store, email)
        dated = len(store.email_meetings(email.id)) if any(agent.is_invitation(att) for att in email.attachments) else 0
        for index, att in enumerate(email.attachments, start=1):
            text = "" if why_unreadable(att) else att.extracted_text or ""  # a damaged file's is only the error
            # A held file is never looked inside, so it goes by its own name.
            name = att.filename if att.id in locked else agent.seen_name(settings, email, att)
            suffix = Path(name).suffix.lower()
            cards.append(
                {
                    "n": index,
                    "att": att,
                    "kind": agent.file_kind(att),
                    "sections": len(documents.split_parts(text)) if text.strip() else 0,
                    "chars": len(text),
                    "drawn": "" if att.id in locked else drawn(email, att),
                    "downloadable": suffix in DOWNLOADABLE and agent.has_original(settings, email, att),
                    "blocked_type": suffix not in DOWNLOADABLE,
                    "why_blocked": why_blocked(att.filename),
                    "search": states.get(att.id, "no_text"),
                    "no_text": no_text_said(att),
                    # A held email's file, on it or passed on by this one: named, not shown, opened or downloaded.
                    "locked": att.id in locked,
                    "unchecked": unchecked,
                    # What a calendar file too long to put on the calendar whole left out.
                    "left_out": calendar_events.left_out(att, dated) if att.id not in locked else "",
                }
            )
        return cards

    def email_file(email_id: str, n: int):
        # A held file's page still answers (saying why it isn't shown); the file never downloads.
        return attachment_or_404(store, email_id, n, allow_locked=True)

    @app.get("/inbox/{email_id}/files/{n}", response_class=HTMLResponse)
    def file_page(request: Request, email_id: str, n: int, q: str = "", at: str = ""):
        email, att = email_file(email_id, n)
        locked = fraud.why_file_locked(store, email, att)
        # A held email's files are not shown, not even their text, as in the workspace.
        text = "" if locked or why_unreadable(att) else att.extracted_text or ""
        parts = documents.split_parts(text) if text.strip() else []
        query = q.strip()[:120]
        target, marked = documents.locate(parts, at) or (None, "")
        kept = agent.has_original(settings, email, att)
        seen = att.filename if locked else agent.seen_name(settings, email, att)  # a held file isn't looked inside
        empty = why_unreadable(att) == EMPTY  # nothing to open, nor for a model to look at
        return render(
            request,
            "file.html",
            # Finding in a file and an answer's source go by its text, so the page shows that instead then.
            look=drawn(email, att) if not locked and kept and email.source != "chat" else "",
            page="inbox",
            email=email,
            att=att,
            n=n,
            kind=agent.file_kind(att),
            no_text=no_text_said(att),
            parts=parts,
            found=documents.find_in_parts(parts, query),
            in_part=documents.read_in_part(text),
            q=query,
            target=target,
            marked=marked,
            locked=locked,
            locked_copy=locked and not fraud.attachments_locked(email),
            waits=bool(locked) and not fraud.attachments_locked(email) and fraud.not_checked_yet(store, email),
            downloadable=Path(seen).suffix.lower() in DOWNLOADABLE and kept,
            viewable=not locked and Path(seen).suffix.lower() in agent.VIEWABLE and kept and not empty,
            search="" if email.source == "chat" else semantic.file_states(store, settings, email).get(att.id, "no_text"),
            readings=[] if locked else vision.side_by_side(store.page_readings(att.id, att.sha256)),
            vision_offer=vision.offer(store, settings, email, att) if vision.readable_file(att.filename) and not locked and not empty else None,
            status_code=403 if locked else 200,
        )

    @app.post("/inbox/{email_id}/index")
    def index_email(email_id: str):
        email = store.get_email(email_id)
        if not email:
            raise HTTPException(status_code=404, detail="Message not found")
        if not semantic.embedding_model(settings):
            notice = "index-off"
        else:
            notice = "index-failed" if semantic.index_mail(store, settings, emails=[email]) < 0 else "indexed"
        return RedirectResponse(f"/inbox/{email_id}?notice={notice}#files", status_code=303)

    def original_or_refuse(email, att, allowed) -> Path | bytes:
        """The file as it arrived: where it is kept, or its bytes when it is kept inside a zip."""
        if why := fraud.why_file_locked(store, email, att):
            raise HTTPException(status_code=403, detail=why)
        found = agent.original_file(settings, email, att) or agent.original_data(settings, email, att)
        name = agent.seen_name(settings, email, att)
        if Path(name).suffix.lower() not in allowed:
            raise HTTPException(status_code=403, detail="This kind of file only opens from Outlook.")
        if found is None:
            raise HTTPException(status_code=404, detail="The original file wasn't kept for this email.")
        return found, name

    def send_original(found: Path | bytes, name: str, *, media_type: str, how: str, headers: dict[str, str]) -> Response:
        if isinstance(found, Path):
            return FileResponse(found, media_type=media_type, content_disposition_type=how, filename=name, headers=headers)
        # The name as FileResponse writes it: any name as it is, one with letters past ASCII in UTF-8.
        plain = quote(name)
        said = f'filename="{name}"' if plain == name else f"filename*=utf-8''{plain}"
        return Response(found, media_type=media_type, headers={**headers, "Content-Disposition": f"{how}; {said}"})

    @app.get("/inbox/{email_id}/files/{n}/view")
    def file_view(email_id: str, n: int):
        """The original PDF or picture shown in the browser; a citation adds #page=N to open at the page."""
        email, att = email_file(email_id, n)
        found, name = original_or_refuse(email, att, agent.VIEWABLE)
        return send_original(
            found,
            name,
            media_type=agent.VIEWABLE[Path(name).suffix.lower()],
            how="inline",
            # Shown inside CloseDesk's own Preview tab, and in no other site's page.
            headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "frame-ancestors 'self'", "X-Frame-Options": "SAMEORIGIN"},
        )

    @app.get("/inbox/{email_id}/files/{n}/vision")
    def file_vision(email_id: str, n: int):
        email, att = email_file(email_id, n)
        return JSONResponse(vision.offer(store, settings, email, att))

    @app.post("/inbox/{email_id}/files/{n}/vision")
    def file_vision_read(request: Request, email_id: str, n: int, again: int = 0):
        """Read the file's pages that need it (``again``: every one of them, a second time) in the background."""
        require_page(request)
        email, att = email_file(email_id, n)
        reply, status = vision.start(store, settings, job, email, att, n, again=bool(again))
        return JSONResponse(reply, status_code=status)

    @app.get("/inbox/{email_id}/files/{n}/download")
    def file_download(email_id: str, n: int):
        email, att = email_file(email_id, n)
        found, name = original_or_refuse(email, att, DOWNLOADABLE)
        return send_original(
            found,
            name,
            media_type="application/octet-stream",
            how="attachment",
            headers={"X-Content-Type-Options": "nosniff"},
        )

    @app.post("/inbox/{email_id}/findings/clear")
    def findings_clear(email_id: str):
        with service_errors():
            notice, undo = services.clear_findings(store, email_id)
        return RedirectResponse(f"/inbox/{email_id}?notice={notice}&take={quote(email_id, safe='')}&which={undo}#notes", status_code=303)

    @app.post("/inbox/{email_id}/findings/restore")
    def findings_restore(email_id: str, token: str = Form("")):
        try:
            with service_errors():
                notice = services.restore_findings(store, email_id, token)
        except Invalid as refused:
            notice = refused.notice
        return RedirectResponse(f"/inbox/{email_id}?notice={notice}#notes", status_code=303)

    @app.post("/inbox/{email_id}/fraud")
    def fraud_verdict(email_id: str, choice: str = Form(...), note: str = Form(""), release: str = Form("")):
        try:
            with service_errors():
                notice = services.fraud_verdict(store, settings, email_id, choice, note, now=board_now(), job=job, asked=release == "1")
        except Invalid as refused:
            notice = refused.notice
        return RedirectResponse(f"/inbox/{email_id}?notice={notice}#fraud", status_code=303)

    @app.get("/fraud", response_class=HTMLResponse)
    def fraud_page(request: Request, page: int = 1):
        flagged_counts = store.flagged_counts()
        pages = page_links(request, page, flagged_counts["all"], 200)
        entries = store.trust_entries()
        weights = fraud.learned_weights(store)
        return render(
            request,
            "fraud.html",
            page="fraud",
            frees={(row["kind"], row["value"]) for row in entries if row["verdict"] == "fraud" and services.held_from(store, row["kind"], row["value"])},
            # Trusting one of these can let held mail go, so the page asks first.
            held_domains=" ".join(sorted({fraud.domain_of((email.sender_email or "").lower()) for email in store.list_emails(held=True, limit=1000, brief=True)})),
            configured=settings.trusted_domain_list,
            domains=[row for row in entries if row["kind"] == "domain"],
            senders=[row for row in entries if row["kind"] == "sender"],
            suggestions=fraud.suggested_domains(store, settings),
            weights=[
                {"key": key, "label": fraud.LABELS.get(key, key), "points": fraud.POINTS[key], "weight": weights.get(key, 1.0)}
                for key in sorted((item for item in fraud.POINTS if item in fraud.LEARNABLE), key=lambda item: -fraud.POINTS[item])
            ],
            flagged=fraud.flagged(store, limit=pages["page_size"], offset=pages["offset"]),
            flagged_counts=flagged_counts,
            checking=fraud.not_all_checked(store),
            **pages,
            log=store.fraud_log(limit=60),
            high_at=fraud.HIGH_AT,
            caution_at=fraud.CAUTION_AT,
        )

    @app.post("/fraud/domain")
    def fraud_domain(domain: str = Form(...), verdict: str = Form("safe"), note: str = Form(""), release: str = Form("")):
        try:
            going = services.trust_domain(store, settings, domain, "fraud" if verdict == "fraud" else "safe", note=note, now=board_now(), job=job, asked=release == "1")
        except Invalid as refused:
            return RedirectResponse(f"/fraud?notice={refused.notice}", status_code=303)
        except ValueError as exc:
            notice = "fraud-freemail" if "free email" in str(exc) else "domain-invalid"
            return RedirectResponse(f"/fraud?notice={notice}", status_code=303)
        return RedirectResponse(f"/fraud?notice={'trust-reported' if verdict == 'fraud' else 'trust-added'}{going}", status_code=303)

    def name_removed(kind: str, value: str, release: str) -> RedirectResponse:
        try:
            going, undo = services.remove_trust(store, settings, kind, value, now=board_now(), job=job, asked=release == "1")
        except Invalid as refused:
            return RedirectResponse(f"/fraud?notice={refused.notice}", status_code=303)
        except ValueError:
            return RedirectResponse("/fraud?notice=domain-invalid", status_code=303)
        return RedirectResponse(f"/fraud?notice=trust-removed{going}&take={undo}", status_code=303)

    @app.post("/fraud/domain/remove")
    def fraud_domain_remove(domain: str = Form(...), release: str = Form("")):
        return name_removed("domain", domain, release)

    @app.post("/fraud/sender/remove")
    def fraud_sender_remove(sender: str = Form(...), release: str = Form("")):
        return name_removed("sender", sender, release)

    @app.post("/fraud/trust/restore")
    def fraud_trust_restore(token: str = Form(""), release: str = Form("")):
        try:
            going = services.restore_trust(store, settings, token, now=board_now(), job=job, asked=release == "1")
        except Invalid as refused:
            return RedirectResponse(f"/fraud?notice={refused.notice}", status_code=303)
        return RedirectResponse(f"/fraud?notice=trust-back{going}", status_code=303)

    @app.get("/fraud/log.csv")
    def fraud_log_csv():
        return Response(
            content=fraud.log_csv(store).encode("utf-8-sig"),  # with the mark that says it is UTF-8, for Excel (bills.csv)
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=closedesk-fraud-log.csv"},
        )

    def original_path(email) -> Path | None:
        return links.filed_file(settings, email.source_path)

    @app.get("/inbox/{email_id}/preview", response_class=HTMLResponse)
    def email_preview(request: Request, email_id: str, next: str = "/"):
        email = store.get_email(email_id)
        if not email:
            return HTMLResponse("<p class='muted'>This email is no longer here.</p>", status_code=404)
        shown = open_email.Page(store, settings, email, board_date())
        email, part = shown.email, shown.part
        on_hold.refresh(store, settings)
        left = part(lambda: bills.left_to_pay(store, settings.tz, [email]).get(email.id))
        return render(
            request,
            "_preview.html",
            email=email,
            tasks=on_hold.titled(store, email.actions),
            copied=part(lambda: bills.copies(store, settings, board_date(), email.actions), {}),
            known=part(lambda: payment_questions.known(store, settings, email, board_date())),
            copy=part(lambda: same_bill.view(store, settings, email, board_date())),
            sent_to=open_email.sent_to(email),
            summary=part(lambda: open_email.summary(email, left), ""),
            in_short=part(lambda: open_email.in_short(email, board_date(), left), ""),
            long=open_email.is_long(email.body_text or ""),
            coding=part(lambda: services.coding_of(store, email)),
            codebook=cost_codes.load(settings),
            back=_local_path(next, "/"),
            lesson=part(lambda: learn.lesson_view(store, email)),
            done=store.is_done(email.id),
            has_original=original_path(email) is not None,
            original_downloads=original_downloads(original_path(email)),
            original_locked=part(lambda: fraud.why_original_locked(store, email), fraud.LOCKED_NOT_KNOWN),
            files=part(lambda: file_cards(email), []),
            locked=fraud.attachments_locked(email),
            page_note=shown.note,
        )

    @app.post("/files-not-read/ok")
    def files_not_read_ok(to: str = Form("")):
        """The files that couldn't be read have been seen: they go from Today, and stay in their folder."""
        unread_files.ok(store, to)
        return RedirectResponse("/?notice=files-seen", status_code=303)

    @app.post("/drop-folder/open")
    def drop_folder_open(request: Request):
        """Open the drop folder on the computer running CloseDesk, to drag mail into."""
        return open_folder(request, settings.inbox_incoming, "Opened the drop folder. What you put into it is read within a minute, or at once when you click Process new mail.")

    @app.post("/files-not-read/open")
    def files_not_read_open(request: Request):
        """Open the folder they are kept in, on the computer running CloseDesk."""
        return open_folder(request, settings.inbox_failed, "Opened the folder.")

    def open_folder(request: Request, folder: Path, opened: str) -> JSONResponse:
        require_page(request)
        if request.client and request.client.host not in LOCAL_CLIENTS:
            raise HTTPException(status_code=403, detail="Folders open on the computer running CloseDesk only.")
        try:
            folder.mkdir(parents=True, exist_ok=True)
            waiting = open_file(folder)
        except OSError:
            return JSONResponse({"ok": False, "message": f"The folder didn't open. It is {folder}."})
        return JSONResponse({"ok": True, "message": STILL_WAITING if waiting else opened})

    @app.post("/inbox/{email_id}/open")
    def open_original(request: Request, email_id: str):
        require_page(request)
        if request.client and request.client.host not in LOCAL_CLIENTS:
            raise HTTPException(status_code=403, detail="Files open on the computer running CloseDesk only.")
        email = store.get_email(email_id)
        if not email:
            raise HTTPException(status_code=404, detail="Message not found")
        if why := fraud.why_original_locked(store, email):
            return JSONResponse({"ok": False, "message": why}, status_code=403)
        download = f"/inbox/{email_id}/original"
        path = original_path(email)
        if path is None:
            return JSONResponse(
                {"ok": False, "download": download, "message": "No original file for this email, so here is a copy to open."}
            )
        if path.suffix.lower() not in MAIL_FILES | DOWNLOADABLE:
            # A file dropped loose in the inbox, of a kind that doesn't download: it was never in Outlook.
            return JSONResponse(
                {"ok": False, "message": f"This came in as a {path.suffix or 'plain'} file, which CloseDesk doesn't open "
                 f"or download. Open it from {path.parent} on this computer."}
            )
        if path.suffix.lower() not in MAIL_FILES:
            return JSONResponse(
                {"ok": False, "download": download, "message": f"This came in as a {path.suffix or 'plain'} file, so it downloads instead of opening."}
            )
        try:
            waiting = open_file(path)
        except OSError:
            return JSONResponse(
                {"ok": False, "download": download,
                 "message": "Couldn't open it with a mail app on this computer, so a copy is downloading instead."}
            )
        return JSONResponse({"ok": True, "message": STILL_WAITING if waiting else f"Opening {path.name} in your mail app."})

    @app.get("/inbox/{email_id}/original")
    def download_original(email_id: str):
        email = store.get_email(email_id)
        if not email:
            raise HTTPException(status_code=404, detail="Message not found")
        # Held as possible fraud, with files or without: in a mail app its links would work.
        if why := fraud.why_original_locked(store, email):
            raise HTTPException(status_code=403, detail=why)
        path = original_path(email)
        if path is not None:
            # A file dropped loose in the inbox is its own original; the attachment rule applies to it too.
            if not original_downloads(path):
                raise HTTPException(
                    status_code=403,
                    detail=f"This came in as a {path.suffix or 'plain'} file, which CloseDesk doesn't download. "
                    "Open it from the inbox's processed folder on the computer running CloseDesk.",
                )
            return FileResponse(path, filename=path.name, headers={"X-Content-Type-Options": "nosniff"})
        return Response(
            content=_rebuilt_eml(email),
            media_type="message/rfc822",
            headers={"Content-Disposition": f'attachment; filename="{_ascii_name(email.subject)}.eml"'},
        )

    @app.post("/inbox/{email_id}/draft")
    async def draft(request: Request, email_id: str):
        require_page(request)
        email = store.get_email(email_id)
        if not email:
            raise HTTPException(status_code=404, detail="Message not found")
        data = await json_body(request)
        instructions = str(data.get("instructions") or "")[:300]
        if data.get("about") == "statement":
            with service_errors(invalid=409):
                return JSONResponse(await run_in_threadpool(statements.ask, store, settings, email, board_date()))
        with doing(work, "reply"):
            return JSONResponse(await run_in_threadpool(draft_reply, settings, email, instructions=instructions, store=store, today=board_date()))

    # The answers being written now. A page that opens one of their conversations (another tab, or the page loaded
    # again) shows that it is, and the answer once it is there.
    writing = app.state.answers = answers.Answers(lambda key, text, data: save_answer(key, text, data), work)

    def model_state() -> str:
        """How the local model is, as GET /api/setup/model says; "" when it couldn't be told."""
        try:
            return str(app.state.model_ready.view()["state"])
        except Exception as exc:
            logging.getLogger(__name__).warning("The model's state couldn't be told: %s", type(exc).__name__)
            return ""

    def save_answer(key: str, text: str, data: dict) -> dict | None:
        """Keeps an answer. What the page is told besides: that its question waits, when the model went away with it."""
        if waiting.waits(key):  # the full answer to a question that waited
            waiting.save(key, text, data)
            return None
        kept, told = data.get("waiting"), None
        if kept is None and not text.endswith(answers.STOPPED) and waiting_questions.model_failed(data) and data.get("asked") and model_state() and not waiting.model_there():
            kept = data["asked"]  # the model went away with it: the whole of it comes later
            told = {"type": "waiting", "id": kept["id"]}
            text = waiting_questions.said_plainly(text)
        data = {name: value for name, value in data.items() if name not in ("asked", "waiting", "part")}
        store.add_chat_turn(key, "assistant", text, {**data, "waiting": kept} if kept else data)
        if kept:
            waiting.add(key, kept)
        return told

    def answer_late(token: str, turn: dict) -> answers.Answer | None:
        """Begins the full answer to a question that waited, from the mail as it is now. The day, the conversation above
        it and its files are those it was asked with."""
        chat_id, kept = turn["chat_id"], turn["waiting"]
        saved = store.chat_turns(chat_id)
        place = next((n for n, one in enumerate(saved) if (one.get("waiting") or {}).get("id") == token), None)
        if place is None:
            return None
        about = kept.get("about") or ([kept["email_id"]] if kept.get("email_id") else [])
        if about and not store.get_emails(about):
            waiting.give_up(token, waiting_questions.EMAIL_GONE, again=False)
            return None
        answer = writing.begin(token, late=True)
        try:
            above = saved[max(0, place - 1)].get("again_of", max(0, place - 1))
            events = answer_events(chat_id, kept["question"], saved[:above], kept.get("email_id") or None, asked=kept)
        except BaseException:
            writing.drop(answer)
            raise
        writing.write(answer, {"type": "chat", "id": chat_id, "title": ""}, events)
        return answer

    waiting = app.state.waiting = waiting_questions.Waiting(store, settings, model_state, answer_late)

    def looked_up(events, kept: dict):
        """A question asked while the model isn't there: what can be looked up, at once, and whether the rest waits."""
        part = False
        for event in events:
            if event.get("type") == "sources":
                part = bool(event.pop("part", False))
                if (about := event.pop("about", None)) and kept:
                    kept = {**kept, "about": about}
            if event.get("type") == "delta":
                event = {**event, "text": waiting_questions.said_plainly(event["text"])}
            if event.get("type") == "done" and part and kept:
                if waiting.checking():  # a model that runs isn't asked either, and why is said
                    yield {"type": "mode", "mode": "lookup", "note": f"{fraud.MODEL_WAITS} This answer comes from looking things up."}
                yield {"type": "waiting", "id": kept["id"], "kept": kept}
            yield event

    def answer_events(chat_id: str, question: str, saved: list[dict], email_id: str | None, *, asked: dict | None = None, model: str = "", had_files: bool = True, again: bool = False):
        """What an answer needs, gathered now, and the function that then writes it. ``saved``: the conversation before
        the question. ``asked``: what was kept of one that waited (``Waiting.new``). ``model``: whether the model is there
        (``Waiting.now``), "" to find out. ``again``: "Try again" under an earlier answer; ``had_files``: whether that
        one read the files added to the chat."""
        drew_on: list[str] = []  # what the earlier answers the model is given were written from
        history = chats.history_for_model(store, saved, drew_on=drew_on)
        uploads = chats.chat_mail(store, chat_id, only=asked.get("files") if asked else None)
        past = chats.past_context(store, question, exclude=chat_id, drew_on=drew_on)
        if asked:
            before = asked.get("before") or []
        else:
            before = chats.last_cited(saved)
            if uploads is not None and had_files and not any(card.get("chat") for turn in saved[-1:] for card in turn.get("sources") or []):
                before = []  # files added since the last answer: the question is about those
        as_of = date.fromisoformat(asked["day"]) if asked and asked.get("day") else board_date()
        now = services.digest_now(store, settings, as_of)
        without = model in ("waits", "never")
        kept = waiting.new(question, email_id, before, day=as_of.isoformat(), files=chats.files_now(store, chat_id)) if model in ("waits", "ready") else {}

        def events():
            with store.kept_open():  # in the thread that writes it, from its first question to the last
                if model == "ready":
                    yield {"type": "asked", "kept": kept}
                written = answer_stream(
                    store,
                    settings.model_copy(update={"llm": False}) if without else settings,
                    question,
                    history=history,
                    email_id=email_id,
                    focus=now["focus"],
                    more=more_said(now),
                    today=as_of.isoformat(),
                    uploads=uploads,
                    past=past,
                    before=before,
                    only=asked["about"] if asked and asked.get("about") and asked["about"] != [email_id] else None,
                    earlier=[(turn["text"], chats.last_cited(saved[:place])) for place, turn in enumerate(saved) if turn["role"] == "user"],
                    drew_on=drew_on,
                    **({"asked_again": True} if again else {}),
                )
                yield from looked_up(written, kept if model == "waits" else {}) if without else written

        return events

    def start_answer(data: dict, question: str) -> answers.Answer:
        """Saves the question and gathers what its answer needs, then starts writing it."""
        chat_id = str(data.get("chat_id") or "")
        if not chats.valid_id(chat_id):
            chat_id = chats.new_id()
        answer = writing.begin(chat_id, str(data.get("ask") or "")[:64])
        try:
            store.create_chat(chat_id)
            saved = store.chat_turns(chat_id)
            if not saved:
                store.touch_chat(chat_id, title=chats.title_for(question))
            # With the email it is about ("" for all mail), so that "Try again" asks about the same one later too, and
            # with the place it was first asked at, when it is asked again.
            again = chats.asked_in_place(saved, question, data.get("again"))
            store.add_chat_turn(chat_id, "user", question, {"email_id": str(data.get("email_id") or ""), **({} if again is None else {"again_of": again})})
            had_files = again is None or any(card.get("chat") for turn in saved[again + 1 : again + 2] for card in turn.get("sources") or [])
            events = answer_events(chat_id, question, saved[:again], str(data.get("email_id") or "") or None, model=waiting.now(), had_files=had_files, again=again is not None)
            first = {"type": "chat", "id": chat_id, "title": (store.chat(chat_id) or {}).get("title", "")}
        except BaseException:
            writing.drop(answer)
            raise

        writing.write(answer, first, events)
        return answer

    @app.post("/chat")
    async def chat(request: Request):
        require_page(request)
        data = await json_body(request)
        question = str(data.get("message") or "").strip()
        if not question:
            raise HTTPException(status_code=400, detail="Ask a question first.")
        if len(question) > MAX_QUESTION:  # the chat's box says so before it sends
            raise HTTPException(status_code=400, detail=f"That is {len(question):,} characters, and a question can have {MAX_QUESTION:,}. Nothing was sent.")
        try:
            # The database and today's list take a moment: in a worker thread, so other pages aren't held up.
            answer = await run_in_threadpool(start_answer, data, question)
        except answers.Busy as busy:
            raise HTTPException(status_code=409, detail=str(busy)) from None
        # The page going away only stops this reading: the answer is written to its end (answers.py).
        return StreamingResponse(
            answer.lines(lambda: writing.stop(answer.chat_id)), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"}
        )

    @app.post("/chat/stop")
    async def chat_stop(request: Request):
        """The chat's Stop: ends the answer to the page's own question ``ask``, or the one being written in a
        conversation (asked in another window, or before the page was loaded again)."""
        require_page(request)
        data = await json_body(request)
        chat_id, ask = str(data.get("chat_id") or ""), str(data.get("ask") or "")[:64]
        return JSONResponse({"stopped": await run_in_threadpool(writing.stop, chat_id, ask)})

    @app.post("/chat/waiting/stop")
    def chat_waiting_stop(request: Request, data: dict = Depends(json_body)):
        """The chat's "Don't wait": the question isn't given to the model any more, and what was looked up stays."""
        require_page(request)
        return JSONResponse({"stopped": waiting.drop(str(data.get("id") or "")[:64])})

    @app.post("/chat/waiting/told")
    def chat_waiting_told(request: Request, data: dict = Depends(json_body)):
        """A page showed the full answer that came, or said that it did: no other page has to."""
        require_page(request)
        return JSONResponse({"told": waiting.told(str(data.get("id") or "")[:64])})

    @app.post("/chat/wait")
    def chat_wait(request: Request, data: dict = Depends(json_body)):
        """The chat's "Save and ask again": how long to wait for this model from now on, in minutes (1 to 120). The page
        then asks the question again."""
        require_page(request)
        model = str(data.get("model") or "").strip()[:200]
        try:
            minutes = model_fit.parse_minutes(data.get("minutes"))
            model_fit.set_wait(store, model, minutes)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        said = model_fit.minutes_said(minutes * 60)
        return JSONResponse({"ok": True, "seconds": minutes * 60, "message": f"Saved: CloseDesk waits up to {said} for {model}."})

    @app.post("/chat/step-back")
    def chat_step_back(request: Request, data: dict = Depends(json_body)):
        """The chat's "Reload and ask again" after the model ran out of memory: LM Studio loads it again with the
        smaller context offered. The page then asks the question again."""
        require_page(request)
        try:
            said = local_llm.step_back_asked(settings, data)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        except local_llm.StepBackRefused as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        chat_id = str(data.get("chat_id") or "")
        if chats.valid_id(chat_id) and store.chat(chat_id) is not None:
            store.close_step_backs(chat_id)  # done: not offered again with the conversation
        return JSONResponse({"ok": True, "message": said})

    @app.get("/chats")
    def chat_list(q: str = "", limit: int = 100):
        """The past conversations, the newest ``limit`` of them, and how many there are (``total``)."""
        rows = chats.search(store, q[:100])
        return JSONResponse({"chats": rows[: max(1, limit)], "total": len(rows)})

    @app.post("/chats")
    def chat_new(request: Request):
        require_page(request)
        chat_id = chats.new_id()
        store.create_chat(chat_id)
        return JSONResponse({"id": chat_id})

    def known_chat(chat_id: str) -> dict:
        found = store.chat(chat_id) if chats.valid_id(chat_id) else None
        if found is None:
            raise HTTPException(status_code=404, detail="That conversation isn't saved here.")
        return found

    def waiting_states(turns: list[dict]) -> dict[int, str]:
        """How each of these turns' waiting questions stands, by the turn's place."""
        tokens = {place: (turn.get("waiting") or {}).get("id") for place, turn in enumerate(turns)}
        return {place: waiting.state_of(token) for place, token in tokens.items() if token}

    @app.get("/chats/{chat_id}")
    def chat_show(chat_id: str):
        found = known_chat(chat_id)
        # Asked before the turns are read: an answer that ends in between is among them, not still to come.
        being_answered = writing.writing(chat_id)
        turns = chats.shown_turns(store, chat_id)
        states = waiting_states(turns)
        if any(state == "over" and not turns[place]["waiting"].get("over") for place, state in states.items()):
            turns = chats.shown_turns(store, chat_id)  # answered since they were read
            states = waiting_states(turns)
        for place, state in states.items():
            kept = turns[place]["waiting"]
            if state == "over" and being_answered and not kept.get("over"):
                state = "waiting"  # saved this moment
            turns[place]["waiting"] = {"id": kept["id"], "state": state, "email_id": kept.get("email_id") or None,
                                       **({"why": kept.get("why", ""), "again": kept.get("again", True)} if state == "over" else {})}
        return JSONResponse(
            {**found, "turns": turns, "files": chats.file_cards(store, chat_id), "answering": being_answered}
        )

    @app.post("/chats/{chat_id}/step-back-closed")
    def chat_step_back_closed(request: Request, chat_id: str):
        """The chat's "Keep as is": the offer to reload the model smaller is put away for good in this conversation."""
        require_page(request)
        known_chat(chat_id)
        store.close_step_backs(chat_id)
        return JSONResponse({"ok": True})

    @app.post("/chats/{chat_id}/delete")
    def chat_delete(request: Request, chat_id: str):
        require_page(request)
        known_chat(chat_id)
        writing.stop(chat_id, keep=False)
        waiting.forget_chat(chat_id)
        chats.delete(store, settings, chat_id)
        return JSONResponse({"ok": True})

    @app.post("/chats/{chat_id}/files")
    async def chat_add_files(request: Request, chat_id: str, files: list[UploadFile] = File(...)):
        require_page(request)
        known_chat(chat_id)
        problems = []
        together: set[str] = set()
        replaced: list[str] = []
        with doing(work, "file"):
            for upload in files[: chats.MAX_FILES]:
                data = await upload.read(chats.MAX_UPLOAD_BYTES + 1)
                # A browser sends a quote or a line break in a file's name as %22, %0D or %0A.
                name = re.sub("%(22|0D|0A)", lambda sent: chr(int(sent[1], 16)), upload.filename or "file")
                try:
                    row = await run_in_threadpool(
                        chats.add_file, store, settings, chat_id, name, upload.content_type or "", data, together=together
                    )
                    together.add(row["filename"])
                    if row["replaced"]:
                        replaced.append(row["filename"])
                except ValueError as exc:
                    problems.append(str(exc))
                except Exception as exc:  # a damaged file is reported, the others still go in
                    why = trouble.said(exc, settings.data_dir)
                    if not why and isinstance(exc, PermissionError):
                        why = "CloseDesk isn't allowed to save it in its data folder. Check that the folder isn't read-only, then add it again."
                    problems.append(f"{name} wasn't added. {why}" if why else f"{name}: couldn't be read ({type(exc).__name__}).")
        for upload in files[chats.MAX_FILES :]:
            problems.append(f"{upload.filename or 'file'} wasn't added: up to {chats.MAX_FILES} files can be added at once.")
        notes = [f"{name} replaced the file of that name you added before. To keep both, add it again under another name." for name in replaced]
        return JSONResponse({"files": chats.file_cards(store, chat_id), "problems": problems, "notes": notes})

    @app.post("/chats/{chat_id}/files/{n}/delete")
    def chat_remove_file(request: Request, chat_id: str, n: int):
        require_page(request)
        known_chat(chat_id)
        rows = store.chat_files(chat_id)
        if not 1 <= n <= len(rows):
            raise HTTPException(status_code=404, detail="No such file in this conversation")
        undo = chats.remove_file(store, settings, chat_id, rows[n - 1]["filename"])
        return JSONResponse({"files": chats.file_cards(store, chat_id), "undo": undo})

    @app.post("/chats/{chat_id}/files/restore")
    def chat_restore_file(request: Request, chat_id: str, data: dict = Depends(json_body)):
        require_page(request)
        known_chat(chat_id)
        try:
            chats.restore_file(store, settings, chat_id, str(data.get("undo") or ""))
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return JSONResponse({"files": chats.file_cards(store, chat_id)})

    @app.get("/chat/window", response_class=HTMLResponse)
    def chat_window(request: Request, email: str = ""):
        # The email that was open where the chat was popped out: "it" in a question is still that one.
        return render(request, "chat_window.html", page="chat", email=store.get_email(email) if email else None)

    @app.post("/inbox/{email_id}/correct")
    def correct_category(email_id: str, category: str = Form(...), reason: str = Form(""), next: str = Form(""), release: str = Form("")):
        fallback = f"/inbox/{email_id}"
        with service_errors(invalid=400, back=lambda why: _with_notice(next, fallback, why, "correct")):
            notice = services.correct_category(store, settings, email_id, category, reason, now=board_now(), release=release == "1")
        return RedirectResponse(_with_notice(next, fallback, notice), status_code=303)

    @app.post("/lessons/{correction_id}/forget")
    def forget_lesson(correction_id: str, next: str = Form("/settings#teaching"), release: str = Form("")):
        notice = "lesson-forgotten"
        try:
            services.forget_lesson(store, settings, correction_id, asked=release == "1")
        except Missing:
            pass  # gone already, which is what was asked
        except Invalid as exc:
            notice = exc.notice
        return RedirectResponse(_with_notice(next, "/settings#teaching", notice), status_code=303)

    @app.post("/inbox/{email_id}/coding/confirm")
    def confirm_coding(email_id: str, shown: list[str] = Form(default=[]), next: str = Form("")):
        return coding_change(email_id, next, None, shown)

    @app.post("/inbox/{email_id}/coding/revise")
    def revise_coding(email_id: str, codes: list[str] = Form(default=[]), next: str = Form("")):
        return coding_change(email_id, next, codes)

    def coding_change(email_id: str, next: str, codes: list[str] | None, shown: list[str] | None = None) -> RedirectResponse:
        def back(notice: str) -> str:
            return _with_notice(next, f"/inbox/{email_id}", notice, "coding")

        with service_errors(invalid=400, back=back):
            notice = services.code_invoice(store, settings, email_id, codes, shown=shown)
        return RedirectResponse(back(notice), status_code=303)

    @app.post("/inbox/{email_id}/statement")
    def statement_have(email_id: str, number: str = Form(""), undo: str = Form("")):
        """"We have it" on an invoice of a vendor's statement (statements.py), or its Undo."""
        def back(notice: str) -> str:
            return _with_notice(f"/inbox/{email_id}", "/", notice, "statement")

        email = store.get_email(email_id)
        if not email:
            raise SentBack(404, "Message not found", _with_notice("/", "/", "mail-gone"))
        try:
            statements.have(store, settings, email, number[:80], not undo, board_date())
        except Invalid as exc:
            raise SentBack(400, str(exc), back("statement-refused")) from None
        return RedirectResponse(back("statement-have-not" if undo else "statement-have"), status_code=303)

    @app.get("/coding", response_class=HTMLResponse)
    def coding_page(request: Request, status: str = "review", q: str = "", page: int = 1):
        size, page = 200, max(1, min(page, 100_000))  # a longer number than the database takes is past the last page too
        status, rows, total = services.coding_rows(store, settings, status, q, limit=size, offset=(page - 1) * size)
        pages = page_links(request, page, total, size)
        if total and not rows:
            rows = services.coding_rows(store, settings, status, q, limit=size, offset=pages["offset"])[1]
        return render(
            request,
            "coding.html",
            page="coding",
            rows=rows,
            copied=bills.copies_by_email(store, settings, board_date()),
            status=status,
            coding_q=q,
            codebook=cost_codes.load(settings),
            workbook=str(cost_codes.workbook_path(settings)),
            coding_folder=str(settings.cost_codes_folder),
            **pages,
        )

    @app.get("/vendor/{key:path}", response_class=HTMLResponse)
    def vendor(request: Request, key: str):
        """All that is known of one vendor (vendor_page.py)."""
        on_hold.refresh(store, settings)  # which of its tasks enter another copy of a bill
        found = vendor_page.page(store, settings, key, board_date())
        if found is None:
            raise HTTPException(404, vendor_page.NOBODY)
        return render(request, "vendor.html", page="bills", v=found)

    @app.get("/bills", response_class=HTMLResponse)
    def bills_page(request: Request):
        today = board_date()
        found = bills.board(store, settings, today)
        compared = usual.attach_in_time(store, settings, [bill for group in found["groups"] for bill in group["bills"]], today)
        return render(request, "bills.html", page="bills", found=found, compared=compared, owed_to=bills.owed_to(found), lately=bills.lately(store, settings, today), warned=bills.WARNED, in_runs=pay_run.in_runs(store),
                      older=sort_again.older_said(store), cleared=len(services.old_bills_cleared(store, today)))

    @app.post("/bills/pay")
    def pay_mark(
        id: str = Form(""), bill: str = Form(""), state: str = Form(""), who: str = Form(""), day: str = Form(""), reason: str = Form(""),
        note: str = Form(""), pick: str = Form(""), next: str = Form("/bills"),
    ):
        """What the user says about paying one bill (``services.mark_paying``). ``pick`` is a bill chosen in a list: its
        email's id and its key."""
        if pick:
            id, _, bill = pick.rpartition(" ")
        anchor = "paying" if next.startswith("/inbox/") else ""
        with service_errors(invalid=400, back=lambda why: _with_notice(next, "/bills", why, anchor)):
            notice = services.mark_paying(store, settings, id, bill, state, board_date(), who=who, day=day, reason=reason, note_id=note)
        # On Bills to pay the answer takes the question, or the bill, from where it was: the page offers Undo. An email's
        # page has its own (_paying_panel.html).
        if state != "undo" and not next.startswith("/inbox/"):
            about = note if bill == "all" or state == "not" and note else id
            notice += f"&take={quote(about or id, safe='')}&which={quote(bill, safe='')}"
        return RedirectResponse(_with_notice(next, "/bills", notice, anchor), status_code=303)

    @app.post("/bills/{email_id}/mark")
    def mark_bill(email_id: str, bill: str = Form(""), mark: str = Form(""), copies: str = Form("")):
        """Done, Not a bill or Put back, on one row. ``copies``: put back with its other copies marked done, not an Undo."""
        notice = {"done": "bill-done", "not_bill": "bill-off"}.get(mark, "bill-back")
        with service_errors(invalid=400, back=lambda why: _with_notice("/bills", "/bills", why)):
            said = services.mark_bill(store, settings, email_id, bill, mark, board_date()) if mark or not copies else services.put_bill_back(store, settings, email_id, bill, board_date())
        along = f"&closed={said['tasks']}" if mark == "done" and said["tasks"] else ""
        if mark == "done" and said["email_done"] and store.call_left(email_id):  # as from the inbox (``mark_done``)
            along += "&call=1"
        return RedirectResponse(f"/bills?notice={notice}{along}", status_code=303)

    @app.post("/bills/old/done")
    def old_bills_done(undo: str = Form("")):
        """Mark the long past due bills done, or put back those marked so today (``undo``)."""
        if undo:
            back = services.undo_old_bills(store, settings, board_date())
            return RedirectResponse(f"/bills?notice={'bills-uncleared' if back else 'bills-nothing-back'}", status_code=303)
        today = board_date()
        services.keep_old_bills(store, services.clear_old_bills(store, settings, today), today)
        return RedirectResponse("/bills?notice=bills-cleared", status_code=303)

    @app.get("/bills.csv")
    def bills_csv():
        # With the mark that says it is UTF-8, so Excel shows "€" and "é" as they are.
        return Response(
            content="\ufeff" + bills.as_csv(bills.board(store, settings, board_date())),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=closedesk-bills.csv"},
        )

    def run_shown(n: int) -> dict:
        try:
            return pay_run.view(store, settings, board_date(), n)
        except services.Missing:
            raise HTTPException(status_code=404, detail="That payment run isn't here.") from None

    @app.get("/pay-run/{n}", response_class=HTMLResponse)
    def pay_run_print(request: Request, n: int):
        """A payment run on one page, to print or save for whoever approves it (pay_run.py)."""
        return templates.TemplateResponse(request, "pay_run.html", {"run": run_shown(n)}, headers={"Cache-Control": "no-store"})

    @app.get("/pay-run/{n}/list.csv")
    def pay_run_csv(n: int):
        return Response(
            content="\ufeff" + pay_run.as_csv(run_shown(n)),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f"attachment; filename=closedesk-payment-run-{n}.csv"},
        )

    @app.get("/month-end", response_class=HTMLResponse)
    def month_end_page(request: Request, month: str = Query("")):
        today = board_date()
        return render(request, "month_end.html", page="month-end", found=month_end.view(month_end.board(store, settings, today, month_end.month_of(month, today))))

    @app.post("/month-end/mark")
    def mark_month_end(month: str = Form(""), item: str = Form(""), tick: str = Form(""), note: str = Form(""), amount: str = Form(""), was: str = Form("")):
        """Tick ("1") or untick ("0") a row, or keep a note on it."""
        back = f"/month-end?{urlencode({'month': month})}"
        with service_errors(invalid=400, back=lambda why: _with_notice(back, "/month-end", why, month_end.place(item))):
            # "=" goes before the note the form started from, so that "no note" can be told from nothing sent.
            month_end.mark(store, settings, board_date(), month, item, ticked={"1": True, "0": False}.get(tick), note=None if tick else note, amount=amount, was=was[1:] if was.startswith("=") else None)
        return RedirectResponse(_with_notice(back, "/month-end", {"1": "month-ticked", "0": "month-unticked"}.get(tick, "month-noted"), month_end.place(item)), status_code=303)

    @app.get("/month-end.csv")
    def month_end_csv(month: str = Query("")):
        today = board_date()
        found = month_end.board(store, settings, today, month_end.month_of(month, today))
        return Response(
            content="\ufeff" + month_end.as_csv(found),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f"attachment; filename=closedesk-month-end-{found['month']}.csv"},
        )

    @app.post("/coding/check")
    def coding_check():
        cost_codes.ensure_workbook(settings)
        cost_codes.refresh(store, settings, force=True)
        return RedirectResponse("/coding?notice=coding-checked", status_code=303)

    @app.post("/coding/open")
    def coding_open(request: Request):
        require_page(request)
        if request.client and request.client.host not in LOCAL_CLIENTS:
            raise HTTPException(status_code=403, detail="Files open on the computer running CloseDesk only.")
        path = cost_codes.ensure_workbook(settings)
        try:
            waiting = open_file(path if path.exists() else settings.cost_codes_folder)
        except OSError:
            return JSONResponse({"ok": False, "message": f"Couldn't open it with an app on this computer. It is at {path}."})
        opening = f"Opening {path.name}. Save it when you're done; CloseDesk reads it again by itself."
        return JSONResponse({"ok": True, "message": STILL_WAITING if waiting else opening})

    @app.post("/process")
    def process():
        return RedirectResponse(f"/?notice={services.start_processing(store, settings, job)}", status_code=303)

    @app.get("/process/status")
    def process_status():
        # "closing": what closing CloseDesk now would cut off, as its window asks it ("" when nothing is under way).
        return JSONResponse({**job.snapshot(), "closing": under_way.close_question(under_way.going(app.state, own=True))})

    @app.post("/process/stop")
    def process_stop():
        notice = services.stop_processing(job)
        return RedirectResponse(f"/?notice={notice}" if notice else "/", status_code=303)

    @app.post("/folder/ingest")
    def folder_ingest():
        return process()

    @app.get("/actions", response_class=HTMLResponse)
    def actions_page(request: Request, status: str = "open"):
        status = status if status in ("open", "done", "all") else "open"
        today = board_date()
        statements.refresh(store, settings, wait=False)
        on_hold.refresh(store, settings)
        rows = store.list_actions(status=status if status != "all" else None)
        # Open tasks due before today, on every tab: the Done tab lists none of them.
        overdue = [action for action, _email in (rows if status == "open" else store.list_actions(status="open")) if action.late(today.isoformat())]
        return render(
            request,
            "actions.html",
            page="actions",
            rows=rows,
            copied=bills.copies(store, settings, today, [action for action, _email in rows]),
            status=status,
            overdue_count=len(overdue),
        )

    @app.post("/actions/{action_id}/complete")
    def complete_action(action_id: str, next: str = Query("/actions")):
        with service_errors(missing="Task not found", gone="task-gone", back=lambda why: _with_notice(next, "/actions", why)):
            did = services.set_task_status(store, settings, action_id, "done", board_date())
        # That its email was done with it, or why not, goes along for the page to say (app.js).
        too = "email" if did["closed"] else "held" if did["held"] and not did["left"] else "bill" if did["bill"] else "task"
        return RedirectResponse(_with_notice(next, "/actions", too, said="last"), status_code=303)

    @app.post("/actions/{action_id}/reopen")
    def reopen_action(action_id: str, next: str = Query("/actions?status=done")):
        with service_errors(missing="Task not found", gone="task-gone", back=lambda why: _with_notice(next, "/actions?status=done", why)):
            waits = services.set_task_status(store, settings, action_id, "open", board_date())["waits"]
        back = _with_notice(next, "/actions?status=done", "task-later") if waits else _with_notice(next, "/actions?status=done", "open", said="last")
        return RedirectResponse(back, status_code=303)

    @app.get("/attachments", response_class=HTMLResponse)
    def attachments_page(request: Request, type: str = "", page: int = 1):
        type_counts = store.attachment_type_counts()
        pages = page_links(request, page, type_counts.get(type, 0) if type else sum(type_counts.values()), 200)
        rows = store.attachment_previews(document_type=type or None, limit=pages["page_size"], offset=pages["offset"])
        fraud.hide_held_copies(store, rows)
        for row in rows:
            att = SimpleNamespace(**{**row, "extracted_text": row["extracted_text"] or ""})
            row["kind"] = agent.file_kind(att)
            if not row["held"] and not row.get("unchecked"):  # what its own page says in place of the text of a file that has none
                row["said"] = "" if att.extracted_text.strip() and not why_unreadable(att) else no_text_said(att)
                row["empty"] = why_unreadable(att) == EMPTY
        return render(
            request,
            "attachments.html",
            page="attachments",
            rows=rows,
            type_counts=type_counts,
            selected_type=type,
            **pages,
        )

    @app.get("/digest", response_class=HTMLResponse)
    def digest_page(request: Request, date: str = ""):
        as_of = board_date()
        with service_errors(missing=f"No digest saved for {date}"):
            view = services.digest_view(store, as_of, date)
        show_left(store, view, settings.tz)
        return render(
            request,
            "digest.html",
            page="digest",
            digest=view["row"],
            payload=view["payload"],
            history=view["saved"][:8],
            newer=view["newer"],
            older=view["older"],
            as_of=as_of.isoformat(),
            written=written_at((view["row"] or {}).get("generated_at", ""), settings.tz),
        )

    @app.get("/digest/{period}.html", response_class=HTMLResponse)
    def digest_print(period: str):
        try:
            view = services.digest_view(store, board_date(), period)
        except services.Missing:
            raise HTTPException(status_code=404, detail=f"No digest saved for {period}") from None
        show_left(store, view, settings.tz)
        row = view["row"]
        # In the colors chosen in Setup, as the other pages are, and in today's colors even when it was saved by an
        # earlier version; the file saved for printing keeps the standard ones.
        # An email held or cleared since says so here as it does on the Digest page.
        shown = page_to_show(row if view["payload"] is None else {**row, "payload": view["payload"]})
        return HTMLResponse(appearance.on_saved_page(shown, appearance.current(store)), headers={"Cache-Control": "no-store"})

    @app.get("/digests", response_class=HTMLResponse)
    def digests_page(request: Request, page: int = 1):
        pages = page_links(request, page, store.digest_count(), 100)
        rows = store.list_digests(limit=pages["page_size"], offset=pages["offset"])
        return render(request, "digests.html", page="digests", rows=rows, **pages)

    @app.post("/digest/rebuild")
    def digest_rebuild():
        services.write_digest(store, settings, board_date(), datetime.now(settings.tz))
        return RedirectResponse("/digest?notice=digest-written", status_code=303)

    # Why the last change of chat model in Setup didn't happen, shown with its notice.
    chat_switch = {"problem": ""}
    # What saving a smaller minimum context did to the model loaded in LM Studio, shown with its notice.
    context_change = {"said": ""}
    # Why the wait typed in Settings wasn't saved, shown with its notice.
    wait_problem = {"said": ""}
    # What Setup's "Reload with ..." did, or why it didn't, for the page it goes back to.
    step_back_said = {"said": ""}
    # What "Add the CloseDesk shortcut again" did, or why it couldn't, shown beside it.
    shortcut_said = {"said": "", "ok": True}

    @app.get("/settings", response_class=HTMLResponse)
    def settings_page(request: Request, recheck: int = 0):
        if recheck:
            semantic.forget_model()
        model = check_model(settings, use_cache=not recheck)
        return render(
            request,
            "settings.html",
            page="settings",
            text_sizes=appearance.TEXT_SIZES,
            model=model,
            llm_enabled=model.active,
            context_steps=[agent.context_capacity(tokens, settings.chat_max_tokens) for tokens in agent.CONTEXT_STEPS],
            context_step=nearest_step(settings.min_context_tokens),
            context_line=model_fit.context_line(settings, model),
            context_change=context_change["said"] if request.query_params.get("notice") == "context-reloaded" else "",
            ocr_engine=ocr.engine_name(),
            ocr_missing=ocr.missing_note(),
            models=model_roles.models_in_use(settings, status=model),
            lm_studio=app.state.model_ready.choices(),
            chat_choice=model_roles.chat_choices(settings, model),
            model_tip=model_choice.recommendation(settings, store, model),
            chat_problem=chat_switch["problem"] if request.query_params.get("notice") == "chat-model-failed" else "",
            model_fit=model_fit.describe(store, settings, model),
            wait_problem=wait_problem["said"] if request.query_params.get("notice") == "model-wait-refused" else "",
            step_back_said=step_back_said["said"] if request.query_params.get("notice") in ("step-back", "step-back-refused") else "",
            shortcut=shortcut.offer(),
            sort_again=sort_again.describe(store),
            lessons=learn.lessons_view(store),
            backup=backups.describe(store, settings),
            shortcut_said=shortcut_said if request.query_params.get("notice") == "shortcut" else None,
            vision_setup=vision_setup(model),
            table_finder=table_finder.describe(settings),
            search=semantic.coverage(store, settings),
            timezone_choice=settings.timezone,
            timezone_options=_timezone_options(settings.timezone),
            active_zone_name=zone_name(effective_timezone(settings.timezone)),
            active_offset=offset_label(settings.tz),
            active_daylight=on_daylight_time(settings.tz),
            now_local=now_words(settings.tz),
        )

    def _timezone_options(choice: str) -> list[dict]:
        now = datetime.now(timezone.utc)

        def option(value: str, zone: str, label: str) -> dict:
            info = ZoneInfo(zone)
            return {
                "value": value,
                "zone": zone,
                "label": label,
                "now": offset_label(info, now),
                "daylight": on_daylight_time(info, now),
            }

        computer = computer_timezone()
        rows = [option(AUTO, computer, f"This computer: {zone_option(computer, now)}")]
        rows.extend(option(name, name, label) for name, label in zone_choices(now, keep=choice))
        return rows

    @app.post("/settings/timezone")
    def save_timezone(zone: str = Form(...)):
        try:
            set_timezone(store, settings, zone)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return RedirectResponse("/settings?notice=timezone#timezone", status_code=303)

    def vision_setup(model) -> dict:
        # When it is off, still say which model would read pages, so the choice can be made before turning it on.
        on = settings if settings.vision_mode != "off" else settings.model_copy(update={"vision_mode": "auto"})
        reader = vision.reading_model(on)
        per_page = vision.seconds_per_page(store, on) if reader else None
        # A model chosen in Setup that LM Studio no longer has stays chosen (listed as gone) until another is.
        missing = settings.vision_model if settings.vision_model and settings.vision_model not in model.vision_models else ""
        return {
            "reachable": model.reachable,
            "by_default": bool(reader) and vision.trusted_reader(reader),
            "sees": bool(reader),
            "reader": reader,
            "reader_label": vision.reader_for(reader).label if reader else "",
            "chosen": settings.vision_model or "auto",
            "missing": missing,
            "choices": [*model.vision_models, *([missing] if missing else [])],
            # Some can look at pictures, and none is used: named, with why.
            "unused": "" if reader or missing else vision.why_unused(model.vision_models),
            "renderer": vision.can_render(),
            "mode": settings.vision_mode,
            "pages_read": store.vision_pages_read(),
            "speed": f"On this computer it reads a page in {vision.duration(per_page)}." if per_page else "",
        }

    @app.post("/settings/vision")
    def save_vision(mode: str = Form(...), model: str | None = Form(None)):
        try:
            vision.save_mode(settings, store, mode, model)
        except ValueError:
            return RedirectResponse("/settings#vision", status_code=303)
        return RedirectResponse("/settings?notice=vision-saved#vision", status_code=303)

    @app.post("/settings/table-finder")
    def save_table_finder(on: str = Form(...)):
        """Setup → Reading scans: the one yes that downloads the table finder, or its removal."""
        if on == "1":
            with doing(work, "table-finder"):
                notice = table_finder.turn_on(settings)
        else:
            notice = table_finder.turn_off(settings)
        return RedirectResponse(f"/settings?notice={notice}#table-finder", status_code=303)

    # What Setup's buttons do, shared by the classic forms and the workspace's Settings page. Each returns the
    # key of the notice that says what happened (see NOTICES).

    def switch_chat_model(model: str) -> str:
        if job.snapshot()["state"] == "running":
            return "chat-model-busy"
        chat_switch["problem"] = use_chat_model(settings, model)
        return "chat-model-failed" if chat_switch["problem"] else "chat-model"

    def start_indexing() -> str:
        if not semantic.embedding_model(settings):
            return "index-off"

        def run(progress):
            progress("indexing", 0, 0, "")
            indexed = semantic.index_mail(store, settings, on_progress=lambda i, n, _name: progress("indexing", i, n, ""))
            if indexed < 0:
                raise RuntimeError("the search model stopped answering. Check the model in Settings → Local model, then index again.")
            return {"kind": "index", "indexed": indexed}

        return "indexing" if job.start(run, about={"kind": "index"}) else "busy"

    def save_context_step(step: int) -> str:
        if not 0 <= step < len(agent.CONTEXT_STEPS):
            raise ValueError("Unknown context size")
        tokens = agent.CONTEXT_STEPS[step]
        store.set_state(MIN_CONTEXT_KEY, str(tokens))
        # A model CloseDesk loaded with more than this is reloaded with it now: what happened shows with the notice.
        context_change["said"] = set_min_context(settings, tokens)
        if context_change["said"]:
            return "context-reloaded"
        return "context" if tokens else "context-off"

    def load_sample_mailbox() -> str:
        """Load the sample mailbox: "" when it was loaded, or the notice saying why it wasn't."""
        from controller_inbox.overnight import RunBusy

        if store.real_mail_count():
            return "sample-blocked"
        if job.snapshot()["state"] == "running":
            return "sample-busy"
        try:
            with doing(work, "sample"):
                load_sample(store, settings)
        except RunBusy:
            return "sample-busy"
        except RealMail:
            return "sample-blocked"
        job.forget()  # what the last run did was to the mail that is gone
        return ""

    @app.post("/settings/lm-studio")
    def save_lm_studio(auto: str = Form(""), window: str = Form(""), auto_was: str = Form(""), window_was: str = Form("")):
        """Setup's two boxes about LM Studio. As with the colors, only a box changed on the page is saved."""
        ticked = {"auto": auto in ("1", "on"), "window": window in ("1", "on")}
        was = {"auto": auto_was, "window": window_was}
        app.state.model_ready.choose(**{name: on for name, on in ticked.items() if was[name] != ("1" if on else "0")})
        return RedirectResponse("/settings?notice=lm-studio#lm-studio", status_code=303)

    @app.post("/settings/chat-model")
    def save_chat_model(model: str = Form(...), next: str = Form("")):
        notice = switch_chat_model(model)
        # From Today's suggestion, a load that worked goes back to Today; one that didn't goes to Settings, which says why.
        back = _local_path(next, "") if notice == "chat-model" else ""
        if back:
            return RedirectResponse(f"{back}?notice={notice}", status_code=303)
        return RedirectResponse(f"/settings?notice={notice}#chat-model", status_code=303)

    @app.post("/settings/chat-model/keep")
    def keep_chat_model(model: str = Form(...), next: str = Form("")):
        # The model answering stays, and isn't suggested against again.
        model_choice.keep(store, model.strip()[:200])
        back = _local_path(next, "")
        if back:
            return RedirectResponse(f"{back}?notice=chat-model-kept", status_code=303)
        return RedirectResponse("/settings?notice=chat-model-kept#chat-model", status_code=303)

    @app.post("/settings/model-wait")
    def save_model_wait(model: str = Form(""), minutes: str = Form(""), automatic: str = Form("")):
        """How long the chat waits for the model answering, in minutes, or Automatic."""
        try:
            model_fit.set_wait(store, model.strip()[:200], None if automatic else model_fit.parse_minutes(minutes))
        except ValueError as exc:
            wait_problem["said"] = str(exc)
            return RedirectResponse("/settings?notice=model-wait-refused#model-wait", status_code=303)
        return RedirectResponse(f"/settings?notice={'model-wait-auto' if automatic else 'model-wait'}#model-wait", status_code=303)

    @app.post("/settings/index")
    def index_all():
        return RedirectResponse(f"/settings?notice={start_indexing()}#search", status_code=303)

    @app.post("/settings/context")
    def save_context(step: int = Form(...)):
        try:
            notice = save_context_step(step)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return RedirectResponse(f"/settings?notice={notice}#context", status_code=303)

    @app.post("/settings/step-back")
    def save_step_back(model: str = Form(""), size: int = Form(0)):
        """Setup's "Reload with ..." after the model ran out of memory with the context CloseDesk gave it."""
        try:
            step_back_said["said"] = local_llm.step_back_asked(settings, {"model": model, "size": size})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        except local_llm.StepBackRefused as exc:
            step_back_said["said"] = str(exc)
            return RedirectResponse("/settings?notice=step-back-refused#context-line", status_code=303)
        return RedirectResponse("/settings?notice=step-back#context-line", status_code=303)

    @app.post("/settings/update")
    def update_now(request: Request, commit: str = Form("")):
        """Setup's Update button: CloseDesk stops once this page is sent, its launcher fetches the newest version and
        starts it again, and the page waits for that, then goes back to Setup. ``commit``: the version the page showed
        (refused once CloseDesk was updated since, in another tab)."""
        why = updates.stop_to_update(app.state, updates.state_for_update(job.snapshot()), shown=commit)
        if why:
            return render(request, "settings_update.html", page="settings", refused=why, status_code=409)
        return render(
            request, "settings_update.html", page="settings", refused="", commit=version.running()[0], run=app.state.run,
            whose=version.whose(), updating=True, other=updates.OTHER_HERE,
            message=updates.updating_message(app.state),
        )

    @app.post("/settings/graph-sign-in")
    def graph_sign_in_start():
        app.state.graph_sign_in.start(store, settings)
        return RedirectResponse("/settings#graph-sign-in", status_code=303)

    @app.post("/settings/shortcut")
    def make_shortcut():
        """Setup's "Add the CloseDesk shortcut again" (shortcut.py): what it did is said beside the button."""
        said = shortcut.make()
        shortcut_said.update(said=said.message, ok=said.ok)
        return RedirectResponse("/settings?notice=shortcut#update", status_code=303)

    @app.post("/settings/colors")
    def save_colors(colors: str = Form(""), importance_words: str = Form(""), colors_was: str = Form(""), importance_words_was: str = Form("")):
        """Setup → Colors: a box left unticked sends nothing, which is off. The form also says what each box showed
        when the page was drawn, and only a box changed on it is saved: a Setup page left open doesn't undo a change
        made since in the workspace (a form without them, from before, saves both). It sends both boxes, so what it
        says is for what changed: the importance words alone change only some lists (not the classic Inbox's column)."""
        before = appearance.current(store)
        wanted = "color-blind" if colors == "color-blind" else "standard"
        words = importance_words in ("1", "on")
        now = appearance.save(
            store,
            colors=None if colors_was == wanted else wanted,
            importance_words=None if importance_words_was == ("1" if words else "0") else words,
        )
        notice = "importance-words" if now["colors"] == before["colors"] and now != before else "colors"
        return RedirectResponse(f"/settings?notice={notice}#colors", status_code=303)

    @app.post("/settings/text-size")
    def save_text_size(size: str = Form("")):
        try:
            appearance.save(store, text_size=size)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return RedirectResponse("/settings?notice=text-size#text-size", status_code=303)

    @app.post("/settings/profile")
    def save_profile(profile: str = Form(...)):
        try:
            set_profile(store, profile)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return RedirectResponse("/settings?notice=profile", status_code=303)

    @app.post("/demo/reload")
    def demo_reload():
        refused = load_sample_mailbox()
        return RedirectResponse(f"/settings?notice={refused}" if refused else "/?notice=sample-loaded", status_code=303)

    @app.get("/export/actions.csv")
    def export_csv():
        statements.refresh(store, settings)
        on_hold.refresh(store, settings)
        return Response(
            content=export_actions_csv(store, board_date().isoformat()).encode("utf-8-sig"),  # with the mark that says it is UTF-8, for Excel (bills.csv)
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=closedesk-actions.csv"},
        )

    @app.get("/backup.zip")
    def backup_zip(request: Request, file: str = ""):
        """Settings → Backups → Back up now. ``file``: the zip the workspace had made just now (POST /api/backup), else
        one is made here. It is removed once it was sent."""
        if not same_origin(dict(request.scope["headers"]), request.headers.get("host", "")):
            raise HTTPException(status_code=403, detail="Use the CloseDesk page for this.")
        with doing(work, "backup"):
            path = backups.made_zip(settings, file) if file else None
            if path is None:
                try:
                    path, _said = backups.make_zip(store, settings)
                except RuntimeError as exc:  # said in Settings too: the browser shows only that the download failed
                    raise HTTPException(status_code=507, detail=str(exc)) from None
        return BackupDownload(
            path, work, media_type="application/zip", filename=path.name, background=BackgroundTask(path.unlink, missing_ok=True)
        )

    @app.get("/health")
    def health():
        model = check_model(settings)
        try:
            emails = store.counts()["emails"]
        except sqlite3.Error:  # the disk is full, or the database damaged: CloseDesk is open all the same, and says it is this one
            emails = None
        return {
            "ok": True,
            # Says this is CloseDesk, to a second CloseDesk started while this one is open.
            "app": "closedesk",
            "emails": emails,
            "graph": settings.graph_configured,
            "model": model.model if model.active else "",
            # Which version answers, and which start of it: the page that asked for an update reloads when another
            # start answers (the new version, or the same one when the update didn't finish).
            "version": version.label(),
            "commit": version.running()[0],
            "run": app.state.run,
            # Whose CloseDesk this is (fingerprints of its folder and of the person running it): only this folder's,
            # run by the same person, is shown instead of a second being started.
            **version.whose(),
        }

    register_workspace(
        app, store=store, settings=settings, job=job, board_date=board_date, board_now=board_now,
        fraud_view=fraud_view, file_cards=file_cards, original_path=original_path, templates=templates,
        setup={
            "timezone_options": _timezone_options,
            "vision_setup": vision_setup,
            "switch_chat_model": switch_chat_model,
            "chat_problem": lambda: chat_switch["problem"],
            "context_change": lambda: context_change["said"],
            "start_indexing": start_indexing,
            "save_context_step": save_context_step,
            "load_sample_mailbox": load_sample_mailbox,
        },
    )
    return app


@contextmanager
def service_errors(
    *, missing: str = "Message not found", invalid: int | None = None, back: Callable[[str], str] | None = None, gone: str = "mail-gone"
) -> Iterator[None]:
    """A service's ``Missing`` as a 404 saying ``missing``; its ``Invalid`` as an HTTP error with status ``invalid``
    (its message, or its notice's text), or left to the route when ``invalid`` is None (a form redirects with it).
    ``back``: a browser goes back to the page this gives for the notice that says why instead (``gone``, for what is
    missing), so a form that was refused isn't a dead end."""
    try:
        yield
    except Missing:
        raise SentBack(404, missing, back(gone)) if back else HTTPException(status_code=404, detail=missing) from None
    except Invalid as exc:
        if invalid is None:
            raise
        why = str(exc) or NOTICES.get(exc.notice, "")
        raise SentBack(invalid, why, back(exc.notice)) if back and exc.notice else HTTPException(status_code=invalid, detail=why) from None


class SentBack(HTTPException):
    """A form was refused: a browser goes back to ``back``, whose notice says why; a script gets the error."""

    def __init__(self, status_code: int, detail: str, back: str) -> None:
        super().__init__(status_code=status_code, detail=detail)
        self.back = back


def _wants_page(request: Request) -> bool:
    """A browser opening a page or sending a form asks for HTML; the pages' own scripts and the API get JSON."""
    return "text/html" in request.headers.get("accept", "") and not request.url.path.startswith("/api/")


def _said(exc: StarletteHTTPException) -> str:
    """Why a page can't be shown, as its reader is told it."""
    if exc.status_code == 405:
        return "That address is for a button, not a page."
    said = str(exc.detail or "")
    return {
        "Not Found": "There is no page at this address.",
        "Message not found": "This email isn't here any more. It was removed, or its address is not one CloseDesk knows.",
        "Unknown folder": "Unknown folder. The folders are in the menu: Important, Informational and Reference.",
    }.get(said, said + ("" if said.endswith((".", "!", "?")) else "."))


def _came_from(request: Request) -> str:
    """The CloseDesk page this one was opened from, to go back to; "" when it wasn't one, or is this one again."""
    came = urlsplit(request.headers.get("referer", ""))
    if came.netloc.lower() != request.headers.get("host", "").lower():
        return ""
    back = _local_path(came.path + (f"?{came.query}" if came.query else ""), "")
    return "" if back == _local_path(f"{request.url.path}?{request.url.query}", "") else back


def _ascii_name(subject: str) -> str:
    return re.sub(r"[^A-Za-z0-9._ -]+", "_", subject or "email").strip(" ._")[:80] or "email"


def _rebuilt_eml(email) -> bytes:
    """A readable .eml from what CloseDesk stored, for mail that has no original file (sample, Graph sync)."""
    message = EmailMessage()
    # A header takes no line break of any kind, such as the one a mis-read "..." turns into.
    one_line = lambda value: " ".join((value or "").splitlines()).strip()  # noqa: E731
    message["Subject"] = one_line(email.subject)
    sender = one_line(email.sender_email)
    message["From"] = _from_header(one_line(email.sender_name), sender)
    try:
        message["Date"] = format_datetime(datetime.fromisoformat(email.received_at.replace("Z", "+00:00")))
    except (TypeError, ValueError):
        pass
    message.set_content(email.body_text or "")
    return bytes(message)


def _from_header(name: str, sender: str) -> str:
    """``Name <address>``. An internationalized domain is written in its ASCII (IDNA) form, which formataddr
    needs; an address it still can't write, such as one with a non-ASCII local part, goes in on its own."""
    local, at, domain = sender.rpartition("@")
    if at and not domain.isascii():
        try:
            sender = f"{local}@{domain.encode('idna').decode('ascii')}"
        except UnicodeError:
            pass
    if not name:
        return sender
    try:
        return formataddr((name, sender))
    except UnicodeEncodeError:
        return sender


# What an address says of the action just done: a notice's name, how many tasks were closed with an email and how many
# bills went off Bills to pay with it, whether a call is still to make, what ticking a task did, and what an Undo is of.
_SAID = ("notice", "closed", "bills", "call", "last", "take", "which")
_TICKED = {
    "task": "",
    "email": " It was the last task, so the email is done too.",
    "bill": " The bill stays in Bills to pay until you mark it done there.",
    "held": " The email is still held as possible payment fraud.",
}


# What Reopen and Undo done did.
_PUT_BACK = {"open": "Task is open again. It is under Tasks, Open.", "back": "Marked not done: it is back in its list."}


def _done_said(params) -> str:
    """What Done did, from the address it goes back to, for a browser without scripts (app.js says it with an Undo)."""
    if "notice" in params:
        return ""
    if params.get("last") in _PUT_BACK:
        return _PUT_BACK[params["last"]]
    if params.get("last") in _TICKED:
        return f"Task done.{_TICKED[params['last']]} It is under Tasks, Done, if you want it back."
    if not params.get("closed", "").isdecimal():
        return ""
    tasks, bills = int(params["closed"]), params.get("bills", "")
    along = f", with its {'open task' if tasks == 1 else f'{tasks} open tasks'}" if tasks else ""
    off = " Its bill is off Bills to pay too." if bills == "1" else f" Its {int(bills)} bills are off Bills to pay too." if bills.isdecimal() and int(bills) else ""
    call = " The call to make before paying stays in Tasks." if params.get("call") == "1" else ""
    return f"Marked done{along}.{call}{off} It is in All mail, where Undo done puts it back."


# The notices a page offers Undo beside, where the change was made with a form.
_PAID = ("bill-on-hold", "bill-all-on-hold", "bill-lifted", "bill-ok", "bill-none")


def _take_back(params, store: Store) -> dict | None:
    """The Undo of what the page says was just done: where its form goes and what it sends. ``take`` in the address is
    the email, ``which`` its bill, or the word to ask for what was removed. ``keys``: where the keys go once it is undone."""
    notice, email_id = params.get("notice", ""), params.get("take", "")
    if email_id and notice == "needs-me":
        return {"action": f"/inbox/{quote(email_id, safe='')}/needs-me?undo=1&next=/", "fields": {}}
    if email_id and notice == "findings-cleared":
        return {"action": f"/inbox/{quote(email_id, safe='')}/findings/restore", "fields": {"token": params.get("which", "")}, "keys": "#notes form button"}
    if notice in ("trust-removed", "trust-removed-going") and (row := store.kept_for_undo("trust", email_id)):
        name = f"@{row['value']}" if row["kind"] == "domain" else row["value"]
        back = {"action": "/fraud/trust/restore", "fields": {"token": email_id, "release": "0"}, "keys": f'[aria-label="Remove {name}"]', "asked": True}
        # Trusting someone held mail is from can let it go: asked first, as when they are added.
        if row["verdict"] != "fraud" and services.held_from(store, row["kind"], row["value"]):
            back["asks"] = f"Trust {'everyone at ' if row['kind'] == 'domain' else ''}{name} again?"
            back["lets"] = "Held mail from there may be let go, and its files will open."
        return back
    if email_id and notice in _PAID:
        return {"action": "/bills/pay", "fields": {"id": email_id, "bill": params.get("which", ""), "state": "undo"}}
    return None


def _in_workspace(request: Request) -> str:
    """The workspace's page of what this classic page shows; its Today for what only the classic view has."""
    # The path as it was asked, read once: request.url would cut it at a "?" or "#" that is part of a vendor's key.
    path, asked = request.scope["path"].rstrip("/"), request.query_params
    if found := re.fullmatch(r"/inbox/([^/]+)(?:/files/(\d+))?", path):
        return f"/app/mail/{found[1]}" + (f"/file/{found[2]}" if found[2] else "")
    if path == "/inbox":
        return "/app/all" + (f"?{urlencode({'q': asked['q']})}" if asked.get("q") else "")
    if path.startswith("/vendor/"):
        return f"/app/vendor/{quote(path.removeprefix('/vendor/'), safe='@~')}"
    if path.removeprefix("/folder/") in FOLDER_LABELS:
        return f"/app{path}" + ("?done=1" if asked.get("done") == "1" else "")
    if path == "/month-end":
        return "/app/month-end" + (f"?{urlencode({'month': asked['month']})}" if asked.get("month") else "")
    if path in ("/actions", "/coding"):
        return {"/actions": "/app/tasks", "/coding": "/app/coding"}[path] + (f"?{urlencode({'status': asked['status']})}" if asked.get("status") else "")
    return f"/app{path}" if path in ("/later", "/fraud", "/bills", "/digest", "/settings") else "/app"


def _with_notice(next_path: str, fallback: str, notice: str, anchor: str = "", *, said: str = "notice") -> str:
    """The page a form goes back to, saying ``notice``, at its ``anchor`` (or the one the form asked for)."""
    path, mark, rest = _local_path(next_path, fallback).partition("#")
    return path + ("&" if "?" in path else "?") + f"{said}={notice}" + (f"#{anchor}" if anchor else mark + rest)


def _local_path(value: str, fallback: str) -> str:
    """Only redirect within the dashboard, and without the notice of an earlier action that the page's address may
    still say: the next one would show it again."""
    if not value.startswith("/") or value.startswith("//") or "\\" in value:
        return fallback
    path, mark, anchor = value.partition("#")
    path, _, query = path.partition("?")
    query = "&".join(part for part in query.split("&") if part and part.split("=", 1)[0] not in _SAID)
    return path + (f"?{query}" if query else "") + mark + anchor
