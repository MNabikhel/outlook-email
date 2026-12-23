"""The workspace on paper: a list, an email or the digest prints whole, not the first screen of it."""

import re
from datetime import date
from io import BytesIO

import pytest
from pypdf import PdfReader

from conftest import AS_OF_NOW
from controller_inbox import services


def _printed(page):
    """What Chromium prints of the page, as (its number of sheets, its letters run together: a font's own dashes,
    brackets, figures and joined letters don't come back out of a PDF as text)."""
    reader = PdfReader(BytesIO(page.pdf(format="Letter")))
    return len(reader.pages), _run_together(" ".join(sheet.extract_text() for sheet in reader.pages))


def _run_together(text):
    # Without f, i and l: many fonts draw "ffi" and "fl" as one sign, which reads back as another letter or none.
    return re.sub(r"[^a-z]|[fil]", "", text.lower())


def _ready(page, url, wanted):
    page.goto(url)
    page.wait_for_selector("body.ready")
    page.wait_for_selector(wanted)


@pytest.mark.parametrize("path", ["/app/tasks", "/app/all"])
def test_a_list_prints_to_its_last_row(site, page, path):
    _ready(page, f"{site}{path}", "#list .item")
    subjects = page.locator("#list .item .item-subj").all_inner_texts()
    sheets, words = _printed(page)
    assert sheets > 1
    missing = [subject for subject in subjects if _run_together(subject) not in words]
    assert missing == []
    assert not [menu for menu in ("Process new mail", "Ask CloseDesk", "Daily digest") if _run_together(menu) in words], "the menus stay on screen"


def test_an_email_prints_whole_and_alone(site, page):
    _ready(page, f"{site}/app/mail/demo-inv-10482", ".rd-body")
    _sheets, words = _printed(page)
    assert _run_together("Please code and enter the invoice today if possible") in words
    assert _run_together("Parking garage closed") not in words, "not the list beside it"
    assert _run_together("Draft reply") not in words


def test_the_digest_and_bills_print_with_their_totals(site, page, loaded, settings):
    services.write_digest(loaded, settings, date(2026, 9, 22), AS_OF_NOW)
    _ready(page, f"{site}/app/digest", ".page-title")
    sheets, words = _printed(page)
    assert sheets > 1 and _run_together("Filed for reference") in words
    _ready(page, f"{site}/app/bills", "#list .item")
    page.wait_for_selector(".page-title:has-text('bills')")
    _sheets, words = _printed(page)
    assert all(_run_together(said) in words for said in ("Download as a spreadsheet", "Harbor Packaging"))


def test_labels_are_dark_on_paper_in_either_theme(site, page):
    """Browsers print no backgrounds: the white words of a red label would be gone, and the dark theme's pale text."""
    page.emulate_media(color_scheme="dark")
    _ready(page, f"{site}/app/fraud", "#list .item .tag")
    page.emulate_media(media="print", color_scheme="dark")
    pale = page.evaluate(
        """() => [...document.querySelectorAll('.tag, .chip, .pill, .item-subj, .item-snip, .page-title, .page p')]
            .filter((el) => el.offsetParent && el.textContent.trim())
            .filter((el) => { const [r, g, b] = getComputedStyle(el).color.match(/[\\d.]+/g).map(Number); return 0.299 * r + 0.587 * g + 0.114 * b > 140; })
            .map((el) => el.className + ': ' + el.textContent.trim().slice(0, 40))"""
    )
    assert pale == []


def test_the_digest_prints_every_email_that_came_in(site, page, loaded, settings):
    """A card shows twelve and "Show 8 more" on screen; paper can't be clicked, so it has all twenty."""
    services.write_digest(loaded, settings, date(2026, 9, 22), AS_OF_NOW)

    def twenty(route):
        data = route.fetch().json()
        data["payload"]["new_mail"]["informational"] = [{"id": f"note{n}", "title": f"Office note {n}"} for n in range(20)]
        route.fulfill(json=data)

    page.route("**/api/digest*", twenty)
    _ready(page, f"{site}/app/digest", ".cards3")
    card = page.locator(".cards3 .card", has_text="Worth knowing (20)")
    rows = card.locator("li:visible")
    assert rows.count() == 12
    page.emulate_media(media="print")
    assert rows.count() == 20
    page.emulate_media(media="screen")
    assert rows.count() == 12
    card.get_by_role("button", name="Show 8 more").click()
    assert rows.count() == 20 and card.get_by_role("button", name="Show 8 more").count() == 0
    assert page.evaluate("() => document.activeElement.textContent") == "Office note 12"
