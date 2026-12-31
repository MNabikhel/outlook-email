"""The JSON the workspace at /app is built from, and the page that hosts it.

The classic pages render on the server; the workspace fetches these endpoints and renders in the browser,
so moving between folders and emails never reloads the page. Everything here reuses what the classic
pages use (the store's queries, ``build_digest`` for the focus list, the fraud, coding and correction
helpers), so both views always agree.

Every request under /api must come from CloseDesk's own page: it carries the X-CloseDesk header (which
another website cannot add without the browser asking this server first, and it never agrees), and a
browser that says the request came from another site is refused, as the classic forms are. Files of an
email held as possible payment fraud are never shown here: not their text, not their tables, not their pages.
"""

from __future__ import annotations

import hashlib
import json
import logging
import platform
import re
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.routing import Match

from controller_inbox import (
    agent, appearance, backups, bills, calendar_events, company, connections, cost_codes, documents, first_setup, fixes, fraud, later, learn, link_judge, links, local_llm, mail_drop, model_choice, model_fit, model_roles, month_end, ocr, on_hold, open_email, outlook_desktop, outlook_state, outlook_sync, page_details, page_view, pay_run, pay_word, payapp, payment_questions,
    same_bill, semantic, senders, services, shortcut, sort_again, starters, statements, table_finder, table_lookup, trouble, unread_files, updates, usual, vendor_page, version, vision,
)
from controller_inbox.actions import marked_fraud
from controller_inbox.local_llm import check_model
from controller_inbox.models import DOCUMENT_LABELS, FOLDER_LABELS, IMPORTANCE_LABELS, ActionItem, ActionStatus, EmailRecord, amount_on_lists
from controller_inbox.outlook_pace import Pace, outlook_is_open
from controller_inbox.overnight import GRAPH_NOTE_KEY
from controller_inbox.profile import active_profile, set_profile
from controller_inbox.clock import clock_time, day_words, effective_timezone, format_when, now_words, offset_label, on_daylight_time, set_timezone, zone_name
from controller_inbox.config import PROFILES
from controller_inbox.digest import show_left
from controller_inbox.services import Invalid, Missing
from controller_inbox.web_common import (
    DOWNLOADABLE, EMPTY, NOTICES, attachment_or_404, doing, json_body, nearest_step, original_downloads, require_page, same_origin,
    why_unreadable,
)
from controller_inbox import today as today_page  # noqa: E402
from controller_inbox import sheet_preview, teach  # noqa: E402 - the Preview tab and teaching a field
from controller_inbox.store import QUICK_FILTERS  # noqa: E402

log = logging.getLogger(__name__)

UI_DIR = Path(__file__).parent / "static" / "ui"
# Each script is fetched by a URL that changes with its contents, so an update never runs beside an old copy.
UI_VERSION = hashlib.sha256(
    b"".join(path.name.encode() + path.read_bytes() for path in sorted(UI_DIR.glob("*")) if path.is_file())
).hexdigest()[:10]


def ui_import_map() -> dict[str, dict[str, str]]:
    """Each workspace script by its versioned URL, for the page's import map. The classic pages load the same map,
    for the chat's formatting (classic.js)."""
    return {"imports": {f"/static/ui/{path.name}": f"/static/ui/{path.name}?v={UI_VERSION}" for path in sorted(UI_DIR.glob("*.js"))}}


# How often the automatic Outlook sync checks whether its interval has passed.
OUTLOOK_TICK_SECONDS = 30
MAX_TABLES = 40
MAX_TABLE_ROWS = 1500
CLIP_CHARS = 280
# When CloseDesk last ran overnight, read the drop folder and synced Outlook, as Setup shows them.
RUN_STATES = {"last_run": "last_overnight_at", "last_folder": "last_folder_ingest", "last_sync": "last_sync_at"}
STAGES = {
    "starting": "Starting",
    "updating": "Bringing stored mail up to date",
    "waiting": "Waiting for the run before to end",
    "model": "Loading a model in LM Studio",
    "outlook": "Copying mail from Outlook",
    "importing": "Reading files",
    "scans": "Reading the rest of long scans",
    "rereading": "Re-reading attachments",
    "reading": "Local model reading",
    "summarizing": "Summarizing attachments",
    "vision": "Reading scans with the vision model",
    "indexing": "Indexing for search",
    "copying": "Making a copy of your mail first",
    "sorting": "Sorting your mail again",
    "rechecking": "Checking mail for fraud again",
    "linking": "Looking for related mail",
    "statements": "Checking vendor statements against the mail",
    "holds": "Working out which bills are on hold",
    "digest": "Writing the digest",
}


def page_only(request: Request) -> None:
    """The workspace's own scripts, and nothing a page on another site can send."""
    headers = dict(request.scope.get("headers") or [])
    if not same_origin(headers, headers.get(b"host", b"").decode("latin-1")):
        raise HTTPException(status_code=403, detail="Use the CloseDesk page for this.")
    require_page(request)


def as_it_is(found: Any) -> Any:
    """A long answer, sent as it is: FastAPI goes through every value of one first, of the hundreds of bills of Bills to
    pay too, only to find plain ones. One with anything else in it is left to FastAPI."""
    try:
        return JSONResponse(found)
    except (TypeError, ValueError):
        return found


def _yes(value) -> bool:
    """A yes/no setting from the page: true, 1, "true", "on" or "yes"; anything else is no ("false" included)."""
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "on", "yes")
    return value is True or value == 1


def _size(size: int) -> str:
    size = size or 0
    if size >= 1_000_000:
        return f"{size / 1_000_000:.1f} MB"
    if size >= 1_000:
        return f"{round(size / 1_000)} KB"
    return f"{size} B"


def _local(value: str, tz) -> datetime | None:
    try:
        parsed = datetime.fromisoformat((value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(tz)


def short_when(value: str, tz, today: date) -> str:
    """``10:30am`` today, ``Sep 22`` this year, ``Sep 22, 2025`` before."""
    local = _local(value, tz)
    if local is None:
        return value or ""
    if local.date() == today:
        return clock_time(local)
    if local.year == today.year:
        return f"{local.strftime('%b')} {local.day}"
    return f"{local.strftime('%b')} {local.day}, {local.year}"


def written_at(value: str, tz) -> str:
    """When a digest was written: ``Written at 9:54pm`` today, ``Written Dec 20 at 9:54pm`` before."""
    local = _local(value, tz)
    if local is None:
        return ""
    now = datetime.now(tz)
    day = "" if local.date() == now.date() else f" {short_when(value, tz, now.date())}"
    return f"Written{day} at {clock_time(local)}"


def task_day(action: ActionItem, today: date) -> tuple[str, str, bool]:
    """A task's day, how it is said, and whether it is overdue. A bill its sender asks for sooner says so until its own
    day, and is overdue only after that. One already late that they give a last day for says both."""
    due, open_ = action.due_on(today.isoformat()) or "", action.status == ActionStatus.OPEN
    if open_ and (asked := action.asked_for(today.isoformat())):
        said = "Asked for today" if asked == today.isoformat() else f"Asked for by {day_words(asked, today)}"
        late = action.late(today.isoformat())
        return due, f"Overdue · {said[0].lower()}{said[1:]}" if late else said, late
    return due, due_label(due, today, done=not open_ and action.status == ActionStatus.DONE), bool(due and due < today.isoformat() and open_)


def due_label(due: str, today: date, *, done: bool = False) -> str:
    """``Due today``, ``Due tomorrow``, ``Due Fri Sep 25``, ``Overdue · Mon Sep 21``; ``Was due Mon Sep 21`` for a
    task that is done, which nothing is late for any more."""
    if not due:
        return ""
    try:
        when = date.fromisoformat(due)
    except ValueError:
        return f"Due {due}"
    if done:
        return f"Was due {day_words(due, today)}"
    days = (when - today).days
    if days == 0:
        return "Due today"
    if days == 1:
        return "Due tomorrow"
    label = f"{when.strftime('%a')} {when.strftime('%b')} {when.day}" + ("" if when.year == today.year else f", {when.year}")
    return f"Overdue · {label}" if days < 0 else f"Due {label}"


def _category(email_category) -> dict[str, str]:
    return {"category": email_category.value, "category_label": DOCUMENT_LABELS.get(email_category, email_category.value)}


def _importance(email: EmailRecord | None) -> dict[str, Any]:
    """An email's importance, in words too, and whether it is held as possible payment fraud (said instead)."""
    if email is None:
        return {"importance": "", "importance_label": "", "locked": False}
    return {
        "importance": email.importance.value,
        "importance_label": IMPORTANCE_LABELS.get(email.importance, email.importance.value),
        "locked": fraud.attachments_locked(email),
    }


def mail_card(email: EmailRecord, tz, today: date, *, done: bool | None = None, back_on: str = "") -> dict[str, Any]:
    """One row of a mail list: enough to read it at a glance, nothing from its files."""
    return {
        "id": email.id,
        "subject": email.subject or "(no subject)",
        "sender": email.sender_name or email.sender_email,
        "sender_email": email.sender_email,
        "received_at": email.received_at,
        "when": short_when(email.received_at, tz, today),
        "when_full": format_when(email.received_at, tz, today),
        **_importance(email),
        "score": email.importance_score,
        **_category(email.category),
        "folder": email.folder,
        "flags": email.flags,
        "summary": email.summary,
        "why": next((reason for reason in email.importance_reasons if reason), ""),
        "amount": amount_on_lists(email.category, email.extracted),
        "amount_label": email.amount_shown,
        "invoice": email.invoice_shown,
        "due": email.due_day,
        "due_label": day_words(email.due_day, today),
        "files": len(email.attachments),
        "open_tasks": sum(1 for action in email.actions if action.status == ActionStatus.OPEN),
        "caution": fraud.doubted(email),
        "model_status": email.model_status,
        "done": done,
        # Put away until a day (later.py): the day it comes back, as it is said.
        "later": later.day_label(date.fromisoformat(back_on), today) if back_on else "",
    }


def table_json(table: table_lookup.Table, number: int) -> dict[str, Any]:
    """A table as the reader found it, with how its printed totals check out against its rows."""
    verdict = table_lookup.verify(table)
    labels = list(table.labels)
    rows = []
    # Cells past the last heading get a column without a name: by its letters in a sheet, in their order elsewhere.
    unnamed = [{ref.rstrip("0123456789") or f"{at:03}": (ref, value) for at, (ref, value) in enumerate(row.extra)} for row in table.rows[:MAX_TABLE_ROWS]]
    more = sorted({column for row in unnamed for column, (_ref, value) in row.items() if value}, key=lambda column: (len(column), column))
    for row, own in zip(table.rows[:MAX_TABLE_ROWS], unnamed):
        refs = {label: ref for (label, _value), ref in zip(row.cells, row.refs)}
        # The total cells a check message is about ("Totals (Net pay): printed 6,982.60, ..."), to mark on the grid.
        flagged = [
            next((message for message in verdict.mismatched if row.total and message.startswith(f"{row.name} ({label}): printed {row.value(label)},")), "")
            for label in labels
        ]
        rows.append(
            {
                "cells": [row.value(label) for label in labels] + [own.get(column, ("", ""))[1] for column in more],
                "refs": [refs.get(label, "") for label in labels] + [own.get(column, ("", ""))[0] for column in more],
                "flags": flagged + [""] * len(more),
                "total": row.total,
                "name": row.name,
                "group": row.group,
                "page": row.page,
            }
        )
    return {
        "n": number,
        "where": table.where,
        "labels": labels + ["(no heading)"] * len(more),
        "kinds": [table.kinds.get(label, "text") for label in labels] + ["text"] * len(more),
        "rows": rows,
        "truncated": max(0, len(table.rows) - MAX_TABLE_ROWS),
        # A sheet or file too long to read to its end: how many of its rows were not read (0 when that isn't known).
        "partial": bool(table.missing),
        "unread": table.left_out,
        "check": {"matched": verdict.matched, "mismatched": verdict.mismatched, "checked": verdict.checked},
    }


NO_RUN = "That payment run isn't here."


@contextmanager
def service_errors(*, missing: str = "That email isn't here any more.") -> Iterator[None]:
    """A service's ``Missing`` as a 404 saying ``missing``, and its ``Invalid`` as a 400 saying why (its notice's
    message, or its notice's text)."""
    try:
        yield
    except Missing:
        raise HTTPException(status_code=404, detail=missing) from None
    except Invalid as exc:
        raise HTTPException(status_code=400, detail=str(exc) or NOTICES.get(exc.notice, "")) from None


def register_workspace(
    app: FastAPI,
    *,
    store,
    settings,
    job,
    board_date: Callable[..., date],
    fraud_view: Callable[[EmailRecord], dict],
    file_cards: Callable[[EmailRecord], list[dict]],
    original_path: Callable[[EmailRecord], Path | None],
    setup: dict[str, Callable],
    templates,
    board_now: Callable[[], datetime | None] = lambda: None,
) -> None:
    """Add the workspace page (/app) and its JSON API (/api) to the dashboard. ``setup`` holds what the classic
    Setup page's buttons do (web.py), so the workspace's Settings page changes the same things the same way.
    ``board_now`` is the sample's moment while only the sample is loaded (None: now), which a verdict refiles by.
    ``templates`` are the classic pages' (web.py), which also render the page hosting the workspace."""
    api = APIRouter(prefix="/api", dependencies=[Depends(page_only)])

    def known(email_id: str) -> EmailRecord:
        email = store.get_email(email_id)
        if email is None:
            raise HTTPException(status_code=404, detail="That email isn't here any more.")
        return email

    def file_of(email_id: str, n: int, *, allow_locked: bool = False, allow_chat: bool = False):
        """(email, attachment) for file ``n``, or the 404 (403 for a held email's) saying why there is none."""
        return attachment_or_404(
            store, email_id, n, allow_locked=allow_locked, allow_chat=allow_chat, missing="That email isn't here any more."
        )

    def answer(notice: str) -> dict[str, Any]:
        return {"ok": True, "message": NOTICES[notice]}

    def setup_answers() -> list[str]:
        """The parts that say how their set-up stands at /api/setup/<part>."""
        asked = [(name, {"type": "http", "method": "GET", "path": f"/api/setup/{name}", "headers": []}) for name in ("model", "outlook")]
        return [name for name, scope in asked if any(route.matches(scope)[0] is Match.FULL for route in app.routes)]

    def meta() -> dict[str, Any]:
        sample = store.only_sample()
        today = board_date(sample)  # first: what comes back today is in the counts
        counts = store.counts()
        model = check_model(settings)
        snapshot = job.snapshot()
        coding = services.coding_counts(store, settings)
        last_run = store.get_state("last_overnight_at") or ""
        # A model that fits this computer better than the one answering, offered once on Today.
        tip = model_choice.recommendation(settings, store, model)
        update = updates.status(store, settings)
        # Whether to sort the mail an older version read again, asked once after an update.
        sorting = services.sort_offer(store, snapshot)
        not_read = services.not_read(store, settings)
        files_waiting = services.files_waiting(store, settings, snapshot)
        # Today's quiet line for someone new: their first mail is still being read, or what is left of the first set-up.
        stands = app.state.model_ready.known(model)
        setting_up = first_setup.reminder(store, settings, model_ready=model.active, model=stands, working=first_setup.first_reading(snapshot))
        first_read = outlook_state.first_read(store, settings, snapshot)
        return {
            **services.today_fields(today, sample=sample),
            "finance": active_profile(settings, store) == "finance",
            "counts": counts,
            "coding": coding,
            "model": {
                "active": model.active,
                "name": model.model if model.active else "",
                "label": model.model if model.active else ("off" if model.mode == "off" else "not running"),
                "describe": model.describe(),
                "where": model.where,
            },
            # The mail, the calendar and the model in a line each.
            "standing": connections.lines(store, settings, stands, snapshot),
            "models": model_roles.models_in_use(settings, status=model),
            "chat": app.state.waiting.view(),
            "model_tip": tip,
            "sort_again": sorting,
            "not_read": not_read,
            # Dropped files the next run has to read: only how many.
            "files_waiting": files_waiting,
            "setup": setting_up,
            "job": {**snapshot, "stage_label": STAGES.get(snapshot["stage"], snapshot["stage"])},
            "folder_warnings": app.state.folder_warnings(),
            # This copy's version, and whether a newer one is ready (the top bar's "Update ready").
            "closedesk": {key: update[key] for key in ("label", "newer", "message")},
            # Whose CloseDesk this is (/health's fingerprints): a tab left open finds another one answering in its place
            # (this one closed, and another folder's or person's opened at the address).
            "whose": version.whose(),
            "last_run": format_when(last_run, settings.tz) if last_run else "",
            "tz": settings.tz.key,
            "drop_folder": str(settings.inbox_incoming),
            "failed_folder": str(settings.inbox_failed),
            # Classic Outlook can be read on this computer, or a Microsoft 365 connection is set up.
            "outlook_ready": not outlook_state.cant_connect(store)[0] or settings.graph_configured,
            # Connected, and its first reading isn't through: how that stands, in words, else "".
            "outlook_reading": first_read,
            "folders": [{"key": key, "label": label} for key, label in FOLDER_LABELS.items()],
            "categories": [{"value": key.value, "label": label} for key, label in DOCUMENT_LABELS.items()],
            # The colors and importance words chosen in Settings, so a page left open follows a change made elsewhere.
            "appearance": appearance.current(store),
            # Changes whenever a count, what is in a list or the day does ("Due today" is overdue after midnight, and
            # another time zone moves every time), so the page knows when its lists are out of date.
            "version": hashlib.sha256(
                json.dumps([today.isoformat(), settings.tz.key, counts, coding, store.marker(), last_run, snapshot["finished_at"], tip and [tip["current"], tip["suggested"]], sorting, not_read, files_waiting, setting_up, fraud.model_waits(store), bool(first_read)], sort_keys=True).encode()
            ).hexdigest()[:12],
        }

    @api.get("/state")
    def state():
        # The shortcut's note is taken here only: the pages' other reads of the state don't show it.
        return {**meta(), "shortcut_note": app.state.shortcut_note.take()}

    @api.get("/day")
    def the_day():
        """The day it is, in words too, and a mark that changes with the mail: a classic page left open asks whether it is
        still as it was written."""
        fields = services.today_fields(board_date(), sample=False)
        return {"today": fields["today"], "today_long": fields["today_long"], "mail": services.mail_mark(store, settings)}

    @api.get("/focus")
    def focus():
        today = board_date()
        payload = services.digest_now(store, settings, today, whole=True, wait=False)
        copied = services.focus_copies(store, settings, today, payload["focus"])
        rows = [{**row, "when": short_when(row["received_at"], settings.tz, today), "copy": copied.get(row["action_id"])} for row in payload["focus"]]
        return as_it_is({
            "headline": payload["headline"],
            # How many are left for the day, whether it is done, and where the mail that came in went (today.py).
            "today": today_page.board(store, settings, today, payload, files_waiting=services.files_waiting(store, settings, job.snapshot())),
            "date_long": payload["date_long"],
            "since_label": payload["window"]["since_label"],
            "kpis": payload["kpis"],
            "focus": rows,
            "more": payload["more"],
            "alerts": payload["critical_alerts"],
            "coming_up": payload["coming_up"],
            "new_mail": {name: len(items) for name, items in payload["new_mail"].items()},
            "meetings_today": services.own_meetings(services.meetings_on(store, settings, today, today)),
        })

    @api.get("/chat/starters")
    def chat_starters(view: str = "", email_id: str = ""):
        """The first questions Ask CloseDesk offers beside this page, or this email: ``{"label", "question"}`` each."""
        return starters.starters(store, settings, board_date(), view=view, email_id=email_id)

    # The days the calendar is asked for: before the first dates there are and after the last, no day can be counted.
    first_day, last_day = date(1970, 1, 1), date(2200, 12, 31)

    @api.get("/calendar")
    def calendar(start: str = "", end: str = ""):
        """The meetings between two days (the app's time zone), and where the calendar comes from."""
        today = board_date()
        try:
            first = date.fromisoformat(start) if start else today
            last = date.fromisoformat(end) if end else first
        except ValueError:
            raise HTTPException(status_code=400, detail="Dates are written 2026-10-05.") from None
        if first < first_day or last > last_day:
            raise HTTPException(status_code=400, detail="Ask for days between 1970 and 2200.")
        if last < first or (last - first).days > 62:
            raise HTTPException(status_code=400, detail="Ask for up to two months at a time.")
        cfg = outlook_sync.config(store)
        return {
            "today": today.isoformat(),
            "tz": getattr(settings.tz, "key", str(settings.tz)),
            "meetings": services.meetings_on(store, settings, first, last),
            "source": {
                "outlook_available": not outlook_state.cant_connect(store)[0],
                "connected": cfg["consent"],
                "calendar": cfg["calendar"],
                "calendar_last": format_when(at.isoformat() if (at := outlook_sync.calendar_seen(store)) else "", settings.tz),
                # Only the sample mailbox is loaded: its meetings are the sample calendar's, not from any invitation.
                "sample": store.only_sample(),
            },
        }

    @api.get("/calendar/{meeting_id}")
    def calendar_meeting(meeting_id: str):
        """One meeting, and the mail about it (its invitation, mail naming it or from its people near its date)."""
        meeting = store.meeting(meeting_id, outlook=outlook_sync.calendar_on(store))
        if meeting is None:
            raise HTTPException(status_code=404, detail="That meeting isn't in the calendar any more.")
        # Doubted as on the calendar: beside the other invitations with its id (a lookalike's), or for its email.
        around = min(max(date.fromisoformat(meeting["start"][:10]), first_day), last_day)
        with_its_kind = store.meetings_between((around - timedelta(days=90)).isoformat(), (around + timedelta(days=90)).isoformat(),
                                               outlook=outlook_sync.calendar_on(store), uid=meeting["uid"])
        same = [m for m in with_its_kind if m["uid"] == meeting["uid"] and m["id"] != meeting["id"]]
        meeting = calendar_events.with_cautions(store, [meeting, *same])[0]
        today = board_date()
        return {
            "meeting": calendar_events.shown(meeting, settings.tz),
            "related": [mail_card(email, settings.tz, today) for email in calendar_events.related_mail(store, meeting, own={settings.mailbox.lower()})],
        }

    @api.get("/mail")
    def mail(
        folder: str = "", q: str = "", importance: str = "", category: str = "", flag: str = "", done: int = 0, limit: int = 200, offset: int = 0,
        only: str = "", order: str = "",
    ):
        # ``total`` is how many match; the page asks again with ``offset`` for the next ones. ``only``: one of the
        # page's quick filters, for a list longer than the page has been sent (``filters`` in the reply counts each).
        # ``order=starts``: what the Ctrl+K box finds, with the words that start as typed first.
        limit = max(1, min(limit, 500))
        offset = max(0, offset)
        today = board_date()
        if only not in QUICK_FILTERS:
            only = ""

        def counted(filters: dict, sent: int) -> dict[str, Any]:
            if only:
                return {"total": store.count_emails(**filters), "filters": store.quick_counts(**filters)}
            if sent < limit and (sent or not offset) and not flag:  # the last of them: nothing is left to count
                return {"total": offset + sent}
            counts = store.quick_counts(**filters)  # one look through the mail for both: a search reads every email
            return {"total": counts["all"], **({"filters": counts} if offset + sent < counts["all"] else {})}

        if folder:
            if folder not in FOLDER_LABELS:
                raise HTTPException(status_code=404, detail="Unknown folder")
            filters = dict(folder=folder, done=bool(done), q=q or None, only=only or None)
            emails = store.list_emails(**filters, order="score", limit=limit, offset=offset, brief=True)
            items = [mail_card(email, settings.tz, today, done=bool(done)) for email in emails]
            if folder in today_page.CLEARED_FOLDERS and not done:  # those one button marks done together
                clear = today_page.closable(store, emails)
                items = [item | {"closable": item["id"] in clear} for item in items]
            return as_it_is({"items": items, **counted(filters, len(items)), "done_count": store.done_count(folder), "title": FOLDER_LABELS[folder]})
        if q:
            cost_codes.refresh_if_changed(store, settings)
        filters = dict(importance=importance or None, category=category or None, flag=flag or None, q=q[:200] or None, only=only or None)
        emails = store.list_emails(**filters, order="starts" if order == "starts" else None, limit=limit, offset=offset, brief=True)
        done_ids, away = store.done_or_away([email.id for email in emails])
        items = [mail_card(email, settings.tz, today, done=email.id in done_ids, back_on=away.get(email.id, "")) for email in emails]
        return as_it_is({"items": items, **counted(filters, len(items)), "title": "Search results" if q else "All mail"})

    @api.get("/later")
    def put_away_mail():
        """The emails put away until a day (later.py), the first to come back first."""
        today = board_date()
        away = store.later_days()
        emails = store.get_emails(list(away), brief=True)
        items = [mail_card(emails[key], settings.tz, today, done=False, back_on=day) for key, day in away.items() if key in emails]
        return as_it_is({"items": items, "total": len(items), "title": "Later"})

    @api.get("/mail/{email_id}/later")
    def later_choices(email_id: str):
        """The days this email can be put away until, and the first and last a day can be picked from."""
        email = known(email_id)
        today = board_date()
        dated = [a.due_date for a in email.actions if a.due_date and a.status == ActionStatus.OPEN and a.due_date >= today.isoformat()]
        due = min(dated, default="") or email.due_day
        return {
            "subject": email.subject or "(no subject)",
            "choices": later.choices(today, due),
            "first": (today + timedelta(days=1)).isoformat(),
            "last": (today + timedelta(days=later.MOST_DAYS)).isoformat(),
            "until": store.later_day(email.id),
        }

    @api.post("/mail/{email_id}/later")
    def put_away(email_id: str, data: dict = Depends(json_body)):
        was = store.later_day(email_id)  # for Undo: the day it had, or none
        with service_errors():
            put = later.put_away(store, email_id, str(data.get("until") or "").strip()[:10], board_date(), undo=bool(data.get("undo")))
        return {"ok": True, "message": put.message, "was": was, "counts": store.counts()}

    @api.get("/mail/{email_id}")
    def mail_detail(email_id: str):
        statements.refresh(store, settings, wait=False)  # before the email is read: its task's title may change
        on_hold.refresh(store, settings)
        today = board_date()
        page = open_email.Page(store, settings, known(email_id), today)
        email, part, paying = page.email, page.part, page.paying
        original_locked = part(lambda: fraud.why_original_locked(store, email), fraud.LOCKED_NOT_KNOWN)

        def file_shown(card: dict[str, Any]) -> dict[str, Any]:
            att = card["att"]
            # A damaged file has no text and no pages to show; it can still be downloaded to check it.
            unreadable = why_unreadable(att)
            broken = bool(unreadable)
            passed_on = card["locked"] and not (card["unchecked"] or fraud.attachments_locked(email))
            kept = not card["locked"] and agent.has_original(settings, email, att)
            item = {
                "n": card["n"],
                "name": att.filename,
                "kind": card["kind"],
                "size": _size(att.size_bytes),
                **file_type(att),
                # A held email's file: on it, or passed on by this one, whose other files are shown as usual.
                "locked": card["locked"],
                # Shut only until the mail being read is checked for payment fraud: what the page says of it.
                "unchecked": fraud.LOCKED_FILES_UNCHECKED if card["unchecked"] else "",
                # What was read from a held email's file is never shown on the email that passes it on.
                "invoice": "" if passed_on else att.number_label,
                "amount_label": "" if passed_on else att.extracted_fields.primary_amount_text,
                "has_text": bool(card["chars"]) and not broken,
                "sections": 0 if broken else card["sections"],
                "search": card["search"],
                "blocked_type": card["blocked_type"],
                "why_blocked": card["why_blocked"],
            }
            if not card["locked"]:
                text = att.extracted_text or ""
                item.update(
                    clip=unreadable or documents.opening(text, CLIP_CHARS),
                    tables=len(table_lookup.tables_in(text)) if text.strip() and not broken else 0,
                    download=bool(card["downloadable"]),
                    view=Path(agent.seen_name(settings, email, att)).suffix.lower() in agent.VIEWABLE and kept and unreadable != EMPTY,
                    preview=not broken and vision.readable_file(agent.seen_name(settings, email, att)) and vision.can_render() and kept,
                    show=show_as(email, att) if kept and not broken else "",
                    zip=came_in(att),
                    left_out=card["left_out"],
                )
            return item

        files = part(lambda: [file_shown(card) for card in file_cards(email)], [])
        coding = part(lambda: services.coding_of(store, email))
        copied = part(lambda: bills.copies(store, settings, today, email.actions), {})
        if coding is not None:
            book = cost_codes.load(settings)
            coding = cost_codes.with_named(store, book, coding, paying)
            coding = {
                **coding,
                "decided_label": format_when(coding.get("decided_at") or "", settings.tz),
                "choices": cost_codes.choices(book, coding),
                "codebook_size": len(book.codes),
                "warnings": book.warnings,
                "waiting": not book.codes and not book.failed,
            }
        check = fraud_view(email)
        sender_domain = fraud.domain_of(email.sender_email)
        signal_keys = {signal.get("key") for signal in check.get("signals") or []}
        fields = email.extracted
        left = part(lambda: bills.left_to_pay(store, settings.tz, [email]).get(email.id))  # of several invoices, those still to pay
        card = mail_card(email, settings.tz, today, done=store.is_done(email.id), back_on=store.later_day(email.id))
        if left:
            card |= {"amount": left["amount"], "amount_label": left["amount_label"], "due": left["due"], "due_label": day_words(left["due"], today)}
        shown = {
            **card,
            "sender_name": email.sender_name,
            "reply_to": email.reply_to,
            "body": email.body_text or "",
            # What is said under the subject, and whether only its first lines show at first (open_email.py).
            "to": open_email.sent_to(email),
            "summary": part(lambda: open_email.summary(email, left), ""),
            "in_short": part(lambda: open_email.in_short(email, today, left), ""),
            "long": open_email.is_long(email.body_text or ""),
            "reasons": [reason for reason in email.importance_reasons if reason],
            # The correction of another email that this one is filed by, which can be taken back here (learn.py).
            "lesson": part(lambda: learn.lesson_view(store, email)),
            "corrected_by_you": learn.corrected_by_you(email),
            "fields": {
                "invoices": fields.invoice_numbers,
                "pos": fields.po_numbers,
                "amounts": [fields.amount_text(amount) for amount in fields.amounts],
                "due_dates": fields.due_dates,
                **part(lambda: bills.read_facts(email, paying, company.ours(store, settings)), bills.NO_FACTS),
                "due_labels": {due: day_words(due, today) for due in fields.due_dates},
                "accounts": [f"••{last4}" for last4 in fields.account_last4],
                "bank_details": fields.mentions_routing_or_account,
                # Fields shown on a file's page (teach.py): {field: {value, by: "you" | "learnt", label}}.
                "taught": {
                    key: {**entry, "shown": teach.shown(key, str(entry.get("value") or ""), fields)}
                    for key, entry in fields.taught.items()
                    if entry.get("value")
                },
            },
            "tasks": [
                {
                    "id": action.id,
                    "title": action.title,
                    "detail": action.detail,
                    **dict(zip(("due", "due_label", "overdue"), task_day(action, today))),
                    "priority": action.priority.value,
                    "priority_label": IMPORTANCE_LABELS.get(action.priority, action.priority.value),
                    "status": action.status.value,
                    "copy": copied.get(action.id),
                }
                for action in on_hold.titled(store, email.actions)
            ],
            "pay_apps": part(lambda: payapp.view(store, settings, email), []),
            "attachments": files,
            # Held as possible fraud, or with a held email's files in it: no way to open it in a mail app, where
            # its links and files would work.
            "original_locked": original_locked,
            "has_original": original_path(email) is not None and not original_locked,
            "original_downloads": original_downloads(original_path(email)) and not original_locked,
            "fraud": {
                **check,
                "sender_domain": sender_domain,
                "can_trust_sender": bool(email.sender_email) and "trusted_sender" not in signal_keys,
                "can_trust_domain": bool(sender_domain)
                and sender_domain not in fraud.FREEMAIL
                and "trusted_domain" not in signal_keys,
                # Trusting them can let this held mail go too, so the page asks first.
                "others_held": services.held_with(store, email),
            },
            "coding": coding,
            # What was written about paying each bill it brings, and the sentences of a colleague's email read that way.
            "paying": paying,
            "vendor_links": part(lambda: vendor_page.links_of(store, settings, email.id, paying), {}),
            "board_day": today.isoformat(),
            "said": part(lambda: pay_word.said_in(store, settings, email), []),
            # What is known about the invoices it asks to be paid for (payment_questions.py), or null.
            "known": part(lambda: payment_questions.known(store, settings, email, today)),
            # The other email with the same invoice number, and what differs (same_bill.py), or null.
            "copy": part(lambda: same_bill.view(store, settings, email, today)),
            "statement": part(lambda: statements.check(store, settings, email, today)),
            "findings": [
                {**row, "when": format_when(row.get("at") or "", settings.tz)} for row in part(lambda: services.findings(store, email), [])
            ],
            "related": part(lambda: related_json(email, today), {"thread": [], "groups": [], "can_look": False, "thread_size": 0}),
        }
        return shown | {"page_note": page.note}  # after every part of it

    def related_json(email: EmailRecord, today: date) -> dict[str, Any]:
        """The email's conversation and the emails it shares an invoice, a PO or a file with (links.py)."""
        found = links.related(store, email)

        def row(other: EmailRecord) -> dict[str, Any]:
            card = mail_card(other, settings.tz, today)
            first = " ".join((other.body_text or other.body_preview or "").split())[:160]
            return {**card, "here": other.id == email.id, "new_domain": other.id in found["new_domains"], "first_line": "" if card["locked"] else first,
                    "domain": links._domain_of(other) or "no address",
                    "file_names": [] if card["locked"] else [att.filename.rsplit(" › ", 1)[-1] for att in other.attachments][:6]}

        return {
            "thread": [row(other) for other in found["thread"]],
            "groups": [
                {"kind": group["kind"], "label": group["label"], "emails": [{**row(other), "model_why": group["why"].get(other.id, "") if group["kind"] == "ai" else ""} for other in group["emails"]]}
                for group in found["groups"]
            ],
            "can_look": check_model(settings).active and not fraud.attachments_locked(email),
            # The whole conversation's size: a long one lists only the emails around this one.
            "thread_size": found["thread_size"] if found["thread"] else 0,
        }

    @api.post("/mail/{email_id}/related/look")
    def look_for_related(email_id: str):
        """Ask the local model about this email and the few others most likely about the same matter (link_judge)."""
        email = known(email_id)
        if not check_model(settings).active:
            raise HTTPException(409, "Start the local model to have it look for related mail.")
        if fraud.model_waits(store):
            raise HTTPException(409, fraud.MODEL_WAITS)
        if fraud.attachments_locked(email):
            raise HTTPException(409, "This email is held as possible payment fraud, so it isn't shown to the model.")
        unanswered: list[str] = []
        try:
            verdicts = link_judge.judge(store, settings, email, unanswered=unanswered)
        except (httpx.HTTPError, local_llm.ContextOverflow) as exc:
            raise HTTPException(503, local_llm.failure_note(exc, settings).replace("ask again", "try again").replace("Ask again", "Try again")) from None
        same = sum(1 for verdict in verdicts if verdict["same"])
        if unanswered and not verdicts:
            raise HTTPException(503, "The local model gave no answer that could be used. Another model may do better: choose one in Settings → Local model.")
        if same:
            message = f"Found {same} more related email{'s' if same != 1 else ''}."
        elif unanswered:
            message = f"The local model gave no usable answer about {len(unanswered)} of the {len(unanswered) + len(verdicts)} likeliest emails; the others aren't about the same matter."
        elif verdicts:
            message = "Looked at the likeliest emails: none is about the same matter."
        else:
            message = "No other email looks like a match."
        return {"ok": True, "message": message, "related": related_json(email, board_date())}

    @api.get("/trace/{email_id}")
    def trace(email_id: str):
        """The whole matter an email belongs to (links.trace), oldest first, and how its files changed."""
        email = known(email_id)
        today = board_date()
        found = links.trace(store, email)

        def file_ref(record: EmailRecord, att) -> dict[str, Any]:
            n = next((i for i, other in enumerate(record.attachments, start=1) if other.id == att.id), 0)
            return {"email_id": record.id, "n": n, "name": att.filename.rsplit(" › ", 1)[-1], "when": short_when(record.received_at, settings.tz, today),
                    "sender": record.sender_name or record.sender_email, "domain": links._domain_of(record) or "no address"}

        steps = []
        for record, reasons in found["steps"]:
            card = mail_card(record, settings.tz, today)
            steps.append({
                **card,
                "here": record.id == email.id,
                # Marked as Related marks it: a lookalike's reply slipped into the vendor's thread.
                "new_domain": record.id in found["new_domains"],
                # Beside the name, as Related shows it: two senders named alike ("Dana Ortiz") from two domains.
                "domain": (links._domain_of(record) or "no address").lower(),
                "reasons": reasons,
                "first_line": "" if card["locked"] else " ".join((record.body_text or record.body_preview or "").split())[:240],
                "file_names": [] if card["locked"] else [att.filename.rsplit(" › ", 1)[-1] for att in record.attachments][:8],
            })
        return {
            "email": {"id": email.id, "subject": email.subject or "(no subject)"},
            "steps": steps,
            "versions": [
                {"old": file_ref(*version["old"]), "new": file_ref(*version["new"]), "changes": version["changes"], "more": version["more"], "payment": version["payment"]}
                for version in found["versions"]
            ],
        }

    @api.get("/mail/{email_id}/files/{n}")
    def mail_file(email_id: str, n: int):
        email, att = file_of(email_id, n)
        text = att.extracted_text or ""
        unreadable = why_unreadable(att)
        broken = bool(unreadable)
        if broken:
            text = ""
        found = table_lookup.tables_in(text) if text.strip() else []
        kept = agent.has_original(settings, email, att)
        seen = agent.seen_name(settings, email, att)
        suffix = Path(seen).suffix.lower()
        show = show_as(email, att) if kept and not broken else ""
        return {
            "email": {"id": email.id, "subject": email.titled, "sender": email.sender_name or email.sender_email},
            "file": {
                "n": n,
                "name": att.filename,
                "kind": agent.file_kind(att),
                "size": _size(att.size_bytes),
                "type_label": file_type(att)["type_label"],
                "search": semantic.file_states(store, settings, email).get(att.id, "no_text"),
                "view": Path(seen).suffix.lower() in agent.VIEWABLE and kept and unreadable != EMPTY,
                "download": suffix in DOWNLOADABLE and kept,
                # Its pages can be shown as pictures, with where each piece of text was read (the Page tab).
                "preview": not broken and vision.readable_file(seen) and kept and vision.can_render(),
                # How the Preview tab shows the file as it came: "pdf", "image", "pages", "sheet", "doc" or "".
                # A file that couldn't be read has none.
                "show": show,
                # How many pages the Preview tab draws a TIFF or HEIC as, counted without reading any of them.
                "pages": page_count(email, att) if show == "pages" else 0,
                "unreadable": unreadable,
            },
            "parts": documents.shown_parts(text) if text.strip() else [],
            "in_part": documents.read_in_part(text),
            "tables": [table_json(table, number) for number, table in enumerate(found[:MAX_TABLES], start=1)],
            "more_tables": max(0, len(found) - MAX_TABLES),
            "vision": {
                "offer": vision.offer(store, settings, email, att) if vision.readable_file(att.filename) and not broken else None,
                "readings": vision.readings_json(store.page_readings(att.id, att.sha256)),
            },
        }

    def page_count(email, att) -> int:
        data = vision.original_bytes(settings, email, att)
        try:
            return page_view.page_count(data, att.filename) if data is not None else 0
        except Exception:
            return 0

    def file_type(att) -> dict[str, Any]:
        """What kind of document a file is, and how sure that is; an empty file is none."""
        if why_unreadable(att) == EMPTY:
            return {"type_label": "Empty file", "confidence": 0}
        return {"type_label": DOCUMENT_LABELS.get(att.document_type, att.document_type.value), "confidence": round((att.document_confidence or 0) * 100)}

    def came_in(att) -> str:
        """The zip a file was taken out of ("pack.zip"; its id starts with it), or ""."""
        found = re.match(r"(?i)(.+?\.zip):", att.id.removeprefix(f"{att.email_id}:"))
        return found.group(1) if found else ""

    def show_as(email, att) -> str:
        """How the Preview tab shows a file as it came: the browser's own PDF viewer ("pdf"), the picture itself
        ("image"), its pages drawn as pictures ("pages": a TIFF or HEIC the browser can't show), a workbook or CSV as
        a grid ("sheet"), a Word document's text and tables ("doc"), a PowerPoint deck slide by slide ("slides"), a text,
        RTF, web page or calendar file as its text ("text"), a zip kept whole as its list of files ("zip"); "" when it
        has no preview."""
        name = agent.seen_name(settings, email, att)
        suffix = Path(name).suffix.lower()
        if suffix == ".pdf":
            return "pdf"
        if suffix in agent.VIEWABLE:
            return "image"
        if vision.readable_file(name):
            return "pages" if vision.can_render() else ""
        return sheet_preview.kind(name)

    @api.get("/mail/{email_id}/files/{n}/sheet")
    def mail_file_sheet(email_id: str, n: int, rows: int = sheet_preview.MAX_ROWS, cols: int = sheet_preview.MAX_COLS):
        """A workbook or CSV as a grid, every sheet as Excel shows it, or a Word document's text and tables, for the
        Preview tab. Never a locked file's."""
        email, att = file_of(email_id, n)
        name = agent.seen_name(settings, email, att)
        if not sheet_preview.kind(name):
            raise HTTPException(status_code=404, detail="Only a workbook, a CSV or a Word document is shown this way.")
        original = agent.original_data(settings, email, att)
        if original is None:
            raise HTTPException(status_code=404, detail="The original file wasn't kept for this email.")
        try:
            return sheet_preview.preview(original, name, rows=rows, cols=cols)
        except Exception as exc:
            log.warning("Couldn't preview %s", att.filename, exc_info=True)
            raise HTTPException(status_code=422, detail=f"This file couldn't be shown ({type(exc).__name__}). Its text has what was read from it.") from None

    def page_file(email_id: str, n: int) -> tuple[Any, Any, bytes]:
        """The email, the attachment and its bytes as they arrived, for showing its pages; never a locked file's."""
        email, att = file_of(email_id, n)
        att = replace(att, filename=agent.seen_name(settings, email, att))  # its pages are drawn as what it is
        if not vision.readable_file(att.filename):
            raise HTTPException(status_code=404, detail="Only a PDF or a picture has pages to show.")
        if not vision.can_render():
            raise HTTPException(status_code=404, detail="The page renderer isn't installed (double-click CloseDesk once to install it).")
        data = vision.original_bytes(settings, email, att)
        if data is None:
            raise HTTPException(status_code=404, detail="The original file wasn't kept for this email.")
        return email, att, data

    def no_page(p: int) -> HTTPException:
        return HTTPException(status_code=404, detail=f"This file has no page {p}.")

    @api.get("/mail/{email_id}/files/{n}/pages/{p}.png")
    def mail_file_page(email_id: str, n: int, p: int):
        """The page drawn as a picture (a picture file is its page 1)."""
        _email, att, data = page_file(email_id, n)
        try:
            png = page_view.page_png(settings, data, att.filename, p, sha256=att.sha256)
        except ValueError:
            raise no_page(p) from None
        except Exception:
            raise HTTPException(status_code=422, detail="This page couldn't be drawn.") from None
        return Response(png, media_type="image/png", headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})

    def page_state(email, att, data: bytes, p: int) -> dict:
        """What the Page tab shows of page ``p``: the boxes read there (with the vision model's reading and the
        user's fixes), the tables and the key details."""
        try:
            pages = page_view.page_count(data, att.filename)
        except Exception:
            raise HTTPException(status_code=422, detail="This file's pages couldn't be read.") from None
        if not 1 <= p <= pages:
            raise no_page(p)
        try:
            # The bytes are the attachment's (``page_file``): its SHA-256 names the page's kept drawings.
            found = page_view.regions(settings, data, att.filename, p, sha256=att.sha256)
            width, height = page_view.png_size(page_view.page_png(settings, data, att.filename, p, sha256=att.sha256))
        except ValueError:
            raise no_page(p) from None
        except Exception:
            raise HTTPException(status_code=422, detail="This page couldn't be read.") from None
        reading = store.page_readings(att.id, att.sha256).get(p)
        boxes = found["regions"]
        model_text = (reading.get("model_text") or "") if reading is not None else None
        if reading is not None:
            try:
                sure = json.loads(reading.get("comparison") or "{}").get("sure")
            except (ValueError, AttributeError):
                sure = None
            boxes = page_view.with_model(boxes, model_text, sure if isinstance(sure, dict) else None)
        else:
            boxes = [{**box, "model": None} for box in boxes]
        own = store.page_fixes(att.id, att.sha256, page=p)
        learnt = senders.fixes_for(store, email, not_attachment=att.id)
        hidden: list[dict] = []
        # A PDF's own text is exact: a word fixed on a scan from the same sender isn't put on it.
        boxes = fixes.apply(boxes, own, learnt if found["source"] == "ocr" else [])
        known_fields = [att.extracted_fields, email.extracted]
        extracted = {
            "invoices": [value for fields in known_fields for value in fields.invoice_numbers],
            "pos": [value for fields in known_fields for value in fields.po_numbers],
            "due_dates": [value for fields in known_fields for value in fields.due_dates],
            "vendors": [*(value for fields in known_fields for value in fields.vendor_candidates), email.sender_name or ""],
        }
        try:
            seen = page_view.found_tables(settings, data, att.filename, p, sha256=att.sha256) if boxes else None
            on_page = page_details.page_tables(boxes, found["source"], att.extracted_text or "", p, model_text, seen)
            on_page = fixes.tables(boxes, on_page, own, learnt, hidden=hidden)
            details = page_details.key_details(boxes, found["source"], model_text, extracted)
            app, lines = att.extracted_fields.pay_app, []
            if app and app.get("page") == p and app["lines"]:
                # A pay application's lines say what its subtotal and total would only confuse.
                lines = page_details.pay_app_rows(boxes, app, att.extracted_fields.currency_of(app["lines"].get("due")))
                details = [row for row in details if row["label"] not in ("Subtotal", "Tax", "Total due")]
            details = page_details.with_taught(details, boxes, [fix for fix in own if fix["kind"] == "field"]) + lines
        except Exception:
            # Tables and details only help to read the page; the page and its boxes still show without them.
            log.exception("Couldn't find the tables and key details on page %s of %s", p, att.filename)
            on_page, details = [], []
        return {
            "page": p,
            "pages": pages,
            "width": width,
            "height": height,
            "source": found["source"],
            "reason": found["reason"],
            "regions": boxes,
            "model_name": (vision.reader_name(reading.get("model") or "") or "The vision model") if reading is not None else "",
            "tables": on_page,
            # Outlines left out because you said so of one on another of this sender's files.
            "hidden_tables": hidden,
            "fields": details,
            "fixes": len(own),
            # Fields taught on this page (teach.py), drawn where they were shown.
            "taught": [
                {
                    "id": fix["id"],
                    "field": fix["now"],
                    "label": teach.FIELDS.get(fix["now"], fix["now"]),
                    "value": fix["was"],
                    "printed": (fix.get("anchor") or {}).get("label") or "",
                    "box": {key: fix[key] for key in ("x", "y", "w", "h")},
                }
                for fix in own
                if fix["kind"] == "field"
            ],
            "teachable": [{"value": key, "label": label} for key, label in teach.FIELDS.items()],
        }

    @api.get("/mail/{email_id}/files/{n}/pages/{p}/regions")
    def mail_file_regions(email_id: str, n: int, p: int):
        """Where each piece of the page's text was read, how sure the reading is, and what the vision model read
        there (when it has read the page); the tables on the page and the invoice's key details, each tied to its
        boxes; and what the user fixed on it."""
        email, att, data = page_file(email_id, n)
        return page_state(email, att, data, p)

    @api.post("/mail/{email_id}/files/{n}/pages/{p}/fixes")
    def mail_file_fix(email_id: str, n: int, p: int, data_in: dict = Depends(json_body)):
        """Keep a fix made on the page: {kind: "text", region: index, now: "what the page says"}, or {kind: "table"
        | "not_table", box: {x, y, w, h}}. It shows at once, and is learnt for the sender's later files."""
        email, att, data = page_file(email_id, n)
        kind = str(data_in.get("kind") or "")
        if kind not in fixes.KINDS:
            raise HTTPException(status_code=400, detail="That isn't something that can be fixed on a page.")
        state = page_state(email, att, data, p)
        boxes = state["regions"]
        if kind == "text":
            index = data_in.get("region")
            now = str(data_in.get("now") or "")
            if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(boxes):
                raise HTTPException(status_code=400, detail="That box isn't on this page any more. Open the page again.")
            if not now.strip():
                raise HTTPException(status_code=400, detail="Type what the page says there.")
            fix = fixes.text_fix(boxes[index], now, boxes)
            fix_id = store.add_page_fix({**fix, "attachment_id": att.id, "sha256": att.sha256, "page": p, "sender": email.sender_email})
            readings = store.page_readings(att.id, att.sha256)
            if fix_id in fixes.not_placed(vision.shown_text(store.stored_text(att.id) or "", readings), store.page_fixes(att.id, att.sha256)):
                left = "what you typed is written under the page in it" if p in readings else "its text is as it was"
                message = f"Fixed on this page. Where “{fix['was']}” is in the file's text couldn't be told, so {left}."
            else:
                message = "Fixed. The file's text has it now."
            if state["source"] == "ocr" and fixes.learnable(fix["was"], fix["now"]):
                message += " The same word is put right on the Page tab of this sender's later scans."
            message += read_fixed(email.id, n)
            return {"ok": True, "id": fix_id, "message": message}
        elif kind == "field":
            from controller_inbox.pipeline import sent_date

            field = str(data_in.get("field") or "")
            anchor_day = sent_date(email.received_at, settings, fallback=board_date())
            try:
                fix = teach.field_fix(boxes, data_in.get("box") or {}, field, as_of=anchor_day)
            except (TypeError, KeyError, ValueError) as exc:
                detail = str(exc) if isinstance(exc, ValueError) and " " in str(exc) else "Drag a box round the value."
                raise HTTPException(status_code=400, detail=detail) from None
            had = (att.extracted_fields.taught.get(field) or {}).get("label") or ""  # the label that read this file until now
            fix = teach.overruling(teach.learnable(fix, att.extracted_text or "", as_of=anchor_day), att)
            overruled = fix["anchor"].get("overrules") or ""
            fix_id = store.add_page_fix({**fix, "attachment_id": att.id, "sha256": att.sha256, "page": p, "sender": email.sender_email})
            label = fix["anchor"]["label"]

            def learn() -> tuple[Any, int]:
                taught = teach.teach_file(store, settings, email, n, field, fix["anchor"]["value"], label=label)
                return taught, teach.spread(store, settings, taught.sender_email, not_email=taught.id, as_of=board_date(), forget=field if overruled else "")

            email, others = learn()
            who = email.sender_name or email.sender_email or "this sender"
            message = f"{teach.FIELDS[field]} set to {fix['was']}."
            if label and teach.day_written(field, label):
                message += f" “{label}” is usually the day a file was written, so {who}’s next files that print a due date keep their own."
            elif label:
                message += f" Learned for {who}: their next files are read after “{label}”."
            elif fix["anchor"].get("unread"):
                message += f" The label beside it, “{fix['anchor']['unread']}”, doesn't lead to it in the file's text, so it's set for this file only."
            else:
                message += " No label was printed beside it, so it's set for this file only."
            if overruled and overruled != label:
                message += f" “{overruled}” had led to another value here, so it isn't used for them any more."
            if not label and not overruled and had and any(t["field"] == field and t["label"] == had for t in teach.templates(store, email)):
                message += f" Their other files are still read after “{had}”."
            if others:
                message += f" Also read again on {others} other email{'s' if others != 1 else ''} from them."
            return {"ok": True, "id": fix_id, "message": message, "field": field, "value": fix["was"]}
        else:
            box = data_in.get("box")
            try:
                fix = fixes.table_fix(boxes, box, kind)
            except (TypeError, KeyError, ValueError):
                raise HTTPException(status_code=400, detail="Draw a box round the table.") from None
            if kind == "table" and (fix["w"] < 0.02 or fix["h"] < 0.01):
                raise HTTPException(status_code=400, detail="That box is too small to hold a table. Drag across the whole table.")
            message = (
                "Table added. CloseDesk looks for it in the same place on this sender's later pages."
                if kind == "table"
                else "Outline removed. It won't be shown here again, or where the same lines are on this sender's later pages."
            )
        fix_id = store.add_page_fix({**fix, "attachment_id": att.id, "sha256": att.sha256, "page": p, "sender": email.sender_email})
        return {"ok": True, "id": fix_id, "message": message}

    def read_fixed(email_id: str, n: int) -> str:
        """The file read again after a figure on its page was fixed (or the fix taken back): its fields and the
        email's follow the text. What to add to the message about it."""
        email = store.get_email(email_id)
        if email is None or not 1 <= n <= len(email.attachments):
            return ""
        before = email.extracted.primary_amount
        email, changed = teach.read_fixed(store, settings, email, n, as_of=board_date())
        if not changed:
            return ""
        after = email.extracted.primary_amount
        if after != before and after is not None:
            return f" The email was read again from it: its amount is {email.extracted.primary_amount_text} now."
        return " The email's details were read again from it."

    @api.post("/mail/{email_id}/files/{n}/pages/{p}/fixes/{fix_id}/undo")
    def mail_file_fix_undo(email_id: str, n: int, p: int, fix_id: str):
        """Take back a fix made on this file."""
        email, att, _data = page_file(email_id, n)
        taken = next((fix for fix in store.page_fixes(att.id) if fix["id"] == fix_id), None)
        if not store.remove_page_fix(att.id, fix_id):
            raise HTTPException(status_code=404, detail="That fix was already taken back.")
        undo = store.keep_for_undo("fix", taken) if taken is not None else ""
        if taken is not None and taken["kind"] == "field":
            field = taken["now"]
            email = teach.untaught(store, settings, email, n, field, as_of=board_date())
            name = teach.FIELDS.get(field, "The field")
            still = (email.attachments[n - 1].extracted_fields.taught.get(field) or {}) if n <= len(email.attachments) else {}
            if still.get("by") == "you":
                # An earlier fix of the same field on this file is used again.
                return {"ok": True, "undo": undo, "message": f"Taken back. {name} is {teach.shown(field, str(still.get('value') or ''), email.attachments[n - 1].extracted_fields)} again, as you showed it before."}
            if any(t["field"] == field for t in teach.templates(store, email)):
                return {"ok": True, "undo": undo, "message": f"Taken back. {name} is read as the sender's other files taught it."}
            return {"ok": True, "undo": undo, "message": f"Taken back. {name} is read as before, and isn't learnt for this sender."}
        if taken is not None and taken["kind"] == "text":
            return {"ok": True, "undo": undo, "message": "Fix taken back." + read_fixed(email.id, n)}
        return {"ok": True, "undo": undo, "message": "Fix taken back."}

    @api.post("/mail/{email_id}/files/{n}/pages/{p}/fixes/restore")
    def mail_file_fix_restore(email_id: str, n: int, p: int, data_in: dict = Depends(json_body)):
        """Put back a fix just taken back, as it was, with what it taught."""
        email, att, _data = page_file(email_id, n)
        token = str(data_in.get("undo") or "")
        fix = store.kept_for_undo("fix", token)
        if fix is None or (fix["attachment_id"], fix["sha256"], fix["page"]) != (att.id, att.sha256, p):
            raise HTTPException(status_code=409, detail="That can't be put back any more. Make the fix again.")
        if not store.restore_page_fix(fix):
            raise HTTPException(status_code=409, detail="That box has been fixed again since, so the earlier fix stays out.")
        store.undone(token)
        if fix["kind"] == "field":
            # What the newest fix of the field says: a later one than this may still be there.
            field = fix["now"]
            anchor = [each for each in store.page_fixes(att.id) if each["kind"] == "field" and each["now"] == field][-1]["anchor"] or {}
            taught = teach.teach_file(store, settings, email, n, field, anchor.get("value") or "", label=anchor.get("label") or "")
            teach.spread(store, settings, taught.sender_email, not_email=taught.id, as_of=board_date(), forget=field if anchor.get("overrules") else "")
        return {"ok": True, "message": "Put back." + (read_fixed(email.id, n) if fix["kind"] == "text" else "")}

    @api.post("/mail/{email_id}/files/{n}/vision")
    def mail_file_vision(email_id: str, n: int, again: int = 0):
        """Read the file's pages with the vision model too, in the background (the process job). A file added to a
        conversation can be read too: the chat offers it like any other."""
        # A held email's file is refused by vision.start, which says why in its own reply.
        email, att = file_of(email_id, n, allow_locked=True, allow_chat=True)
        reply, status = vision.start(store, settings, job, email, att, n, again=bool(again))
        return JSONResponse(reply, status_code=status)

    @api.get("/tasks")
    def tasks(status: str = "open"):
        status = status if status in {"open", "done", "all"} else "open"
        today = board_date()
        statements.refresh(store, settings, wait=False)
        on_hold.refresh(store, settings)
        items = []
        listed = store.list_actions(status=None if status == "all" else status)
        copied = bills.copies(store, settings, today, [action for action, _email in listed])
        for action, email in listed:
            items.append(
                {
                    "id": action.id,
                    "email_id": email.id,
                    "title": action.title,
                    "detail": action.detail,
                    **dict(zip(("due", "due_label", "overdue"), task_day(action, today))),
                    "priority": action.priority.value,
                    "priority_label": IMPORTANCE_LABELS.get(action.priority, action.priority.value),
                    "status": action.status.value,
                    "subject": email.titled,
                    "sender": email.sender_name or email.sender_email,
                    "caution": fraud.doubted(email),
                    "locked": fraud.attachments_locked(email),
                    "copy": copied.get(action.id),
                    **_category(email.category),
                }
            )
        return as_it_is({"items": items, "status": status})

    @api.get("/fraud")
    def fraud_overview():
        today = board_date()
        checked = fraud.flagged(store, limit=-1)
        # Each email's importance, and whether it is held: a Caution email that is Critical or High has the edge of
        # its importance, and its word when Settings → Appearance asks, as in the mail lists.
        emails = store.get_emails([row["email_id"] for row in checked], brief=True)
        flagged = [
            {
                "id": row["email_id"],
                "subject": row["subject"] or "(no subject)",
                "sender": row["sender_name"] or row["sender_email"],
                "sender_email": row["sender_email"],
                "when": short_when(row["received_at"], settings.tz, today),
                "level": row["level"],
                "score": row["score"],
                "signals": row["why"],
                "cleared": "fraud_cleared" in row["flags"],
                "said_fraud": marked_fraud(row["flags"]),
                **_importance(emails.get(row["email_id"])),
            }
            for row in checked
        ]
        log = [
            {
                "event": row.get("event", ""),
                "email_id": row.get("email_id") or "",
                "subject": row.get("subject") or "",
                "sender_email": row.get("sender_email") or "",
                "when": format_when(row.get("at") or "", settings.tz),
                "note": row.get("note") or "",
                "level": row.get("level") or "",
                "score": row.get("score"),
            }
            for row in store.fraud_log(limit=25)
        ]
        trust = store.trust_entries()
        return {
            "flagged": flagged,
            "counts": store.flagged_counts(),
            # Said over the counts while mail is still being read and checked, or some can't be read, else "".
            "checking": fraud.not_all_checked(store),
            "log": log,
            "high_at": fraud.HIGH_AT,
            "caution_at": fraud.CAUTION_AT,
            "trusted_domains": len(settings.trusted_domain_list) + sum(1 for row in trust if row["kind"] == "domain" and row["verdict"] == "safe"),
            "trusted_senders": sum(1 for row in trust if row["kind"] == "sender" and row["verdict"] == "safe"),
            "reported": sum(1 for row in trust if row["verdict"] != "safe"),
        }

    @api.get("/coding")
    def coding(status: str = "review", q: str = "", limit: int = 500, offset: int = 0):
        """The AP invoices of a status, ``limit`` at a time from the first ``offset`` on; ``total`` is how many it has."""
        limit, offset = max(1, min(limit, 500)), max(0, min(offset, 10_000_000))
        status, rows, total = services.coding_rows(store, settings, status, q[:200], limit=limit, offset=offset)
        today = board_date()
        book = cost_codes.load(settings)
        counts = services.coding_counts(store, settings)
        copied = bills.copies_by_email(store, settings, today)
        # Each invoice's importance, and whether it is held as possible payment fraud (a coding confirmed before it was
        # held stays listed): its edge, and its word when Settings → Appearance asks, as in the mail lists.
        emails = store.get_emails([row["email_id"] for row in rows])
        return as_it_is({
            "status": status,
            "total": total,
            "counts": counts,
            "codebook_size": len(book.codes),
            "warnings": book.warnings,
            "items": [
                {
                    "id": row["email_id"],
                    "subject": row["subject"] or "(no subject)",
                    "sender": row["sender_name"] or row["sender_email"],
                    "when": short_when(row["received_at"], settings.tz, today),
                    "invoice": row["extracted"].invoice_label,
                    "amount_label": row["extracted"].primary_amount_text,
                    "codes": [{"code": item.get("code", ""), "description": item.get("description", "")} for item in row["codes"]],
                    "status": "waiting" if counts["waiting"] and row["status"] == "unmatched" else row["status"],
                    "copy": copied.get(row["email_id"]),
                    **_importance(emails.get(row["email_id"])),
                }
                for row in rows
            ],
        })

    @api.post("/coding/check")
    def coding_check():
        """Read the workbook again and look for its codes on every invoice, as "Check invoices again" asks."""
        cost_codes.ensure_workbook(settings)
        cost_codes.refresh(store, settings, force=True)
        return {"ok": True, "message": NOTICES["coding-checked"], "counts": services.coding_counts(store, settings)}

    @api.get("/vendor-of/{email_id}")
    def vendor_of(email_id: str):
        """The vendor page of an email's vendor: ``{"key"}``, "" when it has none."""
        email = known(email_id)
        links_ = vendor_page.links_of(store, settings, email.id, bills.paying(store, settings, email, board_date()))
        return {"key": links_["vendor"] or links_["sender"]}

    @api.get("/vendors")
    def find_vendors(q: str = ""):
        """The vendors a few words name, for the search box: ``{"items": [{key, name, where}]}``."""
        return {"items": vendor_page.find(store, settings, q[:200])}

    @api.get("/vendor/{key:path}")
    def vendor(key: str):
        """All that is known of one vendor (vendor_page.py)."""
        on_hold.refresh(store, settings)  # which of its tasks enter another copy of a bill
        found = vendor_page.page(store, settings, key, board_date())
        if found is None:
            raise HTTPException(404, vendor_page.NOBODY)
        return found

    @api.get("/bills")
    def bills_to_pay():
        """The AP invoices not marked done, by when they are due, with what each week adds up to (bills.py)."""
        found = bills.board(store, settings, board_date())
        compared = usual.attach_in_time(store, settings, [bill for group in found["groups"] for bill in group["bills"]], board_date())
        return as_it_is({**found, "compared": compared, "owed_to": bills.owed_to(found), "lately": bills.lately(store, settings, board_date()), "warned": bills.WARNED, "older": sort_again.older_said(store), "in_runs": pay_run.in_runs(store)})

    @api.get("/pay-runs")
    def pay_run_choices(run: int | None = None):
        """The bills to choose from for a payment run (or to change which the open ``run`` has), and the runs there are (pay_run.py)."""
        with service_errors(missing=NO_RUN):
            return as_it_is(pay_run.choices(store, settings, board_date(), run))

    @api.get("/pay-runs/{n}")
    def one_pay_run(n: int):
        with service_errors(missing=NO_RUN):
            return pay_run.view(store, settings, board_date(), n)

    @api.post("/pay-runs")
    def save_pay_run(data: dict = Depends(json_body)):
        """Make a run, or change an open one: ``{"bills": [{"id", "bill", "amount_label"}], "run": its number or null, "was": its made_of on the page}``."""
        n = data.get("run")
        with service_errors(missing=NO_RUN):
            return {"ok": True, "n": pay_run.save(store, settings, board_date(), data.get("bills"), n if n is None or type(n) is int else -1, was if isinstance(was := data.get("was"), str) else None)}

    @api.post("/pay-runs/{n}/{act}")
    def change_pay_run(n: int, act: str, data: dict = Depends(json_body)):
        """"paid": mark its bills done, with ``seen`` from the page; "unpaid" undoes that. "aside" puts it away, "open" takes it up again."""
        said: dict[str, Any] = {}
        with service_errors(missing=NO_RUN):
            if act == "paid":
                said = pay_run.mark_paid(store, settings, board_date(), n, str(data.get("seen") or ""))
            elif act == "unpaid":
                said = pay_run.undo_paid(store, settings, board_date(), n)
            elif act in ("aside", "open"):
                pay_run.set_aside(store, n, undo=act == "open")
            else:
                raise HTTPException(404, "There is no such step.")
        return {"ok": True, **said, "counts": store.counts()}

    @api.post("/bills/old/done")
    def old_bills_done(data: dict = Depends(json_body)):
        """Mark the long past due bills done, or put back the ones it marked (``undo``: those it answered with)."""
        undo = data.get("undo")
        if isinstance(undo, list):
            services.restore_bills(store, settings, undo, board_date())
            return {"ok": True, "bills": [], "counts": store.counts()}
        return {"ok": True, "bills": services.clear_old_bills(store, settings, board_date()), "counts": store.counts()}

    @api.post("/bills/mark")
    def mark_bill(data: dict = Depends(json_body)):
        """One bill done, not a bill, or put back: ``{"id": its email, "bill": its key, "mark": "done"|"not_bill"|""}``.
        ``copies`` with Put back: the other copies of it marked done come back too, and ``with`` says which."""
        with service_errors(missing="That email isn't here any more."):
            email_id, bill, mark = (str(data.get(name) or "") for name in ("id", "bill", "mark"))
            if data.get("copies") is True and not mark:
                said = services.put_bill_back(store, settings, email_id, bill, board_date())
            else:
                said = services.mark_bill(store, settings, email_id, bill, mark, board_date())
        return {"ok": True, **said, "call": said["email_done"] and store.call_left(str(data["id"])), "counts": store.counts()}

    @api.get("/month-end")
    def month_end_page(month: str = ""):
        """What to look at before a month is closed: not here yet, came later, still open (month_end.py)."""
        today = board_date()
        return {**month_end.view(month_end.board(store, settings, today, month_end.month_of(month, today))), "finance": active_profile(settings, store) == "finance"}

    @api.post("/month-end/mark")
    def mark_month_end(data: dict = Depends(json_body)):
        """Tick a row of a month's page, or keep a note on it: ``{"month": "2026-11", "item": the row's, "ticked": true or
        false, "note", "was": the note the writing started from, "amount": the one the row showed}``; what is left out stays."""
        ticked, note, amount, was = data.get("ticked"), data.get("note"), data.get("amount"), data.get("was")
        with service_errors():
            found = month_end.mark(store, settings, board_date(), str(data.get("month") or ""), str(data.get("item") or ""), ticked=ticked if isinstance(ticked, bool) else None, note=note if isinstance(note, str) else None, amount=amount if isinstance(amount, str) else None, was=was if isinstance(was, str) else None)
        return {"ok": True, **found}

    @api.post("/bills/pay")
    async def pay_mark(request: Request):
        """What you say about paying one bill (``services.mark_paying``): ``{"id": its email, "bill": its key, "state":
        "hold"|"ok"|"lifted"|"not"|"undo", "who", "day", "reason", "note": the colleague's email a hold is taken from}``.
        With a note, "bill" can be "all": every bill the note may be about."""
        data = await json_body(request)
        text = {name: str(data.get(name) or "") for name in ("id", "bill", "state", "who", "day", "reason", "note")}
        with service_errors():
            notice = services.mark_paying(
                store, settings, text["id"], text["bill"], text["state"], board_date(), who=text["who"], day=text["day"], reason=text["reason"], note_id=text["note"],
            )
        return {"ok": True, "message": NOTICES[notice], "counts": store.counts()}

    @api.get("/digest")
    def digest(date: str = ""):
        try:
            view = services.digest_view(store, board_date(), date)
        except Missing:
            raise HTTPException(status_code=404, detail=f"No digest saved for {date}") from None
        show_left(store, view, settings.tz)
        current = view["current"]
        return as_it_is({
            "date": current,
            "payload": view["payload"],
            "markdown": (view["row"] or {}).get("markdown", ""),
            "history": view["dates"][:12],
            "newer": view["newer"],
            "older": view["older"],
            # Each of those days as it is said: "Mon Dec 21".
            "said": {day: day_words(day, board_date()) for day in {current, view["newer"], view["older"], *view["dates"][:12]} if day},
            "printable": f"/digest/{current}.html" if current else "",
            # Only today's can be written again; what was done since it was written is still on it.
            "today": current == board_date().isoformat(),
            "written": written_at((view["row"] or {}).get("generated_at", ""), settings.tz),
        })

    @api.post("/digest/rebuild")
    def digest_rebuild():
        """Write today's digest again, as it is now."""
        services.write_digest(store, settings, board_date(), datetime.now(settings.tz))
        return {"ok": True, "counts": store.counts()}

    # Changes. The classic forms post to their own routes; these do the same work for the workspace.

    @api.post("/mail/{email_id}/done")
    def mail_done(email_id: str, data: dict = Depends(json_body)):
        done = bool(data.get("done", True))
        with service_errors():
            bills_off = services.bills_leaving(store, settings, email_id, board_date()) if done else 0
            tasks = services.mark_done(store, email_id, done)
        # Put away until later before it was done: away again, until that day.
        until = "" if done else later.shown(store, email_id, board_date())
        return {"ok": True, "done": done, "tasks": tasks, "bills": bills_off, "keep": bool(bills_off) and not fraud.attachments_locked(store.get_email(email_id)), "call": done and store.call_left(email_id), "counts": store.counts(), **({"message": f"Put away until {until} again."} if until else {})}

    @api.post("/mail/{email_id}/keep-to-pay")
    def mail_keep_to_pay(email_id: str):
        """Its bills, taken off Bills to pay by marking it done, are to pay again; its tasks stay done."""
        with service_errors():
            tasks = services.keep_to_pay(store, email_id)
        return {"ok": True, "tasks": tasks, "counts": store.counts()}

    @api.post("/tasks/{action_id}")
    def task_status(action_id: str, data: dict = Depends(json_body)):
        status = str(data.get("status") or "")
        with service_errors(missing="That task isn't here any more."):
            did = services.set_task_status(store, settings, action_id, status, board_date(), undo=bool(data.get("undo")))
        if did.get("waits"):
            day = later.day_label(date.fromisoformat(did["waits"]), board_date())
            return {"ok": True, "status": "snoozed", "message": f"Its email is put away until {day}: the task comes back with it.", "counts": store.counts()}
        return {"ok": True, "status": status, **did, "counts": store.counts()}

    @api.post("/files-not-read/ok")
    def files_not_read_ok(data: dict = Depends(json_body)):
        """The files that couldn't be read have been seen: they go from Today, and stay in their folder."""
        unread_files.ok(store, str(data.get("to") or ""))
        return {"not_read": services.not_read(store, settings)}

    @api.post("/mail/{email_id}/copy")
    def mail_copy(email_id: str, data: dict = Depends(json_body)):
        """An email with another's invoice number: "same", close this copy, or "different", two bills (same_bill.py)."""
        with service_errors():
            notice = same_bill.answer(store, settings, email_id, str(data.get("answer") or ""))
        return {**answer(notice), "counts": store.counts()}

    @api.post("/mail/{email_id}/needs-me")
    async def mail_needs_me(request: Request, email_id: str):
        """Put an email CloseDesk filed on Today until it is dealt with (``{"on": true}``), or take that back."""
        data = await json_body(request)
        with service_errors():
            today_page.needs_me(store, email_id, bool(data.get("on", True)), board_date())
        return {"ok": True, "counts": store.counts()}

    @api.post("/today/filed/done")
    async def filed_done(request: Request):
        """Mark done the filed emails the page showed (``ids``), or put back the ones it marked (``undo``: their ids, or true for
        all of today's). ``folder``: they are from a folder's list, not from Today's line."""
        data = await json_body(request)
        undo, ids = data.get("undo"), data.get("ids")
        if undo is True or isinstance(undo, list):
            with service_errors():
                today_page.undo_filed(store, board_date(), None if undo is True else [str(one) for one in undo])
            return {"ok": True, "ids": [], "counts": store.counts()}
        wanted = [str(one) for one in ids] if isinstance(ids, list) else []
        return {"ok": True, "ids": today_page.mark_filed_done(store, settings, board_date(), wanted, folder=data.get("folder") is True), "counts": store.counts()}

    @api.post("/mail/{email_id}/fraud")
    def mail_fraud(email_id: str, data: dict = Depends(json_body)):
        with service_errors():
            notice = services.fraud_verdict(
                store, settings, email_id, str(data.get("choice") or ""), str(data.get("note") or "")[:300], now=board_now(), job=job,
                asked=data.get("release") is True,
            )
        return answer(notice)

    @api.post("/mail/{email_id}/category")
    def mail_category(email_id: str, data: dict = Depends(json_body)):
        with service_errors():
            notice = services.correct_category(
                store, settings, email_id, str(data.get("category") or ""), str(data.get("reason") or "")[:500], now=board_now(),
                release=data.get("release") is True,
            )
        return answer(notice)

    @api.post("/lessons/{correction_id}/forget")
    def lesson_forget(correction_id: str, data: dict = Depends(json_body)):
        """Take back what a correction teaches about its sender's other mail."""
        with service_errors(missing="That correction is no longer there."):
            return {"ok": True, "message": services.forget_lesson(store, settings, correction_id, asked=data.get("release") is True)}

    @api.post("/mail/{email_id}/coding")
    def mail_coding(email_id: str, data: dict = Depends(json_body)):
        # "codes": those picked; "shown", when the suggestion is confirmed: the codes the page suggested.
        codes, shown = ([str(code) for code in data[name]][:500] if isinstance(data.get(name), list) else None for name in ("codes", "shown"))
        with service_errors():
            notice = services.code_invoice(store, settings, email_id, codes, shown=shown)
        return answer(notice)

    @api.post("/mail/{email_id}/statement")
    async def mail_statement(request: Request, email_id: str):
        """"We have it" on an invoice of a vendor's statement (statements.py), or no longer."""
        data = await json_body(request)
        have = data.get("have") is not False
        with service_errors():
            await run_in_threadpool(statements.have, store, settings, known(email_id), str(data.get("number") or "")[:80], have, board_date())
        return answer("statement-have" if have else "statement-have-not")

    @api.post("/mail/{email_id}/findings/clear")
    def mail_findings_clear(email_id: str):
        with service_errors():
            notice, undo = services.clear_findings(store, email_id)
        return {**answer(notice), "undo": undo}

    @api.post("/mail/{email_id}/findings/restore")
    def mail_findings_restore(email_id: str, data: dict = Depends(json_body)):
        with service_errors():
            notice = services.restore_findings(store, email_id, str(data.get("undo") or ""))
        return answer(notice)

    @api.post("/process")
    def process():
        started = services.start_processing(store, settings, job) == "processing"
        return {"ok": True, "started": started, "job": job.snapshot()}

    # The first set-up (static/ui/setup.js, first_setup.py). What Outlook and the local model are doing is asked at
    # /api/setup/outlook and /api/setup/model; "outlook" and "model" here are what is known without them.

    def setup_view() -> dict[str, Any]:
        snapshot = job.snapshot()
        counts = store.counts()
        real = store.real_mail_count()
        answers = first_setup.state(store)
        model = check_model(settings)
        stands = app.state.model_ready.known(model)
        waiting, mark = first_setup.waiting(store, settings)
        return {
            "whose": first_setup.whose(store, settings),
            "answers": {step: answers[step] for step in ("calendar", "model")},
            "left": first_setup.left(store, settings, model_ready=model.active, model=stands),
            "emails": counts["emails"],
            "own": real,
            "waiting": waiting,
            "waiting_mark": mark,
            "drop_folder": str(settings.inbox_incoming),
            "copies": first_setup.copies(store),
            "outlook": first_setup.outlook_now(store, settings, snapshot),
            "model": stands,
            # The side bar's lines as of this look, which stand beside the page.
            "standing": connections.lines(store, settings, stands, snapshot),
            "not_read": services.not_read(store, settings),
            "job": {**snapshot, "stage_label": STAGES.get(snapshot["stage"], snapshot["stage"])},
        }

    @api.get("/setup")
    def setup_now():
        # Which of the steps' own addresses this CloseDesk answers, so that the page asks for no other.
        return {**setup_view(), "has": setup_answers()}

    @api.post("/setup")
    def setup_answer(data: dict = Depends(json_body)):
        """An answer to the calendar's or the model's step ({"step", "answer": "later", "yes" or ""}), or
        {"close": true}: Today stops mentioning the set-up."""
        if _yes(data.get("close")):
            first_setup.close(store, settings)
        else:
            try:
                first_setup.answer(store, settings, str(data.get("step") or ""), str(data.get("answer") or ""))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from None
            if data.get("step") == "model" and data.get("answer") == "later":
                app.state.model_ready.not_now()
        return setup_view()

    @api.post("/setup/mail")
    async def setup_mail(request: Request, name: str = ""):
        """One file added on the set-up (its bytes are the body), saved into the drop folder as one added anywhere else is
        (mail_drop.py). Reading what lies there is /api/process."""
        with tempfile.SpooledTemporaryFile(max_size=8_000_000) as data:
            size = 0
            try:
                async for part in request.stream():
                    size += len(part)
                    if size > mail_drop.MAX_ONE:
                        break
                    data.write(part)
                data.seek(0)
            except OSError as exc:  # kept on the disk while it comes in
                raise HTTPException(status_code=507, detail=trouble.said(exc, settings.data_dir) or "The file couldn't be saved. Try again.") from exc
            path, why = await run_in_threadpool(mail_drop.save, settings, name or "file", data, size)
        if path is None:
            raise HTTPException(status_code=400, detail=why)
        return {"ok": True, "file": path.name}

    @api.post("/sort-again")
    def sort_mail_again(data: dict = Depends(json_body)):
        """Today's question whether to sort the mail an older version read again ({answer: "yes" or "no"}), and
        Settings' button for it ("yes")."""
        with service_errors():
            notice = services.answer_sorting(store, settings, job, str(data.get("answer") or ""))
        return {"ok": True, "started": notice == "sorting", "message": NOTICES[notice], "job": job.snapshot()}

    @api.post("/process/stop")
    def process_stop():
        """A vision read stops before its next page; a file's summary or a related-mail question is hung up on."""
        notice = services.stop_processing(job)
        return {"ok": True, "stopping": bool(notice), **({"message": NOTICES[notice]} if notice else {})}

    # Settings: everything the classic Setup page shows and changes.

    def context_note(model) -> dict[str, Any]:
        """The line under the model saying whether its context window holds whole attachments, as Setup words it."""
        return model_fit.context_line(settings, model)

    def settings_state(recheck: bool = False) -> dict[str, Any]:
        if recheck:
            semantic.forget_model()
        model = check_model(settings, use_cache=not recheck)
        choice = model_roles.chat_choices(settings, model)
        search = semantic.coverage(store, settings)
        counts = store.counts()
        snapshot = job.snapshot()
        return {
            "standing": connections.lines(store, settings, app.state.model_ready.known(model), snapshot),
            "appearance": appearance.current(store),
            "profile": {"current": active_profile(settings, store), "choices": [{"value": key, "label": label} for key, label in PROFILES.items()]},
            "timezone": {
                "choice": settings.timezone,
                "options": setup["timezone_options"](settings.timezone),
                "zone": settings.tz.key,
                "zone_name": zone_name(effective_timezone(settings.timezone)),
                "offset": offset_label(settings.tz),
                "daylight": on_daylight_time(settings.tz),
                "now_local": now_words(settings.tz),
            },
            "model": {
                "mode": model.mode,
                "active": model.active,
                "reachable": model.reachable,
                "describe": model.describe(),
                "base_url": model.base_url,
                "configured_url": settings.llm_base_url,
                "elsewhere": model.elsewhere,
                "error": model.error,
                "loaded": list(model.loaded if model.lm_studio else model.models),
                "server": "LM Studio" if model.lm_studio else "the model server",
            },
            # LM Studio getting ready by itself, and the two choices about it (model_ready.py).
            "lm_studio": app.state.model_ready.choices(),
            "models": model_roles.models_in_use(settings, status=model),
            # The context and the wait CloseDesk chose for the model answering (model_fit), with the user's own wait.
            "fit": model_fit.describe(store, settings, model),
            "chat": None
            if choice is None
            else {
                "pinned": choice["pinned"],
                "env_model": settings.llm_model if choice["pinned"] else "",
                "current": choice["current"],
                "models": [
                    {"key": key, "loaded": key in choice["loaded"], "too_big": choice["too_big"].get(key, "")} for key in choice["models"]
                ],
                "min_context_tokens": settings.min_context_tokens,
                "tip": model_choice.recommendation(settings, store, model),
            },
            "context": {
                "steps": [agent.context_capacity(tokens, settings.chat_max_tokens) for tokens in agent.CONTEXT_STEPS],
                "step": nearest_step(settings.min_context_tokens),
                "window": context_note(model),
            },
            "vision": {**setup["vision_setup"](model), "minutes_per_run": round(settings.vision_minutes_per_run)},
            "table_finder": table_finder.describe(settings),
            "search": {**search, "indexed_label": format_when(search.get("indexed_at") or "", settings.tz)},
            "ocr_engine": ocr.engine_name(),
            "ocr_missing": "" if ocr.engine_name() else ocr.missing_note(),
            "folders": {
                "inbox": str(settings.inbox_incoming.parent),
                "incoming": str(settings.inbox_incoming),
                "attachments": str(settings.inbox_attachments),
                "processed": str(settings.inbox_processed),
                "extracted": str(settings.inbox_extracted),
                "failed": str(settings.inbox_failed),
            },
            "runs": {name: format_when(store.get_state(key) or "", settings.tz) for name, key in RUN_STATES.items()},
            "graph_configured": settings.graph_configured,
            "graph_note": (store.get_state(GRAPH_NOTE_KEY) or "") if settings.graph_configured else "",
            "graph_sign_in": app.state.graph_sign_in.view(store, settings),
            "outlook": outlook_settings(),
            "corrections": store.correction_count(),
            "corrections_file": str(settings.training_path),
            "lessons": [{**row, "when": format_when(row["created_at"], settings.tz)} for row in learn.lessons_view(store)],
            "cost_codes": {"workbook": str(cost_codes.workbook_path(settings)), "counts": services.coding_counts(store, settings)},
            "sample": {
                "emails": counts["emails"],
                "is_sample": bool(counts["emails"]) and not store.real_mail_count(),
                # Loading the sample erases the mail there, so it is offered only when that is none of yours.
                "can_load": not (counts["emails"] and store.real_mail_count()),
            },
            "job": {**snapshot, "stage_label": STAGES.get(snapshot["stage"], snapshot["stage"])},
            "sort_again": sort_again.describe(store),
            "backups": backups.describe(store, settings),
            "about": {
                "version": version.label(), "python": platform.python_version(), "folder": str(version.ROOT),
                # "Add the CloseDesk shortcut again" (Windows and macOS).
                "shortcut": shortcut.offer(),
            },
            # "waits": what Update now waits for, in a sentence (not for what CloseDesk reads by itself).
            "update": {**updates.status(store, settings), "waits": updates.waits_for(app.state)},
        }

    def saved(notice: str, **extra) -> dict[str, Any]:
        return {"ok": True, "notice": notice, "message": NOTICES.get(notice, "Saved."), **extra}

    def refused(notice: str, status_code: int = 409) -> HTTPException:
        return HTTPException(status_code=status_code, detail=NOTICES[notice])

    @api.get("/settings")
    def settings_get(recheck: int = 0):
        return settings_state(recheck=bool(recheck))

    @api.post("/update")
    async def update_now(request: Request):
        """Settings' Update button (or the question's Update now): CloseDesk stops once this is answered, and its
        launcher fetches the newest version and starts it again. The page then waits for /health to answer from
        another start (``run``) of this CloseDesk (``whose``: never another person's that opened on the port
        meanwhile). ``commit`` (optional): the version the page showed; refused once CloseDesk was updated since (a
        second tab, say)."""
        data = await json_body(request)
        shown = str(data.get("commit") or "")
        why = await run_in_threadpool(updates.stop_to_update, app.state, updates.state_for_update(job.snapshot()), shown=shown)
        if why:
            raise HTTPException(status_code=409, detail=why)
        return {
            "ok": True, "message": updates.updating_message(app.state), "commit": version.running()[0],
            "run": app.state.run, "whose": version.whose(), "other": updates.OTHER_HERE,
        }

    @api.get("/update/question")
    def update_question():
        """The question the first page shown asks each time CloseDesk opens (updates.Question): whether a newer
        version is out and can be updated to now, and while GitHub is still being asked, to ask again shortly. ``run``:
        this start of CloseDesk, which Not now is for."""
        found = app.state.update_question.view(store, settings, updates.state_for_update(job.snapshot()), waits=updates.waits_for(app.state))
        return {**found, "run": app.state.run}

    @api.post("/update/question")
    def update_question_answer(data: dict = Depends(json_body)):
        """Not now: not asked again until CloseDesk opens again. (Update now is POST /api/update.)"""
        if data.get("answer") != "not-now":
            raise HTTPException(status_code=400, detail="Answer not-now, or update with /api/update.")
        app.state.update_question.answer()
        return {"ok": True}

    @api.post("/settings/shortcut")
    def settings_shortcut():
        """Settings' "Add the CloseDesk shortcut again": made again, opening this folder's CloseDesk (shortcut.py),
        whether it was deleted, moved or never made."""
        said = shortcut.make()
        if not said.ok:
            raise HTTPException(status_code=409, detail=said.message)
        return {"ok": True, "message": said.message}

    @api.post("/backup")
    def back_up():
        """Settings' "Back up now": the zip is made, then downloaded from ``download`` (what went wrong is said here)."""
        try:
            with doing(app.state.work, "backup"):
                path, said = backups.make_zip(store, settings)
        except RuntimeError as exc:
            raise HTTPException(status_code=507, detail=str(exc)) from None
        return {"ok": True, "message": said, "download": f"/backup.zip?file={path.name}"}

    @api.get("/settings/check")
    def settings_check():
        """The self-check the launchers run (``doctor``), for Settings: what is in order and what isn't."""
        from controller_inbox import doctor

        return {"checks": [{"state": check.state, "text": check.text, "todo": check.todo} for check in doctor.checks(port=False, settings=settings)]}

    @api.post("/settings/profile")
    def settings_profile(data: dict = Depends(json_body)):
        try:
            set_profile(store, str(data.get("profile") or ""))
        except ValueError:
            raise HTTPException(status_code=400, detail="Choose General or Finance & accounting.") from None
        return saved("profile")

    @api.post("/settings/timezone")
    def settings_timezone(data: dict = Depends(json_body)):
        try:
            set_timezone(store, settings, str(data.get("zone") or "")[:100])
        except ValueError:
            raise HTTPException(status_code=400, detail="That time zone isn't on the list. Choose one from it.") from None
        return saved("timezone", tz=settings.tz.key)

    @api.post("/settings/chat-model")
    async def settings_chat_model(request: Request):
        data = await json_body(request)
        model = str(data.get("model") or "").strip()
        if not model:
            raise HTTPException(status_code=400, detail="Choose a model.")
        # Loading a model in LM Studio can take minutes: off the event loop, so other requests carry on meanwhile.
        notice = await run_in_threadpool(setup["switch_chat_model"], model)
        if notice == "chat-model-busy":
            raise refused(notice)
        if notice == "chat-model-failed":
            raise HTTPException(status_code=409, detail=f"{NOTICES[notice]} {setup['chat_problem']()}".strip())
        return saved(notice)

    # The local model getting ready by itself (model_ready.py): how it stands, and its one button.

    @api.get("/setup/model")
    def setup_model():
        return app.state.model_ready.view()

    @api.post("/setup/model")
    def setup_model_do(data: dict = Depends(json_body)):
        try:
            return app.state.model_ready.do(str(data.get("do") or ""), str(data.get("name") or ""))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @api.post("/settings/lm-studio")
    def settings_lm_studio(data: dict = Depends(json_body)):
        """Whether CloseDesk opens LM Studio by itself (``auto``), and with its window (``window``)."""
        chosen = {name: data[name] for name in ("auto", "window") if name in data}
        if not chosen or not all(isinstance(value, bool) for value in chosen.values()):
            raise HTTPException(status_code=400, detail="Say whether CloseDesk opens LM Studio, or whether with its window.")
        app.state.model_ready.choose(**chosen)
        return saved("lm-studio")

    @api.post("/settings/chat-model/keep")
    def settings_keep_chat_model(data: dict = Depends(json_body)):
        """Keep the model answering when another was suggested: it isn't suggested against again."""
        model = str(data.get("model") or "").strip()[:200]
        if not model:
            raise HTTPException(status_code=400, detail="Choose a model.")
        model_choice.keep(store, model)
        return saved("chat-model-kept")

    @api.post("/settings/model-wait")
    def settings_model_wait(data: dict = Depends(json_body)):
        """How long the chat waits for a model, in minutes (1 to 120), or with ``minutes`` null, automatic again."""
        model = str(data.get("model") or "").strip()[:200]
        minutes = data.get("minutes")
        try:
            model_fit.set_wait(store, model, None if minutes is None else model_fit.parse_minutes(minutes))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return saved("model-wait" if minutes is not None else "model-wait-auto")

    @api.post("/settings/vision")
    def settings_vision(data: dict = Depends(json_body)):
        model = data.get("model")
        try:
            vision.save_mode(settings, store, str(data.get("mode") or ""), None if model is None else str(model))
        except ValueError:
            raise HTTPException(status_code=400, detail="Choose Automatic, Only when I ask, or Off.") from None
        return saved("vision-saved")

    @api.post("/settings/table-finder")
    async def settings_table_finder(request: Request):
        """The one yes that downloads the table finder ({"on": true}), or its removal ({"on": false})."""
        on = (await json_body(request)).get("on")
        if not isinstance(on, bool):
            raise HTTPException(status_code=400, detail="Say whether to download the table finder or remove it.")
        # A download can take a minute: off the event loop.
        if on:
            with doing(app.state.work, "table-finder"):
                notice = await run_in_threadpool(table_finder.turn_on, settings)
        else:
            notice = await run_in_threadpool(table_finder.turn_off, settings)
        if notice not in ("table-finder-on", "table-finder-off"):
            raise refused(notice)
        return saved(notice)

    @api.post("/settings/context")
    async def settings_context(request: Request):
        data = await json_body(request)
        step = data.get("step")
        if not isinstance(step, int) or isinstance(step, bool):
            raise HTTPException(status_code=400, detail="Unknown context size")
        try:
            # A smaller minimum can reload the model in LM Studio, which takes minutes: off the event loop.
            notice = await run_in_threadpool(setup["save_context_step"], step)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        if notice == "context-reloaded":  # what the smaller minimum did to the model loaded in LM Studio
            return {**saved(notice), "message": f"{NOTICES[notice]} {setup['context_change']()}"}
        return saved(notice)

    @api.post("/settings/step-back")
    async def settings_step_back(request: Request):
        """Settings' "Reload with ..." after the model ran out of memory with the context CloseDesk gave it: LM Studio
        loads it again with the smaller context offered."""
        data = await json_body(request)
        try:
            # Loading a model in LM Studio can take minutes: off the event loop.
            said = await run_in_threadpool(local_llm.step_back_asked, settings, data)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        except local_llm.StepBackRefused as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return {"ok": True, "message": said}

    @api.post("/settings/index")
    def settings_index():
        notice = setup["start_indexing"]()
        if notice == "index-off":
            raise refused(notice, 400)
        if notice == "busy":
            raise HTTPException(status_code=409, detail="Already processing. Index again when it finishes.")
        return saved(notice, job=job.snapshot())

    # Classic Outlook, read only (outlook_desktop.py, outlook_sync.py).

    def outlook_settings() -> dict[str, Any]:
        setup = outlook_state.now(store, settings, job.snapshot())
        cfg = outlook_sync.config(store)
        try:
            last = json.loads(store.get_state(outlook_sync.LAST_RESULT_KEY) or "{}")
        except ValueError:
            last = {}
        # A failure that is over (Outlook is open again, or is being read), or none (it works offline, and was read): the
        # state says that, and it isn't shown as a sync that didn't work.
        failed = outlook_sync.last_failure(store)
        now = setup["said"] if failed or setup["state"] != "connected" or outlook_sync.gaps(store) else ""
        failed = {} if setup["state"] in ("connected", "reading") else failed
        seen = outlook_sync.calendar_seen(store)
        return {
            **cfg,
            # Connected before, the card stays whatever is found now: it says what is wrong, and Disconnect is on it.
            # So too on a computer without Windows, while a reading that was cut off waits for a Disconnect.
            "available": setup["state"] == "needs_yes" or (cfg["consent"] and (setup["state"] != "not_windows" or bool(outlook_sync.unsorted_since(store)))),
            "why": setup["said"],
            "setup": setup,
            "now": now,
            "intervals": list(outlook_sync.INTERVALS),
            "day_choices": list(outlook_sync.DAYS),
            "folder_list": outlook_sync.folder_list(store) if cfg["consent"] else [],
            "account": (store.get_state(outlook_sync.ACCOUNT_KEY) or "") if cfg["consent"] else "",
            "last_sync": format_when(store.get_state(outlook_sync.LAST_SYNC_KEY) or "", settings.tz),
            "last_result": outlook_sync.describe(last) if last else "",
            "last_error": failed.get("error", ""),
            "last_error_at": format_when(failed.get("at", ""), settings.tz),
            "copied": len(store.outlook_items()),
            "calendar_last": format_when(seen.isoformat() if seen else "", settings.tz),
            "shared": outlook_sync.shared_choices(store),
            "consented_label": format_when(cfg["consented_at"], settings.tz) if cfg["consented_at"] else "",
        }

    def must_be_connected() -> None:
        if not outlook_sync.config(store)["consent"]:
            raise HTTPException(status_code=409, detail="Connect Outlook first: CloseDesk reads Outlook only once you agree.")

    def outlook_agreed(calendar: bool) -> bool:
        """The person pressed Connect: CloseDesk reads their mail (and calendar, when they said yes to it too) from
        Outlook from now on. Returns whether the first reading started at once. Refused where there is no Outlook to
        read, so that no yes is kept for one that comes later."""
        state, why = outlook_state.cant_connect(store)
        if state and state != "blocked":  # a rule that may block it: tried, now that they asked for it
            raise HTTPException(status_code=409, detail=why)
        if outlook_sync.config(store)["consent"]:  # pressed twice, or in two windows: the calendar's yes isn't taken back
            if calendar:
                outlook_sync.set_calendar(store, True)
        else:
            outlook_sync.connect(store, calendar=calendar)
        started = job.start(outlook_job, about={"kind": "outlook"})
        if calendar and not started:
            read_calendar_soon()
        return started

    @api.post("/settings/outlook/connect")
    def settings_outlook_connect(data: dict = Depends(json_body)):
        """The user agreed in the prompt: CloseDesk reads their mail (and calendar, when ticked) from Outlook."""
        if not _yes(data.get("agreed")):
            raise HTTPException(status_code=400, detail="Agree to the prompt to connect Outlook.")
        started = outlook_agreed(_yes(data.get("calendar")))
        return {
            "ok": True,
            "message": "Connected. CloseDesk is copying your mail from Outlook now, and keeps it up to date while it's open."
            if started else "Connected. Your mail is copied from Outlook once the run in progress finishes.",
            "job": job.snapshot(),
        }

    @api.get("/setup/outlook")
    def setup_outlook():
        """How the connection to Outlook stands (outlook_state.py, and Microsoft 365 where the mail
        comes from there). Asking opens nothing and reads no mail."""
        return first_setup.outlook_now(store, settings, job.snapshot())

    @api.post("/setup/outlook")
    def setup_outlook_do(data: dict = Depends(json_body)):
        """What a person pressed on the set-up pages: "connect" is their yes to reading their mail (``calendar``: to
        their calendar too), "calendar_on" and "calendar_off" the calendar's alone, "again" tries again. Before the
        yes, "again" only looks at what is on this computer."""
        do = data.get("do")
        if do == "connect":
            outlook_agreed(data.get("calendar") is True)
        elif do in ("calendar_on", "calendar_off"):
            must_be_connected()
            outlook_sync.set_calendar(store, do == "calendar_on")
            if do == "calendar_on":
                read_calendar_soon()
        elif do == "again":
            if outlook_sync.config(store)["consent"] and outlook_state.cant_connect(store)[0] in ("", "blocked"):
                job.start(outlook_job, about={"kind": "outlook"})
        else:
            raise HTTPException(status_code=400, detail="Choose what to do with Outlook.")
        return first_setup.outlook_now(store, settings, job.snapshot())

    @api.post("/settings/outlook/disconnect")
    def settings_outlook_disconnect():
        outlook_sync.disconnect(store)
        return {"ok": True, "message": "Disconnected. CloseDesk no longer reads Outlook. The mail it copied stays here; meetings read from your Outlook calendar are gone from CloseDesk's calendar."}

    @api.get("/settings/colors")
    def settings_colors_now():
        """The colors and importance words in use now: a classic page shown again (Back, or its window brought to the
        front) asks, as the workspace's status check does."""
        return {"appearance": appearance.current(store)}

    @api.post("/settings/colors")
    def settings_colors(data: dict = Depends(json_body)):
        """Settings → Appearance: the colors for color blindness, and the importance on each email; each saved on its
        own, as its box is ticked."""
        colors, words = data.get("colors"), data.get("importance_words")
        if (colors is None and words is None) or (colors is not None and colors not in appearance.COLORS):
            raise HTTPException(status_code=400, detail="Choose the standard colors or the colors for color blindness.")
        look = appearance.save(store, colors=colors, importance_words=None if words is None else _yes(words))
        return saved("colors" if colors is not None else "importance-words", appearance=look)

    @api.post("/settings/text-size")
    def settings_text_size(data: dict = Depends(json_body)):
        """Settings → Appearance → Text size, saved as it is clicked."""
        try:
            look = appearance.save(store, text_size=str(data.get("size") or ""))
        except ValueError:
            raise HTTPException(status_code=400, detail="Choose Normal, Large or Larger.") from None
        return saved("text-size", appearance=look)

    @api.post("/settings/outlook/calendar")
    def settings_outlook_calendar(data: dict = Depends(json_body)):
        """The calendar's own yes; with ``of``, that other mailbox's calendar, each a yes of its own too."""
        must_be_connected()
        on, of = _yes(data.get("on")), data.get("of")
        if of is not None:
            if not outlook_sync.calendar_on(store):
                raise HTTPException(status_code=409, detail="Tick Read my calendar too first.")
            if of not in [row["name"] for row in outlook_sync.shared_choices(store)]:
                raise HTTPException(status_code=400, detail="That calendar isn't open in Outlook. Choose from the list.")
            others = [name for name in outlook_sync.shared_calendars(store) if name != of]
            outlook_sync.set_shared_calendars(store, [*others, of] if on else others)
            return {"ok": True, "message": f"The calendar of {of} is read with the next sync." if on else f"The calendar of {of} is no longer read."}
        outlook_sync.set_calendar(store, on)
        if on and _yes(data.get("now")):
            read_calendar_soon()
        return {"ok": True, "message": "Your Outlook calendar is read with your mail." if on else "The calendar is no longer read from Outlook.",
                "job": job.snapshot()}

    @api.post("/settings/outlook")
    def settings_outlook(data: dict = Depends(json_body)):
        must_be_connected()
        folders = data.get("folders")
        try:
            outlook_sync.save_config(
                store,
                auto=_yes(data.get("auto")),
                interval=int(data.get("interval", outlook_sync.DEFAULT_INTERVAL)),
                days=int(data.get("days", outlook_sync.DEFAULT_DAYS)),
                folders=[str(path)[:400] for path in folders][:200] if isinstance(folders, list) else [],
                subfolders=_yes(data.get("subfolders", True)),
            )
        except OverflowError:
            raise HTTPException(status_code=400, detail="Choose from the lists.") from None
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc) or "Choose from the lists.") from None
        auto = outlook_sync.config(store)["auto"]
        return {
            "ok": True,
            "message": "Saved. CloseDesk syncs Outlook when it starts and every "
            f"{outlook_sync.config(store)['interval']} minutes while it's open." if auto else "Saved. Outlook syncs only when you click Sync now.",
        }

    def check_outlook() -> dict[str, Any]:
        with outlook_desktop.connect() as session:
            infos = outlook_sync.remember_folders(store, session)
            account = session.account()
        mail = [info for info in infos if not info.trash]
        where = f" ({account})" if account else ""
        return {"ok": True, "message": f"Found classic Outlook{where}: {len(mail)} mail folder{'' if len(mail) == 1 else 's'}. Pick the ones to copy below."}

    @api.post("/settings/outlook/check")
    def settings_outlook_check():
        must_be_connected()
        try:
            return check_outlook()
        except outlook_desktop.OutlookUnavailable as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except Exception as exc:
            raise HTTPException(status_code=409, detail=f"Outlook didn't answer ({str(exc)[:200]}). Open Outlook and try again.") from None

    def outlook_job(progress, *, auto: bool = False) -> dict:
        from controller_inbox.overnight import RunBusy, outlook_run

        try:
            return outlook_run(store, settings, on_progress=progress, auto=auto, should_stop=lambda: job.stopping)
        except RunBusy:
            message = "Another run was processing mail, so Outlook wasn't synced. It syncs next time."
            return {"kind": "outlook", "message": message, "outlook": {}, "quiet": auto}

    reading_calendar = threading.Lock()

    def read_calendar_soon() -> None:
        """The first set-up's yes to the calendar: Outlook is read now, or as soon as the run under way is over (it can be
        past the calendar's turn already, with the model reading)."""

        def wanted() -> bool:
            return not getattr(app.state, "update_asked", False) and outlook_sync.calendar_on(store) and outlook_sync.calendar_read(store) is None

        def start() -> bool:
            return job.start(outlook_job, about={"kind": "outlook"})

        def wait() -> None:
            with reading_calendar:
                while wanted() and not start():
                    time.sleep(1)

        if outlook_desktop.available() or not wanted() or start() or reading_calendar.locked():
            return
        threading.Thread(target=wait, name="calendar-soon", daemon=True).start()

    @api.post("/outlook/sync")
    def outlook_sync_now():
        why = outlook_desktop.available()
        if why:
            raise HTTPException(status_code=409, detail=why)
        must_be_connected()
        started = job.start(outlook_job, about={"kind": "outlook"})
        if not started:
            raise HTTPException(status_code=409, detail="Already processing. Sync again when it finishes.")
        return {"ok": True, "started": True, "message": "Syncing Outlook. New mail shows up as it's copied.", "job": job.snapshot()}

    def outlook_ticker() -> None:
        """While CloseDesk is open: sync when automatic sync is on and its interval has passed, and sooner when the last
        one didn't work or the computer slept (outlook_pace.py). It never starts Outlook."""
        pace = Pace()
        while True:
            time.sleep(OUTLOOK_TICK_SECONDS)
            try:
                if getattr(app.state, "update_asked", False):  # stopping to update: the job wouldn't start anyway
                    return
                pace.look()
                if pace.stuck(outlook_sync.asking()):
                    outlook_sync.note_stuck(store)
                if outlook_desktop.available() or not outlook_sync.automatic(store) or job.snapshot()["state"] == "running":
                    continue
                trouble_now = outlook_sync.last_failure(store).get("kind", "")
                if not pace.go(due=outlook_sync.due(store), trouble=trouble_now, interval=outlook_sync.config(store)["interval"] * 60, is_open=outlook_is_open):
                    continue
                pace.tried()
                job.start(lambda progress: outlook_job(progress, auto=True), about={"kind": "outlook", "auto": True})
            except Exception:  # the next check tries again
                log.warning("Automatic Outlook sync check failed", exc_info=True)

    def start_ticker() -> None:
        if not outlook_desktop.available():
            threading.Thread(target=outlook_ticker, name="outlook-sync", daemon=True).start()

    # Started by ``cli._serve`` when the dashboard runs for real (not in tests).
    app.state.start_outlook_sync = start_ticker

    @api.post("/settings/graph-sign-in")
    def graph_sign_in_start():
        shown = app.state.graph_sign_in.start(store, settings)
        if shown["state"] == "failed":
            raise HTTPException(status_code=502, detail=shown["said"])
        return {"ok": True, "message": "Type the code at Microsoft to finish."}

    @api.get("/settings/graph-sign-in")
    def graph_sign_in_now():
        return app.state.graph_sign_in.view(store, settings)

    @api.post("/settings/sample")
    def settings_sample():
        notice = setup["load_sample_mailbox"]()
        if notice:
            raise refused(notice)
        return {"ok": True, "message": "The sample mailbox is loaded.", "counts": store.counts()}

    app.include_router(api)

    # The workspace's pages of their own, sent with no room for a list beside them, which would go again once the scripts
    # run (static/ui/main.js, ``shape``). So is Today while there is no mail.
    WHOLE_PAGES = {"digest", "settings", "setup", "trace", "vendor", "calendar", "month-end", "pay-run"}

    def workspace(request: Request, page: str = "") -> HTMLResponse:
        whole = page.split("/")[0] in WHOLE_PAGES or (page in ("", "today") and not store.counts()["emails"])
        return templates.TemplateResponse(
            request,
            "app.html",
            {"ui_version": UI_VERSION, "import_map": ui_import_map(), "tz": settings.tz.key, "appearance": appearance.current(store),
             "folder_warnings": request.app.state.folder_warnings(), "whole_page": whole},
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/app", response_class=HTMLResponse)
    def workspace_home(request: Request):
        return workspace(request)

    @app.get("/app/{rest:path}", response_class=HTMLResponse)
    def workspace_page(request: Request, rest: str):
        return workspace(request, rest)

