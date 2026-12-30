"""A button that has the computer open something (the drop folder, the workbook, an original): the computer may
wait on a question of its own, such as which program to use. CloseDesk goes on answering meanwhile, and an open
that fails says so. No test here opens a real program: os.startfile and the opening command are stood in for."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import httpx
import pytest

from controller_inbox import web
from controller_inbox.config import Settings
from controller_inbox.store import Store
from controller_inbox.web import create_app

from helpers import PAGE
from liveserver import serving


@pytest.fixture()
def windows_asking(monkeypatch):
    """Windows, with a question up: the call that opens doesn't come back until the test lets it."""
    let_go = threading.Event()
    calls: list[str] = []

    def startfile(path):
        calls.append(path)
        let_go.wait(60)

    monkeypatch.setattr(web, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(web.os, "startfile", startfile, raising=False)
    yield SimpleNamespace(calls=calls, let_go=let_go)
    let_go.set()


def test_closedesk_goes_on_answering_while_an_open_waits(settings: Settings, store: Store, windows_asking):
    settings.ensure_data_dir()
    began = time.monotonic()
    # The client keeps every connection: closing the spare ones, it now and then closes one another press has just taken.
    keep = httpx.Limits(max_keepalive_connections=None)
    with serving(create_app(settings, store)) as site, httpx.Client(base_url=site, headers=PAGE, timeout=20, limits=keep) as client:
        with ThreadPoolExecutor(60) as pool:
            # More presses than the server has threads to answer with.
            presses = [pool.submit(client.post, "/drop-folder/open") for _ in range(60)]
            time.sleep(0.5)
            assert client.get("/api/state", timeout=8).status_code == 200
            replies = [press.result().json() for press in presses]
        assert len(windows_asking.calls) == 1, "one question on the screen, not one for every press"
        assert all("waiting" in reply["message"] for reply in replies)
        opener = [thread for thread in threading.enumerate() if thread.name == "open-file"]
        assert opener and all(thread.daemon for thread in opener), "closing CloseDesk mustn't wait for the question"
    assert time.monotonic() - began < 30  # closed with the question still up


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_a_folder_that_no_program_opens_is_said_so(settings: Settings, store: Store, monkeypatch, platform):
    settings.ensure_data_dir()

    class NoProgram:
        def __init__(self, *_args, **_kwargs):
            pass

        def wait(self, timeout=None):
            return 3

    app = create_app(settings, store)  # a Mac asks a real program about its disks as it starts
    monkeypatch.setattr(web, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(web.subprocess, "Popen", NoProgram)
    with serving(app) as site:
        reply = httpx.post(f"{site}/drop-folder/open", headers=PAGE).json()
    assert reply["ok"] is False and "didn't open" in reply["message"]


def test_windows_with_no_program_for_a_file_is_said_so(settings: Settings, store: Store, monkeypatch):
    settings.ensure_data_dir()

    def startfile(_path):
        raise OSError("no application is associated")

    monkeypatch.setattr(web, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(web.os, "startfile", startfile, raising=False)
    with serving(create_app(settings, store)) as site:
        reply = httpx.post(f"{site}/coding/open", headers=PAGE).json()
    assert reply["ok"] is False and "Couldn't open" in reply["message"]
