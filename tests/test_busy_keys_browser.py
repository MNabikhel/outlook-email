"""A button that waits for CloseDesk keeps the keys: switched off, it dropped them off the page."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright")

pytestmark = pytest.mark.browser

PLACED = "() => document.activeElement !== document.body"


def _ready(page, url):
    page.goto(url)
    page.wait_for_selector("body.ready")
    page.wait_for_load_state("networkidle")


def _press(page, button):
    button.focus()
    with page.expect_response(lambda r: r.request.method == "POST"):
        page.keyboard.press("Enter")
    page.wait_for_timeout(1200)
    assert page.evaluate(PLACED)


@pytest.mark.parametrize("path", ["/app/coding", "/app/settings"])
def test_opening_the_workbook_keeps_the_keys(site, page, path):
    page.route("**/coding/open", lambda route: route.fulfill(json={"ok": True, "message": "Opened."}))
    _ready(page, site + path)
    _press(page, page.locator("#reader").get_by_role("button", name="Open workbook"))


def test_needs_me_on_today_keeps_the_keys(site, page):
    _ready(page, f"{site}/app")
    button = page.locator("#reader button", has_text="Needs me").first
    button.wait_for(state="attached")
    button.evaluate("b => { for (let d = b.closest('details'); d; d = d.parentElement.closest('details')) d.open = true; }")
    _press(page, button)


@pytest.mark.parametrize("name", ["Same bill: close this copy", "Different bills"])
def test_answering_about_a_second_copy_keeps_the_keys(site, page, name):
    _ready(page, f"{site}/app/mail/demo-inv-10482-dup")
    _press(page, page.locator("#reader").get_by_role("button", name=name))
