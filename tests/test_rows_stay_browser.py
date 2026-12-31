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


ROWS = "() => [...document.querySelectorAll('#list .item')].map((row) => row.dataset.key)"


def test_typing_in_the_filter_box_only_takes_rows_away_and_puts_them_back(site, page):
    _all_mail(site, page)
    before = page.evaluate(ROWS)
    page.evaluate(
        "() => { window.came = []; new MutationObserver((all) => all.forEach((one) => one.addedNodes.forEach((row) => row.matches?.('.item, .items') && window.came.push(row.dataset.key || 'the list')))).observe(document.querySelector('#list'), { childList: true, subtree: true }); }"
    )
    page.click("#list .list-search")
    for so_far in ("i", "in", "inv"):
        page.keyboard.type(so_far[-1])
        assert page.evaluate("() => window.came") == [], f"no row is drawn again at “{so_far}”"
    few = page.evaluate(ROWS)
    assert 0 < len(few) < len(before) and few == [key for key in before if key in few]
    assert page.inner_text("#list .list-count") == f"{len(few)} of {len(before)}"
    page.fill("#list .list-search", "")
    assert page.evaluate(ROWS) == before, "all of them, in their order"
    assert page.evaluate(KEPT) == len(before)
    assert sorted(page.evaluate("() => window.came")) == sorted(set(before) - set(few)), "only those that had gone came back"


def test_a_quick_filter_and_back_leaves_the_rows_it_keeps(site, page):
    page.goto(f"{site}/app/tasks")
    page.wait_for_selector("#list .item")
    page.wait_for_selector("body.ready")
    rows = page.evaluate(MARK)
    page.click("#list .fchip[data-filter='high']")
    few = page.locator("#list .item").count()
    assert 0 < few < rows and page.evaluate(KEPT) == few
    page.click("#list .fchip[data-filter='all']")
    assert page.locator("#list .item").count() == rows == page.evaluate(KEPT)


def test_a_row_kept_while_another_changed_still_does_what_its_buttons_say(site, page):
    rows = _all_mail(site, page)
    keys = page.evaluate(ROWS)
    # The first is marked done in another window: the list is read again, and that row alone is a new one.
    page.evaluate("id => fetch(`/api/mail/${id}/done`, { method: 'POST', headers: { 'X-CloseDesk': '1', 'Content-Type': 'application/json' }, body: '{\"done\": true}' })", keys[0])
    page.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_selector(f"#list .item.is-done[data-key='{keys[0]}']")
    assert page.evaluate(KEPT) == rows - 1
    one = page.locator("#list .item:not(.is-done):not(.is-locked):has(.item-done:not(.review))").nth(1)
    key = one.get_attribute("data-key")
    one.hover()
    one.locator(".item-done").click()
    page.wait_for_selector(f"#list .item.is-done[data-key='{key}']")
    page.locator(".toast .toast-action", has_text="Undo").click()
    page.wait_for_selector(f"#list .item:not(.is-done)[data-key='{key}']")


def test_a_row_filtered_out_while_it_was_chosen_comes_back_as_it_was(site, page):
    _all_mail(site, page)
    page.focus("#list .items")
    page.keyboard.press("ArrowDown")
    chosen = page.locator("#list .item.is-sel").get_attribute("data-key")
    # Nothing matches, and then everything again: one row is chosen, the same one, and the keys go on from it.
    page.fill("#list .list-search", "zzzz")
    assert page.locator("#list .item").count() == 0
    page.fill("#list .list-search", "")
    assert page.evaluate("() => [...document.querySelectorAll('#list .item.is-sel, #list .item[aria-selected=true]')].map((row) => row.dataset.key)") == [chosen]
    assert page.get_attribute("#list .items", "aria-activedescendant") == page.locator("#list .item.is-sel").get_attribute("id")
    page.click("#list .list-search")
    page.keyboard.press("ArrowDown")
    assert page.locator("#list .item.is-sel").get_attribute("data-key") == page.evaluate(ROWS)[page.evaluate(ROWS).index(chosen) + 1]


def test_a_tick_that_could_not_be_kept_is_empty_when_its_row_is_filtered_back(site, page):
    page.goto(f"{site}/app")
    page.wait_for_selector("#list .item")
    page.wait_for_selector("body.ready")
    waiting = []
    page.route("**/api/tasks/**", waiting.append)
    row = page.locator("#list .item", has_text="Task 1 of 2").first
    key = row.get_attribute("data-key")
    row.locator(".item-done").click()
    assert "ticked" in page.get_attribute(f"#list .item[data-key='{key}'] .item-done", "class")
    # The row is filtered out by the time CloseDesk says no, so its tick isn't there to be emptied.
    page.fill("#list .list-search", "zzzz")
    waiting.pop().abort()
    page.wait_for_selector(".toast")
    page.wait_for_timeout(300)
    page.fill("#list .list-search", "")
    page.wait_for_selector(f"#list .item[data-key='{key}']")
    assert not page.locator("#list .item-done.ticked").count()
