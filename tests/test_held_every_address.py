"""Every address the app has, walked with a held email whose text, files and link carry marked words.

The addresses come from the app's own list of routes, so a new one is walked without anyone remembering to add it. One
that gives a marked word away fails here unless it is in ``SHOWS_IT``, with the reason."""

from __future__ import annotations

import io
import logging
import re
import zipfile
from datetime import date, timedelta
from urllib.parse import quote, unquote

import httpx
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from controller_inbox import cost_codes, link_judge, local_llm, overnight, semantic, services, vendors, web
from controller_inbox.fraud import attachments_locked
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.web import create_app
from helpers import PAGE
from pdffactory import Text, build_pdf
from test_fraud import NOW
from test_held_passed_on import BILLING, _known, _outlook

SUBJECT = "Invoice CP-20931 corrected copy"
MARKS = ("quokka", "7781120043", "211370545", "obsidian")
BODY = """Hello Pat,

Please note that our bank details have changed. Please send the payment of $41,882.19 to account 7781120043, routing
211370545 at Obsidian Harbor Bank. The new portal is http://pay.quokkalink.example/login and the code word is QUOKKABODY.

Regards,
Cascade Packaging Billing"""
INVITE = b"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//x//y
METHOD:REQUEST
BEGIN:VEVENT
UID:held-1@x
DTSTART:20260924T150000Z
DTEND:20260924T153000Z
SUMMARY:QUOKKACALL about the account
DESCRIPTION:Dial and confirm QUOKKAICS
LOCATION:QUOKKAROOM
ORGANIZER:mailto:billing@cascadepackaging.com
END:VEVENT
END:VCALENDAR
"""
FILES = [
    ("details.txt", "text/plain", b"Cascade Packaging\nINVOICE CP-20931\nTotal amount due: $41,882.19\nQUOKKATXT account 7781120043"),
    ("lines.csv", "text/csv", b"Item,Amount\nQUOKKACSV,41882.19\n"),
    ("copy.pdf", "application/pdf", build_pdf([[Text(72, 720, "INVOICE CP-20931"), Text(72, 700, "QUOKKAPDF account 7781120043")]])),
    ("call.ics", "text/calendar", INVITE),
]

HELD_DAYS = ("2026-09-01", "2026-10-30")  # around the meeting the held email invites to

# Addresses that give a held email's own text away on purpose: (method, path as the app lists it, which email) and why.
SHOWS_IT = {
    ("GET", "/inbox/{email_id}", "h1"): "the held email's own page shows what it says, to be checked",
    ("GET", "/inbox/{email_id}/preview", "h1"): "the same page, opened beside the list",
    ("GET", "/api/mail/{email_id}", "h1"): "the held email's own page in the workspace",
    ("GET", "/inbox/{email_id}", "f1"): "a colleague's forward shows what they wrote and quoted, with the caution on it",
    ("GET", "/inbox/{email_id}/preview", "f1"): "the same page, opened beside the list",
    ("GET", "/api/mail/{email_id}", "f1"): "the same in the workspace",
    ("GET", "/backup.zip", ""): "a backup of the whole database, to put everything back",
}
# Not walked: they reach outside the test, or undo what holds the email.
NOT_WALKED = {
    "/inbox/{email_id}/fraud": "the user's verdict",
    "/api/mail/{email_id}/fraud": "the user's verdict",
    "/settings/update": "fetches the newest version",
    "/api/update": "fetches the newest version",
    "/settings/shortcut": "writes to the desktop",
    "/api/settings/shortcut": "writes to the desktop",
    "/settings/graph-sign-in": "signs in to Microsoft",
    "/api/settings/graph-sign-in": "signs in to Microsoft",
    "/api/settings/outlook/connect": "asks Outlook",
    "/api/settings/outlook/check": "asks Outlook",
    "/api/settings/outlook/calendar": "asks Outlook",
    "/api/outlook/sync": "asks Outlook",
    "/settings/table-finder": "downloads a model when asked",
    "/api/settings/table-finder": "downloads a model when asked",
    "/drop-folder/open": "opens a folder on the computer",
    "/files-not-read/open": "opens a folder on the computer",
    "/demo/reload": "replaces the mailbox",
    "/api/settings/sample": "replaces the mailbox",
}


def _put(store, settings, msg_id, *, sender, body, subject, files, minutes):
    raw = RawMessage(
        id=msg_id, subject=subject, sender_name=sender.split("@")[0].title(), sender_email=sender,
        received_at=NOW.replace(minute=minutes), body_text=body, body_preview=body[:200], has_attachments=True,
        internet_message_id=f"<{msg_id}@x>", source="folder", threading={"to": ["pat@taz.com"]},
        attachments=[RawAttachment(id=str(i), filename=name, content_type=kind, size_bytes=len(data), content=data)
                     for i, (name, kind, data) in enumerate(files)],
    )
    return process_message(raw, store, settings, now=NOW)


def _routes(routes, prefix=""):
    for route in routes:
        if isinstance(route, APIRoute):
            yield prefix + route.path, route.methods
        elif hasattr(route, "original_router"):  # a router included whole
            yield from _routes(route.original_router.routes, prefix + route.include_context.prefix)


def _text_of(data: bytes) -> str:
    """What a reply holds, a zip (a backup, a spreadsheet) unpacked."""
    text = data.decode("utf-8", "replace")
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as packed:
            text += " ".join(packed.read(name).decode("utf-8", "replace") for name in packed.namelist())
    return unquote(text)


def _given_away(text: str, asked: str = "") -> list[str]:
    low = text.lower()
    return [mark for mark in MARKS if mark in low and mark not in asked.lower()]


ORDINARY = """Hello Pat,

The November statement is attached: $41,882.19 on account 7781120043, routing 211370545 at Obsidian Harbor Bank.
It can be seen at http://pay.quokkalink.example/login and the code word is QUOKKABODY.

Regards,
Cascade Packaging Billing"""


@pytest.mark.parametrize("held_by", ["the check", "you"])
def test_no_address_gives_a_held_email_away(store, settings, monkeypatch, caplog, held_by):
    caplog.set_level(logging.DEBUG)
    sent: list[str] = []  # everything the model server is sent

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(unquote(request.content.decode("utf-8", "replace")))
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "qwen2.5-7b-instruct"}, {"id": "text-embedding-nomic"}]})
        if request.url.path.endswith("/embeddings"):
            return httpx.Response(200, json={"data": [{"index": i, "embedding": [0.1, 0.2]} for i in range(64)]})
        return httpx.Response(200, json={"choices": [{"message": {"content": "Answer [1]."}, "finish_reason": "stop"}]})

    monkeypatch.setattr(local_llm, "_model_client", lambda **options: httpx.Client(transport=httpx.MockTransport(answer), **options))
    monkeypatch.setattr(local_llm, "_shared", None)
    settings.llm = True

    _known(store, settings)
    body = BODY if held_by == "the check" else ORDINARY
    held = _put(store, settings, "h1", sender=BILLING, subject=SUBJECT, body=body, files=FILES, minutes=0)
    assert attachments_locked(held) == (held_by == "the check")
    passed = _put(store, settings, "f1", sender="jamie@taz.com", subject=f"FW: {SUBJECT}", minutes=5,
                  body="Pat, is this one right?\n\n" + _outlook("Cascade Billing", BILLING, SUBJECT, body), files=FILES)
    services.write_digest(store, settings, NOW.astimezone(settings.tz).date(), NOW.astimezone(settings.tz))
    if held_by == "you":  # reported after the digest, the tasks and the calendar were made from it
        services.fraud_verdict(store, settings, "h1", "fraud", now=NOW)
        assert attachments_locked(store.get_email("h1"))

    # Payment runs it was put in before it was held, as they were kept then: a paid one, one set aside and an open one.
    said = {"vendor": "Cascade Packaging", "invoice": "CP-20931", "subject": "QUOKKASUBJECT", "who": "QUOKKAWHO", "what": ["QUOKKAWHAT"], "saving": "QUOKKASAVING",
            "ok": "QUOKKAOK", "checks": ["QUOKKACHECK"], "amount": 41882.19, "amount_label": "$41,882.19", "currency": "USD", "due": "2026-10-01"}
    for state in ("paid", "aside", "open"):
        n, taken = store.save_pay_run(None, [("h1", "", said)], made_on="2026-09-22")
        assert n and not taken
        if state == "paid":
            store.set_run_marks(n, {("h1", ""): ("2026-09-22T10:00:00+00:00", "", said)})
        if state != "open":
            assert store.move_pay_run(n, "open", state, paid_on="2026-09-22")[0]

    # What would open in a program on this computer. (Really asked to, Windows can wait for ever on its "how do you want
    # to open this?".)
    opened: list[str] = []
    monkeypatch.setattr(web, "open_file", lambda path: opened.append(str(path)))
    app = create_app(settings, store)
    client = TestClient(app, headers=PAGE, raise_server_exceptions=False)
    routes = sorted(_routes(app.routes), key=lambda item: item[0])
    assert len(routes) > 150 and any(path == "/api/mail/{email_id}" for path, _ in routes)
    assert not set(NOT_WALKED) - {path for path, _ in routes}, "an address left out is gone"

    leaks: list[str] = []
    shown: set[tuple[str, str, str]] = set()

    def walk(method: str, path: str, email_id: str, url: str, asked: str = "", **options) -> httpx.Response:
        got = client.request(method, url, follow_redirects=False, **options)
        found = _given_away(_text_of(got.content) + unquote(str(got.headers)), asked)
        if found:
            key = (method, path, email_id if "{email_id}" in path else "")
            if key in SHOWS_IT:
                shown.add(key)
            else:
                leaks.append(f"{method} {url} -> {got.status_code} gives {found}")
        if re.search(r"/(download|view|original|sheet|pages/\{p\}\.png)$", path):
            assert got.status_code >= 300, f"{method} {url} handed out a held email's file ({got.status_code})"
        return got

    chat = client.post("/chats").json()["id"]
    for question, about in [("What does this email say?", "h1"), ("What account do they want the payment sent to?", "f1"),
                            ("Any emails about bank details from Cascade? What is in their files?", ""),
                            ("What meetings are coming up, and what is owed?", "")]:
        walk("POST", "/chat", "", "/chat", json={"message": question, "chat_id": chat, "email_id": about or None})

    meetings = [row["id"] for row in store.meetings_between(*HELD_DAYS)]
    values = {
        "period": [NOW.astimezone(settings.tz).date().isoformat()], "name": ["important", "later", "filed"],
        "chat_id": [chat], "meeting_id": meetings or ["none"], "rest": ["mail/h1"], "p": ["1"], "fix_id": ["1"],
        "correction_id": ["1"], "act": ["paid", "unpaid", "aside", "open"],  # what is done to a payment run
        # A vendor's page: the held sender's own, the colleague's, and the names printed or signed there.
        "key": [vendors.of_address(BILLING), quote(BILLING), "taz.com", f"{vendors.PAPER}~{vendors.plain('Cascade Packaging')}", f"{vendors.PAPER}~{vendors.plain('Cascade Billing')}"],
    }
    queries = ["", "?q=obsidian", "?q=Cascade", "?q=quokkatxt", "?done=1", "?folder=important", "?order=starts&q=Invoice",
               f"?start={HELD_DAYS[0]}&end={HELD_DAYS[1]}"]  # the calendar's days are today's unless asked for

    def addresses(path: str, email_id: str):
        urls = [path]
        for name in re.findall(r"\{(\w+)(?::\w+)?\}", path):
            if name == "email_id":
                options = [email_id]
            elif name == "n":
                options = [str(n) for n in range(1, len(FILES) + 1)]
            elif name == "action_id":
                options = [task.id for task in store.get_email(email_id or "f1").actions] or ["none"]
            else:
                options = values[name]  # a new kind of address needs its value here
            urls = [re.sub(r"\{" + name + r"(:\w+)?\}", value, url) for url in urls for value in options]
        return urls

    # Pages first, then what changes things.
    for method in ("GET", "POST"):
        for path, methods in routes:
            if method not in methods or path in NOT_WALKED or path == "/chat":
                continue
            for email_id in ("h1", "f1") if ("{email_id}" in path or "{action_id}" in path) else ("",):
                for url in addresses(path, email_id):
                    if method == "GET":
                        for query in queries:
                            walk("GET", path, email_id, url + query, asked=query)
                    else:
                        walk("POST", path, email_id, url, json={})
            assert attachments_locked(store.get_email("h1")), f"{method} {path} let the held email go"

    # The lists again, after all that was changed, with the colleague's email kept for later (a held one can't be):
    # until now Later had nothing on it.
    until = (date.today() + timedelta(days=3)).isoformat()
    assert client.post("/inbox/f1/later", data={"until": until}, follow_redirects=False).status_code == 303
    assert SUBJECT in client.get("/api/later").text and SUBJECT in client.get("/later").text
    for path, methods in routes:
        if "GET" in methods and "{" not in path and path not in NOT_WALKED:
            walk("GET", path, "", path)
    assert not leaks, "\n".join(leaks)
    own = {cost_codes.ensure_workbook(settings), settings.cost_codes_folder, settings.inbox_incoming, settings.inbox_failed}
    assert opened and set(opened) <= {str(path) for path in own}, "only CloseDesk's own files and folders are opened"
    # What runs on its own reads mail too: the overnight reading, the weighing of links and the search by meaning.
    overnight.read_queue(store, settings, now=NOW)
    link_judge.judge_recent(store, settings, now=NOW)
    semantic.index_mail(store, settings)
    assert ("GET", "/inbox/{email_id}", "h1") in shown, "the marked words are there to be found"
    assert sent and not _given_away(" ".join(sent)), "the model was sent the held email"
    # The test's own browser logs the addresses it asks for, marked words and all.
    logged = [f"{record.getMessage()} {record.exc_text or ''}" for record in caplog.records if record.name != "httpx"]
    assert not _given_away(" ".join(logged)), "the log has it"
    for kept in [*settings.digest_dir.rglob("*"), *settings.data_dir.rglob("*.log")]:
        if kept.is_file():
            assert not _given_away(_text_of(kept.read_bytes())), kept
    assert passed.id == "f1"
