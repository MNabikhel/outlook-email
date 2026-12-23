"""Draft reply says nothing that wasn't meant, and a bill put away comes back when a newer word changes it."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from controller_inbox import assistant, later
from controller_inbox.assistant import draft_reply
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

NOW = datetime(2026, 12, 23, 15, 0, tzinfo=timezone.utc)
TODAY = date(2026, 12, 23)


def _mail(store, settings, mid, subject, body, sender="maya@tazco.example", name="Maya Chen", days=2, **kw):
    raw = RawMessage(id=mid, subject=subject, sender_name=name, sender_email=sender, received_at=NOW - timedelta(days=days),
                     body_text=body, body_preview="", has_attachments=False, attachments=[], **kw)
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
