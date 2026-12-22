"""The calendar says what is so: a meeting declined in Outlook goes, an all-day event from Outlook is its day in every
time zone, a question about several days gets all of them, days CloseDesk hasn't read are said to be, and the mail from a
meeting's people is found."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from controller_inbox import asked, assistant, outlook_sync, web
from controller_inbox import calendar_events as cal
from controller_inbox.calendar_events import Meeting
from helpers import PAGE
from test_calendar_edges import _invite, _record

NOW = datetime(2026, 9, 22, 13, tzinfo=timezone.utc)
TODAY = date(2026, 9, 22)  # a Tuesday
NEW_YORK, LOS_ANGELES = ZoneInfo("America/New_York"), ZoneInfo("America/Los_Angeles")


class Calendar(list):
    unreadable = 0
    cut_short = False


class Session:
    """Outlook's calendar holding ``meetings`` (uid, start, end, subject), read for the window asked for."""

    def __init__(self, *meetings, **state):
        self.meetings, self.state = meetings, state

    def calendar(self, start, end):
        found = Calendar(dict(uid=uid, start=a, end=b, subject=subject, busy="busy") for uid, a, b, subject in self.meetings
                         if start.isoformat() <= b and a <= end.isoformat())
        for key, value in self.state.items():
            setattr(found, key, value)
        return found


OWN = ("OWN", "2026-09-23T13:00:00+00:00", "2026-09-23T13:30:00+00:00", "1:1")


@pytest.fixture
def on(store):
    outlook_sync.connect(store, calendar=True, now=NOW)
    return store


def read(store, *meetings, at=NOW, **state):
    return outlook_sync.sync_calendar(store, Session(*meetings, **state), now=at)


def invited(store, email_id, uid, start, *, received, **kwargs):
    store.upsert_email(_record(email_id, sender="maya@taz.com", received=received))
    store.save_invites(email_id, cal.from_ics(_invite(uid, start, **kwargs), email_id=email_id, now=NOW), sender="maya@taz.com", received=received)


def listed(store, day="2026-09-23"):
    return [m["subject"] for m in store.meetings_between(day, (date.fromisoformat(day) + timedelta(days=1)).isoformat(), outlook=True)]


# Declined in Outlook before the calendar was read ----------------------------------------------------------------


def test_an_invitation_declined_before_the_next_calendar_read_goes(on):
    read(on, OWN)
    invited(on, "req", "PITCH", "20260923T150000Z", subject="Vendor pitch", received="2026-09-22T13:10:00+00:00")
    invited(on, "fwd", "FWD", "20260923T170000Z", subject="Forwarded file", received="2026-09-22T13:10:00+00:00")
    assert listed(on) == ["1:1", "Vendor pitch", "Forwarded file"], "just in: the calendar hasn't been read since"
    on.delete_emails(["req"])  # declining deletes the request in Outlook, and the sync follows
    read(on, OWN, at=NOW + timedelta(hours=1))
    assert listed(on) == ["1:1", "Forwarded file"], "one whose email is still there stays"
    # Accepted after all, or put back: Outlook has it, so it shows.
    pitch = ("PITCH", "2026-09-23T15:00:00+00:00", "2026-09-23T16:00:00+00:00", "Vendor pitch")
    read(on, OWN, pitch, at=NOW + timedelta(hours=2))
    assert listed(on) == ["1:1", "Vendor pitch", "Forwarded file"]


@pytest.mark.parametrize("state", [{"unreadable": 2}, {"cut_short": True}])
def test_a_calendar_not_read_whole_takes_no_invitation_away(on, state):
    invited(on, "req", "PITCH", "20260923T150000Z", subject="Vendor pitch", received="2026-09-22T13:10:00+00:00")
    on.delete_emails(["req"])
    read(on, OWN, at=NOW + timedelta(hours=1), **state)
    assert listed(on) == ["1:1", "Vendor pitch"]


def test_one_whose_update_is_still_in_the_inbox_stays(on):
    invited(on, "first", "PITCH", "20260923T150000Z", subject="Vendor pitch", received="2026-09-22T13:10:00+00:00")
    invited(on, "update", "PITCH", "20260923T160000Z", subject="Vendor pitch", sequence=1, received="2026-09-22T13:20:00+00:00")
    on.delete_emails(["first"])
    read(on, OWN, at=NOW + timedelta(hours=1))
    assert listed(on) == ["1:1", "Vendor pitch"]


def test_an_invitation_outlooks_calendar_does_not_have_says_so(on, settings):
    invited(on, "fwd", "FWD", "20260923T170000Z", subject="Forwarded file", received="2026-09-22T13:10:00+00:00")
    client = TestClient(web.create_app(settings, on), headers=PAGE)

    def off():
        rows = client.get("/api/calendar?start=2026-09-23&end=2026-09-23").json()["meetings"]
        return {row["subject"]: row["off_calendar"] for row in rows}

    assert off() == {"Forwarded file": False}, "not read yet: nothing to say"
    read(on, OWN, at=NOW + timedelta(hours=1))
    assert off() == {"1:1": False, "Forwarded file": True}
    source = assistant.calendar_source(on, settings, TODAY.isoformat(), "What meetings do I have tomorrow?")
    [line] = [line for line in source.body_text.splitlines() if "Forwarded file" in line]
    assert "not on the Outlook calendar" in line and source.body_text.count("not on the Outlook calendar") == 1
    outlook_sync.set_calendar(on, False)
    assert off() == {"Forwarded file": False}


# All-day events as Outlook writes them ------------------------------------------------------------------------------


def exchange(*lines, start="20261005T000000", end="20261006T000000", zone="Eastern Standard Time", more=""):
    event = ["BEGIN:VEVENT", "UID:WFH", "SUMMARY:WFH", f"DTSTART;TZID={zone}:{start}", f"DTEND;TZID={zone}:{end}",
             *lines, "X-MICROSOFT-CDO-ALLDAYEVENT:TRUE", "END:VEVENT"]
    return "\r\n".join(["BEGIN:VCALENDAR", "METHOD:REQUEST", *event, *([more] if more else []), "END:VCALENDAR", ""])


@pytest.mark.parametrize("tz", [NEW_YORK, LOS_ANGELES, ZoneInfo("Asia/Tokyo")])
def test_an_all_day_event_from_outlook_is_that_day_everywhere(tz):
    [one] = [cal.shown(m.to_row(), tz) for m in cal.from_ics(exchange(), email_id="e", now=NOW)]
    assert (one["start"], one["end"], one["all_day"]) == ("2026-10-05", "2026-10-06", True)
    [three] = [cal.shown(m.to_row(), tz) for m in cal.from_ics(exchange(end="20261008T000000"), email_id="e", now=NOW)]
    assert (three["start"], three["end"], three["all_day"]) == ("2026-10-05", "2026-10-08", True)


def test_a_repeating_all_day_event_keeps_its_days_its_skipped_and_its_moved_ones():
    moved = "\r\n".join(["BEGIN:VEVENT", "UID:WFH", "SUMMARY:WFH (moved)", "RECURRENCE-ID;TZID=Eastern Standard Time:20261019T000000",
                         "DTSTART;TZID=Eastern Standard Time:20261020T000000", "DTEND;TZID=Eastern Standard Time:20261021T000000",
                         "X-MICROSOFT-CDO-ALLDAYEVENT:TRUE", "END:VEVENT"])
    text = exchange("RRULE:FREQ=WEEKLY;COUNT=4;BYDAY=MO", "EXDATE;TZID=Eastern Standard Time:20261012T000000", more=moved)
    found = [(m.start, m.all_day, m.subject) for m in cal.from_ics(text, email_id="e", now=NOW)]
    assert sorted(found) == [("2026-10-05", True, "WFH"), ("2026-10-20", True, "WFH (moved)"), ("2026-10-26", True, "WFH")]
    # The moved week alone, as Outlook sends it.
    alone = exchange().replace("UID:WFH", "UID:WFH\r\nRECURRENCE-ID;TZID=Eastern Standard Time:20261005T000000")
    [one] = cal.from_ics(alone, email_id="e", now=NOW)
    assert (one.start, one.occurrence, one.all_day) == ("2026-10-05", "2026-10-05", True)


def test_a_meeting_with_hours_marked_all_day_keeps_its_hours():
    [one] = cal.from_ics(exchange(start="20261005T090000", end="20261005T170000"), email_id="e", now=NOW)
    assert not one.all_day and one.start == "2026-10-05T13:00:00+00:00"


def test_all_day_events_already_stored_by_the_hour_are_read_again_once(store, settings):
    from controller_inbox.models import AttachmentRecord, DocumentType

    text = exchange()
    email = _record("old", received="2026-09-21T09:00:00+00:00")
    email.has_attachments = True
    email.attachments = [AttachmentRecord(id="old-1", email_id="old", filename="invite.ics", content_type="text/calendar", size_bytes=len(text),
                                          sha256="1" * 64, extracted_text=text, document_type=DocumentType.MEETING, document_confidence=0.9)]
    store.upsert_email(email)
    kept = Meeting(uid="WFH", start="2026-10-05T04:00:00+00:00", end="2026-10-06T04:00:00+00:00", subject="WFH", source="invite", email_id="old")
    store.save_invites("old", [kept], sender="maya@taz.com", received=email.received_at)
    store.set_state(cal.CATCH_UP_KEY, "done")  # this computer has done the older catching up
    cal.catch_up_invites(store, settings, now=NOW)
    [one] = store.meetings_between("2026-10-05", "2026-10-06")
    assert (one["start"], one["end"], one["all_day"]) == ("2026-10-05", "2026-10-06", True)
    # Once: a meeting that is two whole days by the hour isn't read again at every start.
    store.save_invites("old", [kept], sender="maya@taz.com", received=email.received_at)
    cal.catch_up_invites(store, settings, now=NOW)
    assert not store.meetings_between("2026-10-05", "2026-10-06")[0]["all_day"]


# Several days in one question ---------------------------------------------------------------------------------------


@pytest.fixture
def booked(store):
    meetings = [("t", "2026-09-22T14:00:00+00:00", "2026-09-22T14:30:00+00:00", "Standup"),
                ("x", "2026-09-23T14:00:00+00:00", "2026-09-23T15:00:00+00:00", "Cash call"),
                ("y", "2026-09-25T14:00:00+00:00", "2026-09-25T18:00:00+00:00", "Audit committee"),
                ("z", "2026-10-07T14:00:00+00:00", "2026-10-07T18:00:00+00:00", "Close review")]
    outlook_sync.connect(store, calendar=True, now=NOW)
    read(store, *meetings)
    return store


def answer(store, settings, question):
    source = assistant.calendar_source(store, settings, TODAY.isoformat(), question)
    return source.body_text, assistant._meetings_for(question, source.body_text, TODAY.isoformat(), " [1]", source.read)


@pytest.mark.parametrize("question, has, lacks", [
    ("Am I free Thursday or Friday?", ["Audit committee"], ["Cash call", "Close review", "Standup"]),
    ("Am I free on Thursday and Friday?", ["Audit committee"], ["Cash call"]),
    ("Am I free Thursday morning or Friday afternoon?", ["Audit committee"], ["Cash call"]),
    ("Am I free Thu or Fri?", ["Audit committee"], ["Cash call"]),
    ("What meetings do I have today and tomorrow?", ["Standup", "Cash call"], ["Audit committee"]),
    ("Do I have meetings this afternoon or on Friday?", ["Standup", "Audit committee"], ["Cash call"]),
    ("Am I free Oct 5-9?", ["Close review"], ["Audit committee"]),
    ("Am I free October 5th to 9th?", ["Close review"], ["Audit committee"]),
    ("Am I free 5-9 October?", ["Close review"], ["Audit committee"]),
    ("Am I free between Oct 5 and Oct 9?", ["Close review"], ["Audit committee"]),
    ("Am I free between October 5 and 9?", ["Close review"], ["Audit committee"]),
    ("Am I free from Wednesday to Friday?", ["Cash call", "Audit committee"], ["Standup", "Close review"]),
    ("Am I busy Monday through Friday?", [], ["Standup", "Cash call", "Close review"]),
    ("What meetings do I have in the next two weeks?", ["Standup", "Cash call", "Audit committee", "Close review"], []),
    ("What meetings do I have in the next 3 weeks?", ["Standup", "Cash call", "Audit committee", "Close review"], []),
    ("Am I free Friday or next Monday?", ["Audit committee"], ["Cash call"]),
    ("What meetings are there this week and next week?", ["Standup", "Cash call", "Audit committee"], ["Close review"]),
    ("What meetings do I have this week or next?", ["Standup", "Cash call", "Audit committee"], ["Close review"]),
    ("Am I free Oct 6 and 7?", ["Close review"], ["Audit committee"]),
    ("Am I free Tuesday or Wednesday in the week of October 5?", [], []),
])
def test_all_the_days_asked_about_are_looked_at(booked, settings, question, has, lacks):
    for text in answer(booked, settings, question):
        for subject in has:
            assert subject in text, (question, text)
        for subject in lacks:
            assert subject not in text, (question, text)


def test_the_answer_says_which_of_the_days_are_free(booked, settings):
    body, text = answer(booked, settings, "Am I free Thursday or Friday?")
    assert text.splitlines()[0] == "You have 1 meeting on Friday September 25 [1], and nothing on Thursday September 24:"
    assert "Thursday September 24, 2026: none;" in body
    _body, text = answer(booked, settings, "Am I free Thursday or Saturday?")
    assert text == "Nothing on your calendar on Thursday September 24 or Saturday September 26 [1]."
    _body, text = answer(booked, settings, "What meetings do I have today and tomorrow?")
    assert text.splitlines()[0] == "You have 2 meetings today and tomorrow [1]:"


@pytest.mark.parametrize("question, first, last", [
    ("Am I free Monday Nov 23?", date(2026, 11, 23), date(2026, 11, 23)),
    ("Am I free on Nov 23 (Monday)?", date(2026, 11, 23), date(2026, 11, 23)),
    ("Do I have two days free next week?", date(2026, 9, 28), date(2026, 10, 4)),
    ("Am I free Monday next week?", date(2026, 9, 28), date(2026, 9, 28)),
    ("Am I free Tuesday or Wednesday next week?", date(2026, 9, 29), date(2026, 9, 30)),
    ("Is the month-end close meeting tomorrow?", date(2026, 9, 23), date(2026, 9, 23)),
    ("Which meetings do I have today about the March and April close?", TODAY, TODAY),
    ("What meetings did I have from Wednesday to Friday?", date(2026, 9, 16), date(2026, 9, 18)),
    ("What meetings did I have in the last two weeks?", date(2026, 9, 8), TODAY),
    ("What meetings did I have two weeks ago?", None, None),
    ("What meetings do I have in October and November?", date(2026, 10, 1), date(2026, 11, 30)),
    ("Is this Friday or next Friday better for a meeting?", date(2026, 9, 25), date(2026, 10, 2)),
    ("Am I free the week of October 5?", date(2026, 10, 5), date(2026, 10, 11)),
    ("Which meetings do I have in Q4?", date(2026, 10, 1), date(2026, 12, 31)),
    ("Am I free until Friday?", TODAY, date(2026, 9, 25)),
    ("Do I have any meetings before Friday?", TODAY, date(2026, 9, 24)),
    ("What do I need to know before Friday's audit meeting?", date(2026, 9, 25), date(2026, 9, 25)),
    ("What meetings do I have after Thursday?", date(2026, 9, 25), date(2026, 10, 15)),
    ("Am I free from 2 to 4 on Friday?", date(2026, 9, 25), date(2026, 9, 25)),
    ("What's my 2nd meeting today?", TODAY, TODAY),
    ("What meetings do I have?", None, None),
])
def test_the_days_a_question_means(question, first, last):
    found = asked.days(question, TODAY)
    assert (found and found.parts[0][0], found and found.parts[-1][1]) == (first, last), found


# Days not read ------------------------------------------------------------------------------------------------------


BOARD = ("b", "2027-04-15T14:00:00+00:00", "2027-04-15T18:00:00+00:00", "Board of directors")


def test_a_day_past_what_was_read_is_not_called_free(on, settings):
    read(on, OWN, BOARD)
    for question in ("Am I free on April 15?", "What meetings do I have in April?", "Am I free on April 15, 2028?"):
        body, text = answer(on, settings, question)
        assert "CloseDesk reads your Outlook calendar only up to March 20, 2027" in body, body
        assert "Nothing on your calendar" not in text and ": none" not in body, (text, body)
        assert "only up to March 20, 2027, so it can't say" in text
    # Partly past it: what is known is listed, and the rest is said not to be known.
    _body, text = answer(on, settings, "What meetings do I have in March?")
    assert "Nothing on your calendar in March up to March 20" in text and "can't say about the days after" in text
    _body, text = answer(on, settings, "Am I free on January 14?")
    assert text == "Nothing on your calendar on Thursday January 14 [1]."


def test_a_day_before_what_was_read_is_not_called_free(on, settings):
    read(on, OWN)
    _body, text = answer(on, settings, "What meetings did I have on May 4?")
    assert "only from June 25, 2026" in text and "Nothing on your calendar" not in text
    # Kept from an earlier read, further back than the last one looked.
    read(on, OWN, at=NOW + timedelta(days=60))
    assert "only from June 25, 2026" in answer(on, settings, "What meetings did I have on May 4?")[1]


# The mail about a meeting -------------------------------------------------------------------------------------------


def wrote(store, email_id, subject, received, *, sender="dana@taz.com", name="Dana Ortiz"):
    email = _record(email_id, sender=sender, received=received)
    email.subject, email.sender_name = subject, name
    store.upsert_email(email)


@pytest.mark.parametrize("organizer", ["Dana Ortiz <dana@taz.com>", "Dana Ortiz", "Ortiz, Dana"])
def test_what_a_meetings_people_wrote_just_before_it_is_listed(store, organizer):
    wrote(store, "a", "Agenda for tomorrow", "2026-09-21T13:00:00+00:00")
    wrote(store, "b", "Open accruals list", "2026-09-22T09:00:00+00:00")
    wrote(store, "old", "Travel policy", "2026-09-10T13:00:00+00:00")
    wrote(store, "after", "Notes from today", "2026-09-22T19:00:00+00:00")
    wrote(store, "other", "Lunch", "2026-09-22T09:00:00+00:00", sender="sam@taz.com", name="Sam Lee")
    wrote(store, "mine", "Note to self", "2026-09-22T09:00:00+00:00", sender="me@taz.com", name="Me")
    meeting = Meeting(uid="w", start="2026-09-22T14:00:00+00:00", end="2026-09-22T14:30:00+00:00", subject="Weekly sync",
                      organizer=organizer, attendees=["Me <me@taz.com>"], source="outlook").to_row()
    assert [e.id for e in cal.related_mail(store, meeting, own={"me@taz.com"})] == ["b", "a"]


def test_mail_naming_the_meeting_comes_before_its_peoples_other_mail(store):
    wrote(store, "a", "Agenda for tomorrow", "2026-09-22T09:00:00+00:00")
    wrote(store, "b", "Accruals review: open items", "2026-09-18T09:00:00+00:00", sender="sam@taz.com", name="Sam Lee")
    meeting = Meeting(uid="w", start="2026-09-22T14:00:00+00:00", end="2026-09-22T14:30:00+00:00", subject="Accruals review",
                      organizer="Dana Ortiz", source="outlook").to_row()
    assert [e.id for e in cal.related_mail(store, meeting)] == ["b", "a"]
