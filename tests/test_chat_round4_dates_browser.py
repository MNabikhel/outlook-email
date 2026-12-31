"""Ask CloseDesk says when: past conversations and their messages show today, yesterday or the date."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

pytest.importorskip("playwright")

from controller_inbox import web  # noqa: E402
from liveserver import serving  # noqa: E402

OLD = datetime(2025, 3, 4, 15, 0, tzinfo=timezone.utc)


@pytest.fixture
def base(settings, loaded):
    now = datetime.now(timezone.utc)  # as the test begins: read with the file, it was yesterday's when midnight came in between
    for chat_id, title, at in (("a" * 12, "Old question", OLD), ("b" * 12, "Question of yesterday", now - timedelta(days=1)), ("c" * 12, "Question of now", now)):
        loaded.create_chat(chat_id)
        loaded.touch_chat(chat_id, title=title)
        loaded.add_chat_turn(chat_id, "user", title)
        loaded.add_chat_turn(chat_id, "assistant", "An answer.")
        with loaded.connect() as conn:
            conn.execute("UPDATE chat_turns SET at = ? WHERE chat_id = ?", (at.isoformat(), chat_id))
            conn.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (at.isoformat(), chat_id))
    with serving(web.create_app(settings, loaded)) as url:
        yield url


@pytest.mark.parametrize("where, toggle", [("/app/all", "#chat-btn"), ("/inbox", "#chat-toggle")])
def test_past_conversations_and_messages_say_when(base, page, where, toggle):
    page.goto(base + where)
    if page.locator("#chat").is_hidden():
        page.click(toggle)
    page.click("#chat [aria-label='Past conversations']")
    page.wait_for_selector("#chat .chat-history-open")
    rows = page.locator("#chat .chat-history-open").all_inner_texts()
    assert "Today, " in rows[0] and "Yesterday, " in rows[1] and "Mar 4, 2025" in rows[2], rows
    page.locator("#chat .chat-history-open").nth(2).click()
    page.wait_for_selector("#chat .msg-day")
    assert page.locator("#chat .msg-day").all_inner_texts()[0].startswith("Mar 4, 2025")
    page.fill("#chat textarea", "What needs a reply?")
    page.press("#chat textarea", "Enter")
    page.wait_for_function("() => document.querySelectorAll('#chat .msg-day').length === 2")
    days = page.locator("#chat .msg-day").all_inner_texts()
    assert days[1].startswith("Today, "), days


@pytest.mark.parametrize("where, toggle", [("/app/all", "#chat-btn"), ("/inbox", "#chat-toggle")])
def test_a_page_left_open_over_midnight_does_not_go_on_saying_today(base, page, where, toggle):
    """The amount owed under Monday's question looked like today's until the page was loaded again."""
    page.clock.install()
    page.goto(base + where)
    if page.locator("#chat").is_hidden():
        page.click(toggle)
    page.click("#chat [aria-label='Past conversations']")
    page.locator("#chat .chat-history-open", has_text="Question of now").click()
    page.wait_for_selector("#chat .msg-day:has-text('Today, ')")
    page.clock.fast_forward("24:00:00")
    page.wait_for_selector("#chat .msg-day:has-text('Yesterday, ')", timeout=8000)
