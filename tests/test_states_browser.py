"""Pages with nothing on them, the calendar's list of what is coming, the ring round the keys' place, and paper."""

import re
from io import BytesIO

import pytest
from pypdf import PdfReader

pytestmark = pytest.mark.browser

WIDE = {"width": 1440, "height": 900}


def test_an_empty_list_says_what_is_so_in_bold_and_what_to_do(site, page):
    page.set_viewport_size(WIDE)
    page.goto(f"{site}/app/later")
    empty = page.locator("#list .list-empty")
    assert empty.locator("b").inner_text() == "Nothing is put away."
    assert "puts it away until a day you pick" in empty.inner_text()
    # There is no email to choose, so the reading pane doesn't ask for one.
    pane = page.locator("#reader .rd-empty")
    pane.wait_for()
    assert "Choose an email" not in pane.inner_text() and not pane.locator("kbd").count()


def test_with_no_digest_its_button_is_with_its_words(settings, store, page):
    from controller_inbox import web
    from liveserver import serving

    page.set_viewport_size(WIDE)
    with serving(web.create_app(settings, store)) as base:
        page.goto(f"{base}/app/digest")
        words = page.locator(".page-title", has_text="No digest yet.").bounding_box()
        button = page.locator("#reader button", has_text="Write today's digest").bounding_box()
    assert abs(button["x"] - words["x"]) < 20 and 0 < button["y"] - words["y"] < 160


def test_the_calendar_lists_what_is_coming_and_closing_a_meeting_goes_back_to_it(site, page):
    page.set_viewport_size(WIDE)
    page.goto(f"{site}/app/calendar?view=week&date=2026-09-22")
    page.wait_for_selector(".cal-week")
    names = page.locator(".cal-agenda-row .cal-agenda-name")
    assert "Northwind invoice INV-10482 review" in names.all_inner_texts(), "its whole name, where the grid cuts it"
    assert "Today" in page.locator(".cal-dayhead.today").inner_text(), "today in a word, not by its colour alone"
    page.locator(".cal-agenda-row", has_text="Northwind").click()
    page.wait_for_selector(".cal-panel-title:has-text('Northwind')")
    assert page.locator(".cal-chip.open").count() == 1 and "meeting=" in page.url
    page.get_by_role("button", name="Close this meeting").click()
    page.wait_for_selector(".cal-agenda")
    assert "meeting=" not in page.url and "Northwind" in page.evaluate("document.activeElement.textContent")


@pytest.mark.parametrize(("path", "control"), [("/app/tasks", "#list .segs .seg"), ("/app/tasks", "#list .item .item-main"), ("/app/calendar", ".cal-views .seg-btn")])
def test_the_ring_is_inside_what_cuts_off_its_outside(site, page, path, control):
    page.goto(f"{site}{path}")
    page.wait_for_selector(control)
    page.keyboard.press("Shift")  # the keys are being used
    # Found, focused and read in one step: the list's title is drawn again when its count comes in.
    ring = page.evaluate(
        "at => { const el = document.querySelector(at); el.focus(); const s = getComputedStyle(el); return [s.outlineStyle, parseFloat(s.outlineWidth), parseFloat(s.outlineOffset)]; }",
        control,
    )
    assert ring[0] == "solid" and ring[1] >= 2 and ring[2] <= -2


def test_bills_print_what_they_come_to_before_the_list_and_the_calendar_its_dates(site, page):
    def printed():
        return re.sub(r"\s+", " ", " ".join(sheet.extract_text() for sheet in PdfReader(BytesIO(page.pdf(format="Letter"))).pages))

    page.set_viewport_size(WIDE)
    page.goto(f"{site}/app/bills")
    page.wait_for_selector("#reader .bill-weeks")
    page.wait_for_selector("#list .item")
    words = printed()
    assert words.index("After that") < words.index("Harbor Packaging")
    page.goto(f"{site}/app/calendar?view=week&date=2026-09-22")
    page.wait_for_selector(".cal-week")
    assert "September 21" in printed()
