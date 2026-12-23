"""An open email that is removed (the sample making way for real mail, one deleted in Outlook) doesn't stay on screen,
and what was typed about it is shown in its place, not lost."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.browser

GONE = "That email isn't here any more."


def _open(page, site):
    page.goto(f"{site}/app/mail/demo-pbc")
    page.locator("#reader .rd-subject").wait_for()


def _real_mail_arrives(page, settings):
    """Your own first email is read: the sample mailbox, the open email with it, is removed."""
    settings.ensure_data_dir()
    settings.inbox_incoming.mkdir(parents=True, exist_ok=True)
    (settings.inbox_incoming / "real.eml").write_text(
        "From: Acme <ar@acme.example>\nSubject: Invoice AC-100\n\nInvoice AC-100 for $512.00 is due January 8, 2027.\n", encoding="utf-8"
    )
    page.locator("#process-btn").click()
    page.locator("#list .item", has_text="Invoice AC-100").first.wait_for()


def test_a_removed_email_leaves_the_reader(site, page, settings):
    _open(page, site)
    _real_mail_arrives(page, settings)
    page.locator("#reader", has_text=GONE).wait_for()
    assert page.locator("#reader .rd-subject").count() == 0
    assert page.locator("#reader textarea").count() == 0


def test_a_typed_reply_and_note_are_said_when_their_email_goes(site, page, settings):
    _open(page, site)
    page.locator("#reader").get_by_role("button", name="Draft reply").first.click()
    page.wait_for_function("document.querySelector('.draft-text').value && !document.querySelector('.draft-text').readOnly")
    page.fill(".draft-text", "My own answer, Friday is fine.")
    page.locator("#reader details", has_text="Fraud check").locator("summary").first.click()
    page.fill("input[aria-label='Note for the fraud log']", "Called Dana on the number on file")
    _real_mail_arrives(page, settings)
    page.locator("#reader", has_text=GONE).wait_for()
    kept = [box.input_value() for box in page.locator("#reader textarea").all()]
    assert kept == ["My own answer, Friday is fine.", "Called Dana on the number on file"]
    # Also after the page is loaded again.
    page.reload()
    page.locator("#reader", has_text=GONE).wait_for()
    assert page.locator("#reader textarea").first.input_value() == "My own answer, Friday is fine."
