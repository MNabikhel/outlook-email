"""A day picked in Later isn't lost to a save that failed."""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from controller_inbox import later
from test_reply_kept_browser import APPROVAL


def _busy(*_args, **_kwargs):
    raise sqlite3.OperationalError("database is locked")


def test_the_day_picked_stays_when_later_could_not_be_saved(site, page, loaded, monkeypatch):
    real = later.put_away
    monkeypatch.setattr(later, "put_away", _busy)
    page.goto(f"{site}/app/mail/{APPROVAL}")
    page.locator(".rd-bar").get_by_role("button", name="Later").click()
    day = page.locator(".later-panel input[type=date]")
    picked = day.get_attribute("max")
    day.fill(picked)
    page.get_by_role("button", name="Put away until that day").click()
    page.locator(".toast.error").wait_for()
    assert day.input_value() == picked
    monkeypatch.setattr(later, "put_away", real)
    page.get_by_role("button", name="Put away until that day").click()
    page.locator(".later-panel").wait_for(state="detached")
    assert loaded.later_day(APPROVAL) == picked


def test_a_choice_that_could_not_be_saved_is_in_the_date_box(site, page, loaded, monkeypatch):
    monkeypatch.setattr(later, "put_away", _busy)
    page.goto(f"{site}/app/mail/{APPROVAL}")
    page.locator(".rd-bar").get_by_role("button", name="Later").click()
    page.locator(".later-choice").first.wait_for()
    page.keyboard.press("1")
    page.locator(".toast.error").wait_for()
    assert page.input_value(".later-panel input[type=date]")
    page.keyboard.press("Escape")
    assert not page.locator(".later-panel").count()


def test_the_day_an_email_is_back_is_clicked_to_pick_another(site, page, loaded):
    """Only the key l did it: the button bar has Bring back in the place of Later."""
    later.put_away(loaded, APPROVAL, (date.today() + timedelta(days=30)).isoformat(), date.today())
    page.goto(f"{site}/app/mail/{APPROVAL}")
    page.locator(".rd-tags").get_by_role("button", name="Back ").click()
    day = page.locator(".later-panel input[type=date]")
    picked = day.get_attribute("max")
    day.fill(picked)
    page.get_by_role("button", name="Put away until that day").click()
    page.locator(".later-panel").wait_for(state="detached")
    assert loaded.later_day(APPROVAL) == picked
