"""Setup's "Index all mail now", in a real browser: when it ends, the page is at its section again and says why it
stopped, if it did. Skipped without Playwright's Chromium."""

from __future__ import annotations

import threading

import pytest

pytest.importorskip("playwright")

from controller_inbox import semantic, web  # noqa: E402
from liveserver import serving  # noqa: E402


@pytest.mark.parametrize(("indexed", "said"), [
    (-1, "Indexing stopped: the search model stopped answering. Check the model in Settings → Local model, then index again."),
    (3, ""),
])
def test_setup_stays_at_the_search_and_says_why_indexing_stopped(settings, store, page, monkeypatch, indexed, said):
    go = threading.Event()

    def index(*_args, **_kw):
        go.wait(20)
        return indexed

    monkeypatch.setattr(semantic, "embedding_model", lambda _settings: "nomic-embed-text")
    monkeypatch.setattr(semantic, "index_mail", index)
    monkeypatch.setattr(semantic, "coverage", lambda *_a: {
        "model": "nomic-embed-text", "emails": 19, "emails_done": 0, "sections": 13, "sections_done": 0, "indexed_at": "", "waiting": 19})
    page.set_viewport_size({"width": 1280, "height": 700})
    with serving(web.create_app(settings, store)) as base:
        page.goto(f"{base}/settings")
        page.click("button:has-text('Index all mail now')")
        page.wait_for_selector(".search-job")
        with page.expect_navigation():
            go.set()
        page.wait_for_selector("button:has-text('Index all mail now')")
        page.wait_for_function("() => { const at = document.querySelector('#search').getBoundingClientRect(); return at.top >= 0 && at.top < innerHeight / 2; }", timeout=5000)
        shown = page.locator("#search [role=alert]")
        assert (shown.inner_text() if shown.count() else "") == said
