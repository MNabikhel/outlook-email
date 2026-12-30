"""How the local model stands, in Settings of both views, in a real browser. What CloseDesk would answer is made up in
the page itself, so no LM Studio is looked at or started. Skipped without Playwright's Chromium."""

from __future__ import annotations

import json
import re

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect  # noqa: E402

from controller_inbox import local_llm, web  # noqa: E402
from liveserver import serving  # noqa: E402

START = {"id": "start", "label": "Start LM Studio"}
STOP = {"id": "stop_download", "label": "Stop the download"}
AGAIN = {"id": "again", "label": "Try again"}
VIEWS = {"workspace": ("/app/settings", "#set-model-live"), "classic": ("/settings", "#model-live")}


def stands(state: str, said: str, action: dict | None = None, percent: int | None = None) -> dict:
    return {"state": state, "said": said, "action": action, "percent": percent, "model": "", "suggested": None}


CLOSED = stands("closed", "LM Studio is closed, so the model isn't running.", START)
STARTING = stands("starting", "Opening LM Studio.")
DOWNLOADING = stands("downloading", "LM Studio is downloading Small 4B.", STOP, 42)
READY = stands("ready", "The model is ready: small-4b.")


class Answers:
    """What the page is told, and what it pressed."""

    def __init__(self, page) -> None:
        self.now, self.after = CLOSED, STARTING
        self.lost = False
        self.refused = ""
        self.pressed: list[dict] = []
        self.held: list = []
        self.hold = False
        page.route("**/api/setup/model", self.answer)

    def answer(self, route) -> None:
        if self.lost:
            return route.abort()
        if route.request.method == "POST":
            self.pressed.append(route.request.post_data_json)
            if self.refused:
                return route.fulfill(status=400, json={"detail": self.refused})
            if self.hold:
                return self.held.append(route)
            self.now = self.after
        route.fulfill(json=self.now)

    def let_go(self) -> None:
        self.hold, self.now = False, self.after
        for route in self.held:
            route.fulfill(json=self.now)


@pytest.fixture
def base(settings, store):
    settings.llm = None  # uses a model; at the tests' address nobody answers
    with serving(web.create_app(settings, store)) as address:
        yield address


@pytest.fixture
def answers(page):
    page.set_viewport_size({"width": 1280, "height": 900})
    return Answers(page)


@pytest.fixture(params=VIEWS)
def view(request):
    return VIEWS[request.param]


def _open(page, base, view):
    page.goto(base + view[0])
    return page.locator(view[1])


@pytest.mark.parametrize("now", [
    stands("not_installed", "LM Studio isn't on this computer.", {"id": "get", "label": "Get LM Studio"}),
    stands("never_opened", "LM Studio hasn't been opened yet.", {"id": "start", "label": "Open LM Studio"}),
    CLOSED, STARTING,
    stands("no_model", "LM Studio has no chat model yet.", {"id": "download", "label": "Download 4.3 GB"}),
    stands("loading", "Loading small-4b in LM Studio."),
    stands("blocked", "Another program answers at LM Studio's address.", AGAIN),
    stands("elsewhere", "The model is set to run on 10.1.2.3, and it isn't answering."),
    stands("failed", "LM Studio is taking long to start.", AGAIN),
], ids=lambda now: now["state"])
def test_each_state_is_said_with_its_one_button(page, base, answers, view, now):
    answers.now = now
    box = _open(page, base, view)
    expect(box.locator("[data-model-said]")).to_have_text(now["said"])
    expect(box).to_contain_text("all work without one")
    expect(box.locator("button:visible")).to_have_text([now["action"]["label"]] if now["action"] else [])
    expect(box.locator("[role=progressbar]")).to_be_hidden()


def test_a_download_shows_how_far_it_is_also_after_loading_the_page_again(page, base, answers, view):
    answers.now = DOWNLOADING
    box = _open(page, base, view)
    bar = box.locator("[role=progressbar]")
    for _ in range(2):
        expect(bar).to_have_attribute("aria-valuenow", "42")
        expect(bar).to_have_attribute("aria-valuetext", "42% downloaded")
        expect(box).to_contain_text("42% downloaded")
        assert box.locator("button:visible").inner_text() == "Stop the download"
        page.reload()
    expect(bar).to_have_attribute("aria-valuenow", "42")
    page.wait_for_timeout(500)  # the bar slides to its place
    share = bar.evaluate("bar => bar.firstElementChild.getBoundingClientRect().width / bar.getBoundingClientRect().width")
    assert 0.41 < share < 0.43
    answers.now = {**DOWNLOADING, "percent": 57}
    expect(bar).to_have_attribute("aria-valuenow", "57")
    answers.now = {**DOWNLOADING, "percent": None}  # not known yet: no figure is made up
    expect(bar).not_to_have_attribute("aria-valuenow", re.compile("."))
    expect(box).not_to_contain_text("% downloaded")


def test_a_double_click_is_one_press_and_shows_at_once(page, base, answers, view):
    answers.hold = True
    box = _open(page, base, view)
    button = box.locator("[data-model-do]")
    expect(button).to_have_text("Start LM Studio")
    button.dblclick()
    expect(button).to_have_text("Starting…")
    expect(button).to_have_attribute("aria-disabled", "true")
    button.click(force=True)
    page.wait_for_timeout(300)
    assert answers.pressed == [{"do": "start"}]
    answers.let_go()
    expect(box.locator("[data-model-said]")).to_have_text(STARTING["said"])


def test_the_second_click_of_a_double_click_never_stops_the_download_it_began(page, base, answers, view):
    offer = {**stands("no_model", "No chat model yet.", {"id": "download", "label": "Download 4.3 GB"}), "suggested": {"name": "Small 4B", "gb": 4.3}}
    answers.now, answers.after = offer, DOWNLOADING
    box = _open(page, base, view)
    button = box.locator("[data-model-do]")
    expect(button).to_have_text("Download 4.3 GB")
    button.dblclick(delay=60)
    expect(button).to_have_text("Stop the download")
    page.wait_for_timeout(300)
    assert answers.pressed == [{"do": "download", "name": "Small 4B"}], "a yes to the model shown"


def test_a_press_that_fails_says_why_and_can_be_pressed_again(page, base, answers, view):
    answers.refused = "CloseDesk doesn't know that step."
    box = _open(page, base, view)
    button = box.locator("[data-model-do]")
    button.click()
    expect(box.locator("[data-model-wrong]")).to_have_text(answers.refused)
    expect(button).to_have_text("Start LM Studio")
    answers.refused = ""
    button.click()
    expect(box.locator("[data-model-said]")).to_have_text(STARTING["said"])
    expect(box.locator("[data-model-wrong]")).to_be_hidden()


def test_a_lost_connection_keeps_the_last_line_and_recovers(page, base, answers, view):
    answers.now = DOWNLOADING
    box = _open(page, base, view)
    expect(box).to_contain_text("42% downloaded")
    answers.lost = True
    page.wait_for_timeout(2200)
    expect(box).to_contain_text("42% downloaded")
    answers.now, answers.lost = {**DOWNLOADING, "percent": 61}, False
    expect(box).to_contain_text("61% downloaded")


def test_the_keys_stay_while_the_line_changes(page, base, answers, view):
    answers.now = answers.after = DOWNLOADING
    box = _open(page, base, view)
    button = box.locator("[data-model-do]")
    button.focus()
    answers.now = {**DOWNLOADING, "percent": 43}
    expect(box).to_contain_text("43% downloaded")
    expect(button).to_be_focused()
    page.keyboard.press("Enter")
    expect(button).to_have_text("Stop the download")
    expect(button).to_be_focused()
    answers.now = STARTING  # the button goes: the keys are on the line it was in
    expect(box.locator("[data-model-said]")).to_be_focused()


def test_it_isnt_asked_about_in_a_hidden_tab_or_after_leaving_settings(page, base, answers):
    asked = []
    page.on("request", lambda request: request.url.endswith("/api/setup/model") and asked.append(1))
    answers.now = DOWNLOADING
    expect(_open(page, base, VIEWS["workspace"])).to_contain_text("42% downloaded")
    hide = "hidden => { Object.defineProperty(document, 'hidden', { value: hidden, configurable: true }); document.dispatchEvent(new Event('visibilitychange')); }"
    page.evaluate(hide, True)
    page.wait_for_timeout(1700)
    before = len(asked)
    page.wait_for_timeout(2000)
    assert len(asked) == before
    answers.now = {**DOWNLOADING, "percent": 77}
    page.evaluate(hide, False)
    expect(page.locator("#set-model-live")).to_contain_text("77% downloaded")
    page.click(".rail-item[data-id='bills']")  # not a list of mail: with none, that is the first set-up, which asks too
    page.wait_for_selector("#set-model-live", state="detached")
    page.wait_for_timeout(1700)
    before = len(asked)
    page.wait_for_timeout(5000)
    assert 1 <= len(asked) - before <= 2, "the side bar's own question, every few seconds while something is under way"


def test_the_button_on_top_is_the_models_own_and_all_lines_follow(page, base, answers):
    box = _open(page, base, VIEWS["workspace"])
    top, side = page.locator("#set-standing [data-stand='model']"), page.locator("#rail-stand [data-stand='model']")
    expect(box.locator("[data-model-do]")).to_have_text("Start LM Studio")
    top.get_by_role("button", name="Start LM Studio").click()
    expect(box.locator("[data-model-said]")).to_have_text(STARTING["said"])
    assert answers.pressed == [{"do": "start"}]
    expect(top).to_contain_text(STARTING["said"])
    expect(side).to_contain_text("Starting…")
    answers.now = DOWNLOADING
    expect(side).to_contain_text("Downloading 42%")
    # Whole words in the narrow side bar: "Downlo-ading" was broken in two, and no name is cut short.
    assert page.locator("#rail-stand .rail-label").evaluate_all("all => all.every((el) => el.scrollWidth <= el.clientWidth + 1)")
    word = "el => { const range = document.createRange(); range.setStart(el.firstChild, 0); range.setEnd(el.firstChild, 11); return range.getClientRects().length; }"
    assert side.locator(".stand-word").evaluate(word) == 1
    answers.now = {**DOWNLOADING, "action": {"id": "download", "label": "Go on with it"}}
    expect(side).to_contain_text("Paused")
    expect(top.get_by_role("button")).to_have_text("Go on with it")
    answers.now = {**READY, "model": "small-4b"}
    expect(side).to_contain_text("On")
    expect(top).to_contain_text(READY["said"])


def test_the_classic_side_bar_and_top_line_follow_too(page, base, answers):
    _open(page, base, VIEWS["classic"])
    top, side = page.locator("#stand-model"), page.locator(".stand-box .stand", has_text="Local AI model")
    for now, word in ((CLOSED, "Off"), (STARTING, "Starting…"), (DOWNLOADING, "Downloading 42%")):
        answers.now = now
        expect(top).to_contain_text(now["said"], timeout=15000)
        expect(side).to_contain_text(word)
        expect(top.locator("a:visible")).to_have_text([now["action"]["label"]] if now["action"] else [])
    top.get_by_role("link", name="Stop the download").click()
    expect(top).to_contain_text(STARTING["said"])
    assert answers.pressed == [{"do": "stop_download"}]


def test_the_workspace_reads_the_settings_again_once_the_model_is_ready(page, base, answers, monkeypatch):
    """The page fills in with the model, and says that it is ready once; what was typed meanwhile stays."""
    answers.now = STARTING
    box = _open(page, base, VIEWS["workspace"])
    expect(box).to_contain_text(STARTING["said"])
    page.select_option("#set-tz", "Asia/Tokyo")
    ready = local_llm.ModelStatus(mode="auto", reachable=True, base_url="http://127.0.0.1:9/v1", model="small-4b", models=["small-4b"])
    # Settings as they are read once the model answers, by the page's own next question.
    def with_model(route):
        reply = route.fetch()
        data = reply.json()
        data["model"] |= {"active": True, "reachable": True, "describe": ready.describe(), "error": "", "loaded": ["small-4b"]}
        route.fulfill(response=reply, body=json.dumps(data))

    page.route(re.compile(r"/api/settings(\?.*)?$"), with_model)
    answers.now = READY
    section = page.locator("#set-model")
    expect(section).to_contain_text("Local model ready: small-4b")
    expect(section).not_to_contain_text(READY["said"])
    expect(section).to_contain_text("now: small-4b")
    assert page.input_value("#set-tz") == "Asia/Tokyo"
    # And when it goes again, the line is back with its button.
    page.unroute(re.compile(r"/api/settings(\?.*)?$"))
    answers.now = CLOSED
    page.click("#set-model-recheck")
    expect(page.locator("#set-model-do")).to_have_text("Start LM Studio")
    expect(section).not_to_contain_text("Local model ready")


def test_the_classic_page_loads_again_once_ready_but_not_under_something_typed(page, base, answers):
    answers.now = STARTING
    box = _open(page, base, VIEWS["classic"])
    expect(box).to_contain_text(STARTING["said"])
    page.evaluate("window.asBefore = true")
    page.select_option("select[name=zone]", "Asia/Tokyo")
    answers.now = READY
    expect(box.locator("button:visible")).to_have_text(["Show it on this page"])
    assert page.evaluate("window.asBefore") and page.input_value("select[name=zone]") == "Asia/Tokyo"
    answers.now = STARTING
    page.goto(base + "/settings")
    expect(box).to_contain_text(STARTING["said"])
    page.evaluate("window.asBefore = true")
    answers.now = READY
    page.wait_for_function("!window.asBefore")
    expect(box).to_contain_text(READY["said"])  # once: not again and again


def test_the_two_boxes_are_saved_as_they_are_ticked_and_the_line_stays(page, base, answers):
    answers.now = DOWNLOADING
    expect(_open(page, base, VIEWS["workspace"])).to_contain_text("42% downloaded")
    page.click("#set-model-no-window summary")
    auto, window = page.locator("#set-model-auto"), page.locator("#set-model-window")
    assert auto.is_checked() and window.is_checked()
    window.focus()
    page.keyboard.press("Space")
    expect(page.locator("[data-status='lm-studio'].ok")).to_contain_text("Saved.")
    expect(window).to_be_focused()
    expect(page.locator("#set-model-no-window p")).to_be_visible()
    expect(page.locator("#set-model-live")).to_contain_text("42% downloaded")
    page.reload()
    expect(auto).to_be_checked()
    expect(window).not_to_be_checked()
    # The classic page shows the same, and saves the other one.
    page.goto(base + "/settings")
    assert page.is_checked("#lm-studio [name=auto]") and not page.is_checked("#lm-studio [name=window]")
    page.uncheck("#lm-studio [name=auto]")
    page.click("#lm-studio button")
    expect(page.locator("#lm-studio .notice")).to_contain_text("Saved.")
    page.goto(base + "/app/settings")
    expect(auto).not_to_be_checked()


def test_a_box_that_isnt_saved_goes_back_and_says_so(page, base, answers):
    _open(page, base, VIEWS["workspace"])
    page.route("**/api/settings/lm-studio", lambda route: route.fulfill(status=500, json={"detail": "The disk is full."}))
    page.click("#set-model-auto")
    expect(page.locator("[data-status='lm-studio'].error")).to_contain_text("The disk is full.")
    expect(page.locator("#set-model-auto")).to_be_checked()
