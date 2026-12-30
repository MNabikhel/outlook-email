"""An amount well away from the usual one, in a real browser: the bills list, the open email and the vendor page, in both
views, wide and narrow, light and dark."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from controller_inbox import web
from liveserver import serving
from test_vendor_browser import fits
from test_vendor_page import SUMMIT, usual
from test_vendor_views import _today  # noqa: F401 - the day the tests are on
from test_vendors import mail, ours  # noqa: F401 (a fixture)

pytestmark = pytest.mark.browser
LINE = "$14,900.00. The last eight were between $1,150.00 and $1,290.00."
HEADING = "Not what they usually charge"


@pytest.fixture
def box(store, ours):  # noqa: F811
    usual(store, ours)
    far = mail(store, ours, "SE-2240", "14,900.00", days=3)
    plain = mail(store, ours, "PC-1", "90.00", sender="ar@pinecrest.example", name="Pine Crest")
    with serving(web.create_app(ours, store)) as base:
        yield SimpleNamespace(base=base, far=far.id, plain=plain.id)


@pytest.fixture(params=[(1366, "light"), (400, "dark")], ids=["wide", "narrow-dark"])
def looked(page, request):
    width, scheme = request.param
    page.faults = []
    page.on("pageerror", lambda error: page.faults.append(str(error)))
    page.emulate_media(color_scheme=scheme)
    page.set_viewport_size({"width": width, "height": 768})
    return page


def whole(page, selector) -> bool:
    """Nothing in it is cut off, by itself or at the side of the window."""
    return page.eval_on_selector_all(selector, """all => all.length > 0 && all.every(one => {
      const box = one.getBoundingClientRect();
      return one.scrollWidth <= one.clientWidth + 1 && one.scrollHeight <= one.clientHeight + 1 && box.left >= 0 && box.right <= innerWidth;
    })""")


@pytest.mark.parametrize("address, row", [("/app/bills", "[role=option]"), ("/bills", "tr[data-email]")])
def test_the_list_says_it_on_that_bill_alone(box, looked, address, row):
    looked.goto(box.base + address)
    looked.wait_for_selector(".bill-usual")
    assert looked.locator(".bill-usual").count() == 1
    assert LINE in looked.inner_text(f"{row}:has-text('SE-2240')")
    assert "The last" not in looked.inner_text(f"{row}:has-text('PC-1')")
    # The colour of the words around it: neither the red nor the amber of a warning.
    muted = looked.evaluate("() => { const one = document.createElement('i'); one.style.color = 'var(--muted)'; document.body.append(one); return getComputedStyle(one).color; }")
    assert looked.eval_on_selector(".bill-usual", "one => getComputedStyle(one).color") == muted
    assert whole(looked, ".bill-usual") and fits(looked) and looked.faults == []


def test_the_classic_row_opens_to_the_bills_before_it(box, looked):
    looked.goto(f"{box.base}/bills")
    looked.click(".bill-usual summary")
    assert looked.locator(".bill-usual li a").count() == 6
    assert whole(looked, ".bill-usual") and fits(looked) and looked.faults == []


@pytest.mark.parametrize("address, links", [("/app/mail/", "/app/mail/"), ("/inbox/", "/inbox/")])
def test_the_open_email_lists_the_bills_it_goes_by(box, looked, address, links):
    looked.goto(box.base + address + box.far)
    looked.wait_for_selector(".pay-usual")
    said = looked.inner_text(".pay-usual")
    assert HEADING in said and LINE in said and "SE-1007" in said and "$1,290.00" in said and "and 2 more" in said
    assert whole(looked, ".pay-usual") and fits(looked)
    looked.click(".pay-usual a:has-text('SE-1007')")
    looked.wait_for_selector(".rd-subject:has-text('SE-1007'), h1:has-text('SE-1007'), .drawer-body:has-text('SE-1007')")
    assert looked.faults == []


@pytest.mark.parametrize("address, card", [("/app/mail/", "#rd-paying"), ("/inbox/", "#paying")])
def test_a_bill_with_nothing_to_say_has_no_note(box, looked, address, card):
    looked.goto(box.base + address + box.plain)
    looked.wait_for_selector(card)
    assert looked.locator(".pay-usual").count() == 0 and looked.faults == []


@pytest.mark.parametrize("address", [f"/app/vendor/{SUMMIT}", f"/vendor/{SUMMIT}"])
def test_the_vendor_page_draws_each_bill(box, looked, address):
    looked.goto(box.base + address)
    looked.wait_for_selector(".charged")
    bars = looked.eval_on_selector_all(".charged-bars i", "all => all.map(one => { const box = one.getBoundingClientRect(); return [box.width, box.height, one.className]; })")
    assert len(bars) == 9 and [kind for _, _, kind in bars] == [""] * 8 + ["odd"]
    assert all(wide >= 6 and high >= 3 for wide, high, _ in bars), "a small one is still seen"
    tallest, first = bars[-1][1], bars[0][1]
    assert first / tallest == pytest.approx(1150 / 14900, abs=0.02), "from zero"
    assert whole(looked, ".charged, .charged *:not(i)") and fits(looked)
    looked.click("summary:has-text('Each bill, with its day and amount')")
    listed = looked.locator("details[open] li").all_inner_texts()
    assert len(listed) == 9 and "SE-2240" in listed[0] and "$14,900.00" in listed[0] and "well away from the bills before it" in listed[0]
    assert fits(looked) and looked.faults == []


@pytest.mark.parametrize("address", ["/app/vendor/pinecrest.example", "/vendor/pinecrest.example"])
def test_a_vendor_with_one_bill_has_no_picture(box, looked, address):
    looked.goto(box.base + address)
    looked.wait_for_selector("text=Owed now")
    assert looked.locator(".charged").count() == 0 and looked.faults == []


def test_at_200_percent_the_note_on_the_classic_list_has_room(box, page):
    page.set_viewport_size({"width": 683, "height": 384})
    page.goto(f"{box.base}/bills")
    page.click(".bill-usual summary")
    assert page.eval_on_selector(".bill-usual", "one => one.getBoundingClientRect().width") >= 120
    assert whole(page, ".bill-usual, .bill-usual li, .bill-usual li > *") and fits(page)
    assert whole(page, "td.num"), "nor does the bill's own amount run into the next column"
    # No amount is broken in the middle.
    assert page.eval_on_selector_all(".bill-usual li > *", "all => all.every(one => one.getClientRects().length === 1 && one.getBoundingClientRect().height < 30)")


def test_the_workspace_shows_the_note_by_itself_once_the_bills_are_compared(box, page, monkeypatch):
    from controller_inbox import usual as rule

    monkeypatch.setattr(rule, "ready", lambda *a: None)
    monkeypatch.setattr(rule, "PATIENCE", 0.0)
    page.set_viewport_size({"width": 1366, "height": 768})
    page.goto(f"{box.base}/app/bills")
    page.wait_for_selector(".bills-comparing:visible")
    assert page.locator(".bill-usual").count() == 0
    monkeypatch.setattr(rule, "PATIENCE", 60.0)
    page.wait_for_selector(f".bill-usual:has-text('{LINE}')", timeout=15000)
    page.wait_for_selector(".bills-comparing", state="detached")
