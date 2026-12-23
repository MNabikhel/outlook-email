"""A list with nothing in it says why, in both views."""

from __future__ import annotations

import pytest

from controller_inbox import cost_codes, web
from liveserver import serving
from test_cost_codes import _invoice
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


@pytest.mark.browser
def test_an_invoice_says_the_cost_code_workbook_could_not_be_read_not_that_it_is_empty(settings, store, page):
    cost_codes.ensure_workbook(settings)
    cost_codes.workbook_path(settings).write_bytes(b"half synced")
    store.upsert_email(_invoice("u", text="Office supplies"))
    cost_codes.refresh(store, settings)
    with serving(web.create_app(settings, store)) as base:
        page.goto(base + "/app/mail/u")
        page.wait_for_selector("#rd-coding")
        said = page.inner_text("#rd-coding")
    assert "couldn't be read" in said and "workbook is empty" not in said
