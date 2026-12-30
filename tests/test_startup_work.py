"""The work of a start, done beside the open page: each statement's mail is read once, the line on the page names the
step being done, and what the first page doesn't need waits until that is done."""

from __future__ import annotations

import threading
import types
import time

import pytest
from helpers import only_here
from test_statements import NOW, TODAY, _earlier, _invoice, _mail, _sent, _statement, _task

from controller_inbox import cli, month_end, on_hold, overnight, patterns, services, statements, usual, vendor_page, web_api


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    monkeypatch.setattr(services, "board_day", lambda *args, **kwargs: TODAY)
    monkeypatch.setattr(statements, "board_day", lambda *args, **kwargs: TODAY)


def _two_statements(store, settings):
    _earlier(store, settings)
    _mail(store, settings, "inv1", _invoice("RC-2201", "18,400.00"), days=20)
    _sent(store, settings, name="stmt", days=2)
    _sent(store, settings, _statement(name="Statement 2.pdf"), name="stmt2", days=1, subject="Another statement")


def test_checking_several_statements_reads_each_email_once(store, settings, monkeypatch):
    _two_statements(store, settings)
    asked: list = []
    real = store.get_emails

    def count(ids, *args, **kwargs):
        asked.extend(ids)
        return real(ids, *args, **kwargs)

    monkeypatch.setattr(store, "get_emails", count)
    finds: list = []
    check = statements.check

    def looked(*args, **kwargs):
        before = len(asked)
        found = check(*args, **kwargs)
        finds.append(asked[before:])
        return found

    monkeypatch.setattr(statements, "check", looked)
    statements.refresh(store, settings)
    assert len(finds) == 2
    assert not set(finds[0]) & set(finds[1]), "the second statement read mail the first had read"
    assert "for a different amount" not in _task(store, settings).title and "3 invoices not in your mail" in _task(store, settings).title


def test_mail_that_changes_during_the_check_is_checked_again(store, settings, monkeypatch):
    _two_statements(store, settings)
    check = statements.check
    added: list = []

    def and_new_mail(*args, **kwargs):
        found = check(*args, **kwargs)
        if not added:
            added.append(_mail(store, settings, "inv2", _invoice("RC-2207", "22,950.00"), days=10))
        return found

    monkeypatch.setattr(statements, "check", and_new_mail)
    statements.refresh(store, settings)
    monkeypatch.setattr(statements, "check", check)
    for one in ("stmt", "stmt2"):
        assert "2 invoices not in your mail" in _task(store, settings, one).title


def test_a_page_does_not_wait_for_a_check_already_under_way(store, settings, monkeypatch):
    _two_statements(store, settings)
    check = statements.check
    inside, go = threading.Event(), threading.Event()
    calls: list = []

    def slow(*args, **kwargs):
        calls.append(1)
        inside.set()
        assert go.wait(10)
        return check(*args, **kwargs)

    monkeypatch.setattr(statements, "check", slow)
    first = threading.Thread(target=statements.refresh, args=(store, settings))
    first.start()
    try:
        assert inside.wait(10)
        started = time.monotonic()
        statements.refresh(store, settings, wait=False)
        services.digest_now(store, settings, TODAY, wait=False)  # the Today page
        assert time.monotonic() - started < 2 and len(calls) == 1
        second = threading.Thread(target=statements.refresh, args=(store, settings))
        second.start()
        second.join(0.3)
        assert second.is_alive(), "a digest waits for the check, so it says what the check finds"
    finally:
        go.set()
        first.join(10)
    second.join(10)
    assert len(calls) == 2, "the one that waited doesn't check again"


def test_each_step_after_the_new_mail_is_named_as_it_is_done(store, settings, monkeypatch):
    _two_statements(store, settings)
    said: list = []
    at: dict = {}
    for module, name in ((statements, "refresh"), (on_hold, "refresh"), (overnight, "build_digest"), (overnight.links, "catch_up")):
        real = getattr(module, name)

        def note(*args, _real=real, _name=f"{module.__name__.rsplit('.', 1)[-1]}.{name}", **kwargs):
            at.setdefault(_name, said[-1] if said else "")
            return _real(*args, **kwargs)

        monkeypatch.setattr(module, name, note)
    overnight.run_overnight(store, settings, now=NOW, vision_minutes=0, on_progress=lambda stage, *_a: said.append(stage))
    assert at == {"links.catch_up": "updating", "statements.refresh": "statements", "on_hold.refresh": "holds", "overnight.build_digest": "digest"}
    assert all(stage in web_api.STAGES and stage in cli._STEPS for stage in said if stage not in ("starting",))


def test_a_start_leaves_the_month_end_page_for_afterwards(store, settings, monkeypatch):
    ready: list = []
    monkeypatch.setattr(month_end, "ready", lambda *_a: ready.append(1))
    overnight.run_overnight(store, settings, now=NOW, vision_minutes=0, page_ahead=False)
    assert not ready
    overnight.run_overnight(store, settings, now=NOW, vision_minutes=0)
    assert ready == [1]


class _Job:
    def __init__(self, stage: str):
        self.state, self.stage = "running", stage

    def snapshot(self):
        return {"state": self.state, "stage": self.stage}


def test_the_work_beside_a_start_waits_for_the_start(store, settings, monkeypatch):
    ready: list = []
    monkeypatch.setattr(month_end, "ready", lambda *_a: ready.append(1))
    monkeypatch.setattr(cli, "LINK_LOOK", 0.01)
    for later in ("reading", "idle"):
        job = _Job("statements")
        ready.clear()
        work = threading.Thread(target=cli._link_stored_mail, args=(settings, store, job), daemon=True)
        work.start()
        work.join(0.3)
        assert work.is_alive() and not ready
        if later == "idle":
            job.state = "idle"
        else:
            job.stage = later
        work.join(10)
        assert ready == [1]


def test_month_end_is_worked_out_after_the_first_page_has_had_its_turn(store, settings, monkeypatch):
    """Working it out beside the first page took that page from 4 to 8 seconds at 10,000 emails."""
    order: list = []
    monkeypatch.setattr(cli.time, "sleep", only_here(lambda seconds: order.append(("wait", seconds))))
    monkeypatch.setattr(month_end, "ready", lambda *_a: order.append(("month-end",)))
    monkeypatch.setattr(vendor_page, "index", lambda *_a: order.append(("vendors",)))
    monkeypatch.setattr(usual, "ready", lambda *_a: order.append(("usual bills",)))
    monkeypatch.setattr(patterns, "make_ready", lambda: None)  # it rests between patterns: not this test's waits
    cli._link_stored_mail(settings, store, settle=cli.FIRST_PAGE_FIRST)
    assert order == [("wait", cli.FIRST_PAGE_FIRST), ("month-end",), ("vendors",), ("usual bills",)]
    assert cli.FIRST_PAGE_FIRST >= 8


def test_process_new_mail_is_done_before_month_end_is_worked_out(store, settings, monkeypatch):
    """main has no month-end page: working it out inside the job made reading 150 emails half as long again."""
    asked: dict = {}
    timers: list = []

    class Timer:
        def __init__(self, seconds, work):
            timers.append((seconds, work))

        def start(self):
            pass

    class Job:
        stopping = False

        def start(self, target, **_about):
            target(lambda *_a: None)
            return True

    ready: list = []
    monkeypatch.setattr(overnight, "run_overnight", lambda *_a, **how: asked.update(how) or {})
    monkeypatch.setattr(services.threading, "Timer", Timer)
    monkeypatch.setattr(month_end, "ready", lambda *_a: ready.append(1))
    monkeypatch.setattr(usual, "ready", lambda *_a: ready.append("usual bills"))
    assert services.start_processing(store, settings, Job()) == "processing"
    assert asked["page_ahead"] is False and not ready
    monkeypatch.setattr(vendor_page, "index", lambda *_a: ready.append("links"))
    (links_after, links), (seconds, work) = timers
    assert (links_after, seconds) == (services.LINKS_AFTER, services.MONTH_END_AFTER)
    links()
    work()
    assert ready == ["links", 1, "usual bills"]


def test_what_the_first_question_needs_is_made_ready_after_the_start(store, settings, monkeypatch):
    made: list = []
    monkeypatch.setattr(patterns, "make_ready", lambda *modules: made.append(modules))
    monkeypatch.setattr(month_end, "ready", lambda *_a: None)
    cli._link_stored_mail(settings, store)
    assert made == [()]  # every module's, not a few picked by name


def test_making_patterns_ready_compiles_each_once_also_those_kept_in_a_table():
    module = types.ModuleType("made_up")
    module.ONE, module.TABLE, module.NOT = patterns.when_used("a+"), {"x": (patterns.when_used("b+"),)}, "c+"
    assert patterns.make_ready([module], pause=0) == 2
    assert "search" in vars(module.ONE) and "search" in vars(module.TABLE["x"][0])
    assert patterns.make_ready([module], pause=0) == 0
