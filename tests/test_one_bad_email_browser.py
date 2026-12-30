"""An email whose words can't be gone through again still opens, in both views, and says what is missing."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright")

from controller_inbox import bills, fraud, links, semantic, statements, vendor_page  # noqa: E402
from controller_inbox.web import create_app  # noqa: E402
from liveserver import serving  # noqa: E402
from test_one_bad_email import _fails_for, _file_bill, _held_and_passed_on  # noqa: E402

pytestmark = pytest.mark.browser


@pytest.mark.parametrize("path", ["/app/mail/", "/inbox/"])
def test_the_page_opens_with_its_parts_missing(store, settings, page, path, monkeypatch):
    _file_bill(store, settings, "one", "AB-1", "$1,200.00")
    for module, name in ((bills, "paying"), (bills, "read_facts"), (bills, "copies"), (links, "related"), (semantic, "file_states"), (statements, "check"), (vendor_page, "links_of")):
        monkeypatch.setattr(module, name, lambda *args, **kwargs: 1 / 0)
    with serving(create_app(settings, store)) as base:
        page.goto(f"{base}{path}one")
        page.get_by_text("part of what this page shows of it is missing").wait_for()
        page.get_by_text("Please see the attached.").first.wait_for()
        page.get_by_text("Its files couldn't be listed here").wait_for()


@pytest.mark.parametrize("path", ["/app/mail/", "/inbox/"])
def test_the_page_shows_it_as_held_when_that_cannot_be_told(store, settings, page, path, monkeypatch):
    _held_and_passed_on(store, settings)
    _fails_for(monkeypatch, fraud, "_held_in", "j1")
    with serving(create_app(settings, store)) as base:
        page.goto(f"{base}{path}j1")
        page.get_by_text("so it is shown as if it were held itself").wait_for()
        page.get_by_text("Please pay this one with Tuesday's run", exact=False).or_(page.get_by_text("please pay this one with")).first.wait_for()
        assert not page.get_by_role("link", name="Download", exact=True).count()
