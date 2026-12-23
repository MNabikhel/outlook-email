"""Faults found living mornings as an AP clerk at a building contractor."""

from datetime import date

from controller_inbox import bills_asked
from controller_inbox.actions import extract_actions
from controller_inbox.mail_asks import without_your_file
from controller_inbox.models import DocumentType, ExtractedFields, Importance

DAY = date(2027, 3, 1)


def tasks(subject, body, flags=(), category=DocumentType.REPLY_NEEDED, sender="Marco Pell <marco@hl.example>"):
    return extract_actions(
        email_id="e", subject=subject, body=body, category=category, importance=Importance.MEDIUM,
        fields=ExtractedFields(), flags=list(flags), as_of=DAY, sender=sender,
    )


def test_no_action_required_is_not_a_task():
    for words in ("We updated the password policy. No action required today.", "No further action required."):
        assert tasks("Password policy update", words, category=DocumentType.OTHER) == []


def test_do_not_pay_yet_is_the_hold_said_again():
    body = "Dana,\n\nHold Acme pay app 3 until they fix the drywall. Do not pay yet.\n\nMarco"
    assert [item.source for item in tasks("RE: Acme pay app 3", body, flags=["pay_hold"])] == ["pay_hold"]


def test_a_question_about_a_change_order_is_not_answered_from_the_bills():
    for question in ("Is change order 4 approved?", "Has CO #5 been approved?"):
        assert bills_asked.kind_of(question) == ""
    assert bills_asked.kind_of("Which bills with a change order are approved?") == "ok"
    assert bills_asked.kind_of("What is approved to pay?") == "ok"


def test_please_chase_them_says_what_about():
    body = "Dana, we're still missing waivers from Ironside Steel for February. Please chase them.\n\nMarco"
    titles = [item.title for item in tasks("Lien waivers missing", body, flags=["asks_you"])]
    assert any("Lien waivers missing" in title for title in titles), titles


def test_notes_attached_to_the_shared_drive_are_no_missing_file():
    from controller_inbox.extract import ATTACHMENT_MENTION_RE

    assert not ATTACHMENT_MENTION_RE.search(without_your_file("Thanks all, notes attached to the shared drive."))
    assert ATTACHMENT_MENTION_RE.search(without_your_file("Please see the invoice attached to this email."))
