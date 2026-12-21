""""When is it due?", "who sent it?", "what do they want?" after an answer: about the emails of that answer, in its
order, and never about a held email it wasn't about. The sample's today is Tuesday September 22, 2026."""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from controller_inbox import assistant, chats, web
from controller_inbox.fraud import record_fraud_verdict
from helpers import PAGE, ndjson_events

NORTHWIND, COPY, HELD, IRS = "demo-inv-10482", "demo-inv-10482-dup", "demo-bec-wire", "demo-tax"


@pytest.fixture
def talk(loaded, settings):
    """Asks questions one after the other in one conversation, and gives each answer's events."""
    client = TestClient(web.create_app(settings, loaded))
    chat = {"id": ""}

    def ask(question, email_id=""):
        response = client.post("/chat", headers=PAGE, json={"message": question, "chat_id": chat["id"], "email_id": email_id})
        events = ndjson_events(response)
        chat["id"] = events[0]["id"]
        return events

    ask.chat = chat
    ask.client = client
    return ask


def _said(events):
    return "".join(e.get("text", "") for e in events if e["type"] == "delta")


def _ids(events):
    return [card["id"] for card in next(e for e in events if e["type"] == "sources")["sources"]]


def _warned(events):
    return any(e.get("warning") or e["type"] == "warning" for e in events)


@pytest.fixture
def model(monkeypatch):
    """A model that answers with ``model.says``, and keeps what it was sent."""

    class Says:
        says = "It is due October 5, 2026 [1]."
        prompts: list[list[dict]] = []

    Says.prompts = []

    def stream(_settings, messages, **_kwargs):
        Says.prompts.append(messages)
        yield Says.says

    monkeypatch.setattr(assistant, "llm_active", lambda _s: True)
    monkeypatch.setattr(assistant, "stream_text", stream)
    monkeypatch.setattr(assistant, "needs_more_context", lambda _s: False)
    monkeypatch.setattr(assistant, "complete_text", lambda *_a, **_k: "SQL: NONE")
    monkeypatch.setattr(assistant, "chat_with_tools", lambda *_a, **_k: (_ for _ in ()).throw(assistant.ToolsUnsupported("no tools")))
    return Says


@pytest.mark.parametrize("follow_up, answer", [
    ("when is it due?", "Mon Oct 5"),
    ("who sent it?", "Northwind Billing"),
    ("how much is it?", "$12,850.00"),
    ("and when did it come?", "Sep 2"),
    ("what is the invoice number?", "INV-10482"),
    ("when is the invoice due?", "Mon Oct 5"),
    ("when?", "Mon Oct 5"),
])
def test_a_follow_up_is_about_the_last_answers_emails(talk, follow_up, answer):
    first = talk("invoice from Northwind Supplies")
    events = talk(follow_up)
    said = _said(events)
    assert _ids(events)[0] == NORTHWIND and HELD not in _ids(events), (follow_up, _ids(first), _ids(events))
    assert answer in said, said
    assert "focus list" not in said and "couldn't find" not in said and not _warned(events), said


def test_they_after_emails_from_someone(talk):
    talk("emails from the IRS")
    events = talk("what do they want?")
    assert _ids(events) == [IRS], _said(events)
    assert "CP2000" in _said(events) and "Hi!" not in _said(events)
    assert _ids(talk("when is it due?")) == [IRS], "and on, one question after another"


def test_with_a_model_the_first_citation_is_that_invoice(talk, model):
    model.says = "You owe Northwind $12,850.00, invoice INV-10482 [1]."
    talk("how much do we owe Northwind?")
    model.says = "It is due October 5, 2026 [1]."
    events = talk("when is it due?")
    assert _ids(events) == [NORTHWIND] and not _warned(events)
    prompt = "\n".join(message["content"] for message in model.prompts[-1])
    assert "Updated wiring instructions" not in prompt, "the held email has nothing to do with it"
    assert "invoice INV-10482 [1]." not in prompt, "a number of the earlier answer means nothing in this one"
    assert '[1] ' in prompt and "INV-10482" in prompt


def test_the_order_is_the_one_the_last_answer_numbered_them_in(talk, model):
    model.says = "The invoice came twice: first [1], then again [2]."
    talk("how much do we owe Northwind?")
    assert _ids(talk("who sent them?")) == [NORTHWIND, COPY]
    model.says = "The copy is [2]."
    assert _ids(talk("which of them is the copy?")) == [NORTHWIND, COPY]
    assert _ids(talk("when did it come?")) == [COPY], "only what the last answer cited"


def test_the_second_one_is_the_second(talk):
    listed = talk("what is due next month?")
    second = _ids(listed)[1]
    assert _ids(talk("who sent the second one?")) == [second]


def test_a_new_question_is_not_a_follow_up(talk):
    talk("invoice from Northwind Supplies")
    assert IRS in _ids(talk("what does the IRS want? is it urgent?"))
    assert "Q4 headcount" in _said(talk("did Maya say when they need it?"))
    assert "demo-pbc" in _ids(talk("what's due by Friday?"))
    assert "focus list" in _said(talk("what's urgent today?"))
    assert "Hi!" in _said(talk("hello"))
    assert "CP2000" in _said(talk("anything from irs correspondence about it?"))


def test_a_greeting_between_does_not_lose_the_thread(talk):
    talk("emails from the IRS")
    talk("thanks!")
    assert _ids(talk("when is it due?")) == [IRS]


def test_a_follow_up_with_an_email_open_is_about_the_open_email(talk):
    talk("emails from the IRS")
    assert _ids(talk("when is it due?", email_id=NORTHWIND))[0] == NORTHWIND


def test_the_first_question_of_a_conversation_has_nothing_to_follow(talk):
    assert "Hi!" in _said(talk("who sent it?")) or "couldn't find" in _said(talk("who sent it?"))


def test_a_held_email_is_left_out_beside_others_and_only_said_to_be_held_alone(talk, loaded, settings, model):
    model.says = "Invoice INV-10482 is $12,850.00 [1]."
    talk("how much do we owe Northwind?")
    record_fraud_verdict(loaded, settings, NORTHWIND, verdict="fraud")
    before = len(model.prompts)
    events = talk("when is it due?")
    assert "held as possible payment fraud" in _said(events) and "October 5" not in _said(events), _said(events)
    assert len(model.prompts) == before, "nothing of a held email is sent to the model"


def test_what_the_last_answer_was_about():
    def turn(text, *ids, **data):
        return {"role": "assistant", "text": text, "sources": [{"n": n, "id": one, **data} for n, one in enumerate(ids, start=1)]}

    asked = {"role": "user", "text": "anything from Northwind?"}
    assert chats.last_cited([]) == []
    assert chats.last_cited([asked, turn("See [2] and [1], and [2] again.", "a", "b", "c")]) == ["a", "b"]
    assert chats.last_cited([asked, turn("It cites none.", "a", "b", "c", "d", "e")]) == ["a", "b", "c"]
    assert chats.last_cited([asked, turn("A [1].", "a"), asked, {"role": "assistant", "text": "Hi!", "sources": []}]) == ["a"]
    assert chats.last_cited([asked, turn("Your calendar [1].", "calendar", calendar=True)]) == []
    assert chats.last_cited([asked, turn("Held [1], cited [2].", "a", "b", fraud=True)]) == ["a", "b"]
