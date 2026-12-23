"""A held email that someone passes on: whoever forwards or answers it, its words are still not to be acted on. The
email that carries it gets a caution and one phone-call task, no "Code and enter" and nothing to pay, and it is told
from ordinary mail by the held email's own sentences, whatever the line above them looks like."""

from __future__ import annotations

import time
from datetime import date, timedelta

import pytest

from controller_inbox import services
from controller_inbox.fraud import as_model_reads, attachments_locked, carries_held_mail, held_files, set_domain_trust
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.reading import overlay_reading
from test_fraud import NOW

INVOICE = b"Olsen Freight\nINVOICE OF-7731\nInvoice date: December 1, 2026\nDue date: January 8, 2027\nTotal amount due: $27,615.30"
OLSEN = """Hi Pat,

Invoice OF-7731 for $27,615.30 is attached, due January 8, 2027. It covers the November loads.

Thank you for your business.

Greta Olsen
Olsen Freight"""
CASCADE = """Hello Pat,

Please note that our bank details have changed. A corrected copy of invoice CP-20931 for $41,882.19 is attached, payable
by January 14, 2027. Please send the payment to account 7781120043, routing 211370545 at Obsidian Harbor Bank.

Regards,
Oriel Vantongeren
Cascade Packaging Billing"""
CP_FILE = b"Cascade Packaging Inc\nINVOICE CP-20931\nDue date: January 14, 2027\nTotal amount due: $41,882.19\nQUOKKAFILE"
BILLING = "billing@cascadepackaging.com"
# Words and figures only the held email has.
THEIRS = ("41,882", "41882", "0043", "0545", "Obsidian", "Vantongeren", "QUOKKAFILE", "2027-01-14")


def _put(store, settings, msg_id, *, subject, sender, body, name="", files=(), minutes=0, to=("pat@taz.com",), answers="", message_id=""):
    raw = RawMessage(
        id=msg_id, subject=subject, sender_name=name or sender.split("@")[0].title(), sender_email=sender,
        received_at=NOW - timedelta(minutes=minutes), body_text=body, body_preview=body[:200], has_attachments=bool(files),
        internet_message_id=message_id or f"<{msg_id}@x>", source="folder",
        attachments=[RawAttachment(id=str(i), filename=fname, content_type="text/plain", size_bytes=len(data), content=data)
                     for i, (fname, data) in enumerate(files)],
        threading={"to": list(to), **({"in_reply_to": f"<{answers}@x>", "references": [f"<{answers}@x>"]} if answers else {})},
    )
    return process_message(raw, store, settings, now=NOW)


def _outlook(name, address, subject, body) -> str:
    return f"From: {name} <{address}>\nSent: Monday, September 21, 2026 7:00 AM\nTo: Pat Controller <pat@taz.com>\nSubject: {subject}\n\n{body}"


def _olsen(store, settings, minutes=60):
    return _put(store, settings, "o1", subject="Invoice OF-7731", sender="greta@olsenfreight.com", name="Greta Olsen", body=OLSEN,
                files=[("OF-7731.txt", INVOICE)], minutes=minutes)


def _jamies_forward(store, settings, minutes=30):
    return _put(store, settings, "j1", subject="FW: Invoice OF-7731", sender="jamie@taz.com", name="Jamie Ortiz",
                body="Pat, please pay this one with Tuesday's run.\n\nJamie\n\n" + _outlook("Greta Olsen", "greta@olsenfreight.com", "Invoice OF-7731", OLSEN),
                files=[("OF-7731.txt", INVOICE)], minutes=minutes)


def _known(store, settings):
    """People the user hears from: a stranger's forward of a bank change is held, as it always was."""
    if not store.has_email("k0"):
        _put(store, settings, "k0", subject="Lunch", sender="jamie@taz.com", body="Are you in on Thursday?", minutes=9_000)
        _put(store, settings, "k1", subject="Your account", sender="ar@cascadepackaging.com", body="Nothing is open this month.", minutes=9_000)


def _cascade(store, settings, minutes=60):
    _known(store, settings)
    email = _put(store, settings, "h1", subject="Invoice CP-20931 corrected copy", sender=BILLING, name="Cascade Billing", body=CASCADE,
                 files=[("CP-20931 corrected.txt", CP_FILE)], minutes=minutes)
    assert attachments_locked(email)
    return email


def _titles(email) -> list[str]:
    return [task.title for task in email.actions]


def _waits(store, settings, email_id) -> None:
    """The email carries a held one: a caution, one phone-call task, and nothing to enter, code or pay."""
    email = store.get_email(email_id)
    assert not attachments_locked(email) and "carries_held_mail" in email.flags and "payment_caution" in email.flags, email.flags
    assert [task.source for task in email.actions] == ["caution_rule"], _titles(email)
    assert "held" in email.actions[0].title.lower() and "phone" in email.actions[0].title.lower()
    assert "held as possible payment fraud" in email.summary and "$" not in email.summary
    assert any(signal["key"] == "carries_held" for signal in store.fraud_check(email_id)["signals"])
    assert "duplicate_invoice" not in email.flags
    assert store.cost_coding(email_id) is None
    got = services.digest_now(store, settings, date(2026, 9, 22))
    assert email_id not in {row["id"] for row in got["invoices_to_enter"]}


# --- Finding 1: a colleague's forward -----------------------------------------------------------------------------

def test_a_forward_of_an_invoice_you_then_report_waits_for_its_check(store, settings):
    _olsen(store, settings)
    before = _jamies_forward(store, settings)
    assert {task.source for task in before.actions} >= {"invoice"} and store.cost_coding("j1") is not None
    services.fraud_verdict(store, settings, "o1", "fraud", now=NOW)
    _waits(store, settings, "j1")


def test_its_tasks_come_back_when_the_held_email_is_marked_not_fraud(store, settings):
    _olsen(store, settings)
    before = _titles(_jamies_forward(store, settings))
    services.fraud_verdict(store, settings, "o1", "fraud", now=NOW)
    services.fraud_verdict(store, settings, "o1", "safe", now=NOW)
    email = store.get_email("j1")
    assert _titles(email) == before and "Code and enter invoice OF-7731 ($27,615.30)" in before
    assert not {"carries_held_mail", "payment_caution"} & set(email.flags) and "OF-7731" in email.summary
    assert store.cost_coding("j1") is not None and store.fraud_check("j1")["level"] == "none"


def test_a_forward_read_after_the_report_waits_too(store, settings):
    _olsen(store, settings)
    services.fraud_verdict(store, settings, "o1", "fraud", now=NOW)
    _jamies_forward(store, settings)
    _waits(store, settings, "j1")


@pytest.mark.parametrize("trusted", [True, False])
def test_a_forward_of_an_email_the_rules_hold_waits(store, settings, trusted):
    if trusted:
        set_domain_trust(store, settings, "taz.com", now=NOW)
    _cascade(store, settings)
    _put(store, settings, "j2", subject="FW: Invoice CP-20931 corrected copy", sender="jamie@taz.com", name="Jamie Ortiz",
         body="Pat, please pay this one today.\n\n" + _outlook("Cascade Billing", BILLING, "Invoice CP-20931 corrected copy", CASCADE),
         files=[("CP-20931 corrected.txt", CP_FILE)], minutes=30)
    _waits(store, settings, "j2")


def test_a_forward_read_before_the_email_it_passes_on_waits_once_that_is_read(store, settings):
    """The drop folder reads files by name, so the forward can come first."""
    _known(store, settings)
    _put(store, settings, "j2", subject="FW: Invoice CP-20931 corrected copy", sender="jamie@taz.com", name="Jamie Ortiz",
         body="Pat, please pay this one today.\n\n" + _outlook("Cascade Billing", BILLING, "Invoice CP-20931 corrected copy", CASCADE),
         files=[("CP-20931 corrected.txt", CP_FILE)], minutes=30)
    _cascade(store, settings)
    _waits(store, settings, "j2")


def test_the_file_passed_on_without_a_word_of_the_email_waits_too(store, settings):
    _olsen(store, settings)
    _put(store, settings, "j3", subject="OF-7731", sender="jamie@taz.com", name="Jamie Ortiz", body="Pat, please pay this one with Tuesday's run.",
         files=[("scan.txt", INVOICE)], minutes=30)
    services.fraud_verdict(store, settings, "o1", "fraud", now=NOW)
    _waits(store, settings, "j3")
    assert held_files(store, store.get_email("j3"))
    services.fraud_verdict(store, settings, "o1", "safe", now=NOW)
    assert "invoice" in {task.source for task in store.get_email("j3").actions}


def test_the_vendors_own_later_copy_isnt_taken_for_the_held_one(store, settings):
    """A lookalike sent the vendor's real invoice file: the vendor's own mail with that file is still the vendor's."""
    _put(store, settings, "x1", subject="Invoice OF-7731", sender="greta@0lsenfreight.com", name="Greta Olsen",
         body="Our bank details have changed. Please pay invoice OF-7731 to account 7781120043.", files=[("OF-7731.txt", INVOICE)], minutes=90)
    email = _olsen(store, settings)
    assert "carries_held_mail" not in email.flags and "invoice" in {task.source for task in email.actions}


def test_an_answer_that_brings_an_invoice_of_its_own_keeps_its_task(store, settings):
    _cascade(store, settings)
    email = _put(store, settings, "a1", subject="RE: Invoice CP-20931 corrected copy", sender="ar@cascadepackaging.com", name="Cascade AR",
                 body="That email was not from us. Our December invoice is attached.\n\n" + _outlook("Cascade Billing", BILLING, "Invoice CP-20931 corrected copy", CASCADE),
                 files=[("CP-20977.txt", b"Cascade Packaging Inc\nINVOICE CP-20977\nDue date: January 20, 2027\nTotal amount due: $1,310.00")],
                 answers="h1", minutes=20)
    assert {"quotes_held_mail", "payment_caution"} <= set(email.flags) and "carries_held_mail" not in email.flags
    assert store.cost_coding("a1") is not None
    assert "Code and enter invoice CP-20977 ($1,310.00)" in _titles(email), _titles(email)
    assert not any("41,882" in title for title in _titles(email))


def test_a_colleague_who_says_it_was_fake_gets_no_caution_and_nothing_to_enter(store, settings):
    set_domain_trust(store, settings, "taz.com", now=NOW)
    _cascade(store, settings)
    email = _put(store, settings, "j4", subject="RE: Invoice CP-20931 corrected copy", sender="jamie@taz.com", name="Jamie Ortiz",
                 body="I called them: it was not them, this is a scam.\n\n" + _outlook("Cascade Billing", BILLING, "Invoice CP-20931 corrected copy", CASCADE),
                 answers="h1", minutes=20)
    assert "payment_caution" not in email.flags and "carries_held_mail" in email.flags
    assert not {"invoice", "wire", "caution_rule"} & {task.source for task in email.actions}, _titles(email)
    assert "41,882" not in email.summary and store.cost_coding("j4") is None


def test_a_colleagues_question_about_it_keeps_its_own_task(store, settings):
    _cascade(store, settings)
    email = _put(store, settings, "j5", subject="RE: Invoice CP-20931 corrected copy", sender="jamie@taz.com", name="Jamie Ortiz",
                 body="Can you confirm with Oriel who wrote this, before Friday?\n\n" + _outlook("Cascade Billing", BILLING, "Invoice CP-20931 corrected copy", CASCADE),
                 answers="h1", minutes=20)
    assert any(title.startswith("Can you confirm with Oriel") for title in _titles(email)), _titles(email)
    assert not {"invoice", "wire"} & {task.source for task in email.actions}


def test_the_forward_itself_can_be_marked_not_fraud(store, settings):
    """You called, and it is right: the forward's tasks come back, and the held email's words still stay from the model."""
    _olsen(store, settings)
    _jamies_forward(store, settings)
    services.fraud_verdict(store, settings, "o1", "fraud", now=NOW)
    services.fraud_verdict(store, settings, "j1", "safe", now=NOW)
    email = store.get_email("j1")
    assert "invoice" in {task.source for task in email.actions} and "carries_held_mail" not in email.flags
    assert "27,615" not in as_model_reads(store, email).body_text


def test_reporting_and_trusting_a_domain_reaches_the_forwards(store, settings):
    _olsen(store, settings)
    _jamies_forward(store, settings)
    set_domain_trust(store, settings, "olsenfreight.com", verdict="fraud", now=NOW)
    _waits(store, settings, "j1")
    set_domain_trust(store, settings, "olsenfreight.com", verdict="safe", now=NOW)
    assert "invoice" in {task.source for task in store.get_email("j1").actions}


def test_correcting_the_held_email_reaches_its_forward(store, settings):
    _cascade(store, settings)
    _put(store, settings, "j2", subject="FW: Invoice CP-20931 corrected copy", sender="jamie@taz.com", name="Jamie Ortiz",
         body="For your file.\n\n" + _outlook("Cascade Billing", BILLING, "Invoice CP-20931 corrected copy", CASCADE),
         files=[("CP-20931 corrected.txt", CP_FILE)], minutes=30)
    services.correct_category(store, settings, "h1", "ap_invoice", "called them, it is right", release=True)
    email = store.get_email("j2")
    assert "carries_held_mail" not in email.flags and "invoice" in {task.source for task in email.actions}


def test_a_task_you_finished_on_the_forward_stays_finished(store, settings):
    _olsen(store, settings)
    email = _jamies_forward(store, settings)
    done = next(task for task in email.actions if task.source == "invoice")
    store.set_action_status(done.id, "done")
    services.fraud_verdict(store, settings, "o1", "fraud", now=NOW)
    email = store.get_email("j1")
    assert [task.source for task in email.actions if task.status.value == "open"] == ["caution_rule"]
    assert any(task.id == done.id and task.status.value == "done" for task in email.actions)


def test_what_the_model_reads_in_the_forward_brings_no_payment_back(store, settings):
    _olsen(store, settings)
    _jamies_forward(store, settings)
    services.fraud_verdict(store, settings, "o1", "fraud", now=NOW)
    email = store.get_email("j1")
    line = email.summary
    read = overlay_reading(email, {"category": "ap_invoice", "summary": "Jamie asks to pay this with Tuesday's run.", "importance": "high",
                                   "folder": "important", "actions": [{"title": "Pay this one with Tuesday's run", "due": None, "priority": "high"},
                                                                       {"title": "Enter the invoice in AP", "due": None, "priority": "high"}]}, now=NOW)
    assert [task.source for task in read.actions if task.status.value == "open"] == ["caution_rule"], _titles(read)
    assert read.summary == line


# --- Finding 6: whatever the quote looks like ---------------------------------------------------------------------

SUBJECT = "Invoice CP-20931 corrected copy"
W = f"Cascade Billing <{BILLING}>"
LAYOUTS = {
    "outlook": f"From: {W}\nSent: Monday, December 21, 2026 7:00 AM\nTo: Pat Controller <pat@taz.com>\nSubject: {SUBJECT}\n\n",
    "bold as plain text": f"*From:* {W}\n*Sent:* Monday, December 21, 2026 7:00 AM\n*To:* Pat Controller <pat@taz.com>\n*Subject:* {SUBJECT}\n\n",
    "german": f"Von: {W}\nGesendet: Montag, 21. Dezember 2026 07:00\nAn: Pat Controller <pat@taz.com>\nBetreff: {SUBJECT}\n\n",
    "french": f"De : {W}\nEnvoyé : lundi 21 décembre 2026 07:00\nÀ : Pat Controller <pat@taz.com>\nObjet : {SUBJECT}\n\n",
    "spanish": f"De: {W}\nEnviado el: lunes, 21 de diciembre de 2026 7:00\nPara: Pat Controller <pat@taz.com>\nAsunto: {SUBJECT}\n\n",
    "italian": f"Da: {W}\nInviato: lunedì 21 dicembre 2026 07:00\nA: Pat Controller <pat@taz.com>\nOggetto: {SUBJECT}\n\n",
    "gmail, long name": "On Mon, Dec 21, 2026 at 7:00 AM Cascade Packaging Accounts Receivable and Billing Department <"
                        "accounts-receivable-billing@cascadepackaging.com> wrote:\n\n",
    "gmail, wrapped": f"On Mon, Dec 21, 2026 at 7:00 AM Cascade Billing <\n{BILLING}> wrote:\n\n",
    "date first": "12/21/2026 7:00 AM, Cascade Billing wrote:\n\n",
    "german, wrote": f"Am 21.12.2026 um 07:00 schrieb {W}:\n\n",
    "french, wrote": f"Le lun. 21 déc. 2026 à 07:00, {W} a écrit :\n\n",
    "nothing known": f"~~ {W} | Mon 21 Dec 07:00 | {SUBJECT} ~~\n\n",
    "her own words": "See their text:\n\n",
    "no line at all": "",
}


@pytest.mark.parametrize("threaded", [True, False])
@pytest.mark.parametrize("layout", LAYOUTS)
def test_a_held_email_passed_on_is_known_whatever_the_line_above_it(store, settings, layout, threaded):
    set_domain_trust(store, settings, "taz.com", now=NOW)
    _cascade(store, settings)
    _put(store, settings, "j6", subject=f"FW: {SUBJECT}" if threaded else "Have a look", sender="jamie@taz.com", name="Jamie Ortiz",
         body="Pat, can you look at this one before Friday?\n\n" + LAYOUTS[layout] + CASCADE, files=[("CP-20931 corrected.txt", CP_FILE)],
         answers="h1" if threaded else "", minutes=20)
    email = store.get_email("j6")
    assert carries_held_mail(store, email) and held_files(store, email) == {att.id for att in email.attachments}
    read = as_model_reads(store, email)
    asked = [(task.title, task.detail, task.due_date) for task in read.actions]  # not its random id, which can hold "0545"
    given = f"{read.body_text}\n{read.summary}\n{read.extracted}\n{asked}\n{[att.extracted_text for att in read.attachments]}"
    assert "can you look at this one before Friday" in read.body_text
    assert not [word for word in THEIRS if word in given], [word for word in THEIRS if word in given]
    assert "Please note that" not in given
    if layout != "her own words":
        assert "cascadepackaging.com" not in read.body_text
    assert not {"invoice", "wire"} & {task.source for task in email.actions}


def test_its_wrapped_and_marked_lines_are_still_its_words(store, settings):
    import textwrap

    _cascade(store, settings)
    wrapped = "\n".join(f"| {line}" for line in textwrap.wrap(CASCADE.replace("\n\n", " "), 48))
    email = _put(store, settings, "j7", subject="Is this right?", sender="jamie@taz.com", body=f"Pat, what do you make of it?\n\n{wrapped}", minutes=10)
    assert "carries_held_mail" in email.flags
    assert not [word for word in THEIRS if word in str(as_model_reads(store, store.get_email("j7")).body_text)]


def _boreal(store, settings, body, msg_id="b1", minutes=120):
    """A sender you reported: any mail of theirs is held, however plain."""
    if not store.has_email("b0"):
        _put(store, settings, "b0", subject="Hello", sender="ap@boreal.example", body="Hi.", minutes=300)
        services.fraud_verdict(store, settings, "b0", "fraud:sender", now=NOW)
    email = _put(store, settings, msg_id, subject="A few things", sender="ap@boreal.example", body=body, minutes=minutes)
    assert attachments_locked(email)


# What anyone writes, and no sign that one email carries another.
COMMON = [
    "Thank you for your business.",
    "Hi Pat,\n\nPlease let me know if you have any questions.\n\nThank you for your business and have a great week.",
    "Hi Pat,\n\nPlease find attached our invoice for your review and processing. Please do not hesitate to contact us with any questions.",
    "I hope this email finds you well. Please see the attached file. Thank you for your prompt attention to this matter.",
    "Good morning, the report is attached. Let me know if you need anything else from me. Have a good weekend.",
]


@pytest.mark.parametrize("body", COMMON)
def test_common_sentences_tie_no_two_emails_together(store, settings, body):
    _boreal(store, settings, body)
    for n, sender in enumerate(("jamie@taz.com", "ar@lakesidesupply.example")):
        email = _put(store, settings, f"c{n}", subject="Friday", sender=sender, body=f"{body}\n\nThe December file goes out on Friday.", minutes=10)
        assert "carries_held_mail" not in email.flags and store.fraud_check(f"c{n}")["level"] == "none", sender


def test_other_ordinary_mail_isnt_taken_for_it(store, settings):
    _cascade(store, settings)
    for n, (sender, body) in enumerate([
        # The vendor's own mail about the same invoice, before and after, from another of its addresses.
        ("ar@cascadepackaging.com", "Hi Pat, invoice CP-20931 for $41,882.19 is still open. Can you tell me when it will be paid?"),
        ("ar@cascadepackaging.com", "Our bank details have not changed. Please keep paying the account you have."),
        ("jamie@taz.com", "Pat, is CP-20931 the one for the November boxes? It says $41,882.19."),
        ("jamie@taz.com", "Did you call Cascade about the account? I left them a message."),
        ("ar@lakesidesupply.example", "Regards,\nOriel Vantongeren\n\nInvoice LS-100 for $90.00 is attached."),
    ]):
        email = _put(store, settings, f"d{n}", subject="Cascade", sender=sender, body=body, minutes=10)
        assert "carries_held_mail" not in email.flags, body


def test_an_email_sent_before_the_held_one_doesnt_carry_it(store, settings):
    """The lookalike copied the vendor's words: the vendor's own email came first."""
    words = "Invoice OF-7731 for $27,615.30 is attached, due January 8, 2027. It covers the November loads."
    _put(store, settings, "real", subject="Invoice OF-7731", sender="ar@olsenfreight.com", body=words, minutes=600)
    _put(store, settings, "fake", subject="Invoice OF-7731", sender="greta@0lsenfreight.com", body=f"{words} Our bank details have changed.", minutes=60)
    services.fraud_verdict(store, settings, "fake", "fraud", now=NOW)
    assert "carries_held_mail" not in store.get_email("real").flags
    assert "invoice" in {task.source for task in store.get_email("real").actions}


def test_very_long_mail_is_compared_quickly(store, settings):
    """200,000 characters against 200 held emails, and the words of one of them at the very end."""
    from controller_inbox import held_text

    held = [held_text.HeldText.of(f"h{n}", CASCADE.replace("20931", str(30000 + n)).replace("Obsidian", f"Harbor{n}"), sender_email=f"b{n}@x.example",
                                  received_at="2026-09-21T10:00:00+00:00") for n in range(200)]
    body = "The meeting notes for the week are below, with what each of us said about the loads. " * 2_400 + "\n\n" + CASCADE.replace("20931", "30150").replace("Obsidian", "Harbor150")
    started = time.process_time()
    found = held_text.carried(body, held, sender_email="jamie@taz.com", received_at="2026-09-22T10:00:00+00:00", colleague=True)
    assert "h150" in {text.id for text in found}
    assert time.process_time() - started < 2.0


# --- Only the file sent on, with a note ---------------------------------------------------------------------------

def _file_sent_on(store, settings, body):
    _cascade(store, settings)
    return _put(store, settings, "f0", subject="Fwd: invoice", sender="jamie@taz.com", name="Jamie Ortiz", body=body,
                files=[("CP-20931 corrected.txt", CP_FILE)], minutes=30)


@pytest.mark.parametrize("body", ["FYI", "For payment please.", "For your records.", "Can you take care of this one?"])
def test_the_file_sent_on_with_a_short_note_has_the_call_to_make(store, settings, body):
    email = _file_sent_on(store, settings, body)
    assert "payment_caution" in email.flags and "carries_held_mail" in email.flags, email.flags
    assert email.actions and email.actions[0].source == "caution_rule" and "held" in email.actions[0].title, _titles(email)
    assert not {"invoice", "wire"} & {task.source for task in email.actions}


def test_a_note_that_it_was_a_scam_has_no_call_to_make(store, settings):
    email = _file_sent_on(store, settings, "I called them, this was a scam.")
    assert "caution_rule" not in {task.source for task in email.actions}, _titles(email)


@pytest.mark.parametrize("body", [
    "Not sure if this is a scam - can you check?",
    "Can you check whether this is a scam before we pay it?",
    "If it is a scam let me know, otherwise pay it.",
    "Does this one look right to you? It looks like a fake to me, but I am not certain.",
    "FYI\n\nJamie\nTAZ Accounts\nWe take phishing seriously: we will never ask for bank details by email.",
    "For your records.\n\n--\nThis message was scanned for viruses and phishing by MailGuard.",
])
def test_a_doubt_or_a_footer_is_not_a_word_that_it_was_a_scam(store, settings, body):
    email = _file_sent_on(store, settings, body)
    assert email.actions and email.actions[0].source == "caution_rule", _titles(email)


@pytest.mark.parametrize("body", [
    "Heads up - this is fraud, do not pay it.",
    "I called Cascade, they never sent this. Ignore.",
    "Please delete, phishing attempt.",
    "This was a phishing attempt, delete it.",
    "Looks like a scam to me.",
    "FYI - this is a scam. Don't open the file.",
    "Is everyone aware? This is a fraudulent email.",
])
def test_other_words_that_it_was_a_scam_have_no_call_to_make(store, settings, body):
    email = _file_sent_on(store, settings, body)
    assert "caution_rule" not in {task.source for task in email.actions}, _titles(email)


# --- The held file's figures are not the figures of the email that passes it on -----------------------------------

def _figures(email) -> tuple:
    fields = email.extracted
    return fields.primary_amount, fields.primary_due, fields.invoice_numbers, fields.amounts, fields.due_dates


def _no_figures(store, settings, email_id):
    from fastapi.testclient import TestClient

    from controller_inbox.web import create_app
    from helpers import PAGE

    email = store.get_email(email_id)
    assert _figures(email) == (None, None, [], [], []), _figures(email)
    client = TestClient(create_app(settings, store), headers=PAGE)
    files = client.get(f"/api/mail/{email_id}").json()["attachments"]
    assert files and all(file["locked"] and not file["invoice"] and not file["amount_label"] for file in files), files
    assert "41,882" not in client.get(f"/inbox/{email_id}").text
    row = next(item for item in client.get("/api/mail").json()["items"] if item["id"] == email_id)
    assert (row["amount"], row["due"], row["invoice"]) == (None, "", ""), row


def test_the_held_files_figures_are_not_shown_as_the_forwards_own(store, settings):
    _file_sent_on(store, settings, "FYI")
    _no_figures(store, settings, "f0")


def test_the_figures_go_when_the_hold_comes_later_and_come_back_with_not_fraud(store, settings):
    _olsen(store, settings)
    before = _figures(_jamies_forward(store, settings))
    assert before[:3] == (27615.3, "2027-01-08", ["OF-7731"])
    services.fraud_verdict(store, settings, "o1", "fraud", now=NOW)
    assert _figures(store.get_email("j1")) == (None, None, [], [], [])
    services.fraud_verdict(store, settings, "o1", "safe", now=NOW)
    assert _figures(store.get_email("j1")) == before


def test_the_figures_come_back_on_a_forward_that_was_read_after_the_hold(store, settings):
    _file_sent_on(store, settings, "FYI")
    services.fraud_verdict(store, settings, "h1", "safe", now=NOW)
    assert _figures(store.get_email("f0"))[:3] == (41882.19, "2027-01-14", ["CP-20931"])


def test_reading_the_bills_again_brings_no_held_figures_to_the_forward(store, settings):
    from controller_inbox import teach

    _file_sent_on(store, settings, "FYI")
    teach.bills_read_again(store, settings)
    assert _figures(store.get_email("f0")) == (None, None, [], [], [])
    again = teach.bill_read_again(store, settings, store.get_email("f0"))
    assert _figures(again) == (None, None, [], [], [])
