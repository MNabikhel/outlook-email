"""A reply being written, in both views: typing goes into it, and it is still there when CloseDesk is opened again."""

from __future__ import annotations

import pytest

from test_workspace_lists_browser import _ready

APPROVAL = "demo-approval"
TYPED = "Yes, go ahead. Dan"

VIEWS = {
    "workspace": (f"app/mail/{APPROVAL}", "Draft reply", ".draft .draft-text"),
    "classic": (f"inbox/{APPROVAL}", "Draft a reply", f".draft-box[data-draft-for='{APPROVAL}'] .draft-text"),
}


def _start(page, site, view):
    path, button, box = VIEWS[view]
    page.goto(f"{site}/{path}")
    page.get_by_role("button", name=button, exact=True).first.click()
    page.wait_for_function("(box) => document.querySelector(box)?.value", arg=box)
    return box


@pytest.mark.parametrize("view", VIEWS)
def test_a_reply_typed_is_there_when_closedesk_is_opened_again(site, page, loaded, view):
    box = _start(page, site, view)
    page.fill(box, TYPED)
    context = page.context
    page.close()  # the tab's own storage goes with it
    for path, _button, there in VIEWS.values():
        again = context.new_page()
        again.goto(f"{site}/{path}")
        again.locator(there).wait_for()
        assert again.input_value(there) == TYPED
        again.close()


def test_a_reply_closed_or_never_changed_does_not_come_back(site, page, loaded):
    box = _start(page, site, "workspace")
    context = page.context
    page.close()
    page = context.new_page()
    _ready(page, f"{site}/app/mail/{APPROVAL}")
    page.wait_for_selector(".rd-head")
    assert not page.locator(box).count(), "a starter nobody touched isn't work to keep"
    _start(page, site, "workspace")
    page.fill(box, TYPED)
    page.get_by_role("button", name="Close the draft").click()
    page.close()
    page = context.new_page()
    _ready(page, f"{site}/app/mail/{APPROVAL}")
    page.wait_for_selector(".rd-head")
    assert not page.locator(box).count()


@pytest.mark.parametrize("view", VIEWS)
def test_what_is_typed_after_draft_reply_goes_into_the_reply(site, page, loaded, view):
    """The keys stayed on the button: "yes" typed next marked the email done (e)."""
    box = _start(page, site, view)
    page.keyboard.type("Hello ")
    page.wait_for_timeout(300)
    assert page.input_value(box).startswith("Hello ") and not loaded.done_ids()


@pytest.mark.parametrize("view", VIEWS)
def test_the_words_typed_last_are_the_ones_shown(site, page, loaded, view):
    """Gone on with in a second tab, and closed there: this one showed the older words, and typing in it lost the newer."""
    box = _start(page, site, view)
    page.fill(box, TYPED)
    other = page.context.new_page()
    other.goto(f"{site}/{VIEWS[view][0]}")
    other.locator(box).wait_for()
    other.fill(box, f"{TYPED} And thanks.")
    other.close()
    page.reload()
    page.locator(box).wait_for()
    assert page.input_value(box) == f"{TYPED} And thanks."


@pytest.mark.parametrize("view", VIEWS)
def test_a_reply_you_emptied_does_not_come_back_as_an_empty_box(site, page, loaded, view):
    box = _start(page, site, view)
    page.fill(box, TYPED)
    page.fill(box, "")
    context = page.context
    page.close()
    page = context.new_page()
    _ready(page, f"{site}/app/mail/{APPROVAL}")
    page.wait_for_selector(".rd-head")
    assert not page.locator(".draft").count()
