"""A streamed reply whose connection just closes, with no "[DONE]" and no finish_reason, is half a reply: the chat
says it was cut off, and a reading of mail or of a page isn't kept. It was shown, and stored, as whole."""

from __future__ import annotations

import json

import httpx
import pytest

from controller_inbox import assistant, local_llm, vision
from test_local_llm import _stream_server

HALF = "The invoice is for $12,850.00 and it is due"


def _events(*deltas, finish=None, done=False) -> str:
    chunks = [{"choices": [{"delta": delta}]} for delta in deltas]
    if finish:
        chunks.append({"choices": [{"delta": {}, "finish_reason": finish}]})
    return "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + ("data: [DONE]\n\n" if done else "")


def _sse(body: str) -> httpx.Response:
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)


def _serve(monkeypatch, body: str) -> None:
    _stream_server(monkeypatch, lambda _request: _sse(body))
    monkeypatch.setattr(local_llm, "_chat_plan", lambda *_a, **_k: ("m", None, 50))


def _stream(settings, **kwargs):
    return list(local_llm.stream_text(settings, [{"role": "user", "content": "?"}], **kwargs))


def test_a_reply_whose_connection_closed_is_not_whole(settings, monkeypatch):
    _serve(monkeypatch, _events({"content": HALF}))
    got = []
    with pytest.raises(local_llm.CutShort):
        for piece in local_llm.stream_text(settings, [{"role": "user", "content": "?"}]):
            got.append(piece)
    assert "".join(got) == HALF  # what came is still passed on


@pytest.mark.parametrize("ending", [{"finish": "stop"}, {"done": True}, {"finish": "length"}, {"finish": "length", "done": True}])
def test_either_mark_of_the_end_is_enough(settings, monkeypatch, ending):
    _serve(monkeypatch, _events({"content": HALF}, **ending))
    assert "".join(_stream(settings)) == HALF


def test_a_thinking_model_cut_off_while_it_thought_gives_no_answer(settings, monkeypatch):
    _serve(monkeypatch, _events({"content": "So the total must be"}))
    monkeypatch.setattr(local_llm, "_opens_think", {"m"})
    got = []
    with pytest.raises(local_llm.CutShort):
        for piece in local_llm.stream_text(settings, [{"role": "user", "content": "?"}], thoughts=True):
            got.append(piece)
    assert not [piece for piece in got if isinstance(piece, str)]


def test_a_reply_hung_up_on_by_stop_is_not_called_cut(settings, monkeypatch):
    _serve(monkeypatch, _events({"content": HALF}))
    monkeypatch.setattr(local_llm, "hung_up", lambda: True)
    assert "".join(_stream(settings)) == HALF


def test_the_chat_says_the_answer_was_cut_off(loaded, settings, monkeypatch):
    _serve(monkeypatch, _events({"content": HALF}))
    monkeypatch.setattr(assistant, "llm_active", lambda _s: True)
    monkeypatch.setattr(assistant, "needs_more_context", lambda _s: False)
    monkeypatch.setattr(assistant, "_should_read_files", lambda *_a: False)
    text = ""
    for event in assistant.answer_stream(loaded, settings, "What is this about?", email_id="demo-inv-10482", today="2026-09-22"):
        if event["type"] == "revise":
            text = event["text"]
        elif event["type"] == "delta":
            text += event["text"]
    assert text.startswith(HALF) and "cut off" in text and "stopped answering partway" in text, text


def test_a_reading_of_an_email_cut_off_is_not_kept(settings, monkeypatch):
    # A whole-looking draft inside reasoning that was cut: not the reading.
    body = _events({"reasoning_content": 'Perhaps {"category": "invoice", "summary": "x"} but'})
    client = httpx.Client(transport=httpx.MockTransport(lambda _request: _sse(body)))
    with local_llm.LocalReader(settings, model="m") as reader:
        reader.client = client
        assert reader.read({"subject": "Invoice", "body": "See attached"}) is None
        assert reader.stats.failed == 1 and "closed" in reader.stats.last_error


def test_a_page_whose_reading_was_cut_off_says_why():
    said = vision.why_failed(local_llm.CutShort("the connection to the model closed before the reply was finished"))
    assert "connection to the model closed" in said
