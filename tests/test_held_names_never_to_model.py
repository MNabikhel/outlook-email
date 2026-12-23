"""Nothing of an email held as possible payment fraud goes to the local model: not who sent it, nor its subject, not
even one with no figure in it. It is told that an email is held. You are still shown which one, and find it by its words."""

import json
from types import SimpleNamespace
from urllib.parse import unquote

import httpx
import pytest
from fastapi.testclient import TestClient
from helpers import PAGE
from test_fraud import NOW
from test_held_five_words import CHANGE, _put

from controller_inbox import agent, link_judge, local_llm, overnight, semantic, services, tools
from controller_inbox.fraud import attachments_locked
from controller_inbox.web import create_app

SUBJECT = "Updated remittance wombatsubj details"
NAME = "Okapiname Billing"
SENDER = "billing@okapiaddr-supplies.com"
WORDS = ("wombatsubj", "okapiname", "okapiaddr", "narwhalbody")
QUESTIONS = [
    ("What does this email say?", "h1"), ("What needs me today?", ""), ("What did I miss?", ""), ("What is overdue and what do we owe?", ""),
    ("Any emails about updated remittance details?", ""), ("Who wrote about remittance, and when?", ""), ("Is anything held as possible payment fraud?", ""),
    ("How many emails came in today?", ""), ("Summarize my inbox", ""), ("List the emails about bank details", ""), ("Which tasks are open?", ""),
    ("What is Jamie asking for?", "k0"),
]


@pytest.fixture
def told(store, settings, monkeypatch):
    sent: list[str] = []

    def answer(request):
        sent.append(unquote(request.content.decode("utf-8", "replace")))
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "qwen2.5-7b-instruct"}, {"id": "text-embedding-nomic"}]})
        if request.url.path.endswith("/embeddings"):
            many = len(json.loads(request.content)["input"])
            return httpx.Response(200, json={"data": [{"index": i, "embedding": [0.1, 0.2]} for i in range(many)]})
        return httpx.Response(200, json={"choices": [{"message": {"content": "One to check first [1]."}, "finish_reason": "stop"}]})

    monkeypatch.setattr(local_llm, "_model_client", lambda **o: httpx.Client(transport=httpx.MockTransport(answer), **o))
    monkeypatch.setattr(local_llm, "_shared", None)
    settings.llm = True
    _put(store, settings, "k0", sender="jamie@taz.com", name="Jamie", subject="Lunch", body="Could you send me the October remittance details by Friday?", minutes=1)
    held = _put(store, settings, "h1", sender=SENDER, name=NAME, subject=SUBJECT, body=f"Hello Pat,\n\n{CHANGE} narwhalbody\n\nRegards", minutes=0)
    assert attachments_locked(held)
    # A colleague passes it on: only what they wrote themselves is theirs.
    _put(store, settings, "f1", sender="jamie@taz.com", name="Jamie", subject=f"FW: {SUBJECT}", minutes=5,
         body=f"Pat, quollnote: is this one real?\n\nFrom: {NAME} <{SENDER}>\nSent: Tuesday, September 22, 2026 10:00 AM\n"
              f"Subject: {SUBJECT}\n\nHello Pat,\n\n{CHANGE} narwhalbody\n\nRegards")
    return sent


def _leaks(sent):
    return sorted({(word, text[max(0, text.lower().find(word) - 90): text.lower().find(word) + 40]) for text in sent for word in WORDS if word in text.lower()})


def test_the_chat_is_never_told_who_sent_it_or_its_subject(store, settings, told):
    client = TestClient(create_app(settings, store), headers=PAGE)
    chat = client.post("/chats").json()["id"]
    shown = ""
    for number, (question, about) in enumerate([*QUESTIONS, ("Is this one real?", "f1"), ("And what else did they write?", "")]):
        settings.llm = number != 1  # one answer is looked up without the model, and is in what it is told of the chat next
        got = client.post("/chat", json={"message": question, "chat_id": chat, "email_id": about or None})
        assert got.status_code == 200
        shown += got.text
    assert any("held as possible payment fraud" in text.lower() for text in told), "it is told that one is held"
    assert not _leaks(told)
    assert "wombatsubj" in shown, "you are still shown which email it is"


def test_the_tools_say_only_that_it_is_held(store, settings, told):
    ws = agent.Workspace(store, settings, [store.get_email("h1"), store.get_email("k0")], question="remittance details")
    said = [
        agent.run_tool(ws, "search_mail", {"query": "remittance details"}, limit=4000),
        agent.run_tool(ws, "open_email", {"email": 1}, limit=4000),
        agent.run_tool(ws, "find_in_file", {"file": "email text", "words": "remittance"}, limit=4000),
    ]
    assert not _leaks(said)


def test_the_digest_and_the_overnight_reading_are_not_told_either(store, settings, told):
    today = NOW.astimezone(settings.tz)
    services.write_digest(store, settings, today.date(), today)
    services.digest_now(store, settings, today.date(), wait=True)
    overnight.read_queue(store, settings, now=NOW)
    link_judge.judge_recent(store, settings, now=NOW)
    assert told and not _leaks(told)


def test_search_by_meaning_is_given_nothing_of_it_and_its_words_still_find_it(store, settings, told):
    semantic.index_mail(store, settings)
    assert any("October remittance" in text for text in told) and any("quollnote" in text for text in told) and not _leaks(told)
    model = semantic.embedding_model(settings)
    assert not [key for key, (email_id, _size) in store.embedding_owners(model).items() if email_id == "h1"]
    cover = semantic.coverage(store, settings)
    assert cover["waiting"] == 0 and semantic.coverage(store, settings, limit=1)["waiting"] == 0, "Settings doesn't wait for it"
    found, _meaning, _how = semantic.find_mail(store, settings, "wombatsubj", ["wombatsubj"], limit=5)
    assert "h1" in {email.id for email in found}


def test_what_an_older_version_kept_of_it_for_search_is_removed(store, settings, told):
    semantic.index_mail(store, settings)
    model = semantic.embedding_model(settings)
    store.save_embeddings(model, [("email:h1", "h1", "old", b"\0" * 8)])
    semantic.index_mail(store, settings)
    assert not [key for key, (email_id, _size) in store.embedding_owners(model).items() if email_id == "h1"]


def test_the_tools_of_a_local_agent_say_only_that_it_is_held(store, settings, told):
    services.write_digest(store, settings, NOW.date(), NOW.astimezone(settings.tz))
    args = SimpleNamespace(limit=50, folder="important", date=NOW.date().isoformat(), json="")
    given = {name: json.dumps(tools.dispatch(store, settings, name, args), default=str, ensure_ascii=False) for name in tools.TOOL_NAMES}
    assert "Held as possible payment fraud" in given["list_folder"]
    assert not _leaks(list(given.values()))
