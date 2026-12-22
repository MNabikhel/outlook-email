"""Today's boxes and the week boxes of Bills to pay, as they look in a real browser."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from controller_inbox import web
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from liveserver import serving
from test_vendors import mail, ours  # noqa: F401 (a fixture)


@pytest.mark.browser
def test_pay_early_does_not_sit_against_the_payment_warning(store, ours, page):  # noqa: F811
    now = datetime.now(ours.tz)
    day = lambda offset: (now + timedelta(days=offset)).strftime("%m/%d/%Y")  # noqa: E731
    for number, body in (
        ("SE-1", f"Invoice number: SE-1\nTotal due: $5,000.00\nTerms: 2% 10 net 30\nInvoice date: {day(-6)}\nDue date: {day(24)}"),
        ("SE-2", "Our bank details have changed. Please use routing 021000021 account 9988776612 and wire $48,500.00 today."),
    ):
        process_message(
            RawMessage(id=number, subject=f"Invoice {number}", sender_name="Summit Electric LLC", sender_email="ar@summitelectric.com" if number == "SE-1" else "cfo@ourflrm.example",
                       received_at=now - timedelta(hours=1), body_text=body, body_preview="", has_attachments=False, internet_message_id=f"<{number}@x>"),
            store, ours, now=now,
        )
    with serving(web.create_app(ours, store)) as base:
        page.goto(base + "/")
        alert, offer = page.locator(".panel.alert").bounding_box(), page.locator(".day-discounts").bounding_box()
        assert offer["y"] - (alert["y"] + alert["height"]) >= 12


@pytest.mark.browser
@pytest.mark.parametrize("address, box", [("/bills", ".bill-totals a"), ("/app/bills", ".bill-weeks .bill-week")])
def test_no_box_for_bills_with_no_due_date_when_there_are_none(store, ours, page, address, box):  # noqa: F811
    mail(store, ours, "SE-2201", due="12/30/2031")
    with serving(web.create_app(ours, store)) as base:
        page.goto(base + address)
        page.wait_for_selector(box + " >> visible=true")
        assert page.locator(box + " >> visible=true", has_text="No due date").count() == 0
        assert page.locator(box + " >> visible=true", has_text="Overdue").count() == 1


@pytest.mark.browser
def test_trusting_a_very_long_address_fits_a_phone(store, ours, page):  # noqa: F811
    long = "northwesternconsolidatedindustrialfasten.example"
    mail(store, ours, "SE-2201", sender=f"accounts.receivable.department@{long}")
    email = store.list_emails()[0]
    with serving(web.create_app(ours, store)) as base:
        page.set_viewport_size({"width": 400, "height": 800})
        page.goto(f"{base}/app/mail/{email.id}")
        page.locator("#rd-fraud summary").click()
        for button in page.locator("#rd-fraud .row-actions button").all():
            box = button.bounding_box()
            assert box["x"] + box["width"] <= 400, button.inner_text()
