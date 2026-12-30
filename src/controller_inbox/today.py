"""How the day stands, for both views of Today: how many emails are left, when it is finished, and where every email that
came in went.

One email on the list is one of those left. One from before the window of new mail that is only due in the days ahead, or
waits for an answer with no date, is on the list and named, but isn't one of today's: it would keep the day open all week.

What was on the list today is kept for the day (one record, ``today`` in the store's state), so the bar fills with what
was dealt with and Undo takes it back. The day is never said to be done without what is still held as possible payment
fraud, or past due in Bills to pay, in the same sentence. Nothing here changes a fraud flag, a verdict or a category.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import date, timedelta
from typing import Any

from controller_inbox import memo, services
from controller_inbox.clock import clock_time, parse_stamp
from controller_inbox.config import Settings
from controller_inbox.fraud import attachments_locked, CAUTION_FLAGS
from controller_inbox.later import working_day
from controller_inbox.models import ActionStatus, EmailRecord
from controller_inbox.reading import names_not_read
from controller_inbox.services import Missing
from controller_inbox.store import Store

STATE = "today"
# How many of the filed emails the pages list at a time (after weeks away there can be hundreds); the rest are counted.
FILED_SHOWN = 100
# How many rows of the list classic Today draws until all are asked for (the workspace draws more as one scrolls).
FOCUS_SHOWN = 100
# The folders whose mail with nothing left to do can be marked done together, as on Today.
CLEARED_FOLDERS = ("informational", "reference")
# An email with one of these asks for a check before paying: it isn't marked done with the others.
_CAUTIONS = CAUTION_FLAGS


# How many early-payment discounts Today names; the rest are on Bills to pay.
_DISCOUNTS_SHOWN = 3
# Whether a text, by its hash and the day it came, could make an offer: a yes or no each, so thousands are nothing.
_OFFERS = memo.LRU(20_000)
# By the word the mail has (``Store.bills_word``): whether each email looked at has a file that couldn't be read.
_UNREAD = memo.LRU(2)


def _could_offer(text: str, received: date) -> bool:
    """``discounts.could_offer`` of what a text shows, kept: Today asks it of the same bills each time it is drawn."""
    from controller_inbox import discounts
    from controller_inbox.extract import on_show

    key = (hashlib.sha256(text.encode("utf-8", "surrogatepass")).digest(), received)
    return _OFFERS.get_or(key, lambda: discounts.could_offer(on_show(text), received))


def discounts_soon(store: Store, settings: Settings, as_of: date) -> dict[str, Any]:
    """The discounts for paying early that end within a week, the first first (bills.py says which)."""
    from controller_inbox import bills, discounts
    from controller_inbox.actions import received_day

    # Working out the bills takes a moment: it isn't done for Today when no bill's own words make an offer. Most mail
    # with a date in it has one of the words a discount could be said with, so the words alone don't tell.
    texts = store.texts_speaking_of(store.unpaid_invoice_ids(), discounts.WORDS)
    if not any(_could_offer(text, received_day(came, settings.tz, fallback=as_of)) for came, text in texts):
        return {"rows": [], "more": 0}
    found = bills.board(store, settings, as_of)
    soon = sorted(
        (bill for group in found["groups"] for bill in group["bills"] if bill["discount"] and bill["discount"]["soon"] and not bill["later"]),
        key=lambda bill: (bill["discount"]["day"], -(bill["discount"]["saving"] or 0)),
    )
    return {
        "rows": [{"id": bill["id"], "vendor": bill["vendor"], "invoice": bill["invoice"], "line": bill["discount"]["line"]} for bill in soon[:_DISCOUNTS_SHOWN]],
        "more": max(0, len(soon) - _DISCOUNTS_SHOWN),
    }


def board(store: Store, settings: Settings, as_of: date, payload: dict[str, Any], *, files_waiting: int = 0) -> dict[str, Any]:
    """The day's line and bar, what comes next once it is done, and the line on what came in. ``payload``: the digest as
    of ``as_of``, whole (``services.digest_now``). ``files_waiting``: how many dropped files wait to be read."""
    rows = payload["focus"]
    left = [row for row in rows if row["for_today"]]
    ids = [row["email_id"] for row in left]
    record = _seen(store, as_of, ids)
    held_off = store.undecided_ids() - {row["email_id"] for row in rows}  # its task ticked, and still held: not dealt with
    here = set(ids)  # once: asked of everything seen today, thousands in a big mailbox
    put_away, dealt = _dealt_with(store, [one for one in record["seen"] if one not in here and one not in held_off])
    finished = not left and bool(put_away or dealt)
    late_bills, following = _what_next(store, settings, as_of) if not left else (0, [])
    lead, rest = first_line(
        len(left),
        new=record["finished"] is not None and bool(put_away or dealt),
        overdue=sum(1 for row in left if row["overdue"]),
        held=sum(1 for row in left if row["kind"] == "fraud"),
        due=sum(1 for row in rows if not row["for_today"] and row["kind"] != "waiting"),
        waiting=sum(1 for row in rows if not row["for_today"] and row["kind"] == "waiting"),
        dealt=dealt, put_away=put_away, held_off=len(held_off), late_bills=late_bills,
    )
    return {
        "lead": lead,
        "rest": rest,
        "line": f"{lead} {rest}".strip(),
        "left": len(left),
        "total": len(left) + dealt + put_away,
        "dealt_with": dealt + put_away,
        "finished": finished,
        "held_off": len(held_off),
        "next": following if finished else [],
        "discounts": discounts_soon(store, settings, as_of),
        "came_in": came_in(store, payload),
        "files_waiting": f"{_count(files_waiting, 'file')} {_are(files_waiting)} waiting to be read." if files_waiting else "",
        "undo": len(store.done_ids() & set(record["filed"])) if record["filed"] else 0,
    }


def first_line(
    left: int, *, new: bool = False, overdue: int = 0, held: int = 0, due: int = 0, waiting: int = 0,
    dealt: int = 0, put_away: int = 0, held_off: int = 0, late_bills: int = 0,
) -> tuple[str, str]:
    """Today's first line, and the sentences after it."""
    if left:
        lead = f"New since you finished: {left}." if new else f"{left} left on today's list."
        # One sentence for all that is held, on the list or off it (its task ticked, the question not answered).
        kept = held + held_off
        said = [f"{overdue} {_are(overdue)} overdue." if overdue else "",
                f"{kept}{' more' if not held else ''} {_are(kept)} held as possible payment fraud." if kept else ""]
    else:
        still = [
            f"{_count(held_off, 'email')} {_are(held_off)} still held as possible payment fraud" if held_off else "",
            f"{_count(late_bills, 'bill')} {_are(late_bills)} past due" if late_bills else "",
        ]
        but = " and ".join(part for part in still if part)
        lead = ("That's today done" if dealt or put_away else "Nothing needs you today") + (f", but {but}." if but else ".")
        what = ", ".join(part for part in (f"{dealt} dealt with" if dealt else "", f"{put_away} put away" if put_away else "") if part)
        said = [f"{what}." if what else ""]
    more = " more" if left else ""
    said += [
        f"{due}{more} {_are(due)} due in the next 7 days." if due else "",
        f"{_count(waiting, 'older email')} still {'waits' if waiting == 1 else 'wait'} for an answer." if waiting else "",
    ]
    return lead, " ".join(part for part in said if part)


def came_in(store: Store, payload: dict[str, Any]) -> dict[str, Any]:
    """The line on every email that came in ("18 came in since Mon Sep 21: 13 need you, 5 filed."), and the filed ones to
    look over: those with an amount, a date or a task first, the newest first. ``closable``: which of them have nothing
    left to do, so they can be marked done together: not one with a file that couldn't be read, which may be a bill."""
    came = payload["came"]
    since = payload["window"]["since_label"]
    if not came["total"]:
        return {"line": f"No new email since {since}.", "total": 0, "filed": [], "filed_count": 0, "closable": [], "kept": 0, "kept_said": ""}
    need, filed = came["need_you"], len(came["filed"])
    parts = [
        f"{need} need{'s' if need == 1 else ''} you" if need else "",
        f"{came['held']} held" if came["held"] else "",
        f"{came['away']} put away" if came["away"] else "",
        f"{came['done']} done" if came["done"] else "",
        f"{filed} filed" if filed else "",
    ]
    newest = sorted(came["filed"], key=lambda item: item["received_at"] or "", reverse=True)
    rows = sorted(newest, key=lambda item: not (item["amount"] is not None or item["due"] or item["tasks"]))[:FILED_SHOWN]
    bills = store.bringing_invoices([item["id"] for item in rows])
    shown = [
        {key: item[key] for key in ("id", "subject", "sender", "summary", "amount_label", "due_label", "tasks", "importance", "importance_label", "locked")}
        | {"caution": bool(_CAUTIONS & set(item["flags"]))}
        for item in rows
    ]
    closable = [item["id"] for item in rows if not _left_to_do(item["tasks"], item["due"], item["id"] in bills, item["flags"])]
    unread = _with_unread_files(store, closable)
    closable = [one for one in closable if one not in unread]
    kept = len(shown) - len(closable)
    stays = "it has a task, a date, a bill or a file that couldn't be read, or asks" if kept == 1 else "they have a task, a date, a bill or a file that couldn't be read, or ask"
    return {
        "line": f"{came['total']} came in since {since}: {', '.join(part for part in parts if part)}.",
        "total": came["total"],
        "filed": shown,
        "filed_count": filed,
        "closable": closable,
        "kept": kept,
        "kept_said": f"{kept} {'stays' if kept == 1 else 'stay'} here: {stays} you to check before paying." if kept else "",
    }


def _left_to_do(tasks: int, due: str | None, bill: bool, flags: list[str]) -> bool:
    """Whether a filed email stays when the others are marked done together."""
    return bool(tasks or due or bill or _CAUTIONS & set(flags))


def _with_unread_files(store: Store, ids: list[str]) -> set[str]:
    """Which of these emails have a file that couldn't be read. A folder's list comes without what the files say, so each
    email's own are read here, once: kept until the mail changes, a file read again being such a change."""
    mail = store.bills_word()[1]
    known: dict[str, bool] = _UNREAD.get_or((str(store.path), mail), dict) if mail else {}
    if new := [one for one in ids if one not in known]:
        known.update({email.id: bool(names_not_read(email)) for email in store.get_emails(new).values()})
    return {one for one in ids if known.get(one)}


def closable(store: Store, emails: list[EmailRecord]) -> set[str]:
    """Which of these emails of Informational and Reference, not done yet, have nothing left to do, so they can be marked
    done together there. The same stay as on Today, with what is held as possible payment fraud and what Today lists."""
    bills, unread = store.bringing_invoices([email.id for email in emails]), _with_unread_files(store, [email.id for email in emails if email.attachments])
    listed = store.asked_ids() | store.back_days().keys()
    return {
        email.id for email in emails
        if email.folder in CLEARED_FOLDERS and email.id not in listed and not attachments_locked(email)
        and email.id not in unread
        and not _left_to_do(sum(action.status != ActionStatus.DONE for action in email.actions), email.due_day, email.id in bills, email.flags)
    }


def needs_me(store: Store, email_id: str, on: bool, today: date) -> None:
    """"Needs me" on a filed email: it is on Today until it is dealt with. Its folder and category stay, and nothing is
    learnt from it. ``on`` False takes it back."""
    if not store.has_email(email_id):
        raise Missing(email_id)
    store.set_asked(email_id, today.isoformat() if on else "")
    if on:
        _change(store, today, lambda record: record.update(finished=None))  # asked for, not new mail


def mark_filed_done(store: Store, settings: Settings, today: date, ids: list[str], *, folder: bool = False) -> list[str]:
    """Mark the filed emails the page showed done, and which that was. Each is looked at again: one that is on the list
    by now, or has something left to do, stays; and one that came after the page was drawn isn't among ``ids``. ``folder``: from a folder's list, however old they are."""
    if folder:
        gone = store.done_ids() | store.later_days().keys()
        may = closable(store, list(store.get_emails([one for one in ids if one not in gone]).values()))
    else:
        may = set(came_in(store, services.digest_now(store, settings, today, whole=True))["closable"])
    marked = [one for one in dict.fromkeys(ids) if one in may]
    for one in marked:
        store.set_done(one, True)
    if marked:
        _change(store, today, lambda record: record["filed"].extend(one for one in marked if one not in record["filed"]))
    return marked


def undo_filed(store: Store, today: date, ids: list[str] | None = None) -> list[str]:
    """Put back the filed emails marked done together today: these ``ids`` of them, or all; or, from a page still open
    since the day before, those of that day. Which were put back; ``Invalid`` when none could be."""
    done, record = store.done_ids(), _record(store, today)
    marked = [*record["filed"], *record["before"]] if ids is not None else record["filed"] or record["before"]
    wanted = set(marked if ids is None else ids) & set(marked)
    back = [one for one in dict.fromkeys(marked) if one in wanted and one in done]
    for one in back:
        store.set_done(one, False)
    _change(store, today, lambda record: record.update({key: [one for one in record[key] if one not in wanted] for key in ("filed", "before")}))
    if not back:
        raise services.Invalid(notice="filed-gone")
    return back


# The day's record ------------------------------------------------------------------------------------------


def _record(store: Store, day: date, *, conn=None) -> dict[str, Any]:
    """What is kept for ``day``: ``seen``, the emails that were left at some time; ``finished``, those when the day was
    done (None until then); ``filed``, those marked done from the filed ones; ``before``, those of the day before, for an
    Undo pressed after midnight. A fresh one on another day."""
    try:
        kept = json.loads(store.get_state(STATE, conn=conn) or "{}")
    except ValueError:
        kept = {}
    if not isinstance(kept, dict) or kept.get("day") != day.isoformat():
        yesterday = isinstance(kept, dict) and kept.get("day") == (day - timedelta(days=1)).isoformat()
        kept = {"before": kept.get("filed")} if yesterday else {}
    return {"day": day.isoformat(), "seen": list(kept.get("seen") or []), "finished": kept.get("finished"), "filed": list(kept.get("filed") or []), "before": list(kept.get("before") or [])}


def _change(store: Store, day: date, change) -> dict[str, Any]:
    """The day's record with ``change`` made to it, written only when that changes anything: Today is drawn often."""
    record = _record(store, day)
    before = json.dumps(record)
    change(record)
    if json.dumps(record) == before:
        return record
    with store.transaction() as conn:  # read again: another window may have written it since
        record = _record(store, day, conn=conn)
        change(record)
        store.set_state(STATE, json.dumps(record), conn=conn)
    return record


def _seen(store: Store, day: date, left: list[str]) -> dict[str, Any]:
    def change(record: dict[str, Any]) -> None:
        known = set(record["seen"])
        record["seen"] += [one for one in left if one not in known]
        if not left:
            record["finished"] = list(record["seen"]) if record["seen"] else None
        elif record["finished"] is not None and set(left) & set(record["finished"]):
            record["finished"] = None  # one of those is back (Undo): the day goes on, and it isn't new

    try:
        return _change(store, day, change)
    except sqlite3.OperationalError:  # the disk is full, say: Today is shown all the same, and this is kept next time
        record = _record(store, day)
        change(record)
        return record


def _dealt_with(store: Store, gone: list[str]) -> tuple[int, int]:
    """Of the emails that left the list today, how many are put away and how many you dealt with: marked done, a task
    ticked, or a verdict or category given. One that left by itself (read again and filed elsewhere, or no longer
    here) is neither, and isn't counted."""
    if not gone:
        return 0, 0
    away, done = store.later_days(), store.done_ids()
    emails = store.get_emails([one for one in gone if one not in away and one not in done])
    corrected = {row["email_id"] for row in store.list_corrections()} if emails else set()
    dealt = sum(1 for one in gone if one in done and one not in away) + sum(
        1 for email in emails.values()
        if any(task.status == ActionStatus.DONE for task in email.actions) or {"fraud_cleared", "fraud_confirmed"} & set(email.flags) or email.id in corrected
    )
    return sum(1 for one in gone if one in away), dealt


# What comes next -------------------------------------------------------------------------------------------


def _what_next(store: Store, settings: Settings, today: date) -> tuple[int, list[str]]:
    """How many bills are past due, and the sentences of "Next": the first meeting of the next working day, and what
    there is to pay. Nothing is said of what isn't found: the calendar may not be connected."""
    from controller_inbox import bills

    said = []
    day = working_day(today + timedelta(days=1))
    # The user's own, and none that Outlook shows as free ("Payday"): that is a note, not a meeting to be at.
    meetings = [one for one in services.own_meetings(services.meetings_on(store, settings, day, day))
                if not one["cancelled"] and one.get("busy") != "free"]
    if meetings:
        # One that goes on from the day before has begun already, as an all-day one has.
        first = min(meetings, key=lambda one: (one["all_day"] or one["start"][:10] < day.isoformat(), one["start"]))
        when = "tomorrow" if day == today + timedelta(days=1) else f"on {day:%A}"
        start = parse_stamp(first["start"])
        at = "" if first["all_day"] or start is None or first["start"][:10] < day.isoformat() else f" at {clock_time(start)}"
        said.append(f"First meeting {when}: {first['subject']}{at}." + (f" {first['caution']}" if first["caution"] else ""))
    late = 0
    for group in bills.board(store, settings, today)["groups"]:
        if group["key"] not in ("overdue", "this_week", "next_week") or not group["owed"]:
            continue
        when = {"overdue": "past due", "this_week": "to pay this week", "next_week": "to pay next week"}[group["key"]]
        late = group["owed"] if group["key"] == "overdue" else late
        amounts = " and ".join(group["totals"])
        said.append(f"Bills {when}: {amounts} in {_count(group['owed'], 'bill')}." if amounts else f"Bills {when}: {_count(group['owed'], 'bill')}, no amount read.")
    return late, said


def _are(n: int) -> str:
    return "is" if n == 1 else "are"


def _count(n: int, what: str) -> str:
    return f"{n} {what}{'' if n == 1 else 's'}"
