"""Sums of a million and more on Bills to pay, at each text size and width: the whole amount is in its box or its cell,
and nothing is drawn over it. All bills here are invented."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from controller_inbox import appearance, web
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from liveserver import serving
from test_vendors import ours  # noqa: F401 (a fixture)

pytestmark = pytest.mark.browser

BILLS = [("BG-1", "$98,765,484.10", -3), ("BG-2", "$1,200,000.00", -2), ("BG-3", "$300,111,222.33", 1), ("BG-4", "$205,222,333.49", 9), ("BG-5", "$48,210.55", 25), ("BG-6", "$12,345,678.90", 26)]

# How far each amount runs out of what holds it, in pixels, and whether the point at its last figure is its own.
OUT = """(where) => [...document.querySelectorAll(where)].filter((el) => /\\d/.test(el.textContent) && el.checkVisibility()).map((el) => {
  const words = document.createRange(); words.selectNodeContents(el);
  const box = (el.closest('.bill-week, .bill-totals a') || el), edge = box.getBoundingClientRect(), pad = parseFloat(getComputedStyle(box).paddingRight);
  const lines = [...words.getClientRects()], right = Math.max(...lines.map((one) => one.right)), left = Math.min(...lines.map((one) => one.left));
  return [el.textContent.trim(), Math.round(Math.max(right - (edge.right - pad), edge.left - left)), lines.length];
}).filter(([, over, lines]) => over > 0 || lines > 1)"""


@pytest.fixture
def filled(store, ours):  # noqa: F811
    now = datetime.now(ours.tz)
    for number, amount, days in BILLS:
        process_message(
            RawMessage(id=number, subject=f"Invoice {number} for the replacement of the rooftop units", sender_name=f"Northern Lights Heating and Ventilation {number}", sender_email=f"accounts.receivable@{number.lower()}.example",
                       received_at=now - timedelta(days=5), body_text=f"Invoice number: {number}\nTotal due: {amount}\nDue date: {now + timedelta(days=days):%m/%d/%Y}", body_preview="", has_attachments=False,
                       internet_message_id=f"<{number}@x>"),
            store, ours, now=now,
        )
    return store


@pytest.mark.parametrize("size", ["normal", "large", "larger"])
def test_the_sum_of_each_week_is_whole_in_the_workspace(filled, ours, page, size):  # noqa: F811
    appearance.save(filled, text_size=size)
    with serving(web.create_app(ours, filled)) as base:
        for width in (1440, 1366, 1280, 1100, 1000, 390):
            page.set_viewport_size({"width": width, "height": 900})
            page.goto(f"{base}/app/bills")
            page.wait_for_selector(".bill-week b", state="attached")
            assert page.locator(".bill-week b").filter(visible=True).count() == 4, width  # in a narrow window over the list
            assert page.evaluate(OUT, ".bill-week b") == [], width


@pytest.mark.parametrize("size", ["normal", "large", "larger"])
def test_the_amounts_are_whole_in_the_classic_table(filled, ours, page, size):  # noqa: F811
    appearance.save(filled, text_size=size)
    with serving(web.create_app(ours, filled)) as base:
        for width in (1440, 1280, 1100, 900, 390):
            page.set_viewport_size({"width": width, "height": 900})
            page.goto(f"{base}/bills")
            assert page.locator("table.bills td.num").count() == len(BILLS)
            assert page.evaluate(OUT, "table.bills td.num, .bill-totals b") == [], width
            assert not page.evaluate("document.documentElement.scrollWidth > innerWidth + 1"), width
            # The columns beside it still hold their own words.
            assert page.evaluate("[...document.querySelectorAll('table.bills td.words')].filter((el) => el.scrollWidth > el.clientWidth + 1).length") == 0, width


def test_several_currencies_are_whole_over_the_list_and_in_the_title(filled, ours, page):  # noqa: F811
    """What a week adds up to stands over its bills in the list: "+ CA$12,345,6…" would be another amount."""
    now = datetime.now(ours.tz)
    for number, amount, days in (("CA-1", "CA$12,345,678.90", -3), ("KW-1", "KWD 1,234,567.500", -2), ("GB-1", "£1,250,000.00", 25), ("EU-1", "€205,222,333.49", 1)):
        process_message(
            RawMessage(id=number, subject=f"Invoice {number}", sender_name=f"Vendor {number}", sender_email=f"ar@{number.lower()}.example", received_at=now - timedelta(days=5),
                       body_text=f"Invoice number: {number}\nTotal due: {amount}\nDue date: {now + timedelta(days=days):%m/%d/%Y}", body_preview="", has_attachments=False, internet_message_id=f"<{number}@x>"),
            filled, ours, now=now,
        )
    # A row draws what is over it (::after): the same words in the same letters, measured beside it.
    cut = """() => [...document.querySelectorAll('.kind-bill')].filter((row) => getComputedStyle(row, '::after').content.startsWith('"')).map((row) => {
      const drawn = getComputedStyle(row, '::after'), copy = document.createElement('div');
      for (const name of ['font', 'fontVariantNumeric', 'padding', 'lineHeight', 'whiteSpace', 'boxSizing']) copy.style[name] = drawn[name];
      Object.assign(copy.style, { position: 'absolute', left: 0, top: 0, width: 'max-content' });
      copy.textContent = row.dataset.heading; document.body.append(copy);
      const need = [copy.offsetWidth, copy.offsetHeight]; copy.remove();
      return [row.dataset.heading, need[0] - parseFloat(drawn.width), need[1] - parseFloat(drawn.height)];
    }).filter(([, wide, high]) => wide > 1 || high > 1)"""
    title = "() => [...document.querySelectorAll('.page-title, .bills-total')].filter((el) => el.checkVisibility() && el.scrollWidth > el.clientWidth + 1).map((el) => el.textContent)"
    for size in ("normal", "larger"):
        appearance.save(filled, text_size=size)
        with serving(web.create_app(ours, filled)) as base:
            page.goto(f"{base}/app/bills")
            page.wait_for_selector(".kind-bill")
            for width in (1440, 1100, 920, 901, 390):
                page.set_viewport_size({"width": width, "height": 900})
                assert page.evaluate("getComputedStyle(document.querySelector('.kind-bill'), '::after').content") != "none"
                assert page.evaluate(cut) == [], (size, width)
                assert page.evaluate(title) == [], (size, width)
