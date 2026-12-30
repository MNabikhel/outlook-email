"""Meetings that end on another day than they start, as the workspace writes them, and what a small window hides:
the calendar's top bar and the shortcuts list. In a real browser; skipped without Playwright's Chromium."""

from __future__ import annotations

from datetime import date

import pytest

pytest.importorskip("playwright")

from controller_inbox import calendar_events, services, web  # noqa: E402
from liveserver import serving  # noqa: E402

MEETINGS = [
    # uid, start, end, all day, short, in the meeting's panel
    ("audit", "2026-12-21T09:00:00-05:00", "2026-12-23T17:00:00-05:00", False,
     "Mon, Dec 21, 9am – Wed, Dec 23, 5pm", "Monday, December 21, 9am – Wednesday, December 23, 5pm"),
    ("leave", "2026-12-22", "2026-12-25", True, "All day, Tue, Dec 22 – Thu, Dec 24", "Tuesday, December 22 – Thursday, December 24 · all day"),
    ("cutover", "2026-12-22T22:00:00-05:00", "2026-12-23T02:00:00-05:00", False,
     "10pm–2am", "Tuesday, December 22 · 10pm–2am"),  # one night: on the day it starts
    ("midnight", "2026-12-21T21:00:00-05:00", "2026-12-22T00:00:00-05:00", False, "9pm–12am", "Monday, December 21 · 9pm–12am"),
    ("closed", "2026-12-21", "2026-12-22", True, "All day", "Monday, December 21 · all day"),
    ("call", "2026-12-21T09:30:00-05:00", "2026-12-21T10:00:00-05:00", False, "9:30am–10am", "Monday, December 21 · 9:30am–10am"),
]


@pytest.fixture
def busy(settings, loaded, monkeypatch):
    monkeypatch.setattr(services, "local_today", lambda tz, now=None: date(2026, 12, 21))
    monkeypatch.setattr("controller_inbox.outlook_sync.calendar_on", lambda _store: True)
    loaded.replace_meetings(
        "outlook",
        [calendar_events.Meeting(uid=uid, start=start, end=end, all_day=whole, subject=f"The {uid}", source="outlook") for uid, start, end, whole, *_ in MEETINGS],
        start="2026-01-01", end="2027-06-01",
    )
    return web.create_app(settings, loaded)


def test_a_meeting_over_more_than_one_day_says_the_day_it_ends(busy, page):
    """A meeting from Monday 9am to Wednesday 5pm read "Monday, December 21 · 9am–5pm"."""
    with serving(busy) as base:
        page.set_viewport_size({"width": 1400, "height": 900})
        page.goto(f"{base}/app/calendar?view=week&date=2026-12-21")
        for uid, _start, _end, _whole, short, long in MEETINGS:
            chip = page.locator(f".cal-chip[aria-label*='The {uid}']").first
            assert chip.get_attribute("aria-label") == f"{short} · The {uid}"
            chip.click()
            page.wait_for_selector(f".cal-panel-title:has-text('The {uid}')")
            assert page.locator(".cal-facts dd").first.inner_text() == long
        page.goto(f"{base}/app")
        today = page.locator(".today-overview")
        page.wait_for_selector(".today-overview:has-text('The audit')")
        assert MEETINGS[0][4] in today.inner_text() and "9:30am–10am" in today.inner_text()


def test_ask_closedesk_is_on_screen_on_the_calendar(loaded, settings, page):
    # With animations turned off on the computer (common over remote desktop), the bar was measured a moment before its
    # parts had their size: on half of these loads up to 34 px of the button were cut off, until the next check.
    page.emulate_media(reduced_motion="reduce")
    with serving(web.create_app(settings, loaded)) as base:
        for width in (1190, 1200, 1205, 1210, 1220, 1190, 1200, 1210):
            page.set_viewport_size({"width": width, "height": 800})
            page.goto(f"{base}/app/calendar")
            page.wait_for_selector("body.ready")
            page.wait_for_timeout(300)
            assert page.evaluate("document.querySelector('#chat-btn').getBoundingClientRect().right") <= width


def test_the_shortcuts_can_be_read_with_the_keyboard_in_a_short_window(settings, store, page):
    with serving(web.create_app(settings, store)) as base:
        page.set_viewport_size({"width": 640, "height": 360})
        page.goto(f"{base}/app/all")
        page.wait_for_selector("#top-date b", state="attached")
        page.keyboard.press("?")
        page.wait_for_selector(".help-cols")
        page.keyboard.press("Tab")
        page.keyboard.press("End")
        page.wait_for_function("(() => { const el = document.querySelector('.help-cols'); return el.scrollTop > 0 && el.scrollTop + el.clientHeight >= el.scrollHeight - 2; })()", timeout=4000)
        page.keyboard.press("Tab")
        assert page.evaluate("document.activeElement.getAttribute('aria-label')") == "Close"
        page.keyboard.press("Escape")
        assert page.locator(".help").count() == 0 or page.locator(".help").is_hidden()


def test_a_private_meeting_and_one_on_a_shared_calendar_say_what_they_are(busy, loaded, page):
    kept = [calendar_events.Meeting(uid="talk", start="2026-12-21T15:00:00+00:00", end="2026-12-21T16:00:00+00:00", subject="Severance", private=True, source="outlook")]
    theirs = [calendar_events.Meeting(uid="run", start="2026-12-21T17:00:00+00:00", end="2026-12-21T18:00:00+00:00", subject="Payment run", calendar="AP Team", source="outlook")]
    loaded.replace_meetings("outlook", kept, start="2026-01-01", end="2027-06-01")
    loaded.replace_meetings("outlook", theirs, start="2026-01-01", end="2027-06-01", calendar="AP Team")
    with serving(busy) as base:
        page.goto(f"{base}/app/calendar?view=day&date=2026-12-21")
        page.click(".cal-chip[aria-label*='Private meeting']")
        page.wait_for_selector(".cal-related:has-text('marked private: CloseDesk shows only its time')")
        assert page.locator(".cal-facts dt").all_inner_texts() == ["When", "From"]
        page.click(".cal-chip[aria-label*='Payment run · on the calendar of AP Team']")
        page.wait_for_selector(".cal-facts:has-text('The calendar of AP Team, open in your Outlook')")
        page.goto(f"{base}/app")
        page.wait_for_selector(".today-overview:has-text('Private meeting')")
        assert "Payment run" not in page.inner_text(".today-overview"), "Today has the user's own meetings"
        assert "Severance" not in page.content()


def test_the_top_bars_last_button_keeps_its_distance_from_the_edge(loaded, settings, page):
    # The bar was measured in whole pixels, one over allowed: the last button could end past the window's edge.
    with serving(web.create_app(settings, loaded)) as base:
        page.goto(f"{base}/app/calendar")
        page.wait_for_selector("body.ready")
        for width in range(1100, 1260, 8):
            page.set_viewport_size({"width": width, "height": 800})
            page.wait_for_timeout(120)
            right, padding = page.evaluate("[document.querySelector('#chat-btn').getBoundingClientRect().right, parseFloat(getComputedStyle(document.querySelector('#top')).paddingRight)]")
            assert right <= width - padding + 0.2, width
