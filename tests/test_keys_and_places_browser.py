"""Going about the workspace with the keys: words typed are never taken for shortcuts, and a place gone back to is as it
was left. Skipped without Playwright's Chromium."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright")

ON_THE_LIST = "() => document.activeElement.matches('#list .items')"
IN_THE_BOX = "() => document.activeElement.matches('.list-search')"
CHOSEN = "() => document.activeElement.value.slice(document.activeElement.selectionStart, document.activeElement.selectionEnd)"


def _ready(page, url):
    page.goto(url)
    page.wait_for_selector("body.ready")
    page.wait_for_load_state("networkidle")


# ---------- Words typed are words ----------


def test_the_search_key_in_a_file_opens_a_box_to_type_in(site, page, loaded):
    """The list's own box is out of sight there: the words typed were shortcuts, and "delta" marked the bill done."""
    _ready(page, f"{site}/app/mail/demo-inv-10482/file/1?in=bills")
    page.locator(".file-view").wait_for()
    page.keyboard.press("/")
    page.keyboard.type("delta")
    assert page.locator(".palette input").input_value() == "delta"
    page.wait_for_timeout(400)
    assert not loaded.done_ids() and "/file/1" in page.url


def test_the_search_key_in_an_email_on_a_phone_opens_a_box_to_type_in(site, page, loaded):
    page.set_viewport_size({"width": 390, "height": 844})
    _ready(page, f"{site}/app/mail/demo-inv-10482?in=bills")
    page.locator(".rd-subject").wait_for()
    page.keyboard.press("/")
    page.keyboard.type("delta")
    assert page.locator(".palette input").input_value() == "delta"
    assert not loaded.done_ids()


def test_after_a_search_that_finds_nothing_the_next_words_go_in_the_box(site, page):
    _ready(page, f"{site}/app")
    page.keyboard.press("/")
    page.keyboard.type("no such words")
    page.keyboard.press("Enter")
    page.locator("#list .list-empty", has_text="No mail mentions").wait_for()
    assert page.evaluate(IN_THE_BOX) and page.evaluate(CHOSEN) == "no such words"
    page.keyboard.type("harbor")
    page.keyboard.press("Enter")
    page.wait_for_url("**/app/all?q=harbor")
    page.locator("#list .item").first.wait_for()
    page.wait_for_function(ON_THE_LIST)
    assert page.locator("#list .item").first.get_attribute("aria-selected") == "true"


def test_words_typed_while_a_search_is_on_its_way_go_in_the_box(site, page, loaded):
    _ready(page, f"{site}/app/all")
    page.route("**/api/mail?q=harbor*", lambda route: (page.wait_for_timeout(700), route.continue_()))
    page.keyboard.press("/")
    page.keyboard.type("harbor")
    page.keyboard.press("Enter")
    page.keyboard.type("steel")
    page.locator("#list .list-title", has_text="Search").wait_for()
    page.wait_for_timeout(1200)
    assert page.evaluate(IN_THE_BOX) and page.locator(".list-search").input_value() == "steel" and not loaded.done_ids()


def test_after_a_question_from_the_search_box_the_next_words_go_to_the_chat(site, page, loaded):
    _ready(page, f"{site}/app")
    page.keyboard.press("j")
    page.route("**/api/chat*", lambda route: (page.wait_for_timeout(700), route.continue_()))
    page.keyboard.press("Control+k")
    page.keyboard.type("what is due?")
    page.keyboard.press("Control+Enter")
    page.keyboard.type("see")
    assert page.evaluate("() => document.activeElement.closest('#chat') && document.activeElement.value") == "see"
    assert not loaded.done_ids()
