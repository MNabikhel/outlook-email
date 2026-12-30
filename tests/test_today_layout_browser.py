"""Today should give the user room to work even on a phone."""

import pytest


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
    assert ask.bounding_box()["y"] < page.locator(".focus-list").first.bounding_box()["y"]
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
    page.locator("details:has([data-action='ask-file']) > summary").first.click()  # it is under More
    ask.click()
    page.keyboard.press("Escape")
    assert ask.evaluate("el => el === document.activeElement")


# ---------- How many are left, the last tick, and the day done ----------

ROWS = "#list .item"


def _today(page, site):
    page.goto(f"{site}/app")
    page.wait_for_selector(ROWS)


def test_today_shows_seven_rows_and_the_rest_when_asked(site, page):
    _today(page, site)
    assert page.locator("#list .list-sub").inner_text().startswith("13 left on today's list.")
    bar = page.locator("#list .day-bar")
    assert (bar.get_attribute("aria-label"), bar.get_attribute("max")) == ("Today: 0 of 13 dealt with", "13")
    assert page.locator(ROWS).count() == 7
    page.get_by_role("button", name="and 6 more after these").click()
    assert page.locator(ROWS).count() == 13
    _today(page, site)
    for _ in range(9):
        page.keyboard.press("j")
    page.wait_for_function(f"document.querySelectorAll('{ROWS}').length === 13")


def test_a_ticked_row_keeps_its_place_and_the_last_tick_can_be_undone(site, page, loaded):
    _today(page, site)
    row = page.locator(ROWS, has_text="August and September bank recs")
    row.wait_for()
    key = row.get_attribute("data-key")
    row = page.locator(f'{ROWS}[data-key="{key}"]')
    where = "(rows, key) => rows.findIndex((r) => r.dataset.key === key)"
    place = page.locator(ROWS).evaluate_all(where, key)
    assert "Task 1 of 4" in row.inner_text()  # the auditor's three things, and where to send them
    for task, left in ((2, "3 more tasks"), (3, "2 more tasks"), (4, "1 more task")):
        row.hover()
        row.locator(".item-done").click()
        page.locator(".toast", has_text=f"{left} on this email.").wait_for()
        row.get_by_text(f"Task {task} of 4").wait_for()
        assert page.locator(ROWS).evaluate_all(where, key) == place
        assert not loaded.is_done(key)
    row.hover()
    row.locator(".item-done").click()
    said = page.locator(".toast", has_text="so the email is done too")
    said.wait_for()
    page.wait_for_function("document.querySelector('#list .list-sub').textContent.startsWith('12 left on today')")
    assert loaded.is_done(key) and page.locator("#list .day-bar").get_attribute("value") == "1"
    said.get_by_role("button", name="Undo").click()
    page.wait_for_function("document.querySelector('#list .list-sub').textContent.startsWith('13 left on today')")
    assert not loaded.is_done(key)
    row.wait_for()


def test_the_day_done_is_said_in_both_views(site, page, loaded, settings):
    from controller_inbox import fraud

    _today(page, site)
    fraud.record_fraud_verdict(loaded, settings, "demo-bec-wire", verdict="safe", scope="email")
    for email in loaded.list_emails(limit=100):
        loaded.set_done(email.id, True)
    page.reload()
    page.wait_for_selector(".today-overview .page-title")
    assert page.locator(".today-overview .page-title").inner_text() == "That's today done."
    assert not page.locator(".day-bar").count() and "That's today done." in page.locator("#list .list-sub").inner_text()
    page.goto(site)
    assert page.locator(".headline").inner_text() == "That's today done." and not page.locator(".day-bar").count()


def test_what_came_in_opens_and_its_buttons_work_in_the_workspace(site, page, loaded):
    page.set_viewport_size({"width": 1366, "height": 850})
    _today(page, site)
    came = page.locator(".today-overview .came-in")
    assert not came.get_by_role("button").first.is_visible()
    came.locator("summary").click()
    came.get_by_role("button", name="Mark the other 3 done").click()
    page.locator(".toast", has_text="3 emails marked done.").wait_for()
    page.wait_for_function("document.querySelector('.today-overview .came-in summary')?.textContent.includes('3 done, 2 filed')")
    assert came.get_by_role("button", name="Needs me").first.is_visible(), "it stays open"
    assert len(loaded.done_ids()) == 3
    page.locator(".toast", has_text="marked done").get_by_role("button", name="Undo").click()
    came.get_by_role("button", name="Mark the other 3 done").wait_for()
    assert not loaded.done_ids()
    came.get_by_role("button", name="Mark the other 3 done").click()
    page.wait_for_function("document.querySelector('.today-overview .came-in summary')?.textContent.includes('3 done, 2 filed')")
    page.reload()
    page.locator(".today-overview").get_by_role("button", name="Undo (3 marked done)").click()
    page.locator(".toast", has_text="Put back").wait_for()
    assert not loaded.done_ids()
    came.locator("summary").click()
    came.get_by_role("button", name="Mark the other 3 done").wait_for()
    came.get_by_role("button", name="Needs me").first.click()
    page.locator(".toast", has_text="It is on Today until you mark it done.").wait_for()
    page.wait_for_function("document.querySelector('#list .list-sub').textContent.startsWith('14 left on today')")


def test_on_a_phone_what_came_in_is_under_the_list_and_nothing_goes_sideways(site, page):
    page.set_viewport_size({"width": 390, "height": 844})
    _today(page, site)
    foot = page.locator("#list .list-foot")
    foot.locator("summary").click()
    assert foot.bounding_box()["y"] > page.locator(ROWS).last.bounding_box()["y"]
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth && [...document.querySelectorAll('.list-foot li')].every((li) => li.scrollWidth <= li.clientWidth)")
    page.goto(site)
    page.locator("#came-in > summary").click()
    page.locator("#focus-rest > summary").click()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert page.locator("#came-in").get_by_role("button", name="Needs me").first.is_visible()


def test_due_today_is_one_number_on_the_workspaces_today(site, page, loaded):
    # The sample's payment request has two tasks due today, the call to make first and the payment: only one is left.
    call = next(action for action, email in loaded.list_actions(status="open") if email.id == "demo-wire-legit" and action.source == "caution_rule")
    loaded.set_action_status(call.id, "done")
    page.goto(f"{site}/app")
    said = page.locator("#list button.fchip[data-filter='today'] .fcount")
    said.wait_for()
    figure = page.locator(".kpis .kpi", has_text="Due today").locator("b")
    assert int(said.inner_text()) == int(figure.inner_text()) > 0
    # The held email's phone call is due today too, and the filter shows it.
    page.locator("#list button.fchip[data-filter='today']").click()
    assert page.locator(".kind-focus.is-locked").count() == 1
    # An email with two tasks due today: the figure says that it counts tasks.
    mail = next(email for action, email in loaded.list_actions(status="open") if action.source != "fraud_rule" and action.due_date)
    first = loaded.get_email(mail.id).actions[0]
    today = page.evaluate("async () => (await (await fetch('/api/day', { headers: { 'X-CloseDesk': '1' } })).json()).today")
    with loaded.connect() as conn:
        for n in range(2):
            conn.execute("INSERT INTO action_items (id, email_id, title, detail, due_date, priority, status, source, created_at) VALUES (?, ?, ?, '', ?, 'high', 'open', 'body', ?)",
                         (f"more-{n}", mail.id, f"One more {n}", today, first.created_at))
    page.reload()
    page.locator(".kpis .kpi", has_text="Tasks due today").wait_for()


# ---------- A narrow window: the list first ----------

PHONE_SIZE = {"width": 390, "height": 844}
MEETING = {"id": "m1", "subject": "Close review call", "start": "2026-09-22T10:00:00", "end": "2026-09-22T10:30:00",
           "all_day": False, "cancelled": False, "off_calendar": False,
           "caution": "", "join_url": "", "location": "", "organizer": ""}


def _with_focus(page, change):
    """Today's data as the server sends it, changed by ``change`` on its way to the page."""
    def answer(route):
        reply = route.fetch()
        data = reply.json()
        change(data)
        route.fulfill(response=reply, json=data)

    page.route("**/api/focus*", answer)


def test_on_a_phone_the_red_box_is_left_out_only_while_every_held_email_is_a_row(site, page):
    page.set_viewport_size(PHONE_SIZE)
    _with_focus(page, lambda data: data.update(meetings_today=[MEETING]))
    _today(page, site)
    box = page.locator("#list .list-brief .card-danger")
    assert page.locator(f"{ROWS}.is-locked").count()
    assert box.count() == 0
    # Meetings come after the list, not before it.
    assert page.locator("#list .list-brief .meetings").count() == 0
    meetings = page.locator("#list .list-foot .meetings")
    assert meetings.bounding_box()["y"] > page.locator(ROWS).last.bounding_box()["y"]
    # A search brings the box back: its rows may not be the ones shown.
    page.locator("#list .list-search").fill("northwind")
    assert box.is_visible()
    page.locator("#list .list-search").fill("")
    assert box.count() == 0
    # So does a quick filter.
    page.locator("#list button.fchip[data-filter='fraud']").click()
    assert box.is_visible()


def test_on_a_phone_a_held_email_that_is_no_row_keeps_the_red_box(site, page):
    page.set_viewport_size(PHONE_SIZE)

    def change(data):
        # One more held email, not on the list: the box must still say it.
        data["alerts"].append({**data["alerts"][0], "id": "not-on-the-list", "subject": "Another held one"})

    _with_focus(page, change)
    _today(page, site)
    assert "Another held one" in page.locator("#list .list-brief .card-danger").inner_text()


def test_on_a_phone_a_held_email_past_the_first_rows_keeps_the_red_box(site, page):
    page.set_viewport_size(PHONE_SIZE)

    def change(data):
        held = [row for row in data["focus"] if row.get("locked")]
        data["focus"] = [row for row in data["focus"] if not row.get("locked")] + held

    _with_focus(page, change)
    _today(page, site)
    box = page.locator("#list .list-brief .card-danger")
    assert box.is_visible()
    page.get_by_role("button", name="more after these").click()
    assert box.count() == 0


def test_the_wide_overview_still_has_the_red_box(site, page):
    page.set_viewport_size({"width": 1280, "height": 800})
    _today(page, site)
    assert page.locator(".today-overview .card-danger").is_visible()


@pytest.mark.parametrize("width", [1000, 1100, 1280, 390])
def test_four_figures_are_never_three_and_one(site, page, width):
    page.set_viewport_size({"width": width, "height": 800})
    for path, parts in (("/app", ".kpis > *"), ("/app/bills", ".bill-weeks > *")):
        page.goto(site + path)
        if width == 390 and path == "/app":
            continue  # a phone has the list alone
        page.locator(parts).filter(visible=True).first.wait_for()
        rows = page.locator(parts).evaluate_all("all => { const n = {}; for (const el of all) if (el.offsetWidth) { const top = Math.round(el.getBoundingClientRect().top); n[top] = (n[top] || 0) + 1; } return Object.values(n); }")
        assert rows in ([4], [2, 2]), (path, rows)


def test_what_is_connected_is_said_in_whole_words_in_the_side_bar(site, page):
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(f"{site}/app")
    page.locator(".rail-chip.stand").first.wait_for()
    cut = page.locator(".rail-chip.stand .rail-label").evaluate_all("all => all.filter((el) => el.scrollWidth > el.clientWidth + 1).map((el) => el.textContent)")
    assert cut == []
