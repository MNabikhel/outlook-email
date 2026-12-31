"""Attacks on the questions that wait for the local model, through the real chat and a model server of the test's own that
keeps every request it is sent. Each test says what should happen."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from controller_inbox import chats, local_llm, services, waiting_questions, web
from controller_inbox.fraud import attachments_locked
from controller_inbox.models import EmailRecord
from helpers import PAGE, ndjson_events
from liveserver import serving

FULL = "Here is the whole of it, written by the model."


class Server:
    """A model server: up or not, what it writes, and every prompt it was sent."""

    def __init__(self) -> None:
        self.up = False
        self.writes = [FULL]  # the pieces of each answer; None: the connection breaks off there
        self.asked: list[str] = []
        self.dies = False  # it is gone once a connection broke off
        self.hold: threading.Event | None = None
        me = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def _json(self, code, data):
                body = json.dumps(data).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if me.up and self.path == "/v1/models":
                    return self._json(200, {"data": [{"id": "small-model"}]})
                self._json(404 if me.up else 503, {})

            def do_POST(self):
                sent = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                if not self.path.endswith("/chat/completions"):
                    return self._json(404, {})
                writes = me.writes  # as it is now: a test that sees the prompt may set the next answer
                me.asked.append(sent)
                if me.hold is not None:
                    me.hold.wait(20)
                if not me.up:
                    return self._json(500, {"error": "gone"})
                if not json.loads(sent).get("stream"):
                    return self._json(200, {"choices": [{"message": {"role": "assistant", "content": "".join(piece or "" for piece in writes)}, "finish_reason": "stop"}]})
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for piece in writes:
                    if piece is None:
                        me.up = me.up and not me.dies
                        return
                    self.wfile.write(f"data: {json.dumps({'model': 'small-model', 'choices': [{'delta': {'content': piece}, 'finish_reason': None}]})}\n\n".encode())
                self.wfile.write(f"data: {json.dumps({'choices': [{'delta': {}, 'finish_reason': 'stop'}]})}\n\ndata: [DONE]\n\n".encode())

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        threading.Thread(target=self.http.serve_forever, daemon=True).start()


@pytest.fixture
def server():
    server = Server()
    yield server
    server.http.shutdown()
    server.http.server_close()


@pytest.fixture
def app(settings, loaded, server, monkeypatch):
    monkeypatch.setattr(waiting_questions, "LOOK_SECONDS", 0.02)
    monkeypatch.setattr(waiting_questions, "AGAIN_SECONDS", 0.05)
    settings.llm = None
    settings.llm_base_url = f"http://127.0.0.1:{server.http.server_address[1]}/v1"
    app = web.create_app(settings, loaded)
    app.state.said = {"state": "loading"}
    app.state.model_ready.view = lambda: app.state.said
    yield app
    app.state.waiting.close()
    app.state.answers.stop_all()


@pytest.fixture
def client(app):
    return TestClient(app)


def _ready(app, server):
    server.up, app.state.said = True, {"state": "ready"}


def _until(condition, seconds=15):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.02)
    return condition()


def _ask(client, question, chat_id="", email_id=None):
    events = ndjson_events(client.post("/chat", headers=PAGE, json={"message": question, "chat_id": chat_id, "email_id": email_id}))
    return events[0]["id"], events


def _waits(events):
    return next((event["id"] for event in events if event["type"] == "waiting"), "")


def _turns(client, chat_id):
    return client.get(f"/chats/{chat_id}").json()["turns"]


def _none_waits(app):
    return _until(lambda: app.state.waiting.view()["waiting"] == 0 and not app.state.answers._running)


def _mail(store, key="attack-1", **with_):
    """An invented email, with words nothing else in the sample has."""
    email = next(one for one in store.list_emails(limit=200) if not attachments_locked(one) and one.body_text and not one.attachments)
    fields = {**email.__dict__, "id": key, "subject": "Zebrafish tank service", "sender_name": "Quillfeather Aquatics", "sender_email": "ana@quillfeather.example",
              "body_text": "The zebrafish tank service costs 4,711 dollars and starts on Monday.", "body_preview": "The zebrafish tank service", "actions": [],
              "summary": "", "flags": [], **with_}
    for name in ("conversation_id", "internet_message_id", "thread_id", "conversation_key"):
        if name in fields:
            fields[name] = key
    store.upsert_email(EmailRecord(**fields))
    return store.get_email(key)


def _hold(client, store, email_id):
    client.post(f"/inbox/{email_id}/fraud", headers=PAGE, data={"choice": "fraud"}, follow_redirects=False)
    assert attachments_locked(store.get_email(email_id)), "the test couldn't hold the email"


ASKED = "Summarize the zebrafish email"
FOUND = "These emails match"


# ---------- Lost: the full answer, or the looked-up one that was there ----------


def test_a_model_gone_just_before_the_writing_leaves_the_question_waiting(app, client, server, loaded, settings, monkeypatch):
    """It answered when the question's turn came, and was gone when the writing began (any page's look found that)."""
    _mail(loaded)
    chat_id, events = _ask(client, ASKED)
    assert _waits(events)
    gather, gone = services.digest_now, []

    def then_gone(*args, **kwargs):
        found = gather(*args, **kwargs)
        if not gone:
            gone.append(True)
            server.up, app.state.said = False, {"state": "closed"}
            local_llm.check_model(settings, use_cache=False)
        return found

    monkeypatch.setattr(services, "digest_now", then_gone)
    _ready(app, server)
    assert _until(lambda: gone and not app.state.answers._running)
    turn = _turns(client, chat_id)[1]
    assert turn.get("waiting") and not turn.get("late"), f"a second lookup was saved as the full answer: {turn['text']}"
    _ready(app, server)
    assert _until(lambda: _turns(client, chat_id)[1]["text"] == FULL)


def test_a_question_asked_as_the_model_goes_away_waits(app, client, server, loaded, settings, monkeypatch):
    """The same between "the model is there" and the answer, for a question just asked."""
    _mail(loaded)
    _ready(app, server)
    gather = services.digest_now

    def then_gone(*args, **kwargs):
        found = gather(*args, **kwargs)
        server.up, app.state.said = False, {"state": "starting"}
        local_llm.check_model(settings, use_cache=False)
        return found

    monkeypatch.setattr(services, "digest_now", then_gone)
    chat_id, _events = _ask(client, ASKED)
    turn = _turns(client, chat_id)[1]
    assert turn.get("waiting"), f"nothing waits: {turn['text']}"


@pytest.mark.parametrize("writes", [["The tank ", None], [None], [""]], ids=["breaks off", "sends nothing", "empty"])
def test_a_late_answer_that_fails_once_does_not_take_the_place_of_what_was_found(app, client, server, loaded, writes):
    """The model fails once and answers again a moment later (LM Studio loads it again)."""
    _mail(loaded)
    chat_id, _events = _ask(client, ASKED)
    server.writes = writes
    _ready(app, server)
    assert _until(lambda: server.asked)
    server.writes = [FULL]
    assert _none_waits(app)
    assert _turns(client, chat_id)[1]["text"] == FULL


def test_an_error_of_closedesks_own_does_not_take_the_place_of_what_was_found(app, client, server, loaded, monkeypatch):
    _mail(loaded)
    chat_id, _events = _ask(client, ASKED)
    write, failed = web.answer_stream, []

    def busy_once(*args, **kwargs):
        if not failed:
            failed.append(True)
            raise sqlite3.OperationalError("database is locked")
        yield from write(*args, **kwargs)

    monkeypatch.setattr(web, "answer_stream", busy_once)
    _ready(app, server)
    assert _until(lambda: failed) and _none_waits(app)
    text = _turns(client, chat_id)[1]["text"]
    assert text == FULL or FOUND in text, text


def test_a_busy_database_does_not_end_the_waiting_of_all_the_others(app, client, server, loaded, monkeypatch):
    """One question is given up as too old at a moment the database is busy; another waits behind it."""
    _mail(loaded)
    _old, events = _ask(client, ASKED)
    chat_id, _events = _ask(client, "Explain the zebrafish email")
    change, failed = loaded.change_waiting, []

    def busy_once(*args):
        if not failed:
            failed.append(True)
            raise sqlite3.OperationalError("database is locked")
        return change(*args)

    monkeypatch.setattr(loaded, "change_waiting", busy_once)
    # The thread's own end is what is tested: pytest needn't warn of it.
    monkeypatch.setattr(threading, "excepthook", lambda _args: None)
    waiting = app.state.waiting
    with waiting._lock:
        waiting._turns[_waits(events)]["waiting"]["since"] = "2020-01-01T00:00:00+00:00"
    assert _until(lambda: failed)
    _ready(app, server)
    assert _until(lambda: _turns(client, chat_id)[1]["text"] == FULL, 5), "it says it waits, and nothing looks after it any more"


# ---------- Answered, but another question than the one asked ----------


def test_today_and_tomorrow_stay_the_days_they_were_when_it_was_asked(app, client, server, loaded, monkeypatch):
    """Asked in the evening, answered the next morning, below yesterday's question."""
    day = [date(2026, 9, 22)]
    monkeypatch.setattr(services, "board_day", lambda *_args, **_kwargs: day[0])
    _chat, events = _ask(client, "Summarize the bills due tomorrow")
    assert _waits(events)
    day[0] = date(2026, 9, 23)
    _ready(app, server)
    assert _none_waits(app)
    assert "Today is 2026-09-22" in server.asked[-1], "tomorrow became the day after"


def test_files_added_after_the_question_are_not_what_it_was_about(app, client, server, loaded):
    _mail(loaded)
    chat_id, _events = _ask(client, ASKED)
    added = client.post(f"/chats/{chat_id}/files", headers=PAGE, files={"files": ("lease.txt", b"The lighthouse lease runs until 2031 and costs 900 dollars a month.", "text/plain")})
    assert added.status_code == 200
    _ready(app, server)
    assert _none_waits(app)
    assert "lighthouse lease" not in server.asked[-1]
    assert _turns(client, chat_id)[1]["sources"][0]["id"] == "attack-1"


# ---------- What is said and isn't so ----------


def test_an_answer_that_comes_while_the_conversation_is_read_is_not_called_too_late(app, client, server, loaded, monkeypatch):
    """The turns are read, the full answer is saved, and only then is it asked how the waiting stands."""
    _mail(loaded)
    chat_id, _events = _ask(client, ASKED)
    read = chats.shown_turns

    def answered_since(*args):
        turns = read(*args)
        _ready(app, server)
        assert _none_waits(app)
        return turns

    monkeypatch.setattr(chats, "shown_turns", answered_since)
    turn = _turns(client, chat_id)[1]
    assert (turn.get("waiting") or {}).get("state") != "over", "The local model wasn't there in time for this."


def test_dont_wait_that_could_not_be_saved_does_not_say_the_model_was_too_late(app, client, loaded, monkeypatch):
    _mail(loaded)
    chat_id, events = _ask(client, ASKED)

    def busy(*_args):
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as patch:
        patch.setattr(loaded, "change_waiting", busy)
        assert client.post("/chat/waiting/stop", headers=PAGE, json={"id": _waits(events)}).status_code == 503
    assert _turns(client, chat_id)[1]["waiting"]["state"] == "waiting", "the page was told CloseDesk is still waiting with it"


def test_a_failed_answer_is_not_told_as_the_full_one(app, client, server, loaded):
    _mail(loaded)
    _ask(client, ASKED)
    server.writes = [None]
    _ready(app, server)
    assert _none_waits(app)
    assert app.state.waiting.view()["answered"] == [], "Your question has its full answer: …"


def test_a_question_whose_email_is_held_since_still_shows_that_it_waits(app, client, loaded):
    """Its looked-up answer is taken off the page, and with it the line that it waits and "Don't wait"."""
    _mail(loaded)
    chat_id, _events = _ask(client, ASKED)
    _hold(client, loaded, "attack-1")
    assert app.state.waiting.view()["waiting"] == 1
    assert (_turns(client, chat_id)[1].get("waiting") or {}).get("state") == "waiting"


# ---------- The same in the page itself ----------


def _open(page, app, base, view="workspace"):
    """That view with its chat open. The address the other team supplies says what the test set."""
    page.route("**/api/setup/model", lambda route: route.fulfill(json={"said": "", "action": None, "percent": None, **app.state.said}))
    page.set_viewport_size({"width": 1280, "height": 900})
    page.goto(f"{base}/app/all" if view == "workspace" else base)
    if page.locator("#chat").is_hidden():
        page.click("#chat-btn" if view == "workspace" else "#chat-toggle")
    page.wait_for_selector("#chat .chat-log > *")


def _ask_there(page, question):
    page.fill("#chat textarea", question)
    page.press("#chat textarea", "Enter")


def _look_around(page):
    """The page looks at CloseDesk's state again, as it does when its window is come back to."""
    for _twice in range(2):
        with page.expect_response("**/api/state", timeout=70_000):
            page.evaluate("document.dispatchEvent(new Event('visibilitychange')); window.dispatchEvent(new Event('focus'))")
        page.wait_for_timeout(3000)


@pytest.mark.parametrize("view", ["workspace", "classic"])
def test_page_an_answer_that_broke_off_and_waits_says_so_and_is_shown_when_it_comes(app, server, loaded, page, view):
    _mail(loaded)
    _ready(app, server)
    server.writes, server.dies = ["The tank ", None], True
    with serving(app) as base:
        _open(page, app, base, view)
        _ask_there(page, ASKED)
        page.wait_for_selector("#chat .msg:has-text('stopped answering partway')")
        app.state.said = {"state": "loading"}
        assert _until(lambda: app.state.waiting.view()["waiting"] == 1)  # it is kept a moment after its words are on the page
        page.wait_for_timeout(1000)
        line = page.locator("#chat .msg-later").count()
        server.writes, server.dies = [FULL], False
        _ready(app, server)
        assert _none_waits(app)
        _look_around(page)
        shown = page.locator("#chat .chat-log").inner_text()
    assert (line, FULL in shown) == (1, True), shown


@pytest.mark.parametrize("view", ["workspace", "classic"])
def test_page_an_answer_about_mail_held_meanwhile_is_shown_when_it_comes(app, server, loaded, page, view):
    _mail(loaded)
    with serving(app) as base:
        _open(page, app, base, view)
        _ask_there(page, ASKED)
        page.wait_for_selector("#chat .msg-later")
        _hold(TestClient(app), loaded, "attack-1")
        page.wait_for_selector("#chat .msg:has-text('held as possible payment fraud')", timeout=30_000)
        assert app.state.waiting.view()["waiting"] == 1
        _ready(app, server)
        assert _none_waits(app)
        _look_around(page)
        shown = page.locator("#chat .chat-log").inner_text()
    assert FULL in shown or "I won't answer questions about what it says" in shown, shown
