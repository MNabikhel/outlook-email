"""Ask CloseDesk when its page is left or loaded again while an answer is written, and what it says while it waits, in a
real browser, in the workspace and in the classic pages. The answers are scripted (``answer_stream`` replaced). Skipped
without Playwright's Chromium."""

from __future__ import annotations

import threading

import pytest

pytest.importorskip("playwright")

from controller_inbox import local_llm, web, web_api  # noqa: E402
from liveserver import serving  # noqa: E402

both = pytest.mark.parametrize("where", ["workspace", "classic"])
MAIL_FIRST = "The model is also reading new mail; your answer comes after the email it is on."


def _says(text):
    return {"type": "delta", "text": text}


@pytest.fixture
def scripted(monkeypatch):
    """``scripted(events, …)``: each question gets the next list of events; an Event in it is waited for."""

    def script(*answers):
        asked, queue = [], list(answers)

        def fake(_store, _settings, question, **_kw):
            asked.append(question)
            for event in queue.pop(0):
                if not isinstance(event, threading.Event):
                    yield event
                    continue
                while not event.wait(0.05):
                    if local_llm.hung_up():
                        return
            yield {"type": "done"}

        monkeypatch.setattr(web, "answer_stream", fake)
        return asked

    return script


@pytest.fixture
def job(monkeypatch):
    """What ``/process/status`` says, as the test sets it."""
    says = {"state": "idle", "stage": ""}
    snapshot = web.ProcessJob.snapshot
    monkeypatch.setattr(web.ProcessJob, "snapshot", lambda self: {**snapshot(self), **says})
    return says


def _open(page, base, where):
    page.set_viewport_size({"width": 1280, "height": 900})
    page.goto(f"{base}/app/all" if where == "workspace" else base)
    if page.locator("#chat").is_hidden():
        page.click("#chat-btn" if where == "workspace" else "#chat-toggle")
    page.wait_for_selector("#chat .chat-log > *")


def _ask(page, question):
    page.fill("#chat textarea", question)
    page.press("#chat textarea", "Enter")


def _said(page, text):
    page.wait_for_selector(f"#chat .msg:has-text('{text}')")


@both
def test_an_answer_is_waiting_after_the_page_was_left(settings, store, page, scripted, where):
    rest = threading.Event()
    scripted([_says("You owe"), rest, _says(" $12,850.00.")])
    with serving(web.create_app(settings, store)) as base:
        _open(page, base, where)
        _ask(page, "How much do we owe Northwind?")
        _said(page, "You owe")
        if where == "classic":
            page.click("nav a:has-text('Bills to pay')")
            page.wait_for_url("**/bills**")
        else:
            page.reload()
        # The panel is there again by itself, and says the answer is on its way.
        _said(page, "Still being answered")
        rest.set()
        _said(page, "You owe $12,850.00.")
        assert page.locator("#chat .msg", has_text="Stopped").count() == 0
        if where == "classic":
            # Once it is shown, the panel doesn't follow to the next page.
            page.reload()
            page.wait_for_selector("#chat-toggle")
            assert page.locator("#chat").is_hidden()


@both
def test_stop_after_the_page_was_loaded_again(settings, store, page, scripted, where):
    asked = scripted([_says("You owe"), threading.Event()], [_says("Two.")])
    with serving(web.create_app(settings, store)) as base:
        _open(page, base, where)
        _ask(page, "How much do we owe Northwind?")
        _said(page, "You owe")
        page.reload()
        _said(page, "Still being answered")
        # A question meanwhile waits in the box: one answer at a time in a conversation.
        _ask(page, "And next week?")
        page.wait_for_selector("#chat .chat-hint:has-text('Not sent yet')")
        assert page.input_value("#chat textarea") == "And next week?"
        page.click("#chat .msg-elsewhere button:has-text('Stop')")
        _said(page, "(Stopped before the answer finished.)")
        page.press("#chat textarea", "Enter")
        _said(page, "Two.")
    assert asked == ["How much do we owe Northwind?", "And next week?"]


@both
def test_a_new_conversation_after_the_page_was_loaded_again_ends_the_old_answer(settings, store, page, scripted, where):
    scripted([_says("You owe"), threading.Event()], [_says("Two.")])
    app = web.create_app(settings, store)
    with serving(app) as base:
        _open(page, base, where)
        _ask(page, "How much do we owe Northwind?")
        _said(page, "You owe")
        page.reload()
        _said(page, "Still being answered")
        with page.expect_response("**/chat/stop"):
            page.click("#chat [aria-label='New conversation']")
        _ask(page, "What needs a reply?")
        _said(page, "Two.")
        saved = {chat["title"]: store.chat_turns(chat["id"])[-1]["text"] for chat in store.list_chats()}
    assert saved == {"How much do we owe Northwind?": "You owe\n\n(Stopped before the answer finished.)", "What needs a reply?": "Two."}


@both
def test_a_question_refused_goes_back_in_the_box(settings, store, page, scripted, where):
    """Two windows ask in one conversation at the same moment: the second one's question isn't lost."""
    scripted([_says("One."), threading.Event()])
    with serving(web.create_app(settings, store)) as base:
        _open(page, base, where)
        page.route("**/chat", lambda route: route.fulfill(status=409, json={"detail": "3 answers are still being written in other conversations."}))
        _ask(page, "What is due?")
        page.wait_for_selector("#chat .chat-hint:has-text('Not sent yet. 3 answers are still being written')")
        assert page.input_value("#chat textarea") == "What is due?" and page.locator("#chat .msg.user").count() == 0


@both
def test_a_question_behind_the_mail_being_read_says_so(settings, store, page, scripted, job, where):
    rest = threading.Event()
    reading = {"type": "progress", "state": "reading", "text": "Reading 6 emails", "tokens": 900, "seconds": 1, "about": "about 1 second", "waits": "5 minutes"}
    scripted([reading, rest, _says("$310.00.")])
    job.update(state="running", stage="reading")
    with serving(web.create_app(settings, store)) as base:
        _open(page, base, where)
        _ask(page, "How much is invoice BF-551?")
        page.wait_for_selector(f"#chat .msg-waiting:has-text('{MAIL_FIRST}')")
        # Once the mail is read, only the wait is said.
        job.update(state="done", stage="")
        page.wait_for_selector("#chat .msg-waiting:has-text('Taking longer than usual…')", timeout=12_000)
        rest.set()
        _said(page, "$310.00.")
        assert page.locator("#chat .msg-waiting").count() == 0


@both
def test_a_model_that_goes_silent_partway_is_said_to(settings, store, page, scripted, where):
    more, rest = threading.Event(), threading.Event()
    reading = {"type": "progress", "state": "reading", "text": "Reading 1 email", "tokens": 90, "seconds": None, "about": "", "waits": "2 minutes"}
    writing = {"type": "progress", "state": "writing", "text": "Writing the answer"}
    scripted([reading, writing, _says("Check the second copy"), more, _says(" before"), rest, _says(" paying.")])
    with serving(web.create_app(settings, store)) as base:
        _open(page, base, where)
        _ask(page, "How much do we owe Northwind?")
        _said(page, "Check the second copy")
        assert page.locator("#chat .msg-waiting").count() == 0
        page.wait_for_selector("#chat .msg-waiting:has-text('The model has paused; waiting up to 2 minutes.')", timeout=20_000)
        more.set()
        _said(page, "Check the second copy before")
        assert page.locator("#chat .msg-waiting").count() == 0, "it goes on: the line goes"
        rest.set()
        _said(page, "Check the second copy before paying.")


@both
def test_the_line_at_the_top_says_a_model_answers_once_one_does(settings, store, page, scripted, monkeypatch, where):
    """The page was loaded with LM Studio's server off, which was then started as the answer said to."""
    status = local_llm.ModelStatus(mode="auto", reachable=False, base_url="http://127.0.0.1:9/v1")
    for module in (web, web_api):
        monkeypatch.setattr(module, "check_model", lambda *_a, **_kw: status)
    scripted([{"type": "sources", "sources": [], "mode": "model"}, _says("You owe $12,850.00.")])
    with serving(web.create_app(settings, store)) as base:
        _open(page, base, where)
        page.wait_for_selector("#chat header:has-text('No local model')")
        status.reachable, status.model, status.models = True, "gemma-4-12b", ["gemma-4-12b"]
        _ask(page, "How much do we owe Northwind?")
        _said(page, "You owe $12,850.00.")
        page.wait_for_selector("#chat header:has-text('gemma-4-12b')")
        assert "No local model" not in page.inner_text("#chat header")
