"""What CloseDesk keeps of Outlook's calendar between two reads, private meetings, the calendars of other mailboxes,
and a calendar file saved again."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from controller_inbox import assistant, outlook_sync, services, today
from controller_inbox import calendar_events as cal
from controller_inbox.outlook_desktop import CalendarRead, OutlookError
from test_calendar_edges import _invite, _record

NOW = datetime(2026, 9, 22, 13, tzinfo=timezone.utc)
TODAY = date(2026, 9, 22)  # a Tuesday


def meeting(uid, start, *, hours=1, **more):
    """A meeting as ``OutlookSession.calendar`` gives it: "09-24 14:00" is that time in UTC, "09-24" the whole day."""
    if " " not in start:
        day = date.fromisoformat(f"2026-{start}")
        return {"uid": uid, "start": day.isoformat(), "end": (day + timedelta(days=1)).isoformat(), "all_day": True, "subject": uid, **more}
    at = datetime.fromisoformat(f"2026-{start}+00:00")
    return {"uid": uid, "start": at.isoformat(timespec="seconds"), "end": (at + timedelta(hours=hours)).isoformat(timespec="seconds"), "subject": uid, "busy": "busy", **more}


class Outlook:
    """Outlook's calendar, and other mailboxes' by name: each read is noted as (mailbox, days asked for)."""

    def __init__(self, *meetings, declined=(), unreadable=0, **shared):
        self.meetings, self.declined, self.unreadable, self.shared, self.reads = list(meetings), list(declined), unreadable, shared, []

    def calendar(self, start, end, mailbox=""):
        self.reads.append((mailbox, (end - start).days))
        listed = self.shared[mailbox] if mailbox else self.meetings
        if isinstance(listed, Exception):
            raise listed
        return CalendarRead([one for one in listed if start.isoformat() <= one["end"] and one["start"] <= end.isoformat()],
                            declined=self.declined, unreadable=self.unreadable)


@pytest.fixture
def on(store):
    outlook_sync.connect(store, calendar=True, now=NOW)
    return store


def listed(store, settings, first=TODAY, last=date(2027, 3, 1)):
    return [(m["subject"], m["start"][:10], m["calendar"]) for m in services.meetings_on(store, settings, first, last)]


def ask(store, settings, question, day=TODAY):
    source = assistant.calendar_source(store, settings, day.isoformat(), question)
    return assistant._meetings_for(question, source.body_text, day.isoformat(), " [1]", source.read, coming=source.coming, note=source.note), source.body_text


# Between two reads -----------------------------------------------------------------------------------------------


def test_the_coming_days_are_read_with_every_sync_and_the_whole_once_an_hour(on, settings):
    outlook = Outlook(meeting("Close call", "09-24 14:00"), meeting("Board", "12-01 14:00"))
    outlook_sync.sync_calendar(on, outlook, now=NOW)
    whole = outlook_sync.calendar_read(on)
    soon = NOW + timedelta(minutes=15)
    assert not outlook_sync.calendar_due(on, soon)
    outlook.meetings.append(meeting("Bank visit", "09-25 14:00"))
    outlook_sync.sync_calendar(on, outlook, now=soon, near=True)
    assert outlook.reads == [("", 270), ("", 17)], "only the days around today the second time"
    assert [name for name, *_ in listed(on, settings)] == ["Close call", "Bank visit", "Board"], "the later ones stay"
    assert outlook_sync.calendar_read(on) == whole, "when the whole was read is still said as it was"
    assert outlook_sync.calendar_seen(on) == soon


@pytest.mark.parametrize("moved_to", ["11-20 14:00", "09-23 09:00", None])
def test_a_meeting_gone_from_the_coming_days_is_looked_for_in_the_whole_calendar(on, settings, moved_to):
    outlook = Outlook(meeting("Close call", "09-24 14:00"))
    outlook_sync.sync_calendar(on, outlook, now=NOW)
    outlook.meetings = [meeting("Close call", moved_to)] if moved_to else []
    outlook_sync.sync_calendar(on, outlook, now=NOW + timedelta(minutes=15), near=True)
    assert [day for _name, day, _whose in listed(on, settings)] == ([f"2026-{moved_to[:5]}"] if moved_to else [])


def test_a_later_meeting_moved_into_the_coming_days_is_not_listed_twice(on, settings):
    outlook = Outlook(meeting("Audit kick-off", "11-20 14:00"), meeting("Weekly", "11-23 14:00", recurring=True))
    outlook_sync.sync_calendar(on, outlook, now=NOW)
    outlook.meetings = [meeting("Audit kick-off", "09-24 14:00"), meeting("Weekly", "09-28 14:00", recurring=True)]
    outlook_sync.sync_calendar(on, outlook, now=NOW + timedelta(minutes=15), near=True)
    assert [(name, day) for name, day, _ in listed(on, settings)] == [
        ("Audit kick-off", "2026-09-24"), ("Weekly", "2026-09-28"), ("Weekly", "2026-11-23")], "a repeating one has its other weeks"


def test_whole_days_at_the_edge_of_the_coming_days_do_not_read_everything_again(on):
    # Kept by its date, the last day's all-day meeting begins at local midnight, after the hour the read ends at.
    outlook = Outlook(meeting("Close day", "10-06"), meeting("Day off", "09-21"))
    outlook_sync.sync_calendar(on, outlook, now=NOW)
    outlook_sync.sync_calendar(on, outlook, now=NOW + timedelta(minutes=15), near=True)
    assert len(outlook.reads) == 2 and len(on.meetings_between("2026-09-20", "2026-10-10")) == 2


def test_nothing_goes_when_some_of_the_coming_days_could_not_be_read(on, settings):
    outlook = Outlook(meeting("Close call", "09-24 14:00"), meeting("Board", "09-25 14:00"))
    outlook_sync.sync_calendar(on, outlook, now=NOW)
    outlook.meetings, outlook.unreadable = [meeting("Close call", "09-24 14:00")], 1
    outlook_sync.sync_calendar(on, outlook, now=NOW + timedelta(minutes=15), near=True)
    assert [name for name, *_ in listed(on, settings)] == ["Close call", "Board"] and len(outlook.reads) == 2


def test_the_mail_sync_reads_the_coming_days_each_time(on, settings):
    outlook = Outlook(meeting("Close call", "09-24 14:00"))
    outlook.folders, outlook.account = (lambda: []), (lambda: "maya@taz.com")
    outlook_sync.sync(on, settings, outlook, now=NOW)
    outlook_sync.sync(on, settings, outlook, now=NOW + timedelta(minutes=15))
    outlook_sync.sync(on, settings, outlook, now=NOW + timedelta(minutes=61))
    assert [days for _mailbox, days in outlook.reads] == [270, 17, 270]
    outlook_sync.set_calendar(on, False)
    outlook_sync.sync(on, settings, outlook, now=NOW + timedelta(minutes=90))
    assert len(outlook.reads) == 3 and outlook_sync.calendar_seen(on) is None


def test_the_invitation_of_a_declined_meeting_is_not_shown(on, settings):
    # Outlook set to keep declined meetings lists them still.
    on.upsert_email(_record("e1", sender="maya@taz.com", received=NOW.isoformat()))
    on.save_invites("e1", cal.from_ics(_invite("PITCH", "20260924T140000Z"), email_id="e1", now=NOW), sender="maya@taz.com", received=NOW.isoformat())
    assert len(listed(on, settings)) == 1
    outlook_sync.sync_calendar(on, Outlook(declined=["PITCH"]), now=NOW)
    assert listed(on, settings) == []


# Private meetings --------------------------------------------------------------------------------------------------


def private(uid, start, **more):
    row = meeting(uid, start, private=True, **more)
    del row["subject"]
    return row


def test_a_private_meeting_is_its_time_everywhere_and_its_invitation_adds_nothing(on, settings):
    on.upsert_email(_record("e1", sender="maya@taz.com", received=NOW.isoformat()))
    [invited] = cal.from_ics(_invite("TALK", "20260923T140000Z"), email_id="e1", now=NOW)
    invited.subject, invited.location = "Severance of Sam", "Room 4"
    on.save_invites("e1", [invited], sender="maya@taz.com", received=NOW.isoformat())
    outlook_sync.sync_calendar(on, Outlook(private("TALK", "09-23 14:00")), now=NOW)
    [shown] = services.meetings_on(on, settings, TODAY, date(2026, 9, 30))
    assert (shown["subject"], shown["location"], shown["organizer"], shown["attendees"], shown["private"]) == ("Private meeting", "", "", [], True)
    answer, body = ask(on, settings, "what's on tomorrow?")
    assert "Private meeting" in answer and "Severance" not in answer + body and "Room 4" not in answer + body and "maya" not in answer + body
    assert any("First meeting tomorrow: Private meeting at" in said for said in today._what_next(on, settings, TODAY)[1])
    row = on.meeting(shown["id"])
    assert cal.related_mail(on, row) == [], "no mail is put beside it"


def test_an_invitation_marked_private_is_its_time_on_the_calendar_and_itself_as_mail(store, settings):
    text = _invite("TALK", "20260923T140000Z").replace("BEGIN:VEVENT\r\n", "BEGIN:VEVENT\r\nCLASS:PRIVATE\r\nLOCATION:Room 4\r\n")
    [read] = cal.from_ics(text, email_id="e1", now=NOW)
    assert read.private and read.subject not in ("", "Private meeting"), "the mail says what it says"
    store.upsert_email(_record("e1", sender="maya@taz.com", received=NOW.isoformat()))
    store.save_invites("e1", [read], sender="maya@taz.com", received=NOW.isoformat())
    [row] = store.meetings_between("2026-09-23", "2026-09-24")
    assert (row["subject"], row["location"], row["attendees"]) == ("", "", [])
    [shown] = services.meetings_on(store, settings, TODAY, date(2026, 9, 30))
    assert (shown["subject"], shown["organizer"]) == ("Private meeting", "")
    assert [email.id for email in cal.related_mail(store, row)] == ["e1"], "its own email opens from it"


def test_a_private_meeting_in_somebodys_calendar_file_is_only_its_time():
    for method in ("METHOD:PUBLISH\r\n", ""):
        text = f"BEGIN:VCALENDAR\r\n{method}BEGIN:VEVENT\r\nUID:a\r\nCLASS:CONFIDENTIAL\r\nSUMMARY:Severance\r\nLOCATION:Room 4\r\nORGANIZER:mailto:x@taz.com\r\nDTSTART:20260923T140000Z\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
        [found] = cal.from_ics(text, now=NOW)
        assert (found.subject, found.location, found.organizer) == ("Private meeting", "", "") and cal.title_of(text.encode()) == ""


def test_an_outlook_request_marked_private_is_a_private_meeting(monkeypatch):
    import extract_msg
    from extract_msg.msg_classes import MeetingRequest

    class Request(MeetingRequest):
        appointmentStartWhole = datetime(2026, 9, 23, 14, tzinfo=timezone.utc)
        appointmentEndWhole = datetime(2026, 9, 23, 15, tzinfo=timezone.utc)
        appointmentSubType, subject, location, sender = False, "Severance", "Room 4", "Maya"
        allAttendeesString, isRecurring, appointmentRecur, sensitivity = "", False, None, 2
        cleanGlobalObjectID = globalObjectID = b"\x04" * 40

        def __init__(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(extract_msg, "openMsg", lambda *_args, **_options: Request())
    assert [m.private for m in cal.from_msg("x.msg")] == [True]


# The calendars of other mailboxes ------------------------------------------------------------------------------------


def test_other_mailboxes_calendars_are_read_only_once_picked(on, settings):
    outlook = Outlook(meeting("Close call", "09-24 14:00"), **{"AP Team": [meeting("Payment run", "09-24 15:00"), meeting("Close call", "09-24 14:00")]})
    outlook_sync.sync_calendar(on, outlook, now=NOW)
    assert outlook_sync.shared_calendars(on) == [] and {mailbox for mailbox, _days in outlook.reads} == {""}
    outlook_sync.set_shared_calendars(on, ["AP Team"])
    assert outlook_sync.calendar_due(on, NOW + timedelta(minutes=5)), "not left for an hour"
    assert outlook_sync.calendar_read(on).at == NOW, "the user's own was still read when it was"
    outlook_sync.sync_calendar(on, outlook, now=NOW + timedelta(minutes=5))
    assert not outlook_sync.calendar_due(on, NOW + timedelta(minutes=10))
    assert listed(on, settings) == [("Close call", "2026-09-24", ""), ("Payment run", "2026-09-24", "AP Team")], "one on both shows once, as the user's"
    outlook_sync.set_shared_calendars(on, [])
    assert listed(on, settings) == [("Close call", "2026-09-24", "")]


def test_a_shared_calendars_meeting_is_not_the_users_own(on, settings):
    outlook_sync.set_shared_calendars(on, ["AP Team"])
    outlook_sync.sync_calendar(on, Outlook(**{"AP Team": [meeting("Payment run", "09-23 15:00")]}), now=NOW)
    answer, body = ask(on, settings, "am I free tomorrow?")
    assert answer.startswith("Nothing on your calendar on Wednesday September 23 [1]: what is there is on a calendar shared with you.")
    assert "Payment run · on the calendar of AP Team" in answer and "Payment run · on the calendar of AP Team" in body
    assert not any("First meeting" in said for said in today._what_next(on, settings, TODAY)[1])


def test_a_shared_calendar_that_cannot_be_read_keeps_what_was_and_says_so(on, settings):
    outlook_sync.set_shared_calendars(on, ["AP Team", "Payroll"])
    outlook = Outlook(meeting("Close call", "09-24 14:00"), **{"AP Team": [meeting("Payment run", "09-24 15:00")], "Payroll": [meeting("Pay day", "09-25")]})
    outlook_sync.sync_calendar(on, outlook, now=NOW)
    outlook.shared["AP Team"], outlook.shared["Payroll"] = OutlookError("The calendar of AP Team isn't open in Outlook."), []
    failed = []
    later = NOW + timedelta(hours=2)
    outlook_sync.sync_calendar(on, outlook, now=later, failed=failed)
    assert [row["error"] for row in failed] == ["The calendar of AP Team isn't open in Outlook."]
    assert [name for name, *_ in listed(on, settings)] == ["Close call", "Payment run"]
    said = outlook_sync.shared_read(on)
    assert said["AP Team"]["at"] == NOW.isoformat() and said["AP Team"]["error"] and said["Payroll"] == {"at": later.isoformat(), "error": ""}
    outlook_sync.disconnect(on)
    outlook_sync.connect(on, calendar=True, now=later)
    assert outlook_sync.shared_calendars(on) == [], "a new yes is for the user's own calendar"


# What the chat and Today say ---------------------------------------------------------------------------------------------


def test_the_next_meeting_is_the_next_one_from_now(on, settings, monkeypatch):
    outlook_sync.sync_calendar(on, Outlook(
        meeting("Cancelled one", "09-23 12:00", cancelled=True), meeting("Payday", "09-23", busy="free"), meeting("Close call", "09-23 14:00"),
        meeting("Later", "09-24 14:00")), now=NOW)
    for question in ("When is my next meeting?", "what's my next call?"):
        answer, body = ask(on, settings, question)
        assert answer.startswith("Your next meeting [1]:\n- Wed Sep 23") and "Close call" in answer and "Later" not in answer
        assert "The next one from now: 2026-09-23" in body.splitlines()[0]
    assert "Close call at" in " ".join(today._what_next(on, settings, TODAY)[1])
    outlook_sync.sync_calendar(on, Outlook(meeting("Long past", "09-10 14:00"), meeting("Payday", "09-23", busy="free")), now=NOW)
    assert ask(on, settings, "When is my next meeting?")[0].startswith("No meeting on your calendar in the next three weeks [1].")


def test_an_all_day_note_shown_as_free_is_not_the_first_meeting(on, settings):
    outlook_sync.sync_calendar(on, Outlook(meeting("Payday", "09-23", busy="free")), now=NOW)
    assert not any("First meeting" in said for said in today._what_next(on, settings, TODAY)[1])


def test_part_of_a_day_is_that_part(on, settings):
    noon = datetime(2026, 9, 24, 12, tzinfo=settings.tz).astimezone(timezone.utc)
    early = f"{noon - timedelta(hours=3):%m-%d %H:%M}"
    outlook_sync.sync_calendar(on, Outlook(meeting("Morning call", early)), now=NOW)
    assert ask(on, settings, "Am I free Thursday afternoon?")[0] == "Nothing on your calendar on Thursday September 24 in the afternoon [1]."
    assert "You have 1 meeting on Thursday September 24 in the morning [1]" in ask(on, settings, "Am I free Thursday morning?")[0]
    assert "You have 1 meeting on Thursday" in ask(on, settings, "Am I free Thursday?")[0]


def test_a_day_has_its_own_whole_day_meetings_only(on, settings):
    outlook_sync.sync_calendar(on, Outlook(meeting("Day before", "09-22"), meeting("Fair", "09-23"), meeting("Day after", "09-24")), now=NOW)
    body = assistant.calendar_source(on, settings, TODAY.isoformat(), "what's on tomorrow?").body_text
    assert "Fair" in body and "Day before" not in body and "Day after" not in body


def test_an_answer_says_when_the_calendar_is_old_or_not_read(on, settings):
    outlook_sync.sync_calendar(on, Outlook(meeting("Close call", "09-28 14:00")), now=NOW)
    assert "last read" not in ask(on, settings, "Am I free Monday?")[0]
    assert "Your Outlook calendar was last read" in ask(on, settings, "Am I free Monday?", TODAY + timedelta(days=4))[0]
    outlook_sync.disconnect(on)
    on.upsert_email(_record("e1", sender="maya@taz.com", received=NOW.isoformat()))
    on.save_invites("e1", cal.from_ics(_invite("U1", "20260928T140000Z"), email_id="e1", now=NOW), sender="maya@taz.com", received=NOW.isoformat())
    assert "CloseDesk doesn't read your Outlook calendar" in ask(on, settings, "Am I free tomorrow?")[0]


# A calendar file, saved and dropped in ----------------------------------------------------------------------------------------


def export(*events, name="Maya Chen", cal_id="{A1}", clip=None):
    head = [f"X-WR-CALNAME:{name}"] + ([f"X-WR-RELCALID:{cal_id}"] if cal_id else []) + ([f"X-CLIPSTART:{clip[0]}T000000Z", f"X-CLIPEND:{clip[1]}T000000Z"] if clip else [])
    rows = [f"BEGIN:VEVENT\r\nUID:{uid}\r\nSUMMARY:{uid}\r\nDTSTART:{start}\r\nEND:VEVENT\r\n" for uid, start in events]
    return ("\r\n".join(["BEGIN:VCALENDAR", "METHOD:PUBLISH", *head]) + "\r\n" + "".join(rows) + "END:VCALENDAR\r\n").encode()


@pytest.fixture
def drop(store, settings):
    import os

    from controller_inbox.folder_mail import ingest_folder

    settings.inbox_incoming.mkdir(parents=True, exist_ok=True)

    def put(data, minutes):
        path = settings.inbox_incoming / f"calendar{minutes}.ics"
        path.write_bytes(data)
        at = (NOW + timedelta(minutes=minutes)).timestamp()
        os.utime(path, (at, at))
        return ingest_folder(store, settings, now=NOW + timedelta(minutes=minutes))

    return put


def test_a_calendar_saved_again_replaces_the_one_before(store, settings, drop):
    drop(export(("Close call", "20260924T140000Z"), ("Dropped since", "20260925T140000Z"), ("Moved", "20260926T140000Z")), 0)
    assert len(listed(store, settings)) == 3
    drop(export(("Close call", "20260924T140000Z"), ("Moved", "20260928T140000Z"), ("New", "20260929T140000Z")), 10)
    assert [(name, day) for name, day, _ in listed(store, settings)] == [("Close call", "2026-09-24"), ("Moved", "2026-09-28"), ("New", "2026-09-29")]


def test_a_calendar_saved_for_fewer_days_keeps_the_others(store, settings, drop):
    drop(export(("Close call", "20260924T140000Z"), ("Board", "20261125T140000Z")), 0)
    drop(export(("New", "20260923T140000Z"), clip=("20260922", "20260930")), 10)
    assert [name for name, *_ in listed(store, settings)] == ["New", "Board"]


@pytest.mark.parametrize("first, second, both", [("{A1}", "{B2}", True), ("", "", True), ("{A1}", "{A1}", False)])
def test_two_peoples_calendars_with_one_name_are_both_kept(store, settings, drop, first, second, both):
    drop(export(("Close call", "20260924T140000Z"), name="Calendar", cal_id=first), 0)
    drop(export(("Payment run", "20260925T140000Z"), name="Calendar", cal_id=second), 10)
    assert len(listed(store, settings)) == (2 if both else 1)


def test_a_long_calendars_meetings_near_today_are_read_before_its_old_ones():
    old = [(f"Old {n}", f"{(NOW - timedelta(days=3000) + timedelta(hours=n)):%Y%m%dT%H%M%SZ}") for n in range(cal.MAX_EVENTS + 500)]
    found = cal.from_ics(export(*old, ("Close call", "20260924T140000Z")), now=NOW)
    assert len(found) == cal.MAX_ROWS and "Close call" in {m.subject for m in found}
    padded = export(("Close call", "20260924T140000Z")).replace(b"BEGIN:VEVENT", b"X-PAD:" + b"x" * 1_500_000 + b"\r\nBEGIN:VEVENT", 1)
    assert [m.subject for m in cal.from_ics(padded, now=NOW)] == ["Close call"], "a whole calendar may be more than a megabyte"


def test_a_dropped_calendars_private_meetings_reach_no_search_or_answer(store, settings, drop):
    body = export(("Close call", "20260924T140000Z"), ("Severance of Sam", "20260925T140000Z")).replace(
        b"SUMMARY:Severance of Sam", b"CLASS:PRIVATE\r\nSUMMARY:Severance\r\n  of Sam\r\nLOCATION:Room 4\r\nBEGIN:VALARM\r\nDESCRIPTION:Severance\r\nEND:VALARM").replace(b"UID:Severance of Sam", b"UID:p1")
    [email] = drop(body, 0)
    [att] = store.get_email(email.id).attachments
    assert "Severance" not in att.extracted_text and "Room 4" not in att.extracted_text and "SUMMARY:Close call" in att.extracted_text
    assert email.subject == "Maya Chen", "a whole calendar is titled by its name"
    assert [name for name, *_ in listed(store, settings)] == ["Close call", "Private meeting"]
    invitation = body.replace(b"METHOD:PUBLISH", b"METHOD:REQUEST")
    assert cal.without_private(invitation) == invitation, "an invitation is mail: it stays as it was sent"


def test_a_meeting_outlook_wont_hand_over_stays_and_the_deleted_ones_still_go(on, settings):
    """One such meeting kept every meeting deleted in Outlook on the calendar for good."""
    board = meeting("Board", "09-25 14:00")
    outlook = Outlook(meeting("Close call", "09-24 14:00"), board, meeting("Old", "09-26 14:00"))
    outlook_sync.sync_calendar(on, outlook, now=NOW)
    outlook.meetings = [meeting("Close call", "09-24 14:00")]
    read = outlook.calendar

    def calendar(*args, **kwargs):
        found = read(*args, **kwargs)
        found.unreadable, found.unread = 1, [board["uid"]]
        return found

    outlook.calendar = calendar
    outlook_sync.sync_calendar(on, outlook, now=NOW + timedelta(minutes=61))
    assert [name for name, *_ in listed(on, settings)] == ["Close call", "Board"]
    assert not outlook_sync.calendar_read(on).whole, "what is said of a free day knows that one wasn't read"
    before = len(outlook.reads)
    outlook_sync.sync_calendar(on, outlook, now=NOW + timedelta(minutes=75), near=True)
    assert len(outlook.reads) == before + 1, "and the whole isn't read each time for it"
    assert [name for name, *_ in listed(on, settings)] == ["Close call", "Board"]


@pytest.mark.parametrize("stop", ["disconnect", "untick"])
def test_no_other_calendar_is_read_once_it_is_turned_off_half_way(on, stop):
    outlook_sync.set_shared_calendars(on, ["AP Team", "Payroll"])
    outlook = Outlook(**{"AP Team": [], "Payroll": []})
    read = outlook.calendar

    def calendar(start, end, mailbox=""):
        found = read(start, end, mailbox)
        if mailbox == "AP Team":
            outlook_sync.disconnect(on) if stop == "disconnect" else outlook_sync.set_shared_calendars(on, ["AP Team"])
        return found

    outlook.calendar = calendar
    outlook_sync.sync_calendar(on, outlook, now=NOW)
    assert [mailbox for mailbox, _days in outlook.reads] == ["", "AP Team"]


def test_a_calendar_file_ends_where_it_says(store, settings, drop):
    """Outlook gives the end of the last day as the midnight after it, in the time of the calendar: September 30 in New
    York ends at 4:00 on October 1, UTC. The meetings of October 1 are not in the file."""
    first = export(("Close call", "20260924T140000Z"), ("Late on the last day", "20261001T020000Z"), ("Payment run", "20261001T140000Z"))
    whole_day = b"BEGIN:VEVENT\r\nUID:%s\r\nSUMMARY:%s\r\nDTSTART;VALUE=DATE:%s\r\nEND:VEVENT\r\n"
    days = whole_day % (b"Last day", b"Last day", b"20260930") + whole_day % (b"Quarter begins", b"Quarter begins", b"20261001")
    drop(first.replace(b"END:VCALENDAR", days + b"END:VCALENDAR"), 0)
    assert len(listed(store, settings)) == 5
    later = export(("Close call", "20260924T140000Z"), clip=("20260922", "20261001"))
    drop(later.replace(b"T000000Z", b"T040000Z"), 10)
    assert sorted(name for name, *_ in listed(store, settings)) == ["Close call", "Payment run", "Quarter begins"]


@pytest.mark.parametrize("head, ends", [
    ([("END", "20261001", "040000")], ("2026-10-01T04:00:00", "2026-10-01")),  # New York
    ([("END", "20260930", "150000")], ("2026-09-30T15:00:00", "2026-10-01")),  # Tokyo
    ([("END", "20260930", "")], ("2026-10-01T00:00:00", "2026-10-01")),  # a day alone: it is in the file
    ([("END", "20261399", "")], None),
])
def test_the_end_of_a_calendar_file_in_each_time_zone(head, ends):
    from controller_inbox.store import _clip_days

    assert _clip_days(head).get("END") == ends


def test_two_single_dates_of_somebodys_weekly_meeting_are_both_kept(on, settings):
    """Invited to two of its dates alone, they have one id in Outlook, apart from the day in it."""
    before, after = "040000008200E00074C5B7101A82E008", "0000000010C2C0A5E05CD90100000000000000001000000048A5C1B2D3E4F5A6B7C8D9E0F1A2B3C4"
    dates = [meeting(f"{before}07EA091C{after}", "09-28 14:00", subject="Vendor review"), meeting(f"{before}07EA0A1C{after}", "10-28 14:00", subject="Vendor review")]
    outlook = Outlook(*dates)
    outlook_sync.sync_calendar(on, outlook, now=NOW)
    assert [day for _name, day, _ in listed(on, settings)] == ["2026-09-28", "2026-10-28"]
    outlook_sync.sync_calendar(on, outlook, now=NOW + timedelta(minutes=15), near=True)
    assert [day for _name, day, _ in listed(on, settings)] == ["2026-09-28", "2026-10-28"], "the coming days were read, which the second isn't in"
    dates[0] |= {"start": "2026-09-29T14:00:00+00:00", "end": "2026-09-29T15:00:00+00:00"}
    outlook.meetings = dates
    outlook_sync.sync_calendar(on, outlook, now=NOW + timedelta(minutes=30), near=True)
    assert [day for _name, day, _ in listed(on, settings)] == ["2026-09-29", "2026-10-28"], "one moved is at its new time only"


class Mailboxes(Outlook):
    """An Outlook with these other mailboxes open: {the name it shows: (its id, its meetings)}."""

    def __init__(self, open_now):
        super().__init__(**{name: meetings for name, (_id, meetings) in open_now.items()})
        self.open_now = open_now

    def folders(self):
        from controller_inbox.outlook_desktop import FolderInfo

        return [FolderInfo("Inbox", "S1", "own", 1, True)] + [FolderInfo(f"{name}/Inbox", one, f"in-{one}", 1, mailbox=name) for name, (one, _) in self.open_now.items()]

    def account(self):
        return "maya@taz.com"

    def read(self, store, minutes=0):
        outlook_sync.remember_folders(store, self)
        outlook_sync.sync_calendar(store, self, now=NOW + timedelta(minutes=minutes))


def test_a_yes_to_one_mailboxs_calendar_isnt_one_to_another_with_its_name(on, settings):
    """Outlook shows two mailboxes as "Chris Lee", told apart by a number here, which goes when one of them is removed."""
    ap, cfo = ("A", [meeting("Vendor call", "09-24 14:00")]), ("B", [meeting("Board meeting", "09-25 14:00")])
    both = Mailboxes({"Chris Lee": ap, "Chris Lee (2)": cfo})
    outlook_sync.remember_folders(on, both)
    outlook_sync.set_shared_calendars(on, ["Chris Lee"])
    both.read(on)
    assert [name for name, *_ in listed(on, settings)] == ["Vendor call"]
    left = Mailboxes({"Chris Lee": cfo})
    left.read(on, 120)
    assert ("Chris Lee", 90) not in left.reads and [name for name, _ in left.reads] == [""]
    assert "Board meeting" not in [name for name, *_ in listed(on, settings)]
    assert "isn't the one you ticked" in outlook_sync.shared_read(on)["Chris Lee"]["error"]
    swapped = Mailboxes({"Chris Lee": cfo, "Chris Lee (2)": ap})
    swapped.read(on, 240)
    assert [name for name, *_ in listed(on, settings)] == ["Vendor call"], "it is found by what it is, whatever it is called now"
    assert not outlook_sync.shared_read(on)["Chris Lee"]["error"]
    left.read(on, 360)
    outlook_sync.set_shared_calendars(on, [])
    outlook_sync.set_shared_calendars(on, ["Chris Lee"])  # unticked, and ticked again: a yes to the one that is there
    left.read(on, 480)
    assert [name for name, *_ in listed(on, settings)] == ["Board meeting"]


def test_a_calendar_picked_before_its_mailboxs_id_was_known_keeps_to_the_first_read(on, settings):
    outlook_sync.set_shared_calendars(on, ["Chris Lee"])
    Mailboxes({"Chris Lee": ("A", [meeting("Vendor call", "09-24 14:00")])}).read(on)
    assert [name for name, *_ in listed(on, settings)] == ["Vendor call"]
    Mailboxes({"Chris Lee": ("B", [meeting("Board meeting", "09-25 14:00")])}).read(on, 120)
    assert "Board meeting" not in [name for name, *_ in listed(on, settings)]


def test_a_calendar_an_earlier_version_read_is_read_whole_at_once(tmp_path):
    """It kept the titles of private meetings: those in the days read are private with the first sync after the update."""
    import sqlite3
    from contextlib import closing

    from controller_inbox.store import Store

    path = tmp_path / "old.db"
    old = Store(path)
    outlook_sync.connect(old, calendar=True, now=NOW)
    outlook_sync.sync_calendar(old, Outlook(meeting("Oncology appointment", "09-24 14:00")), now=NOW)
    assert not outlook_sync.calendar_due(old, NOW + timedelta(minutes=5))
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("ALTER TABLE meetings DROP COLUMN private")
    store = Store(path)
    assert outlook_sync.calendar_due(store, NOW + timedelta(minutes=5))
    outlook_sync.sync_calendar(store, Outlook(meeting("Oncology appointment", "09-24 14:00") | {"private": True, "subject": ""}), now=NOW + timedelta(minutes=5))
    assert not outlook_sync.calendar_due(store, NOW + timedelta(minutes=10))
    with closing(sqlite3.connect(path)) as conn:
        assert "Oncology" not in str(conn.execute("SELECT subject FROM meetings").fetchall())
