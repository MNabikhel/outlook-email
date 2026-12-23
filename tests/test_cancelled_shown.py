"""An invoice its sender cancels in a later email says so on its task, not only in Bills to pay, and the digest's
"Invoices to enter" marks one that was cancelled, replaced or put on hold."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from controller_inbox import bills, on_hold, services
from controller_inbox.demo import make_pdf
from controller_inbox.digest import render_html, render_markdown
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message

TODAY = date(2026, 12, 14)
VENDOR = "ar@acmesupply.example"
ASKS = "Hi Dana,\n\nPlease pay invoice INV-9009 for $775.00 by January 5, 2027.\n\nThanks"
CANCEL = "Please disregard invoice INV-9009 for $775.00. It has been cancelled and no payment is needed."
ENTER = "Code and enter invoice INV-9009 ($775.00)"
SAID = "Cancelled, check first: "


@pytest.fixture
def mail(store, settings):
    settings.mailbox = "dana.reed@horizongoods.example"
    settings.timezone = "America/New_York"

    def add(name, subject, body, *, sender=VENDOR, day=11, pdf=None):
        files = [] if pdf is None else [RawAttachment(id="a", filename="INV-9009.pdf", content_type="application/pdf", size_bytes=9, content=make_pdf([pdf]))]
        raw = RawMessage(id=name, subject=subject, sender_name="Acme Supply", sender_email=sender, received_at=datetime(2026, 12, day, 15, tzinfo=timezone.utc),
                         body_text=body, body_preview="", has_attachments=bool(files), attachments=files, internet_message_id=f"<{name}@x>", conversation_id=f"c-{name}",
                         threading={"to": [settings.mailbox]})
        return process_message(raw, store, settings, now=datetime(2026, 12, day, 20, tzinfo=timezone.utc))

    return add


def _titles(store, settings):
    on_hold.refresh(store, settings, TODAY)
    return [task.title for task, email in store.list_actions(status="open") if email.id == "bill"]


def _bill(mail, way="words"):
    if way == "words":
        mail("bill", "Invoice INV-9009", ASKS)
    else:
        mail("bill", "Invoice INV-9009", "Invoice attached.", pdf=["INVOICE", "Invoice Number: INV-9009", "Total due: $775.00", "Due date: January 5, 2027"])


def _cancel(mail, subject="Cancelled: invoice INV-9009", body=CANCEL, **more):
    mail("cancel", subject, body, day=12, **more)


def _entry(store, settings):
    digest = services.digest_now(store, settings, TODAY)
    return {card["id"]: card for card in digest["invoices_to_enter"]}, digest


@pytest.mark.parametrize("way", ["words", "file"])
def test_the_task_of_a_cancelled_invoice_says_so_everywhere(mail, store, settings, way):
    _bill(mail, way)
    assert _titles(store, settings) == [ENTER]
    _cancel(mail)
    assert _titles(store, settings) == [SAID + ENTER]
    cards, digest = _entry(store, settings)
    assert [row["title"] for row in digest["focus"] if row["email_id"] == "bill"] == [SAID + ENTER]
    assert "cancelled" in cards["bill"]["mark"]
    for page in (render_markdown(digest), render_html(digest)):
        assert cards["bill"]["mark"] in page
    # Still counted, and the task still open: the user decides.
    row, = [bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"] if bill["id"] == "bill"]
    assert row["counted"] and "cancelled" in row["note"]
    assert store.get_email("bill").actions[0].title == ENTER


@pytest.mark.parametrize("subject,body,more", [
    ("Your account", CANCEL, {"sender": "someone@elsewhere.example"}),
    ("Your account", "If invoice INV-9009 is cancelled, no payment is due.", {}),
    ("Your account", "Invoice INV-9009 has not been cancelled.", {}),
    ("Cancelled: invoice INV-9010", CANCEL.replace("9009", "9010"), {}),
], ids=["another sender", "if", "not", "another number"])
def test_words_that_cancel_nothing_leave_it(mail, store, settings, subject, body, more):
    _bill(mail)
    _cancel(mail, subject, body, **more)
    assert _titles(store, settings) == [ENTER]
    assert not _entry(store, settings)[0]["bill"].get("mark")


def test_a_cancellation_that_is_held_says_nothing(mail, store, settings):
    _bill(mail)
    _cancel(mail, body=CANCEL + " Our bank details have changed: please send future payments to account 12345678, routing 021000021.")
    assert "fraud_risk" in store.get_email("cancel").flags
    assert _titles(store, settings) == [ENTER]
    assert not _entry(store, settings)[0]["bill"].get("mark")


def test_a_replaced_invoice_is_marked_and_stays_listed(mail, store, settings):
    _bill(mail)
    mail("fixed", "Corrected invoice INV-9009", "Hi Dana,\n\nThis corrected invoice INV-9009 replaces the earlier one. Please pay $700.00 by January 5, 2027.", day=12)
    on_hold.refresh(store, settings, TODAY)
    cards, _digest = _entry(store, settings)
    assert "Replaced" in cards["bill"]["mark"] and not cards["fixed"].get("mark")


def test_a_held_bill_is_marked_until_the_hold_is_lifted(mail, store, settings):
    _bill(mail)
    services.mark_paying(store, settings, "bill", "", "hold", TODAY, reason="waiver missing")
    assert "On hold" in _entry(store, settings)[0]["bill"]["mark"]
    services.mark_paying(store, settings, "bill", "", "lifted", TODAY)
    assert not _entry(store, settings)[0]["bill"].get("mark")


def test_one_cancelled_invoice_of_two_leaves_the_email_listed(mail, store, settings):
    mail("bill", "Invoices INV-9009 and INV-9010", "Hi Dana,\n\nPlease pay our invoices: INV-9009 for $775.00 due January 5, 2027 and INV-9010 for $300.00 due January 5, 2027.")
    _cancel(mail)
    titles = _titles(store, settings)
    assert [title.startswith(SAID) for title in titles if "9009" in title] == [True]
    assert not any(title.startswith(SAID) for title in titles if "9010" in title)
    mark = _entry(store, settings)[0]["bill"]["mark"]
    assert "INV-9009" in mark and "9010" not in mark
