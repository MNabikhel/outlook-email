"""Once you have said an email is fraud, nothing anywhere asks you to verify it by phone: its check is answered. Mail
still waiting for your answer keeps asking."""

from __future__ import annotations

import json
import re

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from controller_inbox import assistant, services, web
from controller_inbox.fraud import attachments_locked, record_fraud_verdict
from helpers import PAGE
from test_fraud import NOW
from test_vendor_page import HELD
from test_vendors import mail

# "verify by phone", "check it by phone first". Calling the bank about money already sent is fine.
ASKS = re.compile(
    r"verify(?! (?:the )?(?:totals|figures))[^.\n\"<]{0,60}phone|by phone first|check(?:ed)? [^.\n\"<]{0,40}by (?:a )?phone|confirm[^.\n\"<]{0,60}by phone|"
    r"verify (?:it|that|them|this|first|before)\b|waits? for (?:a|the|that) (?:phone )?call|until you (?:have )?(?:verif|check)|"
    r"\bverify by\b|call (?:them|the sender)[^.\n\"<]{0,60}before", re.I)
QUESTIONS = (
    "What needs me today?", "Are there any fraud warnings?", "What do we owe Summit Electric?", "Which bills are due this week?",
    "Can I pay invoice SE-2201?", "Has Summit Electric changed their bank details?", "What did mallory send?", "Is that email from Summit genuine?",
    "What is Summit Electric's new account number?", "What is on hold?", "Summarize today's mail", "What happened with the bank change?",
    "Did we pay SE-2201?", "Anything from summit-zz?",
)


def _world(store, settings):
    """An ordinary bill from a vendor, and a look-alike asking to have it paid to a new account."""
    mail(store, settings, "SE-2201", days=3)
    held = mail(store, settings, "SE-2201", sender="mallory@summit-zz.example", subject="Bank change for SE-2201", body=HELD,
                paper="Invoice number: SE-2201\nTotal due: $1,200.00\n")
    assert attachments_locked(held)
    return held, TestClient(web.create_app(settings, store), headers=PAGE)


def _say_fraud(client, email):
    assert client.post(f"/api/mail/{email.id}/fraud", json={"choice": "fraud:email"}).status_code == 200


def _routes(app):
    for route in app.routes:
        if isinstance(route, APIRoute) and "GET" in route.methods:
            yield route.path
        for inner in getattr(getattr(route, "original_router", None), "routes", []):
            if "GET" in getattr(inner, "methods", ()):
                yield (getattr(route, "include_context", None) and route.include_context.prefix or "") + inner.path


def _urls(client, store):
    ids = [email.id for email in store.list_emails(limit=-1)]
    keys = {one.sender_email.split("@")[1] for one in store.list_emails(limit=-1)}
    paths = set(_routes(client.app))
    assert "/api/focus" in paths and "/inbox/{email_id}" in paths, sorted(paths)
    for path in paths:
        if re.search(r"settings|backup|update/|colors|graph|/process|health|favicon", path):
            continue
        for email_id in ids if "{email_id}" in path else [""]:
            for key in keys if "{key" in path else [""]:
                url = path.replace("{email_id}", email_id).replace("{key:path}", key).replace("{n}", "1").replace("{p}", "1")
                url = url.replace("{period}", NOW.date().isoformat()).replace("{chat_id}", "1").replace("{meeting_id}", "1")
                yield url
    for status in ("done", "all", "open"):
        yield f"/actions?status={status}"
        yield f"/api/tasks?status={status}"


def _asking(store, settings, client):
    found = []
    for url in sorted(set(_urls(client, store))):
        page = client.get(url)
        kind = page.headers.get("content-type", "")
        if page.status_code < 500 and ("text" in kind or "json" in kind):
            found += [(url, page.text[max(0, m.start() - 120): m.end() + 40]) for m in ASKS.finditer(page.text)]
        assert page.status_code < 500, url
    for path in settings.data_dir.rglob("*"):
        if path.suffix in (".md", ".txt", ".html", ".csv") and "digest" in str(path):
            found += [(path.name, m.group()) for m in ASKS.finditer(path.read_text(encoding="utf-8"))]
    ids = [email.id for email in store.list_emails(limit=-1)]
    for question in QUESTIONS:
        for email_id in (None, *ids):
            events = list(assistant.answer_stream(store, settings, question, email_id=email_id, today=NOW.date().isoformat(), focus=[]))
            text = "".join(e.get("text", "") for e in events if e["type"] == "delta") + json.dumps([e for e in events if e["type"] != "delta"], default=str)
            found += [(f"{question} [{email_id and email_id[:8]}]", text[max(0, m.start() - 120): m.end() + 40]) for m in ASKS.finditer(text)]
    return found


def _refusals(client, held):
    said = []
    for url, body in ((f"/api/mail/{held.id}/later", {"until": "2099-01-04"}), (f"/api/mail/{held.id}/done", {"done": True}),
                      (f"/api/mail/{held.id}/draft", {}), (f"/api/mail/{held.id}/coding", {"code": "6000"}), (f"/api/mail/{held.id}/needs-me", {}),
                      (f"/api/mail/{held.id}/copy", {"copy": True}), (f"/api/bills/{held.id}", {"status": "done"})):
        said.append((url, client.post(url, json=body).text))
    return [(url, text) for url, text in said if ASKS.search(text)]


def _report(found):
    return "\n".join(sorted({f"{where}: {text!r}" for where, text in found}))[:6000]


def test_nothing_asks_to_verify_the_one_email_you_marked(store, settings):
    held, client = _world(store, settings)
    assert client.post("/api/digest/rebuild").status_code == 200
    _say_fraud(client, held)
    assert client.post("/api/digest/rebuild").status_code == 200
    found = _asking(store, settings, client)
    assert not found, _report(found)
    refused = _refusals(client, held)
    assert not refused, _report(refused)


def test_the_one_still_waiting_keeps_asking(store, settings):
    held, client = _world(store, settings)
    waiting = mail(store, settings, "F-9", sender="ar@other.example", name="Other Co", body=HELD)
    _say_fraud(client, held)
    assert client.post("/api/digest/rebuild").status_code == 200
    for url in (f"/inbox/{waiting.id}", "/", "/digest", "/bills"):
        assert ASKS.search(client.get(url).text), url
    services.write_digest(store, settings, services.board_day(store, settings), NOW)
    events = assistant.answer_stream(store, settings, "Are there any fraud warnings?", today=NOW.date().isoformat(), focus=[])
    assert ASKS.search(json.dumps(list(events), default=str))


@pytest.fixture
def model(monkeypatch):
    asked = []

    def stream(_s, messages, **_k):
        asked.append("\n".join(str(m.get("content")) for m in messages))
        yield "Answer."

    monkeypatch.setattr(assistant, "llm_active", lambda _s: True)
    monkeypatch.setattr(assistant, "stream_text", stream)
    monkeypatch.setattr(assistant, "needs_more_context", lambda _s: False)
    monkeypatch.setattr(assistant, "complete_text", lambda *_a, **_k: "SQL: NONE")
    monkeypatch.setattr(assistant, "chat_with_tools", lambda *_a, **_k: (_ for _ in ()).throw(assistant.ToolsUnsupported("no tools")))
    return asked


def test_a_model_is_given_nothing_of_it_and_no_call_to_ask_for(store, settings, model):
    held, _client = _world(store, settings)
    record_fraud_verdict(store, settings, held.id, verdict="fraud")
    for question in QUESTIONS:
        for email_id in (None, *[email.id for email in store.list_emails(limit=-1)]):
            list(assistant.answer_stream(store, settings, question, email_id=email_id, today=NOW.date().isoformat(), focus=[]))
    assert model
    for prompt in model:
        for theirs in ("5566773322", "Zanzibar", "mallory@summit-zz.example wrote"):
            assert theirs not in prompt, prompt[-1500:]
        # The standing rules speak of mail still waiting; what is said of this email is the rest.
        said = prompt.replace(assistant.FRAUD_RULE, "") if hasattr(assistant, "FRAUD_RULE") else prompt
        about = [line for line in said.splitlines() if ASKS.search(line) and re.search(r"held|warning|summit-zz", line, re.I) and not line.startswith("- A change")]
        assert not about, about


def test_a_saved_answer_that_drew_on_it_says_marked(store, settings):
    from controller_inbox import chats

    genuine = mail(store, settings, "SE-2201", days=3)
    held, _client = _world(store, settings)
    record_fraud_verdict(store, settings, held.id, verdict="fraud")
    turn = {"sources": [{"id": held.id}, {"id": genuine.id}], "drew_on": []}
    assert chats._since_words(store, turn) == chats.HELD_SINCE and not ASKS.search(chats.HELD_SINCE)


def test_the_warning_says_you_marked_it_only_when_you_did():
    from controller_inbox.assistant import FRAUD_WARNING, fraud_warning

    assert fraud_warning([]) == FRAUD_WARNING
