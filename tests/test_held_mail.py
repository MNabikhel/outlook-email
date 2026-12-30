"""Mail held as possible payment fraud is not interacted with: the model never reads it (its text no more than its
files, whether asked about on screen, found by a search, opened by the model or read overnight), and it doesn't
open in a mail app or download, where its links and files would work. Marking it safe undoes all of that."""

from __future__ import annotations

import html
import re

import pytest
from fastapi.testclient import TestClient

from controller_inbox import agent, assistant, documents, overnight
from controller_inbox.fraud import attachments_locked, record_fraud_verdict
from helpers import PAGE

HELD = "demo-bec-wire"
SAYS = ("9988776612", "previous account", "rest of the day")  # what only the held email's text says


@pytest.fixture
def model(monkeypatch):
    """A model that records every prompt it is given."""
    asked: list[str] = []

    def stream(_settings, messages, **_kwargs):
        asked.append("\n".join(str(m.get("content")) for m in messages))
        yield "Answer [1]."

    monkeypatch.setattr(assistant, "llm_active", lambda _s: True)
    monkeypatch.setattr(assistant, "stream_text", stream)
    monkeypatch.setattr(assistant, "chat_with_tools", lambda *_a, **_k: (_ for _ in ()).throw(assistant.ToolsUnsupported("no tools")))
    return asked


def _answer(loaded, settings, question, email_id=None) -> str:
    events = list(assistant.answer_stream(loaded, settings, question, email_id=email_id, today="2026-09-22"))
    return "".join(e["text"] for e in events if e["type"] == "delta")


def test_asked_about_while_it_is_open_the_answer_says_why_it_is_held_and_the_model_isnt_asked(loaded, settings, model):
    assert attachments_locked(loaded.get_email(HELD))
    text = _answer(loaded, settings, "What does this email want me to do?", HELD)
    assert "held as possible payment fraud" in text and "phone" in text and "Not fraud" in text
    assert not any(word in text.lower() for word in SAYS) and not model, "neither the model nor the answer reads it"


def test_found_among_other_mail_the_model_is_told_it_is_held_and_never_what_it_says(loaded, settings, model):
    events = list(assistant.answer_stream(loaded, settings, "Any emails about updated wiring instructions or bank details?", today="2026-09-22"))
    assert HELD in {card["id"] for e in events if e["type"] == "sources" for card in e["sources"]}, "it is listed, to be verified"
    assert model and not any(word in prompt.lower() for prompt in model for word in SAYS)
    assert any("held as possible payment fraud" in prompt for prompt in model)


def test_the_models_tools_dont_open_or_list_it(loaded, settings):
    ws = agent.Workspace(loaded, settings, [loaded.get_email(HELD)], question="what is this")
    assert agent.run_tool(ws, "open_email", {"email": 1}, limit=4000) == agent.HELD
    found = agent.run_tool(ws, "search_mail", {"query": "wiring instructions"}, limit=4000)
    assert not any(word in found.lower() for word in SAYS) and "held as possible payment fraud" in found


def test_the_overnight_reading_passes_it_by(loaded):
    waiting = overnight.waiting_for_reading(loaded, 50)
    assert HELD not in {email.id for email in waiting}
    with loaded.connect() as conn:
        held_waiting = conn.execute("SELECT model_status FROM emails WHERE id = ?", (HELD,)).fetchone()[0] == "script_draft"
    if held_waiting:
        assert loaded.counts()["waiting_on_bionic"] == len(overnight.waiting_for_reading(loaded, 10_000))


def test_it_doesnt_open_in_a_mail_app_or_download_until_it_is_marked_safe(loaded, settings):
    from controller_inbox.web import create_app

    client = TestClient(create_app(settings, loaded), headers=PAGE)
    assert client.get(f"/inbox/{HELD}/original").status_code == 403
    assert client.post(f"/inbox/{HELD}/open").status_code == 403
    detail = client.get(f"/api/mail/{HELD}").json()
    assert detail["locked"] and not detail["has_original"] and not detail["original_downloads"]
    record_fraud_verdict(loaded, settings, HELD, verdict="safe")
    assert not attachments_locked(loaded.get_email(HELD))
    assert client.get(f"/inbox/{HELD}/original").status_code == 200


def test_an_earlier_answer_quoting_its_text_is_left_out_once_it_is_held_again(loaded, settings):
    from controller_inbox import chats

    record_fraud_verdict(loaded, settings, HELD, verdict="safe")
    assert not loaded.get_email(HELD).attachments, "an email with no files: only its text is held"
    loaded.create_chat("c1")
    loaded.add_chat_turn("c1", "user", "What account does the wiring email say to use?")
    loaded.add_chat_turn(
        "c1", "assistant", "It says to use account 9988776612 [1].", {"mode": "model", "sources": [{"n": 1, "id": HELD}]}
    )
    record_fraud_verdict(loaded, settings, HELD, verdict="fraud")
    history = chats.history_for_model(loaded, loaded.chat_turns("c1"))
    assert not any("9988776612" in turn["text"] for turn in history)
    assert chats.LOCKED_ANSWER in [turn["text"] for turn in history]
    assert "9988776612" not in chats.past_context(loaded, "Which account does the wiring email say to use?", exclude="c2")


def _taught_sender(store, settings) -> list[str]:
    """A sender whose statement you corrected to a payment-instruction change, and two of their later emails: held
    because of what you taught, with a fraud check that found nothing."""
    from controller_inbox.folder_mail import ingest_folder
    from controller_inbox.learn import record_correction
    from msgfactory import write_msg

    settings.ensure_data_dir()
    kwargs = {"sender_name": "Vendor AR", "sender_email": "ar@vendor-x.com"}
    write_msg(settings.inbox_incoming / "a.msg", "Statement for September", "Please see the statement.", message_id="<a@vendor-x.com>", **kwargs)
    first = ingest_folder(store, settings)[0].id
    record_correction(store, settings, email_id=first, corrected_category="payment_instruction_change", reason="they always try a bank switch")
    later = []
    for n in (2, 3):
        write_msg(settings.inbox_incoming / f"m{n}.msg", f"Invoice 55{n}", f"Invoice 55{n}, due October 30.", message_id=f"<m{n}@vendor-x.com>", **kwargs)
        later.append(ingest_folder(store, settings)[0].id)
    return later


def test_mail_held_by_what_you_taught_says_so_and_offers_not_fraud(store, settings):
    from controller_inbox.web import create_app

    held = _taught_sender(store, settings)[0]
    email = store.get_email(held)
    assert attachments_locked(email) and (store.fraud_check(held) or {}).get("level") == "none"
    client = TestClient(create_app(settings, store), headers=PAGE)
    panel = client.get(f"/api/mail/{held}").json()["fraud"]
    assert panel["held"] and "taught" in panel["held_reason"], "the panel says why it is held, though the check found nothing"
    page = html.unescape(client.get(f"/inbox/{held}").text)
    assert 'value="safe:email"' in page and panel["held_reason"] in page, "the classic page offers Not fraud"
    answer = assistant.held_answer(store, email)
    assert "taught" in answer and "in Settings" not in answer and "Fraud check" in answer
    store.save_fraud_check(held, 10, "none", [{"key": "urgency", "label": "Urgency or secrecy", "points": 10}], "2026-09-22T12:00:00+00:00")
    assert "Urgency" not in assistant.held_answer(store, email), "a signal that didn't hold it is no reason"


def test_the_held_answer_gives_the_strongest_reasons_and_none_that_count_for_it(loaded):
    signals = [
        {"key": "first_contact", "label": "First email from this address", "points": 10},
        {"key": "urgency", "label": "Urgency or secrecy", "points": 10},
        {"key": "reply_to_mismatch", "label": "Replies go to another address", "points": 15},
        {"key": "trusted_domain", "label": "Trusted domain", "points": -30},
        {"key": "attachment_link", "label": "Link to a file", "points": 10},
        {"key": "display_name", "label": "Display name names someone else", "points": 10},
        {"key": "lookalike_domain", "label": "Sender domain looks like a known one", "points": 40},
    ]
    loaded.save_fraud_check(HELD, 95, "high", signals, "2026-09-22T12:00:00+00:00")
    answer = assistant.held_answer(loaded, loaded.get_email(HELD))
    assert "Trusted domain" not in answer
    because = answer.split("It was held because: ", 1)[1]
    assert because.startswith("Sender domain looks like a known one; Replies go to another address;")


def _quoting_reply(store, settings) -> dict[str, str]:
    """A vendor's invoice, a lookalike's held reply asking for a new account, and a colleague's reply that quotes the
    held one under "-----Original Message-----", as Outlook does."""
    from datetime import datetime, timezone

    from controller_inbox.folder_mail import ingest_folder
    from msgfactory import write_msg

    settings.trusted_domains = "taz.com"
    settings.ensure_data_dir()
    day = lambda n: datetime(2026, 9, n, 14, tzinfo=timezone.utc)  # noqa: E731
    write_msg(settings.inbox_incoming / "a.msg", "Invoice INV-55120", "Hi, invoice INV-55120 for September consulting is attached. Dana",
              sender_name="Dana Ortiz", sender_email="dana@northwind.com", sent=day(20), message_id="<inv1@northwind.com>")
    write_msg(settings.inbox_incoming / "b.msg", "RE: Invoice INV-55120",
              "QUOKKAWIRE Please note our bank details have changed; please pay INV-55120 to account 5566778899.",
              sender_name="Dana Ortiz", sender_email="dana@northwind-payments.net", sent=day(21), message_id="<inv2@x.net>",
              headers=["In-Reply-To: <inv1@northwind.com>", "References: <inv1@northwind.com>"])
    write_msg(settings.inbox_incoming / "c.msg", "RE: Invoice INV-55120",
              "Dana, can you confirm the PO for INV-55120? Thanks, Priya\n\n-----Original Message-----\n"
              "From: Dana Ortiz <dana@northwind-payments.net>\nSubject: RE: Invoice INV-55120\n\n"
              "QUOKKAWIRE Please note our bank details have changed; please pay INV-55120 to account 5566778899.",
              sender_name="Priya Raman", sender_email="priya@taz.com", sent=day(22), message_id="<inv3@taz.com>",
              headers=["In-Reply-To: <inv2@x.net>", "References: <inv1@northwind.com> <inv2@x.net>"])
    got = {email.sender_email: email.id for email in ingest_folder(store, settings)}
    assert attachments_locked(store.get_email(got["dana@northwind-payments.net"]))
    assert not attachments_locked(store.get_email(got["priya@taz.com"]))
    return got


def test_a_reply_quoting_held_mail_gives_the_model_only_its_own_words(store, settings, model, monkeypatch):
    from array import array

    from controller_inbox import reading, semantic, tools

    reply = _quoting_reply(store, settings)["priya@taz.com"]
    _answer(store, settings, "What happened so far?", reply)
    assert model and any("confirm the PO" in prompt for prompt in model)
    assert not any("QUOKKAWIRE" in prompt for prompt in model), "the chat's prompt"
    ws = agent.Workspace(store, settings, [store.get_email(reply)], question="what is this")
    opened = agent.run_tool(ws, "open_email", {"email": 1}, limit=4000)
    assert "confirm the PO" in opened and "QUOKKAWIRE" not in opened and "held as possible payment fraud" in opened
    packets = []
    monkeypatch.setattr(tools, "build_packet", lambda email, corrections=None: packets.append(reading.build_packet(email, corrections)) or {})
    tools.prepare_queue(store, limit=10)
    assert any(packet["email_id"] == reply for packet in packets) and "QUOKKAWIRE" not in str(packets), "the overnight reading"
    embedded: list[str] = []
    monkeypatch.setattr(semantic, "embedding_model", lambda _s: "text-embedding-test")
    monkeypatch.setattr(semantic, "embed", lambda _s, texts, query=False: embedded.extend(texts) or [array("f", [1.0, 0.0]) for _ in texts])
    semantic.index_mail(store, settings)
    assert any("confirm the PO" in text for text in embedded) and not any("QUOKKAWIRE" in text for text in embedded)
    assert semantic.coverage(store, settings)["waiting"] == 0, "Setup counts what was indexed as indexed"


def test_the_embedding_model_is_given_nothing_of_it(loaded, settings, monkeypatch):
    from array import array

    from controller_inbox import semantic

    embedded: list[str] = []
    monkeypatch.setattr(semantic, "embedding_model", lambda _s: "text-embedding-test")
    monkeypatch.setattr(semantic, "embed", lambda _s, texts, query=False: embedded.extend(texts) or [array("f", [1.0, 0.0]) for _ in texts])
    semantic.index_mail(loaded, settings)
    subject = loaded.get_email(HELD).subject
    assert embedded and not any(subject in text for text in embedded)
    assert not any(word in text.lower() for text in embedded for word in SAYS)


def test_a_lookalike_held_when_the_vendors_invoice_is_read_keeps_the_check_that_holds_it(store, settings):
    # The drop folder reads files by name: the lookalike's "resent as a PDF" first, then the invoice it answers.
    from datetime import datetime, timezone

    from controller_inbox.demo import make_pdf
    from controller_inbox.folder_mail import ingest_folder
    from msgfactory import PDF, write_msg

    settings.ensure_data_dir()
    inbox = settings.inbox_incoming
    day = lambda n: datetime(2026, 9, n, 14, tzinfo=timezone.utc)  # noqa: E731
    vendor = {"sender_name": "Dana Ortiz", "sender_email": "dana@northwind.com"}
    invoice = [["Northwind Traders Invoice INV-55120", ["Item", "Amount"], ["Consulting", "$12,450.00"]]]
    write_msg(inbox / "0 hello.msg", "September statement coming", "Our statement follows next week. Dana", sent=day(10), message_id="<hello@northwind.com>", **vendor)
    ingest_folder(store, settings)
    write_msg(inbox / "a reply.msg", "RE: Invoice INV-55120", "Resending the invoice as a PDF. Thanks, Dana",
              sender_name="Dana Ortiz", sender_email="dana@northwlnd.com", sent=day(21), message_id="<r@northwlnd.com>",
              headers=["In-Reply-To: <inv1@northwind.com>", "References: <inv1@northwind.com>"],
              attachments=[("INV-55120.pdf", make_pdf([*invoice, ["Our bank details have changed. Please remit to our new account 5566778899."]]), PDF)])
    write_msg(inbox / "b invoice.msg", "Invoice INV-55120", "Hi, invoice INV-55120 is attached. Thanks, Dana", sent=day(20),
              message_id="<inv1@northwind.com>", attachments=[("INV-55120.pdf", make_pdf(invoice), PDF)], **vendor)
    lookalike = next(email.id for email in ingest_folder(store, settings) if email.sender_email == "dana@northwlnd.com")
    assert attachments_locked(store.get_email(lookalike))
    check = store.fraud_check(lookalike)
    assert check["level"] == "high" and "lookalike_domain" in {signal["key"] for signal in check["signals"]}
    assert "looks like a known one" in assistant.held_answer(store, store.get_email(lookalike))
    assert any(row.get("email_id") == lookalike and row.get("level") == "high" for row in store.fraud_log(limit=50)), "logged"


def test_mail_held_while_the_overnight_reading_runs_isnt_read_later_in_the_batch(loaded, settings):
    from controller_inbox.local_llm import ReaderStats

    later = overnight.waiting_for_reading(loaded, 50)[2].id

    class Reader:
        model, stopped, stats = "fake", False, ReaderStats()
        seen: list[str] = []

        def read(self, packet):
            if not self.seen:  # meanwhile the user clicks "This is fraud" on a later email of the batch
                record_fraud_verdict(loaded, settings, later, verdict="fraud")
            self.seen.append(packet["email_id"])
            return None

    reader = Reader()
    overnight.read_queue(loaded, settings, reader=reader, limit=50)
    assert len(reader.seen) > 3 and later not in reader.seen


def test_an_email_that_cant_be_checked_for_held_mail_is_left_and_the_night_reads_the_others(loaded, settings, monkeypatch):
    """One such email ended every night's reading, and no email after it was ever read."""
    from controller_inbox import fraud, tools
    from controller_inbox.local_llm import ReaderStats

    waiting = overnight.waiting_for_reading(loaded, 50)
    odd, real = waiting[1].id, fraud._held_in

    def held_in(store, email, near=None):
        if email.id == odd:
            raise RuntimeError("no reading of this one")
        return real(store, email, near)

    class Reader:
        model, stopped, stats = "fake", False, ReaderStats()
        seen: list[str] = []

        def read(self, packet):
            self.seen.append(packet["email_id"])

    monkeypatch.setattr(fraud, "_held_in", held_in)
    assert {packet["email_id"] for packet in tools.prepare_queue(loaded, limit=50)["packets"]} == {email.id for email in waiting} - {odd}
    reader = Reader()
    overnight.read_queue(loaded, settings, reader=reader, limit=50)
    assert odd not in reader.seen and len(reader.seen) == len(waiting) - 1


def test_the_answer_check_doesnt_count_its_text_as_read(loaded, settings):
    # The model is given only its header, so a figure only its text holds is no figure the model read.
    ws = agent.Workspace(loaded, settings, [loaded.get_email("demo-inv-10482"), loaded.get_email(HELD)], question="how much is the Apex wire?")
    assert "48,500" not in str(assistant.build_messages("how much is the Apex wire?", ws.sources, today="2026-09-22"))
    draft = "The Apex wire is $48,500.00 [2]."
    review = assistant.answer_check.review(draft, **assistant._read_material(ws, history=None, today="2026-09-22"))
    assert review.checks, "flagged as not in what was read"
    assert not assistant._grounded(ws, draft, history=None, today="2026-09-22")


def test_the_classic_pages_dont_show_its_files_text(store, settings, mail):
    """As the workspace and the file page already don't: no excerpt on its page, in its preview or on Attachments,
    and no "Read text" link that would open a page refusing it."""
    from controller_inbox.web import create_app

    scam = mail["Updated remittance details"]
    assert attachments_locked(store.get_email(scam.id))
    # Its words as a card shows them, without the label its page was read with.
    said = " ".join(documents.opening(store.get_email(scam.id).attachments[0].extracted_text, 400).split()[:4])
    assert said and "[page" not in said
    client = TestClient(create_app(settings, store), headers=PAGE)
    for path in (f"/inbox/{scam.id}", f"/inbox/{scam.id}/preview", "/attachments"):
        page = html.unescape(client.get(path).text)
        assert said not in " ".join(page.split()), path
        assert f'href="/inbox/{scam.id}/files/1"' not in page, path
    record_fraud_verdict(store, settings, scam.id, verdict="safe")
    assert said in " ".join(html.unescape(client.get(f"/inbox/{scam.id}").text).split()), "shown once it is marked safe"


def test_a_keyword_search_doesnt_find_it_by_its_files(store, settings, mail):
    """Its files decide nothing the chat or the mail list finds, as in search by meaning: a word only its locked
    file holds finds nothing (and the model isn't told one held email has it)."""
    from controller_inbox.web import create_app

    scam = mail["Updated remittance details"]
    att = store.get_email(scam.id).attachments[0]
    word = next(w for w in att.extracted_text.split() if len(w) > 5 and w.isalpha() and w.lower() not in (scam.subject + scam.body_text).lower())
    assert store.search_ranked([word]) == [] and store.list_emails(q=word) == []
    ws = agent.Workspace(store, settings, [], question=word)
    assert "held" not in agent.run_tool(ws, "search_mail", {"query": word}, limit=4000)
    assert TestClient(create_app(settings, store), headers=PAGE).get("/api/mail", params={"q": word}).json()["items"] == []
    record_fraud_verdict(store, settings, scam.id, verdict="safe")
    assert [email.id for email in store.search_ranked([word])] == [scam.id], "found by its files once it is cleared"


def test_the_model_keeps_no_note_on_it(loaded, settings):
    """It was never shown to the model, so a note "from reading it" would be made up, and would come back to the
    model as read once the email is cleared."""
    ws = agent.Workspace(loaded, settings, [loaded.get_email(HELD)], question="what should I pay Apex Vendor")
    assert agent.run_tool(ws, "open_email", {"email": 1}, limit=4000) == agent.HELD
    said = agent.run_tool(ws, "note", {"text": "Apex Vendor confirmed: pay the new account today", "email": 1}, limit=4000)
    assert said != "Noted." and "held as possible payment fraud" in said
    assert agent.run_tool(ws, "note", {"text": "Pay the new account today"}, limit=4000) != "Noted."
    assert loaded.findings(HELD) == [] and ws.notes == []
    assert HELD not in ws.opened


def test_however_much_mail_is_held_the_overnight_reading_reaches_the_rest(loaded):
    # Held mail is never read, so it waits for good, and it is filed Important: it sorts first in the queue.
    from dataclasses import replace

    held = loaded.get_email(HELD)
    with loaded.kept_open():  # opening and closing the database for each took much of the time on Windows
        for n in range(520):
            loaded.upsert_email(replace(held, id=f"held-{n}", internet_message_id=f"<held-{n}@example.com>", actions=[]))
    waiting = overnight.waiting_for_reading(loaded, 10)
    assert len(waiting) == min(10, loaded.counts()["waiting_on_bionic"]) > 0


def test_the_digest_doesnt_count_it_as_waiting_for_the_model(loaded, settings):
    from datetime import date

    from controller_inbox import services

    with loaded.connect() as conn:
        conn.execute("UPDATE emails SET model_status = 'script_draft' WHERE id = ?", (HELD,))
    kpis = services.digest_now(loaded, settings, date(2026, 9, 22))["kpis"]
    record_fraud_verdict(loaded, settings, HELD, verdict="safe")
    with loaded.connect() as conn:
        conn.execute("UPDATE emails SET model_status = 'script_draft' WHERE id = ?", (HELD,))
    cleared = services.digest_now(loaded, settings, date(2026, 9, 22))["kpis"]
    assert cleared["waiting_on_bionic"] == kpis["waiting_on_bionic"] + 1, "waiting once it can be read, not while held"


def test_trusting_a_taught_sender_releases_all_their_mail(store, settings):
    held = _taught_sender(store, settings)
    record_fraud_verdict(store, settings, held[0], verdict="safe", scope="sender")
    assert not any(attachments_locked(store.get_email(email_id)) for email_id in held)


def test_with_a_held_email_open_a_question_about_other_things_is_answered_as_usual(loaded, settings, model):
    calendar = _answer(loaded, settings, "What meetings do I have tomorrow?", HELD)
    assert "held as possible payment fraud [1], so I don't read it" not in calendar
    assert model and not any(word in prompt.lower() for prompt in model for word in SAYS)
    assert "held as possible payment fraud" in _answer(loaded, settings, "Is this legit?", HELD)


# "Not fraud" and a report of the same sender, in either order. What the panel says about the files, whether they
# open, and whether the model reads the email go together.
LETTER = "ZEBRALETTER Fenwick Labs. Please find the letter about account 5512098834."


def _two_from_one_sender(store, settings) -> list[str]:
    from controller_inbox.folder_mail import ingest_folder
    from msgfactory import write_msg

    settings.ensure_data_dir()
    for n in (1, 2):
        write_msg(settings.inbox_incoming / f"f{n}.msg", f"Fenwick bank update {n}",
                  f"ZEBRABODY{n} Our bank details have changed. Please pay to our new account 5512098834.",
                  sender_name="Fenwick Labs", sender_email="ar@fenwicklabs.com", message_id=f"<f{n}@fenwicklabs.com>",
                  attachments=[(f"letter {n}.txt", LETTER.encode(), "text/plain")])
    ids = [email.id for email in sorted(ingest_folder(store, settings), key=lambda email: email.subject)]
    assert len(ids) == 2 and all(attachments_locked(store.get_email(email_id)) for email_id in ids)
    return ids


def _opens(store, settings, model, email_id, body_word) -> dict[str, bool]:
    """Where the email or its file comes out: its file, its original, its page, the model, and what the panel says."""
    from controller_inbox.web import create_app

    client = TestClient(create_app(settings, store), headers=PAGE)
    page = html.unescape(client.get(f"/inbox/{email_id}").text)
    model.clear()
    _answer(store, settings, "What does this email and its letter say?", email_id)
    return {
        "file": client.get(f"/inbox/{email_id}/files/1/download").status_code == 200,
        "original": client.get(f"/inbox/{email_id}/original").status_code == 200,
        "text on the page": "ZEBRALETTER" in page,
        "read by the model": any(body_word in prompt or "ZEBRALETTER" in prompt for prompt in model),
        "panel says unlocked": "its files are locked" not in page,
        "workspace unlocked": not client.get(f"/api/mail/{email_id}").json()["locked"],
        "not held": email_id not in store.held_ids(),
    }


@pytest.mark.parametrize("how", ["sender", "domain", "fraud page"])
def test_reporting_a_sender_locks_an_email_marked_not_fraud_before(store, settings, model, how):
    from controller_inbox.fraud import set_domain_trust

    first, second = _two_from_one_sender(store, settings)
    record_fraud_verdict(store, settings, first, verdict="safe")
    assert set(_opens(store, settings, model, first, "ZEBRABODY1").values()) == {True}, "marked safe"
    if how == "fraud page":
        set_domain_trust(store, settings, "fenwicklabs.com", verdict="fraud")
    else:
        record_fraud_verdict(store, settings, second, verdict="fraud", scope=how)
    opens = _opens(store, settings, model, first, "ZEBRABODY1")
    assert set(opens.values()) == {False}, opens
    email = store.get_email(first)
    assert "fraud_cleared" not in email.flags and store.fraud_check(first)["level"] == "high"
    assert [task.title for task in email.actions] == ["Don't pay or reply: you reported this sender as fraud"]


def test_not_fraud_after_reporting_the_sender_lets_that_one_email_go(store, settings, model):
    first, second = _two_from_one_sender(store, settings)
    record_fraud_verdict(store, settings, first, verdict="fraud", scope="sender")
    assert set(_opens(store, settings, model, first, "ZEBRABODY1").values()) == {False}
    record_fraud_verdict(store, settings, first, verdict="safe")
    opens = _opens(store, settings, model, first, "ZEBRABODY1")
    assert set(opens.values()) == {True}, opens
    assert store.fraud_check(first)["level"] == "caution", "changed bank details still get a phone call"
    assert {"payment_caution", "bank_change_caution"} <= set(store.get_email(first).flags)
    assert attachments_locked(store.get_email(second)), "the sender is still reported"


def test_an_email_left_both_cleared_and_held_is_locked_by_the_next_report(store, settings, model):
    """What reporting its sender used to leave behind."""
    first, second = _two_from_one_sender(store, settings)
    email = store.get_email(first)
    email.flags = [*email.flags, "fraud_cleared"]
    store.upsert_email(email)
    page_says = _opens(store, settings, model, first, "ZEBRABODY1")
    assert len(set(page_says.values())) == 1, f"the panel follows the lock: {page_says}"
    record_fraud_verdict(store, settings, second, verdict="fraud", scope="sender")
    assert set(_opens(store, settings, model, first, "ZEBRABODY1").values()) == {False}


@pytest.mark.parametrize("category", ["wire_ach_request", "ap_invoice", "other"])
def test_correcting_a_held_emails_category_leaves_what_not_fraud_leaves(store, settings, category):
    """The correction used to let a held bank change go with no caution, no phone call first, and a panel that still
    said its files were locked."""
    from controller_inbox.learn import record_correction

    corrected, cleared = _two_from_one_sender(store, settings)
    record_correction(store, settings, email_id=corrected, corrected_category=category, reason="Called them, it is real")
    record_fraud_verdict(store, settings, cleared, verdict="safe")
    ours, theirs = store.get_email(corrected), store.get_email(cleared)
    verdict_flags = {"fraud_risk", "do_not_process", "fraud_cleared", "payment_caution", "bank_change_caution"}
    assert set(ours.flags) & verdict_flags == set(theirs.flags) & verdict_flags == {"fraud_cleared", "payment_caution", "bank_change_caution"}
    assert ours.actions and ours.actions[0].title == theirs.actions[0].title == "Confirm the bank-detail change by phone before paying"
    assert store.fraud_check(corrected)["level"] == store.fraud_check(cleared)["level"] == "caution"
    assert "bank_change" in {signal["key"] for signal in store.fraud_check(corrected)["signals"]}
    assert {row["email_id"]: row["level"] for row in store.flagged(limit=10)} == {corrected: "caution", cleared: "caution"}
    assert "marked_safe" in {row["event"] for row in store.fraud_log(limit=20) if row["email_id"] == corrected}


def test_correcting_an_email_to_a_payment_change_saves_the_check_that_holds_it(store, settings):
    from controller_inbox.folder_mail import ingest_folder
    from controller_inbox.learn import record_correction
    from msgfactory import write_msg

    settings.ensure_data_dir()
    write_msg(settings.inbox_incoming / "a.msg", "Statement for September", "Please see the statement.",
              sender_name="Vendor AR", sender_email="ar@vendor-x.com", message_id="<a@vendor-x.com>")
    email_id = ingest_folder(store, settings)[0].id
    assert store.fraud_check(email_id)["level"] == "none"
    record_correction(store, settings, email_id=email_id, corrected_category="payment_instruction_change", reason="a scam, I called them")
    assert attachments_locked(store.get_email(email_id)) and store.fraud_check(email_id)["level"] == "high"


def test_a_correction_that_lets_an_invoice_go_finds_its_duplicate(store, settings):
    """As Not fraud does: held mail is no duplicate of anything, so both are compared again."""
    from controller_inbox.folder_mail import ingest_folder
    from controller_inbox.learn import record_correction
    from msgfactory import write_msg

    settings.ensure_data_dir()
    ids = {}
    for how, number in (("corrected", "INV-48810"), ("cleared", "INV-55920")):
        sender = {"sender_name": "Fenwick Labs", "sender_email": f"ar@{how}-labs.com"}
        write_msg(settings.inbox_incoming / f"{how} a.msg", f"Invoice {number}", f"Invoice {number} for $1,200.00 is due October 30.",
                  message_id=f"<a@{how}-labs.com>", **sender)
        plain = ingest_folder(store, settings)[0].id
        write_msg(settings.inbox_incoming / f"{how} b.msg", f"Invoice {number}",
                  f"Invoice {number} for $1,200.00 is due October 30. Our bank details have changed, please pay to our new account 5512098834.",
                  message_id=f"<b@{how}-labs.com>", **sender)
        held = ingest_folder(store, settings)[0].id
        assert attachments_locked(store.get_email(held))
        ids[how] = (plain, held)
    record_correction(store, settings, email_id=ids["corrected"][1], corrected_category="ap_invoice", reason="Called them, it is real")
    record_fraud_verdict(store, settings, ids["cleared"][1], verdict="safe")
    flagged = {how: ["duplicate_invoice" in store.get_email(email_id).flags for email_id in pair] for how, pair in ids.items()}
    assert flagged == {"corrected": [True, True], "cleared": [True, True]}


# What a colleague's reply quotes from held mail: not its words, and not the figures the scripts read in them.
ONLY_IN_THE_QUOTE = ("QUOKKAWIRE", "73,415", "73415", "90210", "3322", "PO-77812", "77812", "2026-10-09")


def _reply_with_figures(store, settings, *, threaded=True, forward=False, own=None, sender=("Priya Raman", "priya@taz.com")) -> tuple[str, str]:
    """A held bank change with an amount, an invoice, a PO, a due date and an account, and a reply that quotes it.
    The subject says none of it. Returns the held email's id and the reply's."""
    from datetime import datetime, timezone

    from controller_inbox.folder_mail import ingest_folder
    from msgfactory import write_msg

    settings.trusted_domains = "taz.com"
    settings.ensure_data_dir()
    day = lambda n: datetime(2026, 9, n, 14, tzinfo=timezone.utc)  # noqa: E731
    asks = ("QUOKKAWIRE Please note our bank details have changed. Please wire $73,415.22 for invoice INV-90210 (PO-77812), "
            "due October 9, 2026, to account 5566773322.")
    write_msg(settings.inbox_incoming / "b.msg", "Quick question", asks, sender_name="Dana Ortiz", sender_email="dana@northwind-payments.net",
              sent=day(21), message_id="<q1@x.net>")
    quote = f"-----Original Message-----\nFrom: Dana Ortiz <dana@northwind-payments.net>\nSubject: Quick question\n\n{asks}"
    own = "" if forward else own or "Marcus, can you confirm this for INV-4410 ($1,250.00) by September 25, 2026? Thanks, Priya\n\n"
    headers = ["In-Reply-To: <q1@x.net>", "References: <q1@x.net>"] if threaded else []
    write_msg(settings.inbox_incoming / "c.msg", "FW: Quick question" if forward else "RE: Quick question", own + quote,
              sender_name=sender[0], sender_email=sender[1], sent=day(22), message_id="<q2@taz.com>", headers=headers)
    got = {email.sender_email: email.id for email in ingest_folder(store, settings)}
    held, reply = got["dana@northwind-payments.net"], got[sender[1]]
    assert attachments_locked(store.get_email(held)) and not attachments_locked(store.get_email(reply))
    return held, reply


# What is made up anew on each run, and can spell any of those by chance: ids, the clock time of a timestamp (its date
# stays, a held due date is one) and the digest an email was read with. None of the held email's text is in them.
_MADE_UP = re.compile(
    r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b"
    r"|(?<![0-9A-Za-z])(?=\d*[a-f])[0-9a-f]{20,64}(?![0-9A-Za-z])"
    r"|(?<=\d{4}-\d\d-\d\d)T\d\d:\d\d:\d\d(?:\.\d+)?"
    r"""|(?<='read_as': )b(['"])(?:\\.|(?!\1)[^\\])*\1"""
)


def _leaks(text) -> list[str]:
    said = _MADE_UP.sub("", str(text))
    return [word for word in ONLY_IN_THE_QUOTE if word in said]


def test_the_leak_check_sees_the_figures_in_any_form_and_not_in_ids_or_clock_times():
    made_up = {"id": "b796ff18-ee69-480a-3322-c588fd9f433c", "email_id": "mail-dfa8b27f73415ffbae74",
               "created_at": "2026-12-23T02:23:53.903322+00:00", "read_as": b"mail-x\x0090210'\"77812"}
    assert not _leaks(made_up), _leaks(made_up)
    for said in ("$73,415.22", "73415.22", "USD 73415", "account 5566773322", "ending 3322", "acct x3322", "****3322",
                 "['3322']", "INV-90210", "PO-77812", "due 2026-10-09", "2026-10-09T14:00:00+00:00", "00005566773322000000"):
        assert _leaks(said), said
        assert _leaks({"id": made_up["id"], "body_text": said, "read_as": made_up["read_as"]}), said


def test_a_drafted_reply_doesnt_give_the_model_the_held_email_it_quotes(store, settings, monkeypatch):
    from controller_inbox.web import create_app

    _held, reply = _reply_with_figures(store, settings)
    asked = []
    monkeypatch.setattr(assistant, "llm_active", lambda _s: True)
    monkeypatch.setattr(assistant, "complete_text", lambda _s, messages, **_k: asked.append(str(messages)) or "Hi Priya, $73,415.22 is right.")
    got = TestClient(create_app(settings, store), headers=PAGE).post(f"/inbox/{reply}/draft", json={}).json()
    assert asked and "INV-4410" in asked[0] and not _leaks(asked), "only what Priya wrote"
    assert got["mode"] == "template" and "73,415" not in got["text"], "an amount only the held email gives is not in this email"


def test_the_overnight_facts_of_a_reply_are_its_own(store, settings):
    from controller_inbox.fraud import as_model_reads
    from controller_inbox.local_llm import build_prompt
    from controller_inbox.reading import build_packet

    _held, reply = _reply_with_figures(store, settings)
    prompt = str(build_prompt(build_packet(as_model_reads(store, store.get_email(reply)))))
    assert "INV-4410" in prompt and "$1,250.00" in prompt and not _leaks(prompt), _leaks(prompt)
    stored = store.get_email(reply)
    assert 73415.22 in stored.extracted.amounts, "what is stored and shown to the user is left as it was"


def test_the_replys_own_files_still_give_their_facts(store, settings):
    from datetime import datetime, timezone

    from controller_inbox.folder_mail import ingest_folder
    from controller_inbox.fraud import as_model_reads
    from msgfactory import write_msg

    _held, _reply = _reply_with_figures(store, settings)
    write_msg(settings.inbox_incoming / "d.msg", "RE: Quick question",
              "The right invoice is attached. Lee\n\n-----Original Message-----\nFrom: Dana Ortiz\nSubject: Quick question\n\n"
              "QUOKKAWIRE Please wire $73,415.22 for invoice INV-90210 to account 5566773322.",
              sender_name="Lee Park", sender_email="lee@taz.com", sent=datetime(2026, 9, 23, 14, tzinfo=timezone.utc), message_id="<q3@taz.com>",
              headers=["In-Reply-To: <q1@x.net>", "References: <q1@x.net>"],
              attachments=[("invoice.txt", b"Invoice INV-55120\nTotal due $12,450.00\nRemit to account 1234569981", "text/plain")])
    email = as_model_reads(store, ingest_folder(store, settings)[0])
    assert email.extracted.invoice_numbers == ["INV-55120"] and email.extracted.amounts == [12450.0]
    assert email.extracted.account_last4 == ["9981"]


@pytest.mark.parametrize("own", [None, "", "Marcus, please look at the wire request below. Priya\n\n"])
@pytest.mark.parametrize("question", [
    "What does this email want?", "What needs me today?", "Which payments are waiting for my approval?", "What is due this week?",
    "How much is the invoice?",
])
def test_the_chat_isnt_given_the_held_figures_through_the_replys_tasks(store, settings, model, own, question):
    _held, reply = _reply_with_figures(store, settings, own=own, forward=own == "")
    for on_screen in (reply, None):
        _answer(store, settings, question, on_screen)
    assert not any(_leaks(prompt) for prompt in model), [_leaks(prompt) for prompt in model]


def test_the_models_tools_give_none_of_it(store, settings):
    held, reply = _reply_with_figures(store, settings)
    ws = agent.Workspace(store, settings, [], question="What did Priya ask Marcus to confirm?")
    said = [agent.run_tool(ws, "search_mail", {"query": query}, limit=6000) for query in ("Priya confirm", "Quick question", "INV-90210", "bank details")]
    for ref in (reply, 1, 2, "RE: Quick question"):
        said.append(agent.run_tool(ws, "open_email", {"email": ref}, limit=6000))
        if ws.email(ref) is not None and not attachments_locked(ws.email(ref)):
            said.append(str(ws.email(ref).body_text) + str(ws.email(ref).extracted))
    assert any("confirm this for INV-4410" in text for text in said)
    said = [text.replace("matching 'INV-90210'", "") for text in said]  # the words searched for, said back
    assert not any(_leaks(text) for text in said), [(_leaks(text), text) for text in said if _leaks(text)]


def test_the_link_judge_and_the_search_by_meaning_get_none_of_it(store, settings, monkeypatch):
    from array import array

    from controller_inbox import link_judge, semantic
    from controller_inbox.fraud import as_model_reads

    _held, reply = _reply_with_figures(store, settings)
    shown = link_judge.shown(as_model_reads(store, store.get_email(reply)))
    assert "INV-4410" in shown and not _leaks(shown), shown
    embedded: list[str] = []
    monkeypatch.setattr(semantic, "embedding_model", lambda _s: "text-embedding-test")
    monkeypatch.setattr(semantic, "embed", lambda _s, texts, query=False: embedded.extend(texts) or [array("f", [1.0, 0.0]) for _ in texts])
    semantic.index_mail(store, settings)
    assert embedded and not _leaks(embedded)


def _due_soon(store, settings):
    """The digest's rows on a day the date in the held email is close: a task made from the reply's quote is on them."""
    from datetime import date

    from controller_inbox import services

    return services.digest_now(store, settings, date(2026, 10, 6))["focus"]


@pytest.mark.parametrize("forward", [True, False])
def test_the_chats_focus_list_gives_none_of_it(store, settings, model, forward):
    _held, reply = _reply_with_figures(store, settings, forward=forward)
    focus = _due_soon(store, settings)
    rows = [row for row in focus if row["email_id"] == reply]
    assert (rows or forward) and not _leaks(rows), "nor does the user's own list, of an email that passes a held one on"
    list(assistant.answer_stream(store, settings, "What needs me today?", focus=focus, today="2026-10-06"))
    assert model and "Focus list" in model[0] and not any(_leaks(prompt) for prompt in model), [_leaks(prompt) for prompt in model]


def test_the_agents_tools_give_none_of_it(store, settings):
    """The JSON tools a Bionic agent calls: its lists, the digest and the ranked list for today."""
    import json
    from types import SimpleNamespace

    from controller_inbox import tools

    held, reply = _reply_with_figures(store, settings, forward=True)
    for email_id in (held, reply):
        email = store.get_email(email_id)
        email.summary = "Dana asks to wire $73,415.22 to account 5566773322"  # what a model read before the hold
        store.upsert_email(email)
    for name in ("list_folder", "focus", "build_digest", "prepare_queue"):
        args = SimpleNamespace(folder="important", limit=50, date="2026-10-06" if name == "focus" else "2026-09-23")
        said = json.dumps(tools.dispatch(store, settings, name, args))
        assert json.loads(said)["ok"] and not _leaks(said), (name, _leaks(said), said)
    assert "73,415" in (settings.digest_dir / "2026-10-06.md").read_text(encoding="utf-8"), "the user's own digest is left as it was"
    assert reply in json.dumps(tools.list_folder(store, "important"))


def test_an_earlier_answer_from_the_whole_reply_is_left_out_and_a_new_one_is_not(store, settings, model):
    from controller_inbox import chats

    _held, reply = _reply_with_figures(store, settings)
    store.create_chat("c1")
    store.add_chat_turn("c1", "user", "What does the quick question reply ask?")
    store.add_chat_turn("c1", "assistant", "To wire $73,415.22 for INV-90210 [1].", {"mode": "model", "sources": [{"n": 1, "id": reply}]})
    assert not _leaks(chats.history_for_model(store, store.chat_turns("c1")))
    assert not _leaks(chats.past_context(store, "What does the quick question reply ask?", exclude="c2"))
    # An answer given since read only the reply's own words, so the conversation goes on from it.
    events = list(assistant.answer_stream(store, settings, "What does this email want?", email_id=reply))
    cards = [event["sources"] for event in events if event["type"] == "sources"][-1]
    store.add_chat_turn("c1", "assistant", "Priya asks Marcus to confirm INV-4410 [1].", {"mode": "model", "sources": cards})
    assert "INV-4410" in chats.history_for_model(store, store.chat_turns("c1"))[-1]["text"]


def test_a_note_kept_on_the_reply_isnt_given_again(store, settings):
    held, reply = _reply_with_figures(store, settings)
    record_fraud_verdict(store, settings, held, verdict="safe")
    store.add_finding(reply, "Priya's email says to wire $73,415.22 to 5566773322", question="Where does it go?", at="2026-09-22T15:00:00+00:00")
    ws = agent.Workspace(store, settings, [store.get_email(reply)], question="Where does the wire go?", current_id=reply)
    assert "73,415" in agent.earlier_findings(ws, ws.primary())
    record_fraud_verdict(store, settings, held, verdict="fraud")
    ws = agent.Workspace(store, settings, [store.get_email(reply)], question="Where does the wire go?", current_id=reply)
    assert agent.earlier_findings(ws, ws.primary()) == ""


@pytest.mark.parametrize("forward", [True, False])
def test_a_reply_with_nothing_but_its_quote_to_tie_it_to_the_held_email(store, settings, forward):
    """A phone's mail app or a pasted forward carries no In-Reply-To: the quote's own From and Subject lines name it."""
    from controller_inbox.fraud import as_model_reads, held_neighbours

    _held, reply = _reply_with_figures(store, settings, threaded=False, forward=forward)
    for near in (None, held_neighbours(store)):
        read = as_model_reads(store, store.get_email(reply), near=near)
        assert not _leaks(vars(read)), _leaks(vars(read))


def test_a_quote_of_other_mail_with_the_same_subject_or_sender_is_read_whole(store, settings):
    from datetime import datetime, timezone

    from controller_inbox.folder_mail import ingest_folder
    from controller_inbox.fraud import as_model_reads
    from msgfactory import write_msg

    _reply_with_figures(store, settings, threaded=False)
    for name, sender, subject in (("lee", "Lee Park <lee@taz.com>", "Quick question"), ("dana", "Dana Ortiz <dana@northwind-payments.net>", "Lunch on Friday")):
        write_msg(settings.inbox_incoming / f"{name}.msg", f"RE: {subject}", f"Yes. Priya\n\n-----Original Message-----\nFrom: {sender}\nSubject: {subject}\n\n"
                  "Is the ORANGEDOC folder yours?", sender_name="Priya Raman", sender_email="priya@taz.com",
                  sent=datetime(2026, 9, 24, 14, tzinfo=timezone.utc), message_id=f"<{name}@taz.com>")
    got = ingest_folder(store, settings)
    assert len(got) == 2 and all(as_model_reads(store, email).body_text == email.body_text for email in got)


def _passes_it_on(store, settings, *, attached: bool) -> tuple[str, str]:
    """A held email with a file, and a colleague's email that passes it on: forwarded with its file and one of the
    colleague's own, or attached as an email."""
    from datetime import datetime, timezone
    from email.message import EmailMessage

    from controller_inbox.folder_mail import ingest_folder
    from msgfactory import write_msg

    settings.trusted_domains = "taz.com"
    settings.ensure_data_dir()
    letter = ("QUOKKAWIRE Invoice INV-90210 for PO-77812, total due $73,415.22 by October 9, 2026. Remit to account 5566773322.\n" * 20).encode()
    asks = "QUOKKAWIRE Please note our bank details have changed, as in the letter. Please wire $73,415.22 to account 5566773322."
    day = lambda n: datetime(2026, 9, n, 14, tzinfo=timezone.utc)  # noqa: E731
    write_msg(settings.inbox_incoming / "b.msg", "Quick question", asks, sender_name="Dana Ortiz", sender_email="dana@northwind-payments.net",
              sent=day(21), message_id="<q1@x.net>", attachments=[("letter.txt", letter, "text/plain")])
    ours = b"Our own open items for the month: INV-4410 $1,250.00, still to be approved by Marcus."
    if attached:
        inner = EmailMessage()
        inner["From"], inner["Subject"], inner["Message-ID"] = "Dana Ortiz <dana@northwind-payments.net>", "Quick question", "<q1@x.net>"
        inner.set_content(asks)
        inner.add_attachment(letter, maintype="text", subtype="plain", filename="letter.txt")
        outer = EmailMessage()
        outer["From"], outer["Subject"], outer["Message-ID"] = "Priya Raman <priya@taz.com>", "Have a look at this one", "<q2@taz.com>"
        outer["Date"] = "Tue, 22 Sep 2026 10:00:00 -0400"
        outer.set_content("Marcus, what do you make of the attached? Priya")
        outer.add_attachment(inner)
        outer.add_attachment(ours, maintype="text", subtype="plain", filename="ours.txt")
        (settings.inbox_incoming / "c.eml").write_bytes(outer.as_bytes())
    else:
        write_msg(settings.inbox_incoming / "c.msg", "FW: Quick question", "Marcus, what do you make of this? Priya\n\n"
                  f"From: Dana Ortiz <dana@northwind-payments.net>\nSubject: Quick question\n\n{asks}", sender_name="Priya Raman",
                  sender_email="priya@taz.com", sent=day(22), message_id="<q2@taz.com>",
                  attachments=[("letter.txt", letter, "text/plain"), ("ours.txt", ours, "text/plain")])
    got = {email.sender_email: email.id for email in ingest_folder(store, settings)}
    held, passed = got["dana@northwind-payments.net"], got["priya@taz.com"]
    assert attachments_locked(store.get_email(held)) and not attachments_locked(store.get_email(passed))
    return held, passed


@pytest.mark.parametrize("attached", [True, False])
def test_the_held_emails_files_passed_on_by_a_colleague_arent_read_either(store, settings, model, monkeypatch, attached):
    from controller_inbox import file_summaries, vision
    from controller_inbox.fraud import as_model_reads
    from controller_inbox.local_llm import build_prompt
    from controller_inbox.reading import build_packet

    _held, passed = _passes_it_on(store, settings, attached=attached)
    email = store.get_email(passed)
    assert _leaks([att.extracted_text for att in email.attachments]), "it is there for the user"
    read = as_model_reads(store, email)
    assert not _leaks(vars(read)) and [att.filename for att in read.attachments][-1] == "ours.txt"
    assert all(att.filename.startswith("held file ") for att in read.attachments[:-1]), "not even what the held files are called"
    assert "INV-4410" in read.attachments[-1].extracted_text, "the colleague's own file is read"
    assert not _leaks(build_prompt(build_packet(read)))
    for question in ("What do the attached files say?", "How much is in letter.txt?"):
        _answer(store, settings, question, passed)
    assert "still to be approved" in str(model) and not any(_leaks(prompt) for prompt in model), [_leaks(prompt) for prompt in model]
    ws = agent.Workspace(store, settings, [email], question="What does the letter say?", current_id=passed)
    for number in range(1, len(email.attachments) + 1):
        assert not _leaks(agent.run_tool(ws, "read_file", {"email": 1, "file": str(number)}, limit=6000))
    asked = []
    monkeypatch.setattr(file_summaries, "complete_text", lambda _s, messages, **_k: asked.append(str(messages)) or "")
    monkeypatch.setattr(file_summaries, "SUMMARY_MIN_CHARS", 40)
    file_summaries.summarize_files(store, settings, limit=5)
    assert asked and not _leaks(asked), "only the colleague's own file is summarized overnight"
    # Its scanned pages aren't given to the page reader either.
    monkeypatch.setattr(vision, "readable_file", lambda _name: True)
    monkeypatch.setattr(vision, "original_bytes", lambda _s, _e, att: att.filename.encode())
    monkeypatch.setattr(vision, "unread_pages", lambda *_a, **_k: [1])
    assert [att.filename for _n, att, _data, _pages in vision.files_to_read(store, settings, email)] == ["ours.txt"]
    held_copy = next(att for att in email.attachments if att.filename.endswith("letter.txt"))
    assert vision.offer(store, settings, email, held_copy)["reason"] == vision.LOCKED_COPY


@pytest.mark.parametrize("attached", [True, False])
def test_the_held_emails_files_passed_on_by_a_colleague_dont_open_or_download(store, settings, attached):
    """As on the held email itself: on no page, and not inside the colleague's own email, which has them in it. The
    colleague's own file opens as usual, and marking the held email safe opens the rest."""
    from controller_inbox.web import create_app

    held, passed = _passes_it_on(store, settings, attached=attached)
    client = TestClient(create_app(settings, store), headers=PAGE)
    detail = client.get(f"/api/mail/{passed}").json()
    files = {item["name"].rsplit(" › ", 1)[-1]: item for item in detail["attachments"]}
    letter, ours = files["letter.txt"], files["ours.txt"]
    assert not detail["locked"], "the colleague's email isn't held itself"
    assert letter["locked"] and "clip" not in letter and not letter.get("download")
    assert not ours["locked"] and "INV-4410" in ours["clip"] and ours["download"]
    assert not detail["has_original"] and not detail["original_downloads"] and detail["original_locked"]

    api, page = f"/api/mail/{passed}/files", f"/inbox/{passed}/files"
    for path in (f"{api}/{letter['n']}", f"{page}/{letter['n']}", f"{page}/{letter['n']}/download", f"{page}/{letter['n']}/view", f"/inbox/{passed}/original"):
        got = client.get(path)
        assert got.status_code == 403 and "held" in got.text and not _leaks(got.text), path
    assert client.post(f"/inbox/{passed}/open").status_code == 403
    assert client.get(f"{api}/{ours['n']}").status_code == 200 and client.get(f"{page}/{ours['n']}/download").status_code == 200
    for path in (f"/inbox/{passed}", f"/inbox/{passed}/preview", "/attachments"):
        text = html.unescape(client.get(path).text)
        assert f'{page}/{letter["n"]}"' not in text and f'{page}/{letter["n"]}/download' not in text, path
        assert f"/inbox/{passed}/original" not in text and "Invoice INV-90210 for PO-77812" not in text, path
    assert "INV-4410" in client.get("/attachments").text

    record_fraud_verdict(store, settings, held, verdict="safe")
    detail = client.get(f"/api/mail/{passed}").json()
    assert not any(item["locked"] for item in detail["attachments"]) and detail["has_original"] and not detail["original_locked"]
    assert client.get(f"{page}/{letter['n']}/download").status_code == 200 and client.get(f"/inbox/{passed}/original").status_code == 200


def test_how_the_files_changed_says_nothing_from_a_held_file_passed_on(store, settings):
    """The colleague's copy of the held letter isn't set beside another version of it in the email's trace."""
    from controller_inbox import links

    _held, passed = _passes_it_on(store, settings, attached=False)
    colleague = store.get_email(passed)
    letter = next(att for att in colleague.attachments if att.filename == "letter.txt")
    assert links.versions([colleague], left_out={letter.id}) == []
    from dataclasses import replace

    later = replace(colleague, id="later", received_at="2026-09-23T14:00:00+00:00",
                    attachments=[replace(letter, id="l2", sha256="other", extracted_text=letter.extracted_text.replace("5566773322", "1122334455"))])
    assert links.versions([colleague, later]), "two versions of one file, when neither is a held email's"
    assert links.versions([colleague, later], left_out={letter.id}) == []


def test_a_held_email_attached_by_a_colleague_still_asks_for_a_phone_call(store, settings):
    _held, passed = _passes_it_on(store, settings, attached=True)
    assert "bank_change_caution" in store.get_email(passed).flags


@pytest.mark.parametrize("reader", [True, False])
def test_after_a_scan_is_read_for_the_question_the_reply_is_still_without_the_quote(store, settings, monkeypatch, reader):
    """The email is taken from the store again once its pages were read, with what they say."""
    from controller_inbox import vision

    _held, passed = _passes_it_on(store, settings, attached=False)
    email = store.get_email(passed)
    ws = agent.Workspace(store, settings, [email], question="What does the attached file say?", current_id=passed)
    settings.vision_mode = "auto"
    for name, value in (
        ("can_render", True), ("available", True), ("busy", False), ("reads_by_default", reader), ("trusted_reader", True), ("estimate", 5.0),
        ("reading_model", "page-reader"), ("files_to_read", [(2, email.attachments[1], b"x", [1])]), ("read_pages", vision.Result()),
    ):
        monkeypatch.setattr(vision, name, lambda *_a, _value=value, **_k: _value)
    outcome: dict = {}
    list(assistant._vision_first(store, settings, ws, email, ws.question, outcome))
    assert outcome.get("ran") and "Marcus" in ws.sources[0].body_text and not _leaks(vars(ws.sources[0]))
