"""Sort my mail again: the mail stored by an older version, read as this one reads mail.

An update brings better rules, and mail already stored keeps what the old ones made of it: a payment you received is
still a bill to pay, a thank-you still a task. When stored mail was read by an older version (``models.READING_VERSION``,
kept with each email), Today asks once whether to sort it again, and Settings has the same button.

- Each email is read from what is stored: its text and the text of its files. No file is opened and no model asked.
- What you did stays: done, Later, the categories you chose, your fraud verdicts, ticked tasks, bills marked done or not
  a bill, cost codes, notes, and the values you showed on a file.
- Mail that is held stays held, whatever this version makes of it; only you let it go. Mail this version holds and the
  old one didn't is held from now on, as when you mark it as fraud.
- What the local model wrote stays with an email this version files the same way. One it files differently is filed by
  the rules, and waits for the model to read it again.
- One email at a time, each in one short write, and only when nothing changed it meanwhile: a click made while this
  runs is never lost. Stopped, or closed, it goes on where it was.
- How urgent an email was is judged by the day it was first read, as it was then: only what is read differently changes,
  not every bill that has come due since.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone

from controller_inbox import backups, fraud, learn, links, pipeline, teach
from controller_inbox.actions import received_day
from controller_inbox.config import Settings
from controller_inbox.models import READING_VERSION, ActionStatus, DocumentType, EmailRecord
from controller_inbox.reading import SAFEGUARD_SOURCES, is_corrected
from controller_inbox.store import Store, invoice_key

log = logging.getLogger(__name__)

ASKED_KEY = "sort_again_asked"  # the version Today asked about: not asked twice
RUN_KEY = "sort_again_run"  # what a run that isn't through has done so far
WHERE = "Settings"
# Left to the pages after each email, so they answer as quickly as before while this runs.
REST_SHARE, REST_AT_MOST = 0.3, 0.05
SAVE_EVERY = 5.0  # seconds between notes of how far a run is, for one that ends with no warning

Progress = Callable[[str, int, int, str], None]


def waiting(store: Store) -> int:
    """How many stored emails were read by an older version: none of the sample's, or an empty mailbox's."""
    return store.read_before_count() if store.real_mail_count() else 0


def offer(store: Store) -> dict | None:
    """What Today asks, once after an update; None when it was answered or there is nothing to sort again."""
    run = _run_so_far(store)
    cut_off = bool(run.get("going"))  # it never got to its end: CloseDesk was closed on it
    unfinished = cut_off or bool(run.get("stopped"))  # or you stopped it
    if (store.get_state(ASKED_KEY) == str(READING_VERSION) and not unfinished) or not (count := waiting(store)):
        return None
    if unfinished:
        how = "Sorting your mail again was cut off." if cut_off else "You stopped sorting your mail again."
        return {
            "count": count,
            "message": f"{how} Go on with the {_emails(count)} still to do?",
            "detail": "What you did with them stays: done, Later, your categories, and what you said about fraud.",
        }
    return {
        "count": count,
        "message": f"CloseDesk reads mail better now. Sort the {count:,} emails you have again?" if count > 1
        else "CloseDesk reads mail better now. Sort the email you have again?",
        "detail": "What you did with them stays: done, Later, your categories, and what you said about fraud.",
    }


def older_said(store: Store) -> str:
    """What Bills to pay says while some mail is as an older version read it; "" when none is. The list is left as it is:
    what may be no bill is for this version to read again, not to be guessed away."""
    if not waiting(store):
        return ""
    return (
        "Some mail was read by an older version of CloseDesk, so a receipt or a statement may be counted here as a bill, or a bill be missing. "
        f"{WHERE} → Sort my mail again reads it afresh. What you marked stays."
    )


def answered(store: Store) -> None:
    """Not now, or it began: Today doesn't ask again until a later version reads mail differently."""
    store.set_state(ASKED_KEY, str(READING_VERSION))
    run = _run_so_far(store)
    if any([run.pop("going", None), run.pop("stopped", None)]):
        store.set_state(RUN_KEY, json.dumps(run))


def describe(store: Store) -> dict:
    """What Settings says about it, in both interfaces."""
    left = waiting(store)
    done = _run_so_far(store).get("sorted", 0) if left else 0
    if not left:
        said = "Your mail was all read by this version." if store.real_mail_count() else ""
    elif done:
        said = f"{_emails(done)} sorted again so far, {left:,} still to go."
    else:
        said = f"{_emails(left)} {'was' if left == 1 else 'were'} read by an older version of CloseDesk. This one reads mail better."
    return {"left": left, "sorted": done, "message": said, "button": "Go on sorting" if done else "Sort my mail again"}


def _emails(count: int) -> str:
    return f"{count:,} email{'' if count == 1 else 's'}"


@dataclass(frozen=True)
class Was:
    """How an email that changed was filed before this run first read it."""

    folder: str
    amount: str
    held: bool
    open: frozenset[str]
    tasks: frozenset[str]
    days: dict[str, str | None]  # the due day of each task still to do, or put away with its email

    @classmethod
    def of(cls, email: EmailRecord) -> Was:
        return cls(email.folder, email.extracted.primary_amount_text, fraud.attachments_locked(email),
                   frozenset(item.id for item in email.actions if item.status == ActionStatus.OPEN), frozenset(item.id for item in email.actions),
                   {item.id: item.due_date for item in email.actions if item.status != ActionStatus.DONE})


@dataclass
class Changes:
    """What a run did, in plain numbers. An email looked at twice counts once: as it was before, and as it is."""

    sorted: int = 0
    failed: int = 0
    before: dict[str, Was] = field(default_factory=dict)

    def count(self, store: Store) -> dict[str, int]:
        found = {"sorted": self.sorted, "moved": 0, "amounts": 0, "tasks_gone": 0, "tasks_new": 0, "days": 0, "held": 0, "failed": self.failed}
        ids = list(self.before)
        for start in range(0, len(ids), 200):
            for email_id, email in store.get_emails(ids[start : start + 200]).items():
                was, now = self.before[email_id], Was.of(email)
                found["moved"] += now.folder != was.folder
                found["amounts"] += now.amount != was.amount
                found["tasks_gone"] += len(was.open - now.tasks)
                found["tasks_new"] += len(now.open - was.tasks)
                found["days"] += sum(now.days[task] != day for task, day in was.days.items() if task in now.days)
                found["held"] += now.held and not was.held
        return found


class Numbers:
    """Which emails have which invoice number, kept while the mail is sorted: looking through every email for each one
    would take longer the more there are."""

    def __init__(self, store: Store) -> None:
        self.store = store
        self.order = store.stored_order()
        self.of: dict[str, set[str]] = {}
        self.having: dict[str, set[str]] = {}
        self.first_heard = store.domains_first_heard()
        for email_id, number in store.invoice_numbers():
            self._add(email_id, number)

    def _add(self, email_id: str, number: str) -> None:
        self.of.setdefault(email_id, set()).add(number)
        self.having.setdefault(number, set()).add(email_id)

    def holders(self, invoice: str | None) -> list[str]:
        return sorted(self.having.get(invoice_key(invoice), ()), key=lambda email_id: self.order.get(email_id, 0)) if invoice else []

    def read_at(self, email: EmailRecord) -> str:
        """When it was read first: what you taught since on other mail isn't for it."""
        return email.created_at

    def earlier(self, email: EmailRecord, holders: list[str]) -> list[str]:
        """What it can be a repeat of: what was here when it was first read. The first copy of an invoice wasn't called a
        repeat of the second then, and isn't now; one that was stays compared with them all."""
        if "duplicate_invoice" in email.flags:
            return holders
        mine = self.order.get(email.id, 0)
        return [other for other in holders if self.order.get(other, 0) <= mine]

    def changed(self, email_id: str, conn) -> set[str]:
        """The email was written: the other emails with a number it had or has now."""
        had = self.of.pop(email_id, set())
        for number in had:
            self.having.get(number, set()).discard(email_id)
        for _, number in self.store.invoice_numbers([email_id], conn=conn):
            self._add(email_id, number)
        return {other for number in had | self.of.get(email_id, set()) for other in self.having.get(number, ())} - {email_id}


def said(counts: dict[str, int]) -> str:
    """"1,240 emails sorted again. 31 changed folder, 22 amounts were corrected, 9 tasks went, ..."."""
    def some(key: str, one: str, more: str) -> str:
        n = counts.get(key, 0)
        return "" if not n else f"1 {one}" if n == 1 else f"{n:,} {more}"

    parts = [part for part in (
        some("moved", "changed folder", "changed folder"),
        some("amounts", "amount was corrected", "amounts were corrected"),
        some("tasks_gone", "task went", "tasks went"),
        some("tasks_new", "task was added", "tasks were added"),
        some("days", "due day changed", "due days changed"),
        some("held", "is now held as possible payment fraud", "are now held as possible payment fraud"),
    ) if part]
    out = f"{_emails(counts.get('sorted', 0))} sorted again. {', '.join(parts) if parts else 'Nothing changed'}."
    if failed := counts.get("failed", 0):
        out += f" {_emails(failed)} couldn't be read again and {'stays' if failed == 1 else 'stay'} as {'it was' if failed == 1 else 'they were'}."
    return out


def _run_so_far(store: Store) -> dict:
    try:
        run = json.loads(store.get_state(RUN_KEY) or "{}")
    except ValueError:
        return {}
    return run if run.get("version") == READING_VERSION else {}


def run(
    store: Store, settings: Settings, *, on_progress: Progress | None = None, should_stop: Callable[[], bool] | None = None,
    now: datetime | None = None,
) -> dict:
    """Sort the stored mail again. Raises ``overnight.RunBusy`` while another run is going, and ``RuntimeError`` when no
    copy of the database could be made first (nothing was changed then)."""
    from controller_inbox.overnight import RunBusy, run_lock

    progress = on_progress or (lambda *_: None)
    stop = should_stop or (lambda: False)
    today = f"{(now or datetime.now(timezone.utc)).astimezone(settings.tz):%Y-%m-%d}"
    with run_lock(settings) as locked:
        if not locked:
            raise RunBusy()
        so_far = _run_so_far(store)
        if so_far.get("copied") != today:  # one that goes on the same day keeps the copy from before it began
            progress("copying", 0, 0, "")
            try:
                backups.fresh(store, settings)
            except RuntimeError as exc:
                raise RuntimeError(f"Your mail wasn't sorted again: a copy of it is made first, and that didn't work. {exc}") from exc
            so_far = {**so_far, "version": READING_VERSION, "copied": today}
            store.set_state(RUN_KEY, json.dumps(so_far))
        answered(store)
        done = Changes()
        left = len(store.read_before())
        if so_far.get("going") and "of" in so_far:  # cut off: its last note may be a few emails behind
            so_far["sorted"] = max(so_far.get("sorted", 0), so_far["of"] - left)
        of = left + so_far.get("sorted", 0)

        def total() -> dict[str, int]:
            return {key: value + int(so_far.get(key, 0)) for key, value in done.count(store).items()}

        def note() -> None:
            store.set_state(RUN_KEY, json.dumps({"version": READING_VERSION, "copied": today, "going": True, "of": of, **total()}))

        note()
        try:
            stopped = _sort(store, settings, done, progress, stop, now, note)
        finally:
            counts = total()
            store.set_state(RUN_KEY, json.dumps({"version": READING_VERSION, "copied": today, **counts}))
        left = waiting(store)
        if done.before or so_far.get("sorted"):  # also what a run cut off had changed
            progress("digest", 1, 1, "")
            _write_digest(store, settings, now)
        if stopped and left:
            store.set_state(RUN_KEY, json.dumps({"version": READING_VERSION, "copied": today, **counts, "stopped": True}))
            message = f"Stopped. {_emails(counts['sorted'])} sorted again so far, {left:,} still to go: go on in {WHERE}."
        else:
            message = said(counts)
            store.set_state(RUN_KEY, "")
        return {"kind": "sort", **counts, "left": left, "stopped": bool(stopped and left), "message": message}


def _sort(store: Store, settings: Settings, done: Changes, progress: Progress, stop: Callable[[], bool], now: datetime | None,
          note: Callable[[], None]) -> bool:
    """Every email read by an older version, the oldest first; then once more those that another one, read after them,
    changes. Returns whether it was stopped."""
    judged = _Judged(store, settings)
    waiting_ids = store.read_before()
    total = len(waiting_ids)
    noted, took = time.monotonic(), 0.0
    for look, ids in ((1, waiting_ids), (2, None)):
        ids = store.second_looks() if ids is None else ids
        for index, email_id in enumerate(ids, start=1):
            if stop():
                return True
            progress("sorting", index if look == 1 else total, total, "")
            began = time.monotonic()
            try:
                _one(store, settings, email_id, judged, done, look=look, now=now or datetime.now(timezone.utc))
            except sqlite3.Error:  # the database, not the email: said, and it goes on from here next time
                raise
            except Exception:  # it stays as it was filed, and isn't tried again at every start
                log.warning("Couldn't sort %s again", email_id, exc_info=True)
                store.set_read_version(email_id)
                done.failed += 1
            done.sorted += look == 1
            # Counting reads every email changed so far: less often as that takes longer.
            if time.monotonic() - noted >= SAVE_EVERY * (1 + 4 * took):
                counted = time.monotonic()
                note()
                noted = time.monotonic()
                took = noted - counted
            time.sleep(min(REST_AT_MOST, REST_SHARE * (time.monotonic() - began)))
    return False


class _AsItCame(Numbers):
    """``Numbers`` for mail that wasn't read in the order it came: each is compared with what came before it, however it
    was filed while the earlier mail wasn't here yet."""

    def __init__(self, store: Store) -> None:
        super().__init__(store)
        self.order = {email_id: place for place, email_id in enumerate(store.came_since(""))}

    def read_at(self, email: EmailRecord) -> str:
        """One filed as you had taught meanwhile was read after that, whenever it counts as stored."""
        return "" if "user_trained" in email.flags else email.created_at

    def earlier(self, email: EmailRecord, holders: list[str]) -> list[str]:
        mine = self.order.get(email.id, 0)
        return [other for other in holders if self.order.get(other, 0) <= mine]


def put_in_order(store: Store, settings: Settings, since: str, *, now: datetime, on_progress: Callable[[int, int], None] | None = None) -> None:
    """The mail stored since ``since`` (a stamp), which was read the newest first, filed as if it had been read in the
    order it came: each email judged by those before it, the oldest first, then once more those that another one, read
    after them, changes. What you did with it meanwhile stays. Cut off and done again from the
    start, it comes out the same."""
    judged, done = _Judged(store, settings, _AsItCame), Changes()
    ids, again = store.came_since(since), set()
    for look in (ids, None):
        if look is None:
            look = [email_id for email_id in ids if email_id in again]
        for place, email_id in enumerate(look, start=1):
            if on_progress and look is ids:
                on_progress(place, len(ids))
            began = time.monotonic()
            try:
                _one(store, settings, email_id, judged, done, look=2, now=now, again=again if look is ids else None)
            except sqlite3.Error:
                raise
            except Exception:  # it stays as it was filed
                log.warning("Couldn't put %s in order", email_id, exc_info=True)
            time.sleep(min(REST_AT_MOST, REST_SHARE * (time.monotonic() - began)))


class _Judged:
    """What each email is judged by, worked out again only after you said something new: whom you trust, what your
    verdicts taught, and which email has which invoice."""

    def __init__(self, store: Store, settings: Settings, numbers: type[Numbers] = Numbers) -> None:
        self.store, self.settings, self.mark, self.of = store, settings, "", numbers
        self.look_up()

    def look_up(self) -> None:
        mark = self.store.said_by_user()
        if mark != self.mark:
            self.mark, self.ctx, self.numbers = mark, fraud.trust_context(self.store, self.settings), self.of(self.store)


def _one(store: Store, settings: Settings, email_id: str, judged: _Judged, done: Changes, *, look: int, now: datetime,
         again: set[str] | None = None) -> None:
    """Read one stored email again. ``again``: gathers the emails this changes, for a pass that keeps them itself
    (``put_in_order``) rather than in the database (``look`` 1)."""
    for _again in range(5):  # you may be marking it done meanwhile
        judged.look_up()
        stored = store.get_email(email_id)
        if stored is None:
            return
        email, check = read_again(store, settings, stored, judged.ctx, now=now, numbers=judged.numbers)
        with store.transaction() as conn:
            if store.get_emails([email_id], conn=conn).get(email_id) != stored or store.said_by_user(conn=conn) != judged.mark:
                continue
            changed = email != stored
            if changed:
                done.before.setdefault(email_id, Was.of(stored))
                store.upsert_email(email, conn=conn)
                # Until what follows is done (below, or at the next start: ``pipeline.finish_filing``).
                pipeline._note_unfiled(store, conn, add=email_id, key=pipeline.REFILED_KEY)
                for replaced in store.replaced_invitations(email_id, conn=conn):  # as when it was read first
                    store.drop_open_tasks(replaced, source="meeting", conn=conn)
                same_invoice = judged.numbers.changed(email_id, conn)
                if look == 1 and _seen_by_others(email) != _seen_by_others(stored):
                    store.look_again(same_invoice | _conversation(email, conn), conn=conn)
                elif again is not None and _seen_by_others(email) != _seen_by_others(stored):
                    again |= same_invoice | _conversation(email, conn)
            store.set_read_version(email_id, conn=conn)
            if check is not None:
                fraud.save_check(store, email, check, now=now, conn=conn)
            break
    else:
        return  # changed again and again: left for the next time
    if not changed:
        return
    pipeline.settle_refiled(store, settings, email, now=now)
    with store.transaction() as conn:
        pipeline._note_unfiled(store, conn, drop=email_id, key=pipeline.REFILED_KEY)


def _seen_by_others(email: EmailRecord) -> tuple:
    """What other emails are judged by in this one: whether it is an invoice, which, and whether it is held."""
    return (
        email.category == DocumentType.AP_INVOICE, email.category in pipeline.ONLY_NAMES_IT, fraud.attachments_locked(email),
        "payment_caution" in email.flags, any(att.document_type == DocumentType.AP_INVOICE for att in email.attachments),
        sorted(email.extracted.invoice_numbers), sorted(number for att in email.attachments for number in att.extracted_fields.invoice_numbers),
    )


def _conversation(email: EmailRecord, conn) -> set[str]:
    """The emails that answer it, or that it answers: how a reply is filed follows from the invoice it is about."""
    keys = links.conversation_keys(email.threading, email.internet_message_id, email.conversation_id)
    keys += [("thread" if kind == "msg" else "msg", value) for kind, value in keys]
    return {row["email_id"] for kind, value in keys
            for row in conn.execute("SELECT email_id FROM email_keys WHERE kind = ? AND value = ? LIMIT 50", (kind, value))} - {email.id}


def read_again(store: Store, settings: Settings, stored: EmailRecord, ctx, *, now: datetime, numbers: Numbers | None = None) -> tuple[EmailRecord, fraud.FraudCheck | None]:
    """A stored email as this version reads it, not saved: with the fraud check it was filed under, None when it is left
    as it was filed (held, and this version wouldn't hold it)."""
    email = copy.deepcopy(stored)
    today = now.astimezone(settings.tz).date()
    sent = pipeline.sent_date(email.received_at, settings, fallback=today)
    kinds = {}
    for att in email.attachments:
        kinds[att.id] = kind = pipeline.stored_kind(email, att, ctx.ours)
        att.document_type, att.document_confidence, att.classification_reasons = kind.document_type, kind.confidence, kind.reasons
        att.extracted_fields = teach.file_read_again(store, email, att, sent)
    email.extracted = teach.email_read_again(email, sent)
    check = fraud.assess_email(store, _as_heard_then(store, ctx, email, numbers.first_heard if numbers else None), email)
    pipeline.score_again(store, settings, email, check, now=now, as_of=received_day(stored.created_at, settings.tz, fallback=today),
                         kinds=kinds, numbers=numbers, ours=ctx.ours)
    was = {item.id: item.status for item in stored.actions}
    for item in email.actions:  # put away or done with its email, as it was: ``Store.upsert_email`` says so of a new one
        item.status = was.get(item.id, item.status)
    # A request you marked done, now read as several asks: each part of that sentence is done too. A new ask stays open.
    done = [(item.source, _words(item.detail)) for item in stored.actions if item.status == ActionStatus.DONE]
    for item in email.actions:
        if item.id not in was and any(item.source == source and _words(item.detail) in said for source, said in done):
            item.status = ActionStatus.DONE
    held = fraud.attachments_locked(email)
    if fraud.attachments_locked(stored) and not held:
        return stored, None  # only you let it go
    # What you said it is, and why it is shown as it is. One that a correction of another email filed is read afresh.
    if is_corrected(stored) and not held and learn.lesson_of(store, stored) is None:
        if email.category != stored.category:
            return teach.bill_read_again(store, settings, copy.deepcopy(stored)), check
        for name in ("folder", "model_status", "importance", "importance_score", "importance_reasons", "category_confidence"):
            setattr(email, name, copy.deepcopy(getattr(stored, name)))
    if stored.model_status == "bionic" and not held and _as_the_model_filed_it(stored, email):
        _keep_model_reading(stored, email)
    return email, check


# The signals that compare a sender with the domains you hear from.
_BY_WHO_WRITES = {"lookalike_domain", "display_name_spoof"}


def _as_heard_then(store: Store, ctx: fraud.TrustContext, email: EmailRecord, first_heard: dict[str, str] | None) -> fraud.TrustContext:
    """What the email is judged by: not a domain that first wrote after it, so the real one isn't called a copy of a
    newcomer. Domains you trust stay. One already cautioned for how its sender looks is compared with them all."""
    before = store.fraud_check(email.id)
    if any(isinstance(item, dict) and item.get("key") in _BY_WHO_WRITES for item in (before or {}).get("signals") or []):
        return ctx
    first_heard = store.domains_first_heard() if first_heard is None else first_heard
    known = {domain: count for domain, count in ctx.known.items() if first_heard.get(domain, "") <= (email.received_at or "")}
    return ctx if len(known) == len(ctx.known) else replace(ctx, known=known, _read=None)


def _words(text: str) -> str:
    return " ".join(re.findall(r"\w+", (text or "").lower())) or "\0"


def _as_the_model_filed_it(stored: EmailRecord, email: EmailRecord) -> bool:
    """Whether what the local model wrote still goes with the email: it is filed as the same kind, and passes on no
    held email that it didn't before."""
    return email.category == stored.category and all((flag in email.flags) == (flag in stored.flags) for flag in ("carries_held_mail", "quotes_held_mail", "follows_held_mail"))


def _keep_model_reading(stored: EmailRecord, email: EmailRecord) -> None:
    """The model's summary, folder, importance and tasks stay; the figures, the flags, the calls to make about a payment,
    the tasks to enter a bill and the deadlines kept beside the model's tasks are as read now."""
    if any(item.source == "bionic" for item in stored.actions):
        bills = any(item.source == "invoice" for item in stored.actions)
        ours = SAFEGUARD_SOURCES | {"invoice"}
        fresh = [item for item in email.actions if item.source in SAFEGUARD_SOURCES or (bills and item.source == "invoice")]
        kept = {item.id for item in fresh}
        read = {item.id: item for item in email.actions}
        email.actions = fresh + [
            item if item.source == "bionic" else read.get(item.id, item) for item in stored.actions
            if item.source not in ours and item.id not in kept
            and (item.source == "bionic" or item.status != ActionStatus.OPEN or item.id in read)
        ]
    for name in ("folder", "summary", "model_status", "importance", "importance_score", "importance_reasons", "category_confidence"):
        setattr(email, name, copy.deepcopy(getattr(stored, name)))
    email.flags = [flag for flag in email.flags if flag != "needs_model"]


def _write_digest(store: Store, settings: Settings, now: datetime | None) -> None:
    """The day's digest again, from the mail as it is filed now."""
    from controller_inbox import on_hold, statements
    from controller_inbox.digest import build_digest, write_digest_files
    from controller_inbox.profile import is_finance
    from controller_inbox.services import board_day

    now = now or datetime.now(timezone.utc)
    as_of = board_day(store, settings, now)
    statements.refresh(store, settings)
    on_hold.refresh(store, settings)
    payload = build_digest(store, as_of=as_of, generated_at=now.astimezone(settings.tz), tz=settings.tz,
                           lookback_days=settings.digest_lookback_days, finance=is_finance(settings, store))
    write_digest_files(payload, settings.digest_dir, as_of.isoformat())
