"""The morning focus digest.

One page that answers, in order: is anything dangerous, what must I do today,
what came in since yesterday and what was it about, and what is coming up.
The window is "since the start of the previous working day", so Monday's
digest covers the weekend, or since mail was last read when that is longer ago
(the laptop was closed for a week). Open tasks carry over until they are marked
done, whenever the email arrived: what waits for an answer stays on the list,
and what is older, or past the list's end, is counted with where it is.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from typing import Any

from controller_inbox import cancelled
from controller_inbox.classify import month_end
from controller_inbox.clock import aware_utc, day_words, parse_stamp
from controller_inbox.actions import MARKED_LABEL, marked_fraud
from controller_inbox.config import write_whole
from controller_inbox.fraud import CHECK_FIRST, attachments_locked, doubted
from controller_inbox.models import (
    DOCUMENT_LABELS,
    FOLDER_LABELS,
    IMPORTANCE_LABELS,
    ActionStatus,
    DocumentType,
    EmailRecord,
    Importance,
)
from controller_inbox.money import fmt_money
from controller_inbox.store import Store

FOCUS_LIMIT = 7
# How long a task with no date stays on the list after its email came ("Waiting since Mon Sep 14"); older ones are counted.
WAITING_DAYS = 21
# How far back "what came in" goes after days away, however long the laptop was closed.
AWAY_DAYS = 31
# How many emails of a folder the digest as a file lists; the rest are counted.
LISTED = 25
# Days the focus list says already are left out of "coming up", and it says so.
BESIDES = "Besides what is in the list above."
NOTHING_COMING = "Nothing else is dated in the next 7 days."
# Mail put away until today (later.py): the person asked to see it today, so it is on the list however much is overdue.
BACK_TODAY = 900
# Mail the person put on the list with "Needs me" (today.py): just after that.
ASKED = 890

FOLDER_HEADINGS = {
    "important": "Needs you",
    "informational": "Worth knowing",
    "reference": "Filed for reference",
}

_PRIORITY_WEIGHT = {"critical": 60, "high": 40, "medium": 10, "low": 0}


ANOTHER_COPY = "Another copy of a bill already here: don't enter it twice"
# Beside an email whose own task is to check that the invoice is cancelled (actions.py), where it is among those to enter.
SAYS_CANCELLED = "This email says invoice {} is cancelled: check before entering."
_CHECK_CANCELLED = "Check cancelled invoice "


def digest_window(as_of: date, tz: tzinfo, lookback_days: int = 1) -> tuple[datetime, datetime]:
    """Start of the ``lookback_days``-th working day before ``as_of`` (Friday for a Monday; Thursday for a Monday
    with two) through the end of ``as_of``. Weekends are skipped, not counted."""
    start_day = as_of
    remaining = max(1, lookback_days)
    while remaining:
        start_day -= timedelta(days=1)
        if start_day.weekday() < 5:
            remaining -= 1
    start = datetime.combine(start_day, time.min, tzinfo=tz)
    end = datetime.combine(as_of + timedelta(days=1), time.min, tzinfo=tz)
    return start, end


def _since_last_read(store: Store, start: datetime, as_of: date, tz: tzinfo) -> datetime:
    """``start``, or the day the first mail came in that was read only today, when that is earlier: CloseDesk was closed
    for days, and what came meanwhile is new. Mail from before the last reading (an old folder added now) isn't."""
    today = datetime.combine(as_of, time.min, tzinfo=tz)
    first = store.came_since_last_read(_utc_stamp(today), _utc_stamp(today - timedelta(days=AWAY_DAYS)), _utc_stamp(start))
    came = parse_stamp(first)
    return datetime.combine(came.astimezone(tz).date(), time.min, tzinfo=tz) if came else start


def new_since(store: Store, as_of: date, tz: tzinfo, lookback_days: int = 1) -> date:
    """The first day of what Today calls new: the previous working day, or further back after days closed."""
    return _since_last_read(store, digest_window(as_of, tz, lookback_days)[0], as_of, tz).date()


def build_digest(
    store: Store,
    *,
    as_of: date,
    generated_at: datetime,
    tz: tzinfo | None = None,
    lookback_days: int = 1,
    save: bool = True,
    finance: bool = False,
    whole: bool = False,
) -> dict[str, Any]:
    """``finance`` adds month-end and close sections; invoices and cash show whenever there are any. ``whole``, for the
    Today pages: every row of the focus list, not the first ``FOCUS_LIMIT``, and where each email that came in went."""
    from controller_inbox import on_hold

    tz = tz or generated_at.tzinfo or timezone.utc
    held_at_start = store.held_ids()
    store.wake_later(as_of.isoformat())  # what was put away until today is back
    start, end = digest_window(as_of, tz, lookback_days)
    start = _since_last_read(store, start, as_of, tz)
    window_emails = store.list_emails(
        received_from=_utc_stamp(start),
        received_before=_utc_stamp(end),
        order="score",
        limit=-1,  # every email in the window, so the counts are right however busy the mailbox (SQLite: no limit)
        brief=True,
    )
    total_emails = store.counts()["emails"]
    today = as_of.isoformat()
    # A bill asked for sooner than it falls due goes by its own day once the day asked for has gone by.
    open_actions = store.list_actions(status="open")
    asked_for = {action.id: day for action, _stub in open_actions if (day := action.asked_for(today))}
    open_actions = [(replace(action, due_date=action.due_on(today)), stub) for action, stub in open_actions]
    # Phone-verification tasks are reported as fraud alerts, not as overdue work.
    dated = [(a, e) for a, e in open_actions if a.source != "fraud_rule"]
    week_end = (as_of + timedelta(days=7)).isoformat()

    # Counted with the rest all the same, so Today and Tasks say the same number.
    late = sum(1 for a, _e in open_actions if a.late(today))
    now_due = sum(1 for a, _e in open_actions if a.due_date == today and not a.late(today))
    overdue = [(a, e) for a, e in dated if a.late(today)]
    due_today = [(a, e) for a, e in dated if a.due_date == today and not a.late(today)]
    due_week = sorted(((a, e) for a, e in dated if a.due_date and today < a.due_date <= week_end and not a.late(today)), key=lambda one: one[0].due_date)
    undated = [(a, e) for a, e in open_actions if not a.due_date]

    emails_by_id: dict[str, EmailRecord] = {e.id: e for e in window_emails}
    # The emails of open tasks from before the window, read together rather than one at a time below.
    emails_by_id.update(store.get_emails([stub.id for _action, stub in open_actions if stub.id not in emails_by_id], brief=True))

    def full(email_id: str) -> EmailRecord | None:
        if email_id not in emails_by_id:
            found = store.get_email(email_id)
            if found is None:
                return None
            emails_by_id[email_id] = found
        return emails_by_id[email_id]

    # A payment-change warning stays at the top until its verify task is done, and one from this window all day, unless
    # you said it is fraud and marked it done: there is nothing left to verify.
    marked = store.done_ids()
    held = [e for e in window_emails if _is_fraud(e)]
    critical_alerts = [e for e in held if not ("fraud_confirmed" in e.flags and e.id in marked)]
    alert_ids = {e.id for e in critical_alerts}
    for _action, stub in open_actions:
        email = full(stub.id)
        if email is not None and email.id not in alert_ids and _is_fraud(email):
            critical_alerts.append(email)
            alert_ids.add(email.id)
    # Mail marked done is handled: it leaves the focus list, the lists of what came in and the count of what needs you,
    # except a payment-change warning whose phone check is still open, which stays in them.
    # Mail put away until later (later.py) leaves them the same way, and is back on its day.
    away = set(store.later_days())
    done = store.done_ids() | away
    to_do = [e for e in window_emails if _needs_you(e, done)]
    other_critical = [e for e in to_do if e.importance == Importance.CRITICAL and e.id not in alert_ids]
    high = [e for e in window_emails if e.importance in {Importance.CRITICAL, Importance.HIGH}]
    # An invoice held as possible payment fraud, or passed on from one that is, isn't there to enter.
    invoices = [e for e in to_do if e.category == DocumentType.AP_INVOICE and not attachments_locked(e) and "carries_held_mail" not in e.flags]
    cash = [e for e in to_do if e.category == DocumentType.REMITTANCE_ADVICE]
    close_items = [
        e
        for e in to_do
        if finance
        and (
            e.category in {DocumentType.BANK_STATEMENT, DocumentType.BANK_RECONCILIATION, DocumentType.WORKPAPER}
            or "month_end" in e.flags
        )
    ]

    focus = _focus(as_of, window_emails, open_actions, full, done, store.back_days(), store.asked_ids(), start=start, held=on_hold.line_of_task(store), sooner=asked_for)
    listed = {row["email_id"] for row in focus}
    came = _came_in(window_emails, listed, away, done, as_of)
    # Held mail is said by itself in the headline.
    on_list = sum(1 for row in focus if row["kind"] != "fraud")
    focus, past_end = (focus, []) if whole else (focus[:FOCUS_LIMIT], focus[FOCUS_LIMIT:])
    more = _more(focus, open_actions, today, store.unlooked_ids(), past_end)
    # What needs you is what is on the list, as Today counts it: also filed mail you asked for, or with a task due now.
    by_folder = {name: [e for e in to_do if ("important" if e.id in listed else e.folder or "informational") == name] for name in FOLDER_LABELS}
    newsletters = sum(1 for e in by_folder["informational"] if e.category == DocumentType.NEWSLETTER)

    close_day = month_end(as_of)
    kpis = {
        "emails": len(window_emails),
        "total_emails": total_emails,
        "need_you": came["need_you"],
        "dealt_with": len(window_emails) - len(to_do),
        "worth_knowing": len(by_folder["informational"]),
        "filed": len(by_folder["reference"]),
        "high_importance": len(high),
        "open_actions": len(open_actions),
        "overdue_actions": late,
        "due_today": now_due,
        "fraud_alerts": store.counts()["fraud_alerts"],  # all that is held, as the menu counts it
        "attachments": sum(len(e.attachments) for e in window_emails),
        # Held mail is never read by the model, so it isn't waiting for it (as Store.counts has it).
        "waiting_on_bionic": sum(1 for e in window_emails if e.model_status == "script_draft" and not attachments_locked(e)),
        "read_by_bionic": sum(1 for e in window_emails if e.model_status == "bionic"),
        "skippable": newsletters,
    }
    marks = on_hold.marks(store)  # an invoice replaced, cancelled or on hold isn't just there to enter
    copied = on_hold.copy_tasks(store)  # a bill that came again isn't to be entered twice
    again = {stub.id for action, stub in open_actions if action.id in copied}
    again -= {stub.id for action, stub in open_actions if action.source == "invoice" and action.id not in copied}
    marks = marks | {email_id: ". ".join(part for part in (ANOTHER_COPY, marks.get(email_id, "").rstrip(".")) if part) + "." for email_id in again}
    for email in invoices:
        tasks = [action for action in email.actions if action.source == "invoice"]
        if tasks and all(action.title.startswith(_CHECK_CANCELLED) for action in tasks):
            numbers = [action.title.removeprefix(_CHECK_CANCELLED) for action in tasks]
            text = store.get_email(email.id).body_text  # the list's rows come without the text
            # Not said when another number is named too: the sum on the row may be that one's, and still to pay.
            if not cancelled.names_another(numbers, email.subject or "", text or "", email.extracted.invoice_numbers):
                marks.setdefault(email.id, SAYS_CANCELLED.format(" and ".join(numbers)))
    payload = {
        "date": today,
        "date_long": _long_date(as_of),
        "finance": finance,
        "generated_at": generated_at.isoformat(),
        "window": {
            "start": _utc_stamp(start),
            "end": _utc_stamp(end),
            "since_label": _long_date(start.date(), short=True),
        },
        "headline": _headline(kpis, _long_date(start.date(), short=True), on_list),
        "days_to_close": (close_day - as_of).days,
        "close_date": close_day.isoformat(),
        "kpis": kpis,
        "focus": focus,
        "more": more,
        "new_mail": {name: [_email_card(e, as_of) for e in rows] for name, rows in by_folder.items()},
        "folder_counts": {name: len(rows) for name, rows in by_folder.items()},
        "category_counts": dict(Counter(e.category.value for e in window_emails)),
        "attachment_counts": dict(Counter(att.document_type.value for e in window_emails for att in e.attachments)),
        "critical_alerts": [_email_card(e, as_of) for e in critical_alerts],
        "other_critical": [_email_card(e, as_of) for e in other_critical],
        "high_importance": [_email_card(e, as_of) for e in high],
        "overdue_actions": [_action_card(a, e, as_of) for a, e in overdue],
        "due_today": [_action_card(a, e, as_of) for a, e in due_today],
        "due_this_week": [_action_card(a, e, as_of) for a, e in due_week],
        "undated_actions": [_action_card(a, e, as_of) for a, e in undated],
        "invoices_to_enter": [_email_card(e, as_of) | ({"mark": marks[e.id]} if e.id in marks else {}) for e in invoices],
        "cash_to_apply": [_email_card(e, as_of) for e in cash],
        "close_items": [_email_card(e, as_of) for e in close_items],
    }
    payload["coming_up"] = coming_up(payload)
    if whole:
        payload["came"] = came
    if not save:
        say_to_pay(store, payload, tz)
        return payload
    # Saved as the emails say it: what is marked done since is put on it each time it is shown, and can be undone.
    markdown = render_markdown(payload)
    html = render_html(payload)
    if store.held_ids() != held_at_start:  # an email was held, or cleared, while this was made: made again
        return build_digest(store, as_of=as_of, generated_at=generated_at, tz=tz, lookback_days=lookback_days, save=save, finance=finance, whole=whole)
    store.save_digest(today, generated_at.isoformat(), markdown, html, payload)
    say_to_pay(store, payload, tz)
    return payload | {"markdown": render_markdown(payload), "html": render_html(payload)}


def show_left(store: Store, view: dict[str, Any], tz: tzinfo) -> None:
    """``say_to_pay`` on a saved digest as it is about to be shown (``services.digest_view``), its Markdown copy too."""
    if isinstance(view["payload"], dict):
        say_to_pay(store, view["payload"], tz)
        view["row"] = {**view["row"], "markdown": markdown_to_show(view["row"], view["payload"])}


def say_to_pay(store: Store, payload: dict[str, Any], tz: tzinfo) -> None:
    """An email with several invoices, some marked done or not a bill since: its rows count those still to pay
    (``bills.left_to_pay``)."""
    from controller_inbox import bills

    came, new_mail = payload.get("came"), payload.get("new_mail")
    lists = [value for value in payload.values() if isinstance(value, list)]
    for more in (came, new_mail):
        if isinstance(more, dict):
            lists += [value for value in more.values() if isinstance(value, list)]
    rows = [row for items in lists for row in items if isinstance(row, dict) and "amount_label" in row]
    ids = [str(row.get("email_id") or row.get("id") or "") for row in rows]
    marked = list(store.bill_marks(ids))
    left = bills.left_to_pay(store, tz, list(store.get_emails(marked).values())) if marked else {}
    for email_id, row in zip(ids, rows):
        if (now := left.get(email_id)) is None or row.get("locked"):
            continue
        if row.get("summary") == now["was"]:
            row["summary"] = now["summary"]
        row["amount_label"] = now["amount_label"]
        if "amount" in row:
            row["amount"] = now["amount"]
        if not row.get("action_id"):  # a task's row goes by the task's own day
            if "due" in row:
                row["due"] = now["due"]
            if "due_label" in row:
                row["due_label"] = day_words(now["due"], date.fromisoformat(payload["date"]))


def _focus(
    as_of: date, window_emails, open_actions, full, done: set[str] | frozenset[str] = frozenset(),
    back: dict[str, str] | None = None, asked: set[str] | frozenset[str] = frozenset(), *, start: datetime, held: dict[str, str] | None = None,
    sooner: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Rank what the manager should do first. One row per email, best reason wins.

    Mail marked done is left out, except a payment-change warning: it stays until its phone check is done. ``back``:
    mail put away until a day that has come (the day, by email): on the list until it is dealt with, however old it is.
    ``asked``: mail the person put on the list ("Needs me"), there until it is dealt with too.
    ``held``: by its task, who put a bill on hold. ``sooner``: by its task, the day a bill is asked for before it falls due.
    ``start``: where the window of new mail starts; a request from before it that is still open says since when it waits.
    ``for_today`` says whether a row is among those left for today: not one from before the window that is only due in the
    days ahead, or waits with no date, or one request would keep the day open all week.
    """
    back, held = back or {}, held or {}
    today = as_of.isoformat()
    waiting_from = datetime.combine(as_of - timedelta(days=WAITING_DAYS), time.min, tzinfo=start.tzinfo)
    window_ids = {e.id for e in window_emails}
    best: dict[str, dict[str, Any]] = {}
    task_counts: Counter[str] = Counter()
    late: set[str] = set()
    calls: set[str] = set()  # emails whose row is the phone call before paying
    now_due: set[str] = set()  # held mail with them, as Tasks and the figures beside the list count it

    for action, stub in open_actions:
        email = full(stub.id)
        if email is None:
            continue
        fraud = _is_fraud(email)
        if email.id in done and not fraud:
            continue
        task_counts[email.id] += 1
        due = action.due_date
        overdue = action.late(today)
        if overdue and not fraud:
            late.add(email.id)
        if due == today and not overdue:
            now_due.add(email.id)
        if fraud:
            score, kind, label = 1000, "fraud", MARKED_LABEL if marked_fraud(email.flags) else "Verify by phone"
        elif back.get(email.id, "") >= today:
            score, kind, label = BACK_TODAY, "back", _back_label(back[email.id], today)
        elif email.id in asked:
            score, kind, label = ASKED, "back", "You asked for it"
        elif overdue:
            days = (as_of - date.fromisoformat(action.own_day or due)).days
            score, kind, label = 500 + min(days, 30), "overdue", f"Overdue {days} day{'s' if days != 1 else ''}"
            # A last day to pay by that is still to come within the week is what to act on: said as Tasks says it.
            if (day := (sooner or {}).get(action.id)) and today <= day <= (as_of + timedelta(days=7)).isoformat():
                label = "Overdue · asked for today" if day == today else f"Overdue · asked for by {_short_day(day)}"
        elif due == today:
            score, kind, label = 400, "due_today", "Due today"
        elif email.id in back:
            score, kind, label = 350, "back", _back_label(back[email.id], today)
        elif due and due <= (as_of + timedelta(days=3)).isoformat():
            score, kind, label = 300, "due_soon", f"Due {_short_day(due)}"
        elif due and due <= (as_of + timedelta(days=7)).isoformat():
            score, kind, label = 200, "due_week", f"Due {_short_day(due)}"
        elif email.id in window_ids and email.folder == "important":
            score, kind, label = 100, "new_task", "New task"
        elif not due and email.folder == "important" and (came := parse_stamp(email.received_at)) and waiting_from <= came < start:
            # Not new any more, and still waiting for an answer: below what is new.
            score, kind, label = 40, "waiting", f"Waiting since {_long_date(came.astimezone(start.tzinfo).date(), short=True)}"
        else:
            continue
        if kind == "back" and overdue:  # back after its day has gone by (put away past it, or CloseDesk not opened): say both
            days = (as_of - date.fromisoformat(action.own_day or due)).days
            label = f"{label} · {days} day{'s' if days != 1 else ''} overdue"
        if kind.startswith("due") and (day := (sooner or {}).get(action.id)):
            label = "Asked for today" if day == today else f"Asked for by {_short_day(day)}"
        score += _PRIORITY_WEIGHT.get(action.priority.value, 0) + email.importance_score // 10
        row = _focus_row(email, kind, label, score, action=action, stopped=held.get(action.id, ""))
        # The call to make before paying is what the row says, whichever of the email's tasks is the more pressing.
        if email.id in best and (action.source == "caution_rule") != (email.id in calls):
            row = row if action.source == "caution_rule" else best[email.id]
            best[email.id] = row | {"score": max(score, best[email.id]["score"])}
        elif email.id not in best or best[email.id]["score"] < score:
            best[email.id] = row
        if action.source == "caution_rule":
            calls.add(email.id)

    for email in window_emails:
        if email.id in best or email.id in back or email.id in asked or email.folder != "important" or (email.id in done and not _is_fraud(email)):
            continue
        if _tasks_done(email):
            continue
        kind, label = ("fraud", MARKED_LABEL if marked_fraud(email.flags) else "Verify by phone") if _is_fraud(email) else ("decide", "New · needs a look")
        score = (1000 if kind == "fraud" else 50) + email.importance_score // 2
        best[email.id] = _focus_row(email, kind, label, score)

    for email_id, day in back.items():
        email = full(email_id) if email_id not in best and email_id not in done else None
        if email is None or _tasks_done(email):
            continue
        score = BACK_TODAY if day >= today else 350
        best[email.id] = _focus_row(email, "back", _back_label(day, today), score + email.importance_score // 10)

    for email_id in asked:
        email = full(email_id) if email_id not in best and email_id not in done else None
        if email is None or _tasks_done(email):
            continue
        best[email.id] = _focus_row(email, "back", "You asked for it", ASKED + email.importance_score // 10)

    ranked = sorted(best.values(), key=lambda row: (-row["score"], row.get("due") or "9999", row["subject"]))
    for index, row in enumerate(ranked, start=1):
        row["rank"] = index
        row["for_today"] = row["email_id"] in window_ids or row["kind"] not in ("due_soon", "due_week", "waiting")
        row["overdue"] = row["email_id"] in late
        row["due_today"] = row["email_id"] in now_due
        row["more_tasks"] = max(0, task_counts.get(row["email_id"], 0) - (1 if row.get("action_id") else 0))
    return ranked


def _came_in(window_emails, listed: set[str], away: set[str], done: set[str] | frozenset[str], as_of: date) -> dict[str, Any]:
    """Where every email that came in went, each in the first of these that fits, so the parts add up: on the list, held
    as possible payment fraud, put away, done (marked, or its last task ticked), and the rest, filed: those as cards."""
    counts = dict.fromkeys(("need_you", "held", "away", "done"), 0)
    filed = []
    for email in window_emails:
        if email.id in listed:
            counts["need_you"] += 1
        elif _is_fraud(email):
            counts["held"] += 1
        elif email.id in away:
            counts["away"] += 1
        elif email.id in done or _tasks_done(email):
            counts["done"] += 1
        else:
            tasks = sum(1 for action in email.actions if action.status == ActionStatus.OPEN)
            filed.append({**_email_card(email, as_of), "tasks": tasks})
    return {"total": len(window_emails), **counts, "filed": filed}


def _more(focus: list[dict[str, Any]], open_actions, today: str, unlooked: set[str], past_end: list[dict[str, Any]]) -> dict[str, Any]:
    """What still needs the reader and isn't on the list (past its end, or older): how many open tasks, and how many
    emails in Important with no task that nobody marked done, in words too, for every view to link to where they are.
    ``past_end``: the list's rows that were cut off; one with no task is counted too, wherever it is filed (put back on
    the list from Later, or asked for with "Needs me")."""
    listed = {row["email_id"] for row in focus}
    tasks = [action for action, stub in open_actions if stub.id not in listed]
    overdue = sum(1 for action in tasks if action.late(today))
    with_task = {stub.id for _action, stub in open_actions}
    others = (unlooked - listed) | {row["email_id"] for row in past_end if row["email_id"] not in with_task}
    where = " in Important" if others <= unlooked else ""
    emails = len(others)
    also = " more" if focus else ""
    return {
        "tasks": len(tasks),
        "overdue": overdue,
        "emails": emails,
        "tasks_said": f"{len(tasks)}{also} open task{'' if len(tasks) == 1 else 's'}" + (f" ({overdue} overdue)" if overdue else "") if tasks else "",
        "emails_said": f"{emails}{also} email{'' if emails == 1 else 's'}{where} to look at" if emails else "",
    }


def more_said(payload: dict[str, Any]) -> str:
    """"6 more open tasks (2 overdue). 1 more email in Important to look at."; "" when there is nothing more, and for a
    digest saved before it was counted."""
    more = payload.get("more") or {}
    return " ".join(f"{more[key]}." for key in ("tasks_said", "emails_said") if more.get(key))


def coming_up(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """What is due in the next 7 days, a group for each day, the soonest first: ``{"day", "label", "items"}``. One row
    for each email, on its first day (``more``: how many others of its tasks are coming), and none for a day the focus
    list says already ("Due Fri Sep 25"). Worked out from what a digest saves, so an older one has it too."""
    said = {(row.get("email_id"), row.get("due")) for row in payload.get("focus") or [] if row.get("kind") in {"due_soon", "due_week", "back"}}
    first: dict[str, dict[str, Any]] = {}
    for item in sorted(payload.get("due_this_week") or [], key=lambda item: item["due_date"]):  # within a day by priority, as saved
        if (item["email_id"], item["due_date"]) in said:
            continue
        if item["email_id"] in first:
            first[item["email_id"]]["more"] += 1
        else:
            first[item["email_id"]] = {**item, "more": 0}
    days: dict[str, dict[str, Any]] = {}
    for item in first.values():
        day = days.setdefault(item["due_date"], {"day": item["due_date"], "label": item.get("due_label") or _short_day(item["due_date"]), "items": []})
        day["items"].append(item)
    return list(days.values())


def _nothing_said(payload: dict[str, Any]) -> str:
    """The empty list's line: nothing at all, or nothing but what is older."""
    return f"Nothing new needs you. {more}" if (more := more_said(payload)) else "Nothing needs you right now."


def _back_label(day: str, today: str) -> str:
    """"Back today", or "Back since Mon Sep 28". A day still to come is one the computer clock has since gone back
    from: it stays back, and no day is named."""
    if day > today:
        return "Back from Later"
    return "Back today" if day == today else f"Back since {_short_day(day)}"


def _focus_row(email: EmailRecord, kind: str, label: str, score: int, *, action=None, stopped: str = "") -> dict[str, Any]:
    return {
        "kind": kind,
        "label": label,
        "score": score,
        "title": action.title if action else email.titled,
        "summary": stopped or email.summary,  # who stopped it, before what the email says
        "subject": email.titled,
        "sender": email.sender_name or email.sender_email,
        "email_id": email.id,
        # The email's importance, written on it on Today and the digest when Setup → Colors asks for it; an email held
        # as possible payment fraud says that instead, as the lists do.
        "importance": email.importance.value,
        "importance_label": IMPORTANCE_LABELS.get(email.importance, email.importance.value),
        "locked": attachments_locked(email),
        "caution": doubted(email),
        "said_fraud": "fraud_confirmed" in email.flags,  # its check is answered: it can be marked done
        "action_id": action.id if action else "",
        # "Task 2 of 3": which of the email's tasks this is, the ticked ones counted.
        "tasks_done": sum(1 for task in email.actions if task.status == ActionStatus.DONE),
        "tasks_total": len(email.actions),
        "due": action.due_date if action else email.due_day,
        "amount": None if email.amount_unclear else email.extracted.primary_amount,
        "amount_label": email.amount_shown,
        "folder": email.folder,
        "model_status": email.model_status,
        "why": next((r for r in email.importance_reasons if r), ""),
        "files": len(email.attachments),
        "received_at": email.received_at,
    }


def _headline(kpis: dict[str, int], since: str, on_list: int = 0) -> str:
    """``on_list``: the emails on the focus list, however long, but those held: said on a day with no new email and no
    open task, when what came back from Later or was asked for is still there."""
    emails = kpis["emails"]
    if not emails and not kpis["open_actions"] and not kpis["fraud_alerts"] and not on_list:
        return f"Nothing new since {since}, and no open tasks."
    if emails:
        parts = [f"{kpis['need_you']} of {emails} email{'s' if emails != 1 else ''} since {since} need{'s' if kpis['need_you'] == 1 else ''} you"]
    else:
        tasks = kpis["open_actions"]
        parts = [f"No new email since {since}"]
        if tasks:
            parts.append(f"{tasks} open task{'s' if tasks != 1 else ''}")
        elif on_list:
            parts.append(f"{on_list} email{'s' if on_list != 1 else ''} on your list")
    if kpis["overdue_actions"]:
        parts.append(f"{kpis['overdue_actions']} task{'s' if kpis['overdue_actions'] != 1 else ''} overdue")
    if kpis["fraud_alerts"]:
        parts.append(
            f"{kpis['fraud_alerts']} email{'s' if kpis['fraud_alerts'] != 1 else ''} held as possible payment fraud"
        )
    return ". ".join(parts) + "."


def alerts_title(alerts: list[dict]) -> str:
    """The heading over the held mail: "verify by phone" only while every email there waits for that call."""
    marked = sum(1 for item in alerts if item.get("marked_fraud"))
    if not marked:
        return "Do not process — verify by phone"
    return "Do not process — marked as fraud" if marked == len(alerts) else "Do not process"


def _needs_you(email: EmailRecord, done: set[str] | frozenset[str]) -> bool:
    """Not dealt with: neither marked done nor all its tasks ticked. A payment-change warning marked done still needs
    its phone call (marking it done does not verify it)."""
    return not _tasks_done(email) and (email.id not in done or _is_fraud(email))


def _tasks_done(email: EmailRecord) -> bool:
    """It had tasks, and none is open any more."""
    return bool(email.actions) and all(action.status != ActionStatus.OPEN for action in email.actions)


def _is_fraud(email: EmailRecord) -> bool:
    """Held as possible payment fraud, as Fraud check counts it: not one you marked Not fraud."""
    return attachments_locked(email)


def _email_card(email: EmailRecord, as_of: date | None = None) -> dict[str, Any]:
    return {
        "id": email.id,
        "subject": email.titled,
        "sender": email.sender_name or email.sender_email,
        "sender_email": email.sender_email,
        "marked_fraud": marked_fraud(email.flags),
        "received_at": email.received_at,
        "category": email.category.value,
        "category_label": DOCUMENT_LABELS.get(email.category, email.category.value),
        "importance": email.importance.value,
        "importance_label": IMPORTANCE_LABELS.get(email.importance, email.importance.value),
        "locked": attachments_locked(email),  # held as possible payment fraud: said instead of its importance
        "caution": doubted(email),
        "score": email.importance_score,
        "flags": email.flags,
        "folder": email.folder,
        "summary": email.summary,
        "model_status": email.model_status,
        "invoice": email.invoice_shown,
        "amount": None if email.amount_unclear else email.extracted.primary_amount,
        "amount_label": email.amount_shown,
        "due": email.due_day,
        "due_label": day_words(email.due_day, as_of),
        "attachment_count": len(email.attachments),
        "reasons": email.importance_reasons,
    }


def _action_card(action, email, as_of: date | None = None) -> dict[str, Any]:
    # An overdue bill with a later day to pay by is shown with the day it fell due.
    if as_of:
        action = replace(action, due_date=action.shown_day(as_of.isoformat()) or None)
    return {
        "id": action.id,
        "email_id": email.id,
        "title": action.title,
        "detail": action.detail,
        "due_date": action.due_date,
        "due_label": _short_day(action.due_date, as_of) if action.due_date else "",
        "priority": action.priority.value,
        "source": action.source,
        "subject": email.titled,
        "sender": email.sender_name or email.sender_email,
        "category": email.category.value,
        "caution": doubted(email),
    }


def _check(item: dict[str, Any]) -> str:
    """"Check before paying", for an email with a caution or a task of one."""
    return CHECK_FIRST if item.get("caution") and not item.get("locked") else ""


def _checked(item: dict[str, Any], before: str = " · ") -> str:
    """The same in bold, for the Markdown copy."""
    return f"{before}**{_check(item)}**" if _check(item) else ""


def render_markdown(payload: dict[str, Any]) -> str:
    k = payload["kpis"]
    since = payload["window"]["since_label"]
    lines = [
        f"# CloseDesk daily digest — {payload['date_long']}",
        "",
        f"**{payload['headline']}**",
        "",
    ]
    if payload["critical_alerts"]:
        lines += [f"## {alerts_title(payload['critical_alerts'])}", ""]
        for item in payload["critical_alerts"]:
            lines.append(f"- **{item['subject']}** from {item['sender']}. {item['summary']}")
        lines.append("")
    lines += ["## Your focus today", ""]
    if payload["focus"]:
        for row in payload["focus"]:
            extra = f" (+{row['more_tasks']} more)" if row.get("more_tasks") else ""
            lines.append(f"{row['rank']}. **{row['title']}** — {row['label']}{extra}")
            detail = row["summary"] or row["subject"]
            lines.append(f"   {detail} · from {row['sender']}{_checked(row)}")
        if more := more_said(payload):
            lines += ["", more]
    else:
        lines.append(_nothing_said(payload))
    lines.append("")
    for heading, tasks in _also_due(payload):
        lines += [f"### {heading} ({len(tasks)})", ""]
        lines += [f"- **{task['title']}** — due {task['due_label'] or day_words(task['due_date'])} · {task['subject']}{_checked(task)}" for task in tasks[:LISTED]]
        if len(tasks) > LISTED:
            lines.append(f"- …and {len(tasks) - LISTED} more in CloseDesk.")
        lines.append("")
    lines += [f"## What came in since {since}", ""]
    for folder, heading in FOLDER_HEADINGS.items():
        rows = payload["new_mail"].get(folder, [])
        lines.append(f"### {heading} ({len(rows)})")
        if not rows:
            lines.append("- None.")
        for item in rows[:LISTED]:
            summary = f" — {item['summary']}" if item["summary"] and folder != "reference" else ""
            lines.append(f"- **{item['subject']}** · {item['sender']}{_checked(item)}{summary}")
        if len(rows) > LISTED:
            lines.append(f"- …and {len(rows) - LISTED} more in CloseDesk.")
        lines.append("")
    lines += ["## Also coming up in the next 7 days", ""]
    coming = coming_up(payload)
    for day in coming:
        lines += [f"### {day['label']}", ""]
        lines += [f"- **{item['title']}** · {item['subject']}{_more_said(item)}{_checked(item)}" for item in day["items"]] + [""]
    if coming:
        lines += [BESIDES, ""]
    else:
        lines += [f"- {NOTHING_COMING}", ""]
    finance = [
        ("Invoices to enter", payload["invoices_to_enter"]),
        ("Cash to apply", payload["cash_to_apply"]),
        ("Close / reconcile", payload["close_items"]),
    ]
    if any(rows for _, rows in finance):
        if payload.get("finance"):
            lines += [f"## Month-end ({_days(payload)} to {_short_day(payload['close_date'])})", ""]
        else:
            lines += ["## Invoices & payments", ""]
        for heading, rows in finance:
            if not rows:
                continue
            lines.append(f"### {heading}")
            for item in rows:
                amount = f" · {_amount(item)}" if item["amount"] is not None else ""
                due = f" · due {day_words(item['due'])}" if item["due"] else ""
                mark = f". {item['mark']}" if item.get("mark") else ""
                lines.append(f"- {item['invoice'] or item['subject']}{amount}{due}{_checked(item)}{mark}")
            lines.append("")
    lines += [
        "## Snapshot",
        f"- New emails: {k['emails']} (needs you {k['need_you']}, worth knowing {k['worth_knowing']}, filed {k['filed']}"
        + (f", done or put away {k['dealt_with']})" if k.get("dealt_with") else ")"),
        f"- Open tasks: {k['open_actions']} ({k['overdue_actions']} overdue, {k['due_today']} due today)",
        *([f"- {_model_said(k, '')}"] if _model_said(k) else []),
        f"- Attachments read: {k['attachments']}",
        "",
    ]
    return "\n".join(lines)


def _also_due(payload: dict[str, Any]) -> list[tuple[str, list[dict[str, Any]]]]:
    """The overdue tasks and those due today that the focus list doesn't name (it has one row an email, and stops after
    its first few): the digest page lists them, and so does the copy to print or to paste into an email."""
    said = {row.get("action_id") for row in payload["focus"]} - {None, ""}
    out = []
    for heading, key in (("Also overdue", "overdue_actions"), ("Also due today", "due_today")):
        if tasks := [task for task in payload.get(key) or [] if task.get("id") not in said]:
            out.append((heading, tasks))
    return out


def _amount(item: dict[str, Any]) -> str:
    """An item's amount with its currency's mark (one saved before the mark was kept: in dollars, as it was)."""
    return item.get("amount_label") or fmt_money(item.get("amount"))


def _more_said(item: dict[str, Any]) -> str:
    """" · +2 more", for an email with other tasks coming."""
    return f" · +{item['more']} more" if item.get("more") else ""


# The tags' and the alert's colors: the classic pages' (static/app.css), written out, as a page pasted into an email
# can't use their tokens. Shown by CloseDesk with the colors for color blindness chosen, <html> says so
# (appearance.on_saved_page). Printed as a browser prints unless "Background graphics" is ticked, the fills go, and
# the white words on them came out pale grey on the paper: in print, the words are the fill's red, with a red edge,
# and "Due today" keeps an amber edge.
COLORS_CSS = """    .tag.fraud, .tag.overdue { background:#a8162b; color:#fff; }
    .tag.due_today { background:#d6a31f; color:#1b2416; }
    .alert { background:#a8162b; color:#fff; }
    .alert h2 { color:#fff; border-color: rgba(255,255,255,.4); }
    html[data-colors="color-blind"] .tag.fraud, html[data-colors="color-blind"] .tag.overdue, html[data-colors="color-blind"] .alert { background:#761630; }
    @media print {
      .alert { background:none; color:#1b241b; border:2px solid #a8162b; }
      .alert h2, .tag.fraud, .tag.overdue { background:none; color:#a8162b; border:1px solid #a8162b; }
      .alert h2 { border-width:0 0 1px; }
      .tag.due_today { background:none; border:1px solid #a87800; }
      html[data-colors="color-blind"] .tag.fraud, html[data-colors="color-blind"] .tag.overdue, html[data-colors="color-blind"] .alert { background:none; border-color:#761630; }
      html[data-colors="color-blind"] .alert h2, html[data-colors="color-blind"] .tag.fraud, html[data-colors="color-blind"] .tag.overdue { color:#761630; border-color:#761630; }
      html[data-colors="color-blind"] .tag.due_today { border-color:#aa7a00; }
    }"""


def _model_said(kpis: dict[str, Any], sep: str = " · ") -> str:
    """What the local model read of the new mail and what waits for it: nothing when it read none, for someone without
    one."""
    if not kpis["read_by_bionic"]:
        return ""
    return f"{sep}{kpis['read_by_bionic']} read by the local model" + (f", {kpis['waiting_on_bionic']} waiting for it" if kpis["waiting_on_bionic"] else "")


def render_html(payload: dict[str, Any]) -> str:
    """Self-contained page: open it in a browser, print it, or paste it into an email. Each email is on it once: under
    the focus list, a heading says how many it has and lists only those not above it, one line each."""
    k = payload["kpis"]
    since = payload["window"]["since_label"]
    above: set[str] = set()  # the emails on the page so far

    def line(title: str, *said: str) -> str:
        more = _esc(" · ".join(one for one in said if one))
        return f"<li><strong>{_esc(title)}</strong>" + (f" <span>{more}</span>" if more else "") + "</li>"

    def mail(heading: str, items: list[dict[str, Any]], *, most: int = 0) -> str:
        rest = [item for item in items if item.get("id") not in above or item.get("mark")]  # a mark is said here too
        above.update(item["id"] for item in rest if item.get("id"))
        out = "".join(
            line(item.get("subject") or "", item.get("sender") or "", _amount(item) if item.get("amount") is not None else "", f"due {due}" if (due := item.get("due_label") or day_words(item.get("due"))) else "", _check(item), item.get("mark") or "")
            for item in rest[: most or None]
        )
        there = len(items) - len(rest)
        count = str(len(items)) if not there else f"{len(items)}, above" if not rest else f"{len(items)}, {there} of them above"
        more = f"<p class='empty'>…and {len(rest) - most} more in CloseDesk.</p>" if most and len(rest) > most else ""
        return f"<h3>{heading} <small>{count}</small></h3>" + (f"<ul class='list'>{out}</ul>" if out else "") + more

    alerts = ""
    if payload["critical_alerts"]:
        above.update(item["id"] for item in payload["critical_alerts"] if item.get("id"))
        alerts = (
            f"<section class='alert'><h2>{alerts_title(payload['critical_alerts'])}</h2><ul class='list'>"
            + "".join(line(item.get("subject") or "", item.get("sender") or "", _amount(item) if item.get("amount") is not None else "") for item in payload["critical_alerts"])
            + "</ul></section>"
        )
    # A held email is in that box, with the same call to make: not once more in the list.
    focus_rows = [row for row in payload["focus"] if row.get("email_id") not in above]
    above.update(row["email_id"] for row in focus_rows if row.get("email_id"))
    def about(row: dict[str, Any]) -> str:
        """Under a focus row: who it is from, what it is about, the amount, and its other tasks."""
        said = [row["sender"], row["subject"] if row["subject"] != row["title"] else "", _amount(row) if row.get("amount") is not None else ""]
        if row.get("more_tasks"):
            said.append(f"+{row['more_tasks']} more")
        said.append(_check(row))
        return " · ".join(one for one in said if one)

    focus = "".join(
        f"<li><b class='rank'>{rank}</b><div><strong>{_esc(row['title'])}</strong>"
        f"<em class='tag {row['kind']}'>{_esc(row['label'])}</em> <span>{_esc(about(row))}</span></div></li>"
        for rank, row in enumerate(focus_rows, start=1)
    ) or ("" if payload["focus"] else f"<li class='empty'>{_esc(_nothing_said(payload))}</li>")
    focus = f"<h2>Your focus today</h2>\n  <ol class=\"focus\">{focus}</ol>" if focus else ""
    more = f"<p class='empty'>{_esc(more_said(payload))}</p>" if payload["focus"] and more_said(payload) else ""
    for heading, tasks in _also_due(payload):
        rest = [task for task in tasks if task.get("email_id") not in above]  # one more of an email above is its "+1 more"
        above.update(task["email_id"] for task in rest[:LISTED])  # the others are only counted: not "above"
        if rest:
            left = f"<p class='empty'>…and {len(rest) - LISTED} more in CloseDesk.</p>" if len(rest) > LISTED else ""
            more += f"<h3>{heading} <small>{len(rest)}</small></h3><ul class='list'>" + "".join(
                line(task["title"], task.get("sender") or "", f"due {task['due_label']}" if task.get("due_label") else "", _check(task)) for task in rest[:LISTED]
            ) + f"</ul>{left}"
    coming = "".join(
        f"<h3>{_esc(day['label'])}</h3><ul class='list'>" + "".join(line(item["title"], item["subject"] + _more_said(item), _check(item)) for item in day["items"]) + "</ul>"
        for day in coming_up(payload)
    )
    coming = coming + f"<p class='empty'>{BESIDES}</p>" if coming else f"<p class='empty'>{NOTHING_COMING}</p>"
    money = "".join(
        mail(heading, items)
        for heading, items in (
            ("Invoices to enter", payload.get("invoices_to_enter", [])),
            ("Cash to apply", payload.get("cash_to_apply", [])),
            ("Close / reconcile", payload.get("close_items", [])),
        )
        if items
    )
    if money:
        title = f"Month-end · {_days(payload)} to {_short_day(payload['close_date'])}" if payload.get("finance") else "Invoices &amp; payments"
        money = f"<h2>{title}</h2>" + money
    close_note = f" · month-end {_short_day(payload['close_date'])} ({_days(payload)})" if payload.get("finance") else ""
    new_mail = "".join(mail(heading, payload["new_mail"].get(folder, []), most=LISTED) for folder, heading in FOLDER_HEADINGS.items())
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>CloseDesk digest {payload['date']}</title>
  <style>
    body {{ font-family: Georgia, 'Times New Roman', serif; background:#f6f4ef; color:#18283b; margin:0; line-height:1.4; }}
    main {{ max-width: 760px; margin: 0 auto; padding: 32px 20px 64px; overflow-wrap: anywhere; }}
    h1 {{ font-size: 28px; margin: 0 0 4px; }}
    .lede {{ color:#4b5767; margin: 0 0 20px; font-size: 18px; }}
    h2 {{ font-size:19px; border-bottom:1px solid #d8cfbd; padding-bottom:6px; margin-top:30px; }}
    h3 {{ font-size:15px; margin: 18px 0 4px; font-family: system-ui, sans-serif; }}
    h3 small {{ color:#4b5767; font-weight: normal; }}
    ul.list, ol.focus {{ list-style:none; padding:0; margin: 0; }}
    ul.list li {{ padding:3px 0; margin:0; font-size:15px; }}
    ul.list li span, ol.focus span {{ color:#4b5767; font-size:13px; font-family: system-ui, sans-serif; }}
    ol.focus span {{ display:block; }}
    ol.focus li {{ display:flex; gap:10px; padding:5px 0; margin:0; border-bottom:1px solid #e6dfd2; }}
    ol.focus li > div {{ min-width: 0; }}
    .rank {{ font-size: 17px; min-width: 22px; color:#1b365d; }}
    .tag {{ display:inline-block; margin-left:8px; font-style:normal; font-size:12.5px; font-weight:600; font-family: system-ui, sans-serif;
            padding:1px 8px; border-radius: 4px; background:#dfe6f0; color:#1b365d; }}
    .empty {{ color:#4b5767; font-style:italic; }}
    .alert {{ padding:4px 16px 12px; margin-top: 16px; border-radius: 8px; }}
{COLORS_CSS}
    .alert h2 {{ margin-top: 12px; }}
    .alert ul.list li, .alert ul.list li span {{ color: inherit; }}
    .stats {{ color:#4b5767; font-family: system-ui, sans-serif; font-size: 13px; }}
    /* A normal day on one sheet. */
    @media print {{
      @page {{ margin: 12mm 14mm; }}
      body {{ background:none; color:#000; }}
      .lede, .empty, .stats, h3 small, ul.list li span, ol.focus span {{ color:#333; }}
      main {{ max-width:none; padding:0; }}
      h1 {{ font-size:20px; }}
      .lede {{ font-size:14px; margin-bottom:8px; }}
      h2 {{ font-size:14px; margin:12px 0 3px; padding-bottom:3px; break-after:avoid; }}
      h3 {{ font-size:12px; margin:7px 0 1px; break-after:avoid; }}
      ul.list li, ol.focus li {{ font-size:12px; padding:2px 0; break-inside:avoid; }}
      ul.list li span, ol.focus span, .tag {{ font-size:11px; }}
      .rank {{ font-size:12px; min-width:14px; }}
      .alert {{ margin-top:8px; padding:0 10px 6px; }}
      .alert h2 {{ margin-top:6px; }}
      .empty {{ font-size:12px; margin:2px 0; }}
      .snapshot {{ display:none; }}
      .stats {{ font-size:11px; margin:10px 0 0; padding-top:4px; border-top:1px solid #d8cfbd; }}
    }}
  </style>
</head>
<body>
<main>
  <h1>Your day, {_esc(payload['date_long'])}</h1>
  <p class="lede">{_esc(payload['headline'])}</p>
  {alerts}
  {focus}
  {more}
  <h2>Also coming up in the next 7 days</h2>
  {coming}
  {money}
  <h2>What came in since {_esc(since)}</h2>
  {new_mail}
  <h2 class="snapshot">Snapshot</h2>
  <p class="stats">{k['emails']} new email{'' if k['emails'] == 1 else 's'} · {k['open_actions']} open task{'' if k['open_actions'] == 1 else 's'} ({k['overdue_actions']} overdue){_model_said(k)}{close_note}</p>
</main>
</body>
</html>
"""


def page_to_show(row: dict[str, Any]) -> str:
    """A saved digest's page as CloseDesk shows it now: drawn again from what it saved, so one saved by an earlier
    version is in today's colors too, not the ones written into its page then. One this version can't draw again
    (saved in another shape) is its page as saved, with today's colors after its own, which win."""
    try:
        payload = row["payload"]
        return render_html(json.loads(payload) if isinstance(payload, str) else payload)
    except (KeyError, TypeError, ValueError, AttributeError):
        return row["html"].replace("</head>", f"  <style>\n{COLORS_CSS}\n  </style>\n</head>", 1)


def markdown_to_show(row: dict[str, Any], payload: dict[str, Any] | None) -> str:
    """A saved digest's Markdown copy, from ``payload`` as the page shows it now: an email held or cleared since says so
    here too. One this version can't write again (saved in another shape) is as it was saved."""
    try:
        return render_markdown(payload)
    except (KeyError, TypeError, ValueError, AttributeError):
        return row.get("markdown") or ""


def _utc_stamp(value: datetime) -> str:
    return aware_utc(value).isoformat()


def _long_date(value: date, *, short: bool = False) -> str:
    if short:
        return f"{value.strftime('%a')} {value.strftime('%b')} {value.day}"
    return f"{value.strftime('%A')}, {value.strftime('%B')} {value.day}, {value.year}"


def _days(payload: dict[str, Any]) -> str:
    """"1 day", "9 days": how far month-end is."""
    return f"{payload['days_to_close']} day{'' if payload['days_to_close'] == 1 else 's'}"


def _short_day(iso: str, today: date | None = None) -> str:
    """``Tue Sep 22``, with the year when it isn't ``today``'s."""
    try:
        day = date.fromisoformat(iso)
    except (TypeError, ValueError):
        return iso or ""
    return _long_date(day, short=True) + (f", {day.year}" if today is not None and day.year != today.year else "")


def _esc(value: Any) -> str:
    text = "" if value is None else str(value)
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def write_digest_files(payload: dict[str, Any], digest_dir, period: str) -> tuple[str, str]:
    digest_dir.mkdir(parents=True, exist_ok=True)
    md_path = digest_dir / f"{period}.md"
    html_path = digest_dir / f"{period}.html"
    write_whole(md_path, payload["markdown"])
    write_whole(html_path, payload["html"])
    write_whole(digest_dir / f"{period}.json", json.dumps({k: v for k, v in payload.items() if k not in {"markdown", "html"}}, indent=2, default=str))
    return str(md_path), str(html_path)
