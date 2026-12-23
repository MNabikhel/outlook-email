"""A morning's buttons by keyboard alone: one that waits for CloseDesk keeps the keys, however it ends."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright")

from controller_inbox import cost_codes, web  # noqa: E402
from liveserver import serving  # noqa: E402
from test_click_during_a_run import _bill, _codes  # noqa: E402
from test_workspace_lists_browser import _many, _ready  # noqa: E402

pytestmark = pytest.mark.browser


def _page(page, url):
    page.goto(url)
    page.wait_for_selector("body.ready")


def test_a_month_end_note_that_could_not_be_saved_leaves_the_keys_on_save(site, page):
    """Save note was switched off while it saved, and a save that failed left the keys at the top of the page."""
    _page(page, f"{site}/app/month-end")
    page.locator("#reader").get_by_role("button", name="Add note").first.click()
    page.keyboard.type("Called them")
    page.route("**/api/month-end/**", lambda route: route.fulfill(status=500, json={"detail": "No room on the disk."}))
    save = page.locator("#reader").get_by_role("button", name="Save note")
    save.focus()
    page.keyboard.press("Enter")
    page.wait_for_selector("text=No room on the disk.")
    assert page.evaluate("document.activeElement.textContent.trim()") == "Save note"


def test_writing_the_digest_again_keeps_the_keys_on_the_page(site, page):
    _ready(page, f"{site}/app")
    page.evaluate("() => fetch('/api/digest/rebuild', {method: 'POST', headers: {'X-CloseDesk': '1', 'Content-Type': 'application/json'}, body: '{}'})")
    _page(page, f"{site}/app/digest")
    button = page.locator("#reader").get_by_role("button", name="Rebuild")
    button.first.focus()
    page.keyboard.press("Enter")
    page.wait_for_selector("text=Today's digest is written again.")
    page.wait_for_timeout(800)
    assert page.evaluate("document.activeElement !== document.body")


def test_load_more_from_the_keyboard_keeps_the_place(site, page, loaded):
    _many(loaded, 230)
    _ready(page, f"{site}/app/all")
    button = page.locator("#list .list-more button").first
    button.focus()
    before = page.locator("#list .items").evaluate("el => el.scrollTop")
    page.keyboard.press("Enter")
    page.wait_for_function("() => document.querySelectorAll('#list .item').length > 200")
    page.wait_for_timeout(500)
    assert page.evaluate("Boolean(document.activeElement.closest('#list'))"), page.evaluate("document.activeElement.outerHTML.slice(0, 200)")
    assert page.locator("#list .items").evaluate("el => el.scrollTop") >= before


@pytest.mark.parametrize("path", ["/app/all", "/app/important"])
def test_next_email_pressed_to_the_end_keeps_the_keys(site, page, path):
    _ready(page, f"{site}{path}")
    page.keyboard.press("j")
    page.keyboard.press("Enter")
    button = page.locator("#reader").get_by_role("button", name="Next email")
    button.wait_for()
    button.focus()
    for _ in range(25):
        if page.evaluate("Boolean(document.querySelector('#reader [aria-label=\"Next email\"]:disabled'))"):
            break
        page.keyboard.press("Enter")
        page.wait_for_timeout(300)
        assert page.evaluate("document.activeElement !== document.body")


def test_a_sample_that_could_not_be_loaded_leaves_its_button_on(settings, store, page):
    """The button stayed switched off for good after a failure, so it could not be tried again."""
    with serving(web.create_app(settings, store)) as base:
        _page(page, f"{base}/app")
        page.route("**/api/settings/sample", lambda route: route.fulfill(status=500, json={"detail": "No room on the disk."}))
        button = page.get_by_role("button", name="Load sample mailbox").first
        button.focus()
        page.keyboard.press("Enter")
        page.wait_for_selector("text=No room on the disk.")
        assert button.is_enabled() and button.get_attribute("aria-disabled") is None
        assert page.evaluate("document.activeElement.textContent.trim()") == "Load sample mailbox"


def test_confirming_a_cost_code_from_the_keyboard_stays_at_the_codes(site, page, loaded, settings):
    """The Confirm button goes with the answer, and the keys went to the heading at the top of the email."""
    _codes(settings)
    _bill(loaded, settings, 1)
    signature = cost_codes._stamp(cost_codes.load(settings), loaded.get_email("m1"))
    code = {"code": "5003.100", "description": "", "source": "", "where": "", "evidence": ""}
    loaded.save_cost_coding("m1", status="suggested", codes=[code], signature=signature)
    loaded.set_state(cost_codes.SIGNATURE_KEY, cost_codes.load(settings).signature)
    _page(page, f"{site}/app/mail/m1")
    page.get_by_role("button", name="Confirm code").focus()
    page.keyboard.press("Enter")
    page.locator("#rd-coding", has_text="Confirmed").wait_for()
    page.wait_for_timeout(800)
    assert page.evaluate("Boolean(document.activeElement.closest('#rd-coding'))")
