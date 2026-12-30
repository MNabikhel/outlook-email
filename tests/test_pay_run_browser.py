"""Payment runs in a real browser: ticking, "due by", the sum, the page to print, marking paid and its undo, the keyboard
and a phone's width."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from controller_inbox import services
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.web import create_app
from liveserver import chromium_path, serving

pytestmark = [pytest.mark.browser, pytest.mark.skipif(chromium_path() is None, reason="no Chromium on this machine")]
NOW = datetime.now(timezone.utc).replace(hour=12)


@pytest.fixture
def filled(store, settings):
    today = services.board_day(store, settings)

    def add(number, amount, days, name="Harbor Packaging", sender="ap@harbor.example", body="", terms=""):
        due = today + timedelta(days=days)
        text = f"Invoice number: {number}\nAmount due: {amount}\nDue date: {due:%m/%d/%Y}\n{terms}{body}"
        return process_message(RawMessage(
            id=f"m-{number}", subject=f"Invoice {number}", sender_name=name, sender_email=sender, received_at=NOW - timedelta(days=1), body_text=text, body_preview="",
            has_attachments=False, internet_message_id=f"<{number}@x>"), store, settings, now=NOW)

    add("HP-1", "$1,100.10", 0)
    add("HP-2", "$200.20", 1)
    add("GB-7", "£80.00", 2, "Thames Paper", "ar@thames.example")
    add("LATE-9", "$5.00", 40, "Summit Tools", "ar@summit.example")
    bad = add("BAD-1", "$9,000.00", 0, "Mallory Supply", "pay@mallory.example")
    store.change_email(bad.id, lambda one: one.flags.append("fraud_risk"))
    return store


@pytest.fixture
def url(filled, settings):
    with serving(create_app(settings, filled)) as address:
        yield address


@pytest.fixture
def page():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chromium_path(), args=["--no-sandbox"])
        opened = browser.new_page(viewport={"width": 1366, "height": 768})
        opened.set_default_timeout(10_000)
        opened.wrong = []
        opened.on("pageerror", lambda error: opened.wrong.append(str(error)))
        yield opened
        assert opened.wrong == []
        browser.close()


def _choose(page, url):
    page.goto(url + "/app/pay-run")
    page.wait_for_selector(".pr-row")


def _by(page, days):
    page.locator("#pr-day").fill((datetime.fromisoformat(page.evaluate("fetch('/api/pay-runs', {headers: {'X-CloseDesk': '1'}}).then(r => r.json()).then(d => d.today)")) + timedelta(days=days)).date().isoformat())
    page.get_by_role("button", name="Tick these").click()


def test_from_bills_to_pay_to_paid_and_undone(page, url, filled):
    page.goto(url + "/app/bills")
    page.get_by_role("link", name="Make a payment run").first.click()
    page.wait_for_selector(".pr-row")
    assert "BAD-1" not in page.locator(".pay-run").inner_text() and "1 bill held as possible payment fraud" in page.locator(".pay-run").inner_text()
    _by(page, 2)
    assert page.locator(".pr-total").inner_text() == "$1,300.30 + £80.00 in 3 bills" and "3 bills due by then are ticked" in page.locator(".pr-status").inner_text()
    page.get_by_role("checkbox", name="Thames Paper").uncheck()
    assert page.locator(".pr-total").inner_text() == "$1,300.30 in 2 bills"
    page.get_by_role("button", name="Make the page to approve").click()
    page.wait_for_selector(".pr-file")
    assert page.locator(".pay-run h1").inner_text() == "$1,300.30 in 2 bills"
    page.get_by_role("button", name="Mark these 2 bills paid").click()
    page.get_by_role("button", name="Undo: put its bills back to pay").wait_for()
    assert filled.is_done("m-HP-1") and filled.is_done("m-HP-2") and not filled.is_done("m-GB-7")
    page.locator("#toasts").get_by_role("button", name="Undo").click()
    page.get_by_role("button", name="Mark these 2 bills paid").wait_for()
    assert not filled.is_done("m-HP-1") and not filled.is_done("m-HP-2")
    page.goto(url + "/app/bills")
    page.wait_for_selector(".kind-bill")
    assert page.get_by_text("In payment run 1").count() == 2
    page.goto(url + "/app/pay-run")
    page.locator(".pr-runs a").click()
    page.wait_for_selector(".pr-file")


def test_with_the_keys_alone(page, url, filled):
    _choose(page, url)
    page.get_by_role("checkbox", name="HP-1").focus()
    page.keyboard.press("Space")
    assert page.locator(".pr-total").inner_text() == "$1,100.10 in 1 bill"
    page.get_by_role("button", name="Make the page to approve").focus()
    page.keyboard.press("Enter")
    page.wait_for_selector(".pr-file")
    page.get_by_role("button", name="Mark this bill paid").focus()
    page.keyboard.press("Enter")
    page.get_by_role("button", name="Undo: put its bills back to pay").wait_for()
    page.keyboard.press("z")
    page.get_by_role("button", name="Mark this bill paid").wait_for()
    assert not filled.is_done("m-HP-1")


def test_the_ticks_stay_through_a_reload_and_a_look_at_a_bill(page, url):
    _choose(page, url)
    page.get_by_role("checkbox", name="HP-2").check()
    page.reload()
    page.wait_for_selector(".pr-row")
    assert page.locator(".pr-total").inner_text() == "$200.20 in 1 bill"
    page.locator(".pr-row a", has_text="Harbor Packaging").first.click()
    page.wait_for_selector(".rd[data-email]")
    page.keyboard.press("Escape")
    page.wait_for_selector(".pr-row")
    assert page.locator(".pr-total").inner_text() == "$200.20 in 1 bill"


def test_nothing_ticked_makes_no_run(page, url, filled):
    _choose(page, url)
    page.get_by_role("button", name="Make the page to approve").click(force=True)
    page.wait_for_timeout(200)
    assert filled.pay_runs() == []


def test_a_change_elsewhere_stops_the_marking_and_shows_it(page, url, filled, settings):
    _choose(page, url)
    _by(page, 2)
    page.get_by_role("button", name="Make the page to approve").click()
    button = page.get_by_role("button", name="Mark these 3 bills paid")
    button.wait_for()
    filled.change_email("m-HP-2", lambda one: one.flags.append("fraud_risk"))
    button.evaluate("button => button.click()")  # at once, before the page hears of it by itself
    page.wait_for_selector(".pr-out")
    assert "Now held as possible payment fraud" in page.locator(".pr-out").inner_text() and not filled.is_done("m-HP-1")
    assert page.locator(".pay-run h1").inner_text() == "$1,100.10 + £80.00 in 2 bills"


@pytest.mark.parametrize("width", [360, 900])
def test_a_narrow_window_cuts_nothing_off(page, url, width):
    page.set_viewport_size({"width": width, "height": 700})
    _choose(page, url)
    _by(page, 60)
    wide = "() => [document.documentElement, ...document.querySelectorAll('.page, .pr-row, .pr-foot')].some(el => el.scrollWidth > el.clientWidth + 1)"
    assert not page.evaluate(wide)
    page.get_by_role("button", name="Make the page to approve").click()
    page.wait_for_selector(".pr-file")
    assert not page.evaluate(wide)
    page.goto(url + "/pay-run/1")
    assert not page.evaluate("document.documentElement.scrollWidth > innerWidth + 1")


def test_the_printed_page_has_all_of_it(page, url):
    _choose(page, url)
    _by(page, 60)
    page.get_by_role("button", name="Make the page to approve").click()
    page.wait_for_selector(".pr-file")
    page.goto(url + "/pay-run/1")
    page.emulate_media(media="print")
    text = page.locator("body").inner_text()
    assert "To print this page" not in text and "Approved by" in text and "$1,305.30 + £80.00 in 4 bills" in text and "BAD-1" not in text
    assert len(page.pdf(format="A4")) > 1000
