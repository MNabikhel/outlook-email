"""Today after days away: what came in while the laptop was closed is new, what still waits for an answer stays in
sight, and what is older or further down is counted, with where it is."""

from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from controller_inbox import services, web
from controller_inbox.digest import FOCUS_LIMIT, WAITING_DAYS, build_digest, render_html, render_markdown
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

MONDAY = date(2026, 9, 21)
OPENED = datetime(2026, 9, 21, 12, tzinfo=timezone.utc)

ASKS = [
    ("lease", "Lease schedule", "Hi, could you send me the signed lease schedule for the warehouse? Thanks, Maya", datetime(2026, 9, 15, 14, tzinfo=timezone.utc)),
    ("laptop", "Approval needed: new laptop", "Please approve the purchase of a new laptop for Sam, $1,850. Thanks", datetime(2026, 9, 16, 14, tzinfo=timezone.utc)),
    ("accrual", "Quick question on accruals", "Can you confirm whether the freight accrual should be reversed in September?", datetime(2026, 9, 14, 14, tzinfo=timezone.utc)),
]


@pytest.fixture
def got(store, settings):
    """got(id, subject, body, received, read=when CloseDesk first read it): an email from a colleague."""
    settings.ensure_data_dir()

    def add(email_id, subject, body, received, read=OPENED):
        raw = RawMessage(
            id=email_id, subject=subject, sender_name="Maya Chen", sender_email="maya@taz.com", received_at=received,
            body_text=body, body_preview=body[:200], has_attachments=False, source="folder", attachments=[],
        )
        return process_message(raw, store, settings, now=read)

    return add


def day(store, settings, on):
    return build_digest(store, as_of=on, generated_at=OPENED, tz=settings.tz, save=False)


def rows(payload):
    return {row["email_id"]: row["label"] for row in payload["focus"]}


def test_requests_from_days_ago_stay_on_today_until_they_are_done(got, store, settings):
    for ask in ASKS:
        got(*ask)
    assert rows(day(store, settings, MONDAY)) == {
        "accrual": "Waiting since Mon Sep 14", "lease": "Waiting since Tue Sep 15", "laptop": "Waiting since Wed Sep 16",
    }
    thursday = rows(day(store, settings, date(2026, 9, 17)))
    assert thursday["laptop"] == "New task" and thursday["lease"] == "Waiting since Tue Sep 15"
    for action in store.get_email("lease").actions:
        store.set_action_status(action.id, "done")
    store.set_done("accrual", True)
    assert list(rows(day(store, settings, MONDAY))) == ["laptop"]


def test_mail_that_came_while_the_laptop_was_closed_is_new(got, store, settings):
    got("before", "Close checklist", "Please review the close checklist.", datetime(2026, 9, 4, 14, tzinfo=timezone.utc), read=datetime(2026, 9, 4, 15, tzinfo=timezone.utc))
    for ask in ASKS:
        got(*ask)
    payload = day(store, settings, MONDAY)
    assert payload["window"]["since_label"] == "Mon Sep 14"
    assert payload["kpis"]["emails"] == 3 and payload["headline"].startswith("3 of 3 emails since Mon Sep 14 need you")
    assert rows(payload) == {"laptop": "New task", "lease": "New task", "accrual": "New task", "before": "Waiting since Fri Sep 4"}
    # The day after, that is read mail, and still waits.
    tuesday = day(store, settings, MONDAY + timedelta(days=1))
    assert tuesday["window"]["since_label"] == "Mon Sep 21" and tuesday["kpis"]["emails"] == 0
    assert rows(tuesday)["accrual"] == "Waiting since Mon Sep 14"


def test_old_mail_added_late_or_read_for_the_first_time_is_not_new(got, store, settings):
    # A first import: weeks of mail read on one day, with nothing read before.
    for ask in ASKS:
        got(*ask)
    assert day(store, settings, MONDAY)["window"]["since_label"] == "Fri Sep 18"
    # An older folder dropped in after a normal Friday: it was sent before Friday's reading.
    got("friday", "Month-end", "Thanks, all set.", datetime(2026, 9, 18, 14, tzinfo=timezone.utc), read=datetime(2026, 9, 18, 20, tzinfo=timezone.utc))
    got("old", "Old question", "Could you send me the August file?", datetime(2026, 8, 31, 14, tzinfo=timezone.utc))
    payload = day(store, settings, MONDAY)
    assert payload["window"]["since_label"] == "Fri Sep 18" and payload["kpis"]["emails"] == 1


def test_a_long_list_is_counted_and_what_is_older_too(got, store, settings, as_of_now):
    for n in range(FOCUS_LIMIT + 5):
        got(f"ask-{n}", f"Question {n}", f"Could you send me file {n}?", datetime(2026, 9, 14, 8 + n, tzinfo=timezone.utc))
    long_ago = datetime.combine(MONDAY - timedelta(days=WAITING_DAYS + 1), datetime.min.time(), tzinfo=timezone.utc)
    got("ancient", "Old question", "Could you send me the 2025 file?", long_ago)
    payload = day(store, settings, MONDAY)
    assert len(payload["focus"]) == FOCUS_LIMIT and "ancient" not in rows(payload)
    assert payload["more"]["tasks"] == 6 and payload["more"]["tasks"] + sum(1 + row["more_tasks"] for row in payload["focus"]) == payload["kpis"]["open_actions"]
    said = "6 more open tasks"
    assert said in render_markdown(payload) and said in render_html(payload)
    client = TestClient(web.create_app(settings, store), headers={"X-CloseDesk": "1"})
    later = services.digest_now(store, settings, services.board_day(store, settings))
    assert later["focus"] == [], "nothing for the page to list: every one is weeks old by now"
    count = later["more"]["tasks"]
    page = client.get("/").text
    assert f"{count} more open tasks" not in page and f"{count} open tasks" in page and "Nothing new needs you." in page
    assert client.get("/api/focus").json()["more"] == later["more"]


def test_important_mail_nobody_looked_at_is_counted_once(got, store, settings):
    got("look", "Quick question on accruals", "Can you confirm whether the freight accrual should be reversed?", ASKS[2][3])
    email = store.get_email("look")
    with store.connect() as conn:
        conn.execute("DELETE FROM action_items")
    assert email.folder == "important"
    payload = day(store, settings, MONDAY)
    assert payload["focus"] == [] and payload["more"]["emails"] == 1 and payload["more"]["tasks"] == 0
    assert "Nothing new needs you. 1 email in Important to look at." in render_markdown(payload)
    store.set_done("look", True)
    payload = day(store, settings, MONDAY)
    assert payload["more"]["emails"] == 0 and "Nothing needs you right now." in render_markdown(payload)


def test_the_printable_page_lists_a_busy_stretch_away_in_short(got, store, settings):
    got("before", "Close checklist", "All set.", datetime(2026, 9, 4, 14, tzinfo=timezone.utc), read=datetime(2026, 9, 4, 15, tzinfo=timezone.utc))
    for n in range(30):
        got(f"n-{n}", f"Note {n}", "For your information only.", datetime(2026, 9, 8, 8, n, tzinfo=timezone.utc))
    payload = day(store, settings, MONDAY)
    shown = [folder for folder, items in payload["new_mail"].items() if len(items) == 30]
    assert shown, payload["folder_counts"]
    listed = render_html(payload).split("What came in since")[1]
    assert listed.count("<strong>Note ") == 25 and "and 5 more in CloseDesk" in listed


def test_the_chat_says_what_else_waits(got, store, settings):
    from helpers import PAGE, ndjson_events

    for n in range(FOCUS_LIMIT + 2):
        got(f"ask-{n}", f"Question {n}", f"Could you send me file {n}?", datetime(2026, 9, 14, 8 + n, tzinfo=timezone.utc))
    client = TestClient(web.create_app(settings, store), headers=PAGE)

    def answer():
        events = ndjson_events(client.post("/chat", json={"message": "What's urgent today?"}))
        return "".join(event.get("text", "") for event in events if event["type"] == "delta")

    more = services.digest_now(store, settings, services.board_day(store, settings))["more"]
    assert "Nothing new needs you." in answer() and more["tasks_said"] in answer()
    # With mail of this week, the list and what is past its end.
    now = datetime.now(timezone.utc)
    for n in range(FOCUS_LIMIT + 2):
        got(f"new-{n}", f"Question {n}", f"Could you send me file {n}?", now - timedelta(minutes=n), read=now)
    said = answer()
    assert said.count("New task") == FOCUS_LIMIT and f"{FOCUS_LIMIT + 2 + 2} more open tasks" in said
