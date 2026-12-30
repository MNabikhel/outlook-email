"""A busy morning worked with the mouse in a real browser: the list stays with the email being read, a bill that is only
entered stays to pay, and mail with nothing left to do is cleared together."""

from __future__ import annotations

from datetime import timedelta

import pytest

from controller_inbox import fraud, later, services
from helpers import PAGE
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


# ---------- Entered, and still to pay ----------

BILL = "demo-missing-att"  # an invoice, with two tasks


def _to_pay(store, settings, today):
    return services.bills_to_pay(store, settings, BILL, today)


def _as_is(store):
    return store.is_done(BILL), sorted((task.id, task.status.value) for task in store.get_email(BILL).actions), store.later_day(BILL)


@pytest.mark.parametrize("path", ["/app", "/app/folder/important", "/app/tasks"])
@pytest.mark.parametrize("how", ["button", "z"])
def test_a_bill_only_entered_is_kept_to_pay_and_undo_takes_back_the_whole_step(site, page, loaded, settings, as_of_now, path, how):
    today = as_of_now.date()
    before = _as_is(loaded)
    assert _to_pay(loaded, settings, today) == 1 and not before[0]
    _ready(page, f"{site}{path}")
    page.locator(f'#list .item:has(a[href*="/mail/{BILL}"])').first.click()
    page.wait_for_selector(f'.rd[data-email="{BILL}"]')
    page.locator("#reader").get_by_role("button", name="Done", exact=True).click()
    page.locator(".toast", has_text="Its bill is off Bills to pay too.").wait_for()
    assert loaded.is_done(BILL) and not _to_pay(loaded, settings, today)
    page.get_by_role("button", name="Keep it to pay").click()
    page.locator(".toast", has_text="Its bill is on Bills to pay again, and the tasks stay done").wait_for()
    assert not loaded.is_done(BILL) and _to_pay(loaded, settings, today) == 1
    assert {task.status.value for task in loaded.get_email(BILL).actions} == {"done"}
    if how == "z":
        page.keyboard.press("z")
    else:
        page.locator(".toast").get_by_role("button", name="Undo", exact=True).click()
    page.locator(f'#list .item:not(.leaving):has(a[href*="/mail/{BILL}"])').first.wait_for()
    page.wait_for_function("() => !document.querySelector('.toast-action')") if how == "button" else page.locator(".toast", has_text="Undone").wait_for()
    assert _as_is(loaded) == before and _to_pay(loaded, settings, today) == 1
    page.keyboard.press("z")
    page.locator(".toast", has_text="Nothing to undo.").wait_for()


def test_keep_it_to_pay_is_not_offered_where_no_bill_went_or_for_held_mail(client, loaded):
    done = lambda one: client.post(f"/api/mail/{one}/done", json={"done": True}, headers=PAGE).json()  # noqa: E731
    keep = lambda one: client.post(f"/api/mail/{one}/keep-to-pay", headers=PAGE)  # noqa: E731
    assert keep(BILL).status_code == 400  # it isn't done
    assert done(BILL)["keep"] and not done("demo-tax")["keep"] and keep("demo-tax").status_code == 400
    held = next(email.id for email in loaded.list_emails() if fraud.attachments_locked(email))
    assert not done(held)["keep"]
    assert keep(held).status_code == 400 and loaded.is_done(held)
    assert keep("nothing").status_code == 404


def test_an_email_put_away_before_it_was_done_is_put_away_again_when_its_bill_is_kept(client, loaded, as_of_now):
    today = as_of_now.date()
    later.put_away(loaded, BILL, (today + timedelta(days=9)).isoformat(), today)
    before = _as_is(loaded)
    services.mark_done(loaded, BILL, True)
    tasks = client.post(f"/api/mail/{BILL}/keep-to-pay", headers=PAGE).json()["tasks"]
    assert tasks and not loaded.is_done(BILL) and loaded.later_day(BILL) == before[2]
    for task in tasks:
        client.post(f"/api/tasks/{task}", json={"status": "open"}, headers=PAGE)
    assert _as_is(loaded) == before
