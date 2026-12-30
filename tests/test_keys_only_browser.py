"""Used with the keyboard alone: a button that closes or clears what it is in leaves the keys somewhere, and a page
with nothing to show offers a way on that can work. Skipped without Playwright's Chromium."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright")

from controller_inbox import folder_mail, web  # noqa: E402
from liveserver import serving  # noqa: E402

PHONE = {"width": 390, "height": 844}
WIDE = {"width": 1280, "height": 900}

HAS_KEYS = "document.activeElement !== document.body && document.activeElement.getClientRects().length > 0"


def _press(page, target):
    target.focus()
    page.keyboard.press("Enter")


# Pages with nothing to show ----------------------------------------------------------------------------------


@pytest.mark.parametrize("size", [WIDE, PHONE], ids=["wide", "phone"])
@pytest.mark.parametrize("path", ["/app/mail/nope", "/app/mail/nope/file/1", "/app/trace/nope", "/app/vendor/nobody"])
def test_a_page_for_what_isnt_there_goes_back_to_the_list_not_try_again(site, page, path, size):
    page.set_viewport_size(size)
    page.goto(f"{site}{path}")
    back = page.locator("#reader").get_by_role("button", name="Back to the list")
    back.wait_for()
    assert page.locator("#reader button", has_text="Try again").count() == 0
    _press(page, back)
    page.wait_for_function("location.pathname === '/app'")
    page.locator("#list .item").first.wait_for()
    page.wait_for_function(HAS_KEYS)


def test_a_digest_for_a_day_that_has_none_leads_to_the_latest_one(site, page):
    page.goto(f"{site}/app/digest?date=2001-01-01")
    latest = page.locator("#reader").get_by_role("button", name="Show the latest digest")
    latest.wait_for()
    assert page.locator("#reader button", has_text="Try again").count() == 0
    _press(page, latest)
    page.wait_for_function("location.pathname === '/app/digest' && !location.search")
    page.locator("#reader .page-title").wait_for()
    page.wait_for_function(HAS_KEYS)


@pytest.mark.parametrize("path, api", [("/app/vendor/northwind", "**/api/vendor/**"), ("/app/month-end", "**/api/month-end*")])
def test_a_vendor_or_month_end_page_that_didnt_load_offers_to_try_again(site, page, path, api):
    page.route(api, lambda route: route.abort())
    page.goto(f"{site}{path}")
    again = page.locator("#reader button", has_text="Try again")
    again.wait_for()
    page.unroute(api)
    with page.expect_response(api):
        again.click()


# Buttons that take away what they are in ---------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/app", "/app/all", "/app/tasks", "/app/fraud"])
def test_the_all_filter_keeps_the_keys(site, page, path):
    page.goto(f"{site}{path}")
    every = page.locator('#list button.fchip[data-filter="all"]')
    every.wait_for()
    _press(page, every)
    page.wait_for_timeout(300)
    assert page.evaluate("document.activeElement.dataset.filter") == "all"
    other = page.locator('#list button.fchip[data-filter]:not([data-filter="all"]):visible').first
    _press(page, other)
    _press(page, every)
    page.wait_for_timeout(300)
    assert page.evaluate("document.activeElement.dataset.filter") == "all"


@pytest.mark.parametrize("size", [WIDE, PHONE], ids=["wide", "phone"])
@pytest.mark.parametrize("path", ["/app/settings", "/app/month-end", "/app/calendar", "/app/digest"])
def test_the_back_arrow_leaves_the_keys_on_the_list(site, page, path, size):
    page.set_viewport_size(size)
    page.goto(f"{site}{path}")
    back = page.locator(".top-back")
    back.wait_for()
    _press(page, back)
    page.locator("#list .item").first.wait_for()
    page.wait_for_function(HAS_KEYS)


@pytest.mark.parametrize("size", [WIDE, PHONE], ids=["wide", "phone"])
def test_closing_the_chat_with_its_button_gives_the_keys_to_the_button_that_opens_it(site, page, size):
    page.set_viewport_size(size)
    page.goto(f"{site}/app/all")
    page.locator("#list .item").first.wait_for()
    _press(page, page.locator("#chat-btn"))
    _press(page, page.get_by_role("button", name="Close Ask CloseDesk"))
    page.wait_for_selector("#chat", state="hidden")
    assert page.evaluate("document.activeElement.id") == "chat-btn"


def test_closing_a_reply_draft_gives_the_keys_back_to_draft_reply(site, page):
    page.goto(f"{site}/app/mail/demo-pbc")
    start = page.locator("#reader").get_by_role("button", name="Draft reply").first
    _press(page, start)
    _press(page, page.get_by_role("button", name="Close the draft"))
    page.wait_for_selector(".draft", state="detached")
    assert page.evaluate("document.activeElement.textContent.trim()") == "Draft reply"


# An empty mailbox ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/app/folder/important", "/app/folder/informational", "/app/folder/reference", "/app/all"])
def test_a_list_of_an_empty_mailbox_says_how_to_bring_mail_in(settings, store, page, path):
    page.set_viewport_size(WIDE)
    with serving(web.create_app(settings, store)) as base:
        page.goto(f"{base}{path}")
        said = page.locator("#list .list-empty")
        said.wait_for()
        assert "No mail yet" in said.inner_text()
        page.locator("#reader").get_by_role("button", name="Process new mail").wait_for()


@pytest.mark.parametrize(
    "size, path, where",
    [(WIDE, "/app", "#reader"), (WIDE, "/app/all", "#reader"), (PHONE, "/app", "#list"), (PHONE, "/app/all", "#list"), (WIDE, "/app/month-end", "#reader"), (PHONE, "/app/month-end", "#reader")],
    ids=["today", "all-mail", "today-phone", "all-mail-phone", "month-end", "month-end-phone"],
)
def test_the_buttons_for_a_file_that_couldnt_be_read_work_on_an_empty_mailbox(settings, store, page, monkeypatch, size, path, where):
    settings.ensure_data_dir()
    (settings.inbox_incoming / "broken.msg").write_bytes(b"this is not an Outlook file")
    folder_mail.ingest_folder(store, settings, report={})
    assert store.counts()["emails"] == 0
    opened = []
    monkeypatch.setattr(web, "open_file", opened.append)
    page.set_viewport_size(size)
    with serving(web.create_app(settings, store)) as base:
        page.goto(f"{base}{path}")
        card = page.locator(f"{where} .not-read")
        with page.expect_response("**/files-not-read/open"):
            card.get_by_role("button", name="Open the folder").click()
        with page.expect_response("**/drop-folder/open"):
            page.locator(where).get_by_role("button", name="Open the drop folder").click()
        assert opened == [settings.inbox_failed, settings.inbox_incoming]
        card.get_by_role("button", name="Take off Today").click()
        card.wait_for(state="detached")
