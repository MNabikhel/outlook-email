"""A question asked right after LM Studio's server was started, as the last answer said to: the model answers it, though
CloseDesk found no server a few seconds before."""

from __future__ import annotations

import httpx

from controller_inbox import local_llm
from controller_inbox.assistant import answer_stream, draft_reply
from helpers import PAGE
from test_lm_studio_models import CHAT, LMStudio, _serve


def _down(monkeypatch):
    def refused(request):
        raise httpx.ConnectError("[Errno 111] Connection refused", request=request)

    client = httpx.Client(transport=httpx.MockTransport(refused))
    monkeypatch.setattr(local_llm, "http_method", lambda name: getattr(client, name))


def _mode(events) -> str:
    return next(event for event in events if event["type"] == "sources")["mode"]


def test_the_model_answers_as_soon_as_its_server_is_up(loaded, settings, monkeypatch):
    settings.llm = None
    local_llm._status_cache.clear()
    _down(monkeypatch)
    assert _mode(list(answer_stream(loaded, settings, "how much do we owe Northwind?"))) == "lookup"
    monkeypatch.undo()
    _serve(monkeypatch, LMStudio(loaded=[CHAT]))
    assert _mode(list(answer_stream(loaded, settings, "how much do we owe Northwind?"))) == "model"


def test_a_model_loaded_a_moment_ago_answers_too(loaded, settings, monkeypatch):
    """The server was up with no model in it."""
    settings.llm = None
    local_llm._status_cache.clear()
    server = LMStudio(loaded=[])
    _serve(monkeypatch, server)
    monkeypatch.setattr(local_llm, "_pick_model", lambda *_a, **_k: "")
    assert not local_llm.check_model(settings).active
    monkeypatch.undo()
    server.loaded = [CHAT]
    server.contexts[CHAT] = 16384
    _serve(monkeypatch, server)
    assert _mode(list(answer_stream(loaded, settings, "how much do we owe Northwind?"))) == "model"


def test_a_drafted_reply_asks_again_too(loaded, settings, monkeypatch):
    settings.llm = None
    local_llm._status_cache.clear()
    _down(monkeypatch)
    assert draft_reply(settings, loaded.get_email("demo-question"), store=loaded)["mode"] == "template"
    monkeypatch.undo()
    _serve(monkeypatch, LMStudio(loaded=[CHAT]))
    assert "Start a local model" not in draft_reply(settings, loaded.get_email("demo-question"), store=loaded)["note"]


def test_pages_still_use_the_last_check(client, settings, monkeypatch):
    """Only a question asks again: a page with the server off doesn't look for it each time."""
    settings.llm = None
    local_llm._status_cache.clear()
    asked = []

    def refused(request):
        asked.append(request.url.path)
        raise httpx.ConnectError("[Errno 111] Connection refused", request=request)

    down = httpx.Client(transport=httpx.MockTransport(refused))
    monkeypatch.setattr(local_llm, "http_method", lambda name: getattr(down, name))
    for _ in range(3):
        client.get("/api/state", headers=PAGE)
    assert asked.count("/v1/models") <= 1
