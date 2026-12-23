"""Sorting the mail again judges an email by the domains heard from before it: a domain that first wrote later makes no
copy of an earlier sender."""

from __future__ import annotations

from datetime import timedelta

from controller_inbox import sort_again
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from test_fraud import NOW


def _put(store, settings, msg_id, sender, *, days, body="Can you send me the statement for November?"):
    raw = RawMessage(
        id=msg_id, subject="Statement", sender_name=sender.split("@")[0], sender_email=sender, received_at=NOW - timedelta(days=days),
        body_text=body, body_preview=body, has_attachments=False, internet_message_id=f"<{msg_id}@x>", source="folder",
        attachments=[], threading={"to": ["pat@taz.com"]},
    )
    return process_message(raw, store, settings, now=NOW)


def _sorted_again(store, settings, email_id):
    stored = store.get_email(email_id)
    email, _check = sort_again.read_again(store, settings, stored, sort_again.fraud.trust_context(store, settings), now=NOW)
    return email


def test_a_domain_that_first_wrote_later_brings_no_caution(store, settings):
    first = _put(store, settings, "a1", "amy@northwindsupply.com", days=30)
    assert "payment_caution" not in first.flags
    for n in range(3):
        _put(store, settings, f"b{n}", "bo@northwindsuppy.com", days=10 - n)
    email = _sorted_again(store, settings, "a1")
    assert "payment_caution" not in email.flags, email.flags
    assert "caution_rule" not in {task.source for task in email.actions}


def test_a_lookalike_of_a_domain_heard_from_before_is_still_cautioned(store, settings):
    for n in range(3):
        _put(store, settings, f"a{n}", "amy@northwindsupply.com", days=30 - n)
    copy = _put(store, settings, "b1", "amy@northwindsuppy.com", days=10)
    assert "payment_caution" in copy.flags, copy.flags
    assert "payment_caution" in _sorted_again(store, settings, "b1").flags


def test_a_caution_it_already_has_is_kept(store, settings):
    """The drop folder reads files by name, so the domain it is a copy of can have the later date."""
    for n in range(3):
        _put(store, settings, f"a{n}", "amy@northwindsupply.com", days=3 - n)
    copy = _put(store, settings, "b1", "amy@northwindsuppy.com", days=10)
    assert "payment_caution" in copy.flags, copy.flags
    assert "payment_caution" in _sorted_again(store, settings, "b1").flags
