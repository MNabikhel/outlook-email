from __future__ import annotations

import errno
import argparse
import contextlib
import csv
import gc
import io
import json
import logging
import os
import sqlite3
import sys
import threading
import time
import traceback
from datetime import datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

from controller_inbox.actions import local_today
from controller_inbox.clock import apply_saved_timezone, parse_stamp
from controller_inbox.vision import apply_saved_mode
from controller_inbox import first_setup, local_llm, long_scans, services, shared_folder, trouble
from controller_inbox.config import Settings, load_settings
from controller_inbox.digest import build_digest, write_digest_files
from controller_inbox.actions import marked_fraud
from controller_inbox.fraud import CHECK_FIRST, HELD_NOTE, MARKED_NOTE, _cell, attachments_locked, doubted
from controller_inbox.models import DOCUMENT_LABELS, IMPORTANCE_LABELS
from controller_inbox.pipeline import finish_filing, ingest_demo, ingest_mailbox
from controller_inbox.profile import is_finance
from controller_inbox.services import board_day
from controller_inbox.store import Store

DEMO_NOW = datetime(2026, 9, 22, 12, 0, tzinfo=timezone.utc)
# The day ``watch`` last emailed the digest. Kept apart from "a digest was saved", which other runs do too.

log = logging.getLogger("controller_inbox")


def _replace_what_cant_be_written() -> None:
    """Output a Windows console or log file can't show in its code page (a file named in Chinese, an emoji, in a log
    the scheduled run writes in cp1252) is written with "?" in its place, not stopped with an error."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(errors="replace")
            except (ValueError, OSError):
                pass


def main(argv: list[str] | None = None) -> int:
    _replace_what_cant_be_written()
    parser = argparse.ArgumentParser(
        prog="controller-inbox",
        description="CloseDesk: read exported Outlook mail, let a local model file it, and get a daily focus digest.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    run = sub.add_parser(
        "run",
        help="The everyday command: read the drop folder, let the local model read, write today's digest, open the dashboard.",
    )
    run.add_argument("--no-serve", action="store_true", help="Process and print the digest, then exit.")
    run.add_argument("--no-browser", action="store_true", help="Do not open a browser window.")
    run.add_argument("--limit", type=int, default=None, help="How many messages the model reads this run.")
    run.add_argument("--host", default=None)
    run.add_argument("--port", type=int, default=None)

    demo = sub.add_parser("demo", help="Load a sample mailbox (no Outlook login).")
    demo.add_argument("--serve", action="store_true", help="Start the dashboard after loading demo mail.")
    demo.add_argument("--host", default=None)
    demo.add_argument("--port", type=int, default=None)
    demo.add_argument("--force", action="store_true", help="Replace the database even if it holds your own mail.")

    sub.add_parser("auth", help="Sign in to Microsoft 365 with a device code.")

    sync = sub.add_parser("sync", help="Pull recent Outlook mail via Microsoft Graph and classify it.")
    sync.add_argument("--hours", type=int, default=None, help="Lookback window (defaults to CONTROLLER_INBOX_LOOKBACK_HOURS).")

    watch = sub.add_parser(
        "watch", help="Keep running: check the drop folder (and Outlook, if connected) and write the digest each morning."
    )
    watch.add_argument("--once", action="store_true")

    digest = sub.add_parser("digest", help="Rebuild today's focus digest from the local database.")
    digest.add_argument("--date", default=None, help="YYYY-MM-DD (defaults to today in the configured timezone).")
    # Kept so a scheduled "digest --send" still runs: CloseDesk no longer sends mail, so it only says so.
    digest.add_argument("--send", action="store_true", help=argparse.SUPPRESS)
    digest.add_argument("--history", action="store_true", help="List saved digests instead of building one.")
    digest.add_argument("--json", action="store_true", help="Print JSON instead of markdown.")

    window = sub.add_parser("app", help="Open CloseDesk in a window of its own (what the CloseDesk shortcut runs).")
    window.add_argument("--host", default=None)
    window.add_argument("--port", type=int, default=None)
    window.add_argument("--no-browser", action="store_true", help="No window and no browser: only serve (for checks).")

    serve = sub.add_parser("serve", help="Open the local CloseDesk dashboard.")
    serve.add_argument("--host", default=None)
    serve.add_argument("--port", type=int, default=None)

    ingest = sub.add_parser("ingest", help="Read .msg/.eml files and attachments dropped in the inbox folder.")
    ingest.add_argument("--serve", action="store_true", help="Open the dashboard after reading the folder.")

    export = sub.add_parser("export", help="Write open tasks to CSV (stdout).")
    export.add_argument("--output", default=None)

    export_fixes = sub.add_parser(
        "export-fixes", help="Write the pages you fixed in the Page tab, with your fixes, as training examples for a model."
    )
    export_fixes.add_argument("folder", nargs="?", default="", help="Where to write them (default: a folder in the data folder).")

    status = sub.add_parser("status", help="Show local database counts and connection state.")
    status.add_argument("--json", action="store_true")

    llm_check = sub.add_parser("llm-check", help="Check that the local model answers, and time one sample reading.")
    llm_check.add_argument("--no-sample", action="store_true", help="Only list models; skip the timed sample read.")

    overnight = sub.add_parser(
        "overnight",
        help="Unattended: read the drop folder, let Bionic file the queue, and write the morning digest.",
    )
    overnight.add_argument("--limit", type=int, default=None, help="How many drafts Bionic reads this run.")
    overnight.add_argument("--no-graph", action="store_true", help="Skip Outlook even if it is configured.")

    fraud_log = sub.add_parser("fraud-log", help="Show what the fraud check flagged and every verdict you gave it.")
    fraud_log.add_argument("--limit", type=int, default=40)
    fraud_log.add_argument("--csv", action="store_true", help="Print the whole log as CSV.")

    trust = sub.add_parser("trust", help="Trust a sender domain (e.g. your company's), or list trusted domains.")
    trust.add_argument("domain", nargs="?", default="")
    trust.add_argument("--remove", action="store_true", help="Stop trusting the domain.")
    trust.add_argument("--report", action="store_true", help="Report the domain as fraud instead.")
    trust.add_argument("--note", default="")
    trust.add_argument("--checked-by-phone", action="store_true",
                       help="Say yes to letting held mail from the domain go: you checked with them on a number you already had.")

    sub.add_parser("doctor", help="Say what is and isn't in order on this computer, and what to do about it.")
    sub.add_parser(
        "shortcut", help="Add the CloseDesk shortcut again (Windows: Desktop and Start menu; macOS: Applications)."
    )

    from controller_inbox.tools import TOOL_NAMES

    tool = sub.add_parser("tool", help="JSON tool for the local Bionic agent.")
    tool.add_argument("name", choices=TOOL_NAMES)
    tool.add_argument("--limit", type=int, default=20)
    tool.add_argument("--folder", default="")
    tool.add_argument("--json", default="", help="Reading JSON for save_reading. Reads stdin when omitted.")
    tool.add_argument("--date", default=None)

    args = parser.parse_args(argv)
    if args.cmd == "doctor":
        from controller_inbox import doctor

        return doctor.main()
    if args.cmd == "shortcut":
        from controller_inbox import shortcut

        said = shortcut.make()
        print(said.message)
        return 0 if said.ok else 1
    if args.cmd == "app":
        # Before the settings are read: the window has no console, so it says itself when they stop CloseDesk.
        from controller_inbox import app_window

        return app_window.main(args)
    try:
        found = load_settings()
    except (ValueError, OSError):
        found = None  # said below, with what to do
    mark = None
    if found is not None:
        # Before the database is opened: nothing of it is read or written while another computer has it open.
        other = shared_folder.held_elsewhere(
            found.data_dir, on_wait=None if args.cmd in _MACHINE_READ else _checking_said
        )
        if other:
            said = shared_folder.refusal(other)
            print(json.dumps({"ok": False, "error": said}) if args.cmd == "tool" else said)
            return 1
        if args.cmd in ("run", "serve", "overnight", "watch"):
            for warning in shared_folder.warnings(found):
                print(f"WARNING: {warning}\n", flush=True)
        mark = shared_folder.Mark(found.data_dir).start()
    # In the launcher's window a person reads CloseDesk's own sentences: the error lines behind them go to a file.
    kept = _details_in_a_file(found) if found is not None and args.cmd == "run" and sys.stderr.isatty() else None
    try:
        return _command(args, mark)
    finally:
        if kept is not None:
            log.removeHandler(kept)
            kept.close()
        if mark is not None:
            mark.stop()


# What the launcher's window leaves out, in the data folder: at most two files of this size.
DETAILS_NAME, DETAILS_MOST = "problems.log", 1_000_000


def _details_in_a_file(settings: Settings) -> logging.Handler:
    """Keep CloseDesk's warnings, with their error lines, in a file. With a handler of its own, Python no longer prints
    them in the window."""
    handler = RotatingFileHandler(settings.data_dir / DETAILS_NAME, maxBytes=DETAILS_MOST, backupCount=1, encoding="utf-8", delay=True)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.handleError = lambda record: None  # the disk is full, say: the window has said so
    log.addHandler(handler)
    return handler


# Commands whose output another program reads: nothing is added to it.
_MARKS: dict = {}  # this run's mark, for the pages to say when another computer turns up
_MACHINE_READ = ("tool", "export", "status", "digest", "fraud-log")


def _stopped(exc: Exception, settings: Settings) -> int:
    """A start ended by something not foreseen: said in plain words, its error lines kept in a file and not shown."""
    kept = settings.data_dir / "last-problem.log"
    try:
        kept.write_text(traceback.format_exc(), encoding="utf-8")
    except OSError:
        kept = None
    said = trouble.said(exc, settings.data_dir) or trouble.folder_blocked(exc)
    if not said and (refused := trouble.not_allowed(exc)):
        said = f"{refused} Open CloseDesk again once that is put right."
    print(f"\n{said}" if said else "\nSomething went wrong and CloseDesk had to stop. Your mail is safe. Open CloseDesk again.")
    if kept is not None:
        print(f"(For whoever helps you, the details are in {kept.resolve()})")
    return 1


def _checking_said(name: str) -> None:
    print(f"Checking whether CloseDesk is open on another computer ({name}). This takes a few seconds.", flush=True)


def _command(args, mark) -> int:
    opens = args.cmd in ("run", "serve")
    try:
        settings, store = _open_database(look=opens)
    except (ValueError, OSError, sqlite3.Error) as exc:
        # A line in .env that isn't valid, a folder that can't be written, a database that can't be read: said in
        # plain words with what to do, not as a traceback. A damaged database can be put back from a copy there: then
        # it opens after all. One damaged only in part opens as it is when the person leaves it so.
        from controller_inbox import backups, doctor

        print("CloseDesk can't start yet:\n")
        in_order = doctor.main(ask=opens) == 0
        if not in_order and (not opens or not backups.is_damage(exc)):
            return 1
        if isinstance(exc, backups.Gone) and not in_order and _still_gone():
            return 1  # not answered yet: an empty board now would put the question away
        # Put back from its copy; or nothing is found wrong any more (another CloseDesk was just making the database).
        try:
            settings, store = _open_database()
        except (ValueError, OSError, sqlite3.Error) as again:
            if in_order:
                print(f"\nIt still can't start. What went wrong: {again}")
            return 1
        print("\nCloseDesk opens now.\n")
    apply_saved_timezone(settings, store)
    apply_saved_mode(settings, store)
    local_llm.remember_learned(store)
    _MARKS[settings.data_dir] = mark

    if args.cmd == "run":
        try:
            return _run(settings, store, args)
        except Exception as exc:
            return _stopped(exc, settings)

    if args.cmd == "demo":
        real = store.real_mail_count()
        if real and not args.force:
            print(
                f"Your database has {real} message(s) of your own mail. Loading the sample would erase them.\n"
                "Use a separate data folder for the sample, for example:\n"
                "  CONTROLLER_INBOX_DATA_DIR=./data-sample python -m controller_inbox demo --serve\n"
                "or pass --force to replace it anyway."
            )
            return 2
        from controller_inbox.overnight import RunBusy

        try:
            records, payload = load_sample(store, settings, replace=args.force)
        except (RunBusy, RealMail) as exc:
            print(exc)
            return 2
        _print_run_summary(records, payload)
        from controller_inbox import backups

        if backups.copies(settings):
            print(f"\nCopies of the database from before are still in {backups.folder(settings)}, with the mail that was in it: delete that folder to be rid of them.")
        if args.serve:
            return _serve(settings, store, host=args.host, port=args.port)
        print("\nNext: python -m controller_inbox serve")
        return 0

    if args.cmd == "auth":
        mailbox = _graph_mailbox(settings, interactive=True)
        user = mailbox.client.signed_in_user()
        from controller_inbox.overnight import GRAPH_NOTE_KEY

        store.set_state(GRAPH_NOTE_KEY, "")
        print(f"Signed in as {user.get('displayName')} <{user.get('mail') or user.get('userPrincipalName')}>")
        return 0

    if args.cmd == "sync":
        mailbox = _graph_mailbox(settings, interactive=sys.stdin is not None and sys.stdin.isatty())
        hours = args.hours if args.hours is not None else settings.lookback_hours
        after = datetime.now(timezone.utc) - timedelta(hours=hours)
        from controller_inbox.overnight import GRAPH_NOTE_KEY, RunBusy, run_lock

        # The scheduled run and the dashboard read the same mailbox and move the same cursor.
        with run_lock(settings) as locked:
            if not locked:
                print(RunBusy())
                return 0
            records = ingest_mailbox(mailbox, store, settings, received_after=after)
            store.set_state(GRAPH_NOTE_KEY, "")
        print(f"Classified {len(records)} message(s).")
        _print_run_summary(records, None)
        return 0

    if args.cmd == "watch":
        return _watch(settings, store, once=args.once)

    if args.cmd == "digest":
        if args.history:
            rows = store.list_digests()
            if args.json:
                print(json.dumps(rows, indent=2, default=str))
                return 0
            if not rows:
                print("No digests saved yet. Run: python -m controller_inbox run")
            for row in rows:
                print(f"{row['period_date']}  {row['headline'] or ''}")
            print(f"\nFiles: {settings.digest_dir}")
            return 0
        now = datetime.now(settings.tz)
        try:
            as_of = datetime.strptime(args.date, "%Y-%m-%d").date() if args.date else board_day(store, settings, now)
            if not 1970 <= as_of.year <= 2200:  # the days around the first and last dates there are can't be counted
                raise ValueError(args.date)
        except ValueError:
            print(f"Not a real date: {args.date}. Use YYYY-MM-DD, for example 2026-02-28.")
            return 2
        payload = make_digest(store, settings, as_of=as_of, now=now)
        md_path, html_path = write_digest_files(payload, settings.digest_dir, as_of.isoformat())
        if args.json:
            print(json.dumps({k: v for k, v in payload.items() if k not in {"markdown", "html"}}, indent=2, default=str))
        else:
            print(payload["markdown"])
            print(f"\nWrote {md_path}\nWrote {html_path}")
        if args.send:
            print("The digest is no longer emailed: CloseDesk only reads your mailbox and sends nothing. "
                  f"Open or forward the file above ({html_path}).")
        return 0

    if args.cmd == "serve":
        return _serve(settings, store, host=args.host, port=args.port)

    if args.cmd == "ingest":
        from controller_inbox.folder_mail import ingest_folder
        from controller_inbox.overnight import RunBusy, run_lock

        report: dict = {}
        with run_lock(settings) as locked:
            if not locked:
                print(RunBusy())
                return 0
            records = ingest_folder(store, settings, report=report)
            long_scans.read_rest(store, settings)
        if records:  # none is said below ("Nothing new.")
            print(f"{new_files_said(len(records))} from {settings.inbox_incoming}")
        if report.get("already_read"):
            print(f"{report['already_read']} were already filed earlier and were left as they were.")
        for row in report.get("failed", []):
            moved = f" (moved to {settings.inbox_failed})" if row.get("moved") else ""  # else "left" says why
            print(f"Could not read {row['file']}: {row['error']}{moved}")
        if report.get("left"):
            print(report["left"])
        if not records:
            print(f"Nothing new. Drop .msg or .eml files in {settings.inbox_incoming}")
            print(f"Put related attachments in {settings.inbox_attachments}/<message name>/")
        else:
            _print_run_summary(records, None)
        if args.serve:
            return _serve(settings, store, host=None, port=None)
        return 0

    if args.cmd == "fraud-log":
        from controller_inbox.fraud import log_csv

        if args.csv:
            _print_csv(log_csv(store))
            return 0
        rows = store.fraud_log(limit=args.limit)
        if not rows:
            print("Nothing logged yet.")
        for row in reversed(rows):
            what = row["subject"] or row["sender_email"] or ""
            level = f" {row['level']} {row['score']}" if row["level"] else ""
            signals = ", ".join(item["key"] for item in row["signals"] if isinstance(item, dict) and item.get("points", 0) > 0)
            print(f"{row['at'][:16]}  {row['event']:<13}{level:<10} {what}")
            if signals or row["note"]:
                print(f"{'':>18}{signals}{' · ' if signals and row['note'] else ''}{row['note'] or ''}")
        return 0

    if args.cmd == "trust":
        if args.domain:
            verdict = "" if args.remove else "fraud" if args.report else "safe"
            try:
                services.trust_domain(store, settings, args.domain, verdict, note=args.note, asked=args.checked_by_phone)
                count = len(store.email_ids_from(domain=args.domain.strip().lower().lstrip("@").strip(".")))
            except services.Invalid:
                print("Nothing was changed: this would let go mail from that domain that is held as possible payment fraud. "
                      "Call the sender on a number you already have, then run it again with --checked-by-phone.")
                return 2
            except ValueError as exc:
                print(exc)
                return 2
            done = "Removed" if args.remove else ("Reported" if args.report else "Trusted")
            print(f"{done} {args.domain.strip().lower().lstrip('@')}. Checked {count} email(s) from it again.")
        for domain in settings.trusted_domain_list:
            print(f"trusted   @{domain}  (settings)")
        for row in store.trust_entries():
            verdict = "trusted" if row["verdict"] == "safe" else "reported"
            name = "@" + row["value"] if row["kind"] == "domain" else row["value"]
            print(f"{verdict:<9} {name}{'  — ' + row['note'] if row['note'] else ''}")
        return 0

    if args.cmd == "export":
        from controller_inbox import on_hold, statements

        statements.refresh(store, settings)  # as the page's download does, so both say the same of a bill
        on_hold.refresh(store, settings)
        text = export_actions_csv(store, board_day(store, settings).isoformat())
        if args.output:
            try:
                # As the page's download: with the mark that says it is UTF-8, for Excel, and each row's own line end kept.
                Path(args.output).write_text(text, encoding="utf-8-sig", newline="")
            except OSError as exc:
                print(f"Couldn't write {args.output} ({exc.strerror or exc}). Check that its folder is there and that the "
                      "file isn't open in Excel, then try again.")
                return 1
            print(f"Wrote {args.output}")
        else:
            _print_csv(text)
        return 0

    if args.cmd == "export-fixes":
        from controller_inbox import fixes

        folder = Path(args.folder) if args.folder else settings.data_dir / "fixes-export"
        counts = fixes.export(store, settings, folder)
        if not counts["pages"]:
            print("No fixes to export yet. Fix a box or mark a table in an attachment's Page tab first.")
            return 0
        print(f"Wrote {counts['pages']} pages, {counts['tables']} tables and {counts['boxes']} fixed boxes to {folder}")
        print("Its README says what each file is. Nothing was trained on this computer.")
        return 0

    if args.cmd == "status":
        from controller_inbox import outlook_sync
        from controller_inbox.local_llm import check_model

        counts = store.counts()
        model = check_model(settings, use_cache=False)
        routes = outlook_sync.routes(store, settings)
        synced = {"classic": store.get_state(outlook_sync.LAST_SYNC_KEY), "graph": store.get_state("last_sync_at")}
        info = {
            "database": str(settings.db_path),
            "drop_folder": str(settings.inbox_incoming),
            "outlook_connected": bool(routes),
            "outlook_through": routes,
            "outlook_last_sync": synced["classic"],
            "graph_configured": settings.graph_configured,
            "local_model": model.to_dict(),
            "last_sync": store.get_state("last_sync_at"),
            "last_folder_read": store.get_state("last_folder_ingest"),
            "last_run": store.get_state("last_overnight_at"),
            "counts": counts,
        }
        if args.json:
            print(json.dumps(info, indent=2, default=str))
            return 0
        print(f"Database: {info['database']}")
        print(f"Drop folder: {info['drop_folder']}")
        for route in routes:
            last = parse_stamp(synced[route])
            when = f"last synced {last.astimezone(settings.tz):%Y-%m-%d %H:%M}" if last else "not synced yet"
            print(f"Outlook connected: yes, {OUTLOOK_ROUTES[route]} ({when})")
        if not routes:
            print("Outlook connected: no")
        print(model.describe())
        print(f"Last run: {info['last_run'] or 'never'}")
        for key, value in counts.items():
            print(f"{key}: {value}")
        return 0

    if args.cmd == "llm-check":
        return _llm_check(settings, store, sample=not args.no_sample)

    if args.cmd == "overnight":
        from controller_inbox.overnight import RunBusy, run_overnight

        try:
            # Run by the scheduled task, often with nobody at the computer: Outlook is synced only if it is open.
            result = run_overnight(store, settings, limit=args.limit, sync_graph=not args.no_graph, start_outlook=False)
        except RunBusy as exc:
            print(exc)
            return 0
        except (sqlite3.Error, OSError) as exc:
            said = trouble.said(exc, settings.data_dir) or trouble.folder_blocked(exc) or trouble.not_allowed(exc)
            if not said:
                raise
            print(said)
            return 1
        _print_overnight(result)
        return 0

    if args.cmd == "tool":
        from controller_inbox.tools import dispatch

        if args.name == "save_reading" and not args.json and not sys.stdin.isatty():
            args.json = sys.stdin.read()
        result = dispatch(store, settings, args.name, args)
        json.dump(result, sys.stdout, ensure_ascii=False, default=str)
        sys.stdout.write("\n")
        return 0 if result.get("ok") else 1

    return 1


def make_digest(store: Store, settings: Settings, *, as_of, now: datetime) -> dict:
    from controller_inbox import on_hold, statements

    statements.refresh(store, settings)
    on_hold.refresh(store, settings)
    return build_digest(
        store,
        as_of=as_of,
        generated_at=now,
        tz=settings.tz,
        lookback_days=settings.digest_lookback_days,
        finance=is_finance(settings, store),
    )


def _still_gone() -> bool:
    from controller_inbox import backups

    try:
        backups.opens(load_settings())
    except backups.Gone:
        return True
    except (ValueError, OSError, sqlite3.Error):
        pass
    return False


def _open_database(*, look: bool = False) -> tuple[Settings, Store]:
    """The settings and the database. ``look``: the whole of it is looked over first (``backups.look_at_start``): SQLite opens a database damaged in part, and says so only once that part is read. One that is empty or
    not there is begun here, but not while a copy holds mail (``backups.Gone``)."""
    from controller_inbox import backups

    settings = load_settings()
    if look:
        # The pages are loaded beside it, which each waited on the other for. What goes wrong loading them is said where
        # they are used.
        loads = threading.Thread(target=_load_pages, name="load-pages", daemon=True)
        loads.start()
        try:
            backups.look_at_start(settings)
        finally:
            loads.join()  # never two threads loading modules that load each other
    backups.opens(settings)
    return settings, Store(settings.db_path)


def _load_pages() -> None:
    with contextlib.suppress(Exception):
        import controller_inbox.web  # noqa: F401


class RealMail(RuntimeError):
    """There is mail of the user's own, which the sample mailbox never replaces."""

    def __init__(self) -> None:
        super().__init__("You have mail of your own in CloseDesk, so the sample mailbox wasn't loaded.")


def load_sample(store: Store, settings: Settings, *, replace: bool = False):
    """Load the sample mailbox, in place of an earlier one. Setup choices, the trust list and conversations stay.
    Raises ``RunBusy`` while a run is reading mail, rather than clearing the database under it, and ``RealMail`` when
    there is mail that isn't the sample's, unless it is to be erased (``replace``)."""
    from controller_inbox.overnight import RunBusy, run_lock

    with run_lock(settings) as locked:
        if not locked:
            raise RunBusy()
        if not replace and store.real_mail_count():
            raise RealMail()  # another run stored it since the page was asked
        store.clear_mail()
        records = ingest_demo(store, settings, now=DEMO_NOW)
        as_of = local_today(settings.tz, DEMO_NOW)
        payload = make_digest(store, settings, as_of=as_of, now=DEMO_NOW.astimezone(settings.tz))
        write_digest_files(payload, settings.digest_dir, as_of.isoformat())
    return records, payload


def _run(settings: Settings, store: Store, args) -> int:
    from controller_inbox.overnight import RunBusy, run_overnight

    from controller_inbox.app_window import EXACT_PORT, PORT_TAKEN, WHY_ENV

    # Started by the CloseDesk window, on the port it chose and looks at: there, or not at all.
    exact = os.environ.pop(EXACT_PORT, "") == "1"
    # Opened from the CloseDesk shortcut when its window couldn't open here: why, in this window too.
    why = os.environ.pop(WHY_ENV, "")
    if why:
        print(why + "\n")
    print(f"CloseDesk — reading {settings.inbox_incoming}")

    def progress(stage: str, done: int, total: int, note: str) -> None:
        print(_progress_line(stage, done, total, note), flush=True)

    def read_new_mail(on_progress=progress, should_stop=None) -> dict:
        from controller_inbox.model_choice import load_at_start, load_said

        loaded = {"message": ""}

        def load_model() -> None:
            # Once the new mail is copied in and imported, and with no model loaded in LM Studio, CloseDesk has it load
            # one (the one used last, or the most capable that fits this computer), so the new mail is read with it.
            loaded.update(load_at_start(settings, on_progress))
            if loaded["message"]:
                print(f"  {loaded['message']}", flush=True)

        # Nobody should wait on minutes-long page reads for the dashboard to open.
        result = run_overnight(store, settings, limit=args.limit, on_progress=on_progress, vision_minutes=0, before_reading=load_model, should_stop=should_stop, page_ahead=args.no_serve)
        if loaded["message"]:
            stopped = bool(result.get("model") and result.get("model_note"))
            result["model_load"] = load_said(loaded, stopped=stopped)
        return result

    if args.no_serve:
        try:
            result = read_new_mail()
        except RunBusy as exc:
            print(exc)
        else:
            print()
            _print_overnight(result)
        return 0
    host = args.host or settings.host
    # Started again after an update from Settings (CLOSEDESK_REOPEN, set by the launcher): the page that asked for
    # the update is still open, waiting on the port CloseDesk was on, and reloads itself when it answers there.
    reopened = _reopened_port(store) if os.environ.get("CLOSEDESK_REOPEN") else 0
    from controller_inbox import doctor

    wanted = args.port or settings.port
    if reopened and doctor.port_free(host, reopened):
        port, running = reopened, False
    else:
        port, running = _port_to_use(host, wanted)
    if exact and port != wanted:
        print(f"Port {wanted}, which the CloseDesk window chose, is another program's now: it chooses again.", flush=True)
        return PORT_TAKEN
    if not port:
        return 1
    url = f"http://{host}:{port}/"
    if running:
        print(ALREADY_OPEN.format(url=url))
        older = doctor.opened_before_update(host, port)
        if older:
            print(
                f"\nThe one that is open is still {older}, from before the update. To use the new version, close that "
                "one (its window, or the black window it runs in), then open CloseDesk again."
            )
        if not args.no_browser:
            import webbrowser

            webbrowser.open(url)
        _shortcut_beside_an_open_one()
        return 0
    print(f"\nOpening {url}  (leave this window open; press Ctrl+C to stop)")
    # On that port no second tab is opened; on another (it was taken), the waiting page can't find it, so one is.
    if not args.no_browser and port != reopened:
        _open_browser_soon(url)
    # The dashboard opens first; the new mail is read behind it, its progress on the page's top bar (a local model
    # can take a minute an email: it read all of it before the page opened).
    return _serve(settings, store, host=host, port=port, startup=lambda job_progress, stopping: _read_behind(lambda say: read_new_mail(say, stopping), progress, job_progress, stopping))


def _shortcut_beside_an_open_one() -> None:
    """A launcher found CloseDesk open and shows that one: the shortcut is made and kept right all the same, as where
    CloseDesk is started. (One open since before an update that brought the shortcut never made it, and each start
    after that only showed it: no shortcut, and nothing said.)"""
    from controller_inbox import shortcut, updates

    if not updates.launcher_here():
        return
    said = shortcut.upkeep(new_environment=os.environ.pop(shortcut.NEW_ENVIRONMENT_ENV, "") == "1")
    if said.message:
        print(f"\n{said.message}", flush=True)


# What the launcher window calls each step of a run (shorter than the pages' web_api.STAGES for some).
_STEPS = {
    "updating": "Bringing stored mail up to date", "waiting": "Waiting for the run before to end", "model": "Loading a model in LM Studio", "outlook": "Outlook", "importing": "Reading file", "scans": "Reading the rest of long scans", "rereading": "Re-reading file",
    "reading": "Model reading", "summarizing": "Summarizing attachments", "vision": "Reading scans with the vision model",
    "indexing": "Indexing for search", "rechecking": "Checking for fraud again", "linking": "Looking for related mail", "statements": "Checking vendor statements", "holds": "Working out bills on hold", "digest": "Writing digest",
}


def _progress_line(stage: str, done: int, total: int, note: str) -> str:
    """A step of a run as the launcher window prints it: "  Summarizing attachments 1/2: Q3 pack.pdf"."""
    suffix = f" {done}/{total}" if total > 1 else ""
    # The note can say how long the model may take on a file, after its name: kept whole.
    return f"  {_STEPS.get(stage, stage)}{suffix}" + (f": {note[:100]}" if note else "")


# How long the start's reading waits for another run to end, and how often it looks. A CloseDesk just closed can take 15
# seconds to end, its run with it: opened again meanwhile, the new mail wasn't read, and nothing said so.
BUSY_WAIT, BUSY_LOOK = 60.0, 2.0


def _read_behind(read_new_mail, say, show, stopping=lambda: False) -> dict:
    """The start's reading of new mail, as the page's background job: its progress on the page (``show``) and in this
    window (``say``), and what it did in this window when done. ``stopping``: whether it was asked to stop."""
    from controller_inbox.overnight import RunBusy

    def both(stage: str, done: int, total: int, note: str) -> None:
        show(stage, done, total, note)
        say(stage, done, total, note)

    def once_free() -> dict:
        until = time.monotonic() + BUSY_WAIT
        while True:
            try:
                return read_new_mail(both)
            except RunBusy:
                if stopping() or time.monotonic() >= until:
                    raise
                both("waiting", 0, 0, "")
                time.sleep(BUSY_LOOK)

    try:
        result = once_free()
    except RunBusy as exc:
        # The overnight schedule (or another run) is reading, and goes on: nothing the user did, so the page says nothing.
        print(exc, flush=True)
        return {"kind": "outlook", "quiet": True, "message": str(exc)}
    except Exception as exc:
        print(f"Reading the new mail stopped: {exc}", flush=True)
        raise
    print(flush=True)
    _print_overnight(result)
    return result


def _port_to_use(host: str, port: int) -> tuple[int, bool]:
    """(the port the dashboard opens on, whether a CloseDesk already answers there). When another program has the
    port (LM Studio's server set to it, say), the next free one is used and said; 0 when none is free."""
    from controller_inbox import doctor

    answers = doctor.listening(host, port)
    if not answers and doctor.can_open(host, port):
        return port, False
    found = doctor.closedesk_on(host, port) if answers else ""
    if found == "mine":
        return port, True
    # Only this folder's CloseDesk, run by this person, is shown: another's (another folder's, or another person's on
    # a shared computer, who has the same 127.0.0.1) is another program here.
    other, running = doctor.next_port(host, port)
    if running:
        return other, True
    if not other:
        print(f"\nPort {port} and the twenty after it are all in use. Restart the computer, then open CloseDesk again.")
        return 0, False
    why = f"{doctor.ANOTHER[found]} is using port {port}" if answers else doctor.KEPT_BACK.format(port=port)
    print(f"\n{why}, so CloseDesk uses {other} this time.")
    return other, False


def new_files_said(count: int) -> str:
    """How many new files a run read, as its message starts: "No new files", "Read 1 new file", "Read 3 new files"."""
    if not count:
        return "No new files"
    return f"Read {count} new file{'' if count == 1 else 's'}"


def files_read_said(result: dict) -> str:
    """What a run read from the drop folder, as its message starts: "No new files.", "Read 3 new files, 1 already
    filed.". Only the drop folder's files are counted: mail copied in from Outlook is filed apart from them. So when
    the run brought new mail from Outlook, a count of none is left out ("No new files." would say nothing new came in,
    next to the Outlook line that says what did), or, when dropped files were already filed, said as the drop folder's."""
    count, already = result.get("ingested") or 0, result.get("already_read") or 0
    brought = ((result.get("outlook") or {}).get("new") or 0) + (result.get("graph_synced") or 0)
    if count or not brought:
        said = new_files_said(count)
    elif already:
        said = "No new files in the drop folder"
    else:
        return ""
    return said + (f", {already} already filed" if already else "") + "."


def _print_overnight(result: dict) -> None:
    print(result["headline"])
    if result.get("outlook_message"):
        print(result["outlook_message"])
    files = files_read_said(result)
    print(
        (f"{files} " if files else "")
        + "The local model"
        + (f" ({result['model']})" if result.get("model") else "")
        + f" read {result['read_by_bionic']}"
        + (f" (about {result['avg_seconds']}s each)" if result.get("avg_seconds") else "")
        + "."
    )
    print(
        "Folders — important {important}, informational {informational}, reference {reference}.".format(
            **result["folders"]
        )
    )
    if result.get("sample_note"):
        print(result["sample_note"])
    for row in result.get("failed_files", []):
        moved = " (moved to inbox/failed)" if row.get("moved") else ""  # else files_left says why
        print(f"Could not read {row['file']}: {row['error']}{moved}")
    if result.get("files_left"):
        print(result["files_left"])
    if result.get("calendar_note"):
        print(result["calendar_note"])
    if result.get("model_note"):
        print(result["model_note"])
    if result["waiting_on_bionic"]:
        print(f"Still waiting on the model: {result['waiting_on_bionic']} (they are filed from the script draft).")
    print(f"Digest: {result['digest_path']}")
    print(f"Log: {result['log_path']}")


ALREADY_OPEN = "\nCloseDesk is already open in another window: showing it ({url})."
# Set once this CloseDesk answers on its port (``_run_server``).
_answering = threading.Event()


def _open_browser_soon(url: str) -> None:
    """Open the page once CloseDesk answers there: a slow computer opened it first, on "can't be reached". A start that
    fails opens none."""
    import webbrowser

    global _answering
    answering = _answering = threading.Event()

    def when_it_answers() -> None:
        answering.wait()
        webbrowser.open(url)

    threading.Thread(target=when_it_answers, name="open-browser", daemon=True).start()


def _opened_meanwhile(host: str, port: int, *, wait: float = 0.0) -> bool:
    """Whether this CloseDesk, started a moment before by a second double-click, has the port by now (it said nothing
    there as this one looked). It was the one with the error, "address already in use". ``wait``: how long one that is
    just opening may take to answer."""
    from controller_inbox import doctor

    until = time.monotonic() + wait
    while doctor.listening(host, port):
        found = doctor.closedesk_on(host, port)
        if found == "mine":
            from controller_inbox.app_window import url_for

            print(ALREADY_OPEN.format(url=url_for(host, port)), flush=True)
            return True
        if found or time.monotonic() >= until:
            return False
        time.sleep(0.2)
    return False


def _llm_check(settings: Settings, store: Store, *, sample: bool) -> int:
    from controller_inbox.local_llm import LocalReader, check_model

    status = check_model(settings, timeout=4, use_cache=False)
    print(status.describe())
    if status.loaded:
        print("Loaded in LM Studio: " + ", ".join(status.loaded))
    elif status.models:
        print("Models the server lists: " + ", ".join(status.models))
    if not status.active:
        print(
            "\nTo fix: open CloseDesk. It opens LM Studio and loads a model by itself, and Settings → Local model says how that stands.\n"
            f"CloseDesk looks at {settings.llm_base_url}. Change it with CONTROLLER_INBOX_LLM_BASE_URL."
        )
        return 1
    if not sample:
        return 0
    packet = {
        "email_id": "sample",
        "subject": "Invoice INV-2201 from Harbor Packaging — due October 1",
        "sender_name": "Harbor AP",
        "sender_email": "ap@harbor.example",
        "received_at": datetime.now(timezone.utc).isoformat(),
        "body": "Hello, please find invoice INV-2201 for $2,200.00 attached. Payment is due October 1, 2026. Thanks!",
        "attachments": [],
        "filenames": ["INV-2201.pdf"],
        "extracted": {"invoice_numbers": ["INV-2201"], "amounts": [2200.0], "due_dates": ["2026-10-01"]},
        "script_draft": {"category": "ap_invoice", "folder": "important", "importance": "medium", "flags": []},
    }
    with LocalReader(settings, model=status.model) as reader:
        started = time.monotonic()
        parsed = reader.read(packet)
        elapsed = time.monotonic() - started
    if not parsed:
        print(f"The model answered, but not with usable JSON ({reader.stats.last_error or 'unparseable reply'}).")
        print("Try a stronger instruction-following model, e.g. a 7B/8B instruct model.")
        return 1
    print(f"Sample reading in {elapsed:.1f}s:")
    print(json.dumps(parsed, indent=2, ensure_ascii=False))
    waiting = store.counts()["waiting_on_bionic"]
    if waiting:
        print(f"\n{waiting} message(s) are waiting. At this speed that is about {elapsed * waiting / 60:.0f} minute(s).")
    return 0


def _print_run_summary(records, payload) -> None:
    print(f"Processed {len(records)} email(s).")
    for rec in sorted(records, key=lambda r: r.importance_score, reverse=True)[:8]:
        flags = f" [{', '.join(rec.flags)}]" if rec.flags else ""
        folder = rec.folder or "unfiled"
        print(
            f"  {folder:<14} {IMPORTANCE_LABELS[rec.importance]:<8} {DOCUMENT_LABELS[rec.category]:<28} "
            f"{rec.subject[:60]}{flags}"
        )
    if payload:
        print(f"\nDigest {payload['date']}: {payload['headline']}")


def _graph_mailbox(settings: Settings, *, interactive: bool = False):
    """``interactive``: someone is at the terminal, so a sign-in that has run out can be asked for there."""
    if not settings.graph_configured:
        raise SystemExit(
            "Azure is not configured. Set AZURE_CLIENT_ID (and optionally AZURE_TENANT_ID) "
            "in .env — see README — or use the drop folder: python -m controller_inbox run"
        )
    from controller_inbox.graph import GraphClient, GraphMailbox

    client = GraphClient(
        client_id=settings.azure_client_id,
        tenant_id=settings.azure_tenant_id,
        client_secret=settings.azure_client_secret,
        mailbox=settings.mailbox,
        cache_path=settings.token_cache_path,
        interactive=interactive,
    )
    return GraphMailbox(client)


def _tidy_memory_less_often() -> None:
    """A page of a big mailbox is made of hundreds of thousands of small records, and Python stopped to look for
    garbage every few hundred of them: a third to a half of the time of the longest lists. It still looks, less often,
    and goes through the old records sooner than it would by itself, so they don't pile up while mail is read."""
    gc.set_threshold(25_000, 10, 5)


def _serve(settings: Settings, store: Store, host: str | None, port: int | None, *, startup=None) -> int:
    """Run the dashboard. ``startup``: work for the page's background job as it opens (``run``'s reading of new
    mail), given the job's progress function and whether it was asked to stop. Returns 0, or ``updates.UPDATE_AND_RESTART`` when Settings' Update
    button stopped it."""
    from controller_inbox.web import create_app, is_loopback

    if host:
        settings.host = host
    if port is None:
        # Opened without `run` (serve, demo --serve): the same care about a port that is taken.
        port, running = _port_to_use(settings.host, settings.port)
        if running:
            print(f"CloseDesk is already running at http://{settings.host}:{port}/")
            return 0
        if not port:
            return 1
        print(f"CloseDesk is at http://{settings.host}:{port}/  (press Ctrl+C to stop)")
    _tidy_memory_less_often()
    app = create_app(settings, store)
    app.state.mark = _MARKS.get(settings.data_dir)
    if _opened_meanwhile(settings.host, port):
        return 0  # before this one starts reading the new mail beside it
    # Whether the first set-up is for this person: decided before the mail in the drop folder is read, which would look
    # like someone who had used CloseDesk already.
    first_setup.decide(store, settings)
    if startup is not None:
        # Before the automatic sync's first check, so the two don't both start: it waits while this runs.
        job = app.state.job
        job.start(lambda progress: startup(progress, lambda: job.stopping), about={"kind": "startup", "auto": True})
    # Automatic Outlook sync while the dashboard is open (Settings → Sync inbox).
    app.state.start_outlook_sync()
    # Files put into the drop folder while CloseDesk is open are read by themselves (drop_watch.py).
    app.state.drop_watch.start()
    # LM Studio opened, its server started and a model loaded, when the person uses one: no page waits for it.
    app.state.model_ready.begin()
    app.state.waiting.go_on()  # questions that waited for the model when CloseDesk was closed
    # Mail stored by an older version is linked to its conversations, and its invitations put on the calendar, in the
    # background, once.
    # Beside a start's reading, only once that is past what both of them do.
    job = app.state.job if startup is not None else None
    threading.Thread(target=_link_stored_mail, args=(settings, store, job, FIRST_PAGE_FIRST), name="link-mail", daemon=True).start()
    # Today's copy of the database (Settings → Backups), beside the start.
    from controller_inbox import backups

    threading.Thread(target=backups.daily, args=(store, settings), name="daily-copy", daemon=True).start()
    if not is_loopback(settings.host):
        names = ", ".join(sorted(app.state.answers_to.copy()))  # a copy: a slow network's names may be put in just now
        if any(asked.is_alive() for asked in app.state.names_asked):
            names += ", and more of this computer's names and addresses once the network has said them"
        print(
            f"\nWARNING: CloseDesk is listening on {settings.host}, beyond this computer. There is no login: "
            "anyone who can reach this address can read your mail.\n"
            f"Addresses it answers on: {names}\n"
            "Use CONTROLLER_INBOX_HOST=127.0.0.1 to keep it on this computer only.\n",
            flush=True,
        )
    # As it opens, and once a day at most while it is open: whether a newer CloseDesk is out (updates.py). The answer
    # as it opens is the question the first page asks, with whether an update asked for before didn't finish.
    from controller_inbox import updates

    after = updates.after_update(store)
    app.state.update_question.begin(store, settings, failed=after == "failed", newest=after == "newest")
    updates.start_checking(store, settings)
    from controller_inbox import shortcut

    # Said by launch.py for this start only: what this CloseDesk starts isn't told it again.
    new_environment = os.environ.pop(shortcut.NEW_ENVIRONMENT_ENV, "") == "1"
    if updates.launcher_here():
        # Started by a launcher (or the window): the CloseDesk shortcut is made the first time, and kept right after
        # that (shortcut.py), beside the start.
        shortcut.upkeep_soon(new_environment=new_environment, heard=app.state.shortcut_note.put)
    _run_server(app, host=host or settings.host, port=port or settings.port)
    # Settings' Update button (or the question's) stopped it: the launcher updates CloseDesk and starts it again.
    if getattr(app.state, "update_asked", False):
        _remember_port(store, port or settings.port)
        updates.remember_update_asked(store)
        print("\nCloseDesk stops now to update, and opens again by itself when the update is done.", flush=True)
        return updates.UPDATE_AND_RESTART
    return 0


REOPEN_PORT_KEY = "update_reopen_port"


def _remember_port(store: Store, port: int) -> None:
    """The port CloseDesk was on when it stopped to update: the page that asked waits on it."""
    store.set_state(REOPEN_PORT_KEY, str(port))


def _reopened_port(store: Store) -> int:
    """The port remembered when CloseDesk stopped to update (0 when none), read once."""
    saved = store.get_state(REOPEN_PORT_KEY) or ""
    if saved:
        store.set_state(REOPEN_PORT_KEY, "")
    return int(saved) if saved.isdecimal() else 0


def _run_server(app, *, host: str, port: int) -> None:
    """Serve ``app`` until Ctrl+C (the launcher's window says to press it: no error), or until it asks to stop (``app.state.stop_server``: Settings' Update button),
    after the request that asked has been answered."""
    import uvicorn

    class Server(uvicorn.Server):
        async def startup(self, *args, **kwargs) -> None:
            await super().startup(*args, **kwargs)
            if self.started:
                _answering.set()

    server = Server(uvicorn.Config(app, host=host, port=port, log_level="warning", timeout_graceful_shutdown=10))
    refused: list[OSError] = []  # why the port couldn't be opened, which uvicorn would print by itself

    def keep(record: logging.LogRecord) -> bool:
        if server.started or not isinstance(record.msg, OSError):
            return True
        refused.append(record.msg)
        return False

    said = logging.getLogger("uvicorn.error")
    said.addFilter(keep)

    def stop() -> None:
        server.should_exit = True

    app.state.stop_server = stop
    from controller_inbox.app_window import STOP_WITH_PARENT

    if os.environ.pop(STOP_WITH_PARENT, "") == "1" and sys.stdin is not None:
        # Started by the CloseDesk window, which holds this one's input open: once the window's process ends, however
        # it ends (closed, Cmd+Q, ended in Task Manager), the input ends and CloseDesk stops as Ctrl+C stops it.
        try:
            fd = sys.stdin.fileno()
        except (AttributeError, OSError, ValueError):
            fd = None
        if fd is not None:
            threading.Thread(target=_stop_when_input_ends, args=(fd, stop), name="stop-with-window", daemon=True).start()
    try:
        server.run()
    except KeyboardInterrupt:
        print("\nCloseDesk stopped.", flush=True)
    except SystemExit:
        if not refused:
            raise
        if _opened_meanwhile(host, port, wait=10):
            return
        # In plain words: Windows says "[Errno 10048] only one usage of each socket address".
        taken = refused[0].errno in (errno.EADDRINUSE, errno.EACCES)
        why = "it is in use by another program on this computer." if taken else refused[0]
        print(f"\nCloseDesk couldn't open on port {port}: {why}", flush=True)
        if taken:
            print("Open CloseDesk again: it then uses another port.", flush=True)
        raise
    finally:
        said.removeFilter(keep)
    if (waiting := getattr(app.state, "waiting", None)) is not None:
        waiting.close()  # what waits for the model is gone on with the next time CloseDesk opens
    if (writing := getattr(app.state, "answers", None)) is not None:
        writing.stop_all()  # an answer still being written is saved as far as it got
    if not server.started and not server.should_exit:
        # The port couldn't be opened (uvicorn has said why): as uvicorn.run does, end with an error.
        raise SystemExit(3)


# How long CloseDesk waits, once its command is done, for what still runs beside it before it ends all the same.
LEAVE_WAIT = 5


def exit_code(code) -> int:
    """The number a program ends with for what ``SystemExit`` was given."""
    return code if isinstance(code, int) else 0 if code is None else 1


def leave_now(code: int) -> None:
    """End CloseDesk's program at once, with ``code``."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except (AttributeError, OSError, ValueError):
            pass
    os._exit(code)


def leave_within(code, seconds: float = LEAVE_WAIT) -> None:
    """Once CloseDesk's command is done: end with ``code`` within ``seconds``, whatever still runs beside it. Python
    otherwise waits for every such thread as it ends: a reply the local model is still writing, for a page that is gone,
    kept CloseDesk open unseen for a minute or more after its window closed (in a Mac's Dock, where opening CloseDesk
    then did nothing), and held up the update or the launcher waiting for it to stop."""
    code = exit_code(code)

    def leave() -> None:
        time.sleep(seconds)
        leave_now(code)

    threading.Thread(target=leave, name="leave-within", daemon=True).start()


def _stop_when_input_ends(fd: int, stop) -> None:
    """Read the input ``fd`` (nothing is sent on it) until it ends, then ``stop``. Read beneath Python's own reader of
    it: a thread still waiting inside that one when CloseDesk stops by itself (to update) makes Python end with an
    error instead of CloseDesk's exit code."""
    try:
        while os.read(fd, 65536):
            pass
    except OSError:
        pass
    stop()


# The steps of a start's reading that come once stored mail is up to date: the work beside it can go on then.
_PAST_STORED_MAIL = ("model", "reading", "summarizing", "vision", "indexing", "linking")
LINK_LOOK = 0.5


# How long the first page is given to itself after a start: working out Month-end beside it doubled its time.
FIRST_PAGE_FIRST = 10.0


def _link_stored_mail(settings: Settings, store: Store, job=None, settle: float = 0.0) -> None:
    """File mail stored by an older version under its conversation keys, in the background. Without the run lock:
    it only writes link keys and conversation headers, a batch at a time, so Process new mail and the Outlook sync
    aren't kept waiting on the first start after an update.

    ``settle``: seconds to leave the first page alone before working out what other pages will want.

    ``job``: the start's reading of new mail. It does the same itself first, so this waits until that is done (or a
    model is reading, which can take hours), rather than doing it all twice beside an open page."""
    from controller_inbox import calendar_events, fraud, links

    while job is not None and (now := job.snapshot())["state"] == "running" and now["stage"] not in _PAST_STORED_MAIL:
        time.sleep(LINK_LOOK)

    try:
        finish_filing(store, settings)  # CloseDesk was closed just after storing an email
    except Exception:
        log.warning("Couldn't finish filing mail yet", exc_info=True)
    try:
        fraud.finish_rechecks(store, settings)  # CloseDesk was closed while a verdict's mail was being checked again
    except Exception:
        log.warning("Couldn't check mail for fraud again yet", exc_info=True)
    try:
        links.catch_up(store, settings)
    except Exception:  # the next run catches up instead
        log.warning("Couldn't link the stored mail yet", exc_info=True)
    try:
        # The invitations of mail stored before meetings were kept, onto the calendar (once).
        calendar_events.catch_up_invites(store, settings)
    except Exception:
        log.warning("Couldn't read the stored invitations yet", exc_info=True)
    from controller_inbox import month_end, services, usual, vendor_page

    time.sleep(settle)
    month_end.ready(store, settings, services.board_day(store, settings))  # so the page opens at once the first time too
    vendor_page.index(store, settings)  # and the first email opened has its links to hand
    usual.ready(store, settings, services.board_day(store, settings))  # and Bills to pay what each vendor usually charges
    from controller_inbox import patterns

    patterns.make_ready()  # and the first question asked isn't kept waiting on them


# How Outlook can be connected (outlook_sync.routes), as the commands say it.
OUTLOOK_ROUTES = {"classic": "classic Outlook on this computer", "graph": "Microsoft 365 sign-in"}


def watch_tick(settings: Settings, store: Store, *, force_digest: bool = False, now: datetime | None = None) -> dict:
    """One watch cycle. Never touches the sample mailbox.

    A connected classic Outlook is read as Settings → Sync inbox says: only once the user agreed, with automatic sync
    on, and as often as chosen there (``force_digest``, a single check: now). It is only read, and never started.

    After the digest hour, today's digest is (re)built when there is none yet or new mail came in, even if
    another run already saved one.
    """
    from controller_inbox import backups, graph, outlook_sync
    from controller_inbox.folder_mail import ingest_folder
    from controller_inbox.overnight import GRAPH_NOTE_KEY, _sync_outlook, checked_again, graph_since, read_queue, run_lock

    records = []
    outlook: dict = {}
    reading: dict = {"read_ids": []}
    graph_note = ""
    with run_lock(settings) as locked:
        if locked:
            at = now or datetime.now(timezone.utc)
            checked_again(store, settings, now)
            if force_digest or outlook_sync.due(store, at):
                outlook = _sync_outlook(store, settings, None, at, None, start=False)
                records = [email for email in map(store.get_email, outlook.get("new_ids") or []) if email]
            if settings.graph_configured:
                try:
                    after = graph_since(store, settings, datetime.now(timezone.utc))
                    records.extend(ingest_mailbox(_graph_mailbox(settings), store, settings, received_after=after))
                except Exception as exc:  # Outlook being down must not stop the drop folder or the digest
                    log.warning("Outlook sync failed", exc_info=True)
                    graph_note = trouble.said(exc, settings.data_dir) or graph.said(exc)
                store.set_state(GRAPH_NOTE_KEY, graph_note)
            records.extend(ingest_folder(store, settings))
            long_scans.read_rest(store, settings)
            backups.daily(store, settings)
            if records or store.counts()["waiting_on_bionic"]:
                reading = read_queue(store, settings)
    now = now or datetime.now(settings.tz)
    as_of = board_day(store, settings, now)
    wrote = None
    if now.hour >= settings.digest_hour:
        changed = bool(records or reading["read_ids"]) or outlook_sync.changed(outlook)
        if force_digest or changed or not store.get_digest(as_of.isoformat()):
            payload = make_digest(store, settings, as_of=as_of, now=now)
            write_digest_files(payload, settings.digest_dir, as_of.isoformat())
            wrote = payload
    return {
        "records": records,
        "read": len(reading["read_ids"]),
        "digest": wrote,
        "busy": not locked,
        "graph_note": graph_note,
        "outlook_note": outlook.get("note") or "",
    }


def _watch(settings: Settings, store: Store, *, once: bool) -> int:
    from controller_inbox import outlook_sync

    # A connected Outlook that Settings doesn't keep up to date by itself isn't read here either.
    reads = [route for route in outlook_sync.routes(store, settings) if route != "classic" or outlook_sync.config(store)["auto"]]
    names = {"classic": "classic Outlook", "graph": "Outlook (Microsoft 365)"}
    source = " and ".join([*(names[route] for route in reads), f"the drop folder {settings.inbox_incoming}"])
    print(f"Watching {source}. Digest at {settings.digest_hour}:00 each day. Ctrl+C to stop.")
    said = ""  # why classic Outlook couldn't be read, said once and not at every check while it is closed

    def tick() -> bool:
        nonlocal said
        stamp = datetime.now(settings.tz).isoformat(timespec="seconds")
        try:
            result = watch_tick(settings, store, force_digest=once)
            if result.get("busy"):
                print(f"{stamp} another run is processing mail; checking again next time.")
            else:
                print(f"{stamp} read {len(result['records'])} message(s); model read {result['read']}")
            if result.get("graph_note"):
                print(f"{stamp} {result['graph_note']} The drop folder was still read.", flush=True)
            note = result.get("outlook_note") or ""
            if note and note != said:
                print(f"{stamp} {note} The drop folder was still read.", flush=True)
            said = note
            payload = result["digest"]
            if payload:
                print(f"Digest {payload['date']} written: {payload['headline']}")
        except Exception as exc:  # one bad check (network, Outlook, a file) must not stop the watch
            log.exception("watch check failed")
            print(f"{stamp} this check failed ({type(exc).__name__}: {exc}). Trying again in {max(30, settings.poll_seconds)}s.", flush=True)
            return False
        return True

    ok = tick()
    if once:
        return 0 if ok else 1
    while True:
        time.sleep(max(30, settings.poll_seconds))
        tick()


def _print_csv(text: str) -> None:
    """Print a CSV as it is: its rows end as a CSV's do already, and Windows would add to that (a blank row after each)."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(newline="")
    sys.stdout.write(text)


def export_actions_csv(store: Store, today: str = "") -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["priority", "due_date", "status", "title", "subject", "sender", "category", "source", "email_id", "note"]
    )
    for action, email in store.list_actions(status=None):
        # The sender writes the subject (and a title can quote it): guarded as in the fraud log export.
        writer.writerow(
            [
                action.priority.value,
                (action.shown_day(today) if today else action.due_date) or "",
                action.status.value,
                _cell(action.title),
                _cell(email.subject),
                _cell(email.sender_email),
                email.category.value,
                action.source,
                email.id,
                (MARKED_NOTE if marked_fraud(email.flags) else HELD_NOTE) if attachments_locked(email) else CHECK_FIRST if doubted(email) else "",
            ]
        )
    return buf.getvalue()


if __name__ == "__main__":
    raise SystemExit(main())
