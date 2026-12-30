"""A working day by keyboard alone, in a real browser: a held key acts once, and the keys keep their place."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright")

from controller_inbox import web  # noqa: E402
from liveserver import serving  # noqa: E402
from test_workspace_lists_browser import _ready  # noqa: E402

pytestmark = pytest.mark.browser

# Not on the page's body: the keys are somewhere, and Tab goes on from there.
KEYS_PLACED = "() => document.activeElement !== document.body"


def _hold_enter(page, times: int = 6) -> None:
    for _ in range(times):
        page.keyboard.down("Enter")  # from the second on, the browser says it is a repeat
        page.wait_for_timeout(350)
    page.keyboard.up("Enter")
    page.wait_for_timeout(500)


def test_enter_held_on_a_task_box_ticks_it_once(site, page):
    """Holding Enter ticked the task, opened it again, ticked it... for as long as the key was down."""
    _ready(page, f"{site}/app/mail/demo-approval")
    page.wait_for_selector(".rd-tasks .task-check")
    sent = []
    page.on("request", lambda r: sent.append(r.url) if r.method == "POST" else None)
    page.locator(".rd-tasks .task-check").first.focus()
    _hold_enter(page)
    assert len([url for url in sent if "/api/tasks/" in url]) == 1, sent


def test_esc_in_a_reply_leaves_the_keys_at_the_reply(site, page):
    _ready(page, f"{site}/app/mail/demo-approval")
    page.get_by_role("button", name="Draft reply", exact=True).focus()
    page.keyboard.press("Enter")
    page.wait_for_function("() => document.activeElement.matches('.draft-text') && document.activeElement.value")
    page.keyboard.press("Escape")
    assert page.evaluate("document.activeElement.matches('.draft')")
    page.keyboard.press("Tab")
    assert page.evaluate("Boolean(document.activeElement.closest('.draft'))")
    # A second Esc, from the box, closes the email as before.
    page.keyboard.press("Escape")
    page.wait_for_function("() => !location.pathname.startsWith('/app/mail/')")


@pytest.fixture
def empty_site(settings, store):
    with serving(web.create_app(settings, store)) as base:
        yield base


@pytest.mark.parametrize("path", ["/app", "/app/settings", "/", "/settings"])
def test_loading_the_sample_keeps_the_keys_on_the_page(empty_site, page, path):
    page.goto(empty_site + path)
    if path == "/app/settings":
        page.click(".set-fold > summary")
    button = page.get_by_role("button", name="Load sample mailbox").first
    button.wait_for()
    page.wait_for_load_state("networkidle")
    button.focus()
    with page.expect_navigation():
        page.keyboard.press("Enter")
    page.wait_for_load_state("networkidle")
    page.wait_for_function(KEYS_PLACED)


@pytest.mark.parametrize("path, name", [("/settings", "Process new mail"), ("/digest", "Write today's digest"), ("/coding", "Check invoices again")])
def test_a_button_that_loads_the_page_again_keeps_the_keys_on_it(site, page, path, name):
    page.goto(site + path)
    button = page.get_by_role("button", name=name).first
    button.focus()
    with page.expect_navigation():
        page.keyboard.press("Enter")
    page.wait_for_load_state("load")
    page.wait_for_function(KEYS_PLACED, timeout=5000)


@pytest.mark.parametrize("path, name", [("/app/coding", "Check invoices again"), ("/app/settings", "Process new mail")])
def test_a_workspace_button_busy_with_its_work_keeps_the_keys(site, page, path, name):
    """The button was switched off while it worked, which dropped the keyboard off the page."""
    page.goto(site + path)
    button = page.locator("#reader").get_by_role("button", name=name)
    button.focus()
    with page.expect_response(lambda r: r.request.method == "POST"):
        page.keyboard.press("Enter")
    page.wait_for_timeout(1500)
    assert page.evaluate("document.activeElement.textContent.trim()") == name
