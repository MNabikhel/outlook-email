"""Questions to Ask CloseDesk that wait for the local model: the full answer is about the email the question was asked
of, whatever was removed meanwhile, why there is none is said, and one that came is told however long nobody looked."""

# ruff: noqa: F811  (a test names the fixtures it was given)
from __future__ import annotations

import threading

import pytest

from controller_inbox import model_fit, talk_on, under_way, web
from helpers import PAGE
from test_chat_waiting_attack import ASKED, FULL, _ask, _hold, _mail, _none_waits, _ready, _turns, _until, _waits, app, client, server  # noqa: F401  (fixtures)

NAMES = [("Quillfeather Aquatics", "ana@quillfeather.example", "4,711"), ("Bramblewick Tanks", "joe@bramblewick.example", "5,822"), ("Osterfield Pumps", "mia@osterfield.example", "6,933")]


@pytest.fixture
def three(loaded):
    """Three emails about the zebrafish, each of another sender and with a figure of its own."""
    for n, (name, address, figure) in enumerate(NAMES):
        _mail(loaded, f"three-{n}", subject=f"Zebrafish {name.split()[0]}", sender_name=name, sender_email=address, body_text=f"{name} would like {figure} for the zebrafish. Can you tell us by Friday?",
              received_at=f"2026-09-2{n}T09:00:00+00:00")
    return loaded


def _list(client):
    """Ask for the three, and give the conversation and their ids in the order shown."""
    chat_id, _events = _ask(client, "find the zebrafish emails")
    ids = [card["id"] for card in _turns(client, chat_id)[1]["sources"]]
    assert {f"three-{n}" for n in range(3)} <= set(ids), ids
    return chat_id, ids


def _figure(email_id):
    return NAMES[int(email_id[-1])][2]


def _last(client, chat_id):
    return _turns(client, chat_id)[-1]


@pytest.mark.parametrize("question", ["Draft a reply to the second one", "Summarize the second one", "Explain the second email"])
def test_the_second_one_is_not_the_next_one_when_it_is_gone(app, client, server, three, question):
    chat_id, ids = _list(client)
    _asked, events = _ask(client, question, chat_id)
    assert _waits(events)
    was = _last(client, chat_id)["text"]
    three.delete_emails([ids[1]])
    _ready(app, server)
    assert _none_waits(app)
    turn = _last(client, chat_id)
    assert not turn.get("late") and FULL not in turn["text"], turn["text"]
    assert turn["text"] == was and turn["waiting"]["state"] == "over" and "isn't in CloseDesk any more" in turn["waiting"]["why"] and not turn["waiting"]["again"]


@pytest.mark.parametrize("model", [False, True])
def test_a_place_in_the_list_stays_that_place(app, client, server, three, model):
    chat_id, ids = _list(client)
    three.delete_emails([ids[1]])
    if model:
        _ready(app, server)
    _asked, _events = _ask(client, "who sent the second one?", chat_id)
    assert "isn't in CloseDesk any more" in _last(client, chat_id)["text"] and not server.asked


def test_the_third_one_is_still_the_third(app, client, server, three):
    chat_id, ids = _list(client)
    _ask(client, "Draft a reply to the third one", chat_id)
    three.delete_emails([ids[0]])
    _ready(app, server)
    assert _none_waits(app)
    assert _last(client, chat_id)["text"] == FULL and _figure(ids[2]) in server.asked[-1]


def test_the_full_answer_is_about_the_email_that_was_looked_up(app, client, server, three):
    """ "The third one" after an answer about one email counts in the list before it: the model is given that one alone."""
    chat_id, ids = _list(client)
    _ask(client, "who sent the first one?", chat_id)
    _ask(client, "Draft a reply to the third one", chat_id)
    looked = _last(client, chat_id)
    assert [card["id"] for card in looked["sources"]] == [ids[2]], looked["text"]
    _ready(app, server)
    assert _none_waits(app)
    assert _last(client, chat_id)["text"] == FULL and _figure(ids[2]) in server.asked[-1]
    assert not any(f"would like {_figure(other)}" in server.asked[-1] for other in ids[:2])


def test_an_open_email_that_was_removed_leaves_what_was_looked_up(app, client, server, three):
    chat_id, _events = _ask(client, "Summarize this email", email_id="three-1")
    was = _last(client, chat_id)["text"]
    three.delete_emails(["three-1"])
    _ready(app, server)
    assert _none_waits(app)
    turn = _last(client, chat_id)
    assert not server.asked and turn["text"] == was and "isn't in CloseDesk any more" in turn["waiting"]["why"]


def test_two_questions_in_one_wait_when_either_half_does():
    def half(part):
        yield {"type": "sources", "sources": [], "mode": "lookup", "part": part}
        yield {"type": "delta", "text": "Found."}
        yield {"type": "done"}

    for first, second, waits in ((True, False, True), (False, True, True), (False, False, False)):
        assert next(talk_on.both([half(first), half(second)]))["part"] is waits


def test_a_model_that_is_too_slow_says_so_and_offers_more_time(app, client, server, three, monkeypatch):
    chat_id, events = _ask(client, ASKED)
    assert _waits(events)
    server.hold = threading.Event()
    wait = model_fit.chat_wait
    monkeypatch.setattr(model_fit, "chat_wait", lambda *args, **more: model_fit.Wait((found := wait(*args, **more)).model, 1.0, found.yours))
    app.state.waiting._settings.llm_timeout = 1.0
    _ready(app, server)
    assert _until(lambda: app.state.waiting.view()["waiting"] == 0, 40)
    turn = _last(client, chat_id)
    server.hold.set()
    assert turn["waiting"]["state"] == "over" and "ran out of time" in turn["waiting"]["why"], turn
    assert turn["more_time"]["model"] and turn["more_time"]["suggest"], turn


def test_an_answer_that_came_is_told_until_a_page_has(app, client, server, three, settings):
    chat_id, events = _ask(client, ASKED)
    token = _waits(events)
    _ready(app, server)
    assert _none_waits(app)
    told = [{"id": token, "chat_id": chat_id, "question": ASKED}]
    monday = web.create_app(settings, three)  # CloseDesk was closed in between
    monday.state.waiting.go_on()
    assert monday.state.waiting.view()["answered"] == told
    monday.state.waiting.close()
    assert client.get("/api/state", headers=PAGE).json()["chat"]["answered"] == told
    assert client.post("/chat/waiting/told", headers=PAGE, json={"id": token}).json() == {"told": True}
    assert client.get("/api/state", headers=PAGE).json()["chat"]["answered"] == [] and three.untold_answers() == []


def test_an_answer_whose_conversation_was_deleted_is_not_told(app, client, server, three):
    chat_id, _events = _ask(client, ASKED)
    _ready(app, server)
    assert _none_waits(app) and app.state.waiting.view()["answered"]
    client.post(f"/chats/{chat_id}/delete", headers=PAGE)
    assert app.state.waiting.view()["answered"] == []


def test_closing_while_it_is_written_says_that_the_question_waits(app, client, server, three):
    _ask(client, ASKED)
    server.hold = threading.Event()
    _ready(app, server)
    assert _until(lambda: server.asked)
    said = client.get("/process/status").json()["closing"]
    server.hold.set()
    assert under_way.WORK["late"][1] in said and "ask again" not in said, said
    assert _none_waits(app)
    assert under_way.WORK["late"][1] not in (client.get("/process/status").json()["closing"] or "")


@pytest.mark.parametrize("question", ["Draft a reply to the third one", "Summarize the third one"])
def test_the_email_that_was_looked_up_is_held_meanwhile(app, client, server, three, question):
    """Settled which one it is, or not: held as possible payment fraud since, it never reaches the model."""
    chat_id, ids = _list(client)
    _ask(client, "who sent the first one?", chat_id)
    _asked, events = _ask(client, question, chat_id)
    assert _waits(events)
    _hold(client, three, ids[2])
    _ready(app, server)
    assert _none_waits(app)
    assert not any(f"would like {_figure(ids[2])}" in asked for asked in server.asked)
