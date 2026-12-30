"""One pass over the inbox: read the drop folder, let the local model read, write the digest.

Used by the overnight job, ``run``, ``watch``, and the dashboard's "Process
new mail" button. When no model is answering, every message is still filed
from the script draft, so the morning board is usable either way.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from controller_inbox import backups, calendar_events, cost_codes, link_judge, links, long_scans, model_choice, month_end, on_hold, statements, trouble
from controller_inbox.clock import parse_stamp
from controller_inbox.config import Settings
from controller_inbox.digest import build_digest, write_digest_files
from controller_inbox.file_summaries import summarize_files
from controller_inbox.folder_mail import ingest_folder, list_rereads, reread_attachments
from controller_inbox.pipeline import finish_filing
from controller_inbox.local_llm import LocalReader, check_model, hung_up, llm_active, server_called, stoppable
from controller_inbox.models import Changed
from controller_inbox.profile import is_finance
from controller_inbox.fraud import READ_CUT, attachments_locked, finish_rechecks, for_the_model, left_out_held, model_waits, rechecks_waiting
from controller_inbox.reading import build_packet, overlay_reading
from controller_inbox.semantic import index_mail
from controller_inbox.services import board_day, refresh_digest
from controller_inbox.store import Store
from controller_inbox.vision import Result, read_waiting

log = logging.getLogger(__name__)
CATCH_UP_SECONDS = 5.0  # of linking stored mail at the start of a run

Progress = Callable[[str, int, int, str], None]

LOCK_NAME = "closedesk-run.lock"


class RunBusy(RuntimeError):
    """Another run (the scheduled job, the dashboard button, ``watch``) is reading the drop folder right now."""

    def __init__(self) -> None:
        super().__init__(
            "Another CloseDesk run is already processing mail (the scheduled run, watch, or the dashboard). "
            "This one was skipped; try again when it finishes."
        )


@contextmanager
def run_lock(settings: Settings) -> Iterator[bool]:
    """Hold the data folder's run lock while reading the drop folder and the queue. Yields False when another
    process or thread holds it. The operating system lets go if a run crashes, so a lock is never left stuck."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    handle = open(settings.data_dir / LOCK_NAME, "a+b")
    try:
        if not _try_lock(handle):
            yield False
            return
        try:
            yield True
        except sqlite3.DatabaseError as exc:
            backups.note_damage(settings, exc)  # whatever ran, the next start then offers a copy
            raise
        finally:
            _unlock(handle)
    finally:
        handle.close()


def _try_lock(handle) -> bool:
    try:
        if sys.platform.startswith("win"):
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _unlock(handle) -> None:
    try:
        if sys.platform.startswith("win"):
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


def waiting_for_reading(store: Store, limit: int) -> list:
    """The next ``limit`` emails the model is to read, most important first: not mail held as possible fraud."""
    if limit <= 0:
        return []
    # Left out in the query, as Store.counts leaves it out of what is waiting: held mail is never read, so it waits
    # for good, and it is filed first in this order.
    return store.list_emails(model_status="script_draft", held=False, order="queue", limit=limit)


UNREAD_KEY = "reading_unread"


def _unread(store: Store) -> list[str]:
    """The ids of the emails the model gave no usable reading of, the one it was asked about longest ago first."""
    try:
        found = json.loads(store.get_state(UNREAD_KEY) or "[]")
    except ValueError:
        return []
    return [item for item in found if isinstance(item, str)] if isinstance(found, list) else []


def _in_turn(store: Store, limit: int) -> list:
    """The next ``limit`` emails the model is to read, most important first, and the ones it couldn't read before after
    all the others: they would be asked first on every run, and stop it before it came to the rest."""
    unread = {email_id: place for place, email_id in enumerate(_unread(store))}
    waiting = waiting_for_reading(store, limit + len(unread) if limit > 0 else 0)
    if unread and len(waiting) < limit + len(unread):  # all that waits: the ones read or corrected since are forgotten
        still = {email.id for email in waiting}
        store.set_state(UNREAD_KEY, json.dumps([email_id for email_id in unread if email_id in still]))
    return sorted(waiting, key=lambda email: unread.get(email.id, -1))[:limit]  # the order stays within the others


def _set_aside(store: Store, email_id: str) -> None:
    store.set_state(UNREAD_KEY, json.dumps([*(item for item in _unread(store) if item != email_id), email_id][-500:]))


def read_queue(
    store: Store,
    settings: Settings,
    *,
    limit: int | None = None,
    now: datetime | None = None,
    reader: LocalReader | None = None,
    on_progress: Progress | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> dict:
    """Let the local model read waiting messages, most important first. ``load`` in the result: what loading the model
    first said (``model_choice.ready_to_read``), when it was loaded or couldn't be. ``should_stop``: Stop was clicked,
    perhaps before the reading began: no model is loaded or asked for anything more."""
    now = now or datetime.now(timezone.utc)
    result = {"read_ids": [], "model": "", "note": "", "stats": None, "load": None}
    # Mail a cut-off reading of Outlook left out of its order may be payment fraud not told yet: the model reads nothing
    # until it is in order, whichever run this is.
    if not _in_order(store, settings, now, on_progress):
        result["note"] = "Your newest mail isn't all checked for payment fraud yet, so the model reads it later. CloseDesk tries again by itself."
        result["unchecked"] = True
        return result
    if model_waits(store):
        result["note"] = "Not all your mail is here from Outlook yet, so it isn't all checked for payment fraud, and the model reads it once it is. Open Outlook if it is closed: the rest comes in by itself."
        result["unchecked"] = True
        return result
    batch = limit if limit is not None else settings.overnight_batch
    # 0 means read none (SQLite would read everything for a negative LIMIT).
    # Held mail is never read by the model, its text no more than its files (waiting_for_reading leaves it out).
    waiting = _in_turn(store, max(batch, 0))
    stop = should_stop or (lambda: False)
    if stop():
        result["stopped"] = True
        return result
    if waiting and settings.llm_mode != "off":
        # LM Studio may have unloaded the model since (idle auto-unload, a restart): loaded before the first email,
        # so that email isn't kept waiting while it loads. Nothing to read, nothing loaded.
        load = model_choice.ready_to_read(settings, reader.model if reader else "", on_progress)
        if load.get("message"):
            result["load"] = load
        if load.get("failed"):
            # It said the mail is filed without a model for now: none of it is sent to that model meanwhile (LM Studio
            # would load it with its own context, or each email would wait on a load that is still going).
            result["note"] = load["message"]
            return result
        if stop():  # clicked while the model was loading
            result["stopped"] = True
            return result
    if reader is None:
        if not llm_active(settings):
            result["note"] = check_model(settings).describe()
            return result
        with LocalReader(settings, store=store) as own_reader:
            return _read_stoppable(store, settings, waiting, own_reader, now, on_progress, result, stop)
    return _read_stoppable(store, settings, waiting, reader, now, on_progress, result, stop)


def _read_stoppable(store: Store, settings: Settings, waiting: list, *rest) -> dict:
    """``_read_waiting``, with the page's Stop hanging up on the email being read (when there is one to read)."""
    if not waiting:
        return _read_waiting(store, settings, waiting, *rest)
    with stoppable():
        return _read_waiting(store, settings, waiting, *rest)


def _read_waiting(
    store: Store, settings: Settings, waiting: list, reader: LocalReader, now: datetime, on_progress: Progress | None,
    result: dict, stop: Callable[[], bool],
) -> dict:
    result["model"] = reader.model
    corrections = store.list_corrections()
    for index, email in enumerate(waiting, start=1):
        if hung_up() or stop():
            break
        if on_progress:
            on_progress("reading", index, len(waiting), email.subject)
        # As it is now: an email held while earlier ones were read (a fraud verdict, a reported domain) isn't read.
        email = store.get_email(email.id)
        if email is None or attachments_locked(email):
            continue
        if (given := for_the_model(store, email)) is None:
            _set_aside(store, email.id)
            continue
        packet = build_packet(given, corrections)
        failed = reader.stats.failed
        parsed = reader.read(packet)
        if parsed is None and (reader.stats.failed > failed or reader.stats.too_slow):
            _set_aside(store, email.id)
        if reader.stopped or hung_up():
            break
        if not parsed:
            continue
        # The model takes a while. Meanwhile the user may have corrected this email or given a fraud verdict
        # on it, or another reader may have saved one. The reading is saved onto the email as it is now, and
        # only while it is still the draft the model read; otherwise it waits for the next run.
        current = store.get_email(email.id)
        if current is None or attachments_locked(current) or current.model_status != "script_draft":
            continue
        if (given := for_the_model(store, current)) is None or build_packet(given, corrections) != packet:
            continue
        overlay_reading(current, parsed, now=now, tz=settings.tz)
        try:
            store.upsert_email(current)
        except Changed:
            continue
        store.set_state(READ_CUT + email.id, "1" if left_out_held(given) or given.subject_held else "")
        result["read_ids"].append(email.id)
    result["stats"] = reader.stats
    result["model"] = reader.model  # the one in use at the end, if swapped part way
    result["stopped"] = hung_up() or stop()  # Stop: what wasn't read is left as it was, for the next run
    # How long this model takes an email here, for Settings to suggest a faster one when it is slow.
    model_choice.record_speed(store, reader.model, reader.stats.typical_seconds, reader.stats.read - reader.stats.before_swap)
    if reader.stats.stopped_reason:
        result["note"] = f"Stopped reading: {reader.stats.stopped_reason.rstrip('.')}."
        if reader.stats.last_error:  # what the model or its server said, for the log only
            log.warning("The reading stopped: %s", reader.stats.last_error)
        if reader.stats.too_slow:
            status = check_model(settings)
            current = status.instances.get(reader.model, (reader.model, 0))[0]
            faster = model_choice.faster_model(settings, status, current)
            result["note"] += (
                f" {faster} would fit and answer faster: choose it in Settings → Local model."
                if faster
                else " A smaller model answers faster: a 3B to 8B model is plenty. Choose one in Settings → Local model."
            )
    elif none := reader.stats.none_read(settings):
        # One or two emails waiting, each failed: too few in a row to stop the run, but the model read none of them.
        # The page says so in plain words; what the model said goes to the log.
        result["note"], result["read_none"] = none, True
        log.warning("The local model read none of the %d emails given to it: %s", reader.stats.failed, reader.stats.last_error)
    return result


def _stop_note(store: Store, settings: Settings, should_stop: Callable[[], bool] | None) -> str:
    """What the page says after a run Stop was clicked in: what the local model and the drop folder didn't get to."""
    if not (should_stop and should_stop()):
        return ""
    said = ["You clicked Stop."]
    waiting = len(waiting_for_reading(store, 1_000_000)) if settings.llm_mode != "off" else 0
    if waiting:
        said.append(f"The local model didn't read {waiting:,} email{'' if waiting == 1 else 's'}: "
                    f"{'it is' if waiting == 1 else 'they are'} left for the next time new mail is processed.")
    if any(path.is_file() for path in settings.inbox_incoming.glob("*")):
        said.append("Mail still in the drop folder is read then too.")
    return " ".join(said)


def run_overnight(
    store: Store,
    settings: Settings,
    *,
    now: datetime | None = None,
    limit: int | None = None,
    sync_graph: bool = True,
    sync_outlook: bool | None = None,
    reader: LocalReader | None = None,
    on_progress: Progress | None = None,
    vision_minutes: float | None = None,
    should_stop: Callable[[], bool] | None = None,
    start_outlook: bool = True,
    before_reading: Callable[[], None] | None = None,
    page_ahead: bool = True,
) -> dict:
    """One full pass. Raises ``RunBusy`` instead of racing another run over the same drop folder. ``vision_minutes``:
    how long it may spend reading scanned pages with the vision model (default ``Settings.vision_minutes_per_run``);
    ``should_stop``: the reading of scans ends after the page being read when it says so. ``sync_outlook``: copy new
    mail from classic Outlook first; None does when automatic sync is on in Settings. ``start_outlook``: start Outlook
    for it when it isn't running (CloseDesk starting); the scheduled morning run passes False, as nobody is there.
    ``before_reading``: called once the new mail is in and before the model reads it (CloseDesk starting has LM Studio
    load a model then, so the mail isn't held back while it loads). ``page_ahead``: work out the month-end page before it
    is asked for (CloseDesk starting does that afterwards: cli._link_stored_mail)."""
    with run_lock(settings) as locked, store.kept_open():
        if not locked:
            raise RunBusy()
        had_sample = store.only_sample()
        checked_again(store, settings, now, on_progress)
        result = _run_overnight(
            store, settings, now=now, limit=limit, sync_graph=sync_graph, sync_outlook=sync_outlook, reader=reader,
            on_progress=on_progress, vision_minutes=vision_minutes, should_stop=should_stop, start_outlook=start_outlook,
            before_reading=before_reading, page_ahead=page_ahead,
        )
        backups.daily(store, settings)  # after the day's first run: with what it read
        result["sample_note"] = _sample_note(store, had_sample)
        return result


def outlook_run(
    store: Store, settings: Settings, *, now: datetime | None = None, on_progress: Progress | None = None, auto: bool = False,
    should_stop: Callable[[], bool] | None = None,
) -> dict:
    """Sync classic Outlook, then, when that brought or removed mail, let the model read what came in and write the
    digest again. What Settings → Sync now and the automatic sync (``auto``) run. Raises ``RunBusy`` like
    ``run_overnight``. The automatic sync doesn't start Outlook, and says why it couldn't sync only when that
    changed since the last time, so a closed Outlook isn't announced every few minutes."""
    now = now or datetime.now(timezone.utc)
    with run_lock(settings) as locked, store.kept_open():
        if not locked:
            raise RunBusy()
        from controller_inbox import outlook_sync

        had_sample = store.only_sample()
        checked_again(store, settings, now, on_progress)
        with long_scans.stopped_by(should_stop):
            report = _sync_outlook(store, settings, True, now, on_progress, start=not auto)
        scans_read = _rest_of_scans(store, settings, on_progress, should_stop)
        # CloseDesk left open overnight makes the day's copy here. Before the model reads: that can take long.
        backups.daily(store, settings)
        unsaid = _not_said_yet(store, report)
        gone = _sample_note(store, had_sample)
        result = {"kind": "outlook", "outlook": report, "message": " ".join(filter(None, (_outlook_message(report), gone)))}
        note = report.get("note") or ""
        said_before = store.get_state(OUTLOOK_NOTE_KEY) or ""
        store.set_state(OUTLOOK_NOTE_KEY, note)
        if note or not (outlook_sync.changed(report) or scans_read):
            result["quiet"] = (auto and note == said_before) if note else not unsaid
            return result
        reading = read_queue(store, settings, now=now, on_progress=on_progress, should_stop=should_stop)
        cost_codes.refresh(store, settings)
        as_of = board_day(store, settings, now)
        _statements_and_holds(store, settings, on_progress)
        month_end.ready(store, settings, as_of)
        if on_progress:
            on_progress("digest", 1, 1, "")
        payload = build_digest(
            store,
            as_of=as_of,
            generated_at=now.astimezone(settings.tz),
            tz=settings.tz,
            lookback_days=settings.digest_lookback_days,
            finance=is_finance(settings, store),
        )
        write_digest_files(payload, settings.digest_dir, as_of.isoformat())
        result["read_by_bionic"] = len(reading["read_ids"])
        result["stop_note"] = _stop_note(store, settings, should_stop)
        # The model that read the new mail, and why it stopped partway (out of memory, say), as Process new mail says.
        result["model"], result["model_note"] = reading["model"], reading["note"]
        stopped = bool(reading["model"] and reading["note"])
        if reading.get("load"):
            result["model_load"] = model_choice.load_said(reading["load"], stopped=stopped)
        return result


def _statements_and_holds(store: Store, settings: Settings, on_progress: Progress | None) -> None:
    """What the tasks and the digest say of vendors' statements and bills on hold, each step named on the page as it is done."""
    if on_progress:
        on_progress("statements", 0, 0, "")
    statements.refresh(store, settings, on_progress=(lambda i, n: on_progress("statements", i, n, "")) if on_progress else None)
    if on_progress:
        on_progress("holds", 0, 0, "")
    on_hold.refresh(store, settings)


def _in_order(store: Store, settings: Settings, now: datetime | None, on_progress: Progress | None) -> bool:
    """Finish a reading of Outlook that was cut off (``outlook_sync.put_in_order``), its checks for payment fraud with it:
    also when Outlook isn't synced any more. Whether it is done."""
    from controller_inbox import outlook_sync

    try:
        outlook_sync.put_in_order(store, settings, now=now, on_progress=on_progress)
        return True
    except Exception:
        log.warning("Putting the mail in order stopped; the next run carries on", exc_info=True)
        return False


def checked_again(store: Store, settings: Settings, now: datetime | None = None, on_progress: Progress | None = None) -> None:
    """Finish checking a sender's or domain's mail for fraud again after a verdict on them, when CloseDesk was closed
    before it was done, and those of a reading of Outlook that was cut off. A failure here stops nothing: what is left is
    tried again at the next run."""
    _in_order(store, settings, now, on_progress)
    try:
        if rechecks_waiting(store):
            finish_rechecks(store, settings, now=now, on_progress=(lambda i, n, whose: on_progress("rechecking", i, n, whose)) if on_progress else None)
            refresh_digest(store, settings)
    except Exception:
        log.warning("Checking mail for fraud again stopped; the next run carries on", exc_info=True)


OUTLOOK_NOTE_KEY = "outlook_last_note"
OUTLOOK_FAILED_KEY = "outlook_failed_said"


def _not_said_yet(store: Store, report: dict) -> bool:
    """Whether something couldn't be read that the last sync didn't say (a message Outlook won't hand over, a folder
    that isn't there). It goes first, as only the first is said in full."""
    failed = report.get("failed") or []
    try:
        said = set(json.loads(store.get_state(OUTLOOK_FAILED_KEY) or "[]"))
    except ValueError:
        said = set()
    keys = [str(row.get("entry_id") or row["error"]) for row in failed]
    report["failed"] = [row for _key, row in sorted(zip(keys, failed, strict=True), key=lambda pair: pair[0] in said)]
    if not report.get("note"):
        store.set_state(OUTLOOK_FAILED_KEY, json.dumps(keys))
    return any(key not in said for key in keys)


def _sync_outlook(
    store: Store, settings: Settings, wanted: bool | None, now: datetime, on_progress: Progress | None, *, start: bool = True
) -> dict:
    """Copy mail in from classic Outlook when ``wanted`` (None: when automatic sync is on). {} when not asked;
    ``note`` says why Outlook couldn't be read."""
    from controller_inbox import outlook_desktop, outlook_sync

    cfg = outlook_sync.config(store)
    if wanted is None:
        wanted = cfg["auto"] and cfg["consent"] and not outlook_desktop.available()
    if not wanted:
        return {}
    if not cfg["consent"]:  # not even attached to Outlook before the user agrees
        return {"note": "Connect Outlook in Settings → Sync inbox first: CloseDesk reads Outlook only once you agree."}
    kind = "other"
    try:
        # What CloseDesk was closed on before it was in order, and what Outlook closed on just now: before a model reads it.
        outlook_sync.put_in_order(store, settings, now=now, on_progress=on_progress)
        with outlook_sync.listening(outlook_desktop.connect(start=start)) as session:
            report = outlook_sync.sync(store, settings, session, now=now, on_progress=on_progress)
        outlook_sync.put_in_order(store, settings, now=now, on_progress=on_progress)
        return report
    except outlook_sync.NotConnected as exc:  # disconnected while it started: nothing to show on the card
        return {"note": str(exc)}
    except (outlook_desktop.OutlookUnavailable, outlook_desktop.OutlookError) as exc:
        note, kind = str(exc), exc.kind  # written to be read as it is
    except Exception as exc:  # the drop folder and the digest still happen
        log.warning("Syncing Outlook failed", exc_info=True)
        backups.note_damage(settings, exc)
        note = trouble.said(exc, settings.data_dir) or ""
        if not note:
            note, kind = outlook_desktop.trouble("Outlook couldn't be read this time", exc), outlook_desktop.kind_of(exc)
    _in_order(store, settings, now, on_progress)  # before a model reads what did come in
    # Settings → Sync inbox says so until a sync works again; unless the user disconnected while it ran (connecting
    # again starts afresh).
    if outlook_sync.config(store)["consent"]:
        outlook_sync.note_failure(store, note, now, kind=kind)
    return {"note": note}


def _rest_of_scans(store: Store, settings: Settings, on_progress: Progress | None, should_stop: Callable[[], bool] | None) -> int:
    """The pages of long scans left while the mail came in (long_scans.py). A failure here doesn't end the run."""
    try:
        return long_scans.read_rest(
            store, settings, should_stop=should_stop, on_progress=(lambda i, n, name: on_progress("scans", i, n, name)) if on_progress else None,
        )
    except Exception as exc:
        log.warning("Reading the rest of the scans stopped; the next run carries on", exc_info=True)
        backups.note_damage(settings, exc)
        return 0


SAMPLE_REMOVED = "The sample mailbox was removed, so only your own mail is here now."


def _sample_note(store: Store, had_sample: bool) -> str:
    """Said by the run that took the sample mailbox away for your own mail, which otherwise just vanishes."""
    return SAMPLE_REMOVED if had_sample and not store.only_sample() and store.real_mail_count() else ""


def _outlook_message(report: dict) -> str:
    from controller_inbox import outlook_sync

    if not report:
        return ""
    if report.get("note"):
        return report["note"]
    return " ".join(filter(None, (f"Outlook synced: {outlook_sync.describe(report)}.", report.get("offline"))))


def _run_overnight(
    store: Store,
    settings: Settings,
    *,
    now: datetime | None,
    limit: int | None,
    sync_graph: bool,
    reader: LocalReader | None,
    on_progress: Progress | None,
    vision_minutes: float | None = None,
    should_stop: Callable[[], bool] | None = None,
    sync_outlook: bool | None = None,
    start_outlook: bool = True,
    before_reading: Callable[[], None] | None = None,
    page_ahead: bool = True,
) -> dict:
    now = now or datetime.now(timezone.utc)
    settings.ensure_data_dir()
    if on_progress:
        on_progress("updating", 0, 0, "")
    # Which files are to be read again for a new reader version: listed first, so the mail read below (with this version)
    # isn't read twice, and read again after it, so new mail doesn't wait for them.
    list_rereads(store, settings)
    finish_filing(store, settings, now=now)  # CloseDesk closed just after storing an email leaves this to do
    # Mail stored before emails were linked is filed under its keys: a few seconds here, so the dashboard isn't kept
    # waiting, and the rest in the background (cli._link_stored_mail) or the next run. A failure here stops nothing.
    try:
        links.catch_up(store, settings, seconds=CATCH_UP_SECONDS)
    except Exception:
        log.warning("Linking stored mail stopped; the next run carries on", exc_info=True)
    try:
        calendar_events.catch_up_invites(store, settings, now=now)  # once, after an update: stored invitations
    except Exception:
        log.warning("Couldn't read the stored invitations yet", exc_info=True)
    with long_scans.stopped_by(should_stop):
        outlook = _sync_outlook(store, settings, sync_outlook, now, on_progress, start=start_outlook)
    folder_report: dict = {}
    ingested = ingest_folder(
        store,
        settings,
        now=now,
        report=folder_report,
        on_progress=(lambda i, n, name: on_progress("importing", i, n, name)) if on_progress else None,
        should_stop=should_stop,
    )
    graph_note = ""
    graph_count = 0
    if sync_graph and settings.graph_configured:
        graph_count, graph_note = _sync_graph(store, settings, now)
    # Repeating meetings from invitations read a month or more ago, worked out again for the months ahead.
    meetings_refreshed = 0
    try:
        meetings_refreshed = calendar_events.refresh_invites(store, settings, now=now)
    except Exception:  # the rest of the run still happens
        log.warning("Reading invitations again failed", exc_info=True)

    scans_read = _rest_of_scans(store, settings, on_progress, should_stop)
    reread = reread_attachments(
        store, settings, now=now, should_stop=should_stop,
        on_progress=(lambda i, n, name: on_progress("rereading", i, n, name)) if on_progress else None,
    )
    if before_reading:
        before_reading()
    asked = should_stop or (lambda: False)  # Stop, clicked at any step of this run
    reading = read_queue(store, settings, limit=limit, now=now, reader=reader, on_progress=on_progress, should_stop=should_stop)
    # After reading: the model may have filed more mail as AP invoices, and the workbook may have changed.
    coded = cost_codes.refresh(store, settings)
    stats = reading["stats"]
    # The model or its server gave up: nothing more is asked of it. One whose replies about the emails couldn't be used
    # still answers, and a file or a scan may go better.
    server_failed = bool(stats and stats.stopped_reason and not stats.unusable) or bool(reading.get("unchecked"))
    stopped = bool(reading.get("stopped")) or asked()  # Stop before or while the model read the mail: no more model work this run
    # Scans first, so the summaries below are written from the pages as read both ways.
    looked = Result()
    if not server_failed and not stopped:  # also with no chat model loaded: a document reader needs none
        try:
            looked = read_waiting(
                store, settings, minutes=vision_minutes, should_stop=should_stop,
                on_progress=(lambda i, n, name: on_progress("vision", i, n, name)) if on_progress else None,
            )
        except Exception:  # the rest of the run (search index, digest) still happens
            log.warning("Reading scans with the vision model failed", exc_info=True)
    summarized = 0
    # Why the summaries or the linking stopped partway (the model took longer than its wait), said with the reading's.
    stopped_notes: list[str] = []
    # The model's work was cut short: a summary ran out of time, or Stop hung up on it. LM Studio goes on reading a
    # prompt it was hung up on, so a related-mail question would wait behind it (with one request at a time), run out
    # of time too and be blamed for it: none is asked this run.
    stopped = stopped or looked.hung_up or asked()
    cut_short = stopped
    if reading["model"] and not server_failed and settings.overnight_file_summaries and not stopped:
        with stoppable() as stop:  # the page's Stop hangs up on the summary being written
            summarized = summarize_files(
                store,
                settings,
                limit=settings.overnight_file_summaries,
                model=reading["model"],
                on_progress=(lambda i, n, name: on_progress("summarizing", i, n, name)) if on_progress else None,
                notes=stopped_notes,
            )
        cut_short = bool(stopped_notes) or stop.done
    # Runs whenever an embedding model answers, even with no chat model loaded.
    said = (lambda i, n, _name: on_progress("indexing", i, n, "")) if on_progress else None
    indexed = 0 if stopped or reading.get("unchecked") or asked() else index_mail(store, settings, on_progress=said)
    if indexed < 0:
        stopped_notes.append(f"Search by meaning isn't up to date: its model in {server_called(settings)} stopped answering. The next run carries on.")
        indexed = 0
    ai_linked = 0
    if reading["model"] and not server_failed and settings.overnight_ai_links and not cut_short and not asked():
        if on_progress:
            on_progress("linking", 1, 1, "")  # the stage's label says it all
        with stoppable():  # and on the question being asked
            ai_linked = link_judge.judge_recent(store, settings, limit=settings.overnight_ai_links, now=now, notes=stopped_notes)

    as_of = board_day(store, settings, now)
    _statements_and_holds(store, settings, on_progress)
    if page_ahead:
        month_end.ready(store, settings, as_of)
    if on_progress:
        on_progress("digest", 1, 1, "")  # the stage's label says it all
    payload = build_digest(
        store,
        as_of=as_of,
        generated_at=now.astimezone(settings.tz),
        tz=settings.tz,
        lookback_days=settings.digest_lookback_days,
        finance=is_finance(settings, store),
    )
    digest_md, _digest_html = write_digest_files(payload, settings.digest_dir, as_of.isoformat())
    counts = store.counts()
    summary = {
        "ok": True,
        "stop_note": _stop_note(store, settings, should_stop),
        "date": as_of.isoformat(),
        "ingested": len(ingested),
        "already_read": folder_report.get("already_read", 0),
        "failed_files": folder_report.get("failed", []),
        "files_left": folder_report.get("left", ""),  # still in the drop folder, and why
        "calendar_note": folder_report.get("calendar", ""),  # what a calendar file dropped in brought
        "graph_synced": graph_count,
        "graph_note": graph_note,
        "outlook": outlook,
        "outlook_message": _outlook_message(outlook),
        "read_by_bionic": len(reading["read_ids"]),
        "files_summarized": summarized,
        "ai_linked": ai_linked,
        "pages_seen": looked.pages,
        "files_reread": reread,
        "scans_finished": scans_read,
        "meetings_refreshed": meetings_refreshed,
        "invoices_coded": coded,
        "indexed_for_search": indexed,
        "waiting_on_bionic": counts["waiting_on_bionic"],
        "folders": {
            "important": counts["important"],
            "informational": counts["informational"],
            "reference": counts["reference"],
        },
        "fraud_alerts": counts["fraud_alerts"],
        "digest_path": digest_md,
        "headline": payload["headline"],
        "model": reading["model"],
        "model_note": " ".join(note for note in [reading["note"], *stopped_notes] if note),
        # The note says the model read none of the mail it was given, so the job box doesn't also say "read 0".
        "model_read_none": bool(reading.get("read_none")),
        "avg_seconds": round(stats.average_seconds, 1) if stats else 0.0,
        "llm_enabled": bool(reading["model"]),
    }
    if reading.get("load"):  # the model was loaded first (or couldn't be): the page says so, as at the start
        summary["model_load"] = model_choice.load_said(reading["load"], stopped=bool(reading["model"] and reading["note"]))
    log_path = settings.overnight_dir / f"{as_of.isoformat()}.md"
    log_path.write_text(_log(summary, store=store), encoding="utf-8")
    summary["log_path"] = str(log_path)
    store.set_state("last_overnight_at", now.astimezone(timezone.utc).isoformat())
    return summary


GRAPH_NOTE_KEY = "graph_last_note"


def graph_since(store: Store, settings: Settings, now: datetime) -> datetime:
    """When Microsoft 365 was last read, to read what came since. A time still to come was stamped while the computer's
    clock was ahead: asked for what came after it, Microsoft 365 would have nothing new until then."""
    last = parse_stamp(store.get_state("last_sync_at"))
    return last if last and last <= now else now - timedelta(hours=settings.lookback_hours)


def _sync_graph(store: Store, settings: Settings, now: datetime) -> tuple[int, str]:
    count, note = _read_graph(store, settings, now)
    store.set_state(GRAPH_NOTE_KEY, note)  # shown on Today and in Settings until a read works
    return count, note


def _read_graph(store: Store, settings: Settings, now: datetime) -> tuple[int, str]:
    try:
        from controller_inbox import graph
        from controller_inbox.cli import _graph_mailbox
        from controller_inbox.pipeline import ingest_mailbox

        mailbox = _graph_mailbox(settings)
        after = graph_since(store, settings, now)
        records = ingest_mailbox(mailbox, store, settings, received_after=after, now=now)
        return len(records), ""
    except Exception as exc:
        log.warning("Couldn't read Microsoft 365 mail", exc_info=True)
        backups.note_damage(settings, exc)
        return 0, trouble.said(exc, settings.data_dir) or graph.said(exc)


def _log(summary: dict, *, store: Store) -> str:
    folders = summary["folders"]
    lines = [
        f"# CloseDesk run — {summary['date']}",
        "",
        f"**{summary['headline']}**",
        "",
        f"- Drop folder messages read: {summary['ingested']}",
        f"- Already filed earlier (skipped): {summary['already_read']}",
        "- Files that could not be read"
        + (" (moved to inbox/failed)" if all(row.get("moved") for row in summary["failed_files"]) else "")
        + f": {len(summary['failed_files'])}",
        f"- Outlook messages pulled: {summary['graph_synced']}",
        f"- Read by the local model this run: {summary['read_by_bionic']}"
        + (f" (about {summary['avg_seconds']}s each)" if summary["avg_seconds"] else ""),
        f"- Still waiting for the local model: {summary['waiting_on_bionic']}",
        f"- Attachments summarized for Ask CloseDesk: {summary.get('files_summarized', 0)}",
        f"- Scanned pages read with the vision model: {summary.get('pages_seen', 0)}",
        f"- Emails and file sections added to search by meaning: {summary.get('indexed_for_search', 0)}",
        f"- Important / informational / reference: {folders['important']} / {folders['informational']} / {folders['reference']}",
        f"- Fraud alerts: {summary['fraud_alerts']}",
        f"- Digest: {summary['digest_path']}",
        "",
    ]
    for row in summary["failed_files"]:
        lines.append(f"Could not read {row['file']}: {row['error']}")
    if summary.get("files_left"):
        lines += [summary["files_left"], ""]
    if summary.get("calendar_note"):
        lines += [summary["calendar_note"], ""]
    if summary["graph_note"]:
        lines += [f"Outlook sync note: {summary['graph_note']}", ""]
    if summary.get("outlook_message"):
        lines += [summary["outlook_message"], ""]
    if summary.get("stop_note"):
        lines.append(summary["stop_note"])
    if summary["model"]:
        lines.append(f"Model: {summary['model']}")
        if summary["model_note"]:
            lines.append(summary["model_note"])
    elif not summary.get("stop_note"):
        lines += [
            "The local model was off. Every message is a script draft in a folder, with text, amounts, and dates already pulled.",
            summary["model_note"] or "",
            "Settings → Local model says how it stands, and starts it. Then click Process new mail.",
        ]
    lines += ["", "## Still waiting"]
    waiting = waiting_for_reading(store, 30)
    if waiting:
        for email in waiting:
            lines.append(f"- {email.subject} — {email.summary}")
    else:
        lines.append("- None. The queue is clear.")
    lines += ["", "## Important"]
    for email in store.list_emails(folder="important", order="score", limit=20):
        mark = {"bionic": "read by the local model", "corrected": "corrected by you"}.get(email.model_status, "script draft")
        lines.append(f"- [{mark}] {email.subject} — {email.summary}")
    lines.append("")
    return "\n".join(lines)
