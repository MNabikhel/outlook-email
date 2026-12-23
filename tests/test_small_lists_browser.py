"""A phone's discounts box takes little room, and a list of one category doesn't say it on every row."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from controller_inbox import web
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from liveserver import serving
from test_vendors import ours  # noqa: F401 (a fixture)


def bills(store, settings):
    now = datetime.now(settings.tz)
    day = lambda offset: (now + timedelta(days=offset)).strftime("%m/%d/%Y")  # noqa: E731
    for number in range(3):
        process_message(
            RawMessage(id=f"b{number}", subject=f"Invoice SE-{number}", sender_name="Northwestern Consolidated Industrial Fastener and Hydraulic Supply Cooperative of the Upper Valley LLC",
                       sender_email="ar@fasteners.example", received_at=now - timedelta(hours=number + 1), has_attachments=False, body_preview="", internet_message_id=f"<{number}@x>",
                       body_text=f"Invoice number: SE-{number}\nTotal due: $5,000.00\nTerms: 2% 10 net 30\nInvoice date: {day(-6)}\nDue date: {day(24)}"),
            store, settings, now=now,
        )


@pytest.mark.browser
@pytest.mark.parametrize("address, box", [("/", ".day-discounts"), ("/app", ".list-brief .pay-early")])
def test_the_discounts_are_small_on_a_phone(store, ours, page, address, box):  # noqa: F811
    bills(store, ours)
    with serving(web.create_app(ours, store)) as base:
        page.set_viewport_size({"width": 400, "height": 800})
        page.goto(base + address)
        assert page.locator(box).bounding_box()["height"] < 290
        assert "Check the bill's terms" in page.inner_text(box)


@pytest.mark.browser
@pytest.mark.parametrize("address, rows, cell", [("/inbox", "table.mail tbody tr", "table.mail .col-kind"), ("/app/all", ".items .item", ".item-kind")])
def test_a_list_of_one_category_does_not_say_it_on_each_row(store, ours, page, address, rows, cell):  # noqa: F811
    bills(store, ours)
    with serving(web.create_app(ours, store)) as base:
        page.goto(base + address)
        page.wait_for_selector(rows)
        assert page.locator(f"{cell} >> visible=true").count() == 0
        process_message(
            RawMessage(id="q", subject="A question", sender_name="Dana", sender_email="dana@ourfirm.example", received_at=datetime.now(ours.tz), has_attachments=False,
                       body_text="Can you send me the report by Friday?", body_preview="", internet_message_id="<q@x>"),
            store, ours, now=datetime.now(ours.tz),
        )
        page.goto(base + address)
        page.wait_for_selector(rows)
        assert page.locator(f"{cell} >> visible=true").count() >= 4
