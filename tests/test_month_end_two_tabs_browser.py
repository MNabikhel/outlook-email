"""In a real browser: a note typed and not saved, two tabs on one note, and pages left open while new mail arrives."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox import services
from controller_inbox.web import create_app
from liveserver import chromium_path, serving
from test_month_end import bill, box, every_day, filled  # noqa: F401  (fixtures)
from test_month_end_browser import _open, page, url  # noqa: F401  (fixtures)
from test_vendor_page import SUMMIT, usual
import test_vendor_views
from test_vendors import mail, ours  # noqa: F401 (a fixture)

pytestmark = [pytest.mark.browser, pytest.mark.skipif(chromium_path() is None, reason="no Chromium on this machine")]
HERE = "?month=2026-11"
ROW = "#month-expected .month-row"
CLASSIC = "#month-expected .month-rows > li"


def awake(page):  # noqa: F811
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")


def test_classic_a_typed_note_stays_through_the_new_days_link(page, url, monkeypatch):  # noqa: F811
    monkeypatch.setattr(services, "local_today", lambda tz, now=None: date(2026, 12, 7))
    page.goto(url + "/month-end")
    page.locator(f"{CLASSIC} summary").click()
    page.locator(f"{CLASSIC} textarea").fill("typed, not saved")
    monkeypatch.setattr(services, "local_today", lambda tz, now=None: date(2026, 12, 22))  # past the 20th: the next month
    page.wait_for_timeout(5100)
    awake(page)
    page.get_by_role("link", name="Show it as it is today").click()
    page.wait_for_url("**/month-end?month=2026-11")
    assert page.locator(f"{CLASSIC} textarea").input_value() == "typed, not saved"
    assert page.locator(f"{CLASSIC} textarea").is_visible()


def test_classic_typed_stays_through_another_tick_and_a_saved_one_is_done(page, url, filled):  # noqa: F811
    page.goto(url + "/month-end" + HERE)
    page.locator(f"{CLASSIC} summary").click()
    page.locator(f"{CLASSIC} textarea").fill("half")
    page.locator(f"{CLASSIC} .month-tick button").click()
    page.wait_for_selector(f"{CLASSIC} .month-tick button:has-text('Untick')")
    assert page.locator(f"{CLASSIC} textarea").input_value() == "half"
    page.locator(f"{CLASSIC} .month-noting button").click()
    page.wait_for_selector(f"{CLASSIC} .month-note:has-text('half')")
    assert not page.locator(f"{CLASSIC} textarea").is_visible()
    page.reload()
    assert not page.locator(f"{CLASSIC} textarea").is_visible()


@pytest.mark.parametrize("path,row", [("/month-end", CLASSIC), ("/app/month-end", ROW)])
def test_the_second_tab_is_told_and_keeps_its_words(page, url, filled, path, row):  # noqa: F811
    other = page.context.browser.new_page()
    classic = path == "/month-end"

    def write(tab, words):
        if not tab.locator(f"{row} textarea").is_visible():
            tab.locator(f"{row} summary" if classic else f"{row} button").click()
        tab.locator(f"{row} textarea").fill(words)

    def send(tab):
        tab.get_by_role("button", name="Save note").first.click()

    for tab in (page, other):
        tab.goto(url + path + HERE)
        tab.wait_for_selector(".month-section")
    write(page, "first tab")
    write(other, "second tab")
    send(page)
    page.wait_for_selector(f"{row} .month-note:has-text('first tab')")
    send(other)
    other.wait_for_selector("text=changed somewhere else")
    other.wait_for_selector(f"{row} .month-note:has-text('first tab')")
    assert other.locator(f"{row} textarea").input_value() == "second tab"
    assert filled.month_marks("2026-11")[0]["note"] == "first tab"
    send(other)
    other.wait_for_selector(f"{row} .month-note:has-text('second tab')")
    assert filled.month_marks("2026-11")[0]["note"] == "second tab"
    # One tab saving its own note again and again is never refused.
    write(other, "second tab, more")
    send(other)
    other.wait_for_selector(f"{row} .month-note:has-text('second tab, more')")


def test_new_mail_redraws_the_month_and_keeps_what_was_open(page, url, filled, box):  # noqa: F811
    page.set_viewport_size({"width": 1366, "height": 400})
    _open(page, url)
    page.locator(f"{ROW} button").click()
    page.keyboard.type("half a note")
    page.evaluate("document.querySelector('#reader').scrollTop = 60")
    bill(box, "BC", "2026-11-17", "$1,205.00")  # the missing one arrives
    awake(page)
    page.wait_for_selector(ROW, state="detached", timeout=30000)
    # Its row went: the words are still on the page.
    assert "half a note" in page.locator(".month-lost").inner_text()


def test_new_mail_keeps_the_note_the_caret_and_the_place(page, url, filled, box):  # noqa: F811
    page.set_viewport_size({"width": 1366, "height": 300})
    _open(page, url)
    page.locator(f"{ROW} button").click()
    page.keyboard.type("half a note")
    page.keyboard.press("ArrowLeft")
    before = page.evaluate("document.querySelector('#reader').scrollTop")
    assert before > 0
    old = page.locator(".lede").first.inner_text()
    box("later", "2026-12-12", "Lunch", "Nothing needed.")
    awake(page)
    page.wait_for_function("old => document.querySelector('.month-end .lede').innerText !== old", arg=old, timeout=30000)
    assert page.locator(f"{ROW} textarea").input_value() == "half a note"
    assert page.evaluate("[document.activeElement.tagName, document.activeElement.selectionStart]") == ["TEXTAREA", 10]
    assert page.evaluate("document.querySelector('#reader').scrollTop") == before


def test_new_mail_redraws_a_vendors_page_and_keeps_the_fold_and_the_place(page, store, ours, monkeypatch):  # noqa: F811
    monkeypatch.setattr(services, "board_day", lambda *args, **kwargs: test_vendor_views.TODAY)
    usual(store, ours)
    mail(store, ours, "SE-2240", "4,900.00", days=3)
    with serving(create_app(ours, store)) as base:
        page.set_viewport_size({"width": 1366, "height": 400})
        page.goto(f"{base}/app/vendor/{SUMMIT}")
        page.wait_for_selector(".vendor details")
        for fold in page.locator(".vendor details summary").all():  # their earlier bills, and what they charged
            fold.click()
        where = "[...document.querySelectorAll('#reader, .vendor .rd-scroll')].map(el => el.scrollTop)"
        page.evaluate("for (const el of document.querySelectorAll('#reader, .vendor .rd-scroll')) el.scrollTop = 120")
        before = page.evaluate(where)
        assert any(before)
        mail(store, ours, "SE-2241", "780.00", days=2, due="09/18/2026")
        awake(page)
        page.wait_for_selector(".vendor :text('SE-2241')", timeout=30000)
        assert page.locator(".vendor details").evaluate_all("all => all.length === 2 && all.every(el => el.open)")
        assert page.evaluate(where) == before


def test_classic_a_note_whose_row_went_is_still_shown(page, url, box):  # noqa: F811
    page.goto(url + "/month-end" + HERE)
    page.locator(f"{CLASSIC} summary").click()
    page.locator(f"{CLASSIC} textarea").fill("chase them on Monday")
    bill(box, "BC", "2026-11-17", "$1,205.00")  # the missing one arrives, and its row goes
    page.get_by_role("button", name="Save note").first.click()
    page.wait_for_selector("#month-lost:has-text('chase them on Monday')")
    page.reload()
    page.locator("#month-lost button").press("Enter")
    assert not page.locator("#month-lost").count()
    page.keyboard.press("z")  # thrown away by mistake
    page.wait_for_selector("#month-lost:has-text('chase them on Monday')")
    page.reload()
    page.locator("#month-lost button").click()
    page.reload()
    assert not page.locator("#month-lost").count()
