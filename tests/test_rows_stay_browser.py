"""The mail list in a real browser: opening an email, moving on, and a list asked for again with nothing changed leave
the rows as they are (drawing hundreds again was most of the wait), and whatever does change is drawn. Skipped without
Playwright's Chromium."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright")

# Each row now on the screen gets a mark of its own, which only a row drawn anew is without.
MARK = "() => { for (const row of document.querySelectorAll('#list .item')) row.wasHere = true; return document.querySelectorAll('#list .item').length; }"
KEPT = "() => [...document.querySelectorAll('#list .item')].filter((row) => row.wasHere).length"


def _all_mail(site, page) -> int:
    page.set_viewport_size({"width": 1366, "height": 850})
    page.goto(f"{site}/app/all")
    page.wait_for_selector("#list .item")
    page.wait_for_selector("body.ready")
    return page.evaluate(MARK)


def test_opening_emails_and_moving_on_leave_the_rows_alone(site, page):
    rows = _all_mail(site, page)
    page.click("#list .item:nth-child(3) .item-main")
    page.wait_for_selector("#reader .rd[data-email]")
    opened = page.evaluate("() => document.querySelector('#reader .rd').dataset.email")
    assert page.evaluate("() => document.querySelector('#list .item.is-open').dataset.key") == opened
    # The keys are on the list, as they were when it was drawn again, and its j opens the next one.
    assert page.evaluate("() => document.activeElement.matches('#list .items')")
    page.keyboard.press("j")
    page.wait_for_function("was => document.querySelector('#reader .rd[data-email]')?.dataset.email !== was && document.querySelector('#reader .rd[data-email]')", arg=opened)
    row = page.evaluate("() => [...document.querySelectorAll('#list .item.is-open.is-sel')].map((one) => one.dataset.key)")
    assert row == [page.evaluate("() => document.querySelector('#reader .rd').dataset.email")]
    assert page.locator("#list .item").nth(3).get_attribute("data-key") == row[0]
    page.keyboard.press("Escape")
    page.wait_for_function("() => location.pathname === '/app/all'")
    assert page.query_selector("#list .item.is-open") is None
    assert page.evaluate(KEPT) == rows


def test_a_list_left_and_come_back_to_shows_what_changed(site, page):
    rows = _all_mail(site, page)
    first = page.locator("#list .item").first.get_attribute("data-key")
    # Asked for again, and nothing is different: the rows stay.
    page.click("#rail .rail-item[data-id='all']")
    page.wait_for_timeout(600)
    assert page.evaluate(KEPT) == rows
    # Marked done meanwhile, by another window: its row says so, and every filter still counts.
    page.evaluate("id => fetch(`/api/mail/${id}/done`, { method: 'POST', headers: { 'X-CloseDesk': '1', 'Content-Type': 'application/json' }, body: '{\"done\": true}' })", first)
    page.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_selector(f"#list .item.is-done[data-key='{first}']")
    page.click("#list .fchip[data-filter='files']")
    page.wait_for_function("rows => document.querySelectorAll('#list .item').length < rows", arg=rows)
    page.click("#list .fchip[data-filter='all']")
    page.wait_for_function("rows => document.querySelectorAll('#list .item').length === rows", arg=rows)
