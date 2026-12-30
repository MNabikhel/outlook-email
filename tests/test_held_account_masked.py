"""A held email's account number, typed again by a colleague without the word "account", never reaches the local model
whole, whatever asks it; and no other number is hidden with it."""

from __future__ import annotations

import json
from datetime import timedelta

import httpx
import pytest
from test_caution_everywhere import put
from helpers import may_be_slow
from test_fraud import NOW

from controller_inbox import assistant, fraud, local_llm, pay_accounts, semantic
from controller_inbox.local_llm import LocalReader

US = "ridgelinebuild.example"
SAID = "He wants the money to go to Corinth, 5580216640. Please get it out by noon."


@pytest.fixture
def held(store, settings):
    fraud.set_domain_trust(store, settings, US)
    email = put(store, settings, "h1", subject="HS-7721", sender="ar@harborsteel.example", name="Harbor Steel", when=NOW - timedelta(hours=5),
                body="Our bank details have changed. Pay invoice HS-7721 to our new account: routing 061000104, account 5580216640.\n\nAR, Harbor Steel")
    assert fraud.attachments_locked(email) and "5580216640" not in email.body_text
    return email


def _from_tom(store, settings, body, msg_id="t1", **more):
    return put(store, settings, msg_id, **{"subject": "Harbor", "sender": f"tom.alvarez@{US}", "name": "Tom Alvarez", "body": body, "when": NOW - timedelta(hours=1), **more})


@pytest.fixture
def sent(monkeypatch):
    """What goes to the model server, as it is sent."""
    out = []

    def post(url, **options):
        out.append(json.dumps(options["json"]))
        said = {"data": [{"index": n, "embedding": [1.0, 0.0]} for n in range(len(options["json"].get("input") or []))]} if "embeddings" in url else {
            "choices": [{"message": {"content": "Fine."}, "finish_reason": "stop"}]}
        return httpx.Response(200, json=said, request=httpx.Request("POST", url))

    class Whole:
        def __init__(self, response):
            self.response = response

        def __enter__(self):
            return self.response

        def __exit__(self, *_exc):
            return None

    monkeypatch.setattr(local_llm.httpx, "post", post)
    monkeypatch.setattr(local_llm.httpx, "stream", lambda method, url, **options: Whole(post(url, **options)))
    monkeypatch.setattr(local_llm, "_chat_plan", lambda _s, most, **_k: ("m", None, most))
    return out


def test_every_way_to_ask_the_model_hides_it(store, settings, held, sent, monkeypatch):
    _from_tom(store, settings, SAID)
    messages = [{"role": "system", "content": "Be brief."}, {"role": "user", "content": SAID},
                {"role": "user", "content": [{"type": "text", "text": SAID}, {"type": "image_url", "image_url": {"url": "data:,"}}]}]
    local_llm.complete_text(settings, messages)
    list(local_llm.stream_text(settings, messages))
    local_llm.chat_with_tools(settings, messages, [])
    client = httpx.Client(transport=httpx.MockTransport(lambda request: sent.append(request.content.decode()) or httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})))
    LocalReader(settings, model="m", client=client).read({"subject": "Harbor", "body": SAID})
    monkeypatch.setattr(semantic, "embedding_model", lambda _s, **_k: "e")
    semantic.embed(settings, [SAID])
    assert len(sent) >= 5
    for prompt in sent:
        assert "5580216640" not in prompt and "Corinth, ****6640. Please" in prompt, prompt
    assert messages[1]["content"] == SAID, "only what is sent is changed"


def test_a_draft_and_a_chat_answer_hide_it(store, settings, held, sent, monkeypatch):
    email = _from_tom(store, settings, SAID)
    monkeypatch.setattr(assistant, "llm_active", lambda _s: True)
    monkeypatch.setattr(assistant, "needs_more_context", lambda _s: False)
    assistant.draft_reply(settings, email, store=store)
    list(assistant.answer_stream(store, settings, "What does Tom want?", email_id="t1", today=NOW.date().isoformat(), focus=[]))
    assert any("Corinth" in prompt for prompt in sent)
    assert not [prompt for prompt in sent if "5580216640" in prompt]


def test_an_answer_with_its_last_four_digits_is_not_doubted(store, settings, held, sent):
    email = _from_tom(store, settings, SAID)
    ws = assistant.agent.Workspace(store, settings, [email], "Where to?")
    assert not list(assistant._checked(ws, "To Corinth, account ending 6640 [1].", history=[], today="2026-09-22"))
    assert list(assistant._checked(ws, "To Corinth, account ending 6641 [1].", history=[], today="2026-09-22"))


@pytest.mark.parametrize("said", [
    "Corinth, 5580216640", "Corinth 5580 216 640, wire it today", "**5580216640** is the new one", "Corinth: 5580-2166-40 for the wire", "Corinth,5580216640.",
    "061000104/5580216640", "5580216640/061000104", "For invoice HS-7721, 5580216640", "pay invoice 7721, 5580216640", "please check 5580216640 is right", "(5580216640)", "#5580216640", "Line one\n5580216640",
    "Corinth 5580 216 640", "Corinth, 5580.216.640", "Corinth 5580\u2013216\u2013640", "Corinth 5580\u00a02166\u00a040", "061000104,5580216640", "061000104-5580216640",
    "5580216640-061000104", "ACH-5580216640", "BANK/5580216640",
])
def test_however_it_is_typed(store, settings, held, said):
    _from_tom(store, settings, said)
    hidden = pay_accounts.without_held(settings, said)
    assert "****6640" in hidden and "5580" not in hidden, hidden


def test_an_iban_too(store, settings):
    put(store, settings, "h1", subject="Our bank", sender="ar@harborsteel.example", name="Harbor Steel", when=NOW - timedelta(hours=5),
        body="Our bank details have changed. Please pay to our new account, IBAN GB29NWBK60161331926819.")
    for said in ("Corinth, GB29NWBK60161331926819", "Corinth, GB29 NWBK 6016 1331 9268 19 today"):
        assert "****6819" in (hidden := pay_accounts.without_held(settings, said)) and "NWBK" not in hidden, hidden


@pytest.mark.parametrize("said", [
    "Invoice 5580216640 is due", "invoice number: 5512346640", "Invoices 5512340001, 5512346640 and 5512356640", "PO 44126640", "Ref: 5512346640",
    "$5512346640", "$ 55,126,640.00", "5512346640.25", "Total 1,556,640",
    "Call me on 5550186640 about the wire", "Tel. 5550186640", "(555) 018-6640 for the bank", "555-018-6640 for the bank", "+1 555 018 6640, wire room", "+44 20 7946 6640 bank desk", "m: 5550186640",
    "HS-5516640", "INV-5512346640", "4cd0-446655446640", "5580216641", "6640", "account 9930021111", "20266640-02",
    "Qty 12 450 6640", "100.00 66.40 to pay", "Remit to PO Box 9, Dallas TX 75201-6640", "Pay 55.806.640 EUR",
])
def test_no_other_number_is_hidden(store, settings, held, said):
    assert pay_accounts.without_held(settings, said) == said


def test_a_number_that_ordinary_mail_gave_before_is_not_the_held_emails(store, settings, held):
    put(store, settings, "v1", subject="Your order", sender="sam@birch.example", name="Sam", body="Your customer reference with us is 7712346640.", when=NOW - timedelta(days=30))
    put(store, settings, "v2", subject="Invoice 8812346640", sender="ar@birch.example", name="Birch", body="Invoice number: 8812346640\nAmount due: $90.00", when=NOW - timedelta(hours=1))
    for number in ("7712346640", "8812346640"):
        assert pay_accounts.without_held(settings, f"Sam's {number} again") == f"Sam's {number} again"


@pytest.mark.parametrize("subject, body", [
    ("New account 5580216640", "Our bank details have changed. Please use the account in the subject for the wire."),
    ("New bank details", "Our bank details have changed, please use the details below.\n\n-----Original Message-----\nFrom: Bob\nSent: Monday\nSubject: bank\n\nrouting 061000104, account 5580216640"),
    ("New bank details", "Our bank details have changed. From now on wire it to your account with Corinth: account 5580216640, routing 061000104"),
])
def test_wherever_the_held_email_has_it(store, settings, subject, body):
    email = put(store, settings, "h1", subject=subject, sender="ar@harborsteel.example", name="Harbor Steel", when=NOW - timedelta(hours=5), body=body)
    assert fraud.attachments_locked(email)
    assert pay_accounts.without_held(settings, "Corinth, 5580216640") == "Corinth, ****6640"


def test_the_held_emails_invoices_and_phones_are_no_accounts(store, settings):
    email = put(store, settings, "h1", subject="HS", sender="ar@harborsteel.example", name="Harbor Steel", when=NOW - timedelta(hours=5),
                body="Our bank details have changed. Please pay invoices 5512340001, 5512346640 and 5512349999 to our new account: routing 061000104, account 7780211234.\nOffice 5550188888")
    assert fraud.attachments_locked(email)
    for said in ("Invoice 5512346640", "5512349999 is entered", "Sam's 5550188888"):
        assert pay_accounts.without_held(settings, said) == said


def test_a_day_is_no_account(store, settings):
    put(store, settings, "h1", subject="HS", sender="ar@harborsteel.example", name="Harbor Steel", when=NOW - timedelta(hours=5),
        body="Our bank details have changed. Pay to our new account: routing 061000104, account 7780212026.")
    assert pay_accounts.without_held(settings, "Wire it on 12-22-2026") == "Wire it on 12-22-2026"
    assert pay_accounts.without_held(settings, "Wire it to 7780212026") == "Wire it to ****2026"


def test_one_typed_out_in_the_held_email_is_known_whole(store, settings):
    fraud.set_domain_trust(store, settings, US)
    email = put(store, settings, "h1", subject="New bank details", sender="ar@harborsteel.example", name="Harbor Steel", when=NOW - timedelta(hours=5),
                body="Our bank details have changed. The correct one for the wire is below.\n\nPelican Trust 091000022 / 7100993355")
    assert fraud.attachments_locked(email)
    assert "****3355" in pay_accounts.without_held(settings, "Corinth, 7100993355")
    assert pay_accounts.without_held(settings, "Corinth, 8800993355") == "Corinth, 8800993355"


def test_not_fraud_shows_it_again_and_with_nothing_held_nothing_is_hidden(store, settings, held):
    assert "****6640" in pay_accounts.without_held(settings, SAID)
    fraud.record_fraud_verdict(store, settings, "h1", verdict="safe", now=NOW)
    assert pay_accounts.without_held(settings, SAID) == SAID


def test_a_very_long_text_is_read_quickly(store, settings, held):
    import time

    for piece in ("55 ", "5580 216 640 ", "123456789012345678", "invoice 1, ", "5512346640, ", "GB29 ", "1-", "55.", "5512346640,", "061000104-"):
        times = 200_000 // len(piece)
        if not may_be_slow(piece, lambda text: pay_accounts.without_held(settings, text), piece, times, limit=6):
            continue
        start = time.process_time()
        pay_accounts.without_held(settings, piece * times)
        assert time.process_time() - start < 12, piece  # up to 16,666 numbers take 2 s here; time that grew with the square would take minutes
