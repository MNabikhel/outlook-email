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


def test_the_filter_reads_a_number_pasted_with_punctuation_as_the_search_does(site, page):
    _ready(page, f"{site}/app/bills")
    assert page.evaluate("import('/static/ui/lists.js').then((m) => m.typedWords('(88231), #R-5512 1. \"a, b.\" c++'))") == ["88231", "r-5512", "1.", "a, b.", "c++"]
