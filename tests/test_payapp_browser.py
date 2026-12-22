"""A pay application in a real browser: the email's card and Bills to pay, in both views, wide and on a phone."""

from __future__ import annotations

import pytest

from controller_inbox import web
from liveserver import serving
from test_payapp import THREE, drop, form


@pytest.fixture
def mailbox(store, settings):
    drop(store, settings, 3, form(3, **THREE), days=30)
    email = drop(store, settings, 4, form(previous=198300, due=42900))
    with serving(web.create_app(settings, store)) as base:
        yield base, email.id


def _fits(page) -> bool:
    return page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")


@pytest.mark.browser
@pytest.mark.parametrize("width", [1366, 390])
def test_the_workspace(mailbox, page, width):
    base, id = mailbox
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(f"{base}/app/bills")
    page.wait_for_selector(".item-snip:has-text('Pay app 4')")
    page.wait_for_selector(".chip:has-text(\"Line 7 doesn't match pay app 3\")")
    page.locator(".retainage summary:visible").click()
    assert page.locator(".retainage li:visible:has-text('$26,800.00')").count() == 1 and _fits(page)

    page.goto(f"{base}/app/mail/{id}")
    card = page.locator(".pay-app")
    card.wait_for()
    assert "too high" in card.inner_text() and _fits(page)
    assert page.evaluate("() => { const c = document.querySelector('.pay-app'); return c.scrollWidth <= c.clientWidth; }")
    card.locator("tr:has-text('Previous certificates') a").click()
    page.wait_for_url("**/file/1?tab=page")
    page.wait_for_selector(".pv-flash", state="attached")


@pytest.mark.browser
@pytest.mark.parametrize("width", [1366, 390])
def test_the_classic_pages(mailbox, page, width):
    base, id = mailbox
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(f"{base}/bills")
    page.wait_for_selector("a.subj:has-text('Pay app 4')")
    page.click("#bills-retainage summary")
    assert page.locator("#bills-retainage td:has-text('$26,800.00')").is_visible() and _fits(page)
    page.goto(f"{base}/inbox/{id}")
    assert "too high" in page.locator(".pay-app").inner_text() and _fits(page)
