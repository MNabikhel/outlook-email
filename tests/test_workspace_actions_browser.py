"""Mail actions from the keyboard, a screen reader or a touch screen."""

import sqlite3

import pytest

PHONE = {"width": 390, "height": 844}


@pytest.mark.parametrize("width", [390, 1280])
def test_chat_buttons_do_not_pass_shortcuts_to_the_mail_list(site, page, width):
    page.set_viewport_size({"width": width, "height": 844})
    page.goto(f"{site}/app/all")
    page.locator("#list .items").focus()
    page.keyboard.press("j")  # Skip the held payment warning.
    selected = page.locator("#list .item.is-sel:not(.is-locked)")
    key = selected.get_attribute("data-key")
    page.click("#chat-btn")
    page.get_by_role("button", name="Close Ask CloseDesk").focus()
    page.keyboard.press("e")
    assert selected.locator(".item-done.undo").count() == 0
    page.keyboard.press("j")
    assert selected.get_attribute("data-key") == key
    page.keyboard.press("Escape")
    page.wait_for_selector("#chat", state="hidden")
    page.locator("#list .items").focus()
    with page.expect_response(f"{site}/api/mail/{key}/done") as response:
        page.keyboard.press("e")
    assert response.value.ok
    selected.locator(".item-done.undo").wait_for()


@pytest.mark.parametrize("path", ["/app/all", "/app/tasks", "/app"])
def test_done_buttons_name_their_mail_or_task(site, page, path):
    page.goto(f"{site}{path}")
    row = page.locator("#list .item").first
    title = row.locator(".item-subj").inner_text()
    assert title and row.get_by_role("button", name=title).count() == 1


def test_touch_screen_shows_done_before_selecting_mail(site, browser):
    with browser.new_context(viewport=PHONE, has_touch=True) as context:
        page = context.new_page()
        page.goto(f"{site}/app/all")
        row = page.locator("#list .item:not(.is-sel):not(.is-locked)").first
        button = row.locator(".item-done")
        assert button.evaluate("el => getComputedStyle(el).opacity") == "1"
        box = button.bounding_box()
        assert min(box["width"], box["height"]) >= 40
        key = row.get_attribute("data-key")
        with page.expect_response(f"{site}/api/mail/{key}/done") as response:
            button.tap()
        assert response.value.ok
        page.locator(f'#list .item[data-key="{key}"] .item-done.undo').wait_for()


def test_touching_held_mail_opens_it_for_review(site, browser):
    with browser.new_context(viewport=PHONE, has_touch=True) as context:
        page = context.new_page()
        page.goto(f"{site}/app/all")
        row = page.locator(".kind-mail.is-locked").first
        assert "Review warning" in row.get_by_role("button").get_attribute("aria-label")
        row.get_by_role("button").tap()
        page.wait_for_url("**/app/mail/demo-bec-wire**")


def test_a_change_that_has_to_wait_for_the_database_says_it_is_still_at_it(site, page, store):
    page.goto(f"{site}/app/tasks")
    row = page.locator("#list .item").first
    row.hover()
    holding = sqlite3.connect(store.path, isolation_level=None)
    try:
        holding.execute("BEGIN IMMEDIATE")
        row.locator(".item-done").click()
        waiting = page.locator("#toasts .toast", has_text="still working on that")
        waiting.wait_for()
    finally:
        holding.execute("ROLLBACK")
        holding.close()
    page.locator("#toasts .toast", has_text="Task done").wait_for()
    waiting.wait_for(state="detached")


@pytest.mark.parametrize("button, said", [("Mark done", "The bill from Harbor Packaging."), ("Not a bill", "The bill from Harbor Packaging is taken off: not a bill.")])
def test_a_bill_with_no_number_is_said_by_its_vendor(site, page, button, said):
    page.goto(f"{site}/app/bills")
    page.get_by_role("button", name=f"{button}, Invoice attached — Harbor Packaging").click()
    page.locator("#toasts .toast", has_text=said).wait_for()
