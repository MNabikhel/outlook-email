""" "Try again" and "Ask again" under an earlier answer, in both chats: the question goes on from what stood above it then,
is about the email it was about, and says so when that email is gone. Skipped without Playwright's Chromium."""

# ruff: noqa: F811  (a test names the fixtures it was given)
from __future__ import annotations

import threading

import pytest

pytest.importorskip("playwright")

from controller_inbox import web  # noqa: E402
from liveserver import serving  # noqa: E402
from test_chat_first_use_browser import BOX  # noqa: E402
from test_chat_waiting_attack import ASKED, _ask_there, _mail, _open, app, server  # noqa: E402, F401  (fixtures)

pytestmark = pytest.mark.browser
VIEWS = ["workspace", "classic"]
DONE = "(n) => document.querySelectorAll('#chat .msg-tools').length >= n && !document.querySelector('#chat .msg.pending')"
LAST = "[...document.querySelectorAll('#chat .msg:has(.msg-tools)')].pop().innerText"


def _say(page, question, n):
    _ask_there(page, question)
    _done(page, n)


def _done(page, n):
    page.wait_for_function(DONE, arg=n)


def _try_again(page, question):
    """The button under the answer to ``question``."""
    page.locator(f"#chat .msg.user:has-text('{question}') + .msg .msg-tool:text-is('Try again')").first.click()


@pytest.fixture
def two(loaded):
    for n, (name, address) in enumerate([("Quillfeather Aquatics", "ana@quillfeather.example"), ("Osterfield Pumps", "mia@osterfield.example")]):
        _mail(loaded, f"two-{n}", subject=f"{name.split()[0]} service", sender_name=name, sender_email=address, body_text=f"{name} would like an answer about the service.")
    return loaded


@pytest.mark.parametrize("view", VIEWS)
def test_try_again_under_an_earlier_follow_up_is_about_what_it_was_about(app, two, page, view):
    app.state.said = {"state": "off"}
    with serving(app) as base:
        _open(page, app, base, view)
        for n, question in enumerate(["what did Quillfeather write?", "who sent it?", "what did Osterfield write?"], start=1):
            _say(page, question, n)
        _try_again(page, "who sent it?")
        _done(page, 4)
        said = page.evaluate(LAST)
        assert "Quillfeather" in said and "Osterfield" not in said, said


@pytest.mark.parametrize("view", VIEWS)
def test_try_again_about_an_email_that_is_gone_says_so(app, two, page, view):
    app.state.said = {"state": "off"}
    with serving(app) as base:
        page.goto(f"{base}{'/app/mail/two-0' if view == 'workspace' else '/inbox/two-0'}")
        page.click("#chat-btn" if view == "workspace" else "#chat-toggle")
        if view == "workspace":
            page.wait_for_selector(".scope-text")
        _say(page, "who sent this email?", 1)
        two.delete_emails(["two-0"])
        _try_again(page, "who sent this email?")
        _done(page, 2)
        assert "isn't in CloseDesk any more" in page.evaluate(LAST)


@pytest.mark.parametrize("view", VIEWS)
def test_ask_again_while_another_answer_is_written_keeps_its_email(app, settings, two, page, view, monkeypatch):
    asked, go = [], threading.Event()
    real = web.answer_stream

    def slow(store, settings_, question, **more):
        asked.append((question, more.get("email_id")))
        if question == "And next week?":
            go.wait(20)
        yield from real(store, settings_, question, **more)

    monkeypatch.setattr(web, "answer_stream", slow)
    with serving(app) as base:
        page.goto(f"{base}{'/app/mail/two-0' if view == 'workspace' else '/inbox/two-0'}")
        page.click("#chat-btn" if view == "workspace" else "#chat-toggle")
        if view == "workspace":
            page.wait_for_selector(".scope-text")
        _ask_there(page, "Summarize this email")
        page.wait_for_selector("#chat .msg-later")
        app.state.waiting.give_up(next(iter(app.state.waiting._turns)), "It took too long.")
        page.evaluate("document.dispatchEvent(new Event('visibilitychange')); window.dispatchEvent(new Event('focus'))")
        page.wait_for_selector("#chat .msg-later button:has-text('Ask again')", timeout=40_000)
        _ask_there(page, "And next week?")
        page.wait_for_selector("#chat .msg.pending")
        again = page.locator("#chat .msg-later button:has-text('Ask again')")
        again.first.click()
        assert page.input_value(BOX) == ""
        assert page.locator(".msg-tools-said", has_text="Another answer is being written").count() == 1
        go.set()
        _done(page, 2)
        again.first.click()
        _done(page, 3)
        assert asked[-1] == ("Summarize this email", "two-0"), asked


@pytest.mark.parametrize("view", VIEWS)
def test_ask_again_about_all_mail_is_not_about_the_email_open_now(app, two, page, view, monkeypatch):
    asked = []
    real = web.answer_stream

    def kept(store, settings_, question, **more):
        asked.append((question, more.get("email_id")))
        yield from real(store, settings_, question, **more)

    monkeypatch.setattr(web, "answer_stream", kept)
    _mail(two)
    with serving(app) as base:
        _open(page, app, base, view)
        _ask_there(page, ASKED)
        page.wait_for_selector("#chat .msg-later")
        app.state.waiting.give_up(next(iter(app.state.waiting._turns)), "It took too long.")
        page.goto(f"{base}{'/app/mail/two-0' if view == 'workspace' else '/inbox/two-0'}")
        if view == "classic":
            page.click("#chat-toggle")
        else:
            page.wait_for_selector(".scope-text")
        page.click("#chat .msg-later button:has-text('Ask again')")
        _done(page, 2)
        assert asked[-1] == (ASKED, None), asked
