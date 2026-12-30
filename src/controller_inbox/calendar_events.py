"""Meetings: read from classic Outlook's calendar, and from the invitations that arrive by mail.

A meeting is kept as one row per occurrence (``Meeting``): a weekly meeting is a row for each week in the window,
told apart by its start, under the series' id (Outlook's GlobalAppointmentID, an invitation's UID). Times are kept
in UTC; an all-day meeting keeps its dates as dates, so a time zone set in CloseDesk never moves it a day.

Where meetings come from:

- ``outlook``: classic Outlook's calendar, read only (outlook_desktop.py and outlook_sync.py), when the user turned
  the calendar on in Settings → Sync inbox. Outlook expands repeating meetings itself.
- ``invite``: an invitation's .ics file on an email, or an Outlook meeting request (.msg) dropped in the drop
  folder or copied from Outlook. Repeating meetings are expanded over the window here (dateutil's rrule), with the
  occurrences that were moved or cancelled taken into account. A cancellation marks its meeting cancelled; a reply
  ("Accepted: ...") is no meeting, nor is a proposed new time (COUNTER) or the answer to one. An update to one
  occurrence of a repeating meeting (its RECURRENCE-ID) names the occurrence it replaces (``occurrence``), so it
  replaces that one alone (store._invite_winners). A file is read within limits (``MAX_ICS_BYTES``, ``MAX_EVENTS``,
  ``MAX_ROWS``, ``ICS_SECONDS``): anyone can email one, and one built to take hours must not hold the run.
- ``demo``: the sample mailbox's.

A meeting marked private or confidential (in Outlook, or by an invitation's CLASS) is its time and "Private meeting",
nothing else: its title, place and people aren't read from Outlook, nor kept from an invitation (the email itself stays
as it is). A calendar file someone saved (no METHOD, or PUBLISH) names the calendar it is of (``calendar``), so a later
one of the same calendar replaces it (``store._older_files``).

Nothing here writes to Outlook or to any calendar: meetings are only read and shown.
"""

from __future__ import annotations

import hashlib
import re
import threading
from time import monotonic
from dataclasses import asdict, dataclass, field
from functools import cache
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from controller_inbox.patterns import when_used

WINDOW_BACK = timedelta(days=90)
WINDOW_AHEAD = timedelta(days=180)
MAX_OCCURRENCES = 400  # of one repeating meeting in the window
MAX_ATTENDEES = 60  # listed per meeting
MAX_PERSON = 200  # characters of a name or an address
MAX_STEPS = 50_000  # occurrences of one rule looked at, from its first: a daily meeting from 1890 reaches today
MAX_ICS_BYTES = 1_000_000  # of an invitation read: Outlook's for a year of a busy meeting is a few hundred kilobytes
MAX_CALENDAR_BYTES = 5_000_000  # of a whole calendar, saved or exported: ten years of Google's is a few megabytes
MAX_EVENTS = 2000  # meetings (VEVENTs) read from one file: a year of filing deadlines, or of a busy calendar
MAX_LISTED = 40_000  # meetings a file may list for the ones near today to be picked from
MAX_ROWS = 2000  # occurrences built from one email's invitations (store.MAX_INVITE_ROWS keeps as many)
ICS_SECONDS = 3.0  # spent expanding one file's repeating meetings; those left are kept as their first occurrence
# Methods whose file holds no meeting of its own: an attendee's answer, a proposed new time and the organizer's
# answer to it, and a request to be sent the meeting again.
NOT_MEETINGS = frozenset({"REPLY", "COUNTER", "DECLINECOUNTER", "REFRESH"})
INVITING = frozenset({"REQUEST", "CANCEL", "ADD"})  # an invitation's; any other file is somebody's calendar
PRIVATE_CLASSES = frozenset({"PRIVATE", "CONFIDENTIAL"})
PRIVATE_MEETING = "Private meeting"  # what is said of one, with its time


@dataclass
class Meeting:
    uid: str  # the series' id: Outlook's GlobalAppointmentID or an invitation's UID
    start: str  # ISO: UTC "2026-10-05T14:00:00+00:00", or a date "2026-10-05" for all day
    end: str
    subject: str = ""
    all_day: bool = False
    location: str = ""
    organizer: str = ""
    attendees: list[str] = field(default_factory=list)
    cancelled: bool = False
    recurring: bool = False
    source: str = "invite"  # "outlook", "invite" or "demo"
    email_id: str = ""  # the email an invitation came on
    busy: str = ""  # "busy", "tentative", "free", "away" (Outlook's)
    sequence: int = 0  # an invitation's SEQUENCE: a later update has a higher one
    # An update to one occurrence of a repeating meeting: the start it replaces, written as ``start`` is (a date
    # "2026-10-19" from an Outlook .msg, which says only the day). "" for a series and a meeting that doesn't repeat.
    occurrence: str = ""
    private: bool = False  # only its time is kept and shown
    # Whose calendar it is on when it isn't the user's own: a mailbox shared with them ("AP Team"), or the name a
    # calendar file gives itself.
    calendar: str = ""

    @property
    def id(self) -> str:
        """One occurrence: the series and its start (a weekly meeting's weeks share the series' uid). An invitation's
        rows are its email's own, so another email naming the same uid can't overwrite them."""
        own = f"|{self.email_id}" if self.source == "invite" else f"|{self.calendar}" if self.calendar else ""
        return "mtg-" + hashlib.sha256(f"{self.source}|{self.uid}|{self.start}{own}".encode()).hexdigest()[:20]

    def to_row(self) -> dict:
        return {"id": self.id, **asdict(self)}


# --- iCalendar (.ics) ------------------------------------------------------------------------------------------------


def from_ics(
    data: bytes | str, *, email_id: str = "", now: datetime | None = None, limit: int = MAX_ROWS, deadline: float | None = None
) -> list[Meeting]:
    """The meetings in an iCalendar file, each occurrence in the window around ``now`` once, ``limit`` at most. A
    METHOD:REPLY (an attendee's answer), COUNTER (a proposed new time), DECLINECOUNTER or REFRESH holds none;
    METHOD:CANCEL or STATUS:CANCELLED marks the meetings cancelled. Repeating meetings are expanded until
    ``deadline`` (``time.monotonic()``; ``ICS_SECONDS`` from now when not given), those left after it as their first
    occurrence."""
    if isinstance(data, (bytes, bytearray)):
        text = bytes(data[:_most_read(data)]).decode("utf-8", "replace")
    else:
        text = data[:_most_read(data)]
    lines = _unfolded(text)
    method = next((value.upper() for name, _params, value in lines if name == "METHOD"), "")
    if method in NOT_MEETINGS or limit <= 0:
        return []
    zones = _vtimezones(lines, text)
    now = now or datetime.now(timezone.utc)
    events = _near(_blocks(lines, "VEVENT", limit=MAX_LISTED), now)
    for event in events:
        _as_all_day(event, zones)
    named = "" if method in INVITING else next((_text(value)[:MAX_PERSON] for name, _params, value in lines if name == "X-WR-CALNAME"), "")
    deadline = monotonic() + ICS_SECONDS if deadline is None else deadline
    overrides: dict[tuple[str, str], tuple[dict, str]] = {}
    series: list[dict] = []
    for event in events:
        if "RECURRENCE-ID" in event:
            when = _when(event["RECURRENCE-ID"], zones)
            if when is not None:
                overrides[(event.get("UID", ("", {}, ""))[2], _key(when[0]))] = (event, _iso(*when))
        else:
            series.append(event)
    out: list[Meeting] = []
    for event in series:
        if len(out) >= limit:
            break
        try:
            out += _occurrences(event, zones, overrides, method, email_id, now, rows=limit - len(out), deadline=deadline)
        except Exception:  # one meeting written wrong loses only itself, not the others in the file
            continue
    # A moved occurrence whose series isn't in this file (an update to one week only) is a meeting of its own.
    seen = {(m.uid, m.start) for m in out}
    for (uid, _start), (event, replaces) in overrides.items():
        try:
            meeting = _meeting(event, zones, method, email_id)
        except Exception:
            continue
        if meeting is not None and (meeting.uid, meeting.start) not in seen:
            meeting.occurrence = replaces
            meeting.recurring = True  # one occurrence of a repeating meeting
            out.append(meeting)
    for meeting in out:
        meeting.calendar = named
        if meeting.private and method not in INVITING:  # somebody's calendar: not even for the file's own preview
            meeting.subject, meeting.location, meeting.organizer, meeting.attendees = PRIVATE_MEETING, "", "", []
    return out[:limit]


_KEPT_OF_PRIVATE = ("DTSTART", "DTEND", "DURATION", "RRULE", "RDATE", "EXDATE", "RECURRENCE-ID", "UID", "CLASS", "STATUS", "SEQUENCE",
                    "X-MICROSOFT-CDO-ALLDAYEVENT")


def without_private(data: bytes) -> bytes:
    """A calendar file with only the times of its private meetings; an invitation as it is (it is mail sent to the user)."""
    if not re.search(rb"(?im)^CLASS:\s*(?:PRIVATE|CONFIDENTIAL)\s*$", data):
        return data
    method = re.search(rb"(?im)^METHOD:\s*([A-Z]+)", data)
    if method and method.group(1).upper().decode() in INVITING | NOT_MEETINGS:
        return data

    out: list[bytes] = []
    event: list[bytes] | None = None  # the lines of the meeting being read
    for line in data.splitlines(keepends=True):
        said = line.strip().upper()
        if said == b"BEGIN:VEVENT":
            out += _only_its_time(event) if event else []
            event = [line]
        elif event is None:
            out.append(line)
        else:
            event.append(line)
            if said == b"END:VEVENT":
                out += _only_its_time(event)
                event = None
    return b"".join(out + (_only_its_time(event) if event else []))


def _only_its_time(event: list[bytes]) -> list[bytes]:
    """The lines of one meeting; of a private one, those saying when it is."""
    if not any(re.match(rb"(?i)CLASS:\s*(?:PRIVATE|CONFIDENTIAL)\s*$", line) for line in event):
        return event
    kept, deeper, keeping = [event[0]], 0, False
    for line in event[1:]:
        if line[:1] in b" \t":  # the line before goes on
            kept += [line] if keeping else []
            continue
        name = re.split(rb"[:;]", line.strip(), maxsplit=1)[0].decode("ascii", "replace").upper()
        ends = line.strip().upper() == b"END:VEVENT"
        deeper += (name == "BEGIN") - (name == "END" and not ends)  # a reminder inside it
        keeping = ends or (deeper <= 0 and name in _KEPT_OF_PRIVATE)
        kept += [line] if keeping else []
    return kept


def _most_read(data: bytes | str) -> int:
    """How much of a calendar file is read: more of a whole calendar's (named in its first lines) than of an invitation."""
    head = bytes(data[:4000]).decode("utf-8", "replace") if isinstance(data, (bytes, bytearray)) else data[:4000]
    method = re.search(r"(?im)^METHOD:\s*([A-Z]+)", head)
    whole = re.search(r"(?im)^X-WR-CALNAME[:;]", head) and (method is None or method.group(1).upper() not in INVITING | NOT_MEETINGS)
    return MAX_CALENDAR_BYTES if whole else MAX_ICS_BYTES


def _near(events: list[dict], now: datetime) -> list[dict]:
    """The ``MAX_EVENTS`` of a file's meetings to read: all of them, or, of a long calendar's (years of it, oldest
    first), the repeating ones and those in the window around ``now`` before the others, latest first."""
    if len(events) <= MAX_EVENTS:
        return events
    low, high = f"{now - WINDOW_BACK:%Y%m%d}", f"{now + WINDOW_AHEAD:%Y%m%d}"

    def day(event: dict) -> str:
        return event.get("DTSTART", ("", {}, ""))[2].strip()[:8]

    def later(event: dict) -> tuple[bool, str]:
        return low <= day(event) <= high or bool({"RRULE", "RDATE", "RECURRENCE-ID"} & set(event)), day(event)

    return sorted(events, key=later, reverse=True)[:MAX_EVENTS]


def title_of(data: bytes) -> str:
    """The first title a calendar file gives a meeting, for a file that puts nothing on the calendar: a repeating
    meeting with no date in the days it keeps, or a meeting with no start that can be read. "" for a file that holds
    no meeting of its own (a reply, a proposed time)."""
    lines = _unfolded(bytes(data[:MAX_ICS_BYTES]).decode("utf-8", "replace"))
    if any(name == "METHOD" and value.upper() in NOT_MEETINGS for name, _params, value in lines):
        return ""
    events = _blocks(lines, "VEVENT", limit=MAX_EVENTS)
    return next((title for event in events if not _is_private(event) and (title := _text(event.get("SUMMARY", ("", {}, ""))[2]))), "")


def _is_private(event: dict) -> bool:
    return event.get("CLASS", ("", {}, ""))[2].strip().upper() in PRIVATE_CLASSES


_MIDNIGHT = when_used(r"(\d{8})T0000(?:00)?Z?")


def _as_all_day(event: dict, zones: dict) -> None:
    """An all-day event as Outlook and Exchange write it: midnight to midnight in the organizer's time zone, with
    X-MICROSOFT-CDO-ALLDAYEVENT saying what it is. Its dates are written as such (as other calendars do), so it is that
    day for someone in another time zone too. One marked so that has hours keeps them."""
    if event.get("X-MICROSOFT-CDO-ALLDAYEVENT", ("", {}, ""))[2].strip().upper() != "TRUE":
        return
    ends = [event[name][2].strip() for name in ("DTSTART", "DTEND") if name in event]
    if "DTSTART" not in event or not all(_MIDNIGHT.fullmatch(value) for value in ends):
        return
    start = _when(event["DTSTART"], zones)
    dates = {}
    for name in ("DTSTART", "DTEND", "RECURRENCE-ID", "EXDATE", "RDATE"):
        dates[name] = [
            (name, {"VALUE": "DATE"}, ",".join(day.group(1) if (day := _MIDNIGHT.fullmatch(piece.strip())) else piece.strip() for piece in value.split(",")))
            for _name, _params, value in event["_all"].get(name, [])
        ]
    for name, written in dates.items():
        if written:
            event[name], event["_all"][name] = written[0], written
    # The last day a repeating one is on is written in UTC: in the organizer's time zone it is the day meant.
    if "RRULE" in event and start is not None and (until := re.search(r"UNTIL=(\d{8}T\d{6})Z", event["RRULE"][2], re.I)):
        try:
            last = datetime.strptime(until.group(1), "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc).astimezone(start[0].tzinfo)
        except (ValueError, OverflowError):
            return
        event["RRULE"] = (*event["RRULE"][:2], event["RRULE"][2].replace(until.group(0), f"UNTIL={last:%Y%m%d}"))


def _occurrences(
    event: dict, zones: dict, overrides: dict, method: str, email_id: str, now: datetime, *, rows: int = MAX_ROWS,
    deadline: float | None = None,
) -> list[Meeting]:
    """One meeting's occurrences in the window, ``rows`` at most: its rule's (RRULE), and the dates it adds to them
    (RDATE), less those it skips (EXDATE). Once ``deadline`` has passed (the file's time is up), a repeating meeting
    is its first occurrence, marked as repeating; one being walked then keeps what was found."""
    first = _meeting(event, zones, method, email_id)
    if first is None:
        return []
    rule = event.get("RRULE")
    extra = event.get("_all", {}).get("RDATE", [])
    if rule is None and not extra:
        return [first]
    first.recurring = True
    if deadline is not None and monotonic() >= deadline:
        return [first]
    start = _when(event["DTSTART"], zones)
    if start is None:
        return [first]
    begin, all_day = start
    length = _parse(first.end, first.all_day) - _parse(first.start, first.all_day)
    low = now - WINDOW_BACK
    high = now + WINDOW_AHEAD
    if all_day:
        low, high = low.replace(tzinfo=None), high.replace(tzinfo=None)
    # An all-day series' skipped day written as a time ("EXDATE:20261015T000000Z") is that day.
    excluded = {_key(_on_day(when, all_day)) for raw in event.get("_all", {}).get("EXDATE", []) for when, _date in _whens(raw, zones)}
    starts = [begin] if rule is None else _walked(rule[2], begin, all_day, low, high, deadline)
    if starts is None:
        return [first]
    for raw in extra[:MAX_OCCURRENCES]:
        for when, is_date in _whens(raw, zones)[:MAX_OCCURRENCES]:
            if is_date and not all_day:
                continue
            stamp = _on_day(when, all_day)
            if low <= (datetime.combine(stamp, time()) if all_day else stamp) <= high:
                starts.append(stamp)
    out = []
    try:
        for stamp in sorted({_key(stamp): stamp for stamp in starts}.values(), key=_key):
            key = _key(stamp)
            if key in excluded:
                continue
            moved = overrides.get((first.uid, key))
            if moved is not None:
                meeting = _meeting(moved[0], zones, method, email_id)
                if meeting is not None:
                    meeting.recurring = True
                    meeting.occurrence = _iso(stamp, all_day)
                    out.append(meeting)
                continue
            out.append(Meeting(**{**asdict(first), "start": _iso(stamp, all_day), "end": _iso(stamp + length, all_day), "recurring": True}))
    except (OverflowError, ValueError):  # a date past what a calendar holds: what was found is kept
        pass
    cap = min(MAX_OCCURRENCES, rows)
    if len(out) > cap:
        # More than a calendar shows: those from today on are kept first.
        upcoming = [m for m in out if m.start >= _iso(now.date() if all_day else now, all_day)]
        out = (upcoming[:cap] or out[-cap:])
    return out


def _on_day(when, all_day: bool):
    """A date-time as an all-day series' day; anything else as it is."""
    return when.date() if all_day and isinstance(when, datetime) else when


def _walked(rule_line: str, begin, all_day: bool, low, high, deadline: float | None) -> list | None:
    """A rule's occurrences from ``low`` to ``high`` (dates for an all-day series); None for a rule that can't be
    walked (it repeats too often, or every no weeks, or dateutil can't read it): the meeting is then its first
    occurrence."""
    from dateutil.rrule import rrulestr

    # The rule alone: dateutil reads what follows a space on the line as more rules and dates ("... RDATE:..."), as a
    # set of rules none of the limits below would reach.
    rule_text = (rule_line.split() or [""])[0]
    if _too_often(rule_text) or _no_interval(rule_text):
        # No meeting repeats more often than a few times a day: such a rule (which anyone can email, from years back)
        # would take minutes to walk.
        return None
    try:
        anchor = begin if not all_day else datetime.combine(begin, time())
        rrule = rrulestr(_until_in_utc(rule_text, begin, all_day), dtstart=anchor.replace(tzinfo=None) if all_day else anchor, ignoretz=all_day)
    except (ValueError, TypeError, OverflowError):
        return None
    # Walked a step at a time from its first occurrence, up to the window's end, and at most ``MAX_STEPS`` steps
    # however far back it starts: a rule from years back that repeats often, which anyone can email, mustn't hold the
    # run or fill the memory. (dateutil's own "after" walks from the start too, with no limit.)
    from itertools import islice

    found = []
    try:
        for when in islice(_walk(rrule, high, deadline), MAX_STEPS):
            if when >= low:
                found.append(when.date() if all_day else when)
    except (ValueError, TypeError, OverflowError):  # dateutil gave up partway: what it found is kept
        pass
    return found


def _no_interval(rule: str) -> bool:
    """A rule repeating every 0 (or -1) weeks: dateutil reads it, then fails or repeats the first day forever."""
    match = re.search(r"INTERVAL=(-?\d+)", rule, re.I)
    return bool(match) and int(match.group(1)) < 1


class _PastTheWindow(Exception):
    """dateutil started on a year past the window's: what it finds from there is no occurrence to keep."""


def _walk(rule, high, deadline: float | None = None):
    """The rule's occurrences from its first up to ``high``, until ``deadline`` (``time.monotonic()``). dateutil looks
    for a rule's next occurrence day by day, with no end, until year 9999: a rule no day meets ("every day in February
    that is the 31st"), which anyone can email, would take seconds each. So the rule is stopped once dateutil reaches
    a year past ``high``'s, or the deadline has passed: it reads which weeks of the year a rule names (``_byweekno``)
    as it starts each year, and that read ends the walk. The rules of a set (``rruleset``) are stopped alike."""
    from dateutil.rrule import rrule as dateutil_rule
    from dateutil.rrule import rruleset

    def stopping(one):
        if type(one) is not dateutil_rule:
            return one
        kind = _stops_after_year()
        bounded = kind.__new__(kind)
        bounded.__dict__.update(one.__dict__)
        bounded._years_left = high.year - one._dtstart.year + 3  # the start's year, the window's, and dateutil's first look
        bounded._deadline = deadline
        return bounded

    if isinstance(rule, rruleset):
        rule._rrule = [stopping(one) for one in rule._rrule]
        rule._exrule = [stopping(one) for one in rule._exrule]
    else:
        rule = stopping(rule)
    try:
        for count, when in enumerate(rule):
            if when > high or (deadline is not None and count % 64 == 63 and monotonic() >= deadline):
                return
            yield when
    except _PastTheWindow:
        return


@cache
def _stops_after_year():
    from dateutil.rrule import rrule as dateutil_rule

    class StopsAfterYear(dateutil_rule):
        """dateutil's rule, ending its walk after a number of years (``_walk``)."""

        @property
        def _byweekno(self):
            self._years_left -= 1
            if self._years_left < 0 or (self._deadline is not None and monotonic() >= self._deadline):
                raise _PastTheWindow
            return self.__dict__["_byweekno"]

        @_byweekno.setter
        def _byweekno(self, value):
            self.__dict__["_byweekno"] = value

    return StopsAfterYear


def _too_often(rule: str) -> bool:
    """A rule repeating more often than a few times a day: every hour, minute or second, or a daily rule listing
    seconds, several minutes or many hours of each day."""
    if re.search(r"FREQ=(SECONDLY|MINUTELY|HOURLY)", rule, re.I) or re.search(r"BYSECOND=", rule, re.I):
        return True
    minutes = re.search(r"BYMINUTE=([^;]*)", rule, re.I)
    hours = re.search(r"BYHOUR=([^;]*)", rule, re.I)
    return bool((minutes and "," in minutes.group(1)) or (hours and hours.group(1).count(",") >= 4))


def _until_in_utc(rule: str, begin, all_day: bool) -> str:
    """A rule's UNTIL as dateutil needs it beside a start with a zone: in UTC ("...Z"). Invitations also write it as
    a date, or a time with no zone (the start's), which dateutil refuses; an all-day series' UNTIL is a date."""
    match = re.search(r"UNTIL=(\d{8})(T(\d{6}))?(Z?)", rule, re.I)
    if not match or match.group(4) or all_day:
        if match and all_day:
            return rule.replace(match.group(0), f"UNTIL={match.group(1)}")
        return rule
    day = datetime.strptime(match.group(1), "%Y%m%d")
    until = datetime.strptime(match.group(1) + match.group(3), "%Y%m%d%H%M%S") if match.group(3) else day.replace(hour=23, minute=59, second=59)
    until = until.replace(tzinfo=begin.tzinfo).astimezone(timezone.utc)
    return rule.replace(match.group(0), f"UNTIL={until:%Y%m%dT%H%M%SZ}")


def _meeting(event: dict, zones: dict, method: str, email_id: str) -> Meeting | None:
    start = _when(event.get("DTSTART"), zones) if event.get("DTSTART") else None
    if start is None:
        return None
    begin, all_day = start
    end_raw = _when(event.get("DTEND"), zones) if event.get("DTEND") else None
    if end_raw is not None and end_raw[1] == all_day:  # an end of the other kind (a date for a timed start) is none
        end = end_raw[0]
    elif event.get("DURATION"):
        try:
            end = begin + _duration(event["DURATION"][2])
        except OverflowError:  # a length past what a calendar holds
            end = begin
    else:
        end = begin + (timedelta(days=1) if all_day else timedelta(0))
    if all_day and end <= begin:  # ending on its own day ("DTEND;VALUE=DATE" the same as its start): that day
        end = begin + timedelta(days=1)
    uid = event.get("UID", ("", {}, ""))[2] or hashlib.sha256(f"{event.get('SUMMARY', ('', {}, ''))[2]}{_iso(begin, all_day)}".encode()).hexdigest()[:24]
    organizer = event.get("ORGANIZER")
    attendees = [_person(raw) for raw in event.get("_all", {}).get("ATTENDEE", [])[:MAX_ATTENDEES * 2]]
    status = event.get("STATUS", ("", {}, ""))[2].upper()
    return Meeting(
        uid=uid,
        start=_iso(begin, all_day),
        end=_iso(end, all_day),
        subject=_text(event.get("SUMMARY", ("", {}, ""))[2]),
        all_day=all_day,
        location=_text(event.get("LOCATION", ("", {}, ""))[2]),
        organizer=_person(organizer) if organizer else "",
        attendees=[person for person in attendees if person][:MAX_ATTENDEES],
        cancelled=method == "CANCEL" or status == "CANCELLED",
        recurring="RRULE" in event,
        source="invite",
        email_id=email_id,
        sequence=_int(event.get("SEQUENCE", ("", {}, "0"))[2]),
        private=_is_private(event),
    )


def _int(value: str) -> int:
    try:
        return int(str(value).strip() or 0)
    except ValueError:
        return 0


def _unfolded(text: str) -> list[tuple[str, dict, str]]:
    """The file's content lines, folded lines joined, each as (NAME, params, value)."""
    raw = re.sub(r"\r?\n[ \t]", "", text.replace("\r\n", "\n"))
    out = []
    for line in raw.split("\n"):
        if ":" not in line:
            continue
        if line.upper().startswith(("DTSTART", "DTEND", "RECURRENCE-ID", "EXDATE", "RDATE")):
            # A date never holds a colon, but an unquoted zone name may ("TZID=(UTC+01:00) Berlin:2026...").
            head, _sep, value = line.rpartition(":")
        else:
            head, value = _split_value(line)
        name, *params = head.split(";")
        parsed = {}
        for param in params:
            key, _eq, val = param.partition("=")
            parsed[key.upper()] = val.strip('"')
        out.append((name.upper(), parsed, value))
    return out


def _split_value(line: str) -> tuple[str, str]:
    """A content line at its first colon outside quotes ("ATTENDEE;CN=\"Chen: AP\":mailto:...")."""
    quoted = False
    for index, char in enumerate(line):
        if char == '"':
            quoted = not quoted
        elif char == ":" and not quoted:
            return line[:index], line[index + 1 :]
    return line, ""


def left_out(att, saved: int) -> str:
    """What a calendar file's card says when one of the limits here kept some of its dates off the calendar; "" for one
    whose dates are all on it. ``saved``: how many dates the email put there."""
    listed = len(re.findall(r"(?im)^BEGIN:VEVENT\s*$", att.extracted_text or ""))
    if listed > MAX_EVENTS or (listed and att.size_bytes > _most_read(att.extracted_text or "")) or (listed and saved >= MAX_ROWS and saved != listed):
        return "This calendar file is very long: not all of its dates are on the calendar. Open the file to see them all."
    return ""


def _blocks(lines: list[tuple[str, dict, str]], kind: str, *, limit: int | None = None) -> list[dict]:
    """Each BEGIN:kind ... END:kind, its properties by name (the first of each; every one under "_all"), the first
    ``limit`` of them."""
    blocks: list[dict] = []
    depth = 0
    current: dict | None = None
    for name, params, value in lines:
        if name == "BEGIN" and value.upper() == kind:
            current, depth = {"_all": {}}, 0
            continue
        if current is None:
            continue
        if name == "BEGIN":
            depth += 1  # a VALARM inside the event: its lines aren't the event's
            continue
        if name == "END":
            if value.upper() == kind and depth == 0:
                blocks.append(current)
                current = None
                if limit is not None and len(blocks) >= limit:
                    break
            else:
                depth -= 1
            continue
        if depth == 0:
            current.setdefault(name, (name, params, value))
            current["_all"].setdefault(name, []).append((name, params, value))
    return blocks


def _vtimezones(lines, text: str = ""):
    """The zones an invitation names, by its TZID: an IANA name, a Windows name ("Eastern Standard Time"), else the
    zone the invitation itself defines (its VTIMEZONE block: Outlook's "(UTC-05:00) Eastern Time (US & Canada)" or
    "Customized Time Zone", with its own daylight saving rules), else the "(UTC-05:00)" offset in its name. A name
    that is none of these is kept as None, so it isn't looked up again; past ``MAX_ZONES`` names, the others are
    None too (a real invitation names one or two, and anyone can email a file naming thousands)."""
    zones: dict = {}
    defined = _defined_zones(lines) if "BEGIN:VTIMEZONE" in text.upper() else {}
    for name, params, value in lines:
        tzid = params.get("TZID") or (value if name == "TZID" else "")
        if not tzid or tzid in zones:
            continue
        zones[tzid] = (zone_named(tzid) or defined.get(tzid) or _offset_zone(tzid)) if len(zones) < MAX_ZONES else None
    return zones


MAX_ZONES = 20  # zones looked up for one file
# What a zone's STANDARD or DAYLIGHT part may say: dateutil refuses any other property (Thunderbird's
# X-LIC-LOCATION, a TZNAME with a language), and loses every zone of the file with it.
_ZONE_PROPERTIES = ("DTSTART", "TZOFFSETFROM", "TZOFFSETTO", "RRULE")


def _defined_zones(lines) -> dict:
    """The zones the file's VTIMEZONE blocks define, by TZID, each read on its own (a block dateutil can't read loses
    only itself), ``MAX_ZONES`` at most. A zone changes its clocks once or twice a year: a part whose rule is not a
    plain yearly one ("the second Sunday of March") is no real zone's, and dateutil would walk such a rule from 1601
    for every time asked of it (every second, or day by day to year 9999 for a day that never comes), so that zone
    is its standard offset all year."""
    import io

    from dateutil.tz import tzical

    defined: dict = {}
    block: list | None = None
    for name, params, value in lines:
        if name == "BEGIN" and value.upper() == "VTIMEZONE":
            block = []
        elif block is not None and name == "END" and value.upper() == "VTIMEZONE":
            tzid, zone = _zone_of(block, io, tzical)
            if tzid and zone is not None:
                defined.setdefault(tzid, zone)
            block = None
            if len(defined) >= MAX_ZONES:
                break
        elif block is not None and len(block) < 200:
            block.append((name, params, value))
    return defined


def _zone_of(block, io, tzical):
    """One VTIMEZONE block's (TZID, zone); the zone is None when it can't be read."""
    tzid = next((value for name, _params, value in block if name == "TZID"), "")
    out, offsets, plain = [], [], True
    part = ""
    for name, _params, value in block:
        if name == "BEGIN" and value.upper() in ("STANDARD", "DAYLIGHT"):
            part = value.upper()
            out.append(f"BEGIN:{part}")
        elif name == "END" and part and value.upper() == part:
            out.append(f"END:{part}")
            part = ""
        elif part and name in _ZONE_PROPERTIES:
            if name == "TZOFFSETTO":
                offsets.append((part, value.strip()))
            if name == "RRULE" and not _yearly_change(value):
                plain = False
            out.append(f"{name}:{value.strip()}")
    if not tzid:
        return "", None
    if not plain:
        standard = next((value for part, value in offsets if part == "STANDARD"), offsets[0][1] if offsets else "")
        return tzid, _fixed_offset(standard)
    try:
        text = "\r\n".join(["BEGIN:VTIMEZONE", "TZID:" + re.sub(r"[\r\n]", "", tzid), *out, "END:VTIMEZONE"])
        return tzid, tzical(io.StringIO(text)).get(tzid)
    except Exception:  # a block dateutil can't read: the names and offsets still apply
        return tzid, None


def _yearly_change(rule: str) -> bool:
    """A zone's rule for when its clocks change, as real zones write it: yearly, in one month, on one day of it
    ("BYDAY=2SU", "BYDAY=-1SU"; or a week of days, "BYMONTHDAY=8,9,10,11,12,13,14;BYDAY=SU"), with an UNTIL or COUNT
    at most. Such a rule comes true every year or every few, so dateutil finds its dates in a moment."""
    parts = dict(part.partition("=")[::2] for part in rule.upper().strip().split(";") if part)
    if parts.get("FREQ") != "YEARLY" or parts.get("INTERVAL", "1") != "1":
        return False
    if set(parts) - {"FREQ", "INTERVAL", "BYMONTH", "BYDAY", "BYMONTHDAY", "UNTIL", "COUNT", "WKST"}:
        return False
    if not re.fullmatch(r"(1[0-2]|[1-9])", parts.get("BYMONTH", "")):
        return False
    days = parts.get("BYMONTHDAY")
    weekday = parts.get("BYDAY")
    if days is not None:
        try:
            numbers = sorted(int(day) for day in days.split(","))
        except ValueError:
            return False
        if not all(1 <= day <= 28 for day in numbers):
            return False
        if weekday is None:
            return len(numbers) == 1
        return re.fullmatch(r"(SU|MO|TU|WE|TH|FR|SA)", weekday) is not None and numbers == list(range(numbers[0], numbers[0] + 7))
    return weekday is None or re.fullmatch(r"(-?[1-5])?(SU|MO|TU|WE|TH|FR|SA)", weekday) is not None


def _fixed_offset(value: str):
    """A zone's offset as written ("-0500", "+0530", "+053000"); None when it isn't one."""
    match = re.fullmatch(r"([+-])(\d{2})(\d{2})(\d{2})?", value.strip())
    if not match or int(match.group(2)) > 23 or int(match.group(3)) > 59:
        return None
    span = timedelta(hours=int(match.group(2)), minutes=int(match.group(3)), seconds=int(match.group(4) or 0))
    return timezone(-span if match.group(1) == "-" else span)


def zone_named(name: str) -> ZoneInfo | None:
    """The IANA zone a TZID names: itself, a Windows name, or the zone a path-like name ends in (SOGo's
    "/inverse.ca/20091015_1/America/New_York", Thunderbird's "/mozilla.org/20050126_1/America/New_York")."""
    from tzlocal import windows_tz

    candidates = [name, windows_tz.win_tz.get(name, "")]
    if name.startswith("/"):
        pieces = [piece for piece in name.split("/") if piece]
        candidates += ["/".join(pieces[-3:]), "/".join(pieces[-2:])]
    for candidate in candidates:
        if not candidate or candidate.startswith("/"):
            continue
        try:
            return ZoneInfo(candidate)
        except (ZoneInfoNotFoundError, ValueError):
            continue
    return None


def _offset_zone(name: str):
    """The fixed offset a zone's name gives ("(UTC+01:00) Amsterdam, Berlin"), when nothing better is known."""
    match = re.search(r"\(UTC([+-])(\d{1,2}):(\d{2})\)", name)
    if not match:
        return timezone.utc if re.match(r"\(UTC\)", name) else None
    span = timedelta(hours=int(match.group(2)), minutes=int(match.group(3)))
    return timezone(span if match.group(1) == "+" else -span)


def _when(prop, zones) -> tuple[datetime | date, bool] | None:
    found = _whens(prop, zones)
    return found[0] if found else None


def _whens(prop, zones) -> list[tuple[datetime | date, bool]]:
    if not prop:
        return []
    _name, params, value = prop
    out = []
    for piece in value.split(","):
        piece = piece.strip()
        if params.get("VALUE", "").upper() == "DATE" or re.fullmatch(r"\d{8}", piece):
            try:
                out.append((datetime.strptime(piece[:8], "%Y%m%d").date(), True))
            except ValueError:
                continue
            continue
        match = re.fullmatch(r"(\d{8})T(\d{4,6})(Z?)", piece)
        if not match:
            continue
        try:
            stamp = datetime.strptime(match.group(1) + match.group(2).ljust(6, "0"), "%Y%m%d%H%M%S")
        except ValueError:  # no such hour or day ("T250000")
            continue
        if match.group(3):
            out.append((stamp.replace(tzinfo=timezone.utc), False))
            continue
        tzid = params.get("TZID", "")
        zone = zones[tzid] if tzid in zones else (zone_named(tzid) or _offset_zone(tzid) if tzid else None)
        # Kept in its own zone, so a repeating meeting stays at its local time across daylight saving changes. With
        # none (a "floating" time), this computer's, with its daylight saving rules too.
        zone = zone or _local_zone()
        out.append((stamp.replace(tzinfo=zone) if zone else stamp.astimezone(), False))
    return out


def _local_zone():
    """This computer's time zone, with its rules (a fixed offset would move a weekly meeting an hour at the clock
    change); None when it can't be told."""
    try:
        from tzlocal import get_localzone

        return get_localzone()
    except Exception:
        return None


def _duration(value: str) -> timedelta:
    match = re.fullmatch(r"([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", value.strip())
    if not match:
        return timedelta(0)
    weeks, days, hours, minutes, seconds = (int(part or 0) for part in match.groups()[1:])
    span = timedelta(weeks=weeks, days=days, hours=hours, minutes=minutes, seconds=seconds)
    return -span if match.group(1) == "-" else span


def _person(prop) -> str:
    """"Maya Chen <maya@taz.com>" from an ORGANIZER or ATTENDEE line, each part kept to a sensible length."""
    _name, params, value = prop
    address = re.sub(r"(?i)^mailto:", "", value).strip()[:MAX_PERSON]
    shown = " ".join(params.get("CN", "").split())[:MAX_PERSON]
    if shown and "@" in address:
        return f"{shown} <{address}>"
    return shown or address


def _text(value: str) -> str:
    return re.sub(r"\\([,;\\])", r"\1", value.replace("\\n", " ").replace("\\N", " ")).strip()[:300]


def _iso(value: datetime | date, all_day: bool) -> str:
    if all_day:
        return (value.date() if isinstance(value, datetime) else value).isoformat()
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _parse(value: str, all_day: bool) -> datetime:
    if all_day:
        return datetime.combine(date.fromisoformat(value[:10]), time())
    return datetime.fromisoformat(value)


def _key(value: datetime | date) -> str:
    """One occurrence's start, written alike however it was given (an override's RECURRENCE-ID, the rule's dates)."""
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S")
    return value.strftime("%Y%m%d")


def invitation_method(attachments, meetings=()) -> str:
    """What an email's invitation is (its METHOD: "REQUEST", "CANCEL", "REPLY", "COUNTER", ...), from its first
    .ics file (``attachments``: as read, or as stored), else from the meeting of an Outlook meeting request
    (``meetings``): "CANCEL" for a cancellation, "REQUEST" for a request. "" when it has no invitation."""
    for att in attachments:
        name = (getattr(att, "filename", "") or "").lower()
        if not (name.endswith((".ics", ".vcs")) or "calendar" in (getattr(att, "content_type", "") or "").lower()):
            continue
        content = getattr(att, "content", None) or getattr(att, "extracted_text", "") or ""
        head = bytes(content[:65_536]).decode("utf-8", "replace") if isinstance(content, (bytes, bytearray)) else str(content)[:65_536]
        found = re.search(r"(?im)^METHOD:\s*([A-Z-]+)", head)
        if found:
            return found.group(1).upper()
        if "BEGIN:VEVENT" in head.upper():
            return "PUBLISH"  # a calendar file with no METHOD: a meeting, sent for the calendar
    if meetings:
        return "CANCEL" if any(meeting.cancelled for meeting in meetings) else "REQUEST"
    return ""


def all_over(meetings, now: datetime) -> bool:
    """Whether every meeting an invitation names (``meetings``: as read, or ``store.email_meetings``) ended before
    ``now``: an invitation to a meeting long past asks for no answer. A repeating meeting may go on past the
    occurrences read, so it is never over here; nor is an invitation that names none."""
    if not meetings:
        return False
    for meeting in meetings:
        if meeting.recurring:
            return False
        try:
            if meeting.all_day:
                if date.fromisoformat((meeting.end or meeting.start)[:10]) > now.date():
                    return False
            elif datetime.fromisoformat(meeting.end or meeting.start) > now:
                return False
        except (TypeError, ValueError):
            return False
    return True


# --- Outlook meeting requests (.msg) ---------------------------------------------------------------------------------


def from_msg(path, *, email_id: str = "", zone=None) -> list[Meeting]:
    """The meeting an Outlook meeting request, update or cancellation (.msg) is about; [] for anything else, a
    reply to one included. A repeating meeting's request gives its first occurrence, marked as repeating."""
    import extract_msg
    from extract_msg.msg_classes import MeetingCancellation, MeetingRequest, MeetingResponse

    try:
        message = extract_msg.openMsg(str(path), delayAttachments=True)
    except Exception:
        return []
    try:
        if isinstance(message, MeetingResponse) or not isinstance(message, (MeetingRequest, MeetingCancellation)):
            return []
        start, end = getattr(message, "appointmentStartWhole", None), getattr(message, "appointmentEndWhole", None)
        if not isinstance(start, datetime):
            return []
        end = end if isinstance(end, datetime) else start
        start, end = _aware(start), _aware(end)
        clean = _id_bytes(_property(message, "cleanGlobalObjectID"))
        uid = invitation_uid(clean) if clean else str(getattr(message, "subject", "") or "")
        # Outlook's own all-day flag: the times are UTC, so a New York all-day meeting doesn't start at midnight here.
        all_day = bool(getattr(message, "appointmentSubType", False))
        if all_day:
            local = _organizer_dates(start, end, zone)
            start, end = local
        attendees = [part.strip()[:MAX_PERSON] for part in str(getattr(message, "allAttendeesString", "") or "")[:50_000].split(";") if part.strip()]
        return [
            Meeting(
                uid=uid,
                start=_iso(start, all_day),
                end=_iso(end, all_day),
                subject=str(getattr(message, "subject", "") or "")[:300],
                all_day=all_day,
                location=str(getattr(message, "location", "") or "")[:300],
                organizer=str(getattr(message, "sender", "") or "")[:200],
                attendees=attendees[:MAX_ATTENDEES],
                cancelled=isinstance(message, MeetingCancellation),
                recurring=bool(getattr(message, "isRecurring", False) or getattr(message, "appointmentRecur", None)),
                source="invite",
                email_id=email_id,
                private=_property(message, "sensitivity") in (2, 3),
                occurrence=_exception_day(_id_bytes(_property(message, "globalObjectID"))),
            )
        ]
    except Exception:  # a request extract-msg can't fully read is still an email: it just adds no meeting
        return []
    finally:
        message.close()


def _property(message, name: str):
    """One of the message's properties, or None when extract-msg can't read it."""
    try:
        return getattr(message, name, None)
    except Exception:
        return None


def _id_bytes(value) -> bytes:
    """A GlobalObjectID as its bytes: extract-msg gives an object for it (its ``toBytes``), or the bytes."""
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    to_bytes = getattr(value, "toBytes", None)
    try:
        return bytes(to_bytes()) if callable(to_bytes) else b""
    except Exception:
        return b""


def _exception_day(global_id: bytes) -> str:
    """The day of the occurrence an Outlook request for one occurrence of a repeating meeting replaces
    ("2026-10-19"): Outlook writes it into the meeting's GlobalObjectID (bytes 16 to 19: year, month, day), which is
    all zeros for the series. Only the day: the request doesn't say the time it replaces."""
    if len(global_id) < 20 or not any(global_id[16:20]):
        return ""
    try:
        return date(int.from_bytes(global_id[16:18], "big"), global_id[18], global_id[19]).isoformat()
    except ValueError:
        return ""


def _organizer_dates(start: datetime, end: datetime, zone=None) -> tuple[date, date]:
    """An all-day meeting's days from its UTC times, read in ``zone`` (this computer's when not given): Outlook
    stores an all-day meeting as midnight where it was set up, which is most likely the zone of the people it is
    for. (Rounding to the nearest UTC midnight puts a New Zealand all-day meeting on the day before.)"""

    def day(value: datetime) -> date:
        local = value.astimezone(zone) if zone is not None else value.astimezone()
        # A midnight a few minutes off (a zone rule changed since) still names its day.
        return (local + timedelta(hours=2)).date() if local.hour >= 22 else local.date()

    first, last = day(start), day(end)
    return first, max(last, first + timedelta(days=1))


_GLOBAL_ID_HEAD = bytes.fromhex("040000008200E00074C5B7101A82E008")  # how every Outlook GlobalObjectID starts


def series_uid(global_id: str) -> str:
    """Outlook's GlobalAppointmentID (hex) as the series id invitations use: a meeting from another calendar keeps
    that calendar's UID, so the meeting and its invitation are one. An occurrence moved or changed on its own
    carries its original day in the id (bytes 16 to 19); without it, it is its series' id (as cleanGlobalObjectID is)."""
    try:
        data = bytes.fromhex(global_id)
    except ValueError:
        return global_id
    if data.startswith(_GLOBAL_ID_HEAD) and len(data) >= 20:
        data = data[:16] + b"\x00\x00\x00\x00" + data[20:]
    return invitation_uid(data)


def outlook_occurrence(global_id: str) -> str:
    """The day an occurrence changed on its own replaces ("2026-10-19"), from Outlook's GlobalAppointmentID; "" for
    a series or a meeting that doesn't repeat."""
    try:
        data = bytes.fromhex(global_id)
    except ValueError:
        return ""
    return _exception_day(data) if data.startswith(_GLOBAL_ID_HEAD) else ""


def invitation_uid(global_id: bytes) -> str:
    """The series id from Outlook's GlobalObjectID. A meeting sent from another calendar (Google's) carries that
    calendar's UID inside it ("vCal-Uid"), which is the UID its .ics invitation has: both are kept under that UID."""
    data = bytes(global_id)
    marker = data.find(b"vCal-Uid")
    if marker >= 0:
        uid = data[marker + 12 :].split(b"\x00", 1)[0].decode("utf-8", "replace").strip()
        if uid:
            return uid
    return data.hex().upper()


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


# --- Repeating invitations, expanded again overnight ----------------------------------------------------------------

EXPAND_AGAIN_AFTER = timedelta(days=30)  # an invitation's repeats are worked out again once this old
MAX_EXPAND_AGAIN = 50  # emails whose invitations are read again in one overnight run


def refresh_invites(store, settings, *, now: datetime | None = None, limit: int = MAX_EXPAND_AGAIN) -> int:
    """Work out again the repeats of the invitations whose were worked out more than ``EXPAND_AGAIN_AFTER`` before
    ``now``, ``limit`` emails at most, the longest ago first. A repeating meeting is kept as its occurrences in the
    window around when its invitation was read (``WINDOW_BACK``, ``WINDOW_AHEAD``): a weekly meeting with no end
    would otherwise leave the calendar six months on. The invitation is read again from what was kept of the email:
    the .ics text stored with it, else the file kept under inbox/extracted, or the Outlook meeting request (.msg) the
    email was read from. Held mail is never read again. Returns how many emails' meetings were saved again."""
    from controller_inbox.fraud import attachments_locked

    now = now or datetime.now(timezone.utc)
    stamp = now.astimezone(timezone.utc).isoformat(timespec="seconds")
    done = 0
    for email_id in store.invites_to_expand((now - EXPAND_AGAIN_AFTER).astimezone(timezone.utc).isoformat(timespec="seconds"), limit=limit):
        email = store.get_email(email_id)
        found = None
        if email is not None and not attachments_locked(email):
            try:
                found = _kept_invitations(store, email, settings, now)
            except Exception:  # read again next time; the meetings stay as they were
                found = None
        if found is None:
            # Nothing kept to read it from (or held mail): its meetings stay as they are, looked at again in a while.
            store.mark_expanded(email_id, stamp)
            continue
        with store.transaction() as conn:
            current = store.get_email(email_id, conn=conn)
            if current is None or attachments_locked(current):  # held meanwhile
                continue
            # The occurrences before the new window stay: the weeks of last quarter are still on the calendar.
            store.save_invites(email_id, found, sender=current.sender_email, received=current.received_at, expanded=stamp,
                               keep_before=(now - WINDOW_BACK).astimezone(timezone.utc).isoformat(timespec="seconds"), conn=conn)
        done += 1
    return done


def follow_hold(store, settings, email, *, now: datetime | None = None, again: bool = False) -> None:
    """An email's meetings after a fraud verdict or check changed it: held, its invitation's meetings become only
    which meetings it named (``store.hold_invites``); cleared, an invitation kept only as that is read again from
    what was kept of the email, and its meetings are saved. ``again``: they are read again in any case, because an
    email this one passes on is held now, or no longer."""
    from controller_inbox.fraud import attachments_locked

    if email is None:
        return
    if attachments_locked(email):
        store.hold_invites(email.id)
        return
    if not again and not store.held_markers(email.id):
        return
    now = now or datetime.now(timezone.utc)
    try:
        found = _kept_invitations(store, email, settings, now)
    except Exception:  # read again at the next verdict; the markers stay
        return
    if found is None:
        return
    with store.transaction() as conn:
        current = store.get_email(email.id, conn=conn)
        if current is None or attachments_locked(current):  # held again meanwhile
            return
        store.save_invites(email.id, found, sender=current.sender_email, received=current.received_at,
                           expanded=now.astimezone(timezone.utc).isoformat(timespec="seconds"), conn=conn)


ALL_DAY_KEY = "invites_all_day"  # whether the all-day events kept by the hour were read again
CATCH_UP_KEY = "invites_catch_up"  # how far reading the invitations of mail stored before meetings were kept got
# The start's reading of new mail and the linking of stored mail beside it both catch up: one at a time, the second
# finding it done.
_catching_up = threading.Lock()


def catch_up_invites(store, settings, *, now: datetime | None = None, batch: int = 200, limit: int = 20_000) -> int:
    """Once, after an update: the invitations of mail stored by a version that kept no meetings, read from what was
    kept of the email (as ``refresh_invites`` reads them), ``batch`` emails at a time, resuming where it stopped. Mail
    with an invitation (an .ics file, or a meeting request it was read from) and no meeting saved is read; held mail
    keeps only which meeting it named. Returns how many emails were looked at."""
    if store.get_state(CATCH_UP_KEY) == "done" and store.get_state(ALL_DAY_KEY) == "done":
        return 0
    with _catching_up:
        looked = _catch_up_invites(store, settings, now=now, batch=batch, limit=limit) if store.get_state(CATCH_UP_KEY) != "done" else 0
        _all_day_again(store, settings, now or datetime.now(timezone.utc))
        return looked


def _all_day_again(store, settings, now: datetime) -> None:
    """Once: the all-day events Outlook wrote that a version before kept as midnight to midnight, read again."""
    from controller_inbox.fraud import attachments_locked

    if store.get_state(ALL_DAY_KEY) == "done":
        return
    for email_id in store.all_day_as_hours():
        email = store.get_email(email_id)
        try:
            found = _caught_up(store, email, settings, now) if email is not None and not attachments_locked(email) else None
        except Exception:  # an invitation that can't be read again stays as it is
            found = None
        if not found or not any(meeting.all_day for meeting in found):
            continue
        with store.transaction() as conn:
            current = store.get_email(email_id, conn=conn)
            if current is not None and not attachments_locked(current):
                store.save_invites(email_id, found, sender=current.sender_email, received=current.received_at, expanded=_utc(now), conn=conn)
    store.set_state(ALL_DAY_KEY, "done")


def _catch_up_invites(store, settings, *, now: datetime | None, batch: int, limit: int) -> int:
    from controller_inbox.fraud import attachments_locked

    now = now or datetime.now(timezone.utc)
    stamp = now.astimezone(timezone.utc).isoformat(timespec="seconds")
    looked = 0
    while looked < limit:
        got = store.get_state(CATCH_UP_KEY) or "0"
        if got == "done":  # by another CloseDesk meanwhile (the overnight run's, say)
            break
        try:
            after = int(got)
        except ValueError:
            after = 0
        rows = store.emails_without_meetings(after, batch=batch)
        if not rows:
            store.set_state(CATCH_UP_KEY, "done")
            break
        for _rowid, email_id in rows:
            email = store.get_email(email_id)
            try:
                found = _caught_up(store, email, settings, now) if email is not None else None
            except Exception:  # an invitation that can't be read again adds nothing
                found = None
            if found:
                with store.transaction() as conn:
                    current = store.get_email(email_id, conn=conn)
                    if current is not None and not store.has_meetings(email_id, conn=conn):  # read meanwhile: as it was read
                        store.save_invites(email_id, found, sender=current.sender_email, received=current.received_at, expanded=stamp,
                                           held=attachments_locked(current), sender_name=current.sender_name, conn=conn)
            # Filed again by its invitation even when it named no meeting: an attendee's answer ("Accepted: ...") or a
            # proposed new time an older version gave an "Accept or decline" task, or filed as "Other".
            _refile_invitation(store, settings, email_id, now)
        looked += len(rows)
        store.set_state(CATCH_UP_KEY, str(rows[-1][0]))
    return looked


def _caught_up(store, email, settings, now: datetime) -> list[Meeting] | None:
    """An old email's meetings, as ``_kept_invitations`` reads them around ``now``, with the occurrences before that
    window that it named around when it arrived: a repeating meeting that ended months before the update is on the
    calendar for the weeks it was, as a one-off meeting from those weeks is."""
    found = _kept_invitations(store, email, settings, now)
    try:
        received = _aware(datetime.fromisoformat(email.received_at))
    except (TypeError, ValueError):
        return found
    low = now - WINDOW_BACK
    if found is None or received >= low:
        return found
    have = {meeting.id for meeting in found}
    before = _utc(low)
    earlier = [m for m in _kept_invitations(store, email, settings, received) or [] if m.start < before and m.id not in have]
    return found + earlier


def _utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _refile_invitation(store, settings, email_id: str, now: datetime) -> None:
    """An invitation an older version filed by its subject alone (as "Other", or with an "Accept or decline" task on a
    cancellation): filed again by what its invitation is (its METHOD), as a new one is, keeping what the user did with
    its tasks. Held mail, and mail the user corrected, stays as it is."""
    from controller_inbox.fraud import attachments_locked, refile_checked
    from controller_inbox.models import ActionStatus, DocumentType

    email = store.get_email(email_id)
    if email is None or attachments_locked(email) or email.model_status == "corrected":
        return
    meetings = store.email_meetings(email_id)
    method = invitation_method(email.attachments, meetings)
    if not method:
        return
    asks = any(a.source == "meeting" and a.status == ActionStatus.OPEN for a in email.actions)
    wants = method in ("REQUEST", "PUBLISH", "ADD") and not all_over(meetings, now)
    if email.category == DocumentType.MEETING and asks == wants:
        return  # filed as it would be now
    try:
        refile_checked(store, settings, email, now=now)
    except Exception:  # filed as it was; the meeting is on the calendar either way
        return


def _kept_invitations(store, email, settings, now: datetime) -> list[Meeting] | None:
    """The meetings an email's invitations name, read again from what was kept of it; None when none could be. Not those
    of a held email's invitation that this one passes on."""
    from controller_inbox import links
    from controller_inbox.agent import is_invitation
    from controller_inbox.fraud import held_files
    from controller_inbox.folder_mail import _kept_file, kept_folder, safe_filename

    found: list[Meeting] = []
    read = False
    deadline = monotonic() + ICS_SECONDS
    invitations = [att for att in email.attachments if is_invitation(att)]
    held = held_files(store, email) if invitations else set()
    for att in invitations:
        if att.id in held:
            read = True
            continue
        if len(found) >= MAX_ROWS:
            continue
        text = att.extracted_text or ""
        # The text stored is read when it is the whole file: an older version kept only its first 2000 characters,
        # and a long one is cut at the stored text's limit. Else the file kept under inbox/extracted is.
        if _whole_calendar(text):
            data: bytes | str | None = text
        else:
            data = _kept_file(kept_folder(settings, email.id) / safe_filename(att.filename), att.sha256) if att.sha256 else None
        if data is None:
            continue
        read = True
        found += from_ics(data, email_id=email.id, now=now, limit=MAX_ROWS - len(found), deadline=deadline)
    kept = links.kept_file(settings, email.source_path)
    if kept is not None and kept.suffix.lower() == ".msg":
        request = from_msg(kept, email_id=email.id)
        read = read or bool(request)
        found = request + found
    return found if read else None


def _whole_calendar(text: str) -> bool:
    """The stored text of an invitation, from its BEGIN:VCALENDAR to its END:VCALENDAR, not cut short."""
    body = text.strip()
    return (body.upper().startswith("BEGIN:VCALENDAR") and body.upper().endswith("END:VCALENDAR")
            and "[CloseDesk stopped reading here" not in text)


# --- For the calendar page and the chat -----------------------------------------------------------------------------

CAUTION = "Check who sent this before joining or paying"
# Flags on an invitation's email (not held: held mail's meetings aren't shown) that make its meeting doubtful.
_CAUTION_FLAGS = {"payment_caution", "bank_change_caution", "model_said_bank_change", "fraud_confirmed"}


def with_cautions(store, meetings: list[dict]) -> list[dict]:
    """``meetings`` (as the store gives them), each invitation's with ``caution`` set when it is to be doubted: another
    sender sent an invitation with the same meeting's id (a lookalike's "update" is a meeting of its own, and looks
    like the real one), its email carries a payment caution, or its sender's domain is new to the conversation it
    came in. "" for the others. ``off_calendar`` says of an invitation that Outlook's calendar, read since it came,
    doesn't have its meeting. Changed in place, and returned."""
    from controller_inbox import links, outlook_sync
    from controller_inbox.store import _meeting_of

    invites = [m for m in meetings if m.get("source") == "invite" and m.get("email_id")]
    # Every invitation naming the meeting's id, not only those on show: a lookalike's moved to another day is
    # doubtful in the Day view too.
    senders = store.invitation_meetings([m["uid"] for m in invites]) if invites else {}
    for meeting in invites:
        senders.setdefault(meeting["uid"], set()).add(_meeting_of(meeting.get("sender"), meeting.get("organizer")))
    for uid, about in senders.items():
        senders[uid] = _others(about)
    emails = store.get_emails(list(dict.fromkeys(m["email_id"] for m in invites))) if invites else {}
    newcomer: dict[str, bool] = {}
    walked: dict = {}  # the conversations looked at, shared by their invitations
    read = outlook_sync.calendar_read(store) if invites else None
    for meeting in meetings:
        meeting["caution"], meeting["off_calendar"] = "", False
    for meeting in invites:
        # (An invitation is shown only while Outlook's calendar doesn't have its meeting: ``store._shown_meetings``.)
        meeting["off_calendar"] = bool(
            read and read.whole and not meeting["cancelled"] and _utc(read.start) <= meeting["start"] <= _utc(read.end)
            and (meeting.get("received") or "9") <= read.at.isoformat()
        )
        email = emails.get(meeting["email_id"])
        why = ""
        if len(senders[meeting["uid"]]) > 1:
            why = "another sender sent an invitation with this meeting's id"
        elif email is not None and _CAUTION_FLAGS & set(email.flags):
            why = "its email has a payment caution"
        elif email is not None and email.threading:
            if email.id not in newcomer:
                try:
                    newcomer[email.id] = links.is_newcomer(store, email, seen=walked)
                except Exception:  # the conversation can't be read just now: no warning rather than no calendar
                    newcomer[email.id] = False
            if newcomer[email.id]:
                why = "its sender is new to the conversation it came in"
        if why:
            meeting["caution"] = f"{CAUTION}: {why}."
    return meetings


def _others(meetings: set[str]) -> set[str]:
    """The different senders among the meetings invitations with one id are about (``store._meeting_of``): the
    organizer's own word ("vendor.com") and one colleague's forward of it ("vendor.com|taz.com") are one sender, the
    organizer; two domains forwarding it, or another organizer, are not."""
    forwards: dict[str, int] = {}
    for meeting in meetings:
        if "|" in meeting:
            organizer = meeting.partition("|")[0]
            forwards[organizer] = forwards.get(organizer, 0) + 1
    out = set()
    for meeting in meetings:
        organizer = meeting.partition("|")[0]
        out.add(organizer if organizer in meetings and forwards.get(organizer) == 1 else meeting)
    return out


def shown(meeting: dict, tz) -> dict:
    """A stored meeting as the calendar page shows it: its times in the app's time zone ("2026-10-06T09:00"),
    its day(s), and nothing it doesn't need."""
    if meeting["all_day"]:
        start_local, end_local = meeting["start"][:10], meeting["end"][:10]
    else:
        start_local = datetime.fromisoformat(meeting["start"]).astimezone(tz).strftime("%Y-%m-%dT%H:%M")
        end_local = datetime.fromisoformat(meeting["end"]).astimezone(tz).strftime("%Y-%m-%dT%H:%M")
    private = bool(meeting.get("private"))
    subject = PRIVATE_MEETING if private else meeting["subject"] or "(no title)"
    if meeting["cancelled"]:
        # Outlook names a cancellation "Canceled: Weekly review": the Cancelled tag beside it says so already.
        subject = re.sub(r"(?i)^\s*cancell?ed\s*:\s*", "", subject) or subject
    return {
        "id": meeting["id"],
        "subject": subject,
        "start": start_local,
        "end": end_local,
        "all_day": meeting["all_day"],
        "location": "" if private else meeting["location"],
        "organizer": "" if private else meeting["organizer"],
        "attendees": [] if private else meeting["attendees"],
        "private": private,
        "calendar": meeting.get("calendar") or "",  # whose it is, when it isn't the user's own
        "cancelled": meeting["cancelled"],
        "recurring": meeting["recurring"],
        "source": meeting["source"],
        "email_id": meeting["email_id"],
        "busy": meeting.get("busy") or "",
        "sender": meeting.get("sender") or "",  # who emailed the invitation: its organizer is what the file says
        "caution": meeting.get("caution") or "",  # with_cautions
        "off_calendar": bool(meeting.get("off_calendar")),  # with_cautions
    }


def utc_range(first: date, last: date, tz) -> tuple[str, str]:
    """The UTC instants from the start of ``first`` to the end of ``last`` in ``tz``, as stored meetings compare."""
    start = datetime.combine(first, time(), tzinfo=tz).astimezone(timezone.utc)
    end = datetime.combine(last + timedelta(days=1), time(), tzinfo=tz).astimezone(timezone.utc)
    return start.isoformat(timespec="seconds"), end.isoformat(timespec="seconds")


_TITLE_NOISE = frozenset("""meeting call sync review weekly daily monthly catch up catchup check in checkin with and the for
of on re fw fwd invitation invite updated accepted tentative declined canceled cancelled zoom teams all""".split())
_TITLE_WORD = when_used(r"[A-Za-z][A-Za-z0-9&'-]{2,}|\d{3,}")


def _title_words(text: str) -> list[str]:
    """The words of a title or subject, lowercased, each once, in order: "all entities, all accounts" has "all" once."""
    return list(dict.fromkeys(w.strip("'-").lower() for w in _TITLE_WORD.findall(text or "")))


def _name_words(person: str) -> frozenset[str]:
    """A person's name however it is written ("Dana Ortiz <dana@taz.com>", "Ortiz, Dana"); none for a first name
    alone, which many have."""
    words = frozenset(re.findall(r"[^\W\d_]{2,}", re.sub(r"<[^>]*>|\([^)]*\)|(?<![^\s>)])\S+@\S+", " ", person).lower()))
    return words if len(words) > 1 else frozenset()


def _days_before(when: datetime, count: int = 2) -> datetime:
    """``count`` working days before a moment: Thursday for a meeting on Monday."""
    while count:
        when -= timedelta(days=1)
        count -= when.weekday() < 5
    return when


def related_mail(store, meeting: dict, *, limit: int = 8, own: set[str] | frozenset[str] = frozenset()) -> list:
    """The mail about a meeting: the invitation it came on, then mail within two weeks of it that names its title's
    distinctive words, then what its organizer and attendees wrote in the two working days before it, newest first.
    ``own``: the user's own addresses, whose mail isn't its people's. Held mail is listed, marked, as anywhere else."""
    found = []
    if meeting.get("private"):  # what it is about isn't known, or isn't to be put beside it
        invite = store.get_email(meeting["email_id"]) if meeting.get("email_id") else None
        return [invite] if invite is not None else []
    if meeting.get("email_id") and (invite := store.get_email(meeting["email_id"])) is not None:
        found.append(invite)
    words = [w for w in _title_words(meeting.get("subject") or "") if w not in _TITLE_NOISE]
    people = [re.sub(r".*<|>.*", "", person).strip().lower() for person in [meeting.get("organizer") or "", *meeting.get("attendees", [])]]
    addresses = {person for person in people if "@" in person}
    when = datetime.fromisoformat(meeting["start"]) if "T" in meeting["start"] else datetime.combine(date.fromisoformat(meeting["start"][:10]), time(), tzinfo=timezone.utc)
    when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
    # Searched within the two weeks either side in the query itself: the best matches of all time may all be old.
    try:
        low, high = (when - timedelta(days=14)).isoformat(), (when + timedelta(days=14)).isoformat()
    except OverflowError:  # on the first or last dates there are: no mail is from around then
        return found
    candidates = store.search_ranked(words, limit=limit * 3, received_from=low, received_before=high) if words else []
    for email in candidates:
        try:
            received = datetime.fromisoformat((email.received_at or "").replace("Z", "+00:00"))
        except ValueError:
            continue
        received = received if received.tzinfo else received.replace(tzinfo=timezone.utc)
        if abs(received - when) > timedelta(days=14):
            continue
        # Whole words of the subject: "all" isn't named by "call", nor "pay" by "payroll".
        subject_words = set(_title_words(email.subject or ""))
        named = sum(1 for word in words if word in subject_words)
        from_people = (email.sender_email or "").lower() in addresses
        if (named >= min(2, len(words)) or (named and from_people)) and email.id not in {e.id for e in found}:
            found.append(email)
        if len(found) >= limit:
            return found
    # "Agenda for tomorrow", from whoever called "Weekly sync", names nothing of it. Outlook's calendar gives its people
    # by name alone.
    addresses -= {address.lower() for address in own}
    names = {words for person in [meeting.get("organizer") or "", *meeting.get("attendees", [])] if (words := _name_words(person))}
    have = {email.id for email in found}
    until = when + timedelta(days=1) if meeting.get("all_day") else when
    ids = [
        email_id
        for email_id, address, name in store.senders_between(_utc(_days_before(when)), _utc(until))
        if email_id not in have and address.lower() not in own and (address.lower() in addresses or _name_words(name) in names)
    ][: limit - len(found)]
    emails = store.get_emails(ids)
    return found + [emails[email_id] for email_id in ids if email_id in emails]


# How the chat's lines mark an item Outlook shows as free ("Payday reminder"): not a meeting that keeps the user busy.
SHOWN_FREE = "shown as free"
# And one on another mailbox's calendar: not the user's own.
ON_CALENDAR = "on the calendar of"


def _listed_when(meeting: dict) -> str:
    """When a meeting is, as the chat's lines write it: "2026-09-23 09:30–09:45", "2026-09-30 (all day)", and with its
    last day when that is later ("2026-09-29 to 2026-10-02 (all day)", "2026-09-29 09:00 to 2026-10-01 17:00")."""
    start, end = meeting["start"], meeting["end"] or ""
    if meeting["all_day"]:
        try:
            last = date.fromisoformat(end[:10]) - timedelta(days=1)  # an all-day meeting ends the morning after its last day
        except ValueError:
            last = None
        if last is not None and last.isoformat() > start[:10]:
            return f"{start[:10]} to {last.isoformat()} (all day)"
        return f"{start[:10]} (all day)"
    when = start.replace("T", " ")
    try:
        first_day, last_day = date.fromisoformat(start[:10]), date.fromisoformat(end[:10])
    except ValueError:
        return f"{when}–{end[11:16]}"
    # One that ends at midnight ends with its own day.
    if last_day > first_day and not (end[11:16] == "00:00" and last_day == first_day + timedelta(days=1)):
        return f"{when} to {end.replace('T', ' ')}"
    return f"{when}–{end[11:16]}"


def listing(meetings: list[dict]) -> str:
    """Meetings as lines for the chat's model: when, what, whether Outlook shows it as free or tentative, where, who."""
    lines = []
    for meeting in meetings:
        parts = [_listed_when(meeting), meeting["subject"]]
        if meeting.get("busy") == "free":
            parts.append(SHOWN_FREE)
        elif meeting.get("busy") == "tentative":
            parts.append("tentative")
        if meeting["location"]:
            parts.append(f"at {meeting['location']}")
        if meeting["organizer"]:
            parts.append(f"organized by {meeting['organizer']}")
        if meeting["attendees"]:
            more = len(meeting["attendees"]) - 8
            parts.append("with " + ", ".join(meeting["attendees"][:8]) + (f" and {more} more" if more > 0 else ""))
        if meeting["cancelled"]:
            parts.append("CANCELLED")
        if meeting.get("caution"):
            parts.append(meeting["caution"].replace(CAUTION, CAUTION.upper(), 1))
        if meeting["source"] == "outlook" and meeting.get("calendar"):
            parts.append(f"{ON_CALENDAR} {meeting['calendar']}")
        elif meeting["source"] == "invite" and meeting.get("calendar") and not meeting.get("sender"):
            parts.append(f"from the calendar file {meeting['calendar']}")
        elif meeting["source"] == "invite":
            # Not the user's own calendar: what an emailed invitation says, from whoever sent it.
            parts.append(f"from an invitation emailed by {meeting.get('sender') or 'someone'}"
                         + (", not on the Outlook calendar" if meeting.get("off_calendar") else ""))
        lines.append(" · ".join(parts))
    return "\n".join(lines)
