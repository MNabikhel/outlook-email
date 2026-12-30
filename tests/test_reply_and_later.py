"""Draft reply says nothing that wasn't meant, and a bill put away comes back when a newer word changes it."""

from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone

import pytest

from controller_inbox import assistant, later
from controller_inbox.assistant import draft_reply
from controller_inbox.demo import make_pdf
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message

NOW = datetime(2026, 12, 23, 15, 0, tzinfo=timezone.utc)
TODAY = date(2026, 12, 23)


def _mail(store, settings, mid, subject, body, sender="maya@tazco.example", name="Maya Chen", days=2, files=(), **kw):
    raw = RawMessage(id=mid, subject=subject, sender_name=name, sender_email=sender, received_at=NOW - timedelta(days=days),
                     body_text=body, body_preview="", has_attachments=bool(files), attachments=list(files), **kw)
    return process_message(raw, store, settings, now=NOW)


def _draft(store, settings, mid, **kw):
    return draft_reply(settings, store.get_email(mid), store=store, today=TODAY, **kw)


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("Canceled: Budget review", "The budget review on Thursday will not take place."),
        ("Declined: Budget review", "Sorry, I can't make it."),
        ("Accepted: Budget review", "Maya Chen has accepted this meeting."),
        ("RE: Tentative: Budget review", ""),
        ("Meeting moved", "Our 2pm call tomorrow is cancelled. I will send a new invite."),
    ],
)
def test_no_acceptance_for_a_meeting_that_was_cancelled_or_answered(settings, store, subject, body):
    assert _mail(store, settings, "m", subject, body).category.value == "meeting"
    text = _draft(store, settings, "m")["text"]
    assert "works for me" not in text and "invite" not in text
    assert "Thanks for letting me know." in text


@pytest.mark.parametrize(
    "body",
    [
        "You are invited to a meeting Thursday at 3pm. Join Microsoft Teams Meeting",
        "Join us Thursday at 3pm. If the call is cancelled you will hear from us.",
    ],
)
def test_an_invitation_is_still_accepted(settings, store, body):
    _mail(store, settings, "m", "Invitation: Close review", body)
    assert "that time works for me" in _draft(store, settings, "m")["text"]


def _from_service(store, settings, mid, reply_to="pat@acmeplumbing.example", sender="messaging-service@post.xero.com", **kw):
    _mail(store, settings, mid, "Invoice INV-7 from Acme Plumbing", "Invoice number: INV-7\nAmount due: $450.00\nPlease find your invoice.",
          sender=sender, name="Acme Plumbing", reply_to=reply_to, **kw)
    return _draft(store, settings, mid)


def test_a_reply_to_a_billing_service_goes_to_the_reply_to_and_says_so(settings, store):
    draft = _from_service(store, settings, "x")
    assert draft["mailto"].startswith("mailto:pat%40acmeplumbing.example?")
    assert "goes to pat@acmeplumbing.example" in draft["note"] and "messaging-service@post.xero.com" in draft["note"]


def test_a_reply_to_anyone_else_stays_with_the_sender(settings, store):
    draft = _from_service(store, settings, "x", sender="ar@tricounty.example")
    assert draft["mailto"].startswith("mailto:ar%40tricounty.example?")


@pytest.mark.parametrize("flag", ["payment_caution", "carries_held_mail", "reported_sender", "bank_change_caution"])
def test_a_billing_service_email_with_a_caution_is_not_redirected(settings, store, flag):
    _from_service(store, settings, "x")
    email = store.get_email("x")
    email.flags.append(flag)
    assert draft_reply(settings, email)["mailto"].startswith("mailto:messaging-service%40post.xero.com?")


@pytest.mark.parametrize("typed", ["no, we need the PO first", "ask them which cost centre it is for"])
def test_without_a_model_what_was_typed_is_not_answered_with_approved(settings, store, typed):
    _mail(store, settings, "a", "Approval needed: wire", "Please approve the payment of $48,000.00 to Apex Supply by Friday.",
          sender="dan@tazco.example", name="Dan Ortiz")
    draft = _draft(store, settings, "a", instructions=typed)
    assert "Approved" not in draft["text"] and "approve" not in draft["text"]
    assert "what you asked for isn't in it" in draft["note"]
    assert "Approved" in _draft(store, settings, "a")["text"]


def test_a_model_that_fails_does_not_leave_approved_over_what_was_typed(settings, store, monkeypatch):
    _mail(store, settings, "a", "Approval needed: wire", "Please approve the payment of $48,000.00 to Apex Supply by Friday.")
    monkeypatch.setattr(assistant, "llm_active", lambda _s: True)
    monkeypatch.setattr(assistant, "_write_draft", lambda *_a, **_k: "")
    draft = _draft(store, settings, "a", instructions="not yet")
    assert "Approved" not in draft["text"] and "what you asked for isn't in it" in draft["note"]


def test_without_a_model_an_invitation_is_not_accepted_over_what_was_typed(settings, store):
    _mail(store, settings, "m", "Invitation: Close review", "You are invited to a meeting Thursday at 3pm.")
    draft = _draft(store, settings, "m", instructions="I can't make it")
    assert "works for me" not in draft["text"] and "what you asked for isn't in it" in draft["note"]


# A bill put away (later.py) --------------------------------------------------------------------------------------------

BILL = "Invoice number: TR-1740\nAmount due: $33,695.41\nDue date: December 28, 2026"


def _put_away_bill(store, settings):
    _mail(store, settings, "bill", "Invoice TR-1740", BILL, sender="ar@tricounty.example", name="Tricounty Electrical", conversation_id="c1")
    later.put_away(store, "bill", "2027-01-20", TODAY)
    assert store.later_day("bill")


def _follow(store, settings, body, sender="ar@tricounty.example", mid="new", **kw):
    return _mail(store, settings, mid, "RE: Invoice TR-1740", body, sender=sender, name="Tricounty Electrical", days=0, conversation_id="c1", **kw)


@pytest.mark.parametrize(
    "body",
    [
        "Revised invoice.\nInvoice number: TR-1740\nAmount due: $35,000.00\nDue date: December 28, 2026",
        "Revised invoice.\nInvoice number: TR-1740\nAmount due: $33,695.41\nDue date: December 24, 2026",
        "Revised invoice.\nInvoice number: TR-1740\nAmount due: $35,000.00\nDue date: December 24, 2026",
    ],
)
def test_a_revised_bill_brings_the_one_put_away_back(settings, store, body):
    _put_away_bill(store, settings)
    _follow(store, settings, body)
    assert not store.later_day("bill") and store.back_days()["bill"] == TODAY.isoformat()
    assert [action.status.value for action in store.get_email("bill").actions] == ["open"]


@pytest.mark.parametrize(
    ("body", "sender"),
    [
        (BILL, "ar@tricounty.example"),  # a plain resend
        ("Thanks, talk soon.\n\nOn Mon, Dec 21, 2026, Tricounty wrote:\n> " + BILL.replace("\n", "\n> "), "ar@tricounty.example"),
        ("Invoice number: TR-1740\nAmount due: $35,000.00", "someone@elsewhere.example"),
    ],
)
def test_a_resend_or_a_strangers_word_leaves_it_put_away(settings, store, body, sender):
    _put_away_bill(store, settings)
    _follow(store, settings, body, sender=sender)
    assert store.later_day("bill") == "2027-01-20"


def test_reading_the_revised_bill_again_leaves_one_put_away_again(settings, store):
    _put_away_bill(store, settings)
    body = "Invoice number: TR-1740\nAmount due: $35,000.00"
    _follow(store, settings, body)
    later.put_away(store, "bill", "2027-01-20", TODAY)
    _follow(store, settings, body)
    assert store.later_day("bill") == "2027-01-20"


# The same, worded as everyday mail words it -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("Invitation: Invoice dispute", "Join a call about the invoice that was cancelled. Thursday at 3pm."),
        ("Invitation: Replacement call", "Since last week's call was cancelled, here is a new time: Thursday at 3pm."),
        ("Meeting", "Since last week's call was cancelled, let's meet Thursday at 3pm."),
        ("Invitation: Kickoff", "Should you need to cancel the meeting, please email us 24 hours ahead."),
        ("Meeting", "You are invited to a meeting Thursday at 3pm. Give 24 hours notice before cancelling our meeting."),
        ("Meeting", "The meeting room booking was cancelled, so we will meet in 4B on Thursday at 2pm."),
        ("Meeting", "Join our call with the client whose order was cancelled, Thursday at 2pm."),
    ],
)
def test_word_of_something_else_cancelled_leaves_the_invitation_accepted(settings, store, subject, body):
    assert _mail(store, settings, "m", subject, body).category.value == "meeting"
    assert "that time works for me" in _draft(store, settings, "m")["text"]


@pytest.mark.parametrize(
    "body",
    [
        "The meeting scheduled for Friday, December 25 at 10am has been cancelled.",
        "The 2pm call tomorrow with the auditors is cancelled.",
    ],
)
def test_a_called_off_meeting_with_its_day_named_is_not_accepted(settings, store, body):
    assert _mail(store, settings, "m", "Meeting", body).category.value == "meeting"
    assert "works for me" not in _draft(store, settings, "m")["text"]


@pytest.mark.parametrize("typed", ["approve it", "Approve this.", "go ahead", "Looks good", "please approve", "yes, approved"])
def test_a_typed_yes_keeps_approved(settings, store, typed):
    _mail(store, settings, "a", "Approval needed: wire", "Please approve the payment of $48,000.00 to Apex Supply by Friday.")
    draft = _draft(store, settings, "a", instructions=typed)
    assert "Approved" in draft["text"] and "isn't in it" not in draft["note"]


@pytest.mark.parametrize("reply_to", ["pat@acmeplumbing.example", "acme.pat@gmail.com"])
def test_a_payment_question_to_check_first_is_not_addressed_to_the_reply_to(settings, store, reply_to):
    _mail(store, settings, "q", "Invoice INV-7 overdue", "Where is our payment for invoice INV-7? It is overdue.",
          sender="messaging-service@post.xero.com", name="Acme Plumbing", reply_to=reply_to)
    draft = _draft(store, settings, "q")
    assert draft["mailto"].startswith("mailto:messaging-service%40post.xero.com?")
    assert "This goes to" not in draft["note"] and "Check who they are" in draft["note"]


def test_the_note_asks_for_the_reply_to_to_be_checked(settings, store):
    # A look-alike address can come through a billing service with nothing else to warn of it.
    draft = _from_service(store, settings, "x", reply_to="pat@acrneplumbing.example")
    assert "Check that it is their address before you send." in draft["note"]


@pytest.mark.parametrize("flag", ["quotes_held_mail", "call_first"])
def test_any_warning_keeps_the_reply_with_the_sender(settings, store, flag):
    _from_service(store, settings, "x")
    email = store.get_email("x")
    email.flags.append(flag)
    assert draft_reply(settings, email)["mailto"].startswith("mailto:messaging-service%40post.xero.com?")


@pytest.mark.parametrize(
    "body",
    [
        "No problem. Note that a late fee of $50.00 applies after the due date.",
        "Thanks for your payment of $12,000.00 on invoice TR-1698.",
        "Thanks, we received your check for $4,100.00 on the last one.",
        "Card payments carry a $25.00 fee.",
        "Your total account balance is $58,200.00 across all open invoices.",
        "Invoice TR-1740 includes $2,100.00 of retainage.",
        "The PO was for $40,000.00, so we are under budget.",
    ],
)
def test_another_sum_in_a_reply_leaves_the_bill_put_away(settings, store, body):
    _put_away_bill(store, settings)
    _follow(store, settings, body)
    assert store.later_day("bill") == "2027-01-20"


@pytest.mark.parametrize(
    "body",
    [
        "Revised: the total is now $35,000.00.",
        "Sorry, we made a mistake. The correct amount is $31,000.00.",
        "We added the fuel fee, so the new total is $35,000.00.",
        "We forgot a line: it comes to $35,000.00.",
    ],
)
def test_a_new_figure_in_plain_words_brings_the_bill_back(settings, store, body):
    _put_away_bill(store, settings)
    _follow(store, settings, body)
    assert not store.later_day("bill")


def test_long_mail_about_meetings_is_read_quickly(settings, store):
    _mail(store, settings, "m", "Meeting", "You are invited to a meeting Thursday at 3pm.")
    email = store.get_email("m")
    email.body_text = ("meeting on the call with the " * 5000) + "was not cancelled"
    started = time.monotonic()
    assistant.template_reply(email)
    assert time.monotonic() - started < 2


@pytest.mark.parametrize("body", ["The due date is now December 24.", "Please note the due date has changed to December 24.", "We moved the due date to December 24."])
def test_an_earlier_day_said_in_a_sentence_brings_the_bill_back(settings, store, body):
    _put_away_bill(store, settings)
    _follow(store, settings, body)
    assert not store.later_day("bill")


ATTACHED = "Please find attached our invoice INV-7731 for $1,980.00, due December 14."


def _flagged_bill(store, settings, *flags, body=ATTACHED):
    _mail(store, settings, "b", "Invoice INV-7731", body, sender="ap@harbor.example", name="Harbor Packaging")
    email = store.get_email("b")
    email.flags = [flag for flag in email.flags if flag != "missing_attachment"] + list(flags)
    return email


def test_the_starter_reply_asks_for_the_file_that_did_not_come(settings, store):
    """It said the invoice was received and in the queue, under a task to ask for it."""
    _mail(store, settings, "m", "Invoice attached", ATTACHED, sender="ap@harbor.example", name="Harbor Packaging")
    assert "missing_attachment" in store.get_email("m").flags
    text = _draft(store, settings, "m")["text"]
    assert "Could you send it again?" in text and "received" not in text and "queue" not in text


def test_the_starter_reply_to_a_possible_duplicate_promises_nothing(settings, store):
    text = assistant.template_reply(_flagged_bill(store, settings, "duplicate_invoice"))
    assert "INV-7731" in text and "another copy" in text and "queue" not in text


def test_the_starter_reply_to_the_file_they_were_asked_for_does_not_ask_whether_it_is_a_copy(settings, store):
    """The only other email with the number was the one that came without its file."""
    who = {"sender": "ap@harbor.example", "name": "Harbor Packaging", "conversation_id": "c1"}
    _mail(store, settings, "m1", "Invoice INV-7731", ATTACHED, **who)
    paper = make_pdf([["Harbor Packaging", "INVOICE", "Invoice number: INV-7731", "Amount due: $1,980.00", "Due date: December 14, 2026"]])
    _mail(store, settings, "m2", "RE: Invoice INV-7731", "Sorry about that. Here is the invoice.", days=1, **who,
          files=[RawAttachment(id="f", filename="INV-7731.pdf", content_type="application/pdf", size_bytes=len(paper), content=paper)])
    assert "missing_attachment" in store.get_email("m1").flags and "duplicate_invoice" in store.get_email("m2").flags
    text = _draft(store, settings, "m2")["text"]
    assert "we've received invoice INV-7731" in text and "another copy" not in text


def test_the_starter_reply_to_a_copy_goes_by_your_answer(settings, store):
    from controller_inbox import same_bill

    body = "Invoice number: Z-100\nAmount due: $50.00\nDue date: October 5, 2026"
    for id in ("z1", "z2"):
        _mail(store, settings, id, "Invoice Z-100", body, sender="ap@harbor.example", name="Harbor Packaging")
    asks = "Is this another copy of the same bill, or a new one?"
    assert asks in _draft(store, settings, "z2")["text"]
    assert same_bill.answer(store, settings, "z2", "same") == "copy-closed"
    text = _draft(store, settings, "z2")["text"]
    assert asks not in text and "We already have one with invoice number Z-100, and took this as another copy of it." in text


def test_the_starter_reply_to_any_other_bill_is_as_before(settings, store):
    text = assistant.template_reply(_flagged_bill(store, settings))
    assert "we've received invoice INV-7731 and it's in the queue" in text


@pytest.mark.parametrize("flag", ["missing_attachment", "duplicate_invoice"])
def test_a_caution_still_comes_before_the_file_or_the_duplicate(settings, store, flag):
    text = assistant.template_reply(_flagged_bill(store, settings, flag), careful=True)
    assert "Thanks. We have your email and will come back to you." in text


def test_held_mail_that_says_something_is_attached_still_gets_the_phone_advice(settings, store):
    email = _flagged_bill(store, settings, "missing_attachment", "fraud_risk")
    assert draft_reply(settings, email, store=store)["text"] == assistant.FRAUD_REPLY
