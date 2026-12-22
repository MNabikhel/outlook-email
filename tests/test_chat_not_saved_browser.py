"""A question the database couldn't take, in a real browser: it goes back into the box with why, so it isn't lost.
Skipped without Playwright's Chromium."""

from __future__ import annotations

import sqlite3

import pytest

pytest.importorskip("playwright")

from controller_inbox import trouble, web  # noqa: E402
from controller_inbox.store import Store  # noqa: E402
from liveserver import serving  # noqa: E402


@pytest.mark.parametrize("path, opener", [("/app/all", "#chat-btn"), ("/chat/window", "")])
def test_a_question_that_could_not_be_saved_stays_in_the_box(settings, store, page, monkeypatch, path, opener):
    def busy(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    with serving(web.create_app(settings, store)) as base:
        page.goto(base + path)
        if opener:
            page.click(opener)
        box = page.locator("#chat textarea")
        monkeypatch.setattr(Store, "add_chat_turn", busy)
        box.fill("Which invoices are due this week?")
        box.press("Enter")
        page.wait_for_function("document.querySelector('#chat .chat-hint').textContent.includes('Not sent yet')")
        assert box.input_value() == "Which invoices are due this week?"
        assert trouble.BUSY in page.locator("#chat .chat-hint").inner_text()
        assert "Which invoices" not in " ".join(page.locator("#chat .msg-text").all_inner_texts()), "not shown as asked"
