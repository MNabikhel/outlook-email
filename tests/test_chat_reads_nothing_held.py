"""What the chat reads of held mail that another email carries, of files that aren't checked for payment fraud yet, and what
it keeps of an answer once an email it quoted is held: with no model and with one. All mail here is invented."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from controller_inbox import assistant, chats, fraud, link_judge, outlook_sync, pay_run, services
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.web import create_app
from helpers import PAGE

TODAY = date(2026, 9, 22)
NOW = datetime(2026, 9, 22, 13, tzinfo=timezone.utc)
LETTER = """Hello Pat,

Please find invoice ZQX-77410 for $48,613.27, for the Marzipan conveyor belts fitted in September. Due September 28, 2026.
Our bank details have changed, please pay to account 7781120043, routing 211370545.

Regards,
Oriel Vantongeren
Cascade Packaging"""
PAPER = b"""Cascade Packaging Inc
INVOICE ZQX-77410
Description: Marzipan conveyor belts
Due date: September 28, 2026
Total amount due: $48,613.27
Please pay to our new account 7781120043, routing 211370545, at Obsidian Harbor Bank"""
ITS_WORDS = ("48,613", "September 28", "Sep 28", "0043", "0545", "Obsidian", "conveyor", "Marzipan.txt")
VENDOR = {"sender": "billing@cascadepackaging.com", "name": "Cascade Packaging"}


def put(store, settings, one, subject, body, *, sender, name, minutes, files=(), answers=""):
    return process_message(
        RawMessage(
            id=one, subject=subject, sender_name=name, sender_email=sender, received_at=NOW - timedelta(minutes=minutes), body_text=body, body_preview=body[:200],
            has_attachments=bool(files), internet_message_id=f"<{one}@x>", source="folder",
            attachments=[RawAttachment(id=str(n), filename=file, content_type="text/plain", size_bytes=len(data), content=data) for n, (file, data) in enumerate(files)],
            threading={"to": ["pat@taz.com"], **({"in_reply_to": f"<{answers}@x>", "references": [f"<{answers}@x>"]} if answers else {})},
        ), store, settings, now=NOW)


@pytest.fixture
def desk(store, settings, monkeypatch):
    monkeypatch.setattr(services, "board_day", lambda *_a, **_k: TODAY)
    put(store, settings, "k0", "Lunch", "Are you in on Thursday?", sender="jamie@taz.com", name="Jamie Ortiz", minutes=90_000)
    store.client = TestClient(create_app(settings, store), headers=PAGE)
    return store


@pytest.fixture
def forward(desk, settings):
    """A vendor's bank change, held, and a colleague's forward of it with the same file."""
    paper = [("ZQX-77410 Marzipan.txt", PAPER)]
    held = put(desk, settings, "H", "Invoice ZQX-77410 Marzipan", LETTER, **VENDOR, minutes=1800, files=paper)
    assert fraud.attachments_locked(held)
    quoted = f"From: Cascade Billing <billing@cascadepackaging.com>\nSent: Monday, September 21, 2026 7:00 AM\nTo: Pat <pat@taz.com>\nSubject: Invoice ZQX-77410 Marzipan\n\n{LETTER}"
    passed_on = put(desk, settings, "F", "FW: Invoice ZQX-77410 Marzipan", f"Pat, please pay this one with Tuesday's run.\n\nJamie\n\n{quoted}",
                    sender="jamie@taz.com", name="Jamie Ortiz", minutes=900, files=paper, answers="H")
    assert "carries_held_mail" in passed_on.flags and not fraud.attachments_locked(passed_on)
    return desk


def ask(desk, question, chat="", email=""):
    """The answer's words, and its events."""
    answer = desk.client.post("/chat", json={"message": question, "chat_id": chat, "email_id": email})
    events = [json.loads(line) for line in answer.text.splitlines() if line.strip()]
    return "".join(event.get("text", "") for event in events if event["type"] == "delta"), events


@pytest.fixture
def model(monkeypatch):
    """A stand-in model that keeps every prompt it is given."""
    asked = []

    def stream(_settings, messages, **_more):
        asked.append("\n".join(str(message.get("content")) for message in messages))
        yield "It is fine [1]."

    def no_tools(*said, **_more):
        asked.append(json.dumps([str(one) for one in said[1:]]))
        raise assistant.ToolsUnsupported("no tools")

    def whole(*said, **_more):
        asked.append(json.dumps([str(one) for one in said[1:]]))
        return "SQL: NONE"

    monkeypatch.setattr(assistant, "llm_active", lambda _settings: True)
    monkeypatch.setattr(assistant, "needs_more_context", lambda _settings: False)
    monkeypatch.setattr(assistant, "stream_text", stream)
    monkeypatch.setattr(assistant, "complete_text", whole)
    monkeypatch.setattr(assistant, "chat_with_tools", no_tools)
    return asked


@pytest.mark.parametrize("email, question", [
    ("F", "how much is it?"), ("F", "what does the attachment say?"), ("F", "summarize this email and its attachments"), ("F", "when is it due?"), ("F", "what is the routing number?"),
    ("", "how much is invoice ZQX-77410?"), ("", "when is ZQX-77410 due?"), ("", "what does the attachment ZQX-77410 say?"),
])
def test_a_held_file_a_colleague_passes_on_is_not_read_out(forward, email, question):
    said, _events = ask(forward, question, email=email)
    assert not [word for word in ITS_WORDS if word in said], said
    assert "FW: Invoice ZQX-77410" in said and "not read here: from an email held as possible payment fraud" in said


def test_nor_when_the_model_sends_no_answer(forward, model, monkeypatch):
    """The look-up that takes its place."""
    def silent(*_a, **_k):
        raise assistant.LLMError("no answer")
        yield ""

    monkeypatch.setattr(assistant, "stream_text", silent)
    said, _events = ask(forward, "how much is invoice ZQX-77410?")
    assert "straight lookup" in said and not [word for word in ITS_WORDS if word in said], said


def test_what_files_came_in_does_not_name_a_held_file(forward):
    said, _events = ask(forward, "what files came in this week?")
    assert "FW: Invoice ZQX-77410" in said and "held file 1.txt" in said and "Marzipan.txt" not in said


def reading(store, email):
    """A reading of Outlook that brought ``email`` and isn't through."""
    store.set_state(outlook_sync.READING_KEY, json.dumps({"began": email.created_at, "unsorted": True, "total": 40, "rest": True}))


@pytest.mark.parametrize("email, question", [("N", "what does the attachment say?"), ("N", "summarize this email and its attachments"), ("", "how much is NV-3301?"), ("", "quokka")])
def test_a_file_not_checked_yet_is_not_read_out(desk, settings, email, question):
    new = put(desk, settings, "N", "Invoice NV-3301", "Pat, invoice NV-3301 is attached.", sender="ar@nova.example", name="Nova Paper", minutes=60,
              files=[("NV-3301.txt", b"Nova Paper\nINVOICE NV-3301\nFor the quokka shelves\nDue date: September 28, 2026\nTotal amount due: $912.40")])
    assert "quokka shelves" in ask(desk, question, email=email)[0].lower() or question == "how much is NV-3301?"
    reading(desk, new)
    assert desk.client.get("/api/mail/N/files/1").status_code == 403
    said, _events = ask(desk, question, email=email)
    assert "shelves" not in said and "Due date:" not in said, said
    assert "NV-3301.txt: not read here until it is checked for payment fraud" in said
    desk.set_state(outlook_sync.READING_KEY, "")
    assert "not read here" not in ask(desk, question, email=email)[0]


@pytest.fixture
def run(desk, settings):
    """A payment run of two bills, one of them far above that vendor's earlier ones, and what colleagues wrote of them."""
    for n, (days, amount) in enumerate([(150, "4,100.00"), (120, "4,150.00"), (90, "4,090.00"), (60, "4,120.00"), (35, "4,140.00")]):
        came = TODAY - timedelta(days=days)
        put(desk, settings, f"old{n}", f"Invoice CP-100{n}", f"Invoice number: CP-100{n}\nInvoice date: {came:%m/%d/%Y}\nAmount due: ${amount}\nDue date: {came + timedelta(days=30):%m/%d/%Y}", **VENDOR, minutes=days * 1440)
        if n < 4:
            desk.set_done(f"old{n}", True)
    put(desk, settings, "SMALL", "Invoice HP-1", "Invoice number: HP-1\nAmount due: $100.00\nDue date: 09/25/2026", sender="ap@harbor.example", name="Harbor Steel", minutes=3000)
    put(desk, settings, "BIG", "Invoice CP-1009", "Invoice number: CP-1009\nInvoice date: 09/20/2026\nAmount due: $9,777.00\nDue date: 09/26/2026", **VENDOR, minutes=2000)
    rows = {row["invoice"]: row for group in pay_run.choices(desk, settings, TODAY)["groups"] for row in group["bills"]}
    pay_run.save(desk, settings, TODAY, [rows["HP-1"], rows["CP-1009"]])
    put(desk, settings, "LEE", "Harbor invoice HP-1", "Please hold invoice HP-1 until the Marzipan belts are signed off.", sender="lee@taz.com", name="Lee Moss", minutes=300)
    return desk


ONE, ALL, MONTH, NOTE = "what is in payment run 1?", "payment runs", "what's left for month-end?", "write me a note on what's open for month-end"


@pytest.mark.parametrize("held, question, words", [
    ("LEE", ONE, "Marzipan"), ("old2", ONE, "$4,090.00"), ("old1", ONE, "$4,150.00"), ("BIG", ONE, "$9,777.00"),
    ("BIG", ALL, "$9,777.00"), ("BIG", "payment run 7", "$9,777.00"), ("SMALL", "is HP-1 in a payment run?", "HP-1 is in payment run 1"),
    ("LEE", MONTH, "Marzipan"), ("LEE", NOTE, "Marzipan"), ("SMALL", NOTE, "Harbor Steel"),
])
def test_an_answer_goes_once_an_email_it_drew_on_is_held(run, settings, held, question, words):
    said, events = ask(run, question)
    assert words in said, said
    chat = events[0]["id"]
    services.fraud_verdict(run, settings, "k0", "fraud", now=NOW)  # one it has nothing of
    assert words in run.client.get(f"/chats/{chat}").json()["turns"][-1]["text"]
    services.fraud_verdict(run, settings, held, "fraud", now=NOW)
    turns = run.client.get(f"/chats/{chat}").json()["turns"]
    assert words not in turns[-1]["text"] and chats.HELD_SINCE in turns[-1]["text"]
    assert words not in json.dumps(chats.history_for_model(run, run.chat_turns(chat)))


def test_a_paid_run_says_nothing_of_an_earlier_bill_held_since(run, settings):
    """What the run says of a bill's usual amount goes from its page and its answer, as a colleague's words do."""
    services.fraud_verdict(run, settings, "LEE", "fraud", now=NOW)
    pay_run.mark_paid(run, settings, TODAY, 1, pay_run.view(run, settings, TODAY, 1)["seen"])
    said, events = ask(run, ONE)
    assert "marked paid" in said and "$4,090.00" in said
    services.fraud_verdict(run, settings, "old2", "fraud", now=NOW)
    assert "$4,090.00" not in run.client.get(f"/chats/{events[0]['id']}").json()["turns"][-1]["text"]
    assert "$4,090.00" not in ask(run, ONE)[0] and "$4,090.00" not in run.client.get("/pay-run/1").text


@pytest.mark.parametrize("question", ["what files came in this week?", "what came in yesterday?", "what's new since yesterday"])
@pytest.mark.parametrize("email", ["", "F", "H"])
def test_the_model_is_not_told_a_held_subject_or_file_name_through_a_forward(forward, model, question, email):
    ask(forward, question, email=email)
    assert model and any("CloseDesk's own list:" in prompt for prompt in model)
    for prompt in model:
        assert not [word for word in ("ZQX-77410", "Marzipan", "48,613", "Cascade", "Vantongeren") if word in prompt], prompt
    assert any("Jamie Ortiz" in prompt and "A reply or forward of an email held as possible payment fraud" in prompt for prompt in model)


def test_nor_by_the_look_up_that_stood_in_for_its_answer(forward, model, monkeypatch):
    """The answer is kept, and goes to the model with the next question."""
    working = assistant.stream_text

    def silent(*_a, **_k):
        raise assistant.LLMError("no answer")
        yield ""

    monkeypatch.setattr(assistant, "stream_text", silent)
    said, events = ask(forward, "what came in yesterday?")
    assert "straight lookup" in said
    monkeypatch.setattr(assistant, "stream_text", working)
    model.clear()
    ask(forward, "anything about lunch?", chat=events[0]["id"])
    assert model and not [prompt for prompt in model if "ZQX-77410" in prompt or "Marzipan" in prompt]


# A reply with nothing quoted has the held email's subject, and what that says ----------------------------------------------

SUBJECT = "Invoice ZQX-77410 Marzipan $48,613.27 due September 28"


@pytest.fixture
def answered(desk, settings):
    """A held email whose subject gives its amount and day, and a colleague's reply to it with nothing quoted."""
    put(desk, settings, "H", SUBJECT, LETTER, **VENDOR, minutes=1800)
    put(desk, settings, "R", f"[EXTERNAL] RE: {SUBJECT}", "Can you reply today?\n\nDana", sender="dana@taz.com", name="Dana Reed", minutes=600, answers="H")
    services.write_digest(desk, settings, TODAY, NOW)
    return desk


@pytest.mark.parametrize("email", ["", "R"])
@pytest.mark.parametrize("question", ["what's urgent today?", "what did Dana send this week?", "what does Dana want?", "what is due by October 1?", "emails over $5,000", "what came in this week over $5,000?"])
def test_the_model_is_not_told_a_held_subject_by_a_reply(answered, model, question, email):
    ask(answered, question, email=email)
    assert model
    for prompt in model:
        assert not [word for word in ("ZQX-77410", "Marzipan", "48,613", "September 28") if word in prompt], prompt


@pytest.mark.parametrize("question", ["emails over $5,000", "what came in this week over $5,000?", "what is due next week?"])
def test_the_amount_and_the_day_in_a_held_subject_are_not_the_replys(answered, question):
    said, _events = ask(answered, question)
    assert "Dana Reed" not in said and "48,613" not in said, said
    assert "This is due next week:" not in said and "[EXTERNAL]" in ask(answered, "what did Dana send this week?")[0]


def test_an_answer_that_gave_a_held_subject_is_not_given_to_the_model_again(answered, model, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(assistant, "llm_active", lambda _settings: False)
        said, events = ask(answered, "what did Dana send this week?")
    assert "ZQX-77410" in said
    ask(answered, "anything about lunch?", chat=events[0]["id"])
    assert model and not [prompt for prompt in model if "ZQX-77410" in prompt]
    ask(answered, "what does Dana want?", chat=events[0]["id"])  # one that wasn't told it may be given again
    assert not [prompt for prompt in model if "ZQX-77410" in prompt]
    assert chats.history_for_model(answered, answered.chat_turns(events[0]["id"]))[-1]["text"] != chats.LOCKED_ANSWER


def test_nor_do_two_emails_compared_share_its_words(answered, settings):
    reply = fraud.as_model_reads(answered, answered.get_email("R"))
    other = put(answered, settings, "S", "Marzipan ZQX-77410", "Where are the belts?", sender="kim@taz.com", name="Kim Yao", minutes=60)
    assert "ZQX-77410" not in link_judge.shown(reply) and not link_judge.shared(reply, other)


@pytest.mark.parametrize("before, subject, answers", [(True, "PO 4410 delivery", "H"), (False, "Invoice", "")])
def test_a_subject_that_is_not_the_held_emails_own_is_still_said(desk, settings, model, before, subject, answers):
    """The conversation had it before the held email came, or it is only a word that another email has too."""
    if before:
        put(desk, settings, "P", subject, "Delivery is on Thursday at nine.", **VENDOR, minutes=4000)
    put(desk, settings, "H", f"RE: {subject}" if before else subject, LETTER, **VENDOR, minutes=1800, answers="P" if before else "")
    assert fraud.attachments_locked(desk.get_email("H"))
    put(desk, settings, "R", f"RE: {subject}", "Can you reply today?\n\nDana", sender="dana@taz.com", name="Dana Reed", minutes=600, answers=answers)
    ask(desk, "what does Dana want?", email="R")
    assert any(f"RE: {subject}" in prompt for prompt in model)


def test_a_forward_you_mark_as_fraud_while_the_model_reads_it_takes_its_answer_back(forward, settings, model, monkeypatch):
    """In another window. The model was given it without the held email, but its own words are held now too."""
    def stream(_settings, _messages, **_more):
        yield "Jamie wants it paid "
        services.fraud_verdict(forward, settings, "F", "fraud", now=NOW)
        yield "with the Tuesday run [1]."

    monkeypatch.setattr(assistant, "stream_text", stream)
    said, events = ask(forward, "what does Jamie want?", email="F")
    assert assistant.HELD_MEANWHILE in [event.get("text") for event in events], events


@pytest.mark.parametrize("held, question, words", [("LEE", ONE, "Marzipan"), ("old2", ONE, "$4,090.00"), ("BIG", ALL, "$9,777.00"), ("LEE", NOTE, "Marzipan"), ("SMALL", NOTE, "Harbor Steel")])
def test_an_answer_kept_by_an_earlier_version_goes_too(run, settings, held, question, words):
    """It kept only the emails it named. An answer that names nothing of the held email stays."""
    said, _events = ask(run, question)
    assert words in said or question == ALL, said
    old = {"sources": [], "mode": "lookup", "applied": None, "drew_on": []}
    for chat, text in (("aaaaaaaaaaaa", said if question != ALL else said + " The largest is Cascade Packaging's, $9,777.00."), ("bbbbbbbbbbbb", "Nothing is put away until later.")):
        run.create_chat(chat)
        run.add_chat_turn(chat, "user", question, {"email_id": ""})
        run.add_chat_turn(chat, "assistant", text, old)
    services.fraud_verdict(run, settings, held, "fraud", now=NOW)
    turn = run.client.get("/chats/aaaaaaaaaaaa").json()["turns"][-1]
    assert words not in turn["text"] and chats.HELD_SINCE in turn["text"]
    assert words not in json.dumps(chats.history_for_model(run, run.chat_turns("aaaaaaaaaaaa")))
    assert run.client.get("/chats/bbbbbbbbbbbb").json()["turns"][-1]["text"] == "Nothing is put away until later."
