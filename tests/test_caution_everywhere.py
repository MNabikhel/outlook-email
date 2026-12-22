"""An email with a payment caution says "Check before paying" wherever it is offered as work: Today, the digest and its
copies, the tasks, the spreadsheets and Ask CloseDesk, not only on its own page."""

from __future__ import annotations

import csv
import io
import json
from datetime import timedelta

import pytest

from controller_inbox import actions, cli, fraud, services
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from test_fraud import NOW

SAID = "Check before paying"
WIRE = ("I need you to wire $48,500.00 to a new vendor today. Keep this confidential, I am in a meeting and can't talk.\n\nRobert")


def put(store, settings, msg_id, *, subject="Wire today", sender="robert.lang.ceo@mail-exec.example", name="Robert Lang (CEO)", body=WIRE,
        reply_to="", files=(), when=NOW, answers="", now=NOW):
    raw = RawMessage(
        id=msg_id, subject=subject, sender_name=name, sender_email=sender, reply_to=reply_to, received_at=when, body_text=body,
        body_preview=body[:200], has_attachments=bool(files), internet_message_id=f"<{msg_id}@x>", source="folder",
        attachments=[RawAttachment(id=str(i), filename=fname, content_type="text/plain", size_bytes=len(text), content=text.encode())
                     for i, (fname, text) in enumerate(files)],
        threading={"to": ["dana@ridgelinebuild.example"], **({"in_reply_to": f"<{answers}@x>", "references": [f"<{answers}@x>"]} if answers else {})},
    )
    return process_message(raw, store, settings, now=now)


@pytest.fixture
def wire(store, settings):
    email = put(store, settings, "w1")
    assert "payment_caution" in email.flags and "fraud_risk" not in email.flags
    return email


def test_today_and_the_digest_say_to_check_first(store, settings, wire):
    services.write_digest(store, settings, NOW.date(), NOW)
    view = services.digest_view(store, NOW.date())
    payload = view["payload"]
    row = next(row for row in payload["focus"] if row["email_id"] == "w1")
    assert row["caution"] is True
    said = [line for line in view["row"]["markdown"].splitlines() if "Robert Lang" in line]
    assert said and all(SAID in line for line in said), said
    from controller_inbox.digest import page_to_show

    assert SAID in page_to_show({**view["row"], "payload": payload})


def test_a_digest_saved_before_it_said_so_says_it_now(store, settings, wire):
    services.write_digest(store, settings, NOW.date(), NOW)
    row = store.get_digest(NOW.date().isoformat())
    old = json.loads(row["payload"]) if isinstance(row["payload"], str) else row["payload"]
    for items in [old["focus"], old["due_today"], *old["new_mail"].values()]:
        for item in items:
            item.pop("caution", None)
    services._say_which_to_check(store, old)
    assert old["focus"][0]["caution"] and all(item["caution"] for items in old["new_mail"].values() for item in items)


def test_both_views_and_the_spreadsheet_of_tasks_say_it(client, store, settings, as_of_now):
    put(store, settings, "w1", when=as_of_now, now=as_of_now)
    page = client.get("/actions").text
    at = page.index("/inbox/w1")
    assert SAID in page[page.rindex("<tr", 0, at): page.index("</tr>", at)]
    row = next(item for item in client.get("/api/tasks", headers={"X-CloseDesk": "1"}).json()["items"] if item["email_id"] == "w1")
    assert row["caution"] is True
    page = client.get("/").text
    at = page.index('data-email="w1"')
    assert SAID in page[at: page.index("</li>", at)]
    for line in csv.DictReader(io.StringIO(cli.export_actions_csv(store))):
        if line["email_id"] == "w1":
            assert line["note"] == SAID


def test_the_bills_spreadsheet_says_it(store, settings):
    from controller_inbox import bills

    fraud.set_domain_trust(store, settings, "ridgelinebuild.example")
    put(store, settings, "b1", subject="FW: Invoice BP-55", sender="tom@ridgelinebuild.example", name="Tom Alvarez",
        body="They told me their bank account has changed, please use the new account on the invoice.",
        files=[("BP-55.txt", "Birch Plumbing\nINVOICE BP-55\nDue date: October 1, 2026\nTotal amount due: $7,700.00")])
    rows = list(csv.DictReader(io.StringIO(bills.as_csv(bills.board(store, settings, NOW.date())))))
    assert [SAID in row["note"] for row in rows if row["invoice"] == "BP-55"] == [True], rows


def test_a_boss_from_a_copied_address_is_in_front_of_you_with_a_call_to_make_first(store, settings):
    """However it is worded: filed as "Other" it was in Informational, with no task and not on Today."""
    fraud.set_domain_trust(store, settings, "ridgelinebuild.example")
    put(store, settings, "k1", subject="Lunch", sender="karen.holt@ridgelinebuild.example", name="Karen Holt", body="Are you in on Thursday?")
    email = put(store, settings, "k2", subject="Wire this morning", sender="karen.holt@ridgelinebuiId.example", name="Karen Holt",
                reply_to="karen.holt@exec-office.example",
                body="I need a wire of $48,750.00 sent today to our outside counsel. I am in meetings and can't talk. Reply here and I "
                     "will send the wire details. This is confidential.")
    assert email.folder == "important" and email.actions[0].title == actions.CALL_TITLE, (email.folder, email.actions)
    row = next(row for row in services.digest_now(store, settings, NOW.date())["focus"] if row["email_id"] == "k2")
    assert row["title"] == actions.CALL_TITLE and row["caution"]


def test_the_call_comes_first_on_today_when_another_task_is_later_overdue(store, settings, wire):
    row = next(row for row in services.digest_now(store, settings, NOW.date() + timedelta(days=3))["focus"] if row["email_id"] == "w1")
    assert row["title"] == actions.CALL_TITLE and row["more_tasks"] == 1


def test_a_borrowed_name_that_asks_for_nothing_stays_where_it_was(store, settings):
    fraud.set_domain_trust(store, settings, "ridgelinebuild.example")
    put(store, settings, "p1", subject="Lunch", sender="priya.shah@ridgelinebuild.example", name="Priya Shah", body="Are you in on Thursday?")
    email = put(store, settings, "p2", subject="Class times", sender="priya@harborlaneyoga.example", name="Priya Shah", body="Our winter class times are out.")
    assert email.folder == "informational" and not email.actions, (email.folder, email.flags, email.actions)
