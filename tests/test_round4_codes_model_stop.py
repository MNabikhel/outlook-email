"""A model server that trickles its reply, and advice for a server that isn't LM Studio, played by a stand-in."""

from __future__ import annotations

import time
import threading

import httpx
import pytest

from controller_inbox import local_llm
from controller_inbox.local_llm import LocalReader, failure_note

from test_round4_codes_model_server import PACKET, _listing, _server

ASK = [{"role": "user", "content": "hi"}]
REPLY = b'{"choices": [{"message": {"content": "Done."}, "finish_reason": "stop"}]}'
CALLS = {
    "file summary": lambda s: local_llm.complete_text(s, ASK),
    "chat tool question": lambda s: local_llm.chat_with_tools(s, ASK, []).content,
}


@pytest.fixture(autouse=True)
def short_waits(settings, monkeypatch):
    monkeypatch.setattr(local_llm, "CHAT_TIMEOUT", 0.5)
    settings.llm_timeout = 0.5


def _headers(handler):
    handler.send_response(200)
    handler.send_header("Content-Type", "application/json")
    handler.end_headers()


@pytest.mark.parametrize("call", CALLS)
@pytest.mark.parametrize("stoppable", [False, True])
def test_a_reply_in_one_piece_dripped_byte_by_byte_ends(settings, call, stoppable):
    stop = threading.Event()

    def post(handler):
        _headers(handler)
        ends = time.monotonic() + 15
        while time.monotonic() < ends and not stop.is_set():
            handler.wfile.write(b" ")
            handler.wfile.flush()
            time.sleep(0.1)

    with _server(settings, post=post):
        started = time.monotonic()
        with pytest.raises(httpx.ReadTimeout):
            if stoppable:  # as a run's summaries are asked, on a connection of their own
                with local_llm.stoppable():
                    CALLS[call](settings)
            else:
                CALLS[call](settings)
        stop.set()
    assert time.monotonic() - started < 8


@pytest.mark.parametrize("call", CALLS)
def test_a_slow_reply_in_one_piece_is_not_cut_off(settings, monkeypatch, call):
    # Waits long enough that a busy computer's late beats don't add up to a server that says nothing.
    monkeypatch.setattr(local_llm, "CHAT_TIMEOUT", 1.5)
    settings.llm_timeout = 1.5

    def post(handler):
        _headers(handler)
        for _beat in range(18):  # longer than the wait for a server that says nothing
            handler.wfile.write(b" ")
            handler.wfile.flush()
            time.sleep(0.1)
        handler.wfile.write(REPLY)

    with _server(settings, post=post):
        assert CALLS[call](settings) == "Done."


def _other_server(kind):
    """The model routes of Ollama or llama.cpp's server, enough for CloseDesk to know which it is."""
    models = _listing("stand-in")

    def get(handler):
        if kind == "llama.cpp" and handler.path == "/props":
            return handler.send(200, {"default_generation_settings": {"n_ctx": 4096}})
        if kind == "ollama" and handler.path == "/api/ps":
            return handler.send(200, {"models": [{"name": "stand-in", "model": "stand-in", "context_length": 4096}]})
        models(handler)

    return get


@pytest.mark.parametrize("kind, named", [("ollama", "Ollama"), ("llama.cpp", "llama.cpp")])
def test_advice_for_another_server_points_to_no_setting_that_does_nothing(settings, kind, named):
    def post(handler):
        handler.send(400, {"error": "the request exceeds the available context size"})

    with _server(settings, post=post, get=_other_server(kind)):
        assert local_llm.check_model(settings, use_cache=False).server == kind
        with LocalReader(settings) as reader:
            for _email in range(local_llm.UNREAD_IN_A_ROW):
                reader.read(PACKET)
        said = reader.stats.stopped_reason
        memory = failure_note(RuntimeError("out of memory"), settings)
    assert "longer than" in said and named in said and "in Settings" not in said, said
    assert "out of memory" in memory and named in memory and "in Settings" not in memory and "minimum" not in memory, memory
