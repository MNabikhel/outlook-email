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

from controller_inbox import fraud, lm_studio, local_llm, model_choice, model_ready, model_roles, overnight, services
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
    for _ in range(20):  # a page asks every few seconds
        pc.wait(10)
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
    """The page's background job: found running ``running`` times first. ``busy``: how many of its runs find the
    overnight schedule reading."""

    def __init__(self, result: dict, running: int = 0, busy: int = 0) -> None:
        self.result, self.running, self.busy, self.runs, self.stopping = result, running, busy, 0, False

    def snapshot(self) -> dict:
        self.running -= 1
        return {"state": "running" if self.running >= 0 else "idle", "result": self.result}

    def start(self, run, about=None) -> bool:
        self.runs += 1
        self.stopping = False
        self.result = run(lambda *_: None)
        return True


@pytest.fixture
def read(here, monkeypatch):
    """Have a job's waiting mail read, and say how many runs it took."""

    def once(job: Job) -> int:
        def run(*_a, **_k):
            if job.busy:
                job.busy -= 1
                raise overnight.RunBusy()
            return {"model": SMALL}

        monkeypatch.setattr(overnight, "run_overnight", run)
        monkeypatch.setattr(services.time, "sleep", lambda _s: None)
        services.read_with_model(Waiting(), here, job)
        return job.runs

    return once


class Waiting:
    def counts(self) -> dict:
        return {"waiting_on_bionic": 7}


def test_mail_held_as_possible_fraud_is_not_read_then_either(settings, loaded, monkeypatch):
    """The real run, on the sample mailbox: 18 of its 19 emails are read, and the held one stays held."""
    packets: list[str] = []

    class Reader:
        model, stopped = SMALL, False
        stats = local_llm.ReaderStats()

        def __init__(self, *_a, **_k) -> None: ...
        def __enter__(self): return self
        def __exit__(self, *_a) -> None: ...

        def read(self, packet, *_a, **_k):
            packets.append(str(packet))
            return None

    (held,) = [email for email in loaded.list_emails() if fraud.attachments_locked(email)]
    monkeypatch.setattr(overnight, "LocalReader", Reader)
    monkeypatch.setattr(overnight, "llm_active", lambda _settings: True)
    monkeypatch.setattr(model_choice, "ready_to_read", lambda *_a, **_k: {})
    services.read_with_model(loaded, settings, Job({}))
    assert len(packets) == 18 and not any(held.subject in packet for packet in packets)
    assert fraud.attachments_locked(loaded.get_email(held.id))


@pytest.mark.parametrize("result, running, runs", [
    ({"model": "", "model_note": ""}, 1, 1),  # filed without a model
    ({"model": SMALL, "model_note": ""}, 1, 0),  # read with it, to its end, while this waited
    ({"model": SMALL, "model_note": "Stopped reading: LM Studio stopped answering."}, 1, 1),
    ({"model": SMALL, "model_note": ""}, 0, 1),  # this morning's: the mail that waits came since
])
def test_waiting_mail_is_read_once_the_model_is_ready(read, result, running, runs):
    assert read(Job(result, running)) == runs


@pytest.mark.parametrize("running, runs", [(1, 0), (0, 1)], ids=["the reading now", "something hours ago"])
def test_stop_counts_for_what_was_stopped(read, running, runs):
    job = Job({"model": ""}, running)
    job.stopping = True
    assert read(job) == runs


def test_the_overnight_run_going_on_is_waited_for(read):
    assert read(Job({}, busy=2)) == 3


# What the review found ------------------------------------------------------------------------------------------


def test_load_the_model_tries_again_what_failed_a_moment_ago(keeper, pc):
    pc.running = pc.server = True
    local_llm._chat_load_failed[SMALL] = time.monotonic()  # by the reading as CloseDesk opened
    keeper.start()
    view = finish(keeper)
    assert view["state"] == "failed" and "free memory" in view["said"]
    keeper.do("start")
    assert finish(keeper)["state"] == "ready"


def test_with_the_memory_not_told_it_says_so_or_loads_what_was_just_downloaded(keeper, pc, monkeypatch):
    monkeypatch.setattr(model_roles, "computer_memory", lambda: 0)
    keeper.start()
    view = finish(keeper)
    assert view["state"] == "failed" and "Choose one in Settings" in view["said"]
    pc.models = {}
    assert keeper.view(fresh=True)["state"] in ("failed", "no_model")
    keeper.do("again")
    assert finish(keeper)["action"]["id"] == "download"
    keeper.do("download")
    assert finish(keeper)["state"] == "ready"


def test_a_slow_answer_long_ago_says_nothing_about_now(keeper, pc, monkeypatch):
    pc.running = pc.server = True

    def silent(request):
        raise httpx.ReadTimeout("slow", request=request)

    _answers(monkeypatch, silent)
    assert keeper.view()["state"] == "starting"
    pc.wait(600)
    assert keeper.view(fresh=True)["state"] == "starting"


def test_a_load_that_went_with_lm_studio_is_not_said(keeper, pc):
    local_llm._pending_loads[SMALL] = time.monotonic()
    keeper.start()
    assert finish(keeper)["state"] == "ready" and not local_llm._pending_loads


def test_with_the_box_unticked_waiting_mail_is_still_read_once_a_model_answers(here, store, pc):
    ready = []
    keeper = Keeper(here, store, sleep=pc.wait, clock=pc.clock, on_ready=lambda: ready.append(1))
    keeper.choose(auto=False)
    _day(keeper, pc, 60)
    pc.running = pc.server = True
    pc.loaded.append(SMALL)
    _day(keeper, pc, 60)
    time.sleep(0.2)
    assert ready == [1] and pc.log == []


def test_another_model_is_used_while_a_download_is_paused_and_going_on_there_is_noticed(keeper, pc, empty):
    def pause():
        next(iter(pc.jobs.values()))["status"] = "paused"

    _until(keeper, pc, lambda view: (view["percent"] or 0) > 20, pause)
    keeper.do("download")
    assert "paused" in finish(keeper)["said"]
    pc.at_wait = lambda: None
    pc.models[SMALL] = 5 * GB  # downloaded in LM Studio itself
    _day(keeper, pc, 60)
    assert keeper.view(fresh=True)["model"] == SMALL
    pc.models, pc.loaded = {}, []
    keeper._told, keeper._trouble, keeper._about = False, model_ready._view("downloading", "paused", model_ready.GO_ON), "download"
    next(iter(pc.jobs.values()))["status"] = "downloading"
    _day(keeper, pc, 30)
    assert keeper.view(fresh=True)["state"] == "ready" and len(pc.asked_for) == 1 and not keeper._paused()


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


# LM Studio closed, open without its server, or not told ---------------------------------------------------------


OTHER = "made-up/other-4b"


def _asked(monkeypatch, pc) -> list[float]:
    """When ``lms`` is asked whether LM Studio runs."""
    asked, runs = [], lm_studio.runs
    monkeypatch.setattr(lm_studio, "runs", lambda lms: asked.append(pc.now) or runs(lms))
    return asked


@pytest.mark.parametrize("closed_after", [20, 50, 70, 85])
def test_an_old_lms_and_the_person_closing_it_while_it_starts_no_hidden_one(keeper, pc, closed_after):
    pc.old_lms, begun = True, pc.now

    def closes():
        if pc.now - begun >= closed_after and pc.program.code is None:
            pc.close()

    pc.at_wait = closes
    keeper.start()
    assert "closed before it was ready" in finish(keeper)["said"] and pc.log == ["opened"] and not pc.hidden


def test_an_old_lms_and_one_that_is_open_already_gets_its_server(keeper, pc, monkeypatch):
    pc.old_lms = pc.running = True

    def second(_program):  # it hands over to the first, and ends
        pc.log.append("opened")
        ended = Program()
        ended.code = 0
        return ended

    monkeypatch.setattr(lm_studio, "open_program", second)
    keeper.do("start")
    assert finish(keeper)["state"] == "ready" and pc.log == ["opened", "server"] and not pc.hidden


def test_an_lms_this_computer_refuses_is_not_tried_again_until_a_press(keeper, pc, monkeypatch):
    asked = _asked(monkeypatch, pc)
    pc.refuses_lms = True
    keeper.start()
    finish(keeper)
    _day(keeper, pc, 3600)
    assert keeper.view(fresh=True)["state"] == "blocked" and len(asked) == 1
    pc.refuses_lms = False
    keeper.do("again")
    assert finish(keeper)["state"] == "ready"


@pytest.mark.parametrize("says", ["half", "refused"])
@pytest.mark.parametrize("seconds, state", [(8, "ready"), (100_000, "blocked")])
def test_an_lms_still_being_put_in_place_at_the_first_opening(here, store, monkeypatch, says, seconds, state):
    pc = Computer(monkeypatch, opened_before=False)
    keeper, runs = Keeper(here, store, sleep=pc.wait, clock=pc.clock), pc.runs
    whole = pc.now + pc.takes + seconds
    tries = []
    monkeypatch.setattr(lm_studio, "runs", lambda lms: tries.append(1) or (runs(lms) if pc.now >= whole else says))
    keeper.do("start")
    assert finish(keeper)["state"] == state and len(tries) < 12


def test_one_slow_answer_does_not_undo_what_the_person_switched_off(keeper, pc, monkeypatch):
    keeper.start()
    finish(keeper)
    for _ in range(2):
        pc.server, pc.loaded = False, []
        _day(keeper, pc, 300)
    log, runs = list(pc.log), lm_studio.runs
    assert log == ["opened", "server", "server"] and pc.running
    view = keeper.view(fresh=True)
    assert "server was switched off again" in view["said"] and "LM Studio was closed" not in view["said"] and view["action"]["id"] == "start"
    for slow in ("late", "unknown", "half"):
        monkeypatch.setattr(lm_studio, "runs", lambda _lms, slow=slow: slow)
        _day(keeper, pc, 200)
        monkeypatch.setattr(lm_studio, "runs", runs)
        _day(keeper, pc, 300)
    assert pc.log == log and not pc.server
    pc.close()  # now LM Studio itself, too
    _day(keeper, pc, 200)
    assert "LM Studio was closed again" in keeper.view(fresh=True)["said"]
    pc.running = True
    _day(keeper, pc, 200)
    assert pc.log == [*log, "server"] and keeper.view(fresh=True)["state"] == "ready"


def test_left_closed_lms_is_asked_less_and_less_and_at_once_with_settings_open(keeper, pc, monkeypatch):
    keeper.start()
    finish(keeper)
    for _ in range(2):
        pc.close()
        _day(keeper, pc, 200)
    asked = _asked(monkeypatch, pc)
    _day(keeper, pc, 8 * 3600)
    assert len(asked) < 8 * 40
    pc.running = True
    for _ in range(2):  # the line in Settings asks every ten seconds
        pc.wait(10)
        keeper.view()
        keeper.tick()
    assert finish(keeper)["state"] == "ready" and not pc.hidden


# An address of the person's own ---------------------------------------------------------------------------------


def test_at_another_port_lm_studio_is_only_opened_when_asked_or_known_there(here, store, pc, monkeypatch):
    here.llm_base_url = "http://127.0.0.1:8080/v1"
    ports, start = [], pc.start_server
    monkeypatch.setattr(lm_studio, "start_server", lambda lms, port, seconds: ports.append(port) or start(lms, 1234, seconds))
    keeper = Keeper(here, store, sleep=pc.wait, clock=pc.clock)
    keeper.start()
    view = finish(keeper)
    _day(keeper, pc, 600)
    pc.running = True  # for something else: its server isn't switched on at that port either
    _day(keeper, pc, 600)
    assert ports == [] and pc.log == [] and "8080" in view["said"] and view["action"]["id"] == "start"
    keeper.do("start")
    assert finish(keeper)["state"] == "ready" and ports == [8080]
    pc.close()
    tomorrow = Keeper(here, store, sleep=pc.wait, clock=pc.clock)
    tomorrow.start()
    assert finish(tomorrow)["state"] == "ready" and ports == [8080, 8080], "LM Studio has answered there"


# A download that didn't come, and a model that did --------------------------------------------------------------


@pytest.mark.parametrize("auto", [True, False])
@pytest.mark.parametrize("how", ["never began", "stopped on the way"])
def test_another_model_is_used_when_the_download_does_not_come(here, store, keeper, pc, empty, how, auto):
    if how == "never began":
        pc.no_internet = True
    else:
        _until(keeper, pc, lambda view: (view["percent"] or 0) > 10, lambda: setattr(pc, "no_internet", True))
    keeper.do("download")
    assert finish(keeper)["state"] == "failed"
    pc.at_wait = lambda: None
    asked = len(pc.asked_for)
    keeper.choose(auto=auto)
    pc.models = {OTHER: 3 * GB}
    if auto:
        _day(keeper, pc, 60)
    else:
        view = keeper.view(fresh=True)
        assert view["action"]["label"] == "Load the model"
        keeper.do(view["action"]["id"])
        finish(keeper)
    assert keeper.view(fresh=True)["model"] == OTHER and pc.loads == [OTHER]
    pc.no_internet = False
    pc.close()
    tomorrow = Keeper(here, store, sleep=pc.wait, clock=pc.clock)
    tomorrow.do("start")
    finish(tomorrow)
    _day(tomorrow, pc, 600)
    assert len(pc.asked_for) == asked and pc.loads == [OTHER, OTHER], "the download nobody needs isn't gone on with"


def test_another_model_put_there_while_closedesk_was_closed_comes_before_the_download(here, store, keeper, pc, empty):
    pc.no_internet = True
    keeper.do("download")
    finish(keeper)
    pc.close()
    pc.no_internet, pc.models = False, {OTHER: 3 * GB}
    tomorrow = Keeper(here, store, sleep=pc.wait, clock=pc.clock)
    tomorrow.start()
    assert finish(tomorrow)["model"] == OTHER and len(pc.asked_for) == 1


def test_a_download_that_goes_well_is_not_given_up_for_another_model(keeper, pc, empty):
    _until(keeper, pc, lambda view: (view["percent"] or 0) > 10, lambda: pc.models.update({OTHER: 3 * GB}))
    keeper.do("download")
    assert finish(keeper)["state"] == "ready" and pc.asked_for[0] in pc.models


# "Open LM Studio when CloseDesk opens" unticked -----------------------------------------------------------------


def test_unticked_an_open_lm_studio_is_not_called_closed(keeper, pc):
    keeper.choose(auto=False)
    pc.running = True
    view = keeper.view()
    assert "is open, but its server is off" in view["said"] and view["action"]["id"] == "start"
    _day(keeper, pc, 600)
    assert pc.log == []
    keeper.do("start")
    assert finish(keeper)["state"] == "ready" and pc.log == ["server"]


@pytest.mark.parametrize("why", ["refused", "not found"])
@pytest.mark.parametrize("opened_after", [0, 30, 1800])
def test_unticked_closedesk_goes_on_by_itself_where_it_said_so(keeper, pc, monkeypatch, why, opened_after):
    keeper.choose(auto=False)
    if why == "refused":
        pc.refuses = True
    else:
        monkeypatch.setattr(lm_studio, "look", lambda: lm_studio.Place("", LMS))
        assert "goes on by itself" not in keeper.view()["said"], "nobody pressed anything yet"
    if not opened_after:  # just as the press ends
        ends = keeper._ends
        monkeypatch.setattr(keeper, "_ends", lambda *a, **k: setattr(pc, "running", True) or ends(*a, **k))
    keeper.do("start")
    view = finish(keeper)
    if opened_after:
        assert "goes on by itself" in view["said"]
        _day(keeper, pc, opened_after)
        assert pc.log == []
    pc.running = True
    _day(keeper, pc, model_ready.SELDOM_SECONDS + 10)
    assert keeper.view(fresh=True)["state"] == "ready" and pc.log == ["server"]


# The model goes, and LM Studio stays ----------------------------------------------------------------------------


@pytest.mark.parametrize("auto", [True, False])
@pytest.mark.parametrize("then", ["download", "the same again", "another"])
def test_mail_that_waited_for_the_next_model_is_read_by_it(here, store, pc, then, auto):
    ready = []
    keeper = Keeper(here, store, sleep=pc.wait, clock=pc.clock, on_ready=lambda: ready.append(1))
    keeper.start()
    finish(keeper)
    keeper.choose(auto=auto)
    _day(keeper, pc, 600)
    pc.models, pc.loaded = {}, []
    _day(keeper, pc, 120)
    if then == "download":
        keeper.do(keeper.view(fresh=True)["action"]["id"])
    else:
        pc.models = {SMALL if then == "the same again" else OTHER: 3 * GB}
        _day(keeper, pc, 60)
        if action := keeper.view(fresh=True)["action"]:  # unticked, CloseDesk loads no other by itself
            assert not auto
            keeper.do(action["id"])
    assert finish(keeper)["state"] == "ready"
    _day(keeper, pc, 3600)
    time.sleep(0.2)
    assert ready == [1, 1]


def test_a_model_the_person_unloaded_is_not_loaded_again(keeper, pc, monkeypatch):
    keeper.start()
    finish(keeper)

    def only_loaded(request):  # LM Studio with loading on request switched off
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": key} for key in pc.loaded]})
        return pc.answer(request)

    _answers(monkeypatch, only_loaded)
    pc.loaded = []
    local_llm._status_cache.clear()
    _day(keeper, pc, 600)
    assert pc.loads == [SMALL] and keeper.view(fresh=True)["action"]["label"] == "Load the model"


def test_an_lm_studio_too_busy_to_list_its_models_is_not_said_to_have_none(keeper, pc, monkeypatch):
    pc.running = pc.server = True

    def busy(request):
        if request.url.path.startswith("/api/"):
            raise httpx.ReadTimeout("slow", request=request)
        return pc.answer(request)

    _answers(monkeypatch, busy)
    for _ in range(20):
        view = keeper.view(fresh=True)
        assert view["state"] == "starting" and "busy" in view["said"]
        pc.wait(10)
    _answers(monkeypatch, pc.answer)
    local_llm._status_cache.clear()
    _day(keeper, pc, 60)
    assert keeper.view(fresh=True)["state"] == "ready"


# On another computer, and a no after a yes -----------------------------------------------------------------------


@pytest.mark.parametrize("press", ["start", "again"])
def test_a_page_left_open_does_nothing_to_an_lm_studio_on_another_computer(here, store, pc, monkeypatch, press):
    """The yes to a download was given for this computer, and the model's address was changed since."""
    pc.models, pc.running, pc.server = {}, True, True
    offered = model_choice.SUGGESTED[0]
    Keeper(here, store)._keep_download({"id": offered.id, "name": offered.name, "gb": offered.gb})
    here.llm_base_url = "http://192.168.1.20:1234/v1"
    keeper = Keeper(here, store, sleep=pc.wait, clock=pc.clock)
    keeper.do(press)
    assert finish(keeper)["state"] == "elsewhere" and pc.asked_for == pc.loads == []


@pytest.mark.parametrize("how", ["disk full", "LM Studio closed", "CloseDesk closed"])
def test_a_not_now_after_the_yes_ends_a_download_that_broke_off(here, store, keeper, pc, empty, how):
    def broke():
        if how == "disk full":
            pc.free = int(1e8)
            [job.update(status="failed") for job in pc.jobs.values()]
        else:
            pc.close()

    _until(keeper, pc, lambda view: (view["percent"] or 0) >= 10, broke)
    keeper.do("download")
    assert "download" in finish(keeper)["said"] and keeper._kept_download()
    keeper = keeper if how != "CloseDesk closed" else Keeper(here, store, sleep=pc.wait, clock=pc.clock)
    keeper.not_now()
    assert keeper._kept_download() is None
    pc.free, asked = int(200e9), len(pc.asked_for)
    again = Keeper(here, store, sleep=pc.wait, clock=pc.clock)  # the next morning
    again.start()
    offer = finish(again)
    _day(again, pc, 300)
    assert offer["action"]["id"] == "download" and len(pc.asked_for) == asked, "offered again, and nothing downloaded"
    pc.at_wait, pc.a_look = lambda: None, 1e9
    again.do("download")  # and later yes
    assert finish(again)["state"] == "ready" and len(pc.asked_for) == asked + 1


def test_a_not_now_while_another_window_downloads_stops_it(keeper, pc, empty):
    _until(keeper, pc, lambda view: (view["percent"] or 0) >= 10, keeper.not_now)
    keeper.do("download")
    assert finish(keeper)["action"]["id"] == "download" and pc.log.count("stop") == 1 and pc.jobs == {}


def test_a_not_now_with_no_download_changes_nothing(keeper, pc):
    pc.server_starts = False
    keeper.start()
    ended = finish(keeper)
    keeper.not_now()
    assert keeper.view(fresh=True) == ended and "server" in ended["said"]


def test_a_look_that_finds_it_closed_counts_for_every_page(here, keeper, pc):
    """What was answered half a minute ago is kept for the pages: the side bar said On beside "stopped answering"."""
    keeper.start()
    assert finish(keeper)["state"] == "ready" and keeper.known(local_llm.check_model(here))["state"] == "ready"
    pc.close()
    closed = keeper.view(fresh=True)
    assert closed["state"] == "closed" and keeper.known(local_llm.check_model(here)) == closed


def test_closed_while_it_loads_the_model_it_is_brought_back_and_loads_it(keeper, pc, monkeypatch):
    """LM Studio said nothing against the model: it was gone. Brought back, it was told to be short of memory instead."""

    def closes(request):
        if request.url.path == "/api/v1/models/load" and pc.log.count("opened") == 1:
            pc.close()
            raise httpx.RemoteProtocolError("server disconnected", request=request)
        return pc.answer(request)

    client = httpx.Client(transport=httpx.MockTransport(closes))
    monkeypatch.setattr(local_llm.httpx, "post", lambda url, **kw: client.post(url, json=kw.get("json"), headers=kw.get("headers")))
    keeper.start()
    assert finish(keeper)["state"] == "closed" and not local_llm.load_failed_lately(SMALL)
    _day(keeper, pc, 120)
    assert pc.log == ["opened", "server"] * 2 and pc.loads == [SMALL] and keeper.view(fresh=True)["state"] == "ready"
