"""The keyboard in the forms and lists of the bills, in a real browser: Esc closes a form and not the email, Enter opens
the row j chose, and the keys stay in the card once a hold, an OK or "We have it" is saved."""

from __future__ import annotations

import pytest

from controller_inbox import web
from liveserver import serving
from test_statements import _today, fill  # noqa: F401 - the day the tests are on

pytestmark = pytest.mark.browser
AT = "() => document.activeElement.textContent.trim()"


@pytest.fixture
def mailbox(store, settings):
    fill(store, settings)
    with serving(web.create_app(settings, store)) as base:
        yield base


def _keys_on(page, words):
    page.wait_for_function("(words) => document.activeElement.textContent.trim() === words", arg=words)


@pytest.fixture
def bill(mailbox, page):
    """The page of an email with one bill to pay."""
    page.goto(f"{mailbox}/app/bills")
    page.locator("#list .item a.item-main", has_text="RC-2207").first.click()
    page.wait_for_selector("#rd-paying")
    return page


def test_esc_closes_the_form_and_then_the_email(bill):
    where = bill.url
    for words in ("Put on hold", "Note an OK"):
        opener = bill.locator("#rd-paying .row-actions").first.get_by_role("button", name=words)
        opener.focus()
        bill.keyboard.press("Enter")
        form = bill.locator("#rd-paying form:visible")
        assert form.count() == 1
        bill.keyboard.press("Escape")
        assert form.count() == 0 and bill.evaluate(AT) == words and bill.url == where
    bill.keyboard.press("Escape")
    bill.wait_for_url("**/app/bills")


def test_the_keys_stay_in_the_card_when_a_hold_or_an_ok_is_saved(bill):
    bill.locator("#rd-paying .row-actions").first.get_by_role("button", name="Put on hold").focus()
    bill.keyboard.press("Enter")
    bill.keyboard.type("short shipped")
    bill.keyboard.press("Enter")
    bill.wait_for_selector("#rd-paying .bill-said:has-text('short shipped')")
    _keys_on(bill, "Lift the hold")
    bill.locator(".toast button:has-text('Undo')").focus()
    bill.keyboard.press("Enter")
    _keys_on(bill, "Put on hold")
    bill.locator("#rd-paying .row-actions").first.get_by_role("button", name="Note an OK").focus()
    bill.keyboard.press("Enter")
    bill.keyboard.type("Theo")
    bill.keyboard.press("Enter")
    bill.wait_for_selector("#rd-paying .bill-said:has-text('Theo')")
    _keys_on(bill, "Note an OK")


def test_the_keys_stay_on_the_invoice_you_have(mailbox, page):
    page.goto(f"{mailbox}/app/mail/stmt")
    page.locator("button[aria-label='We have it: RC-2219']").focus()
    page.keyboard.press("Enter")
    page.wait_for_function("() => document.activeElement.getAttribute('aria-label') === 'Undo: we have RC-2219'")
    page.locator(".toast button:has-text('Undo')").focus()
    page.keyboard.press("Enter")
    page.wait_for_function("() => document.activeElement.getAttribute('aria-label') === 'We have it: RC-2219'")


def test_enter_opens_the_row_chosen_after_a_filter(mailbox, page):
    page.goto(f"{mailbox}/app/all")
    page.locator("#list button.fchip[data-filter='files']").click()
    page.keyboard.press("j")
    chosen = page.locator("#list .item.is-sel").get_attribute("data-key")
    page.keyboard.press("Enter")
    page.wait_for_url(f"**/app/mail/{chosen}*")


def test_the_classic_forms_do_the_same(mailbox, page):
    page.goto(f"{mailbox}/inbox/stmt")
    page.locator("button[aria-label='We have it: RC-2219']").focus()
    page.keyboard.press("Enter")
    page.wait_for_function("() => document.activeElement.getAttribute('aria-label') === 'Undo: we have RC-2219'")
    page.goto(f"{mailbox}/inbox/second")
    page.locator("#paying summary", has_text="Put on hold").focus()
    page.keyboard.press("Enter")
    page.keyboard.press("Tab")
    page.keyboard.press("Escape")
    assert page.locator("#paying details[open]").count() == 0 and page.evaluate(AT) == "Put on hold"
    page.keyboard.press("Enter")
    page.keyboard.press("Tab")
    page.keyboard.type("short shipped")
    page.keyboard.press("Enter")
    page.wait_for_selector("#paying .bill-said:has-text('short shipped')")
    _keys_on(page, "Lift the hold")
