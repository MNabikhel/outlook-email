"""The full answer to a question that waited, in both chats: said when it came above what is on screen or while nobody
looked, and when there is none, why, with what would help."""

# ruff: noqa: F811  (a test names the fixtures it was given)
from __future__ import annotations

import pytest

from controller_inbox.waiting_questions import EMAIL_GONE, OUT_OF_TIME
from liveserver import serving
from test_chat_waiting_attack import ASKED, FULL, _ask_there, _look_around, _mail, _none_waits, _open, _ready, _until, app, server  # noqa: F401  (fixtures)

pytest.importorskip("playwright")
VIEWS = ["workspace", "classic"]
TOAST = "#toasts .toast:has-text('full answer'), #toast:not([hidden]):has-text('full answer')"
SEES = """(text) => {
  const log = document.querySelector("#chat .chat-log").getBoundingClientRect();
  const at = [...document.querySelectorAll("#chat .chat-log .msg")].find((el) => el.innerText.includes(text)).getBoundingClientRect();
  return at.bottom > log.top && at.top < log.bottom;
}"""


@pytest.mark.parametrize("view", VIEWS)
def test_a_full_answer_above_what_is_on_screen_is_said(app, server, loaded, page, view):
    _mail(loaded)
    with serving(app) as base:
        _open(page, app, base, view)
        _ask_there(page, ASKED)
        page.wait_for_selector("#chat .msg-later")
        for n, question in enumerate(["what bills are due this week?", "who do we owe the most?", "what are my tasks?"], start=2):
            page.wait_for_function("document.querySelector('#chat textarea').value === '' && !document.querySelector('#chat .msg.pending')")
            _ask_there(page, question)
            page.wait_for_function(f"document.querySelectorAll('#chat .chat-log .msg').length === {2 * n} && !document.querySelector('#chat .msg.pending')")
            page.wait_for_timeout(500)
        _ready(app, server)
        assert _none_waits(app)
        page.evaluate("document.dispatchEvent(new Event('visibilitychange')); window.dispatchEvent(new Event('focus'))")
        page.wait_for_selector(TOAST, timeout=40_000)
        assert FULL in page.locator("#chat .chat-log").inner_text() and not page.evaluate(SEES, FULL)
        page.locator("#toasts .toast-action, #toast button").first.click()
        page.wait_for_function(SEES, arg=FULL)
        assert _until(lambda: app.state.waiting.view()["answered"] == [])


@pytest.mark.parametrize("view", VIEWS)
def test_an_answer_seen_as_it_comes_is_not_said_again(app, server, loaded, page, view):
    _mail(loaded)
    with serving(app) as base:
        _open(page, app, base, view)
        _ask_there(page, ASKED)
        page.wait_for_selector("#chat .msg-later")
        _ready(app, server)
        page.wait_for_selector(f"#chat .msg:has-text('{FULL}')", timeout=40_000)
        assert _until(lambda: app.state.waiting.view()["answered"] == []), "CloseDesk wasn't told that it was seen"
        _look_around(page)
        assert not page.locator(TOAST).count()


@pytest.mark.parametrize("view", VIEWS)
def test_why_there_is_no_full_answer_comes_with_what_would_help(app, server, loaded, page, view):
    _mail(loaded)
    waiting = app.state.waiting
    offer = {"model": "small-model", "minutes": 5, "suggest": 12, "text": "The model needs longer.", "question": ASKED, "email_id": None}
    with serving(app) as base:
        _open(page, app, base, view)
        _ask_there(page, ASKED)
        page.wait_for_selector("#chat .msg-later")
        token = next(iter(waiting._turns))
        waiting.save(token, "", {"failed": True, "more_time": offer})
        page.evaluate("document.dispatchEvent(new Event('visibilitychange')); window.dispatchEvent(new Event('focus'))")
        page.wait_for_selector(f"#chat .msg-later:has-text('{OUT_OF_TIME}')", timeout=40_000)
        assert page.locator("#chat .msg input[type=number]").input_value() == "12" and page.locator("#chat button:has-text('Save and ask again')").is_visible()


@pytest.mark.parametrize("view", VIEWS)
def test_a_removed_email_is_said_and_asking_again_is_not_offered(app, server, loaded, page, view):
    _mail(loaded)
    with serving(app) as base:
        _open(page, app, base, view)
        _ask_there(page, ASKED)
        page.wait_for_selector("#chat .msg-later")
        app.state.waiting.give_up(next(iter(app.state.waiting._turns)), EMAIL_GONE, again=False)
        page.evaluate("document.dispatchEvent(new Event('visibilitychange')); window.dispatchEvent(new Event('focus'))")
        page.wait_for_function("document.querySelector('#chat .msg-later')?.innerText.includes(\"isn't in CloseDesk any more\")", timeout=40_000)
        assert not page.locator("#chat .msg-later button:has-text('Ask again')").locator("visible=true").count()
