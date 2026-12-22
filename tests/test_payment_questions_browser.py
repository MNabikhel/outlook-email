"""The box "What you know" and the reply that starts from it, in a real browser, in both views and on a phone's width."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright")

from controller_inbox.web import create_app  # noqa: E402
from liveserver import serving  # noqa: E402
from test_payment_questions import chase, drop, harbor  # noqa: E402, F401

pytestmark = pytest.mark.browser


@pytest.mark.parametrize("width", [1366, 390])
@pytest.mark.parametrize(("path", "box"), [("/app/mail/", ".rd-known"), ("/inbox/", ".known")])
def test_what_you_know_and_the_reply_in_the_browser(store, settings, page, drop, harbor, path, box, width):  # noqa: F811
    email = chase(drop)
    page.set_viewport_size({"width": width, "height": 820})
    with serving(create_app(settings, store)) as base:
        page.goto(f"{base}{path}{email.id}")
        page.wait_for_selector(box)
        words = page.locator(box).inner_text()
        assert "came in Nov 6, due Dec 5 (16 days late), on your bills" in words and "not in your mail. They say $1,145.00" in words
        if width == 1366:
            assert page.locator(box).bounding_box()["y"] < 700, "seen without scrolling"
        page.get_by_role("button", name="Draft").first.click()
        page.wait_for_function("() => document.querySelector('.draft-text').value.includes(\"We don't have 55163\")")
        assert "$" not in page.locator(".draft-text").first.input_value()
        assert page.evaluate("document.documentElement.scrollWidth") <= width
