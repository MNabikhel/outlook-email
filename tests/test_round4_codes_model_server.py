"""The model's server misbehaving, played by a stand-in on this computer: what the page says, and that runs end."""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from controller_inbox import agent, file_summaries, local_llm
from controller_inbox.local_llm import LocalReader, check_model, failure_note

PACKET = {"subject": "Invoice 12", "body": "Please pay."}


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):
        self._play(self.server.get)

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self._play(self.server.post)

    def _play(self, answer):
        try:
            answer(self)
        except OSError:
            pass  # CloseDesk hung up

    def send(self, code, body, kind="application/json"):
        data = (body if isinstance(body, str) else json.dumps(body)).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def _listing(*ids):
    def get(handler):
        if handler.path == "/v1/models":
            return handler.send(200, {"data": [{"id": item} for item in ids]})
        handler.send(404, {"error": "not found"})

    return get


@contextmanager
def _server(settings, post=None, get=None):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.daemon_threads = True
    server.post, server.get = post, get or _listing("stand-in")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    settings.llm_base_url, settings.llm = f"http://127.0.0.1:{server.server_address[1]}/v1", None
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


JARGON = ("Errno", "Expecting value", "Client error", "Server error", "http.cat", "developer.mozilla", "char 0", "{")


@pytest.mark.parametrize("answer", [
    lambda h: h.send(404, "<html>Not found</html>", "text/html"),
    lambda h: h.send(200, "<html>Router sign-in</html>", "text/html"),
    lambda h: h.send(200, {"status": "ok"}),
    lambda h: h.send(500, "oops", "text/plain"),
    lambda h: h.send(401, {"error": "Unauthorized"}),
])
def test_another_web_server_on_the_port_is_said_in_plain_words(settings, answer):
    with _server(settings, get=answer):
        status = check_model(settings, use_cache=False)
    assert not status.active and "No local model answering" in status.describe()
    assert not any(word in status.describe() + status.error for word in JARGON), status.describe()


def test_a_server_that_is_off_is_said_in_plain_words(settings):
    settings.llm_base_url, settings.llm = "http://127.0.0.1:9/v1", None
    status = check_model(settings, use_cache=False)
    assert status.error == "nothing answered there" and "Errno" not in status.describe()


def test_a_server_with_only_a_search_model_has_no_model_to_read_with(settings):
    with _server(settings, get=_listing("text-embedding-nomic-embed-text")):
        status = check_model(settings, use_cache=False)
    assert not status.active and "no model is loaded" in status.describe()


def test_a_prompt_too_long_is_not_shown_as_the_servers_json(settings):
    exc = local_llm.ContextOverflow('{"error": "greater than the context length"}')
    said = failure_note(exc)
    assert "{" not in said and "too long" in said


def _error_in_a_200(message):
    return lambda h: h.send(200, {"error": {"message": message}})


def test_an_error_inside_a_200_is_not_an_empty_answer(settings):
    with _server(settings, post=_error_in_a_200("Failed to allocate memory")):
        with pytest.raises(httpx.HTTPError) as chat:
            local_llm.complete_text(settings, [{"role": "user", "content": "hi"}])
        with LocalReader(settings) as reader:
            for _ in range(3):
                assert reader.read(PACKET) is None
    assert "ran out of memory" in failure_note(chat.value)
    assert "ran out of memory" in reader.stats.stopped_reason


@pytest.fixture
def two_files(store, mail):
    email = mail["Q4 budget draft"]
    for att in email.attachments:
        att.extracted_text = f"{att.filename} body. " + "The team reviewed onboarding and payment runs. " * 60
    store.upsert_email(email)
    return email


def _waiting(store):
    return store.files_to_summarize(min_chars=agent.SUMMARY_MIN_CHARS, limit=10, model="stand-in")


@pytest.mark.parametrize("post", [
    _error_in_a_200("Model unloaded."),
    lambda h: h.send(404, {"error": "Invalid model identifier"}),
    lambda h: h.send(503, {"error": "Service unavailable"}),
])
def test_a_model_that_is_gone_never_marks_a_file_as_summarized(store, settings, two_files, post):
    with _server(settings, post=post):
        for _run in range(file_summaries.FAILED_MOST + 2):
            notes: list[str] = []
            assert file_summaries.summarize_files(store, settings, limit=10, model="stand-in", notes=notes) == 0
            assert notes and len(_waiting(store)) == 2, "both are still to be summarized"


@pytest.mark.parametrize("beat", [": ping\n\n", "\n"])
def test_a_server_that_only_sends_keep_alives_does_not_hold_the_reading_for_ever(settings, monkeypatch, beat):
    monkeypatch.setattr(local_llm, "CHAT_TIMEOUT", 0.5)
    settings.llm_timeout = 0.5
    stop = threading.Event()

    def post(handler):
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.end_headers()
        ends = time.monotonic() + 8
        while time.monotonic() < ends and not stop.is_set():
            handler.wfile.write(beat.encode())
            handler.wfile.flush()
            time.sleep(0.1)

    with _server(settings, post=post):
        started = time.monotonic()
        with LocalReader(settings) as reader:
            assert reader.read(PACKET) is None
        stop.set()
    assert time.monotonic() - started < 6 and reader.stats.too_slow and reader.stopped
