"""Later: an email put away until a day the person picks. Its tasks go quiet and it leaves Today and its folder's list;
on that day it is back by itself, on Today with "Back today", until it is dealt with or put away again.

An email put away keeps the day in ``emails.later_until``, and its open tasks are ``snoozed`` meanwhile (every count and
list of open tasks leaves those out), as are those a new reading gives it (``Store._put_tasks``). Bringing back what is
due (``Store.wake_later``) runs whenever a page or the digest asks what day it is, so nothing has to be running on the
day itself.

Mail held as possible payment fraud can't be put away, and one that is held later (reported as fraud, or found out by a
file that came after) is brought back at once: a warning isn't something to see next week.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from controller_inbox.actions import marked_fraud
from controller_inbox import fraud
from controller_inbox.services import Invalid, Missing
from controller_inbox.store import Store

# As far ahead as an email can be put away: a day typed as 2062 by mistake would hide it for good.
MOST_DAYS = 366


@dataclass
class Put:
    """What was done: said in the workspace (``message``), and by the notice of this name on the classic pages."""

    message: str
    notice: str


def day_label(day: date, today: date) -> str:
    """"Mon Sep 28", with the year when it isn't this one."""
    said = f"{day:%a} {day:%b} {day.day}"
    return said if day.year == today.year else f"{said}, {day.year}"


def working_day(day: date, step: int = 1) -> date:
    """``day``, or the next working day after it (before it, with ``step`` -1). New Year's Day isn't one anywhere."""
    while day.weekday() > 4 or (day.month, day.day) == (1, 1):
        day += timedelta(days=step)
    return day


def choices(today: date, due: str | None = None) -> list[dict[str, str]]:
    """The days offered: the next working day, the day before it is due, the start of next week, and the first
    working day of next month (after the close). Each once, earliest first."""
    tomorrow = working_day(today + timedelta(days=1))
    monday = today + timedelta(days=7 - today.weekday())
    next_month = working_day((today.replace(day=1) + timedelta(days=32)).replace(day=1))
    found = [
        (tomorrow, "Tomorrow" if (tomorrow - today).days == 1 else f"{tomorrow:%A}"),
        (monday, "Next week"),
        (next_month, f"After {today:%B} closes"),
    ]
    try:
        before = working_day(date.fromisoformat(str(due or "")[:10]) - timedelta(days=1), -1)
    except (ValueError, OverflowError):  # no date, or the first there is (0001-01-01, how some software writes none)
        before = today
    if before > tomorrow:
        found.append((before, "The day before it is due"))
    out: dict[date, str] = {}
    for day, label in found:
        # Two names for one day: the due date's is the one that matters.
        if day not in out or label.startswith("The day before"):
            out[day] = label
    return [{"until": day.isoformat(), "label": out[day], "day": day_label(day, today)} for day in sorted(out)]


def shown(store: Store, email_id: str, today: date) -> str:
    """The day an email put away comes back ("Mon Sep 28"); "" for one that isn't."""
    day = store.later_day(email_id)
    return day_label(date.fromisoformat(day), today) if day else ""


def put_away(store: Store, email_id: str, until: str, today: date, *, undo: bool = False) -> Put:
    """Put the email away until ``until`` (a date), or bring it back now (""). ``undo``: put it back as it was before it
    was last put away or brought back (done, away until another day, or neither), so Today doesn't say it came back.
    What was done, in a sentence."""
    email = store.get_email(email_id)
    if email is None:
        raise Missing(email_id)
    if undo and store.is_done(email_id):  # marked done since (from another tab): that stays
        return Put("It has been marked done, so it stays done.", "later-done")
    if undo and store.later_day(email_id) == until:  # as wanted already (from another tab): undoing that would turn it round
        return Put(f"Put away until {shown(store, email_id, today)}.", "later-away") if until else Put("It is back.", "later-back")
    if undo and not (until and fraud.attachments_locked(email)) and store.undo_later(email_id):
        if day := shown(store, email_id, today):
            return Put(f"Put away until {day} again.", "later-away")
        return Put("Marked done again." if store.is_done(email_id) else "It is back.", "later-back")
    if not until:
        store.set_later(email_id, "", back="" if undo else today.isoformat())
        return Put("It is back.", "later-back")
    if fraud.attachments_locked(email) and marked_fraud(email.flags):
        raise Invalid("You marked this email as fraud, so it stays in sight.", notice="later-marked")
    if fraud.attachments_locked(email):
        raise Invalid("This email is held as possible payment fraud, so it stays in sight. Check it by phone first.", notice="later-held")
    try:
        day = date.fromisoformat(until)
    except ValueError:
        raise Invalid("That isn't a date. Pick a day.", notice="later-day") from None
    if day <= today or (day - today).days > MOST_DAYS:
        raise Invalid("Pick a day after today, within a year.", notice="later-day")
    store.set_later(email_id, day.isoformat())
    said = f"Put away until {day_label(day, today)}."
    due = min((a.due_date for a in email.actions if a.due_date and a.due_date >= today.isoformat()), default="") or email.due_day
    try:
        due_day = date.fromisoformat(str(due)[:10])
    except ValueError:
        return Put(said, "later-away")
    if today <= due_day < day:
        return Put(f"{said} It is due {day_label(due_day, today)}, before that.", "later-past-due")
    return Put(said, "later-away")
