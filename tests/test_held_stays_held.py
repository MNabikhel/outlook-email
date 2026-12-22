"""One rule, every way out: what an email held as possible payment fraud says, and what its files are called, reaches
the model, a search, a download or an export from no copy of it, no earlier answer and no note, also once the held email
itself was deleted in Outlook."""

from __future__ import annotations

import ast
import json
import re
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import controller_inbox
from controller_inbox import agent, assistant, chats, fixes, outlook_sync, semantic, services, tools
from controller_inbox.fraud import as_model_reads, attachments_locked, held_files, why_file_locked, why_original_locked
from controller_inbox.local_llm import build_prompt
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.reading import build_packet
from helpers import PAGE
from test_fraud import NOW
from test_held_mail import model  # noqa: F401  (the model that records its prompts)

SENDER = "greta@olsenfreight.com"
BODY = """Hi Pat,

QUOKKABODY invoice OF-7731 for $27,615.30 is attached, due January 8, 2027. It covers the November loads.

Greta Olsen"""
FILE_NAME = "Harborline 27615.30.txt"
FILE = b"Olsen Freight\nINVOICE OF-7731\nDue date: January 8, 2027\nTotal amount due: $27,615.30\nQUOKKAFILE remit to ****0043"
OURS = b"Our own open items for the month: INV-4410 $1,250.00, still to be approved by Marcus."
SECRETS = ("QUOKKA", "27,615", "27615", "OF-7731", "Harborline", "0043")


def _leaks(value) -> list[str]:
    said = value if isinstance(value, str) else json.dumps(value, default=str, ensure_ascii=False)
    said = re.sub(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", "", said)  # a task's own id, made at random, can have "0043" in it
    return [secret for secret in SECRETS if secret.lower() in said.lower()]


def _put(store, settings, msg_id, *, sender, body, subject="Freight for November", files=(), minutes=0, answers=""):
    raw = RawMessage(
        id=msg_id, subject=subject, sender_name=sender.split("@")[0].title(), sender_email=sender, received_at=NOW - timedelta(minutes=minutes),
        body_text=body, body_preview=body[:200], has_attachments=bool(files), internet_message_id=f"<{msg_id}@x>", source="outlook",
        attachments=[RawAttachment(id=str(i), filename=name, content_type="text/plain", size_bytes=len(data), content=data)
                     for i, (name, data) in enumerate(files)],
        threading={"to": ["pat@taz.com"], **({"in_reply_to": f"<{answers}@x>", "references": [f"<{answers}@x>"]} if answers else {})},
    )
    return process_message(raw, store, settings, now=NOW)


def _original(store, settings):
    return _put(store, settings, "h1", sender=SENDER, body=BODY, files=[(FILE_NAME, FILE)], minutes=60)


def _copies(store, settings):
    quote = f"From: Greta Olsen <{SENDER}>\nSent: Monday, September 21, 2026 7:00 AM\nTo: Pat\nSubject: Freight for November\n\n{BODY}"
    _put(store, settings, "f1", sender="jamie@taz.com", subject="FW: Freight for November", body=f"Pat, WOMBATNOTE can you look at this?\n\n{quote}",
         files=[(FILE_NAME, FILE), ("ours.txt", OURS)], minutes=30, answers="h1")
    _put(store, settings, "r1", sender="dana@taz.com", subject="RE: Freight for November", body=f"NUMBATNOTE is this one approved?\n\n{quote}", minutes=20, answers="h1")
    return ["f1", "r1"]


def _delete_in_outlook(store, settings, email_id):
    row = {"entry_id": f"e-{email_id}", "email_id": email_id, "owned": True}
    store.save_outlook_item(row)
    assert outlook_sync._remove(store, settings, row) and store.get_email(email_id) is None


@pytest.fixture(params=["held", "deleted in Outlook since"])
def copies(request, store, settings):
    """A vendor's invoice, a colleague's forward and another's reply; the invoice is then reported as fraud, and in the
    second case gone from the mail."""
    settings.trusted_domains = "taz.com"
    _original(store, settings)
    ids = _copies(store, settings)
    services.fraud_verdict(store, settings, "h1", "fraud", now=NOW)
    if request.param != "held":
        _delete_in_outlook(store, settings, "h1")
    return ids


def _ask(store, settings, question, email_id=None, **more):
    return list(assistant.answer_stream(store, settings, question, email_id=email_id, today="2026-09-22", **more))


# --- Every way to the model ---------------------------------------------------------------------------------------

def test_no_way_to_the_model_gives_it(copies, store, settings, model, monkeypatch):  # noqa: F811
    from array import array

    for email_id in copies:
        email = store.get_email(email_id)
        assert not attachments_locked(email)
        assert not _leaks(vars(as_model_reads(store, email))), "the copy a model reads"
        assert not _leaks(build_prompt(build_packet(as_model_reads(store, email)))), "the overnight reading"
        for question in ("What does the attached file say?", "How much is in Harborline?", "What happened so far?", "Summarize this email"):
            _ask(store, settings, question, email_id)
        ws = agent.Workspace(store, settings, [email], question="freight", current_id=email_id)
        for call in ({"name": "open_email", "email": 1}, {"name": "find_in_file", "email": 1, "query": "total amount"}, {"name": "read_file", "email": 1, "file": "1"},
                     {"name": "search_mail", "query": "freight november"}):
            name = call.pop("name")
            assert not _leaks(agent.run_tool(ws, name, call, limit=6000)), name
    _ask(store, settings, "What should I do first today?", focus=services.digest_now(store, settings, NOW.date())["focus"])
    assert len(model) > 6 and not any(_leaks(prompt.split("Question:")[0]) for prompt in model), [_leaks(prompt) for prompt in model]
    embedded: list[str] = []
    monkeypatch.setattr(semantic, "embedding_model", lambda _s: "text-embedding-test")
    monkeypatch.setattr(semantic, "embed", lambda _s, texts, query=False: embedded.extend(texts) or [array("f", [1.0, 0.0]) for _ in texts])
    semantic.index_mail(store, settings)
    assert any("NUMBATNOTE" in text for text in embedded) and not _leaks(embedded), "search by meaning"
    assert not _leaks(tools.prepare_queue(store, limit=10)), "an agent's queue"


def test_the_held_emails_own_files_arent_named_to_it(store, settings, model):  # noqa: F811
    settings.trusted_domains = "taz.com"
    _original(store, settings)
    services.fraud_verdict(store, settings, "h1", "fraud", now=NOW)
    ws = agent.Workspace(store, settings, [store.get_email("h1")], question="freight")
    assert not _leaks(agent.files_line(ws.sources[0])) and "held file 1.txt" in agent.files_line(ws.sources[0])


QUOTED = {
    "wrapped": f"On Monday, September 21, 2026 at 7:00 AM Greta Olsen from Olsen Freight and Logistics\n<{SENDER}> wrote:\n\n",
    "bold": f"*From:* Greta Olsen <{SENDER}>\n*Sent:* Monday, September 21, 2026 7:00 AM\n*Subject:* Freight for November\n\n",
    "Polish": f"Od: Greta Olsen <{SENDER}>\nWys\u0142ano: poniedzia\u0142ek, 21 wrze\u015bnia 2026 07:00\nDo: Pat\nTemat: Freight for November\n\n",
    "German": f"Von: Greta Olsen <{SENDER}>\nGesendet: Montag, 21. September 2026 07:00\nAn: Pat\nBetreff: Freight for November\n\n",
}


@pytest.mark.parametrize("header", QUOTED)
@pytest.mark.parametrize("body", [BODY, "See attached OF-7731."], ids=["long", "one line"])
@pytest.mark.parametrize("answers", ["h1", ""])
def test_a_quote_is_known_whatever_its_header(store, settings, header, body, answers):
    settings.trusted_domains = "taz.com"
    _put(store, settings, "h1", sender=SENDER, body=body, files=[(FILE_NAME, FILE)], minutes=60)
    services.fraud_verdict(store, settings, "h1", "fraud", now=NOW)
    _put(store, settings, "r1", sender="dana@taz.com", subject="FW: Freight", body=f"Is this approved?\n\n{QUOTED[header]}{body}", minutes=5, answers=answers)
    read = as_model_reads(store, store.get_email("r1")).body_text
    assert "Is this approved?" in read and "OF-7731" not in read and "QUOKKA" not in read


def test_the_same_senders_other_short_email_isnt_taken_for_it(store, settings):
    settings.trusted_domains = "taz.com"
    _put(store, settings, "h1", sender=SENDER, body="See attached OF-7731.", minutes=60)
    services.fraud_verdict(store, settings, "h1", "fraud", now=NOW)
    _put(store, settings, "r1", sender="dana@taz.com", subject="FW: Loads", body=f"Is this approved?\n\n{QUOTED['German']}See attached OF-8800.", minutes=5)
    assert "OF-8800" in as_model_reads(store, store.get_email("r1")).body_text


# --- Files, search and exports ------------------------------------------------------------------------------------

def test_its_files_open_nowhere_and_no_search_finds_a_copy_by_them(copies, store, settings):
    client = TestClient(services_app(store, settings))
    forward = store.get_email("f1")
    assert len(held_files(store, forward)) == 1 and why_original_locked(store, forward)
    for path in ("download", "view"):
        assert client.get(f"/inbox/f1/files/1/{path}", headers=PAGE).status_code == 403
    assert why_file_locked(store, forward, forward.attachments[1]) == "", "the colleague's own file opens"
    assert [email.id for email in store.list_emails(q="QUOKKAFILE")] == [] and store.search_ranked(["quokkafile"]) == []
    assert [email.id for email in store.list_emails(q="Harborline")] == [], "nor by its name"
    assert [email.id for email in store.list_emails(q="INV-4410")] == ["f1"], "the colleague's own file is searched"


def services_app(store, settings):
    from controller_inbox.web import create_app

    return create_app(settings, store)


def test_the_export_of_fixed_pages_leaves_out_a_passed_on_page(copies, store, settings, monkeypatch):
    from controller_inbox import vision

    monkeypatch.setattr(vision, "original_bytes", lambda *_a: b"page")
    forward = store.get_email("f1")
    assert fixes._original(store, settings, forward.attachments[0].id) is None
    assert fixes._original(store, settings, forward.attachments[1].id) is not None


def test_bills_to_pay_has_no_copy_of_it(copies, store, settings):
    from controller_inbox import bills

    board = bills.board(store, settings, NOW.date())
    assert not _leaks([bill for group in board["groups"] for bill in group["bills"] if bill["id"] in copies])


def test_the_newer_readers_of_the_mail_keep_to_it_too(copies, store, settings, model):  # noqa: F811
    """A vendor's statement checked against the mail, what colleagues wrote about a bill, what Today says, and sorting
    the mail again."""
    from controller_inbox import bills, digest, pay_word, sort_again, statements
    from controller_inbox.models import DocumentType

    lines = "Olsen Freight\nSTATEMENT OF ACCOUNT\nInvoice | Date | Balance\n%s | 09/22/2026 | $%s\nOF-9001 | 09/22/2026 | $310.00\nTotal Due | | $%s"
    # The held invoice's number is on the statement itself, for its amount: only that much of it may be said.
    _put(store, settings, "s1", sender=SENDER.replace("greta", "billing"), subject="Statement of account", body="Our statement of account is attached.",
         files=[("Statement.txt", (lines % ("OF-7731", "27,615.30", "27,925.30")).encode())])
    statement = store.get_email("s1")
    assert any(att.document_type == DocumentType.VENDOR_STATEMENT for att in statement.attachments)
    found = statements.check(store, settings, statement, NOW.date())
    assert found and found["rows"], "the check has something to say"
    own_words = ("QUOKKA", "Harborline", "0043")
    said = json.dumps([found, statements.ask(store, settings, statement, NOW.date())], default=str)
    assert not [word for word in own_words if word.lower() in said.lower()]
    # "Is this one approved?", and an OK given while passing it on, count for no bill.
    _put(store, settings, "ok", sender="marcus@taz.com", subject="RE: Freight for November", minutes=5, answers="h1",
         body=f"Approved, OK to pay.\n\nFrom: Greta Olsen <{SENDER}>\nSent: Monday, September 21, 2026 7:00 AM\nTo: Pat\nSubject: Freight for November\n\n{BODY}")
    assert all(note.doubted for note in pay_word.notes(store, settings, NOW.date()) if note.id in {*copies, "ok"})
    board = bills.board(store, settings, NOW.date())
    assert not _leaks([bill for group in board["groups"] for bill in group["bills"] if bill["id"] in {*copies, "ok"}])
    more = digest.more_said(services.digest_now(store, settings, NOW.date()))
    assert not _leaks([more, services.not_read(store, settings)])
    _ask(store, settings, "What should I do first today?", more=more)
    assert not any(_leaks(prompt.split("Question:")[0].replace("OF-7731", "").replace("27,615.30", "")) for prompt in model)

    was = {email_id: set(store.get_email(email_id).flags) & {"carries_held_mail", "quotes_held_mail"} for email_id in copies}
    with store.connect() as conn:
        conn.execute("UPDATE emails SET read_version = 0")
    sort_again.run(store, settings, now=NOW)
    for email_id in copies:
        email = store.get_email(email_id)
        assert was[email_id] and was[email_id] <= set(email.flags), "still known as a copy"
        assert not _leaks(vars(as_model_reads(store, email)))


# --- A held email that is gone ------------------------------------------------------------------------------------

def _gone(store, settings):
    settings.trusted_domains = "taz.com"
    _original(store, settings)
    services.fraud_verdict(store, settings, "h1", "fraud", now=NOW)
    _delete_in_outlook(store, settings, "h1")


def test_a_forward_that_comes_after_it_was_deleted_waits_too(store, settings):
    _gone(store, settings)
    for email_id in _copies(store, settings):
        email = store.get_email(email_id)
        assert "carries_held_mail" in email.flags or "quotes_held_mail" in email.flags
        assert not _leaks(vars(as_model_reads(store, email)))


def test_a_copy_can_be_let_go_once_the_held_email_is_gone(store, settings):
    settings.trusted_domains = "taz.com"
    _original(store, settings)
    _copies(store, settings)
    services.fraud_verdict(store, settings, "h1", "fraud", now=NOW)
    # Said of the colleague's email while the held one was here: its file stays locked, and does when that one goes.
    services.fraud_verdict(store, settings, "f1", "safe", now=NOW)
    assert held_files(store, store.get_email("f1"))
    _delete_in_outlook(store, settings, "h1")
    forward = store.get_email("f1")
    said = why_file_locked(store, forward, forward.attachments[0])
    assert "no longer in your mail" in said and "this one Not fraud" in said
    assert store.fraud_check("f1")["level"] == "caution"
    services.fraud_verdict(store, settings, "f1", "safe", now=NOW)
    forward = store.get_email("f1")
    assert not held_files(store, forward) and why_original_locked(store, forward) == ""
    assert "OF-7731" in as_model_reads(store, forward).attachments[0].extracted_text
    assert held_files(store, store.get_email("r1")) == set() and as_model_reads(store, store.get_email("r1")).body_text.endswith("fraud.)")


def test_back_from_junk_it_is_still_what_you_marked_it(store, settings):
    _gone(store, settings)
    _copies(store, settings)
    email = _original(store, settings)
    assert attachments_locked(email) and "fraud_confirmed" in email.flags
    assert store.held_gone(["h1"]) == {} and held_files(store, store.get_email("f1"))
    services.fraud_verdict(store, settings, "h1", "safe", now=NOW)
    assert not held_files(store, store.get_email("f1"))


def test_loading_the_sample_mailbox_keeps_nothing_of_it(store, settings):
    _gone(store, settings)
    store.clear_mail()
    assert store.held_ids() == [] and store.held_mail() == []


def test_deleting_ordinary_mail_keeps_nothing_of_it(store, settings):
    _original(store, settings)
    _delete_in_outlook(store, settings, "h1")
    assert store.held_mail() == []


# --- Earlier answers and notes ------------------------------------------------------------------------------------

ANSWER = "Enter invoice OF-7731 for $27,615.30 first, then call Dana about freight."


def _answered(store, settings, monkeypatch, question, chat_id, **more) -> None:
    """The question asked in a conversation, as the chat page does it, with a model that says ``ANSWER``."""
    from controller_inbox.answers import AnswerLog

    monkeypatch.setattr(assistant, "stream_text", lambda *_a, **_k: iter([ANSWER]))
    store.create_chat(chat_id)
    drew_on: list[str] = []
    history = chats.history_for_model(store, store.chat_turns(chat_id), drew_on=drew_on)
    past = chats.past_context(store, question, exclude=chat_id, drew_on=drew_on)
    store.add_chat_turn(chat_id, "user", question)
    log = AnswerLog()
    for event in _ask(store, settings, question, history=history, past=past, drew_on=drew_on, **more):
        log.take(event)
    assert log.text.startswith(ANSWER)
    store.add_chat_turn(chat_id, "assistant", log.text, log.data)


@pytest.mark.parametrize("gone", [False, True])
def test_an_answer_from_the_focus_list_is_left_out_once_its_email_is_held(store, settings, model, monkeypatch, gone):  # noqa: F811
    settings.trusted_domains = "taz.com"
    _original(store, settings)
    _put(store, settings, "x1", sender="lee@taz.com", subject="Lunch", body="Are you in on Thursday?")
    focus = [{"email_id": "h1", "label": "New task", "title": "Code and enter invoice OF-7731 ($27,615.30)"}]
    # No numbered source has it: the focus list alone, as "what is due next week?" with nothing due then.
    monkeypatch.setattr(assistant, "pick_sources", lambda *_a, **_k: ([], True, set()))
    first, second = "a" * 12, "b" * 12
    _answered(store, settings, monkeypatch, "What is due next week for freight?", first, focus=focus)
    # Asked again there, and in another conversation: those answers may say again what the first said.
    monkeypatch.setattr(assistant, "pick_sources", lambda *_a, **_k: ([store.get_email("x1")], False, set()))
    _answered(store, settings, monkeypatch, "And after that freight?", first)
    _answered(store, settings, monkeypatch, "Which freight is due next week?", second)
    assert ANSWER in str(chats.history_for_model(store, store.chat_turns(first)))
    services.fraud_verdict(store, settings, "h1", "fraud", now=NOW)
    if gone:
        _delete_in_outlook(store, settings, "h1")
    for chat_id in (first, second):
        said = [turn["text"] for turn in chats.history_for_model(store, store.chat_turns(chat_id)) if turn["role"] == "assistant"]
        assert set(said) == {chats.LOCKED_ANSWER}
    assert chats.past_context(store, "What freight is due next week?") == ""


def test_an_answer_saved_without_whose_tasks_it_was_from_is_left_out_while_mail_is_held(store, settings):
    turn = {"role": "assistant", "mode": "model", "text": ANSWER, "sources": []}
    assert chats.history_for_model(store, [turn])[0]["text"] == ANSWER
    _gone(store, settings)
    assert chats.history_for_model(store, [turn])[0]["text"] == chats.LOCKED_ANSWER
    assert chats.history_for_model(store, [{**turn, "drew_on": []}])[0]["text"] == ANSWER


def test_a_note_written_after_reading_an_email_held_since_isnt_given_again(store, settings):
    settings.trusted_domains = "taz.com"
    _original(store, settings)
    _put(store, settings, "x1", sender="lee@taz.com", subject="Vendor form", body="Is the freight vendor set up?")
    ws = agent.Workspace(store, settings, [store.get_email("x1")], question="freight vendor balance", current_id="x1")
    agent.run_tool(ws, "search_mail", {"query": "QUOKKABODY"}, limit=4000)
    agent.run_tool(ws, "open_email", {"email": 2}, limit=4000)
    assert agent.run_tool(ws, "note", {"text": "The freight vendor wants $27,615.30 for OF-7731", "email": 1}, limit=400) == "Noted."
    again = lambda: agent.earlier_findings(agent.Workspace(store, settings, [store.get_email("x1")], question="freight vendor"), store.get_email("x1"))  # noqa: E731
    assert "27,615.30" in again()
    services.fraud_verdict(store, settings, "h1", "fraud", now=NOW)
    assert again() == ""
    _delete_in_outlook(store, settings, "h1")
    assert again() == ""


# --- Nothing leaves the computer ----------------------------------------------------------------------------------

def test_reading_new_mail_goes_straight_to_the_model(settings, monkeypatch):
    from controller_inbox.local_llm import LocalReader

    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, "http://10.9.8.7:3128")
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    client = LocalReader(settings, model="m").client
    assert not any(transport is not None for transport in client._mounts.values()), "no proxy is between it and the model"


def test_every_call_out_says_how_it_goes():
    """Each place that opens a connection of its own is one that means to leave the computer (updates, Microsoft 365, the
    page layout model), or goes past the computer's proxy: mail text isn't handed to one."""
    outside = {"updates.py", "graph.py", "table_finder.py"}
    package = Path(controller_inbox.__file__).parent
    for path in sorted(package.glob("*.py")):
        if path.name in outside:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and getattr(node.func.value, "id", "") == "httpx" and node.func.attr in {
                "Client", "AsyncClient", "get", "post", "put", "request", "stream"}:
                assert {"transport", "trust_env"} & {word.arg for word in node.keywords}, f"{path.name}:{node.lineno}"


def test_a_model_on_another_computer_is_said_to_be_there(settings, store, monkeypatch):
    from controller_inbox import doctor, local_llm

    here = local_llm.ModelStatus("on", True, model="m", base_url="http://127.0.0.1:1234/v1")
    there = local_llm.ModelStatus("on", True, model="m", base_url="http://models.example.com/v1")
    assert here.elsewhere == "" and here.where == "on this computer" and "not this computer" not in here.describe()
    assert there.elsewhere == "models.example.com" and "Mail text is sent to models.example.com, which is not this computer" in there.describe()
    settings.llm_base_url = there.base_url
    monkeypatch.setattr(local_llm, "check_model", lambda *_a, **_k: there)
    [line] = [check for check in doctor.checks(port=False, settings=settings) if check.text.startswith("Local model")]
    assert line.state == doctor.NOTE and "models.example.com, which is not this computer" in line.text
    package = Path(controller_inbox.__file__).parent
    card = (package / "static/ui/settings.js").read_text(encoding="utf-8")
    assert 'm.elsewhere ? `It is set to run at' in card


def test_a_saved_chat_page_leaves_out_what_is_held_since(store, settings):
    """Asked about while it wasn't held, then held: the page of that conversation gives none of the answer again."""
    email = process_message(RawMessage(
        id="c1", subject="Invoice 55", sender_name="Cora", sender_email="cora@cascade.example", received_at=NOW,
        body_text="Please pay $41,882.19 to our new office. The code word is MARZIPANWORD.", body_preview="Please pay", has_attachments=False, source="folder",
    ), store, settings, now=NOW)
    assert not attachments_locked(email)
    from controller_inbox.web import create_app

    settings.llm = False
    client = TestClient(create_app(settings, store), headers=PAGE)
    chat = client.post("/chats").json()["id"]
    client.post("/chat", json={"message": "What does this email say?", "chat_id": chat, "email_id": "c1"})
    assert "41,882" in client.get(f"/chats/{chat}").text
    services.fraud_verdict(store, settings, "c1", "fraud", now=NOW)
    page = client.get(f"/chats/{chat}").text
    assert "41,882" not in page and "MARZIPANWORD" not in page and chats.HELD_SINCE in page
    services.fraud_verdict(store, settings, "c1", "safe", now=NOW)
    assert "41,882" in client.get(f"/chats/{chat}").text, "and it is back after Not fraud"


def test_a_looked_up_calendar_answer_is_left_out_once_its_invitation_is_held(store, settings):
    from controller_inbox.web import create_app

    invite = (b"BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//x//y\nMETHOD:REQUEST\nBEGIN:VEVENT\nUID:z-1@x\nDTSTART:20261223T150000Z\n"
              b"DTEND:20261223T153000Z\nSUMMARY:MARZIPANCALL\nORGANIZER:mailto:cora@cascade.example\nEND:VEVENT\nEND:VCALENDAR\n")
    soon = (NOW + timedelta(days=2)).strftime("%Y%m%d").encode()
    invite = invite.replace(b"20261223", soon)
    process_message(RawMessage(
        id="c2", subject="Hello", sender_name="Cora", sender_email="cora@cascade.example", received_at=NOW, body_text="See attached.",
        body_preview="See attached.", has_attachments=True, source="folder",
        attachments=[RawAttachment(id="1", filename="invite.ics", content_type="text/calendar", size_bytes=len(invite), content=invite)],
    ), store, settings, now=NOW)
    settings.llm = False
    client = TestClient(create_app(settings, store), headers=PAGE)
    chat = client.post("/chats").json()["id"]
    client.post("/chat", json={"message": "When is my next meeting?", "chat_id": chat})
    before = client.get(f"/chats/{chat}").text
    assert "MARZIPANCALL" in before, before[:600]
    services.fraud_verdict(store, settings, "c2", "fraud", now=NOW)
    assert "MARZIPANCALL" not in client.get(f"/chats/{chat}").text
    assert "MARZIPANCALL" not in str(chats.history_for_model(store, store.chat_turns(chat)))
