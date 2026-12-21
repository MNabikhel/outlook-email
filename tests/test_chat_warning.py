"""The red warning about an email held as possible payment fraud stands above an answer that has to do with that email, not
above every answer it was looked through for: shown that often, people learn to pass over it."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox import assistant, chats, services
from controller_inbox.assistant import FRAUD_WARNING, answer_stream
from helpers import PAGE, ndjson_events
from test_lm_studio_models import CHAT, LMStudio, _serve

HELD = "demo-bec-wire"


def _asked(client, question, **body):
    return ndjson_events(client.post("/chat", headers=PAGE, json={"message": question, **body}))


def _warned(events) -> bool:
    return any(event.get("warning") == FRAUD_WARNING or event == {"type": "warning", "text": FRAUD_WARNING} for event in events)


def _held_number(events) -> int:
    cards = next(event for event in events if event["type"] == "sources")["sources"]
    return next((n for n, card in enumerate(cards, start=1) if card["id"] == HELD), 0)


@pytest.mark.parametrize("question", ["any approvals?", "show me invoices", "what needs a reply?"])
def test_an_answer_that_doesnt_name_the_held_email_has_no_warning(client, question):
    events = _asked(client, question)
    assert _held_number(events), "it was looked at"
    assert not _warned(events)


@pytest.mark.parametrize("question", ["any payment changes?", "update the vendor record", "what's urgent today?", "what is due this month?"])
def test_an_answer_that_names_it_has_the_warning(client, question):
    events = _asked(client, question)
    assert f"[{_held_number(events)}]" in "".join(event["text"] for event in events if event["type"] == "delta")
    assert _warned(events)
    saved = client.get(f"/chats/{events[0]['id']}").json()["turns"][-1]
    assert saved["warning"] == FRAUD_WARNING


def _stream(loaded, settings):
    focus = services.digest_now(loaded, settings, date(2026, 9, 22))["focus"]
    return list(answer_stream(loaded, settings, "any approvals?", focus=focus, today="2026-09-22"))


def _model(monkeypatch, settings, words):
    settings.llm = None
    server = LMStudio(loaded=[CHAT])
    _serve(monkeypatch, server)

    def says(ws, *_args, **_kw):
        state = _args[1]
        for word in words:
            state["wrote"] = True
            state["text"] += word
            yield {"type": "delta", "text": word}

    monkeypatch.setattr(assistant, "_model_answer", says)


def test_a_model_that_names_it_partway_brings_the_warning(loaded, settings, monkeypatch):
    events = _stream(loaded, settings)
    number = _held_number(events)
    assert number and not _warned(events)
    _model(monkeypatch, settings, ["Two approvals wait. One asks for new bank details [", str(number), "]. Don't pay it."])
    events = _stream(loaded, settings)
    kinds = [event["type"] for event in events if event["type"] in ("sources", "warning", "delta")]
    assert kinds == ["sources", "delta", "delta", "warning", "delta"] and _warned(events)
    assert not any("held" in event for event in events), "for CloseDesk alone"


def test_a_model_that_doesnt_name_it_brings_none(loaded, settings, monkeypatch):
    _model(monkeypatch, settings, ["Two approvals wait [1]."])
    events = _stream(loaded, settings)
    assert _held_number(events) and not _warned(events)


def test_the_numbers_an_answer_cites():
    assert chats.cited("Pay it [1]. See also [2, 11] and [see 4].") == {1, 2, 11}
