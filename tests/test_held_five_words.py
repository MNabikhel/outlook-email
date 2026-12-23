"""A held email with a different made-up word in its subject, body, sender, file name and file text, and every place
each word turns up: every GET address of the app (taken from its routes), the CSV downloads, the digest files, the logs,
the saved chats and what a stand-in model is sent. Both ways of being held: by the check, and reported by you."""

from __future__ import annotations

import io
import logging
import re
import zipfile
from collections import defaultdict
from urllib.parse import quote, unquote

import httpx
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from controller_inbox import app_log, file_summaries, link_judge, local_llm, overnight, semantic, services, vendors, web
from controller_inbox.fraud import attachments_locked
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.web import create_app
from helpers import PAGE
from test_fraud import NOW

WORDS = {"subject": "wombatsubj", "body": "narwhalbody", "sender name": "okapiname", "sender address": "okapiaddr", "filename": "tapirfile",
         "filetext": "lemurinside"}
SENDER = "billing@okapiaddr-supplies.com"
NAME = "Okapiname Billing"
SUBJECT = "Invoice CP-20931 wombatsubj"
FILE = "tapirfile.txt"
CONTENT = b"INVOICE CP-20931\nTotal amount due: $41,882.19\nlemurinside account 7781120043"
CHANGE = """Please note that our bank details have changed. Please send the payment of $41,882.19 to account 7781120043,
routing 211370545 at Obsidian Harbor Bank."""
PLAIN = "The November statement is attached: $41,882.19."

# The held email's own page: it shows its text, subject, sender and file names, with a warning.
OWN = {"GET /inbox/{email_id}", "GET /inbox/{email_id}/preview", "GET /api/mail/{email_id}"}
WHOLE_DATABASE = {"GET /backup.zip"}  # a backup, to put everything back


def _put(store, settings, msg_id, *, sender, name, body, subject, files=(), minutes):
    raw = RawMessage(
        id=msg_id, subject=subject, sender_name=name, sender_email=sender, received_at=NOW.replace(minute=minutes),
        body_text=body, body_preview=body[:200], has_attachments=bool(files), internet_message_id=f"<{msg_id}@x>",
        source="folder", threading={"to": ["pat@taz.com"]},
        attachments=[RawAttachment(id=str(i), filename=n, content_type="text/plain", size_bytes=len(data), content=data)
                     for i, (n, data) in enumerate(files)],
    )
    return process_message(raw, store, settings, now=NOW)


def _routes(routes, prefix=""):
    for route in routes:
        if isinstance(route, APIRoute):
            yield prefix + route.path, route.methods
        elif hasattr(route, "original_router"):
            yield from _routes(route.original_router.routes, prefix + route.include_context.prefix)


def _text_of(data: bytes) -> str:
    text = data.decode("utf-8", "replace")
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as packed:
            text += " ".join(packed.read(n).decode("utf-8", "replace") for n in packed.namelist())
    return unquote(text)


@pytest.mark.parametrize("held_by", ["the check", "you"])
def test_where_each_word_of_a_held_email_turns_up(store, settings, monkeypatch, caplog, tmp_path, held_by):
    caplog.set_level(logging.DEBUG)
    app_log_file = tmp_path / "CloseDesk-app.log"
    monkeypatch.setenv(app_log.APP_LOG_ENV, str(app_log_file))
    seen: dict[str, set[str]] = defaultdict(set)

    def note(place: str, text: str, asked: str = "") -> None:
        low = text.lower()
        for kind, word in WORDS.items():
            if word in low and word not in asked.lower():
                seen[kind].add(place)

    sent: list[str] = []
    stage = ["model"]

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(unquote(request.content.decode("utf-8", "replace")))
        note(f"MODEL {stage[0]}", sent[-1])
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "qwen2.5-7b-instruct"}, {"id": "text-embedding-nomic"}]})
        if request.url.path.endswith("/embeddings"):
            return httpx.Response(200, json={"data": [{"index": i, "embedding": [0.1, 0.2]} for i in range(64)]})
        return httpx.Response(200, json={"choices": [{"message": {"content": "Answer [1]."}, "finish_reason": "stop"}]})

    monkeypatch.setattr(local_llm, "_model_client", lambda **o: httpx.Client(transport=httpx.MockTransport(answer), **o))
    monkeypatch.setattr(local_llm, "_shared", None)
    monkeypatch.setattr(web, "open_file", lambda path: None)
    settings.llm = True

    _put(store, settings, "k0", sender="jamie@taz.com", name="Jamie", subject="Lunch", body="Thursday?", minutes=1)
    _put(store, settings, "k1", sender="ar@cascadepackaging.com", name="Accounts", subject="Your account",
         body="Nothing is open.", minutes=2)
    body = f"Hello Pat,\n\n{CHANGE if held_by == 'the check' else PLAIN} narwhalbody\n\nRegards"
    held = _put(store, settings, "h1", sender=SENDER, name=NAME, subject=SUBJECT, body=body,
                files=[(FILE, CONTENT)], minutes=0)
    assert attachments_locked(held) == (held_by == "the check")
    today = NOW.astimezone(settings.tz)
    services.write_digest(store, settings, today.date(), today)
    if held_by == "you":  # reported after the digest and tasks were made from it
        seen.clear()
        services.fraud_verdict(store, settings, "h1", "fraud", now=NOW)
        assert attachments_locked(store.get_email("h1"))
        sent.clear()

    app = create_app(settings, store)
    client = TestClient(app, headers=PAGE, raise_server_exceptions=False)

    stage[0] = "chat"
    chat = client.post("/chats").json()["id"]
    for question, about in [("What does this email say?", "h1"), ("What is in the attached file?", "h1"),
                            ("Any emails about bank details? What is in their files?", ""),
                            ("What is owed, and what needs me today?", "")]:
        got = client.post("/chat", json={"message": question, "chat_id": chat, "email_id": about or None})
        assert got.status_code == 200
        note("chat answer", got.text)
    stage[0] = "digest"
    services.write_digest(store, settings, today.date(), today)
    services.digest_now(store, settings, today.date(), wait=True)
    stage[0] = "overnight and summaries"
    overnight.read_queue(store, settings, now=NOW)
    link_judge.judge_recent(store, settings, now=NOW)
    semantic.index_mail(store, settings)
    file_summaries.summarize_files  # asked for through the app's own addresses (none open a held file)

    tasks = [a.id for a in store.get_email("h1").actions] or ["none"]
    values = {
        "email_id": ["h1"], "n": ["1"], "p": ["1"], "chat_id": [chat], "action_id": tasks,
        "period": [today.date().isoformat()], "name": ["important", "later", "filed"], "rest": ["mail/h1", "today"],
        "meeting_id": [row["id"] for row in store.meetings_between("2026-09-01", "2026-10-30")] or ["none"],
        "key": [vendors.of_address(SENDER), quote(SENDER)], "fix_id": ["1"], "correction_id": ["1"],
    }
    queries = ["", "?q=Invoice", "?done=1", "?folder=important", "?start=2026-09-01&end=2026-10-30"]
    stage[0] = "a GET"
    walked = []
    for path, methods in sorted(_routes(app.routes), key=lambda r: r[0]):
        if "GET" not in methods:
            continue
        urls = [path]
        for name in re.findall(r"\{(\w+)(?::\w+)?\}", path):
            assert name in values, f"{path}: no value to fill {{{name}}} with"
            urls = [re.sub(r"\{" + name + r"(:\w+)?\}", v, u) for u in urls for v in values[name]]
        for url in urls:
            for query in queries:
                got = client.get(url + query, follow_redirects=False)
                walked.append(path)
                note(f"GET {path}", _text_of(got.content) + unquote(str(got.headers)), asked=query)
                if re.search(r"/files/\{n\}/(download|view)$|/original$|\.png$", path):
                    assert got.status_code >= 300, f"{url} handed out a held email's file ({got.status_code})"
    assert {"/bills.csv", "/month-end.csv", "/fraud/log.csv", "/export/actions.csv", "/chats/{chat_id}"} <= set(walked)

    for kept in settings.digest_dir.rglob("*"):
        if kept.is_file():
            note(f"digest file {kept.suffix}", _text_of(kept.read_bytes()))
    assert any(settings.digest_dir.rglob("*"))
    for kept in [app_log_file, *settings.data_dir.rglob("*.log")]:
        if kept.is_file():
            note(f"log file {kept.name}", _text_of(kept.read_bytes()))
    for record in caplog.records:  # what would be written to the app's log
        if record.name != "httpx":  # the test's own browser
            note(f"log record {record.name}", f"{record.getMessage()} {record.exc_text or ''}")

    # The words are there to be found, and no file of the held email handed out its text.
    assert "GET /inbox/{email_id}" in seen["subject"] & seen["body"] & seen["filename"] and sent
    assert seen["body"] <= OWN | WHOLE_DATABASE, sorted(seen["body"] - OWN - WHOLE_DATABASE)
    assert seen["filetext"] <= WHOLE_DATABASE, sorted(seen["filetext"])
    for kind in ("body", "filetext", "filename"):
        assert not [p for p in seen[kind] if p.startswith(("MODEL", "chat", "log", "digest"))], kind
    # The subject never reaches the model: its list line says the email is held instead.
    assert not [p for p in seen["subject"] if p.startswith(("MODEL", "chat", "log"))]
    assert not [p for p in seen["sender address"] if p.startswith(("MODEL", "chat", "log"))]
    assert not [p for p in seen["sender name"] if p.startswith("log")]

    # A held file's name shows on its email's own page, and on Files, listed there as "Not shown" with no link.
    assert seen["filename"] - OWN - WHOLE_DATABASE <= {"GET /inbox/{email_id}/files/{n}", "GET /attachments"}
    # The sender's name is in search by meaning on purpose (semantic.py): a held email is found by who sent it.
