"""Today should give the user room to work even on a phone."""


def test_today_phone_menu_and_payment_warning(site, page):
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(site)
    nav = page.locator(".rail nav")
    assert not nav.is_visible()
    menu = page.get_by_role("button", name="Menu", exact=True)
    menu.click()
    assert nav.is_visible()
    nav.get_by_role("link", name="Today").focus()
    page.keyboard.press("Escape")
    assert not nav.is_visible()
    assert menu.evaluate("el => el === document.activeElement")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    alert = page.locator(".panel.alert")
    box = alert.bounding_box()
    assert box["y"] + box["height"] < 844
    warning = page.locator(".focus-item.fraud").first
    assert not warning.locator("form").count()
    assert page.locator(".focus-item.due_today button").count()
    warning.get_by_role("link", name="Review warning").click()
    page.wait_for_url("**/inbox/demo-bec-wire#fraud")
    assert page.locator("#fraud").is_visible()


def test_ask_never_covers_a_today_action(site, page):
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(site)
    ask = page.locator("#chat-toggle")
    assert ask.bounding_box()["y"] < page.locator(".focus-list").bounding_box()["y"]
    ask.click()
    assert page.locator("#chat").is_visible()


def test_workspace_today_opens_payment_warning_instead_of_completing(site, page):
    page.goto(f"{site}/app")
    warning = page.locator(".kind-focus.is-locked").first
    assert "Review warning" in warning.get_by_role("button").get_attribute("aria-label")
    assert page.locator(".kind-focus:not(.is-locked)").first.get_by_role("button", name="Mark task done").count()
    page.locator("#list .items").focus()
    assert warning.get_attribute("aria-selected") == "true"
    with page.expect_request("**/api/mail/demo-bec-wire") as request:
        page.keyboard.press("e")
    assert request.value.method == "GET"
    page.wait_for_url("**/app/mail/demo-bec-wire**")


def test_workspace_filters_are_visible_without_scrolling(site, page):
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{site}/app/all")
    page.wait_for_selector(".items .item")
    assert page.locator(".filters").evaluate("el => el.scrollWidth === el.clientWidth")


def test_ask_stays_available_inside_a_preview(site, page):
    page.set_viewport_size({"width": 360, "height": 740})
    page.goto(site)
    page.locator(".focus-item.due_today .focus-top a").first.click()
    page.wait_for_selector(".drawer .preview")
    assert page.locator(".drawer #chat-toggle").is_visible()
    page.locator("#chat-toggle").click()
    assert page.locator("#chat").is_visible()
    page.keyboard.press("Escape")
    assert not page.locator("#chat").is_visible()
    page.locator(".drawer-close").click()
    assert page.locator(".top #chat-toggle").is_visible()


def test_closing_chat_returns_keyboard_focus_to_attachment(site, page):
    page.goto(f"{site}/inbox/demo-inv-10482")
    ask = page.locator('[data-action="ask-file"]:not([data-mode])').first
    ask.click()
    page.keyboard.press("Escape")
    assert ask.evaluate("el => el === document.activeElement")
