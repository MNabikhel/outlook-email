"""Lists of hundreds of emails in a real browser: where they stand after a click or Back, and how the keys move."""

from dataclasses import replace

import pytest

from controller_inbox.models import ActionItem, ActionStatus, DocumentType, Importance

HARBOR = "Invoice attached — Harbor Packaging"
TOP = "document.querySelector('.list-body').scrollTop"


def _ready(page, url):
    page.goto(url)
    page.wait_for_selector("body.ready")
    page.wait_for_selector("#list .item")


def _many(store, count, *, tasks=0, **changes):
    email = store.get_email(next(e.id for e in store.list_emails(limit=200) if e.subject == HARBOR))
    for n in range(count):
        actions = [ActionItem(id=f"t-{n}-{k}", email_id=f"copy-{n:03}", title=f"Packing task {n:03}.{k}", detail="", due_date=None,
                              priority=Importance.MEDIUM, status=ActionStatus.OPEN, source="body", created_at="2026-09-22T09:00:00") for k in range(tasks)]
        store.upsert_email(replace(email, id=f"copy-{n:03}", internet_message_id=f"<copy-{n}@x>", subject=f"Packing note {n:03}", actions=actions, attachments=[],
                                   category=DocumentType.NOTIFICATION, importance=Importance.MEDIUM, importance_score=30, flags=[], folder="informational", **changes))


def _selected(page):
    return page.locator("#list .item.is-sel .item-subj").inner_text()


def _row(page, n):
    return page.locator("#list .item:not(.leaving)").nth(n)


@pytest.mark.parametrize("path", ["/app/tasks", "/app/folder/informational"])
def test_done_on_a_row_further_down_leaves_the_list_there(site, page, loaded, path):
    _many(loaded, 60, tasks=1)
    _ready(page, f"{site}{path}")
    row = _row(page, 40)
    row.scroll_into_view_if_needed()
    page.wait_for_timeout(100)
    before, following = page.evaluate(TOP), _row(page, 41).locator(".item-subj").inner_text()
    assert before > 500
    row.hover()
    row.locator(".item-done").click()
    page.locator(".toast", has_text="done").wait_for()
    page.wait_for_timeout(400)
    assert abs(page.evaluate(TOP) - before) < 200
    assert _selected(page) == following


def test_the_list_keeps_up_with_a_key_held_down(site, page, loaded):
    _many(loaded, 90)
    _ready(page, f"{site}/app/all")
    page.focus("#list .items")
    page.keyboard.down("ArrowDown")
    for _ in range(60):
        page.keyboard.down("ArrowDown")  # the key repeating
    page.keyboard.up("ArrowDown")
    place = page.evaluate(
        "() => { const b = document.querySelector('.list-body').getBoundingClientRect(), r = document.querySelector('.item.is-sel').getBoundingClientRect(); return [r.top - b.top, b.bottom - r.bottom]; }"
    )
    assert min(place) >= -1, "the chosen row is in sight"


def test_back_shows_a_list_as_it_was_left(site, page, loaded):
    _many(loaded, 90)
    _ready(page, f"{site}/app/all")
    page.fill("#list .list-search", "packing")
    for _ in range(45):
        page.keyboard.press("ArrowDown")
    chosen, top = _selected(page), page.evaluate(TOP)
    assert top > 1000
    page.keyboard.press("g")
    page.keyboard.press("k")
    page.wait_for_selector("#list h1:has-text('Tasks')")
    page.go_back()
    page.wait_for_selector("#list h1:has-text('All mail')")
    page.wait_for_selector("#list .item.is-sel")
    assert _selected(page) == chosen and abs(page.evaluate(TOP) - top) < 5
    assert page.input_value("#list .list-search") == "packing"
    # The menu still opens it at its top.
    page.keyboard.press("Escape")
    page.click("#rail-nav a[href='/app/tasks']")
    page.wait_for_selector("#list h1:has-text('Tasks')")
    page.click("#rail-nav a[href='/app/all']")
    page.wait_for_selector("#list h1:has-text('All mail')")
    page.wait_for_selector("#list .item")
    assert page.evaluate(TOP) == 0 and page.locator("#list .item.is-sel").count() == 0


def test_a_long_task_list_is_drawn_in_parts_that_the_keys_reach(site, page, loaded):
    _many(loaded, 300, tasks=2)
    _ready(page, f"{site}/app/tasks")
    total = loaded.counts()["open_actions"]
    rows = page.locator("#list .item")
    assert total > 600 and rows.count() == 500
    assert page.locator("#list .list-count").inner_text() == str(total)
    page.fill("#list .list-search", "299.1")
    assert rows.count() == 1, "the filter looks at all of them"
    page.fill("#list .list-search", "")
    page.evaluate("document.querySelector('#list .list-search').blur()")
    _row(page, 498).click()
    page.wait_for_selector(".rd-subject")
    page.keyboard.press("Escape")
    page.keyboard.press("j")
    page.keyboard.press("j")
    assert rows.count() == total and rows.nth(500).evaluate("li => li.classList.contains('is-sel')")
    spent = page.evaluate(
        """() => { const t = performance.now(); for (let n = 0; n < 20; n += 1) document.dispatchEvent(new KeyboardEvent('keydown', { key: 'j', bubbles: true })); return performance.now() - t; }"""
    )
    assert spent < 2000, "20 keys"


def test_at_the_last_row_sent_the_keys_ask_for_the_next(site, page, loaded):
    _many(loaded, 230)
    _ready(page, f"{site}/app/all")
    rows = page.locator("#list .item")
    assert rows.count() == 200
    page.keyboard.press("k")  # nothing chosen: the last one
    page.keyboard.press("j")
    page.wait_for_function("document.querySelectorAll('#list .item').length > 200")
    page.keyboard.press("j")
    assert rows.nth(200).evaluate("li => li.classList.contains('is-sel')")


def test_tab_goes_from_the_list_to_the_open_email(site, page, loaded):
    _many(loaded, 60)
    _ready(page, f"{site}/app/all")
    page.focus("#list .items")
    page.keyboard.press("j")
    page.keyboard.press("Enter")
    page.wait_for_selector(".rd-subject")
    page.focus("#list .items")
    for presses in range(1, 8):
        page.keyboard.press("Tab")
        if page.evaluate("document.querySelector('#reader').contains(document.activeElement)"):
            break
    assert presses <= 3


@pytest.mark.parametrize("path, pane", [("/app/folder/important", "list"), ("/app/settings", "reader")])
def test_the_skip_link_moves_the_keys_past_the_menu(site, page, path, pane):
    page.goto(f"{site}{path}")
    page.wait_for_selector("body.ready")
    page.keyboard.press("Tab")
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.id") == pane


# ---------- Searching ----------


def test_a_filter_finds_a_name_typed_without_its_accents_or_curly_quote(site, page, loaded):
    _many(loaded, 1)
    email = loaded.get_email("copy-000")
    loaded.upsert_email(replace(email, id="zoe", internet_message_id="<zoe@x>", subject="Zoë’s change  order", sender_name="Łukasz Müller"))
    _ready(page, f"{site}/app/all")
    for typed in ("muller", "Zoe's", "lukasz MÜLLER", '"change order"', '"order change" zoe'):
        page.fill("#list .list-search", typed)
        assert page.locator("#list .item").count() == (0 if "order change" in typed else 1), typed
    page.keyboard.press("Control+k")
    page.keyboard.type("lukasz muller")
    page.locator(".pal-item", has_text="change order").first.wait_for()


# ---------- A long conversation ----------


def test_a_long_conversation_shows_the_emails_around_this_one_and_the_rest_when_asked(site, page, loaded):
    _many(loaded, 14, conversation_id="long-one")
    page.goto(f"{site}/app/mail/copy-006")
    page.wait_for_selector("body.ready")
    related = page.locator("#rd-related .rel-thread .rel-row")
    page.wait_for_selector("#rd-related .rel-row.here")
    body, card = page.locator(".rd-body-sec").bounding_box(), page.locator("#rd-related").bounding_box()
    assert body["y"] < card["y"], "the email's own words come first"
    assert related.count() < 9 and page.locator("#rd-related .rel-row.here").count() == 1
    page.click("#rd-related button:has-text('Show all')")
    assert related.count() >= 14 and page.locator("#rd-related button:has-text('Show all')").count() == 0


def test_back_from_a_related_email_or_a_file_is_where_the_email_was_being_read(site, page, loaded):
    page.set_viewport_size({"width": 1280, "height": 520})
    _ready(page, f"{site}/app/mail/demo-inv-10482?in=all")
    page.click(".file-more summary")
    for link, there in (('#rd-related a[href="/app/mail/demo-inv-10482-dup"]', '.rd[data-email="demo-inv-10482-dup"]'), (".file-actions a:has-text('Text')", ".doc-text, .rd-file, [role=tab]")):
        page.wait_for_selector('.rd[data-email="demo-inv-10482"]')
        page.locator(link).first.scroll_into_view_if_needed()
        page.wait_for_timeout(100)
        read_at = page.evaluate("document.querySelector('#reader').scrollTop")
        assert read_at > 100
        page.locator(link).first.click()
        page.wait_for_selector(there)
        page.go_back()
        page.wait_for_selector('.rd[data-email="demo-inv-10482"]')
        page.wait_for_timeout(150)
        assert abs(page.evaluate("document.querySelector('#reader').scrollTop") - read_at) < 3, link
