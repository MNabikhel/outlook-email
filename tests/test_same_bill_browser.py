"""The answers under "Same number as ..." in a real browser, in both views: each does what it says."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright")

from controller_inbox.web import create_app  # noqa: E402
from liveserver import serving  # noqa: E402
from test_same_bill import flagged, read  # noqa: E402

pytestmark = pytest.mark.browser


@pytest.mark.parametrize("path", ["/app/mail/", "/inbox/"])
@pytest.mark.parametrize(("amount", "button", "said", "closed"), [
    ("1,200.00", "Same bill: close this copy", "Closed as another copy", "again"),
    ("1,650.00", "Same bill: keep this one, close the other", "The other one is closed", "first"),
    ("1,650.00", "Same bill: keep the other, close this one", "Closed as another copy", "again"),
    ("1,650.00", "Different bills", "Saved as a different bill", ""),
])
def test_each_answer_is_saved(store, settings, page, path, amount, button, said, closed):
    emails = {"first": read(store, settings, "a"), "again": read(store, settings, "b", amount=amount, hours=5)}
    with serving(create_app(settings, store)) as base:
        page.goto(f"{base}{path}{emails['again']}")
        page.get_by_role("button", name=button).click()
        page.get_by_text(said).first.wait_for()
        assert {name for name, email_id in emails.items() if store.is_done(email_id)} == ({closed} if closed else set())
        assert not flagged(store, emails["again"])[1], "its task to look at the two is done"
