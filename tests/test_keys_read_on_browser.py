"""Reading by keyboard in the workspace, in a real browser: scrolling the open email, going to a page and back from a
file, and the keys for a reply and a file."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright")

from test_workspace_lists_browser import _ready  # noqa: E402

pytestmark = pytest.mark.browser

TOPS = "() => [document.querySelector('#reader').scrollTop, document.querySelector('.list-body').scrollTop]"
READING = "() => document.querySelector('#reader').scrollTop > 100"
AT_THE_TOP = "() => document.querySelector('#reader').scrollTop === 0"


def _open_by_keys(page, site, times: int = 2) -> None:
    page.set_viewport_size({"width": 1366, "height": 500})
    _ready(page, f"{site}/app")
    for _ in range(times):
        page.keyboard.press("j")
    page.keyboard.press("Enter")
    page.wait_for_selector(".rd-subject")


# ---------- Reading on ----------


@pytest.mark.parametrize("on, back", [("PageDown", "PageUp"), ("Space", "Shift+Space")])
def test_the_page_keys_scroll_the_open_email_not_the_list(site, page, on, back):
    _open_by_keys(page, site)
    page.keyboard.press(on)
    page.wait_for_function(READING, timeout=5000)
    assert page.evaluate(TOPS)[1] == 0
    page.keyboard.press(back)
    page.wait_for_function(AT_THE_TOP, timeout=5000)


def test_the_page_keys_scroll_an_email_opened_by_its_address(site, page):
    """The keys were nowhere on the page."""
    page.set_viewport_size({"width": 1366, "height": 500})
    _ready(page, f"{site}/app/mail/demo-inv-10482-dup?in=today")
    page.wait_for_selector(".rd-subject")
    page.keyboard.press("PageDown")
    page.wait_for_function(READING, timeout=5000)


def test_with_no_email_open_the_page_keys_scroll_the_list(site, page):
    page.set_viewport_size({"width": 1366, "height": 500})
    _ready(page, f"{site}/app")
    page.keyboard.press("j")
    page.keyboard.press("PageDown")
    page.wait_for_function("() => document.querySelector('.list-body').scrollTop > 100", timeout=5000)


def test_space_still_presses_a_button_and_types_in_a_field(site, page):
    _open_by_keys(page, site)
    page.locator("#list .fchip", has_text="Due today").focus()
    page.keyboard.press("Space")
    page.locator("#list .fchip.on", has_text="Due today").wait_for()
    page.locator(".list-search").focus()
    page.keyboard.type("a b")
    assert page.locator(".list-search").input_value() == "a b"
    assert page.evaluate(TOPS)[0] == 0
