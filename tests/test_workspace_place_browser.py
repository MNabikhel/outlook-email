"""Working down the workspace in a real browser: Done and the keys go on from where the reader is, a page is found again
where it was left, and nothing jumps or loses a click while mail is filed beside it."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import date, datetime

import pytest

from controller_inbox import services
from controller_inbox.models import Importance

HARBOR = "Invoice attached — Harbor Packaging"
PARKING = "Parking garage closed Friday"


def _rows(page):
    return page.locator("#list .item:not(.leaving)")


def _keys(page):
    return [row.get_attribute("data-key") for row in _rows(page).all()]


def _ready(page, url):
    page.goto(url)
    page.wait_for_selector("body.ready")
    page.wait_for_selector("#list .item")


def _open(page, row):
    """Click the row; the email it is of, once it is open."""
    row.click()
    page.wait_for_selector(".rd[data-email]")
    return _email(page)


def _email(page):
    return page.locator(".rd[data-email]").get_attribute("data-email")


def _of(row):
    """The email a row opens."""
    return re.search(r"/app/mail/([^?]+)", row.locator(".item-main").get_attribute("href"))[1]


def _posts(page):
    seen = []
    page.on("request", lambda request: seen.append((request.url.split("/api/")[1], request.post_data)) if request.method == "POST" and "/api/" in request.url else None)
    return seen


def _awake(page):
    """The page looks for changes now, as when it is shown again."""
    with page.expect_response("**/api/state"):
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")


def _twice(page, spot, gap):
    box = spot.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down(click_count=1)
    page.mouse.up(click_count=1)
    page.wait_for_timeout(gap)
    page.mouse.down(click_count=2)
    page.mouse.up(click_count=2)


def _many(store, count, folder="informational"):
    email = next(email for email in store.list_emails() if email.subject == HARBOR)
    for n in range(count):
        store.upsert_email(replace(email, id=f"copy-{n:03}", internet_message_id=f"<copy-{n}@x>", subject=f"Packing note {n:03}", actions=[], attachments=[],
                                   importance=Importance.HIGH if n % 5 == 0 else Importance.MEDIUM, importance_score=60 if n % 5 == 0 else 30, flags=[], folder=folder))


# ---------- Done ----------


@pytest.mark.parametrize(("path", "gap"), [("folder/informational", 120), ("folder/informational", 400), ("all", 120)])
def test_a_double_click_on_done_in_the_email_marks_only_that_email(site, page, loaded, path, gap):
    _ready(page, f"{site}/app/{path}")
    first = _open(page, page.locator("#list .item:not(.is-locked)").first)
    _twice(page, page.locator(".rd-bar").get_by_role("button", name="Done", exact=True), gap)
    page.wait_for_timeout(600)
    assert loaded.done_ids() == {first}


def test_a_double_click_on_a_task_ticks_it_once(site, page, loaded):
    page.goto(f"{site}/app/mail/demo-close")
    page.wait_for_selector(".task-check")
    # "4 of 12" comes with the list, after the email, and can wrap the bar onto a second line: both clicks then miss.
    page.wait_for_selector(".rd-pos:not([hidden])")
    before = loaded.counts()["open_actions"]
    _twice(page, page.locator(".task-check").first, 150)
    for _ in range(50):  # a busy computer takes longer to tick it
        if loaded.counts()["open_actions"] != before:
            break
        page.wait_for_timeout(200)
    page.wait_for_timeout(600)
    assert loaded.counts()["open_actions"] == before - 1


@pytest.mark.parametrize("how", ["button", "e"])
@pytest.mark.parametrize("path", ["app", "app/tasks", "app/bills"])
def test_done_on_the_open_email_marks_it_done_and_goes_on_to_the_next(site, page, loaded, path, how):
    _ready(page, f"{site}/{path}")
    rows = _rows(page).all()
    at = next(n for n, row in enumerate(rows) if n and "is-locked" not in row.get_attribute("class") and _of(row) != "demo-bec-wire")
    first = _open(page, rows[at])
    after = next((_of(row) for row in rows[at + 1:] if _of(row) != first), None) or next(_of(row) for row in reversed(rows[:at]) if _of(row) != first)
    if how == "e":
        page.keyboard.press("e")
    else:
        page.locator(".rd-bar").get_by_role("button", name="Done", exact=True).click()
    page.wait_for_selector(f'.rd[data-email="{after}"]')
    page.wait_for_timeout(700)
    assert loaded.done_ids() == {first} and first not in [_of(row) for row in _rows(page).all()]
    assert _email(page) == after and _of(page.locator("#list .item.is-sel")) == after


def test_undo_puts_every_row_of_the_email_back_in_its_place(site, page, loaded):
    _ready(page, f"{site}/app/tasks")
    order = _keys(page)
    several = next(row for row in _rows(page).all() if [_of(r) for r in _rows(page).all()].count(_of(row)) > 1 and _of(row) != "demo-bec-wire")
    _open(page, several)
    page.route("**/api/tasks?**", lambda route: route.abort())  # what the page does itself, before it reads the list again
    page.locator(".rd-bar").get_by_role("button", name="Done", exact=True).click()
    page.get_by_role("button", name="Undo", exact=True).click()
    page.wait_for_timeout(400)
    assert _keys(page) == order and not loaded.done_ids()


def test_a_held_email_offers_its_warning_instead_of_done_until_it_is_answered(site, page, loaded):
    held = next(email.id for email in loaded.list_emails(held=True))
    page.goto(f"{site}/app/mail/{held}")
    bar = page.locator(".rd-bar")
    review = bar.get_by_role("button", name="Review warning")
    review.wait_for()
    assert bar.get_by_role("button", name="Done", exact=True).count() == 0
    review.click()
    page.wait_for_function("document.activeElement.id === 'rd-fraud'")
    assert held not in loaded.done_ids()
    page.get_by_role("button", name="This is fraud").click()
    bar.get_by_role("button", name="Done", exact=True).wait_for()
    page.keyboard.press("e")
    page.locator(".toast", has_text="Marked done").wait_for()
    assert held in loaded.done_ids()


def test_one_undo_is_on_screen_at_a_time_it_says_what_it_undoes_and_z_presses_it(site, page, loaded):
    _ready(page, f"{site}/app/folder/informational")
    page.keyboard.press("j")
    first, second = _keys(page)[:2]
    page.keyboard.press("e")
    page.locator(".toast", has_text="Marked done").wait_for()
    page.wait_for_timeout(400)
    subject = page.locator("#list .item.is-sel .item-subj").inner_text()
    page.keyboard.press("e")
    page.locator(".toast", has_text=subject[:30]).wait_for()
    page.wait_for_timeout(300)
    assert page.locator(".toast-action").count() == 1 and loaded.done_ids() == {first, second}
    page.keyboard.press("z")
    page.locator(f'#list .item[data-key="{second}"]').wait_for()
    page.wait_for_timeout(300)
    assert loaded.done_ids() == {first}


# ---------- The keys ----------


def test_j_opens_the_row_after_an_email_whose_row_has_gone(site, page):
    """Its last task ticked with a reply begun: the email stays open, and the next row was stepped over."""
    _ready(page, f"{site}/app")
    rows = _rows(page).all()
    page.route("**/api/focus", lambda route: route.abort())
    for at, row in enumerate(rows[:-1]):
        if at and "is-locked" not in row.get_attribute("class"):
            _open(page, row)
            page.wait_for_timeout(400)  # the tasks of the one opened before are still drawn for a moment
            if page.locator("#reader .task-check[aria-checked=false]").count() == 1:
                break
    follows = _of(rows[at + 1])
    page.get_by_role("button", name="Draft reply").click()
    page.fill(".draft-text", "On its way.")
    page.locator("#reader .task-check[aria-checked=false]").click()
    page.wait_for_timeout(500)
    page.keyboard.press("j")
    page.wait_for_timeout(500)
    assert _email(page) == follows


def test_j_goes_on_from_the_same_place_when_the_row_went_elsewhere(site, page, loaded):
    _ready(page, f"{site}/app/folder/important")
    emails = [_of(row) for row in _rows(page).all()]
    _open(page, _rows(page).nth(3))
    loaded.set_done(emails[3], True)
    _awake(page)
    page.wait_for_function(f"document.querySelectorAll('#list .item').length === {len(emails) - 1}")
    page.keyboard.press("j")
    page.wait_for_selector(f'.rd[data-email="{emails[4]}"]')


@pytest.mark.parametrize("gap", [20, 150])
def test_j_then_e_opens_the_email_after_the_one_marked_done(site, page, loaded, gap):
    _ready(page, f"{site}/app/folder/informational")
    emails = [_of(row) for row in _rows(page).all()]
    _open(page, _rows(page).first)
    # Each email takes a moment to come, as on a slow computer.
    page.evaluate("""() => { const real = window.fetch;
        window.fetch = (url, how) => new Promise((done) => setTimeout(done, /mail\\/[^/]+$/.test(url) ? 200 : 0)).then(() => real(url, how)); }""")
    page.keyboard.press("j")
    page.wait_for_timeout(gap)
    page.keyboard.press("e")
    page.wait_for_timeout(700)
    assert _email(page) == emails[2]
    page.keyboard.press("e")
    page.wait_for_timeout(900)
    assert loaded.done_ids() == {emails[1], emails[2]}


def test_the_keys_work_with_caps_lock_on(site, page):
    _ready(page, f"{site}/app/all")
    page.evaluate("document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'J', bubbles: true, cancelable: true }))")
    page.wait_for_selector("#list .item.is-sel")
    page.evaluate("for (const key of ['G', 'K']) document.body.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }))")
    page.wait_for_url("**/app/tasks")


def test_the_next_arrow_goes_past_the_rows_sent_so_far(site, page, loaded):
    _many(loaded, 230)
    total = loaded.count_emails()
    _ready(page, f"{site}/app/all")
    _open(page, _rows(page).nth(199))
    page.locator(".rd-pos", has_text=f"200 of {total}").wait_for()
    last = _email(page)
    page.get_by_role("button", name="Next email").click()
    page.locator(".rd-pos", has_text=f"201 of {total}").wait_for()
    assert _email(page) != last


def test_the_focus_stays_on_the_task_the_button_or_the_tab_used(site, page):
    page.goto(f"{site}/app/mail/demo-close")
    box = page.locator(".task-check").first
    box.focus()
    page.keyboard.press("Space")
    page.locator(".task-check[aria-checked=true]").first.wait_for()
    page.wait_for_timeout(700)
    assert page.evaluate("document.activeElement === document.querySelector('.task-check')")

    _ready(page, f"{site}/app/all")
    _open(page, page.locator("#list .item:not(.is-locked)").first)
    page.locator(".rd-bar").get_by_role("button", name="Done", exact=True).focus()
    page.keyboard.press("Enter")
    page.wait_for_timeout(700)
    assert page.evaluate("document.activeElement.textContent") == "Undo done"

    page.goto(f"{site}/app/mail/demo-inv-10482/file/1?tab=text")
    page.locator(".tab", has_text="Page").focus()
    page.keyboard.press("Enter")
    page.wait_for_selector(".pv-sheet")
    assert page.evaluate("document.activeElement.textContent") == "Page"


def test_a_link_within_the_email_takes_the_keys_with_it(site, page, loaded):
    held = next(email.id for email in loaded.list_emails(held=True))
    page.goto(f"{site}/app/mail/{held}")
    page.get_by_role("link", name="See the fraud check").focus()
    page.keyboard.press("Enter")
    page.wait_for_function("document.activeElement.id === 'rd-fraud'")


def test_esc_stops_drawing_a_box_and_stays_on_the_page(site, page):
    page.goto(f"{site}/app/mail/demo-inv-10482/file/1?tab=page")
    page.locator(".pv-teach-pick").focus()
    page.locator(".pv-teach-pick").select_option("total")
    page.locator(".toast", has_text="Esc to stop").wait_for()
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    assert "/file/1" in page.url and page.locator(".pv-sheet.drawing").count() == 0


# ---------- Found again as it was left ----------


def test_back_to_a_long_list_keeps_its_quick_filter_whole(site, page, loaded):
    _many(loaded, 260)
    total, high = loaded.count_emails(), loaded.quick_counts()["high"]
    _ready(page, f"{site}/app/all")
    page.locator('#list .fchip[data-filter="high"]').click()
    page.wait_for_function(f"document.querySelectorAll('#list .item').length === {high}")
    page.keyboard.press("g")
    page.keyboard.press("k")
    page.wait_for_url("**/app/tasks")
    page.wait_for_selector("#list .kind-task")
    page.go_back()
    page.wait_for_selector("#list .kind-mail")
    page.wait_for_timeout(600)
    assert _rows(page).count() == high and page.locator(".list-count").inner_text() == f"{high} of {total}"


def test_a_quick_filter_that_cant_be_read_says_so_and_goes_back(site, page, loaded):
    _many(loaded, 230)
    _ready(page, f"{site}/app/all")
    page.route("**/api/mail?only=*", lambda route: route.fulfill(status=500, body="{}"))
    page.locator('#list .fchip[data-filter="high"]').click()
    page.locator(".toast.error").wait_for()
    assert page.locator('#list .fchip[data-filter="all"]').get_attribute("aria-pressed") == "true"
    assert _rows(page).count() == 200


def _scrolled(page):
    return page.evaluate("Math.round(document.querySelector('#reader').scrollTop)")


@pytest.mark.parametrize("path", ["app/digest", "app"])
def test_back_from_an_email_finds_the_page_where_it_was_being_read(site, page, loaded, settings, path):
    services.write_digest(loaded, settings, date(2026, 9, 22), datetime(2026, 9, 22, 8, tzinfo=settings.tz))
    page.set_viewport_size({"width": 1280, "height": 340})
    page.goto(f"{site}/{path}")
    links = page.locator("#reader a[href^='/app/mail/']").locator("visible=true")
    links.first.wait_for()
    if path == "app":  # what came in is folded away until asked for, and is still open on the way back
        page.locator("#reader .came-in summary").click()
    page.wait_for_timeout(300)
    links.last.evaluate("(link) => link.scrollIntoView({ block: 'start' })")
    at = _scrolled(page)
    assert at > 50
    links.last.click()
    page.wait_for_selector(".rd[data-email]")
    page.go_back()
    page.wait_for_selector(".page")
    page.wait_for_timeout(500)
    assert abs(_scrolled(page) - at) <= 2


def test_esc_from_an_email_opened_in_the_digest_goes_back_to_it(site, page, loaded, settings):
    services.write_digest(loaded, settings, date(2026, 9, 22), datetime(2026, 9, 22, 8, tzinfo=settings.tz))
    page.goto(f"{site}/app/digest")
    page.locator("#reader a[href^='/app/mail/']").first.click()
    page.wait_for_selector(".rd[data-email]")
    page.keyboard.press("Escape")
    page.wait_for_url("**/app/digest")


def test_the_overview_stays_where_it_is_read_while_mail_is_filed(site, page, loaded):
    page.set_viewport_size({"width": 1280, "height": 500})
    _ready(page, f"{site}/app/bills")
    # Not at the very end of the page, where half a pixel less of it would move it too.
    page.evaluate("document.querySelector('#reader').scrollTop = 60")
    at = _scrolled(page)
    assert at == 60
    loaded.set_done(next(email.id for email in loaded.list_emails() if email.subject == PARKING), True)
    page.evaluate("window.old = document.querySelector('#reader .page')")
    _awake(page)
    page.wait_for_function("document.querySelector('#reader .page') !== window.old")
    assert _scrolled(page) == at and page.locator("#reader .enter").count() == 0


def test_a_slow_file_doesnt_change_the_list_opened_meanwhile(site, page):
    held = []
    page.route("**/api/mail/*/files/1", lambda route: held.append(route))
    page.goto(f"{site}/app/mail/demo-inv-10482/file/1?tab=text")
    page.wait_for_function("document.querySelector('.rail-item[data-id=tasks]')")
    while not held:
        page.wait_for_timeout(50)
    page.click('.rail-item[data-id="tasks"]')
    page.wait_for_selector("#list .kind-task")
    held[0].continue_()
    page.wait_for_timeout(600)
    assert page.locator("#list .kind-task").count() and page.locator("#list h1").inner_text() == "Tasks"


def test_undo_from_another_list_leaves_the_row_chosen_there(site, page):
    _ready(page, f"{site}/app/folder/informational")
    page.keyboard.press("j")
    page.keyboard.press("e")
    undo = page.get_by_role("button", name="Undo", exact=True)
    undo.wait_for()
    page.keyboard.press("g")
    page.keyboard.press("k")
    page.wait_for_selector("#list .kind-task")
    page.keyboard.press("j")
    page.keyboard.press("j")
    chosen = page.locator("#list .item.is-sel").get_attribute("data-key")
    undo.click()
    page.wait_for_timeout(700)
    assert page.locator("#list .item.is-sel").get_attribute("data-key") == chosen


# ---------- While something else changes the mail ----------


def test_a_click_on_a_row_isnt_lost_when_the_list_changes_under_it(site, page, loaded):
    _ready(page, f"{site}/app/folder/informational")
    row = _rows(page).nth(2)
    wanted, box = _of(row), row.bounding_box()
    page.mouse.move(box["x"] + 60, box["y"] + box["height"] / 2)
    page.mouse.down()
    important = next(email.id for email in loaded.list_emails(folder="important", held=False))
    loaded.set_done(important, True)
    _awake(page)
    page.wait_for_timeout(600)
    page.mouse.up()
    page.wait_for_selector(f'.rd[data-email="{wanted}"]')


def test_an_open_file_goes_once_its_email_is_held_as_fraud(site, page, loaded):
    page.goto(f"{site}/app/mail/demo-inv-10482/file/1?tab=text")
    page.wait_for_selector(".text-view")
    email = loaded.get_email("demo-inv-10482")
    loaded.upsert_email(replace(email, flags=[*email.flags, "fraud_risk"]))
    _awake(page)
    page.get_by_role("link", name="See the fraud check").wait_for()
    assert page.locator(".text-view").count() == 0 and page.locator(".rd-bar a[download]").count() == 0


# ---------- Searching and filtering ----------


@pytest.mark.parametrize("added", [" ", " attached"])
def test_typing_on_in_the_box_of_a_search_keeps_what_it_found(site, page, added):
    _ready(page, f"{site}/app/all?q=attached")
    found = _rows(page).count()
    box = page.locator("#list .list-search")
    box.press("End")
    box.press_sequentially(added)
    assert found > 1 and _rows(page).count() == found
    box.press_sequentially(" harbor")
    assert 0 < _rows(page).count() < found


@pytest.mark.parametrize("path", ["app", "app/tasks", "app/bills", "app/all"])
def test_only_filters_with_something_in_them_are_offered_none_cut_off(site, page, path):
    _ready(page, f"{site}/{path}")
    chips = page.locator("#list button.fchip[data-filter]:visible")
    for chip in chips.all():
        assert int(chip.locator(".fcount").inner_text()) > 0 and chip.is_enabled()
    assert chips.count() != 1
    if chips.count():
        assert page.locator("#list .filters").evaluate("el => el.scrollWidth <= el.clientWidth"), "a filter past the edge is one a mouse can't reach"


def test_no_filters_are_offered_when_only_all_is_left(site, page, loaded):
    for email in loaded.list_emails(limit=200):
        if email.subject != PARKING:
            loaded.set_done(email.id, True)
    _ready(page, f"{site}/app/folder/informational")
    assert page.locator("#list .fchip:visible").count() == 0


def test_bills_offers_a_week_once_as_its_tile_or_its_filter(site, page):
    week = page.locator("#list button.fchip:is([data-filter=overdue], [data-filter=this_week], [data-filter=next_week], [data-filter=after]):visible")
    tiles = page.locator(".bill-week:visible")
    _ready(page, f"{site}/app/bills")
    assert tiles.count() and week.count() == 0
    page.locator("#reader .bill-week:enabled").first.click()
    assert week.count() == 1 and week.get_attribute("aria-pressed") == "true"
    page.locator('#list .fchip[data-filter="all"]').click()
    page.locator("#list .item:not(.is-locked)").first.click()
    page.wait_for_selector(".rd[data-email]")
    assert week.count() and not tiles.count()
    page.set_viewport_size({"width": 390, "height": 800})
    page.goto(f"{site}/app/bills")
    page.wait_for_selector("#list .item")
    assert tiles.count() and week.count() == 0


# ---------- Ctrl+K ----------


def _palette(page, typed=""):
    page.keyboard.press("Control+k")
    if typed:
        page.keyboard.type(typed)


def _group(page, name):
    """The choices under one heading, in order."""
    return page.evaluate("""name => { const out = []; let on = false;
        for (const li of document.querySelectorAll('.pal-list > li')) {
            if (li.classList.contains('pal-group')) on = li.textContent === name; else if (on) out.push(li.innerText.replace(/\\s+/g, ' ').trim());
        } return out; }""", name)


def test_the_palette_puts_words_that_start_as_typed_first(site, page, loaded):
    email = next(email for email in loaded.list_emails() if email.subject == HARBOR)
    for n in range(12):
        loaded.upsert_email(replace(email, id=f"stone-{n}", internet_message_id=f"<s{n}@x>", subject=f"Stonebridge lease {n}", sender_name="Stonebridge",
                                    received_at="2026-09-22T11:00:00+00:00", actions=[], attachments=[]))
    loaded.upsert_email(replace(email, id="ridge", internet_message_id="<r@x>", subject="Change order 4", sender_name="Ridgeline Excavation",
                                received_at="2026-09-01T11:00:00+00:00", actions=[], attachments=[]))
    _ready(page, f"{site}/app/tasks")
    _palette(page, "bridge")
    page.locator(".pal-item", has_text="Stonebridge").first.wait_for()
    page.locator(".pal-input input").fill("ridge")
    page.locator(".pal-item", has_text="Ridgeline").wait_for()
    assert _group(page, "Emails")[0].startswith("Change order 4")


def test_the_palette_begins_with_the_open_email(site, page, loaded):
    page.goto(f"{site}/app/mail/demo-inv-10482")
    page.wait_for_selector(".rd[data-email]")
    _palette(page)
    said = _group(page, "This email")
    assert [line.removesuffix(" e").removesuffix(" l") for line in said] == ["Mark done", "Later", "Draft a reply", "Ask about it", "Open in Outlook"]
    assert page.locator(".pal-group").first.inner_text().lower() == "this email"
    assert "Tasks g k" in _group(page, "Go to and do")
    page.keyboard.type("done")
    page.keyboard.press("Enter")
    page.locator(".toast", has_text="Marked done").wait_for()
    assert "demo-inv-10482" in loaded.done_ids()


def test_the_palette_offers_a_held_email_only_its_warning(site, page, loaded):
    held = next(email.id for email in loaded.list_emails(held=True))
    page.goto(f"{site}/app/mail/{held}")
    page.wait_for_selector(".rd[data-email]")
    _palette(page)
    assert _group(page, "This email") == ["Review warning e"]


def test_the_palette_says_an_emails_amount_and_day(site, page):
    _ready(page, f"{site}/app/folder/important")
    _palette(page, "harbor")
    line = page.locator(".pal-item", has_text=HARBOR).first
    line.wait_for()
    page.wait_for_timeout(500)
    assert re.search(r"Harbor Packaging · \$[\d,.]+ · \S+", line.inner_text().replace("\n", " ").removeprefix(HARBOR))


def test_z_undoes_what_the_undo_on_the_screen_is_for(site, page, loaded):
    """A reply closed after an email was marked done: z brings the reply back, and leaves the email done."""
    _ready(page, f"{site}/app/folder/informational")
    first = _open(page, _rows(page).first)
    page.keyboard.press("e")
    page.locator(".toast", has_text="Marked done").wait_for()
    page.wait_for_function("(id) => document.querySelector('.rd[data-email]')?.dataset.email !== id", arg=first)
    page.get_by_role("button", name="Draft reply").click()
    page.locator(".draft textarea").first.fill("Thanks, on it.")
    page.locator(".draft").get_by_role("button", name="Close").click()
    page.locator(".toast", has_text="Reply draft closed.").wait_for()
    page.keyboard.press("z")
    page.locator(".draft").wait_for()
    assert loaded.is_done(first)
    page.locator(".draft").get_by_role("button", name="Close").click()


def test_classic_view_opens_what_is_open_here(site, page, loaded):
    """It always went to the classic Today."""
    link = page.locator(".rail-classic")
    _ready(page, f"{site}/app/bills")
    for path, classic in [
        ("/app", "/"), ("/app/bills", "/bills"), ("/app/tasks?status=done", "/actions?status=done"), ("/app/folder/important", "/folder/important"), ("/app/all?q=harbor", "/inbox?q=harbor"),
        ("/app/coding", "/coding?status=review"), ("/app/settings", "/settings"), ("/app/digest", "/digest"), ("/app/calendar", "/"), ("/app/mail/demo-tax?in=tasks%3Aopen", "/inbox/demo-tax"),
    ]:
        page.evaluate("(url) => { history.pushState({}, '', url); dispatchEvent(new PopStateEvent('popstate')); }", path)
        page.wait_for_function("(url) => document.querySelector('.rail-classic')?.getAttribute('href') === url", arg=classic)
    link.click()
    page.wait_for_url("**/inbox/demo-tax")
    page.locator(".workspace-link").click()
    page.wait_for_url("**/app/mail/demo-tax")


@pytest.mark.parametrize("size", ["large", "larger"])
def test_bill_amounts_fit_a_narrow_window_with_larger_text(site, page, loaded, size):
    """$3,149,756.30 lost its last digit in its card, and amounts in the list ran off the window's edge."""
    page.set_viewport_size({"width": 390, "height": 844})
    page.route("**/api/bills", lambda route: route.fulfill(response=(answer := route.fetch()), body=re.sub(r'"\$[\d,]+\.\d\d"', '"$3,149,756.30"', answer.text())))
    _ready(page, f"{site}/app/bills")
    page.evaluate("(size) => { document.documentElement.dataset.textSize = size; }", size)
    page.locator("#list .item-amount").first.wait_for()
    said = page.locator(".bill-week b").all_inner_texts()
    assert "$3,149,756.30" in said, said
    past = page.evaluate("""() => [...document.querySelectorAll('#list .item-amount, .bill-week b')].filter((el) => {
        if (!el.offsetParent) return false;
        const box = el.closest('.item, .bill-week').getBoundingClientRect(), range = document.createRange();
        range.selectNodeContents(el);
        return range.getBoundingClientRect().right > Math.min(box.right, innerWidth) - 1;
    }).map((el) => el.textContent)""")
    assert past == []


def test_not_a_bill_is_reached_with_the_keys_on_the_row_chosen_with_the_arrows(site, page):
    _ready(page, f"{site}/app/bills")
    page.locator("#list .items").focus()
    page.keyboard.press("ArrowDown")
    off = page.locator("#list .item.is-sel .item-off")
    assert off.get_attribute("tabindex") == "0"
    assert page.locator("#list .item:not(.is-sel) .item-off[tabindex='0']").count() == 0


# ---------- The keys are never left nowhere ----------


def _focused(page, selector):
    page.wait_for_function("css => document.activeElement && document.activeElement.matches(css)", arg=selector, timeout=5000)


def test_next_email_keeps_the_keys_so_it_can_be_pressed_again(site, page):
    _ready(page, f"{site}/app/all")
    _open(page, _rows(page).first)
    page.get_by_role("button", name="Next email").focus()
    for place in (2, 3):
        page.keyboard.press("Enter")
        page.locator(".rd-pos", has_text=f"{place} of").wait_for()
        _focused(page, ".rd-pos button[aria-label='Next email']")
    page.get_by_role("button", name="Previous email").focus()
    page.keyboard.press("Enter")
    page.locator(".rd-pos", has_text="2 of").wait_for()
    _focused(page, ".rd-pos button[aria-label='Previous email']")


def test_the_keys_stay_after_another_list_tab_week_or_file(site, page):
    _ready(page, f"{site}/app/tasks")
    page.locator("#list .seg", has_text="Done").focus()
    page.keyboard.press("Enter")
    page.wait_for_url("**status=done")
    _focused(page, "#list .seg[href*='status=done']")

    _ready(page, f"{site}/app/all")
    page.locator("#list .items").focus()
    page.keyboard.press("g")
    page.keyboard.press("t")
    page.wait_for_url("**/app")
    _focused(page, "#list, #list .items")

    page.goto(f"{site}/app/calendar?view=week&date=2026-09-22")
    page.get_by_role("button", name="Next week").focus()
    page.keyboard.press("Enter")
    page.wait_for_url("**date=2026-09-29")
    _focused(page, "button[aria-label='Next week']")

    page.goto(f"{site}/app/mail/demo-inv-10482")
    page.locator(".file-actions a[href*='/file/1']").first.focus()
    page.keyboard.press("Enter")
    page.wait_for_url("**/file/1*")
    _focused(page, "#reader .tab.on")  # the same address, as the file's own tab
    page.keyboard.press("Escape")
    page.wait_for_url("**/app/mail/demo-inv-10482")
    _focused(page, ".file-actions a[href*='/file/1']")


def test_undo_from_the_message_gives_the_keys_to_the_list(site, page):
    _ready(page, f"{site}/app/all")
    page.locator("#list .items").focus()
    page.keyboard.press("ArrowDown")
    page.keyboard.press("e")
    undo = page.locator(".toast-action", has_text="Undo")
    undo.focus()
    page.keyboard.press("Enter")
    _focused(page, "#list .items")


@pytest.mark.parametrize("answer", ["Not fraud", "Trust"])
def test_after_a_held_email_is_answered_the_keys_are_on_its_heading(site, page, loaded, answer):
    held = loaded.flagged_counts()["held"]
    _ready(page, f"{site}/app/mail/demo-bec-wire")
    button = page.locator("#rd-fraud button", has_text=answer).first
    button.focus()
    page.keyboard.press("Enter")  # asked first, with Cancel where the keys are
    page.locator("dialog.sure button", has_text="OK").focus()
    page.keyboard.press("Enter")
    page.locator("#rd-fraud", has_text="You marked this email as not fraud.").wait_for()
    page.wait_for_timeout(700)
    # The heading, never another button that releases mail: a second Enter releases nothing more.
    assert page.evaluate("document.activeElement.matches('#reader .rd-subject')")
    left = loaded.flagged_counts()["held"]
    page.keyboard.press("Enter")
    page.wait_for_timeout(500)
    assert loaded.flagged_counts()["held"] == left < held


def test_another_email_never_gets_the_keys_on_its_not_fraud_button(site, page, loaded):
    first = loaded.list_emails(held=True)[0]
    loaded.upsert_email(replace(first, id="demo-held-too", internet_message_id="<held-too@x>", attachments=[], actions=[]))
    held = [first.id, "demo-held-too"]
    _ready(page, f"{site}/app/mail/{held[0]}")
    page.evaluate("id => history.pushState({}, '', `/app/mail/${id}`)", held[1])
    page.locator("#rd-fraud button", has_text="Not fraud").focus()
    page.evaluate("dispatchEvent(new PopStateEvent('popstate'))")
    page.locator(f".rd[data-email='{held[1]}']").wait_for()
    page.wait_for_timeout(300)
    assert page.evaluate("!document.activeElement.closest('.verdict')")


def test_process_new_mail_keeps_the_keys_and_refuses_a_second_press(site, page):
    posts = []

    def started(route):
        posts.append(1)
        route.fulfill(json={"started": True, "job": {"state": "running", "stage": "importing", "done": 0, "total": 0}})

    _ready(page, f"{site}/app/all")
    page.route("**/api/process", started)
    page.route("**/api/state", lambda route: route.abort())  # the run is seen as still going
    button = page.locator("#process-btn")
    button.focus()
    page.keyboard.press("Enter")
    page.wait_for_function("document.querySelector('#process-btn').getAttribute('aria-disabled') === 'true'")
    page.keyboard.press("Enter")
    page.wait_for_timeout(300)
    assert len(posts) == 1 and page.evaluate("document.activeElement.id") == "process-btn"


def test_a_ticked_held_task_says_it_is_held_and_one_said_fraud_asks_for_no_verifying(site, page, loaded):
    held = next(email for email in loaded.list_emails(held=True))
    page.goto(f"{site}/app/tasks")
    page.wait_for_selector("body.ready")
    row = _rows(page).filter(has_text=held.actions[0].title)
    row.locator(".chip", has_text="Held: possible fraud").wait_for()
    page.goto(f"{site}/app/mail/{held.id}")
    page.get_by_role("button", name="This is fraud").click()
    alert = page.locator(".rd-alert.danger")
    alert.filter(has_text="You marked this email as fraud").wait_for()
    assert "verify" not in alert.inner_text().lower()
    page.goto(f"{site}/app")
    page.wait_for_selector("body.ready")
    _rows(page).filter(has_text="Marked as fraud").first.wait_for()
    page.locator(".card-danger", has_text="Do not process — marked as fraud").first.wait_for()
    assert page.get_by_text("Do not process — verify by phone").count() == 0
