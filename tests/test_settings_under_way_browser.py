"""Settings while something is unfinished, in a real browser: a wait typed and not saved, a model still loading when the
user goes elsewhere, an index that stops. Skipped without Playwright's Chromium."""

from __future__ import annotations

import threading

import pytest

pytest.importorskip("playwright")

from controller_inbox import model_fit, semantic, web  # noqa: E402
from liveserver import serving  # noqa: E402
from test_lm_studio_models import CHAT, CODER, LMStudio, _serve  # noqa: E402

WIDE = {"width": 1280, "height": 900}


class _SlowToLoad(LMStudio):
    """LM Studio, loading a model only once ``ready`` is set."""

    def __init__(self, loaded=None):
        super().__init__(loaded)
        self.ready = threading.Event()

    def __call__(self, request):
        if request.url.path == "/api/v1/models/load":
            self.ready.wait(30)
        return super().__call__(request)


@pytest.fixture
def lm_studio(settings, monkeypatch):
    settings.llm = None
    server = _SlowToLoad(loaded=[CHAT])
    _serve(monkeypatch, server)
    yield server
    server.ready.set()


def _settings(page, base: str) -> None:
    page.set_viewport_size(WIDE)
    page.goto(f"{base}/app/settings")
    page.wait_for_selector("#set-chat")


def test_a_wait_typed_stays_until_it_is_saved(settings, store, page, lm_studio):
    """Another setting saved, or a theme chosen, drew the section again and the box went back to 5 without a word."""
    lm_studio.ready.set()
    with serving(web.create_app(settings, store)) as base:
        _settings(page, base)
        before = page.input_value("#set-wait-minutes")
        page.fill("#set-wait-minutes", "30")
        page.click("#set-appearance button:has-text('Dark')")
        assert page.input_value("#set-wait-minutes") == "30"
        page.select_option("#set-tz", "Asia/Tokyo")
        page.click("#set-timezone button[type=submit]")
        page.wait_for_selector('[data-status="timezone"].ok')
        assert page.input_value("#set-wait-minutes") == "30" and before != "30"
        # The model beside it can be chosen meanwhile, and both keep their place.
        page.select_option("#set-chat", CODER)
        page.click("#set-appearance button:has-text('Light')")
        assert (page.input_value("#set-wait-minutes"), page.input_value("#set-chat")) == ("30", CODER)
        page.click("#set-model-wait button[type=submit]")
        page.wait_for_selector('[data-status="wait"].ok')
        assert model_fit.chosen_wait(store, CHAT) == 1800 and page.input_value("#set-chat") == CODER
        # Typed for the model that answers: gone with it, not kept for the next one.
        page.fill("#set-wait-minutes", "45")
        page.click("#set-chat-model button[type=submit]")
        page.wait_for_selector('[data-status="chat"].ok')
        assert page.input_value("#set-wait-minutes") != "45" and lm_studio.loaded == [CODER]


def test_a_model_loading_is_still_shown_after_leaving_settings_and_its_end_is_told(settings, store, page, lm_studio):
    """On return the button was "Load and use" again, as if nothing was loading, and a load that failed while the user
    was elsewhere was never told."""
    lm_studio.fails_to_load = {CODER}
    with serving(web.create_app(settings, store)) as base:
        _settings(page, base)
        page.select_option("#set-chat", CODER)
        page.click("#set-chat-model button[type=submit]")
        page.wait_for_selector("#set-chat-model button[type=submit]:has-text('Loading in LM Studio…')")
        page.click("#set-appearance button:has-text('Dark')")
        for _ in range(2):  # drawn again, and after going away and coming back
            button = page.locator("#set-chat-model button[type=submit]")
            assert button.is_disabled() and button.inner_text() == "Loading in LM Studio…"
            assert page.input_value("#set-chat") == CODER
            page.click(".rail-item[data-id='all']")
            page.wait_for_selector("#set-chat", state="detached")
            page.click(".rail-item[data-id='settings']")
            page.wait_for_selector("#set-chat")
        page.click(".rail-item[data-id='all']")
        page.wait_for_selector("#set-chat", state="detached")
        lm_studio.ready.set()
        page.wait_for_selector(f".toast.error:has-text(\"LM Studio couldn't load {CODER}\")")
        page.click(".rail-item[data-id='settings']")
        page.wait_for_selector("#set-chat-model button[type=submit]:has-text('Load and use')")
        assert page.locator("#set-chat-model button[type=submit]").is_enabled() and page.input_value("#set-chat") == CHAT


def test_an_index_that_stops_says_so_where_it_was_started(settings, loaded, page, monkeypatch):
    """The section went on saying "Indexing started. This page updates as it goes." beside a green "Indexed for search"."""
    monkeypatch.setattr(semantic, "embedding_model", lambda _settings: "nomic-embed-text")
    monkeypatch.setattr(semantic, "embed", lambda *_args, **_kwargs: None)
    with serving(web.create_app(settings, loaded)) as base:
        page.set_viewport_size(WIDE)
        page.goto(f"{base}/app/settings")
        page.click(".set-fold > summary")
        page.click("#set-search button:has-text('Index all mail now')")
        page.wait_for_selector("#set-search [data-status='search'].error:has-text('Indexing stopped: the search model stopped answering.')")
        page.wait_for_selector(".toast.error:has-text('Indexing stopped:')")
        assert "Indexing started" not in page.inner_text("#set-search")
        monkeypatch.setattr(semantic, "embed", lambda _settings, texts, **_kwargs: [semantic._unit([1.0, 2.0]) for _ in texts])
        page.click("#set-search button:has-text('Index all mail now')")
        page.wait_for_selector("#set-search .set-indexed")
        assert "Indexing" not in page.inner_text("#set-search")


@pytest.mark.parametrize("width", [390, 560, 1440])
def test_the_classic_chat_says_a_file_was_added_without_covering_the_question_box(site, page, width):
    """"Added memo.txt. Ask away." lay over the box it asks to type in, in the pop-out window (560 wide) every time."""
    page.set_viewport_size({"width": width, "height": 844})
    page.goto(f"{site}/chat/window" if width == 560 else site)
    if width != 560:
        page.click("#chat-toggle")
    page.wait_for_selector("#chat .chat-log > *")
    page.set_input_files("#chat .chat-file-input", {"name": "memo.txt", "mimeType": "text/plain", "buffer": b"Freight."})
    page.wait_for_selector("#chat .chat-hint:has-text('Added memo.txt. Ask away.')")
    said, form = page.locator("#chat .chat-hint").bounding_box(), page.locator("#chat .chat-form").bounding_box()
    assert said["y"] + said["height"] <= form["y"] and page.locator("#toast").is_hidden(), (said, form)
    page.click("#chat [aria-label='Remove memo.txt']")
    page.wait_for_function("document.querySelector('#chat .chat-hint').textContent === ''")
    # What else is said over the page while the chat is open leaves the box in sight and free to click.
    page.evaluate("() => { const box = document.querySelector('#toast'); box.textContent = 'Draft copied.'; box.hidden = false; }")
    toast = page.locator("#toast").bounding_box()
    assert toast["y"] + toast["height"] <= form["y"], (toast, form)
