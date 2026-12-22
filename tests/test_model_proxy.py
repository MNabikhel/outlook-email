"""Mail goes to the model server on this computer, never to a proxy the computer is set to use.

A company laptop often has a proxy in Windows' Internet Options (or macOS's network settings, or HTTP_PROXY). Python
reads it, on Windows without its list of addresses to skip, so a client that follows it sends even 127.0.0.1 there: the
text of each email went to the company's proxy instead of to LM Studio, and nothing was read.
"""

from __future__ import annotations

import ast
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import controller_inbox
from controller_inbox import doctor, local_llm, overnight, semantic

MODEL = "qwen/qwen3-8b"
ASK = [{"role": "user", "content": "How much is due?"}]
READING = json.dumps({"category": "internal_fyi", "folder": "informational", "importance": "low", "summary": "A note.", "actions": [], "why": "x"})


class _Server:
    """A small web server that keeps what it was asked; ``answer(path, body)`` gives the JSON to send, or None for 503."""

    def __init__(self, answer):
        self.asked: list[str] = []
        self.connections = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"  # a connection is kept open for the next request, as LM Studio does

            def setup(self):
                outer.connections += 1
                super().setup()

            def log_message(self, *_args):
                pass

            def _reply(self, body):
                outer.asked.append(self.path)
                found = answer(self.path, body)
                data = b"" if found is None else json.dumps(found).encode()
                self.send_response(503 if found is None else 200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._reply({})

            def do_POST(self):
                self._reply(json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}"))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def _lm_studio(path, body):
    if path == "/v1/models":
        return {"data": [{"id": MODEL}]}
    if path == "/api/v1/models":
        return {"models": [
            {"type": "llm", "key": MODEL, "max_context_length": 32768, "loaded_instances": [{"id": MODEL, "config": {"context_length": 16384}}]},
            {"type": "embedding", "key": "nomic-embed-text", "loaded_instances": [{"id": "nomic-embed-text"}]},
        ]}
    if path == "/v1/embeddings":
        return {"data": [{"index": n, "embedding": [1.0, 0.0]} for n in range(len(body["input"]))]}
    if path == "/v1/chat/completions":
        content = READING if "Allowed categories" in body["messages"][-1]["content"] else "It is $12,850.00."
        return {"choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}]}
    return {"status": "ok"}


@pytest.fixture
def proxied(settings, monkeypatch):
    """LM Studio and a company proxy, both real servers on this computer, and the computer set to use the proxy for
    every address."""
    for name in list(os.environ):
        if name.lower().endswith("_proxy"):
            monkeypatch.delenv(name)
    lm, proxy = _Server(_lm_studio), _Server(lambda *_a: None)
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.setenv(name, f"http://127.0.0.1:{proxy.port}")
    monkeypatch.setattr(local_llm, "_shared", None)
    settings.llm = None
    settings.llm_base_url = f"http://127.0.0.1:{lm.port}/v1"
    yield lm, proxy
    lm.close()
    proxy.close()


def test_the_reading_of_mail_goes_to_lm_studio_not_to_the_proxy(loaded, settings, proxied):
    lm, proxy = proxied
    result = overnight.read_queue(loaded, settings, limit=2)
    assert proxy.asked == [], "no email is sent to the proxy"
    assert len(result["read_ids"]) == 2, "and the model on this computer read them"
    assert "/v1/chat/completions" in lm.asked


def _in_a_chat(call):
    def run(settings):
        with local_llm.hanging_up(local_llm.HangUp()):  # the chat's calls go out on connections of their own
            return call(settings)

    return run


def _complete(settings):
    return local_llm.complete_text(settings, ASK)


def _stream(settings):
    return "".join(local_llm.stream_text(settings, ASK))


CALLS = {
    "complete": _complete,
    "stream": _stream,
    "tools": lambda settings: local_llm.chat_with_tools(settings, ASK, [{"type": "function", "function": {"name": "f"}}]).content,
    "complete in a chat": _in_a_chat(_complete),
    "stream in a chat": _in_a_chat(_stream),
    "embeddings": lambda settings: semantic.embed(settings, ["the text of an email"]),
    "models": lambda settings: local_llm.check_model(settings, use_cache=False).model,
    "load": lambda settings: local_llm.use_chat_model(settings, MODEL) == "",
}


@pytest.mark.parametrize("name", CALLS)
def test_every_call_to_the_model_server_skips_the_proxy(settings, proxied, name):
    lm, proxy = proxied
    assert CALLS[name](settings), "LM Studio answered"
    assert lm.asked and proxy.asked == []


def test_an_idle_connection_isnt_used_again_as_the_server_closes_it(settings, proxied, monkeypatch):
    """LM Studio closes a connection idle for 5 seconds; CloseDesk drops its own first (after ``KEEP_IDLE_SECONDS``)."""
    lm, _proxy = proxied
    assert 0 < local_llm.KEEP_IDLE_SECONDS < 5
    monkeypatch.setattr(local_llm, "KEEP_IDLE_SECONDS", 0.2)
    ask = lambda: local_llm.http_method("get")(settings.llm_base_url + "/models", timeout=5)  # noqa: E731
    ask(), ask()
    assert lm.connections == 1, "one right after the other: the same connection"
    time.sleep(0.4)
    ask()
    assert lm.connections == 2, "after a pause: a new one"


def test_the_self_check_skips_it_too(proxied):
    lm, proxy = proxied
    doctor.health_on("127.0.0.1", lm.port)
    assert lm.asked == ["/health"] and proxy.asked == []


# What asks the internet, and so goes through the computer's proxy: Microsoft 365 mail, the newest version on GitHub and
# the table finder's download. Everything else talks to this computer.
INTERNET = {"graph.py", "updates.py", "table_finder.py"}


def test_no_other_web_client_follows_the_computers_proxy():
    found = []
    for path in sorted(Path(controller_inbox.__file__).parent.glob("*.py")):
        if path.name in INTERNET:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            called = ast.unparse(node.func)
            if called in {"urllib.request.urlopen", "urlopen"}:
                found.append(f"{path.name}:{node.lineno} {called}")
            if called.startswith("httpx.") and called[6:] in {"Client", "AsyncClient", "get", "post", "stream", "request", "put", "delete", "head"}:
                direct = any(word.arg == "trust_env" and ast.unparse(word.value) == "False" for word in node.keywords)
                if not direct:
                    found.append(f"{path.name}:{node.lineno} {called}")
    assert not found, "these would send what they carry to the computer's proxy: add trust_env=False"
