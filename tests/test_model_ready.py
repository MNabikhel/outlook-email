"""The local model gets ready by itself (model_ready.py), on a made-up computer (stand_in_lm_studio.py)."""

from __future__ import annotations

import threading

import pytest
from stand_in_lm_studio import GB, SMALL, Computer, finish

from controller_inbox import model_ready, model_roles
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
    assert ended["state"] == "closed" and "closed before it was ready" in ended["said"] and pc.log == ["opened"]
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
    # The person opens it themselves: its server is started for them.
    pc.running = True
    _day(keeper, pc, 20)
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


def test_an_unknown_step_is_refused(keeper, pc):
    with pytest.raises(ValueError):
        keeper.do("rm -rf")
    assert pc.log == []
