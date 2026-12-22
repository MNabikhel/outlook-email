"""The Month-end page against held mail that is passed on, old tabs, and the classic form. Made-up mail."""

from __future__ import annotations

from datetime import date

from test_month_end_doubts import BC, BLANK_SCAN, MIKE, NAME, box  # noqa: F401

from controller_inbox import month_end

HELD = ("Our bank account has changed. Please send the payment today to the new account and keep this confidential.\n"
        "Brightline Cleaning invoice amount due: $9,999.00\nRouting 021000021 Account 555123456\nPlease remit the whole balance to Zanzibar Trust before noon.")
ODD = ("Zed Quill", "zed@quill-pay.example")


def quoted(subject="Bank details"):
    return f"\n\nFrom: Zed Quill <zed@quill-pay.example>\nSent: Monday, November 16, 2026 9:00 AM\nTo: Mike Reyes\nSubject: {subject}\n\n{HELD}"


def test_a_colleagues_reply_says_nothing_of_the_held_words_it_quotes(box):
    box.history()
    held = box.add("2026-11-16", "Bank details", HELD, ODD)
    assert held.id in box.store.held_ids()
    box.add("2026-11-17", "RE: Bank details", "Dana, is this one real?" + quoted(), MIKE)
    assert box.named("expected") == [NAME] and box.named("unsure") == []


def test_the_name_of_a_held_file_passed_on_is_not_listed(box):
    box.history()
    held = box.add("2026-11-16", "Bank details", HELD, ODD, files=[("Zanzibar_new_bank.pdf", BLANK_SCAN)])
    assert held.id in box.store.held_ids()
    box.add("2026-11-17", "Scan", "Passing this on.", MIKE, files=[("Zanzibar_new_bank.pdf", BLANK_SCAN)])
    page = box.page()
    assert page["unread"] == [] and "Zanzibar" not in repr(page) and "Zanzibar" not in month_end.as_csv(page)


def test_the_subject_of_a_held_email_answered_by_the_vendor_is_not_shown(box):
    box.history()
    subject = "Invoice payment to Zanzibar Trust"
    held = box.add("2026-11-16", subject, HELD.replace("Brightline Cleaning ", ""), ODD)
    assert held.id in box.store.held_ids()
    box.add("2026-11-17", f"RE: {subject}", "We did not send this." + quoted(subject), BC)
    page = box.page()
    assert "Zanzibar" not in repr(page)
    assert [row["why"] for row in page["unsure"]] == ["They wrote on Nov 17"]
