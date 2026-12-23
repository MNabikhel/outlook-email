"""The classic pages by keyboard: a form that loads its page again gives the keys back to where it was sent from."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright")

from test_bills import TODAY, _bill  # noqa: E402
from test_month_end import bill, box, every_day, filled  # noqa: E402,F401  (fixtures)

from controller_inbox import services  # noqa: E402
from controller_inbox.web import create_app  # noqa: E402
from liveserver import serving  # noqa: E402

pytestmark = pytest.mark.browser

# What has the keys: its words, or the name a screen reader says.
HAS = "() => { const e = document.activeElement; return e === document.body ? '' : (e.getAttribute('aria-label') || e.textContent).trim() }"


def _press(page, control):
    control.focus()
    with page.expect_navigation():
        page.keyboard.press("Enter")
    page.wait_for_load_state("load")
    page.wait_for_function("() => document.activeElement !== document.body", timeout=5000)


@pytest.mark.parametrize("name", ["Save text size", "Save colors", "Save inbox kind", "Save time zone", "Save reading scans", "Save context length"])
def test_a_setting_saved_keeps_the_keys_on_its_button(site, page, name):
    page.goto(site + "/settings")
    _press(page, page.get_by_role("button", name=name))
    assert page.evaluate(HAS) == name
    # And what happened is read with it.
    if page.locator(".main > .notice").count():
        assert page.evaluate("() => document.getElementById(document.activeElement.getAttribute('aria-describedby'))?.matches('.notice')")


def test_a_month_end_tick_and_note_keep_the_keys_on_their_row(filled, settings, page):  # noqa: F811
    with serving(create_app(settings, filled)) as base:
        page.goto(base + "/month-end?month=2026-11")
        _press(page, page.get_by_role("button", name="Tick: Brightline Cleaning, not here"))
        assert page.evaluate(HAS) == "Untick: Brightline Cleaning, not here"
        row = page.locator("li", has=page.get_by_role("button", name="Untick: Brightline Cleaning, not here"))
        row.locator("summary").focus()
        page.keyboard.press("Enter")
        row.locator("textarea").fill("asked them")
        _press(page, row.get_by_role("button", name="Save note"))
        assert page.evaluate(HAS) == "Change the note: Brightline Cleaning, not here"


def test_old_bills_marked_done_from_the_bottom_of_the_page_can_be_undone_in_the_message(settings, store, page, monkeypatch):
    monkeypatch.setattr(services, "local_today", lambda *_args, **_kw: TODAY)
    for n in range(1, 25):
        _bill(store, settings, f"C-{n}00", f"Amount due: $1{n}.00\nDue date: September {n}, 2026", days=20)
    old = [_bill(store, settings, f"O-{n}00", f"Amount due: $1{n}.00\nDue date: July {n}, 2026", days=80) for n in (1, 2)]
    with serving(create_app(settings, store)) as base:
        page.set_viewport_size({"width": 1100, "height": 600})
        page.goto(base + "/bills")
        page.locator("#bills-old-list summary").click()
        with page.expect_navigation():
            page.get_by_role("button", name="Mark all 2 done").click()
        with page.expect_navigation():
            page.locator("#toast").get_by_role("button", name="Undo").click(timeout=3000)
        page.wait_for_load_state("load")
        assert not any(store.is_done(email.id) for email in old)
