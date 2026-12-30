"""Today's first line, its bar and when the day is done; ticking the last task; and the line on what came in."""

import sqlite3
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

from controller_inbox import bills, fraud, later, services, today
from controller_inbox.digest import FOCUS_LIMIT, build_digest
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.store import Store
from helpers import unwatched

DAY = date(2026, 9, 22)  # the sample's day, a Tuesday
FILED = {"parking", "newsletter", "password"}


@pytest.fixture
def stand(loaded, settings):
    """stand(day): what both Today pages show, drawn as they draw it."""
    def look(on=DAY):
        return today.board(loaded, settings, on, services.digest_now(loaded, settings, on, whole=True))
    return look


@pytest.fixture
def tick(loaded, settings):
    return lambda action_id, status="done": services.set_task_status(loaded, settings, action_id, status, DAY)


def rows(store, settings, on=DAY):
    return {row["email_id"]: row for row in services.digest_now(store, settings, on, whole=True)["focus"]}


def clear(store, settings, *, but=()):
    """Deal with everything left for the day: a verdict on the held one, Done on the others."""
    for one, row in rows(store, settings).items():
        if one in but or not row["for_today"]:
            continue
        if row["kind"] == "fraud":
            fraud.record_fraud_verdict(store, settings, one, verdict="safe", scope="email")
        store.set_done(one, True)


def new_mail(store, settings, name="late", body="Could you send me the signed lease schedule today?", at=datetime(2026, 9, 22, 15, tzinfo=timezone.utc)):
    raw = RawMessage(id=name, subject=f"Question {name}", sender_name="Maya Chen", sender_email="maya@taz.com", received_at=at, body_text=body,
                     body_preview=body, has_attachments=False, source="folder", attachments=[])
    return process_message(raw, store, settings, now=at)


def test_today_counts_the_whole_list_and_the_digest_keeps_its_seven(stand, loaded, settings, as_of_now):
    found = stand()
    assert found["line"] == "13 left on today's list. 1 is held as possible payment fraud."
    assert (found["left"], found["total"], found["dealt_with"], found["finished"]) == (13, 13, 0, False)
    assert len(rows(loaded, settings)) == 13
    saved = build_digest(loaded, as_of=DAY, generated_at=as_of_now, tz=settings.tz)
    assert len(saved["focus"]) == FOCUS_LIMIT and "came" not in saved


def test_an_email_due_later_this_week_counts_when_it_is_new_and_on_its_day(store, settings):
    new_mail(store, settings, "pbc", "Please send the PBC list by Friday, September 25, 2026.", datetime(2026, 9, 21, 15, tzinfo=timezone.utc))
    said = lambda on: today.board(store, settings, on, services.digest_now(store, settings, on, whole=True))  # noqa: E731
    assert said(DAY)["line"].startswith("1 left on today's list.")
    assert said(date(2026, 9, 24))["line"] == "Nothing needs you today. 1 is due in the next 7 days."
    assert "pbc" in rows(store, settings, date(2026, 9, 24)), "still on the list"
    assert said(date(2026, 9, 25))["line"].startswith("1 left on today's list.")
    assert said(date(2026, 9, 28))["line"] == "1 left on today's list. 1 is overdue."


def test_an_undated_request_from_days_ago_is_named_and_does_not_keep_the_day_open(store, settings):
    new_mail(store, settings, "ask", "Could you send me the signed lease schedule for the warehouse?", datetime(2026, 9, 15, 15, tzinfo=timezone.utc))
    found = today.board(store, settings, DAY, services.digest_now(store, settings, DAY, whole=True))
    assert found["left"] == 0 and found["line"] == "Nothing needs you today. 1 older email still waits for an answer."


def test_every_email_that_came_in_is_in_one_part(stand, loaded, settings, tick):
    came = stand()["came_in"]
    assert came["line"] == "18 came in since Mon Sep 21: 13 need you, 5 filed."
    assert len(came["filed"]) == 5 and len(came["closable"]) == 3 and came["kept"] == 2
    loaded.set_done("demo-inv-10482", True)
    later.put_away(loaded, "demo-tax", "2026-09-28", DAY)
    loaded.set_done(came["closable"][0], True)
    for action in loaded.get_email("demo-bec-wire").actions:
        tick(action.id)
    assert stand()["came_in"]["line"] == "18 came in since Mon Sep 21: 10 need you, 1 held, 1 put away, 2 done, 4 filed."


def _open(store, email_id):
    return [action for action in store.get_email(email_id).actions if action.status == "open"]


def _with_one_task(store):
    return next(e for e in store.list_emails(limit=100, folder="important") if len(e.actions) == 1 and not store.bringing_invoices([e.id]) and not fraud.attachments_locked(e))


def test_ticking_one_of_two_tasks_shows_the_next_and_the_last_closes_the_email(loaded, settings, tick, stand):
    email = _with_one_task(loaded)
    first = email.actions[0]
    email.actions.append(replace(first, id="second", title="And the other thing"))
    loaded.upsert_email(email)
    row = rows(loaded, settings)[email.id]
    assert (row["tasks_done"], row["tasks_total"]) == (0, 2)
    before, left = loaded.counts()["important"], stand()["left"]
    did = tick(row["action_id"])
    assert did["left"] == 1 and not did["closed"] and not loaded.is_done(email.id)
    row = rows(loaded, settings)[email.id]
    assert (row["tasks_done"], row["tasks_total"]) == (1, 2) and stand()["left"] == left
    last = row["action_id"]
    assert tick(last)["closed"] and loaded.is_done(email.id)
    assert loaded.counts()["important"] == before - 1 and stand()["left"] == left - 1 and stand()["dealt_with"] == 1
    tick(last, "open")
    assert not loaded.is_done(email.id) and loaded.counts()["important"] == before and [a.id for a in _open(loaded, email.id)] == [last]
    tick(last)
    loaded.set_done(email.id, False)  # Undo in the folder's Done list
    assert [a.id for a in _open(loaded, email.id)] == [last]


def test_the_last_tick_leaves_held_and_snoozed_mail_open(loaded, settings, tick):
    for action in _open(loaded, "demo-bec-wire"):
        did = tick(action.id)
    assert did["held"] and did["left"] == 0 and not did["closed"] and not loaded.is_done("demo-bec-wire")
    assert fraud.attachments_locked(loaded.get_email("demo-bec-wire"))
    email = _with_one_task(loaded)
    email.actions.append(replace(email.actions[0], id="quiet"))
    loaded.upsert_email(email)
    loaded.set_action_status("quiet", "snoozed")
    assert not tick(email.actions[0].id)["closed"]


@pytest.mark.parametrize("how", ["done", "tick"])
def test_an_email_you_said_is_fraud_leaves_today_with_done(loaded, settings, tick, how):
    """It said "Marked done" and stayed the first row, with a Review warning that had been answered."""
    services.fraud_verdict(loaded, settings, "demo-bec-wire", "fraud")
    row = rows(loaded, settings)["demo-bec-wire"]
    assert row["locked"] and row["said_fraud"]
    if how == "done":
        services.mark_done(loaded, "demo-bec-wire", True)
    else:
        assert tick(row["action_id"])["closed"]
    assert "demo-bec-wire" not in rows(loaded, settings) and not _open(loaded, "demo-bec-wire") and loaded.is_done("demo-bec-wire")
    assert fraud.attachments_locked(loaded.get_email("demo-bec-wire")), "still held"
    now = services.digest_now(loaded, settings, DAY, whole=True)
    assert "demo-bec-wire" not in {item["id"] for item in now["critical_alerts"]}, "nor under Do not process"
    assert now["kpis"]["fraud_alerts"] == loaded.counts()["fraud_alerts"] == 1
    services.mark_done(loaded, "demo-bec-wire", False)
    assert "demo-bec-wire" in rows(loaded, settings)


def test_the_classic_row_you_said_is_fraud_has_done(client, loaded, settings):
    assert 'href="/inbox/demo-bec-wire#fraud" class="review-warning"' in client.get("/").text
    services.fraud_verdict(loaded, settings, "demo-bec-wire", "fraud")
    task = _open(loaded, "demo-bec-wire")[0].id
    page = client.get("/").text
    assert 'href="/inbox/demo-bec-wire#fraud" class="review-warning"' not in page and f'action="/actions/{task}/complete?next=/"' in page


def test_ticking_the_tasks_of_a_bill_leaves_it_on_bills_to_pay(loaded, settings, tick):
    owed = bills.board(loaded, settings, DAY)["totals"]
    for action in _open(loaded, "demo-inv-10482"):
        did = tick(action.id)
    assert did["bill"] and not did["closed"] and not loaded.is_done("demo-inv-10482")
    after = bills.board(loaded, settings, DAY)
    assert after["totals"] == owed and not any("done already" in bill["note"] for group in after["groups"] for bill in group["bills"])
    assert "demo-inv-10482" not in rows(loaded, settings)


def test_the_day_is_done_when_nothing_is_left_and_undo_takes_that_back(stand, loaded, settings):
    stand()
    later.put_away(loaded, "demo-tax", "2026-09-28", DAY)
    clear(loaded, settings)
    found = stand()
    assert found["finished"] and found["lead"] == "That's today done." and "12 dealt with, 1 put away." in found["rest"]
    loaded.set_done("demo-inv-10482", False)
    assert stand()["lead"] == "1 left on today's list."
    loaded.set_done("demo-inv-10482", True)
    assert stand()["finished"]
    new_mail(loaded, settings)
    loaded.set_state("sample", "")
    assert stand()["lead"] == "New since you finished: 1."
    today.needs_me(loaded, "demo-newsletter", True, DAY)
    assert stand()["lead"] == "2 left on today's list.", "asked for, not new"


def test_a_day_done_says_first_what_is_still_held(stand, loaded, settings, tick):
    stand()
    for action in _open(loaded, "demo-bec-wire"):
        tick(action.id)
    clear(loaded, settings)
    found = stand()
    assert found["line"].startswith("That's today done, but 1 email is still held as possible payment fraud.") and found["held_off"] == 1
    fraud.record_fraud_verdict(loaded, settings, "demo-bec-wire", verdict="fraud", scope="email")
    assert stand()["lead"] == "That's today done."


def test_a_day_done_says_first_that_a_bill_is_past_due(loaded, settings, tick):
    look = lambda on: today.board(loaded, settings, on, services.digest_now(loaded, settings, on, whole=True))  # noqa: E731
    on = date(2026, 10, 2)  # the day after Harbor Packaging's invoice was due
    late = next(g for g in bills.board(loaded, settings, on)["groups"] if g["key"] == "overdue")
    assert late["owed"]
    look(on)
    for one, row in rows(loaded, settings, on).items():
        if row["for_today"] and one not in {bill["id"] for bill in late["bills"]}:
            clear(loaded, settings)
            loaded.set_done(one, True)
    for bill in late["bills"]:
        loaded.set_done(bill["id"], False)
        for action in _open(loaded, bill["id"]):
            tick(action.id)
    found = look(on)
    assert found["left"] == 0, rows(loaded, settings, on)
    assert " past due" in found["lead"] and found["lead"].startswith("That's today done, but ")


@pytest.mark.parametrize("keep", ["demo-bec-wire", "demo-inv-10482"])
def test_the_day_is_never_done_with_an_open_check_or_a_task_that_is_late(stand, loaded, settings, keep):
    stand()
    clear(loaded, settings, but=(keep,))
    assert "done" not in stand()["line"] and not stand()["finished"]


def test_a_new_day_starts_afresh_and_mail_that_went_by_itself_is_not_dealt_with(stand, loaded, settings):
    stand()
    email = loaded.get_email("demo-inv-10482-dup")
    loaded.delete_emails([email.id])
    found = stand()
    assert (found["left"], found["total"], found["dealt_with"]) == (12, 12, 0)
    loaded.set_done("demo-tax", True)
    assert stand()["dealt_with"] == 1
    assert stand(date(2026, 9, 23))["dealt_with"] == 0


def test_next_names_the_first_meeting_of_the_next_working_day_and_the_bills(loaded, settings, stand, monkeypatch):
    meeting = lambda subject, start, **more: {"subject": subject, "start": start, "all_day": False, "cancelled": False, "caution": "", **more}  # noqa: E731
    asked = []

    def meetings(_store, _settings, first, _last):
        asked.append(first)
        return [
            meeting("Off", f"{first}T08:00", cancelled=True), meeting("Conference", f"{first}", all_day=True),
            meeting("AP team standup", f"{first}T13:30"), meeting("Later one", f"{first}T15:00"),
        ]

    monkeypatch.setattr(services, "meetings_on", meetings)
    late, said = today._what_next(loaded, settings, date(2026, 9, 25))
    assert asked == [date(2026, 9, 28)] and said[0] == "First meeting on Monday: AP team standup at 1:30pm."
    assert today._what_next(loaded, settings, DAY)[1][0].startswith("First meeting tomorrow: ")
    monkeypatch.setattr(services, "meetings_on", lambda *_: [])
    said = today._what_next(loaded, settings, DAY)[1]
    assert not any("eeting" in one for one in said)
    assert any(one.startswith("Bills ") for one in said)
    for email_id in {bill["id"] for group in bills.board(loaded, settings, DAY)["groups"] for bill in group["bills"]}:
        fraud.record_fraud_verdict(loaded, settings, email_id, verdict="fraud", scope="email")
    assert today._what_next(loaded, settings, DAY) == (0, []), "a held bill is not one to pay"


def test_the_filed_ones_are_marked_done_together_but_none_with_something_left(stand, loaded, settings):
    came = stand()["came_in"]
    kept = {item["id"] for item in came["filed"]} - set(came["closable"])
    assert any(item["tasks"] for item in came["filed"][:2]) and came["filed"][0]["id"] in kept
    arrived = new_mail(loaded, settings, "fresh", "Heads up: the parking garage is closed on Friday for resurfacing.")
    done = today.mark_filed_done(loaded, settings, DAY, [*came["closable"], *kept, "demo-bec-wire", "demo-inv-10482", "nothing-here"])
    assert sorted(done) == sorted(came["closable"]) and not loaded.is_done(arrived.id)
    assert stand()["undo"] == 3
    today.undo_filed(loaded, DAY, [done[0]])
    assert not loaded.is_done(done[0]) and loaded.is_done(done[1]) and stand()["undo"] == 2
    today.undo_filed(loaded, DAY)
    assert not loaded.done_ids() and stand()["undo"] == 0
    with pytest.raises(services.Invalid):
        today.undo_filed(loaded, DAY)


@pytest.mark.parametrize("named", [True, False])
def test_undo_just_after_midnight_puts_them_back_and_later_says_it_cannot(stand, loaded, settings, named):
    ids = today.mark_filed_done(loaded, settings, DAY, stand()["came_in"]["closable"])
    with pytest.raises(services.Invalid):
        today.undo_filed(loaded, DAY + timedelta(days=2), ids)
    assert stand(DAY + timedelta(days=1))["undo"] == 0, "the new day's page was drawn, with no Undo of its own"
    assert sorted(today.undo_filed(loaded, DAY + timedelta(days=1), ids if named else None)) == sorted(ids)
    assert not loaded.done_ids()


def test_today_and_the_digest_count_what_needs_you_alike(stand, loaded, settings, as_of_now):
    def both():
        saved = build_digest(loaded, as_of=DAY, generated_at=as_of_now, tz=settings.tz)
        assert saved["kpis"]["need_you"] == len(saved["new_mail"]["important"])
        assert sum(saved["kpis"][key] for key in ("need_you", "worth_knowing", "filed", "dealt_with")) == saved["kpis"]["emails"]
        return saved["headline"].split(" email")[0], stand()["came_in"]["line"].split(":")[1].split(" need")[0].strip()

    assert both() == ("13 of 18", "13")
    today.needs_me(loaded, "demo-newsletter", True, DAY)
    assert both() == ("14 of 18", "14")
    loaded.set_done("demo-inv-10482", True)
    assert both() == ("13 of 18", "13")


def test_filed_mail_that_asks_for_a_check_before_paying_is_kept_back(stand, loaded, settings):
    one = stand()["came_in"]["closable"][0]
    email = loaded.get_email(one)
    email.flags = [*email.flags, "payment_caution"]
    loaded.upsert_email(email)
    came = stand()["came_in"]
    assert one not in came["closable"] and next(item for item in came["filed"] if item["id"] == one)["caution"]
    assert one not in today.mark_filed_done(loaded, settings, DAY, [one])


def test_needs_me_keeps_an_email_on_today_until_it_is_dealt_with(stand, loaded, settings):
    was = loaded.get_email("demo-newsletter")
    before = loaded.marker()
    today.needs_me(loaded, "demo-newsletter", True, DAY)
    assert loaded.marker() != before, "another window's page is drawn again"
    for on in (DAY, DAY + timedelta(days=1), DAY + timedelta(days=9)):
        row = rows(loaded, settings, on)["demo-newsletter"]
        assert row["label"] == "You asked for it" and row["for_today"]
    now = loaded.get_email("demo-newsletter")
    assert (now.folder, now.category) == (was.folder, was.category) and loaded.correction_count() == 0
    loaded.upsert_email(now)  # read again
    assert "demo-newsletter" in rows(loaded, settings)
    loaded.set_done("demo-newsletter", True)
    assert "demo-newsletter" not in rows(loaded, settings)
    loaded.set_done("demo-newsletter", False)
    assert rows(loaded, settings)["demo-newsletter"]["label"] == "You asked for it"
    later.put_away(loaded, "demo-newsletter", "2026-09-28", DAY)
    assert "demo-newsletter" not in rows(loaded, settings)
    today.needs_me(loaded, "demo-bec-wire", True, DAY)
    assert rows(loaded, settings)["demo-bec-wire"]["label"] == "Verify by phone"
    with pytest.raises(services.Missing):
        today.needs_me(loaded, "nothing-here", True, DAY)


def test_a_database_from_before_gains_what_needs_me_keeps(store, settings):
    with store.connect() as conn:
        unwatched(conn)
        conn.execute("ALTER TABLE emails DROP COLUMN asked_on")
    assert Store(settings.db_path).asked_ids() == set()


def test_the_workspace_says_what_a_tick_did_and_lists_every_row(client, loaded):
    page = {"X-CloseDesk": "1"}
    focus = client.get("/api/focus", headers=page).json()
    assert len(focus["focus"]) == 13 == focus["today"]["left"]
    done = client.post("/api/today/filed/done", headers=page, json={"ids": focus["today"]["came_in"]["closable"]}).json()
    assert len(done["ids"]) == 3
    client.post("/api/today/filed/done", headers=page, json={"undo": done["ids"]})
    assert not loaded.done_ids()
    assert client.post("/api/mail/demo-newsletter/needs-me", headers=page, json={"on": True}).status_code == 200
    assert client.get("/api/focus", headers=page).json()["today"]["left"] == 14
    client.post("/api/mail/demo-newsletter/needs-me", headers=page, json={"on": False})
    assert client.get("/api/focus", headers=page).json()["today"]["left"] == 13
    assert client.post("/api/mail/nothing/needs-me", headers=page, json={}).status_code == 404
    assert client.post("/api/today/filed/done", json={"ids": []}).status_code == 403


def test_classic_today_does_it_all_without_a_script(client, loaded):
    page = client.get("/").text
    assert "13 left on today&#39;s list." in page and "and 6 more after these" in page and "18 came in since Mon Sep 21: 13 need you, 5 filed." in page
    assert page.count('class="focus-item') == 13
    same = {"origin": "http://testserver"}
    ids = client.get("/api/focus", headers={"X-CloseDesk": "1"}).json()["today"]["came_in"]["closable"]
    assert all(f'name="id" value="{one}"' in page for one in ids) and "Mark the other 3 done" in page
    said = client.post("/today/filed/done", data={"id": ids}, headers=same)
    assert "Undo (3 marked done)" in said.text and loaded.done_ids() == set(ids)
    back = client.post("/today/filed/done", data={"undo": "1"}, headers=same).text
    assert "Mark the other 3 done" in back and "Undo (" not in back and not loaded.done_ids()
    assert "It is on Today until you mark it done." in client.post("/inbox/demo-newsletter/needs-me?next=/", headers=same).text
    page = client.get("/").text
    assert "You asked for it" in page and 'action="/inbox/demo-newsletter/done?next=/"' in page, "a row with no task has Done too"
    one = next(row for row in client.get("/api/focus", headers={"X-CloseDesk": "1"}).json()["focus"] if row["action_id"] and row["tasks_total"] == 1 and row["kind"] != "fraud" and not loaded.bringing_invoices([row["email_id"]]))
    went = client.post(f"/actions/{one['action_id']}/complete?next=/", headers=same, follow_redirects=False)
    assert went.headers["location"] == "/?last=email" and loaded.is_done(one["email_id"])


def test_a_task_put_back_on_an_email_put_away_waits_with_it(loaded, settings, tick):
    email = _with_one_task(loaded)
    task = email.actions[0].id
    assert tick(task)["closed"]
    later.put_away(loaded, email.id, "2026-09-28", DAY)
    tick(task)
    assert tick(task, "open")["waits"] == "2026-09-28"
    assert not _open(loaded, email.id), "in neither list until its day"
    loaded.wake_later("2026-09-28")
    assert [action.id for action in _open(loaded, email.id)] == [task]


def test_today_opens_when_the_day_cannot_be_written_down(stand, loaded, monkeypatch):
    """The disk is full, say: the count is still right, and only what was dealt with since isn't kept."""
    def full(*_args, **_more):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(loaded, "set_state", full)
    assert stand()["line"].startswith("13 left on today's list.")


def test_a_held_email_whose_task_is_ticked_is_named_and_not_counted_as_dealt_with(stand, loaded, settings, tick):
    stand()
    for action in _open(loaded, "demo-bec-wire"):
        tick(action.id)
    found = stand()
    assert found["line"] == "12 left on today's list. 1 more is held as possible payment fraud." and found["dealt_with"] == 0
    clear(loaded, settings)
    assert stand()["line"] == "That's today done, but 1 email is still held as possible payment fraud. 12 dealt with."


def test_what_is_held_on_the_list_and_off_it_is_said_once():
    from controller_inbox.today import first_line

    assert first_line(12, held=1, held_off=1)[1] == "2 are held as possible payment fraud."


def test_mail_with_a_file_that_could_not_be_read_is_not_marked_done_with_the_others(store, settings):
    """An office scanner's email with a damaged scan may be a bill: Informational's button took it with the newsletters."""
    now = datetime(2026, 9, 22, 13, 0, tzinfo=timezone.utc)

    def mail(id, subject, body, sender, days, files=()):
        process_message(RawMessage(
            id=id, subject=subject, sender_name=sender.split("@")[0], sender_email=sender, received_at=now - timedelta(days=days),
            body_text=body, body_preview="", has_attachments=bool(files), attachments=list(files), internet_message_id=f"<{id}@x>",
        ), store, settings, now=now)

    scan = [RawAttachment(id="x", filename="scan.pdf", content_type="application/pdf", size_bytes=9, content=b"%PDF-broken")]
    for age, days in (("old", 20), ("new", 0)):
        mail(f"news-{age}", "Weekly newsletter", "Our weekly news. Unsubscribe.", "news@press.example", days)
        mail(f"scan-{age}", "Scan", "", "scan@ourco.example", days, scan)
    ids = [email.id for email in store.list_emails(limit=-1)]
    assert {store.get_email(one).folder for one in ids} == {"informational"}
    came = today.board(store, settings, now.date(), services.digest_now(store, settings, now.date(), whole=True))["came_in"]
    assert "scan-new" in {item["id"] for item in came["filed"]} and "scan-new" not in came["closable"]
    assert "a file that couldn't be read" in came["kept_said"]
    # A folder's list is read without what the files say: that one couldn't be read is still known, and so it is once read.
    assert today.closable(store, store.list_emails(folder="informational", brief=True)) == {"news-new", "news-old"}
    assert sorted(today.mark_filed_done(store, settings, now.date(), ids, folder=True)) == ["news-new", "news-old"]
