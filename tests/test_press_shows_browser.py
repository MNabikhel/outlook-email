"""How the pages feel under the hand, in a real browser: a press shows at once, also while CloseDesk is busy, and only
counts once; and what is on the page stays where it is as the rest of it comes."""

from __future__ import annotations

import re

import pytest

from controller_inbox import web

FRAUD = "demo-bec-wire"

# Each part that moved by itself since the page began, and how much of the window moved with it.
WATCH = """
window.moved = [];
new PerformanceObserver((seen) => {
  for (const entry of seen.getEntries()) if (!entry.hadRecentInput) window.moved.push({
    by: entry.value,
    what: entry.sources.map((s) => `${s.node?.className || s.node?.nodeName}: ${s.previousRect.x},${s.previousRect.y} to ${s.currentRect.x},${s.currentRect.y}`),
  });
}).observe({ type: "layout-shift", buffered: true });
"""


@pytest.fixture
def held(page):
    """Holds back CloseDesk's answers to the addresses given, until let go: what a busy CloseDesk is like."""
    waiting, free = [], []

    def hold(pattern):
        page.route(pattern, lambda route: route.continue_() if free else waiting.append(route))

    def let_go():
        free.append(True)
        while waiting:
            waiting.pop().continue_()

    hold.let_go = let_go
    yield hold
    let_go()


def _go(page, url, sign="body.ready"):
    page.goto(url)
    page.wait_for_selector(sign)


def _busy(button):
    return button.get_attribute("aria-disabled") == "true"


# ---------- A press shows at once ----------


def test_todays_tick_fills_at_once_on_an_email_with_another_task(site, page, held):
    _go(page, f"{site}/app", "#list .item")
    row = page.locator("#list .item", has_text="Task 1 of 2").first
    key = row.get_attribute("data-key")
    held("**/api/**")
    row.locator(".item-done").click()
    tick = page.locator(f"#list .item[data-key='{key}'] .item-done")
    assert "ticked" in tick.get_attribute("class")
    held.let_go()
    page.wait_for_function("() => !document.querySelector('#list .item-done.ticked')")


def test_a_tick_taken_back_before_the_list_came_again_is_empty(site, page, held):
    """Nothing in the list is different then, so its rows are left as they are (rowsFrom): the tick isn't one of them."""
    _go(page, f"{site}/app", "#list .item")
    row = page.locator("#list .item", has_text="Task 1 of 2").first
    key = row.get_attribute("data-key")
    held("**/api/focus*")
    held("**/api/state*")
    row.locator(".item-done").click()
    page.wait_for_selector(".toast button:has-text('Undo')")
    with page.expect_response("**/api/tasks/**"):
        page.click(".toast button:has-text('Undo')")
    held.let_go()
    page.wait_for_function("() => !document.querySelector('#list .item-done.ticked')", timeout=8000)
    assert "Task 1 of 2" in page.locator(f"#list .item[data-key='{key}']").inner_text()


def test_a_tick_taken_back_while_its_row_is_filtered_out_is_empty(site, page):
    """A row filtered out is kept, and shown again as it was: not with the tick that was taken back meanwhile."""
    _go(page, f"{site}/app", "#list .item")
    row = page.locator("#list .item", has_text="Task 1 of 2").first
    key = row.get_attribute("data-key")
    page.route("**/api/focus*", lambda route: None)  # the list isn't read again meanwhile
    row.locator(".item-done").click()
    page.wait_for_selector(".toast button:has-text('Undo')")
    page.fill("#list input[type=search]", "zebra")
    page.wait_for_function("() => !document.querySelector('#list .item')")
    with page.expect_response("**/api/tasks/**"):
        page.click(".toast button:has-text('Undo')")
    page.fill("#list input[type=search]", "")
    page.wait_for_selector(f"#list .item[data-key='{key}']")
    assert "ticked" not in page.locator(f"#list .item[data-key='{key}'] .item-done").get_attribute("class")


def test_a_tick_that_could_not_be_kept_is_empty_again(site, page):
    _go(page, f"{site}/app", "#list .item")
    page.route("**/api/tasks/**", lambda route: route.abort())
    page.locator("#list .item", has_text="Task 1 of 2").first.locator(".item-done").click()
    page.wait_for_selector(".toast")
    page.wait_for_function("() => !document.querySelector('#list .item-done.ticked')")


@pytest.mark.parametrize(
    ("path", "name", "api"),
    [
        ("mail/demo-inv-10482", "Open in Outlook", "**/open"),
        (f"mail/{FRAUD}", "Report this sender", "**/fraud**"),
        ("settings", "Open the drop folder", "**/drop-folder/open"),
    ],
)
def test_a_button_looks_pressed_until_closedesk_has_answered(site, page, held, path, name, api):
    _go(page, f"{site}/app/{path}")
    button = page.get_by_role("button", name=name, exact=True).first
    button.wait_for()
    held(api)
    button.click()
    assert _busy(button)
    # Not switched off, which would take the keys away from it.
    assert button.evaluate("el => el === document.activeElement && !el.disabled")


def test_process_new_mail_looks_pressed_at_once(site, page, held):
    _go(page, f"{site}/app", "#list .item")
    held("**/api/process")
    page.click("#process-btn")
    assert _busy(page.locator("#process-btn"))


def test_a_fraud_answer_goes_in_the_log_once(site, page, held, loaded):
    before = len(loaded.fraud_log())
    _go(page, f"{site}/app/mail/{FRAUD}")
    fraud = page.get_by_role("button", name="This is fraud", exact=True)
    fraud.wait_for()
    held("**/fraud")
    fraud.click()
    assert _busy(fraud)
    fraud.click(force=True)
    page.get_by_role("button", name="Report this sender", exact=True).click()
    page.wait_for_timeout(200)
    held.let_go()
    page.wait_for_selector("text=You reported this email as fraud.")
    page.wait_for_timeout(300)
    assert len(loaded.fraud_log()) == before + 1


def test_the_calendar_names_the_days_gone_to_at_once(site, page, held):
    _go(page, f"{site}/app/calendar", ".cal-title")
    first = page.inner_text(".cal-title")
    held("**/api/calendar**")
    page.click(".cal-next")
    second = page.inner_text(".cal-title")
    assert second != first
    page.click(".cal-next")  # on from the week asked for, not once more to the same one
    third = page.inner_text(".cal-title")
    assert third not in (first, second)
    page.get_by_role("button", name="Month", exact=True).click()
    assert page.get_by_role("button", name="Month", exact=True).get_attribute("aria-pressed") == "true"
    page.wait_for_selector(".cal .sk-reader")  # not the days before, under the name of others
    assert page.locator(".cal-chip").count() == 0
    held.let_go()
    page.wait_for_selector(".cal .cal-cell")
    assert "view=month" in page.url


def test_the_keys_are_not_lost_with_the_meeting_they_were_on(site, page, held):
    _go(page, f"{site}/app/calendar", ".cal-chip")
    held("**/api/calendar**")
    page.locator(".cal-chip").first.focus()
    page.keyboard.press("ArrowRight")
    page.wait_for_selector(".cal .sk-reader")
    on_the_name = "document.activeElement.classList.contains('cal-title')"
    assert page.evaluate(on_the_name)
    held.let_go()
    page.wait_for_selector(".cal .cal-body")
    assert page.evaluate(on_the_name)


def test_a_meeting_opened_just_after_next_keeps_its_own_days(site, page, held):
    """Its address takes the place of the next week's, whose answer is then dropped: no grey shapes wait for that."""
    _go(page, f"{site}/app/calendar", ".cal-chip")
    before = page.inner_text(".cal-title")
    held("**/api/calendar**")
    page.evaluate("() => { document.querySelector('.cal-next').click(); document.querySelector('.cal-chip').click(); }")
    held.let_go()
    page.wait_for_timeout(500)
    assert page.locator(".cal .sk-reader").count() == 0 and page.locator(".cal-chip.open").count() == 1
    assert page.inner_text(".cal-title") == before and "meeting=" in page.url
    page.click(".cal-next")  # and on from these days
    page.wait_for_function("(was) => document.querySelector('.cal-title').textContent !== was && !document.querySelector('.cal-chip.open')", arg=before)


def test_the_keys_stay_in_the_pane_while_a_slow_email_comes(site, page, held):
    _go(page, f"{site}/app/all", "#list .item")
    page.keyboard.press("j")
    page.keyboard.press("Enter")
    page.wait_for_selector(".rd-pos:not([hidden])")
    first = page.url
    page.locator("#reader").get_by_role("button", name="Next email").focus()
    held(re.compile(r"/api/mail/[^/?]+$"))
    page.keyboard.press("Enter")
    page.wait_for_selector(".sk-reader")
    assert page.evaluate("document.getElementById('reader').contains(document.activeElement)")
    held.let_go()
    page.wait_for_selector(".rd-pos:not([hidden])")
    assert page.url != first
    assert page.evaluate("document.activeElement.getAttribute('aria-label')") == "Next email"


def test_today_pressed_on_todays_week_leaves_the_calendar_as_it_was(site, page):
    _go(page, f"{site}/app/calendar", ".cal-title")
    before = page.inner_text(".cal-title")
    page.locator(".cal-bar").get_by_role("button", name="Today", exact=True).click()
    page.wait_for_timeout(500)
    assert page.locator(".cal .sk-reader").count() == 0 and page.locator(".cal-chip").count()
    assert page.inner_text(".cal-title") == before


@pytest.mark.parametrize(("path", "name"), [("/", "Done"), (f"/inbox/{FRAUD}", "This is fraud")])
def test_a_classic_button_looks_pressed_until_the_next_page(site, page, path, name):
    page.goto(f"{site}{path}")
    button = page.locator("main button", has_text=name).first
    # Answered with no page to go to: while one is on its way, the browser may not tell what this one looks like.
    page.route("**/*", lambda route: route.fulfill(status=204) if route.request.method == "POST" else route.continue_())
    button.click(no_wait_after=True)
    page.wait_for_function("(el) => el.getAttribute('aria-disabled') === 'true'", arg=button.element_handle())


def test_a_classic_open_in_outlook_looks_pressed(site, page, held):
    page.goto(f"{site}/inbox/demo-inv-10482")
    button = page.locator("[data-action='open-original']").first
    held("**/open")
    button.click()
    assert _busy(button)


# ---------- Nothing moves by itself ----------


def _moved(page, site, path, width, height):
    page.set_viewport_size({"width": width, "height": height})
    page.add_init_script(WATCH)
    _go(page, f"{site}{path}")
    page.wait_for_timeout(500)
    return page.evaluate("window.moved")


@pytest.mark.parametrize("path", ["calendar", "month-end", "digest", "settings", "pay-run", "setup"])
def test_a_page_with_no_list_starts_where_it_stays(site, page, path):
    moved = _moved(page, site, f"/app/{path}", 1280, 720)
    assert sum(each["by"] for each in moved) < 0.03, moved


def test_the_first_set_up_starts_where_it_stays(settings, store, page):
    from liveserver import serving

    with serving(web.create_app(settings, store)) as base:
        sent = re.search(r'<div class="ws([^"]*)"', page.request.get(f"{base}/app").text())[1]
        assert "doc" in sent.split()
        page.add_init_script(
            "new MutationObserver(() => { const ws = document.getElementById('ws'); if (ws) (window.shapes ||= new Set()).add(ws.classList.contains('doc')); })"
            ".observe(document, { subtree: true, childList: true, attributes: true, attributeFilter: ['class'] })"
        )
        _go(page, f"{base}/app")
        page.wait_for_timeout(300)
        assert page.evaluate("[...window.shapes]") == [True]


def test_the_pages_sent_with_no_list_are_those_the_scripts_draw_with_none(site, page):
    """One list is in web_api.py and one in static/ui/main.js: they say the same."""
    _go(page, f"{site}/app", "#list .item")
    for path in ("", "/tasks", "/bills", "/later", "/folder/important", "/coding", "/mail/demo-inv-10482", "/calendar", "/digest", "/settings", "/setup", "/month-end", "/pay-run", "/vendor/x", "/trace/x"):
        sent = re.search(r'<div class="ws([^"]*)"', page.request.get(f"{site}/app{path}").text())[1]
        _go(page, f"{site}/app{path}")
        assert ("doc" in sent.split()) == page.evaluate("document.getElementById('ws').classList.contains('doc')"), path


@pytest.mark.parametrize("path", ["", "/tasks", "/folder/important"])
def test_the_rows_start_where_they_stay(site, page, held, path):
    """The search box and the first row are where the grey shapes were, but for one more line of words."""
    page.set_viewport_size({"width": 1440, "height": 900})
    held("**/api/focus*")
    held("**/api/tasks*")
    held("**/api/mail?*")
    page.goto(f"{site}/app{path}")
    page.wait_for_selector("#list .list-body")
    page.wait_for_timeout(400)
    top = "() => ['.list-search-wrap', '.list-body'].map((each) => document.querySelector(each).getBoundingClientRect().top)"
    before = page.evaluate(top)
    held.let_go()
    page.wait_for_selector("#list .item")
    page.wait_for_timeout(300)
    after = page.evaluate(top)
    assert after[0] - before[0] <= 24, (before, after)
    assert after[1] - before[1] <= 56, (before, after)


def test_what_an_empty_list_says_starts_where_it_stays(site, page, held):
    _go(page, f"{site}/app", "#list .item")
    held("**/api/later*")
    page.click("#rail a[href='/app/later']")
    page.wait_for_function("() => document.querySelector('#list h1').textContent === 'Later' && document.querySelector('#list .list-body')")
    top = "document.querySelector('.list-body').getBoundingClientRect().top"
    before = page.evaluate(top)
    held.let_go()
    page.wait_for_selector("#list .list-empty")
    assert page.evaluate(top) == before


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (1280, 720), (1152, 720)])
def test_next_stays_in_its_place_from_one_email_to_the_next(site, page, width, height):
    """A held email has fewer buttons than another: the arrows are at the end of the one row for both."""
    page.set_viewport_size({"width": width, "height": height})
    spots = []
    for email in (FRAUD, "demo-inv-10482"):
        _go(page, f"{site}/app/mail/{email}", ".rd-pos:not([hidden])")
        page.wait_for_timeout(200)
        spots.append(page.evaluate("() => { const r = document.querySelector('.rd-pos button:last-of-type').getBoundingClientRect(); return [r.right, r.top]; }"))
    assert spots[0] == spots[1]
    assert page.get_by_role("button", name="Open in Outlook").count() == 1
