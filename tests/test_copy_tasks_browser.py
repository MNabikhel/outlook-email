"""The line on a copy's task in a real browser, in both views: it is there, and it opens the other email."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright")

from controller_inbox import services  # noqa: E402
from controller_inbox.web import create_app  # noqa: E402
from liveserver import serving  # noqa: E402
from test_copy_tasks import DONE_ONE, twice  # noqa: E402

pytestmark = pytest.mark.browser


@pytest.mark.parametrize(("path", "opened"), [
    ("/app", "/app/mail/first"), ("/app/tasks", "/app/mail/first"), ("/app/mail/copy", "/app/mail/first"),
    ("/", "/inbox/first"), ("/actions", "/inbox/first"), ("/inbox/copy", "/inbox/first"),
])
def test_the_copy_line_opens_the_other_one(store, settings, page, path, opened):
    twice(store, settings)
    services.mark_done(store, "first", True)
    with serving(create_app(settings, store)) as base:
        page.goto(base + path)
        page.get_by_text(DONE_ONE).first.click()
        page.wait_for_url(f"**{opened}*")
