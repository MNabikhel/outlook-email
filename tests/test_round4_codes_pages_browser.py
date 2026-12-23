"""AP coding and settings pages in a real browser, as an accountant reads them."""

from __future__ import annotations

import pytest

from controller_inbox import cost_codes
from test_click_during_a_run import _bill, _codes
from test_round4_codes_taught import _arrive, _first, _show, client  # noqa: F401, F811 (client is a fixture)
from test_workspace_lists_browser import _ready

pytestmark = pytest.mark.browser


@pytest.mark.parametrize("path, panel", [("/app/mail/m1", "#rd-coding"), ("/inbox/m1", "#coding")])
def test_codes_offered_are_not_also_said_to_be_missing(site, page, loaded, settings, path, panel):
    """A description kept under several codes: they are offered, so the panel can't say none matches."""
    _codes(settings, ("7001.100", "Rebar steel Reno"), ("7002.100", "Rebar steel Reno"))
    _bill(loaded, settings, 1)
    cost_codes.refresh(loaded, settings, force=True)
    coding = loaded.cost_coding("m1")
    assert not coding["codes"] and len(coding["others"]) > 1
    page.goto(site + path)
    box = page.locator(panel)
    box.get_by_text("Also possible:").wait_for()
    said = box.inner_text()
    assert "no description matches" not in said
    assert "none is chosen for you" in said


def test_the_save_message_names_whose_next_files_keep_their_own_date(client, settings, store):  # noqa: F811
    """"Their next files" with nobody named before it leaves the reader to guess who."""
    email = _arrive(settings, store, 1, _first())
    said = _show(client, email, "due_date", "11/02/2026")["message"]
    assert "Pine Hollow’s next files" in said and "keep their own" in said


def test_where_a_code_came_from_reads_as_a_sentence(site, page, loaded, settings):
    _codes(settings)
    _bill(loaded, settings, 1)
    cost_codes.revise(loaded, settings, "m1", ["5007.100"])
    _ready(page, f"{site}/app/mail/m1")
    said = page.locator("#rd-coding .codes small")
    said.wait_for()
    assert said.inner_text() == "Chosen by you"
