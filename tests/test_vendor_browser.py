"""The vendor page in a real browser: both views, wide and on a phone, and the way there and back with the keyboard."""

from __future__ import annotations

import pytest

from controller_inbox import web
from liveserver import serving
from test_vendor_page import HELD, SUMMIT, usual
from test_vendor_views import _today  # noqa: F401 - the day the tests are on
from test_vendors import mail, ours  # noqa: F401 (a fixture)


@pytest.fixture
def mailbox(store, ours):  # noqa: F811
    usual(store, ours)
    mail(store, ours, "SE-2240", "4,900.00", days=3)
    mail(store, ours, "SE-2241", "780.00", days=2, due="09/18/2026")
    mail(store, ours, "SE-9000", "2,200.00", sender="ar@summitelectrlc.com", days=2)
    mail(store, ours, "SE-2299", subject="New bank details", body=HELD)
    with serving(web.create_app(ours, store)) as base:
        yield base


def fits(page) -> bool:
    return page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")


@pytest.mark.browser
@pytest.mark.parametrize("width", [1366, 400])
@pytest.mark.parametrize("address", [f"/app/vendor/{SUMMIT}", f"/vendor/{SUMMIT}"])
def test_the_page_fits_and_says_what_is_owed(mailbox, page, width, address):
    faults = []
    page.on("pageerror", lambda error: faults.append(str(error)))
    page.set_viewport_size({"width": width, "height": 768})
    page.goto(mailbox + address)
    page.wait_for_selector("text=as Bills to pay has it.")
    words = page.inner_text(".vendor")
    assert "The 8 bills before it were $1,150.00 to $1,290.00." in words and "summitelectrlc.com uses this name too" in words
    assert "Zanzibar" not in words and "New bank details" not in words
    assert fits(page) and faults == []


@pytest.mark.browser
def test_v_opens_it_and_esc_goes_back(mailbox, page):
    page.goto(f"{mailbox}/app/bills")
    page.wait_for_selector(".list-pane [role=option], #list [role=option]")
    page.click("[role=option]:has-text('SE-2241')")
    page.wait_for_url("**/app/mail/**")
    page.wait_for_selector(".rd-subject")
    opened = page.url
    page.keyboard.press("v")
    page.wait_for_url("**/app/vendor/**")
    page.wait_for_selector(".vendor .rd-subject")
    page.wait_for_function("() => document.activeElement.classList.contains('rd-subject')")
    page.keyboard.press("Escape")
    page.wait_for_url(opened)


@pytest.mark.browser
def test_v_on_a_held_email_says_there_is_no_page(mailbox, page):
    page.goto(f"{mailbox}/app/bills")
    page.click("[role=option]:has-text('Do not pay')")
    page.wait_for_selector(".rd-subject")
    page.keyboard.press("v")
    page.wait_for_selector(".toast:has-text('There is no vendor page for this one')")
    assert "/app/mail/" in page.url


@pytest.mark.browser
def test_search_finds_the_vendor_with_where_they_write_from(mailbox, page):
    page.goto(f"{mailbox}/app")
    page.wait_for_selector("#rail a, nav a")
    page.keyboard.press("Control+k")
    page.keyboard.type("summit")
    page.wait_for_selector(".pal-group:has-text('Vendors')")
    assert page.locator(f".pal-item:has-text('{SUMMIT}')").count()
    page.click(f".pal-item:has-text('{SUMMIT}') >> nth=0")
    page.wait_for_url(f"**/app/vendor/{SUMMIT}")
