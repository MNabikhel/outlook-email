"""The first screens in a real browser: no mail yet, and the sample mailbox giving way to your own."""

from __future__ import annotations

import pytest

from controller_inbox.overnight import run_overnight
from controller_inbox.web import create_app
from liveserver import chromium_path, serving
from test_first_screen import _drop
from test_month_end_browser import page  # noqa: F401  (fixture)

pytestmark = [pytest.mark.browser, pytest.mark.skipif(chromium_path() is None, reason="no Chromium on this machine")]


def test_tasks_with_no_mail_dont_say_everything_is_done(page, store, settings):  # noqa: F811
    with serving(create_app(settings, store)) as url:
        page.goto(url + "/app/tasks")
        page.get_by_text("They show here once your mail is in").wait_for()
        assert "Everything is done" not in page.inner_text("body")


def test_processing_your_own_mail_says_the_sample_is_gone(page, store, settings):  # noqa: F811
    with serving(create_app(settings, store)) as url:
        page.goto(url + "/app")
        page.get_by_role("button", name="Load sample mailbox").first.click()
        page.locator(".chip.sample").wait_for()
        _drop(settings)
        page.get_by_role("button", name="Process new mail").first.click()
        page.locator(".toast", has_text="The sample mailbox was removed").wait_for()
        page.locator(".chip.sample").wait_for(state="detached")


def test_tasks_all_done_still_say_so(page, store, settings):  # noqa: F811
    _drop(settings)
    run_overnight(store, settings)
    for action, _email in store.list_actions(status="open"):
        store.set_action_status(action.id, "done")
    with serving(create_app(settings, store)) as url:
        page.goto(url + "/app/tasks")
        page.get_by_text("No open tasks. Everything is done.").wait_for()
