"""An email held after the day's digest was written, and what a held email's invitation shows when it is passed on."""

from __future__ import annotations

import json

import pytest

from controller_inbox import services
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from test_fraud import NOW
from test_held_passed_on import BILLING, CASCADE, SUBJECT, _known, _olsen, _outlook

ICS = b"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//x//y
METHOD:REQUEST
BEGIN:VEVENT
UID:tangerine-1@x
DTSTAMP:20260921T100000Z
DTSTART:20260924T150000Z
DTEND:20260924T153000Z
SUMMARY:Marzipan bank change call
DESCRIPTION:Dial and confirm the new account
ORGANIZER:mailto:billing@cascadepackaging.com
END:VEVENT
END:VCALENDAR
"""
OWN_ICS = ICS.replace(b"tangerine-1", b"plum-2").replace(b"Marzipan bank change call", b"Lunch with Jamie")


@pytest.fixture
def day(store, settings, monkeypatch):
    """The day the mail is from, as today."""
    today = NOW.astimezone(settings.tz).date()
    monkeypatch.setattr(services, "board_day", lambda *_a, **_k: today)
    return today


def _printed(store, settings, day) -> str:
    from fastapi.testclient import TestClient

    from controller_inbox.web import create_app

    return TestClient(create_app(settings, store)).get(f"/digest/{day.isoformat()}.html").text


def test_todays_digest_follows_a_report_and_not_fraud(store, settings, day):
    _olsen(store, settings)
    services.write_digest(store, settings, day, NOW.astimezone(settings.tz))
    assert "Do not process" not in _printed(store, settings, day)
    services.fraud_verdict(store, settings, "o1", "fraud", now=NOW)
    payload = services.digest_view(store, day)["payload"]
    assert "held as possible payment fraud" in payload["headline"] and not payload["invoices_to_enter"]
    assert [item["id"] for item in payload["critical_alerts"]] == ["o1"]
    page = _printed(store, settings, day)
    assert "Do not process" in page and "Code and enter" not in page and "Invoices to enter" not in page
    file = next(settings.digest_dir.glob(f"*{day.isoformat()}*.html")).read_text(encoding="utf-8")
    assert "Do not process" in file, "the file kept for printing says it too"
    services.fraud_verdict(store, settings, "o1", "safe", now=NOW)
    payload = services.digest_view(store, day)["payload"]
    assert [item["id"] for item in payload["invoices_to_enter"]] == ["o1"] and "fraud" not in payload["headline"]


def test_a_verdict_writes_no_digest_nobody_asked_for(store, settings, day):
    _olsen(store, settings)
    services.fraud_verdict(store, settings, "o1", "fraud", now=NOW)
    assert store.get_digest(day.isoformat()) is None


def test_an_older_days_page_doesnt_ask_to_enter_what_is_held_now(store, settings, day):
    from datetime import timedelta

    _olsen(store, settings)
    before = day - timedelta(days=0)
    services.write_digest(store, settings, before, NOW.astimezone(settings.tz))
    row = store.get_digest(before.isoformat())
    earlier = (day - timedelta(days=3)).isoformat()  # the same page, saved three days ago
    store.save_digest(earlier, row["generated_at"], row["markdown"], row["html"], json.loads(row["payload"]) if isinstance(row["payload"], str) else row["payload"])
    services.fraud_verdict(store, settings, "o1", "fraud", now=NOW)
    page = _printed(store, settings, day - timedelta(days=3))
    assert "Do not process" in page and "Code and enter" not in page and "Invoices to enter" not in page
    assert "$27,615.30 · due" not in page.replace("\n", " "), "nor its amount and day, as something to pay"


def _with_files(store, settings, msg_id, *, sender, body, files, minutes, subject=SUBJECT):
    raw = RawMessage(
        id=msg_id, subject=subject, sender_name=sender.split("@")[0].title(), sender_email=sender, received_at=NOW.replace(minute=0) if not minutes else NOW,
        body_text=body, body_preview=body[:100], has_attachments=True, internet_message_id=f"<{msg_id}@x>", source="folder",
        attachments=[RawAttachment(id=str(i), filename=name, content_type="text/calendar" if name.endswith(".ics") else "text/plain", size_bytes=len(data), content=data)
                     for i, (name, data) in enumerate(files)],
        threading={"to": ["pat@taz.com"]},
    )
    return process_message(raw, store, settings, now=NOW)


def _calendar(store) -> str:
    return str([dict(row) for row in store.meetings_between("2026-09-01T00:00:00+00:00", "2026-10-30T00:00:00+00:00")])


@pytest.mark.parametrize("held_first", [True, False])
def test_a_held_emails_invitation_passed_on_is_on_no_calendar(store, settings, held_first):
    _known(store, settings)

    def original():
        _with_files(store, settings, "h1", sender=BILLING, body=CASCADE, files=[("Call.ics", ICS)], minutes=0)

    def forward():
        _with_files(store, settings, "f1", sender="jamie@taz.com", subject=f"FW: {SUBJECT}", minutes=5,
                    body="Pat, is this right?\n\n" + _outlook("Cascade Billing", BILLING, SUBJECT, CASCADE), files=[("Call.ics", ICS), ("Lunch.ics", OWN_ICS)])

    for step in (original, forward) if held_first else (forward, original):
        step()
    assert "Marzipan" not in _calendar(store) and "Lunch with Jamie" in _calendar(store)
    services.fraud_verdict(store, settings, "h1", "safe", now=NOW)
    assert "Marzipan" in _calendar(store), "it is back when the held email is marked Not fraud"


def test_the_fraud_page_says_what_blocks_an_email(store, settings):
    from pathlib import Path

    from fastapi.testclient import TestClient

    import controller_inbox
    from controller_inbox.web import create_app

    page = " ".join(TestClient(create_app(settings, store)).get("/fraud").text.split())
    script = (Path(controller_inbox.__file__).parent / "static/ui/pages.js").read_text(encoding="utf-8")
    for text in (page, script):
        assert "in their own words, to change bank details or to buy gift cards" in text
        assert "or more it is blocked" not in text
