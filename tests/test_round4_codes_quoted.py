"""A reply from another address that quotes a held one-sentence email: the quoted words make no task and no figure on
it, what it says itself still does, and Not fraud on the held email gives it back as it was."""

from __future__ import annotations

import pytest

from controller_inbox import teach
from controller_inbox.fraud import attachments_locked, record_fraud_verdict, refile_checked
from controller_inbox.learn import record_correction
from test_fraud import NOW
from test_held_passed_on import _known, _outlook, _put

HELD = "Please pay invoice CP-20931 for $41,882.19 by January 14, 2027."
SENDER = "billing@cascadepackaging.com"
SUBJECT = "Invoice CP-20931"
QUOTES = {
    "outlook": _outlook("Cascade Billing", SENDER, SUBJECT, "Hello Pat,\n\n" + HELD),
    "marks": "> Hello Pat,\n> \n> " + HELD,
    "wrote": f"On Monday, Cascade Billing <{SENDER}> wrote:\n> {HELD}",
}


def _held(store, settings):
    _known(store, settings)
    _put(store, settings, "h1", subject=SUBJECT, sender=SENDER, name="Cascade Billing", body="Hello Pat,\n\n" + HELD, minutes=60)
    record_fraud_verdict(store, settings, "h1", verdict="fraud", now=NOW)
    assert attachments_locked(store.get_email("h1"))


def _reply(store, settings, quote, own="Seen this, will look later.", answers="h1", msg_id="r1"):
    return _put(store, settings, msg_id, subject="RE: " + SUBJECT, sender="ar@cascadepackaging.com",
                body=f"{own}\n\n{QUOTES[quote]}", minutes=10, answers=answers)


def _said(email) -> str:
    return repr([(task.title, task.due_date) for task in email.actions]) + repr(email.extracted) + email.summary + repr(email.importance_reasons)


def _clean(email) -> None:
    for theirs in ("41,882", "41882", "CP-20931 ($", "2027-01-14"):
        assert theirs not in _said(email)


@pytest.mark.parametrize("quote", QUOTES)
@pytest.mark.parametrize("answers", ["h1", ""])
def test_the_quoted_words_make_nothing(store, settings, quote, answers):
    _held(store, settings)
    reply = _reply(store, settings, quote, answers=answers)
    _clean(reply)
    _clean(refile_checked(store, settings, reply, now=NOW))


def test_a_reply_read_before_the_hold_loses_them_and_gets_them_back(store, settings):
    _known(store, settings)
    _put(store, settings, "h1", subject=SUBJECT, sender=SENDER, name="Cascade Billing", body="Hello Pat,\n\n" + HELD, minutes=60)
    before = _reply(store, settings, "marks", answers="")
    record_fraud_verdict(store, settings, "h1", verdict="fraud", now=NOW)
    _clean(store.get_email("r1"))
    record_fraud_verdict(store, settings, "h1", verdict="safe", now=NOW)
    after = store.get_email("r1")
    assert [task.title for task in after.actions] == [task.title for task in before.actions]
    assert after.extracted.primary_amount == before.extracted.primary_amount == 41882.19
    assert after.extracted.invoice_numbers == before.extracted.invoice_numbers


@pytest.mark.parametrize("below", [False, True])
def test_its_own_invoice_stays(store, settings, below):
    _held(store, settings)
    own = "Please pay invoice AB-5512 for $310.00 by January 20, 2027."
    if below:
        reply = _put(store, settings, "r1", subject="RE: " + SUBJECT, sender="ar@cascadepackaging.com",
                     body=f"{QUOTES['marks']}\n\n{own}", minutes=10, answers="h1")
    else:
        reply = _reply(store, settings, "outlook", own=own)
    assert reply.extracted.primary_amount == 310.0 and reply.extracted.invoice_numbers == ["AB-5512"]
    assert any("AB-5512" in task.title for task in reply.actions)
    _clean(reply)


def test_quoting_an_ordinary_email_is_as_it_was(store, settings):
    _held(store, settings)
    reply = _put(store, settings, "r1", subject="RE: Order 88", sender="ar@cascadepackaging.com", minutes=10,
                 body="Here it is.\n\n> Please send invoice AB-5512 for $310.00 when you have it.")
    assert reply.extracted.primary_amount == 310.0


def test_reading_it_again_or_correcting_it_brings_nothing_back(store, settings):
    _held(store, settings)
    reply = _reply(store, settings, "marks")
    _clean(teach.bill_read_again(store, settings, store.get_email(reply.id)))
    record_correction(store, settings, email_id=reply.id, corrected_category="ap_invoice", reason="It is a bill", now=NOW)
    _clean(store.get_email(reply.id))
