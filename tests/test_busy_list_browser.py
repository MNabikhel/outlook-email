"""A list that takes long while new mail is being read says so, rather than showing grey shapes without a word."""

import pytest

pytestmark = pytest.mark.browser

WORDS = "CloseDesk is reading new mail"


def _state(running):
    def answer(route):
        reply = route.fetch()
        data = reply.json()
        if running:
            data["job"] = {**data["job"], "state": "running", "stage": "reading", "stage_label": "Reading new mail"}
        route.fulfill(response=reply, json=data)

    return answer


@pytest.mark.parametrize("running", [True, False])
def test_a_slow_list_says_why_only_while_mail_is_read(site, page, running):
    held = []
    page.route("**/api/state", _state(running))
    page.route("**/api/focus", held.append)  # the list is on its way for as long as the test likes
    page.clock.install()
    with page.expect_response("**/api/state"):
        page.goto(f"{site}/app")
    page.wait_for_selector("#list .sk-list")
    page.wait_for_selector(".rail nav a")
    page.clock.run_for(5000)
    said = page.locator("#list").get_by_text(WORDS)
    assert said.count() == (1 if running else 0)
    held[0].continue_()
    page.wait_for_selector("#list .items .item")
    assert page.locator("#list").get_by_text(WORDS).count() == 0
