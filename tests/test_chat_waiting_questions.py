"""A question asked while the local model starts, loads or is away is answered at once with what can be looked up. One
that needs the model waits in its conversation, and its full answer takes that place once the model is ready."""

from __future__ import annotations

import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from controller_inbox import local_llm, waiting_questions, web
from controller_inbox.fraud import attachments_locked
from helpers import PAGE, ndjson_events


class Model:
    """The model as the test sets it: its state, whether it answers, and what it is given and writes."""

    def __init__(self) -> None:
        self.state, self.active, self.loaded = "loading", False, True
        self.given: list[str] = []
        self.hold: threading.Event | None = None
        self.fails = 0

    def status(self, settings, **_kw):
        if settings.llm_mode == "off":
            return local_llm.ModelStatus(mode="off", reachable=False)
        status = local_llm.ModelStatus(mode="auto", reachable=self.active, model="small-model" if self.active else "")
        if not self.loaded:
            status.lm_studio = True
        return status


@pytest.fixture
def model(monkeypatch):
    model = Model()
    from controller_inbox import assistant, web_api

    for module in (local_llm, web, web_api, assistant):
        monkeypatch.setattr(module, "check_model", model.status)
    monkeypatch.setattr(waiting_questions, "LOOK_SECONDS", 0.02)
    monkeypatch.setattr(waiting_questions, "AGAIN_SECONDS", 0.05)

    def written(ws, question, state, *, history, focus, today):
        model.given.append("\n".join([question, *(f"{one.subject} {one.body_text}" for one in ws.emails.values()), ws.past or "", *(turn["text"] for turn in history or [])])
                           if hasattr(ws, "emails") and isinstance(ws.emails, dict) else "\n".join([question, repr(ws.__dict__), repr(history)]))
        while model.hold is not None and not model.hold.wait(0.02):
            if local_llm.hung_up():
                return
        if model.fails:
            model.fails -= 1
            raise RuntimeError("gone")
        state["wrote"], state["text"] = True, f"The full answer to: {question}"
        yield {"type": "delta", "text": state["text"]}

    monkeypatch.setattr(assistant, "_model_answer", written)
    monkeypatch.setattr(assistant, "_checked", lambda *_a, **_kw: iter([]))
    monkeypatch.setattr(assistant, "needs_more_context", lambda *_a, **_kw: False)
    monkeypatch.setattr(assistant, "chat_load_size", lambda *_a, **_kw: 0)
    return model


@pytest.fixture
def auto(settings):
    settings.llm = None
    return settings


@pytest.fixture
def app(auto, loaded, model):
    app = web.create_app(auto, loaded)
    app.state.model_ready.view = lambda: {"state": model.state, "said": "", "action": None, "percent": None}
    yield app
    app.state.waiting.close()


@pytest.fixture
def client(app):
    return TestClient(app)


def _until(condition, seconds=8):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.02)
    return condition()


def _ask(client, question, chat_id="", email_id=None):
    events = ndjson_events(client.post("/chat", headers=PAGE, json={"message": question, "chat_id": chat_id, "email_id": email_id}))
    return events[0]["id"], events


def _text(events):
    return "".join(event["text"] for event in events if event["type"] == "delta")


def _turns(client, chat_id):
    return client.get(f"/chats/{chat_id}").json()["turns"]


def _waits(events):
    return next((event["id"] for event in events if event["type"] == "waiting"), "")


def _open_email(store):
    return next(email for email in store.list_emails(limit=100) if not attachments_locked(email) and email.body_text)


def test_what_can_be_looked_up_is_answered_at_once_and_does_not_wait(client, model):
    model.active = True  # LM Studio answers, the model isn't loaded yet
    model.loaded = False
    chat_id, events = _ask(client, "Which bills are due this week?")
    assert _text(events) and not _waits(events) and not model.given
    assert "waiting" not in _turns(client, chat_id)[1]


def test_a_question_for_the_model_waits_and_is_answered_in_its_place(client, model, loaded):
    email = _open_email(loaded)
    chat_id, events = _ask(client, "Summarize this email", email_id=email.id)
    token = _waits(events)
    assert token and _text(events), "what was looked up is there at once"
    assert events[-1]["type"] == "done"
    assert _turns(client, chat_id)[1]["waiting"] == {"id": token, "state": "waiting", "email_id": email.id}
    assert client.get("/api/state", headers=PAGE).json()["chat"] == {"waiting": 1, "answered": []}
    # Something else is asked meanwhile, in the same conversation.
    _ask(client, "Which bills are due this week?", chat_id)
    model.state, model.active = "ready", True
    assert _until(lambda: _turns(client, chat_id)[1].get("late"))
    turns = _turns(client, chat_id)
    assert turns[1]["text"] == "The full answer to: Summarize this email" and "waiting" not in turns[1]
    assert [turn["role"] for turn in turns] == ["user", "assistant", "user", "assistant"] and turns[2]["text"] == "Which bills are due this week?"
    assert client.get("/api/state", headers=PAGE).json()["chat"] == {"waiting": 0, "answered": [{"id": token, "chat_id": chat_id, "question": "Summarize this email"}]}
    assert len(model.given) == 1


def test_the_answer_says_nothing_untrue_about_the_model(client, model, loaded):
    _chat, events = _ask(client, "What did Northwind say about the retainer?")
    assert "isn't running" not in _text(events) and "LM Studio" not in _text(events)


def test_without_the_address_the_chat_is_as_before(auto, loaded, model):
    app = web.create_app(auto, loaded)
    app.state.model_ready = None  # what else says how the model stands
    _chat, events = _ask(TestClient(app), "Summarize the Northwind email")
    assert not _waits(events) and "The local model isn't running" in _text(events)


@pytest.mark.parametrize("state", ["off", "not_installed"])
def test_someone_who_uses_no_model_is_not_told_to_wait(client, model, state):
    model.state = state
    _chat, events = _ask(client, "Summarize the Northwind email")
    assert not _waits(events) and _text(events)


@pytest.mark.parametrize("state", ["closed", "failed", "blocked", "no_model", "never_opened", "starting", "downloading"])
def test_it_waits_while_the_model_is_away_too(client, model, state):
    model.state = state
    assert _waits(_ask(client, "Summarize the Northwind email")[1])


def test_a_model_that_answers_is_used_whatever_the_state_says(client, model):
    model.state, model.active = "failed", True
    _chat, events = _ask(client, "Summarize the Northwind email")
    assert not _waits(events) and _text(events).startswith("The full answer")


def test_a_model_to_be_loaded_first_leaves_the_box_free(client, model):
    """Downloaded and used before, but unloaded since: loading it takes minutes."""
    model.state, model.active, model.loaded = "ready", True, False
    chat_id, events = _ask(client, "Summarize the Northwind email")
    assert _waits(events)
    assert _until(lambda: _turns(client, chat_id)[1].get("late"))


def test_several_are_answered_oldest_first(client, model):
    first, _ = _ask(client, "Summarize the Northwind email")
    second, _ = _ask(client, "Draft a note about the audit")
    _ask(client, "Explain the retainer", first)
    model.state, model.active = "ready", True
    assert _until(lambda: client.get("/api/state", headers=PAGE).json()["chat"]["waiting"] == 0)
    assert [given.split("\n")[0] for given in model.given] == ["Summarize the Northwind email", "Draft a note about the audit", "Explain the retainer"]
    assert [bool(turn.get("late")) for turn in _turns(client, first)] == [False, True, False, True]
    assert _turns(client, second)[1]["late"]


def test_dont_wait_keeps_what_was_looked_up(client, model):
    chat_id, events = _ask(client, "Summarize the Northwind email")
    assert client.post("/chat/waiting/stop", json={"id": _waits(events)}).status_code == 403
    assert client.post("/chat/waiting/stop", headers=PAGE, json={"id": _waits(events)}).json() == {"stopped": True}
    turn = _turns(client, chat_id)[1]
    assert "waiting" not in turn and turn["text"] == _text(events)
    model.state, model.active = "ready", True
    time.sleep(0.2)
    assert not model.given and client.post("/chat/waiting/stop", headers=PAGE, json={"id": _waits(events)}).json() == {"stopped": False}


def test_dont_wait_while_it_is_written(client, app, model):
    chat_id, events = _ask(client, "Summarize the Northwind email")
    model.hold = threading.Event()
    model.state, model.active = "ready", True
    assert _until(lambda: _turns(client, chat_id)[1]["waiting"]["state"] == "writing")
    assert client.post("/chat/waiting/stop", headers=PAGE, json={"id": _waits(events)}).json() == {"stopped": True}
    assert _until(lambda: "answer" not in app.state.work.kinds())
    assert _turns(client, chat_id)[1]["text"] == _text(events) and "waiting" not in _turns(client, chat_id)[1]


def test_a_question_can_be_asked_while_a_waited_one_is_written(client, app, model):
    chat_id, _events = _ask(client, "Summarize the Northwind email")
    model.hold = threading.Event()
    model.state, model.active = "ready", True
    assert _until(lambda: _turns(client, chat_id)[1]["waiting"]["state"] == "writing")
    assert client.get(f"/chats/{chat_id}").json()["answering"] is False
    said = []
    asked = threading.Thread(target=lambda: said.append(_ask(client, "Explain the retainer", chat_id)[1]))
    asked.start()
    assert _until(lambda: len(model.given) == 2), "it isn't refused"
    model.hold.set()
    asked.join(8)
    assert _text(said[0]) == "The full answer to: Explain the retainer"
    assert _until(lambda: _turns(client, chat_id)[1].get("late"))


def test_it_waits_over_a_restart(auto, app, client, loaded, model):
    chat_id, events = _ask(client, "Summarize the Northwind email")
    model.hold = threading.Event()
    model.state, model.active = "ready", True
    assert _until(lambda: _turns(client, chat_id)[1]["waiting"]["state"] == "writing")
    app.state.waiting.close()
    app.state.answers.stop_all()
    assert loaded.chat_turns(chat_id)[1]["waiting"]["id"] == _waits(events), "closed while it was written: it waits on"
    model.hold = None
    again = web.create_app(auto, loaded)
    again.state.model_ready.view = app.state.model_ready.view
    again.state.waiting.go_on()
    assert _until(lambda: loaded.chat_turns(chat_id)[1].get("late"))


def test_a_model_that_goes_away_while_it_writes_is_waited_for_again(client, model):
    model.state, model.active = "ready", True
    model.hold = threading.Event()
    said = []
    asked = threading.Thread(target=lambda: said.append(_ask(client, "Summarize the Northwind email")))
    asked.start()
    assert _until(lambda: len(model.given) == 1)
    model.state, model.active, model.fails = "closed", False, 1
    model.hold.set()
    asked.join(8)
    chat_id, events = said[0]
    assert _turns(client, chat_id)[1]["waiting"]["state"] == "waiting", events
    model.state, model.active = "ready", True
    assert _until(lambda: _turns(client, chat_id)[1].get("late"))
    assert _turns(client, chat_id)[1]["text"].startswith("The full answer")


def test_one_that_waited_too_long_says_so(client, model, monkeypatch):
    chat_id, _events = _ask(client, "Summarize the Northwind email")
    monkeypatch.setattr(waiting_questions, "WAIT_HOURS", -1)
    assert _until(lambda: _turns(client, chat_id)[1]["waiting"]["state"] == "over")
    assert client.get("/api/state", headers=PAGE).json()["chat"]["waiting"] == 0


def test_a_deleted_conversation_is_not_answered(client, model):
    chat_id, _events = _ask(client, "Summarize the Northwind email")
    client.post(f"/chats/{chat_id}/delete", headers=PAGE)
    model.state, model.active = "ready", True
    time.sleep(0.2)
    assert not model.given and client.get("/api/state", headers=PAGE).json()["chat"] == {"waiting": 0, "answered": []}


def test_the_second_one_stays_the_second_one(client, model, loaded):
    """What "the second one" was when it was asked, though the answer before it is another one by then."""
    chat_id, _first = _ask(client, "Summarize the Northwind email")
    from controller_inbox import chats

    before = chats.last_cited(loaded.chat_turns(chat_id))
    _ask(client, "Draft a reply to the second one", chat_id)
    assert loaded.chat_turns(chat_id)[3]["waiting"]["before"] == before


def test_mail_held_while_the_question_waits_never_reaches_the_model(client, model, loaded):
    email = _open_email(loaded)
    chat_id, events = _ask(client, "Summarize this email", email_id=email.id)
    assert _waits(events)
    marked = client.post(f"/inbox/{email.id}/fraud", headers=PAGE, data={"choice": "fraud"}, follow_redirects=False)
    if not attachments_locked(loaded.get_email(email.id)):
        pytest.fail(f"the test couldn't hold the email: {marked.status_code}")
    model.state, model.active = "ready", True
    assert _until(lambda: client.get("/api/state", headers=PAGE).json()["chat"]["waiting"] == 0), "its turn never came"
    assert not model.given
    assert email.body_text[:60] not in str(_turns(client, chat_id))


def test_a_draft_asked_for_waits_for_the_one_the_model_writes(client, model, loaded):
    email = _open_email(loaded)
    chat_id, events = _ask(client, "Draft a reply to this email", email_id=email.id)
    assert _turns(client, chat_id)[1]["text"], "something at once"
    assert _waits(events)


def test_no_draft_waits_for_held_mail(client, model, loaded):
    held = next(one for one in loaded.list_emails(limit=200) if attachments_locked(one))
    _chat, events = _ask(client, "Draft a reply to this email", email_id=held.id)
    assert not _waits(events)


def test_a_search_list_for_what_to_do_first_waits_for_the_model(client, model, loaded):
    """The words sound like the focus list, but emails were found by them, and nothing says why which comes first."""
    chat_id, events = _ask(client, "What should I work on first today, and why?")
    assert "These emails match" in _turns(client, chat_id)[1]["text"]
    assert _waits(events)


def test_a_note_to_be_written_is_no_vendor_that_bills_to_pay_doesnt_have(settings, loaded):
    from datetime import date

    from controller_inbox import bills_asked

    assert not bills_asked.none_of_theirs(loaded, settings, "Write a short note to my boss about what we owe", date(2026, 9, 22))
    assert "Bayview" in bills_asked.none_of_theirs(loaded, settings, "What do we owe Bayview?", date(2026, 9, 22))


def test_what_gets_the_model_ready_says_how_it_stands(auto, loaded, model):
    """The address the pages ask and the chat's waiting go by the same word, with nothing more to connect."""
    from types import SimpleNamespace

    app = web.create_app(auto, loaded)
    app.state.model_ready = SimpleNamespace(view=lambda: {"state": "loading"})
    client = TestClient(app)
    _chat, events = _ask(client, "Summarize the Northwind email")
    assert _waits(events)


def reading_outlook(store) -> None:
    from datetime import datetime, timedelta, timezone

    began = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    store.set_state("outlook_reading", json.dumps({"began": began, "unsorted": True, "total": 40, "rest": True, "only_new": True}))


def test_a_question_asked_while_mail_is_still_checked_waits_until_it_is(client, app, model, loaded):
    """The model runs, and isn't asked before all mail is checked for payment fraud: the question waits for that."""
    model.state, model.active = "ready", True
    reading_outlook(loaded)
    chat_id, events = _ask(client, "Summarize the Northwind email")
    assert any(event["type"] == "waiting" for event in events)
    assert any("checking it for payment fraud" in event.get("note", "") for event in events if event["type"] == "mode")
    time.sleep(0.3)
    assert model.given == [], "nothing is sent before the checks are done"
    loaded.set_state("outlook_reading", "")
    _until(lambda: app.state.waiting.view()["waiting"] == 0)
    assert len(model.given) == 1
    assert "The full answer to" in _turns(client, chat_id)[-1]["text"]


def test_no_held_mail_isnt_said_for_good_while_mail_is_still_checked(client, model, loaded):
    model.state = "off"
    loaded.delete_emails([email.id for email in loaded.list_emails(held=True, limit=-1)])
    reading_outlook(loaded)
    for question in ("How many emails are held?", "What is held as possible payment fraud, and why?"):
        said = "".join(event.get("text", "") for event in _ask(client, question)[1] if event["type"] == "delta")
        assert "so far" in said and "still reading your mail" in said, question
