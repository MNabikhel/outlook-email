"""An answer the model ran out of room for says so, also when it was written after reading files with tools or on a
model that takes no tools: it was shown as if it were whole."""

from __future__ import annotations

import httpx
import pytest

from controller_inbox import assistant, local_llm
from controller_inbox.local_llm import EmptyReply, ToolReply, ToolsUnsupported

CUT = "(The answer was cut off here: the model ran out of room. Ask about one part at a time for the rest.)"
WORKED_OUT = "How many days until this invoice is due, and how much is it?"
HALF = "The invoice is for $12,850.00 and it is due October 5, 2026 [1]. From today that"


@pytest.fixture
def model(monkeypatch):
    class Model:
        draft = ToolReply(content=HALF, finish="length")
        check = None  # what the check pass does; None when it isn't expected

    def stream(_settings, _messages, **_kwargs):
        assert Model.check is not None, "no check pass was expected"
        yield from Model.check()

    def tools(*_args, **_kwargs):
        if isinstance(Model.draft, Exception):
            raise Model.draft
        return Model.draft

    monkeypatch.setattr(assistant, "llm_active", lambda _s: True)
    monkeypatch.setattr(assistant, "needs_more_context", lambda _s: False)
    monkeypatch.setattr(assistant, "complete_text", lambda *_a, **_k: "SQL: NONE")
    monkeypatch.setattr(assistant, "stream_text", stream)
    monkeypatch.setattr(assistant, "chat_with_tools", tools)
    return Model


def _answer(store, settings, question=WORKED_OUT):
    text = ""
    for event in assistant.answer_stream(store, settings, question, email_id="demo-inv-10482", today="2026-09-22"):
        if event["type"] == "revise":
            text = event["text"]
        elif event["type"] == "delta":
            text += event["text"]
    return text


def test_a_draft_written_after_the_tools_says_it_was_cut_off(loaded, settings, model):
    said = _answer(loaded, settings)
    assert said.startswith(HALF) and said.endswith(CUT) and said.count("cut off") == 1, said


def test_a_whole_draft_does_not(loaded, settings, model):
    model.draft = ToolReply(content="It is for $12,850.00, due October 5, 2026 [1].", finish="stop")
    assert _answer(loaded, settings) == "It is for $12,850.00, due October 5, 2026 [1]."


def test_a_cut_off_draft_the_check_pass_could_not_replace_says_so(loaded, settings, model):
    model.draft = ToolReply(content="The invoice is for $99,999.99 and it is due", finish="length")

    def nothing():
        raise EmptyReply("nothing")
        yield

    def stops():
        raise httpx.ReadError("gone")
        yield

    for check in (nothing, stops):
        model.check = staticmethod(check)
        said = _answer(loaded, settings)
        assert "$99,999.99" in said and said.count(CUT) == 1, said


def test_a_check_pass_that_finishes_the_answer_leaves_nothing_cut_off(loaded, settings, model):
    model.draft = ToolReply(content="The invoice is for $99,999.99 and it is due", finish="length")
    model.check = staticmethod(lambda: iter(["The invoice is for $12,850.00, due October 5, 2026 [1]."]))
    said = _answer(loaded, settings)
    assert "$12,850.00" in said and "cut off" not in said


def test_a_model_without_tools_says_it_too(loaded, settings, model, monkeypatch):
    model.draft = ToolsUnsupported("no tools")

    def whole(_settings, _messages, *, finished=None, **_kwargs):
        if finished is not None:
            finished["reason"] = "length"
            return HALF
        return "SQL: NONE"

    monkeypatch.setattr(assistant, "complete_text", whole)
    assert _answer(loaded, settings).endswith(CUT)


def test_a_whole_reply_says_how_it_ended(settings, monkeypatch):
    """``complete_text`` tells the caller that asks why the model stopped."""
    monkeypatch.setattr(local_llm, "_chat_plan", lambda *_a, **_k: ("m", None, 50))
    monkeypatch.setattr(local_llm, "_chat_request", lambda *_a, **_k: ("http://127.0.0.1:1/v1/chat/completions", {}))
    body = {"choices": [{"message": {"content": "Half of"}, "finish_reason": "length"}]}
    monkeypatch.setattr(local_llm, "_post_chat", lambda *_a, **_k: httpx.Response(200, json=body, request=httpx.Request("POST", "http://127.0.0.1:1")))
    finished: dict = {}
    assert local_llm.complete_text(settings, [{"role": "user", "content": "?"}], finished=finished) == "Half of"
    assert finished["reason"] == "length"
