"""Typing in a list's filter box what its row shows (a sum, a due day) keeps the row."""

import pytest

pytestmark = pytest.mark.browser


def _ready(page, url):
    page.goto(url)
    page.wait_for_selector("body.ready")
    page.wait_for_selector("#list .item, #list .list-empty")


@pytest.mark.parametrize(
    "where, shown",
    [("/app/coding?status=all", ".chip-num"), ("/app", ".item-amount"), ("/app/bills", ".item-row1 .tag"), ("/app/tasks", ".item-row1 .item-when"),
     ("/app/all", ".item-meta .chip:has-text('Due')")],
)
def test_the_filter_keeps_the_row_whose_sum_or_due_day_is_typed(site, page, where, shown):
    _ready(page, f"{site}{where}")
    rows = page.locator("#list .item:not(.leaving)")
    lost = []
    for row in rows.all():
        for said in row.locator(shown).all_text_contents():
            typed = said.replace("Due ", "").strip()
            if not typed or not any(c.isdigit() for c in typed):
                continue
            lost.append((row.get_attribute("data-key"), typed))
    assert lost, "the sample shows something to type"
    for key, typed in lost[:6]:
        page.locator(".list-search").fill(f'"{typed}"')
        assert page.locator(f'#list .item[data-key="{key}"]').count() == 1, f"{typed} is on the row, and the filter hides it"


def test_the_filter_drops_the_marks_round_a_number_only_when_no_row_has_them(site, page):
    _ready(page, f"{site}/app/bills")
    read = "import('/static/ui/lists.js').then((m) => m.wordsFor('(88231), #4471 #R-5512 1. \\\"a, b.\\\" c++', ['ticket #4471', 'inv 88231 r-5512']))"
    assert page.evaluate(read) == ["88231", "#4471", "r-5512", "1.", "a, b.", "c++"]


def test_a_number_pasted_in_brackets_keeps_its_row(site, page):
    _ready(page, f"{site}/app/bills")
    row = page.locator("#list .item:has(.item-amount)").first
    key = row.get_attribute("data-key")
    amount = row.locator(".item-amount").first.text_content().strip()
    page.locator(".list-search").fill(f"({amount}),")
    assert page.locator(f'#list .item[data-key="{key}"]').count() == 1
