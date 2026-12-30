"""Reading by keyboard in the workspace, in a real browser: scrolling the open email, going to a page and back from a
file, and the keys for a reply and a file."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright")

from test_workspace_lists_browser import _ready  # noqa: E402

pytestmark = pytest.mark.browser

TOPS = "() => [document.querySelector('#reader').scrollTop, document.querySelector('.list-body').scrollTop]"
READING = "() => document.querySelector('#reader').scrollTop > 100"
AT_THE_TOP = "() => document.querySelector('#reader').scrollTop === 0"


def _open_by_keys(page, site, times: int = 2) -> None:
    page.set_viewport_size({"width": 1366, "height": 500})
    _ready(page, f"{site}/app")
    for _ in range(times):
        page.keyboard.press("j")
    page.keyboard.press("Enter")
    page.wait_for_selector(".rd-subject")


# ---------- Reading on ----------


@pytest.mark.parametrize("on, back", [("PageDown", "PageUp"), ("Space", "Shift+Space")])
def test_the_page_keys_scroll_the_open_email_not_the_list(site, page, on, back):
    _open_by_keys(page, site)
    page.keyboard.press(on)
    page.wait_for_function(READING, timeout=5000)
    assert page.evaluate(TOPS)[1] == 0
    page.keyboard.press(back)
    page.wait_for_function(AT_THE_TOP, timeout=5000)


def test_the_page_keys_scroll_an_email_opened_by_its_address(site, page):
    """The keys were nowhere on the page."""
    page.set_viewport_size({"width": 1366, "height": 500})
    _ready(page, f"{site}/app/mail/demo-inv-10482-dup?in=today")
    page.wait_for_selector(".rd-subject")
    page.keyboard.press("PageDown")
    page.wait_for_function(READING, timeout=5000)


def test_with_no_email_open_the_page_keys_scroll_the_list(site, page):
    page.set_viewport_size({"width": 1366, "height": 500})
    _ready(page, f"{site}/app")
    page.keyboard.press("j")
    page.keyboard.press("PageDown")
    page.wait_for_function("() => document.querySelector('.list-body').scrollTop > 100", timeout=5000)


def test_space_still_presses_a_button_and_types_in_a_field(site, page):
    _open_by_keys(page, site)
    page.locator("#list .fchip", has_text="Due today").focus()
    page.keyboard.press("Space")
    page.locator("#list .fchip.on", has_text="Due today").wait_for()
    page.locator(".list-search").focus()
    page.keyboard.type("a b")
    assert page.locator(".list-search").input_value() == "a b"
    assert page.evaluate(TOPS)[0] == 0


# ---------- Going to a page ----------

ON_THE_TITLE = "title => document.activeElement.matches('h1, h2') && document.activeElement.textContent.includes(title)"
PAGES = [("m", "September"), ("e", "Month-end"), ("s", "Settings"), ("d", "No digest yet")]


@pytest.mark.parametrize("key, title", PAGES)
@pytest.mark.parametrize("start", ["list", "nowhere", "side bar"])
def test_going_to_a_page_by_keys_puts_them_on_its_title(site, page, key, title, start):
    """They were nowhere: Tab went through the whole side bar first, and Page Down did nothing."""
    _ready(page, f"{site}/app")
    if start == "list":
        page.keyboard.press("j")
    elif start == "side bar":
        page.locator("#rail .rail-item", has_text="Tasks").focus()
    page.keyboard.press("g")
    page.keyboard.press(key)
    page.wait_for_function(ON_THE_TITLE, arg=title, timeout=5000)


def test_the_page_already_open_and_the_next_one_get_the_keys_too(site, page):
    page.goto(f"{site}/app/settings")
    page.wait_for_selector("body.ready .page-title")
    for key, title in [("s", "Settings"), ("e", "Month-end"), ("e", "Month-end"), ("s", "Settings")]:
        page.keyboard.press("g")
        page.keyboard.press(key)
        page.wait_for_function(ON_THE_TITLE, arg=title, timeout=5000)


def test_month_end_from_the_search_box_or_the_side_bar_puts_the_keys_on_its_title(site, page):
    _ready(page, f"{site}/app")
    page.keyboard.press("j")
    page.keyboard.press("Control+k")
    page.keyboard.type("month-end")
    page.locator(".pal-item", has_text="Month-end").first.wait_for()
    page.keyboard.press("Enter")
    page.wait_for_function(ON_THE_TITLE, arg="Month-end", timeout=5000)
    page.locator("#rail .rail-item", has_text="Settings").focus()
    page.keyboard.press("Enter")
    page.wait_for_function(ON_THE_TITLE, arg="Settings", timeout=5000)


def test_the_skip_link_says_what_it_skips_to(site, page):
    _ready(page, f"{site}/app")
    assert page.locator(".skip").text_content() == "Skip to the mail list"
    page.keyboard.press("g")
    page.keyboard.press("e")
    page.wait_for_selector(".page-title")
    assert page.locator(".skip").text_content() == "Skip to the page"
    page.locator(".skip").focus()
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.id") == "reader"


# ---------- Back from a file ----------

FILE_URL = "**/app/mail/demo-inv-10482/file/1*"
BACK = {"the bar's link": ".file-view .rd-bar a", "the subject": ".file-view .rd-from a", "the arrow": ".top-back"}


@pytest.mark.parametrize("way", BACK)
def test_back_from_a_file_goes_to_where_the_email_was_being_read(site, page, way):
    page.set_viewport_size({"width": 1366, "height": 500})
    _ready(page, f"{site}/app/mail/demo-inv-10482?in=today")
    page.locator("a.file-thumb").first.scroll_into_view_if_needed()
    was = page.evaluate(TOPS)[0]
    assert was > 100
    page.locator("a.file-thumb").first.click()
    page.wait_for_url(FILE_URL)
    page.locator(BACK[way]).first.click()
    page.wait_for_selector("#rd-tasks, .rd-tasks")
    page.wait_for_function("was => Math.abs(document.querySelector('#reader').scrollTop - was) < 3", arg=was, timeout=5000)
    assert "/file/" not in page.url


@pytest.mark.parametrize("way", BACK)
def test_back_from_a_file_opened_by_its_address_shows_its_email(site, page, way):
    page.goto(f"{site}/app/mail/demo-inv-10482/file/1?tab=text")
    page.wait_for_selector(".file-view .text-view")
    page.locator(BACK[way]).first.click()
    page.wait_for_url(lambda url: "/app/mail/demo-inv-10482" in url and "/file/" not in url)
    page.wait_for_selector(".rd-tasks")


# ---------- A reply and a file by one key ----------


@pytest.mark.parametrize("size", ["normal", "larger"])
def test_the_draft_opens_with_its_top_in_sight_in_a_small_window(site, page, size):
    """At 200% zoom its first lines and its close button were behind the button bar."""
    page.set_viewport_size({"width": 683, "height": 384})
    page.goto(f"{site}/app/mail/demo-inv-10482-dup?in=today")
    page.wait_for_selector("body.ready .rd-subject")
    if size == "larger":
        page.evaluate("document.documentElement.dataset.textSize = 'larger'")
    page.get_by_role("button", name="Draft reply", exact=True).click()
    page.wait_for_function("() => document.querySelector('.draft-text')?.value")
    page.wait_for_timeout(900)  # a smooth scroll
    top, bottom, bar = page.evaluate("() => { const draft = document.querySelector('.draft').getBoundingClientRect(); return [draft.top, draft.bottom, document.querySelector('.rd-bar').getBoundingClientRect().bottom]; }")
    # Right under the bar, or lower where all of it is in the window with its buttons (six lines, in a low window).
    assert bar <= top and (top < bar + 60 or bottom <= 385)


def _toast(page, words: str) -> None:
    page.locator(".toast", has_text=words).first.wait_for()


def test_r_drafts_a_reply_and_typing_r_or_f_in_it_only_types(site, page):
    _open_by_keys(page, site)
    at = page.url
    page.keyboard.press("r")
    page.wait_for_function("() => document.activeElement.matches('.draft-text') && document.activeElement.value")
    page.keyboard.type("rf")
    assert page.locator(".draft-text").input_value().startswith("rf") and page.url == at
    page.locator(".list-search").focus()
    page.keyboard.type("rf")
    assert page.locator(".list-search").input_value() == "rf" and page.url == at


def test_f_opens_the_first_file_and_esc_comes_back_to_it(site, page):
    _open_by_keys(page, site)
    at = page.url
    page.keyboard.press("f")
    page.wait_for_url("**/file/1*")
    page.wait_for_selector(".file-view")
    page.wait_for_function("() => document.querySelector('.file-view').contains(document.activeElement)")
    page.keyboard.press("Escape")
    page.wait_for_url(at)
    page.wait_for_function("() => document.activeElement.closest('.file')")


def test_r_from_a_file_goes_back_to_its_email_and_drafts(site, page):
    page.goto(f"{site}/app/mail/demo-inv-10482/file/1?tab=text")
    page.wait_for_selector(".file-view .text-view")
    page.keyboard.press("r")
    page.wait_for_selector(".draft-text")
    assert "/file/" not in page.url


def test_held_mail_gets_the_phone_advice_by_r_as_by_its_button_and_no_file_by_f(site, page, loaded):
    held = "demo-bec-wire"
    page.goto(f"{site}/app/mail/{held}?in=today")
    page.wait_for_selector("body.ready .rd-subject")
    page.keyboard.press("f")
    _toast(page, "check it by phone first")
    assert "/file/" not in page.url
    page.get_by_role("button", name="Draft reply", exact=True).click()
    page.wait_for_function("() => document.querySelector('.draft.safety .draft-text')?.value")
    by_button = page.locator(".draft-text").input_value()
    page.get_by_role("button", name="Close the draft").click()
    page.locator(".draft").wait_for(state="detached")
    page.locator("body").evaluate("() => document.activeElement.blur()")
    page.keyboard.press("r")
    page.wait_for_function("() => document.querySelector('.draft.safety .draft-text')?.value")
    assert page.locator(".draft-text").input_value() == by_button and "phone" in by_button


def test_r_and_f_say_why_nothing_happens(site, page):
    _ready(page, f"{site}/app")
    page.keyboard.press("j")
    page.keyboard.press("r")
    _toast(page, "Open the email first, then press r")
    page.keyboard.press("f")
    _toast(page, "Open the email first, then press f")
    page.goto(f"{site}/app/mail/demo-pbc?in=today")
    page.wait_for_selector("body.ready .rd-subject")
    page.keyboard.press("f")
    _toast(page, "This email has no files.")


# ---------- The page stays where it was ----------


@pytest.mark.parametrize("width, height", [(683, 384), (1366, 768)])
def test_changing_the_text_size_keeps_the_choice_in_sight(site, page, width, height):
    """The rest of Settings grew above it, so another section was on the screen."""
    page.set_viewport_size({"width": width, "height": height})
    page.goto(f"{site}/app/settings#set-appearance")
    page.wait_for_selector("body.ready #set-appearance-text-larger")
    page.wait_for_timeout(500)
    top = "id => document.getElementById(id).getBoundingClientRect().top"
    for size in ("larger", "normal", "large"):
        button = f"set-appearance-text-{size}"
        page.locator(f"#{button}").scroll_into_view_if_needed()
        was = page.evaluate(top, button)
        page.locator(f"#{button}").click()
        page.wait_for_selector(f"#{button}[aria-pressed=true]")
        page.wait_for_timeout(500)
        assert abs(page.evaluate(top, button) - was) < 40, size


@pytest.mark.parametrize("opened_by", [".file-thumb", ".file-actions > a[data-nav]"])
def test_esc_from_a_file_puts_the_keys_on_what_opened_it_in_sight(site, page, opened_by):
    """They went to the button under the picture, which could be below the screen."""
    page.set_viewport_size({"width": 1366, "height": 768})
    _ready(page, f"{site}/app/mail/demo-remittance?in=today")
    link = page.locator(opened_by).first
    link.focus()
    page.keyboard.press("Enter")
    page.wait_for_selector(".file-view")
    page.keyboard.press("Escape")
    page.wait_for_function("opened => document.activeElement.matches(opened)", arg=opened_by, timeout=5000)
    page.wait_for_timeout(300)
    top, bottom = page.evaluate("() => { const box = document.activeElement.getBoundingClientRect(); return [box.top, box.bottom]; }")
    assert top >= 90 and bottom <= 768


def test_esc_from_a_file_opened_by_f_far_down_an_email_shows_where_the_keys_are(site, page):
    page.set_viewport_size({"width": 1366, "height": 500})
    _ready(page, f"{site}/app/mail/demo-inv-10482-dup?in=today")
    page.wait_for_selector(".file-thumb")
    page.keyboard.press("f")
    page.wait_for_selector(".file-view")
    page.keyboard.press("Escape")
    page.wait_for_function("() => document.activeElement.matches('.file-thumb')", timeout=5000)
    assert page.evaluate("() => document.activeElement.getBoundingClientRect().bottom") <= 500


# ---------- r and f before the email has opened ----------


@pytest.mark.parametrize("first", [["j", "Enter"], ["j", "Enter", "j"]])
def test_r_pressed_while_the_email_opens_waits_for_it_and_the_words_go_into_the_reply(site, page, loaded, first):
    """Nothing happened, and what was typed next were the list's keys: the e of "Please" marked an email done."""
    _ready(page, f"{site}/app/folder/informational")
    page.route("**/api/mail/*", lambda route: (page.wait_for_timeout(400), route.continue_()))
    for key in first:
        page.keyboard.press(key)
    page.keyboard.press("r")
    page.keyboard.type("Please send", delay=60)
    page.wait_for_function("() => document.querySelector('.draft-text')?.value.includes('Please send')", timeout=8000)
    page.wait_for_timeout(300)
    assert not loaded.done_ids() and page.evaluate("document.activeElement.className") == "draft-text"


def test_f_pressed_while_the_email_opens_opens_its_file(site, page):
    _ready(page, f"{site}/app")
    page.locator('#list .item a[href*="demo-inv-10482-dup"]').first.wait_for()
    rows = page.locator("#list .item .item-main").evaluate_all("all => all.map((a) => a.getAttribute('href'))")
    for _ in range(next(n for n, address in enumerate(rows) if "demo-inv-10482-dup" in address) + 1):
        page.keyboard.press("j")
    page.keyboard.press("Enter")
    page.keyboard.press("f")
    page.wait_for_selector(".file-view", timeout=8000)


def test_what_r_waited_for_is_dropped_when_the_email_is_closed(site, page, loaded):
    _ready(page, f"{site}/app/folder/informational")
    page.route("**/api/mail/*", lambda route: (page.wait_for_timeout(500), route.continue_()))
    for key in ("j", "Enter", "r", "Escape"):
        page.keyboard.press(key)
    page.keyboard.press("j")
    page.wait_for_timeout(900)
    assert page.locator(".draft").count() == 0 and page.locator("#list .is-sel").count() == 1
