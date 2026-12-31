from __future__ import annotations

import copy
import functools
import gc
import io
import os
import shutil
import socket
import socketserver
import sqlite3
import sys
import threading
import uuid
from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import FunctionType

import pytest

from fastapi import routing
from fastapi.dependencies import models, utils
from openpyxl import Workbook
from pydantic.fields import FieldInfo

from controller_inbox import cost_codes, store as store_module
from controller_inbox.config import Settings
from controller_inbox.demo import make_pdf
from controller_inbox.folder_mail import ingest_folder
from controller_inbox.pipeline import ingest_demo
from controller_inbox.store import Store
from parts import pytest_addoption  # noqa: F401  (pytest finds --part and --seconds by it)
from parts import pytest_configure as split_in_parts


@pytest.fixture(scope="session", autouse=True)
def _no_shortcut_on_this_computer(tmp_path_factory):
    """A test that starts CloseDesk as a launcher does (on Windows and macOS in CI) keeps its CloseDesk shortcut in a
    folder of the test session's, never on the Desktop or in Applications of the computer running it."""
    name = "CLOSEDESK_SHORTCUT_DIR"
    before = os.environ.get(name)
    os.environ[name] = str(tmp_path_factory.mktemp("shortcuts"))
    yield
    if before is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = before


_opened = Store._opened


def _opened_without_waiting_for_the_disk(store: Store) -> sqlite3.Connection:
    """A test's database is thrown away with it, so no save waits until the disk has it: on Windows that wait was much
    of the suite's time. What is saved, when, and what another connection or program then sees are the same."""
    conn = _opened(store)
    conn.execute("PRAGMA synchronous = OFF")
    return conn


@pytest.fixture(autouse=True)
def _no_wait_for_the_disk(monkeypatch):
    monkeypatch.setattr(Store, "_opened", _opened_without_waiting_for_the_disk)


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith("CONTROLLER_INBOX_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("CONTROLLER_INBOX_LLM", "false")


@pytest.fixture(autouse=True)
def _fresh_model_memory():
    """What a run learned about the loaded model, and the results kept to save time, must not leak between tests."""
    from controller_inbox import local_llm, memo, semantic, sheet_preview, version

    caches = (
        version._running,  # the version an app made by a test started as
        local_llm._status_cache,
        local_llm._server_seen,
        local_llm._reasoning_seen,
        local_llm._opens_think,
        local_llm._thinks_too_long,
        local_llm._effort_rejected,
        local_llm._tools_rejected,
        local_llm._usage_rejected,
        local_llm._context_raised,
        local_llm._context_tried,
        local_llm._context_given,
        local_llm._context_before,
        local_llm._context_back,
        local_llm._context_stepped,
        local_llm._context_stepped_back,
        local_llm._context_no_smaller,
        local_llm._context_ran_out,
        local_llm._theirs_ran_out,
        local_llm._context_most,
        local_llm._reader_failed,
        local_llm._pending_loads,
        local_llm._chat_load_failed,
        local_llm._in_use,
        semantic._model_cache,
        semantic._vector_cache,
        semantic._question_cache,
        sheet_preview._cache,
        cost_codes._cache,
    )
    for cache in caches:
        cache.clear()
    memo.clear_all()
    local_llm._thinking_store = None  # each test's own database
    yield
    for cache in caches:
        cache.clear()
    memo.clear_all()
    local_llm._thinking_store = None


@pytest.fixture(autouse=True)
def _every_bill_is_compared(monkeypatch):
    """Bills to pay stops waiting for the earlier bills after a moment (usual.py): on a slow computer that is no test's
    to find out. The test of it sets its own."""
    from controller_inbox import usual

    monkeypatch.setattr(usual, "PATIENCE", 60.0, raising=False)


@pytest.fixture(autouse=True)
def _a_pc_without_a_graphics_card(monkeypatch):
    """Tests size models for the same computer whatever runs them (a Mac in CI, a PC with a graphics card): a PC
    whose memory is the one a model runs in. A test for a Mac or a card says so."""
    from controller_inbox import model_roles

    monkeypatch.setattr(model_roles, "_apple_silicon", lambda: False, raising=False)
    monkeypatch.setattr(model_roles, "_gpu_found", 0, raising=False)


@pytest.fixture(autouse=True)
def _no_table_finder_download(monkeypatch):
    """Tests never fetch the layout model from the internet: without it, tables are found as before."""
    from controller_inbox import table_finder

    def refuse(_target):
        raise OSError("tests don't download the table finder")

    monkeypatch.setattr(table_finder, "_download", refuse)
    monkeypatch.setattr(table_finder, "_session", None)


# The tests' own small servers look only every half second whether they are to stop, so each test with one ended with a
# wait. CloseDesk's own is another (uvicorn).
socketserver.BaseServer.serve_forever.__defaults__ = (0.02,)


@pytest.fixture(autouse=True)
def _no_wait_for_a_file_that_isnt_being_copied(monkeypatch):
    """A reading of the folder pauses for a quarter of a second when a file is new, and looks at it again: every file a
    test drops is, and nothing else writes to it. It looks twice all the same, one look right after the other."""
    from controller_inbox import folder_mail

    monkeypatch.setattr(folder_mail, "SETTLE_PROBE_SECONDS", 0)


@pytest.fixture(autouse=True)
def _no_real_lm_studio(monkeypatch):
    """Settings asks how LM Studio stands, and a test never looks for the one on the computer running it. A test of
    the looking itself says where to look; tests/stand_in_lm_studio.py puts a made-up one there."""
    from controller_inbox import lm_studio

    look = lm_studio.look
    monkeypatch.setattr(lm_studio, "look", lambda **where: look(**where) if where else lm_studio.Place("", ""))


_connect = socket.create_connection


def _refused_at_once(address, *args, **kwargs):
    if address == ("127.0.0.1", 9):
        raise ConnectionRefusedError("nothing listens on the tests' model server")
    return _connect(address, *args, **kwargs)


@pytest.fixture(autouse=True)
def _no_wait_for_the_model_server_that_isnt_there(monkeypatch):
    """The test settings' model server (port 9) has nobody listening. Windows takes about two seconds to refuse such a
    port, and a reading run asks before every email, so it is refused here without dialling: CloseDesk sees the same
    refusal it would."""
    monkeypatch.setattr(socket, "create_connection", _refused_at_once)


_full_name, _addresses_of, _own_name = socket.getfqdn, socket.getaddrinfo, socket.gethostname()


@functools.cache
def _asked_once(ask, *question):
    """The answer, or how it was refused: that takes as long."""
    try:
        return ask(*question), None
    except OSError as error:
        return None, error


def _answer(ask, *question):
    found, refused = _asked_once(ask, *question)
    if refused is not None:
        raise refused
    return found


def _full_name_asked_once(name=""):
    return "localhost" if name in ("127.0.0.1", "localhost", "::1") else _answer(_full_name, name)


def _own_addresses_asked_once(host, port, *args, **kwargs):
    if host == _own_name and not kwargs:
        return _answer(_addresses_of, host, port, *args)
    return _addresses_of(host, port, *args, **kwargs)


@pytest.fixture(autouse=True)
def _this_computers_name_is_looked_up_once(monkeypatch):
    """GitHub's Macs take half a minute to answer what this computer is called on its network, and again each time: five
    tests waited 13 minutes for it. It is really asked, but once, and the tests' own small servers, which ask it of
    127.0.0.1 for nothing, are told at once."""
    monkeypatch.setattr(socket, "getfqdn", _full_name_asked_once)
    monkeypatch.setattr(socket, "getaddrinfo", _own_addresses_asked_once)


# Opening a test's database reads its whole list of tables, every time: about half of all the tests' work. So what a run
# or a page does for itself (Store.kept_open) is done for each test: a connection the store is finished with is used
# again by its next question, and all are closed when the test ends. The mail, the saving and what others see are the
# same. Windows doesn't rename or delete an open file, so there they are closed just before anything is, or before another
# program starts (``_lets_go_before``): a connection CloseDesk itself left open is still in the way, as in use. GitHub's
# checks really open and close every one on one Linux Python and for the browser tests: code that goes on using a
# database it has closed is only caught that way. A file about the opening and closing itself, or about the database's
# files, says ``pytestmark = pytest.mark.opens_for_real``. CLOSEDESK_TESTS_OPEN_FOR_REAL=1 does it for all.
_FOR_REAL = bool(os.environ.get("CLOSEDESK_TESTS_OPEN_FOR_REAL"))
_REUSE = not _FOR_REAL
_connect_to_store = Store.connect
_idle: list[_Idle] = []


class _Idle(store_module._Kept):
    """A store's connections nobody uses right now. They are only used again for the same file, as it was left, and
    while a test hasn't changed how the store opens one."""

    left: object = None

    def take(self) -> sqlite3.Connection | None:
        self.store._still_there()  # as before opening one
        if self._as_it_is() != self.left:
            self.close()
            self._over = False
        return super().take()

    def put(self, conn: sqlite3.Connection) -> bool:
        if conn.in_transaction:
            return False
        self.left = self._as_it_is()
        return super().put(conn)

    def _as_it_is(self) -> object:
        try:
            found = self.store.path.stat()
        except OSError:
            return None
        return found.st_dev, found.st_ino, found.st_size, found.st_mtime_ns, self.store._opened


@contextmanager
def _connect_again(store: Store):
    kept = store_module._KEPT.get()
    if not _REUSE or not store._begun or (kept is not None and kept.store is store):
        with _connect_to_store(store) as conn:
            yield conn
        return
    idle = store.__dict__.get("idle")
    if idle is None:
        idle = store.__dict__["idle"] = _Idle(store)
        _idle.append(idle)
    with ExitStack() as until_done:
        token = store_module._KEPT.set(idle)
        try:
            conn = until_done.enter_context(_connect_to_store(store))
        finally:
            store_module._KEPT.reset(token)
        yield conn


Store.connect = _connect_again


@pytest.fixture(autouse=True)
def _connections_closed_with_the_test(request, monkeypatch):
    if request.node.get_closest_marker("opens_for_real"):
        monkeypatch.setitem(globals(), "_REUSE", False)
        monkeypatch.setattr(_blank_database, "really", True)
        _close_idle()
    yield
    _close_idle()


def _close_idle() -> None:
    while _idle:
        idle = _idle.pop()
        idle.store.__dict__.pop("idle", None)
        idle.close()


def _lets_go_before(event: str, _args: tuple) -> None:
    """Python says so (sys.audit) before it renames or deletes anything, and before it starts a program."""
    if _idle and event in ("os.rename", "os.remove", "os.rmdir", "subprocess.Popen", "os.startfile"):
        _close_idle()


if os.name == "nt" and _REUSE:
    sys.addaudithook(_lets_go_before)


class _BlankWorkbook:
    """The cost-code workbook a new folder gets is the same each time, and nearly every test has a new folder: making it
    and reading it back took a sixth of their time. It is really made and read once, by CloseDesk; a test after that
    gets a copy of the file, and isn't made to read it again while it is still that file, byte for byte."""

    def __init__(self) -> None:
        self._make, self._read = cost_codes._write_template, cost_codes._read_workbook
        self.made = b""
        self.says_nothing = False  # as a workbook without a code in it does

    def make(self, path: Path) -> None:
        if self.made:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(self.made)
        else:
            self._make(path)
            self.made = path.read_bytes()

    def read(self, path: Path, book, seen, twice) -> None:
        blank = bool(self.made) and path.stat().st_size == len(self.made) and path.read_bytes() == self.made
        if blank and self.says_nothing:
            return
        before = copy.deepcopy((book, seen, twice))
        self._read(path, book, seen, twice)
        if blank:
            self.says_nothing = before == (book, seen, twice)


_blank = _BlankWorkbook()
cost_codes._write_template, cost_codes._read_workbook = _blank.make, _blank.read


class _BlankDatabase:
    """Nearly every test begins with a new database, and its tables, indexes and triggers are the same each time. It is
    really made once, by CloseDesk; a test after that gets a copy of that file. Only the two words that tell one state of
    Bills to pay from another are each database's own, as they are in one really made. A file that says
    ``opens_for_real`` has each one really made, and so has a database that is already there, or that left its journal
    behind: SQLite throws that away where it makes the database, and would read it into a copy."""

    def __init__(self) -> None:
        self._make = Store._init
        self.made = b""
        self.words: list[bytes] = []
        self.really = False
        self._one_at_a_time = threading.Lock()  # a second thread must not find a copy half written

    def init(self, store: Store) -> None:
        with self._one_at_a_time:
            there = any(store.path.with_name(store.path.name + end).exists() for end in ("", "-wal", "-journal"))
            copied = not (self.really or _FOR_REAL or there) and self._copied(store)
        if not copied:
            self._make(store)

    def _copied(self, store: Store) -> bool:
        """Whether the new database is there now: a copy, or the one all others are copied from."""
        if self.made:
            made = self.made
            for word in self.words:
                made = made.replace(word, uuid.uuid4().hex.encode())
            store.path.write_bytes(made)
        else:
            self._make(store)
            with closing(sqlite3.connect(store.path)) as conn:
                words = [word.encode() for word in conn.execute("SELECT word, mail FROM bills_word").fetchone()]
            made = store.path.read_bytes()
            if all(made.count(word) == 1 for word in words):
                self.made, self.words = made, words
        return True


_blank_database = _BlankDatabase()
Store._init = lambda store: _blank_database.init(store)


def _as_written(default):
    """What an address says of one thing it takes. Two ``Form(...)`` that say the same are not equal to Python."""
    if not isinstance(default, FieldInfo):
        return type(default), default
    slots = [name for kind in type(default).__mro__ for name in getattr(kind, "__slots__", ()) if hasattr(default, name)]
    said = {name: getattr(default, name) for name in slots} | getattr(default, "__dict__", {})
    return type(default), {name: list(value) if isinstance(value, list) else value for name, value in said.items() if not name.startswith("__")}


class _RoutesReadOnce:
    """Every app a test makes has the same two hundred addresses, and FastAPI worked out anew what each of them takes: a
    tenth of a second for each app, an eighth of all the tests' work. It really does so for the first app; for the next,
    an address written at the same place in the program, that takes the same, is given the same answer, with its own
    function to call. Where anything differs, or FastAPI has these two steps no more, it is worked out as ever."""

    def __init__(self) -> None:
        self._takes: dict = {}
        self._bodies: dict = {}
        self._dependant = getattr(utils, "get_dependant", None)
        self._body = getattr(utils, "_get_body_field", None)
        self.used = False

    def in_place(self) -> bool:
        return (
            self._dependant is not None
            and self._body is not None
            and getattr(routing, "get_dependant", None) is self._dependant
            and getattr(routing, "_get_body_field", None) is self._body
        )

    def use(self) -> None:
        self.used = self.in_place()
        if self.used:
            utils.get_dependant = routing.get_dependant = self.dependant
            routing._get_body_field = self.body_field

    def dependant(self, *, path, call, **options):
        if type(call) is not FunctionType or hasattr(call, "__wrapped__") or hasattr(call, "__signature__"):
            return self._dependant(path=path, call=call, **options)
        # As it is written, before FastAPI notes on a Form(...) or Query(...) what it found.
        defaults = [*(call.__defaults__ or ()), *(call.__kwdefaults__ or {}).items()]
        takes = ([_as_written(default) for default in defaults], dict(call.__annotations__), options)
        kept = self._takes.get((call.__code__, path))
        if kept is None or kept[0] != takes:
            found = self._dependant(path=path, call=call, **options)
            # Without the function: it holds on to the first test's whole app.
            kept = self._takes[call.__code__, path] = takes, replace(found, call=None)
        # The list is each address's own: FastAPI adds to it what all addresses of a router ask for first.
        return replace(kept[1], call=call, dependencies=list(kept[1].dependencies))

    def body_field(self, *, body_params, name, embed_body_fields):
        key = (name, embed_body_fields, *map(id, body_params))
        if key not in self._bodies:  # with the fields themselves, so that no other ever has their id
            self._bodies[key] = list(body_params), self._body(body_params=body_params, name=name, embed_body_fields=embed_body_fields)
        return self._bodies[key][1]


_routes = _RoutesReadOnce()
_routes.use()


class _GivesReadOnce:
    """What an address says it gives back ("-> HTMLResponse") FastAPI looks up anew for each app too, for a fiftieth of all
    the tests' work. The same words at the same place in the program are looked up once."""

    def __init__(self) -> None:
        self._really, self._found = getattr(routing, "get_typed_return_annotation", None), {}
        if self._really is not None:
            routing.get_typed_return_annotation = self

    def __call__(self, call):
        if type(call) is not FunctionType or hasattr(call, "__wrapped__") or hasattr(call, "__signature__"):
            return self._really(call)
        says = call.__annotations__.get("return")
        if not isinstance(says, str):
            return self._really(call)
        key = call.__code__, says
        if key not in self._found:
            self._found[key] = self._really(call)
        return self._found[key]


_gives = _GivesReadOnce()

# FastAPI remembers of the last 4096 functions whether they are coroutines, and by them kept the last twenty tests' whole
# apps in memory, where Python went through them again and again.
_kept_by_fastapi = [kept for kept in vars(models).values() if hasattr(kept, "cache_clear")]


@pytest.fixture(autouse=True)
def _an_app_goes_with_its_test():
    yield
    for kept in _kept_by_fastapi:
        kept.cache_clear()


AS_OF_NOW = datetime(2026, 9, 22, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _no_question_waits_on_after_its_test(monkeypatch):
    """A test that leaves a question waiting for the model leaves the thread that waits with it: it would be answered in
    a later test, by that one's model."""
    from controller_inbox.waiting_questions import Waiting

    made: list[Waiting] = []
    begin = Waiting.__init__

    def noted(self, *args, **kwargs):
        begin(self, *args, **kwargs)
        made.append(self)

    monkeypatch.setattr(Waiting, "__init__", noted)
    yield
    for waiting in made:
        waiting.close()
        if (thread := waiting._thread) is not None:
            thread.join(5)


@pytest.fixture
def as_of_now() -> datetime:
    return AS_OF_NOW


def _test_settings(root: Path) -> Settings:
    # A model server nobody listens on: a test that forgets to fake a model call fails fast, here and in CI.
    return Settings(
        data_dir=root, inbox_dir=root / "inbox", timezone="America/New_York", llm_base_url="http://127.0.0.1:9/v1", _env_file=None
    )


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return _test_settings(tmp_path)


@pytest.fixture
def store(settings: Settings) -> Store:
    return Store(settings.db_path)


# Where settings differ between tests without changing what reading the sample gives.
_PER_TEST = {"data_dir", "inbox_dir"}


@contextmanager
def _apart():
    """For a mailbox read once for many tests. A session or module fixture is set up before a test's own fixtures, so
    nothing a test patches can reach it; the environment, the graphics card, the table finder and the wait for a new file
    are kept as the autouse fixtures above keep them for a test. Yields what to patch with while reading."""
    from controller_inbox import folder_mail, memo, model_roles, table_finder

    with pytest.MonkeyPatch.context() as patch:
        for key in list(os.environ):
            if key.startswith("CONTROLLER_INBOX_"):
                patch.delenv(key, raising=False)
        patch.setenv("CONTROLLER_INBOX_LLM", "false")
        patch.setattr(model_roles, "_apple_silicon", lambda: False, raising=False)
        patch.setattr(model_roles, "_gpu_found", 0, raising=False)

        def refuse(_target):
            raise OSError("tests don't download the table finder")

        patch.setattr(table_finder, "_download", refuse)
        patch.setattr(table_finder, "_session", None)
        patch.setattr(Store, "_opened", _opened_without_waiting_for_the_disk)
        patch.setattr(folder_mail, "SETTLE_PROBE_SECONDS", 0)
        memo.clear_all()
        yield patch
        memo.clear_all()


@pytest.fixture(scope="session")
def _sample(tmp_path_factory) -> tuple[Settings, dict]:
    """The sample mailbox read once, for `loaded` to copy into each test."""
    root = tmp_path_factory.mktemp("sample")
    with _apart():
        settings = _test_settings(root)
        ingest_demo(Store(settings.db_path), settings, now=AS_OF_NOW)
    return settings, settings.model_dump(exclude=_PER_TEST)


@pytest.fixture(scope="module")
def read_once(tmp_path_factory):
    """``read_once(write)`` for a file's own mailbox: ``write(settings, store, patch)`` puts the mail in and reads it,
    once, in a folder of its own. Gives those settings and what ``write`` returned; each test then takes its own copy
    with `copy_of`, so nothing one test changes reaches another."""

    def read(write):
        with _apart() as patch:
            settings = _test_settings(tmp_path_factory.mktemp("read_once"))
            made = write(settings, Store(settings.db_path), patch)
        return settings, made

    return read


@pytest.fixture
def copy_of(store: Store, settings: Settings):
    """``copy_of(read_settings)``: that reading's database and files, as this test's own."""

    def copy(read: Settings) -> None:
        _copy_reading(read, store, settings)

    return copy


def _copy_reading(read: Settings, store: Store, settings: Settings) -> None:
    with sqlite3.connect(read.db_path) as source, sqlite3.connect(store.path) as target:
        source.backup(target)
    source.close()
    target.close()
    database = read.db_path.name
    skip = shutil.ignore_patterns(database + "*", read.inbox_dir.name)
    shutil.copytree(read.data_dir, settings.data_dir, ignore=skip, dirs_exist_ok=True)
    shutil.copytree(read.inbox_dir, settings.inbox_dir, dirs_exist_ok=True)
    # Where each email's file is was kept in full: point it at this test's copy, not at the one reading.
    with sqlite3.connect(store.path) as target:
        for old, new in ((read.inbox_dir, settings.inbox_dir), (read.data_dir, settings.data_dir)):
            target.execute("UPDATE emails SET source_path = replace(source_path, ?, ?)", (str(old), str(new)))
    target.close()


def _only_a_new_database(settings: Settings) -> bool:
    """Nothing but the empty database the store fixture made: no file dropped, no cost codes, no folder set up."""
    roots = [settings.data_dir, settings.inbox_dir, settings.cost_codes_folder]
    found = {p.name for root in roots if root.exists() for p in root.rglob("*")}
    return found <= {settings.db_path.name, settings.db_path.name + "-wal", settings.db_path.name + "-shm", "inbox"}


@pytest.fixture
def loaded(_sample, store: Store, settings: Settings, as_of_now: datetime) -> Store:
    """The sample mailbox read as of `as_of_now`. Copied from one reading per session when this test's settings
    and folders are what that reading had (it gives the same mail, ids and files); read afresh otherwise."""
    template, wanted = _sample
    if as_of_now != AS_OF_NOW or settings.model_dump(exclude=_PER_TEST) != wanted or not _only_a_new_database(settings):
        ingest_demo(store, settings, now=as_of_now)
        return store
    _copy_reading(template, store, settings)
    return store


@pytest.fixture
def client(settings: Settings, loaded: Store):
    """The app on the sample mailbox, in this process. Modules that need another mailbox define their own."""
    from fastapi.testclient import TestClient

    from controller_inbox.web import create_app

    return TestClient(create_app(settings, loaded))


@functools.cache
def _budget_xlsx() -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "Budget"
    sheet.append(["Line", "Q3", "Q4", "Change"])
    sheet.append(["Ads", 1000, 1500, "=C2-B2"])
    sheet.append(["Travel", 250, 300, "=C3-B3"])
    sheet.append(["Total", "=SUM(B2:B3)", "=SUM(C2:C3)", "=D2+D3"])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


@functools.cache
def _memo_docx() -> bytes:
    from docx import Document

    doc = Document()
    doc.add_heading("Offsite plan (draft)", 1)
    doc.add_paragraph("The offsite moves to Lisbon on 14 November. Budget is capped at $42,000.")
    doc.add_paragraph("Open item: confirm the venue deposit with Finance.")
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _read_three(store: Store, settings: Settings) -> dict:
    # Imported here, not at the top: building .msg files needs aspose-email-foss (the dev extra), and only the tests
    # that do should skip without it.
    from msgfactory import DOCX, PDF, XLSX, build_message, write_msg

    settings.ensure_data_dir()
    write_msg(
        settings.inbox_incoming / "budget.msg",
        "Q4 budget draft",
        "Hi, the Q4 budget draft is attached. Can you check the totals before Friday?",
        sender_name="Maya Chen",
        sender_email="maya@taz.com",
        attachments=[
            ("Q4 budget.xlsx", _budget_xlsx(), XLSX),
            ("Offsite memo.docx", _memo_docx(), DOCX),
        ],
    )
    quote = build_message(
        "Acme quote",
        "Our quote is attached.",
        sender_name="Acme Sales",
        sender_email="sales@acme.com",
        attachments=[("quote.pdf", make_pdf([["Acme quote Q-881", ["Item", "Amount"], ["Support plan", "$9,600.00"]]]), PDF)],
    )
    write_msg(
        settings.inbox_incoming / "fw quote.msg",
        "FW: Acme quote",
        "Is this in line with last year?",
        sender_name="Priya Raman",
        sender_email="priya@taz.com",
        forwarded=[("Acme quote.msg", quote)],
    )
    write_msg(
        settings.inbox_incoming / "scam.msg",
        "Updated remittance details",
        "Our bank details have changed. Please use the following account for all payments from today.",
        sender_name="Acme Billing",
        sender_email="billing@acme-payments.net",
        attachments=[("new bank letter.pdf", make_pdf([["Remit to account 5566778899 routing 021000021"]]), PDF)],
    )
    return {email.subject: email for email in ingest_folder(store, settings)}


@pytest.fixture(scope="session")
def _three(tmp_path_factory) -> tuple[Settings, tuple, dict]:
    """The three emails read once, for `mail` to copy into each test."""
    with _apart():
        settings = _test_settings(tmp_path_factory.mktemp("three"))
        settings.trusted_domains = "taz.com"
        records = _read_three(Store(settings.db_path), settings)
    return settings, _asked_for(settings), records


def _asked_for(settings: Settings) -> tuple:
    """What reading the three emails goes by: the settings, and the day it is."""
    return settings.model_dump(exclude=_PER_TEST), datetime.now(timezone.utc).date()


def _of_this_copy(record, read: Settings, settings: Settings):
    """A record as the reading gave it, with its file where this test's copy is."""
    return replace(copy.deepcopy(record), source_path=record.source_path.replace(str(read.data_dir), str(settings.data_dir)))


@pytest.fixture
def mail(_three, store, settings):
    """Three real .msg files: a budget from a colleague, a forwarded quote, and a bank-change scam with a file. Read once
    per session and copied, as `loaded` is; read afresh where this test's settings or folders are others, or the day is."""
    read, wanted, records = _three
    settings.trusted_domains = "taz.com"
    if _asked_for(settings) != wanted or not _only_a_new_database(settings):
        return _read_three(store, settings)
    _copy_reading(read, store, settings)
    return {subject: _of_this_copy(record, read, settings) for subject, record in records.items()}


# ---------- A real browser (Playwright's Chromium), for the tests marked "browser" ----------


def pytest_configure(config):
    """The part of the test files to run, if one was asked for (parts.py). And under pytest-xdist each worker reads
    pictures on one core: RapidOCR's own choice is every core for each read, so workers reading at once fought over them
    and each read took several times as long. It reads the same."""
    split_in_parts(config)
    config.addinivalue_line("markers", "opens_for_real: every connection to the database is opened and closed for real")
    if not os.environ.get("PYTEST_XDIST_WORKER"):
        return
    try:
        import rapidocr_onnxruntime
    except ImportError:
        return
    rapidocr_onnxruntime.RapidOCR = functools.partial(rapidocr_onnxruntime.RapidOCR, intra_op_num_threads=1)


@pytest.hookimpl(optionalhook=True)
def pytest_xdist_auto_num_workers():
    """``-n auto``: on Linux, one more at a time than there are cores. A fifth of the tests' time is waiting (for a model that
    answers slowly, for a program to end), and with one for each core, that core stood still meanwhile. Macs and Windows
    keep one for each: there it was not seen to help."""
    return (os.cpu_count() or 1) + 1 if sys.platform == "linux" else None  # None: pytest-xdist's own count


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items):
    """Every test that uses the browser fixture is a browser test, so `-m browser` / `-m "not browser"` split them."""
    for item in items:
        if "browser" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.browser)


def pytest_collection_finish():
    """Python looks through everything in memory for what is no longer used, now and then. All the tests and programs
    read by now stay to the end, and going through those again each time took a sixth of the tests' work: it leaves them
    alone from here on. What a test makes is still looked through."""
    gc.collect()
    gc.freeze()


@pytest.fixture(scope="module")
def browser():
    pytest.importorskip("playwright")
    from playwright.sync_api import sync_playwright

    from liveserver import chromium_path

    path = chromium_path()
    if path is None:
        pytest.skip("no Chromium for Playwright on this machine")
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=path)
        yield browser
        browser.close()


@pytest.fixture
def site(settings, loaded):
    """The sample mailbox served by a real CloseDesk on a free local port."""
    from controller_inbox import web
    from liveserver import serving

    with serving(web.create_app(settings, loaded)) as base:
        yield base


def _routes_hold_at_once(page) -> None:
    """``page.route`` comes back once the browser was told, which on a busy computer is before the page itself knows: a
    press right after it could ask CloseDesk past the route, and Playwright then never tells of that question. So a
    route is set once a question of the page's own is seen to be caught."""
    set_route = page.route
    asks = "/static/icon.svg?caught"

    def route(*args, **kwargs):
        set_route(*args, **kwargs)
        if not page.url.startswith("http"):
            return  # nothing opened yet: a page opened from now on knows from its start

        def caught(found):
            found.fulfill(headers={"X-Caught": "1"})

        set_route(f"**{asks}", caught)
        page.wait_for_function(
            "(asks) => fetch(asks, { method: 'HEAD' }).then((answer) => answer.headers.has('X-Caught'), () => false)", arg=asks
        )
        page.unroute(f"**{asks}", caught)

    page.route = route


@pytest.fixture
def page(browser):
    """A fresh browser tab; the test fails if the page threw an error."""
    context = browser.new_context()
    context.set_default_timeout(15000)
    context.errors = []
    context.on("weberror", lambda error: context.errors.append(str(error.error)))
    page = context.new_page()
    _routes_hold_at_once(page)
    yield page
    assert context.errors == []
    context.close()


# ---------- OCR faked as reading both scans from Harbor Steel (ar@taz.com) ----------

# What OCR reads there: the name with a zero for its "o", and a table of three lines no outline is found for (only
# two columns line up).
HARBOR_LINES = [
    (60, 40, 330, 70, "Harb0r Steel LLC"),
    (60, 120, 260, 140, "Description"),
    (900, 120, 1040, 140, "Amount"),
    (60, 160, 300, 180, "Steel beams"),
    (900, 160, 1040, 180, "1,250.00"),
    (60, 200, 300, 220, "Bolts M12"),
    (900, 200, 1040, 220, "310.50"),
    (60, 240, 300, 260, "Delivery"),
    (900, 240, 1040, 260, "185.00"),
    (60, 400, 700, 420, "Thank you for your business."),
]


@pytest.fixture
def harbor_ocr(monkeypatch):
    """RapidOCR as the engine, reading HARBOR_LINES on every page (tests ask for it with usefixtures)."""
    from controller_inbox import ocr

    monkeypatch.setattr(ocr, "engine_name", lambda: "RapidOCR")
    monkeypatch.setattr(
        ocr,
        "line_boxes",
        lambda _png: [{"left": float(l), "top": float(t), "right": float(r), "bottom": float(b), "text": text, "score": 0.9}
                      for l, t, r, b, text in HARBOR_LINES],
    )
