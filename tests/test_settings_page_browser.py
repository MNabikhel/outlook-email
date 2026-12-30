"""The workspace's Settings page, in a real browser: a link to one of its sections lands there, choices typed and not
saved stay, what a check found stays, and the keyboard keeps its place. Classic Outlook is faked. Skipped without
Playwright's Chromium."""

from __future__ import annotations

import json
import threading
from contextlib import contextmanager

import pytest

pytest.importorskip("playwright")

from controller_inbox import graph, outlook_desktop, outlook_sync, web  # noqa: E402
from controller_inbox.outlook_desktop import FolderInfo  # noqa: E402
from liveserver import serving  # noqa: E402

FOLDERS = ("Inbox", "Inbox/AP", "Archive", "Deleted Items")
CARD = ".src-card.on"


class _Outlook:
    """An empty classic Outlook with a few folders."""

    def folders(self):
        return [FolderInfo(path, "store", path, path.count("/") + 1, path == "Inbox", path == "Deleted Items") for path in FOLDERS]

    def account(self):
        return "me@ourco.com"

    def scan(self, path, since):
        return []

    def meetings(self, *_args, **_kwargs):
        return []


@pytest.fixture
def outlook(monkeypatch):
    @contextmanager
    def connect(**_kwargs):
        yield _Outlook()

    monkeypatch.setattr(outlook_desktop, "available", lambda: "")
    monkeypatch.setattr(outlook_desktop, "connect", connect)


@pytest.fixture
def connected(outlook, store):
    outlook_sync.connect(store, calendar=False)
    return store


def _settings(page, base: str) -> None:
    page.set_viewport_size({"width": 1280, "height": 720})
    page.goto(f"{base}/app/settings")
    page.wait_for_selector("#set-tz")


def _advanced(page, base: str) -> None:
    _settings(page, base)
    page.click("#set-outlook-more > summary")
    page.click("#set-outlook-more button:has-text('Check Outlook')")
    page.wait_for_selector("[data-status='outlook-more'].ok")


def _in_view(page, section: str) -> None:
    page.wait_for_function(
        "(id) => { const el = document.getElementById(id); if (!el) return false;"
        " const pane = document.querySelector('#reader'); const box = el.getBoundingClientRect(), view = pane.getBoundingClientRect();"
        " return pane.scrollTop > 0 && box.top < view.bottom - 80 && box.bottom > view.top; }",
        arg=section,
        timeout=5000,
    )


def _folders(page) -> list[str]:
    return page.eval_on_selector_all("input[name=outlook-folder]", "(boxes) => boxes.filter((b) => b.checked).map((b) => b.value)")


def test_update_ready_opens_settings_at_the_update_also_when_settings_is_open(settings, store, page):
    # The link's "#set-about" was dropped: Settings opened at its top, the Update button far below, and a second click
    # did nothing that could be seen.
    def newer(route):
        reply = route.fetch()
        body = reply.json()
        body["closedesk"] = {**(body.get("closedesk") or {"label": ""}), "newer": True, "message": "A newer CloseDesk is ready."}
        route.fulfill(response=reply, json=body)

    page.route("**/api/state*", newer)
    with serving(web.create_app(settings, store)) as base:
        page.set_viewport_size({"width": 1280, "height": 720})
        page.goto(f"{base}/app/calendar")
        page.click("#top-update")
        _in_view(page, "set-about")
        page.select_option("#set-tz", "Asia/Tokyo")
        page.evaluate("document.querySelector('#reader').scrollTop = 0")
        page.click("#top-update")
        _in_view(page, "set-about")
        assert page.input_value("#set-tz") == "Asia/Tokyo", "a choice not saved yet stays"
        # Settings in the side bar still opens it at the top.
        page.click(".rail-item[data-id='settings']")
        page.wait_for_function("document.querySelector('#reader').scrollTop === 0")
        assert page.evaluate("location.hash") == ""


def test_connect_outlook_in_the_calendar_opens_its_section(settings, store, page, outlook):
    with serving(web.create_app(settings, store)) as base:
        page.set_viewport_size({"width": 1280, "height": 720})
        page.goto(f"{base}/app/calendar")
        page.click(".cal-note a")
        _in_view(page, "set-outlook")
        page.go_back()
        page.wait_for_selector(".cal-note a")


def test_outlook_choices_not_saved_yet_stay_through_the_calendar_box_a_check_and_a_sync(settings, connected, page):
    """Reading the calendar too, or checking Outlook, put the folder, the schedule and the days back as they were saved,
    under a green "done". And while they were unsaved, the card went on saying "Not synced yet" after a sync."""
    with serving(web.create_app(settings, connected)) as base:
        _settings(page, base)
        page.click("#set-outlook-more > summary")
        # First set-up: chosen before the folders are listed.
        page.select_option("#set-outlook-days", "90")
        page.click("#set-outlook-more button:has-text('Check Outlook')")
        page.wait_for_selector("[data-status='outlook-more'].ok")
        assert page.input_value("#set-outlook-days") == "90" and _folders(page) == ["Inbox", "Inbox/AP"]
        page.check("input[name=outlook-folder][value='Archive']")
        page.select_option("#set-outlook-interval", "60")

        def kept() -> bool:
            chosen = (_folders(page), page.input_value("#set-outlook-interval"), page.input_value("#set-outlook-days"))
            return chosen == (["Inbox", "Inbox/AP", "Archive"], "60", "90")

        page.check("#set-outlook-calendar")
        page.wait_for_selector(f"{CARD} [data-status='outlook'].ok")
        assert kept()
        page.click("#set-outlook-more button:has-text('Check Outlook')")
        page.wait_for_selector("#set-outlook-more button:has-text('Checking…')", state="detached")
        assert kept()
        assert "Not synced yet" in page.inner_text("#set-outlook-banner")
        page.click(f"{CARD} button:has-text('Sync now')")
        page.wait_for_function("document.querySelector('#set-outlook-banner').innerText.includes('Last sync')")
        assert kept()
        page.click("#set-outlook-more button[type=submit]")
        page.wait_for_selector("[data-status='outlook-more'].ok:has-text('Saved')")
        saved = outlook_sync.config(connected)
        assert (saved["folders"], saved["interval"], saved["days"]) == (["Inbox", "Archive"], 60, 90) and kept()


def test_a_calendar_box_that_couldnt_be_saved_shows_what_is_saved(settings, connected, page):
    page.route("**/api/settings/outlook/calendar", lambda route: route.fulfill(status=500, json={"detail": "The disk is full."}))
    with serving(web.create_app(settings, connected)) as base:
        _settings(page, base)
        page.click("#set-outlook-calendar")
        page.wait_for_selector(f"{CARD} [data-status='outlook'].error")
        assert not page.is_checked("#set-outlook-calendar")


def test_another_mailboxs_calendar_is_offered_unticked_once_the_own_one_is_read(settings, connected, page):
    rows = [{"path": f"{box}/Inbox".lstrip("/"), "depth": 0, "inbox": not box, "trash": False, "mailbox": box} for box in ("", "AP Team")]
    connected.set_state(outlook_sync.FOLDER_LIST_KEY, json.dumps(rows))
    with serving(web.create_app(settings, connected)) as base:
        _settings(page, base)
        assert page.locator(".set-shared-calendar").count() == 0
        page.check("#set-outlook-calendar")
        page.wait_for_selector(".set-shared-calendar:has-text('Read the calendar of AP Team')")
        assert not page.is_checked("#set-outlook-shared-0") and outlook_sync.shared_calendars(connected) == []
        page.check("#set-outlook-shared-0")
        page.wait_for_selector("text=The calendar of AP Team is read with the next sync.")
        assert outlook_sync.shared_calendars(connected) == ["AP Team"] and page.is_checked("#set-outlook-shared-0")


def test_no_folder_ticked_is_not_saved_as_the_inbox_without_a_word(settings, connected, page):
    with serving(web.create_app(settings, connected)) as base:
        _advanced(page, base)
        page.uncheck("input[name=outlook-folder][value='Inbox']")
        assert _folders(page) == []
        page.click("#set-outlook-more button[type=submit]")
        page.wait_for_selector("[data-status='outlook-more'].error:has-text('at least one folder')")
        assert _folders(page) == []


def test_what_the_check_found_stays_when_the_page_is_drawn_again(settings, store, page):
    with serving(web.create_app(settings, store)) as base:
        _settings(page, base)
        page.click("#set-about button:has-text('Check the set-up')")
        page.wait_for_selector("#set-about .set-check")
        found = page.inner_text("#set-about .set-checks")
        page.click("#set-appearance button:has-text('Dark')")
        page.select_option("#set-tz", "Asia/Tokyo")
        page.click("#set-timezone button[type=submit]")
        page.wait_for_selector("[data-status='timezone'].ok")
        assert found and page.inner_text("#set-about .set-checks") == found


@pytest.mark.parametrize("button, saved", [
    ("#set-appearance button:has-text('Dark')", ""),
    ("#set-appearance button:has-text('Collapse')", ""),
    ("#set-profile button[type=submit]", "profile"),
    ("#set-timezone button[type=submit]", "timezone"),
    ("#set-context button[type=submit]", "context"),
    ("#set-vision button[type=submit]", "vision"),
    ("#set-outlook-more button[type=submit]", "outlook-more"),
    ("#set-outlook-more button:has-text('Check Outlook')", "outlook-more"),
    ("#set-about button:has-text('Check the set-up')", ""),
])
def test_the_keyboard_stays_on_the_button_pressed(settings, connected, page, button, saved):
    """Each Save and theme button sent the focus to the page itself: the next Tab began the section again."""
    with serving(web.create_app(settings, connected)) as base:
        _settings(page, base)
        page.click("#set-outlook-more > summary")
        page.click(".set-fold > summary")
        page.focus(button)
        pressed = page.evaluate("(document.activeElement.closest('section') || {}).id")
        page.keyboard.press("Enter")
        if saved:
            page.wait_for_selector(f"[data-status='{saved}'].ok")
        elif "set-about" in button:
            page.wait_for_selector("#set-about .set-check")
        page.wait_for_function("document.activeElement.tagName === 'BUTTON'", timeout=3000)
        assert page.evaluate("document.activeElement.closest('section').id") == pressed
        page.wait_for_timeout(200)
        assert page.evaluate("document.activeElement.tagName") == "BUTTON"


def test_connecting_outlook_says_that_mail_is_copied_not_indexed(settings, store, page, outlook):
    job = {"state": "running", "stage": "starting", "done": 0, "total": 0, "note": "", "result": None, "error": "", "finished_at": "",
           "about": {"kind": "outlook"}, "stopping": False, "step_seconds": 0, "can_stop": False}
    page.route("**/api/settings/outlook/connect", lambda route: route.fulfill(json={"ok": True, "message": "Connected.", "job": job}))
    with serving(web.create_app(settings, store)) as base:
        _settings(page, base)
        page.evaluate("""() => {
          window.said = [];
          new MutationObserver(() => window.said.push(document.querySelector('#top-job').innerText)).observe(document.querySelector('#top-job'), { childList: true, subtree: true });
        }""")
        page.click("button:has-text('Connect to Outlook')")
        page.click("dialog button[value=connect]")
        page.wait_for_function("window.said.length > 0")
        assert "Copying mail from Outlook" in page.evaluate("window.said[0]")


@pytest.fixture
def typed(settings, store, monkeypatch):
    """Microsoft waits for the code to be typed there, until this is set."""
    typed = threading.Event()

    class Microsoft:
        def __init__(self, *_args, **_kwargs):
            pass

        def get_accounts(self):
            return []

        def initiate_device_flow(self, scopes):
            return {"user_code": "ABCD1234", "verification_uri": "https://microsoft.com/devicelogin", "message": ""}

        def acquire_token_by_device_flow(self, flow):
            typed.wait(30)
            return {"access_token": "t", "id_token_claims": {"preferred_username": "maya@taz.com"}}

    settings.azure_client_id = "configured"
    store.set_state("graph_last_note", graph.SIGN_IN)
    monkeypatch.setattr(graph.msal, "PublicClientApplication", Microsoft)
    yield typed
    typed.set()


def test_signing_in_to_microsoft_365_shows_the_code_and_then_that_it_is_done(settings, store, page, typed):
    with serving(web.create_app(settings, store)) as base:
        page.goto(f"{base}/app/settings#set-outlook")
        page.click("#set-graph-sign-in")
        page.locator(".sign-in-code", has_text="ABCD1234").wait_for()
        typed.set()
        page.get_by_text("signed in to Microsoft 365 as maya@taz.com").wait_for()
        assert page.locator(".sign-in-code").count() == 0 and page.get_by_text("Type the code").count() == 0


def test_the_classic_page_says_it_is_done_without_losing_what_is_typed(settings, store, page, typed):
    with serving(web.create_app(settings, store)) as base:
        page.goto(f"{base}/settings")
        page.get_by_role("button", name="Sign in to Microsoft 365").click()
        page.locator(".sign-in-code", has_text="ABCD1234").wait_for()
        other = page.locator(".top-search input")
        other.fill("half a wo")
        typed.set()
        page.get_by_text("signed in to Microsoft 365 as maya@taz.com").wait_for()
        assert other.input_value() == "half a wo" and page.locator(".sign-in-code").count() == 0
        assert page.get_by_text("needs you to sign in again").count() == 0


# How the reading of Outlook stands, on its card -------------------------------------------------------------------


@pytest.fixture
def mailbox(monkeypatch, store):
    """An Outlook with mail, open; ``mailbox.trouble``: what connecting to it raises."""
    from controller_inbox import outlook_found
    from outlook_standin import Mailbox

    box = Mailbox()
    box.trouble, box.is_open = None, True

    @contextmanager
    def connect(**_kwargs):
        if box.trouble:
            raise box.trouble
        yield box

    monkeypatch.setattr(outlook_desktop, "available", lambda: "")
    monkeypatch.setattr(outlook_desktop, "connect", connect)
    monkeypatch.setattr(outlook_found, "look", lambda: outlook_found.Found(True, True, False, False, box.is_open, True, ""))
    outlook_sync.connect(store, calendar=False)
    return box


def test_the_card_goes_on_saying_how_far_the_first_reading_is(settings, store, page, mailbox):
    """It said "1 of 40" until all of it was read."""
    from datetime import datetime, timezone

    for n in range(40):
        mailbox.mail(f"m{n}", f"Report {n}", "Attached.", days=0, sender="ap@northwind.com")
        mailbox.messages[f"m{n}"]["received"] = datetime.now(timezone.utc)
    begun, held, copy = threading.Event(), threading.Event(), mailbox.save_copy

    def save_copy(*args):
        if len(mailbox.copied) in (1, 20):
            (begun if len(mailbox.copied) == 1 else held).wait(30)
        copy(*args)

    mailbox.save_copy = save_copy
    with serving(web.create_app(settings, store)) as base:
        _settings(page, base)
        try:
            page.click("#set-outlook-sync")
            page.wait_for_function("() => /: 1 of 40/.test(document.querySelector('#set-outlook-now')?.textContent || '')", timeout=20000)
            page.wait_for_timeout(2000)  # the page has read itself again after the run began
            begun.set()
            page.wait_for_function("() => /: 20 of 40/.test(document.querySelector('#set-outlook-now')?.textContent || '')", timeout=20000)
            assert page.inner_text("#set-outlook-copied") == "20 emails"
        finally:
            begun.set()
            held.set()
        page.wait_for_function("() => document.querySelector('#set-outlook-copied')?.textContent === '40 emails' && !document.querySelector('#set-outlook-sync').disabled", timeout=30000)


def test_an_outlook_set_to_work_offline_isnt_a_sync_that_didnt_work(settings, store, page, mailbox):
    mailbox.is_offline = outlook_desktop.WORK_OFFLINE
    outlook_sync.sync(store, settings, mailbox)
    with serving(web.create_app(settings, store)) as base:
        _settings(page, base)
        said = page.inner_text("#set-outlook-banner")
        assert "Work Offline" in said and "didn't work" not in said, said
        assert "error" not in page.get_attribute("#set-outlook-banner", "class")


def test_outlook_opened_again_isnt_said_to_be_closed(settings, store, page, mailbox):
    from controller_inbox import overnight

    outlook_sync.sync(store, settings, mailbox)
    mailbox.trouble, mailbox.is_open = outlook_desktop.OutlookUnavailable(outlook_desktop.CLOSED, "closed"), False
    overnight.outlook_run(store, settings)
    with serving(web.create_app(settings, store)) as base:
        _settings(page, base)
        assert "Outlook is closed" in page.inner_text("#set-outlook-banner")
        mailbox.is_open = True
        _settings(page, base)
        said = page.inner_text("#set-outlook-banner")
        assert "Outlook is open again" in said and "isn't open" not in said and "didn't work" not in said, said


def test_a_sync_that_didnt_work_is_still_said(settings, store, page, mailbox):
    from controller_inbox import overnight

    mailbox.trouble = outlook_desktop.OutlookUnavailable("Outlook didn't answer.", "other")
    overnight.outlook_run(store, settings)
    with serving(web.create_app(settings, store)) as base:
        _settings(page, base)
        assert "Last sync didn't work" in page.inner_text("#set-outlook-banner")
