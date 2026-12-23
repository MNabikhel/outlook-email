"""A press that takes its own button away leaves the keys somewhere: not off the page, and not on another row's button."""

from __future__ import annotations

import re

import pytest

pytest.importorskip("playwright")

pytestmark = pytest.mark.browser

HEADERS = {"X-CloseDesk": "1"}
FOCUSED = "() => { const el = document.activeElement; return [el.tagName, el.className]; }"


def _ready(page, url):
    page.goto(url)
    page.wait_for_selector("body.ready")
    page.wait_for_load_state("networkidle")


def _enter(page, button):
    button.focus()
    with page.expect_response(lambda r: r.request.method == "POST"):
        page.keyboard.press("Enter")
    page.wait_for_timeout(1200)


@pytest.mark.parametrize("path, box", [("/app/mail/demo-inv-10482", ".draft"), ("/inbox/demo-inv-10482", ".detail .draft-box")])
def test_write_it_again_keeps_the_keys_in_the_reply(site, page, path, box):
    page.goto(site + path)
    page.wait_for_load_state("networkidle")
    page.get_by_role("button", name=re.compile("^Draft (a )?reply$")).first.click()
    page.wait_for_function("s => document.querySelector(s + ' textarea')?.value", arg=box)
    _enter(page, page.locator(box).get_by_role("button", name="Write it again"))
    assert page.evaluate(FOCUSED) == ["TEXTAREA", "draft-text"]
