"""Undo, "Not done" and coming back from Later put an email and its tasks back exactly as they were, also after CloseDesk
was started again and when the email was read or filed again meanwhile."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from controller_inbox import bills, later, services, web
from controller_inbox.fraud import attachments_locked
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.overnight import waiting_for_reading
from controller_inbox.pipeline import process_message
from controller_inbox.reading import apply_bionic_reading
from controller_inbox.store import Store
from helpers import PAGE, unwatched

NOW = datetime(2026, 9, 22, 12, 0, tzinfo=timezone.utc)
TODAY = date(2026, 9, 22)
ASKS = "Hi Bill,\n\nCould you approve the PO change for the Reno job by Friday, September 25? Also please send me the signed W-9 for Reno Steel.\n\nThanks,\nDana"
BILL = "Hi,\n\nInvoice RS-{} for the Reno steel is below. Total $1,234.00, due {}.\n\nThanks"
READING = {
    "category": "approval_request", "importance": "high", "folder": "important", "summary": "Dana asks you to approve the PO change.", "why": "x",
    "actions": [{"title": "Decide on the Reno purchase order change", "due": "2026-09-25", "priority": "high"},
                {"title": "Send Dana the signed W-9 form", "due": None, "priority": "medium"}],
}


def _mail(store, settings, email_id, subject="PO change for the Reno job", body=ASKS, sender="dana@taz.com", when=NOW, files=(), now=NOW):
    process_message(
        RawMessage(id=email_id, subject=subject, sender_name="Dana", sender_email=sender, received_at=when, body_text=body, body_preview=body[:200],
                   has_attachments=bool(files), source="folder", internet_message_id=f"<{email_id}@x>", attachments=list(files)),
        store, settings, now=now,
    )
    return store.get_email(email_id)


def _as_is(store, email_id):
    """Everything Done and Later change on an email, and its tasks."""
    with store.connect() as conn:
        row = conn.execute("SELECT COALESCE(done_at, ''), COALESCE(later_until, ''), COALESCE(later_back, '') FROM emails WHERE id = ?", (email_id,)).fetchone()
        tasks = conn.execute("SELECT id, title, status FROM action_items WHERE email_id = ? ORDER BY id", (email_id,)).fetchall()
    return tuple(row), [tuple(task) for task in tasks]


def _open(store, email_id):
    return sorted(action.title for action, email in store.list_actions() if email.id == email_id)


@pytest.mark.parametrize("restarted", [False, True])
def test_undoing_done_puts_an_email_back_under_later(store, settings, restarted):
    _mail(store, settings, "a")
    later.put_away(store, "a", "2026-10-20", TODAY)
    before = _as_is(store, "a")
    services.mark_done(store, "a", True)
    services.mark_done(store, "a", True)  # pressed in a second window too
    assert store.is_done("a") and not store.later_day("a")
    if restarted:
        store = Store(settings.db_path)
    services.mark_done(store, "a", False)
    assert _as_is(store, "a") == before


@pytest.mark.parametrize("first", ["done", "away", "back", "new"])
def test_undoing_later_puts_an_email_back_as_it_was(store, settings, first):
    """One marked done was not done after Later and Undo, its tasks open again."""
    email = _mail(store, settings, "a")
    if first == "done":
        services.set_task_status(store, settings, email.actions[0].id, "done", TODAY)  # ticked by itself, before
        services.mark_done(store, "a", True)
    elif first == "away":
        later.put_away(store, "a", "2026-10-20", TODAY)
    elif first == "back":
        later.put_away(store, "a", "2026-09-23", TODAY)
        store.wake_later("2026-09-24")
    before, was = _as_is(store, "a"), store.later_day("a")
    later.put_away(store, "a", "2026-09-28", TODAY)
    store = Store(settings.db_path)
    put = later.put_away(store, "a", was, TODAY, undo=True)
    assert _as_is(store, "a") == before
    assert put.message == {"done": "Marked done again.", "away": "Put away until Tue Oct 20 again."}.get(first, "It is back.")
    if first == "done":  # and Not done opens what Done had closed, not the one ticked before
        services.mark_done(store, "a", False)
        assert email.actions[0].title not in _open(store, "a") and len(_open(store, "a")) == len(email.actions) - 1


def test_undoing_bring_back_now_puts_it_away_again(store, settings):
    _mail(store, settings, "a")
    later.put_away(store, "a", "2026-10-20", TODAY)
    before = _as_is(store, "a")
    later.put_away(store, "a", "", TODAY)
    later.put_away(store, "a", "2026-10-20", TODAY, undo=True)
    assert _as_is(store, "a") == before


def test_undoing_one_thing_after_another_goes_back_through_each(store, settings):
    """Only the last Later could be undone: the one before it left the email put away, or not done, whatever it had been."""
    email = _mail(store, settings, "a")
    services.set_task_status(store, settings, email.actions[0].id, "done", TODAY)
    services.mark_done(store, "a", True)
    seen, undone = [], []
    for until in ("2026-09-28", "done", "2026-10-05", "2026-10-05", "2026-10-20", "", "2026-10-06"):
        seen.append(_as_is(store, "a"))
        undone.append(None if until == "done" else store.later_day("a"))
        if until == "done":
            services.mark_done(store, "a", True)
        else:
            later.put_away(store, "a", until, TODAY)
    while seen:
        was = undone.pop()
        if was is None:
            services.mark_done(store, "a", False)
        else:
            later.put_away(store, "a", was, TODAY, undo=True)
        assert _as_is(store, "a") == seen.pop(), f"{len(seen)} changes left"


def test_undoing_later_on_a_done_email_closes_the_call_ticked_before_it(store, settings):
    _mail(store, settings, "a")
    with store.connect() as conn:  # the last one ticked, which closed the email: a call to make about a payment
        conn.execute("UPDATE action_items SET source = 'caution_rule' WHERE email_id = 'a'")
    for action in store.get_email("a").actions:
        services.set_task_status(store, settings, action.id, "done", TODAY)
    assert store.is_done("a")
    before = _as_is(store, "a")
    later.put_away(store, "a", "2026-09-28", TODAY)
    later.put_away(store, "a", "", TODAY, undo=True)
    assert _as_is(store, "a") == before


def test_a_call_ticked_after_its_email_was_done_is_opened_again_by_itself(store, settings):
    """Undoing the tick put the whole email back to do."""
    email = _mail(store, settings, "a")
    with store.connect() as conn:
        conn.execute("UPDATE action_items SET source = 'caution_rule' WHERE id = ?", (email.actions[0].id,))
    services.mark_done(store, "a", True)
    before = _as_is(store, "a")
    services.set_task_status(store, settings, email.actions[0].id, "done", TODAY)
    services.set_task_status(store, settings, email.actions[0].id, "open", TODAY)
    assert _as_is(store, "a") == before and store.call_left("a")


def test_a_task_opened_again_on_an_email_that_had_come_back_is_on_today(store, settings):
    """It had left Today for good: too old to be new, with nothing saying it had come back."""
    email = _mail(store, settings, "a")
    later.put_away(store, "a", "2026-09-28", TODAY)
    store.wake_later("2026-09-28")
    services.mark_done(store, "a", True)
    services.set_task_status(store, settings, email.actions[0].id, "open", date(2026, 9, 28))
    assert store.back_days() == {"a": "2026-09-28"}


def test_undoing_later_leaves_what_was_done_since(store, settings):
    _mail(store, settings, "a")
    later.put_away(store, "a", "2026-09-28", TODAY)
    services.mark_done(store, "a", True)
    later.put_away(store, "a", "", TODAY, undo=True)
    assert store.is_done("a"), "done in another window meanwhile: it stays done"


def test_a_reading_of_an_email_marked_done_opens_no_tasks(store, settings):
    """The finished work was back in Tasks, in the model's words."""
    _mail(store, settings, "a")
    services.mark_done(store, "a", True)
    apply_bionic_reading(store, "a", READING, settings.tz)
    assert store.is_done("a") and _open(store, "a") == [] and store.counts()["open_actions"] == 0
    services.mark_done(store, "a", False)
    assert _open(store, "a") == ["Decide on the Reno purchase order change", "Send Dana the signed W-9 form"], "each once"


def test_a_reading_of_an_email_put_away_waits_with_it_and_has_each_task_once(store, settings):
    _mail(store, settings, "a")
    later.put_away(store, "a", "2026-09-28", TODAY)
    assert [email.id for email in waiting_for_reading(store, 5)] == ["a"]
    apply_bionic_reading(store, "a", READING, settings.tz)
    assert _open(store, "a") == [], "quiet until the day"
    store.wake_later("2026-09-28")
    assert _open(store, "a") == ["Decide on the Reno purchase order change", "Send Dana the signed W-9 form"]


def test_a_task_ticked_before_a_reading_stays_done(store, settings):
    email = _mail(store, settings, "a")
    later.put_away(store, "a", "2026-09-28", TODAY)
    ticked = email.actions[0]
    services.set_task_status(store, settings, ticked.id, "done", TODAY)
    apply_bionic_reading(store, "a", READING, settings.tz)
    store.wake_later("2026-09-28")
    assert next(item for item in store.get_email("a").actions if item.id == ticked.id).status.value == "done"


def test_an_invoice_put_away_and_then_held_comes_back_with_only_the_phone_check(store, settings):
    """It came back with "Code and enter invoice" open beside the warning to phone first."""
    for n in (1, 2):
        _mail(store, settings, f"a{n}", f"Invoice RS-400{n}", BILL.format(f"400{n}", "October 20, 2026"), sender="ar@redline-stee1.com")
    later.put_away(store, "a1", "2026-10-19", TODAY)
    services.fraud_verdict(store, settings, "a2", "fraud:domain", now=NOW)
    store.wake_later("2026-09-22")
    assert attachments_locked(store.get_email("a1")) and not store.later_day("a1")
    assert _open(store, "a1") == ["Don't pay or reply: you reported this sender as fraud"]


@pytest.mark.parametrize("away", [False, True])
def test_an_email_done_or_away_when_it_was_held_has_its_tasks_once_it_is_cleared(store, settings, away):
    _mail(store, settings, "a", "Invoice RS-4001", BILL.format("4001", "October 20, 2026"), sender="ar@redline.com")
    if away:
        later.put_away(store, "a", "2026-10-19", TODAY)
    services.fraud_verdict(store, settings, "a", "fraud", now=NOW)
    if not away:
        assert _open(store, "a") == ["Don't pay or reply: you marked this email as fraud"]
        services.mark_done(store, "a", True)
        assert _open(store, "a") == [], "the check was answered: done deals with it"
        services.mark_done(store, "a", False)
        assert _open(store, "a") == ["Don't pay or reply: you marked this email as fraud"], "and Undo brings it back"
        services.mark_done(store, "a", True)
    services.fraud_verdict(store, settings, "a", "safe", now=NOW)
    if away:
        store.wake_later("2026-10-19")
    assert any(title.startswith("Code and enter invoice") for title in _open(store, "a")), "nobody could have entered it while it was held"


def _invitation(method, sequence, status):
    text = (
        f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//x\r\nMETHOD:{method}\r\nBEGIN:VEVENT\r\nUID:meet-1@taz.com\r\nSEQUENCE:{sequence}\r\nSTATUS:{status}\r\n"
        "DTSTAMP:20260922T100000Z\r\nDTSTART:20260930T150000Z\r\nDTEND:20260930T160000Z\r\nSUMMARY:Close review\r\nORGANIZER;CN=Dana:mailto:dana@taz.com\r\n"
        "ATTENDEE:mailto:bill@taz.com\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    ).encode()
    return RawAttachment(id="a1", filename="invite.ics", content_type="text/calendar", size_bytes=len(text), content=text)


def test_a_cancelled_meeting_put_away_doesnt_come_back_asking_for_an_answer(store, settings):
    _mail(store, settings, "q", "Close review", "Close review meeting.", files=[_invitation("REQUEST", 0, "CONFIRMED")])
    assert _open(store, "q") == ["Accept or decline: Close review"]
    later.put_away(store, "q", "2026-09-28", TODAY)
    soon = NOW + timedelta(hours=1)
    _mail(store, settings, "x", "Cancelled: Close review", "Close review meeting.", when=soon, files=[_invitation("CANCEL", 1, "CANCELLED")], now=soon)
    store.wake_later("2026-09-28")
    assert _open(store, "q") == []


def test_a_task_opened_again_waits_with_its_email_and_says_so(client, loaded):
    later.put_away(loaded, "demo-approval", "2026-12-30", TODAY)
    task = loaded.get_email("demo-approval").actions[0].id
    client.post(f"/api/tasks/{task}", json={"status": "done"}, headers=PAGE)
    opened = loaded.counts()["open_actions"]
    said = client.post(f"/api/tasks/{task}", json={"status": "open"}, headers=PAGE).json()
    assert said["message"] == "Its email is put away until Wed Dec 30: the task comes back with it."
    assert said["status"] == "snoozed" and said["counts"]["open_actions"] == opened, "it isn't in the open tasks, now or after the next page"
    client.post(f"/api/tasks/{task}", json={"status": "done"}, headers=PAGE)
    classic = client.post(f"/actions/{task}/reopen", follow_redirects=False)
    assert "notice=task-later" in classic.headers["location"]
    assert "comes back with its email" in client.get(classic.headers["location"]).text
    loaded.wake_later("2026-12-30")
    assert next(item for item in loaded.get_email("demo-approval").actions if item.id == task).status.value == "open"


def test_undoing_done_says_the_email_is_put_away_again(client, loaded):
    client.post("/api/mail/demo-approval/later", json={"until": "2026-12-30"}, headers=PAGE)
    client.post("/api/mail/demo-approval/done", json={"done": True}, headers=PAGE)
    said = client.post("/api/mail/demo-approval/done", json={"done": False}, headers=PAGE).json()
    assert said["message"] == "Put away until Wed Dec 30 again." and loaded.later_day("demo-approval") == "2026-12-30"
    client.post("/inbox/demo-approval/done")
    back = client.post("/inbox/demo-approval/done?undo=1", follow_redirects=False)
    assert "notice=later-again" in back.headers["location"] and loaded.later_day("demo-approval") == "2026-12-30"


def test_marking_the_old_bills_done_leaves_one_put_away_until_later(store, settings):
    today = date.today()
    until = (today + timedelta(days=20)).isoformat()
    for n in range(3):
        _mail(store, settings, f"old{n}", f"Invoice OLD-90{n}", BILL.format(f"90{n}", "March 2, 2026"), sender=f"ar@vendor{n}.com", when=NOW - timedelta(days=240))
    later.put_away(store, "old0", until, today)
    client = TestClient(web.create_app(settings, store))
    board = client.get("/api/bills", headers=PAGE).json()
    assert (board["old"], board["old_to_clear"]) == (3, 2)
    page = client.get("/bills").text
    assert "Mark the other 2 done" in page and "1 put away until later stays here." in page
    marked = client.post("/api/bills/old/done", json={}, headers=PAGE).json()["bills"]
    assert {bill["id"] for bill in marked} == {"old1", "old2"} and not store.is_done("old0") and store.later_day("old0") == until
    assert "/bills/old/done" not in client.get("/bills").text, "nothing left for the button to do"
    client.post("/api/bills/old/done", json={"undo": marked}, headers=PAGE)
    assert not store.is_done("old1") and "Mark the other 2 done" in client.get("/bills").text


def test_a_bill_put_back_on_an_email_put_away_is_quiet_with_it(store, settings):
    _mail(store, settings, "a", "Invoice RS-4001", BILL.format("4001", "October 20, 2026"), sender="ar@redline.com")
    later.put_away(store, "a", "2026-10-19", TODAY)
    before = _as_is(store, "a")
    key = next(bill["key"] for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"])
    for mark in ("done", "not_bill"):
        services.mark_bill(store, settings, "a", key, mark, TODAY)
        services.mark_bill(store, settings, "a", key, "", TODAY)
        assert _as_is(store, "a") == before, mark


def test_a_database_from_the_version_before_works_on(store, settings):
    """An email put away or marked done by it has no note yet of how it was: Undo does what it did then."""
    _mail(store, settings, "a")
    _mail(store, settings, "b", "PO change 2")
    later.put_away(store, "a", "2026-10-20", TODAY)
    services.mark_done(store, "b", True)
    with store.connect() as conn:
        unwatched(conn)
        for column in ("done_later", "later_was"):
            conn.execute(f"ALTER TABLE emails DROP COLUMN {column}")
    store = Store(settings.db_path)
    services.mark_done(store, "b", False)
    assert not store.is_done("b") and len(_open(store, "b")) == len(store.get_email("b").actions)
    before = _as_is(store, "a")
    services.mark_done(store, "a", True)
    services.mark_done(store, "a", False)
    assert _as_is(store, "a") == before
    later.put_away(store, "a", "", TODAY, undo=True)
    assert not store.later_day("a") and len(_open(store, "a")) == len(store.get_email("a").actions)


@pytest.mark.parametrize("page", ["workspace", "classic"])
def test_undo_of_done_says_so_when_a_task_was_reopened_since(client, loaded, page):
    """Done here, a task reopened in another tab, then Undo here: the others stay ticked, so it isn't "Undone"."""
    client.post("/api/mail/demo-pbc/done", json={"done": True}, headers=PAGE)
    reopened = loaded.get_email("demo-pbc").actions[0].id
    client.post(f"/actions/{reopened}/reopen")
    before = {item.id: item.status for item in loaded.get_email("demo-pbc").actions}
    if page == "workspace":
        answer = client.post("/api/mail/demo-pbc/done", json={"done": False}, headers=PAGE)
        assert answer.status_code == 400
        said = answer.json()["detail"]
    else:
        back = client.post("/inbox/demo-pbc/done?undo=1", headers={"accept": "text/html", **PAGE}, follow_redirects=False)
        assert back.status_code == 303 and "notice=done-changed" in back.headers["location"]
        said = client.get(back.headers["location"]).text
    assert "isn&#39;t marked done any more" in said or "isn't marked done any more" in said
    assert {item.id: item.status for item in loaded.get_email("demo-pbc").actions} == before
