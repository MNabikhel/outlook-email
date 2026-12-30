"""A page somebody waits for goes before the reading of mail beside it (pages_first.py)."""

from __future__ import annotations

import sys
import threading

import pytest
from fastapi.testclient import TestClient

from controller_inbox import pages_first, web
from controller_inbox.config import Settings


@pytest.fixture(autouse=True)
def ordinary():
    before = sys.getswitchinterval()
    yield
    assert sys.getswitchinterval() == pytest.approx(before)  # whatever a test did, turns are ordinary again
    assert pages_first._pages == 0


def test_turns_are_short_only_while_a_page_is_made():
    before = sys.getswitchinterval()
    first, second = pages_first.begin(), pages_first.begin()
    assert sys.getswitchinterval() < before
    first()
    first()  # called twice (the page is done, and it had taken too long): counted once
    assert sys.getswitchinterval() < before
    second()
    assert sys.getswitchinterval() == pytest.approx(before)


def test_the_work_beside_waits_for_the_page_and_not_forever(monkeypatch):
    pages_first.give_way()  # no page: at once
    end = pages_first.begin()
    went_on = threading.Event()
    beside = threading.Thread(target=lambda: (pages_first.give_way(), went_on.set()))
    beside.start()
    assert not went_on.wait(0.1)
    end()
    assert went_on.wait(5)
    beside.join()
    monkeypatch.setattr(pages_first, "MOST_WAIT", 0.01)
    end = pages_first.begin()
    pages_first.give_way()  # still being made: goes on all the same
    end()


def test_a_request_is_a_page_until_it_is_answered(tmp_path, monkeypatch):
    app = web.create_app(Settings(data_dir=tmp_path / "data", inbox_dir=tmp_path / "inbox", llm=False))
    seen = []

    @app.get("/looks")
    def looks():
        seen.append(pages_first._pages)
        return "ok"

    @app.get("/breaks")
    def breaks():
        seen.append(pages_first._pages)
        raise RuntimeError("broken")

    with TestClient(app, raise_server_exceptions=False) as client:
        client.get("/looks")
        client.get("/breaks")
    assert seen == [1, 1]


def test_only_steps_that_hold_nothing_give_way(monkeypatch):
    """The check of the statements says how far it is with its lock held: a question asked meanwhile waits for that lock,
    so waiting there for the question would keep both waiting."""
    asked = []
    monkeypatch.setattr(pages_first, "give_way", lambda: asked.append(1))
    job = web.ProcessJob()
    job.progress("statements", 1, 5, "")
    assert not asked
    job.progress("importing", 1, 5, "a.eml")
    assert asked
