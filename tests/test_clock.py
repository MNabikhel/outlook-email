from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from controller_inbox.actions import received_day
from controller_inbox.clock import aware_utc, day_words, format_when, parse_stamp
from controller_inbox.pipeline import sent_date

EASTERN = timezone(timedelta(hours=-4))
NEW_YORK = ZoneInfo("America/New_York")


@pytest.mark.parametrize(
    "when, utc",
    [
        (datetime(2026, 10, 6, 9, 0), datetime(2026, 10, 6, 9, 0, tzinfo=timezone.utc)),
        (datetime(2026, 10, 6, 9, 0, tzinfo=timezone.utc), datetime(2026, 10, 6, 9, 0, tzinfo=timezone.utc)),
        (datetime(2026, 10, 6, 5, 0, tzinfo=EASTERN), datetime(2026, 10, 6, 9, 0, tzinfo=timezone.utc)),
    ],
)
def test_aware_utc(when, utc):
    got = aware_utc(when)
    assert got == utc and got.utcoffset() == timedelta(0)
    assert got.isoformat() == utc.isoformat()


@pytest.mark.parametrize(
    "text, parsed",
    [
        ("2026-09-22T16:00:00+00:00", datetime(2026, 9, 22, 16, 0, tzinfo=timezone.utc)),
        ("2026-09-22T16:00:00Z", datetime(2026, 9, 22, 16, 0, tzinfo=timezone.utc)),
        ("2026-09-22T16:00:00", datetime(2026, 9, 22, 16, 0, tzinfo=timezone.utc)),
        (" 2026-09-22T16:00:00 ", datetime(2026, 9, 22, 16, 0, tzinfo=timezone.utc)),
        ("2026-09-22 16:00:00+00:00", datetime(2026, 9, 22, 16, 0, tzinfo=timezone.utc)),
        ("2026-10-06T05:00:00-04:00", datetime(2026, 10, 6, 5, 0, tzinfo=EASTERN)),
        ("2026-09-22", datetime(2026, 9, 22, tzinfo=timezone.utc)),
    ],
)
def test_parse_stamp(text, parsed):
    got = parse_stamp(text)
    assert got == parsed and got.utcoffset() == parsed.utcoffset(), "kept in the zone it was written in"


@pytest.mark.parametrize("text", ["", None, "garbage", "2026-13-01T00:00:00"])
def test_parse_stamp_is_none_for_what_isnt_a_stamp(text):
    assert parse_stamp(text) is None


IN_2026 = date(2026, 12, 21)


def test_format_when_says_the_year_when_it_isnt_this_one():
    """An email of Dec 22, 2025, seen on Dec 21, 2026, doesn't read like tomorrow's."""
    assert format_when("2025-12-22T20:09:00Z", NEW_YORK, IN_2026) == "Dec 22, 2025, 3:09pm"
    # The year in the zone it is shown in: still 2025 in New York.
    assert format_when("2026-01-01T02:00:00Z", NEW_YORK, IN_2026) == "Dec 31, 2025, 9pm"
    assert format_when("2026-01-01T02:00:00Z", None, IN_2026) == "Jan 1, 2am"
    this_year = datetime.now(NEW_YORK).year  # no day given: today
    assert format_when(f"{this_year}-06-02T16:00:00Z", NEW_YORK) == "Jun 2, 12pm"
    assert format_when(f"{this_year - 1}-06-02T16:00:00Z", NEW_YORK) == f"Jun 2, {this_year - 1}, 12pm"


def test_format_when_reads_a_stamp_in_the_zone():
    assert format_when("2026-10-02T01:30:00Z", NEW_YORK, IN_2026) == "Oct 1, 9:30pm"
    assert format_when("2026-10-02T01:30:00", NEW_YORK, IN_2026) == "Oct 1, 9:30pm", "no offset is UTC"
    assert format_when("not a time") == "not a time"


@pytest.mark.parametrize(
    "received, zone, day",
    [
        ("2026-10-02T01:30:00+00:00", NEW_YORK, date(2026, 10, 1)),
        ("2026-10-02T01:30:00Z", NEW_YORK, date(2026, 10, 1)),
        ("2026-10-02T01:30:00", NEW_YORK, date(2026, 10, 1)),
        ("2026-10-02T01:30:00+00:00", None, date(2026, 10, 2)),
        (datetime(2026, 10, 2, 1, 30), NEW_YORK, date(2026, 10, 1)),
        (datetime(2026, 10, 1, 23, 0, tzinfo=EASTERN), None, date(2026, 10, 2)),
    ],
)
def test_received_day_and_sent_date_agree(received, zone, day):
    assert received_day(received, zone) == day
    settings = SimpleNamespace(tz=zone or timezone.utc)
    assert sent_date(received, settings, fallback=None) == day


@pytest.mark.parametrize("received", ["", None, "garbage", datetime.min.replace(tzinfo=timezone.utc)])
def test_received_day_falls_back(received):
    fallback = date(2026, 1, 5)
    assert received_day(received, NEW_YORK, fallback=fallback) == fallback
    assert sent_date(received, SimpleNamespace(tz=NEW_YORK), fallback=fallback) == fallback


def test_a_day_is_written_as_people_write_it():
    today = date(2026, 12, 21)
    assert day_words("2026-12-28", today) == "Mon Dec 28"
    assert day_words("2027-01-13", today) == "Wed Jan 13, 2027"
    assert day_words("2026-12-28") == "Dec 28, 2026"  # kept with the email, and read on other days
    assert day_words("soon", today) == "soon" and day_words("", today) == "" and day_words(None) == ""


def test_no_classic_page_writes_a_due_date_as_a_code(client, loaded):
    """The email page, its preview, Action items and Later said "due 2026-10-01"."""
    email = next(email for email in loaded.list_emails(limit=200) if email.extracted.primary_due == "2026-10-01")
    client.post(f"/inbox/{email.id}/later", data={"until": "2026-09-28"})
    for path in (f"/inbox/{email.id}", f"/inbox/{email.id}/preview", "/actions?status=all", "/later", "/digest", "/"):
        text = client.get(path).text
        shown = re.sub(r"<(script|style).*?</\1>|<[^>]+>", " ", text, flags=re.S)
        assert not re.search(r"20\d\d-\d\d-\d\d", shown), (path, re.search(r".{40}20\d\d-\d\d-\d\d.{20}", shown, re.S))


def test_a_computer_set_to_24_hours_sees_24_hours(monkeypatch):
    """The pages said 10:30 for mail beside 1:30pm for a meeting: one way now, the computer's own."""
    from controller_inbox import clock

    at = datetime(2026, 9, 22, 14, 0)
    monkeypatch.setattr(clock, "day_of_24_hours", lambda: False)
    assert [clock.clock_time(at.replace(hour=h, minute=m)) for h, m in ((0, 0), (9, 5), (12, 0), (13, 30))] == ["12am", "9:05am", "12pm", "1:30pm"]
    monkeypatch.setattr(clock, "day_of_24_hours", lambda: True)
    assert clock.clock_time(at) == "14:00" and format_when("2026-09-22T16:00:00Z", NEW_YORK, IN_2026) == "Sep 22, 12:00"
    assert [clock._am_pm_by_locale(name) for name in ("en_US.UTF-8", "en-CA", "", "C", "C.UTF-8", "zh-Hant_TW")] == [True] * 6
    assert not any(clock._am_pm_by_locale(name) for name in ("de_DE", "en_GB.UTF-8", "fr_CA"))


def test_the_pages_know_a_24_hour_computer(tmp_path, monkeypatch):
    """The workspace writes meeting times itself: the page tells it which clock the computer has."""
    from fastapi.testclient import TestClient

    from controller_inbox import web
    from controller_inbox.config import Settings
    from controller_inbox.store import Store

    settings = Settings(data_dir=tmp_path, inbox_dir=tmp_path / "inbox", llm_mode="off", timezone="America/New_York", _env_file=None)
    client = TestClient(web.create_app(settings, Store(settings.db_path)))
    assert "data-hours" not in client.get("/app").text.split(">")[1]
    monkeypatch.setattr(web, "day_of_24_hours", lambda: True)
    for page in ("/app", "/settings"):
        assert ' data-hours="24"' in client.get(page).text, page
