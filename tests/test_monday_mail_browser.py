"""A busy morning worked with the mouse in a real browser: the list stays with the email being read, a bill that is only
entered stays to pay, and mail with nothing left to do is cleared together."""

from __future__ import annotations

from test_workspace_lists_browser import _many, _ready


def _open_email(page):
    return page.locator(".rd[data-email]").get_attribute("data-email")


def _next(page):
    """Next email, and wait until another one is open."""
    before = _open_email(page)
    page.get_by_role("button", name="Next email").click()
    page.wait_for_function("(was) => { const rd = document.querySelector('.rd[data-email]'); return rd && rd.dataset.email !== was; }", arg=before)


IN_SIGHT = """() => {
    const row = document.querySelector('#list .item.is-open:not(.leaving)');
    if (!row || row.dataset.key !== document.querySelector('.rd[data-email]').dataset.email) return false;
    const list = document.querySelector('.list-body').getBoundingClientRect(), at = row.getBoundingClientRect();
    return at.top >= list.top - 1 && at.bottom <= list.bottom + 1;
}"""


def test_the_list_follows_the_open_email_with_the_mouse(site, page, loaded):
    _many(loaded, 30)
    page.set_viewport_size({"width": 1366, "height": 768})
    _ready(page, f"{site}/app/folder/informational")
    page.locator("#list .item").first.click()
    page.locator(".rd[data-email]").wait_for()
    for _ in range(9):
        _next(page)
        page.wait_for_function(IN_SIGHT)
    # Looked further up the list meanwhile: Done brings it back to the email that opens.
    page.evaluate("document.querySelector('.list-body').scrollTop = 0")
    was = _open_email(page)
    page.locator("#reader").get_by_role("button", name="Done", exact=True).click()
    page.wait_for_function("(was) => { const rd = document.querySelector('.rd[data-email]'); return rd && rd.dataset.email !== was; }", arg=was)
    page.wait_for_function(IN_SIGHT)
    assert loaded.is_done(was)
