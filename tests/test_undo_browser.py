"""Undo and Confirm in the workspace: what a click puts back or confirms is what the page showed."""

from __future__ import annotations

from datetime import date, timedelta

from controller_inbox import cost_codes, later
from test_click_during_a_run import _bill, _codes
from test_workspace_lists_browser import _ready

APPROVAL = "demo-approval"


def test_undoing_done_puts_an_email_back_under_later_and_says_so(site, page, loaded):
    until = (date.today() + timedelta(days=30)).isoformat()
    later.put_away(loaded, APPROVAL, until, date.today())
    _ready(page, f"{site}/app/later")
    page.locator("#list .item").first.click()
    page.get_by_role("button", name="Bring back", exact=True).wait_for()
    page.locator("#reader").get_by_role("button", name="Done", exact=True).click()
    page.get_by_role("button", name="Undo done").wait_for()
    page.locator(".toast").get_by_role("button", name="Undo", exact=True).click()
    page.locator(".toast", has_text="Put away until").wait_for()
    page.get_by_role("button", name="Bring back", exact=True).wait_for()
    assert loaded.later_day(APPROVAL) == until and not loaded.is_done(APPROVAL)


def test_undoing_later_on_an_email_marked_done_marks_it_done_again(site, page, loaded):
    loaded.set_done(APPROVAL, True)
    _ready(page, f"{site}/app/mail/{APPROVAL}")
    page.get_by_role("button", name="Undo done").wait_for()
    page.keyboard.press("l")
    page.get_by_role("dialog").get_by_role("button", name="Next week").click()
    page.get_by_role("button", name="Bring back", exact=True).wait_for()
    page.locator(".toast").get_by_role("button", name="Undo", exact=True).click()
    page.locator(".toast", has_text="Marked done again.").wait_for()
    page.get_by_role("button", name="Undo done").wait_for()
    assert loaded.is_done(APPROVAL)


def test_a_task_opened_again_on_an_email_put_away_stays_in_done(site, page, loaded):
    later.put_away(loaded, APPROVAL, (date.today() + timedelta(days=30)).isoformat(), date.today())
    task = loaded.get_email(APPROVAL).actions[0]
    loaded.set_action_status(task.id, "done")
    _ready(page, f"{site}/app/mail/{APPROVAL}")
    page.locator("#reader .rd-tasks li", has_text=task.title).locator(".task-check").click()
    page.locator(".toast", has_text="the task comes back with it").wait_for()
    assert next(item for item in loaded.get_email(APPROVAL).actions if item.id == task.id).status.value == "snoozed"


def test_confirm_confirms_the_code_shown_after_another_was_suggested(site, page, loaded, settings):
    _codes(settings)
    _bill(loaded, settings, 1)
    code = lambda number: {"code": number, "description": "", "source": "", "where": "", "evidence": ""}  # noqa: E731
    signature = cost_codes._stamp(cost_codes.load(settings), loaded.get_email("m1"))
    loaded.save_cost_coding("m1", status="suggested", codes=[code("5003.100")], signature=signature)
    loaded.set_state(cost_codes.SIGNATURE_KEY, cost_codes.load(settings).signature)
    _ready(page, f"{site}/app/mail/m1")
    page.locator("#rd-coding", has_text="5003.100").wait_for()
    loaded.save_cost_coding("m1", status="suggested", codes=[code("5007.100")], signature=signature)
    page.get_by_role("button", name="Confirm code").click()
    page.locator("#rd-coding", has_text="Confirmed").wait_for()
    assert [item["code"] for item in loaded.cost_coding("m1")["codes"]] == ["5003.100"]
