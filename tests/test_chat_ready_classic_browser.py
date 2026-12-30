"""Ask CloseDesk in the classic pages and in its own window while the local model isn't there yet, in a real browser: the
same line, words and waiting answers as in the workspace (test_chat_ready_browser.py, whose stand-ins are used here).
Every click opens another page here, so an answer that comes on a later page is the usual case. One flow runs on the
real server. Skipped without Playwright's Chromium."""

from __future__ import annotations

import threading

import pytest

pytest.importorskip("playwright")

from controller_inbox import web  # noqa: E402
from liveserver import serving  # noqa: E402
from test_chat_ready_browser import (  # noqa: E402, F401
    BY_ITSELF, LOADING, OFF, ONCE_IT_IS, OVER, READY, START, WRITING, _ask, _chat_id, _line, _look_around, _looked_up, _said, _says, _wait_for, _waits, later, scripted)
from test_chat_waiting_questions import model  # noqa: E402, F401

both = pytest.mark.parametrize("where", ["beside", "window"])
TOAST = "#toast:has-text('Your question has its full answer')"
CLOSE = "#chat [data-action='close-chat']"


def _open(page, base, where="beside", height=900):
    page.set_viewport_size({"width": 1280, "height": height})
    page.goto(f"{base}/chat/window" if where == "window" else f"{base}/bills")  # not the first page: with no mail it has the set-up, which asks for itself
    if page.locator("#chat").is_hidden():
        page.click("#chat-toggle")
    page.wait_for_selector("#chat .chat-log > *")


# ---------- The line at the top ----------


@pytest.mark.parametrize(("now", "line", "dot", "title"), [
    (READY, "Ready", "on", "local model running"),
    (LOADING, "The local model is getting ready (42%). You can ask now.", "getting", "the local model is getting ready"),
    (OFF, "No local model running. Looking things up works.", "off", "no local model running"),
    ({**OFF, "state": "failed"}, "The local model has stopped. Looking things up works.", "off", "the local model has stopped"),
])
def test_the_line_and_the_dot_say_the_same(page, later, now, line, dot, title):  # noqa: F811
    later.model = now
    with serving(later) as base:
        page.goto(base)
        page.wait_for_function("(title) => document.querySelector('#chat-toggle').title === title", arg=f"Ask CloseDesk: {title}")
        assert page.get_attribute("#chat-toggle .dot", "class").split() == ["dot", dot], "also while the chat is closed"
        page.click("#chat-toggle")
        _line(page, line)
        assert page.locator("[data-chat-model]").is_hidden(), "one line, not two"
        assert page.locator(".chat-model button:visible").all_inner_texts() == ([START["label"]] if now["action"] else [])
        assert "gemma" not in page.inner_text(".chat-model")


@both
def test_without_the_address_all_is_as_before(page, later, where):  # noqa: F811
    later.model = None
    states = []
    page.on("request", lambda request: states.append(request.url) if request.url.endswith("/api/state") else None)
    with serving(later) as base:
        _open(page, base, where)
        _wait_for(page, lambda: later.asks)
        _look_around(page)
        page.wait_for_timeout(500)
        assert later.asks == 1 and not states, "asked once"
        assert page.locator(".chat-model").is_hidden()
        assert page.inner_text("[data-chat-model]") == "No local model running: I'll look things up instead"
        if where == "beside":
            assert page.get_attribute("#chat-toggle", "title") == "Ask CloseDesk: no local model running"


@both
def test_the_details_and_the_button_by_keyboard(page, later, where):  # noqa: F811
    with serving(later) as base:
        _open(page, base, where)
        _line(page, "No local model running. Looking things up works.")
        page.focus(".chat-model summary")
        page.keyboard.press("Enter")
        assert page.inner_text(".model-said") == "LM Studio is closed."
        page.keyboard.press("Tab")
        page.keyboard.press("Enter")
        _line(page, "The local model is getting ready (42%). You can ask now.")
        assert later.posted == ["start"] and page.locator(".chat-model button:visible").count() == 0
        assert page.evaluate("() => document.activeElement.tagName") == "SUMMARY"
        assert "gemma-4-12b" in page.inner_text(".model-said"), "still open"
        later.model = READY
        _line(page, "Ready")


def test_a_button_that_failed_says_so_and_one_for_settings_leads_there(page, later):  # noqa: F811
    later.after = 409
    with serving(later) as base:
        _open(page, base)
        page.click(".chat-model button:visible")
        page.wait_for_selector(".model-problem:has-text(\"That didn't work: LM Studio didn't start.\")")
        page.wait_for_timeout(300)  # it looks again by itself after that
        later.model = {**OFF, "action": {"id": "install", "label": "Set up a model"}}
        _look_around(page)
        page.click(".chat-model a:has-text('Set up a model')")
        page.wait_for_url("**/app/settings")
        assert later.posted == ["start"]


def test_it_is_looked_at_again_only_while_there_is_something_to_wait_for(page, later):  # noqa: F811
    with serving(later) as base:
        for now, again in ((READY, False), (OFF, False), (LOADING, True)):
            later.model = now
            _open(page, base)
            page.wait_for_timeout(600)
            before = later.asks
            page.wait_for_timeout(3200)
            assert (later.asks > before) is again, now["state"]
        page.click(CLOSE)
        page.wait_for_timeout(2800)  # the look that was due as it closed
        before = later.asks
        page.wait_for_timeout(3200)
        assert later.asks == before, "closed"
        assert later.most == 1


# ---------- An answer that waits ----------


@both
def test_the_line_under_a_waiting_answer_follows_the_model(page, later, scripted, where):  # noqa: F811
    scripted(_looked_up("t1"))
    with serving(later) as base:
        _open(page, base, where)
        _waits(page, later, "What do we owe?")
        _said(page, "Looked up: 2 bills.")
        _said(page, ONCE_IT_IS)
        assert not page.locator("#chat .msg.pending").count() and page.inner_text(".chat-form [type='submit']") == "Send"
        page.click(".msg-later button:has-text('Start the model')")
        _said(page, BY_ITSELF)
        assert later.posted == ["start"]
        later.model = READY
        later.waiting["What do we owe?"]["state"] = "writing"
        _said(page, WRITING)
        page.focus(".msg-later button:visible")
        later.comes("What do we owe?", "You owe $12,850.00 on two bills.")
        _said(page, "You owe $12,850.00 on two bills.")
        assert page.locator("#chat .msg").count() == 2 and page.locator(".msg-later").count() == 0
        assert "Looked up" not in page.inner_text("#chat .chat-log")
        assert page.evaluate("() => document.activeElement.tagName") == "TEXTAREA", "the button went, the keys stay in the chat"


def test_dont_wait_keeps_what_was_looked_up(page, later, scripted):  # noqa: F811
    scripted(_looked_up("t1"))
    with serving(later) as base:
        _open(page, base)
        _waits(page, later, "What do we owe?")
        page.route("**/chat/waiting/stop", lambda route: route.fulfill(status=500, json={}))
        page.click(".msg-later button:has-text(\"Don't wait\")")
        page.wait_for_selector("#toast:has-text('CloseDesk is still waiting with this question. Try again in a moment.')")
        page.unroute("**/chat/waiting/stop")
        page.focus(".msg-later button:has-text(\"Don't wait\")")
        page.keyboard.press("Enter")
        page.wait_for_selector(".msg-later", state="detached")
        assert later.posted == ["t1"]
        assert page.evaluate("() => document.activeElement.tagName") == "TEXTAREA"
        _open(page, base)
        _said(page, "Looked up: 2 bills.")
        assert page.locator(".msg-later").count() == 0


def test_one_that_waited_too_long_can_be_asked_again(page, later, scripted):  # noqa: F811
    asked = scripted(_looked_up("t1"), [_says("Two bills, $12,850.00.")])
    with serving(later) as base:
        _open(page, base)
        _waits(page, later, "What do we owe?")
        later.waiting["What do we owe?"]["state"] = "over"
        _said(page, OVER)
        assert page.locator(".msg-later button:visible").all_inner_texts() == ["Ask again"]
        later.waiting.clear()
        page.click(".msg-later button:has-text('Ask again')")
        _said(page, "Two bills, $12,850.00.")
    assert asked == ["What do we owe?"] * 2


@pytest.mark.parametrize("anchors", [True, False])
def test_the_full_answer_moves_nothing_and_takes_no_keys(page, later, scripted, anchors):  # noqa: F811
    long = "\n\n".join(f"Paragraph {n} of the answer below, long enough to scroll." for n in range(30))
    scripted(_looked_up("t1"), [_says(long)])
    with serving(later) as base:
        _open(page, base, height=700)
        if not anchors:
            page.add_style_tag(content=".chat-log { overflow-anchor: none; }")
        _waits(page, later, "What do we owe?")
        _ask(page, "Tell me about Northwind")
        _said(page, "Paragraph 29")
        page.evaluate("() => { document.querySelector('.chat-log').scrollTop = 420; }")
        page.click("#chat textarea")
        page.keyboard.type("And next")
        where = "() => [...document.querySelectorAll('.msg p')].find((p) => p.textContent.startsWith('Paragraph 9 ')).getBoundingClientRect().top"
        page.wait_for_timeout(200)
        before = page.evaluate(where)
        later.comes("What do we owe?", "\n\n".join(f"Bill {n} is due." for n in range(12)))
        page.wait_for_function("() => document.querySelector('.chat-log').textContent.includes('Bill 11 is due.')")
        page.wait_for_timeout(200)
        assert abs(page.evaluate(where) - before) <= 1
        page.keyboard.type(" week?")
        assert page.input_value("#chat textarea") == "And next week?"
        assert page.locator("#chat .msg").count() == 4


def test_the_full_answer_comes_while_the_next_one_is_written(page, later, scripted):  # noqa: F811
    rest = threading.Event()
    scripted(_looked_up("t1"), [_says("Northwind sells"), rest, _says(" steel.")])
    with serving(later) as base:
        _open(page, base)
        _waits(page, later, "What do we owe?")
        _ask(page, "Tell me about Northwind")
        _said(page, "Northwind sells")
        later.comes("What do we owe?", "You owe $12,850.00.")
        _said(page, "You owe $12,850.00.")
        assert page.locator("#chat .msg.pending").count() == 1, "the next one goes on"
        rest.set()
        _said(page, "Northwind sells steel.")
        assert [text.split("\n")[0] for text in page.locator("#chat .msg").all_inner_texts()] == [
            "What do we owe?", "You owe $12,850.00.", "Tell me about Northwind", "Northwind sells steel."]


# ---------- Another page, another window ----------


def test_it_still_waits_on_the_next_page_and_in_the_chats_own_window(page, later, scripted):  # noqa: F811
    scripted(_looked_up("t1"))
    with serving(later) as base:
        _open(page, base)
        _waits(page, later, "What do we owe?")
        page.click(".rail nav a[href='/actions']")
        page.wait_for_url("**/actions")
        page.click("#chat-toggle")
        _said(page, ONCE_IT_IS)
        window = page.context.new_page()
        _open(window, base, "window")
        _said(window, ONCE_IT_IS)
        window.click(".msg-later button:has-text(\"Don't wait\")")
        page.wait_for_selector(".msg-later", state="detached")
        for each in (page, window):
            assert each.locator("#chat .msg").count() == 2
            _said(each, "Looked up: 2 bills.")


@pytest.mark.parametrize("where", ["next page", "stays", "another"])
def test_the_answer_that_came_elsewhere_is_said_once_and_shown(page, later, scripted, where):  # noqa: F811
    question = "What do we owe Northwind Supply for the steel beams delivered in October and November?"
    scripted(_looked_up("t1"), [_says("Two.")])
    with serving(later) as base:
        _open(page, base)
        _waits(page, later, question)
        chat_id = _chat_id(page)
        if where == "another":
            page.click("#chat [data-action='new-chat']")
            _ask(page, "What needs a reply?")
            _said(page, "Two.")
        elif where == "stays":
            page.click(CLOSE)
        later.comes(question, "You owe $12,850.00.", chat_id)
        if where == "next page":
            page.click(".rail nav a[href='/actions']")
            page.wait_for_url("**/actions")
        else:
            _look_around(page)
        page.wait_for_selector(TOAST)
        assert page.inner_text("#toast span") == "Your question has its full answer: What do we owe Northwind Supply for the steel beams deliver…"
        page.click("#toast button:has-text('Show')")
        page.wait_for_function("() => document.activeElement.matches('#chat .msg.assistant')")
        assert "You owe $12,850.00." in page.evaluate("() => document.activeElement.innerText")
        assert _chat_id(page) == chat_id and page.locator("#chat .msg").count() == 2
        page.wait_for_timeout(1600)
        page.goto(f"{base}/app/all")  # nor in the workspace
        page.wait_for_selector("body.ready")
        page.wait_for_timeout(500)
        assert page.locator("#toasts .toast:has-text('full answer')").count() == 0
        page.goto(base)
        page.wait_for_timeout(700)
        assert page.locator(TOAST).count() == 0 or page.locator(TOAST).is_hidden()


def test_no_word_for_an_answer_seen_as_it_came(page, later, scripted):  # noqa: F811
    scripted(_looked_up("t1"))
    with serving(later) as base:
        _open(page, base)
        _waits(page, later, "What do we owe?")
        later.comes("What do we owe?", "You owe $12,850.00.", _chat_id(page))
        _said(page, "You owe $12,850.00.")
        page.wait_for_timeout(1600)  # long enough to be seen
        page.goto(f"{base}/actions")
        page.wait_for_timeout(700)
        assert page.locator("#toast").is_hidden()


def test_a_page_left_as_the_answer_came_leaves_the_word_to_the_next(page, later, scripted):  # noqa: F811
    scripted(_looked_up("t1"))
    with serving(later) as base:
        _open(page, base)
        _waits(page, later, "What do we owe?")
        later.comes("What do we owe?", "You owe $12,850.00.", _chat_id(page))
        # The next page is opened the moment the answer is drawn, and the one after it the moment the word is.
        page.evaluate("""() => new MutationObserver(() => document.querySelector('.chat-log').textContent.includes('$12,850.00') && location.assign('/actions'))
            .observe(document.querySelector('.chat-log'), { childList: true, subtree: true })""")
        page.wait_for_url("**/actions")
        page.wait_for_selector(TOAST)
        page.evaluate("() => location.assign('/bills')")
        page.wait_for_url("**/bills")
        page.wait_for_selector(TOAST)
        page.wait_for_timeout(1600)
        page.goto(f"{base}/actions")
        page.wait_for_timeout(700)
        assert page.locator("#toast").is_hidden()


def test_two_answers_are_both_said_and_an_undo_is_left_alone(page, later, scripted):  # noqa: F811
    scripted(_looked_up("t1"), _looked_up("t2"))
    with serving(later) as base:
        _open(page, base)
        _waits(page, later, "What do we owe?", "t1")
        _waits(page, later, "Who is late?", "t2")
        page.wait_for_function("() => document.querySelectorAll('.msg-later').length === 2")
        chat_id = _chat_id(page)
        page.click(CLOSE)
        # Another message is up, with its button.
        page.evaluate("() => { const box = document.querySelector('#toast'); box.innerHTML = '<span>Filed.</span><button>Undo</button>'; box.hidden = false; }")
        later.comes("What do we owe?", "Full one.", chat_id)
        later.comes("Who is late?", "Full two.", chat_id)
        _look_around(page)
        page.wait_for_timeout(500)
        assert page.inner_text("#toast span") == "Filed."
        page.evaluate("() => { document.querySelector('#toast').hidden = true; }")
        _look_around(page)
        page.wait_for_selector("#toast:has-text('What do we owe?')")
        page.click("#toast [aria-label='Dismiss']")
        _look_around(page)
        page.wait_for_selector("#toast:has-text('Who is late?')")


# ---------- With the real server ----------


def test_from_question_to_full_answer_with_the_real_server(settings, loaded, page, model):  # noqa: F811
    settings.llm = None
    question, second = "Summarize what Northwind wrote", "Draft a note to Harbor Steel"
    app = web.create_app(settings, loaded)
    app.state.model_ready.view = lambda: {"state": model.state, "said": "LM Studio is loading the model.", "action": None, "percent": None, "model": "", "suggested": None}
    try:
        with serving(app) as base:
            page.route("**/api/setup/model", lambda route: route.fulfill(json=app.state.model_ready.view()))
            _open(page, base)
            _line(page, "The local model is getting ready. You can ask now.")
            _ask(page, question)
            _said(page, BY_ITSELF)
            page.click(".rail nav a[href='/actions']")  # left while it waits
            page.wait_for_url("**/actions")
            model.state, model.active = "ready", True
            _wait_for(page, lambda: page.evaluate("async () => (await (await fetch('/api/state', { headers: { 'X-CloseDesk': '1' } })).json()).chat.answered.length") == 1)
            page.click(".rail nav a[href='/']")
            page.wait_for_selector(TOAST)
            page.click("#toast button:has-text('Show')")
            _said(page, f"The full answer to: {question}")
            assert page.locator(".msg-later").count() == 0 and page.locator("#chat .msg").count() == 2
            _line(page, "Ready")
            # And one that comes while it is looked at.
            model.state, model.active = "loading", False
            _ask(page, second)
            page.wait_for_selector(".msg-later")
            model.state, model.active = "ready", True
            _said(page, f"The full answer to: {second}")
            assert page.locator("#chat .msg").count() == 4
    finally:
        app.state.waiting.close()
