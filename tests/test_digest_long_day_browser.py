"""The Digest page in the workspace, in a real Chromium."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright")

from controller_inbox import services  # noqa: E402

pytestmark = pytest.mark.browser


def test_the_overdue_box_does_not_say_nothing_is_overdue_beside_an_overdue_check(site, page, loaded, settings):
    """The only overdue task is the phone call about held mail: the headline counts it, and the box said "Nothing
    overdue." (the classic page points to the held mail)."""
    with loaded.connect() as conn:
        conn.execute("UPDATE action_items SET due_date = NULL WHERE source != 'fraud_rule'")
        conn.execute("UPDATE action_items SET due_date = '2026-09-18' WHERE source = 'fraud_rule'")
    services.write_digest(loaded, settings, services.board_day(loaded, settings), services.datetime.now(settings.tz))
    page.goto(f"{site}/app/digest")
    page.wait_for_selector("body.ready")
    box = page.locator("#reader section.card", has=page.get_by_role("heading", name="Overdue", exact=True))
    box.wait_for()
    assert "Only the check of held email, listed above." in box.inner_text()
    assert "Nothing overdue." not in box.inner_text()
