"""Keys and names in both views: Esc in a reply being written leaves the field, not the preview."""

from __future__ import annotations

TYPED = "Yes, go ahead. Dan"


def test_the_first_esc_in_a_reply_leaves_the_box_not_the_preview(site, page, loaded):
    page.goto(f"{site}/inbox")
    page.locator("tr[data-email='demo-approval'] a.subj").first.click()
    page.locator("#drawer").get_by_role("button", name="Draft a reply", exact=True).click()
    box = "#drawer .draft-text"
    page.wait_for_function("(box) => document.querySelector(box)?.value", arg=box)
    for field in (box, "#drawer .draft-ask"):
        page.fill(field, TYPED)
        page.press(field, "Escape")
        assert page.locator("#drawer").is_visible(), field
        assert page.input_value(field) == TYPED
        # The keys are still in the preview, out of the field, so the next Esc closes it.
        assert page.evaluate("() => document.querySelector('#drawer').contains(document.activeElement) && !document.activeElement.matches('input, textarea')"), field
    page.keyboard.press("Escape")
    assert not page.locator("#drawer").is_visible()
    page.locator("tr[data-email='demo-approval'] a.subj").first.click()
    page.locator(box).wait_for()
    assert page.input_value("#drawer .draft-ask") == TYPED and page.input_value(box) == TYPED
