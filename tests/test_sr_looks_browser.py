"""Both views in a real browser, as a screen reader hears them, and pressed twice: a repeated button says which one
it is, and a double-click opens or saves a file once. Skipped without Playwright's Chromium."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

pytest.importorskip("playwright")

# What a double-click must not do twice: (page, the button, the address it asks).
OPENS = [
    ("/app/settings", "button:has-text('Open the drop folder')", "**/drop-folder/open"),
    ("/app/settings", "button:has-text('Open workbook')", "**/coding/open"),
    ("/app/coding", "button:has-text('Open workbook')", "**/coding/open"),
    ("/app/coding", "button:has-text('Check invoices again')", "**/api/coding/check"),
    ("/app/mail/demo-inv-10482", ".rd button:has-text('Open in Outlook')", "**/inbox/demo-inv-10482/open"),
    ("/settings", "button[data-action='open-drop-folder'] >> nth=0", "**/drop-folder/open"),
    ("/settings", "button[data-action='open-codes']", "**/coding/open"),
    ("/coding", "button[data-action='open-codes']", "**/coding/open"),
    ("/inbox/demo-inv-10482", "button[data-action='open-original']", "**/inbox/demo-inv-10482/open"),
]
DOWNLOADS = [
    ("/app/bills", "a:has-text('Download as a spreadsheet')"),
    ("/app/fraud", "a:has-text('Download the log')"),
    ("/bills", "a:has-text('Download as a spreadsheet')"),
    ("/fraud", "a:has-text('Download CSV')"),
]


@pytest.mark.parametrize("address, button, asked", OPENS)
def test_a_double_click_asks_once(site, page, address, button, asked):
    sent = []

    def answer(route):
        sent.append(route.request.url)
        route.fulfill(json={"ok": True, "message": "Opening…"})

    page.route(asked, answer)
    page.goto(site + address)
    page.locator(f"{button.split(' >> ')[0]} >> visible=true").first.dblclick(delay=200)  # long enough for the first click's answer to be back
    page.wait_for_timeout(600)
    assert len(sent) == 1, sent


@pytest.mark.parametrize("address, link", DOWNLOADS)
def test_a_double_click_downloads_once(site, page, address, link):
    got = []
    page.on("download", got.append)
    page.goto(site + address)
    page.locator(f"{link} >> visible=true").first.dblclick()
    page.wait_for_timeout(800)
    assert len(got) == 1, [one.url for one in got]


def _names(page, selector) -> list[str]:
    """What a screen reader calls each of them."""
    return page.eval_on_selector_all(selector, "all => all.map(e => e.getAttribute('aria-label') || e.textContent.trim())")


def test_each_later_on_today_says_which_row(site, page):
    page.goto(site + "/")
    names = _names(page, ".focus-item details.later > summary")
    assert len(names) > 3 and len(set(names)) == len(names), names
    assert all(name.startswith("Later") for name in names)


def test_today_s_headings_don_t_put_pay_early_under_the_fraud_warning(site, page, loaded, settings):
    now = datetime.now(timezone.utc)
    body = f"Invoice number: HP-100\nInvoice date: {now - timedelta(days=5):%B %d, %Y}\nTerms: 2% 10, net 30\nTotal due: $2,000.00"
    bill = RawMessage(id="hp-100", subject="Invoice HP-100", sender_name="Harbor Packaging", sender_email="ap@harbor.example",
                      received_at=now - timedelta(hours=2), body_text=body, body_preview="", has_attachments=False, attachments=[],
                      internet_message_id="<hp-100@x>")
    process_message(bill, loaded, settings, now=now)
    page.goto(site + "/")
    assert page.eval_on_selector_all(".day-discounts :is(h2, h3)", "all => all.map(e => e.tagName)") == ["H2"]


def test_each_paying_this_bill_says_which_bill(site, page):
    page.goto(site + "/bills")
    names = _names(page, "a.pay-link")
    assert names and all(name.startswith("Paying this bill: ") for name in names), names


@pytest.mark.parametrize("address", ["/inbox", "/folder/important"])
def test_the_search_box_has_a_name(site, page, address):
    page.goto(site + address)
    assert page.locator("input[placeholder='Search mail and files']").get_attribute("aria-label")


@pytest.mark.parametrize("address", ["/bills", "/actions", "/folder/important", "/later", "/digests"])
def test_every_column_has_a_heading(site, page, address):
    page.goto(site + address)
    unnamed = page.eval_on_selector_all("th", "all => all.filter(e => !e.textContent.trim() && !e.getAttribute('aria-label')).length")
    assert unnamed == 0


@pytest.mark.parametrize("address", ["/settings", "/app/settings"])
def test_each_save_says_what_it_saves(site, page, address):
    page.goto(site + address)
    page.wait_for_selector("button:has-text('Save')")
    names = [name for name in _names(page, "button") if name.startswith("Save")]
    assert len(names) > 3 and len(set(names)) == len(names) and "Save" not in names, names


def test_each_trust_and_why_says_which(site, page):
    page.goto(site + "/fraud")
    names = _names(page, ".trust-list button")
    assert "Trust" not in names and len(set(names)) == len(names), names
    notes = _names(page, ".trust-form input[name=note]")
    assert len(set(notes)) == len(notes) == 2, notes
