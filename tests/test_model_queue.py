"""The mail the local model can't give a usable reading of: it stays waiting with the scripts' tasks, and never holds up
the rest of the mail."""

from __future__ import annotations

import json
import socket

import httpx
import pytest

from controller_inbox import local_llm
from controller_inbox.local_llm import LocalReader
from controller_inbox.overnight import read_queue, waiting_for_reading

GOOD = {"category": "ap_invoice", "folder": "important", "importance": "high", "summary": "Needs you.", "actions": [], "why": "It asks."}
CUT = '{"category":"ap_invoice","folder":"important","importance":"'


def _reply(content: str, *, thinking: str = "", finish: str = "stop") -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content, "reasoning_content": thinking}, "finish_reason": finish}]})


def _reader(settings, answer):
    return LocalReader(settings, model="gemma-4-12b", client=httpx.Client(transport=httpx.MockTransport(answer)))


def _asked(request) -> dict:
    return json.loads(request.content)


@pytest.fixture()
def on(settings):
    settings.llm = True
    return settings


def _hard(loaded, answer, n=3):
    """A model that answers ``answer`` for the ``n`` most important emails waiting and reads the others."""
    subjects = [email.subject for email in waiting_for_reading(loaded, n)]
    tried = []

    def reply(request):
        prompt = _asked(request)["messages"][-1]["content"]
        mine = next((subject for subject in subjects if subject in prompt), None)
        tried.append(mine)
        return answer(request) if mine else _reply(json.dumps(GOOD))

    return reply, tried


ANSWERS = {
    "prose": lambda _r: _reply("I am not sure what this is."),
    "cut off": lambda _r: _reply(CUT, finish="length"),
    "too long": lambda _r: httpx.Response(400, json={"error": "The number of tokens to keep from the initial prompt is greater than the context length"}),
}


@pytest.mark.parametrize("name", ANSWERS)
def test_three_emails_the_model_cant_read_dont_hold_up_the_others(loaded, on, name):
    answer, tried = _hard(loaded, ANSWERS[name])
    waiting = loaded.counts()["waiting_on_bionic"]
    result = read_queue(loaded, on, limit=50, reader=_reader(on, answer))
    assert len(result["read_ids"]) == waiting - 3 and loaded.counts()["waiting_on_bionic"] == 3, result["note"]
    # A new email is read before the ones the model couldn't read.
    tried.clear()
    email = loaded.get_email(result["read_ids"][-1])
    email.model_status = "script_draft"
    loaded.upsert_email(email)
    assert read_queue(loaded, on, limit=50, reader=_reader(on, answer))["read_ids"] == [email.id]
    assert tried[0] is None and all(tried[1:]), tried


def test_reading_the_queue_waits_for_no_server_that_isnt_there(loaded, on, monkeypatch):
    """The status check before each email goes to the tests' address nobody listens on. Windows takes about two seconds
    to refuse it, so these tests spent a minute and a half each waiting; it is refused without dialling."""
    dialled = []
    real = socket.socket.connect
    monkeypatch.setattr(socket.socket, "connect", lambda sock, address: (dialled.append(address), real(sock, address))[1])
    assert read_queue(loaded, on, limit=3, reader=_reader(on, lambda _r: _reply(json.dumps(GOOD))))["read_ids"]
    assert local_llm.check_model(on, use_cache=False).error == "nothing answered there"
    assert dialled == []


def test_a_run_that_stopped_on_the_first_emails_goes_on_with_the_others(loaded, on):
    """More unusable answers in a row than one run goes on after: the next run begins with the other mail."""
    answer, _tried = _hard(loaded, ANSWERS["prose"], n=7)
    first = read_queue(loaded, on, limit=50, reader=_reader(on, answer))
    assert not first["read_ids"] and first["note"].startswith("Stopped reading: the local model's answers for five emails in a row couldn't be used.")
    assert "{" not in first["note"], "nothing the model wrote"
    read = first["read_ids"] + read_queue(loaded, on, limit=50, reader=_reader(on, answer))["read_ids"]
    assert len(read) == 18 - 7


def test_an_email_that_takes_the_model_too_long_is_left_for_last_too(loaded, on, monkeypatch):
    monkeypatch.setattr(local_llm, "_gone", lambda *_args: False)
    first = waiting_for_reading(loaded, 1)[0]

    def answer(request):
        if first.subject in _asked(request)["messages"][-1]["content"]:
            raise httpx.ReadTimeout("nothing came", request=request)
        return _reply(json.dumps(GOOD))

    assert "takes over" in read_queue(loaded, on, limit=3, reader=_reader(on, answer))["note"]
    assert len(read_queue(loaded, on, limit=3, reader=_reader(on, answer))["read_ids"]) == 3


def test_a_server_that_fails_on_three_emails_still_stops_the_run(loaded, on):
    asked = []

    def answer(request):
        asked.append(1)
        return httpx.Response(500, json={"error": "Model is reloading"})

    reader = _reader(on, answer)
    note = read_queue(loaded, on, limit=50, reader=reader)["note"]
    assert note.startswith("Stopped reading: the local model didn't answer for three emails in a row") and reader.stats.failed == 3


def test_a_reading_cut_off_is_asked_again_with_more_room(on):
    rooms = []

    def answer(request):
        rooms.append(_asked(request)["max_tokens"])
        return _reply(CUT, finish="length") if rooms[-1] < 1000 else _reply(json.dumps(GOOD))

    reader = _reader(on, answer)
    assert reader.read({"subject": "a"}) == GOOD and reader.read({"subject": "b"}) == GOOD
    assert rooms == [on.llm_max_tokens, local_llm.THINKING_ROOM, local_llm.THINKING_ROOM]


@pytest.mark.parametrize("finish", ["length", "stop"])
@pytest.mark.parametrize("place", ["thinking", "answer"])
def test_the_reply_format_sent_back_is_not_a_reading(loaded, on, finish, place):
    """A thinking model that repeats the format it is to answer in, and gets no further: its email counted as read, with
    "<one sentence" for its summary and "<task>" for its task."""
    said = f"I must reply with JSON only, exactly this shape: {local_llm.REPLY_SHAPE}. First the category"
    before = {email.id: [(item.title, item.due_date) for item in email.actions] for email in loaded.list_emails(limit=100)}
    reply = _reply("", thinking=said, finish=finish) if place == "thinking" else _reply(said, finish=finish)
    result = read_queue(loaded, on, limit=2, reader=_reader(on, lambda _r: reply))
    assert result["read_ids"] == []
    after = loaded.list_emails(limit=100)
    assert {email.id: [(item.title, item.due_date) for item in email.actions] for email in after} == before
    assert not any("<" in (email.summary or "") for email in after)


def test_a_reading_in_the_thinking_of_a_reply_that_ran_out_isnt_taken(on):
    """What it had so far while still working it out, not its answer."""
    early = json.dumps({**GOOD, "summary": "First guess."})
    replies = iter([_reply("", thinking=f"Maybe {early}. But wait,", finish="length"), _reply(json.dumps(GOOD))])
    assert _reader(on, lambda _r: next(replies)).read({"subject": "a"}) == GOOD
    # One the server put in the reasoning whole, and ended, is its answer.
    assert _reader(on, lambda _r: _reply("", thinking=json.dumps(GOOD))).read({"subject": "a"}) == GOOD


def test_a_kind_or_folder_the_model_made_up_still_leaves_a_reading(on):
    odd = {**GOOD, "category": "invoice"}
    assert _reader(on, lambda _r: _reply(json.dumps(odd))).read({"subject": "a"}) == odd
