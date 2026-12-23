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


@pytest.mark.parametrize("width", [1366, 700])
def test_put_back_goes_to_the_row_it_put_back(site, page, width):
    page.set_viewport_size({"width": width, "height": 800})
    bills = page.request.get(f"{site}/api/bills", headers=HEADERS).json()
    bill = next(group["bills"][0] for group in bills["groups"] if group["bills"])
    page.request.post(f"{site}/api/bills/mark", data={"id": bill["id"], "bill": bill["key"], "mark": "not_bill"}, headers=HEADERS)
    _ready(page, f"{site}/app/bills")
    part = page.locator(".taken-off:visible")
    part.locator("summary").click()
    _enter(page, part.get_by_role("button", name="Put back"))
    assert page.evaluate(FOCUSED)[0] == "UL"
    assert page.locator("#list .item.is-sel").get_attribute("data-key") == f"{bill['id']}#{bill['key']}"


@pytest.mark.parametrize("path, box", [("/app/mail/demo-inv-10482", ".draft"), ("/inbox/demo-inv-10482", ".detail .draft-box")])
def test_write_it_again_keeps_the_keys_in_the_reply(site, page, path, box):
    page.goto(site + path)
    page.wait_for_load_state("networkidle")
    page.get_by_role("button", name=re.compile("^Draft (a )?reply$")).first.click()
    page.wait_for_function("s => document.querySelector(s + ' textarea')?.value", arg=box)
    _enter(page, page.locator(box).get_by_role("button", name="Write it again"))
    assert page.evaluate(FOCUSED) == ["TEXTAREA", "draft-text"]
