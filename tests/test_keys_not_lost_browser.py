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


@pytest.mark.parametrize("put_away", [1, 2])
def test_bring_back_now_stays_in_the_list(site, page, put_away):
    ids = [row["id"] for row in page.request.get(f"{site}/api/mail?folder=important", headers=HEADERS).json()["items"] if not row.get("locked")][:put_away]
    assert len(ids) == put_away
    for id in ids:
        until = page.request.get(f"{site}/api/mail/{id}/later", headers=HEADERS).json()["choices"][0]["until"]
        assert page.request.post(f"{site}/api/mail/{id}/later", data={"until": until}, headers=HEADERS).ok
    _ready(page, f"{site}/app/later")
    _enter(page, page.locator("#list .item .item-done").first)
    assert page.locator("#list .item").count() == put_away - 1
    tag, _ = page.evaluate(FOCUSED)
    assert tag == ("UL" if put_away > 1 else "H1")
    # Pressed again, it brings nothing else back.
    page.keyboard.press("Enter")
    page.wait_for_timeout(800)
    assert page.locator("#list .item").count() == put_away - 1


@pytest.mark.parametrize("path, box", [("/app/mail/demo-inv-10482", ".draft"), ("/inbox/demo-inv-10482", ".detail .draft-box")])
def test_write_it_again_keeps_the_keys_in_the_reply(site, page, path, box):
    page.goto(site + path)
    page.wait_for_load_state("networkidle")
    page.get_by_role("button", name=re.compile("^Draft (a )?reply$")).first.click()
    page.wait_for_function("s => document.querySelector(s + ' textarea')?.value", arg=box)
    _enter(page, page.locator(box).get_by_role("button", name="Write it again"))
    assert page.evaluate(FOCUSED) == ["TEXTAREA", "draft-text"]


AT = "() => { const el = document.activeElement; return [el.tagName, el.closest('tr')?.dataset.email || '']; }"


def test_classic_put_back_goes_to_the_restored_row(site, page):
    bills = page.request.get(f"{site}/api/bills", headers=HEADERS).json()
    listed = [bill for group in bills["groups"] for bill in group["bills"]]
    bill = listed[-1]
    page.request.post(f"{site}/api/bills/mark", data={"id": bill["id"], "bill": bill["key"], "mark": "not_bill"}, headers=HEADERS)
    page.goto(f"{site}/bills")
    page.locator("#bills-off-list summary").click()
    button = page.locator("#bills-off-list").get_by_role("button", name="Put back")
    button.focus()
    with page.expect_navigation():
        page.keyboard.press("Enter")
    page.wait_for_load_state()
    page.wait_for_timeout(300)
    assert page.evaluate(AT) == ["A", bill["id"]]


@pytest.mark.parametrize("put_away", [1, 3])
def test_classic_bring_back_now_stays_in_the_list(site, page, put_away):
    rows = page.request.get(f"{site}/api/mail?folder=important", headers=HEADERS).json()["items"]
    ids = [row["id"] for row in rows if not row.get("locked")][:put_away]
    for id in ids:
        until = page.request.get(f"{site}/api/mail/{id}/later", headers=HEADERS).json()["choices"][0]["until"]
        assert page.request.post(f"{site}/api/mail/{id}/later", data={"until": until}, headers=HEADERS).ok
    page.goto(f"{site}/later")
    listed = page.locator(".later-list tbody tr[data-email]")
    first = listed.first.get_attribute("data-email")
    after = listed.nth(1).get_attribute("data-email") if put_away > 1 else ""
    listed.first.get_by_role("button", name="Bring back now").focus()
    with page.expect_navigation():
        page.keyboard.press("Enter")
    page.wait_for_load_state()
    page.wait_for_timeout(300)
    assert listed.count() == put_away - 1 and first not in [listed.nth(n).get_attribute("data-email") for n in range(listed.count())]
    # On the next email's subject, where a second Enter only opens it; with none left, on the heading.
    assert page.evaluate(AT) == (["A", after] if after else ["H1", ""])


def test_enter_on_the_inbox_kind_keeps_the_keys_on_it(site, page):
    _ready(page, f"{site}/app/settings")
    page.locator("input[name=profile]:checked").focus()
    _enter(page, page.locator("input[name=profile]:checked"))
    assert page.evaluate("() => [document.activeElement.name, document.activeElement.checked]") == ["profile", True]


@pytest.mark.parametrize("start", ["/app", "/app/settings", "/app/month-end"])
def test_going_to_bills_with_the_keys_nowhere_puts_them_on_the_list(site, page, start):
    _ready(page, site + start)
    page.keyboard.press("g")
    page.keyboard.press("b")
    page.wait_for_url("**/app/bills")
    page.wait_for_function("() => document.activeElement.matches('#list .items')")
