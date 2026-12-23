"""The statement check in a real browser: the workspace's card and the classic page's, wide and on a phone."""

from __future__ import annotations

import pytest

from controller_inbox import web
from liveserver import serving
from test_statements import _earlier, _sent, _statement, _today, fill  # noqa: F401 - the day the tests are on

DRAFT = ".draft .draft-text"


@pytest.fixture
def mailbox(store, settings):
    fill(store, settings)
    with serving(web.create_app(settings, store)) as base:
        yield base


def _fits(page) -> bool:
    return page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")


@pytest.mark.browser
@pytest.mark.parametrize("width", [1366, 390])
def test_the_workspace_card(mailbox, page, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(f"{mailbox}/app/mail/stmt")
    page.wait_for_selector("#rd-statement .stmt li")
    page.locator("#rd-statement").scroll_into_view_if_needed()
    assert _fits(page) and page.locator("#rd-statement .stmt").first.locator("li").count() == 5
    assert page.evaluate("() => { const c = document.querySelector('#rd-statement'); return c.scrollWidth <= c.clientWidth; }")

    page.click("button[aria-label='We have it: RC-2219']")
    page.wait_for_selector("#rd-statement :text('You said you have it')")
    page.click(".toast button:has-text('Undo')")
    page.wait_for_selector("button[aria-label='We have it: RC-2219']")

    page.click("#rd-statement button:has-text('Ask for the 2 missing invoices')")
    page.wait_for_function(f"() => document.querySelector('{DRAFT}')?.value.includes('RC-2212')")
    assert "RC-2225" not in page.input_value(DRAFT)
    page.keyboard.type("Hello ")  # typed next, it goes into the request: on the button, e was Done
    assert "Hello " in page.input_value(DRAFT)

    page.click("#rd-statement a:has-text('RC-2207')")
    page.wait_for_url("**/app/mail/second/file/1?tab=preview")


@pytest.mark.browser
@pytest.mark.parametrize("width", [1366, 390])
def test_the_classic_card(mailbox, page, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(f"{mailbox}/inbox/stmt")
    page.wait_for_selector("#statement tbody tr")
    page.locator("#statement").scroll_into_view_if_needed()
    assert _fits(page)

    page.click("button[aria-label='We have it: RC-2219']")
    page.wait_for_selector("#statement .notice:has-text('Saved.')")
    page.click("#statement button[aria-label='Undo: we have RC-2219']")
    page.wait_for_selector("button[aria-label='We have it: RC-2219']")

    page.click("#statement button[data-about='statement']")
    page.wait_for_function("() => [...document.querySelectorAll('.draft-text')].some((box) => box.value.includes('RC-2212'))")
    page.keyboard.type("Hello ")
    assert page.evaluate("() => [...document.querySelectorAll('.draft-text')].some((box) => box.value.includes('Hello '))")


@pytest.mark.browser
def test_asking_for_the_missing_invoices_takes_the_keyboard_to_the_draft(mailbox, page):
    """A small laptop at 200%: the draft opens far above the button, and focus stayed on the button, off the screen."""
    page.set_viewport_size({"width": 683, "height": 384})
    page.goto(f"{mailbox}/app/mail/stmt")
    page.focus("#rd-statement button:has-text('Ask for the 2 missing invoices')")
    page.keyboard.press("Enter")
    page.wait_for_function(f"() => document.querySelector('{DRAFT}')?.value.includes('RC-2212')")
    assert page.evaluate(f"document.activeElement === document.querySelector('{DRAFT}')")


@pytest.mark.browser
def test_a_long_statement_prints_every_line(store, settings, page):
    """The card shows twelve lines and "Show all 20" on screen; paper can't be clicked, so it has all twenty."""
    _earlier(store, settings)
    _sent(store, settings, _statement(tuple((f"RC-{3000 + n}", f"11/{n + 1:02d}/2026", f"{100 + n}.00") for n in range(20))))
    with serving(web.create_app(settings, store)) as base:
        page.goto(f"{base}/app/mail/stmt")
        rows = page.locator("#rd-statement .stmt").first.locator("li:visible")
        rows.first.wait_for()
        assert rows.count() == 12
        page.emulate_media(media="print")
        assert rows.count() == 20
        page.emulate_media(media="screen")
        assert rows.count() == 12
        page.click("#rd-statement button:has-text('Show all 20')")
        assert rows.count() == 20 and page.locator("#rd-statement button:has-text('Show all')").count() == 0
