"""CloseDesk was closed for a moment with the workspace open: what the reading pane does once it answers again."""

from __future__ import annotations

import pytest

from test_workspace_lists_browser import _ready

pytestmark = pytest.mark.browser

GONE = "CloseDesk isn't answering"
SUBJECT = "#reader .rd-subject"


def _answers_again(page) -> None:
    page.unroute("**/api/**")
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")  # the check made as the window is come back to


def _closed(page) -> None:
    page.route("**/api/**", lambda route: route.abort())


def _first_email_open(site, page) -> str:
    _ready(page, f"{site}/app/folder/informational")
    page.keyboard.press("j")
    page.keyboard.press("Enter")
    page.locator(SUBJECT).wait_for()
    return page.locator(SUBJECT).inner_text()


def test_the_email_opens_by_itself_once_closedesk_answers(site, page):
    first = _first_email_open(site, page)
    page.get_by_role("button", name="Draft reply").click()
    reply = page.locator("#reader .draft textarea")
    reply.wait_for()
    reply.fill("Half a reply")
    page.wait_for_timeout(800)  # kept as it is typed
    page.locator(SUBJECT).click()
    _closed(page)
    page.locator("#list .item").nth(1).click()
    page.locator("#reader", has_text=GONE).wait_for()
    at = page.url
    _answers_again(page)
    page.locator(SUBJECT).wait_for()
    assert page.url == at and page.locator(SUBJECT).inner_text() != first
    assert GONE not in page.locator("#reader").inner_text()
    page.locator("#list .item").first.click()
    page.locator(SUBJECT, has_text=first).wait_for()
    assert page.locator("#reader .draft textarea").input_value() == "Half a reply"


def test_what_is_open_since_is_left_alone(site, page):
    _first_email_open(site, page)
    _closed(page)
    page.locator("#list .item").nth(1).click()
    page.locator("#reader", has_text=GONE).wait_for()
    page.unroute("**/api/**")
    page.locator("#rail a", has_text="Bills to pay").click()
    page.locator("#reader", has_text="The invoices vendors sent you").wait_for()
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_timeout(800)
    assert "The invoices vendors sent you" in page.locator("#reader").inner_text()


def test_the_chat_is_not_about_the_email_before(site, page):
    first = _first_email_open(site, page)
    page.get_by_role("button", name="Ask CloseDesk").first.click()
    chip = page.locator("#chat .scope-chip")
    chip.wait_for()
    assert first in chip.inner_text()
    _closed(page)
    page.locator("#list .item").nth(1).click()
    page.locator("#reader", has_text=GONE).wait_for()
    assert chip.count() == 0
    _answers_again(page)
    page.locator(SUBJECT).wait_for()
    chip.wait_for()
    assert page.locator(SUBJECT).inner_text() in chip.inner_text()
