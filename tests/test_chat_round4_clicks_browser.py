"""Ask CloseDesk used by clicking and typing, in a real browser: the workspace's panel, the classic pages' panel and the
chat's own window. Skipped without Playwright's Chromium."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright")

from controller_inbox import web  # noqa: E402
from liveserver import chromium_path, serving  # noqa: E402

WHERE = {"workspace": "/app/all", "classic": "/", "window": "/chat/window"}


@pytest.fixture
def page():
    from playwright.sync_api import sync_playwright

    path = chromium_path()
    if path is None:
        pytest.skip("No Chromium")
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=path)
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        yield page
        browser.close()
    assert not errors


def _open(page, where):
    box = page.locator("#chat textarea")
    page.wait_for_load_state("networkidle")
    if not box.is_visible():
        page.click("#chat-btn" if where == "workspace" else "#chat-toggle")
    box.wait_for()
    return box


@pytest.mark.parametrize("where", list(WHERE))
def test_a_question_half_typed_is_there_after_the_page_is_loaded_again(settings, store, page, where):
    with serving(web.create_app(settings, store)) as base:
        page.goto(base + WHERE[where])
        _open(page, where).fill("How much do we owe")
        page.reload()
        assert _open(page, where).input_value() == "How much do we owe"
        # Once it is asked, it doesn't come back.
        page.press("#chat textarea", "Enter")
        page.wait_for_selector("#chat .msg.user")
        page.wait_for_selector("#chat .msg:not(.user):not(.pending)")
        page.reload()
        assert _open(page, where).input_value() == ""


def test_a_question_half_typed_in_the_classic_pages_goes_to_the_next_page(settings, store, page):
    with serving(web.create_app(settings, store)) as base:
        page.goto(base)
        _open(page, "classic").fill("Who has not replied")
        page.click("nav a:has-text('Bills to pay')")
        page.wait_for_url("**/bills**")
        assert _open(page, "classic").input_value() == "Who has not replied"
