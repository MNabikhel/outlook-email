"""An answer is written to its end when the page that asked goes away (a citation opened, the page loaded again); only
Stop ends one. None runs for ever unread, and none pile up."""

from __future__ import annotations

import json
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from controller_inbox import answers, local_llm, web
from controller_inbox.store import Store
from helpers import PAGE, ndjson_events
from liveserver import serving

STOPPED = "(Stopped before the answer finished.)"


@pytest.fixture
def scripted(monkeypatch):
    """Each question gets the next list of events; an Event in it is waited for, until the answer is stopped."""

    def script(*queue):
        queue = list(queue)

        def fake(_store, _settings, _question, **_kw):
            for event in queue.pop(0):
                if not isinstance(event, threading.Event):
                    yield event
                    continue
                while not event.wait(0.02):
                    if local_llm.hung_up():
                        return
            yield {"type": "done"}

        monkeypatch.setattr(web, "answer_stream", fake)

    return script


def _says(text):
    return {"type": "delta", "text": text}


def _until(condition, seconds=8):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.02)
    return condition()


def _leave_after(client, base, said, **body):
    """Asks, reads until ``said`` came, and goes away; the conversation's id."""
    with client.stream("POST", f"{base}/chat", headers=PAGE, json={"message": "What is due?", **body}) as response:
        chat_id = ""
        for line in response.iter_lines():
            event = json.loads(line)
            chat_id = event.get("id") or chat_id
            if event.get("text") == said:
                return chat_id
    raise AssertionError("it never said that")


@pytest.fixture
def base(settings, store):
    app = web.create_app(settings, store)
    with serving(app) as base:
        yield base


@pytest.fixture
def client():
    with httpx.Client(trust_env=False, timeout=20) as client:
        yield client


def test_an_answer_is_finished_after_its_page_has_gone(base, client, scripted):
    more = threading.Event()
    scripted([_says("The first words"), more, _says(" to the end.")])
    chat_id = _leave_after(client, base, "The first words")
    time.sleep(0.3)  # the server has seen the page go
    shown = client.get(f"{base}/chats/{chat_id}").json()
    assert shown["answering"] and [turn["role"] for turn in shown["turns"]] == ["user"]
    more.set()
    assert _until(lambda: not client.get(f"{base}/chats/{chat_id}").json()["answering"])
    asked, answer = client.get(f"{base}/chats/{chat_id}").json()["turns"]
    assert answer["text"] == "The first words to the end." and not answer.get("failed")


def test_stop_ends_an_answer_whose_page_has_gone(base, client, scripted):
    scripted([_says("The first words"), threading.Event()], [_says("Three.")])
    chat_id = _leave_after(client, base, "The first words")
    assert client.post(f"{base}/chat/stop", headers=PAGE, json={"chat_id": chat_id}).json() == {"stopped": True}
    shown = client.get(f"{base}/chats/{chat_id}").json()
    assert not shown["answering"] and shown["turns"][1]["text"] == f"The first words\n\n{STOPPED}" and shown["turns"][1]["failed"]
    assert client.post(f"{base}/chat/stop", headers=PAGE, json={"chat_id": chat_id}).json() == {"stopped": False}
    again = client.post(f"{base}/chat", headers=PAGE, json={"message": "And now?", "chat_id": chat_id})
    assert "Three." in again.text


def test_only_the_page_can_stop_an_answer(base, client):
    assert client.post(f"{base}/chat/stop", json={"chat_id": "x"}).status_code in {400, 403}


def test_one_answer_at_a_time_in_a_conversation_and_a_few_in_all(base, client, scripted):
    held = [threading.Event() for _ in range(3)]
    scripted(*[[_says("On it"), wait] for wait in held], [_says("Now.")])
    first = _leave_after(client, base, "On it")
    refused = client.post(f"{base}/chat", headers=PAGE, json={"message": "And next week?", "chat_id": first})
    assert refused.status_code == 409 and "still being written" in refused.json()["detail"]
    assert len(client.get(f"{base}/chats/{first}").json()["turns"]) == 1, "a question not taken isn't in the conversation"
    _leave_after(client, base, "On it")
    _leave_after(client, base, "On it")
    refused = client.post(f"{base}/chat", headers=PAGE, json={"message": "One more"})
    assert refused.status_code == 409 and "3 answers are still being written" in refused.json()["detail"]
    held[0].set()
    assert _until(lambda: not client.get(f"{base}/chats/{first}").json()["answering"])
    assert "Now." in client.post(f"{base}/chat", headers=PAGE, json={"message": "One more"}).text


def test_a_deleted_conversation_stops_its_answer_and_keeps_nothing(base, client, store: Store, scripted):
    scripted([_says("The first words"), threading.Event()])
    chat_id = _leave_after(client, base, "The first words")
    assert client.post(f"{base}/chats/{chat_id}/delete", headers=PAGE).json() == {"ok": True}
    time.sleep(0.2)
    assert store.chat_turns(chat_id) == [] and client.get(f"{base}/chats/{chat_id}").status_code == 404


def test_an_answer_no_page_reads_does_not_go_on_for_ever(base, client, scripted, monkeypatch):
    monkeypatch.setattr(answers, "ALONE_SECONDS", 0.3)
    scripted([_says("The first words"), threading.Event()])
    chat_id = _leave_after(client, base, "The first words")
    assert _until(lambda: not client.get(f"{base}/chats/{chat_id}").json()["answering"])
    assert client.get(f"{base}/chats/{chat_id}").json()["turns"][1]["text"].endswith(STOPPED)


def test_an_answer_still_written_as_closedesk_closes_is_saved_as_far_as_it_got(settings, store, client, scripted):
    scripted([_says("The first words"), threading.Event()])
    app = web.create_app(settings, store)
    with serving(app) as base:
        chat_id = _leave_after(client, base, "The first words")
        app.state.answers.stop_all()
    assert store.chat_turns(chat_id)[1]["text"] == f"The first words\n\n{STOPPED}"


def test_a_question_stopped_before_it_arrived_is_not_answered(settings, store, scripted):
    """Stop clicked at once: it can reach CloseDesk before the question does."""
    scripted([_says("The answer.")])
    client = TestClient(web.create_app(settings, store))
    assert client.post("/chat/stop", headers=PAGE, json={"ask": "q7"}).json() == {"stopped": False}
    events = ndjson_events(client.post("/chat", headers=PAGE, json={"message": "What is due?", "ask": "q7"}))
    assert events[-1]["type"] == "done" and "The answer." not in str(events)
    [chat] = store.list_chats()
    assert [turn["text"] for turn in store.chat_turns(chat["id"])] == ["What is due?", STOPPED]


def test_a_question_stopped_as_it_is_taken_is_saved_before_its_answer(settings, store, scripted, monkeypatch):
    """Stop can come between the question's arrival and its saving: "Stopped" was saved above the question."""
    scripted([_says("Two.")])  # the first is stopped before it is written
    app = web.create_app(settings, store)
    client = TestClient(app)
    create = store.create_chat

    def stopped_meanwhile(chat_id):
        create(chat_id)
        app.state.answers.stop(ask="q7")

    monkeypatch.setattr(store, "create_chat", stopped_meanwhile)
    ask = {"message": "What is due?", "chat_id": "0123456789ab"}
    client.post("/chat", headers=PAGE, json={**ask, "ask": "q7"})
    assert _until(lambda: not app.state.answers.writing(ask["chat_id"]))
    client.post("/chat", headers=PAGE, json={**ask, "message": "And next week?", "ask": "q8"})
    assert [turn["text"] for turn in store.chat_turns(ask["chat_id"])] == ["What is due?", STOPPED, "And next week?", "Two."]


def test_a_question_that_could_not_be_taken_leaves_the_conversation_free(settings, store, scripted, monkeypatch):
    scripted([_says("Two.")])
    client = TestClient(web.create_app(settings, store), raise_server_exceptions=False)
    ask = {"message": "What is due?", "chat_id": "0123456789ab"}
    monkeypatch.setattr(web.chats, "past_context", lambda *_a, **_k: 1 / 0)
    assert client.post("/chat", headers=PAGE, json=ask).status_code == 500
    monkeypatch.undo()
    scripted([_says("Two.")])
    assert "Two." in client.post("/chat", headers=PAGE, json=ask).text
