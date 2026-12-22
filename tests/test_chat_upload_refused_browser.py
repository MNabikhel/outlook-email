"""A file the chat couldn't take says why, in the chat on a page and in the chat's own window (the two that take
files), and what was typed stays in the box. It said "CloseDesk had error 503". Skipped without Playwright's Chromium."""

from __future__ import annotations

import errno
import sqlite3

import pytest

pytest.importorskip("playwright")

from controller_inbox import chats, trouble, web  # noqa: E402
from controller_inbox.store import Store  # noqa: E402
from liveserver import serving  # noqa: E402

pytestmark = pytest.mark.browser


def _add(page):
    page.locator("#chat input[type=file]").set_input_files(
        {"name": "memo.txt", "mimeType": "text/plain", "buffer": b"Made-up memo."}
    )


@pytest.mark.parametrize("path, opener", [("/", "#chat-toggle"), ("/chat/window", "")])
@pytest.mark.parametrize("fails", ["making the conversation", "after the files"])
def test_a_refused_upload_says_why_and_keeps_the_box(loaded, settings, monkeypatch, page, path, opener, fails):
    if fails == "making the conversation":
        def locked(*_a, **_k):
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(Store, "create_chat", locked)
        why = trouble.BUSY
    else:
        def full(*_a, **_k):
            raise OSError(errno.ENOSPC, "No space left on device")

        monkeypatch.setattr(chats, "file_cards", full)
        why = trouble.FULL
    with serving(web.create_app(settings, loaded)) as base:
        page.goto(base + path)
        if opener:
            page.click(opener)
        page.fill("#chat textarea", "What does the memo say?")
        _add(page)
        page.wait_for_selector("#chat :text(\"weren't added\")")
        said = page.locator("#chat :text(\"weren't added\")").last.inner_text()
        assert why in said and "error 503" not in said, said
        assert page.input_value("#chat textarea") == "What does the memo say?"
