"""Ask CloseDesk while the local model isn't there yet, in a real browser: the line that says where the model stands, a
question that waits for it and has its full answer put in its place, and the word that it came. What the server says
of the model and of the waiting questions is scripted here (``Later``), as are the answers (``answer_stream``
replaced). Skipped without Playwright's Chromium."""

from __future__ import annotations

import json
import re
import threading
import time

import pytest

pytest.importorskip("playwright")

from controller_inbox import local_llm, web  # noqa: E402
from liveserver import serving  # noqa: E402

START = {"id": "start", "label": "Start the model"}
OFF = {"state": "closed", "said": "LM Studio is closed.", "action": START, "percent": None, "model": "", "suggested": None}
LOADING = {"state": "loading", "said": "LM Studio is loading the model.", "action": None, "percent": 42, "model": "gemma-4-12b", "suggested": None}
READY = {"state": "ready", "said": "LM Studio is running.", "action": None, "percent": None, "model": "gemma-4-12b", "suggested": None}
BY_ITSELF = "This needs the local model, which is getting ready. The full answer comes here by itself."
ONCE_IT_IS = "This needs the local model, which isn't running. The full answer comes here once it is."
WRITING = "The local model is writing the full answer. It comes here by itself."
OVER = "The local model didn't give a full answer to this."
TOAST = "#toasts .toast:has-text('Your question has its full answer')"


class Later:
    """The app with the addresses the pages ask for: the model's state, and the questions that wait for it."""

    def __init__(self, app):
        self.app, self.state = app, app.state
        self.model: dict | None = dict(OFF)  # None: 404, the address isn't there
        self.after: dict | int = dict(LOADING)  # what the button's POST answers: a state, or an error's number
        self.posted: list = []
        self.waiting: dict[str, dict] = {}  # question -> {"id", "state"}
        self.full: dict[str, tuple[str, str]] = {}  # question -> its token and full answer
        self.answered: list[dict] = []
        self.asks = self.most = self.now = 0
        self.slow = 0.0

    def comes(self, question: str, text: str, chat_id: str = "") -> None:
        token = self.waiting.pop(question)["id"]
        self.full[question] = (token, text)
        self.answered.append({"id": token, "chat_id": chat_id, "question": question})

    async def __call__(self, scope, receive, send):
        path, method = scope.get("path", ""), scope.get("method", "")
        if path == "/api/setup/model" and self.model is not None:
            return await self._model(method, receive, send)
        if path == "/api/setup/model":
            self.asks += 1
            return await _json(send, 404, {"detail": "Not Found"})
        if path == "/chat/waiting/stop":
            token = json.loads(await _body(receive))["id"]
            gone = [question for question, each in self.waiting.items() if each["id"] == token]
            for question in gone:
                del self.waiting[question]
            self.posted.append(token)
            return await _json(send, 200, {"stopped": bool(gone)})
        chat = re.fullmatch(r"/chats/([\w-]+)", path)
        if method != "GET" or not (chat or path == "/api/state"):
            return await self.app(scope, receive, send)
        start, body = {}, b""

        async def keep(message):
            nonlocal body
            if message["type"] == "http.response.start":
                start.update(message)
            else:
                body += message.get("body", b"")

        await self.app(scope, receive, keep)
        data = json.loads(body)
        if chat:
            question = ""
            for turn in data.get("turns", []):
                if turn["role"] == "user":
                    question = turn["text"]
                elif question in self.waiting:
                    turn["waiting"] = dict(self.waiting[question])
                elif question in self.full:
                    turn.update(text=self.full[question][1], late=True, mode="model")
        else:
            data["chat"] = {"waiting": len(self.waiting), "answered": self.answered}
        await _json(send, start["status"], data)

    async def _model(self, method, receive, send):
        import asyncio

        self.now += 1
        self.most = max(self.most, self.now)
        try:
            if method == "POST":
                self.posted.append(json.loads(await _body(receive))["do"])
                if isinstance(self.after, int):
                    return await _json(send, self.after, {"detail": "LM Studio didn't start."})
                self.model = dict(self.after)
            else:
                self.asks += 1
                if self.slow:
                    await asyncio.sleep(self.slow)
            await _json(send, 200, self.model)
        finally:
            self.now -= 1


async def _body(receive) -> bytes:
    body = b""
    while True:
        message = await receive()
        body += message.get("body", b"")
        if not message.get("more_body"):
            return body


async def _json(send, status: int, data) -> None:
    body = json.dumps(data).encode()
    await send({"type": "http.response.start", "status": status, "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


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
def later(settings, store):
    return Later(web.create_app(settings, store))


def _says(text):
    return {"type": "delta", "text": text}


def _looked_up(token, text="Looked up: 2 bills."):
    return [{"type": "sources", "sources": [], "mode": "lookup"}, _says(text), {"type": "waiting", "id": token}]


def _open(page, base, height=900):
    page.set_viewport_size({"width": 1280, "height": height})
    page.goto(f"{base}/app/bills")  # not a page of the mail: with none, that is the set-up, which asks for itself
    if page.locator("#chat").is_hidden():
        page.click("#chat-btn")
    page.wait_for_selector("#chat .chat-log > *")


def _ask(page, question):
    page.fill("#chat textarea", question)
    page.press("#chat textarea", "Enter")


def _said(page, text):
    page.wait_for_selector(f"#chat .msg:has-text(\"{text}\")")


def _line(page, text):
    page.wait_for_function("(text) => document.querySelector('.chat-model .model-line').textContent === text", arg=text)


def _on_their_way(page) -> set:
    """The page's requests that have no answer yet."""
    going: set = set()
    page.on("request", going.add)
    page.on("requestfinished", going.discard)
    page.on("requestfailed", going.discard)
    return going


def _quiet(page, going, seconds=0.5):
    """Everything asked is answered, and nothing more is asked for a while."""
    still = time.monotonic()

    def true():
        nonlocal still
        if going:
            still = time.monotonic()
        return time.monotonic() - still > seconds

    _wait_for(page, true)


def _wait_for(page, true, seconds=10):
    until = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < until, "it didn't happen"
        page.wait_for_timeout(50)


def _waits(page, later, question, token="t1"):
    """Ask ``question``, which then waits for the model."""
    later.waiting[question] = {"id": token, "state": "waiting"}
    _ask(page, question)
    page.wait_for_selector("#chat .msg-later")


# ---------- The line at the top ----------


@pytest.mark.parametrize(("model", "line", "dot", "title"), [
    (READY, "Ready", "live", "local model running"),
    ({**READY, "state": "elsewhere"}, "Ready. The model is on another computer: mail text is sent there.", "live", "model running on another computer"),
    (LOADING, "The local model is getting ready (42%). You can ask now.", "getting", "the local model is getting ready"),
    ({**LOADING, "state": "starting", "percent": None}, "The local model is getting ready. You can ask now.", "getting", "the local model is getting ready"),
    ({**LOADING, "state": "downloading"}, "The local model is being downloaded (42%). You can ask now.", "getting", "the local model is being downloaded"),
    (OFF, "No local model running. Looking things up works.", "", "no local model running"),
    ({**OFF, "state": "no_model"}, "No local model running. Looking things up works.", "", "no local model running"),
    ({**OFF, "state": "failed"}, "The local model has stopped. Looking things up works.", "", "the local model has stopped"),
    # Set to another computer, which doesn't answer: no model is named, and it isn't ready.
    ({**OFF, "state": "elsewhere"}, "The computer with the model isn't answering. Looking things up works.", "", "no local model running"),
])
def test_the_line_and_the_dot_say_the_same(page, later, model, line, dot, title):
    later.model = model
    with serving(later) as base:
        _open(page, base)
        _line(page, line)
        button = page.locator("#chat-btn")
        assert button.get_attribute("title") == f"Ask CloseDesk: {title}"
        classes = button.get_attribute("class").split()
        assert [each for each in ("live", "getting") if each in classes] == ([dot] if dot else [])
        assert page.locator("#chat .chat-status").is_hidden(), "one line, not two"
        assert page.locator(".chat-model button:visible").all_inner_texts() == ([START["label"]] if model["action"] else [])
        assert "gemma" not in page.inner_text(".chat-model")


def test_without_the_address_all_is_as_before(page, later):
    later.model = None
    with serving(later) as base:
        _open(page, base)
        page.wait_for_selector("#chat header:has-text('No local model: answers come from looking things up')")
        page.wait_for_timeout(300)
        assert later.asks == 1
        page.click("#chat-btn")
        page.click("#chat-btn")
        page.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
        page.wait_for_timeout(500)
        assert later.asks == 1, "asked once"
        assert page.locator(".chat-model").is_hidden()
        assert page.get_attribute("#chat-btn", "title") == "Ask CloseDesk: no local model running"


def test_the_details_open_by_keyboard_and_stay_open(page, later):
    later.model = LOADING
    with serving(later) as base:
        _open(page, base)
        _line(page, "The local model is getting ready (42%). You can ask now.")
        page.focus(".chat-model summary")
        page.keyboard.press("Enter")
        assert page.inner_text(".model-said").split("\n")[0] == "LM Studio is loading the model."
        assert "gemma-4-12b" in page.inner_text(".model-said")
        later.model = {**LOADING, "percent": 77}
        _line(page, "The local model is getting ready (77%). You can ask now.")
        assert page.locator(".model-said").is_visible()
        assert page.evaluate("() => document.activeElement.tagName") == "SUMMARY"


def test_the_button_shows_what_it_was_answered_and_leaves_the_keys_somewhere(page, later):
    with serving(later) as base:
        _open(page, base)
        page.focus(".chat-model button:visible")
        page.keyboard.press("Enter")
        _line(page, "The local model is getting ready (42%). You can ask now.")
        assert later.posted == ["start"]
        assert page.locator(".chat-model button:visible").count() == 0
        assert page.evaluate("() => document.activeElement.tagName") == "SUMMARY"
        # It is looked at again by itself until it is ready.
        later.model = READY
        _line(page, "Ready")


def test_a_button_that_failed_says_so(page, later):
    later.after = 409
    with serving(later) as base:
        _open(page, base)
        page.click(".chat-model button:visible")
        page.wait_for_selector(".model-problem:has-text(\"That didn't work: LM Studio didn't start.\")")
        _line(page, "No local model running. Looking things up works.")
        later.after = LOADING
        page.click(".chat-model button:visible")
        _line(page, "The local model is getting ready (42%). You can ask now.")
        assert page.locator(".model-problem").is_hidden()


def test_a_button_the_page_cannot_do_leads_to_settings(page, later):
    later.model = {**OFF, "action": {"id": "install", "label": "Set up a model"}}
    with serving(later) as base:
        _open(page, base)
        page.click(".chat-model a:has-text('Set up a model')")
        page.wait_for_url("**/app/settings")
        assert later.posted == []


@pytest.mark.parametrize("how", ["gone", "error"])
def test_ready_is_not_said_when_closedesk_does_not_answer(page, later, how):
    later.model = READY
    with serving(later) as base:
        _open(page, base)
        _line(page, "Ready")
        for path in ("**/api/setup/model", "**/api/state"):
            page.route(path, lambda route: route.abort() if how == "gone" else route.fulfill(status=500, json={}))
        page.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
        _line(page, "CloseDesk isn't answering." if how == "gone" else "CloseDesk can't tell whether the local model is running.")
        assert "live" not in page.get_attribute("#chat-btn", "class").split()
        page.unroute("**/api/setup/model")
        page.unroute("**/api/state")
        page.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
        _line(page, "Ready")


def test_never_two_looks_at_once_and_an_old_one_does_not_undo_the_button(page, later):
    with serving(later) as base:
        _open(page, base)
        _line(page, "No local model running. Looking things up works.")
        later.slow, before = 1.0, later.asks
        for _ in range(4):
            page.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
            page.wait_for_timeout(60)
        _wait_for(page, lambda: later.asks > before)
        assert later.most == 1
        page.click(".chat-model button:visible")  # while the look, asked before it, is on its way
        _line(page, "The local model is getting ready (42%). You can ask now.")
        page.wait_for_timeout(1200)
        _line(page, "The local model is getting ready (42%). You can ask now.")


def test_the_side_bar_says_what_the_chat_was_just_told(page, later):
    """One look for them both: the button pressed in the chat, and the side bar said "Off" for up to a minute more."""
    with serving(later) as base:
        _open(page, base)
        _line(page, "No local model running. Looking things up works.")
        page.wait_for_selector("#rail-stand .off:has-text('Local AI model')")
        page.click(".chat-model button:visible")
        page.wait_for_selector("#rail-stand .busy:has-text('Loading 42%')", timeout=2000)


# ---------- An answer that waits ----------


def test_the_line_under_a_waiting_answer_follows_the_model(page, later, scripted):
    scripted(_looked_up("t1"))
    with serving(later) as base:
        _open(page, base)
        _waits(page, later, "What do we owe?")
        _said(page, "Looked up: 2 bills.")
        _said(page, ONCE_IT_IS)
        assert not page.locator("#chat .msg.pending").count(), "the answer is finished, and the box is free"
        page.click(".msg-later button:has-text('Start the model')")
        _said(page, BY_ITSELF)
        assert later.posted == ["start"]
        later.model = READY
        later.waiting["What do we owe?"]["state"] = "writing"
        _said(page, WRITING)
        later.comes("What do we owe?", "You owe $12,850.00 on two bills.")
        _said(page, "You owe $12,850.00 on two bills.")
        assert page.locator("#chat .msg").count() == 2 and page.locator(".msg-later").count() == 0
        assert "Looked up" not in page.inner_text("#chat .chat-log")


def test_dont_wait_keeps_what_was_looked_up(page, later, scripted):
    scripted(_looked_up("t1"))
    with serving(later) as base:
        _open(page, base)
        _waits(page, later, "What do we owe?")
        page.focus(".msg-later button:has-text(\"Don't wait\")")
        page.keyboard.press("Enter")
        page.wait_for_selector(".msg-later", state="detached")
        _said(page, "Looked up: 2 bills.")
        assert later.posted == ["t1"]
        assert page.evaluate("() => document.activeElement.tagName") == "TEXTAREA"
        page.reload()
        _said(page, "Looked up: 2 bills.")
        assert page.locator(".msg-later").count() == 0


def test_dont_wait_that_failed_says_so(page, later, scripted):
    scripted(_looked_up("t1"))
    with serving(later) as base:
        _open(page, base)
        _waits(page, later, "What do we owe?")
        page.route("**/chat/waiting/stop", lambda route: route.fulfill(status=500, json={}))
        page.click(".msg-later button:has-text(\"Don't wait\")")
        page.wait_for_selector("#toasts .toast.error")
        page.unroute("**/chat/waiting/stop")
        page.click(".msg-later button:has-text(\"Don't wait\")")
        page.wait_for_selector(".msg-later", state="detached")


def test_one_that_waited_too_long_can_be_asked_again(page, later, scripted):
    asked = scripted(_looked_up("t1"), [_says("Two bills, $12,850.00.")])
    with serving(later) as base:
        _open(page, base)
        _waits(page, later, "What do we owe?")
        later.waiting["What do we owe?"]["state"] = "over"
        _said(page, OVER)
        assert page.locator(".msg-later button").all_inner_texts() == ["Ask again"]
        later.waiting.clear()
        page.click(".msg-later button:has-text('Ask again')")
        _said(page, "Two bills, $12,850.00.")
    assert asked == ["What do we owe?"] * 2


@pytest.mark.parametrize("anchors", [True, False])
def test_the_full_answer_moves_nothing_and_takes_no_keys(page, later, scripted, anchors):
    """``anchors``: Chromium keeps the place by itself; the Mac window's WebKit doesn't."""
    long = "\n\n".join(f"Paragraph {n} of the answer below, long enough to scroll." for n in range(30))
    scripted(_looked_up("t1"), [_says(long)])
    with serving(later) as base:
        _open(page, base, height=700)
        if not anchors:
            page.add_style_tag(content=".chat-log { overflow-anchor: none; }")
        _waits(page, later, "What do we owe?")
        _ask(page, "Tell me about Northwind")
        _said(page, "Paragraph 29")
        # The middle of the second answer is read, and the next question typed.
        page.evaluate("() => { const log = document.querySelector('.chat-log'); log.scrollTop = 320; }")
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


def test_the_full_answer_comes_while_the_next_one_is_written(page, later, scripted):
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


def test_a_question_that_did_not_get_there_still_says_so_while_another_waits(page, later, scripted):
    """Looking at the conversation again doesn't take away what this window alone knows."""
    scripted(_looked_up("t1"))
    with serving(later) as base:
        _open(page, base)
        _waits(page, later, "What do we owe?")
        page.route("**/chat", lambda route: route.abort())
        _ask(page, "Who is late?")
        _said(page, "CloseDesk isn't answering.")
        later.waiting["What do we owe?"]["state"] = "writing"
        _said(page, WRITING)
        page.wait_for_timeout(300)
        _said(page, "CloseDesk isn't answering.")
        assert page.input_value("#chat textarea") == "Who is late?"
        later.comes("What do we owe?", "You owe $12,850.00.")
        _said(page, "You owe $12,850.00.")
        _said(page, "CloseDesk isn't answering.")


def test_dont_wait_while_the_next_one_is_written(page, later, scripted):
    rest = threading.Event()
    scripted(_looked_up("t1"), [_says("Northwind sells"), rest, _says(" steel.")])
    with serving(later) as base:
        _open(page, base)
        _waits(page, later, "What do we owe?")
        _ask(page, "Tell me about Northwind")
        _said(page, "Northwind sells")
        page.click(".msg-later button:has-text(\"Don't wait\")")
        page.wait_for_selector(".msg-later", state="detached")
        rest.set()
        _said(page, "Northwind sells steel.")
        assert page.locator("#chat .msg").count() == 4 and page.locator(".msg-later").count() == 0


def test_two_can_wait_in_one_conversation(page, later, scripted):
    scripted(_looked_up("t1", "First lookup."), _looked_up("t2", "Second lookup."))
    with serving(later) as base:
        _open(page, base)
        _waits(page, later, "What do we owe?", "t1")
        _waits(page, later, "Who is late?", "t2")
        _said(page, "Second lookup.")
        assert page.locator(".msg-later").count() == 2
        later.comes("What do we owe?", "Full one.")
        _said(page, "Full one.")
        assert page.locator(".msg-later").count() == 1
        later.comes("Who is late?", "Full two.")
        _said(page, "Full two.")
        assert page.locator("#chat .msg").count() == 4


def test_a_question_that_waits_is_there_after_a_reload_and_in_a_second_window(page, later, scripted):
    scripted(_looked_up("t1"))
    with serving(later) as base:
        _open(page, base)
        _waits(page, later, "What do we owe?")
        page.reload()
        _said(page, ONCE_IT_IS)
        other = page.context.new_page()
        _open(other, base)
        _said(other, ONCE_IT_IS)
        other.click(".msg-later button:has-text(\"Don't wait\")")
        other.wait_for_selector(".msg-later", state="detached")
        page.wait_for_selector(".msg-later", state="detached")
        for each in (page, other):
            assert each.locator("#chat .msg").count() == 2
            _said(each, "Looked up: 2 bills.")


# ---------- It came while the person was elsewhere ----------


def _look_around(page):
    page.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")


def _chat_id(page):
    return page.evaluate("() => localStorage.getItem('closedesk-chat-id')")


@pytest.mark.parametrize("where", ["closed", "another", "reloaded"])
def test_the_answer_that_came_elsewhere_is_said_once_and_shown(page, later, scripted, where):
    question = "What do we owe Northwind Supply for the steel beams delivered in October and November?"
    scripted(_looked_up("t1"), [_says("Two.")])
    with serving(later) as base:
        _open(page, base)
        _waits(page, later, question)
        chat_id = _chat_id(page)
        if where == "another":
            page.click("#chat [aria-label='New conversation']")
            _ask(page, "What needs a reply?")
            _said(page, "Two.")
        else:
            page.click("#chat [aria-label='Close Ask CloseDesk']")
        later.comes(question, "You owe $12,850.00.", chat_id)
        page.reload() if where == "reloaded" else _look_around(page)
        page.wait_for_selector(TOAST)
        said = page.inner_text("#toasts .toast-text")
        assert said == "Your question has its full answer: What do we owe Northwind Supply for the steel beams deliver…"
        page.click("#toasts button:has-text('Show')")
        _said(page, "You owe $12,850.00.")
        page.wait_for_function("() => document.activeElement.matches('#chat .msg.bot')")
        assert "You owe $12,850.00." in page.evaluate("() => document.activeElement.innerText")
        assert _chat_id(page) == chat_id and page.locator("#chat .msg").count() == 2
        page.reload()
        _said(page, "You owe $12,850.00.")
        page.click("#chat [aria-label='Close Ask CloseDesk']")
        _look_around(page)
        page.wait_for_timeout(500)
        assert page.locator(TOAST).count() == 0


def test_no_word_for_an_answer_seen_as_it_came(page, later, scripted):
    scripted(_looked_up("t1"))
    with serving(later) as base:
        _open(page, base)
        _waits(page, later, "What do we owe?")
        later.comes("What do we owe?", "You owe $12,850.00.", _chat_id(page))
        _said(page, "You owe $12,850.00.")
        _look_around(page)
        page.click("#chat [aria-label='Close Ask CloseDesk']")
        _look_around(page)
        page.wait_for_timeout(500)
        assert page.locator(TOAST).count() == 0


def test_two_windows_say_it_once(page, later, scripted):
    scripted(_looked_up("t1"))
    with serving(later) as base:
        _open(page, base)
        _waits(page, later, "What do we owe?")
        chat_id = _chat_id(page)
        page.click("#chat [aria-label='Close Ask CloseDesk']")
        other = page.context.new_page()
        other.goto(f"{base}/app/all")
        other.wait_for_selector("body.ready")
        later.comes("What do we owe?", "You owe $12,850.00.", chat_id)
        _look_around(page)
        _look_around(other)
        _wait_for(page, lambda: page.locator(TOAST).count() + other.locator(TOAST).count())
        page.wait_for_timeout(700)
        assert page.locator(TOAST).count() + other.locator(TOAST).count() == 1


def test_two_answers_are_both_said_and_an_undo_is_left_alone(page, later, scripted):
    scripted(_looked_up("t1"), _looked_up("t2"))
    with serving(later) as base:
        _open(page, base)
        _waits(page, later, "What do we owe?", "t1")
        _waits(page, later, "Who is late?", "t2")
        page.wait_for_function("() => document.querySelectorAll('.msg-later').length === 2")
        chat_id = _chat_id(page)
        page.click("#chat [aria-label='Close Ask CloseDesk']")
        page.evaluate("async () => (await import('/static/ui/dom.js')).toast('Filed.', { action: 'Undo', onAction: () => {}, ms: 1500 })")
        later.comes("What do we owe?", "Full one.", chat_id)
        later.comes("Who is late?", "Full two.", chat_id)
        _look_around(page)
        page.wait_for_timeout(500)
        assert page.locator("#toasts button:has-text('Undo')").count() == 1 and page.locator(TOAST).count() == 0
        page.wait_for_selector("#toasts button:has-text('Undo')", state="detached")
        _look_around(page)
        page.wait_for_selector("#toasts .toast:has-text('What do we owe?')")
        page.click("#toasts [aria-label='Dismiss']")
        page.wait_for_selector(TOAST, state="detached")
        _look_around(page)
        page.wait_for_selector("#toasts .toast:has-text('Who is late?')")


def test_ready_on_an_open_chat_does_not_go_stale(page, later):
    """Nothing is asked and nobody comes back to the page: the model was closed meanwhile."""
    later.model = READY
    page.clock.install()
    going = _on_their_way(page)
    with serving(later) as base:
        _open(page, base)
        _line(page, "Ready")
        _quiet(page, going)
        later.model = OFF
        # A look the clock jumps ten seconds past is given up as unanswered: in small steps, each look answered in its turn.
        for _ in range(7):
            page.clock.run_for(4_500)
            _quiet(page, going, 0.1)
        _line(page, "No local model running. Looking things up works.")


def test_a_look_asked_for_while_one_is_on_its_way_is_not_answered_by_the_older_one(page, later):
    """The older answer left CloseDesk before the model was closed."""
    later.model = READY
    held = []
    with serving(later) as base:
        _open(page, base)
        _line(page, "Ready")
        page.wait_for_load_state("networkidle")
        page.route("**/api/setup/model", lambda route: held.append(route) if not held else route.fulfill(json=OFF))
        page.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
        _wait_for(page, lambda: held)
        with page.expect_response("**/api/state"):
            page.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
        page.wait_for_timeout(300)
        held[0].fulfill(json=READY)
        # At once, not with the page's next look around.
        page.wait_for_function("() => document.querySelector('.chat-model .model-line').textContent.startsWith('No local model')", timeout=4000)


def test_a_paused_download_is_not_said_to_go_on_and_its_model_is_named_when_it_is_asked_for(page, later):
    """CloseDesk says it with the state "downloading" and the button to go on."""
    later.model = {**LOADING, "state": "downloading", "model": "", "action": {"id": "download", "label": "Go on with it"}, "suggested": {"name": "small-instruct", "gb": 2.1}}
    later.after = {**LOADING, "state": "downloading"}
    sent = []
    page.on("request", lambda request: sent.append(request.post_data_json) if request.method == "POST" and request.url.endswith("/api/setup/model") else None)
    with serving(later) as base:
        _open(page, base)
        _line(page, "The download of the local model is paused (42%). Looking things up works.")
        page.click(".chat-model button:has-text('Go on with it')")
        _line(page, "The local model is being downloaded (42%). You can ask now.")
    assert sent == [{"do": "download", "name": "small-instruct"}]
