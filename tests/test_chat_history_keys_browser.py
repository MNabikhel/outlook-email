"""Past conversations by keyboard and screen reader, in both views."""

from __future__ import annotations

import re

import pytest

pytest.importorskip("playwright")

from controller_inbox import chats  # noqa: E402

pytestmark = pytest.mark.browser

TITLES = ["Who do we owe?", "What is due this week?", "Anything from Acme?"]


@pytest.fixture(params=["/", "/app"])
def history(request, loaded, site, page):
    """The chat panel open on Past conversations, opened with the keyboard."""
    for title in TITLES:
        chat_id = chats.new_id()
        loaded.create_chat(chat_id, title)
        loaded.add_chat_turn(chat_id, "user", title)
        loaded.add_chat_turn(chat_id, "assistant", "Nothing.", {"sources": [], "mode": "model"})
    page.goto(site + request.param)
    page.wait_for_load_state("networkidle")
    toggle = page.locator("#chat-toggle") if request.param == "/" else page.get_by_role("button", name="Ask CloseDesk").first
    toggle.focus()
    page.keyboard.press("Enter")
    button = page.get_by_role("button", name="Past conversations", exact=True)
    assert button.get_attribute("aria-expanded") == "false"
    button.focus()
    page.keyboard.press("Enter")
    page.wait_for_selector(".chat-history-item")
    assert button.get_attribute("aria-expanded") == "true"
    return page


def _has(page, selector):
    page.wait_for_function("s => document.activeElement.matches(s)", arg=selector, timeout=3000)


def test_each_delete_button_says_which_conversation(history):
    for title in TITLES:
        assert history.get_by_role("button", name=f"Delete conversation: {title}", exact=True).count() == 1


def test_deleting_one_leaves_the_keys_in_the_list(history):
    history.on("dialog", lambda dialog: dialog.accept())
    history.get_by_role("button", name=f"Delete conversation: {TITLES[1]}").focus()
    history.keyboard.press("Enter")
    history.wait_for_function("() => document.querySelectorAll('.chat-history-item').length === 2")
    _has(history, ".chat-history-item button")


def test_esc_and_opening_one_keep_the_keys_in_the_chat(history):
    history.locator(".chat-history-item button").first.focus()
    history.keyboard.press("Escape")
    _has(history, "[aria-label='Past conversations'][aria-expanded='false']")
    # The list from before shows until the one asked for now takes its place: that one is what is waited for.
    history.locator(".chat-history-item").first.evaluate("row => row.dataset.before = '1'")
    history.keyboard.press("Enter")
    history.wait_for_selector(".chat-history-item:not([data-before])")
    history.locator(".chat-history-item button").first.focus()
    history.keyboard.press("Enter")
    history.wait_for_timeout(600)
    _has(history, "textarea")


def test_deleting_one_already_deleted_elsewhere_takes_it_off_the_list(history, loaded):
    gone = next(chat for chat in loaded.list_chats() if chat["title"] == TITLES[1])
    loaded.delete_chat(gone["id"])  # in another window
    history.on("dialog", lambda dialog: dialog.accept())
    history.get_by_role("button", name=f"Delete conversation: {TITLES[1]}").click()
    history.wait_for_function("() => document.querySelectorAll('.chat-history-item').length === 2")
    assert "couldn't be deleted" not in history.inner_text("body")


@pytest.mark.parametrize("button", ["first", "last"])
def test_the_list_loading_again_keeps_the_keys_on_the_same_button(history, button):
    """Opened again, the list from before shows while the new one is on its way, and can be tabbed into."""
    history.keyboard.press("Escape")
    held = []
    history.route(re.compile(r"/chats\?q="), held.append)
    with history.expect_request(re.compile(r"/chats\?q=")):
        history.keyboard.press("Enter")
    on = getattr(history.locator(".chat-history-item button"), button)  # a conversation, and a delete button
    name = on.evaluate("el => el.getAttribute('aria-label') || el.querySelector('b').textContent")
    on.focus()
    history.locator(".chat-history-item").first.evaluate("row => row.dataset.before = '1'")
    held[0].continue_()
    history.wait_for_selector(".chat-history-item:not([data-before])")
    assert history.evaluate("() => { const el = document.activeElement; return el.getAttribute('aria-label') || el.querySelector('b')?.textContent; }") == name
