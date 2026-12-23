"""What was typed or picked isn't lost to a save that failed, nor one tab's reply written over by another's."""

from __future__ import annotations

import sqlite3

import pytest

from controller_inbox import fraud, services
from test_reply_kept_browser import APPROVAL, TYPED, VIEWS, _start

REASON = "textarea[name=reason]"


def _busy(*_args, **_kwargs):
    raise sqlite3.OperationalError("database is locked")


def _correct(page, site, words):
    page.goto(f"{site}/inbox")
    page.locator(f"a[href*='/inbox/{APPROVAL}']").first.click()
    page.locator(".drawer-body details.correct summary").click()
    page.fill(f".drawer-body {REASON}", words)
    page.select_option(".drawer-body select[name=category]", "remittance_advice")


def test_a_correction_typed_in_the_preview_is_back_after_a_failed_save(site, page, loaded, monkeypatch):
    monkeypatch.setattr(services, "correct_category", _busy)
    _correct(page, site, "These are remittances.")
    page.click(".drawer-body .correct button[type=submit]")
    page.click("[data-back]")
    page.locator(f".drawer-body {REASON}").wait_for()  # the preview is open again
    assert page.input_value(f".drawer-body {REASON}") == "These are remittances."
    assert page.input_value(".drawer-body select[name=category]") == "remittance_advice"
    assert page.locator(".drawer-body details.correct").get_attribute("open") is not None


def test_a_correction_saved_or_never_sent_is_as_before(site, page, loaded):
    _correct(page, site, "These are remittances.")
    page.click(".drawer-close")
    page.locator(f"a[href*='/inbox/{APPROVAL}']").first.click()
    page.locator(f".drawer-body {REASON}").wait_for()
    assert page.input_value(f".drawer-body {REASON}") == "These are remittances."  # closed, not thrown away
    page.click(".drawer-body .correct button[type=submit]")
    page.wait_for_url("**notice=corrected**")
    assert page.locator("#drawer").is_hidden()
    page.locator(f"a[href*='/inbox/{APPROVAL}']").first.click()
    page.locator(".drawer-body details.correct").wait_for()
    assert page.input_value(f".drawer-body {REASON}") == ""  # saved: the form is empty again
    assert page.locator(".drawer-body details.correct").get_attribute("open") is None


def _second(page, site, view):
    other = page.context.new_page()
    other.goto(f"{site}/{VIEWS[view][0]}")
    other.locator(VIEWS[view][2]).wait_for()
    return other


@pytest.mark.parametrize("view", VIEWS)
def test_a_reply_typed_in_another_tab_is_not_written_over_unseen(site, page, loaded, view):
    box = _start(page, site, view)
    page.fill(box, TYPED)
    other = _second(page, site, view)
    page.fill(box, "First tab.")
    assert not page.locator(".draft-apart").is_visible()  # one tab going on: nothing to say
    other.fill(box, "Second tab.")
    other.locator(".draft-apart").wait_for()
    assert other.input_value(box) == "Second tab."
    fresh = _second(page, site, view)
    assert fresh.input_value(box) == "First tab."  # not written over
    fresh.close()
    other.reload()
    other.locator(".draft-apart").wait_for()
    assert other.input_value(box) == "Second tab."  # its own, also after loading again
    other.get_by_role("button", name="Keep this one instead").click()
    assert not other.locator(".draft-apart").is_visible()
    fresh = _second(page, site, view)
    assert fresh.input_value(box) == "Second tab."
    page.fill(box, "First tab again.")  # now it is the first that hasn't seen it
    page.locator(".draft-apart").wait_for()


@pytest.mark.parametrize("view", VIEWS)
def test_the_same_words_in_two_tabs_say_nothing(site, page, loaded, view):
    box = _start(page, site, view)
    page.fill(box, TYPED)
    other = _second(page, site, view)
    other.fill(box, TYPED)
    page.fill(box, f"{TYPED} Thanks.")
    page.fill(box, f"{TYPED} Thanks. D.")
    assert not page.locator(".draft-apart").is_visible()


def test_closing_an_old_copy_leaves_the_other_tabs_reply(site, page, loaded):
    box = _start(page, site, "workspace")
    page.fill(box, TYPED)
    other = _second(page, site, "workspace")
    other.fill(box, "Second tab.")
    page.get_by_role("button", name="Close the draft").click()
    fresh = _second(page, site, "workspace")
    assert fresh.input_value(box) == "Second tab."


# ---- what must not change ----


@pytest.mark.parametrize("view", VIEWS)
def test_one_tab_going_between_the_views_and_back_says_nothing(site, page, loaded, view):
    box = _start(page, site, view)
    page.fill(box, TYPED)
    path, _button, there = VIEWS["classic" if view == "workspace" else "workspace"]
    page.goto(f"{site}/{path}")
    page.locator(there).wait_for()
    page.fill(there, "Gone on with.")
    page.go_back()
    page.locator(box).wait_for()
    assert page.input_value(box) == "Gone on with."
    page.locator(box).press("End")
    page.keyboard.type(" And more.")
    page.reload()
    page.locator(box).wait_for()
    assert page.input_value(box) == "Gone on with. And more."
    assert not page.locator(".draft-apart").is_visible()


@pytest.mark.parametrize("view", VIEWS)
def test_written_again_in_one_tab_or_closed_in_the_other_says_nothing(site, page, loaded, view):
    box = _start(page, site, view)
    page.fill(box, TYPED)
    again = page.get_by_role("button", name="Write it again").first
    again.click()
    page.wait_for_function("([box, typed]) => document.querySelector(box).value !== typed", arg=[box, TYPED])
    page.fill(box, "After writing it again.")
    other = _second(page, site, view)
    other.fill(box, "")  # thrown away there: nothing of theirs to write over
    page.fill(box, "Still going.")
    assert not page.locator(".draft-apart").is_visible()


def test_a_held_emails_correction_comes_back_and_still_asks(site, page, loaded):
    held = next(one.id for one in loaded.list_emails(limit=500) if fraud.attachments_locked(one))
    page.goto(f"{site}/inbox")
    link = f"a[href*='/inbox/{held}']"
    if not page.locator(link).count():
        page.goto(f"{site}/fraud")
    page.locator(link).first.click()
    page.locator(".drawer-body details.correct summary").click()
    page.select_option(".drawer-body select[name=category]", "remittance_advice")
    page.fill(f".drawer-body {REASON}", "Checked by phone.")
    page.click(".drawer-body .correct button[type=submit]")
    page.click("dialog.sure button:has-text('Cancel')")  # said no: nothing sent
    page.wait_for_selector("dialog.sure", state="detached")
    page.click(".drawer-close")
    page.locator(link).first.click()
    page.locator(f".drawer-body {REASON}").wait_for()
    assert page.input_value(f".drawer-body {REASON}") == "Checked by phone."
    assert page.inner_text(".drawer-body .correct button[type=submit]") == "Not fraud: save and learn"
    assert fraud.attachments_locked(loaded.get_email(held))
