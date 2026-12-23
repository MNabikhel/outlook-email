"""An email that is reported, or held, while its answer is being written: nothing more of it goes to the model. And a
held email's file added to a chat by hand is not read to it either."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from controller_inbox import agent, assistant, chats, digest, link_judge, local_llm, semantic, services, trick_shapes, vision
from controller_inbox.config import Settings
from controller_inbox.fraud import attachments_locked, record_fraud_verdict
from controller_inbox.local_llm import ToolReply
from controller_inbox.web import create_app
from helpers import PAGE
from test_fraud import NOW, _mail
from test_held_passed_on import _known, _outlook, _put as _put_to

US = "larchmontglass.example"
BODY = "Hello, the November loads are on the attached invoice. Code word QUOKKABODY. Regards, Billing"
PAPER = b"Cascade Packaging\nINVOICE CP-20931\nTotal amount due: $41,882.19\nQUOKKAFILE account ref 7781120043"


class _Answer:
    def __init__(self, status, content):
        self.status_code, self.text, self.content = status, content, content

    def json(self):
        return {"choices": [{"message": {"content": self.content, "reasoning_content": "thinking"}, "finish_reason": "length"}]}

    def raise_for_status(self):
        pass


def _put(store, settings):
    email = _mail(store, settings, "h1", subject="Invoice CP-20931", sender="billing@cascadepackaging.example", body=BODY,
                  attachments=[("CP-20931.txt", PAPER)])
    assert not attachments_locked(email)
    return email


def test_reported_while_the_model_reads_with_tools(store, settings, monkeypatch):
    _put(store, settings)
    sent = []

    def tools(_settings, messages, *_a, **_k):
        sent.append("\n".join(str(message.get("content")) for message in messages))
        if len(sent) == 1:
            record_fraud_verdict(store, settings, "h1", verdict="fraud")
            return ToolReply(content="", calls=[{"id": "1", "name": "read_file", "arguments": {"email": 1, "file": "CP-20931.txt"}}], finish="tool_calls")
        return ToolReply(content="The invoice asks for $41,882.19.", calls=[], finish="stop")

    monkeypatch.setattr(assistant, "llm_active", lambda _s: True)
    monkeypatch.setattr(assistant, "needs_more_context", lambda _s: False)
    monkeypatch.setattr(assistant, "complete_text", lambda *_a, **_k: "SQL: NONE")
    monkeypatch.setattr(assistant, "_one_pass", lambda _q: False)
    monkeypatch.setattr(assistant, "chat_with_tools", tools)
    monkeypatch.setattr(assistant, "stream_text", lambda *_a, **_k: iter(["Checked."]))
    events = list(assistant.answer_stream(store, settings, "What does the attached invoice ask for?", email_id="h1", today=NOW.date().isoformat(), focus=[]))
    assert len(sent) == 1, "no request after it was reported"
    said = "".join(event.get("text", "") for event in events if event["type"] in ("delta", "revise"))
    assert assistant.HELD_MEANWHILE in said and "41,882" not in said
    assert events[-1]["type"] == "done"


def test_a_held_email_s_file_is_not_read_to_the_model_from_the_chat(store, settings):
    _put(store, settings)
    chat = "c1"
    store.create_chat(chat)
    chats.add_file(store, settings, chat, "early.txt", "text/plain", PAPER)
    record_fraud_verdict(store, settings, "h1", verdict="fraud")
    assert chats.chat_mail(store, chat) is None and chats.file_cards(store, chat) == []
    for name in ("CP-20931.txt", "renamed.txt"):
        with pytest.raises(ValueError, match="held as possible payment fraud"):
            chats.add_file(store, settings, chat, name, "text/plain", PAPER)
    chats.add_file(store, settings, chat, "other.txt", "text/plain", b"A list of the loads delivered in November, by date and dock.")
    assert [att.filename for att in chats.chat_mail(store, chat).attachments] == ["other.txt"]


BANK = "Please note that our bank details have changed. Send the payment to account 7781120043, routing 211370545, at Quokka Harbor Bank today."


def _said(store, settings, question, email_id):
    client = TestClient(create_app(settings, store), headers=PAGE)
    chat = client.post("/chats").json()["id"]
    sent = client.post("/chat", json={"message": question, "chat_id": chat, "email_id": email_id})
    assert sent.status_code == 200
    return client, chat


def test_an_answer_about_a_forward_of_mail_already_held_is_still_there_when_reopened(store, settings):
    settings.llm = False
    settings.mailbox = f"pilar@{US}"
    _mail(store, settings, "h1", subject="New account", sender="billing@cascadepackaging.example", body=BANK, minutes=60)
    assert attachments_locked(store.get_email("h1"))
    _mail(store, settings, "f1", subject="FW: New account", sender=f"sam@{US}",
          body=f"Can you look at this one when you get a moment?\n\nFrom: billing@cascadepackaging.example\nSubject: New account\n\n{BANK}")
    client, chat = _said(store, settings, "What did Sam send me?", "f1")
    turn = client.get(f"/chats/{chat}").json()["turns"][-1]
    assert turn["text"] != chats.HELD_SINCE, turn["text"]
    assert "7781120043" not in turn["text"] and "Quokka" not in turn["text"]


def test_searching_the_chats_does_not_find_a_hidden_answer_by_its_words(store, settings):
    _put(store, settings)
    chat = "c2"
    store.create_chat(chat, title="Loads")
    store.add_chat_turn(chat, "user", "What does it say?")
    store.add_chat_turn(chat, "assistant", "The code word is QUOKKABODY.", {"mode": "model", "sources": [{"id": "h1"}]})
    client = TestClient(create_app(settings, store), headers=PAGE)
    assert [row["id"] for row in client.get("/chats?q=quokkabody").json()["chats"]] == [chat]
    record_fraud_verdict(store, settings, "h1", verdict="fraud")
    assert client.get("/chats?q=quokkabody").json()["chats"] == []
    assert [row["id"] for row in client.get("/chats?q=what does it say").json()["chats"]] == [chat]


def test_the_refusal_of_a_file_says_how_to_ask_about_a_genuine_copy(store, settings):
    _put(store, settings)
    record_fraud_verdict(store, settings, "h1", verdict="fraud")
    store.create_chat("c3")
    with pytest.raises(ValueError, match="open the email it came on and use “Ask about this file”"):
        chats.add_file(store, settings, "c3", "CP-20931.txt", "text/plain", PAPER)


def test_one_a_search_only_listed_and_a_note_on_one_just_held(store, settings):
    email = _put(store, settings)
    ws = agent.Workspace(store, settings, [], question="Anything from Cascade?")
    agent.run_tool(ws, "search_mail", {"query": "CP-20931"}, limit=2000)
    assert not ws.turned_held()
    record_fraud_verdict(store, settings, email.id, verdict="fraud")
    assert ws.turned_held(), "its subject and file name are in what the next call would send"
    assert agent.run_tool(ws, "note", {"text": "QUOKKAFILE", "email": 1}, limit=600) != "Noted." and ws.notes == []


def test_a_reply_draft_whose_email_is_held_while_it_is_written_is_not_given(store, settings, monkeypatch):
    email = _put(store, settings)

    def write(*_a, **_k):
        record_fraud_verdict(store, settings, email.id, verdict="fraud")
        return "We have your invoice and it is queued."

    monkeypatch.setattr(assistant, "llm_active", lambda _s: True)
    monkeypatch.setattr(assistant, "_write_draft", write)
    draft = assistant.draft_reply(settings, email, store=store)
    assert draft["mode"] == "safety" and draft["mailto"] == "" and "queued" not in draft["text"]


def test_a_digest_saved_while_an_email_is_held_has_none_of_its_tasks(store, settings, monkeypatch):
    email = _put(store, settings)
    render, held = digest.render_markdown, []

    def meanwhile(payload):
        if not held:
            held.append(True)
            record_fraud_verdict(store, settings, email.id, verdict="fraud")
        return render(payload)

    monkeypatch.setattr(digest, "render_markdown", meanwhile)
    made = digest.build_digest(store, as_of=NOW.date(), generated_at=NOW)
    cards = [card for key, value in made.items() if key.endswith("_actions") or key in ("due_today", "due_week", "overdue") if isinstance(value, list) for card in value]
    assert held and not any(card.get("email_id") == email.id and "Verify" not in card.get("title", "") for card in cards), cards


def test_a_saved_digest_shows_no_task_of_an_email_held_since(store, settings):
    email = _put(store, settings)
    digest.build_digest(store, as_of=NOW.date(), generated_at=NOW)
    client = TestClient(create_app(settings, store), headers=PAGE)
    assert "Code and enter invoice CP-20931" in client.get("/digest").text
    record_fraud_verdict(store, settings, email.id, verdict="fraud")
    assert "Code and enter invoice CP-20931" not in client.get("/digest").text
    assert "Code and enter invoice CP-20931" not in client.get("/api/digest").text


def test_a_saved_digest_coming_up_lists_nothing_to_do_for_one_reported_since(store, settings):
    _known(store, settings)
    body = "Invoice CP-20931 for $41,882.19 is attached, due September 26, 2026. Please pay it."
    _put_to(store, settings, "h1", subject="Invoice CP-20931", sender="billing@cascadepackaging.com", body=body, minutes=60)
    _put_to(store, settings, "f1", subject="FW: Invoice CP-20931", sender="jamie@taz.com", minutes=30,
         body="Please pay this by September 25.\n\n" + _outlook("Billing", "billing@cascadepackaging.com", "Invoice CP-20931", body))
    digest.build_digest(store, as_of=NOW.date(), generated_at=NOW)
    client = TestClient(create_app(settings, store), headers=PAGE)
    old = [task.title for one in ("h1", "f1") for task in store.get_email(one).actions]
    for one in ("h1", "f1"):
        assert any(task.title in client.get("/digest").text for task in store.get_email(one).actions), (one, old)
    record_fraud_verdict(store, settings, "h1", verdict="fraud")
    now = [task.title for one in ("h1", "f1") for task in store.get_email(one).actions]
    for page in ["/digest", f"/digest/{NOW.date()}.html", "/api/digest"]:
        said = client.get(page).text
        assert not [title for title in old if title not in now and title in said], page


def test_a_saved_digest_keeps_the_call_still_to_make(store, settings):
    _mail(store, settings, "c1", subject="Payment", sender="billing@stranger.example",
          body="We would like you to pay our invoice by ACH instead of check. Please send your bank details form by September 25.")
    digest.build_digest(store, as_of=NOW.date(), generated_at=NOW)
    titles = [task.title for task in store.get_email("c1").actions if task.source == "caution_rule"]
    client = TestClient(create_app(settings, store), headers=PAGE)
    assert titles and titles[0] in client.get("/digest").text


def test_related_mail_is_weighed_without_a_quote_held_since_it_began(store, settings, monkeypatch):
    settings.mailbox = f"pilar@{US}"
    held = _mail(store, settings, "h1", subject="Loads", sender="billing@cascadepackaging.example", body=BODY, minutes=90)
    mine = _mail(store, settings, "f1", subject="FW: Loads", sender=f"sam@{US}",
                 body=f"See below about the loads.\n\nFrom: billing@cascadepackaging.example\nSubject: Loads\n\n{BODY}", minutes=20)
    others = [_mail(store, settings, f"o{n}", subject="Loads", sender="ops@dock.example", body=f"Loads list {n} for November.", minutes=10 + n) for n in (1, 2)]
    sent = []

    def ask(_settings, a, b, **_k):
        sent.append(a.body_text + b.body_text)
        record_fraud_verdict(store, settings, held.id, verdict="fraud")
        return {"same": False, "why": ""}

    monkeypatch.setattr(link_judge, "llm_active", lambda _s: True)
    monkeypatch.setattr(link_judge, "_ask", ask)
    monkeypatch.setattr(link_judge, "_wait_for", lambda *_a: None)
    monkeypatch.setattr(link_judge, "check_model", lambda *_a, **_k: type("S", (), {"model": "m"})())
    monkeypatch.setattr(link_judge, "candidates", lambda *_a, **_k: others)
    link_judge.judge(store, settings, mine)
    assert len(sent) == 2 and "QUOKKABODY" in sent[0] and "QUOKKABODY" not in sent[1]


@pytest.mark.parametrize("first", [_Answer(500, "busy"), _Answer(200, "")])
def test_a_retry_sends_nothing_once_the_mail_is_held(monkeypatch, first):
    held, sent = [False], []

    def post(*_args, **_kwargs):
        sent.append(1)
        held[0] = True
        return first

    monkeypatch.setattr(local_llm, "_model_http", lambda _name: post)
    monkeypatch.setattr(local_llm, "_chat_plan", lambda *_a, **_k: ("m", "low", 100))
    with pytest.raises(local_llm.HeldSince):
        local_llm.complete_text(Settings(llm=True, llm_model="m"), [{"role": "user", "content": "x"}], held=lambda: held[0])
    assert len(sent) == 1


def test_the_index_retry_sends_nothing_once_more_mail_is_held(monkeypatch):
    held, sent = [False], []

    def embed(_settings, texts, **_kwargs):
        sent.append(texts)
        held[0] = True
        return None

    monkeypatch.setattr(semantic, "embed", embed)
    monkeypatch.setattr(semantic, "_embed", embed)
    semantic._each(Settings(), ["a", "b"], held=lambda: held[0])
    assert len(sent) == 1


def test_an_old_page_cannot_confirm_a_code_on_a_held_email(store, settings):
    _known(store, settings)
    _put_to(store, settings, "h1", subject="Invoice CP-20931", sender="billing@cascadepackaging.com", minutes=60,
            body="Invoice CP-20931 for $41,882.19 is attached, due September 26, 2026. Please pay it.")
    record_fraud_verdict(store, settings, "h1", verdict="fraud")
    client = TestClient(create_app(settings, store), headers=PAGE)
    reply = client.post("/inbox/h1/coding/confirm", data={"shown": ["7000.100"]}, follow_redirects=False)
    assert "coding-confirmed" not in reply.headers.get("location", "")
    with pytest.raises(services.Invalid):
        services.code_invoice(store, settings, "h1", ["7000.100"])


@pytest.mark.parametrize("body", [
    "Before your next payment please call our new finance line; we'll give you the new account over the phone.",
    "The account on invoice NF-2301 has changed; reply to confirm receipt and we will send the new coordinates.",
])
def test_an_account_kept_back_until_you_answer_is_warned_of(body):
    assert trick_shapes.another_account(body)


@pytest.mark.parametrize("body", [
    "Reply and we will send the new portal login instructions.",
    "We will send the new account manager's details on Monday.",
    "We'll send the new customer account number with your next statement.",
    "Please call our new finance team number before paying, about the credit.",
])
def test_other_things_to_come_are_not(body):
    assert not trick_shapes.another_account(body)


@pytest.mark.parametrize("sender", ["billing@cascadepackaging.com", "ar@cascadepackaging.com"])
def test_a_later_email_with_a_held_emails_file_is_cautioned_not_held(store, settings, sender):
    _known(store, settings)
    files = [("CP-1.txt", b"Cascade Packaging\nINVOICE CP-1\nTotal due: $90.00")]
    _put_to(store, settings, "h1", subject="Invoice CP-1", sender="billing@cascadepackaging.com", body="Invoice attached.", files=files, minutes=90)
    record_fraud_verdict(store, settings, "h1", verdict="fraud")
    again = _put_to(store, settings, "a1", subject="Invoice CP-1 again", sender=sender, body="Invoice attached again.", files=files, minutes=10)
    assert "payment_caution" in again.flags and "fraud_risk" not in again.flags
    record_fraud_verdict(store, settings, "h1", verdict="safe")
    assert "payment_caution" not in store.get_email("a1").flags


def test_reading_a_page_again_sends_nothing_once_the_mail_is_held(store, settings, monkeypatch):
    _known(store, settings)
    email = _put_to(store, settings, "p1", subject="Scan", sender="billing@cascadepackaging.com", body="See attached.",
                    files=[("page.png", b"not really a picture")], minutes=30)
    sent = []

    def transcribe(*_args, **_kwargs):
        local_llm._not_held()  # as every send does, the second try of a page included
        sent.append(1)
        record_fraud_verdict(store, settings, "p1", verdict="fraud")
        local_llm._not_held()
        sent.append(2)
        return "read"

    reader = vision.reader_for("qwen2-vl")
    monkeypatch.setattr(vision, "reading_model", lambda _s: "qwen2-vl")
    monkeypatch.setattr(vision, "reader_for", lambda _m: reader)
    monkeypatch.setattr(vision, "load_for_reading", lambda *_a: "")
    monkeypatch.setattr(vision, "render", lambda *_a, **_k: b"png")
    monkeypatch.setattr(vision, "same_file", lambda *_a: True)
    monkeypatch.setattr(vision, "transcribe", transcribe)
    result = vision.read_pages(store, settings, email, email.attachments[0], b"not really a picture", [1])
    assert sent == [1] and result.held and not result.failed


@pytest.mark.parametrize("subject,body", [
    ("New remittance address effective October 1", "Hi Pat,\n\nPlease note our lockbox is moving. Effective October 1, mail checks to Ostrander Steel Supply, PO Box 30118, Chicago IL 60630. Our bank account for ACH is not changing."),
    ("Remittance address update", "Our office moved. New mailing address for payments: 48 Foundry Road, Suite 2, Dayton OH 45402. Please update your vendor file. No change to bank information."),
    ("New lockbox for Hollis Electric", "Beginning next month please send checks to our new lockbox: Hollis Electric Inc, Lockbox 4492, PO Box 850001, Philadelphia PA 19178. Thank you!"),
    ("Ostrander is now part of Meridian Metals", "Nothing changes until January 1: keep paying open invoices as usual. After that, Meridian will send new remittance instructions, which you should verify by phone."),
])
def test_a_move_that_gives_no_account_is_cautioned_not_held(store, settings, subject, body):
    email = _mail(store, settings, "m1", subject=subject, sender="ar@ostrandersteel.example", body=body)
    assert "fraud_risk" not in email.flags and "payment_caution" in email.flags


def test_a_move_of_the_bank_account_is_still_held(store, settings):
    email = _mail(store, settings, "m2", subject="New remittance address", sender="ar@ostrandersteel.example",
                  body="We have changed banks. Please send ACH payments to our new bank account and mail checks to PO Box 30118.")
    assert "fraud_risk" in email.flags


def test_vouchers_whose_back_numbers_are_wanted_are_gift_cards(store, settings):
    email = _mail(store, settings, "g1", subject="Quick one", sender="boss.name@gmail.com",
                  body="Morning, could you grab vouchers for the offsite winners, 6 x $200, and send me the numbers on the back once bought?")
    assert "fraud_risk" in email.flags or "payment_caution" in email.flags


def test_a_known_name_with_a_word_added_is_still_seen_after_a_few_polite_emails(store, settings):
    for n in range(6):
        _mail(store, settings, f"k{n}", subject="Loads", sender="ar@larkmeadfreight.example", body="The loads went out.", minutes=9000 - n)
    for n in range(3):
        _mail(store, settings, f"p{n}", subject="Hello", sender="ian@larkmeadfreight-inc.example", body="Good to be in touch.", minutes=600 - n)
    email = _mail(store, settings, "a1", subject="Re: Hello", sender="ian@larkmeadfreight-inc.example",
                  body="When you pay it, could you use Larkmead Credit, account 30481402, routing 011401533?")
    assert "fraud_risk" in email.flags or "payment_caution" in email.flags
