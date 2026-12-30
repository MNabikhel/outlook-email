"""Undo and Confirm in the workspace: what a click puts back or confirms is what the page showed."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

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


def _open_after(page):
    """Open a row after the list's first that can be marked done; its email."""
    row = next(row for row in page.locator("#list .item").all()[1:] if "is-locked" not in row.get_attribute("class"))
    email = row.locator(".item-main").get_attribute("href").split("/mail/")[1].split("?")[0]
    row.click()
    page.wait_for_selector(f'.rd[data-email="{email}"]')
    return email


def _chosen(page):
    return page.locator("#list .item.is-sel .item-main").get_attribute("href").split("/mail/")[1].split("?")[0]


@pytest.mark.parametrize("how", ["z", "button"])
@pytest.mark.parametrize("path", ["app", "app/tasks", "app/folder/important"])
def test_undo_opens_the_email_it_put_back(site, page, loaded, path, how):
    """The row put back was highlighted while the next email stayed open, and e marked that one done."""
    _ready(page, f"{site}/{path}")
    first = _open_after(page)
    page.keyboard.press("e")
    page.wait_for_function("(id) => ![id, undefined].includes(document.querySelector('.rd[data-email]')?.dataset.email)", arg=first)
    page.wait_for_timeout(400)
    if how == "z":
        page.keyboard.press("z")
    else:
        page.locator(".toast").get_by_role("button", name="Undo", exact=True).click()
    page.wait_for_selector(f'.rd[data-email="{first}"]')
    page.wait_for_timeout(500)
    assert _chosen(page) == first and loaded.done_ids() == set()
    page.locator(".rd-bar").get_by_role("button", name="Done", exact=True).wait_for()
    page.keyboard.press("e")
    page.wait_for_timeout(500)
    assert loaded.done_ids() == {first}


def test_undo_leaves_another_email_opened_since_open_and_chosen(site, page, loaded):
    _ready(page, f"{site}/app/folder/important")
    first = _open_after(page)
    page.keyboard.press("e")
    page.wait_for_function("(id) => ![id, undefined].includes(document.querySelector('.rd[data-email]')?.dataset.email)", arg=first)
    page.wait_for_timeout(400)
    page.locator("#list .item").last.click()
    other = _chosen(page)
    page.wait_for_selector(f'.rd[data-email="{other}"]')
    page.keyboard.press("z")
    page.locator(".toast", has_text="Undone").wait_for()
    page.wait_for_timeout(400)
    assert page.locator(".rd[data-email]").get_attribute("data-email") == other == _chosen(page) and loaded.done_ids() == set()


def test_z_says_what_it_undid_without_what_is_no_longer_true(site, page, loaded):
    """"Undone: Task done: ... The bill stays in Bills to pay until you mark it done there."""
    _ready(page, f"{site}/app/tasks")
    emails = loaded.list_emails(limit=100)
    task = next(e.actions[0] for e in emails if len(e.actions) == 1 and e.actions[0].source == "invoice")
    title = task.title
    page.locator(f'#list .item[data-key="{task.id}"] .item-done').click()
    page.locator(".toast", has_text="Bills to pay").wait_for()
    page.keyboard.press("z")
    undone = page.locator(".toast", has_text="Undone").locator(".toast-text")
    undone.wait_for()
    assert undone.inner_text().startswith(f"Undone: Task done: {title[:40]}") and "Bills to pay" not in undone.inner_text()


def test_done_on_an_email_says_its_bill_is_off_bills_to_pay(site, page, loaded):
    _ready(page, f"{site}/app/mail/demo-missing-att")
    page.locator(".rd-bar").get_by_role("button", name="Done", exact=True).click()
    page.locator(".toast", has_text="Its bill is off Bills to pay too.").wait_for()


def test_z_again_undoes_the_one_before(site, page, loaded):
    """Three rows done too fast: z three times puts all three back, not only the last ("Nothing to undo")."""
    _ready(page, f"{site}/app/folder/informational")
    rows = [row.get_attribute("data-key") for row in page.locator("#list .item").all()]
    assert len(rows) >= 3
    page.keyboard.press("j")
    for left in range(2, -1, -1):
        page.keyboard.press("e")
        page.wait_for_function("(n) => document.querySelectorAll('#list .item').length === n", arg=len(rows) - 3 + left)
        page.wait_for_timeout(300)
    assert len(loaded.done_ids()) == 3
    for back in range(1, 4):
        page.keyboard.press("z")
        page.wait_for_function("(n) => document.querySelectorAll('#list .item:not(.leaving)').length === n", arg=len(rows) - 3 + back)
        page.locator(".toast", has_text="Undone").wait_for()
    page.wait_for_timeout(500)
    assert loaded.done_ids() == set() and [row.get_attribute("data-key") for row in page.locator("#list .item").all()] == rows
    page.keyboard.press("z")
    page.locator(".toast", has_text="Nothing to undo.").wait_for()


def test_z_twice_at_once_undoes_two_not_one_twice(site, page, loaded):
    _ready(page, f"{site}/app/folder/informational")
    page.keyboard.press("j")
    for done in (1, 2):
        page.keyboard.press("e")
        page.locator(".toast").get_by_role("button", name="Undo", exact=True).wait_for()
        page.wait_for_timeout(500)
        assert len(loaded.done_ids()) == done
    page.keyboard.press("z")
    page.keyboard.press("z")
    page.wait_for_timeout(1200)
    assert loaded.done_ids() == set()


@pytest.mark.parametrize("path", ["app", "app/folder/important"])
def test_undoing_later_opens_the_email_it_put_back(site, page, loaded, path):
    """The next email stayed open, and the one brought back had to be looked for."""
    _ready(page, f"{site}/{path}")
    first = _open_after(page)
    page.keyboard.press("l")
    page.get_by_role("dialog").get_by_role("button", name="Next week").click()
    page.wait_for_function("(id) => ![id, undefined].includes(document.querySelector('.rd[data-email]')?.dataset.email)", arg=first)
    page.wait_for_timeout(400)
    page.keyboard.press("z")
    page.wait_for_selector(f'.rd[data-email="{first}"]')
    page.wait_for_timeout(600)
    assert _chosen(page) == first and not loaded.later_day(first)
    page.locator(".rd-bar").get_by_role("button", name="Later", exact=True).wait_for()


def test_a_message_with_undo_waits_while_the_pointer_is_on_it(site, page, loaded):
    """It went after a few seconds also from under the pointer on its way to Undo."""
    _ready(page, f"{site}/app/folder/informational")
    page.locator("#list .item .item-done").first.click()
    undo = page.locator(".toast").get_by_role("button", name="Undo", exact=True)
    undo.hover()
    page.wait_for_timeout(7500)
    undo.click()
    page.wait_for_timeout(500)
    assert loaded.done_ids() == set()
    page.locator("#list .item .item-done").first.click()
    undo.hover()
    page.mouse.move(5, 5)
    undo.wait_for(state="detached", timeout=9000)


def test_z_names_the_task_it_marked_done_again(site, page, loaded):
    task = loaded.get_email(APPROVAL).actions[0]
    loaded.set_action_status(task.id, "done")
    _ready(page, f"{site}/app/tasks?status=done")
    page.keyboard.press("j")
    page.keyboard.press("e")
    page.locator(".toast", has_text="Task reopened.").wait_for()
    page.keyboard.press("z")
    page.locator(".toast", has_text=f"Undone: Task reopened: {task.title[:40]}").wait_for()


def test_z_tries_again_what_closedesk_did_not_answer(site, page, loaded):
    """CloseDesk was closed for a moment: z again undid the one before that, and the last one stayed done."""
    _ready(page, f"{site}/app/folder/informational")
    page.keyboard.press("j")
    after = []
    for _ in range(2):
        page.keyboard.press("e")
        page.locator(".toast").get_by_role("button", name="Undo", exact=True).wait_for()
        page.wait_for_timeout(500)
        after.append(loaded.done_ids())
    assert [len(ids) for ids in after] == [1, 2]
    page.route("**/done", lambda route: route.abort())
    page.keyboard.press("z")
    page.locator(".toast", has_text="isn't answering").wait_for()
    page.unroute("**/done")
    page.keyboard.press("z")
    page.locator(".toast", has_text="Undone").wait_for()
    assert loaded.done_ids() == after[0]


def test_z_right_after_done_undoes_that_one_and_not_the_one_before(site, page, loaded):
    """The Done still on its way was passed over: the email before it came back, and this one stayed done."""
    _ready(page, f"{site}/app/folder/informational")
    page.keyboard.press("j")
    page.keyboard.press("e")
    page.locator(".toast").get_by_role("button", name="Undo", exact=True).wait_for()
    page.wait_for_timeout(500)
    first = loaded.done_ids()
    held = []
    page.route("**/done", lambda route: route.continue_() if held else held.append(route))
    page.keyboard.press("e")
    page.wait_for_timeout(300)
    page.keyboard.press("z")
    page.wait_for_timeout(300)
    held[0].continue_()
    page.unroute("**/done")
    page.locator(".toast", has_text="Undone").wait_for()
    page.wait_for_timeout(300)
    assert len(first) == 1 and loaded.done_ids() == first


def test_a_message_stays_while_the_keys_are_on_it_though_the_pointer_left(site, page, loaded):
    _ready(page, f"{site}/app/folder/informational")
    page.locator("#list .item .item-done").first.click()
    undo = page.locator(".toast").get_by_role("button", name="Undo", exact=True)
    undo.focus()
    undo.hover()
    page.mouse.move(5, 5)
    page.wait_for_timeout(7500)
    assert undo.count()
    page.keyboard.press("Enter")
    page.wait_for_timeout(500)
    assert loaded.done_ids() == set()


def test_a_reply_closed_comes_back_with_z_once_its_message_has_gone(site, page, loaded):
    """Its words were gone for good with the message, and Draft reply started a new one."""
    _ready(page, f"{site}/app/mail/{APPROVAL}")
    text = page.locator(".draft .draft-text")
    page.get_by_role("button", name="Draft reply").click()
    page.wait_for_function("() => document.querySelector('.draft .draft-text')?.value")
    text.fill("We accrued 42,000. Tom")
    page.get_by_role("button", name="Close the draft").click()
    page.locator(".toast", has_text="Reply draft closed.").get_by_role("button", name="Dismiss").click()
    page.locator(".toast").wait_for(state="detached")
    # An email marked done since: z takes back the last one first.
    page.keyboard.press("e")
    page.locator(".toast", has_text="Marked done").wait_for()
    page.keyboard.press("z")
    page.locator(".toast", has_text="Undone: Marked done").wait_for()
    assert not text.count() and not loaded.done_ids()
    page.keyboard.press("z")
    page.locator(".toast", has_text="Undone: Reply draft closed: ").wait_for()
    if page.locator(".rd").get_attribute("data-email") != APPROVAL:
        page.goto(f"{site}/app/mail/{APPROVAL}")
    text.wait_for()
    assert text.input_value() == "We accrued 42,000. Tom"


def test_the_messages_of_later_and_undo_done_name_the_email(site, page, loaded):
    """Several put away one after another all said "Put away until Mon Dec 7.", and Undo is about one of them."""
    subject = loaded.get_email(APPROVAL).subject
    named = subject[:40]
    _ready(page, f"{site}/app/mail/{APPROVAL}")
    page.keyboard.press("l")
    page.get_by_role("dialog").get_by_role("button", name="Next week").click()
    page.locator(".toast", has_text="Put away until").filter(has_text=f": {named}").wait_for()
    _ready(page, f"{site}/app/mail/{APPROVAL}")  # the next one had opened
    page.get_by_role("button", name="Bring back", exact=True).click()
    page.locator(".toast", has_text=f"It is back: {named}").wait_for()
    loaded.set_done(APPROVAL, True)
    _ready(page, f"{site}/app/mail/{APPROVAL}")
    page.get_by_role("button", name="Undo done").click()
    page.locator(".toast", has_text=f"Back in its list: {named}").wait_for()


def test_a_bill_taken_off_is_named_with_its_number_and_its_vendor(site, page, loaded):
    """Two vendors can use one number, and a number alone doesn't say whose bill it was."""
    _ready(page, f"{site}/app/bills")
    row = page.locator(".item:has-text('Northwind Supplies')").first
    row.hover()
    row.get_by_role("button", name="Not a bill").click()
    page.locator(".toast", has_text="INV-10482 from Northwind Supplies is taken off: not a bill.").wait_for()


def test_z_goes_past_two_replies_that_took_each_others_place(site, page, loaded):
    """Each undo closed the other reply and counted as something new to undo: z only swapped the two."""
    _ready(page, f"{site}/app/mail/{APPROVAL}")
    text = page.locator(".draft .draft-text")
    for words in ("FIRST", "SECOND"):
        page.get_by_role("button", name="Draft reply").click()
        page.wait_for_function("() => document.querySelector('.draft .draft-text')?.value")
        text.fill(words)
        if words == "FIRST":
            page.get_by_role("button", name="Close the draft").click()
    page.locator("#list .items").focus()
    page.keyboard.press("z")
    page.wait_for_function("() => document.querySelector('.draft .draft-text')?.value === 'FIRST'")
    page.keyboard.press("z")
    page.locator(".toast", has_text="Nothing to undo.").wait_for()
    assert text.input_value() == "FIRST"
    # The other is one press away on its message.
    page.locator(".toast", has_text="Reply draft closed.").get_by_role("button", name="Undo").first.click()
    page.wait_for_function("() => document.querySelector('.draft .draft-text')?.value === 'SECOND'")
