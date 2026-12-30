"""Starting CloseDesk where something is in the way: a port that can't be opened, a second start at the same moment,
Ctrl+C, a slow computer, a settings file saved another way."""

from __future__ import annotations

import logging
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi import FastAPI

from controller_inbox import cli, doctor, store, web
from liveserver import serving

pytestmark = pytest.mark.opens_for_real  # about the database's files, or how it is opened (conftest.py)

ROOT = Path(__file__).resolve().parent.parent


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def held_port():
    """A port another program holds with nothing answering on it, as Windows keeps some back (Hyper-V, WSL, Docker)."""
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        yield other.getsockname()[1]


def test_a_port_that_cant_be_opened_though_nothing_answers_there_isnt_used(held_port, capsys):
    port, running = cli._port_to_use("127.0.0.1", held_port)
    assert port > held_port and not running
    out = capsys.readouterr().out
    assert f"Port {held_port} can't be opened" in out and f"uses {port} this time" in out
    assert doctor.next_port("127.0.0.1", held_port - 1)[0] != held_port, "nor as the next one free"


def test_the_check_says_a_port_cant_be_opened(held_port, settings):
    settings.port = held_port
    check = doctor._port(settings)
    assert check.state == doctor.NOTE and f"port {held_port} can't be opened" in check.text and check.todo


def test_a_port_closed_a_moment_ago_is_free_again(settings, store):
    # An update starts CloseDesk again on the port it was on, seconds after it stopped there.
    with serving(web.create_app(settings, store)) as base:
        port = int(base.rsplit(":", 1)[1])
        with socket.create_connection(("127.0.0.1", port)):
            pass
        assert not doctor.port_free("127.0.0.1", port)
    assert doctor.port_free("127.0.0.1", port)


def test_a_second_start_at_the_same_moment_shows_the_first_and_reads_nothing(settings, store, monkeypatch, capsys):
    """Neither found the other on the port as it looked; the second then stopped on "address already in use"."""
    started: list = []
    with serving(web.create_app(settings, store)) as base:
        port = int(base.rsplit(":", 1)[1])
        assert cli._serve(settings, store, host="127.0.0.1", port=port, startup=started.append) == 0
        assert "already open in another window" in capsys.readouterr().out and started == []
        # The first opened its port only after this one began to start.
        cli._run_server(FastAPI(), host="127.0.0.1", port=port)
    out, err = capsys.readouterr()
    assert "already open in another window" in out and "in use" not in out + err


def test_another_program_on_the_port_is_still_an_error_that_says_why(capsys, caplog):
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen(1)
        port = other.getsockname()[1]
        with pytest.raises(SystemExit) as stopped:
            cli._run_server(FastAPI(), host="127.0.0.1", port=port)
    assert stopped.value.code == 3, "what the CloseDesk window chooses another port on"
    out = capsys.readouterr().out
    assert f"couldn't open on port {port}" in out and "in use by another program" in out and "Errno" not in out
    assert logging.getLogger("uvicorn.error").filters == []


def test_the_browser_opens_once_closedesk_answers(monkeypatch):
    # It was opened a second and a half on: a slow computer showed "can't be reached".
    port, answered = _free_port(), []
    app = FastAPI()
    done = threading.Event()

    def opened(url):
        with socket.create_connection(("127.0.0.1", port), timeout=5):
            answered.append(url)
        app.state.stop_server()
        done.set()

    monkeypatch.setattr("webbrowser.open", opened)
    cli._open_browser_soon("http://the-page/")
    assert not done.wait(2), "nothing answers yet"
    cli._run_server(app, host="127.0.0.1", port=port)
    assert done.wait(5) and answered == ["http://the-page/"]


@pytest.mark.skipif(sys.platform == "win32", reason="Ctrl+C sent as a signal")
def test_ctrl_c_stops_closedesk_without_a_traceback(tmp_path):
    """The launcher's window says to press it: forty lines of error after it look like a crash."""
    port = _free_port()
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "CONTROLLER_INBOX_DATA_DIR": str(tmp_path / "data"),
           "CONTROLLER_INBOX_INBOX_DIR": str(tmp_path / "inbox"), "CONTROLLER_INBOX_LLM": "false",
           "CONTROLLER_INBOX_UPDATE_CHECK": "false"}
    server = subprocess.Popen(
        [sys.executable, "-m", "controller_inbox", "run", "--no-browser", "--port", str(port)], cwd=tmp_path, env=env,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        deadline = time.monotonic() + 60
        while not doctor.is_closedesk("127.0.0.1", port) and time.monotonic() < deadline and server.poll() is None:
            time.sleep(0.2)
        server.send_signal(signal.SIGINT)
        said = server.communicate(timeout=60)[0]
    finally:
        if server.poll() is None:
            server.kill()
            server.wait()
    assert server.returncode == 0 and "CloseDesk stopped." in said and "Traceback" not in said, said


def test_two_starts_making_the_database_at_once_both_open_it(tmp_path):
    """One said "UNIQUE constraint failed: sync_state.key" and that CloseDesk can't start."""
    path = tmp_path / "closedesk.db"
    conn = sqlite3.connect(path)
    conn.executescript(store.SCHEMA)
    conn.commit()

    class First:
        """The first start writes its word on the version between this one's look for it and its own."""

        def __getattr__(self, name):
            return getattr(conn, name)

        def execute(self, sql, *values):
            if sql.startswith("INSERT") and "'link_keys_version'" in sql:
                conn.execute("INSERT INTO sync_state(key, value) VALUES ('link_keys_version', 'x')")
            return conn.execute(sql, *values)

    store._migrate(First())
    conn.close()


@pytest.fixture
def here(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ("CONTROLLER_INBOX_DATA_DIR", "CONTROLLER_INBOX_INBOX_DIR", "CONTROLLER_INBOX_HOST"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CONTROLLER_INBOX_LLM_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("CONTROLLER_INBOX_PORT", str(_free_port()))
    return tmp_path


def test_a_start_that_failed_with_everything_in_order_after_all_goes_on_or_says_why(here, monkeypatch, capsys):
    real, failures = cli._open_database, [sqlite3.OperationalError("database is locked")]

    def opens(**options):
        if failures:
            raise failures.pop()
        return real(**options)

    monkeypatch.setattr(cli, "_open_database", opens)
    assert cli.main(["status"]) == 0
    failures += [sqlite3.OperationalError("the reason"), sqlite3.OperationalError("the reason")]
    assert cli.main(["status"]) == 1
    assert "What went wrong: the reason" in capsys.readouterr().out


@pytest.mark.parametrize("encoding", ["cp1252", "utf-16"])
def test_a_settings_file_not_saved_as_utf_8_says_how_to_save_it(here, capsys, encoding):
    (here / ".env").write_bytes("CONTROLLER_INBOX_DATA_DIR=./Comptabilité\n".encode(encoding))
    assert doctor.main() == 1
    out = capsys.readouterr().out
    assert "Encoding to UTF-8" in out and "codec" not in out, out
