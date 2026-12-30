"""What went wrong when someone set out to break the model getting ready by itself (model_ready.py): a hidden LM Studio,
an endless wait, a download nobody said yes to, a sentence that stayed after it stopped being true. On a made-up
computer (stand_in_lm_studio.py)."""

# ruff: noqa: F811 - the fixtures of test_model_ready.py, used here by name
from __future__ import annotations

import threading
import time

import httpx
import pytest
from stand_in_lm_studio import GB, LMS, PROGRAM, SMALL, Computer, Program, finish
from test_model_ready import _day, _until, empty, here, keeper, pc  # noqa: F401 the same made-up computer

from controller_inbox import lm_studio, local_llm, model_choice, model_roles, services
from controller_inbox.model_ready import Keeper


@pytest.fixture(autouse=True)
def _nothing_remembered():
    kept = (local_llm._pending_loads, local_llm._status_cache, local_llm._server_seen, local_llm._chat_load_failed)
    [each.clear() for each in kept]
    yield
    [each.clear() for each in kept]


def _answers(monkeypatch, answer) -> None:
    """LM Studio's server answers as ``answer(request)`` says."""
    client = httpx.Client(transport=httpx.MockTransport(answer))
    monkeypatch.setattr(local_llm.httpx, "get", lambda url, **kw: client.get(url, headers=kw.get("headers")))


# Hidden ---------------------------------------------------------------------------------------------------------


def test_an_old_lms_on_a_slow_computer_starts_no_hidden_one(keeper, pc):
    pc.old_lms, pc.takes = True, 60
    keeper.start()
    assert finish(keeper)["state"] == "ready" and not pc.hidden


def test_an_lms_too_slow_to_say_is_waited_for(keeper, pc, monkeypatch):
    pc.takes = 60

    def runs(_lms):
        pc.now += 10
        pc.tick()
        return "open" if pc.running and pc.now > 1150 else "late"

    monkeypatch.setattr(lm_studio, "runs", runs)
    keeper.start()
    assert finish(keeper)["state"] == "ready" and not pc.hidden


def test_with_its_program_gone_lms_is_not_asked_to_start_it(keeper, pc, monkeypatch):
    monkeypatch.setattr(lm_studio, "look", lambda: lm_studio.Place("", LMS))
    assert keeper.view()["state"] == "not_installed"
    keeper.do("start")
    view = finish(keeper)
    assert view["state"] == "not_installed" and "open it yourself" in view["said"] and pc.log == []
    pc.running = True  # the person opened it
    _day(keeper, pc, 60)
    assert keeper.view(fresh=True)["state"] == "ready" and pc.log == ["server"]


# Waiting and asking for ever ------------------------------------------------------------------------------------


def test_a_server_that_does_not_start_is_not_asked_for_every_ten_seconds(keeper, pc):
    pc.server_starts = False
    keeper.start()
    finish(keeper)
    _day(keeper, pc, 3600)
    assert pc.log == ["opened", "server"]


def test_a_load_that_was_given_up_on_is_not_called_loading_for_hours(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(local_llm.time, "monotonic", lambda: now[0])
    local_llm._pending_loads[SMALL] = 1000.0
    assert local_llm.loading_now()
    now[0] += local_llm.LOAD_WAIT_SECONDS + 1
    assert not local_llm.loading_now()


def test_a_program_that_takes_connections_and_never_answers(here, keeper, pc, monkeypatch):
    pc.running = pc.server = True

    def silent(request):
        raise httpx.ReadTimeout("slow", request=request)

    _answers(monkeypatch, silent)
    assert keeper.view()["state"] == "starting"
    pc.wait(200)
    view = keeper.view(fresh=True)
    assert view["state"] == "failed" and view["action"]["id"] == "again"


# Sentences that stopped being true ------------------------------------------------------------------------------


def test_a_slow_start_on_a_mac_is_not_called_closed(keeper, pc, monkeypatch):
    pc.takes = 90

    def open_mac(_program):  # macOS' "open" ends at once
        pc.program = Program()
        pc.program.code, pc.up_at = 0, pc.now + pc.takes
        return pc.program

    monkeypatch.setattr(lm_studio, "open_program", open_mac)
    monkeypatch.setattr(lm_studio, "look", lambda: lm_studio.Place("/Applications/LM Studio.app", LMS))
    keeper.start()
    assert finish(keeper)["state"] == "ready"


def test_closedesk_closed_and_opened_again_while_lm_studio_starts(here, store, pc, monkeypatch):
    """The second one hands over to the LM Studio that is coming up, and ends at once."""
    pc.takes = 95
    pc.open_program(PROGRAM)
    pc.wait(20)

    def second(_program):
        ended = Program()
        ended.code = 0
        return ended

    monkeypatch.setattr(lm_studio, "open_program", second)
    keeper = Keeper(here, store, sleep=pc.wait, clock=pc.clock)
    keeper.start()
    said = finish(keeper)["said"]
    assert "closed" not in said and "still starting" in said
    _day(keeper, pc, 120)
    assert keeper.view(fresh=True)["state"] == "ready" and not pc.hidden


def test_closed_by_the_person_a_while_into_its_start(keeper, pc):
    pc.takes = 100
    pc.at_wait = lambda: pc.now > 1030 and pc.up_at and pc.close()
    keeper.start()
    assert "closed before it was ready" in finish(keeper)["said"] and pc.log == ["opened"]


@pytest.mark.parametrize("auto, models", [(True, {}), (False, {SMALL: 5 * GB})])
def test_the_server_switched_on_as_the_sentence_says(keeper, pc, auto, models):
    keeper.choose(auto=auto)
    pc.models, pc.server_starts = dict(models), False
    keeper.do("start")
    assert "didn't start its server" in finish(keeper)["said"]
    pc.server = True
    _day(keeper, pc, 60)
    assert keeper.view(fresh=True)["action"]["id"] == ("start" if models else "download")


def test_a_model_that_did_not_load_is_not_said_once_lm_studio_is_closed(keeper, pc):
    pc.fails_to_load = True
    keeper.start()
    finish(keeper)
    keeper.choose(auto=False)
    pc.close()
    assert keeper.view(fresh=True)["state"] == "closed"


def test_a_model_named_in_the_settings_file_that_is_there_is_not_called_missing(here, keeper, pc, monkeypatch):
    here.llm_model = SMALL
    pc.running = pc.server = True

    def only_loaded(request):  # LM Studio with loading on request switched off
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": key} for key in pc.loaded]})
        return pc.answer(request)

    _answers(monkeypatch, only_loaded)
    view = keeper.view()
    assert "isn't loaded" in view["said"] and "doesn't have it" not in view["said"]


@pytest.mark.parametrize("named", [True, False], ids=["in the settings file", "used last"])
def test_a_busy_lm_studio_is_not_remembered_as_another_program(here, keeper, pc, monkeypatch, named):
    if named:
        here.llm_model = SMALL
    else:
        local_llm.remember_model(here, SMALL)
    pc.running = pc.server = True

    def busy(request):
        if request.url.path.startswith("/api/"):
            raise httpx.ReadTimeout("slow", request=request)
        return pc.answer(request)

    _answers(monkeypatch, busy)
    keeper.view()
    pc.close()
    assert keeper.choices()["shown"] and keeper.view(fresh=True)["action"]["id"] == "start"


# The download ---------------------------------------------------------------------------------------------------


def test_a_night_asleep_in_mid_download_is_no_waiting(keeper, pc, empty):
    """Windows' own clock goes on while the computer sleeps."""

    def sleep():
        pc.now += 8 * 3600
        next(iter(pc.jobs.values()))["status"] = "failed"

    _until(keeper, pc, lambda view: (view["percent"] or 0) > 20, sleep)
    keeper.do("download")
    assert finish(keeper)["state"] == "ready"


@pytest.mark.parametrize("auto", [True, False])
def test_lm_studio_opened_again_with_its_server_on_goes_on_with_the_download(keeper, pc, empty, auto):
    keeper.choose(auto=auto)
    _until(keeper, pc, lambda view: (view["percent"] or 0) > 20, pc.close)
    keeper.do("download")
    assert finish(keeper)["state"] == "closed"
    pc.at_wait = lambda: None
    pc.running = pc.server = True
    _day(keeper, pc, 60)
    assert pc.jobs["job_1"]["status"] == "completed" and pc.log == ["opened", "server"]


def test_a_download_that_ended_while_closedesk_was_closed_and_was_forgotten(here, store, pc):
    keeper = Keeper(here, store, sleep=pc.wait, clock=pc.clock)
    model = model_choice.SUGGESTED[1]
    keeper._keep_download({"id": model.id, "name": model.name, "gb": model.gb, "job": "job_9"})
    pc.models = {model.id: int(model.gb * 1e9)}
    keeper.start()
    assert finish(keeper)["state"] == "ready" and pc.asked_for == []


def test_a_yes_never_downloads_another_model_than_the_page_showed(here, store, pc, monkeypatch):
    monkeypatch.setattr(model_roles, "_apple_silicon", lambda: True)
    pc.models = {}
    keeper = Keeper(here, store, sleep=pc.wait, clock=pc.clock)
    keeper.start()
    shown = finish(keeper)["suggested"]["name"]
    pc.free = int(8.8e9)
    other = keeper.view(fresh=True)["suggested"]["name"]  # another window of CloseDesk looks
    assert other != shown
    assert keeper.do("download", shown)["suggested"]["name"] == other, "the new offer is shown first"
    finish(keeper)
    assert pc.asked_for == []


def test_stop_with_lm_studio_closed_does_not_open_it(keeper, pc, empty):
    def both():
        pc.close()
        keeper.do("stop_download")

    _until(keeper, pc, lambda view: (view["percent"] or 0) > 20, both)
    keeper.do("download")
    finish(keeper)
    assert "stop" not in pc.log and not keeper._kept_download()


@pytest.mark.parametrize("follows", [True, False])
def test_stop_before_lm_studio_answered_the_yes(keeper, pc, empty, monkeypatch, follows):
    pc.can_stop = follows
    post = local_llm.httpx.post

    def slow(url, **kw):
        post(url, **kw)
        keeper.do("stop_download")
        raise httpx.ReadTimeout("60 s")

    monkeypatch.setattr(local_llm.httpx, "post", slow)
    keeper.do("download")
    assert "may go on" in finish(keeper)["said"] and pc.log[-1] == "stop", "whether it stopped can't be told"


def test_a_stop_just_as_the_download_gives_up_counts(here, store, keeper, pc, empty, monkeypatch):
    ends = keeper._ends

    def ended(state, said, *rest, **more):
        if "doesn't go on" in said:
            keeper.do("stop_download")
        return ends(state, said, *rest, **more)

    monkeypatch.setattr(keeper, "_ends", ended)
    _until(keeper, pc, lambda view: (view["percent"] or 0) > 20, lambda: setattr(pc, "no_internet", True))
    keeper.do("download")
    finish(keeper)
    assert not keeper._kept_download()


# Presses, with real threads -------------------------------------------------------------------------------------


def test_a_press_while_closedesk_starts_it_by_itself_shows_at_once(keeper, pc, monkeypatch):
    runs = pc.runs
    monkeypatch.setattr(lm_studio, "runs", lambda lms: time.sleep(0.5) or runs(lms))
    keeper.start()
    time.sleep(0.1)
    assert keeper.do("start")["state"] == "starting"
    assert finish(keeper)["state"] == "ready" and pc.log == ["opened", "server"]


def test_a_yes_while_closedesk_is_at_it_is_not_lost(here, store, pc, monkeypatch):
    pc.models, pc.running, pc.server = {}, True, True
    keeper = Keeper(here, store, sleep=pc.wait, clock=pc.clock)
    assert keeper.view()["action"]["id"] == "download"
    monkeypatch.setattr(lm_studio, "listening", lambda _url: (threading.current_thread().name == "lm-studio" and time.sleep(0.3)) or True)
    keeper.start()
    time.sleep(0.1)
    keeper.do("download")
    assert finish(keeper)["state"] == "ready" and len(pc.asked_for) == 1


def test_everything_at_once_opens_and_downloads_once(here, store, monkeypatch):
    pc = Computer(monkeypatch, models=())
    pc.takes = 3
    for name in ("runs", "start_server"):
        slow = getattr(pc, name)
        monkeypatch.setattr(lm_studio, name, lambda *a, slow=slow: time.sleep(0.02) or slow(*a))
    keeper = Keeper(here, store, sleep=lambda s: time.sleep(0.01) or pc.wait(s), clock=pc.clock)
    until, wrong, slowest = time.monotonic() + 3, [], [0.0]
    steps = [keeper.view, lambda: keeper.do("start"), keeper.tick, lambda: keeper.do("download"), lambda: keeper.view(fresh=True), keeper.start]

    def someone(number: int) -> None:
        while time.monotonic() < until:
            began = time.monotonic()
            number += 1
            try:
                steps[number % len(steps)]()
            except Exception as exc:  # noqa: BLE001 - said below
                wrong.append(repr(exc))
            slowest[0] = max(slowest[0], time.monotonic() - began)

    everyone = [threading.Thread(target=someone, args=(number,)) for number in range(8)]
    [each.start() for each in everyone]
    [each.join() for each in everyone]
    if finish(keeper)["state"] == "no_model":  # between all the other presses the offer was never shown: no yes counted
        assert pc.asked_for == [] and keeper.do("download")["state"] == "starting"
        finish(keeper)
    assert not wrong and pc.log.count("opened") == 1 and not pc.hidden and len(pc.asked_for) == 1 and slowest[0] < 5


# The mail that waited for the model -----------------------------------------------------------------------------


class Job:
    """The page's background job: ``running`` looks at it find it running first."""

    def __init__(self, result: dict, running: int = 0) -> None:
        self.result, self.running, self.started, self.stopping = result, running, [], False

    def snapshot(self) -> dict:
        self.running -= 1
        return {"state": "running" if self.running >= 0 else "idle", "result": self.result}

    def start(self, _run, about=None) -> bool:
        self.started.append(about)
        return True


class Waiting:
    def counts(self) -> dict:
        return {"waiting_on_bionic": 7}


@pytest.mark.parametrize("result, running, read", [
    ({"model": "", "model_note": ""}, 1, True),  # filed without a model
    ({"model": SMALL, "model_note": ""}, 1, False),  # read with it, to its end, while this waited
    ({"model": SMALL, "model_note": "Stopped reading: LM Studio stopped answering."}, 1, True),
    ({"model": SMALL, "model_note": ""}, 0, True),  # this morning's: the mail that waits came since
])
def test_waiting_mail_is_read_once_the_model_is_ready(here, monkeypatch, result, running, read):
    monkeypatch.setattr(services.time, "sleep", lambda _s: None)
    job = Job(result, running)
    services.read_with_model(Waiting(), here, job)
    assert len(job.started) == read


def test_after_stop_nothing_is_read(here):
    job = Job({"model": ""})
    job.stopping = True
    services.read_with_model(Waiting(), here, job)
    assert not job.started


def test_a_model_the_person_loaded_themselves_reads_the_mail_once(here, store, pc):
    ready = []
    keeper = Keeper(here, store, sleep=pc.wait, clock=pc.clock, on_ready=lambda: ready.append(1))
    pc.fails_to_load = True
    keeper.start()
    finish(keeper)
    pc.loaded.append(SMALL)
    _day(keeper, pc, 300)
    time.sleep(0.2)
    assert ready == [1]


def test_started_again_right_after_it_closed_the_mail_is_read_again(here, store, pc):
    ready = []
    keeper = Keeper(here, store, sleep=pc.wait, clock=pc.clock, on_ready=lambda: ready.append(1))
    keeper.start()
    finish(keeper)
    pc.close()
    keeper.do("start")  # before CloseDesk took it for gone
    finish(keeper)
    time.sleep(0.2)
    assert ready == [1, 1]


def test_spotlight_takes_no_lm_studio_from_a_disk_image_or_downloads(monkeypatch):
    from types import SimpleNamespace

    found = "/Volumes/LM Studio/LM Studio.app\n/Users/ann/Downloads/invoice/LM Studio.app\n/Users/ann/Tools/LM Studio.app\n"
    monkeypatch.setattr(lm_studio.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=found))
    lm_studio._spotlight.cache_clear()
    assert lm_studio._spotlight(1) == ["/Users/ann/Tools/LM Studio.app"]
    lm_studio._spotlight.cache_clear()
