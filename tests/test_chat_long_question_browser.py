"""A long email pasted into Ask CloseDesk, in a real browser: it is never cut without a word, in the workspace's chat or
the classic one. Skipped without Playwright's Chromium."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright")

from controller_inbox import assistant, web  # noqa: E402
from liveserver import serving  # noqa: E402

ASKED = "QUESTION: does INV-10482 match our books?"
PASTED = "Hello, here is our statement of account. " * 30 + ASKED


@pytest.mark.parametrize("path, opener", [("/app/all", "#chat-btn"), ("/chat/window", "")])
def test_pasted_text_is_kept_whole_and_one_too_long_is_not_sent(settings, store, page, monkeypatch, path, opener):
    asked = []

    def answer(_store, _settings, question, **_kwargs):
        asked.append(question)
        yield {"type": "delta", "text": "It does."}
        yield {"type": "done"}

    monkeypatch.setattr(web, "answer_stream", answer)
    with serving(web.create_app(settings, store)) as base:
        page.goto(base + path)
        if opener:
            page.click(opener)
        box, hint = page.locator("#chat textarea"), page.locator("#chat .chat-hint")
        box.focus()
        page.evaluate("text => document.execCommand('insertText', false, text)", PASTED)
        assert box.input_value() == PASTED, "over 1,000 characters"
        box.press("Enter")
        page.wait_for_selector("#chat .msg-text:has-text('It does.')")
        assert asked == [PASTED]

        long = "x" * assistant.MAX_QUESTION + " " + ASKED
        box.focus()
        page.evaluate("text => document.execCommand('insertText', false, text)", long)
        over = len(long) - assistant.MAX_QUESTION
        said = f"Too long to send: this is {len(long):,} characters, and a question can have {assistant.MAX_QUESTION:,}. Take out {over}."
        assert hint.inner_text() == said
        box.press("Enter")
        assert box.input_value() == long and hint.inner_text() == said and len(asked) == 1, "it stays in the box, whole"
        box.fill("Short again?")
        assert "Too long" not in hint.inner_text()
        box.press("Enter")
        page.wait_for_function("[...document.querySelectorAll('#chat .msg-text')].filter((el) => el.textContent.includes('It does.')).length === 2")
        assert asked[1:] == ["Short again?"]
