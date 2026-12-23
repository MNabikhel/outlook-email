"""The workspace's lists in a real browser: what the keys act on, rows that go and come back, counts, and searching."""

import re
from dataclasses import replace

import pytest

from controller_inbox.models import Importance

HARBOR = "Invoice attached — Harbor Packaging"
PARKING = "Parking garage closed Friday"


def _id(store, subject):
    return next(email.id for email in store.list_emails(limit=200) if email.subject == subject)


def _rows(page):
    return page.locator("#list .item:not(.leaving)")


def _ready(page, url):
    page.goto(url)
    page.wait_for_selector("body.ready")
    page.wait_for_selector("#list .item, #list .list-empty, #list .get-started")


def _many(store, count):
    """Copies of one plain invoice email, so a list is longer than the 200 rows sent at once."""
    email = store.get_email(_id(store, HARBOR))
    for n in range(count):
        level = Importance.HIGH if n % 10 == 0 else Importance.MEDIUM
        store.upsert_email(replace(email, id=f"copy-{n:03}", internet_message_id=f"<copy-{n}@x>", subject=f"Packing note {n:03}", actions=[],
                                   attachments=[], importance=level, importance_score=60 if n % 10 == 0 else 30, flags=[], folder="informational"))


# ---------- What the keys act on ----------


def test_e_marks_the_email_being_read_not_the_row_left_chosen_in_the_list(site, page, loaded):
    _ready(page, f"{site}/app/tasks")
    page.keyboard.press("j")
    page.keyboard.press("j")
    open_before = loaded.counts()["open_actions"]
    page.keyboard.press("Control+k")
    page.keyboard.type("parking garage")
    page.locator(".pal-item", has_text=PARKING).wait_for()
    page.keyboard.press("Enter")
    page.wait_for_selector(f".rd-subject:has-text('{PARKING}')")
    page.keyboard.press("e")
    page.get_by_role("button", name="Undo done").wait_for()
    assert loaded.counts()["open_actions"] == open_before
    assert _id(loaded, PARKING) in loaded.done_ids()


def test_e_on_an_email_opened_from_ap_coding_marks_it_done(site, page):
    _ready(page, f"{site}/app/coding")
    _rows(page).first.click()
    page.wait_for_selector(".rd-subject")
    page.keyboard.press("e")
    page.get_by_role("button", name="Undo done").wait_for()


def test_e_on_a_held_email_shows_its_fraud_check_and_marks_nothing(site, page, loaded):
    held = next(email.id for email in loaded.list_emails(held=True))
    _ready(page, f"{site}/app/mail/{held}")
    page.wait_for_selector("#rd-fraud")
    page.keyboard.press("e")
    page.locator(".toast", has_text="check it by phone first").wait_for()
    assert held not in loaded.done_ids()


def test_holding_e_down_marks_one_row_done(site, page, loaded):
    _ready(page, f"{site}/app/tasks")
    before = loaded.counts()["open_actions"]
    page.keyboard.press("j")
    for _ in range(4):  # the key repeating while held
        page.keyboard.down("e")
    page.keyboard.up("e")
    page.locator(".toast", has_text="Task done").wait_for()
    page.wait_for_timeout(500)
    assert loaded.counts()["open_actions"] == before - 1


def test_a_double_click_on_done_marks_one_row_and_touches_no_other(site, page, loaded):
    _ready(page, f"{site}/app/tasks")
    before = loaded.counts()["open_actions"]
    last = _rows(page).last.get_attribute("data-key")
    seen = []
    page.on("request", lambda request: seen.append(request.url) if request.method == "POST" and "/tasks/" in request.url else None)
    page.evaluate("""last => { window.lastGone = false;
        setInterval(() => { if (!document.querySelector(`#list .item[data-key="${last}"]`)) window.lastGone = true; }, 5); }""", last)
    _rows(page).first.hover()
    _rows(page).first.locator(".item-done").dblclick()
    page.wait_for_timeout(700)
    assert len(seen) == 1 and loaded.counts()["open_actions"] == before - 1
    assert not page.evaluate("window.lastGone"), "the last row blinked out"


def test_ticking_one_task_of_the_open_email_keeps_it_open(site, page, loaded):
    _ready(page, f"{site}/app")
    _rows(page).filter(has_text=HARBOR).first.click()
    page.wait_for_selector(f".rd-subject:has-text('{HARBOR}')")
    boxes = page.locator("#reader .task-check").all()
    assert len(boxes) >= 2
    address = page.url
    boxes[0].click()
    page.locator(".toast", has_text="Task done").wait_for()
    page.wait_for_timeout(400)
    assert page.url == address and page.locator(".rd-subject").inner_text() == HARBOR


# ---------- Rows and counts ----------


def test_a_done_that_fails_puts_the_row_back(site, page):
    _ready(page, f"{site}/app/tasks")
    page.route("**/api/tasks/**", lambda route: route.fulfill(status=500, body="{}"))
    count = _rows(page).count()
    key = _rows(page).nth(1).get_attribute("data-key")
    _rows(page).nth(1).hover()
    _rows(page).nth(1).locator(".item-done").click()
    page.locator(".toast").first.wait_for()
    page.wait_for_timeout(500)
    assert _rows(page).count() == count and _rows(page).nth(1).get_attribute("data-key") == key


def test_how_many_are_done_shows_on_the_first_visit_to_a_folder(site, page, loaded):
    loaded.set_done(loaded.list_emails(folder="important", held=False, limit=1)[0].id, True)
    _ready(page, f"{site}/app/folder/important")
    page.get_by_role("link", name="Done (1)").wait_for(timeout=3000)


def test_todays_count_shows_beside_it_on_every_page(site, page):
    _ready(page, f"{site}/app/tasks")
    count = page.locator('.rail-item[data-id="today"] .rail-count')
    page.wait_for_function("document.querySelector('.rail-item[data-id=today] .rail-count')?.textContent > 0")
    before = int(count.inner_text())
    page.keyboard.press("j")
    page.keyboard.press("e")
    page.locator(".toast", has_text="Task done").wait_for()
    page.wait_for_timeout(1500)
    assert int(count.inner_text()) in {before, before - 1}


def test_a_list_longer_than_the_rows_sent_counts_and_filters_all_of_it(site, page, loaded):
    _many(loaded, 260)
    total, high = loaded.count_emails(), loaded.quick_counts()["high"]
    assert total > 260 and high >= 26
    _ready(page, f"{site}/app/all")
    chip = lambda name: page.locator(f'#list .fchip[data-filter="{name}"] .fcount').inner_text().strip()  # noqa: E731
    assert (page.locator(".list-count").inner_text(), chip("all"), chip("high")) == (str(total), str(total), str(high))
    page.locator('#list .fchip[data-filter="high"]').click()
    page.wait_for_function(f"document.querySelectorAll('#list .item').length === {high}")
    assert page.locator(".list-count").inner_text() == f"{high} of {total}"
    page.locator('#list .fchip[data-filter="all"]').click()
    page.wait_for_function("document.querySelectorAll('#list .item').length === 200")
    last = loaded.list_emails(limit=1, offset=total - 1)[0]
    loaded.upsert_email(replace(last, subject="Oddment for the file"))
    page.fill("#list .list-search", "oddment")
    page.locator("#list .list-empty", has_text="Press Enter in the box to search all mail").wait_for()
    page.keyboard.press("Enter")
    page.wait_for_selector("#list .item:has-text('Oddment for the file')")


def test_where_the_open_email_stands_follows_the_list(site, page, loaded):
    keys = [email.id for email in loaded.list_emails(folder="important", order="score")]
    _ready(page, f"{site}/app/folder/important")
    _rows(page).nth(3).click()
    page.locator(".rd-pos", has_text=f"4 of {len(keys)}").wait_for()
    _rows(page).last.hover()
    _rows(page).last.locator(".item-done").click()
    page.locator(".rd-pos", has_text=f"4 of {len(keys) - 1}").wait_for()
    # A link to one email: its place in the list beside it shows once that list has loaded.
    page.goto(page.url)
    page.locator(".rd-pos", has_text=re.compile(r"\d+ of \d+")).wait_for()


def test_the_down_arrow_in_the_filter_box_chooses_the_first_row(site, page):
    _ready(page, f"{site}/app/folder/important")
    page.keyboard.press("/")
    page.keyboard.type("invoice")
    page.keyboard.press("ArrowDown")
    page.wait_for_selector("#list .item.is-sel")
    assert "is-sel" in _rows(page).first.get_attribute("class")


# ---------- Searching ----------


@pytest.mark.parametrize(("words", "said"), [("8400", "mention"), ("parking", "1 email mentions “parking”. Choose it to read it."),
                                             ("zebra", "No mail mentions “zebra”.")])
def test_a_search_says_how_many_it_found(site, page, words, said):
    page.set_viewport_size({"width": 1280, "height": 800})
    _ready(page, f"{site}/app/all")
    page.fill("#list .list-search", words)
    page.keyboard.press("Enter")
    page.locator("#reader", has_text=said).wait_for()
    if words == "8400":
        assert _rows(page).filter(has_text="$8,400.00").count()
    if words == "zebra":
        assert "Choose" not in page.locator("#reader").inner_text()


def test_enter_looks_in_all_mail_when_today_has_nothing_of_it(site, page):
    _ready(page, f"{site}/app")
    page.fill("#list .list-search", "parking")
    page.locator("#list .list-empty", has_text="Press Enter in the box to search all mail").wait_for()
    page.keyboard.press("Enter")
    page.wait_for_selector(f"#list .item:has-text('{PARKING}')")


def test_the_list_filter_finds_an_amount_typed_without_its_comma(site, page):
    _ready(page, f"{site}/app/folder/important")
    page.fill("#list .list-search", "8400")
    assert _rows(page).filter(has_text="$8,400.00").count()


def test_enter_in_the_palette_waits_for_the_search(site, page):
    _ready(page, f"{site}/app")
    page.keyboard.press("Control+k")
    page.keyboard.type("parking")
    page.keyboard.press("Enter")
    page.wait_for_selector(f".rd-subject:has-text('{PARKING}')")
    assert not page.locator("#chat").is_visible()


def test_the_palette_drops_what_the_words_before_found(site, page):
    _ready(page, f"{site}/app")
    page.keyboard.press("Control+k")
    page.keyboard.type("parking")
    found = page.locator(".pal-item", has_text=PARKING)
    found.wait_for()
    page.locator(".pal-input input").fill("z")
    found.wait_for(state="detached", timeout=3000)


def test_tab_stays_in_the_keyboard_shortcuts(site, page):
    _ready(page, f"{site}/app")
    page.keyboard.press("?")
    page.wait_for_selector("[role=dialog][aria-modal=true]")
    for _ in range(3):
        page.keyboard.press("Tab")
        assert page.evaluate("Boolean(document.activeElement.closest('[role=dialog]'))")


# ---------- Other pages ----------


def test_the_fraud_page_counts_cleared_mail_apart(site, page, loaded):
    counts = loaded.flagged_counts()
    held = next(email.id for email in loaded.list_emails(held=True))
    _ready(page, f"{site}/app/fraud")
    page.locator("#reader", has_text=f"{counts['held']} email").first.wait_for()
    _ready(page, f"{site}/app/mail/{held}")
    page.get_by_role("button", name="Not fraud").click()
    page.locator("dialog.sure button", has_text="OK").click()
    page.locator(".toast").first.wait_for()
    _ready(page, f"{site}/app/fraud")
    assert loaded.flagged_counts()["held"] == counts["held"] - 1 and loaded.flagged_counts()["cleared"] == counts["cleared"] + 1
    chip = page.locator("#list .fchip", has_text="Cleared")
    chip.click()
    assert _rows(page).count() == counts["cleared"] + 1
    loaded.save_fraud_check(held, level="high", score=90, signals=[], at="2026-09-22T12:00:00+00:00")
    page.reload()
    row = page.locator(f'#list .item[data-key="{held}"]')
    row.wait_for()
    assert row.locator(".tag").first.inner_text().strip().lower() == "cleared" and "Blocked" not in page.inner_text("body")


@pytest.mark.parametrize("width", [390, 900, 1440])
def test_a_new_users_first_steps_show_at_every_width(settings, store, browser, width):
    from controller_inbox import web
    from liveserver import serving

    with serving(web.create_app(settings, store)) as base, browser.new_context(viewport={"width": width, "height": 800}) as context:
        page = context.new_page()
        page.goto(f"{base}/app")
        page.wait_for_selector("body.ready")
        page.locator(".get-started:visible").wait_for()
        assert page.locator(".get-started:visible").count() == 1
        assert page.get_by_role("button", name=re.compile("sample", re.I)).locator("visible=true").count() == 1


def test_a_short_meeting_isnt_covered_by_the_next_one(site, page):
    def two(route):
        reply = route.fetch()
        data = reply.json()
        meeting = {"location": "", "organizer": "", "attendees": [], "all_day": False, "cancelled": False, "caution": False, "source": "demo",
                   "sender": "", **next(iter(data["meetings"]), {})}
        day = data["today"]
        data["meetings"] = [
            {**meeting, "id": "a", "subject": "Close standup", "start": f"{day}T14:00:00", "end": f"{day}T14:15:00"},
            {**meeting, "id": "b", "subject": "AP aging", "start": f"{day}T14:15:00", "end": f"{day}T15:00:00"},
        ]
        route.fulfill(response=reply, json=data)

    page.route("**/api/calendar?**", two)
    page.goto(f"{site}/app/calendar?view=week")
    page.locator(".cal-slot").nth(1).wait_for()
    first, second = (page.locator(".cal-slot").nth(n).bounding_box() for n in range(2))
    assert first["y"] + first["height"] <= second["y"] or first["x"] + first["width"] <= second["x"], (first, second)


@pytest.mark.parametrize("path", ["all", "folder/important", "folder/informational"])
def test_the_page_and_the_server_keep_the_same_mail_with_each_quick_filter(site, page, loaded, path):
    _ready(page, f"{site}/app/{path}")
    folder = path.partition("/")[2] or None
    drawn = page.evaluate("""() => Object.fromEntries([...document.querySelectorAll('#list .fchip[data-filter]')]
        .map((chip) => [chip.dataset.filter, Number(chip.querySelector('.fcount').textContent)]))""")
    counted = loaded.quick_counts(folder=folder, done=False if folder else None)
    assert drawn == {name: counted[name] for name in drawn} and len(drawn) >= 4


@pytest.mark.parametrize("width", [390, 900])
def test_new_mail_can_be_processed_from_a_narrow_window(site, page, width):
    page.set_viewport_size({"width": width, "height": 800})
    _ready(page, f"{site}/app/all")
    with page.expect_response(re.compile("/api/process")) as response:
        page.get_by_role("button", name="Process new mail").click()
    assert response.value.ok


def test_e_right_after_j_marks_the_email_moved_to(site, page, loaded):
    _ready(page, f"{site}/app/folder/informational")
    _rows(page).first.click()
    page.wait_for_selector("#reader .rd-subject")
    first, second = (_rows(page).nth(n).get_attribute("data-key") for n in range(2))
    page.keyboard.press("j")
    page.keyboard.press("e")
    page.locator(".toast", has_text="Marked done").wait_for()
    assert loaded.done_ids() == {second} and first != second


@pytest.mark.parametrize("path", ["app", "app/tasks"])
def test_ticking_the_last_task_keeps_a_reply_being_written(site, page, loaded, path):
    _ready(page, f"{site}/{path}")
    page.locator("#list .item:not(.is-locked)").nth(1).click()
    subject = page.locator(".rd-subject").inner_text()
    page.get_by_role("button", name="Draft reply").click()
    page.fill(".draft-text", "Numbers are on their way.")
    while page.locator("#reader .task-check[aria-checked=false]").count():
        page.locator("#reader .task-check[aria-checked=false]").first.click()
        page.wait_for_timeout(500)
    assert page.locator(".rd-subject").inner_text() == subject
    assert page.input_value(".draft-text") == "Numbers are on their way."


@pytest.mark.parametrize("gap", [0, 250])
def test_the_second_click_of_a_double_click_never_marks_the_next_row(site, page, loaded, gap):
    _ready(page, f"{site}/app/tasks")
    before = loaded.counts()["open_actions"]
    _rows(page).first.hover()
    box = _rows(page).first.locator(".item-done").bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down(click_count=1)
    page.mouse.up(click_count=1)
    page.wait_for_timeout(gap)
    page.mouse.down(click_count=2)
    page.mouse.up(click_count=2)
    page.wait_for_timeout(700)
    assert loaded.counts()["open_actions"] == before - 1


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_filter_just_clicked_can_be_read_under_the_mouse(site, browser, scheme):
    with browser.new_context(color_scheme=scheme) as context:
        page = context.new_page()
        _ready(page, f"{site}/app/all")
        chip = page.locator('#list .fchip[data-filter="high"]')
        chip.click()
        page.wait_for_timeout(400)
        colors = "el => { const s = getComputedStyle(el); return [s.color, s.backgroundColor].map((c) => c.match(/\\d+/g).slice(0, 3).map(Number)); }"
        text, back = page.locator('#list .fchip[data-filter="high"]').evaluate(colors)
        assert sum(abs(a - b) for a, b in zip(text, back)) > 300, (text, back)


# ---------- The top bar, and how a day is written ----------


@pytest.mark.parametrize("width", [1040, 1000, 980, 960, 940])
def test_opening_an_email_keeps_the_top_bars_buttons_in_the_window(site, browser, width):
    """The way back to the list came into the bar once it had been fitted, and pushed "Ask CloseDesk" off its edge."""
    page = browser.new_page(viewport={"width": width, "height": 700})
    _ready(page, f"{site}/app/all")
    _rows(page).first.click()
    page.wait_for_selector(".rd-subject")
    page.locator(".top-back").wait_for()
    ask = page.locator(".top-tools [data-cmd='chat']").bounding_box()
    assert ask["x"] + ask["width"] <= width
    page.close()


def test_a_due_date_is_written_as_a_day_in_the_list_and_the_email(site, page):
    """The list and the email said "Due 2026-10-01" where Today and Bills to pay say "Thu Oct 1"."""
    _ready(page, f"{site}/app/all")
    row = _rows(page).filter(has_text="Harbor Packaging").first
    assert "Due Thu Oct 1" in row.inner_text() and "2026-10-01" not in row.inner_text()
    row.click()
    page.wait_for_selector(".rd-subject")
    facts = page.locator("#reader").inner_text()
    assert "Thu Oct 1" in facts and "2026-10-01" not in facts


def test_enter_that_searches_all_mail_leaves_the_keyboard_on_the_results(site, page):
    """The results have their own filter box: focus was lost with the one Enter was pressed in."""
    _ready(page, f"{site}/app/all")
    page.fill(".list-search", "invoice")
    page.keyboard.press("Enter")
    page.wait_for_url("**/app/all?q=invoice")
    page.wait_for_function("() => document.activeElement?.matches('.list-pane .items')")
    page.keyboard.press("Enter")
    page.wait_for_url("**/app/mail/**")


def test_processing_new_mail_from_the_keys_gives_them_back_to_the_button(site, page):
    """The button is off while it runs, which dropped the focus, and it never came back."""
    _ready(page, f"{site}/app/all")
    button = page.locator("#process-btn")
    button.focus()
    page.keyboard.press("Enter")
    page.locator(".toast", has_text="Processing new mail").wait_for()
    page.wait_for_function("() => !document.querySelector('#process-btn').disabled && document.activeElement?.id === 'process-btn'")
