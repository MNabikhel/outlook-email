"""Times follow this computer unless Setup pins another zone."""

import re
from datetime import date, datetime, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from controller_inbox import clock
from controller_inbox.clock import (
    ZONES,
    _matching_offset,
    apply_saved_timezone,
    computer_timezone,
    effective_timezone,
    format_when,
    is_timezone,
    offset_label,
    on_daylight_time,
    set_timezone,
    zone_choices,
    zone_option,
)
from controller_inbox.config import Settings
from controller_inbox.actions import received_day
from controller_inbox.web import create_app

STAMP = "2026-09-22T16:00:00+00:00"


def selected_zone(page: str) -> str:
    found = re.search(r'<option value="([^"]+)"[^>]*\sselected\s*>', page)
    return found.group(1) if found else ""


def test_the_computer_zone_is_a_real_zone():
    assert is_timezone(computer_timezone())
    assert effective_timezone("auto") == computer_timezone()
    assert effective_timezone("") == computer_timezone()
    assert effective_timezone("not-a-zone") == computer_timezone()
    assert effective_timezone("America/Chicago") == "America/Chicago"


def test_the_list_uses_the_windows_names_and_every_zone_loads():
    names = dict(ZONES)
    assert names["America/New_York"] == "Eastern Time (US & Canada)"
    assert names["America/Chicago"] == "Central Time (US & Canada)"
    assert names["America/Los_Angeles"] == "Pacific Time (US & Canada)"
    for name, _label in ZONES:
        assert is_timezone(name), name


def test_the_computer_clock_and_the_chosen_zone_keep_the_same_hours():
    now = datetime.now(timezone.utc)
    computer = ZoneInfo(computer_timezone())
    assert now.astimezone(computer).utcoffset() == now.astimezone().utcoffset()
    fallback = _matching_offset()
    assert fallback and now.astimezone(ZoneInfo(fallback)).utcoffset() == now.astimezone().utcoffset()


IN_2026 = date(2026, 12, 21)


def test_a_utc_stamp_is_shown_in_the_chosen_zone():
    assert format_when(STAMP, ZoneInfo("America/New_York"), IN_2026) == "Sep 22 · 12:00"
    assert format_when(STAMP, ZoneInfo("America/Chicago"), IN_2026) == "Sep 22 · 11:00"
    assert format_when(STAMP, ZoneInfo("America/Los_Angeles"), IN_2026) == "Sep 22 · 09:00"
    assert format_when("2026-09-22T16:00:00", ZoneInfo("America/Chicago"), IN_2026) == "Sep 22 · 11:00"
    assert format_when("", ZoneInfo("UTC")) == ""


def test_auto_is_the_default_and_a_bad_name_falls_back(tmp_path):
    assert Settings(_env_file=None).timezone == "auto"
    assert Settings(timezone="Nope", _env_file=None).timezone == "auto"
    pinned = Settings(data_dir=tmp_path, timezone="America/Denver", _env_file=None)
    assert pinned.tz == ZoneInfo("America/Denver")


def test_a_saved_choice_wins_and_auto_follows_the_computer(settings, store):
    set_timezone(store, settings, "America/Chicago")
    assert settings.tz == ZoneInfo("America/Chicago")
    fresh = Settings(data_dir=settings.data_dir, inbox_dir=settings.inbox_dir, timezone="America/New_York", _env_file=None)
    apply_saved_timezone(fresh, store)
    assert fresh.timezone == "America/Chicago"

    set_timezone(store, settings, "auto")
    assert settings.timezone == "auto"
    assert settings.tz == ZoneInfo(computer_timezone())
    try:
        set_timezone(store, settings, "Mars/Olympus")
    except ValueError:
        pass
    else:
        raise AssertionError("an unknown zone should be refused")


def test_setup_shows_the_computer_zone_and_a_saved_zone_changes_the_clock(settings, store):
    store.set_state("last_overnight_at", STAMP)
    client = TestClient(create_app(settings, store))
    page = client.get("/settings")
    assert page.status_code == 200
    assert "This computer" in page.text
    assert "America/New_York" in page.text
    assert selected_zone(page.text) == "America/New_York"
    assert format_when(STAMP, ZoneInfo("America/New_York")) in client.get("/").text

    saved = client.post("/settings/timezone", data={"zone": "America/Los_Angeles"}, follow_redirects=False)
    assert saved.status_code == 303
    assert saved.headers["location"].endswith("#timezone")
    follow = client.get("/settings?notice=timezone")
    assert "Saved. Times" in follow.text
    assert selected_zone(follow.text) == "America/Los_Angeles"
    assert format_when(STAMP, ZoneInfo("America/Los_Angeles")) in client.get("/").text
    assert format_when(STAMP, ZoneInfo("America/New_York")) not in client.get("/").text

    back = client.post("/settings/timezone", data={"zone": "auto"}, follow_redirects=True)
    assert back.status_code == 200
    assert selected_zone(back.text) == "auto"
    shown = format_when(STAMP, ZoneInfo(computer_timezone()))
    assert shown in client.get("/").text
    assert client.post("/settings/timezone", data={"zone": "Mars/Olympus"}).status_code == 400


def test_offsets_west_of_greenwich_are_negative():
    winter = datetime(2026, 1, 15, tzinfo=timezone.utc)
    summer = datetime(2026, 7, 15, tzinfo=timezone.utc)
    assert offset_label(ZoneInfo("Atlantic/Cape_Verde"), winter) == "UTC-1"
    assert offset_label(ZoneInfo("America/New_York"), winter) == "UTC-5"
    assert offset_label(ZoneInfo("America/New_York"), summer) == "UTC-4"
    assert offset_label(ZoneInfo("America/Chicago"), summer) == "UTC-5"
    assert offset_label(ZoneInfo("Europe/Paris"), winter) == "UTC+1"
    assert offset_label(ZoneInfo("Asia/Kolkata"), winter) == "UTC+5:30"
    assert offset_label(ZoneInfo("UTC"), winter) == "UTC+0"


def test_the_list_reads_like_windows_with_the_standard_offset_all_year():
    winter = datetime(2026, 1, 15, tzinfo=timezone.utc)
    october = datetime(2026, 10, 2, 22, tzinfo=timezone.utc)
    for moment in (winter, october):
        assert zone_option("America/New_York", moment) == "(UTC-05:00) Eastern Time (US & Canada)"
        assert zone_option("America/Chicago", moment) == "(UTC-06:00) Central Time (US & Canada)"
        assert zone_option("Atlantic/Cape_Verde", moment) == "(UTC-01:00) Cabo Verde Is."
        assert zone_option("Asia/Kolkata", moment) == "(UTC+05:30) Chennai, Kolkata, Mumbai, New Delhi"
    assert zone_option("UTC", october) == "(UTC) Coordinated Universal Time"
    assert offset_label(ZoneInfo("America/New_York"), october) == "UTC-4"
    assert on_daylight_time(ZoneInfo("America/New_York"), october)
    assert not on_daylight_time(ZoneInfo("America/New_York"), winter)

    labels = [label for _name, label in zone_choices(october)]
    assert labels[0] == "(UTC-12:00) International Date Line West"
    assert labels[-1] == "(UTC+14:00) Kiritimati Island"
    assert labels.index("(UTC-05:00) Eastern Time (US & Canada)") < labels.index("(UTC) Coordinated Universal Time")
    assert labels.index("(UTC) Coordinated Universal Time") < labels.index("(UTC+00:00) Dublin, Edinburgh, Lisbon, London")
    kept = dict(zone_choices(october, keep="America/Toronto"))
    assert kept["America/Toronto"] == "(UTC-05:00) Toronto (America)"


def test_setup_lists_zones_like_windows_and_says_when_daylight_time_is_on(settings, store):
    client = TestClient(create_app(settings, store))
    page = client.get("/settings").text
    now_label = offset_label(ZoneInfo("America/New_York"))
    assert now_label.startswith("UTC-")
    assert selected_zone(page) == "America/New_York"
    assert ">(UTC-05:00) Eastern Time (US &amp; Canada)</option>" in page
    assert "This computer: (UTC" in page
    assert "Time there now: <b>" in page
    assert f"Eastern Time (US &amp; Canada) is {now_label} right now" in page
    assert 'data-tz="America/New_York"' in page


def test_an_evening_email_belongs_to_the_local_day():
    evening = SimpleNamespace(received_at="2026-10-02T01:30:00+00:00")
    assert str(received_day(evening.received_at, ZoneInfo("America/New_York"))) == "2026-10-01"
    assert str(received_day(evening.received_at)) == "2026-10-02"


def test_a_stamp_with_z_matches_the_offset_form():
    zulu = datetime(2026, 1, 15, 18, 30, tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert format_when(zulu, ZoneInfo("America/New_York"), IN_2026) == "Jan 15 · 13:30"


def test_the_fallback_zone_keeps_the_computers_daylight_saving(monkeypatch):
    # A New York computer in January that names no zone was matched to Bogota (UTC-5, but no daylight time).
    new_york = ZoneInfo("America/New_York")
    monkeypatch.setattr(clock, "_computer_offset", lambda moment: moment.astimezone(new_york).utcoffset())
    monkeypatch.setattr(clock.time, "timezone", 5 * 60 * 60)

    class January(datetime):
        @classmethod
        def now(cls, tz=None):
            moment = datetime(2026, 1, 15, 15, 0, tzinfo=timezone.utc)
            return moment if tz is None else moment.astimezone(tz)

    monkeypatch.setattr(clock, "datetime", January)
    name = _matching_offset()
    july = datetime(2026, 7, 15, 15, 0, tzinfo=timezone.utc)
    assert july.astimezone(ZoneInfo(name)).utcoffset() == july.astimezone(ZoneInfo("America/New_York")).utcoffset(), name


def test_casablanca_is_listed_with_its_windows_standard_offset():
    # tzdata calls Morocco's usual UTC+1 daylight time; Windows and Outlook list "(UTC+01:00) Casablanca".
    winter = datetime(2026, 1, 15, tzinfo=timezone.utc)
    assert zone_option("Africa/Casablanca", winter) == "(UTC+01:00) Casablanca"
    assert not on_daylight_time(ZoneInfo("Africa/Casablanca"), winter)


def test_the_pop_out_chat_window_carries_the_setup_zone(settings, store):
    client = TestClient(create_app(settings, store))
    page = client.get("/chat/window").text
    assert 'data-tz="America/New_York"' in page


def test_a_computer_that_changes_time_zone_is_followed_without_a_restart(monkeypatch, tmp_path):
    """tzlocal remembers its first answer for as long as the program runs: after a flight, "today" and every meeting
    stayed in the zone CloseDesk was opened in."""
    import tzlocal

    computer, remembered, asked = {"zone": "America/New_York"}, {}, []

    def reload():
        asked.append(1)
        remembered["zone"] = computer["zone"]

    monkeypatch.delenv("TZ", raising=False)
    monkeypatch.setattr(tzlocal, "reload_localzone", reload)
    monkeypatch.setattr(tzlocal, "get_localzone_name", lambda: remembered.setdefault("zone", computer["zone"]))
    moment = {"now": 1000.0}
    monkeypatch.setattr(clock.time, "monotonic", lambda: moment["now"])
    monkeypatch.setattr(clock, "_zone_read_at", None, raising=False)
    settings = Settings(data_dir=tmp_path / "data", inbox_dir=tmp_path / "inbox", timezone="auto", _env_file=None)
    assert settings.tz.key == "America/New_York"
    computer["zone"] = "America/Los_Angeles"
    moment["now"] += 61
    assert [settings.tz.key for _ in range(50)] == ["America/Los_Angeles"] * 50
    assert len(asked) == 2, "asked at most once a minute: every page reads the zone many times"
