"""AP coding in the workspace: a Confirm button left behind by what was saved elsewhere."""

from __future__ import annotations

import pytest

from controller_inbox import cost_codes
from test_click_during_a_run import _bill, _codes
from test_workspace_lists_browser import _ready

pytestmark = pytest.mark.browser


def test_a_refused_confirm_shows_what_is_saved(site, page, loaded, settings):
    _codes(settings)
    _bill(loaded, settings, 1)
    book = cost_codes.load(settings)
    signature = cost_codes._stamp(book, loaded.get_email("m1"))
    loaded.save_cost_coding("m1", status="suggested", codes=[{"code": "5003.100", "description": ""}], signature=signature)
    loaded.set_state(cost_codes.SIGNATURE_KEY, book.signature)
    _ready(page, f"{site}/app/mail/m1")
    confirm = page.locator("#rd-coding").get_by_role("button", name="Confirm code")
    confirm.wait_for()
    # Confirmed with another code in a second window, which this one hasn't heard of.
    cost_codes.revise(loaded, settings, "m1", ["5007.100"])
    confirm.click()
    page.locator(".toast", has_text="already confirmed").wait_for()
    page.locator("#rd-coding .tag", has_text="Confirmed").wait_for()
    assert [item["code"] for item in loaded.cost_coding("m1")["codes"]] == ["5007.100"]
