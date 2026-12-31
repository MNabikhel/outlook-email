"""What the classic pages (web.py) and the workspace (web_api.py) both do when a button is pressed.

Each change returns the key of the notice that says what happened (``web_common.NOTICES``); the classic routes
redirect with it and the workspace answers with its text. Something that isn't there raises ``Missing``, and a
change that can't be made raises ``Invalid`` (with a notice key, or a message of its own), which each view turns
into its own reply.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from collections.abc import Callable
from datetime import date, datetime
from functools import wraps
from typing import Any, TypeVar

from controller_inbox import cost_codes, fraud, memo, now_apart, sort_again, vision
from controller_inbox.actions import held_words, local_today, MARKED_LABEL, marked_fraud
from controller_inbox.classify import month_end
from controller_inbox.clock import day_words, format_when
from controller_inbox.config import Settings
from controller_inbox.digest import build_digest, coming_up, markdown_to_show
from controller_inbox.invoices import WHOLE_EMAIL
from controller_inbox.models import IMPORTANCE_LABELS, ActionStatus, DocumentType, EmailRecord
from controller_inbox.profile import is_finance
from controller_inbox.store import Store

log = logging.getLogger(__name__)

TASK_STATUSES = {"open", "done"}
CODING_STATUSES = {"review", "suggested", "unmatched", "confirmed", "all"}


class Missing(LookupError):
    """The email or task isn't stored (any more)."""


class Invalid(ValueError):
    """The change can't be made. The message is the reason, and ``notice`` the key of the notice that says why on the
    page the person goes back to; one of them may be missing."""

    def __init__(self, message: str = "", *, notice: str = "") -> None:
        super().__init__(message)
        self.notice = notice


# The board -------------------------------------------------------------------------------------------------


def board_day(store: Store, settings: Settings, now: datetime | None = None, *, sample: bool | None = None) -> date:
    """The day every view and every digest calls today: ``now``'s in this time zone (the clock's when none is given),
    or the sample's own day while only the sample mailbox is loaded, whose tasks would otherwise all be overdue.
    ``sample``: whether it is, when already known."""
    from controller_inbox.cli import DEMO_NOW

    return local_today(settings.tz, DEMO_NOW if (store.only_sample() if sample is None else sample) else now)


def today_fields(as_of: date, *, sample: bool) -> dict:
    """The date line both views head their pages with: today (the sample's day while only the sample is loaded),
    in words, and how long until the month closes."""
    close = month_end(as_of)
    return {
        "today": as_of.isoformat(),
        "today_long": f"{as_of.strftime('%A')}, {as_of.strftime('%B')} {as_of.day}, {as_of.year}",
        "days_to_close": (close - as_of).days,
        "close_date": close.isoformat(),
        "close_label": day_words(close.isoformat(), as_of),
        "is_sample": sample,
    }


def meetings_on(store: Store, settings: Settings, first: date, last: date) -> list[dict]:
    """The meetings between two days, as the calendar shows them."""
    from controller_inbox import calendar_events, outlook_sync

    start, end = calendar_events.utc_range(first, last, settings.tz)
    # Outlook's meetings only while it is connected with the calendar on: a sync still running at Disconnect may
    # have written some after they were cleared.
    meetings = calendar_events.with_cautions(store, store.meetings_between(start, end, outlook=outlook_sync.calendar_on(store)))
    return [calendar_events.shown(meeting, settings.tz) for meeting in meetings if _meeting_overlaps(meeting, first, last)]


def own_meetings(meetings: list[dict]) -> list[dict]:
    """Those (as ``meetings_on`` gives them) that are the user's: not on a calendar shared with them."""
    return [meeting for meeting in meetings if not (meeting.get("source") == "outlook" and meeting.get("calendar"))]


def _meeting_overlaps(meeting: dict, first: date, last: date) -> bool:
    """All-day meetings are kept by date: they overlap the days, whatever the time zone."""
    if not meeting["all_day"]:
        return True
    return meeting["start"][:10] <= last.isoformat() and meeting["end"][:10] > first.isoformat()


def not_read(store: Store, settings: Settings) -> list[dict]:
    """Mail CloseDesk knows it couldn't read, for Today in both views: the messages in Outlook that couldn't be copied,
    each named so it can be opened there, the dropped files that couldn't be read (until OK), and why Microsoft 365
    couldn't be read. Each goes once it is read."""
    from controller_inbox import outlook_sync, pipeline, unread_files
    from controller_inbox.overnight import GRAPH_NOTE_KEY

    found = []
    lacked, gaps = outlook_sync.gaps_said(store), outlook_sync.gaps(store)
    folders = [gap for gap in gaps if not gap["mail"]]
    if folders:
        title = f"The folder {folders[0]['name']} in Outlook couldn't be read" if len(folders) == 1 else f"{len(folders)} folders in Outlook couldn't be read"
        found.append({"title": title, "text": lacked, "items": [{"title": gap["name"], "text": gap["error"]} for gap in folders[:MOST_NOT_READ]]})
    rows = outlook_sync.missing(store)
    if rows:
        one = len(rows) == 1
        items = [{"title": outlook_sync.missing_name(row, settings), "text": row["error"]} for row in rows[:MOST_NOT_READ]]
        more = f" The first {MOST_NOT_READ} of {len(rows)} are listed." if len(rows) > MOST_NOT_READ else ""
        found.append(
            {
                "title": "An email in Outlook couldn't be read" if one else f"{len(rows)} emails in Outlook couldn't be read",
                "text": f"{'It isn' if one else 'They aren'}'t in CloseDesk: open {'it' if one else 'them'} in Outlook. Each sync tries again.{more}{f' {lacked}' if lacked and not folders else ''}",
                "items": items,
            }
        )
    if files := unread_files.view(store, settings):
        found.append(files)
    rows = pipeline.mailbox_not_read(store) if settings.graph_configured else []
    if rows:
        one = len(rows) == 1
        more = f" The newest {MOST_NOT_READ} are listed." if len(rows) > MOST_NOT_READ else ""
        # One of which another copy is here may be that email again, or a copier's next scan with a file of its own.
        here = "It may bring a file that isn't in CloseDesk" if one else "They aren't in CloseDesk, or may bring a file that isn't"
        gone = here if any(row.get("scan") for row in rows) else f"{'It isn' if one else 'They aren'}'t in CloseDesk"
        found.append(
            {
                "title": "An email in Microsoft 365 couldn't be read" if one else f"{len(rows)} emails in Microsoft 365 couldn't be read",
                "text": f"{gone}: open {'it' if one else 'them'} in Outlook. CloseDesk tries again a few times.{more}",
                "items": [{"title": f"\"{row['subject']}\" (received {format_when(row['received'], settings.tz)})", "text": ""} for row in rows[::-1][:MOST_NOT_READ]],
            }
        )
    note = store.get_state(GRAPH_NOTE_KEY) if settings.graph_configured else ""
    if note:
        found.append({"title": "Microsoft 365 mail wasn't read", "text": note, "items": []})
    return found


MOST_NOT_READ = 10


def digest_now(store: Store, settings: Settings, as_of: date, *, whole: bool = False, wait: bool = True) -> dict:
    """Today's digest as of ``as_of``, built fresh and not saved: the chat's focus list, and (``whole``: all of it, with
    where the mail that came in went) the Today pages'. ``wait``: False for the Today page, which
    doesn't wait for a check of the statements already under way (statements.refresh)."""
    from controller_inbox import on_hold, statements

    statements.refresh(store, settings, wait=wait)
    on_hold.refresh(store, settings)
    return build_digest(
        store,
        as_of=as_of,
        generated_at=datetime.now(settings.tz),
        tz=settings.tz,
        lookback_days=settings.digest_lookback_days,
        save=False,
        finance=is_finance(settings, store),
        whole=whole,
    )


def digest_view(store: Store, as_of: date, wanted: str = "") -> dict:
    """A saved digest: the one for ``wanted`` (a date), else today's, else the latest up to today (one of a day to come is
    left from a clock that was ahead; it is shown first only when there is no other). With the dates of the last
    30 saved, and the one just newer and older than it to step to (of all of them, however old it is).
    Raises ``Missing`` when there is none saved for ``wanted``."""
    row = store.get_digest(wanted) if wanted else store.get_digest(as_of.isoformat())
    if not wanted and row is None:
        before = store.digests_beside(as_of.isoformat())[0]
        row = store.get_digest(before) if before else store.latest_digest()
    if wanted and row is None:
        raise Missing(f"No digest saved for {wanted}")
    payload = None
    if row and row.get("payload"):
        payload = json.loads(row["payload"]) if isinstance(row["payload"], str) else row["payload"]
        if isinstance(payload, dict):
            _give_focus_rows_their_importance(store, payload)
            _say_which_are_held(store, payload)
            _say_which_to_check(store, payload)
            payload["coming_up"] = coming_up(payload)
            row = {**row, "markdown": markdown_to_show(row, payload)}
    saved = store.list_digests(limit=30)
    current = row["period_date"] if row else ""
    older, newer = store.digests_beside(current) if current else ("", "")
    return {
        "row": row,
        "payload": payload,
        "saved": saved,
        "dates": [item["period_date"] for item in saved],
        "current": current,
        "newer": newer,
        "older": older,
    }


def write_digest(store: Store, settings: Settings, as_of: date, now: datetime) -> None:
    """Write the digest of ``as_of`` again as things are now, and its files with it."""
    from controller_inbox.cli import make_digest
    from controller_inbox.digest import write_digest_files

    write_digest_files(make_digest(store, settings, as_of=as_of, now=now), settings.digest_dir, as_of.isoformat())


def refresh_digest(store: Store, settings: Settings) -> None:
    """Today's digest, when one is saved, written again after the user reported, cleared or corrected mail: its
    headline, "Do not process" box and "Invoices to enter" say what is held now, on screen and printed."""
    day = board_day(store, settings)
    if not store.get_digest(day.isoformat()):
        return
    try:
        write_digest(store, settings, day, datetime.now(settings.tz))
    except Exception:  # the verdict is saved either way; Rebuild on the Digest page says what is wrong
        log.warning("Couldn't write today's digest again", exc_info=True)


def _give_focus_rows_their_importance(store: Store, payload: dict) -> None:
    """Each focus row's email as it is now: whether it is held as possible payment fraud, so one reported as fraud
    since the digest was saved says "Held for fraud" and has the held edge, as on Today (and one cleared since its
    importance again); and, on a digest saved before its focus rows said their email's importance, that too, so each
    says it when the importance words are asked for and a Critical or High one has the edge of its importance. A row
    whose email is gone stays as it was saved."""
    rows = [row for row in payload.get("focus") or [] if isinstance(row, dict)]
    emails = store.get_emails([str(row.get("email_id") or "") for row in rows])
    for row in rows:
        email = emails.get(str(row.get("email_id") or ""))
        if email is None:
            continue
        if not row.get("importance"):
            row["importance"] = email.importance.value
            row["importance_label"] = IMPORTANCE_LABELS.get(email.importance, email.importance.value)
        row["locked"] = fraud.attachments_locked(email)
        row["said_fraud"] = "fraud_confirmed" in email.flags
        marked = row["locked"] and marked_fraud(email.flags)
        # Held since, or said to be fraud since: what it asked for then is not to be done, or not to be verified.
        if row["locked"] and (row.get("kind") != "fraud" or (marked and row.get("label") != MARKED_LABEL)):
            words = held_words(email.flags)
            row.update(kind="fraud", label=MARKED_LABEL if marked else "Verify by phone", title=words.title, summary=words.summary)
        elif not row["locked"] and "carries_held_mail" in email.flags and email.actions and row.get("title") not in {task.title for task in email.actions}:
            # It passes on one held since: what it asks for now is that call, and no figure from the held one.
            task = email.actions[0]
            row.update(label="Verify by phone", title=task.title, summary=email.summary, action_id=task.id, amount=None, amount_label="")


def _say_which_are_held(store: Store, payload: dict) -> None:
    """Whether each email of a digest is held as possible payment fraud, worked out from the email as it is now: one
    reported as fraud since the digest was saved is held on it too, as on every other page (and one cleared since is
    not), and a digest saved before its emails said so says it. Where it says an email's importance, a held one says
    "Held for fraud" instead. Every list of emails (the "Do not process" box, what came in, Invoices to enter, Cash to
    apply, Close / reconcile, and any added later): its tasks have no importance word. An email that is gone keeps
    what was saved."""
    new_mail = payload.get("new_mail")
    lists = [value for value in payload.values() if isinstance(value, list)]
    if isinstance(new_mail, dict):
        lists += [items for items in new_mail.values() if isinstance(items, list)]
    items = [item for items in lists for item in items if isinstance(item, dict) and item.get("importance_label")]
    emails = store.get_emails([str(item.get("email_id") or item.get("id") or "") for item in items])
    for item in items:
        email = emails.get(str(item.get("email_id") or item.get("id") or ""))
        if email is not None:
            held = fraud.attachments_locked(email)
            if held and not item.get("locked"):
                item["summary"] = email.summary
            item["locked"] = held
        else:
            item.setdefault("locked", False)
    # And the tasks listed by their day: of one held since, only the call to make is left, not what it asked for.
    for name in ("overdue_actions", "due_today", "due_this_week", "undated_actions"):
        cards = payload.get(name)
        if not isinstance(cards, list):
            continue
        theirs = store.get_emails([str(card.get("email_id") or "") for card in cards if isinstance(card, dict)])
        payload[name] = [
            card for card in cards
            if not isinstance(card, dict) or (email := theirs.get(str(card.get("email_id") or ""))) is None
            or not (fraud.attachments_locked(email) or "carries_held_mail" in email.flags)
            or card.get("title") in {task.title for task in email.actions}  # the call to make, as it is now
        ]
    # One held since isn't there to enter or to post cash from: it is listed with those not to process.
    alerts = payload.get("critical_alerts")
    if isinstance(alerts, list):
        listed = {str(item.get("id") or "") for item in alerts if isinstance(item, dict)}
        for name in ("invoices_to_enter", "cash_to_apply"):
            rows = payload.get(name)
            if not isinstance(rows, list):
                continue
            held = [item for item in rows if isinstance(item, dict) and item.get("locked")]
            payload[name] = [item for item in rows if item not in held]
            alerts += [item for item in held if str(item.get("id") or "") not in listed]
            listed |= {str(item.get("id") or "") for item in held}
        # One you said is fraud since has no call to wait for: the box says so.
        said = store.get_emails([str(item.get("id") or "") for item in alerts if isinstance(item, dict)])
        for item in alerts:
            if isinstance(item, dict) and (email := said.get(str(item.get("id") or ""))):
                item["marked_fraud"] = marked_fraud(email.flags)
                if item["marked_fraud"]:
                    item["summary"] = email.summary


def _say_which_to_check(store: Store, payload: dict) -> None:
    """Which emails and tasks of a digest have a payment caution now ("Check before paying"), wherever it lists them: a
    digest saved before it said so says it too. One whose email is gone keeps what was saved."""
    new_mail = payload.get("new_mail")
    lists = [value for value in [*payload.values(), *(new_mail.values() if isinstance(new_mail, dict) else ())] if isinstance(value, list)]
    rows = [(str(item.get("email_id") or item.get("id") or ""), item) for items in lists for item in items if isinstance(item, dict)]
    emails = store.get_emails([email_id for email_id, _item in rows])
    for email_id, item in rows:
        if email_id in emails:
            item["caution"] = fraud.doubted(emails[email_id])


def files_waiting(store: Store, settings: Settings, job: dict) -> int:
    """How many dropped files wait to be read; none while a run is reading them."""
    from controller_inbox.folder_mail import waiting_files

    return 0 if job["state"] == "running" else waiting_files(store, settings)


def mail_mark(store: Store, settings: Settings) -> str:
    """Changes with the mail, what was done with it, its cost codes and what waits in the drop folder: a classic list left open asks whether it is still
    as it was written (static/app.js: followDay)."""
    from controller_inbox.folder_mail import waiting_files

    return hashlib.sha256(repr([store.marker(), fraud.model_waits(store), coding_counts(store, settings), waiting_files(store, settings)]).encode()).hexdigest()[:12]


def coding_counts(store: Store, settings: Settings) -> dict:
    """How many invoices each list of AP coding has, and whether they all wait for the first codes in the workbook
    (``waiting``): then no page counts them as work to do. Not when the workbook couldn't be read, which says so."""
    counts = store.coding_counts()
    return {**counts, "waiting": not counts["suggested"] and cost_codes.without_codes(store, settings)}


def coding_rows(store: Store, settings: Settings, status: str, q: str = "", *, limit: int = 200, offset: int = 0) -> tuple[str, list[dict], int]:
    """The AP invoices the Coding page lists: (the status shown, an unknown one being "review"; up to ``limit`` of its
    rows after the first ``offset``; how many it has in all, which the page says when it doesn't show them all)."""
    cost_codes.refresh_if_changed(store, settings)
    status = status if status in CODING_STATUSES else "review"
    wanted = dict(status=None if status == "all" else status, q=q or None)
    return status, store.cost_codings(**wanted, limit=limit, offset=offset), store.count_cost_codings(**wanted)


# Changes ---------------------------------------------------------------------------------------------------


def bills_to_pay(store: Store, settings: Settings, email_id: str, today: date) -> int:
    """How many bills of this email Bills to pay lists."""
    from controller_inbox import bills

    if not store.bringing_invoices([email_id]):
        return 0
    return sum(1 for bill in bills.on_page(bills.board(store, settings, today, only={email_id})) if bill["id"] == email_id)


def bills_leaving(store: Store, settings: Settings, email_id: str, today: date) -> int:
    """How many bills are no longer to pay in Bills to pay once this email is marked done (``bills.leaving``)."""
    from controller_inbox import bills

    return bills.leaving(store, settings, email_id, today) if store.bringing_invoices([email_id]) else 0


def mark_done(store: Store, email_id: str, done: bool) -> int:
    """Mark an email done, or not done after all: one that was put away until later is again (``later.shown`` says until
    when). How many of its tasks that closed or opened with it. Undoing what is no longer so (a task on it was reopened
    since, in another tab) is refused: its other tasks stay ticked, so it can't be said to be undone."""
    if not store.has_email(email_id):
        raise Missing(email_id)
    if not done and not store.is_done(email_id):
        raise Invalid(notice="done-changed")
    return store.set_done(email_id, done)


T = TypeVar("T")

# What is said about a bill is worked out from the others of its email, or of its payment run, and then written: one
# change at a time, or two windows miss what the other just did.
BILLS_LOCK = threading.RLock()


def one_at_a_time(change: Callable[..., T]) -> Callable[..., T]:
    @wraps(change)
    def alone(*args: Any, **named: Any) -> T:
        with BILLS_LOCK:
            return change(*args, **named)

    return alone


@one_at_a_time
def keep_to_pay(store: Store, email_id: str) -> list[str]:
    """An email marked done brings a bill that is entered and not paid: it isn't done any more, so its bill is to pay
    again, and the tasks closed with it stay done, as when they are ticked one by one. Which tasks those are."""
    email = store.get_email(email_id)
    if email is None:
        raise Missing(email_id)
    if fraud.attachments_locked(email):
        raise Invalid(notice="bill-held")
    if not store.is_done(email_id) or not store.bringing_invoices([email_id]):
        raise Invalid(notice="done-changed")
    ticked = {task.id for task in email.actions if task.status == ActionStatus.DONE}
    store.set_done(email_id, False)
    closed = [task.id for task in store.get_email(email_id).actions if task.id in ticked and task.status != ActionStatus.DONE]
    for task in closed:
        store.finish_task(task)
    return closed


@one_at_a_time
def mark_bill(store: Store, settings: Settings, email_id: str, bill: str, mark: str, today: date) -> dict:
    """One bill of Bills to pay marked "done" or "not_bill" (a receipt, a quote, an invoice of our own), or put back
    (""). ``bill`` is which of the email's (its ``key``; "" when it has one).

    It closes that bill's own task and no other. The email is marked done with its last bill, once none is left to pay
    and one of them was marked done; an email with one bill is marked done with it, as from anywhere else. Not a bill
    says nothing about the sender: nothing is learnt from it. Putting one back opens its task again, and the email when
    it had been marked done with it; its other bills stay as they were marked."""
    from controller_inbox import bills

    if mark not in ("", *bills.MARKS):
        raise Invalid("A bill is to pay, done, or not a bill.")
    email = store.get_email(email_id)
    if email is None:
        raise Missing(email_id)
    if fraud.attachments_locked(email) and mark:
        raise Invalid(notice="bill-marked" if marked_fraud(email.flags) else "bill-held")
    found = {one.key: one for one in bills.of_email(store, settings, email, today)}
    bill = bill or (next(iter(found)) if len(found) == 1 else "")

    def close(key: str, how: str, at: str = "") -> int:
        return store.mark_bill(email_id, key, how, at=at, tasks=_tasks_to_enter(email, found[key], alone=len(found) == 1))

    marks = store.bill_marks([email_id]).get(email_id, {})
    if WHOLE_EMAIL in marks and WHOLE_EMAIL not in found:  # marked before its files were read as invoices
        store.unmark_bill(email_id, WHOLE_EMAIL)
        email = store.get_email(email_id) or email
        for key in found:
            if key not in marks:
                close(key, marks[WHOLE_EMAIL]["mark"])
        marks = store.bill_marks([email_id]).get(email_id, {})
    if bill not in found and not (bill in marks and not mark):
        raise Invalid(notice="bill-changed")  # its files were read again since the page was opened
    others = [key for key in found if key != bill]
    if not mark:
        tasks = 0
        if at := store.done_day(email_id):
            tasks = store.set_done(email_id, False)
            email = store.get_email(email_id) or email
            for key in others:
                if key not in marks:
                    close(key, "done", at)  # marked done with the email: only this one is to pay again
        tasks += store.unmark_bill(email_id, bill)
        _settle_pay_app(store, settings, email_id)
        return {"mark": "", "email_done": False, "tasks": tasks, "left": 0}
    left = [key for key in others if key not in marks]
    finished = not left and (mark == "done" or any(marks[key]["mark"] == "done" for key in others))
    tasks = close(bill, mark) if left or mark == "not_bill" else 0
    if finished:
        if mark == "done":
            store.unmark_bill(email_id, bill)  # done with its email, and put back with it
        tasks += store.set_done(email_id, True)
    if mark == "not_bill":
        _settle_pay_app(store, settings, email_id)
    return {"mark": mark, "email_done": finished, "tasks": tasks, "left": len(left)}


def put_bill_back(store: Store, settings: Settings, email_id: str, bill: str, today: date) -> dict:
    """Put back on a list of bills marked done: the bill is to pay again, so each other copy of it that is still done, and
    would keep it out of the total, is put back too. ``with``: which those were, for Undo. The Undo of one Done puts back
    that one alone (``mark_bill``)."""
    from controller_inbox import bills

    said = mark_bill(store, settings, email_id, bill, "", today)
    back: list[dict[str, str]] = []
    while len(back) < 50:
        rows = [one for group in bills.board(store, settings, today)["groups"] for one in group["bills"] if one["id"] == email_id and bill in ("", one["key"])]
        copy = next((one["done_copy"] for one in rows if one["done_copy"]), None)
        if copy is None or (one := {"id": copy[0], "bill": copy[1]}) in back:
            break
        said["tasks"] += mark_bill(store, settings, copy[0], copy[1], "", today)["tasks"]
        back.append(one)
    return {**said, "with": back}


def _settle_pay_app(store: Store, settings: Settings, email_id: str) -> None:
    """A pay app that is no bill replaces none, and none is compared with it: the tasks of the others say so."""
    from controller_inbox import payapp

    if (email := store.get_email(email_id)) is not None and any(att.extracted_fields.pay_app for att in email.attachments):
        payapp.settle(store, settings, email)


def _asked_in(store: Store, settings: Settings, today: date, note_id: str) -> dict | None:
    """What a colleague's email asks about paying, as Bills to pay has it."""
    from controller_inbox import bills

    return next((one for one in bills.board(store, settings, today)["asks"] if one["id"] == note_id), None)


@one_at_a_time
def mark_paying(
    store: Store, settings: Settings, email_id: str, bill: str, state: str, today: date,
    *, who: str = "", day: str = "", reason: str = "", note_id: str = "",
) -> str:
    """What the user says about paying one bill (pay_word.py): "hold" it, "lifted", "ok" for an OK that ``who`` gave them
    on ``day`` (by phone, say), or "undo" the last of these. With ``note_id``, a colleague's email that asks to hold a
    bill without saying which: "hold" puts it on this one (or, with "all" for ``bill``, on each it may be about), in the colleague's words, and "not" says it is about none of
    them. It moves no money, closes no task, and lifts no warning. The key of the notice that says what was done."""
    from controller_inbox import bills, on_hold, pay_word

    if state not in pay_word.STATES:
        raise Invalid("A bill is put on hold, taken off hold, or given an OK.")
    who, reason = " ".join(who.split())[:80], " ".join(reason.split())[:200]
    if state == "undo":  # "all": the holds taken from a colleague's email, whose id ``email_id`` then is
        dropped = store.drop_note_holds(email_id) if bill == "all" else store.drop_pay_mark([(email_id, bill)])
        on_hold.refresh(store, settings, today)
        return "bill-undone" if dropped else "bill-nothing"
    email = store.get_email(note_id if note_id and bill == "all" else email_id)
    if email is None:
        raise Missing(email_id)
    if fraud.attachments_locked(email):
        raise Invalid(notice="bill-marked" if marked_fraud(email.flags) else "bill-held")
    if state == "hold" and note_id and bill == "all":  # every bill the colleague's email may be about
        ask = _asked_in(store, settings, today, note_id)
        if ask is None or not ask["all"] or ask["unread"]:
            raise Invalid(notice="bill-asked")
        for one in ask["all"]:
            store.add_pay_mark(one["id"], one["key"], "hold", who=email.sender_name or email.sender_email, address=email.sender_email.lower(), said_on=ask["day"], reason=ask["words"][:300], note_id=note_id)
        on_hold.refresh(store, settings, today)
        return "bill-all-on-hold"
    if state == "not":
        store.add_pay_mark(email_id, "", "not", note_id=email_id)
        on_hold.refresh(store, settings, today)
        return "bill-none"
    found = [one.key for one in bills.of_email(store, settings, email, today)]
    bill = bill or (found[0] if len(found) == 1 else "")
    if bill not in found:
        raise Invalid(notice="bill-changed")
    said_on, address = today.isoformat(), ""
    if note_id:
        ask = _asked_in(store, settings, today, note_id)
        note = store.get_email(note_id)
        if state != "hold" or ask is None or ask["unread"] or note is None:  # words that couldn't be read hold nothing
            raise Invalid(notice="bill-asked")
        who, address, reason, said_on = note.sender_name or note.sender_email, note.sender_email.lower(), ask["words"][:300], ask["day"]
    elif state == "ok":
        if not who:
            raise Invalid(notice="bill-who")
        try:
            said_on = (date.fromisoformat(day) if day else today).isoformat()
        except ValueError:
            raise Invalid(notice="bill-day") from None
        if said_on > today.isoformat():
            raise Invalid(notice="bill-day")
    else:
        who = ""
    store.add_pay_mark(email_id, bill, state, who=who, address=address, said_on=said_on, reason=reason, note_id=note_id)
    on_hold.refresh(store, settings, today)
    return {"hold": "bill-on-hold", "lifted": "bill-lifted", "ok": "bill-ok"}[state]


def _tasks_to_enter(email: EmailRecord, invoice, *, alone: bool, done_too: bool = False) -> list[str]:
    """The email's tasks to enter one of its invoices. One written before a task said which invoice it is for, or by
    the local model, is known by the invoice's number, or by what it asks when the email has only one."""
    def its(task) -> bool:
        if task.bill:
            return task.bill == invoice.key
        if task.source == "invoice" and alone:
            return True
        if task.source not in ("invoice", "bionic"):
            return False
        named = bool(invoice.number) and re.search(rf"(?<![\w-]){re.escape(invoice.number)}(?![\w-])", task.title, re.I) is not None
        asks = now_apart.ASKS_TO_ENTER.search(task.title) is not None
        return asks and (named or (alone and re.search(r"(?i)\b(?:invoice|bill)\b", task.title) is not None))

    return [task.id for task in email.actions if (done_too or task.status != ActionStatus.DONE) and its(task)]


def clear_old_bills(store: Store, settings: Settings, today: date) -> list[dict[str, str]]:
    """Mark done the bills due too long ago to be still owed (``bills.OLD_DAYS``), as the Bills page offers. Which
    they were, so Undo can put them back; another bill of the same email that isn't old stays, and so does one you put
    away until later: you want to see that one again."""
    from controller_inbox import bills

    old = [bill for group in bills.board(store, settings, today)["groups"] if group["key"] == "old" for bill in group["bills"] if not bill["later"]]
    for bill in old:
        mark_bill(store, settings, bill["id"], bill["key"], "done", today)
    return [{"id": bill["id"], "bill": bill["key"]} for bill in old]


# The long past due bills the classic page marked done today, kept for its Undo (the workspace keeps its own).
OLD_CLEARED = "old_bills_cleared"


def old_bills_cleared(store: Store, today: date) -> list[dict[str, str]]:
    """Those of them that are still done as they were marked then: one you have put back or marked otherwise since is left
    as it is, also when it was marked done again, by hand or by a payment run."""
    try:
        kept = json.loads(store.get_state(OLD_CLEARED) or "{}")
    except ValueError:
        return []
    if kept.get("day") != today.isoformat():
        return []
    since = _done_since(store, kept["bills"])
    return [one for one, at in zip(kept["bills"], since) if at and one.get("at", at) == at]


def _done_since(store: Store, marked: list[dict[str, str]]) -> list[str]:
    """When each of these bills was marked done, by itself or with its email; "" for one that isn't."""
    marks = store.bill_marks([one["id"] for one in marked])
    out = []
    for one in marked:
        mark = marks.get(one["id"], {}).get(one["bill"])
        out.append(store.done_day(one["id"]) if mark is None else mark["at"] if mark["mark"] == "done" else "")
    return out


def keep_old_bills(store: Store, marked: list[dict[str, str]], today: date) -> None:
    marked = [{**one, "at": at} for one, at in zip(marked, _done_since(store, marked)) if at]
    before = [one for one in old_bills_cleared(store, today) if (one["id"], one["bill"]) not in {(new["id"], new["bill"]) for new in marked}]
    store.set_state(OLD_CLEARED, json.dumps({"day": today.isoformat(), "bills": [*before, *marked]}))


def undo_old_bills(store: Store, settings: Settings, today: date) -> int:
    """Put back what was marked done with the old bills today. How many."""
    marked = old_bills_cleared(store, today)
    restore_bills(store, settings, marked, today)
    store.set_state(OLD_CLEARED, "")
    return len(marked)


def restore_bills(store: Store, settings: Settings, marked: list, today: date) -> None:
    """Undo of ``clear_old_bills``: put back the bills it marked done, as far as they are still here."""
    for one in reversed(marked):
        one = one if isinstance(one, dict) else {"id": one}
        try:
            mark_bill(store, settings, str(one.get("id") or ""), str(one.get("bill") or ""), "", today)
        except (Missing, Invalid):
            continue


def _keep_other_bills_done(store: Store, settings: Settings, action_id: str, today: date) -> tuple[str, str] | None:
    """Before a task closed with one bill of a done email is put back: the other bills were done with the email, and
    stay done when it isn't any more. The email and bill the task was closed with, when it was."""
    from controller_inbox import bills

    marked = store.marked_bill_of(action_id)
    if marked is None or not store.is_done(marked[0]) or (email := store.get_email(marked[0])) is None:
        return marked
    found = bills.of_email(store, settings, email, today)
    for invoice in found:
        if invoice.key != marked[1]:
            tasks = _tasks_to_enter(email, invoice, alone=len(found) == 1, done_too=True)
            store.mark_done_with_email(email.id, invoice.key, [task for task in tasks if task != action_id])
    return marked


def focus_copies(store: Store, settings: Settings, today: date, rows: list[dict]) -> dict[str, dict[str, str]]:
    """``bills.copies`` of the tasks on Today's rows."""
    from controller_inbox import bills

    shown = {row["email_id"] for row in rows if row.get("action_id")}
    emails = store.get_emails(list(shown & bills.copy_emails(store, settings, today))) if shown else {}
    return bills.copies(store, settings, today, [action for email in emails.values() for action in email.actions])


def set_task_status(store: Store, settings: Settings, action_id: str, status: str, today: date, *, undo: bool = False) -> dict:
    """Tick a task off ("done") or put it back ("open"). The email is marked done with its last task, unless it is held
    as possible payment fraud (and you haven't said it is) or brings a bill that is still to pay; putting the task back puts the email back. What
    ticking it did: how many of the email's tasks are ``left``, whether the email was ``closed``, and why not when it was
    the last (``held``, or ``bill``: it stays in Bills to pay). ``waits``: the day a task put back is open again (a date)
    when its email is put away until later; until then it waits with it, in neither list. ``undo``: this takes back
    putting it back, so an email that was done is done again, also one with a bill (the user had said it was)."""
    if status not in TASK_STATUSES:
        raise Invalid("A task is either open or done.")
    if status == "open":
        marked = _keep_other_bills_done(store, settings, action_id, today)
        if not store.reopen_task(action_id):
            raise Missing(action_id)
        if marked:
            _settle_pay_app(store, settings, marked[0])  # one that was "not a bill" is one again
        return {"waits": store.later_day_of_task(action_id)}
    if undo and (email_id := store.undo_reopen(action_id)):
        return {"email_id": email_id, "left": 0, "held": False, "bill": False, "closed": True}
    did = store.finish_task(action_id)
    if did is None:
        raise Missing(action_id)
    if did["bill"] and (did["left"] or did["held"] or not bills_to_pay(store, settings, did["email_id"], today)):
        did["bill"] = False
        did["closed"] = store.close_ticked(did["email_id"], action_id)  # a reply about an invoice, say: no bill itself
    return did


def _recheck_behind(store: Store, settings: Settings, job, now) -> str:
    """Finish checking a sender's or domain's mail again (``fraud.finish_rechecks``) in the background: a domain with
    thousands of emails takes minutes. On the pages' own job, so its progress shows; beside it while a run is going, as
    what the user said shouldn't wait for that. "-going", the end of the notice that says so."""
    def work(progress) -> dict:
        fraud.finish_rechecks(store, settings, now=now, on_progress=lambda i, n, whose: progress("rechecking", i, n, whose))
        refresh_digest(store, settings)
        return {"kind": "recheck", "message": "The mail was checked for fraud again."}

    def alone() -> None:
        try:
            work(lambda *_: None)
        except Exception:  # kept in the database: the next run finishes it
            log.warning("Checking mail for fraud again stopped; the next run carries on", exc_info=True)

    if not job.start(work, about={"kind": "recheck"}):
        threading.Thread(target=alone, daemon=True).start()
    return "-going"


def held_from(store: Store, scope: str, who: str, *, but: str = "") -> bool:
    """Whether mail other than ``but`` is held from the sender (``scope`` "sender") or from the domain or one under it
    ("domain"): trusting them, or taking a report of them back, can let it go."""
    who = who.strip().lower().lstrip("@").strip(".")
    if not who:
        return False
    for email_id, sender in _held_senders(store):
        if email_id != but and (sender == who if scope == "sender" else fraud.same_or_under(fraud.domain_of(sender), who)):
            return True
    return False


def _held_senders(store: Store) -> tuple[tuple[str, str], ...]:
    """The id and the sender's address of every held email, however old. Kept until the mail changes: each email opened asks
    twice, and held mail is read whole for it."""

    def read() -> tuple[tuple[str, str], ...]:
        return tuple((email.id, (email.sender_email or "").lower()) for email in store.list_emails(held=True, limit=-1))

    mail = store.bills_word()[1]
    return _HELD_SENDERS.get_or((str(store.path), mail), read) if mail else read()


_HELD_SENDERS = memo.LRU(2)


def held_with(store: Store, email) -> dict[str, bool]:
    """For an email's Trust buttons: whether other mail is held from its sender, or from their domain."""
    sender = (email.sender_email or "").lower()
    return {"sender": held_from(store, "sender", sender, but=email.id), "domain": held_from(store, "domain", fraud.domain_of(sender), but=email.id)}


def _not_asked(asked: bool | None) -> None:
    """``asked`` False: no question was answered. The page asked none, as nothing was held as far as it showed, or the
    request says nothing of one. The pages and their API give True or False; None is for CloseDesk's own calls."""
    if asked is False:
        raise Invalid("Nothing was changed: mail this would let go is held as possible payment fraud. It was held since this page was "
                      "loaded, or the page didn't ask. Look at it again, check by phone, then answer.", notice="fraud-held-now")


def trust_domain(store: Store, settings: Settings, domain: str, verdict: str, *, note: str = "", now=None, job=None, asked: bool | None = None) -> str:
    """Trust ("safe") or report ("fraud") a domain, or take it off the list (""). "-going" when its mail is still being
    checked again in the background, which needs the pages' ``job``; "" when that is done. ``asked``: whether the page
    asked about held mail first (None: not said)."""
    if verdict != "fraud" and held_from(store, "domain", domain):
        reported = any(row["kind"] == "domain" and row["verdict"] == "fraud" and row["value"] == domain.strip().lower() for row in store.trust_entries())
        if verdict or reported:
            _not_asked(asked)
    fraud.set_domain_trust(store, settings, domain, verdict=verdict or "safe", note=note, remove=not verdict, now=now, wait=job is None)
    return _rechecked(store, settings, job, now)


def forget_sender(store: Store, settings: Settings, sender: str, *, now=None, job=None, asked: bool | None = None) -> str:
    """Take a sender off the list; answers as ``trust_domain`` does."""
    reported = any(row["kind"] == "sender" and row["verdict"] == "fraud" and row["value"] == sender.strip().lower() for row in store.trust_entries())
    if reported and held_from(store, "sender", sender):
        _not_asked(asked)
    fraud.remove_sender_trust(store, settings, sender, now=now, wait=job is None)
    return _rechecked(store, settings, job, now)


def remove_trust(store: Store, settings: Settings, kind: str, value: str, *, now=None, job=None, asked: bool | None = None) -> tuple[str, str]:
    """A name taken off the Fraud check lists: what ``trust_domain`` answers, and the word its Undo asks with."""
    value = value.strip().lower() if kind == "sender" else value.strip().lower().lstrip("@").strip(".")
    row = next((row for row in store.trust_entries() if row["kind"] == kind and row["value"] == value), None)
    if kind == "domain":
        going = trust_domain(store, settings, value, "", now=now, job=job, asked=asked)
    else:
        going = forget_sender(store, settings, value, now=now, job=job, asked=asked)
    return going, store.keep_for_undo("trust", row) if row else ""


def restore_trust(store: Store, settings: Settings, token: str, *, now=None, job=None, asked: bool | None = None) -> str:
    """Undo of ``remove_trust``. Putting trust back can let held mail go as adding it does, so it is asked first the
    same way."""
    row = store.kept_for_undo("trust", token)
    if row is None:
        raise Invalid(notice="undo-gone")
    if any(other["kind"] == row["kind"] and other["value"] == row["value"] for other in store.trust_entries()):
        raise Invalid(notice="trust-there")
    if row["verdict"] != "fraud" and held_from(store, row["kind"], row["value"]):
        _not_asked(asked)
    fraud.restore_trust(store, settings, row, now=now, wait=job is None)
    store.undone(token)
    return _rechecked(store, settings, job, now)


def _rechecked(store: Store, settings: Settings, job, now) -> str:
    refresh_digest(store, settings)
    return _recheck_behind(store, settings, job, now) if job is not None and fraud.rechecks_waiting(store) else ""


def fraud_verdict(store: Store, settings: Settings, email_id: str, choice: str, note: str = "", *, now=None, job=None, asked: bool | None = None) -> str:
    """Record the user's fraud verdict. ``choice`` is the button's value: "safe" or "fraud", with a scope after a
    colon ("safe:domain"); the email alone without one. ``job``: the pages' background job, where much mail to check
    again is gone through (``_recheck_behind``); without it, that is done before this returns."""
    verdict, _, scope = choice.partition(":")
    if asked is False and verdict == "safe" and scope in ("", "email", "sender", "domain") and (email := store.get_email(email_id)) is not None:
        if fraud.attachments_locked(email) or held_with(store, email).get(scope):
            _not_asked(asked)
    try:
        fraud.record_fraud_verdict(store, settings, email_id, verdict=verdict, scope=scope or "email", note=note, now=now, wait=job is None)
    except KeyError:
        raise Missing(email_id) from None
    except ValueError as exc:
        raise Invalid(notice="fraud-freemail" if "free email" in str(exc) else "fraud-invalid") from None
    going = _rechecked(store, settings, job, now)
    return ("fraud-safe" if verdict == "safe" else "fraud-reported") + going


def correct_category(store: Store, settings: Settings, email_id: str, category: str, reason: str, *, now=None, release: bool = False) -> str:
    """``release``: the page's button said that saving this also marks a held email Not fraud. Without it, a correction
    that would let one go is refused."""
    from controller_inbox.learn import record_correction

    before = store.get_email(email_id)
    held = before is not None and fraud.attachments_locked(before)
    known = {kind.value for kind in DocumentType}
    if held and not release and category in known - {DocumentType.PAYMENT_INSTRUCTION_CHANGE.value}:
        raise Invalid(notice="correct-marked" if marked_fraud(before.flags) else "correct-held")
    try:
        record_correction(store, settings, email_id=email_id, corrected_category=category, reason=reason, now=now)
    except KeyError:
        raise Missing(email_id) from None
    except ValueError as exc:
        # A category that isn't one is no slip of the person's: the pages offer the ones there are.
        raise Invalid(str(exc), notice="correct-why" if category in known else "") from None
    refresh_digest(store, settings)
    after = store.get_email(email_id) if held else None
    return "corrected-safe" if after is not None and not fraud.attachments_locked(after) else "corrected"


def forget_lesson(store: Store, settings: Settings, correction_id: str, *, asked: bool | None = None) -> str:
    """Take back what a correction teaches: what to say about it. ``asked``: whether the page asked about held mail
    first (None: not said)."""
    from controller_inbox.learn import forget, frees

    row = store.correction(correction_id)
    if row is not None and frees(store, row):
        _not_asked(asked)
    try:
        count = forget(store, settings, correction_id)
    except KeyError:
        raise Missing(correction_id) from None
    refresh_digest(store, settings)
    said = "Forgotten. The email you corrected stays as you filed it, and new mail no longer follows it."
    return f"{said} {count} email{'' if count == 1 else 's'} it had filed {'was' if count == 1 else 'were'} filed again." if count else said


def code_invoice(store: Store, settings: Settings, email_id: str, codes: list[str] | None = None, *, shown: list[str] | None = None) -> str:
    """Confirm the suggested cost code (``codes`` None; ``shown``: the codes the page suggested), or change it to
    ``codes`` and confirm that."""
    email = store.get_email(email_id)
    if email is None:
        raise Missing(email_id)
    # A page opened before it was held still has the buttons: a code confirmed then would stay, and be suggested
    # for the vendor's next invoice. Held since the page was drawn: nothing is coded until that is checked.
    if fraud.attachments_locked(email) and marked_fraud(email.flags):
        raise Invalid(notice="bill-marked")
    if fraud.attachments_locked(email) or "carries_held_mail" in email.flags:
        raise Invalid(notice="coding-held")
    current = store.cost_coding(email_id)
    if current is None:  # filed otherwise since the page was drawn
        raise Invalid(notice="coding-gone")
    # "Confirm code" on a page left open since before the codes were confirmed: what was saved then stays.
    if codes is None and shown and current and current["status"] == "confirmed":
        if [cost_codes.code_key(code) for code in shown] != [cost_codes.code_key(item["code"]) for item in current["codes"]]:
            raise Invalid(notice="coding-already")
    try:
        if codes is None:
            cost_codes.confirm(store, settings, email_id, shown)
        else:
            cost_codes.revise(store, settings, email_id, codes)
    except ValueError as exc:
        ticked = any(code.strip() for code in codes or shown or [])
        why = "coding-nothing" if codes is None and not shown else "coding-unlisted" if ticked else "coding-none"
        raise Invalid(str(exc), notice=why) from None
    return "coding-confirmed" if codes is None else "coding-revised"


def coding_of(store: Store, email: EmailRecord) -> dict | None:
    """The email's cost coding, for its page. Codes confirmed before it was held as possible payment fraud, or passed
    one on, stay listed, without what they quote from the files."""
    coding = store.cost_coding(email.id)
    if coding is None or not fraud.says_held_words(store, email):
        return coding
    return {**coding, "codes": [{**item, "where": "", "evidence": ""} for item in coding["codes"]], "unlisted": []}


def findings(store: Store, email: EmailRecord, limit: int = 20) -> list[dict]:
    """What Ask CloseDesk noted while reading an email's files, for its page. None while it is held as possible payment
    fraud, or passes on one that is: the notes say what those files say (the account to pay, say)."""
    if fraud.says_held_words(store, email):
        return []
    return store.findings(email.id, limit=limit)


def clear_findings(store: Store, email_id: str) -> tuple[str, str]:
    """Forget the notes Ask CloseDesk kept on an email's files. What to say, and the word its Undo asks with."""
    if not store.has_email(email_id):
        raise Missing(email_id)
    return "findings-cleared", store.keep_for_undo("notes", (email_id, store.clear_findings(email_id)))


def restore_findings(store: Store, email_id: str, token: str) -> str:
    """Undo of ``clear_findings``."""
    if not store.has_email(email_id):
        raise Missing(email_id)
    kept = store.kept_for_undo("notes", token)
    if kept is None or kept[0] != email_id:
        raise Invalid(notice="undo-gone")
    store.restore_findings(kept[1])
    store.undone(token)
    return "findings-back"


# How long after new mail is read the month-end page is worked out, and what each vendor usually charges: the pages that
# reload just then go first.
MONTH_END_AFTER = 10.0
# And the vendor links of an open email, which are quicker and wanted sooner.
LINKS_AFTER = 1.0


def _month_end_later(store: Store, settings: Settings) -> None:
    from controller_inbox import month_end, usual, vendor_page

    links = threading.Timer(LINKS_AFTER, lambda: vendor_page.index(store, settings))  # the first email opened wants them
    links.daemon = True
    links.start()

    def ahead() -> None:
        month_end.ready(store, settings, board_day(store, settings))
        usual.ready(store, settings, board_day(store, settings))  # and what Bills to pay compares its bills with

    timer = threading.Timer(MONTH_END_AFTER, ahead)
    timer.daemon = True
    timer.start()


READ_AGAIN = 30.0  # between two tries while a run of the overnight schedule is on
READ_WAIT = 3600.0  # the longest the reading with a model that has just got ready waits for another to end


def start_processing(store: Store, settings: Settings, job) -> str:
    """Process new mail in the background: "processing", or "busy" ("busy-vision" while a scan is being read)
    when something is running already."""
    from controller_inbox.overnight import run_overnight

    def run(progress):
        result = run_overnight(
            store, settings, on_progress=progress, vision_minutes=vision.process_minutes(settings),
            should_stop=lambda: job.stopping, page_ahead=False,
        )
        _month_end_later(store, settings)  # the mail is in: nobody waits on the job for a page they haven't asked for
        return result

    if job.start(run):
        return "processing"
    return _busy(job)


def _busy(job) -> str:
    """The notice that says what is running, so that nothing else was started."""
    return "busy-vision" if (job.snapshot()["about"] or {}).get("kind") == "vision" else "busy"


def read_with_model(store: Store, settings: Settings, job) -> None:
    """The local model has just got ready (model_ready.py): the mail filed without it meanwhile is read with it, once
    what the page's background job is doing is done. Nothing is copied from Outlook for it."""
    from controller_inbox.overnight import RunBusy, run_overnight

    busy = [False]

    def run(progress):
        busy[0] = False
        try:
            return run_overnight(
                store, settings, on_progress=progress, vision_minutes=0, sync_graph=False, sync_outlook=False, start_outlook=False,
                should_stop=lambda: job.stopping, page_ahead=False,
            )
        except RunBusy as exc:  # the overnight schedule's run, which may be past its reading
            busy[0] = True
            return {"kind": "outlook", "quiet": True, "message": str(exc)}

    until = time.monotonic() + READ_WAIT
    while time.monotonic() < until:
        waited = False
        while job.snapshot()["state"] == "running" and time.monotonic() < until:
            waited = True
            time.sleep(1)
        done = job.snapshot()["result"] or {}
        if waited and not busy[0]:
            if job.stopping:
                return  # Stop: the person wants none of it now
            if done.get("model") and not done.get("model_note"):
                return  # that run read it with the model already, to its end
        if busy[0]:
            time.sleep(READ_AGAIN)
        if not store.counts()["waiting_on_bionic"]:
            return
        if job.start(run, about={"kind": "startup", "auto": True}):
            while job.snapshot()["state"] == "running" and time.monotonic() < until:
                time.sleep(1)
            if not busy[0]:
                return


def start_sorting(store: Store, settings: Settings, job) -> str:
    """Sort the stored mail again in the background (sort_again.py): "sorting", "sorted-already" when this version read
    it all, or "busy" ("busy-vision") when something is running already."""
    if not sort_again.waiting(store):
        return "sorted-already"
    started = job.start(
        lambda progress: sort_again.run(store, settings, on_progress=progress, should_stop=lambda: job.stopping), about={"kind": "sort"}
    )
    if started:
        return "sorting"
    return _busy(job)


def answer_sorting(store: Store, settings: Settings, job, answer: str) -> str:
    """Today's question whether to sort the mail again, answered "yes" or "no"; Settings' button says "yes"."""
    if answer == "yes":
        return start_sorting(store, settings, job)
    if answer != "no":
        raise Invalid("Sort the mail again, or not now.")
    sort_again.answered(store)
    return "sort-later"


def sort_offer(store: Store, job) -> dict | None:
    """What Today asks after an update, unless it is being done."""
    return None if job["state"] == "running" and (job["about"] or {}).get("kind") == "sort" else sort_again.offer(store)


# The steps that stop after what is being read now, and the notice that says so.
STOPS_AFTER = {"importing": "stopping-mail", "scans": "stopping-scans", "rereading": "stopping-files"}


def stop_processing(job) -> str:
    """Ask the running job to stop: "stopping" (reading scans stops after its page), "stopping-model" (the model was
    hung up on: a file's summary or a related-mail question), "stopping-sort" (sorting the mail again stops after its
    email), "stopping-mail" (reading new mail stops after the page or email being read), "stopping-scans" (the rest of long
    scans, after its page), "stopping-files" (reading files again for a new version, after its file), or "" when nothing is
    running."""
    now = job.snapshot() or {}
    model = bool(now.get("can_stop"))
    if not job.request_stop():
        return ""
    if (now.get("about") or {}).get("kind") == "sort":
        return "stopping-sort"
    if model and now.get("stage") in STOPS_AFTER:
        return STOPS_AFTER[now["stage"]]
    return "stopping-model" if model else "stopping"
