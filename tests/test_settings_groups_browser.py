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
    source = (STATIC / "settings.js").read_text(encoding="utf-8")
    return re.findall(r'^  \["([a-z-]+)", "([^"]+)", "', source[source.index("FINDABLE = ["):source.index("const STATE_LABELS")], re.M)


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


def test_the_side_bar_says_it_on_every_page_and_leads_there(settings, store, page, outlook):  # noqa: F811
    outlook_sync.connect(store, calendar=False)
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
        route.fulfill(response=reply, json={**reply.json(), "setup": ["model"]})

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
