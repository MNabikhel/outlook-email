"""What you say about one email (a category, Not fraud, a table that isn't one) reaches mail like it, and nobody else's."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from controller_inbox import fixes, fraud, learn, senders, teach
from controller_inbox.fraud import record_fraud_verdict, set_domain_trust
from controller_inbox.models import DocumentType, RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from helpers import PAGE

NOW = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(minutes=5)
QB = "quickbooks@notification.intuit.com"
DANA = "dana@acme.com"
TIPS = ("New in QuickBooks: 5 tips", QB, "See what's new this month in QuickBooks. Unsubscribe here.")
LETTER = b"NOTICE\nOur bank details have changed. Please use the following account for the next payment: routing 021000021 account 9988776612."


def invoice(number: str, vendor: str = "Harbor Plumbing LLC", total: str = "18,400.00") -> list[tuple[str, bytes]]:
    text = f"INVOICE\n{vendor}\nInvoice Number: {number}\nInvoice Date: 09/18/2026\nDue Date: 12/30/2026\nTotal Due: ${total}\n"
    return [(f"{number}.txt", text.encode())]


@pytest.fixture
def mail(store, settings):
    sent = iter(range(10_000))

    def send(id_, subject, sender, body, *, name="", reply_to="", files=(), to=("me@acme.com",)):
        at = NOW - timedelta(days=1) + timedelta(seconds=next(sent))
        raw = RawMessage(
            id=id_, subject=subject, sender_name=name or sender.split("@")[0].title(), sender_email=sender, received_at=at,
            body_text=body, body_preview=body[:200], has_attachments=bool(files), source="folder", reply_to=reply_to, threading={"to": list(to)},
            attachments=[RawAttachment(id=str(n), filename=f, content_type="text/plain", size_bytes=len(d), content=d) for n, (f, d) in enumerate(files)],
        )
        return process_message(raw, store, settings, now=NOW)

    return send


@pytest.fixture
def correct(store, settings):
    def say(email_id, category, reason="that is what it is"):
        return learn.record_correction(store, settings, email_id=email_id, corrected_category=category, reason=reason)

    return say


def titles(email) -> list[str]:
    return [item.title for item in email.actions]


# Corrections -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("sender, first", [(QB, TIPS), (DANA, ("FW: Accounting Today weekly", DANA, "FYI, thought you might like this."))])
def test_a_newsletter_correction_never_files_away_mail_that_asks_for_something(mail, correct, sender, first):
    mail("t", *first)
    correct("t", "newsletter")
    bill = mail("inv", "Invoice INV-7781 from Harbor Plumbing", sender, "Attached is invoice INV-7781 for $18,400.00.", files=invoice("INV-7781"))
    assert bill.category == DocumentType.AP_INVOICE and bill.folder == "important"
    assert any("INV-7781" in title for title in titles(bill))
    wire = mail("w", "URGENT: wire needed today for closing", sender, "Please send the $42,000 wire to First Title today by 3 PM. Please approve it.")
    assert wire.folder == "important" and wire.importance.value in ("high", "critical") and wire.actions
    asked = mail("q", "Accrual question", sender, "Can you send me the September accrual schedule by tomorrow noon?")
    assert asked.category == DocumentType.REPLY_NEEDED and asked.actions
    late = mail("late", "Past due notice: account 5521", sender, "Your account is 45 days past due. The balance of $6,250.00 must be paid now to avoid service interruption.")
    assert late.category != DocumentType.NEWSLETTER
    assert not any("user_trained" in email.flags for email in (bill, wire, asked, late)), "the local model may read them"


def test_a_correction_still_files_mail_like_it(mail, correct):
    mail("t", *TIPS)
    correct("t", "newsletter")
    again = mail("t2", "3 ways to save time in QuickBooks", QB, "Tips and tricks this month. Unsubscribe here.")
    assert again.category == DocumentType.NEWSLETTER and "user_trained" in again.flags
    assert again.importance_reasons[0] == "Filed as Newsletter because you corrected “New in QuickBooks: 5 tips”"


def test_a_colleagues_subject_does_not_bury_another_colleagues_invoice(mail, correct):
    mail("x", "FW: Invoice", "bob@acme.com", "fun newsletter")
    correct("x", "newsletter")
    bill = mail("y", "FW: Invoice", "carol@acme.com", "Please pay invoice INV-7781 for $18,400.00.", files=invoice("INV-7781"))
    assert bill.category == DocumentType.AP_INVOICE and bill.actions


def test_a_correction_to_a_bill_makes_no_task_of_mail_with_nothing_to_enter(mail, correct):
    mail("c", "FW: Staples credit", DANA, "Staples credit memo CM-1 for $120.00 attached.")
    correct("c", "credit_memo")
    asked = mail("q", "Accrual question", DANA, "Can you send me the September accrual schedule by tomorrow noon?")
    assert asked.category == DocumentType.REPLY_NEEDED
    mail("t", *TIPS)
    correct("t", "ap_invoice")
    assert mail("t2", "3 ways to save time in QuickBooks", QB, "Tips and tricks this month. Unsubscribe here.").category != DocumentType.AP_INVOICE


def test_filing_again_leaves_mail_filed_before_the_correction(store, settings, mail, correct):
    old = [mail(f"i{n}", f"Invoice INV-77{n}", QB, f"Invoice INV-77{n} attached.", files=invoice(f"INV-77{n}")) for n in range(3)]
    note = mail("n", "Your monthly activity", QB, "Here is your activity this month.")
    before = [(email.category, titles(email)) for email in [*old, note]]
    mail("t", *TIPS)
    correct("t", "newsletter")
    with store.connect() as conn:
        conn.execute("UPDATE emails SET created_at = '2026-01-01T10:00:00+00:00'")
    for email in [*old, note]:
        fraud.refile_checked(store, settings, store.get_email(email.id))
    assert [(store.get_email(email.id).category, titles(store.get_email(email.id))) for email in [*old, note]] == before


def test_one_scam_in_a_colleagues_name_does_not_hold_all_their_mail(store, mail, correct):
    mail("h", "Updated ACH form", DANA, "Please see the note about the vendor account.")
    correct("h", "payment_instruction_change", "someone pretending to be Dana")
    assert fraud.attachments_locked(store.get_email("h"))
    lunch = mail("l", "Lunch Friday", DANA, "Lunch on Friday?")
    assert not fraud.attachments_locked(lunch)
    pays = mail("p", "Invoice INV-7781", DANA, "Please pay invoice INV-7781 for $18,400.00.", files=invoice("INV-7781"))
    assert not fraud.attachments_locked(pays) and learn.HELD_BEFORE in pays.importance_reasons, "said, not held"
    warned = mail("w", "Payment", DANA, "Please see attached and pay.", files=[("letter.txt", LETTER)])
    assert fraud.attachments_locked(warned)


def test_a_vendors_own_mail_is_still_held_after_you_taught_it(store, mail, correct):
    mail("h", "Statement", "ar@vendor-x.com", "Please see the statement.")
    correct("h", "payment_instruction_change", "they always try a bank switch")
    bill = mail("b", "Invoice 552", "ar@vendor-x.com", "Invoice 552, due December 30.", files=invoice("552"))
    assert fraud.attachments_locked(bill)
    assert fraud.attachments_locked(mail("l", "Holiday hours", "ar@vendor-x.com", "We are closed on Friday."))


def test_only_your_latest_word_on_an_email_teaches(store, mail, correct):
    mail("t", *TIPS)
    correct("t", "newsletter")
    correct("t", "notification")
    assert [row["corrected_category"] for row in store.list_corrections()] == ["notification"]
    assert store.correction_count() == 1
    assert mail("t2", "3 ways to save time", QB, "Tips and tricks this month. Unsubscribe here.").category == DocumentType.NOTIFICATION


def test_a_lesson_is_named_and_taken_back(store, settings, mail, correct):
    from controller_inbox.web import create_app

    mail("t", *TIPS)
    correct("t", "internal_fyi")
    mail("t2", "3 ways to save time in QuickBooks", QB, "Tips and tricks this month. Unsubscribe here.")
    client = TestClient(create_app(settings, store), headers=PAGE)
    filed, own = client.get("/api/mail/t2").json(), client.get("/api/mail/t").json()
    assert filed["lesson"]["said"].startswith("Filed as FYI because you corrected “New in QuickBooks: 5 tips”")
    assert own["lesson"] is None and own["corrected_by_you"] and not filed["corrected_by_you"]
    page = client.get("/inbox/t2").text
    assert f'/lessons/{filed["lesson"]["id"]}/forget' in page and "Corrected by you" not in client.get("/inbox").text.split("3 ways to save time")[1].split("</tr>")[0]
    listed = client.get("/api/settings").json()["lessons"]
    assert [(row["id"], row["subject"], row["category_label"]) for row in listed] == [(filed["lesson"]["id"], TIPS[0], "FYI")]
    assert f'/lessons/{listed[0]["id"]}/forget' in client.get("/settings").text

    said = client.post(f"/api/lessons/{listed[0]['id']}/forget").json()
    assert said["ok"] and "1 email" in said["message"]
    after = store.get_email("t2")
    assert "user_trained" not in after.flags and not any("because you corrected" in reason for reason in after.importance_reasons)
    assert store.get_email("t").category == DocumentType.INTERNAL_FYI, "the email you corrected stays"
    fraud.refile_checked(store, settings, store.get_email("t"))
    assert store.get_email("t").category == DocumentType.INTERNAL_FYI
    assert client.get("/api/settings").json()["lessons"] == [] and "New in QuickBooks" not in settings.training_path.read_text()
    assert "user_trained" not in mail("t3", "4 ways to save time in QuickBooks", QB, "Tips and tricks. Unsubscribe here.").flags
    assert client.post("/api/lessons/none/forget").status_code == 404
    assert client.post(f"/lessons/{listed[0]['id']}/forget", follow_redirects=False).status_code == 303


# The fraud check -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("sender", ["scanner@acme.com", QB, "joe.plumb@gmail.com", "ar@harbor.example"])
@pytest.mark.parametrize("scope", ["sender", "domain"])
def test_trust_never_silences_a_letter_that_changes_bank_details(store, settings, mail, sender, scope):
    if scope == "domain" and sender.endswith("gmail.com"):
        pytest.skip("free mail can't be trusted as a whole")
    mail("t", "Hello", sender, "Hi there, monthly file.")
    record_fraud_verdict(store, settings, "t", verdict="safe", scope=scope)
    letter = mail("l", "Documents", sender, "Please see attached.", files=[("l.txt", LETTER)])
    assert store.fraud_check("l")["level"] == "caution"
    assert "Confirm the bank-detail change by phone before paying" in titles(letter) and letter.folder == "important"
    mail("w", "Invoice 992", sender, "Please wire $24,000 today per the attached.", reply_to="zed@evil.example", files=[("l.txt", LETTER)])
    assert store.fraud_check("w")["level"] == "high"


def _stranger(mail, n=""):
    mail(f"s{n}", "Invoice", f"ar@pine{n}.example", "Please wire $24,000 today per the attached.", reply_to="zed@evil.example", files=[("l.txt", LETTER)])
    mail(f"m{n}", "Invoice", f"ar@oak{n}.example", "Please pay the invoice of $24,000.00.", reply_to="pay@evil.example")
    return [f"s{n}", f"m{n}"]


def test_not_fraud_on_one_email_never_quietens_the_check_for_another_sender(store, settings, mail):
    before = [store.fraud_check(id_)["level"] for id_ in _stranger(mail)]
    assert before == ["high", "caution"]
    for n in range(4):
        mail(f"q{n}", f"Invoice 10{n}", QB, f"Please pay $1,{n}00.00.", reply_to=f"ar@vendor{n}.example")
        for _press in range(2):
            record_fraud_verdict(store, settings, f"q{n}", verdict="safe")
    assert [store.fraud_check(id_)["level"] for id_ in _stranger(mail, "2")] == before
    assert all(weight >= 1 for weight in fraud.learned_weights(store).values())


def test_not_fraud_is_remembered_for_that_senders_own_reply_address(store, settings, mail):
    first = mail("q", "Invoice 100", QB, "Please pay $1,000.00.", reply_to="ar@harbor.example")
    assert store.fraud_check(first.id)["level"] == "caution"
    record_fraud_verdict(store, settings, "q", verdict="safe")
    mail("q2", "Invoice 101", QB, "Please pay $1,100.00.", reply_to="ar@harbor.example")
    mail("q3", "Invoice 102", QB, "Please pay $1,100.00.", reply_to="ar@other.example")
    assert (store.fraud_check("q2")["level"], store.fraud_check("q3")["level"]) == ("none", "caution")


def test_several_presses_on_one_email_count_once(store, settings, mail):
    mail("x", "Invoice", "ar@pine.example", "Please pay the invoice of $24,000.00.", reply_to="pay@evil.example")
    for _press in range(3):
        record_fraud_verdict(store, settings, "x", verdict="fraud")
    assert fraud.learned_weights(store)["reply_to_mismatch"] == 1.15


def test_a_report_puts_no_warning_on_ordinary_invoices(store, settings, mail):
    for n in range(4):
        mail(f"bad{n}", "Pay", f"ar@bad{n}.example", "Please pay the invoice of $900.00 today. Account number 5566778899, routing 021000021.")
        record_fraud_verdict(store, settings, f"bad{n}", verdict="fraud")
    mail("p", "Hello", "ar@pine.example", "Hello, nice to meet you.")
    mail("b", "Invoice 883", "ar@pine.example", "Please pay the invoice of $900.00. Account number 4433221100, routing 021000021.")
    assert store.fraud_check("b")["level"] == "none"


def _many_domains(store, count):
    with store.connect() as conn:
        for n in range(count):
            for k in range(3):
                conn.execute(
                    "INSERT INTO emails (id, subject, sender_email, received_at, flags, source) VALUES (?, 'News', ?, '2026-09-01T10:00:00+00:00', '[]', 'folder')",
                    (f"n{n}-{k}", f"news@{chr(97 + n % 26)}{n}letters{n * 7919 % 1000}.example"),
                )


def test_a_lookalike_of_a_vendor_who_seldom_writes_is_seen_in_a_big_mailbox(store, mail):
    for n in range(2):
        mail(f"v{n}", "Statement", "ar@steadyharborsupply.com", "Here is the statement.")
    _many_domains(store, 400)
    mail("s", "Invoice 5", "ar@steadyharborsuply.com", "Please pay invoice 5 for $9,000.00 by wire.")
    assert "lookalike_domain" in {signal["key"] for signal in store.fraud_check("s")["signals"]}


def test_the_real_vendor_is_no_lookalike_of_a_scam(store, settings, mail):
    for n in range(2):
        mail(f"s{n}", "Bank", "ar@harborpointgr0up.com", LETTER.decode())
    record_fraud_verdict(store, settings, "s1", verdict="fraud", scope="domain")
    mail("real", "Invoice 55", "ar@harborpointgroup.com", "Please pay invoice 55 for $900.00.")
    assert "lookalike_domain" not in {signal["key"] for signal in store.fraud_check("real")["signals"]}


def test_gift_cards_asked_for_under_a_trusted_name_ask_for_a_call(store, settings, mail):
    mail("t", "Hello", "boss@acme.com", "Hi there.")
    set_domain_trust(store, settings, "acme.com")
    asked = mail("g", "Quick favour", "boss@acme.com",
                 "I'm in a meeting all day. Please buy 10 Apple gift cards for $200 each today and send me the codes. Keep this between us.")
    assert store.fraud_check("g")["level"] == "caution" and not fraud.attachments_locked(asked)
    assert asked.folder == "important" and "gift cards" in asked.summary
    assert "Call them before buying gift cards or sending codes" in titles(asked)


# What was shown on a page ----------------------------------------------------------------------------------------


def test_whose_mail_an_address_sends(mail):
    cases = {(QB, ""): "service", (DANA, ""): "colleague", ("scanner@lobby.example", ""): "colleague", ("ar@harbor.example", ""): "",
             ("no-reply@portal.example", "ar@harbor.example"): "service", ("ar@mail.harbor.com", "ar@harbor.com"): ""}
    for n, ((sender, reply_to), said) in enumerate(cases.items()):
        assert senders.many_senders(mail(f"c{n}", "Hello", sender, "Hello.", reply_to=reply_to)) == said, sender


def _shown(store, email, kind, **more):
    att = email.attachments[0]
    row = {"kind": kind, "x": 0.1, "y": 0.4, "w": 0.8, "h": 0.2, "was": "", "now": "", "anchor": {}, **more}
    store.add_page_fix({**row, "attachment_id": att.id, "sha256": att.sha256, "page": 1, "sender": email.sender_email})


def test_what_you_show_on_one_vendors_page_is_not_learnt_for_anothers_from_the_same_address(store, mail):
    alpha = mail("a", "Invoice A-1", QB, "Attached.", name="Alpha Tools", files=invoice("A-1", "Alpha Tools LLC"))
    beta = mail("b", "Invoice B-1", QB, "Attached.", name="Beta Freight", files=invoice("B-1", "Beta Freight Inc"))
    alpha2 = mail("a2", "Invoice A-2", QB, "Attached.", name="Alpha Tools", files=invoice("A-2", "Alpha Tools LLC"))
    _shown(store, alpha, "not_table")
    _shown(store, alpha, "field", now="total", anchor={"label": "Amount now", "position": "right"})
    _shown(store, alpha, "text", was="Alfa", now="Alpha")
    assert [fix["kind"] for fix in senders.fixes_for(store, beta)] == ["text"]
    assert len(senders.fixes_for(store, alpha2)) == 3
    assert teach.templates(store, beta) == [] and [one["field"] for one in teach.templates(store, alpha2)] == ["total"]


def test_a_table_hidden_by_an_earlier_fix_is_named():
    found = [{"x": 0.1 + 0.2 * n, "y": 0.4, "w": 0.1, "h": 0.02, "text": word} for n, word in enumerate(["Description", "Qty", "Rate", "Amount"])]
    box = {"x": 0.09, "y": 0.39, "w": 0.8, "h": 0.2}
    lesson = {**fixes.table_fix(found, box, "not_table"), "id": "f1"}
    hidden: list[dict] = []
    assert fixes.tables(found, [{"id": "t1", "label": "Table 1", "box": box}], [], [lesson], hidden=hidden) == []
    assert hidden == [{"box": box, "label": "Table 1"}]
    shown = [{**fixes.table_fix(found, box, "table"), "id": "f2"}]
    hidden.clear()
    fixes.tables(found, [{"id": "t1", "label": "Table 1", "box": box}], shown, [lesson], hidden=hidden)
    assert hidden == [], "you asked for it back"


def test_the_model_is_told_of_a_correction_only_for_mail_like_it(store, mail, correct):
    from controller_inbox.reading import build_packet

    mail("t", *TIPS)
    correct("t", "newsletter")
    other, same = mail("o", "Your monthly activity", QB, "Here is it."), mail("s", "New in QuickBooks: 7 tips", QB, "Tips.")
    told = [build_packet(email, store.list_corrections())["saved_corrections_for_sender"] for email in (other, same)]
    assert told[0] == [] and len(told[1]) == 1


def test_an_earlier_correction_counts_again_when_the_later_one_was_wrong(store, settings, mail, correct):
    from controller_inbox import services

    plain = "Please see the updated schedule for the Reno job."
    mail("a", "Schedule", "dana@v.com", plain)
    correct("a", "newsletter")
    correct("a", "payment_instruction_change")
    assert fraud.attachments_locked(mail("b", "Schedule 2", "dana@v.com", plain))
    services.fraud_verdict(store, settings, "a", "safe")
    assert mail("c", "Schedule 3", "dana@v.com", plain).category == DocumentType.NEWSLETTER
    learn.forget(store, settings, store.list_corrections()[0]["id"])
    assert store.list_corrections() == [], "nor does the one before it teach then"
