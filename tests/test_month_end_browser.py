"""The Month-end page in a real browser, in both views: ticks, notes, the keyboard, a phone's width."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox import services
from controller_inbox.web import create_app
from liveserver import chromium_path, serving
from test_month_end import bill, box, every_day, filled  # noqa: F401  (fixtures)

pytestmark = [pytest.mark.browser, pytest.mark.skipif(chromium_path() is None, reason="no Chromium on this machine")]
HERE = "?month=2026-11"


@pytest.fixture
def page():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chromium_path(), args=["--no-sandbox"])
        opened = browser.new_page(viewport={"width": 1366, "height": 768})
        opened.wrong = []
        opened.on("pageerror", lambda error: opened.wrong.append(str(error)))
        yield opened
        assert opened.wrong == []
        browser.close()


@pytest.fixture
def url(filled, settings):  # noqa: F811
    with serving(create_app(settings, filled)) as address:
        yield address


def _open(page, url, path="/app/month-end" + HERE):
    page.goto(url + path)
    page.wait_for_selector(".month-section")


def test_a_tick_and_a_note_with_the_keyboard_alone(page, url, filled):  # noqa: F811
    _open(page, url)
    row = page.locator("#month-expected .month-row")
    check = page.get_by_role("checkbox", name="Tick: Brightline Cleaning, not here")
    check.focus()
    page.keyboard.press("Space")
    page.wait_for_function("document.querySelector('.month-end [role=status]').textContent === 'Ticked.'")
    assert "1 of" in page.locator(".month-done").inner_text() and filled.month_marks("2026-11")[0]["ticked_at"]
    button = row.get_by_role("button")
    button.focus()
    page.keyboard.press("Enter")
    page.keyboard.type("JE 114, e and z are only letters here")
    page.keyboard.press("Tab")
    page.keyboard.press("Enter")
    page.wait_for_selector(".month-noting", state="detached")
    assert page.evaluate("document.activeElement.textContent") == "Change note"
    page.reload()
    page.wait_for_selector(".month-section")
    assert check.is_checked() and row.locator(".month-note").inner_text().startswith("JE 114, e and z")


def test_a_note_half_written_is_there_after_looking_at_a_bill(page, url):
    _open(page, url)
    page.locator("#month-expected .month-row button").click()
    page.keyboard.type("half a note")
    page.locator("#month-expected .month-row a").first.click()
    page.wait_for_selector(".rd[data-email]")
    page.keyboard.press("Escape")
    page.wait_for_selector(".month-section")
    assert page.locator("#month-expected textarea").input_value() == "half a note"


def test_a_tick_that_isnt_saved_goes_off_again(page, url):
    _open(page, url)
    page.route("**/api/month-end/mark", lambda route: route.fulfill(status=500, body="{}"))
    check = page.locator("#month-expected input")
    check.click()
    page.wait_for_selector(".toast")
    assert not check.is_checked()


def test_going_there_by_the_keys_and_to_the_classic_view(page, url):
    page.goto(url + "/app")
    page.wait_for_selector("body.ready")
    page.keyboard.press("g")
    page.keyboard.press("e")
    page.wait_for_selector(".month-end")
    assert page.url.endswith("/app/month-end")
    page.locator(".month-end .doc-nav a").first.click()
    page.wait_for_function("location.search !== ''")
    page.wait_for_selector(".month-section")


@pytest.mark.parametrize("path", ["/app/month-end" + HERE, "/month-end" + HERE])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_a_phones_width_holds_it(page, url, path, scheme):
    page.set_viewport_size({"width": 400, "height": 800})
    page.emulate_media(color_scheme=scheme)
    _open(page, url, path)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_the_classic_page_goes_back_to_the_row(page, url):
    _open(page, url, "/month-end" + HERE)
    page.locator("#month-expected").get_by_role("button", name="Tick: Brightline Cleaning, not here").click()
    page.wait_for_selector("button:has-text('Untick')")
    assert "#row-" in page.url and "Ticked" in page.locator("body").inner_text()
    page.locator("#month-expected .month-noting summary").click()
    page.locator("#month-expected textarea").fill("JE 114")
    page.get_by_role("button", name="Save note").first.click()
    page.wait_for_selector(".month-note")
    assert page.locator(".month-note").inner_text() == "JE 114"


LEAVING = "!window.dispatchEvent(new Event('beforeunload', { cancelable: true }))"  # whether closing the tab is asked about first


def test_a_half_written_note_keeps_the_keys_over_midnight_and_is_asked_about_on_closing(page, url, monkeypatch):
    monkeypatch.setattr(services, "local_today", lambda tz, now=None: date(2026, 12, 7))
    _open(page, url)
    assert not page.evaluate(LEAVING)
    page.locator("#month-expected .month-row button").click()
    page.keyboard.type("half a note")
    page.keyboard.press("ArrowLeft")
    assert page.evaluate(LEAVING)
    page.evaluate("document.querySelector('.month-end').dataset.old = '1'")
    monkeypatch.setattr(services, "local_today", lambda tz, now=None: date(2026, 12, 8))
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_selector(".month-end:not([data-old])")
    page.keyboard.type("!")
    assert page.locator("#month-expected textarea").input_value() == "half a not!e"
    page.locator("#month-expected .month-noting button", has_text="Cancel").click()
    assert not page.evaluate(LEAVING)


def test_a_note_for_a_row_that_went_is_still_there_to_copy(page, url, box):  # noqa: F811
    _open(page, url)
    page.locator("#month-expected .month-row button").click()
    page.keyboard.type("accrued in JE 114")
    bill(box, "BC", "2026-11-17", "$1,205.00")  # the bill comes while the note is being written
    page.get_by_role("button", name="Save note").click()
    page.wait_for_selector(".month-lost")
    assert "accrued in JE 114" in page.locator(".month-lost").inner_text()
    page.get_by_role("button", name="Throw it away").press("Enter")
    assert page.locator(".month-lost").count() == 0
    page.keyboard.press("z")  # thrown away by mistake
    page.wait_for_selector(".month-lost:has-text('accrued in JE 114')")
    page.locator(".month-lost button").click()
    page.locator(".toast").get_by_role("button", name="Undo").click()
    assert "accrued in JE 114" in page.locator(".month-lost").inner_text()


@pytest.mark.parametrize("words", ["half a note", ""])
def test_a_note_being_written_keeps_its_month_when_the_page_would_move_on(page, url, monkeypatch, words):
    """Left open (or asleep) over the night of the 20th, when the page starts to open on the month after: with a note
    half written it stays on its month, and without one it moves on."""
    day = [date(2026, 12, 20)]
    monkeypatch.setattr(services, "local_today", lambda tz, now=None: day[0])
    page.goto(url + "/app/month-end")
    page.wait_for_selector(".month-section")
    page.locator("#month-expected .month-row button").click()
    page.keyboard.type(words)
    day[0] = date(2026, 12, 21)
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    if words:
        page.wait_for_url("**/app/month-end?month=2026-11")
        page.wait_for_function("document.querySelector('#top-date').textContent.includes('21')")
        page.wait_for_timeout(500)
        page.keyboard.type(", e too")
        assert page.locator(".page-title").inner_text() == "Month-end: November 2026"
        assert page.locator("#month-expected textarea").input_value() == "half a note, e too"
    else:
        page.wait_for_selector(".page-title:has-text('December')")


def test_esc_leaves_a_note_and_keeps_what_was_typed(page, url):
    _open(page, url)
    row = page.locator("#month-expected .month-row")
    row.locator("button").click()
    page.keyboard.type("called them, on its way")
    page.keyboard.press("Escape")
    area = row.locator("textarea")
    assert area.input_value() == "called them, on its way"
    assert page.evaluate("!['TEXTAREA', 'BODY'].includes(document.activeElement.tagName)")
    page.keyboard.press("Escape")  # out of the field already: still nothing thrown away
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.tagName") == "TEXTAREA"
    page.keyboard.press("Escape")
    page.keyboard.press("g")
    page.keyboard.press("b")
    page.wait_for_url("**/app/bills")
    page.go_back()
    page.wait_for_selector(".month-section")
    assert area.input_value() == "called them, on its way"


def test_esc_closes_a_note_box_nothing_was_typed_in(page, url):
    _open(page, url)
    button = page.locator("#month-expected .month-row button")
    button.click()
    page.keyboard.press("Escape")
    page.wait_for_selector(".month-noting", state="detached")
    assert page.evaluate("document.activeElement.textContent") == "Add note"
