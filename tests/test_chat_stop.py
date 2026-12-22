"""Stop hangs up on the model at once, even while it is still reading the prompt.

The chat's lines were read in a worker thread that couldn't be stopped: Stop only took effect once LM Studio sent its
first word, after reading the whole prompt (91 seconds on a slow laptop), and the next question waited behind that
reading, which was then kept as the model's speed. A real local server here, since the hang-up is on the connection.
"""

from __future__ import annotations

import json
import select
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from controller_inbox import answers, local_llm, web
from liveserver import serving


class _ReadsForever(BaseHTTPRequestHandler):
    """A model server that lists one model and never answers a chat request: it is still reading the prompt. It notes
    when CloseDesk hung up on it."""

    asked = threading.Event()
    hung_up: list[float] = []

    def log_message(self, *_args) -> None:
        pass

    def do_GET(self) -> None:
        body = json.dumps({"data": [{"id": "slow-model"}]} if self.path == "/v1/models" else {"error": "not found"}).encode()
        self.send_response(200 if self.path == "/v1/models" else 404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        type(self).asked.set()
        until = time.monotonic() + 15
        while time.monotonic() < until:
            ready, _, _ = select.select([self.connection], [], [], 0.05)
            if ready and not self.connection.recv(1):
                type(self).hung_up.append(time.monotonic())
                return
        self.send_response(500)
        self.end_headers()


def test_stopping_an_answer_hangs_up_on_the_model_while_it_reads(settings):
    _ReadsForever.asked.clear()
    _ReadsForever.hung_up.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ReadsForever)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    settings.llm = True
    settings.llm_base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    saved: list[tuple] = []
    cleaned_up = threading.Event()

    def events():
        try:
            for piece in local_llm.stream_text(settings, [{"role": "user", "content": "When is it due?"}], max_tokens=50):
                yield {"type": "delta", "text": piece}
        finally:
            cleaned_up.set()

    writing = answers.Answers(lambda *said: saved.append(said))
    try:
        writing.write(writing.begin("c1"), {"type": "chat", "id": "c1"}, events)
        assert _ReadsForever.asked.wait(10)
        stopped = time.monotonic()
        assert writing.stop("c1")
        # Saved at once, whatever the model still does: the next question can be asked straight away.
        assert [said[:2] for said in saved] == [("c1", "(Stopped before the answer finished.)")] and not writing.writing("c1")
        assert cleaned_up.wait(3), "the answer's clean-up didn't run"
        deadline = time.monotonic() + 3
        while not _ReadsForever.hung_up and time.monotonic() < deadline:
            time.sleep(0.02)
    finally:
        server.shutdown()
    assert _ReadsForever.hung_up, "CloseDesk kept the connection open while the model read"
    assert _ReadsForever.hung_up[0] - stopped < 3
    assert len(saved) == 1


class _WritesSlowly(_ReadsForever):
    """The same server, but it writes an answer, a word at a time, until CloseDesk hangs up."""

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        try:
            for n in range(400):
                piece = {"choices": [{"index": 0, "delta": {"content": f"word{n} "}}]}
                self.wfile.write(f"data: {json.dumps(piece)}\n\n".encode())
                self.wfile.flush()
                type(self).asked.set()
                time.sleep(0.03)
        except OSError:
            type(self).hung_up.append(time.monotonic())


@pytest.mark.parametrize("model", [_ReadsForever, _WritesSlowly])
def test_a_stopped_answer_is_saved_without_blaming_the_model(settings, loaded, model):
    """Stop hangs up on the model, and the broken call was kept as the model's failure: "The local model didn't answer
    (Server disconnected without sending a response.)", or "stopped answering partway", and "the page closed" when it
    was open all along."""
    model.asked = threading.Event()
    server = ThreadingHTTPServer(("127.0.0.1", 0), model)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    settings.llm = True
    settings.llm_base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    page = {"X-CloseDesk": "1"}
    try:
        with serving(web.create_app(settings, loaded)) as base, httpx.Client(trust_env=False, timeout=20) as client:
            with client.stream("POST", f"{base}/chat", headers=page, json={"message": "What needs a reply?", "ask": "q1"}) as response:
                lines = response.iter_lines()  # kept: letting go of it would close the connection
                said = ""
                for line in lines:
                    event = json.loads(line)
                    if event["type"] == "chat":
                        chat_id = event["id"]
                        # Another page that opens the conversation now is told an answer is on its way.
                        shown = client.get(f"{base}/chats/{chat_id}").json()
                        assert shown["answering"] and [turn["role"] for turn in shown["turns"]] == ["user"]
                    said += event["text"] if event["type"] == "delta" else ""
                    if "word1" in said if model is _WritesSlowly else event["type"] == "progress":
                        break
                assert model.asked.wait(10)
                assert client.post(f"{base}/chat/stop", headers=page, json={"ask": "q1"}).json() == {"stopped": True}
            deadline = time.monotonic() + 10
            while (shown := client.get(f"{base}/chats/{chat_id}").json())["answering"] and time.monotonic() < deadline:
                time.sleep(0.05)
    finally:
        server.shutdown()
    asked, answer = shown["turns"]
    assert asked["text"] == "What needs a reply?" and answer["failed"] and not answer.get("note"), answer
    if model is _WritesSlowly:
        assert answer["text"].startswith("word0") and answer["text"].endswith("\n\n(Stopped before the answer finished.)")
        assert "stopped answering" not in answer["text"] and answer["text"].count("(") == 1
    else:
        assert answer["text"] == "(Stopped before the answer finished.)"
