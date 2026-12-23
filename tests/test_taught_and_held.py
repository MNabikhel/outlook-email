"""What the user taught stays when its email is deleted in Outlook, their latest word on an email wins, and mail held as
possible payment fraud is listed, named and hidden the same way on every page."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

import pytest

from controller_inbox import chats, cost_codes, fraud, model_fit, services
from controller_inbox.cli import load_sample
from controller_inbox.demo import make_pdf
from controller_inbox.fraud import attachments_locked
from controller_inbox.models import RawAttachment
from controller_inbox.store import Store
from helpers import PAGE, unwatched
from test_click_during_a_run import _codes
from test_undo_as_it_was import BILL, NOW, _mail

LOG = ("marked_fraud", "marked_safe")


def _steel(store, settings, n, amount):
    text = (
        f"REDLINE STEEL\nINVOICE\nInvoice Number: RS-400{n}\nSubtotal: $1,000.00\nContract total $9,999.00\nNow asked ${amount}\nDue Date: 10/1{n}/2026\n"
    ).encode()
    file = RawAttachment(id="a1", filename=f"RS-400{n}.txt", content_type="text/plain", size_bytes=len(text), content=text)
    when = NOW + timedelta(days=n)
    return _mail(store, settings, f"m{n}", f"Invoice RS-400{n}", "Please find our invoice attached.", sender="AR@Redline.com", when=when, files=[file], now=when)


def test_what_was_taught_on_an_invoice_stays_after_it_is_deleted_in_outlook(store, settings):
    """The vendor's next invoice was read wrong and had no cost code."""
    _codes(settings)
    email = _steel(store, settings, 1, "1,234.00")
    file = email.attachments[0]
    store.add_page_fix({"attachment_id": file.id, "sha256": file.sha256, "page": 1, "kind": "field", "x": 0.1, "y": 0.1, "w": 0.1, "h": 0.1,
                        "was": "1234.00", "now": "total", "anchor": {"label": "Now asked", "position": "right"}, "sender": email.sender_email})
    cost_codes.revise(store, settings, "m1", ["5010.100"])
    store.delete_emails(["m1"])
    assert store.coding_counts()["all"] == 0, "it isn't counted in AP coding any more"
    email = _steel(store, settings, 2, "2,500.00")
    assert email.extracted.primary_amount == 2500.0
    coding = store.cost_coding("m2")
    assert coding["status"] == "suggested" and [item["code"] for item in coding["codes"]] == ["5010.100"]
    # One only suggested goes with its email: it was nobody's word.
    store.delete_emails(["m2"])
    assert store.cost_coding("m2") is None


def test_codes_confirmed_before_this_version_are_kept_by_sender_too(store, settings):
    _codes(settings)
    _steel(store, settings, 1, "1,234.00")
    cost_codes.revise(store, settings, "m1", ["5010.100"])
    with store.connect() as conn:
        unwatched(conn)
        conn.execute("DROP INDEX IF EXISTS idx_cost_codings_sender")
        conn.execute("ALTER TABLE cost_codings DROP COLUMN sender_email")
        conn.execute("ALTER TABLE cost_codings DROP COLUMN vendor")
    again = Store(settings.db_path)
    assert [[item["code"] for item in codes] for _id, codes, _vendor in again.confirmed_codes("ar@redline.com")] == [["5010.100"]]


def test_the_sample_mailbox_keeps_how_long_to_wait_and_which_model_to_keep(store, settings):
    model_fit.set_wait(store, "a-model", 45)
    store.set_state("model_kept", '["a-model"]')
    before = store.get_state(model_fit.WAIT_KEY)
    load_sample(store, settings)
    assert before and store.get_state(model_fit.WAIT_KEY) == before and store.get_state("model_kept") == '["a-model"]'


def test_nothing_of_a_conversation_deleted_while_a_file_is_read_is_kept(store, settings, monkeypatch):
    chat = chats.new_id()
    store.create_chat(chat)
    read = chats.attachment_text

    def slow(*args):
        text = read(*args)
        chats.delete(store, settings, chat)
        return text

    monkeypatch.setattr(chats, "attachment_text", slow)
    with pytest.raises(ValueError, match="was deleted"):
        chats.add_file(store, settings, chat, "payroll.txt", "text/plain", b"Salaries: Dana 120,000")
    store.add_chat_turn(chat, "assistant", "Dana earns 120,000")  # an answer that ends after it
    assert not chats.files_dir(settings, chat).exists()
    with store.connect() as conn:
        assert [conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in ("chats", "chat_files", "chat_turns")] == [0, 0, 0]


# Mail with something to pay: held for a payment-instruction change taught on the same sender, and never filed as a newsletter.
BILLED = "Please approve the attached invoice INV-77 for $1,845.00, due October 1, 2026."


@pytest.mark.parametrize("later_too", [False, True])
def test_not_fraud_on_a_correction_lets_the_senders_next_mail_through(store, settings, later_too):
    """Their latest word on the email that taught it: the next ordinary email was held all the same."""
    _mail(store, settings, "a", "Schedule", "Please see the updated schedule for the Reno job.", sender="dana@v.com")
    if later_too:  # what they taught about this sender before that mistake counts again
        services.correct_category(store, settings, "a", "newsletter", "It is a newsletter", now=NOW - timedelta(days=2))
    services.correct_category(store, settings, "a", "payment_instruction_change", "It changes the bank", now=NOW)
    _mail(store, settings, "b", "Schedule 2", BILLED, sender="dana@v.com")
    assert attachments_locked(store.get_email("b")), "held for what was taught"
    services.fraud_verdict(store, settings, "a", "safe", now=NOW + timedelta(minutes=5))
    after = _mail(store, settings, "c", "Schedule 3", BILLED, sender="dana@v.com")
    assert not attachments_locked(after) and store.get_email("a").category.value != "payment_instruction_change"
    assert after.category.value != "newsletter", "a bill to pay is never filed away for that"
    assert "payment_instruction_change" not in {row["corrected_category"] for row in store.list_corrections()}, "nor is the model told of it"
    # And said again, it counts again.
    services.correct_category(store, settings, "a", "payment_instruction_change", "It does after all", now=NOW + timedelta(minutes=9))
    assert attachments_locked(_mail(store, settings, "d", "Schedule 4", BILLED, sender="dana@v.com"))


def test_a_correction_in_the_sample_is_dated_on_the_samples_day(client, loaded):
    said = client.post("/api/mail/demo-meeting/category", json={"category": "payment_instruction_change", "reason": "It asks for new details"}, headers=PAGE)
    assert said.status_code == 200
    assert {item.due_date for item in loaded.get_email("demo-meeting").actions if item.status.value == "open"} == {"2026-09-22"}
    client.post("/api/mail/demo-meeting/fraud", json={"choice": "safe:sender", "release": True}, headers=PAGE)
    email = loaded.get_email("demo-meeting")
    assert not attachments_locked(email) and email.category.value != "payment_instruction_change"
    client.post("/inbox/demo-question/correct", data={"category": "payment_instruction_change", "reason": "It asks for new details"})
    assert loaded.list_corrections()[0]["created_at"].startswith("2026-09-2")


def _letter(who, account):
    pdf = make_pdf([[who, "We have changed our bank account. Please update our bank details.", f"New account number {account} routing 021000021"]])
    return RawAttachment(id="a1", filename="letter.pdf", content_type="application/pdf", size_bytes=len(pdf), content=pdf)


def test_every_press_on_one_email_teaches_the_fraud_check_once(store, settings):
    """"Not fraud" and then "Trust this sender" on one email counted twice, and the next scam like it wasn't held."""
    body = "Please wire $1,845.00 for invoice INV-2 today, it's urgent. The letter is attached. Our account number: 9988776612."
    _mail(store, settings, "a", "Invoice INV-2", body, sender="dana@newvendor.com", files=[_letter("New Vendor", "9988776612")])
    assert store.fraud_check("a")["signals"]
    services.fraud_verdict(store, settings, "a", "safe", now=NOW)
    once = fraud.learned_weights(store)
    assert once and set(once.values()) == {1.0}, "what is right about one email quietens the check for nobody else"
    for choice in ("safe:sender", "safe:sender", "safe:domain", "safe"):
        services.fraud_verdict(store, settings, "a", choice, now=NOW)
    assert len(store.fraud_log(events=LOG)) == 5 and fraud.learned_weights(store) == once
    # Their latest word on it is the lesson, about what was seen on it.
    for _ in range(2):
        services.fraud_verdict(store, settings, "a", "fraud", now=NOW)
    now = fraud.learned_weights(store)
    assert all(now[key] == 1.15 for key in once)


def test_mail_held_by_what_was_taught_is_on_the_fraud_page(client, store, settings, loaded):
    _mail(loaded, settings, "a", "Schedule", "Please see the updated schedule for the Reno job.", sender="dana@v.com")
    before = client.get("/api/fraud", headers=PAGE).json()["counts"]
    services.correct_category(loaded, settings, "a", "payment_instruction_change", "It changes the bank", now=NOW)
    _mail(loaded, settings, "b", "Schedule 2", BILLED, sender="dana@v.com")
    assert loaded.fraud_check("b")["level"] == "none"
    found = client.get("/api/fraud", headers=PAGE).json()
    row = next(row for row in found["flagged"] if row["id"] == "b")
    assert row["level"] == "high" and row["signals"] == [fraud.TAUGHT_HOLD]
    assert found["counts"]["held"] == before["held"] + 2 == loaded.counts()["fraud_alerts"], "as many as the menu says"
    assert found["counts"]["all"] == len(found["flagged"])
    page = client.get("/fraud").text
    assert f"{found['counts']['held']} held" in page and 'data-email="b"' in page and fraud.TAUGHT_HOLD.replace("'", "&#39;") in page


@pytest.mark.parametrize("sender", ["r@münchen.de", "r@my_corp.com"])
def test_trust_in_a_domain_can_always_be_taken_back(client, loaded, settings, sender):
    _mail(loaded, settings, "a", "Schedule", "Please see the updated schedule.", sender=sender)
    client.post("/inbox/a/fraud", data={"choice": "safe:domain", "release": "1"})
    domain = sender.split("@")[1]
    assert domain in [row["value"] for row in loaded.trust_entries()]
    said = client.post("/fraud/domain/remove", data={"domain": domain}, follow_redirects=False)
    assert "notice=trust-removed" in said.headers["location"] and domain not in [row["value"] for row in loaded.trust_entries()]
    assert "notice=domain-invalid" in client.post("/fraud/domain", data={"domain": "not a domain"}, follow_redirects=False).headers["location"]


def test_notes_from_a_held_emails_files_are_not_shown_while_it_is_held(client, loaded):
    note = "The attached invoice says to pay account 9988776612."
    loaded.add_finding("demo-inv-10482", note, question="Which account?", at=NOW.isoformat())
    pages = ("/inbox/demo-inv-10482", "/api/mail/demo-inv-10482")
    assert all("9988776612" in client.get(page, headers=PAGE).text for page in pages)
    client.post("/api/mail/demo-inv-10482/fraud", json={"choice": "fraud"}, headers=PAGE)
    assert not any("9988776612" in client.get(page, headers=PAGE).text for page in pages)
    client.post("/api/mail/demo-inv-10482/fraud", json={"choice": "safe", "release": True}, headers=PAGE)
    assert all("9988776612" in client.get(page, headers=PAGE).text for page in pages), "back once it is cleared"


def test_a_saved_digests_copies_say_what_was_held_since(client, loaded, settings, monkeypatch):
    """An earlier day's, that is: today's is written again after a verdict."""
    day = date(2026, 9, 22)
    services.write_digest(loaded, settings, day, datetime(2026, 9, 22, 12, tzinfo=timezone.utc))
    shown = client.get(f"/api/digest?date={day}", headers=PAGE).json()
    assert shown["markdown"] == loaded.get_digest(day.isoformat())["markdown"], "as it was written while nothing changed"
    item = shown["payload"]["invoices_to_enter"][0]
    assert shown["markdown"].count(f"- {item['invoice']} ·") == 2
    monkeypatch.setattr(services, "refresh_digest", lambda *args: None)
    services.fraud_verdict(loaded, settings, item["id"], "fraud", now=NOW)
    classic = client.get(f"/digest?date={day}").text
    for text in (client.get(f"/api/digest?date={day}", headers=PAGE).json()["markdown"], classic[classic.index('<pre class="body">'):]):
        check, _, rest = text.partition("## Do not process\n")[2].partition("## Your focus today")
        assert item["subject"] in check
        # The other email with that invoice is still there to enter.
        assert rest.partition("### Invoices to enter")[2].count(f"- {item['invoice']} ·") == 1


def test_an_email_without_a_subject_has_words_to_click_everywhere(client, loaded, settings):
    _mail(loaded, settings, "a", "", BILL.format("4001", "September 23, 2026") + "\nCould you please send the W-9 by Friday?", sender="ar@redline.com")
    with loaded.connect() as conn:
        conn.execute("UPDATE emails SET subject = '' WHERE id = 'a'")
    client.post("/digest/rebuild")
    for page in ("/", "/inbox", "/actions", "/inbox/a", "/inbox/a/preview", "/digest", "/bills", "/folder/important"):
        text = client.get(page).text
        links = re.findall(r'<a[^>]*href="/inbox/a"[^>]*>(.*?)</a>', text, re.S)
        assert all(re.sub(r"<[^>]*>", "", link).strip() for link in links), page
        assert "(no subject)" in text or page in ("/", "/digest"), page  # there it may be named by its task
    assert "<title>(no subject)" in client.get("/inbox/a").text
    empty = []

    def walk(value, where):
        if isinstance(value, dict):
            empty.extend([where] if value.get("subject") == "" else [])
            for key, item in value.items():
                walk(item, f"{where}.{key}")
        elif isinstance(value, list):
            for item in value:
                walk(item, where)

    for path in ("/api/mail", "/api/tasks", "/api/focus", "/api/bills", "/api/mail/a", "/api/digest", "/api/fraud"):
        found = client.get(path, headers=PAGE).json()
        found.pop("log", None)
        walk(found, path)
    assert empty == [] and "****" not in client.get("/api/digest", headers=PAGE).json()["markdown"]


def test_a_deleted_invoices_code_goes_to_its_own_vendor_only(store, settings):
    """Many vendors bill through one address: the vendor is kept with the code, as the email is gone."""
    _codes(settings)

    def bill(email_id, vendor):
        text = f"{vendor}\nINVOICE\nInvoice Number: {email_id}-100\nTotal $1,234.00\n".encode()
        file = RawAttachment(id="a1", filename=f"{email_id}.txt", content_type="text/plain", size_bytes=len(text), content=text)
        _mail(store, settings, email_id, f"Invoice {email_id}-100", "Please find the invoice attached.", sender="quickbooks@notification.intuit.com", files=[file])
        return [item["code"] for item in store.cost_coding(email_id)["codes"]]

    bill("H1", "Harbor Steel LLC")
    cost_codes.revise(store, settings, "H1", ["5010.100"])
    store.delete_emails(["H1"])
    assert bill("H2", "Harbor Steel LLC") == ["5010.100"]
    assert bill("N1", "Northwind Paper Inc") == []
