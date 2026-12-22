"""A list with nothing in it says why, in both views."""

from __future__ import annotations

import pytest

from controller_inbox import web
from liveserver import serving
from test_vendors import ours  # noqa: F401 (a fixture)


@pytest.mark.browser
@pytest.mark.parametrize(
    "address, said, not_said",
    [
        ("/inbox", "No mail yet.", "matches this filter"),
        ("/inbox?q=zebra", "No mail matches this filter.", "No mail yet."),
        ("/folder/important", "Nothing in this folder needs you.", "matches this filter"),
        ("/coding", "No AP invoices here yet.", "every AP invoice is confirmed"),
        ("/app", "No mail yet.", "Nothing needs you right now."),
        ("/app/coding", "No AP invoices here yet.", "every AP invoice is confirmed"),
    ],
)
def test_with_no_mail_each_list_says_so(store, ours, page, address, said, not_said):  # noqa: F811
    with serving(web.create_app(ours, store)) as base:
        page.goto(base + address)
        page.wait_for_selector(f"text={said} >> visible=true")
        assert page.locator(f"text={not_said} >> visible=true").count() == 0
