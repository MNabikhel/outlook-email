"""The local model gets ready by itself (model_ready.py), on a made-up computer (stand_in_lm_studio.py)."""

from __future__ import annotations

import threading

import pytest
from stand_in_lm_studio import GB, SMALL, Computer, finish

from controller_inbox import model_choice, model_ready, model_roles
from controller_inbox.model_ready import Keeper

STATES = {"off", "not_installed", "never_opened", "closed", "starting", "no_model", "downloading", "loading", "ready", "blocked", "elsewhere", "failed"}


@pytest.fixture
def here(settings, monkeypatch):
    """A 16 GB computer that uses a model, at LM Studio's usual address."""
    settings.llm, settings.llm_base_url = None, "http://127.0.0.1:1234/v1"
    settings.ensure_data_dir()
    monkeypatch.setattr(model_roles, "computer_memory", lambda: 16 * GB)
    return settings


@pytest.fixture
def pc(here, monkeypatch):
    return Computer(monkeypatch)


@pytest.fixture
def keeper(here, store, pc):
    return Keeper(here, store, sleep=pc.wait, clock=pc.clock)


def test_a_closed_lm_studio_is_opened_with_its_window_and_only_then_asked_for_its_server(keeper, pc):
    assert keeper.view()["state"] == "closed" and pc.log == [], "looking starts nothing"
    keeper.start()
    ready = finish(keeper)
    assert pc.log == ["opened", "server"] and not pc.hidden
    assert ready["state"] == "ready" and ready["model"] == SMALL and pc.loads == [SMALL]


def test_an_answer_has_the_shape_the_pages_agreed_on(keeper):
    view = keeper.view()
    assert set(view) == {"state", "said", "action", "percent", "model", "suggested"}
    assert view["state"] in STATES and set(view["action"]) == {"id", "label"}


def test_a_slow_one_is_waited_for_and_two_presses_open_it_once(keeper, pc):
    pc.takes = 95
    said = []
    pc.at_wait = lambda: said.append((keeper.start(by_person=True), keeper.view()["state"]))
    keeper.start()
    assert finish(keeper)["state"] == "ready" and pc.log == ["opened", "server"]
    assert set(said[:80]) == {(False, "starting")}


def test_presses_at_the_same_moment_open_it_once(keeper, pc):
    everyone = threading.Barrier(8)

    def press():
        everyone.wait()
        keeper.do("start")

    presses = [threading.Thread(target=press) for _ in range(8)]
    [press.start() for press in presses]
    [press.join() for press in presses]
    assert finish(keeper)["state"] == "ready" and pc.log.count("opened") == 1


def test_one_that_runs_already_is_left_as_it_is(keeper, pc):
    pc.running = True
    keeper.start()
    assert finish(keeper)["state"] == "ready" and pc.log == ["server"]


def test_without_its_window_when_settings_says_so(keeper, pc):
    keeper.choose(window=False)
    keeper.start()
    assert finish(keeper)["state"] == "ready" and pc.log == ["server"] and pc.hidden


def test_closed_while_it_starts_no_hidden_one_is_started_behind_the_person(keeper, pc):
    pc.closes_at_once = True
    keeper.start()
    ended = finish(keeper)
    assert ended["state"] == "closed" and "didn't open" in ended["said"] and pc.log == ["opened"]
    pc.closes_at_once = False
    keeper.do(ended["action"]["id"])
    assert finish(keeper)["state"] == "ready" and not pc.hidden


def test_one_that_never_comes_up_is_given_up_on(keeper, pc):
    pc.takes = 100_000
    keeper.start()
    ended = finish(keeper)
    assert ended["state"] == "failed" and "may still be starting" in ended["said"] and ended["action"]["id"] == "again"
    assert pc.log == ["opened"]


@pytest.mark.parametrize("what", ["refuses", "refuses_lms"])
def test_a_computer_that_refuses_it_says_so_and_nothing_is_tried_another_way(keeper, pc, what):
    setattr(pc, what, True)
    keeper.start()
    ended = finish(keeper)
    assert ended["state"] == "blocked" and "didn't let CloseDesk" in ended["said"] and not pc.hidden and "server" not in pc.log


def test_an_older_lms_that_cant_say_whether_it_runs(keeper, pc):
    pc.old_lms, pc.takes = True, 3
    keeper.start()
    assert finish(keeper)["state"] == "ready" and pc.log == ["opened", "server"] and not pc.hidden


def test_a_server_that_does_not_start(keeper, pc):
    pc.server_starts = False
    keeper.start()
    ended = finish(keeper)
    assert ended["state"] == "failed" and "Developer tab" in ended["said"]


# Who it is not for ---------------------------------------------------------------------------------------------


def test_nothing_for_someone_who_turned_the_model_off(here, keeper, pc):
    here.llm = False
    assert not keeper.start() and not keeper.start(by_person=True)
    assert keeper.do("start")["state"] == "off" and pc.log == []


def test_nothing_for_someone_without_lm_studio(here, store, monkeypatch):
    pc = Computer(monkeypatch, installed=False)
    keeper = Keeper(here, store, sleep=pc.wait, clock=pc.clock)
    keeper.start()
    view = finish(keeper)
    assert view["state"] == "not_installed" and view["action"]["id"] == "get" and pc.log == []
    opened = []
    monkeypatch.setattr(model_ready.webbrowser, "open", opened.append)
    keeper.do("get")
    assert opened == ["https://lmstudio.ai/download"]


def test_a_computer_lm_studio_does_not_run_on_is_told_so_and_offered_nothing(here, store, monkeypatch):
    pc = Computer(monkeypatch, installed=False)
    monkeypatch.setattr(model_ready.lm_studio, "cannot_run", lambda: "LM Studio doesn't run on a Mac with an Intel chip.")
    view = Keeper(here, store, sleep=pc.wait, clock=pc.clock).view()
    assert "Intel" in view["said"] and view["action"] is None


@pytest.mark.parametrize("url", ["http://192.168.1.20:1234/v1", "http://127.0.0.1:11434/v1"])
def test_nothing_is_opened_for_a_model_elsewhere_or_ollamas(here, keeper, pc, url):
    here.llm_base_url = url
    assert not keeper.start() and not keeper.start(by_person=True) and pc.log == []
    assert (keeper.view()["state"] == "elsewhere") == ("192" in url)


def test_the_setting_off_opens_nothing_by_itself_but_the_button_still_does(keeper, pc, monkeypatch):
    keeper.choose(auto=False)
    monkeypatch.setattr(Keeper, "_watch", lambda self: None)
    keeper.begin()
    for _ in range(20):
        pc.wait(10)
        keeper.tick()
    assert pc.log == []
    keeper.do("start")
    assert finish(keeper)["state"] == "ready"


# The first time ------------------------------------------------------------------------------------------------


def test_installed_and_never_opened_waits_for_the_person_and_then_does_the_rest(here, store, monkeypatch):
    pc = Computer(monkeypatch, opened_before=False)
    pc.takes = 400  # the person reads LM Studio's welcome
    keeper = Keeper(here, store, sleep=pc.wait, clock=pc.clock)
    keeper.start()
    view = finish(keeper)
    assert view["state"] == "never_opened" and pc.log == []
    assert keeper.do(view["action"]["id"])["state"] == "starting"
    assert finish(keeper)["state"] == "ready" and pc.log == ["opened", "server"] and not pc.hidden


def test_installed_while_closedesk_is_open_it_carries_on_by_itself(here, store, monkeypatch):
    pc = Computer(monkeypatch, installed=False)
    keeper = Keeper(here, store, sleep=pc.wait, clock=pc.clock)
    keeper.tick()
    pc.installed = True
    keeper.tick()
    assert finish(keeper)["state"] == "never_opened" and pc.log == []
    pc.has_lms = pc.running = True  # its installer opened it, or the person did
    keeper.tick()
    assert finish(keeper)["state"] == "ready" and pc.log == ["server"]


# During the day ------------------------------------------------------------------------------------------------


def _day(keeper, pc, seconds: float) -> None:
    for _ in range(int(seconds // 10)):
        pc.wait(10)
        keeper.tick()
        if keeper._worker is not None:
            keeper._worker.join(20)


def test_closed_during_the_day_it_is_brought_back_once_and_then_left_alone(keeper, pc):
    keeper.start()
    finish(keeper)
    _day(keeper, pc, 60)
    pc.close()
    _day(keeper, pc, 20)
    assert pc.log == ["opened", "server"], "not at once: LM Studio opens itself again after an update"
    _day(keeper, pc, 120)
    assert pc.log == ["opened", "server"] * 2 and keeper.view(fresh=True)["state"] == "ready"
    pc.close()
    _day(keeper, pc, 3600)
    left = keeper.view(fresh=True)
    assert pc.log == ["opened", "server"] * 2 and left["state"] == "closed" and "leaves it closed" in left["said"]
    # The person opens it themselves: its server is started for them, in two minutes at most.
    pc.running = True
    _day(keeper, pc, model_ready.SELDOM_SECONDS)
    assert pc.log[-1] == "server" and len(pc.log) == 5 and keeper.view(fresh=True)["state"] == "ready"


def test_after_the_computer_slept_it_is_brought_back_again(keeper, pc):
    keeper.start()
    finish(keeper)
    for morning in (2, 3):
        _day(keeper, pc, 60)
        pc.asleep += 8 * 3600
        pc.close()
        _day(keeper, pc, 120)
        assert pc.log.count("opened") == morning and keeper.view(fresh=True)["state"] == "ready"


def test_a_model_downloaded_in_lm_studio_itself_is_loaded(keeper, pc):
    pc.models = {}
    keeper.start()
    assert finish(keeper)["state"] == "no_model"
    _day(keeper, pc, 30)
    pc.models = {SMALL: 5 * GB}
    _day(keeper, pc, 60)
    assert keeper.view(fresh=True)["state"] == "ready"


# The download ---------------------------------------------------------------------------------------------------


@pytest.fixture
def empty(keeper, pc):
    """LM Studio runs with no chat model in it, and one is offered."""
    pc.models = {}
    pc.a_look = 1e8
    keeper.start()
    offer = finish(keeper)
    assert offer["state"] == "no_model" and offer["action"]["id"] == "download" and pc.asked_for == []
    return offer


def _until(keeper, pc, there, then):
    """Call ``then`` once, while CloseDesk waits, as soon as ``there(view)``. Returns what was seen on the way."""
    seen, done = [], []

    def wait():
        seen.append(keeper.view())
        if not done and there(seen[-1]):
            done.append(True)
            then()

    pc.at_wait = wait
    return seen


def test_no_model_is_offered_with_its_size_and_never_downloaded_without_the_yes(keeper, pc, empty):
    assert empty["suggested"]["name"] in empty["said"] and f"{empty['suggested']['gb']:.1f} GB" in empty["said"]
    _day(keeper, pc, 3600)
    assert pc.asked_for == [] and pc.jobs == {}


def test_a_yes_to_nothing_that_was_shown_downloads_nothing(keeper, pc):
    pc.models, pc.running, pc.server = {}, True, True
    assert keeper.do("download")["action"]["id"] == "download", "the offer comes first"
    finish(keeper)
    assert pc.asked_for == []


def test_after_one_yes_it_is_downloaded_with_true_progress_and_loaded(keeper, pc, empty):
    seen = _until(keeper, pc, lambda view: False, lambda: None)
    keeper.do("download")
    ready = finish(keeper)
    assert ready["state"] == "ready" and len(pc.asked_for) == 1 and pc.loads == pc.asked_for
    steps = [view["percent"] for view in seen if view["state"] == "downloading" and view["percent"] is not None]
    assert steps == sorted(steps) and steps[0] < 10 and steps[-1] == 97 and len(set(steps)) > 30
    assert "2.0 of 4.0 GB" in " ".join(view["said"] for view in seen)


@pytest.mark.parametrize("gb,mac,gpu", [(8, False, 0), (16, False, 0), (32, False, 0), (8, True, 0), (16, True, 0), (32, True, 0), (16, False, 4), (16, False, 6), (32, False, 8), (32, False, 12)])
def test_what_is_offered_is_what_closedesk_then_loads(keeper, pc, monkeypatch, gb, mac, gpu):
    monkeypatch.setattr(model_roles, "computer_memory", lambda: gb * GB)
    monkeypatch.setattr(model_roles, "_apple_silicon", lambda: mac)
    monkeypatch.setattr(model_roles, "gpu_memory", lambda: gpu * GB)
    pc.models = {}
    pc.sizes = {model.id: int(model.gb * 1e9) for model in model_choice.SUGGESTED}
    keeper.start()
    offer = finish(keeper)
    assert offer["state"] == "no_model" and offer["suggested"], offer
    assert mac or gpu or offer["suggested"]["gb"] < 3, "a computer with no graphics card gets a small one"
    keeper.do("download")
    assert finish(keeper)["state"] == "ready" and pc.loads == pc.asked_for


def test_too_little_disk_or_memory_is_said(keeper, pc, monkeypatch):
    pc.models, pc.free = {}, int(4e9)
    keeper.start()
    assert "disk space" in finish(keeper)["said"]
    monkeypatch.setattr(model_roles, "computer_memory", lambda: 4 * GB)
    view = keeper.view(fresh=True)
    assert "too little memory" in view["said"] and view["action"] is None


def test_the_disk_filled_up_after_the_offer(keeper, pc, empty):
    pc.free = int(1e9)
    assert "disk space" in keeper.do("download")["said"]
    finish(keeper)
    assert pc.asked_for == []


def test_stopped_by_the_person(keeper, pc, empty):
    _until(keeper, pc, lambda view: (view["percent"] or 0) > 20, lambda: keeper.do("stop_download"))
    assert keeper.do("download")["state"] in ("downloading", "starting")
    stopped = finish(keeper)
    assert pc.log[-1] == "stop" and pc.jobs == {} and stopped["state"] == "no_model" and stopped["suggested"]
    pc.at_wait = lambda: None
    _day(keeper, pc, 600)
    assert len(pc.asked_for) == 1, "stopped is stopped"
    keeper.do("download")
    assert finish(keeper)["state"] == "ready"


def test_a_stop_lm_studio_does_not_follow_is_not_called_stopped(keeper, pc, empty):
    pc.can_stop = False
    _until(keeper, pc, lambda view: (view["percent"] or 0) > 20, lambda: keeper.do("stop_download"))
    keeper.do("download")
    view = finish(keeper)
    assert "may go on" in view["said"] and "open LM Studio" in view["said"]


def test_the_internet_goes_and_comes_back(keeper, pc, empty):
    def gone():
        pc.no_internet = True
        lost.append(pc.now)

    lost: list[float] = []
    seen = _until(keeper, pc, lambda view: (view["percent"] or 0) > 20, gone)
    waiting = pc.at_wait

    def wait():
        waiting()
        if lost and pc.now > lost[0] + 300:
            pc.no_internet = False

    pc.at_wait = wait
    keeper.do("download")
    assert finish(keeper)["state"] == "ready" and any("stands still" in view["said"] for view in seen)
    assert pc.made == 1, "it went on from where it was"


def test_no_internet_at_all_ends_and_says_so(keeper, pc, empty):
    pc.no_internet = True
    keeper.do("download")
    view = finish(keeper)
    assert view["state"] == "failed" and "internet" in view["said"]
    pc.no_internet = False
    keeper.do(view["action"]["id"])
    assert finish(keeper)["state"] == "ready", "the yes still stands"


def test_a_download_that_never_goes_on_is_not_waited_for_for_ever(keeper, pc, empty):
    _until(keeper, pc, lambda view: (view["percent"] or 0) > 20, lambda: setattr(pc, "no_internet", True))
    keeper.do("download")
    view = finish(keeper)
    assert view["state"] == "failed" and "doesn't go on" in view["said"]


@pytest.mark.parametrize("at_once", [True, False])
def test_paused_in_lm_studio_it_waits_and_goes_on_when_asked(keeper, pc, empty, at_once):
    def pause():
        next(iter(pc.jobs.values()))["status"] = "paused"
        paused.append(pc.now)

    paused: list[float] = []
    seen = _until(keeper, pc, lambda view: (view["percent"] or 0) > 20, pause)
    waiting = pc.at_wait

    def wait():
        waiting()
        if at_once and paused and pc.now > paused[0] + 5:
            keeper.do("download")

    pc.at_wait = wait
    keeper.do("download")
    if not at_once:
        still = finish(keeper)
        assert still["state"] == "downloading" and still["percent"] > 20 and still["action"]["label"] == "Go on with it"
        _day(keeper, pc, 3600)
        again = Keeper(keeper.settings, keeper.store, sleep=pc.wait, clock=pc.clock)  # CloseDesk closed and opened
        again.start()
        assert "paused" in finish(again)["said"] and len(pc.asked_for) == 1, "paused stays paused"
        again.do("download")
        keeper = again
    assert finish(keeper)["state"] == "ready" and any("paused" in view["said"] for view in seen)
    assert len(pc.asked_for) == 2


def test_lm_studio_closed_during_the_download_comes_back_and_goes_on(keeper, pc, empty):
    _until(keeper, pc, lambda view: (view["percent"] or 0) > 20, pc.close)
    keeper.do("download")
    view = finish(keeper)
    assert view["state"] == "closed" and "goes on when LM Studio runs again" in view["said"]
    _day(keeper, pc, 120)
    assert keeper.view(fresh=True)["state"] == "ready" and pc.made == 1 and not pc.hidden


def test_closedesk_closed_during_the_download_picks_it_up(here, store, keeper, pc, empty):
    keeper.do("download")

    finish(keeper)
    pc.models, pc.loaded = {}, []
    pc.jobs["job_1"].update(status="downloading", downloaded_bytes=1_000_000_000)
    kept = {"id": pc.asked_for[0], "name": "It", "gb": 4.0, "job": "job_1"}
    keeper._keep_download(kept)
    again = Keeper(here, store, sleep=pc.wait, clock=pc.clock)
    again.start()
    assert finish(again)["state"] == "ready" and len(pc.asked_for) == 1
    # And one the person stopped in LM Studio meanwhile isn't started again.
    pc.models, pc.loaded, pc.jobs = {}, [], {}
    keeper._keep_download(kept)
    again = Keeper(here, store, sleep=pc.wait, clock=pc.clock)
    again.start()
    assert finish(again)["state"] == "no_model" and len(pc.asked_for) == 1


def test_only_what_is_offered_is_ever_downloaded(keeper, pc):
    pc.models = {}
    keeper._keep_download({"id": "someone/else", "name": "Else", "gb": 1.0})
    keeper.start()
    assert finish(keeper)["state"] == "no_model" and pc.asked_for == []


# What is wrong, said -------------------------------------------------------------------------------------------


def test_another_program_at_the_address(keeper, pc):
    pc.other_program = True
    keeper.start()
    view = finish(keeper)
    assert view["state"] == "blocked" and "Another program" in view["said"] and pc.log == []


def test_a_server_that_asks_for_a_key(keeper, pc):
    pc.server = pc.running = pc.wants_key = True
    keeper.start()
    assert finish(keeper)["state"] == "blocked" and "key" in keeper.view()["said"]


def test_a_model_that_does_not_load_is_said_and_tried_again_when_asked(keeper, pc):
    pc.fails_to_load = True
    keeper.start()
    view = finish(keeper)
    assert view["state"] == "failed" and "couldn't load" in view["said"]
    pc.fails_to_load = False
    keeper.do("again")
    assert finish(keeper)["state"] == "ready"


def test_an_lm_studio_without_the_part_that_runs_models(keeper, pc):
    pc.fails_to_load = "Failed to load LLM: Error: No LM Runtime found for model format 'gguf'!"
    keeper.start()
    said = finish(keeper)["said"]
    assert "Runtime" in said and "choose another" not in said


def test_an_unknown_step_is_refused(keeper, pc):
    with pytest.raises(ValueError):
        keeper.do("rm -rf")
    assert pc.log == []
