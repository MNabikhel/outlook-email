"""Later (later.py): an email put away until a day leaves Today, its folder and the open tasks, and comes back by itself."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox import later, services
from controller_inbox.digest import build_digest
from controller_inbox.services import Invalid, Missing
from helpers import PAGE

TODAY = date(2026, 9, 22)  # a Tuesday, the sample's day


def _digest(store, day=TODAY):
    from datetime import datetime, timezone

    return build_digest(store, as_of=day, generated_at=datetime.now(timezone.utc), save=False)


def _find(store, words):
    return next(email for email in store.list_emails(limit=-1) if words in email.subject)


def test_the_days_offered_are_the_next_working_day_next_week_after_the_close_and_before_it_is_due():
    said = [(c["until"], c["label"]) for c in later.choices(TODAY, "2026-10-05")]
    assert said == [
        ("2026-09-23", "Tomorrow"), ("2026-09-28", "Next week"), ("2026-10-01", "After September closes"),
        ("2026-10-02", "The day before it is due"),  # due on a Monday: the Friday before
    ]
    friday = [(c["until"], c["label"]) for c in later.choices(date(2026, 10, 30))]
    assert friday == [("2026-11-02", "Monday")], "Monday, next week and the first working day of November are one day"
    assert later.choices(TODAY, "2026-09-23") == later.choices(TODAY, None), "due tomorrow: no day before it is left"
    assert [c["day"] for c in later.choices(date(2026, 12, 30))] == ["Thu Dec 31", "Mon Jan 4, 2027"], "not New Year's Day"


@pytest.mark.parametrize("due", ["0001-01-01", "9999-12-31"])
def test_an_email_due_on_the_first_or_last_date_there_is_doesnt_stop_today(client, loaded, due):
    """Software that sends a blank date writes 0001-01-01: with one such email, Today was an error page, since the day
    before it is due was asked for."""
    email = loaded.get_email("demo-approval")
    with loaded.connect() as conn:
        conn.execute("UPDATE action_items SET due_date = ? WHERE email_id = ?", (due, email.id))
    assert later.choices(date(2026, 9, 22), "0001-01-01") == later.choices(date(2026, 9, 22))
    for page in ("/", "/actions", "/bills", f"/inbox/{email.id}", f"/inbox/{email.id}/preview", "/api/focus", "/api/bills", f"/api/mail/{email.id}",
                 f"/api/mail/{email.id}/later"):
        assert client.get(page, headers=PAGE).status_code == 200, page


def test_an_email_put_away_leaves_today_its_folder_and_the_open_tasks_and_comes_back_on_its_day(loaded):
    email = _find(loaded, "Please wire $8,400.00")
    before, tasks = loaded.counts(), len([a for a in email.actions])
    assert email.id in {row["email_id"] for row in _digest(loaded)["focus"]} and tasks
    put = later.put_away(loaded, email.id, "2026-09-28", TODAY)
    assert put.message.startswith("Put away until Mon Sep 28.")
    away = loaded.counts()
    assert away["later"] == 1 and away["important"] == before["important"] - 1 and away["open_actions"] == before["open_actions"] - tasks
    assert email.id not in {row["email_id"] for row in _digest(loaded)["focus"]}
    assert email.id not in {e.id for e in loaded.list_emails(folder="important", done=False, limit=-1)}
    assert email.id in {e.id for e in loaded.list_emails(limit=-1)}, "still in All mail and in search"
    # The day before: still away. On the day: back, on Today, though it is older than the digest's window by then.
    assert _digest(loaded, date(2026, 9, 27)) and loaded.counts()["later"] == 1
    row = next(row for row in _digest(loaded, date(2026, 9, 28))["focus"] if row["email_id"] == email.id)
    assert row["label"].startswith("Back today") and row["rank"] == 2, "right after the payment-change warning, however much is overdue"
    assert loaded.counts() == {**before, "later": 0}


def test_one_with_no_date_that_came_back_is_on_today_until_it_is_dealt_with(loaded):
    email = _find(loaded, "Quick question on the Q4 headcount")
    for action in email.actions:
        action.due_date = None
    loaded.upsert_email(email)
    for action, other in loaded.list_actions():  # the rest is dealt with: the list has seven places, overdue first
        if other.id != email.id:
            loaded.set_action_status(action.id, "done")
    later.put_away(loaded, email.id, "2026-10-01", TODAY)
    # CloseDesk wasn't opened that day: it is back at the next opening, and says since when.
    on = {row["email_id"]: row["label"] for row in _digest(loaded, date(2026, 10, 2))["focus"]}
    assert on[email.id] == "Back today"
    on = {row["email_id"]: row["label"] for row in _digest(loaded, date(2026, 10, 5))["focus"]}
    assert on[email.id] == "Back since Fri Oct 2"
    services.mark_done(loaded, email.id, True)
    assert email.id not in {row["email_id"] for row in _digest(loaded, date(2026, 10, 5))["focus"]}


def test_one_that_came_back_isnt_back_today_once_the_computer_clock_went_back_a_day(loaded):
    email = _find(loaded, "Lakeside Tooling")
    later.put_away(loaded, email.id, "2026-09-28", TODAY)
    label = lambda day: next(row["label"] for row in _digest(loaded, day)["focus"] if row["email_id"] == email.id)  # noqa: E731
    assert label(date(2026, 9, 28)).startswith("Back today")
    # The clock is put right, a day earlier: it stays on Today (it comes back once), and doesn't say it is today's.
    assert label(date(2026, 9, 27)).startswith("Back from Later")
    assert loaded.counts()["later"] == 0
    assert label(date(2026, 9, 28)).startswith("Back today"), "on the day itself it says so again"


def test_a_held_email_cant_be_put_away_and_one_held_since_is_back_at_once(loaded, settings):
    held = _find(loaded, "Updated wiring instructions")
    with pytest.raises(Invalid, match="possible payment fraud"):
        later.put_away(loaded, held.id, "2026-09-28", TODAY)
    other = _find(loaded, "Harbor Packaging")
    later.put_away(loaded, other.id, "2026-10-20", TODAY)
    services.fraud_verdict(loaded, settings, other.id, "fraud")
    digest = _digest(loaded)
    assert loaded.counts()["later"] == 0 and other.id in {item["id"] for item in digest["critical_alerts"]}


def test_a_day_that_isnt_one_or_is_past_or_years_away_is_refused(loaded):
    email = _find(loaded, "Payroll register")
    for day in ("2026-09-22", "2026-09-01", "2062-01-01", "tomorrow", "2026-02-30"):
        with pytest.raises(Invalid):
            later.put_away(loaded, email.id, day, TODAY)
    with pytest.raises(Missing):
        later.put_away(loaded, "nope", "2026-09-28", TODAY)
    assert loaded.counts()["later"] == 0


def test_putting_away_past_its_due_date_says_so(loaded):
    email = _find(loaded, "Please wire $8,400.00")
    put = later.put_away(loaded, email.id, "2026-10-20", TODAY)
    assert "It is due" in put.message and put.notice == "later-past-due"


def test_done_ends_later_and_a_new_reading_doesnt_bring_its_tasks_back_early(loaded):
    email = _find(loaded, "Payroll register")
    later.put_away(loaded, email.id, "2026-09-28", TODAY)
    # The local model read it meanwhile, and gave it a new task.
    from dataclasses import replace

    again = loaded.get_email(email.id)
    again.actions.append(replace(again.actions[0], id="new-task", title="Something the model found", status=type(again.actions[0].status).OPEN))
    loaded.upsert_email(again)
    loaded.wake_later(TODAY.isoformat())
    assert email.id not in {e.id for _a, e in loaded.list_actions()}
    services.mark_done(loaded, email.id, True)
    assert loaded.counts()["later"] == 0 and loaded.later_day(email.id) == ""


def test_the_workspace_puts_away_lists_and_brings_back(client, loaded):
    email = _find(loaded, "Payroll register")
    offered = client.get(f"/api/mail/{email.id}/later", headers=PAGE).json()
    assert offered["first"] == "2026-09-23" and offered["choices"][0]["label"] == "Tomorrow" and offered["until"] == ""
    reply = client.post(f"/api/mail/{email.id}/later", headers=PAGE, json={"until": "2026-09-28"}).json()
    assert reply["ok"] and reply["was"] == "" and reply["counts"]["later"] == 1
    assert [d["later"] for d in client.get("/api/later", headers=PAGE).json()["items"]] == ["Mon Sep 28"]
    assert client.get(f"/api/mail/{email.id}", headers=PAGE).json()["later"] == "Mon Sep 28"
    row = next(d for d in client.get("/api/mail", headers=PAGE).json()["items"] if d["id"] == email.id)
    assert row["later"] == "Mon Sep 28"
    assert client.post(f"/api/mail/{email.id}/later", headers=PAGE, json={"until": "2020-01-01"}).status_code == 400
    assert client.post(f"/api/mail/{email.id}/later", json={"until": ""}).status_code == 403
    reply = client.post(f"/api/mail/{email.id}/later", headers=PAGE, json={"until": ""}).json()
    assert reply["was"] == "2026-09-28" and reply["counts"]["later"] == 0


def test_the_classic_pages_put_away_and_bring_back_without_javascript(client, loaded):
    email, held = _find(loaded, "Please wire $8,400.00"), _find(loaded, "Updated wiring instructions")
    same = {"origin": "http://testserver"}
    assert f'action="/inbox/{email.id}/later"' in client.get("/").text
    assert f'action="/inbox/{held.id}/later"' not in client.get("/").text
    reply = client.post(f"/inbox/{email.id}/later", data={"until": "2026-09-28", "next": "/"}, headers=same, follow_redirects=False)
    assert reply.status_code == 303 and reply.headers["location"] == "/?notice=later-past-due", "the payment is due today"
    page = client.get("/later").text
    assert "Mon Sep 28" in page and "Please wire $8,400.00" in page
    assert "Put away until Mon Sep 28" in client.get(f"/inbox/{email.id}").text
    reply = client.post(f"/inbox/{held.id}/later", data={"until": "2026-09-28", "next": f"/inbox/{held.id}#fraud"}, headers=same, follow_redirects=False)
    assert reply.headers["location"] == f"/inbox/{held.id}?notice=later-held#fraud"
    client.post(f"/inbox/{email.id}/later", data={"next": "/later"}, headers=same)
    assert "Nothing is put away" in client.get("/later").text


def test_later_in_the_browser_by_key_by_button_and_undone(site, page):
    page.goto(f"{site}/app")
    page.wait_for_selector(".item")
    held = page.locator(".item").first
    page.keyboard.press("j")
    assert "Verify by phone" in held.inner_text()
    page.keyboard.press("l")
    page.wait_for_selector(".toast:has-text('possible payment fraud')")
    assert page.locator(".later-panel").count() == 0
    page.locator(".item:has-text('Lakeside Tooling') .item-main").click()
    page.click(".rd-bar button:has-text('Later')")
    page.wait_for_selector(".later-panel")
    page.keyboard.press("2")
    page.wait_for_selector(".toast:has-text('Put away until Mon Sep 28')")
    page.wait_for_function("() => document.querySelector('.rail-count[data-count=later]').textContent === '1'")
    page.click(".toast:has-text('Put away') .toast-action")
    page.wait_for_function("() => document.querySelector('.rail-count[data-count=later]').textContent === ''")
    page.wait_for_selector(".item:has-text('Lakeside Tooling') .tag-due_today")  # as it was, not "Back today"


def test_later_on_classic_today_opens_its_menu_and_not_the_email(site, page):
    page.goto(site + "/")
    page.locator(".focus-item:has-text('Lakeside Tooling') details.later summary").click()
    assert page.locator(".later-pop:visible").count() == 1 and not page.locator("#drawer").is_visible()
    page.keyboard.press("Escape")
    assert page.locator(".later-pop:visible").count() == 0
    page.locator(".focus-item:has-text('Lakeside Tooling') details.later summary").click()
    with page.expect_navigation():
        page.locator(".later-pop:visible button:has-text('Next week')").click()
    page.wait_for_selector(".toast:has-text('Put away until Mon Sep 28')")
    assert "Lakeside Tooling" not in page.locator(".notice").all_inner_texts()
    assert page.locator(".focus-item:has-text('Lakeside Tooling')").count() == 0
    with page.expect_navigation():
        page.click(".toast button:has-text('Undo')")
    # Back as it was, not "Back today".
    assert page.locator(".focus-item:has-text('Lakeside Tooling')").get_by_text("Due today").count() == 1
    assert page.locator(".rail nav a[href='/later'] i").count() == 0


def test_brought_back_from_classic_later_by_mistake_it_goes_back(site, page):
    page.goto(site + "/")
    page.locator(".focus-item:has-text('Lakeside Tooling') details.later summary").click()
    with page.expect_navigation():
        page.locator(".later-pop:visible button:has-text('Next week')").click()
    page.goto(site + "/later")
    with page.expect_navigation():
        page.click("button:has-text('Bring back now')")
    page.wait_for_selector(".toast:has-text('It is back')")
    assert page.locator(".later-list .subj").count() == 0
    with page.expect_navigation():
        page.click(".toast button:has-text('Undo')")
    assert "Lakeside Tooling" in page.inner_text(".later-list") and "Mon Sep 28" in page.inner_text(".later-list")


def test_an_undo_left_in_one_tab_doesnt_turn_round_what_another_did(client, loaded):
    email, same = _find(loaded, "Payroll register"), {"origin": "http://testserver"}
    said = f"/inbox/{email.id}/later"
    # Put away here, brought back in another tab, then Undo here: it stays back.
    for undo in (lambda: client.post(said, data={"undo": "away"}, headers=same), lambda: client.post(f"/api/mail/{email.id}/later", headers=PAGE, json={"until": "", "undo": True})):
        later.put_away(loaded, email.id, "2026-09-28", TODAY)
        later.put_away(loaded, email.id, "", TODAY)
        undo()
        assert loaded.later_day(email.id) == ""
    # Brought back here, put away again in another tab, then Undo here: it stays away until that day.
    later.put_away(loaded, email.id, "2026-10-05", TODAY)
    client.post(said, data={"undo": "back"}, headers=same)
    assert loaded.later_day(email.id) == "2026-10-05"
    client.post(said, data={"undo": "away"}, headers=same)
    assert loaded.later_day(email.id) == ""


@pytest.mark.parametrize("moved", [False, True])
def test_an_undo_of_later_leaves_what_another_tab_marked_done(client, loaded, moved):
    """Put away (and moved to another day) here, marked done in another tab, then Undo here: it stays done, and says so."""
    email, same = _find(loaded, "Payroll register"), {"origin": "http://testserver"}
    said, path = f"/api/mail/{email.id}/later", f"/inbox/{email.id}/later"
    was = ""
    if moved:
        later.put_away(loaded, email.id, "2026-09-28", TODAY)
        was = "2026-09-28"
    later.put_away(loaded, email.id, "2026-10-05", TODAY)
    client.post(f"/inbox/{email.id}/done", headers=same)
    answer = client.post(said, json={"until": was, "undo": True}, headers=PAGE).json()
    assert answer["message"] == "It has been marked done, so it stays done."
    assert loaded.is_done(email.id) and loaded.later_day(email.id) == ""
    back = client.post(path, data={"undo": "away"}, headers=same, follow_redirects=False)
    assert "notice=later-done" in back.headers["location"] and loaded.is_done(email.id)
    assert "It has been marked done, so it stays done." in client.get(back.headers["location"]).text
