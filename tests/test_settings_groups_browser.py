"""Settings as a person who isn't technical meets it: how things stand on top with the one button each line needs, the
rare things folded away and still found by their name, by a link and by the search; and the side bar's rows on every
page. Classic Outlook is faked. Skipped without Playwright's Chromium."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytest.importorskip("playwright")

from controller_inbox import outlook_sync, web  # noqa: E402
from liveserver import serving  # noqa: E402
from test_settings_page_browser import outlook  # noqa: E402,F401 - the pretend Outlook

STATIC = Path(web.__file__).parent / "static" / "ui"


def _findable() -> list[tuple[str, str]]:
    source = (STATIC / "settings_names.js").read_text(encoding="utf-8")
    return re.findall(r'^  \["([a-z-]+)", "([^"]+)", "', source, re.M)


def _open(page, base, address="/app/settings"):
    page.set_viewport_size({"width": 1280, "height": 760})
    page.goto(base + address)
    page.wait_for_selector("#set-standing")


def test_every_setting_is_found_by_its_name_and_shown(settings, store, page):
    names = _findable()
    assert len(names) > 20
    with serving(web.create_app(settings, store)) as base:
        _open(page, base)
        sections = page.eval_on_selector_all(".set-sec", "(all) => all.map((one) => one.id.slice(4))")
        assert set(sections) == {section for section, _ in names}, "a section with no name in the search, or the other way round"
        for section, name in names:
            page.goto(f"{base}/app")
            page.wait_for_selector("#rail-stand a")
            page.keyboard.press("Control+k")
            page.keyboard.type(name)
            page.click(f".pal-item:has(.pal-hint:text-is('Settings')):has(.pal-label:text-is('{name}'))")
            page.wait_for_selector(f"#set-{section}", state="visible")


@pytest.mark.parametrize("typed", ["Disconnect", "Dark mode", "side bar", "collapse"])
def test_a_setting_is_found_by_a_common_word(settings, store, page, typed):
    with serving(web.create_app(settings, store)) as base:
        page.goto(f"{base}/app")
        page.wait_for_selector("#rail-stand a")
        page.keyboard.press("Control+k")
        page.keyboard.type(typed)
        page.wait_for_selector(".pal-item:has(.pal-hint:text-is('Settings'))", timeout=3000)


def test_every_setting_is_found_by_the_heading_on_its_card(settings, store, page, outlook):  # noqa: F811
    """The names of the search are its own: what the page itself calls each card finds it too."""
    outlook_sync.connect(store, calendar=False)
    with serving(web.create_app(settings, store)) as base:
        _open(page, base)
        said = page.eval_on_selector_all(".set-sec .set-title, .set-sec .set-sub, .set-row-label", "(all) => all.map((one) => [one.closest('.set-sec').id.slice(4), one.textContent.trim()])")
        assert len(said) > 20
        lost = []
        page.keyboard.press("Control+k")
        for section, heading in said:
            page.fill("input[aria-label='Search or jump']", heading)
            page.wait_for_timeout(100)
            labels = page.locator(".pal-item:has(.pal-hint:text-is('Settings')) .pal-label").all_inner_texts()
            if not any((section, label) in _findable() for label in labels):
                lost.append(heading)
        assert not lost


def test_a_link_to_a_folded_setting_opens_it(settings, store, page):
    with serving(web.create_app(settings, store)) as base:
        _open(page, base)
        assert not page.is_visible("#set-vision")
        _open(page, base, "/app/settings#set-vision")
        page.wait_for_selector("#set-vision", state="visible")
        # And from the side list, which names them once they show.
        page.click(".set-nav-link[data-section='classic']")
        page.wait_for_selector(".set-nav-link.on")


def test_the_side_list_marks_the_section_clicked_at_the_foot_of_the_page(settings, store, page):
    """The page can't bring its last sections up to its top: a click on "Version and check" marked "Backups"."""
    with serving(web.create_app(settings, store)) as base:
        _open(page, base)
        page.click(".set-nav-link[data-section='about']")
        page.wait_for_timeout(500)
        assert page.get_attribute(".set-nav-link.on", "data-section") == "about"


def test_the_side_list_marks_a_short_section_brought_to_the_top(settings, store, page):
    """"Search by meaning" is a short card: brought to the top, the next one is above the line that is read too."""
    with serving(web.create_app(settings, store)) as base:
        _open(page, base)
        page.set_viewport_size({"width": 1366, "height": 768})
        page.click(".set-nav-link[data-section='more']")
        for section in ("search", "vision", "context", "schedule"):
            page.click(f".set-nav-link[data-section='{section}']")
            page.wait_for_timeout(500)
            assert page.get_attribute(".set-nav-link.on", "data-section") == section
        # Read on from there, the list follows.
        page.click(".set-nav-link[data-section='search']")
        page.wait_for_timeout(300)
        page.hover("#set-vision")
        page.mouse.wheel(0, 250)
        page.wait_for_selector(".set-nav-link.on:not([data-section='search'])")


def _calendar_says(page, words, button):
    """The calendar's card, the top of the page and the side bar, all at once saying the same."""
    page.wait_for_selector(f"#set-calendar {button}", timeout=10000)
    assert words in page.inner_text("#set-calendar")
    assert words in page.inner_text("#set-standing [data-stand=calendar]")
    assert words in page.get_attribute("#rail-stand [data-stand=calendar]", "title")


def test_the_calendars_card_says_what_was_just_chosen(settings, store, page, outlook):  # noqa: F811
    outlook_sync.connect(store, calendar=False)
    page.on("dialog", lambda dialog: dialog.accept())
    with serving(web.create_app(settings, store)) as base:
        _open(page, base)
        _calendar_says(page, "Not connected. Only meetings from invitations", "#set-calendar-on")
        page.click("#set-calendar-on")
        _calendar_says(page, "Your calendar is read with the next mail.", "#set-calendar-off")
        page.click("#set-calendar-off")
        _calendar_says(page, "Not connected. Only meetings from invitations", "#set-calendar-on")
        page.click("#set-calendar-on")
        _calendar_says(page, "Your calendar is read with the next mail.", "#set-calendar-off")
        page.click("#set-outlook-disconnect")
        _calendar_says(page, "Not connected. Your calendar comes from Outlook", "#set-calendar-connect")


def test_a_calendar_turned_off_in_another_window_shows_here(settings, store, page, outlook):  # noqa: F811
    outlook_sync.connect(store, calendar=True)
    with serving(web.create_app(settings, store)) as base:
        _open(page, base)
        page.wait_for_selector("#set-calendar-off")
        outlook_sync.set_calendar(store, False)
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")  # the window looked at again
        _calendar_says(page, "Not connected. Only meetings from invitations", "#set-calendar-on")


def test_how_outlook_stands_is_said_once_and_hides_no_trouble(settings, store, page, outlook):  # noqa: F811
    outlook_sync.connect(store, calendar=True)
    store.set_state(outlook_sync.LAST_SYNC_KEY, "2026-10-20T15:00:00+00:00")
    with serving(web.create_app(settings, store)) as base:
        _open(page, base)
        said = page.evaluate("async () => (await (await fetch('/api/setup/outlook', { headers: { 'X-CloseDesk': '1' } })).json())")
        assert page.get_attribute("#rail-stand [data-stand=mail]", "title") == said["said"]
        assert page.get_attribute("#rail-stand [data-stand=calendar]", "title") == said["calendar"]["said"]
        store.set_state(outlook_sync.CALENDAR_ERROR_KEY, '{"at": "2026-10-20T15:00:00+00:00", "error": "The calendar is damaged."}')
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        page.wait_for_selector("#set-standing .trouble[data-stand=calendar]:has-text('The calendar is damaged.')")
        page.wait_for_selector("#set-calendar:has-text('The calendar is damaged.')")
        page.wait_for_selector("#rail-stand .trouble[data-stand=calendar]")


def test_a_first_reading_moves_along_on_top_without_drawing_the_page_again(settings, store, page, outlook, monkeypatch):  # noqa: F811
    outlook_sync.connect(store, calendar=False)
    app = web.create_app(settings, store)
    job = {**app.state.job.snapshot(), "state": "running", "stage": "outlook", "total": 40, "done": 11, "about": {"kind": "outlook"}, "note": "Copying from Inbox"}
    monkeypatch.setattr(app.state.job, "snapshot", lambda: dict(job))
    with serving(app) as base:
        _open(page, base)
        page.wait_for_selector("#rail-stand .busy[data-stand=mail]:has-text('Reading 0%')")
        page.evaluate("document.querySelector('#set-outlook').dataset.same = '1'")
        for at in range(10):
            store.save_outlook_item({"entry_id": f"e{at}", "store_id": "s", "email_id": f"m{at}", "folder": "Inbox", "message_id": "", "unread": False, "flagged": False, "received_at": "2026-10-20T15:00:00+00:00", "owned": True})
        page.wait_for_selector("#rail-stand .busy[data-stand=mail]:has-text('Reading 25%')", timeout=8000)
        page.wait_for_selector("#set-standing .busy[data-stand=mail]:has-text('10 of 40')")
        page.wait_for_selector("#set-outlook-now:has-text('10 of 40')")
        assert page.locator("#set-outlook[data-same]").count() == 1, "how far it is was the only change"


def test_microsoft_365_on_top_asks_for_the_code(settings, store, page, monkeypatch):
    from controller_inbox import graph_sign_in

    asked = []

    def start(self, _store, _settings):
        asked.append(1)
        return self._show({}, "waiting", code="ABCD-1234", url="https://microsoft.com/devicelogin")

    monkeypatch.setattr(graph_sign_in.SignIn, "start", start)
    settings.azure_client_id = "configured"
    with serving(web.create_app(settings, store)) as base:
        _open(page, base)
        assert "Not signed in" in page.inner_text("#rail-stand [data-stand=mail]")
        page.click("#set-standing-mail:has-text('Sign in to Microsoft 365')")
        page.wait_for_selector(".sign-in-code:has-text('ABCD-1234')")
        page.click("#set-standing-mail")  # the code asked for already stays
        page.wait_for_timeout(500)
        assert len(asked) == 1


def test_the_side_bar_says_it_on_every_page_and_leads_there(settings, store, page, outlook):  # noqa: F811
    outlook_sync.connect(store, calendar=False)
    store.set_state(outlook_sync.LAST_SYNC_KEY, "2026-10-20T15:00:00+00:00")
    with serving(web.create_app(settings, store)) as base:
        for address in ("/app", "/app/bills", "/app/calendar"):
            page.goto(base + address)
            page.wait_for_selector("#rail-stand a")
            assert [" ".join(row.split()) for row in page.locator("#rail-stand a").all_inner_texts()] == ["Mail Connected", "Calendar Not connected", "Local AI model Off"]
        page.click("#rail-stand [data-stand=calendar]")
        page.wait_for_selector("#set-calendar", state="visible")
        page.click("#set-calendar-on")
        page.wait_for_selector("#rail-stand [data-stand=calendar].on", timeout=10000)
        page.wait_for_selector("#set-calendar-off")
        assert outlook_sync.config(store)["calendar"]


def test_connect_on_top_asks_as_the_other_one_does(settings, store, page, outlook):  # noqa: F811
    with serving(web.create_app(settings, store)) as base:
        _open(page, base)
        page.click("#set-standing-mail")
        page.wait_for_selector("dialog.consent")
        page.keyboard.press("Enter")  # on Cancel
        page.wait_for_selector("dialog.consent", state="detached")
        assert not outlook_sync.config(store)["consent"]


def test_what_a_part_says_as_it_happens_takes_the_lines_place(settings, store, page):
    answer = {"state": "downloading", "said": "The model is downloading.", "action": None, "percent": 41, "model": "", "suggested": None}
    app = web.create_app(settings, store)

    def state(route):
        reply = route.fetch()
        route.fulfill(response=reply, json={**reply.json(), "setup_parts": ["model"]})

    page.route("**/api/state", state)
    page.route("**/api/setup/model", lambda route: route.fulfill(json=answer))
    with serving(app) as base:
        _open(page, base)
        page.wait_for_selector("#rail-stand .busy:has-text('Downloading 41%')")
        page.wait_for_selector("#set-standing .busy:has-text('The model is downloading.')")
        answer.update(state="failed", said="The download stopped.", action={"id": "download", "label": "Download again"})
        page.wait_for_selector("#rail-stand .trouble", timeout=10000)
        page.click("#set-standing-model:has-text('Download again')")
        page.wait_for_selector("#set-model", state="visible")


def test_a_correction_without_a_reason_is_told_so_beside_the_button(settings, loaded, page):
    with serving(web.create_app(settings, loaded)) as base:
        page.set_viewport_size({"width": 1280, "height": 760})
        page.goto(f"{base}/app/mail/demo-inv-10482")
        page.click("summary:has-text('Wrong category?')")
        page.click("button:has-text('Save and learn')")
        page.wait_for_selector(".correct-form [role=alert]:has-text('Write a few words first')")
        assert page.locator("#toasts .toast").count() == 0
        # It stays while one types: gone, it would move the button from under the pointer.
        page.keyboard.type("It is a newsletter.")
        assert "Write a few words first" in page.inner_text(".correct-form [role=alert]")
        page.click("button:has-text('Save and learn')")
        page.wait_for_selector(".correct-form [role=alert]:has-text('Write')", state="detached")
