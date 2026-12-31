from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import unicodedata
import uuid
from collections import Counter
from types import SimpleNamespace
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Collection, Iterable, Iterator

from controller_inbox import memo
from controller_inbox.models import (
    READING_VERSION,
    ActionItem,
    ActionStatus,
    AttachmentRecord,
    Changed,
    DocumentType,
    EmailRecord,
    ExtractedFields,
    Importance,
    OtherReading,
    amount_on_lists,
    plain_reasons,
    plain_summary,
)
from controller_inbox.patterns import when_used

# Python 3.12 deprecated sqlite3's built-in datetime adapter; this is the same format it wrote.
sqlite3.register_adapter(datetime, lambda value: value.isoformat(" "))


SCHEMA = """
CREATE TABLE IF NOT EXISTS emails (
    id TEXT PRIMARY KEY,
    subject TEXT NOT NULL,
    sender_name TEXT,
    sender_email TEXT,
    received_at TEXT,
    body_text TEXT,
    body_preview TEXT,
    has_attachments INTEGER,
    outlook_importance TEXT,
    is_read INTEGER,
    category TEXT,
    category_confidence REAL,
    importance TEXT,
    importance_score INTEGER,
    importance_reasons TEXT,
    flags TEXT,
    extracted TEXT,
    source TEXT,
    conversation_id TEXT,
    internet_message_id TEXT,
    writeback_status TEXT,
    created_at TEXT,
    folder TEXT,
    summary TEXT,
    model_status TEXT,
    source_path TEXT DEFAULT '',
    reply_to TEXT DEFAULT '',
    threading TEXT DEFAULT '',
    read_version INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS attachments (
    id TEXT PRIMARY KEY,
    email_id TEXT NOT NULL,
    filename TEXT,
    content_type TEXT,
    size_bytes INTEGER,
    sha256 TEXT,
    extracted_text TEXT,
    document_type TEXT,
    document_confidence REAL,
    extracted_fields TEXT,
    classification_reasons TEXT,
    FOREIGN KEY(email_id) REFERENCES emails(id)
);

CREATE TABLE IF NOT EXISTS action_items (
    id TEXT PRIMARY KEY,
    email_id TEXT NOT NULL,
    title TEXT NOT NULL,
    detail TEXT,
    due_date TEXT,
    priority TEXT,
    status TEXT,
    source TEXT,
    created_at TEXT,
    bill TEXT DEFAULT '',
    FOREIGN KEY(email_id) REFERENCES emails(id)
);

-- The bills of an email dealt with one by one (Bills to pay): 'done', or 'not_bill' for a receipt, a quote, an invoice
-- of our own. ``bill`` is which of the email's invoices (``invoices.Invoice.key``); ``tasks`` the tasks closed with it,
-- which Undo opens again.
CREATE TABLE IF NOT EXISTS bill_marks (
    email_id TEXT NOT NULL,
    bill TEXT NOT NULL,
    mark TEXT NOT NULL,
    tasks TEXT DEFAULT '',
    at TEXT DEFAULT '',
    PRIMARY KEY (email_id, bill)
);

-- What the user said of two emails with one invoice number (same_bill.py): 'same', this one is another copy and was
-- closed as one, or 'different', two bills.
CREATE TABLE IF NOT EXISTS copy_answers (
    email_id TEXT NOT NULL,
    other_id TEXT NOT NULL,
    answer TEXT NOT NULL,
    at TEXT NOT NULL,
    PRIMARY KEY (email_id, other_id)
);

-- What the user set about paying a bill (pay_word.py), each kept: 'hold', 'ok' (who gave it, and when), 'lifted', or
-- 'not' for a colleague's hold about none of the bills. ``bill`` is as in ``bill_marks``; ``note_id`` the colleague's
-- email a hold was taken from, with who wrote it.
CREATE TABLE IF NOT EXISTS pay_marks (
    n INTEGER PRIMARY KEY AUTOINCREMENT,
    email_id TEXT NOT NULL,
    bill TEXT DEFAULT '',
    state TEXT NOT NULL,
    who TEXT DEFAULT '',
    address TEXT DEFAULT '',
    said_on TEXT DEFAULT '',
    reason TEXT DEFAULT '',
    note_id TEXT DEFAULT '',
    at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_pay_marks_email ON pay_marks(email_id);

-- What you ticked and noted on the Month-end page (month_end.py), each for its own month. ``kind``: 'missing' or
-- 'statement' (a vendor's that isn't here, by its last bill before), 'late' (came later, for the month) or 'open'; ``bill``
-- is as in ``bill_marks``. ``said`` keeps the row as it was then (JSON), for when it goes off the page.
CREATE TABLE IF NOT EXISTS month_marks (
    month TEXT NOT NULL,
    kind TEXT NOT NULL,
    email_id TEXT NOT NULL,
    bill TEXT NOT NULL DEFAULT '',
    ticked_at TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    said TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (month, kind, email_id, bill)
);

-- The payment runs (pay_run.py): bills chosen to be paid together, listed for whoever approves. ``state``: 'open' until
-- it is marked paid ('paid', on the day ``paid_on``) or set aside ('aside').
CREATE TABLE IF NOT EXISTS pay_runs (
    n INTEGER PRIMARY KEY AUTOINCREMENT,
    state TEXT NOT NULL DEFAULT 'open',
    made_at TEXT NOT NULL DEFAULT '',
    made_on TEXT NOT NULL DEFAULT '',
    changed_at TEXT NOT NULL DEFAULT '',
    paid_on TEXT NOT NULL DEFAULT ''
);

-- The bills of each: ``bill`` is as in ``bill_marks``, ``said`` the bill as it was when it was chosen (JSON). ``marked``
-- is the stamp of the mark the run gave it when it was marked paid, so its Undo puts back that one and no later one;
-- ``left_out`` why it wasn't marked then.
CREATE TABLE IF NOT EXISTS pay_run_bills (
    run INTEGER NOT NULL,
    email_id TEXT NOT NULL,
    bill TEXT NOT NULL DEFAULT '',
    place INTEGER NOT NULL DEFAULT 0,
    said TEXT NOT NULL DEFAULT '{}',
    marked TEXT NOT NULL DEFAULT '',
    left_out TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (run, email_id, bill)
);

CREATE TABLE IF NOT EXISTS digests (
    period_date TEXT PRIMARY KEY,
    generated_at TEXT,
    markdown TEXT,
    html TEXT,
    payload TEXT
);

CREATE TABLE IF NOT EXISTS sync_state (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS corrections (
    id TEXT PRIMARY KEY,
    email_id TEXT,
    previous_category TEXT,
    corrected_category TEXT,
    reason TEXT,
    sender_email TEXT,
    subject TEXT,
    created_at TEXT,
    -- When you said it is for its own email only, and no longer files the sender's other mail (learn.forget).
    forgotten_at TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS fraud_trust (
    kind TEXT NOT NULL,
    value TEXT NOT NULL,
    verdict TEXT NOT NULL,
    source TEXT,
    note TEXT,
    created_at TEXT,
    PRIMARY KEY (kind, value)
);

CREATE TABLE IF NOT EXISTS fraud_checks (
    email_id TEXT PRIMARY KEY,
    score INTEGER,
    level TEXT,
    signals TEXT,
    checked_at TEXT
);

-- What an email that was divided anew says as it came: its text and its files (JSON), for the check for payment fraud
-- alone (models.OtherReading). Of a held email that was deleted it stays, as its row in held_gone does.
CREATE TABLE IF NOT EXISTS other_readings (
    email_id TEXT PRIMARY KEY,
    body_text TEXT DEFAULT '',
    files TEXT DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS fraud_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT,
    email_id TEXT,
    event TEXT,
    level TEXT,
    score INTEGER,
    sender_email TEXT,
    subject TEXT,
    signals TEXT,
    note TEXT
);

CREATE TABLE IF NOT EXISTS findings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email_id TEXT NOT NULL,
    at TEXT,
    question TEXT,
    text TEXT,
    drew_on TEXT  -- the emails the model had read when it wrote the note (JSON ids)
);

CREATE INDEX IF NOT EXISTS idx_findings_email ON findings(email_id);

-- An email held as possible payment fraud that was then deleted in Outlook (or reported there as junk): what is needed
-- to know a copy of it in other mail, so that getting rid of it doesn't open the colleague's forward of it. Its own
-- text, its files by their SHA-256 and that of their text, its invoice numbers and its conversation's keys (JSON).
CREATE TABLE IF NOT EXISTS held_gone (
    email_id TEXT PRIMARY KEY,
    subject TEXT DEFAULT '',
    sender_name TEXT DEFAULT '',
    sender_email TEXT DEFAULT '',
    body_text TEXT DEFAULT '',
    received_at TEXT DEFAULT '',
    created_at TEXT DEFAULT '',
    files TEXT DEFAULT '[]',
    texts TEXT DEFAULT '[]',
    invoices TEXT DEFAULT '[]',
    keys TEXT DEFAULT '[]',
    marked INTEGER DEFAULT 0,
    gone_at TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS embeddings (
    key TEXT NOT NULL,
    model TEXT NOT NULL,
    email_id TEXT NOT NULL,
    text_key TEXT NOT NULL,
    vector BLOB NOT NULL,
    PRIMARY KEY (key, model)
);

CREATE TABLE IF NOT EXISTS file_summaries (
    attachment_id TEXT PRIMARY KEY,
    text_key TEXT NOT NULL,
    summary TEXT NOT NULL,
    model TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS chats (
    id TEXT PRIMARY KEY,
    title TEXT DEFAULT '',
    created_at TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS chat_turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id TEXT NOT NULL,
    role TEXT NOT NULL,
    text TEXT DEFAULT '',
    data TEXT DEFAULT '{}',
    at TEXT
);

CREATE INDEX IF NOT EXISTS idx_chat_turns ON chat_turns(chat_id);

CREATE TABLE IF NOT EXISTS chat_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id TEXT NOT NULL,
    filename TEXT NOT NULL,
    content_type TEXT DEFAULT '',
    size_bytes INTEGER DEFAULT 0,
    sha256 TEXT DEFAULT '',
    text TEXT DEFAULT '',
    added_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_chat_files ON chat_files(chat_id);

CREATE TABLE IF NOT EXISTS cost_codings (
    email_id TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'unmatched',
    codes TEXT DEFAULT '[]',
    others TEXT DEFAULT '[]',
    unlisted TEXT DEFAULT '[]',
    signature TEXT DEFAULT '',
    decided_at TEXT DEFAULT '',
    checked_at TEXT,
    sender_email TEXT DEFAULT '',
    vendor TEXT DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_cost_codings_status ON cost_codings(status);

-- "We have it" on a statement check (statements.py): an invoice the user has though it isn't in the mail, by the
-- vendor's domain or address, so next month's statement remembers it. Stays when the mail is cleared, as trust does.
CREATE TABLE IF NOT EXISTS statement_have (
    vendor TEXT NOT NULL,
    invoice TEXT NOT NULL,
    at TEXT NOT NULL,
    PRIMARY KEY (vendor, invoice)
);

-- A page the vision model read, beside the reading CloseDesk had of it (OCR's, or the PDF's own text): both are
-- kept, and the page is shown as whichever holds up best (see vision.py).
CREATE TABLE IF NOT EXISTS page_readings (
    attachment_id TEXT NOT NULL,
    page INTEGER NOT NULL,
    first TEXT NOT NULL,
    model_text TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    seconds REAL NOT NULL DEFAULT 0,
    comparison TEXT NOT NULL DEFAULT '{}',
    -- The file the page was read from: a reading never shows on another file that took the same name.
    sha256 TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    PRIMARY KEY (attachment_id, page)
);

-- What the user fixed on a file's page (the Page tab): a box read wrong, a table missed, an outline that isn't a
-- table. Applied to that file at once, and learnt for later files from the same sender (fixes.py).
CREATE TABLE IF NOT EXISTS page_fixes (
    id TEXT PRIMARY KEY,
    attachment_id TEXT NOT NULL,
    sha256 TEXT NOT NULL DEFAULT '',
    page INTEGER NOT NULL,
    kind TEXT NOT NULL,
    x REAL NOT NULL DEFAULT 0,
    y REAL NOT NULL DEFAULT 0,
    w REAL NOT NULL DEFAULT 0,
    h REAL NOT NULL DEFAULT 0,
    was TEXT NOT NULL DEFAULT '',
    now TEXT NOT NULL DEFAULT '',
    anchor TEXT NOT NULL DEFAULT '{}',
    sender TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_page_fixes_attachment ON page_fixes(attachment_id);
CREATE INDEX IF NOT EXISTS idx_page_fixes_sender ON page_fixes(sender);

-- A page the vision model couldn't read (the server failed or timed out): after a second failure on the same
-- file it is left for the user to ask for, so one bad page doesn't stop every overnight run.
CREATE TABLE IF NOT EXISTS page_failures (
    attachment_id TEXT NOT NULL,
    page INTEGER NOT NULL,
    sha256 TEXT NOT NULL DEFAULT '',
    tries INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    -- The model that failed on it: another model's failures don't keep it from reading the page.
    model TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (attachment_id, page)
);
-- Messages copied from classic Outlook (outlook_sync.py): Outlook's id for each, the email it became, and what
-- Outlook last said about it, so the next sync sees what changed. ``owned``: CloseDesk filed it from Outlook (a
-- deletion in Outlook removes it); 0 when the same message was already here, dropped in by hand.
-- The keys each email is filed under to find the emails that belong with it (links.py): its conversation, its
-- invoice and PO numbers, its files and their names.
CREATE TABLE IF NOT EXISTS email_keys (
    email_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (email_id, kind, value)
);
CREATE INDEX IF NOT EXISTS idx_email_keys_value ON email_keys(kind, value);

-- What the local model said about two emails nothing else links (link_judge.py): same matter or not, and why.
-- a < b. ``key`` says what the verdict was made from, so it is asked again only when that changes.
CREATE TABLE IF NOT EXISTS ai_links (
    a TEXT NOT NULL,
    b TEXT NOT NULL,
    same INTEGER NOT NULL,
    why TEXT DEFAULT '',
    key TEXT DEFAULT '',
    at TEXT DEFAULT '',
    PRIMARY KEY (a, b)
);
CREATE INDEX IF NOT EXISTS idx_ai_links_b ON ai_links(b);
CREATE TABLE IF NOT EXISTS ai_link_checks (
    email_id TEXT PRIMARY KEY,
    version TEXT NOT NULL
);

-- Meetings (calendar_events.py): one row per occurrence, from classic Outlook's calendar, from invitations that
-- came by mail (email_id), or the sample's. Times in UTC; an all-day meeting's start and end are dates. An update to
-- one occurrence of a repeating meeting names the start it replaces (occurrence); expanded is when an invitation's
-- repeats were worked out (they are again overnight, calendar_events.refresh_invites). Source 'held': only the
-- meeting an invitation on held mail named (its uid), nothing of what it says. A private one keeps its time, not its
-- title, place or people. calendar: whose it is when it isn't the user's own (another mailbox open in Outlook, or the
-- name a dropped calendar file gives itself).
CREATE TABLE IF NOT EXISTS meetings (
    id TEXT PRIMARY KEY,
    uid TEXT NOT NULL,
    source TEXT NOT NULL,
    start TEXT NOT NULL,
    "end" TEXT NOT NULL,
    all_day INTEGER DEFAULT 0,
    subject TEXT DEFAULT '',
    location TEXT DEFAULT '',
    organizer TEXT DEFAULT '',
    attendees TEXT DEFAULT '[]',
    cancelled INTEGER DEFAULT 0,
    recurring INTEGER DEFAULT 0,
    busy TEXT DEFAULT '',
    email_id TEXT DEFAULT '',
    sequence INTEGER DEFAULT 0,
    sender TEXT DEFAULT '',
    received TEXT DEFAULT '',
    first_seen TEXT DEFAULT '',
    occurrence TEXT DEFAULT '',
    expanded TEXT DEFAULT '',
    private INTEGER DEFAULT 0,
    calendar TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_meetings_start ON meetings(start);
CREATE INDEX IF NOT EXISTS idx_meetings_uid ON meetings(uid);
CREATE INDEX IF NOT EXISTS idx_meetings_end ON meetings("end");
CREATE INDEX IF NOT EXISTS idx_meetings_email ON meetings(email_id);
-- Meetings Outlook's calendar had and no longer has (declined or deleted there), by uid: an invitation naming one
-- isn't shown while the Outlook calendar is read. One back on Outlook's calendar leaves the list.
CREATE TABLE IF NOT EXISTS outlook_dropped (
    uid TEXT PRIMARY KEY
);
-- The emails deleted in Outlook that had invited to a meeting: answered there (or thrown away), so whether the meeting is
-- on is what Outlook's calendar says.
CREATE TABLE IF NOT EXISTS requests_gone (
    email_id TEXT PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS outlook_items (
    entry_id TEXT PRIMARY KEY,
    store_id TEXT NOT NULL DEFAULT '',
    email_id TEXT NOT NULL,
    folder TEXT NOT NULL DEFAULT '',
    message_id TEXT NOT NULL DEFAULT '',
    unread INTEGER NOT NULL DEFAULT 0,
    flagged INTEGER NOT NULL DEFAULT 0,
    received_at TEXT NOT NULL DEFAULT '',
    owned INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_outlook_email ON outlook_items(email_id);
-- One row: another random word whenever anything that Bills to pay goes by changes, and another ``mail`` when that is
-- more than a mark you made (``_watch_bills``).
CREATE TABLE IF NOT EXISTS bills_word (
    one INTEGER PRIMARY KEY CHECK (one = 1),
    word TEXT NOT NULL,
    mail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_emails_received ON emails(received_at);
CREATE INDEX IF NOT EXISTS idx_emails_importance ON emails(importance);
CREATE INDEX IF NOT EXISTS idx_emails_category ON emails(category);
CREATE INDEX IF NOT EXISTS idx_actions_status ON action_items(status);
CREATE INDEX IF NOT EXISTS idx_actions_due ON action_items(due_date);
CREATE INDEX IF NOT EXISTS idx_att_hash ON attachments(sha256);
"""


# Setup choices kept in sync_state, and what is known of this copy. Loading the sample mailbox keeps these; everything
# else there is mail bookkeeping.
SETTING_KEYS = frozenset(
    {
        "timezone", "profile", "min_context_tokens", "vision_mode", "vision_model",
        # How long to wait for a model, and the models kept when another was suggested (model_fit.py, model_choice.py);
        # and how each did on this computer, which no mail changes
        "model_wait", "model_kept", "model_rates", "model_speed", "model_ran_out", "model_background_ran_out", "model_thinking",
        # Settings → Appearance (appearance.py)
        "colors", "importance_words", "text_size",
        # Settings → Sync inbox (outlook_sync.py)
        "outlook_auto", "outlook_interval", "outlook_days", "outlook_folders", "outlook_subfolders",
        "outlook_folder_list", "outlook_account",
        # Settings → Sync inbox: what the user agreed to
        "outlook_consent", "outlook_calendar",
        # Updates (updates.py, cli.py): the newer version GitHub lists, when CloseDesk was updated to this one, and an
        # update asked for (the top bar's Update ready and Setup's "A newer CloseDesk is ready" go on saying so)
        "update_latest", "version_seen", "version_updated", "update_asked_from", "update_asked_log",
        "update_reopen_port",
        # What was answered in the first set-up (first_setup.py), which asks nothing twice
        "first_setup",
    }
)

BUSY_TIMEOUT_SECONDS = 30.0

# The invoices each email holds, a row for each number: (email_id, sender_email, sha256 of its file, number as
# ``invoice_key`` gives it). ``emails`` narrows it to some of them; ``fields`` and ``files`` leave out the emails' own
# fields and the files that can't hold a number looked for, before anything is read in them.
_INVOICES_HELD = """
    SELECT e.id AS email_id, e.sender_email, '' AS sha256, invoice_key(n.value) AS number
    FROM (SELECT id, sender_email, category, CASE WHEN json_valid(extracted) THEN extracted ELSE '{{}}' END AS extracted FROM emails {emails}{fields}) e,
        json_each(e.extracted, '$.invoice_numbers') n
    -- A credit memo holds a repeat of its own number only, and a vendor's statement of none it lists.
    WHERE COALESCE(e.category, '') != 'vendor_statement'
        AND NOT (COALESCE(e.category, '') = 'credit_memo' AND COALESCE(invoice_key(json_extract(e.extracted, '$.credit_number')), '') != invoice_key(n.value))
        -- Mail that is no invoice and lists several (a vendor's statement, a remittance) holds no repeat of one.
        AND NOT (COALESCE(e.category, '') NOT IN ('ap_invoice', 'credit_memo') AND json_array_length(e.extracted, '$.invoice_numbers') > 1)
    UNION ALL
    SELECT e.id, e.sender_email, a.sha256, invoice_key(n.value)
    FROM (SELECT id, sender_email FROM emails {emails}) e JOIN (
            SELECT email_id, filename, document_type, sha256, CASE WHEN json_valid(extracted_fields) THEN extracted_fields ELSE '{{}}' END AS extracted_fields
            FROM attachments{files}
        ) a ON a.email_id = e.id, json_each(a.extracted_fields, '$.invoice_numbers') n
    WHERE COALESCE(a.document_type, '') != 'vendor_statement'
        AND NOT (COALESCE(a.document_type, '') = 'credit_memo' AND COALESCE(invoice_key(json_extract(a.extracted_fields, '$.credit_number')), '') != invoice_key(n.value))
        -- A workbook or CSV that is no invoice of its own, or lists several, holds no repeat of one;
        -- nor does any other file listing several that is no invoice (a statement or remittance PDF).
        AND NOT ((COALESCE(a.document_type, '') IN ('spreadsheet', 'other') OR json_array_length(a.extracted_fields, '$.invoice_numbers') > 1) AND (
            lower(a.filename) LIKE '%.xlsx' OR lower(a.filename) LIKE '%.xlsm' OR lower(a.filename) LIKE '%.xls'
            OR lower(a.filename) LIKE '%.csv' OR lower(a.filename) LIKE '%.tsv'))
        AND NOT (COALESCE(a.document_type, '') NOT IN ('ap_invoice', 'credit_memo') AND json_array_length(a.extracted_fields, '$.invoice_numbers') > 1)
"""
_EVERY_INVOICE = _INVOICES_HELD.format(emails="", fields="", files="")


def _numbers_in(fields: str) -> tuple[str, str]:
    """For what was read from an email or a file (``fields``, the column): whether it names an invoice, and the part of it that
    holds the numbers. In both of the indexes on them, so the mail with one invoice's number is found without going through
    what every email says. Plain cutting, no JSON: an index must come out the same in every version of SQLite, and what isn't
    written as ``ExtractedFields`` writes it is kept whole."""
    first, last = '{"invoice_numbers": [', '], "po_numbers": '
    return (
        f"substr({fields}, 1, {len(first) + 1}) != '{first}]'",
        f"CASE WHEN substr({fields}, 1, {len(first)}) = '{first}' AND instr({fields}, '{last}') > 0"
        f" THEN substr({fields}, {len(first)}, instr({fields}, '{last}') - {len(first) - 1}) ELSE {fields} END",
    )


_NAMES_ONE, _ITS_NUMBERS = _numbers_in("extracted")
_FILE_NAMES_ONE, _ITS_FILE_NUMBERS = _numbers_in("extracted_fields")
# The invoices held where one of the numbers has these digits, in the same order.
_INVOICES_WITH_DIGITS = _INVOICES_HELD.format(
    emails="",
    fields=f" WHERE rowid IN (SELECT rowid FROM emails WHERE {_NAMES_ONE} AND instr({_ITS_NUMBERS}, ?))",
    files=f" WHERE rowid IN (SELECT rowid FROM attachments WHERE {_FILE_NAMES_ONE} AND instr({_ITS_FILE_NUMBERS}, ?))",
)
# Whether an email is to enter in AP, over the emails table: filed as an AP invoice, or bringing one, unless you filed it
# as something else yourself ("this is a credit memo"). One you filed as an approval, a payment to release or changed bank
# details can still bring a bill.
_BRINGS_INVOICE = """(emails.category = 'ap_invoice' OR (
    EXISTS (SELECT 1 FROM attachments a WHERE a.email_id = emails.id AND a.document_type = 'ap_invoice')
    AND (emails.category IN ('mixed', 'approval_request', 'wire_ach_request', 'payment_instruction_change')
         OR NOT EXISTS (SELECT 1 FROM corrections c WHERE c.email_id = emails.id AND c.corrected_category = emails.category))))"""

# Every table with rows about one email, and the column that names it: what was read from its files by
# attachment_id (removed before the attachments themselves), the rest by email_id. Removing mail goes through this
# list, so a table added here is cleared by clear_mail, clear_sample and delete_emails alike.
EMAIL_ROWS = (
    ("file_summaries", "attachment_id"),
    ("page_readings", "attachment_id"),
    ("page_failures", "attachment_id"),
    ("page_fixes", "attachment_id"),
    ("embeddings", "email_id"),
    ("email_keys", "email_id"),
    ("ai_links", "a"),
    ("ai_links", "b"),
    ("ai_link_checks", "email_id"),
    ("meetings", "email_id"),
    ("requests_gone", "email_id"),
    ("findings", "email_id"),
    ("action_items", "email_id"),
    ("fraud_checks", "email_id"),
    ("other_readings", "email_id"),
    ("cost_codings", "email_id"),
    ("bill_marks", "email_id"),
    ("pay_marks", "email_id"),
    ("month_marks", "email_id"),
    ("pay_run_bills", "email_id"),
    ("copy_answers", "email_id"),
    ("copy_answers", "other_id"),
    ("outlook_items", "email_id"),
    ("corrections", "email_id"),
    ("fraud_log", "email_id"),
    ("attachments", "email_id"),
)
# Kept when an email is deleted in Outlook: what the user taught (corrections, and what they showed or put right on its
# files' pages: page_fixes), the fraud log, and the meetings its invitation named (Outlook deletes a meeting request
# once it is answered; the meeting is still on), the ticks and notes of a month's end (month_marks), and what was in a
# payment run (pay_run_bills). A cost code they
# confirmed for it is kept too (``delete_emails``).
HISTORY_TABLES = frozenset({"corrections", "page_fixes", "fraud_log", "meetings", "requests_gone", "month_marks", "pay_run_bills"})
_CLOSED_COPY = "COALESCE(done_at, '') != '' AND id IN (SELECT email_id FROM copy_answers WHERE answer = 'same')"
# The calendar's meetings for a window (meetings_between): those starting from ``LONGEST_MEETING`` before it, read by
# their start; and the few begun before that which end in the window, read by their end.
LONGEST_MEETING = timedelta(days=31)
MEETINGS_NEAR = """
    SELECT m.*, e.flags AS email_flags, e.category AS email_category FROM meetings m
    LEFT JOIN emails e ON e.id = m.email_id AND m.source = 'invite'
    WHERE m.start >= ? AND ((m.start < ? AND m."end" > ?) OR (m.start >= ? AND m.start < ?)) AND m.source != 'held'
"""
MEETINGS_LONG = """
    SELECT m.*, e.flags AS email_flags, e.category AS email_category FROM meetings m INDEXED BY idx_meetings_end
    LEFT JOIN emails e ON e.id = m.email_id AND m.source = 'invite'
    WHERE m."end" > ? AND m.start < ? AND m.source != 'held'
"""
MAX_INVITE_ROWS = 2000  # meetings kept from one email's invitations


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _loads(value: str | None, default: Any) -> Any:
    if not value:
        return default
    return json.loads(value)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _text(value: str | None) -> str:
    """Attachment text as stored: without NUL characters, where SQLite's length() would stop counting."""
    return (value or "").replace("\x00", "")


def _filed_as(row: sqlite3.Row, files: Iterable[sqlite3.Row]) -> bytes:
    """A mark of how an email is filed, from its row and its files': another one after a verdict, a correction, a field
    taught, a reading by the model, a file added or one read again. A digest, so a copy of the email made without what
    is held in it doesn't carry it here."""
    held = [row["category"], row["flags"], _col(row, "model_status", ""), row["extracted"]]
    for file in sorted(files, key=lambda file: file["id"]):
        held += [file["id"], file["extracted_fields"], file["extracted_text"]]
    return row["id"].encode() + b"\0" + hashlib.blake2b("\0".join(item or "" for item in held).encode(errors="replace"), digest_size=16).digest()


def _filed_now(conn: sqlite3.Connection, email_id: str) -> bytes | None:
    """The mark of an email as it is filed at this moment; None when it is gone."""
    row = conn.execute("SELECT id, category, flags, model_status, extracted FROM emails WHERE id = ?", (email_id,)).fetchone()
    return _filed_as(row, conn.execute("SELECT id, extracted_fields, extracted_text FROM attachments WHERE email_id = ?", (email_id,)).fetchall()) if row else None


class _Kept:
    """The connections of one piece of work (``Store.kept_open``) that are free to be used again."""

    def __init__(self, store: Store) -> None:
        self.store = store
        self._free: list[sqlite3.Connection] = []
        self._over = False
        self._lock = threading.Lock()

    def take(self) -> sqlite3.Connection | None:
        with self._lock:
            return self._free.pop() if self._free else None

    def put(self, conn: sqlite3.Connection) -> bool:
        """Whether it is kept: not once the work is over."""
        with self._lock:
            if not self._over:
                self._free.append(conn)
            return not self._over

    def close(self) -> None:
        with self._lock:
            self._over = True
            free, self._free = self._free, []
        for conn in free:
            conn.close()


# Of the work that runs now, in whichever thread it goes on.
_KEPT: ContextVar[_Kept | None] = ContextVar("kept_open", default=None)


# The kinds of file a bill is sent as.
_MAY_BE_A_BILL = ("pdf", "tif", "tiff", "doc", "docx", "xls", "xlsx", "xlsm", "ods", "csv", "jpg", "jpeg", "png", "heic", "gif", "bmp", "webp", "zip", "rar", "7z")


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._begun = False
        self._kept_for_undo: dict[str, tuple[str, Any]] = {}  # see keep_for_undo
        self._init()
        self._begun = True

    # What a button just took away, for its Undo ------------------------------------------

    def keep_for_undo(self, kind: str, what: Any) -> str:
        """Keep what was just removed so that Undo can put it back: here in memory only, so nothing of it stays on the
        disk, and only the last ten of each kind. Returns the word to ask for it with."""
        token = uuid.uuid4().hex
        self._kept_for_undo[token] = (kind, what)
        for old in [key for key, (of, _) in list(self._kept_for_undo.items()) if of == kind][:-10]:
            self._kept_for_undo.pop(old, None)
        return token

    def kept_for_undo(self, kind: str, token: str) -> Any:
        """What was removed, or None once it has been put back or CloseDesk has been closed since."""
        of, what = self._kept_for_undo.get(token, ("", None))
        return what if of == kind else None

    def undone(self, token: str) -> None:
        self._kept_for_undo.pop(token, None)

    def _init(self) -> None:
        with self.connect() as conn:
            # Readers (the dashboard) never wait on the writer (a background run), and the mode sticks to the file.
            try:
                conn.execute("PRAGMA journal_mode=WAL")
            except sqlite3.DatabaseError:
                pass  # a filesystem without shared memory keeps the default journal
            # All of it is saved together. Saved table by table, another start in the middle of it found the tables changed
            # twice while it read them, and SQLite gave up on it ("database schema has changed").
            conn.executescript(f"BEGIN IMMEDIATE;\n{SCHEMA}")
            _migrate(conn)
            _watch_bills(conn)

    def _opened(self) -> sqlite3.Connection:
        # Another process (the scheduled run, the dashboard) may be writing; wait for it instead of failing.
        # A page is made in worker threads, one after the other, that hand the connection on (``kept_open``).
        if self._begun:
            self._still_there()
        conn = sqlite3.connect(self.path, timeout=BUSY_TIMEOUT_SECONDS, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        # SQLite's lower() and LIKE only fold A-Z; search compares fold(column) with a folded pattern instead.
        conn.create_function("fold", 1, _fold, deterministic=True)
        conn.create_function("invoice_key", 1, _invoice_key, deterministic=True)
        conn.create_function("has_word", 2, _has_word, deterministic=True)
        conn.create_function("starts_word", 2, _starts_word, deterministic=True)
        conn.create_function("shows_amount", 2, _shows_amount, deterministic=True)
        conn.execute(f"PRAGMA busy_timeout = {int(BUSY_TIMEOUT_SECONDS * 1000)}")
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _still_there(self) -> None:
        """A database emptied or removed while CloseDesk runs is said to be so. SQLite would make an empty one in its
        place, or remove the changes kept beside it."""
        try:
            if self.path.stat().st_size:
                return
        except FileNotFoundError:
            pass
        except OSError:
            return  # out of reach just now: SQLite says so itself
        from controller_inbox import backups

        raise backups.Gone(f"{self.path.name} is empty or isn't there")

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        kept = _KEPT.get()
        if kept is None or kept.store is not self:
            kept = None
        conn = (kept and kept.take()) or self._opened()
        done = False
        try:
            yield conn
            conn.commit()
            done = True
        finally:
            if not (done and kept and kept.put(conn)):
                conn.close()

    @contextmanager
    def kept_open(self) -> Iterator[None]:
        """The database stays open for a long run of work, or for one page, from its first use to the end. Whenever its last connection closes, SQLite
        packs its journal away, and doing that after every single change took most of the time of saving mail. And a new
        connection reads the whole list of tables before its first question, which took half the time of reading an
        email, so the connections are used again here; one that something went wrong on isn't."""
        kept = _KEPT.get()
        if kept is not None and kept.store is self:  # inside another one
            yield
            return
        kept = _Kept(self)
        token = _KEPT.set(kept)
        try:
            yield
        finally:
            _KEPT.reset(token)
            kept.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """One connection for writes that land together or not at all. The write lock is taken first (BEGIN
        IMMEDIATE), so what is read inside is still current when it is written. Store methods that take ``conn``
        run inside it."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.rollback()
                raise

    @contextmanager
    def _use(self, conn: sqlite3.Connection | None) -> Iterator[sqlite3.Connection]:
        """``conn`` when called inside ``transaction``, else a connection of its own."""
        if conn is not None:
            yield conn
        else:
            with self.connect() as own:
                yield own

    def clear_mail(self) -> int:
        """Remove every email and what was worked out from it, for loading the sample mailbox.

        Kept: Setup choices (time zone, profile, context size), what is known of updates, the fraud trust list, and
        Ask CloseDesk conversations with their files. Mail bookkeeping (sync cursors, last run) starts over.
        """
        with self.connect() as conn:
            removed = conn.execute("SELECT COUNT(*) AS n FROM emails").fetchone()["n"]
            _delete_email_rows(conn, "SELECT id FROM emails")
            conn.execute("DELETE FROM emails")
            conn.execute("DELETE FROM digests")
            conn.execute("DELETE FROM outlook_items")
            conn.execute("DELETE FROM meetings")  # Outlook's calendar comes back on its next sync
            conn.execute("DELETE FROM held_gone")
            conn.execute("DELETE FROM other_readings")
            conn.execute("DELETE FROM requests_gone")
            conn.execute("DELETE FROM month_marks")
            conn.execute("DELETE FROM pay_run_bills")
            conn.execute("DELETE FROM pay_runs")
            keep = ", ".join("?" for _ in SETTING_KEYS)
            # Codes confirmed on mail deleted in Outlook stay, and so does which message each of those was.
            conn.execute(f"DELETE FROM sync_state WHERE key NOT IN ({keep}) AND key NOT LIKE 'was:%'", sorted(SETTING_KEYS))
        return removed

    def change_email(self, email_id: str, change: Callable[[EmailRecord], object]) -> EmailRecord | None:
        """Change a stored email: ``change`` is given it as it is now, and it is saved, unless ``change`` returns False.
        That can take a while (a file read again) without anything else having to wait. When the user gave a verdict on the
        email, corrected it or showed a value on it meanwhile, ``change`` is given it again as it is then. Returns the email
        as it is stored; None when it is gone."""
        while (email := self.get_email(email_id)) is not None:
            if change(email) is False:
                return email
            try:
                self.upsert_email(email)
            except Changed:
                continue
            return self.get_email(email_id)
        return None

    def upsert_email(self, email: EmailRecord, *, conn: sqlite3.Connection | None = None) -> None:
        """Save an email as it was read or filed. What the user did with its tasks stays as it is here, whatever the
        copy handed in says (``_put_tasks``): a click while the email was being read or filed again isn't undone.
        One that was loaded from here and changed is saved only on what it was: raises ``Changed``, with nothing saved,
        when it isn't filed any more as it was when ``email`` was loaded, or is gone. So what the user said about it
        meanwhile is never written over; ``change_email`` and ``fraud.refile_checked`` work it out again from what it is."""
        if conn is None:
            with self.transaction() as conn:
                return self.upsert_email(email, conn=conn)
        filed = conn.execute(
            "SELECT category, flags, extracted, COALESCE(done_at, '') AS done_at, COALESCE(later_until, '') AS later_until FROM emails WHERE id = ?",
            (email.id,),
        ).fetchone()
        self.still_as_read(email, conn)
        before = self.get_email(email.id, conn=conn) if filed is not None and self._more_bills(email, filed) else None
        conn.execute("DELETE FROM held_gone WHERE email_id = ?", (email.id,))  # it is back: it is held or not itself
        conn.execute(
            """
            INSERT INTO emails (
                id, subject, sender_name, sender_email, received_at, body_text,
                body_preview, has_attachments, outlook_importance, is_read,
                category, category_confidence, importance, importance_score,
                importance_reasons, flags, extracted, source, conversation_id,
                internet_message_id, writeback_status, created_at,
                folder, summary, model_status, reply_to, threading, read_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                subject=excluded.subject,
                sender_name=excluded.sender_name,
                sender_email=excluded.sender_email,
                received_at=excluded.received_at,
                body_text=excluded.body_text,
                body_preview=excluded.body_preview,
                has_attachments=excluded.has_attachments,
                outlook_importance=excluded.outlook_importance,
                is_read=excluded.is_read,
                category=excluded.category,
                category_confidence=excluded.category_confidence,
                importance=excluded.importance,
                importance_score=excluded.importance_score,
                importance_reasons=excluded.importance_reasons,
                flags=excluded.flags,
                extracted=excluded.extracted,
                source=excluded.source,
                conversation_id=excluded.conversation_id,
                internet_message_id=excluded.internet_message_id,
                writeback_status=excluded.writeback_status,
                folder=excluded.folder,
                summary=excluded.summary,
                model_status=excluded.model_status,
                reply_to=excluded.reply_to,
                threading=excluded.threading
            """,
            (
                email.id,
                email.subject,
                email.sender_name,
                email.sender_email,
                email.received_at,
                email.body_text,
                email.body_preview,
                int(email.has_attachments),
                email.outlook_importance,
                int(email.is_read),
                email.category.value,
                email.category_confidence,
                email.importance.value,
                email.importance_score,
                _dumps(email.importance_reasons),
                _dumps(email.flags),
                _dumps(email.extracted.to_dict()),
                email.source,
                email.conversation_id,
                email.internet_message_id,
                email.writeback_status,
                email.created_at,
                email.folder,
                email.summary,
                email.model_status or "script_draft",
                email.reply_to,
                _dumps(email.threading) if email.threading else "",
                READING_VERSION,  # of a new email: one filed again keeps its own (sort_again.py)
            ),
        )
        stored = _first_readings(conn, email.id)
        conn.execute("DELETE FROM attachments WHERE email_id = ?", (email.id,))
        for att in email.attachments:
            conn.execute(
                """
                INSERT INTO attachments (
                    id, email_id, filename, content_type, size_bytes, sha256,
                    extracted_text, document_type, document_confidence,
                    extracted_fields, classification_reasons
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    att.id,
                    email.id,
                    att.filename,
                    att.content_type,
                    att.size_bytes,
                    att.sha256,
                    _text(_kept_text(att, stored.get(att.id))),
                    att.document_type.value,
                    att.document_confidence,
                    _dumps(att.extracted_fields.to_dict()),
                    _dumps(att.classification_reasons),
                ),
            )
        if before is not None:
            from controller_inbox import now_apart

            if now_apart.settle(self, conn, before, email, filed["done_at"]):
                filed = {**dict(filed), "done_at": ""}
        self._put_tasks(conn, email, filed)
        self._file_keys(conn, email)
        if email.read_as:
            email.read_as = _filed_now(conn, email.id) or b""

    @staticmethod
    def _more_bills(email: EmailRecord, filed: sqlite3.Row) -> bool:
        """Whether an email brings more bills than when it was last read (now_apart.py)."""
        return email.extracted.several > max(1, _loads(filed["extracted"], {}).get("several") or 0)

    def still_as_read(self, email: EmailRecord, conn: sqlite3.Connection) -> None:
        """Raises ``Changed`` when a loaded email isn't filed any more as it was then, or is gone. Not of a copy of it
        under an id of its own: that is another email."""
        if email.read_as.startswith(email.id.encode() + b"\0") and _filed_now(conn, email.id) != email.read_as:
            raise Changed(email.id)

    def _put_tasks(self, conn: sqlite3.Connection, email: EmailRecord, filed: sqlite3.Row | dict[str, Any] | None) -> None:
        """Save an email's tasks as it is filed now. A task it had keeps the status it has here: ticked, reopened, put
        away with its email or brought back while the email was being read, it stays so. ``filed`` is the email's row
        as it was: a new task of an email put away waits with it, and one of an email marked done is done with it, or a
        new reading would put finished work back in Tasks. Not a call to make about a payment, and not the tasks of an
        email let go after it was held as possible payment fraud: nobody could have done those yet. The tasks done with
        their email go when the new reading has others for it, as open ones do, so "Not done" opens each once."""
        rows = conn.execute("SELECT id, title, status FROM action_items WHERE email_id = ?", (email.id,)).fetchall()
        status = {row["id"]: row["status"] for row in rows}
        done = filed is not None and bool(filed["done_at"])
        with_it = set(self._closed_with(conn, email.id)) if done else set()
        done_titles = {row["title"] for row in rows if row["status"] == "done" and row["id"] not in with_it}
        away = filed is not None and bool(filed["later_until"])
        conn.executemany("DELETE FROM action_items WHERE id = ?", [(row["id"],) for row in rows if row["status"] != "done" or row["id"] in with_it])
        for action in email.actions:
            if action.title in done_titles:
                continue
            kept = status.get(action.id, action.status.value)
            if kept == "snoozed" and email.away and not away:
                kept = "open"  # quiet only while its email was put away, and that is back
            conn.execute(
                """
                INSERT INTO action_items (
                    id, email_id, title, detail, due_date, priority, status, source, created_at, bill
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title=excluded.title,
                    detail=excluded.detail,
                    due_date=excluded.due_date,
                    priority=excluded.priority,
                    source=excluded.source,
                    bill=excluded.bill
                """,
                (
                    action.id,
                    email.id,
                    action.title,
                    action.detail,
                    action.due_date,
                    action.priority.value,
                    kept,
                    action.source,
                    action.created_at,
                    action.bill,
                ),
            )
        self._follow_numbers(conn, email)
        self._close_marked(conn, email.id)
        if away:
            self._quiet(conn, email.id)
        elif done:
            now = conn.execute("SELECT id, status, COALESCE(source, '') AS source FROM action_items WHERE email_id = ?", (email.id,)).fetchall()
            waits = _waits_for_a_check(email.flags, email.category.value)
            # Done before it was held: its tasks went while it is, and are done with it again once it is let go. One
            # marked done while it was held gets them for the first time, open.
            was_done = with_it - {row["id"] for row in rows}
            let_go = _waits_for_a_check(_loads(filed["flags"], []), filed["category"]) and not waits and not was_done
            new = [] if let_go else [
                row["id"] for row in now if row["status"] == "open" and row["id"] not in status and _goes_with_done(row["source"], email.flags)
            ]
            conn.executemany("UPDATE action_items SET status = 'done' WHERE id = ?", [(task,) for task in new])
            kept = sorted(with_it) if waits else [row["id"] for row in now if row["id"] in with_it]
            conn.execute("UPDATE emails SET done_tasks = ? WHERE id = ?", (json.dumps(kept + new), email.id))

    def _file_keys(self, conn: sqlite3.Connection, email: EmailRecord) -> None:
        """File ``email`` under its keys (links.py), replacing the ones it had."""
        from controller_inbox import links

        conn.execute("DELETE FROM email_keys WHERE email_id = ?", (email.id,))
        conn.executemany("INSERT OR IGNORE INTO email_keys (email_id, kind, value) VALUES (?, ?, ?)", [(email.id, kind, value) for kind, value in links.keys(email)])

    def received_times(self, email_ids: list[str]) -> dict[str, str]:
        """When each email came, by id: to order a long conversation without loading its emails."""
        out: dict[str, str] = {}
        ids = list(dict.fromkeys(email_ids))
        with self.connect() as conn:
            for start in range(0, len(ids), 500):
                chunk = ids[start : start + 500]
                out.update(conn.execute(f"SELECT id, received_at FROM emails WHERE id IN ({', '.join('?' * len(chunk))})", chunk).fetchall())
        return {key: value or "" for key, value in out.items()}

    def save_threadings(self, found: dict[str, dict], *, cursor: tuple[str, str] | None = None) -> None:
        """Keep each email's conversation headers and file it under its keys again, all in one write."""
        with self.transaction() as conn:
            records = self.get_emails(list(found), conn=conn)
            for email_id, info in found.items():
                if (email := records.get(email_id)) is not None:
                    email.threading = info
                    conn.execute("UPDATE emails SET threading = ? WHERE id = ?", (_dumps(info), email_id))
                    self._file_keys(conn, email)
            if cursor is not None:
                conn.execute("INSERT OR REPLACE INTO sync_state(key, value) VALUES (?, ?)", cursor)

    def ai_link(self, one: str, other: str) -> dict | None:
        a, b = sorted([one, other])
        with self.connect() as conn:
            row = conn.execute("SELECT same, why, key FROM ai_links WHERE a = ? AND b = ?", (a, b)).fetchone()
        return {"same": bool(row[0]), "why": row[1] or "", "key": row[2] or ""} if row else None

    def save_ai_link(self, one: str, other: str, *, same: bool, why: str, key: str) -> None:
        a, b = sorted([one, other])
        with self.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO ai_links (a, b, same, why, key, at) VALUES (?, ?, ?, ?, ?, ?)", (a, b, int(same), why, key, _now())
            )

    def ai_links_of(self, email_id: str) -> dict[str, str]:
        """The emails the model said are about the same matter as ``email_id``, with why."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT CASE WHEN a = ? THEN b ELSE a END, why FROM ai_links WHERE (a = ? OR b = ?) AND same = 1", (email_id, email_id, email_id)
            ).fetchall()
        return {row[0]: row[1] or "" for row in rows}

    def forget_ai_links(self, email_id: str) -> None:
        """Drop what the model said links this email to others, so it is asked again."""
        with self.connect() as conn:
            conn.execute("DELETE FROM ai_links WHERE a = ? OR b = ?", (email_id, email_id))
            conn.execute("DELETE FROM ai_link_checks WHERE email_id = ?", (email_id,))

    def mark_ai_checked(self, email_id: str, version: str) -> None:
        with self.connect() as conn:
            conn.execute("INSERT OR REPLACE INTO ai_link_checks (email_id, version) VALUES (?, ?)", (email_id, version))

    def ai_checked(self, email_id: str) -> str:
        with self.connect() as conn:
            row = conn.execute("SELECT version FROM ai_link_checks WHERE email_id = ?", (email_id,)).fetchone()
        return row[0] if row else ""

    def recent_emails(self, *, days: int, now: datetime | None = None, limit: int = 500) -> list[EmailRecord]:
        """The mail received in the last ``days`` days, newest first."""
        since = ((now or datetime.now(timezone.utc)) - timedelta(days=days)).astimezone(timezone.utc).isoformat()
        with self.connect() as conn:
            ids = [row[0] for row in conn.execute("SELECT id FROM emails WHERE received_at >= ? ORDER BY received_at DESC LIMIT ?", (since, limit))]
        found = self.get_emails(ids)
        return [found[i] for i in ids if i in found]

    def save_invites(
        self, email_id: str, meetings: list, *, sender: str = "", received: str = "", expanded: str = "", held: bool = False,
        sender_name: str = "", keep_before: str = "", conn: sqlite3.Connection | None = None,
    ) -> None:
        """The meetings an email's invitations name (calendar_events), replacing what it named before, at most
        ``MAX_INVITE_ROWS``, their repeats worked out at ``expanded`` (now when not given). With ``keep_before`` (an
        invitation read again for a window that has moved on), the occurrences it named before then stay: a weekly
        meeting's past weeks are still on the calendar. Which email's word on a
        meeting counts (an update, a cancellation, a forward of it) is decided when the calendar is read
        (``_invite_winners``): an email never removes another's rows, so one arriving out of order, or later deleted,
        can't lose the meeting. For ``held`` mail only which meetings it named is kept (``_hold``), so Outlook's own
        copy of one isn't shown either; nothing of what the invitation says is."""
        with self._use(conn) as conn:
            first = {
                row[0]: row[1]
                for row in conn.execute(
                    "SELECT uid, MIN(first_seen) FROM meetings WHERE email_id = ? AND source = 'invite' GROUP BY uid", (email_id,)
                )
            }
            if keep_before and not held:
                conn.execute("DELETE FROM meetings WHERE email_id = ? AND (source = 'held' OR (source = 'invite' AND start >= ?))",
                             (email_id, keep_before))
            else:
                conn.execute("DELETE FROM meetings WHERE email_id = ? AND source IN ('invite', 'held')", (email_id,))
            if held:
                _hold(conn, email_id, [(meeting.uid, meeting.start, meeting.organizer, meeting.recurring) for meeting in meetings],
                      _named(sender_name, sender))
                return
            stamp = datetime.now(timezone.utc).isoformat(timespec="microseconds")
            expanded = expanded or datetime.now(timezone.utc).isoformat(timespec="seconds")
            if keep_before:  # those kept were looked at now too
                conn.execute("UPDATE meetings SET expanded = ? WHERE email_id = ? AND source = 'invite'", (expanded, email_id))
            for meeting in meetings[:MAX_INVITE_ROWS]:
                self._put_meeting(conn, meeting, sender=sender, received=received, first_seen=first.get(meeting.uid) or stamp, expanded=expanded)
            if keep_before:
                conn.execute("UPDATE meetings SET expanded = ? WHERE email_id = ? AND source = 'invite'", (expanded, email_id))

    def hold_invites(self, email_id: str, *, conn: sqlite3.Connection | None = None) -> int:
        """An email held as possible payment fraud after its invitation was read: its meetings become only which
        meetings it named (``_hold``), as for mail held as it arrives. Returns how many it named."""
        with self._use(conn) as conn:
            rows = conn.execute("SELECT uid, start, organizer, sender, recurring FROM meetings WHERE email_id = ? AND source = 'invite'",
                                (email_id,)).fetchall()
            if not rows:
                return 0
            email = conn.execute("SELECT sender_name, sender_email FROM emails WHERE id = ?", (email_id,)).fetchone()
            sender = _named(email["sender_name"], email["sender_email"]) if email else rows[0]["sender"]
            conn.execute("DELETE FROM meetings WHERE email_id = ? AND source = 'invite'", (email_id,))
            _hold(conn, email_id, [(row["uid"], row["start"], row["organizer"], bool(row["recurring"])) for row in rows], sender)
            return len(rows)

    def invitation_meetings(self, uids: list[str]) -> dict[str, set[str]]:
        """For each of ``uids``, which meetings (``_meeting_of``) the invitations naming it are about, whenever they
        are and whether or not they count (held mail's left out): more than one is a lookalike's or a forger's."""
        out: dict[str, set[str]] = {}
        with self.connect() as conn:
            sql = """SELECT DISTINCT m.uid, m.sender, m.organizer, 'invite' AS source, e.flags AS email_flags, e.category AS email_category
                     FROM meetings m LEFT JOIN emails e ON e.id = m.email_id WHERE m.source = 'invite' AND m.uid IN ({})"""
            for row in _in_chunks(conn, sql, list(dict.fromkeys(uids))):
                if not _held_invite(row):
                    out.setdefault(row["uid"], set()).add(_meeting_of(row["sender"], row["organizer"]))
        return out

    def email_meetings(self, email_id: str) -> list[SimpleNamespace]:
        """The meetings an email's invitation named, as saved (held mail's only by their start): what it is about
        when the email is filed again, its file gone or never there (an Outlook meeting request)."""
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT uid, start, "end", all_day, cancelled, recurring, occurrence FROM meetings
                   WHERE email_id = ? AND source IN ('invite', 'held') ORDER BY start""",
                (email_id,),
            ).fetchall()
        return [SimpleNamespace(uid=row["uid"], start=row["start"], end=row["end"] or row["start"], all_day=bool(row["all_day"]),
                                cancelled=bool(row["cancelled"]), recurring=bool(row["recurring"]), occurrence=row["occurrence"] or "")
                for row in rows]

    def replaced_invitations(self, email_id: str, *, conn: sqlite3.Connection | None = None) -> list[str]:
        """The emails whose invitation of a whole meeting a later word on it replaces (an update or a cancellation,
        by the same organizer: ``_meeting_of``), of those naming the meetings ``email_id``'s invitation does: the
        earlier ones when it is the later word, or ``email_id`` itself when a later word is already here. Their
        answer is no longer asked for."""
        with self._use(conn) as conn:
            words: dict[str, dict[str, tuple]] = {}
            uids = [row[0] for row in conn.execute(
                "SELECT DISTINCT uid FROM meetings WHERE email_id = ? AND source = 'invite' AND occurrence = ''", (email_id,))]
            sql = """SELECT uid, email_id, MAX(sequence) AS sequence, MAX(received) AS received, MIN(first_seen) AS first_seen,
                            MAX(sender) AS sender, MAX(organizer) AS organizer, 'invite' AS source, e.flags AS email_flags,
                            e.category AS email_category
                     FROM meetings m LEFT JOIN emails e ON e.id = m.email_id
                     WHERE m.source = 'invite' AND m.occurrence = '' AND m.uid IN ({}) GROUP BY uid, email_id"""
            for row in _in_chunks(conn, sql, uids):
                if not _held_invite(row):
                    words.setdefault(row["uid"], {})[row["email_id"]] = (_meeting_of(row["sender"], row["organizer"]), _word_order(row))
        out: list[str] = []
        for said in words.values():
            if email_id not in said:
                continue
            meeting, order = said[email_id]
            same = {other: when for other, (about, when) in said.items() if about == meeting and other != email_id}
            out += [other for other, when in same.items() if when < order]
            if any(when > order for when in same.values()):
                out.append(email_id)
        return list(dict.fromkeys(out))

    def held_markers(self, email_id: str) -> int:
        """How many meetings an email's invitation named while it was held (``_hold``)."""
        with self.connect() as conn:
            return conn.execute("SELECT COUNT(*) FROM meetings WHERE email_id = ? AND source = 'held'", (email_id,)).fetchone()[0]

    def invites_to_expand(self, before: str, *, limit: int) -> list[str]:
        """The emails (still here) whose repeating invitations were last worked out before ``before``, the longest
        ago first, ``limit`` at most."""
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT m.email_id, MIN(m.expanded) AS expanded FROM meetings m JOIN emails e ON e.id = m.email_id
                   WHERE m.source = 'invite' AND m.recurring = 1 AND m.expanded < ? GROUP BY m.email_id ORDER BY expanded, m.email_id LIMIT ?""",
                (before, max(0, limit)),
            ).fetchall()
        return [row[0] for row in rows]

    def emails_without_meetings(self, after: int, *, batch: int) -> list[tuple[int, str]]:
        """(rowid, id) of stored emails after ``after`` with an invitation (an .ics file, or read from a .msg that may
        be a meeting request: an older version filed one by its subject, as a meeting, "Other" or a reply needed) and
        no meeting saved from it, ``batch`` at a time in the order stored."""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT e.rowid, e.id FROM emails e
                WHERE e.rowid > ? AND COALESCE(e.source, '') != 'demo'
                  AND (EXISTS (SELECT 1 FROM attachments a WHERE a.email_id = e.id
                               AND (lower(a.filename) LIKE '%.ics' OR lower(a.filename) LIKE '%.vcs' OR lower(a.content_type) LIKE 'text/calendar%'))
                       OR (lower(COALESCE(e.source_path, '')) LIKE '%.msg' AND e.category IN ('meeting', 'other', 'reply_needed')))
                  AND NOT EXISTS (SELECT 1 FROM meetings m WHERE m.email_id = e.id)
                ORDER BY e.rowid LIMIT ?
                """,
                (after, max(1, batch)),
            ).fetchall()
        return [(row[0], row[1]) for row in rows]

    def has_meetings(self, email_id: str, *, conn: sqlite3.Connection | None = None) -> bool:
        with self._use(conn) as conn:
            return conn.execute("SELECT 1 FROM meetings WHERE email_id = ? LIMIT 1", (email_id,)).fetchone() is not None

    def mark_expanded(self, email_id: str, stamp: str) -> None:
        """An email's invitations looked at again (``stamp``) without being read: not looked at again for a while."""
        with self.connect() as conn:
            conn.execute("UPDATE meetings SET expanded = ? WHERE email_id = ? AND source = 'invite'", (stamp, email_id))

    def meetings_kept(self, source: str, *, start: str, end: str, calendar: str = "", spare: Iterable[str] = ()) -> set[str]:
        """The ids (``Meeting.id``) of ``source``'s meetings that start between ``start`` and ``end``, but for those whose
        ``uid`` is in ``spare``."""
        with self.connect() as conn:
            return {row[0] for row in conn.execute("SELECT id FROM meetings WHERE source = ? AND calendar = ? AND start >= ? AND start <= ?"
                                                   " AND uid NOT IN (SELECT value FROM json_each(?))", (source, calendar, start, end, json.dumps(list(spare))))}

    def replace_meetings(
        self, source: str, meetings: list, *, start: str, end: str, calendar: str = "", declined: Iterable[str] = (),
        spare: Iterable[str] = (), conn: sqlite3.Connection | None = None,
    ) -> int:
        """Keep ``meetings`` as ``source``'s between ``start`` and ``end`` (ISO, UTC), dropping that source's others in
        the window: a meeting deleted in Outlook goes. Returns how many are kept. ``calendar``: the shared calendar
        they are on, "" for the user's own; the others' meetings stay. ``declined``: the ids of meetings the user
        declined, whose invitations are shown no more. ``spare``: the ids of meetings Outlook has but wouldn't hand
        over: they stay as they were. With ``conn``, inside that
        transaction (outlook_sync checks the user still wants the calendar read in the same one)."""
        if conn is None:
            with self.transaction() as own:
                return self.replace_meetings(source, meetings, start=start, end=end, calendar=calendar, declined=declined, spare=spare, conn=own)
        window = (source, calendar, start, end, json.dumps(list(spare)))
        where = "source = ? AND calendar = ? AND start >= ? AND start <= ? AND uid NOT IN (SELECT value FROM json_each(?))"
        before = {row[0] for row in conn.execute(f"SELECT DISTINCT uid FROM meetings WHERE {where}", window)}
        conn.execute(f"DELETE FROM meetings WHERE {where}", window)
        # A meeting that doesn't repeat is at one time: read at this one, it was moved from any other it was kept at. Two
        # single dates of somebody's weekly meeting share its id, and are told apart by the day each is for (occurrence).
        conn.executemany("DELETE FROM meetings WHERE uid = ? AND source = ? AND calendar = ? AND recurring = 0 AND occurrence = ?",
                         [(meeting.uid, source, calendar, meeting.occurrence) for meeting in meetings if not meeting.recurring])
        for meeting in meetings:
            self._put_meeting(conn, meeting)
        if source == "outlook" and not calendar:
            # A meeting Outlook had in the window and has no more was declined or deleted there: its invitation
            # (kept when Outlook deletes the request it answered) doesn't bring it back.
            now_on = sorted({meeting.uid for meeting in meetings})
            # Nor does the invitation of one declined before Outlook's calendar was next read, so never read from it: its
            # request is deleted in Outlook, as declining does, and the calendar doesn't have it. (One accepted has its
            # request deleted too, and is on the calendar.)
            conn.execute(
                """INSERT OR IGNORE INTO outlook_dropped (uid)
                   SELECT DISTINCT m.uid FROM meetings m JOIN requests_gone gone ON gone.email_id = m.email_id
                   WHERE m.source = 'invite' AND m.start >= ? AND m.start <= ? AND NOT EXISTS (
                       SELECT 1 FROM meetings other JOIN emails e ON e.id = other.email_id WHERE other.uid = m.uid AND other.source = 'invite')""",
                (start, end),
            )
            conn.executemany("INSERT OR IGNORE INTO outlook_dropped (uid) VALUES (?)", [(uid,) for uid in (before | set(declined)) - set(now_on)])
            conn.executemany("DELETE FROM outlook_dropped WHERE uid = ?", [(uid,) for uid in now_on])
        return len(meetings)

    def _put_meeting(
        self, conn: sqlite3.Connection, meeting, *, sender: str = "", received: str = "", first_seen: str = "", expanded: str = ""
    ) -> None:
        private = meeting.private
        # Of a private one, only when it is. An invitation's organizer stays: which of two emails is about the same
        # meeting is told by it (``_meeting_of``). It isn't shown (``calendar_events.shown``).
        organizer = "" if private and meeting.source != "invite" else meeting.organizer
        conn.execute(
            """
            INSERT OR REPLACE INTO meetings (id, uid, source, start, "end", all_day, subject, location, organizer,
                attendees, cancelled, recurring, busy, email_id, sequence, sender, received, first_seen, occurrence, expanded, private, calendar)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (meeting.id, meeting.uid, meeting.source, meeting.start, meeting.end, int(meeting.all_day), "" if private else meeting.subject,
             "" if private else meeting.location, organizer, _dumps([] if private else meeting.attendees), int(meeting.cancelled), int(meeting.recurring),
             meeting.busy, meeting.email_id, meeting.sequence, sender, received, first_seen, meeting.occurrence, expanded, int(private), meeting.calendar),
        )

    def meetings_between(self, start: str, end: str, *, limit: int = 2000, outlook: bool = True, uid: str = "") -> list[dict]:
        """The meetings that overlap ``start``..``end`` (ISO, UTC; dates for all-day ones compare by their text),
        earliest first, ``limit`` at most (Outlook's all kept). A meeting on Outlook's calendar is listed as Outlook
        has it: an invitation naming it adds nothing. One named by several emails is listed as the email that counts
        says (``_invite_winners``). An invitation on mail held as possible payment fraud is no meeting (its email may
        be held after it was read), nor is Outlook's own copy of it. ``outlook`` False leaves Outlook's calendar out
        (not connected, or the calendar not turned on: rows a sync was still writing then aren't shown). With ``uid``,
        only that meeting's (its series' occurrences, and other organizers' meetings with its id)."""
        try:
            low = (date.fromisoformat(start[:10]) - LONGEST_MEETING).isoformat()
        except ValueError:
            low = ""
        with self.connect() as conn:
            # Meetings are kept for good (an invitation's, a year of Outlook's): only those starting near the window
            # are read, and those begun long before it that end in it, by when they end.
            one, its = (" AND m.uid = ?", (uid,)) if uid else ("", ())
            rows = conn.execute(MEETINGS_NEAR + one, (low, end, start, start, end, *its)).fetchall()
            rows += conn.execute(MEETINGS_LONG + one, (start, low, *its)).fetchall()
            rows.sort(key=lambda row: (row["start"], row["source"] != "outlook", row["calendar"]))
            shown = _shown_meetings(conn, rows, outlook=outlook)
        seen: set[tuple[str, str, str]] = set()
        out = []
        for row in shown:
            # Another organizer's invitation with the same UID is a meeting of its own, even at the same time.
            key = (row["uid"], row["start"], _meeting_of(row["sender"], row["organizer"]) if row["source"] == "invite" else "")
            if key in seen:
                continue
            seen.add(key)
            out.append(_meeting_row(row))
        if len(out) > limit:
            # More than a calendar shows (a flood of invitations): Outlook's own meetings stay, then the earliest.
            ours = [m for m in out if m["source"] != "invite"]
            out = sorted(ours + [m for m in out if m["source"] == "invite"][: max(0, limit - len(ours))], key=lambda m: m["start"])
        return out

    def meeting(self, meeting_id: str, *, outlook: bool = True) -> dict | None:
        """One meeting by its id, when the calendar shows it (``meetings_between``): not one replaced by a later word
        on it, nor one on held mail."""
        with self.connect() as conn:
            row = conn.execute(
                """SELECT m.*, e.flags AS email_flags, e.category AS email_category FROM meetings m
                   LEFT JOIN emails e ON e.id = m.email_id AND m.source = 'invite' WHERE m.id = ? AND m.source != 'held'""",
                (meeting_id,),
            ).fetchone()
            if row is None or not _shown_meetings(conn, [row], outlook=outlook):
                return None
        return _meeting_row(row)

    def all_day_as_hours(self) -> list[str]:
        """The emails with an invitation kept as a meeting of whole days by the hour (midnight to midnight, a day with
        a clock change an hour less): an all-day event Outlook wrote, as a version before read it."""
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT DISTINCT email_id FROM meetings WHERE source = 'invite' AND all_day = 0 AND email_id != ''
                   AND julianday("end") - julianday(start) > 0.95"""
            ).fetchall()
        return [row[0] for row in rows]

    def senders_between(self, start: str, end: str, *, limit: int = 2000) -> list[tuple[str, str, str]]:
        """Who wrote between two moments (ISO, UTC), the latest first: (email id, sender's address, sender's name)."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, sender_email, sender_name FROM emails WHERE received_at >= ? AND received_at < ? ORDER BY received_at DESC LIMIT ?",
                (start, end, limit),
            ).fetchall()
        return [(row[0], row[1] or "", row[2] or "") for row in rows]

    def forget_shared_meetings(self, *, keep: Iterable[str], conn: sqlite3.Connection) -> None:
        """The meetings read from other mailboxes' calendars than ``keep`` go."""
        marks = [name for name in keep if name]
        conn.execute(f"DELETE FROM meetings WHERE source = 'outlook' AND calendar != '' AND calendar NOT IN ({', '.join('?' * len(marks))})", marks)

    def forget_meetings(self, source: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM meetings WHERE source = ?", (source,))
            if source == "outlook":
                conn.execute("DELETE FROM outlook_dropped")

    def link_keys(self, email_id: str) -> list[tuple[str, str]]:
        with self.connect() as conn:
            return [(row[0], row[1]) for row in conn.execute("SELECT kind, value FROM email_keys WHERE email_id = ? ORDER BY kind, value", (email_id,))]

    def email_heads(self, email_ids: list[str]) -> list[SimpleNamespace]:
        """What the invoice checks need of each email, without its text or files: id, the order it was stored in,
        subject, sender, Reply-To, Message-ID, threading, when it was stored and sent, flags, category, its invoice
        numbers, the one it is about (``invoice_key``: its primary invoice as the duplicate check compares it), its
        amount, its files (their SHA-256) and whether it brings an invoice file. In the order asked."""
        found: dict[str, SimpleNamespace] = {}
        ids = list(dict.fromkeys(email_ids))
        with self.connect() as conn:
            for start in range(0, len(ids), 400):
                chunk = ids[start : start + 400]
                rows = conn.execute(
                    f"""SELECT e.rowid AS stored, e.id, e.subject, e.sender_name, e.sender_email, e.reply_to, e.internet_message_id, e.threading,
                               e.created_at, e.received_at, e.flags, e.category, e.extracted,
                               EXISTS(SELECT 1 FROM attachments a WHERE a.email_id = e.id AND a.document_type = ?) AS invoice_file,
                               (SELECT group_concat(a.sha256) FROM attachments a WHERE a.email_id = e.id) AS files
                        FROM emails e WHERE e.id IN ({", ".join("?" * len(chunk))})""",
                    [DocumentType.AP_INVOICE.value, *chunk],
                ).fetchall()
                for row in rows:
                    extracted = _loads(row["extracted"], {}) or {}
                    fields = ExtractedFields.from_dict(extracted)
                    try:
                        category = DocumentType(row["category"])
                    except ValueError:
                        category = DocumentType.OTHER
                    found[row["id"]] = SimpleNamespace(
                        id=row["id"],
                        stored=row["stored"],
                        subject=row["subject"] or "",
                        sender_name=row["sender_name"] or "",
                        sender_email=row["sender_email"] or "",
                        reply_to=row["reply_to"] or "",
                        internet_message_id=row["internet_message_id"] or "",
                        threading=_loads(row["threading"], {}) if row["threading"] else {},
                        created_at=row["created_at"] or "",
                        received_at=row["received_at"] or "",
                        flags=_loads(row["flags"], []) or [],
                        category=category,
                        invoice_numbers=list(extracted.get("invoice_numbers") or []),
                        invoice_key=_invoice_key(fields.primary_invoice),
                        invoice_file=bool(row["invoice_file"]),
                        amount=fields.primary_amount,
                        files={sha for sha in (row["files"] or "").split(",") if sha},
                    )
        return [found[i] for i in ids if i in found]

    def link_values_of(self, email_ids: list[str], kind: str) -> list[str]:
        """The values the emails ``email_ids`` are filed under (``kind``), each once, in one query per 400."""
        found: dict[str, None] = {}
        with self.connect() as conn:
            for start in range(0, len(email_ids), 400):
                chunk = email_ids[start : start + 400]
                for row in conn.execute(
                    f"SELECT value FROM email_keys WHERE kind = ? AND email_id IN ({', '.join('?' * len(chunk))})", [kind, *chunk]
                ):
                    found.setdefault(row[0], None)
        return list(found)

    def link_values_by_email(self, email_ids: list[str], kind: str) -> dict[str, list[str]]:
        """``link_values`` of each of ``email_ids`` that has any, in one query per 400."""
        found: dict[str, list[str]] = {}
        with self.connect() as conn:
            for chunk in _chunks(email_ids):
                for row in conn.execute(f"SELECT email_id, value FROM email_keys WHERE kind = ? AND email_id IN ({', '.join('?' * len(chunk))})", [kind, *chunk]):
                    found.setdefault(row[0], []).append(row[1])
        return found

    def link_values(self, email_id: str, kind: str) -> list[str]:
        with self.connect() as conn:
            return [row[0] for row in conn.execute("SELECT value FROM email_keys WHERE email_id = ? AND kind = ?", (email_id, kind))]

    def emails_with_keys(self, kind: str, values: list[str], *, exclude: str = "", common: int = 0) -> dict[str, list[str]]:
        """For each of ``values``, the emails filed under it (``kind``), newest first, but ``exclude``. A value more
        than ``common`` emails share is left out (0: none is)."""
        found: dict[str, list[str]] = {}
        values = list(dict.fromkeys(values))
        with self.connect() as conn:
            if common:
                # A value more emails share than ``common`` is left out: counted first, not read and thrown away.
                kept = []
                for start in range(0, len(values), 400):
                    chunk = values[start : start + 400]
                    kept += [row[0] for row in conn.execute(
                        f"SELECT value FROM email_keys WHERE kind = ? AND value IN ({', '.join('?' * len(chunk))}) GROUP BY value HAVING COUNT(*) <= ?",
                        [kind, *chunk, common],
                    )]
                values = kept
            for start in range(0, len(values), 400):
                chunk = values[start : start + 400]
                marks = ", ".join("?" * len(chunk))
                rows = conn.execute(
                    f"""
                    SELECT k.value, k.email_id FROM email_keys k JOIN emails e ON e.id = k.email_id
                    WHERE k.kind = ? AND k.value IN ({marks})
                    ORDER BY e.received_at DESC
                    """,
                    [kind, *chunk],
                ).fetchall()
                for value, email_id in rows:
                    found.setdefault(value, []).append(email_id)
        out = {}
        for value, ids in found.items():
            if common and len(ids) > common:
                continue
            ids = [i for i in ids if i != exclude]
            if ids:
                out[value] = ids
        return out

    def mail_naming(self, numbers: dict[str, str]) -> dict[str, list[str]]:
        """The emails that name each of these invoice numbers, given as {what to call it: the number}, whoever sent
        them; held ones too. With or without "INV" before the digits it is one number."""
        from controller_inbox import links

        found: dict[str, list[str]] = {name: [] for name in numbers}
        wanted: dict[str, list[str]] = {}
        for name, number in numbers.items():
            key = links.number_key(number)
            plain = links._GENERIC_PREFIX.sub("", key)
            for value in dict.fromkeys([key, plain, *([f"INV{plain}", f"INVOICE{plain}", f"IN{plain}", f"BILL{plain}"] if plain.isdigit() else [])]):
                if value:
                    wanted.setdefault(value, []).append(name)
        with self.connect() as conn:
            for chunk in _chunks(list(wanted)):
                # A number of digits alone is filed under its sender: "harbor.example|55120".
                rows = conn.execute(
                    f"""SELECT substr(k.value, instr(k.value, '|') + 1) AS number, k.email_id FROM email_keys k JOIN emails e ON e.id = k.email_id
                        WHERE k.kind = 'invoice' AND substr(k.value, instr(k.value, '|') + 1) IN ({', '.join('?' * len(chunk))}) ORDER BY e.received_at DESC""",
                    chunk,
                ).fetchall()
                for row in rows:
                    for name in wanted[row["number"]]:
                        if row["email_id"] not in found[name]:
                            found[name].append(row["email_id"])
        for name, number in numbers.items():
            if not found[name] and sum(ch.isdigit() for ch in number) < 4:  # too short to be filed under
                found[name] = self.find_duplicate_invoices(number, "")
        return found

    def mail_saying(self, email_ids: list[str], words: list[str], *, limit: int = 20) -> list[str]:
        """Which of these emails have all ``words`` in their subject, text or files, the newest first."""
        if not words:
            return []
        one = "(e.subject || ' ' || COALESCE(e.body_text, '')) {like} OR EXISTS (SELECT 1 FROM attachments a WHERE a.email_id = e.id AND (a.filename || ' ' || COALESCE(a.extracted_text, '')) {like})".format(like=_LIKE)
        values = [value for word in words for value in [f"%{_like_escape(word)}%"] * 2]
        found: list[tuple[str, str]] = []
        with self.connect() as conn:
            for chunk in _chunks(email_ids):
                found += [(row[0] or "", row[1]) for row in conn.execute(
                    f"SELECT e.received_at, e.id FROM emails e WHERE e.id IN ({', '.join('?' * len(chunk))}) AND {' AND '.join(f'({one})' for _ in words)}", [*chunk, *values])]
        return [email_id for _when, email_id in sorted(found, reverse=True)[:limit]]

    def unread_files(self, email_ids: list[str], since: str) -> list[SimpleNamespace]:
        """The files with no text of those of these emails received since then, not held ones, the newest first."""
        found = []
        with self.connect() as conn:
            for chunk in _chunks(email_ids):
                found += [SimpleNamespace(**dict(row)) for row in conn.execute(
                    f"""SELECT a.filename, a.size_bytes, a.email_id, e.received_at FROM attachments a JOIN emails e ON e.id = a.email_id
                        WHERE e.id IN ({', '.join('?' * len(chunk))}) AND e.received_at >= ? AND TRIM(COALESCE(a.extracted_text, '')) = '' AND NOT {_held_sql('e')}""", [*chunk, since])]
        return sorted(found, key=lambda one: one.received_at or "", reverse=True)

    def first_received(self) -> str:
        """When the oldest email here was received."""
        with self.connect() as conn:
            return conn.execute("SELECT MIN(NULLIF(received_at, '')) FROM emails").fetchone()[0] or ""

    def done_day(self, email_id: str) -> str:
        """When an email was marked done, or ""."""
        with self.connect() as conn:
            row = conn.execute("SELECT COALESCE(done_at, '') FROM emails WHERE id = ?", (email_id,)).fetchone()
        return row[0] if row else ""

    def file_link_keys(self, *, batch: int = 500) -> int:
        """File the emails stored before keys were (or with keys from an older version of links.py) under theirs,
        ``batch`` at a time, oldest first; resumes where the last call stopped. Returns how many were filed."""
        from controller_inbox import links

        # The emails are read with the write lock held: an email held as fraud meanwhile (from the web page) is not
        # filed again from what it was before, with the files a held email never links.
        with self.transaction() as conn:
            if (conn.execute("SELECT value FROM sync_state WHERE key = 'link_keys_version'").fetchone() or [""])[0] != links.KEYS_VERSION:
                conn.execute("INSERT OR REPLACE INTO sync_state(key, value) VALUES ('link_keys_version', ?)", (links.KEYS_VERSION,))
                conn.execute("INSERT OR REPLACE INTO sync_state(key, value) VALUES ('link_keys_rowid', '0')")
            after = int((conn.execute("SELECT value FROM sync_state WHERE key = 'link_keys_rowid'").fetchone() or ["0"])[0] or 0)
            rows = conn.execute("SELECT rowid, id FROM emails WHERE rowid > ? ORDER BY rowid LIMIT ?", (after, batch)).fetchall()
            if not rows:
                return 0
            records = self.get_emails([row[1] for row in rows], conn=conn)
            for record in records.values():
                self._file_keys(conn, record)
            conn.execute("INSERT OR REPLACE INTO sync_state(key, value) VALUES ('link_keys_rowid', ?)", (str(rows[-1][0]),))
        return len(rows)

    def get_email(self, email_id: str, *, conn: sqlite3.Connection | None = None) -> EmailRecord | None:
        with self._use(conn) as conn:
            row = conn.execute("SELECT * FROM emails WHERE id = ?", (email_id,)).fetchone()
            if not row:
                return None
            return _hydrate(conn, [row])[0]

    def get_emails(self, email_ids: list[str], *, brief: bool = False, conn: sqlite3.Connection | None = None) -> dict[str, EmailRecord]:
        """The stored emails among ``email_ids``, by id, each as ``get_email`` gives it (missing ones left out).
        ``brief``: without what their pages don't list (``_NOT_BRIEF``)."""
        ids = list(dict.fromkeys(str(email_id) for email_id in email_ids))
        if not ids:
            return {}
        with self._use(conn) as conn:
            rows, wanted = [], _columns(conn, "emails", brief)
            for chunk in _chunks(ids):
                marks = ", ".join("?" for _ in chunk)
                rows.extend(conn.execute(f"SELECT {wanted} FROM emails WHERE id IN ({marks})", chunk).fetchall())
            return {email.id: email for email in _hydrate(conn, rows, brief=brief)}

    def ids_after(self, newest: int) -> list[str]:
        """The ids of the emails older than the ``newest`` last ones."""
        with self.connect() as conn:
            return [row["id"] for row in conn.execute("SELECT id FROM emails ORDER BY received_at DESC LIMIT -1 OFFSET ?", (newest,)).fetchall()]

    def file_heads(self) -> list[sqlite3.Row]:
        """Every file on the mail, the newest mail's first: its email, name, SHA-256, how its text begins and how many of
        its pages were read a second time, or failed to be (``vision.read_waiting``)."""
        with self.connect() as conn:
            return conn.execute(
                """SELECT a.id, a.email_id, a.filename, COALESCE(a.sha256, '') AS sha256, substr(a.extracted_text, 1, 400) AS extracted_text,
                          (SELECT COUNT(*) FROM page_readings p WHERE p.attachment_id = a.id) AS readings,
                          (SELECT COUNT(*) FROM page_failures f WHERE f.attachment_id = a.id) AS failures
                   FROM attachments a JOIN emails e ON e.id = a.email_id ORDER BY e.received_at DESC, e.rowid DESC, a.rowid"""
            ).fetchall()

    def every_email(self, *, size: int = 200) -> Iterator[EmailRecord]:
        """All the mail, newest first, read ``size`` at a time: a large mailbox never sits in memory whole. What comes in
        meanwhile isn't among it, and what is deleted meanwhile is left out."""
        with self.connect() as conn:
            ids = [row["id"] for row in conn.execute("SELECT id FROM emails ORDER BY received_at DESC").fetchall()]
        for start in range(0, len(ids), size):
            part = ids[start : start + size]
            emails = self.get_emails(part)
            yield from (emails[one] for one in part if one in emails)

    def came_since_last_read(self, today: str, earliest: str, before: str) -> str:
        """When the first email came in that was received before ``before`` but after mail was last read on an earlier
        day than ``today`` (UTC stamps): it came while CloseDesk was closed. "" when none did, or nothing was read before
        today. No further back than ``earliest``."""
        with self.connect() as conn:
            last = conn.execute("SELECT MAX(created_at) AS at FROM emails WHERE created_at != '' AND created_at < ?", (today,)).fetchone()["at"]
            if not last or last >= before:
                return ""
            row = conn.execute(
                "SELECT MIN(received_at) AS at FROM emails WHERE received_at >= ? AND received_at < ? AND created_at >= ?",
                (max(last, earliest), before, today),
            ).fetchone()
        return row["at"] or ""

    def unlooked_ids(self) -> set[str]:
        """The emails in Important with no task, neither marked done nor put away: nothing else says they wait."""
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT id FROM emails WHERE folder = 'important' AND {_TO_DO_SQL}"
                " AND NOT EXISTS (SELECT 1 FROM action_items a WHERE a.email_id = emails.id)"
            )
            return {row["id"] for row in rows.fetchall()}

    def has_email(self, email_id: str) -> bool:
        """Whether an email with this id is stored (``get_email(email_id) is not None``, without reading it)."""
        with self.connect() as conn:
            return conn.execute("SELECT 1 FROM emails WHERE id = ?", (email_id,)).fetchone() is not None

    def list_emails(
        self,
        *,
        importance: str | None = None,
        category: str | None = None,
        flag: str | None = None,
        q: str | None = None,
        folder: str | None = None,
        model_status: str | None = None,
        done: bool | None = None,
        oldest_first: bool = False,
        received_from: str | None = None,
        received_before: str | None = None,
        held: bool | None = None,
        only: str | None = None,
        order: str | None = None,
        limit: int = 200,
        offset: int = 0,
        brief: bool = False,
    ) -> list[EmailRecord]:
        """List messages.

        ``order`` is ``newest`` (default), ``oldest``, ``score`` (most important
        first), ``starts`` (with ``q``: those whose subject or sender has a word that starts as each word typed first,
        so "ridge" gives Ridgeline before Stonebridge), or ``queue`` (the order the local model should read: Important
        first, then by score, oldest first within a tie). ``offset`` skips that
        many for the next page; ``count_emails`` gives the total. ``held=False`` leaves out mail held as possible
        payment fraud (``held=True`` gives only that). ``only`` keeps one quick filter's mail (``QUICK_FILTERS``).
        ``brief`` leaves out the texts (``_NOT_BRIEF``), for a list of many.
        """
        clauses, params = self._email_filters(
            importance=importance, category=category, flag=flag, q=q, folder=folder, model_status=model_status,
            done=done, received_from=received_from, received_before=received_before, held=held, only=only,
        )
        order = order or ("oldest" if oldest_first else "newest")
        order_sql = {
            "newest": "received_at DESC",
            "oldest": "received_at ASC",
            "score": "importance_score DESC, received_at DESC",
            "queue": "CASE folder WHEN 'important' THEN 0 WHEN 'informational' THEN 1 ELSE 2 END, "
            "importance_score DESC, received_at ASC",
        }.get(order, "received_at DESC")
        if q and order == "starts":
            words = self._words_asked(q, "emails", _MATCH_ANY)
        else:
            words = []
        if words:
            order_sql = f"({' AND '.join([_STARTS_WORD] * len(words))}) DESC, {order_sql}"
            params.extend(words)
        params.extend([limit, max(0, offset)])
        with self.connect() as conn:
            sql = f"SELECT {_columns(conn, 'emails', brief)} FROM emails WHERE {' AND '.join(clauses)} ORDER BY {order_sql} LIMIT ? OFFSET ?"
            rows = conn.execute(sql, params).fetchall()
            # In the order get_email gives them (it reads them the same way): the overnight run compares an email
            # listed here with the same email read again by get_email, and files in another order would never match.
            emails = _hydrate(conn, rows, brief=brief)
        return [email for email in emails if not flag or flag in email.flags]

    def sender_names(self, newest: int) -> set[str]:
        """Who the ``newest`` last emails are from, by the name they give; none of mail held as possible payment fraud."""
        with self.connect() as conn:
            rows = conn.execute(f"SELECT sender_name FROM emails WHERE NOT {_HELD_SQL} ORDER BY received_at DESC LIMIT ?", (newest,)).fetchall()
        return {row["sender_name"] for row in rows if row["sender_name"]}

    def count_emails(self, **filters: Any) -> int:
        """How many messages ``list_emails`` would give with the same filters and no limit."""
        clauses, params = self._email_filters(**filters)
        with self.connect() as conn:
            return conn.execute(f"SELECT COUNT(*) AS n FROM emails WHERE {' AND '.join(clauses)}", params).fetchone()["n"]

    def _words_asked(self, q: str | None, table: str, match: str) -> list[str]:
        """The words of a search (``search_words``). A number with "#" before it stays as typed when something
        in ``table`` has it so ("#4471", a ticket), and is looked for without it only when nothing does."""
        words = []
        for word, bare in _typed_terms(q or "")[:8]:
            if bare != word:
                clause, params = _word_clause(word, match)
                with self.connect() as conn:
                    if not conn.execute(f"SELECT 1 FROM {table} WHERE {clause} LIMIT 1", params).fetchone():
                        word = bare
            words.append(word)
        return words

    def _email_filters(
        self,
        *,
        importance: str | None = None,
        category: str | None = None,
        flag: str | None = None,
        q: str | None = None,
        folder: str | None = None,
        model_status: str | None = None,
        done: bool | None = None,
        received_from: str | None = None,
        received_before: str | None = None,
        held: bool | None = None,
        only: str | None = None,
    ) -> tuple[list[str], list[Any]]:
        clauses = ["1=1"]
        params: list[Any] = []
        if only:  # one of the workspace's quick filters
            clauses.append(QUICK_FILTERS[only])
        if held is not None:
            clauses.append(_HELD_SQL if held else f"NOT {_HELD_SQL}")
        if received_from:
            clauses.append("received_at >= ?")
            params.append(received_from)
        if received_before:
            clauses.append("received_at < ?")
            params.append(received_before)
        if importance:
            clauses.append("importance = ?")
            params.append(importance)
        if category:
            clauses.append("category = ?")
            params.append(category)
        if folder:
            clauses.append("folder = ?")
            params.append(folder)
        if done is not None:
            # Neither done nor put away until later (later.py): what its folder's list still shows.
            clauses.append("COALESCE(done_at, '') != ''" if done else _TO_DO_SQL)
        if model_status:
            clauses.append("model_status = ?")
            params.append(model_status)
        if flag:
            # Flags are a JSON list of strings; match the quoted string so "fraud" doesn't match "fraud_risk".
            clauses.append(f"flags {_LIKE}")
            params.append(_json_contains(flag))
        if words := self._words_asked(q, "emails", _MATCH_ANY):
            # The "+" keeps SQLite from going by the ids: the list is read in the order it is shown, as without a search.
            clauses.append("+emails.id IN (SELECT value FROM json_each(?))")
            params.append(self._ids_saying(words))
        return clauses, params

    def _ids_saying(self, words: list[str]) -> str:
        """The emails a search for all of ``words`` finds, as a JSON list of ids. Each email and file is read for it once,
        not once more for the count, for each quick filter and for the next page: it is kept until the mail changes."""

        def look() -> str:
            clauses, params = zip(*(_word_clause(word, _MATCH_ANY) for word in words))
            with self.connect() as conn:
                found = conn.execute(f"SELECT id FROM emails WHERE {' AND '.join(clauses)}", [one for part in params for one in part])
                return _dumps([row["id"] for row in found.fetchall()])

        return self._until_changed(_found, tuple(words), look)

    def _until_changed(self, kept: memo.LRU, key: tuple, work_out: Callable[[], Any]) -> Any:
        """What ``work_out`` gives, kept for as long as nothing it can go by changes: the database gives another word with
        every change (``_watch_bills``), whoever makes it. Read before the work, so what changes meanwhile counts."""
        word = self.bills_word()[0]
        return kept.get_or((str(self.path), word, *key), work_out) if word else work_out()

    def quick_counts(self, **filters: Any) -> dict[str, int]:
        """How many of the messages ``list_emails`` would give with these filters each quick filter keeps."""
        filters.pop("only", None)
        return dict(self._until_changed(_counted, tuple(sorted(filters.items())), lambda: self._quick_counts(filters)))

    def _quick_counts(self, filters: dict[str, Any]) -> dict[str, int]:
        clauses, params = self._email_filters(**filters)
        kept = ", ".join(f"COALESCE(SUM(CASE WHEN {condition} THEN 1 ELSE 0 END), 0) AS {name}" for name, condition in QUICK_FILTERS.items())
        with self.connect() as conn:
            row = conn.execute(f"SELECT COUNT(*) AS every, {kept} FROM emails WHERE {' AND '.join(clauses)}", params).fetchone()
        return {"all": row["every"], **{name: row[name] for name in QUICK_FILTERS}}

    def marker(self) -> str:
        """Changes whenever an email is filed, marked done, put away or read again, or a task is ticked, also when one
        change makes up for another in the counts (one task done and another reopened)."""
        mail = self._until_changed(_counted, ("marker",), self._mail_marker)
        with self.connect() as conn:  # not among what gives another word (``_NOT_FOR_BILLS``)
            month = conn.execute("SELECT COUNT(*), total(rowid * length(ticked_at || note)) FROM month_marks").fetchone()
            runs = conn.execute("SELECT COUNT(*), MAX(changed_at) FROM pay_runs").fetchone()
        return repr([*mail, tuple(month), tuple(runs)])

    def _mail_marker(self) -> tuple:
        with self.connect() as conn:
            mail = conn.execute(
                "SELECT total(rowid * (1 + (COALESCE(done_at, '') != ''))), total(rowid * COALESCE(julianday(NULLIF(later_until, '')), 0)),"
                " total(rowid * importance_score), total(rowid * (length(COALESCE(category, '')) + length(COALESCE(folder, '')))),"
                " total(rowid * (length(COALESCE(flags, '')) + length(COALESCE(model_status, '')) + length(COALESCE(summary, '')))),"
                " total(rowid * (COALESCE(asked_on, '') != '')) FROM emails"
            ).fetchone()
            tasks = conn.execute("SELECT status, COUNT(*), total(rowid) FROM action_items GROUP BY status ORDER BY status").fetchall()
            bills = conn.execute("SELECT COUNT(*), total(rowid * length(mark)) FROM bill_marks").fetchone()
            paying = conn.execute("SELECT COUNT(*), total(n) FROM pay_marks").fetchone()
        return tuple(mail), [tuple(row) for row in tasks], tuple(bills), tuple(paying)

    def count_mentions(self, terms: list[str], *, sender: bool = False, categories: Iterable[str] = (), held: bool | None = None) -> int:
        """How many emails have every one of ``terms`` as a word of their subject, sender, summary or text (their files
        aren't looked in), or with ``sender`` in who sent them; of the ``categories`` given, if any. ``held``: only
        those held as possible payment fraud, or only the others."""
        columns = ("sender_name", "sender_email") if sender else ("subject", "sender_name", "sender_email", "summary", "body_text")
        clauses, params = ["1 = 1"], []
        if kinds := list(categories):
            clauses.append(f"category IN ({', '.join('?' * len(kinds))})")
            params += kinds
        if held is not None:
            clauses.append(_HELD_SQL if held else f"NOT {_HELD_SQL}")
        for term in dict.fromkeys(_fold(term)[:_TERM_CHARS] for term in terms if term.strip()):
            found = [(column, spelling) for spelling in amount_spellings(term) for column in columns]
            conditions = [_word_in(f"has_word({column}, ?)", spelling) for column, spelling in found]
            clauses.append("(" + " OR ".join(condition for condition, _asked in conditions) + ")")
            params += [one for _condition, asked in conditions for one in asked]
        with self.connect() as conn:
            return conn.execute(f"SELECT COUNT(*) AS n FROM emails WHERE {' AND '.join(clauses)}", params).fetchone()["n"]

    def search_ranked(
        self, terms: list[str], *, limit: int = 6, received_from: str = "", received_before: str = "", categories: Iterable[str] = ()
    ) -> list[EmailRecord]:
        """Emails that mention the most of ``terms``; subject and sender hits count more, and an invoice or PO number, an
        amount or another code more than any number of plain words. ``received_from`` /
        ``received_before`` (ISO times) keep the search to mail received between them, and ``categories`` to mail of
        these kinds, in the query itself."""
        terms = [t for t in dict.fromkeys(_fold(t)[:_TERM_CHARS] for t in terms if t.strip())][:10]
        terms = list(dict.fromkeys(spelling for term in terms for spelling in amount_spellings(term)))
        if not terms:
            return []
        parts, params = [], []
        for term in terms:
            like = _contains(term)
            weight = _CODE_WEIGHT if _is_code(term) else 1
            part = (
                f"{weight} * (CASE WHEN fold(subject) {_LIKE} THEN 3 ELSE 0 END"
                f" + CASE WHEN fold(sender_name) {_LIKE} OR fold(sender_email) {_LIKE} THEN 3 ELSE 0 END"
                f" + CASE WHEN fold(summary) {_LIKE} THEN 2 ELSE 0 END"
                f" + CASE WHEN fold(body_text) {_LIKE} THEN 1 ELSE 0 END"
                f" + CASE WHEN {_FILES_SEARCHED} AND EXISTS (SELECT 1 FROM attachments a WHERE a.email_id = emails.id AND {_FILE_SEARCHED}"
                f" AND (fold(a.filename) {_LIKE} OR fold(a.extracted_text) {_LIKE} OR {_PAGE_SAYS})) THEN 1 ELSE 0 END)"
            )
            parts.append(_by_sqlite(part) if _one_word(term) else part)
            params.extend([like] * parts[-1].count("?"))
        window, window_params = "", []
        if received_from:
            window += " AND received_at >= ?"
            window_params.append(received_from)
        if received_before:
            window += " AND received_at < ?"
            window_params.append(received_before)
        if kinds := list(categories):
            window += f" AND category IN ({', '.join('?' * len(kinds))})"
            window_params += kinds
        sql = (
            f"SELECT id, hits FROM (SELECT id, importance_score, received_at, ({' + '.join(parts)}) AS hits FROM emails"
            f" WHERE 1 = 1{window}) WHERE hits > 0 ORDER BY hits DESC, importance_score DESC, received_at DESC LIMIT ?"
        )
        with self.connect() as conn:
            rows = [(row["id"], row["hits"]) for row in conn.execute(sql, [*params, *window_params, max(limit * 4, 20)]).fetchall()]
        # LIKE finds "bill" inside "Billing"; whole words decide the order, and win outright when there are any.
        words = [(re.compile(_whole_word(term)), _CODE_WEIGHT if _is_code(term) else 1) for term in terms]
        scored = []
        found = self.get_emails([email_id for email_id, _hits in rows])
        in_files = self._words_in_files(list(found), [term for term in terms if not _is_code(term)])
        for position, (email_id, hits) in enumerate(rows):
            email = found.get(email_id)
            if email is None:
                continue
            head = _fold(f"{email.subject}\n{email.sender_name}\n{email.sender_email}")
            rest = _fold(f"{email.summary}\n{email.body_text}")
            whole = sum(weight * (4 if rx.search(head) else 1 if rx.search(rest) else 0) for rx, weight in words)
            # A workbook's row for the customer asked about counts as the text of an email that names them does.
            whole += sum(1 for term in in_files.get(email_id, ()) if not re.search(_whole_word(term), f"{head}\n{rest}"))
            if hits >= _CODE_WEIGHT > whole:  # a code in one of its files, or inside a longer one
                whole += _CODE_WEIGHT // 2
            scored.append((whole, hits, -position, email))
        if any(item[0] for item in scored):
            scored = [item for item in scored if item[0]]
        scored.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        return [item[3] for item in scored[:limit]]

    def _words_in_files(self, email_ids: list[str], terms: list[str]) -> dict[str, set[str]]:
        """Which of the folded ``terms`` the files of these emails have as a word, in their name, their text or what the
        page reader read; none for files the search leaves out."""
        found: dict[str, set[str]] = {}
        if not email_ids:
            return found
        with self.connect() as conn:
            for term in terms:
                says, asked = _word_in(f"(has_word(a.filename, ?) OR has_word(a.extracted_text, ?) OR {_PAGE_HAS_WORD})", term)
                sql = (
                    f"SELECT DISTINCT a.email_id FROM attachments a JOIN emails ON emails.id = a.email_id WHERE a.email_id IN ({', '.join('?' * len(email_ids))})"
                    f" AND {_FILES_SEARCHED} AND {_FILE_SEARCHED} AND {says}"
                )
                for row in conn.execute(sql, [*email_ids, *asked]):
                    found.setdefault(row[0], set()).add(term)
        return found

    def list_actions(
        self,
        *,
        status: str | None = "open",
        due_on_or_before: str | None = None,
        due_on: str | None = None,
        due_from: str | None = None,
        due_to: str | None = None,
    ) -> list[tuple[ActionItem, EmailRecord]]:
        clauses = ["1=1"]
        params: list[Any] = []
        if status:
            clauses.append("a.status = ?")
            params.append(status)
        if due_on_or_before:
            clauses.append("a.due_date IS NOT NULL AND a.due_date <= ?")
            params.append(due_on_or_before)
        if due_on:
            clauses.append("a.due_date = ?")
            params.append(due_on)
        if due_from:
            clauses.append("a.due_date IS NOT NULL AND a.due_date >= ?")
            params.append(due_from)
        if due_to:
            clauses.append("a.due_date IS NOT NULL AND a.due_date <= ?")
            params.append(due_to)
        from controller_inbox import on_hold

        sql = f"""
            SELECT a.*, e.subject AS email_subject, e.sender_name, e.sender_email,
                   e.category AS email_category, e.importance AS email_importance,
                   e.received_at, e.flags AS email_flags
            FROM action_items a
            JOIN emails e ON e.id = a.email_id
            WHERE {' AND '.join(clauses)}
            ORDER BY {_PRIORITY_ORDER.replace("priority", "a.priority")},
                a.due_date IS NULL, a.due_date, e.received_at DESC
        """
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        results: list[tuple[ActionItem, EmailRecord]] = []
        for row in rows:
            action = _action_from_row(row)
            stub = EmailRecord(
                id=row["email_id"],
                subject=row["email_subject"],
                sender_name=row["sender_name"],
                sender_email=row["sender_email"],
                received_at=row["received_at"],
                body_text="",
                body_preview="",
                has_attachments=False,
                outlook_importance="normal",
                is_read=True,
                category=DocumentType(row["email_category"]),
                category_confidence=0,
                importance=Importance(row["email_importance"]),
                importance_score=0,
                flags=json.loads(row["email_flags"] or "[]"),
            )
            results.append((action, stub))
        shown = on_hold.titled(self, [action for action, _stub in results])  # one to enter a bill on hold says so
        return [(action, stub) for action, (_was, stub) in zip(shown, results, strict=True)]

    def set_action_status(self, action_id: str, status: str, *, conn: sqlite3.Connection | None = None) -> bool:
        """Tick a task off, or open it again: on an email put away until later it waits with the others ("snoozed") and
        is open when its email is back."""
        with self._use(conn) as conn:
            cur = conn.execute(
                """UPDATE action_items SET status = CASE WHEN ? = 'open' AND EXISTS (
                       SELECT 1 FROM emails e WHERE e.id = action_items.email_id AND COALESCE(e.later_until, '') != ''
                   ) THEN 'snoozed' ELSE ? END WHERE id = ?""",
                (status, status, action_id),
            )
            return cur.rowcount > 0

    def settle_task(self, action_id: str, *, detail: str, conn: sqlite3.Connection | None = None) -> None:
        """What a later email says of a task (``follow_ups.settle``), beside what it says already."""
        with self._use(conn) as conn:
            conn.execute("UPDATE action_items SET detail = ? WHERE id = ?", (detail, action_id))

    def later_day_of_task(self, action_id: str) -> str:
        """The day the email of a task comes back, when it is put away; "" when it isn't."""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(e.later_until, '') AS d FROM action_items a JOIN emails e ON e.id = a.email_id WHERE a.id = ?", (action_id,)
            ).fetchone()
        return row["d"] if row else ""

    def attachment_previews(self, *, document_type: str | None, limit: int, offset: int) -> list[dict[str, Any]]:
        """One page for Attachments. Keep full extracts and held text out of the page data. ``n``: the file's number on its
        email, as in its page's address (``get_email`` has the files in this order), looked up for the rows shown only."""
        held = _held_sql("e")
        sql = f"""
            SELECT shown.*, (SELECT COUNT(*) FROM attachments b WHERE b.email_id = shown.email_id
                             AND (b.filename < shown.filename OR (b.filename = shown.filename AND b.rowid <= shown.place))) AS n
            FROM (
                SELECT a.id, a.rowid AS place, a.email_id, a.sha256, a.filename, a.size_bytes, a.document_type, a.document_confidence,
                       e.subject, e.sender_name, e.sender_email, e.received_at, {held} AS held,
                       CASE WHEN {held} THEN NULL ELSE substr(a.extracted_text, 1, 280) END AS extracted_text
                FROM attachments a JOIN emails e ON e.id = a.email_id
                {"WHERE a.document_type = ?" if document_type else ""}
                ORDER BY e.received_at DESC, e.id, a.id
                LIMIT ? OFFSET ?
            ) shown
            ORDER BY shown.received_at DESC, shown.email_id, shown.id
        """
        params = (document_type, limit, offset) if document_type else (limit, offset)
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(sql, params)]

    def list_attachments(self, *, document_type: str | None = None) -> list[dict[str, Any]]:
        clauses = ["1=1"]
        params: list[Any] = []
        if document_type:
            clauses.append("a.document_type = ?")
            params.append(document_type)
        sql = f"""
            SELECT a.*, e.subject, e.sender_name, e.sender_email, e.received_at,
                   e.importance, e.category, {_held_sql("e")} AS held
            FROM attachments a
            JOIN emails e ON e.id = a.email_id
            WHERE {' AND '.join(clauses)}
            ORDER BY e.received_at DESC
        """
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    # Sorting stored mail again (sort_again.py) ------------------------------------------------------------------

    def read_before(self, version: int = READING_VERSION) -> list[str]:
        """The emails read by an older version of the rules, the oldest first."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM emails WHERE read_version < ? AND read_version != ? ORDER BY received_at, rowid", (version, -version)
            ).fetchall()
        return [row["id"] for row in rows]

    def read_before_count(self, version: int = READING_VERSION) -> int:
        """How many emails an older version read; when none is left, how many are to be looked at once more."""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS waiting, COALESCE(SUM(read_version = ?), 0) AS again FROM emails WHERE read_version < ?", (-version, version)
            ).fetchone()
        return row["waiting"] - row["again"] or row["again"]

    def second_looks(self, version: int = READING_VERSION) -> list[str]:
        """The emails to look at once more: another one they are judged by was read differently after them."""
        with self.connect() as conn:
            return [row["id"] for row in conn.execute("SELECT id FROM emails WHERE read_version = ? ORDER BY received_at, rowid", (-version,))]

    def look_again(self, email_ids: Iterable[str], version: int = READING_VERSION, *, conn: sqlite3.Connection | None = None) -> None:
        """Have those of these emails that were read again already looked at once more (``second_looks``)."""
        with self._use(conn) as conn:
            conn.executemany("UPDATE emails SET read_version = ? WHERE id = ? AND read_version = ?", [(-version, one, version) for one in email_ids])

    def set_read_version(self, email_id: str, version: int = READING_VERSION, *, conn: sqlite3.Connection | None = None) -> None:
        with self._use(conn) as conn:
            conn.execute("UPDATE emails SET read_version = ? WHERE id = ?", (version, email_id))

    def said_by_user(self, *, conn: sqlite3.Connection | None = None) -> str:
        """Changes whenever the user trusts or reports someone, gives a verdict, corrects a category or shows a value on
        a page: what every email is judged by."""
        with self._use(conn) as conn:
            return repr([tuple(conn.execute(sql).fetchone()) for sql in (
                "SELECT group_concat(kind || ' ' || value || ' ' || verdict || ' ' || created_at) FROM (SELECT * FROM fraud_trust ORDER BY kind, value)",
                "SELECT COUNT(*), MAX(created_at), MAX(forgotten_at), SUM(COALESCE(forgotten_at, '') != '') FROM corrections",
                "SELECT COUNT(*) FROM fraud_log WHERE event IN ('marked_safe', 'marked_fraud', 'trusted', 'reported', 'untrusted')",
                "SELECT COUNT(*), MAX(created_at) FROM page_fixes",
            )])

    def drop_open_tasks(self, email_id: str, *, source: str, conn: sqlite3.Connection | None = None) -> int:
        """Remove an email's open tasks of one kind (``source``), also those that are only quiet while it is put away
        until later: they would come back with it. Finished and snoozed ones stay."""
        with self._use(conn) as conn:
            return conn.execute(
                """DELETE FROM action_items WHERE email_id = ? AND source = ? AND (status = 'open' OR (status = 'snoozed' AND EXISTS (
                       SELECT 1 FROM emails e WHERE e.id = action_items.email_id AND COALESCE(e.later_until, '') != '')))""",
                (email_id, source),
            ).rowcount

    def find_duplicate_invoices(self, invoice_number: str, exclude_email_id: str) -> list[str]:
        if not invoice_number:
            return []
        key = _invoice_key(invoice_number)
        # The key keeps the digits as they are written: what doesn't have its longest run of them isn't looked into.
        digits = max(re.findall("[0-9]+", key), key=len, default="")
        held = _INVOICES_WITH_DIGITS if digits else _EVERY_INVOICE
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT DISTINCT email_id FROM ({held}) WHERE number = ? AND email_id != ?",
                # Only an invoice number counts: the same digits as a PO number or an account ending are not a repeat.
                (*([digits] * 2 if digits else []), key, exclude_email_id),
            ).fetchall()
        return [row["email_id"] for row in rows]

    def invoice_numbers(self, email_ids: Iterable[str] | None = None, *, conn: sqlite3.Connection | None = None) -> list[tuple[str, str]]:
        """The invoices these emails hold (every email's without ``email_ids``), as ``find_duplicate_invoices`` finds
        them: (email, number)."""
        with self._use(conn) as conn:
            if email_ids is None:
                rows = conn.execute(f"SELECT DISTINCT email_id, number FROM ({_EVERY_INVOICE}) WHERE COALESCE(number, '') != ''").fetchall()
            else:
                rows = []
                for chunk in _chunks(list(dict.fromkeys(email_ids))):
                    held = _INVOICES_HELD.format(emails=f"WHERE id IN ({', '.join('?' for _ in chunk)})", fields="", files="")
                    rows += conn.execute(f"SELECT DISTINCT email_id, number FROM ({held}) WHERE COALESCE(number, '') != ''", [*chunk, *chunk]).fetchall()
        return [(row["email_id"], row["number"]) for row in rows]

    # What a vendor's statement is checked against (statements.py) --------------------------------------------

    def invoice_files(self) -> list[tuple[str, str]]:
        """Every invoice number read in a file filed as an AP invoice: (the email's id, the number as written)."""
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT DISTINCT a.email_id, n.value AS number FROM (
                       SELECT email_id, CASE WHEN json_valid(extracted_fields) THEN extracted_fields ELSE '{}' END AS fields
                       FROM attachments WHERE document_type = 'ap_invoice'
                   ) a, json_each(a.fields, '$.invoice_numbers') n"""
            ).fetchall()
        return [(row["email_id"], str(row["number"] or "")) for row in rows]

    def received_days(self) -> list[tuple[str, str]]:
        """The days (UTC) mail came on, with the time of the first that day, the latest day first."""
        with self.connect() as conn:
            return [tuple(row) for row in conn.execute(
                "SELECT substr(received_at, 1, 10) AS day, MIN(received_at) FROM emails WHERE COALESCE(received_at, '') != '' GROUP BY day ORDER BY day DESC"
            )]

    def mail_span(self) -> tuple[str, str]:
        """When the first mail came and the latest one, as stored (UTC): "" and "" with none."""
        with self.connect() as conn:
            row = conn.execute("SELECT MIN(received_at), MAX(received_at) FROM emails WHERE COALESCE(received_at, '') != ''").fetchone()
        return row[0] or "", row[1] or ""

    def answer_copy(self, email_id: str, others: list[str], answer: str) -> None:
        """Remember whether this email's invoice is the ``others``' ("same") or a bill of its own ("different")."""
        at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.transaction() as conn:
            for other in others:
                conn.execute("INSERT OR REPLACE INTO copy_answers (email_id, other_id, answer, at) VALUES (?, ?, ?, ?)", (email_id, other, answer, at))

    def closed_copies(self) -> set[str]:
        """The emails marked done as another copy of a bill: that says nothing about whether the bill is done."""
        with self.connect() as conn:
            return {row[0] for row in conn.execute(f"SELECT id FROM emails WHERE {_CLOSED_COPY}")}

    def different_bills(self, email_id: str) -> set[str]:
        """The emails with this one's invoice number that the user said bring another bill, whichever was asked about."""
        with self.connect() as conn:
            return {row[0] for row in conn.execute(
                "SELECT other_id FROM copy_answers WHERE email_id = ? AND answer = 'different'"
                " UNION SELECT email_id FROM copy_answers WHERE other_id = ? AND answer = 'different'", (email_id, email_id))}

    def closed_for(self, email_id: str) -> set[str]:
        """The emails closed as a copy of this one, for as long as they are done."""
        with self.connect() as conn:
            return {row[0] for row in conn.execute(
                f"SELECT id FROM emails WHERE {_CLOSED_COPY} AND id IN (SELECT email_id FROM copy_answers WHERE other_id = ? AND answer = 'same')", (email_id,))}

    def done_times(self, email_ids: list[str]) -> dict[str, str]:
        """When each of these emails was marked done, by id; none for one that isn't, or was closed as another copy."""
        with self.connect() as conn:
            rows = _in_chunks(conn, f"SELECT id, done_at FROM emails WHERE COALESCE(done_at, '') != '' AND NOT ({_CLOSED_COPY}) AND id IN ({{}})", email_ids)
        return {row["id"]: row["done_at"] for row in rows}

    def different_answers(self) -> dict[str, set[str]]:
        """``different_bills`` of every email that has any, in one go."""
        found: dict[str, set[str]] = {}
        with self.connect() as conn:
            for one, other in conn.execute("SELECT email_id, other_id FROM copy_answers WHERE answer = 'different'").fetchall():
                found.setdefault(one, set()).add(other)
                found.setdefault(other, set()).add(one)
        return found

    def done_days(self, email_ids: list[str]) -> dict[str, str]:
        """When each of these emails was marked done, or "" for one that isn't, in the order ``get_emails`` gives them."""
        found: dict[str, str] = {}
        with self.connect() as conn:
            for chunk in _chunks(list(dict.fromkeys(email_ids))):
                marks = ", ".join("?" for _ in chunk)
                found.update((row[0], row[1]) for row in conn.execute(f"SELECT id, COALESCE(done_at, '') FROM emails WHERE id IN ({marks})", chunk).fetchall())
        return found

    def done_as(self, email_ids: list[str]) -> dict[str, str]:
        """Those of these emails that are marked done: "copy" for one closed as another copy of a bill, else "done"."""
        if not email_ids:
            return {}
        with self.connect() as conn:
            rows = _in_chunks(conn, f"SELECT id, {_CLOSED_COPY} AS copy FROM emails WHERE COALESCE(done_at, '') != '' AND id IN ({{}})", email_ids)
        return {row["id"]: "copy" if row["copy"] else "done" for row in rows}

    def statement_haves(self, vendor: str) -> dict[str, str]:
        """The invoices of this vendor the user said they have: the day they said so, by its key."""
        with self.connect() as conn:
            return dict(conn.execute("SELECT invoice, at FROM statement_have WHERE vendor = ?", (vendor,)).fetchall())

    def set_statement_have(self, vendor: str, invoice: str, at: str) -> None:
        """Remember that the user has this invoice since the day ``at``; "" forgets it."""
        with self.connect() as conn:
            conn.execute("DELETE FROM statement_have WHERE vendor = ? AND invoice = ?", (vendor, invoice))
            if at:
                conn.execute("INSERT INTO statement_have (vendor, invoice, at) VALUES (?, ?, ?)", (vendor, invoice, at))

    def statement_tasks(self) -> list[sqlite3.Row]:
        """The tasks to check a vendor's statement that aren't done: id, email_id, title, detail."""
        with self.connect() as conn:
            return conn.execute(
                "SELECT id, email_id, title, detail FROM action_items WHERE source = 'vendor_statement' AND status != 'done' ORDER BY id"
            ).fetchall()

    def tasks_of(self, source: str) -> list[ActionItem]:
        """Every task of one kind, done or not."""
        with self.connect() as conn:
            return [_action_from_row(row) for row in conn.execute("SELECT * FROM action_items WHERE source = ? ORDER BY id", (source,))]

    def tasks_by_id(self, action_ids: list[str]) -> dict[str, ActionItem]:
        with self.connect() as conn:
            return {row["id"]: _action_from_row(row) for row in _in_chunks(conn, "SELECT * FROM action_items WHERE id IN ({})", action_ids)}

    def set_task_day(self, action_id: str, due: str | None, detail: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE action_items SET due_date = ?, detail = ? WHERE id = ?", (due, detail, action_id))

    def holds_marker(self) -> str:
        """Changes when anything does that says which bills are on hold, or which task is for one (on_hold.py)."""
        return self._until_changed(_counted, ("holds_marker",), self._holds_marker)

    def _holds_marker(self) -> str:
        with self.connect() as conn:
            return self.invoices_marker() + repr([tuple(conn.execute(sql).fetchone()) for sql in (
                "SELECT COUNT(*), MAX(n) FROM pay_marks",
                "SELECT COUNT(*), total(rowid), MAX(at) FROM copy_answers",
                "SELECT COUNT(*), total(rowid), MAX(done_at) FROM emails WHERE COALESCE(done_at, '') != ''",
                "SELECT COUNT(*), total(rowid), total(rowid * length(title)) FROM action_items WHERE status != 'done' AND source IN ('invoice', 'bionic', 'pay_hold', 'duplicate_rule')",
            )])

    def bills_word(self) -> tuple[str, str]:
        """Two words: another first one whenever anything that Bills to pay goes by has changed, and another second one when
        that is more than a mark (``_watch_bills``). Empty when it can't be told."""
        with self.connect() as conn:
            row = conn.execute("SELECT word, mail FROM bills_word").fetchone()
        return (row["word"], row["mail"]) if row else ("", "")

    def alone(self, email_ids: list[str]) -> set[str]:
        """Those of these emails that share no conversation, reply or Message-ID with another: each is its conversation."""
        with self.connect() as conn:
            return {row["email_id"] for row in _in_chunks(conn, """SELECT k.email_id FROM email_keys k WHERE k.email_id IN ({}) GROUP BY k.email_id HAVING NOT MAX(
                k.kind IN ('thread', 'msg') AND EXISTS (SELECT 1 FROM email_keys o WHERE o.kind IN ('thread', 'msg') AND o.value = k.value AND o.email_id != k.email_id))""", email_ids)}

    def done_in(self, conversations: set[str]) -> set[str]:
        """The emails of these conversations that are marked done."""
        with self.connect() as conn:
            return {row["id"] for row in _in_chunks(conn, "SELECT id FROM emails WHERE COALESCE(done_at, '') != '' AND conversation_id IN ({})", sorted(conversations))}

    def retitle_task(self, action_id: str, title: str, detail: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE action_items SET title = ?, detail = ? WHERE id = ?", (title, detail, action_id))

    def invoices_marker(self) -> str:
        """Changes when mail comes or goes, is held or filed as something else, or when what was read in a file does:
        whatever can change what a statement check finds. Ticking a task or marking an email done doesn't."""
        return self._until_changed(_counted, ("invoices_marker",), self._invoices_marker)

    def _invoices_marker(self) -> str:
        with self.connect() as conn:
            return repr([tuple(conn.execute(sql).fetchone()) for sql in (
                "SELECT COUNT(*), total(rowid), MAX(received_at), total(rowid * (length(COALESCE(flags, '')) + length(COALESCE(category, '')))),"
                " total(rowid * length(COALESCE(extracted, ''))) FROM emails",
                "SELECT COUNT(*), total(rowid), total(rowid * (length(COALESCE(document_type, '')) + length(COALESCE(extracted_fields, '')))) FROM attachments",
                "SELECT COUNT(*), MAX(created_at) FROM page_fixes",
                "SELECT COUNT(*), total(rowid), MAX(created_at) FROM page_readings",
                "SELECT COUNT(*), total(rowid), MAX(at) FROM statement_have",
                "SELECT COUNT(*), total(rowid), MAX(at) FROM bill_marks",
            )])

    def came_since(self, stamp: str) -> list[str]:
        """The emails stored at ``stamp`` or later, in the order they count as stored in."""
        with self.connect() as conn:
            return [row["id"] for row in conn.execute("SELECT id FROM emails WHERE created_at >= ? ORDER BY created_at, rowid", (stamp,))]

    def stored_order(self) -> dict[str, int]:
        """The order the emails were stored in, by id."""
        with self.connect() as conn:
            return {row["id"]: row["rowid"] for row in conn.execute("SELECT rowid, id FROM emails")}

    def bill_invoices(self) -> list[tuple[str, str, str, str]]:
        """The invoices of every bill, marked done or not, as ``find_duplicate_invoices`` finds them, in one go: (number, its
        sender's address, the file's SHA-256, the email's id). Not of mail that only names one (a colleague's question),
        nor of mail held as possible payment fraud: marking those done says nothing about the bill. It changes with the
        mail alone; ``done_as`` says which are done."""
        every = _INVOICES_HELD.format(emails=f"WHERE {_BRINGS_INVOICE} AND NOT {_HELD_SQL}", fields="", files="")
        with self.connect() as conn:
            rows = conn.execute(f"SELECT number, sender_email, sha256, email_id FROM ({every}) WHERE COALESCE(number, '') != ''").fetchall()
        return [(row["number"], row["sender_email"] or "", row["sha256"] or "", row["email_id"]) for row in rows]

    # Bills dealt with one by one ------------------------------------------------------------------------------

    def finish_task(self, action_id: str) -> dict[str, Any] | None:
        """Tick a task off, and mark its email done with the last one (``close_ticked``). What that did: the email, how
        many of its tasks are left, whether it is held, whether it brings an invoice, and whether it is done now. None
        when there is no such task."""
        with self.transaction() as conn:
            row = conn.execute(
                f"SELECT a.email_id AS id, {_held_sql('e')} AS held FROM action_items a JOIN emails e ON e.id = a.email_id WHERE a.id = ?", (action_id,)
            ).fetchone()
            if row is None:
                return None
            conn.execute("UPDATE action_items SET status = 'done' WHERE id = ?", (action_id,))
            left = conn.execute("SELECT COUNT(*) FROM action_items WHERE email_id = ? AND status != 'done'", (row["id"],)).fetchone()[0]
            bill = conn.execute(f"SELECT 1 FROM emails WHERE id = ? AND {_BRINGS_INVOICE}", (row["id"],)).fetchone() is not None
            # One that brings an invoice waits: marked done, it would take a bill off Bills to pay that nobody paid.
            closed = not bill and self.close_ticked(row["id"], action_id, conn=conn)
            return {"email_id": row["id"], "left": left, "held": bool(row["held"]), "bill": bill, "closed": closed}

    def close_ticked(self, email_id: str, action_id: str, *, conn: sqlite3.Connection | None = None) -> bool:
        """The last task of an email was ticked: the email is done too, and its Undo opens that task again. Not one held
        as possible payment fraud that you haven't said is fraud, put away until later or marked done already, nor one with a task still to do."""
        with self._use(conn) as conn:
            stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
            return conn.execute(
                f"UPDATE emails SET done_at = ?, done_tasks = ? WHERE id = ? AND {_TO_DO_SQL} AND (NOT {_HELD_SQL} OR {_SAID_FRAUD})"
                " AND NOT EXISTS (SELECT 1 FROM action_items a WHERE a.email_id = emails.id AND a.status != 'done')",
                (stamp, json.dumps([action_id]), email_id),
            ).rowcount > 0

    def reopen_task(self, action_id: str) -> bool:
        """Put a task back. Its email isn't done any more, or the task would be open where nobody sees it; the tasks
        ticked before stay ticked. The call to make before paying, ticked after its email was done, is only itself open
        again, as it was."""
        with self.transaction() as conn:
            row = conn.execute(f"SELECT email_id, {_GOES_WITH_DONE} AS goes FROM action_items WHERE id = ?", (action_id,)).fetchone()
            if row is None:
                return False
            self.set_action_status(action_id, "open", conn=conn)
            self.set_state(f"reopened:{action_id}", "", conn=conn)
            # One closed with its bill (Bills to pay): that bill is to pay again, or it is open and its bill nowhere.
            marks = [dict(mark) for mark in conn.execute("SELECT * FROM bill_marks WHERE email_id = ?", (row["email_id"],))
                     if action_id in _ids(mark["tasks"])]
            for mark in marks:
                conn.execute("DELETE FROM bill_marks WHERE email_id = ? AND bill = ?", (row["email_id"], mark["bill"]))
            if marks:  # for Undo
                self.set_state(f"reopened:{action_id}", json.dumps({"marks": marks}), conn=conn)
            if not marks and not row["goes"] and action_id not in self._closed_with(conn, row["email_id"]):
                return True
            was = conn.execute(
                "SELECT done_at, done_tasks, done_later, later_back FROM emails WHERE id = ? AND COALESCE(done_at, '') != ''", (row["email_id"],)
            ).fetchone()
            if was:  # for Undo (``undo_reopen``)
                self.set_state(f"reopened:{action_id}", json.dumps({**dict(was), "marks": marks}), conn=conn)
            # One that had come back from Later says so again, and is on Today however old it is.
            back = self._put_by(conn, row["email_id"])["done_later"][1]
            conn.execute(
                "UPDATE emails SET done_at = '', done_tasks = '', done_later = '', later_back = COALESCE(NULLIF(?, ''), later_back)"
                " WHERE id = ? AND COALESCE(done_at, '') != ''", (back, row["email_id"]),
            )
        return True

    def undo_reopen(self, action_id: str) -> str | None:
        """Take back ``reopen_task``: the email is done again as it was, with the same tasks, and no bill of it is to
        pay again. Its email's id; None when putting the task back didn't change a done email, or it has been marked
        done or put away since."""
        with self.transaction() as conn:
            was = _loads(self.get_state(f"reopened:{action_id}", conn=conn), None)
            row = conn.execute("SELECT a.email_id AS id FROM action_items a JOIN emails e ON e.id = a.email_id WHERE a.id = ?"
                               " AND COALESCE(e.done_at, '') = '' AND COALESCE(e.later_until, '') = ''", (action_id,)).fetchone()
            if not was or row is None:
                return None
            conn.execute("UPDATE action_items SET status = 'done' WHERE id = ?", (action_id,))
            if "done_at" in was:
                conn.execute("UPDATE emails SET done_at = ?, done_tasks = ?, done_later = ?, later_back = ? WHERE id = ?",
                             (was["done_at"], was["done_tasks"], was["done_later"], was["later_back"], row["id"]))
            for mark in was.get("marks") or []:
                conn.execute("INSERT OR IGNORE INTO bill_marks (email_id, bill, mark, tasks, at) VALUES (?, ?, ?, ?, ?)",
                             (mark["email_id"], mark["bill"], mark["mark"], mark["tasks"], mark["at"]))
            self.set_state(f"reopened:{action_id}", "", conn=conn)
            return row["id"]

    def bill_marks(self, email_ids: list[str]) -> dict[str, dict[str, dict[str, str]]]:
        """What was marked done or not a bill of emails that stay, by email, then by which of its bills."""
        out: dict[str, dict[str, dict[str, str]]] = {}
        with self.connect() as conn:
            for chunk in _chunks(list(dict.fromkeys(email_ids))):
                marks = ", ".join("?" for _ in chunk)
                for row in conn.execute(f"SELECT email_id, bill, mark, at FROM bill_marks WHERE email_id IN ({marks})", chunk):
                    out.setdefault(row["email_id"], {})[row["bill"]] = {"mark": row["mark"], "at": row["at"] or ""}
        return out

    def not_bills(self) -> frozenset[tuple[str, str, str]]:
        """What you marked not a bill: (email, bill, mark) of every mark on the emails with one, as a mark on one of its
        bills goes before one on the whole email."""
        with self.connect() as conn:
            return frozenset(tuple(row) for row in conn.execute(
                "SELECT email_id, bill, mark FROM bill_marks WHERE email_id IN (SELECT email_id FROM bill_marks WHERE mark = 'not_bill')"))

    def different_pairs(self) -> frozenset[tuple[str, str]]:
        """Every two emails you said bring another bill each (``different_bills``)."""
        with self.connect() as conn:
            return frozenset(tuple(row) for row in conn.execute("SELECT email_id, other_id FROM copy_answers WHERE answer = 'different'"))

    def all_statement_haves(self) -> frozenset[tuple[str, str]]:
        """Every invoice you said you have, by its vendor (``statement_haves``)."""
        with self.connect() as conn:
            return frozenset(tuple(row) for row in conn.execute("SELECT vendor, invoice FROM statement_have"))

    def marked_bill_of(self, action_id: str) -> tuple[str, str] | None:
        """The email and the bill a task was closed with in Bills to pay."""
        with self.connect() as conn:
            rows = conn.execute("SELECT b.email_id, b.bill, b.tasks FROM bill_marks b JOIN action_items a ON a.email_id = b.email_id WHERE a.id = ?",
                                (action_id,)).fetchall()
        return next(((row["email_id"], row["bill"]) for row in rows if action_id in _ids(row["tasks"])), None)

    def mark_done_with_email(self, email_id: str, bill: str, tasks: list[str]) -> None:
        """A bill that was done when its email was keeps that, with its time, and its tasks, once the email isn't done."""
        with self.connect() as conn:
            conn.execute("INSERT OR IGNORE INTO bill_marks (email_id, bill, mark, tasks, at) SELECT id, ?, 'done', ?, done_at FROM emails"
                         " WHERE id = ? AND COALESCE(done_at, '') != ''", (bill, json.dumps(tasks), email_id))

    def mark_bill(self, email_id: str, bill: str, mark: str, *, tasks: list[str], at: str = "") -> int:
        """Remember one bill of an email as done or not a bill, and close its own ``tasks``. ``at``: when it was marked,
        if before now (with its email). How many were open."""
        with self.transaction() as conn:
            closed = [
                task for task in tasks
                if conn.execute("UPDATE action_items SET status = 'done' WHERE id = ? AND email_id = ? AND status != 'done'", (task, email_id)).rowcount
            ]
            # Marked again (done, then not a bill): what the first closed is still what putting it back opens.
            before = conn.execute("SELECT tasks FROM bill_marks WHERE email_id = ? AND bill = ?", (email_id, bill)).fetchone()
            kept = list(dict.fromkeys([*(_ids(before["tasks"]) if before else []), *closed]))
            conn.execute(
                "INSERT OR REPLACE INTO bill_marks (email_id, bill, mark, tasks, at) VALUES (?, ?, ?, ?, ?)",
                (email_id, bill, mark, json.dumps(kept), at or datetime.now(timezone.utc).isoformat(timespec="microseconds")),
            )
        return len(closed)

    def unmark_bill(self, email_id: str, bill: str) -> int:
        """One bill of an email is to pay again: its mark goes, and the tasks closed with it are open again."""
        with self.transaction() as conn:
            row = conn.execute("SELECT tasks FROM bill_marks WHERE email_id = ? AND bill = ?", (email_id, bill)).fetchone()
            opened = 0
            for task in _ids(row["tasks"]) if row else []:
                opened += conn.execute("UPDATE action_items SET status = 'open' WHERE id = ? AND email_id = ? AND status = 'done'", (task, email_id)).rowcount
            conn.execute("DELETE FROM bill_marks WHERE email_id = ? AND bill = ?", (email_id, bill))
            self._quiet(conn, email_id)
        return opened

    @staticmethod
    def _quiet(conn: sqlite3.Connection, email_id: str) -> None:
        """The open tasks of an email that is put away until later are quiet with it."""
        conn.execute(
            "UPDATE action_items SET status = 'snoozed' WHERE email_id = ? AND status = 'open' AND EXISTS ("
            "SELECT 1 FROM emails e WHERE e.id = action_items.email_id AND COALESCE(e.later_until, '') != '')", (email_id,)
        )

    @staticmethod
    def _follow_numbers(conn: sqlite3.Connection, email: EmailRecord) -> None:
        """An email read again whose invoices go by other keys now (the same message saved again, this time with its files):
        what you said of invoice 3301, and the payment run it is in, are that of whichever has that number now."""
        tables = ("bill_marks", "pay_marks", "month_marks", "pay_run_bills")
        said = {row["bill"] for table in tables
                for row in conn.execute(f"SELECT bill FROM {table} WHERE email_id = ? AND bill LIKE '%#%'", (email.id,))}
        if not said:
            return
        from controller_inbox import invoices
        from controller_inbox.clock import parse_stamp

        found = invoices.of_email(email, (parse_stamp(email.received_at) or datetime.now(timezone.utc)).date())
        by_number: dict[str, list[str]] = {}
        for one in found:
            if number := invoice_key(one.number):
                by_number.setdefault(number, []).append(one.key)
        for old in said - {one.key for one in found}:
            if len(new := by_number.get(old.split("#", 1)[1], ())) == 1:
                for table in tables:  # one that has a mark of its own keeps it
                    conn.execute(f"UPDATE OR IGNORE {table} SET bill = ? WHERE email_id = ? AND bill = ?", (new[0], email.id, old))

    @staticmethod
    def _close_marked(conn: sqlite3.Connection, email_id: str) -> None:
        """An email read again: the task to enter a bill marked done or not a bill stays closed, also under the new
        title a new reading gives it. An email marked whole ("email": none of its files was read as an invoice then) is
        that for whichever are now."""
        for row in conn.execute("SELECT bill, tasks FROM bill_marks WHERE email_id = ?", (email_id,)).fetchall():
            closed = set(_ids(row["tasks"]))  # one of these that is open was opened again by the user
            again = [task["id"] for task in conn.execute(
                "SELECT id FROM action_items WHERE email_id = ? AND status != 'done' AND (bill = ? OR (? = 'email' AND bill != ''))",
                (email_id, row["bill"], row["bill"]),
            ) if task["id"] not in closed]
            if again:
                conn.executemany("UPDATE action_items SET status = 'done' WHERE id = ?", [(task,) for task in again])
                conn.execute("UPDATE bill_marks SET tasks = ? WHERE email_id = ? AND bill = ?", (json.dumps(_ids(row["tasks"]) + again), email_id, row["bill"]))

    # What was written about paying them (pay_word.py) ----------------------------------------------------------

    def pay_marks(self) -> list[dict[str, Any]]:
        """The holds and OKs the user set, the oldest first."""
        with self.connect() as conn:
            return [dict(row) for row in conn.execute("SELECT * FROM pay_marks ORDER BY n")]

    def add_pay_mark(self, email_id: str, bill: str, state: str, *, who: str = "", address: str = "", said_on: str = "", reason: str = "", note_id: str = "") -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO pay_marks (email_id, bill, state, who, address, said_on, reason, note_id, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (email_id, bill, state, who, address, said_on, reason, note_id, datetime.now(timezone.utc).isoformat(timespec="microseconds")),
            )

    def drop_pay_mark(self, bills: Iterable[tuple[str, str]]) -> bool:
        """Take back the last hold or OK set on any of these bills (an email's id and which of its bills)."""
        with self.transaction() as conn:
            rows = [row for email_id, bill in bills for row in conn.execute("SELECT n FROM pay_marks WHERE email_id = ? AND bill = ?", (email_id, bill))]
            if rows:
                conn.execute("DELETE FROM pay_marks WHERE n = ?", (max(row["n"] for row in rows),))
        return bool(rows)

    def drop_note_holds(self, note_id: str) -> bool:
        """Take back the holds a colleague's email put on each bill it may be about, where nothing was set since."""
        with self.transaction() as conn:
            dropped = conn.execute(
                "DELETE FROM pay_marks WHERE note_id = ? AND state = 'hold' AND n IN (SELECT MAX(n) FROM pay_marks GROUP BY email_id, bill)", (note_id,)
            )
        return dropped.rowcount > 0

    def company_signs(self) -> dict[str, Any]:
        """What says which company is the user's own (company.py): the mailboxes open in Outlook, the default one first,
        the domains the user trusts, and how many emails there are to go by."""
        from controller_inbox.outlook_sync import ACCOUNT_KEY, FOLDER_LIST_KEY

        with self.connect() as conn:
            account = self.get_state(ACCOUNT_KEY, conn=conn)
            folders = _loads(self.get_state(FOLDER_LIST_KEY, conn=conn), []) or []
            trusted = conn.execute("SELECT value FROM fraud_trust WHERE kind = 'domain' AND verdict = 'safe'").fetchall()
            emails = conn.execute("SELECT COUNT(*) FROM emails").fetchone()[0]
        return {"mailboxes": [account or "", *dict.fromkeys(row.get("mailbox") or "" for row in folders)], "trusted": [row["value"] for row in trusted], "emails": emails}

    def recipient_domains(self, *, limit: int = 5000) -> tuple[list[tuple[str, int]], int, dict[str, dict[str, int]]]:
        """The domains the latest mail is addressed to, the most frequent first, each counted once an email; how many of
        those emails say whom they went to; and, for each domain, how many went to it alone from each other domain."""
        with self.connect() as conn:
            rows = conn.execute("SELECT threading, sender_email FROM emails WHERE COALESCE(threading, '') LIKE '%\"to\"%' ORDER BY received_at DESC LIMIT ?", (limit,)).fetchall()
        counted: Counter[str] = Counter()
        alone: dict[str, dict[str, int]] = {}
        for row in rows:
            to = (_loads(row["threading"], {}) or {}).get("to") or []
            domains = {str(address).rpartition("@")[2].strip().lower() for address in to} - {""}
            counted.update(domains)
            sender = (row["sender_email"] or "").rpartition("@")[2].strip().lower()
            if len(domains) == 1 and sender and sender not in domains:
                [domain] = domains
                theirs = alone.setdefault(domain, {})
                theirs[sender] = theirs.get(sender, 0) + 1
        return counted.most_common(), len(rows), alone

    def mail_from_domain(self, domain: str, since: str, limit: int) -> list[dict[str, Any]]:
        """The latest emails from a domain received since then, without their files: what was written, and by whom. Not
        mail held as possible payment fraud."""
        with self.connect() as conn:
            rows = conn.execute(
                f"""SELECT id, subject, sender_name, sender_email, reply_to, received_at, created_at, body_text, flags FROM emails
                    WHERE lower(substr(sender_email, instr(sender_email, '@') + 1)) = ? AND received_at >= ? AND NOT {_HELD_SQL} ORDER BY received_at DESC, rowid LIMIT ?""",
                (domain, since, limit),
            ).fetchall()
        texts = ("subject", "sender_name", "sender_email", "reply_to", "received_at", "created_at", "body_text")
        return [{**{key: row[key] or "" for key in texts}, "id": row["id"], "flags": _loads(row["flags"], []) or []} for row in rows]

    def credit_memo_ids(self, since: str) -> list[str]:
        """The emails that bring a credit memo, alone or beside an invoice, received since then and not held as possible
        payment fraud."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM emails WHERE (category = 'credit_memo' OR (category = 'ap_invoice' AND id IN (SELECT email_id FROM attachments WHERE document_type = 'credit_memo')))"
                f" AND received_at >= ? AND NOT {_HELD_SQL} ORDER BY received_at DESC LIMIT 300", (since,)).fetchall()
        return [row["id"] for row in rows]

    def named_invoices(self) -> list[tuple[str, list[str]]]:
        """The emails that name invoice numbers, marked done or not, each with those numbers."""
        with self.connect() as conn:
            rows = conn.execute("SELECT id, extracted FROM emails WHERE extracted LIKE '%\"invoice_numbers\": [\"%'").fetchall()
        return [(row["id"], [str(number) for number in (_loads(row["extracted"], {}) or {}).get("invoice_numbers") or []]) for row in rows]

    def counts(self) -> dict[str, int]:
        return dict(self._until_changed(_counted, ("counts",), self._counts))

    def _counts(self) -> dict[str, int]:
        # One pass over the emails; each sum counts what a COUNT(*) ... WHERE <condition> would.
        def n(condition: str) -> str:
            return f"COALESCE(SUM(CASE WHEN {condition} THEN 1 ELSE 0 END), 0)"

        with self.connect() as conn:
            row = conn.execute(
                f"""
                SELECT COUNT(*) AS emails,
                    {n("importance IN ('critical','high')")} AS high_importance,
                    {n(_HELD_SQL)} AS fraud_alerts,
                    {n("folder = 'important' AND " + _TO_DO_SQL)} AS important,
                    {n("folder = 'informational' AND " + _TO_DO_SQL)} AS informational,
                    {n("folder = 'reference' AND " + _TO_DO_SQL)} AS reference,
                    {n("model_status = 'script_draft' AND NOT " + _HELD_SQL)} AS waiting_on_bionic,
                    {n("model_status = 'bionic'")} AS read_by_bionic,
                    {n("COALESCE(later_until, '') != ''")} AS later,
                    (SELECT COUNT(*) FROM action_items WHERE status = 'open') AS open_actions,
                    (SELECT COUNT(*) FROM attachments) AS attachments
                FROM emails
                """
            ).fetchone()
        return {
            key: row[key]
            for key in (
                "emails", "high_importance", "open_actions", "attachments", "fraud_alerts", "important",
                "informational", "reference", "later", "waiting_on_bionic", "read_by_bionic",
            )
        }

    def ap_invoice_ids(self, *, unconfirmed: bool = False) -> list[str]:
        """Emails to enter in AP (``_BRINGS_INVOICE``), and any that were coded before. ``unconfirmed``
        leaves out those whose coding the user confirmed."""
        skip = " AND id NOT IN (SELECT email_id FROM cost_codings WHERE status = 'confirmed')" if unconfirmed else ""
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT id FROM emails WHERE {_BRINGS_INVOICE} {skip}
                UNION SELECT email_id FROM cost_codings{" WHERE status != 'confirmed'" if unconfirmed else ""}
                """
            ).fetchall()
        return [row[0] for row in rows]

    def bringing_invoices(self, email_ids: list[str]) -> set[str]:
        """Which of these emails are to enter in AP (``_BRINGS_INVOICE``)."""
        found: set[str] = set()
        with self.connect() as conn:
            for chunk in _chunks(list(dict.fromkeys(email_ids))):
                marks = ", ".join("?" for _ in chunk)
                found |= {row[0] for row in conn.execute(f"SELECT id FROM emails WHERE id IN ({marks}) AND {_BRINGS_INVOICE}", chunk)}
        return found

    def bills_without_file(self, domains: Iterable[str]) -> list[str]:
        """The emails from these domains filed as an invoice to pay that bring no invoice file."""
        domains = sorted(domains)
        with self.connect() as conn:
            rows = conn.execute(
                f"""SELECT e.id FROM emails e WHERE lower(substr(e.sender_email, instr(e.sender_email, '@') + 1)) IN ({', '.join('?' * len(domains))})
                    AND e.category = 'ap_invoice' AND NOT EXISTS (SELECT 1 FROM attachments a WHERE a.email_id = e.id AND a.document_type = 'ap_invoice') ORDER BY e.rowid""", domains).fetchall()
        return [row[0] for row in rows]

    def texts_speaking_of(self, email_ids: list[str], words: Collection[str]) -> Iterator[tuple[str, str]]:
        """(when it came, the text) of each body or file of these emails that has one of these words."""
        like = [f"%{word.replace('~', '~~').replace('%', '~%').replace('_', '~_')}%" for word in words]
        body = " OR ".join("e.body_text LIKE ? ESCAPE '~'" for _ in like)
        files = " OR ".join("a.extracted_text LIKE ? ESCAPE '~'" for _ in like)
        for start in range(0, len(email_ids), 500):
            ids = email_ids[start : start + 500]
            marks = ",".join("?" * len(ids))
            with self.connect() as conn:
                rows = conn.execute(f"SELECT e.received_at, e.body_text FROM emails e WHERE e.id IN ({marks}) AND ({body})", [*ids, *like]).fetchall()
                rows += conn.execute(f"SELECT e.received_at, a.extracted_text FROM attachments a JOIN emails e ON e.id = a.email_id WHERE a.email_id IN ({marks}) AND ({files})", [*ids, *like]).fetchall()
            yield from ((row[0], row[1]) for row in rows)

    def emails_speaking_of(self, words: Collection[str], *, subject: bool = False) -> list[tuple[str, str]]:
        """(id, subject and body) of the emails whose body has one of these words; with ``subject``, or whose subject has."""
        columns = ("body_text", "subject") if subject else ("body_text",)
        like = " OR ".join(f"{column} LIKE ?" for column in columns for _ in words)
        with self.connect() as conn:
            rows = conn.execute(f"SELECT id, subject, body_text FROM emails WHERE {like}", [f"%{word}%" for _ in columns for word in words]).fetchall()
        return [(row[0], f"{row[1] or ''}\n{row[2] or ''}") for row in rows]

    def unpaid_invoice_ids(self) -> list[str]:
        """Emails to enter in AP (``_BRINGS_INVOICE``), not marked done, newest first (bills.py)."""
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT id FROM emails WHERE COALESCE(done_at, '') = '' AND {_BRINGS_INVOICE}
                ORDER BY received_at DESC
                """
            ).fetchall()
        return [row[0] for row in rows]

    # The month's end (month_end.py) -----------------------------------------------------------------------------

    def invoice_ids_between(self, first: str, last: str) -> list[str]:
        """Emails to enter in AP (``_BRINGS_INVOICE``) that came from the day ``first`` to ``last``, marked done or not."""
        with self.connect() as conn:
            return [row[0] for row in conn.execute(f"SELECT id FROM emails WHERE received_at >= ? AND received_at < ? AND {_BRINGS_INVOICE} ORDER BY received_at, id", (first, last))]

    def mail_between(self, first: str, last: str) -> list[sqlite3.Row]:
        """The mail that came from the day ``first`` to ``last`` and isn't held: who sent it, the start of its text, whether it
        is a statement, which of its files couldn't be read, and which was read but not as anything known."""
        sent = " OR ".join(f"lower(a.filename) LIKE '%.{kind}'" for kind in _MAY_BE_A_BILL)
        notes = ("extraction error:", "CloseDesk can''t read", "CloseDesk didn''t open", "This file is password", "This PDF is password", "This PDF looks scanned", "This PDF unpacks")
        noted = " OR ".join(f"ltrim(a.extracted_text) LIKE '[{note}%'" for note in notes)
        empty = f"(trim(COALESCE(a.extracted_text, '')) = '' OR {noted})"
        with self.connect() as conn:
            return conn.execute(
                f"""SELECT id, subject, sender_name, sender_email, reply_to, received_at, threading, substr(body_text, 1, 4000) AS body,
                    category = 'vendor_statement' OR EXISTS (SELECT 1 FROM attachments a WHERE a.email_id = emails.id AND a.document_type = 'vendor_statement') AS statement,
                    (SELECT a.filename FROM attachments a WHERE a.email_id = emails.id AND {empty} AND ({sent}) LIMIT 1) AS unread,
                    (SELECT a.filename FROM attachments a WHERE a.email_id = emails.id AND NOT {empty} AND a.document_type IN ('other', 'image_scan', 'spreadsheet', 'mixed') AND ({sent}) LIMIT 1) AS unknown
                    FROM emails WHERE received_at >= ? AND received_at < ? AND NOT {_HELD_SQL} ORDER BY received_at, id""", (first, last)).fetchall()

    def asked_between(self, first: str, last: str) -> list[ActionItem]:
        """The tasks not done that say what an email asks of you (its own words, a reply, an approval, an expense report), of the mail that came
        from the day ``first`` to ``last``, the first to come first and each email's by their day, then as they were read:
        a task's id is made up anew each time, so it can't say the order."""
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT a.* FROM action_items a JOIN emails e ON e.id = a.email_id
                   WHERE e.received_at >= ? AND e.received_at < ? AND a.status != 'done' AND a.source IN ('body', 'reply', 'approval', 'expense', 'list')
                   ORDER BY e.received_at, e.id, a.due_date IS NULL, a.due_date, a.rowid""", (first, last))
            return [_action_from_row(row) for row in rows]

    def month_marks(self, month: str) -> list[dict[str, Any]]:
        """What was ticked or noted for one month ("2026-11")."""
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM month_marks WHERE month = ? ORDER BY ticked_at, email_id, bill", (month,)).fetchall()
        return [{**dict(row), "said": _loads(row["said"], {}) or {}} for row in rows]

    def set_month_mark(self, month: str, kind: str, email_id: str, bill: str, *, ticked_at: str, note: str, said: dict[str, Any]) -> None:
        """Keep a tick and a note; with neither, there is nothing to keep."""
        with self.connect() as conn:
            if ticked_at or note:
                conn.execute("INSERT OR REPLACE INTO month_marks (month, kind, email_id, bill, ticked_at, note, said) VALUES (?, ?, ?, ?, ?, ?, ?)",
                             (month, kind, email_id, bill, ticked_at, note, _dumps(said)))
            else:
                conn.execute("DELETE FROM month_marks WHERE month = ? AND kind = ? AND email_id = ? AND bill = ?", (month, kind, email_id, bill))

    def done_bills_since(self, since: str, limit: int) -> list[tuple[str, str]]:
        """The emails to enter in AP marked done since then (a time in UTC), the last first, with when. None held as
        possible payment fraud, and none closed as another copy."""
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT id, done_at FROM emails WHERE COALESCE(done_at, '') >= ? AND {_BRINGS_INVOICE} AND NOT {_HELD_SQL} AND NOT ({_CLOSED_COPY})"
                " ORDER BY done_at DESC, received_at DESC LIMIT ?", (since, limit)
            ).fetchall()
        return [(row[0], row[1]) for row in rows]

    # Payment runs (pay_run.py) ---------------------------------------------------------------------------------

    def pay_runs(self, state: str = "") -> list[dict[str, Any]]:
        """The payment runs, the newest first, each with its ``bills`` in their order; only those in one ``state``."""
        with self.connect() as conn:
            runs = {row["n"]: {**dict(row), "bills": []} for row in conn.execute("SELECT * FROM pay_runs WHERE ? IN ('', state) ORDER BY n DESC", (state,))}
            for row in conn.execute("SELECT * FROM pay_run_bills ORDER BY run, place, email_id, bill"):
                if row["run"] in runs:
                    runs[row["run"]]["bills"].append({**dict(row), "said": _loads(row["said"], {}) or {}})
        return list(runs.values())

    def pay_run(self, n: int) -> dict[str, Any] | None:
        return next((run for run in self.pay_runs() if run["n"] == n), None)

    def save_pay_run(self, n: int | None, bills: list[tuple[str, str, dict[str, Any]]], *, made_on: str) -> tuple[int | None, tuple[str, str] | None]:
        """Keep the bills (email, which, as it is now) of a new run, or in place of those of the open run ``n``. The run's
        number; None when ``n`` isn't open any more, or, with the bill, when one of them is in another open run."""
        stamp = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        with self.transaction() as conn:
            taken = self._in_open_run(conn, [(email_id, bill) for email_id, bill, _said in bills], n or 0)
            if taken:
                return None, taken
            if n is None:
                n = conn.execute("INSERT INTO pay_runs (state, made_at, made_on, changed_at) VALUES ('open', ?, ?, ?)", (stamp, made_on, stamp)).lastrowid
            elif not conn.execute("UPDATE pay_runs SET changed_at = ? WHERE n = ? AND state = 'open'", (stamp, n)).rowcount:
                return None, None
            conn.execute("DELETE FROM pay_run_bills WHERE run = ?", (n,))
            conn.executemany("INSERT INTO pay_run_bills (run, email_id, bill, place, said) VALUES (?, ?, ?, ?, ?)",
                             [(n, email_id, bill, place, _dumps(said)) for place, (email_id, bill, said) in enumerate(bills)])
        return n, None

    @staticmethod
    def _in_open_run(conn: sqlite3.Connection, bills: list[tuple[str, str]], n: int) -> tuple[str, str] | None:
        """The first of these bills that is in an open run other than ``n``."""
        there = {(row["email_id"], row["bill"]) for row in conn.execute(
            "SELECT b.email_id, b.bill FROM pay_run_bills b JOIN pay_runs r ON r.n = b.run WHERE r.state = 'open' AND r.n != ?", (n,))}
        return next((one for one in bills if one in there), None)

    def move_pay_run(self, n: int, was: str, state: str, *, paid_on: str = "") -> tuple[bool, tuple[str, str] | None]:
        """Take a run from one state to another, in one step, so two windows can't both do it. Whether it was in ``was``;
        with a bill when it can't be open again, as that one is in another open run."""
        with self.transaction() as conn:
            if state == "open":
                mine = [(row["email_id"], row["bill"]) for row in conn.execute("SELECT email_id, bill FROM pay_run_bills WHERE run = ?", (n,))]
                if taken := self._in_open_run(conn, mine, n):
                    return False, taken
            moved = conn.execute("UPDATE pay_runs SET state = ?, paid_on = ?, changed_at = ? WHERE n = ? AND state = ?",
                                 (state, paid_on, datetime.now(timezone.utc).isoformat(timespec="microseconds"), n, was)).rowcount
        return bool(moved), None

    def set_run_marks(self, n: int, marks: dict[tuple[str, str], tuple[str, str, dict[str, Any]]]) -> None:
        """What marking a run paid did with each bill (its email, which): the mark's stamp, or why it was left out, and
        the bill as it is kept."""
        with self.connect() as conn:
            conn.executemany("UPDATE pay_run_bills SET marked = ?, left_out = ?, said = ? WHERE run = ? AND email_id = ? AND bill = ?",
                             [(marked, why, _dumps(said), n, email_id, bill) for (email_id, bill), (marked, why, said) in marks.items()])

    def settle_run_mark(self, n: int, email_id: str, bill: str, marked: str) -> None:
        """What became of a bill whose marking was cut short ("?"), unless that was noted meanwhile."""
        with self.connect() as conn:
            conn.execute("UPDATE pay_run_bills SET marked = ? WHERE run = ? AND email_id = ? AND bill = ? AND marked = '?'", (marked, n, email_id, bill))

    def done_bill_senders(self) -> list[tuple[str, str]]:
        """The emails to enter in AP that are marked done, and who each came from, newest first."""
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT id, sender_email FROM emails WHERE COALESCE(done_at, '') <> '' AND {_BRINGS_INVOICE} ORDER BY received_at DESC LIMIT 2000"
            ).fetchall()
        return [(row[0], row[1] or "") for row in rows]

    def pay_app_emails(self, *, limit: int = 2000) -> list[str]:
        """The emails with a file read as a pay application (payapp.py), newest first."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT emails.id, emails.received_at FROM attachments a JOIN emails ON emails.id = a.email_id "
                """WHERE a.document_type = 'ap_invoice' AND a.extracted_fields LIKE '%"pay_app": {"%' ORDER BY emails.received_at DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        return [row[0] for row in rows]

    def amounts_read(self) -> list[dict[str, Any]]:
        """Every email with an amount read from it, newest first: its id, kind, amount, currency and invoice number, and
        whether it is done or held as possible payment fraud. For a question about amounts ("bills over $5,000")."""
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT id, category, received_at, extracted, COALESCE(done_at, '') != '' AS done, {_HELD_SQL} AS held FROM emails
                WHERE COALESCE(extracted, '') LIKE '%"amounts": [%' ORDER BY received_at DESC
                """
            ).fetchall()
        found = []
        for row in rows:
            fields = ExtractedFields.from_dict(_loads(row["extracted"], {}))
            if (amount := fields.primary_amount) is not None:
                found.append({"id": row["id"], "category": row["category"], "received_at": row["received_at"], "amount": amount,
                              "currency": fields.currency_of(amount), "invoice": fields.primary_invoice or "", "done": bool(row["done"]), "held": bool(row["held"])})
        return found

    def read_currencies(self, *, batch: int = 500) -> int:
        """Mail stored before an amount's currency was kept or known (``ExtractedFields.currencies``) gets it from the text it
        was read from, ``batch`` at a time, oldest first; resumes where the last call stopped. Returns how many were
        looked at. Mail held as possible fraud too: its amounts are shown, and nothing else of it is touched."""
        from controller_inbox.extract import currencies_in

        with self.transaction() as conn:
            after = int((conn.execute("SELECT value FROM sync_state WHERE key = 'currencies_rowid_2'").fetchone() or ["0"])[0] or 0)
            rows = conn.execute("SELECT rowid, id FROM emails WHERE rowid > ? ORDER BY rowid LIMIT ?", (after, batch)).fetchall()
            if not rows:
                return 0
            for record in self.get_emails([row[1] for row in rows], conn=conn).values():
                found: dict[str, str] = {}
                for att in record.attachments:
                    if att.extracted_fields.amounts and (marks := currencies_in(f"{att.filename}\n{att.extracted_text}")):
                        found = {**marks, **found}
                        att.extracted_fields.currencies = {**att.extracted_fields.currencies, **marks}
                        conn.execute("UPDATE attachments SET extracted_fields = ? WHERE id = ?", (_dumps(att.extracted_fields.to_dict()), att.id))
                if record.extracted.amounts:
                    found = {**found, **currencies_in(f"{record.subject}\n{record.body_text}")}
                    if found:
                        record.extracted.currencies = {**record.extracted.currencies, **found}
                        conn.execute("UPDATE emails SET extracted = ? WHERE id = ?", (_dumps(record.extracted.to_dict()), record.id))
            conn.execute("INSERT OR REPLACE INTO sync_state(key, value) VALUES ('currencies_rowid_2', ?)", (str(rows[-1][0]),))
        return len(rows)

    def cost_coding(self, email_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM cost_codings WHERE email_id = ?", (email_id,)).fetchone()
        return _coding_from_row(row) if row else None

    def cost_codings_for(self, email_ids: list[str]) -> dict[str, dict[str, Any]]:
        """The codings of these emails, by email id (``cost_coding`` for each, in one go)."""
        ids = list(dict.fromkeys(email_ids))
        out: dict[str, dict[str, Any]] = {}
        with self.connect() as conn:
            for chunk in _chunks(ids):
                marks = ", ".join("?" for _ in chunk)
                for row in conn.execute(f"SELECT * FROM cost_codings WHERE email_id IN ({marks})", chunk).fetchall():
                    out[row["email_id"]] = _coding_from_row(row)
        return out

    def save_cost_coding(
        self,
        email_id: str,
        *,
        status: str,
        codes: list[dict],
        others: list[dict] | None = None,
        unlisted: list[str] | None = None,
        signature: str = "",
        decided_at: str = "",
        vendor: dict | None = None,
    ) -> None:
        self.save_cost_codings([
            dict(email_id=email_id, status=status, codes=codes, others=others, unlisted=unlisted, signature=signature, decided_at=decided_at, vendor=vendor)
        ])

    def save_cost_codings(self, codings: list[dict]) -> list[str]:
        """Several at once (``save_cost_coding``'s fields). A suggestion never replaces codes that are confirmed, also
        not ones confirmed while it was worked out; an email deleted meanwhile gets none, and nor does one that isn't
        filed any more as it was when it was read for this (``read_as``, ``EmailRecord.read_as``): it may be held by now.
        The emails whose codes weren't saved."""
        if not codings:
            return []
        left = []
        with self.transaction() as conn:
            for row in codings:
                if row.get("read_as") and _filed_now(conn, row["email_id"]) != row["read_as"]:
                    left.append(row["email_id"])
                    continue
                saved = conn.execute(
                    """
                    INSERT INTO cost_codings(email_id, status, codes, others, unlisted, signature, decided_at, checked_at, vendor, sender_email)
                    SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?, lower(trim(COALESCE(sender_email, ''))) FROM emails WHERE id = ?
                    ON CONFLICT(email_id) DO UPDATE SET status=excluded.status, codes=excluded.codes,
                        others=excluded.others, unlisted=excluded.unlisted, signature=excluded.signature,
                        decided_at=excluded.decided_at, checked_at=excluded.checked_at, vendor=excluded.vendor,
                        sender_email=excluded.sender_email
                    -- Confirmed while a suggestion was being worked out: your word stays.
                    WHERE cost_codings.status != 'confirmed' OR excluded.status = 'confirmed'
                    """,
                    (
                        row["email_id"], row["status"], _dumps(row["codes"]), _dumps(row.get("others") or []), _dumps(row.get("unlisted") or []),
                        row.get("signature") or "", row.get("decided_at") or "", _now(), _dumps(row["vendor"]) if row.get("vendor") else "", row["email_id"],
                    ),
                ).rowcount
                if not saved:
                    left.append(row["email_id"])
        return left

    def delete_cost_coding(self, email_id: str) -> None:
        """Take a suggestion away; a coding the user confirmed stays."""
        with self.connect() as conn:
            conn.execute("DELETE FROM cost_codings WHERE email_id = ? AND status != 'confirmed'", (email_id,))

    def cost_codings(self, *, status: str | None = None, q: str | None = None, limit: int = 300, offset: int = 0) -> list[dict[str, Any]]:
        """AP invoices with their coding, newest first, joined with what the page shows of the email: up to ``limit``
        of them after the first ``offset`` (``count_cost_codings`` says how many there are)."""
        where, params = self._coding_where(status, q)
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT c.*, e.subject, e.sender_name, e.sender_email, e.received_at, e.extracted
                FROM cost_codings c JOIN emails e ON e.id = c.email_id
                WHERE {where} ORDER BY e.received_at DESC, c.email_id LIMIT ? OFFSET ?
                """,
                [*params, limit, offset],
            ).fetchall()
        out = []
        for row in rows:
            item = _coding_from_row(row)
            item.update(
                subject=row["subject"],
                sender_name=row["sender_name"] or "",
                sender_email=row["sender_email"] or "",
                received_at=row["received_at"],
                extracted=ExtractedFields.from_dict(_loads(row["extracted"], {})),
            )
            out.append(item)
        return out

    def count_cost_codings(self, *, status: str | None = None, q: str | None = None) -> int:
        where, params = self._coding_where(status, q)
        with self.connect() as conn:
            return conn.execute(f"SELECT COUNT(*) FROM cost_codings c JOIN emails e ON e.id = c.email_id WHERE {where}", params).fetchone()[0]

    def _coding_where(self, status: str | None, q: str | None) -> tuple[str, list[Any]]:
        clauses, params = ["1=1"], []
        if status in ("review", "suggested", "unmatched"):
            clauses.append(_TO_CODE_SQL)  # one marked done is under "all" only
        if status == "review":
            clauses.append("c.status != 'confirmed'")
        elif status:
            clauses.append("c.status = ?")
            params.append(status)
        for word in self._words_asked(q, "cost_codings c JOIN emails e ON e.id = c.email_id", _MATCH_CODING):
            like = _contains(word).replace(" ", "_")
            clauses.append(_MATCH_CODING)
            params.extend([like] * 5)
        return " AND ".join(clauses), params

    def coding_counts(self) -> dict[str, int]:
        """How many invoices each list of AP coding has (``cost_codings``)."""
        return dict(self._until_changed(_counted, ("coding_counts",), self._coding_counts))

    def _coding_counts(self) -> dict[str, int]:
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT c.status, COUNT(*) AS n, SUM(CASE WHEN {_TO_CODE_SQL} THEN 1 ELSE 0 END) AS waiting
                FROM cost_codings c JOIN emails e ON e.id = c.email_id GROUP BY c.status
                """
            ).fetchall()
        found = {row["status"]: row for row in rows}
        counts = {status: found[status]["waiting"] if status in found else 0 for status in ("suggested", "unmatched")}
        counts["confirmed"] = found["confirmed"]["n"] if "confirmed" in found else 0
        counts["review"] = counts["suggested"] + counts["unmatched"]
        counts["all"] = sum(row["n"] for row in rows)
        return counts

    def confirmed_codes(self, sender_email: str, *, limit: int = 60) -> list[tuple[str, list[dict], dict]]:
        """The codes confirmed for the invoices from this address, the last confirmed first: the email, its codes, and
        whose invoice it was when they were confirmed. Also those of an email deleted in Outlook since."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT email_id, codes, vendor FROM cost_codings WHERE status = 'confirmed' AND sender_email = ? ORDER BY decided_at DESC LIMIT ?",
                (sender_email.strip().lower(), limit),
            ).fetchall()
        return [(row["email_id"], _loads(row["codes"], []), _loads(row["vendor"], {})) for row in rows]

    def attachment_type_counts(self) -> dict[str, int]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT document_type, COUNT(*) AS n FROM attachments GROUP BY document_type ORDER BY n DESC"
            ).fetchall()
        return {row["document_type"]: row["n"] for row in rows}

    def save_digest(self, period_date: str, generated_at: str, markdown: str, html: str, payload: dict) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO digests (period_date, generated_at, markdown, html, payload)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(period_date) DO UPDATE SET
                    generated_at=excluded.generated_at,
                    markdown=excluded.markdown,
                    html=excluded.html,
                    payload=excluded.payload
                """,
                (period_date, generated_at, markdown, html, _dumps(payload)),
            )

    def get_digest(self, period_date: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM digests WHERE period_date = ?",
                (period_date,),
            ).fetchone()
        return dict(row) if row else None

    def latest_digest(self) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM digests ORDER BY period_date DESC LIMIT 1"
            ).fetchone()
        return dict(row) if row else None

    def digests_beside(self, period_date: str) -> tuple[str, str]:
        """The days of the saved digests just before and just after this one, however old it is ("" for none)."""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT (SELECT MAX(period_date) FROM digests WHERE period_date < ?),"
                " (SELECT MIN(period_date) FROM digests WHERE period_date > ?)",
                (period_date, period_date),
            ).fetchone()
        return row[0] or "", row[1] or ""

    def digest_count(self) -> int:
        with self.connect() as conn:
            return conn.execute("SELECT COUNT(*) FROM digests").fetchone()[0]

    def list_digests(self, limit: int = 90, offset: int = 0) -> list[dict[str, Any]]:
        """Saved digests, newest first, without the rendered bodies."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT period_date, generated_at, payload FROM digests ORDER BY period_date DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        out = []
        for row in rows:
            payload = _loads(row["payload"], {})
            out.append(
                {
                    "period_date": row["period_date"],
                    "generated_at": row["generated_at"],
                    "headline": payload.get("headline", ""),
                    "kpis": payload.get("kpis", {}),
                    "window": payload.get("window", {}),
                }
            )
        return out

    def real_mail_count(self) -> int:
        """Messages that did not come from the built-in sample mailbox."""
        with self.connect() as conn:
            return conn.execute(
                "SELECT COUNT(*) AS n FROM emails WHERE COALESCE(source, '') != 'demo'"
            ).fetchone()["n"]

    def only_sample(self) -> bool:
        """Whether only the built-in sample mailbox is loaded: there is mail, and none of it is real
        (``counts()["emails"] and not real_mail_count()``, in one query)."""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT EXISTS (SELECT 1 FROM emails) AS mail,"
                " EXISTS (SELECT 1 FROM emails WHERE COALESCE(source, '') != 'demo') AS real"
            ).fetchone()
        return bool(row["mail"]) and not row["real"]

    def email_with_message_id(self, message_id: str, source: str) -> str | None:
        """The id of the email from ``source`` with this Internet message ID, or None."""
        if not message_id:
            return None
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id FROM emails WHERE internet_message_id = ? AND source = ? LIMIT 1", (message_id, source)
            ).fetchone()
        return row["id"] if row else None

    def emails_with_message_id(self, message_id: str, source: str, *, limit: int = 50) -> list[str]:
        """The ids of the emails from ``source`` with this Internet message ID (a copier gives every scan one), the
        first stored first, at most ``limit``."""
        if not message_id:
            return []
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM emails WHERE internet_message_id = ? AND source = ? ORDER BY rowid LIMIT ?",
                (message_id, source, limit),
            ).fetchall()
        return [row["id"] for row in rows]

    def sample_files(self) -> dict[str, list[tuple[str, str]]]:
        """The sample's emails, each with the name and fingerprint of every file it came with."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT e.id, a.filename, a.sha256 FROM emails e LEFT JOIN attachments a ON a.email_id = e.id WHERE e.source = 'demo'"
            ).fetchall()
        sample: dict[str, list[tuple[str, str]]] = {}
        for row in rows:
            files = sample.setdefault(row["id"], [])
            if row["filename"]:
                files.append((row["filename"], row["sha256"] or ""))
        return sample

    def clear_sample(self) -> int:
        """Remove the sample mailbox (and its digests) so real mail starts on a clean board."""
        sample = "SELECT id FROM emails WHERE source = 'demo'"
        with self.connect() as conn:
            removed = conn.execute("SELECT COUNT(*) AS n FROM emails WHERE source = 'demo'").fetchone()["n"]
            if not removed:
                return 0
            _delete_email_rows(conn, sample)
            conn.execute("DELETE FROM month_marks WHERE email_id IN (SELECT id FROM emails WHERE source = 'demo')")
            conn.execute("DELETE FROM pay_run_bills WHERE email_id IN (SELECT id FROM emails WHERE source = 'demo')")
            conn.execute("DELETE FROM pay_runs WHERE n NOT IN (SELECT run FROM pay_run_bills)")
            conn.execute("DELETE FROM emails WHERE source = 'demo'")
            conn.execute("DELETE FROM meetings WHERE source = 'demo'")
            if not conn.execute("SELECT COUNT(*) AS n FROM emails").fetchone()["n"]:
                conn.execute("DELETE FROM digests")
        return removed

    def delete_emails(self, email_ids: list[str], *, conn: sqlite3.Connection | None = None) -> int:
        """Remove these emails and what was worked out from them (an email deleted in Outlook). Kept: what the user
        taught on them, which stays learned for the sender's next one (``HISTORY_TABLES``, and the cost codes they
        confirmed), and the fraud log (the record of what was flagged)."""
        ids = [str(email_id) for email_id in email_ids if email_id]
        if not ids:
            return 0
        marks = ", ".join("?" for _ in ids)
        with self._use(conn) as conn:
            # A held email's invitation keeps only which meetings it named, and those stay after it goes: Outlook keeps
            # its tentative copy of a scam invitation, which is hidden by them (``_shown_meetings``).
            held = [
                row["id"]
                for row in conn.execute(
                    f"SELECT id, 'invite' AS source, flags AS email_flags, category AS email_category FROM emails WHERE id IN ({marks})", ids
                )
                if _held_invite(row)
            ]
            for email_id in held:
                self.hold_invites(email_id, conn=conn)
                _keep_held(conn, email_id)
            conn.execute(f"DELETE FROM cost_codings WHERE email_id IN ({marks}) AND status != 'confirmed'", ids)
            conn.execute(f"INSERT OR IGNORE INTO requests_gone (email_id) SELECT DISTINCT email_id FROM meetings WHERE source = 'invite' AND email_id IN ({marks})", ids)
            self._remember_which(ids, conn=conn)
            _delete_email_rows(conn, marks, ids, keep=HISTORY_TABLES | {"cost_codings", "other_readings"})
            conn.executemany("DELETE FROM other_readings WHERE email_id = ?", [(email_id,) for email_id in ids if email_id not in held])
            return conn.execute(f"DELETE FROM emails WHERE id IN ({marks})", ids).rowcount

    def _remember_which(self, email_ids: list[str], *, conn: sqlite3.Connection) -> None:
        """Which message a deleted email was, where something you did is kept under its id: another message with the
        same Message-ID mustn't get it (``mail_identity.find_existing``). Of its subject only a fingerprint is kept."""
        from controller_inbox.mail_identity import subject_key, untagged

        for email_id in email_ids:
            row = conn.execute("SELECT subject, sender_email, received_at FROM emails WHERE id = ?", (email_id,)).fetchone()
            kept = (
                self.get_state(f"dealt:{email_id}", conn=conn)
                or conn.execute("SELECT 1 FROM cost_codings WHERE email_id = ?", (email_id,)).fetchone()
                or conn.execute("SELECT 1 FROM corrections WHERE email_id = ?", (email_id,)).fetchone()
                or conn.execute("SELECT 1 FROM pay_run_bills WHERE email_id = ?", (email_id,)).fetchone()
            )
            if row and kept:
                was = {"subject": subject_key(untagged(row["subject"])), "sender": row["sender_email"] or "", "sent": row["received_at"]}
                self.set_state(f"was:{email_id}", json.dumps(was), conn=conn)

    def which_was(self, email_id: str) -> dict | None:
        """Which message the deleted email with this id was (``_remember_which``); None when nothing says."""
        return _loads(self.get_state(f"was:{email_id}"), None)

    def remember_dealt(self, email_id: str, *, conn: sqlite3.Connection) -> None:
        """Before an email deleted in Outlook is removed: what you did with it, for when it is put back
        (``restore_dealt``). Nothing of what it says is kept, only that it was done, which tasks were ticked, what you said
        about paying its bills (a hold, an OK) and whether it is the same bill as another."""
        row = conn.execute("SELECT done_at, done_tasks, done_later, extracted FROM emails WHERE id = ?", (email_id,)).fetchone()
        # By title, and by place among those with the same one: a task read again has another id.
        ticked = [task["title"] for task in conn.execute("SELECT title FROM action_items WHERE email_id = ? AND status = 'done'", (email_id,))]
        marks = [dict(mark) for mark in conn.execute("SELECT * FROM bill_marks WHERE email_id = ?", (email_id,))]
        paying = [dict(mark) for mark in conn.execute("SELECT * FROM pay_marks WHERE email_id = ? ORDER BY n", (email_id,))]
        answers = [dict(one) for one in conn.execute("SELECT * FROM copy_answers WHERE email_id = ? OR other_id = ?", (email_id, email_id))]
        if row and (row["done_at"] or ticked or marks or paying or answers):
            self.set_state(f"dealt:{email_id}", json.dumps({"email": {name: row[name] for name in ("done_at", "done_tasks", "done_later")}, "several": _loads(row["extracted"], {}).get("several") or 0, "ticked": ticked, "marks": marks, "paying": paying, "answers": answers}), conn=conn)

    def restore_dealt(self, email_id: str) -> None:
        """An email that is back after it was deleted is left as it was. Not one now held as possible payment fraud:
        that is to be looked at."""
        with self.transaction() as conn:
            was = _loads(self.get_state(f"dealt:{email_id}", conn=conn), None)
            if not was:
                return
            self.set_state(f"dealt:{email_id}", "", conn=conn)
            if conn.execute(f"SELECT 1 FROM emails WHERE id = ? AND {_HELD_SQL}", (email_id,)).fetchone():
                return
            conn.executemany("UPDATE action_items SET status = 'done' WHERE title = ? AND email_id = ?", [(title, email_id) for title in was["ticked"]])
            from controller_inbox import now_apart

            if was["email"]["done_at"] and not now_apart.put_back(self, conn, email_id, was["email"]["done_at"], was.get("several") or 0):
                conn.execute("UPDATE emails SET done_at = ?, done_tasks = ?, done_later = ? WHERE id = ?",
                             (was["email"]["done_at"], was["email"]["done_tasks"], was["email"]["done_later"], email_id))
            conn.executemany("INSERT OR IGNORE INTO bill_marks (email_id, bill, mark, tasks, at) VALUES (?, ?, ?, ?, ?)",
                             [(email_id, mark["bill"], mark["mark"], mark["tasks"], mark["at"]) for mark in was["marks"]])
            conn.executemany("INSERT INTO pay_marks (email_id, bill, state, who, address, said_on, reason, note_id, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                             [tuple(mark[name] for name in ("email_id", "bill", "state", "who", "address", "said_on", "reason", "note_id", "at"))
                              for mark in was.get("paying", [])])
            conn.executemany("INSERT OR IGNORE INTO copy_answers (email_id, other_id, answer, at) VALUES (?, ?, ?, ?)",
                             [(one["email_id"], one["other_id"], one["answer"], one["at"]) for one in was.get("answers", [])])
            self._close_marked(conn, email_id)

    def set_read(self, email_id: str, is_read: bool) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE emails SET is_read = ? WHERE id = ?", (int(is_read), email_id))

    def outlook_items(self, *, conn: sqlite3.Connection | None = None) -> dict[str, dict]:
        """Every message copied from Outlook, by Outlook's id for it."""
        with self._use(conn) as conn:
            rows = conn.execute("SELECT * FROM outlook_items").fetchall()
        return {row["entry_id"]: {key: row[key] for key in row.keys()} for row in rows}

    def outlook_follows(self, email_id: str, *, conn: sqlite3.Connection | None = None) -> bool:
        """Whether any message copied from Outlook became this email."""
        with self._use(conn) as conn:
            return conn.execute("SELECT 1 FROM outlook_items WHERE email_id = ? LIMIT 1", (email_id,)).fetchone() is not None

    def save_outlook_item(self, item: dict, *, replaces: str | None = None) -> None:
        """On a move, retire the old tracking ID only if its replacement commits."""
        with self.connect() as conn:
            if replaces is not None:
                self.forget_outlook_item(replaces, conn=conn)
            conn.execute(
                """INSERT OR REPLACE INTO outlook_items
                   (entry_id, store_id, email_id, folder, message_id, unread, flagged, received_at, owned)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    item["entry_id"], item.get("store_id") or "", item["email_id"], item.get("folder") or "",
                    item.get("message_id") or "", int(bool(item.get("unread"))), int(bool(item.get("flagged"))),
                    item.get("received_at") or "", int(bool(item.get("owned", True))),
                ),
            )

    def keep_outlook_copy(self, email_id: str) -> None:
        """The user dropped this synced email in by hand too: a deletion in Outlook no longer removes it."""
        with self.connect() as conn:
            conn.execute("UPDATE outlook_items SET owned = 0 WHERE email_id = ?", (email_id,))

    def forget_outlook_item(self, entry_id: str, *, conn: sqlite3.Connection | None = None) -> None:
        with self._use(conn) as conn:
            conn.execute("DELETE FROM outlook_items WHERE entry_id = ?", (entry_id,))

    def outlook_folder_of(self, email_id: str) -> str:
        """The Outlook folder a synced email is in, as the last sync saw it; "" for mail from elsewhere."""
        with self.connect() as conn:
            row = conn.execute("SELECT folder FROM outlook_items WHERE email_id = ? LIMIT 1", (email_id,)).fetchone()
        return row["folder"] if row else ""

    def set_source_path(self, email_id: str, path: str) -> None:
        """Where the original .msg/.eml was archived. Kept apart from upsert so re-reads keep it."""
        with self.connect() as conn:
            conn.execute("UPDATE emails SET source_path = ? WHERE id = ?", (path, email_id))

    def attachment_files(self) -> list[tuple[str, str, str, str, str]]:
        """Every attachment's id, email id, file name, SHA-256 and stored text, one email's files together."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, email_id, filename, sha256, extracted_text FROM attachments ORDER BY email_id"
            ).fetchall()
        return [
            (row["id"], row["email_id"], row["filename"] or "", row["sha256"] or "", row["extracted_text"] or "")
            for row in rows
        ]

    def set_attachment_text(self, attachment_id: str, text: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE attachments SET extracted_text = ? WHERE id = ?", (_text(text), attachment_id))

    def scans_waiting(self) -> list[str]:
        """The files with pictures still to be read (long_scans.py), the newest mail's first."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT a.id FROM attachments a JOIN emails e ON e.id = a.email_id "
                "WHERE substr(a.extracted_text, 1, 40) LIKE '[CloseDesk hasn''t read scanned page%' ORDER BY e.received_at DESC, a.rowid"
            ).fetchall()
        return [row[0] for row in rows]

    def attachment_file(self, attachment_id: str, *, conn: sqlite3.Connection | None = None) -> SimpleNamespace | None:
        """One attachment's email id, file name, SHA-256, stored text and fields."""
        with self._use(conn) as conn:
            row = conn.execute("SELECT email_id, filename, sha256, extracted_text, extracted_fields FROM attachments WHERE id = ?", (attachment_id,)).fetchone()
        return row and SimpleNamespace(
            email_id=row["email_id"], filename=row["filename"] or "", sha256=row["sha256"] or "", text=row["extracted_text"] or "",
            fields=ExtractedFields.from_dict(_loads(row["extracted_fields"], {})),
        )

    def save_file_reading(self, attachment_id: str, text: str, fields: ExtractedFields, *, conn: sqlite3.Connection) -> None:
        conn.execute("UPDATE attachments SET extracted_text = ?, extracted_fields = ? WHERE id = ?", (_text(text), _dumps(fields.to_dict()), attachment_id))

    # Pages the vision model read (vision.py) ------------------------------------------------------

    def save_page_reading(
        self,
        attachment_id: str,
        page: int,
        *,
        first: str,
        model_text: str,
        model: str,
        seconds: float,
        comparison: str,
        sha256: str = "",
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO page_readings (attachment_id, page, first, model_text, model, seconds, comparison, sha256, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(attachment_id, page) DO UPDATE SET
                    first=excluded.first, model_text=excluded.model_text, model=excluded.model, seconds=excluded.seconds,
                    comparison=excluded.comparison, sha256=excluded.sha256, created_at=excluded.created_at
                """,
                (attachment_id, page, _text(first), _text(model_text), model, float(seconds), comparison, sha256 or "", _now()),
            )
            conn.execute("DELETE FROM page_failures WHERE attachment_id = ? AND page = ?", (attachment_id, page))

    def note_page_failure(self, attachment_id: str, page: int, *, sha256: str, error: str, model: str = "", counts: bool = True) -> None:
        """``counts=False``: the model's server failed, not the page: it isn't held against it (``page_failures``), but
        the page waits its turn behind the others (``pages_put_off``)."""
        one = int(counts)
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO page_failures (attachment_id, page, sha256, tries, error, updated_at, model) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(attachment_id, page) DO UPDATE SET
                    tries = CASE WHEN page_failures.sha256 = excluded.sha256 AND page_failures.model = excluded.model
                        THEN page_failures.tries + excluded.tries ELSE excluded.tries END,
                    sha256 = excluded.sha256, error = excluded.error, updated_at = excluded.updated_at, model = excluded.model
                """,
                (attachment_id, page, sha256 or "", one, error[:300], _now(), model or ""),
            )

    def page_failures(self, attachment_id: str, sha256: str = "", model: str | None = None) -> dict[int, int]:
        """Page -> how many times in a row the vision model failed to read it (this file's, when sha256 is given;
        only ``model``'s failures, when given, and those kept before the model was). Not the times its server didn't
        answer, which older versions counted too."""
        with self.connect() as conn:
            rows = conn.execute("SELECT page, sha256, tries, error, model FROM page_failures WHERE attachment_id = ?", (attachment_id,)).fetchall()
        return {
            int(row["page"]): int(row["tries"])
            for row in rows
            if (not sha256 or row["sha256"] in {"", sha256}) and (model is None or row["model"] in {"", model})
            and row["tries"] and not _SERVER_FAILED.match(row["error"] or "")
        }

    def pages_put_off(self) -> set[tuple[str, int]]:
        """(attachment id, page) of the pages the model's server failed on when they were last asked for."""
        with self.connect() as conn:
            rows = conn.execute("SELECT attachment_id, page, tries, error FROM page_failures").fetchall()
        return {(row["attachment_id"], int(row["page"])) for row in rows if not row["tries"] or _SERVER_FAILED.match(row["error"] or "")}

    # What the user fixed on a file's page (fixes.py) ---------------------------------------------

    def add_page_fix(self, row: dict[str, Any]) -> str:
        """Keeps a fix: {attachment_id, sha256, page, kind, x, y, w, h, was, now, anchor, sender}. Fixing a box
        again replaces the earlier fix of the same kind there (for a taught field, of the same field: one box can be
        taught as two fields, say the invoice date and the due date). Returns its id."""
        fix_id = uuid.uuid4().hex
        with self.connect() as conn:
            for old in conn.execute(
                "SELECT id, x, y, w, h, now FROM page_fixes WHERE attachment_id = ? AND page = ? AND kind = ?",
                (row["attachment_id"], int(row["page"]), row["kind"]),
            ).fetchall():
                if row["kind"] == "field" and old["now"] != (row.get("now") or ""):
                    continue
                if abs(old["x"] - row["x"]) < 1e-4 and abs(old["y"] - row["y"]) < 1e-4 and abs(old["w"] - row["w"]) < 1e-4 and abs(old["h"] - row["h"]) < 1e-4:
                    conn.execute("DELETE FROM page_fixes WHERE id = ?", (old["id"],))
            conn.execute(
                """
                INSERT INTO page_fixes (id, attachment_id, sha256, page, kind, x, y, w, h, was, now, anchor, sender, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fix_id, row["attachment_id"], row.get("sha256") or "", int(row["page"]), row["kind"],
                    float(row["x"]), float(row["y"]), float(row["w"]), float(row["h"]),
                    _text(row.get("was") or ""), _text(row.get("now") or ""), json.dumps(row.get("anchor") or {}),
                    (row.get("sender") or "").strip().lower(), _now(),
                ),
            )
        return fix_id

    def remove_page_fix(self, attachment_id: str, fix_id: str) -> bool:
        with self.connect() as conn:
            return conn.execute("DELETE FROM page_fixes WHERE id = ? AND attachment_id = ?", (fix_id, attachment_id)).rowcount > 0

    def restore_page_fix(self, fix: dict[str, Any]) -> bool:
        """A fix taken back, put back as it was. False when the same box has been fixed again since."""
        with self.transaction() as conn:
            for new in conn.execute(
                "SELECT x, y, w, h, now FROM page_fixes WHERE attachment_id = ? AND page = ? AND kind = ?", (fix["attachment_id"], fix["page"], fix["kind"])
            ).fetchall():
                if fix["kind"] == "field" and new["now"] != fix["now"]:
                    continue
                if all(abs(new[key] - fix[key]) < 1e-4 for key in ("x", "y", "w", "h")):
                    return False
            _insert_back(conn, "page_fixes", {**fix, "anchor": json.dumps(fix["anchor"] or {})})
        return True

    def page_fixes(self, attachment_id: str, sha256: str = "", page: int | None = None) -> list[dict[str, Any]]:
        """The fixes made on this file (the file with this SHA-256, when given), oldest first."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM page_fixes WHERE attachment_id = ? ORDER BY created_at, rowid", (attachment_id,)
            ).fetchall()
        return [
            _fix_row(row)
            for row in rows
            if (not sha256 or row["sha256"] in {"", sha256}) and (page is None or int(row["page"]) == page)
        ]

    def sender_fixes(self, sender: str, *, not_attachment: str = "", limit: int = 500) -> list[dict[str, Any]]:
        """The fixes made on other files from this sender, newest first: what CloseDesk learnt about their files."""
        sender = (sender or "").strip().lower()
        if not sender:
            return []
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM page_fixes WHERE sender = ? AND attachment_id != ? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (sender, not_attachment, limit),
            ).fetchall()
        return [_fix_row(row) for row in rows]

    def email_for_attachment(self, attachment_id: str) -> EmailRecord | None:
        with self.connect() as conn:
            row = conn.execute("SELECT email_id FROM attachments WHERE id = ?", (attachment_id,)).fetchone()
        return self.get_email(row["email_id"]) if row else None

    def all_page_fixes(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM page_fixes ORDER BY created_at, rowid").fetchall()
        return [_fix_row(row) for row in rows]

    def stored_text(self, attachment_id: str) -> str | None:
        """The attachment's text as stored (an email's file, or a file added to a conversation: "chat-<id>:<name>"),
        before any vision reading is shown in it."""
        with self.connect() as conn:
            row = conn.execute("SELECT extracted_text FROM attachments WHERE id = ?", (attachment_id,)).fetchone()
            if row is not None:
                return row["extracted_text"] or ""
            if attachment_id.startswith("chat-") and ":" in attachment_id:
                chat_id, _, filename = attachment_id.removeprefix("chat-").partition(":")
                row = conn.execute("SELECT text FROM chat_files WHERE chat_id = ? AND filename = ?", (chat_id, filename)).fetchone()
                if row is not None:
                    return row["text"] or ""
        return None

    def page_readings(self, attachment_id: str, sha256: str = "") -> dict[int, dict]:
        """Page -> the stored reading (first, model_text, model, seconds, comparison, sha256, created_at), of the
        file with this SHA-256 when one is given."""
        with self.connect() as conn:
            rows = _readings_for(conn, [attachment_id]).get(attachment_id, {})
        return _same_file(rows, sha256)

    def file_readings(self, attachment_ids: list[str]) -> dict[str, dict[int, dict]]:
        """Attachment id -> page -> the stored reading, for several files."""
        with self.connect() as conn:
            return _readings_for(conn, attachment_ids)

    def chat_readings(self, chat_id: str) -> dict[str, dict[int, dict]]:
        """Attachment id -> page -> reading, for a conversation's files."""
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM page_readings WHERE attachment_id {_LIKE} ORDER BY page", (_like_escape(f"chat-{chat_id}:") + "%",)
            ).fetchall()
        out: dict[str, dict[int, dict]] = {}
        for row in rows:
            out.setdefault(row["attachment_id"], {})[int(row["page"])] = {key: row[key] for key in row.keys()}
        return out

    def vision_seconds(self, model: str, *, limit: int = 12) -> list[float]:
        """How long the latest pages took this model to read, newest first."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT seconds FROM page_readings WHERE model = ? AND seconds > 0 ORDER BY created_at DESC LIMIT ?",
                (model, limit),
            ).fetchall()
        return [float(row["seconds"]) for row in rows]

    def vision_pages_read(self) -> int:
        with self.connect() as conn:
            return conn.execute("SELECT COUNT(*) AS n FROM page_readings").fetchone()["n"]

    def get_state(self, key: str, *, conn: sqlite3.Connection | None = None) -> str | None:
        with self._use(conn) as conn:
            row = conn.execute("SELECT value FROM sync_state WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set_state(self, key: str, value: str, *, conn: sqlite3.Connection | None = None) -> None:
        with self._use(conn) as conn:
            conn.execute(
                "INSERT INTO sync_state(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    def add_correction(self, row: dict[str, Any]) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO corrections (
                    id, email_id, previous_category, corrected_category, reason,
                    sender_email, subject, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row["id"],
                    row["email_id"],
                    row["previous_category"],
                    row["corrected_category"],
                    row["reason"],
                    row["sender_email"],
                    row["subject"],
                    row["created_at"],
                ),
            )

    def list_corrections(self) -> list[dict[str, Any]]:
        """What your corrections teach about other mail, newest first: not those you took back (``forget_correction``), nor
        a payment-instruction change you said since is not fraud, nor one you corrected otherwise since (``_TEACHES``)."""
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM corrections WHERE {_TEACHES} ORDER BY created_at DESC, rowid DESC"
            ).fetchall()
        return [dict(row) for row in rows]

    def correction(self, correction_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM corrections WHERE id = ?", (correction_id,)).fetchone()
        return dict(row) if row else None

    def forget_correction(self, correction_id: str, *, at: str) -> None:
        """The email you corrected stays as you filed it; its sender's other mail no longer follows it, nor what you
        said of that email before."""
        with self.connect() as conn:
            conn.execute("UPDATE corrections SET forgotten_at = ? WHERE email_id = (SELECT email_id FROM corrections WHERE id = ?)", (at, correction_id))

    def email_correction(self, email_id: str) -> dict[str, Any] | None:
        """The latest correction saved for this email, one you took back for other mail too."""
        with self.connect() as conn:
            row = conn.execute(
                f"SELECT * FROM corrections WHERE email_id = ? AND NOT {_TAKEN_BACK} ORDER BY created_at DESC, rowid DESC LIMIT 1", (email_id,)
            ).fetchone()
        return dict(row) if row else None

    def correction_count(self) -> int:
        with self.connect() as conn:
            return conn.execute(f"SELECT COUNT(*) AS n FROM corrections WHERE {_TEACHES}").fetchone()["n"]

    # Notes the chat kept while reading an email's files -------------------------------------

    def add_finding(self, email_id: str, text: str, *, question: str = "", at: str = "", drew_on: Iterable[str] = ()) -> None:
        """Keep a note on an email. ``drew_on``: every email the model had read when it wrote it."""
        with self.connect() as conn:
            duplicate = conn.execute(
                "SELECT 1 FROM findings WHERE email_id = ? AND text = ?", (email_id, text)
            ).fetchone()
            if not duplicate:
                conn.execute(
                    "INSERT INTO findings(email_id, at, question, text, drew_on) VALUES (?, ?, ?, ?, ?)",
                    (email_id, at, question[:300], text[:1000], _dumps(sorted(drew_on))),
                )

    def set_done(self, email_id: str, done: bool) -> int:
        """Done: handled, so it leaves its folder's list (it stays in All mail and search), and its open tasks are done
        with it, or Today and Tasks would go on calling them overdue. A call to make about a payment stays open: marking
        an email done doesn't verify it (one you said is fraud has nothing left to verify). Not done after all: the tasks closed with it are open again, and no others, and
        an email that was put away until later is again. How many tasks that was."""
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.transaction() as conn:
            was = self._put_by(conn, email_id)
            if not done:
                opened = self._not_done(conn, email_id)
                until, back = was["done_later"]
                if until or back:
                    conn.execute("UPDATE emails SET later_until = ?, later_back = ? WHERE id = ?", (until, back, email_id))
                    self._quiet(conn, email_id)
                return opened
            # Handled: nothing to bring back either. Marked done twice (a second window): what the first took out of
            # Later and closed is still what an undo puts back.
            later = was["done_later"] if was["done_at"] else [was["until"], was["back"]]
            self._not_later(conn, [email_id], back="")
            tasks = [row["id"] for row in conn.execute(
                f"SELECT id FROM action_items WHERE email_id = ? AND status = 'open' AND {_GOES_WITH_DONE}", (email_id,)
            )]
            conn.executemany("UPDATE action_items SET status = 'done' WHERE id = ?", [(task,) for task in tasks])
            tasks = list(dict.fromkeys(self._closed_with(conn, email_id) + tasks))
            conn.execute(
                "UPDATE emails SET done_at = ?, done_tasks = ?, done_later = ? WHERE id = ?",
                (stamp, json.dumps(tasks), json.dumps(later) if any(later) else "", email_id),
            )
            return len(tasks)

    def call_left(self, email_id: str) -> bool:
        """Whether an email marked done still has the call to make before a payment open (``set_done`` leaves it so)."""
        with self.connect() as conn:
            return conn.execute(
                f"SELECT 1 FROM action_items WHERE email_id = ? AND status = 'open' AND NOT {_GOES_WITH_DONE} LIMIT 1", (email_id,)
            ).fetchone() is not None

    @staticmethod
    def _put_by(conn: sqlite3.Connection, email_id: str) -> dict[str, Any]:
        """Whether an email is done or put away, and what each would be undone to: when it was marked done, the tasks
        closed with it (``tasks``) and those still open, what that took out of Later (``done_later``: until, back), the
        day it is put away until and the day it came back."""
        row = conn.execute("SELECT done_at, done_tasks, done_later, later_until, later_back FROM emails WHERE id = ?", (email_id,)).fetchone()
        later = _ids(row["done_later"]) if row else []
        return {
            "done_at": (row and row["done_at"]) or "",
            "tasks": _ids(row["done_tasks"]) if row else [],
            "open": [task["id"] for task in conn.execute("SELECT id FROM action_items WHERE email_id = ? AND status = 'open'", (email_id,))],
            "done_later": later if len(later) == 2 else ["", ""],
            "until": (row and row["later_until"]) or "",
            "back": (row and row["later_back"]) or "",
        }

    @staticmethod
    def _closed_with(conn: sqlite3.Connection, email_id: str) -> list[str]:
        """The tasks that were done with their email, not ticked one by one."""
        row = conn.execute("SELECT done_tasks FROM emails WHERE id = ?", (email_id,)).fetchone()
        return _ids(row and row["done_tasks"])

    def _not_done(self, conn: sqlite3.Connection, email_id: str) -> int:
        opened = 0
        for task in self._closed_with(conn, email_id):
            opened += conn.execute(
                "UPDATE action_items SET status = 'open' WHERE id = ? AND email_id = ? AND status = 'done'", (task, email_id)
            ).rowcount
        conn.execute("UPDATE emails SET done_at = '', done_tasks = '', done_later = '' WHERE id = ?", (email_id,))
        return opened

    def set_later(self, email_id: str, until: str, *, back: str = "") -> None:
        """Put the email away until the day ``until`` (later.py), or bring it back ("", with the day it came back).
        Put away, it isn't done any more: it comes back to be dealt with. How it was before is kept for
        ``undo_later``, with how it was before that (``before``)."""
        with self.transaction() as conn:
            was = self._put_by(conn, email_id)
            if was["until"] == until and not was["done_at"]:
                return  # as wanted already: nothing to do, nor to undo
            row = conn.execute("SELECT later_was FROM emails WHERE id = ?", (email_id,)).fetchone()
            last = (_loads(row["later_was"], None) if row else None) or {}
            before = [last, *last.pop("before", [])][:20] if last else []
            conn.execute("UPDATE emails SET later_was = ? WHERE id = ?", (json.dumps({"to": until, **was, "before": before}), email_id))
            if until:
                self._not_done(conn, email_id)
                conn.execute("UPDATE emails SET later_until = ?, later_back = '' WHERE id = ?", (until, email_id))
                self._quiet(conn, email_id)
            else:
                self._not_later(conn, [email_id], back=back)

    def undo_later_day(self, email_id: str) -> str:
        """The day ``undo_later`` puts it away until; "" for none."""
        with self.connect() as conn:
            row = conn.execute("SELECT later_was FROM emails WHERE id = ?", (email_id,)).fetchone()
        return ((_loads(row["later_was"], None) or {}).get("until") or "") if row else ""

    def undo_later(self, email_id: str) -> bool:
        """Put an email back as it was before it was last put away or brought back: done, with the same tasks closed,
        put away until another day, or neither, saying again that it came back when it did. Called again, as it was before
        the time before that. False, and nothing done, when it has been marked done, put away or brought back in another
        way since."""
        with self.transaction() as conn:
            row = conn.execute("SELECT later_was FROM emails WHERE id = ?", (email_id,)).fetchone()
            was = _loads(row["later_was"], None) if row else None
            now = self._put_by(conn, email_id)
            if not was or now["done_at"] or now["until"] != was["to"]:
                return False
            self._not_later(conn, [email_id], back="")
            before = was.get("before") or []
            tasks = []
            if was["done_at"]:
                # Those closed with it, also under the new names a reading gave them meanwhile; one that was open stays.
                tasks = [
                    task["id"] for task in conn.execute(
                        f"SELECT id, {_GOES_WITH_DONE} AS goes FROM action_items WHERE email_id = ? AND status = 'open'", (email_id,)
                    ) if task["id"] in was["tasks"] or task["goes"] and task["id"] not in was["open"]
                ]
                conn.executemany("UPDATE action_items SET status = 'done' WHERE id = ?", [(task,) for task in tasks])
            conn.execute(
                "UPDATE emails SET done_at = ?, done_tasks = ?, done_later = ?, later_until = ?, later_back = ?, later_was = ? WHERE id = ?",
                (was["done_at"], json.dumps(tasks) if was["done_at"] else "", json.dumps(was["done_later"]) if any(was["done_later"]) else "",
                 was["until"], was["back"], json.dumps({**before[0], "before": before[1:]}) if before else "", email_id),
            )
            self._quiet(conn, email_id)
            return True

    @staticmethod
    def _not_later(conn: sqlite3.Connection, email_ids: list[str], *, back: str) -> None:
        for email_id in email_ids:
            conn.execute("UPDATE emails SET later_until = '', later_back = ? WHERE id = ?", (back, email_id))
            conn.execute("UPDATE action_items SET status = 'open' WHERE email_id = ? AND status = 'snoozed'", (email_id,))

    def wake_later(self, today: str) -> int:
        """Bring back the emails put away until ``today`` or before, and any held as possible payment fraud since.
        How many came back."""
        due = f"SELECT id FROM emails WHERE COALESCE(later_until, '') != '' AND (later_until <= ? OR {_HELD_SQL})"
        with self.connect() as conn:  # asked for every page: it waits on nothing being written unless one is due
            if not conn.execute(due + " LIMIT 1", (today,)).fetchone():
                return 0
        with self.transaction() as conn:
            back = [row["id"] for row in conn.execute(due, (today,))]
            self._not_later(conn, back, back=today)
        return len(back)

    def later_day(self, email_id: str) -> str:
        """The day an email put away comes back; "" for one that isn't."""
        with self.connect() as conn:
            row = conn.execute("SELECT COALESCE(later_until, '') AS d FROM emails WHERE id = ?", (email_id,)).fetchone()
        return row["d"] if row else ""

    def later_days(self) -> dict[str, str]:
        """Every email put away: the day it comes back, by its id."""
        with self.connect() as conn:
            rows = conn.execute("SELECT id, later_until FROM emails WHERE COALESCE(later_until, '') != '' ORDER BY later_until, received_at DESC")
            return {row["id"]: row["later_until"] for row in rows.fetchall()}

    def back_days(self) -> dict[str, str]:
        """Every email that came back from later and isn't dealt with yet: the day it came back, by its id."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, later_back FROM emails WHERE COALESCE(later_back, '') != '' AND COALESCE(done_at, '') = ''"
            )
            return {row["id"]: row["later_back"] for row in rows.fetchall()}

    def set_asked(self, email_id: str, day: str) -> None:
        """Keep an email on Today because the person asked for it there ("Needs me") on ``day``; "" takes that back."""
        with self.connect() as conn:
            conn.execute("UPDATE emails SET asked_on = ? WHERE id = ?", (day, email_id))

    def asked_ids(self) -> set[str]:
        """The emails the person asked to see on Today that are still to deal with."""
        with self.connect() as conn:
            return {row["id"] for row in conn.execute(f"SELECT id FROM emails WHERE COALESCE(asked_on, '') != '' AND {_TO_DO_SQL}")}

    def is_done(self, email_id: str) -> bool:
        with self.connect() as conn:
            row = conn.execute("SELECT COALESCE(done_at, '') AS d FROM emails WHERE id = ?", (email_id,)).fetchone()
        return bool(row and row["d"])

    def done_or_away(self, email_ids: list[str]) -> tuple[set[str], dict[str, str]]:
        """Of these emails: those marked done, and the day each that is put away comes back. ``done_ids`` and
        ``later_days`` for the rows of one list, without reading everybody else's."""
        with self.connect() as conn:
            rows = _in_chunks(conn, "SELECT id, COALESCE(done_at, '') AS done, COALESCE(later_until, '') AS later FROM emails WHERE id IN ({})", email_ids)
            return {row["id"] for row in rows if row["done"]}, {row["id"]: row["later"] for row in rows if row["later"]}

    def done_ids(self) -> set[str]:
        """Every email marked done."""

        def look() -> frozenset[str]:
            with self.connect() as conn:
                return frozenset(row["id"] for row in conn.execute("SELECT id FROM emails WHERE COALESCE(done_at, '') != ''").fetchall())

        return set(self._until_changed(_counted, ("done_ids",), look))

    def all_done_times(self) -> dict[str, str]:
        """Every email marked done: when it was, by its id."""
        with self.connect() as conn:
            rows = conn.execute("SELECT id, done_at FROM emails WHERE COALESCE(done_at, '') != ''").fetchall()
        return {row["id"]: row["done_at"] for row in rows}

    def done_count(self, folder: str) -> int:
        with self.connect() as conn:
            return conn.execute(
                "SELECT COUNT(*) AS n FROM emails WHERE folder = ? AND COALESCE(done_at, '') != ''", (folder,)
            ).fetchone()["n"]

    def findings(self, email_id: str, *, limit: int = 20) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM findings WHERE email_id = ? ORDER BY id DESC LIMIT ?", (email_id, limit)
            ).fetchall()
        return [{**dict(row), "drew_on": _loads(row["drew_on"], [])} for row in rows]

    def clear_findings(self, email_id: str) -> list[dict[str, Any]]:
        """Forget the notes on an email. The rows as they were, for Undo (``restore_findings``)."""
        with self.transaction() as conn:
            rows = [dict(row) for row in conn.execute("SELECT * FROM findings WHERE email_id = ?", (email_id,)).fetchall()]
            conn.execute("DELETE FROM findings WHERE email_id = ?", (email_id,))
        return rows

    def restore_findings(self, rows: list[dict[str, Any]]) -> None:
        """Notes put back as they were; one written again meanwhile isn't kept twice."""
        with self.transaction() as conn:
            for row in rows:
                if not conn.execute("SELECT 1 FROM findings WHERE email_id = ? AND text = ?", (row["email_id"], row["text"])).fetchone():
                    _insert_back(conn, "findings", row)

    # Ask CloseDesk conversations ---------------------------------------------------------------

    def create_chat(self, chat_id: str, title: str = "") -> None:
        now = _now()
        with self.connect() as conn:
            conn.execute("INSERT OR IGNORE INTO chats(id, title, created_at, updated_at) VALUES (?, ?, ?, ?)", (chat_id, title, now, now))

    def chat(self, chat_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
        return dict(row) if row else None

    def list_chats(self, query: str = "", *, limit: int = 100) -> list[dict[str, Any]]:
        """Conversations with something in them, newest first, ``limit`` at most; ``query`` matches titles and what was
        said."""
        query = query.strip()
        like = _contains(_fold(query)[:_TERM_CHARS])
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT c.*, (SELECT COUNT(*) FROM chat_turns t WHERE t.chat_id = c.id AND t.role = 'user') AS questions,
                       (SELECT COUNT(*) FROM chat_files f WHERE f.chat_id = c.id) AS files
                FROM chats c
                WHERE (EXISTS (SELECT 1 FROM chat_turns t WHERE t.chat_id = c.id) OR EXISTS (SELECT 1 FROM chat_files f WHERE f.chat_id = c.id))
                  AND (? = '' OR fold(c.title) {_LIKE} OR EXISTS (SELECT 1 FROM chat_turns t WHERE t.chat_id = c.id AND fold(t.text) {_LIKE}))
                ORDER BY c.updated_at DESC, c.rowid DESC LIMIT ?
                """,
                (query, like, like, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def touch_chat(self, chat_id: str, *, title: str | None = None) -> None:
        with self.connect() as conn:
            if title is not None:
                conn.execute("UPDATE chats SET updated_at = ?, title = ? WHERE id = ?", (_now(), title, chat_id))
            else:
                conn.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (_now(), chat_id))

    def add_chat_turn(self, chat_id: str, role: str, text: str, data: dict[str, Any] | None = None) -> None:
        """Keep what was said in a conversation; nothing when it was deleted while its answer was being written."""
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO chat_turns(chat_id, role, text, data, at) SELECT ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM chats WHERE id = ?)",
                (chat_id, role, text, _dumps(data or {}), _now(), chat_id),
            )
            conn.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (_now(), chat_id))

    def chat_turns(self, chat_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT role, text, data, at FROM chat_turns WHERE chat_id = ? ORDER BY id", (chat_id,)).fetchall()
        return [{**_loads(row["data"], {}), "role": row["role"], "text": row["text"], "at": row["at"]} for row in rows]

    def waiting_turns(self) -> list[dict[str, Any]]:
        """The answers whose question waits for the model (waiting_questions.py), over all conversations, oldest first."""
        with self.connect() as conn:
            rows = conn.execute("SELECT chat_id, data, at FROM chat_turns WHERE role = 'assistant' AND data LIKE '%\"waiting\"%' ORDER BY id").fetchall()
        found = [{"chat_id": row["chat_id"], "at": row["at"], "waiting": _loads(row["data"], {}).get("waiting")} for row in rows]
        return [turn for turn in found if isinstance(turn["waiting"], dict) and turn["waiting"].get("id")]

    def change_waiting(self, token: str, change: Callable[[str, dict[str, Any]], tuple[str, dict[str, Any]]]) -> bool:
        """Change the answer that waits as ``token``, in its place: ``change`` gets its words and what is kept with it,
        and gives them back. False when it doesn't wait any more, or its conversation was deleted."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for row in conn.execute("SELECT id, chat_id, text, data FROM chat_turns WHERE role = 'assistant' AND data LIKE '%\"waiting\"%'").fetchall():
                data = _loads(row["data"], {})
                if isinstance(data.get("waiting"), dict) and data["waiting"].get("id") == token:
                    text, data = change(row["text"], data)
                    conn.execute("UPDATE chat_turns SET text = ?, data = ? WHERE id = ?", (text, _dumps(data), row["id"]))
                    conn.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (_now(), row["chat_id"]))
                    return True
        return False

    def untold_answers(self) -> list[dict[str, str]]:
        """The full answers that came for questions that waited and that no page has shown or said yet, oldest first."""
        with self.connect() as conn:
            rows = conn.execute("SELECT chat_id, data FROM chat_turns WHERE role = 'assistant' AND data LIKE '%\"untold\"%' ORDER BY id").fetchall()
        found = [(row["chat_id"], _loads(row["data"], {})) for row in rows]
        return [{"id": data["late"], "chat_id": chat_id, "question": data["untold"]} for chat_id, data in found if data.get("late") and isinstance(data.get("untold"), str)]

    def answer_told(self, token: str) -> None:
        """A page has shown the full answer ``token``, or said that it came."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for row in conn.execute("SELECT id, data FROM chat_turns WHERE role = 'assistant' AND data LIKE '%\"untold\"%'").fetchall():
                data = _loads(row["data"], {})
                if data.get("late") == token and data.pop("untold", None) is not None:
                    conn.execute("UPDATE chat_turns SET data = ? WHERE id = ?", (_dumps(data), row["id"]))

    def close_step_backs(self, chat_id: str) -> None:
        """The offers to reload the model smaller in this conversation are answered (reloaded, or kept as is): marked
        closed, so they aren't offered again when it is opened again."""
        with self.connect() as conn:
            rows = conn.execute("SELECT id, data FROM chat_turns WHERE chat_id = ? AND role = 'assistant'", (chat_id,)).fetchall()
            for row in rows:
                data = _loads(row["data"], {})
                offer = data.get("step_back")
                if isinstance(offer, dict) and not offer.get("closed"):
                    data["step_back"] = {**offer, "closed": True}
                    conn.execute("UPDATE chat_turns SET data = ? WHERE id = ?", (_dumps(data), row["id"]))

    def past_exchanges(self, *, exclude: str = "", limit: int = 2_000) -> list[dict[str, Any]]:
        """Question-and-answer pairs from other conversations, newest first. Only finished answers from the
        model count: failed, stopped and plain-lookup replies are not worth learning from. Conversations answered at
        the same time are saved one between the other, so each question is paired within its own."""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT t.chat_id, t.role, t.text, t.data, t.at, c.title FROM chat_turns t JOIN chats c ON c.id = t.chat_id
                WHERE t.chat_id != ? ORDER BY t.id DESC LIMIT ?
                """,
                (exclude, limit),
            ).fetchall()
        pairs: list[dict[str, Any]] = []
        answers: dict[str, dict[str, Any] | None] = {}  # by conversation: the answer whose question comes next
        for row in rows:
            chat_id = row["chat_id"]
            if row["role"] == "assistant":
                data = _loads(row["data"], {})
                # Two answers with no question between (an earlier version could save both questions first): whose is whose isn't known.
                known = chat_id not in answers and data.get("mode") == "model" and not data.get("failed")
                answers[chat_id] = dict(row) if known else None
            elif answer := answers.pop(chat_id, None):
                pairs.append({"chat_id": chat_id, "title": row["title"], "question": row["text"], "answer": answer["text"], "at": row["at"]})
        return pairs

    def delete_chat(self, chat_id: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM chat_turns WHERE chat_id = ?", (chat_id,))
            conn.execute("DELETE FROM chat_files WHERE chat_id = ?", (chat_id,))
            conn.execute(f"DELETE FROM page_readings WHERE attachment_id {_LIKE}", (_like_escape(f"chat-{chat_id}:") + "%",))
            conn.execute(f"DELETE FROM page_failures WHERE attachment_id {_LIKE}", (_like_escape(f"chat-{chat_id}:") + "%",))
            conn.execute("DELETE FROM findings WHERE email_id = ?", (f"chat-{chat_id}",))
            conn.execute("DELETE FROM chats WHERE id = ?", (chat_id,))

    def add_chat_file(self, chat_id: str, row: dict[str, Any]) -> bool:
        """Adds a file to the conversation, replacing one with the same name in its place, as answers link to files by
        their number. False, and nothing kept, when the conversation was deleted while the file was being read."""
        with self.transaction() as conn:
            if conn.execute("SELECT 1 FROM chats WHERE id = ?", (chat_id,)).fetchone() is None:
                return False
            before = conn.execute("SELECT id, sha256 FROM chat_files WHERE chat_id = ? AND filename = ?", (chat_id, row["filename"])).fetchone()
            if before is not None and before["sha256"] != row.get("sha256", ""):
                # Notes written from the file it replaces would come back as "notes from earlier reading".
                _drop_file_notes(conn, chat_id, row["filename"])
            conn.execute("DELETE FROM chat_files WHERE chat_id = ? AND filename = ?", (chat_id, row["filename"]))
            conn.execute("DELETE FROM page_readings WHERE attachment_id = ?", (f"chat-{chat_id}:{row['filename']}",))
            conn.execute("DELETE FROM page_failures WHERE attachment_id = ?", (f"chat-{chat_id}:{row['filename']}",))
            conn.execute(
                "INSERT INTO chat_files(id, chat_id, filename, content_type, size_bytes, sha256, text, added_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (before["id"] if before else None, chat_id, row["filename"], row.get("content_type", ""), row.get("size_bytes", 0), row.get("sha256", ""), row.get("text", ""), _now()),
            )
            conn.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (_now(), chat_id))
        return True

    def chat_files(self, chat_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM chat_files WHERE chat_id = ? ORDER BY id", (chat_id,)).fetchall()
        return [dict(row) for row in rows]

    def remove_chat_file(self, chat_id: str, filename: str) -> dict[str, list[dict[str, Any]]]:
        """Take a file out of a conversation. The rows that went, by table, for Undo (``restore_chat_file``)."""
        gone: dict[str, list[dict[str, Any]]] = {}
        with self.transaction() as conn:
            for table, where, values in (
                ("chat_files", "chat_id = ? AND filename = ?", (chat_id, filename)),
                ("page_readings", "attachment_id = ?", (f"chat-{chat_id}:{filename}",)),
                ("page_failures", "attachment_id = ?", (f"chat-{chat_id}:{filename}",)),
            ):
                gone[table] = [dict(row) for row in conn.execute(f"SELECT * FROM {table} WHERE {where}", values).fetchall()]
                conn.execute(f"DELETE FROM {table} WHERE {where}", values)
            # The conversation's notes may quote the file that is gone.
            gone["findings"] = _drop_file_notes(conn, chat_id, filename)
        return gone

    def restore_chat_file(self, gone: dict[str, list[dict[str, Any]]]) -> None:
        """A file's rows put back as they were: in its old place, with what was read on its pages and noted on it."""
        with self.transaction() as conn:
            for table, rows in gone.items():
                for row in rows:
                    _insert_back(conn, table, row)

    # File summaries written by the overnight run ------------------------------------------------

    def file_summary(self, attachment_id: str, text_key: str) -> str:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT summary FROM file_summaries WHERE attachment_id = ? AND text_key = ?", (attachment_id, text_key)
            ).fetchone()
        return row["summary"] if row else ""

    def save_file_summary(self, attachment_id: str, text_key: str, summary: str, *, model: str = "", at: str = "") -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO file_summaries(attachment_id, text_key, summary, model, created_at) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(attachment_id) DO UPDATE SET text_key=excluded.text_key, summary=excluded.summary,
                    model=excluded.model, created_at=excluded.created_at
                """,
                (attachment_id, text_key, summary, model, at),
            )

    def files_to_summarize(self, *, min_chars: int, limit: int, model: str = "") -> list[tuple[str, str]]:
        """(email id, attachment id) of long files with no summary for their current text, most important mail first.

        Files on mail suspected of fraud (as ``fraud.attachments_locked`` decides) are left out here, so they
        never use up the night's quota. A file the model gave no usable summary for is tried again only when
        another model is loaded.
        """
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT a.email_id, a.id, e.importance_score, e.received_at FROM attachments a
                JOIN emails e ON e.id = a.email_id
                LEFT JOIN file_summaries f ON f.attachment_id = a.id
                WHERE length(a.extracted_text) >= ?
                  AND (e.flags {_LIKE} OR (e.flags NOT {_LIKE} AND e.category != 'payment_instruction_change'))
                  AND NOT EXISTS (SELECT 1 FROM page_readings p WHERE p.attachment_id = a.id)
                  AND (f.attachment_id IS NULL OR f.text_key != a.sha256 || ':' || length(a.extracted_text)
                       OR (f.summary = '' AND COALESCE(f.model, '') != ?))
                ORDER BY e.importance_score DESC, e.received_at DESC
                LIMIT ?
                """,
                (min_chars, _json_contains("fraud_cleared"), _json_contains("fraud_risk"), model, limit),
            ).fetchall()
            # A file with pages the vision model read is summarized from its text as shown (agent.summary_key), so
            # its key is worked out here rather than from the stored text's length.
            seen = conn.execute(
                f"""
                SELECT a.email_id, a.id, a.sha256, a.extracted_text, f.text_key, f.summary, f.model, e.importance_score, e.received_at
                FROM attachments a
                JOIN emails e ON e.id = a.email_id
                LEFT JOIN file_summaries f ON f.attachment_id = a.id
                WHERE EXISTS (SELECT 1 FROM page_readings p WHERE p.attachment_id = a.id)
                  AND (e.flags {_LIKE} OR (e.flags NOT {_LIKE} AND e.category != 'payment_instruction_change'))
                """,
                (_json_contains("fraud_cleared"), _json_contains("fraud_risk")),
            ).fetchall()
            readings = _readings_for(conn, [row["id"] for row in seen])
            fixes = _fixes_for(conn, [row["id"] for row in seen])
        found = [(row["importance_score"], row["received_at"] or "", row["email_id"], row["id"]) for row in rows]
        for row in seen:
            text = shown_text(row["extracted_text"] or "", readings.get(row["id"]), row["sha256"] or "", fixes.get(row["id"]))
            key = f"{row['sha256']}:{len(text)}"
            if len(text) >= min_chars and (row["text_key"] is None or row["text_key"] != key or (row["summary"] == "" and (row["model"] or "") != model)):
                found.append((row["importance_score"], row["received_at"] or "", row["email_id"], row["id"]))
        found.sort(key=lambda item: (item[0] or 0, item[1]), reverse=True)
        return [(email_id, attachment_id) for _score, _when, email_id, attachment_id in found[:limit]]

    # Vectors for search by meaning ---------------------------------------------------------------

    def embedding_keys(self, model: str, *, email_id: str | None = None) -> dict[str, str]:
        with self.connect() as conn:
            if email_id is None:
                rows = conn.execute("SELECT key, text_key FROM embeddings WHERE model = ?", (model,)).fetchall()
            else:
                rows = conn.execute(
                    "SELECT key, text_key FROM embeddings WHERE model = ? AND email_id = ?", (model, email_id)
                ).fetchall()
        return {row["key"]: row["text_key"] for row in rows}

    def embedding_rows(self, model: str, *, prefix: str) -> list[tuple[str, str, bytes]]:
        """(key, text key, vector bytes) for keys starting with ``prefix``."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT key, text_key, vector FROM embeddings WHERE model = ? AND substr(key, 1, ?) = ?",
                (model, len(prefix), prefix),
            ).fetchall()
        return [(row["key"], row["text_key"], row["vector"]) for row in rows]

    def embedding_owners(self, model: str) -> dict[str, tuple[str, int]]:
        """key -> (email id, vector size in bytes)."""
        with self.connect() as conn:
            rows = conn.execute("SELECT key, email_id, length(vector) AS size FROM embeddings WHERE model = ?", (model,)).fetchall()
        return {row["key"]: (row["email_id"], row["size"]) for row in rows}

    def delete_embeddings(self, model: str, keys: list[str]) -> None:
        with self.connect() as conn:
            conn.executemany("DELETE FROM embeddings WHERE key = ? AND model = ?", [(key, model) for key in keys])

    def save_embeddings(self, model: str, rows: list[tuple[str, str, str, bytes]]) -> None:
        """``rows`` are (key, email id, text key, vector bytes)."""
        with self.connect() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO embeddings(key, model, email_id, text_key, vector) VALUES (?, ?, ?, ?, ?)",
                [(key, model, email_id, text_key, vector) for key, email_id, text_key, vector in rows],
            )

    def has_embeddings(self) -> bool:
        with self.connect() as conn:
            return conn.execute("SELECT 1 FROM embeddings LIMIT 1").fetchone() is not None

    def embedding_vectors(self, model: str) -> list[tuple[str, bytes]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT email_id, vector FROM embeddings WHERE model = ?", (model,)).fetchall()
        return [(row["email_id"], row["vector"]) for row in rows]

    def embedding_version(self, model: str) -> str:
        """Changes whenever vectors for ``model`` are added or replaced."""
        with self.connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS n, MAX(rowid) AS last FROM embeddings WHERE model = ?", (model,)).fetchone()
        return f"{row['n']}:{row['last']}"

    # Fraud checks ------------------------------------------------------------------------------

    def trust_entries(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM fraud_trust ORDER BY kind, value").fetchall()
        return [dict(row) for row in rows]

    def set_trust(self, kind: str, value: str, verdict: str, *, source: str, note: str = "", at: str = "",
                  conn: sqlite3.Connection | None = None) -> None:
        with self._use(conn) as conn:
            conn.execute(
                """
                INSERT INTO fraud_trust(kind, value, verdict, source, note, created_at) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(kind, value) DO UPDATE SET verdict=excluded.verdict, source=excluded.source,
                    note=excluded.note, created_at=excluded.created_at
                """,
                (kind, value.lower(), verdict, source, note, at),
            )

    def remove_trust(self, kind: str, value: str, *, conn: sqlite3.Connection | None = None) -> bool:
        with self._use(conn) as conn:
            return conn.execute("DELETE FROM fraud_trust WHERE kind = ? AND value = ?", (kind, value.lower())).rowcount > 0

    def save_fraud_check(self, email_id: str, score: int, level: str, signals: list[dict], at: str, *, conn: sqlite3.Connection | None = None) -> None:
        with self._use(conn) as conn:
            conn.execute(
                """
                INSERT INTO fraud_checks(email_id, score, level, signals, checked_at) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(email_id) DO UPDATE SET score=excluded.score, level=excluded.level,
                    signals=excluded.signals, checked_at=excluded.checked_at
                """,
                (email_id, score, level, _dumps(signals), at),
            )

    def fraud_check(self, email_id: str, *, conn: sqlite3.Connection | None = None) -> dict[str, Any] | None:
        with self._use(conn) as conn:
            row = conn.execute("SELECT * FROM fraud_checks WHERE email_id = ?", (email_id,)).fetchone()
        if not row:
            return None
        return {**dict(row), "signals": _loads(row["signals"], [])}

    def keep_other_reading(self, email_id: str, other: OtherReading | None, *, conn: sqlite3.Connection) -> None:
        """Keep what an email says as it came (``OtherReading``), None when it is stored that way."""
        if other is None:
            conn.execute("DELETE FROM other_readings WHERE email_id = ?", (email_id,))
            return
        files = [{**asdict(att), "document_type": att.document_type.value, "extracted_fields": att.extracted_fields.to_dict(), "as_loaded": None}
                 for att in sorted(other.files, key=lambda att: att.filename)]  # as an email's own files are given
        conn.execute("INSERT OR REPLACE INTO other_readings(email_id, body_text, files) VALUES (?, ?, ?)", (email_id, _text(other.text), _dumps(files)))

    def other_reading(self, email_id: str) -> OtherReading | None:
        return next(iter(self.other_readings([email_id]).values()), None)

    def other_readings(self, email_ids: list[str] | None = None) -> dict[str, OtherReading]:
        """What these emails say as they came, those that were divided anew: all of them when none are named."""
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM other_readings").fetchall() if email_ids is None else _in_chunks(conn, "SELECT * FROM other_readings WHERE email_id IN ({})", email_ids)
        return {row["email_id"]: OtherReading(row["body_text"] or "", [
            AttachmentRecord(**{**att, "document_type": DocumentType(att["document_type"]), "extracted_fields": ExtractedFields.from_dict(att["extracted_fields"])})
            for att in _loads(row["files"], [])]) for row in rows}

    def flagged_counts(self) -> dict[str, int]:
        """Of the emails held as possible payment fraud, or whose latest check is caution or high: how many are held,
        how many have a caution, and how many the user has cleared since."""
        with self.connect() as conn:
            row = conn.execute(
                f"""
                SELECT COUNT(*) AS every, COALESCE(SUM(e.flags LIKE '%"fraud_cleared"%'), 0) AS cleared,
                       COALESCE(SUM({_HELD_SQL} OR (c.level = 'high' AND e.flags NOT LIKE '%"fraud_cleared"%')), 0) AS held
                FROM emails e LEFT JOIN fraud_checks c ON c.email_id = e.id WHERE c.level IN ('high', 'caution') OR {_HELD_SQL}
                """
            ).fetchone()
        return {"held": row["held"], "caution": row["every"] - row["held"] - row["cleared"], "cleared": row["cleared"], "all": row["every"]}

    def flagged(self, *, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        """Emails held as possible payment fraud, or whose latest check is caution or high: those the user cleared
        last, then the held ones, then the highest score first. ``level`` is "high" for one that is held, whatever its
        own check found (``checked``): a correction you saved can hold it too."""
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT e.id AS email_id, CASE WHEN {_HELD_SQL} THEN 'high' ELSE c.level END AS level, COALESCE(c.level, 'none') AS checked,
                       COALESCE(c.score, 0) AS score, COALESCE(c.signals, '[]') AS signals, e.subject, e.sender_name, e.sender_email,
                       e.received_at, e.flags, e.category
                FROM emails e LEFT JOIN fraud_checks c ON c.email_id = e.id
                WHERE c.level IN ('high', 'caution') OR {_HELD_SQL}
                ORDER BY e.flags LIKE '%"fraud_cleared"%', CASE WHEN {_HELD_SQL} OR c.level = 'high' THEN 0 ELSE 1 END, score DESC,
                         e.received_at DESC, e.id LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        return [{**dict(row), "signals": _loads(row["signals"], []), "flags": _loads(row["flags"], [])} for row in rows]

    def log_fraud(self, row: dict[str, Any], *, conn: sqlite3.Connection | None = None) -> None:
        with self._use(conn) as conn:
            conn.execute(
                """
                INSERT INTO fraud_log(at, email_id, event, level, score, sender_email, subject, signals, note)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row.get("at", ""),
                    row.get("email_id", ""),
                    row["event"],
                    row.get("level", ""),
                    row.get("score", 0),
                    row.get("sender_email", ""),
                    row.get("subject", ""),
                    _dumps(row.get("signals", [])),
                    row.get("note", ""),
                ),
            )

    def fraud_log(self, *, limit: int = 200, events: tuple[str, ...] = ()) -> list[dict[str, Any]]:
        sql = "SELECT * FROM fraud_log"
        params: list[Any] = []
        if events:
            sql += f" WHERE event IN ({', '.join('?' for _ in events)})"
            params.extend(events)
        sql += " ORDER BY id DESC LIMIT ?"
        with self.connect() as conn:
            rows = conn.execute(sql, [*params, limit]).fetchall()
        return [{**dict(row), "signals": _loads(row["signals"], [])} for row in rows]

    def sender_history(self, sender_email: str, *, exclude: str = "") -> int:
        """Emails from this address, other than ``exclude``, that the fraud check let through or the user said
        weren't fraud. A fraudster's first blocked attempt doesn't make the second one mail from someone the
        user already hears from."""
        with self.connect() as conn:
            return conn.execute(
                f"SELECT COUNT(*) AS n FROM emails WHERE lower(sender_email) = ? AND id != ? AND {_NOT_FLAGGED}",
                ((sender_email or "").lower(), exclude, *_NOT_FLAGGED_ARGS),
            ).fetchone()["n"]

    def domain_history(self, domain: str, *, exclude: str = "") -> int:
        """Emails from addresses at exactly this domain, other than ``exclude``, that the fraud check let
        through or the user said weren't fraud. A look-alike domain's own first email was flagged, so it
        doesn't make the domain one the user already hears from."""
        if not domain:
            return 0
        with self.connect() as conn:
            # All of them, counted in the index alone, and ``exclude`` taken off: its id is only in the email's own row.
            one = f"instr(sender_email, '@') > 0 AND lower(substr(sender_email, instr(sender_email, '@') + 1)) = ? AND {_NOT_FLAGGED}"
            return conn.execute(
                f"SELECT (SELECT COUNT(*) FROM emails WHERE {one}) - (SELECT COUNT(*) FROM emails WHERE id = ? AND {one}) AS n",
                (domain.lower(), *_NOT_FLAGGED_ARGS, exclude, domain.lower(), *_NOT_FLAGGED_ARGS),
            ).fetchone()["n"]

    def held_ids(self) -> list[str]:
        """The emails held as possible payment fraud (as ``fraud.attachments_locked`` decides), and those that were when
        they were deleted in Outlook (``held_gone``)."""
        with self.connect() as conn:
            return [row[0] for row in conn.execute(f"SELECT id FROM emails WHERE {_HELD_SQL} UNION SELECT email_id FROM held_gone ORDER BY 1")]

    def held_gone(self, email_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        """Of these emails, the ones that were held when they were deleted in Outlook: ``files`` and ``texts`` (the
        SHA-256 of each file, and of its text: ``held_text.text_key``), ``invoices``, and whether the user had marked it."""
        ids = list(email_ids)
        if not ids:
            return {}
        with self.connect() as conn:
            rows = _in_chunks(conn, "SELECT email_id, files, texts, invoices, marked FROM held_gone WHERE email_id IN ({})", ids)
        return {row["email_id"]: {**{key: set(_loads(row[key], [])) for key in ("files", "texts", "invoices")}, "marked": bool(row["marked"])}
                for row in rows}

    def cleared_ids(self) -> list[str]:
        """The emails the user marked Not fraud."""
        with self.connect() as conn:
            return [row["id"] for row in conn.execute("SELECT id FROM emails WHERE flags LIKE '%\"fraud_cleared\"%' ORDER BY id")]

    def undecided_ids(self) -> set[str]:
        """The held emails nobody has said are fraud (or not): one reported with This is fraud is decided."""
        with self.connect() as conn:
            return {row["id"] for row in conn.execute(f"SELECT id FROM emails WHERE {_HELD_SQL} AND flags NOT LIKE '%\"fraud_confirmed\"%'")}

    def held_mail(self) -> list[sqlite3.Row]:
        """What the emails held as possible payment fraud say, and who sent them when (``held_text.held_texts``); with
        ``gone`` 1 and its conversation's keys, one that was deleted in Outlook since."""
        with self.connect() as conn:
            return conn.execute(
                f"""SELECT id, subject, sender_name, sender_email, body_text, received_at, created_at, 0 AS gone, '[]' AS keys
                    FROM emails WHERE {_HELD_SQL}
                    UNION ALL SELECT email_id, subject, sender_name, sender_email, body_text, received_at, created_at, 1, keys FROM held_gone
                    ORDER BY 1"""
            ).fetchall()

    def mail_with_files(self, hashes: Iterable[str]) -> list[sqlite3.Row]:
        """The emails that have a file with one of these SHA-256s, a row for each: the hash, who sent it when, and
        whether it is held as possible payment fraud."""
        wanted = [digest for digest in dict.fromkeys(hashes) if digest][:400]
        if not wanted:
            return []
        with self.connect() as conn:
            marks = ", ".join("?" * len(wanted))
            return conn.execute(
                f"""SELECT a.sha256, e.id, e.sender_email, e.received_at, {_held_sql("e")} AS held
                    FROM attachments a JOIN emails e ON e.id = a.email_id WHERE a.sha256 IN ({marks})
                    UNION ALL SELECT f.value, g.email_id, g.sender_email, g.received_at, 1
                    FROM held_gone g, json_each(g.files) f WHERE f.value IN ({marks})
                    UNION SELECT f.value, e.id, e.sender_email, e.received_at, {_held_sql("e")}
                    FROM other_readings o JOIN emails e ON e.id = o.email_id, json_tree(o.files) f WHERE f.key = 'sha256' AND f.value IN ({marks})""",
                [*wanted, *wanted, *wanted],
            ).fetchall()

    def mail_since(self, received_at: str) -> Iterator[sqlite3.Row]:
        """The text of every email sent since then, and of every email attached to one, for finding who passes a held
        email on. Not the held emails themselves."""
        with self.connect() as conn:
            yield from conn.execute(
                f"SELECT id, sender_email, received_at, threading, body_text AS text FROM emails WHERE received_at >= ? AND NOT {_HELD_SQL}",
                (received_at,),
            )
            yield from conn.execute(
                f"""SELECT e.id, e.sender_email, e.received_at, e.threading, a.extracted_text AS text
                    FROM attachments a JOIN emails e ON e.id = a.email_id
                    WHERE a.extracted_text LIKE 'Forwarded message%' AND e.received_at >= ? AND NOT {_held_sql("e")}""",
                (received_at,),
            )

    def account_mail_before(self, received_at: str, *, exclude: str = "", sender: str = "", domain: str = "", limit: int = 30) -> list[str]:
        """The latest emails sent before then by an address, or by anyone at a domain, that name an account's last
        digits in their text or in a file, the latest first."""
        who = f"lower(e.sender_email) {_LIKE}" if domain else "lower(e.sender_email) = ?"
        with self.connect() as conn:
            rows = conn.execute(
                f"""SELECT e.id FROM emails e WHERE {who} AND e.received_at < ? AND e.id != ?
                      AND (e.body_text LIKE '%**%' OR e.body_text LIKE '%ending%' OR EXISTS (
                           SELECT 1 FROM attachments a WHERE a.email_id = e.id AND (a.extracted_text LIKE '%**%' OR a.extracted_text LIKE '%ending%')))
                      AND ({_AS_IT_CAME} IS NULL OR {_AS_IT_CAME} LIKE '%**%' OR {_AS_IT_CAME} LIKE '%ending%')
                    ORDER BY e.received_at DESC, e.id LIMIT ?""",
                (f"%@{_like_escape(domain.lower())}" if domain else sender.lower(), received_at, exclude, limit),
            ).fetchall()
        return [row["id"] for row in rows]

    def bills_before(self, received_at: str, *, sender: str = "", domain: str = "") -> int:
        """How many emails with a bill an address, or anyone at a domain, had sent by then. One that was divided anew counts
        whatever it is filed as: it can be doubted for one way of reading it, and the bills are then still no fewer."""
        with self.connect() as conn:
            return conn.execute(
                f"SELECT COUNT(*) FROM emails WHERE lower(sender_email) {_LIKE if domain else '= ?'} AND received_at < ? AND ((category = 'ap_invoice' AND {_NOT_FLAGGED}) OR id IN (SELECT email_id FROM other_readings))",
                (f"%@{_like_escape(domain.lower())}" if domain else sender.lower(), received_at, *_NOT_FLAGGED_ARGS),
            ).fetchone()[0]

    def account_was_known(self, last4: str, before: str, *, exclude: str = "") -> bool:
        """Whether an email from before then, neither held nor cautioned, or that you marked Not fraud, names an account
        with these last digits: the vendor's old account, which a held email may name too."""
        with self.connect() as conn:
            return conn.execute(
                f"""SELECT 1 FROM emails e WHERE e.received_at < ? AND e.id != ? AND NOT {_held_sql("e")}
                      AND (e.flags NOT LIKE '%"payment_caution"%' OR e.flags LIKE '%"fraud_cleared"%')
                      AND (e.body_text LIKE ? OR EXISTS (SELECT 1 FROM attachments a WHERE a.email_id = e.id AND a.extracted_text LIKE ?)
                           OR (e.flags LIKE '%"fraud_cleared"%' AND e.body_text || ' ' GLOB ?))
                      AND ({_AS_IT_CAME} IS NULL OR {_AS_IT_CAME} LIKE ? OR {_AS_IT_CAME} GLOB ?) LIMIT 1""",
                (before, exclude, *(f"%*{last4}%", f"%*{last4}%", digits := f"*[0-9][0-9][0-9][0-9]{last4}[^0-9]*"), f"%*{last4}%", digits),
            ).fetchone() is not None

    def number_was_known(self, written: Iterable[str], before: str, *, invoices: bool = False) -> bool:
        """Whether an email from before then, neither held nor cautioned, or that you marked Not fraud, has this number
        (written any of these ways) in its text or a file; with ``invoices``, or such an email of any day
        has it as an invoice's number."""
        ordinary = f"NOT {_held_sql('e')} AND (e.flags NOT LIKE '%\"payment_caution\"%' OR e.flags LIKE '%\"fraud_cleared\"%') AND ({_AS_IT_CAME} IS NULL OR instr({_AS_IT_CAME}, ?))"
        with self.connect() as conn:
            for number in sorted(written):
                if conn.execute(
                    f"""SELECT 1 FROM emails e WHERE e.received_at < ? AND {ordinary} AND (instr(e.body_text, ?) OR instr(e.subject, ?)
                          OR EXISTS (SELECT 1 FROM attachments a WHERE a.email_id = e.id AND instr(a.extracted_text, ?))) LIMIT 1""",
                    (before, number, number, number, number),
                ).fetchone():
                    return True
                if invoices and conn.execute(
                    f"""SELECT 1 FROM emails e WHERE {ordinary} AND (EXISTS (SELECT 1 FROM json_each(e.extracted, '$.invoice_numbers') WHERE value = ?)
                          OR EXISTS (SELECT 1 FROM attachments a, json_each(a.extracted_fields, '$.invoice_numbers') n WHERE a.email_id = e.id AND n.value = ?)) LIMIT 1""",
                    (number, number, number),
                ).fetchone():
                    return True
        return False

    def passing_on_held(self) -> list[str]:
        """The emails filed as passing on, or quoting, one held as possible payment fraud, as following it, or as giving
        its bank account."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM emails WHERE flags LIKE '%\"carries_held_mail\"%' OR flags LIKE '%\"quotes_held_mail\"%' "
                "OR flags LIKE '%\"follows_held_mail\"%' OR id IN (SELECT email_id FROM fraud_checks WHERE signals LIKE '%\"held_account\"%') ORDER BY id"
            )
            return [row["id"] for row in rows]

    def held_file_hashes(self) -> set[str]:
        """The SHA-256 of every file on an email held as possible payment fraud."""
        with self.connect() as conn:
            return {row["sha256"] for row in conn.execute(_HELD_FILES) if row["sha256"]}

    def hold_at_once(self, email_ids: Iterable[str], *, conn: sqlite3.Connection) -> list[str]:
        """Hold these emails as possible payment fraud before each is checked and filed again, which takes a while: from
        now on none of them opens or reaches the model. An earlier "Not fraud" is taken back. Which weren't held."""
        turned = []
        for email_id in email_ids:
            row = conn.execute("SELECT flags, category FROM emails WHERE id = ?", (email_id,)).fetchone()
            if row is None:
                continue
            was = _loads(row["flags"], [])
            flags = [flag for flag in was if flag != "fraud_cleared"]
            if "fraud_risk" not in flags and row["category"] != DocumentType.PAYMENT_INSTRUCTION_CHANGE.value:
                flags.append("fraud_risk")
                turned.append(email_id)
            if flags != was:
                conn.execute("UPDATE emails SET flags = ? WHERE id = ?", (_dumps(flags), email_id))
        return turned

    def email_ids_from(
        self, *, sender: str = "", domain: str = "", name: str | None = None, conn: sqlite3.Connection | None = None
    ) -> list[str]:
        """Emails from one address (under one sender's ``name``, when given), or from a domain and its subdomains."""
        with self._use(conn) as conn:
            if sender:
                rows = conn.execute(
                    "SELECT id FROM emails WHERE lower(sender_email) = ? AND (? IS NULL OR COALESCE(sender_name, '') = ? COLLATE NOCASE)",
                    (sender.lower(), name, name),
                ).fetchall()
            elif domain:
                domain = domain.lower()
                rows = conn.execute(
                    # Found in the index of who mail is from, without reading every email.
                    f"SELECT id FROM emails WHERE rowid IN (SELECT rowid FROM emails WHERE sender_email {_LIKE} OR sender_email {_LIKE}) ORDER BY rowid",
                    (f"%@{_like_escape(domain)}", f"%.{_like_escape(domain)}"),
                ).fetchall()
            else:
                return []
        return [row["id"] for row in rows]

    def sender_domains(self, *, limit: int = 12, cleared: bool = False) -> list[tuple[str, int]]:
        """The domains mail comes from, the most frequent first; ``limit`` -1 for all of them. ``cleared``: counting only
        mail the fraud check let through or that you said wasn't fraud."""
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT lower(substr(sender_email, instr(sender_email, '@') + 1)) AS domain, COUNT(*) AS n
                FROM emails WHERE instr(sender_email, '@') > 0 AND COALESCE(source, '') != 'demo'{f" AND {_NOT_FLAGGED}" if cleared else ""}
                GROUP BY domain ORDER BY n DESC, domain LIMIT ?
                """,
                (*(_NOT_FLAGGED_ARGS if cleared else ()), limit),
            ).fetchall()
        return [(row["domain"], row["n"]) for row in rows]

    def domains_first_heard(self) -> dict[str, str]:
        """When the first email from each domain came, the domain in lower case."""
        with self.connect() as conn:
            return dict(conn.execute(
                "SELECT lower(substr(sender_email, instr(sender_email, '@') + 1)), MIN(received_at) FROM emails "
                "WHERE instr(sender_email, '@') > 0 GROUP BY 1"))

    def domains_not_held(self) -> frozenset[str]:
        """Every domain that has sent mail which isn't held as possible payment fraud, the sample's too, in lower case."""
        with self.connect() as conn:
            return frozenset(row[0] for row in conn.execute(
                f"SELECT DISTINCT lower(substr(sender_email, instr(sender_email, '@') + 1)) FROM emails WHERE instr(sender_email, '@') > 0 AND NOT {_HELD_SQL}"))

    def vendor_heads(self) -> list[SimpleNamespace]:
        """What the vendor page tells whose an email is by (vendor_page.py), of every email that isn't held as possible
        payment fraud, the latest first: no text, and whether it is to enter in AP or brings a statement."""
        with self.connect() as conn:
            rows = conn.execute(
                f"""SELECT id, subject, sender_name, sender_email, reply_to, received_at, flags, category, threading, {_BRINGS_INVOICE} AS brings,
                           category = 'vendor_statement' OR EXISTS (SELECT 1 FROM attachments a WHERE a.email_id = emails.id AND a.document_type = 'vendor_statement') AS statement
                    FROM emails WHERE NOT {_HELD_SQL} ORDER BY received_at DESC, rowid DESC"""
            ).fetchall()
        out = []
        for row in rows:
            try:
                category = DocumentType(row["category"])
            except ValueError:
                category = DocumentType.OTHER
            out.append(SimpleNamespace(
                id=row["id"], subject=row["subject"] or "", sender_name=row["sender_name"] or "", sender_email=row["sender_email"] or "", reply_to=row["reply_to"] or "",
                received_at=row["received_at"] or "", flags=_loads(row["flags"], []), category=category, threading=_loads(row["threading"], {}) or {}, body_text="",
                brings=bool(row["brings"]), statement=bool(row["statement"]), quoted=""))
        return out

    def bodies_of(self, email_ids: list[str]) -> dict[str, str]:
        """The text of these emails."""
        with self.connect() as conn:
            return {row["id"]: row["body_text"] or "" for row in _in_chunks(conn, "SELECT id, body_text FROM emails WHERE id IN ({})", email_ids)}

    def naming_accounts(self, email_ids: list[str]) -> list[str]:
        """Those of these emails that name an account's last digits in their text or in a file, the latest first."""
        with self.connect() as conn:
            rows = _in_chunks(conn, """SELECT e.id, e.received_at FROM emails e WHERE e.id IN ({}) AND (e.body_text LIKE '%**%' OR e.body_text LIKE '%ending%'
                OR EXISTS (SELECT 1 FROM attachments a WHERE a.email_id = e.id AND (a.extracted_text LIKE '%**%' OR a.extracted_text LIKE '%ending%')))""", email_ids)
        return [row["id"] for row in sorted(rows, key=lambda row: row["received_at"] or "", reverse=True)]

    def open_tasks_of(self, email_ids: list[str]) -> list[dict[str, Any]]:
        """The open tasks of these emails, the first due first: id, email_id, title and due_date."""
        with self.connect() as conn:
            rows = _in_chunks(conn, "SELECT id, email_id, title, due_date FROM action_items WHERE status = 'open' AND email_id IN ({})", email_ids)
        return [dict(row) for row in sorted(rows, key=lambda row: (not row["due_date"], row["due_date"] or ""))]

    def with_signal(self, key: str) -> list[str]:
        """The emails whose fraud check found this signal, but for those you said are not fraud."""
        with self.connect() as conn:
            return [row[0] for row in conn.execute(
                """SELECT c.email_id FROM fraud_checks c JOIN emails e ON e.id = c.email_id WHERE c.signals LIKE ? AND e.flags NOT LIKE '%"fraud_cleared"%'""", (f'%"{key}"%',))]

    def filed_by_lessons(self, domain: str) -> list[str]:
        """The emails from a domain that a correction of another email filed (or that were corrected themselves)."""
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT id FROM emails WHERE lower(substr(sender_email, instr(sender_email, '@') + 1)) = ?
                   AND (flags LIKE '%"user_trained"%' OR model_status = 'corrected') ORDER BY received_at DESC, rowid""",
                (domain.lower(),),
            ).fetchall()
        return [row["id"] for row in rows]

    def names_at_domains(self, domains: set[str]) -> dict[str, str]:
        """Display names seen from trusted domains, so a stranger borrowing one stands out."""
        if not domains:
            return {}
        with self.connect() as conn:
            # In the order they first came: of a name with two addresses, the one that came last counts.
            rows = conn.execute(
                "SELECT sender_name, sender_email FROM emails WHERE sender_name != '' GROUP BY sender_name, sender_email ORDER BY MIN(rowid)").fetchall()
        out = {}
        for row in rows:
            address = (row["sender_email"] or "").lower()
            if address.rsplit("@", 1)[-1] in domains:
                out[(row["sender_name"] or "").strip().lower()] = address
        return out


def _delete_email_rows(conn: sqlite3.Connection, emails: str, params: list | tuple = (), *, keep=frozenset()) -> None:
    """Delete every ``EMAIL_ROWS`` row about the emails ``emails`` names (a SELECT of ids, or "?" marks for
    ``params``), except the tables in ``keep``."""
    files = f"SELECT id FROM attachments WHERE email_id IN ({emails})"
    for table, key in EMAIL_ROWS:
        if table not in keep:
            conn.execute(f"DELETE FROM {table} WHERE {key} IN ({files if key == 'attachment_id' else emails})", params)


def _keep_held(conn: sqlite3.Connection, email_id: str) -> None:
    """Keep what tells a copy of a held email from other mail (``held_gone``), before the email is deleted."""
    from controller_inbox.held_text import text_key

    row = conn.execute("SELECT * FROM emails WHERE id = ?", (email_id,)).fetchone()
    files = conn.execute("SELECT sha256, extracted_text FROM attachments WHERE email_id = ?", (email_id,)).fetchall()
    for came in conn.execute("SELECT files FROM other_readings WHERE email_id = ?", (email_id,)):
        files += _loads(came["files"], [])
    keys = conn.execute("SELECT value FROM email_keys WHERE email_id = ? AND kind IN ('thread', 'msg')", (email_id,)).fetchall()
    conn.execute(
        """INSERT OR REPLACE INTO held_gone (email_id, subject, sender_name, sender_email, body_text, received_at, created_at,
               files, texts, invoices, keys, marked, gone_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            email_id, row["subject"], row["sender_name"], row["sender_email"], row["body_text"], row["received_at"], row["created_at"],
            _dumps(sorted({file["sha256"] for file in files if file["sha256"]})),
            _dumps(sorted({key for file in files if (key := text_key(file["extracted_text"]))})),
            _dumps(_loads(row["extracted"], {}).get("invoice_numbers") or []),
            _dumps(sorted({key["value"] for key in keys})),
            int("fraud_confirmed" in _loads(row["flags"], [])), _now(),
        ),
    )


def _in_chunks(conn: sqlite3.Connection, sql: str, values: list[str]) -> list[sqlite3.Row]:
    """``sql`` with its "{}" filled with "?" marks for ``values``, run a few hundred values at a time."""
    values = list(dict.fromkeys(values))
    rows: list[sqlite3.Row] = []
    for at in range(0, len(values), 400):
        chunk = values[at : at + 400]
        rows += conn.execute(sql.format(", ".join("?" * len(chunk))), chunk).fetchall()
    return rows


def _shown_meetings(conn: sqlite3.Connection, rows: list[sqlite3.Row], *, outlook: bool) -> list[sqlite3.Row]:
    """The meeting rows the calendar shows, of ``rows`` (joined to their email's flags and category): Outlook's
    (when ``outlook``) unless it is Outlook's own copy of an invitation on held mail; an invitation's when it isn't on
    held mail, the meeting isn't on Outlook's calendar, and its email's word on the meeting counts
    (``_invite_winners``)."""
    invited = [row["uid"] for row in rows if row["source"] == "invite"]
    word = _invite_winners(conn, invited)
    on_outlook: set[str] = set()
    held: dict[tuple[str, str], set[str]] = {}
    if outlook:
        sql = "SELECT DISTINCT uid FROM meetings WHERE source = 'outlook' AND calendar = '' AND uid IN ({})"
        on_outlook = {row["uid"] for row in _in_chunks(conn, sql, invited)}
        # Declined or deleted in Outlook: not on its calendar, so not on this one.
        on_outlook |= {row["uid"] for row in _in_chunks(conn, "SELECT uid FROM outlook_dropped WHERE uid IN ({})", invited)}
        sql = """SELECT m.uid, m.start, m.organizer, m.sender, m.recurring, m.source AS kind, e.id AS email, e.sender_email, e.sender_name,
                        'invite' AS source, e.flags AS email_flags, e.category AS email_category
                 FROM meetings m LEFT JOIN emails e ON e.id = m.email_id WHERE m.source IN ('invite', 'held') AND m.uid IN ({})"""
        # Only the rows that may be held are read (each is checked below): not every row of every update of a series.
        sql += f""" AND (m.source = 'held' OR e.category = '{DocumentType.PAYMENT_INSTRUCTION_CHANGE.value}' OR e.flags LIKE '%"fraud_risk"%')"""
        for row in _in_chunks(conn, sql, [row["uid"] for row in rows if row["source"] == "outlook"]):
            # What a held invitation named: its email held, or gone (deleted) with only that left.
            if _held_invite(row) or (row["kind"] == "held" and row["email"] is None):
                # Outlook's copy of an invitation is organized by whoever it names as organizer, or by its sender:
                # Outlook gives that person's name (or address), which is matched.
                who = _who(row["organizer"]) | _who(row["sender"]) | _who(row["sender_email"]) | _who(row["sender_name"])
                held.setdefault((row["uid"], row["start"]), set()).update(who)
                if row["recurring"]:
                    # Outlook expands a repeating request itself, with no end, and further on than the weeks the
                    # invitation was read for: every week of it is its copy.
                    held.setdefault((row["uid"], ""), set()).update(who)
    # One meeting on a shared calendar and on the user's own (or in an invitation sent to them) shows once, as theirs.
    shared = [row["uid"] for row in rows if row["source"] == "outlook" and row["calendar"]] if outlook else []
    sql = "SELECT uid, start, recurring FROM meetings WHERE source = 'outlook' AND calendar = '' AND uid IN ({})"
    own = {(row["uid"], row["start"] if row["recurring"] else "") for row in _in_chunks(conn, sql, shared)}
    own |= {(row["uid"], "") for row in rows if shared and row["source"] == "invite" and not _held_invite(row) and row["uid"] not in on_outlook and word.counts(row)}
    replaced = _older_files(conn, rows)
    out = []
    for row in rows:
        if row["source"] == "held" or (row["source"] == "invite" and row["id"] in replaced):
            continue
        if row["source"] == "outlook" and row["calendar"] and {(row["uid"], ""), (row["uid"], row["start"])} & own:
            continue
        if row["source"] == "outlook" and (not outlook or _held_copy(row, held)):
            continue
        if row["source"] == "invite" and (_held_invite(row) or row["uid"] in on_outlook or not word.counts(row)):
            continue
        out.append(row)
    return out


_CLIP = when_used(r"(?im)^X-CLIP(START|END):(\d{8})(?:T(\d{6}))?")
_CALENDAR_ID = when_used(r"(?im)^X-WR-RELCALID:\s*(\S+)")


def _older_files(conn: sqlite3.Connection, rows: list[sqlite3.Row]) -> set[str]:
    """The ids of the meetings, of ``rows``, from a calendar file that a later file of the same calendar replaces
    (Outlook's Save Calendar, Google's export): saved again next month, its meetings are listed as that one has them,
    and one deleted since is gone. The same calendar is one with the same id in the file (X-WR-RELCALID), or, in files
    that give none, the same name and a meeting in both; and from the same sender. Outlook says which days a file is
    for (X-CLIPSTART, X-CLIPEND: ``_clip_days``): on the days a later one leaves out, the earlier one still counts."""
    ours = [row for row in rows if row["source"] == "invite" and row["calendar"]]
    if not ours:
        return set()
    names = sorted({row["calendar"] for row in ours})
    files = [dict(row) for row in _in_chunks(conn, """
        SELECT m.email_id, m.calendar, MAX(m.sender) AS sender, MAX(m.received) AS received, MIN(m.first_seen) AS first_seen, 'invite' AS source,
               e.flags AS email_flags, e.category AS email_category
        FROM meetings m JOIN emails e ON e.id = m.email_id WHERE m.source = 'invite' AND m.calendar IN ({})
        GROUP BY m.email_id, m.calendar""", names)]
    if len(files) < 2:
        return set()
    heads: dict[str, str] = {}
    for row in _in_chunks(conn, "SELECT email_id, substr(extracted_text, 1, 4000) AS head FROM attachments WHERE email_id IN ({})", [one["email_id"] for one in files]):
        if "VCALENDAR" in (row["head"] or ""):
            heads[row["email_id"]] = row["head"]
    for one in files:
        head = heads.get(one["email_id"], "")
        one["days"] = _clip_days(_CLIP.findall(head))
        one["cal_id"] = found.group(1) if (found := _CALENDAR_ID.search(head)) else ""

    def same(a: dict, b: dict) -> bool:
        if a["calendar"] != b["calendar"] or a["sender"] != b["sender"]:
            return False
        if a["cal_id"] and b["cal_id"]:
            return a["cal_id"] == b["cal_id"]
        return conn.execute("""SELECT 1 FROM meetings x JOIN meetings y ON y.uid = x.uid AND y.source = 'invite' AND y.email_id = ?
                               WHERE x.source = 'invite' AND x.email_id = ? LIMIT 1""", (a["email_id"], b["email_id"])).fetchone() is not None

    later: dict[str, list[dict]] = {}
    for one in files:
        later[one["email_id"]] = [other for other in files if other is not one and not _held_invite(other)
                                  and (other["received"], other["first_seen"]) > (one["received"], one["first_seen"]) and same(one, other)]
    return {row["id"] for row in ours for other in later.get(row["email_id"], ()) if _in_clip(row["start"], other["days"])}


def _clip_days(found: list[tuple[str, str, str]]) -> dict[str, tuple[str, str]]:
    """The time a calendar file begins and ends at (``START``, ``END``), each in UTC and as the day that begins there:
    Outlook writes the midnight of the calendar's own time zone, so "20261001T040000Z" is the end of September 30 in
    New York, and "20260930T150000Z" is it in Tokyo. A file that gives only days has its last day in it."""
    out = {}
    for side, day, clock in found:
        try:
            at = datetime.strptime(day + (clock or "000000"), "%Y%m%d%H%M%S")
        except ValueError:
            continue
        if not clock and side.upper() == "END":
            at += timedelta(days=1)
        out[side.upper()] = (at.isoformat(), (at + timedelta(hours=12)).date().isoformat())
    return out


def _in_clip(start: str, days: dict[str, tuple[str, str]]) -> bool:
    """Whether a meeting that starts at ``start`` (UTC; a date, for a whole day) is in the time a file is for."""
    whole_day = len(start) <= 10
    begins, ends = days.get("START", ("", ""))[whole_day], days.get("END", ("9999", "9999"))[whole_day]
    return begins <= start[:19] < ends


@dataclass
class _Word:
    """Whose invitation counts for each meeting (``_invite_winners``). A meeting is a UID and the domain of its
    organizer (``_meeting_of``): another domain's invitation with the same UID is a meeting of its own."""

    group: dict[tuple[str, str], str] = field(default_factory=dict)  # (uid, email): the meeting its word is about
    series: dict[tuple[str, str], str] = field(default_factory=dict)  # (uid, domain): the email whose series counts
    series_emails: dict[str, set[str]] = field(default_factory=dict)  # uid: the emails naming its series
    occurrences: dict[tuple[str, str, str], str] = field(default_factory=dict)  # (uid, domain, occurrence): whose word counts
    replaced: dict[tuple[str, str], list[str]] = field(default_factory=dict)  # (uid, domain): occurrences a later word replaces

    def counts(self, row: sqlite3.Row) -> bool:
        uid, email_id = row["uid"], row["email_id"]
        domain = self.group.get((uid, email_id), "")
        if email_id in self.series_emails.get(uid, ()):
            if self.series.get((uid, domain)) != email_id:
                return False
            # The series' own row for an occurrence that a later word on that occurrence alone replaces.
            start = row["occurrence"] or row["start"]
            return not any(_same_occurrence(start, occurrence) for occurrence in self.replaced.get((uid, domain), ()))
        return self.occurrences.get((uid, domain, row["occurrence"])) == email_id


def _same_occurrence(start: str, occurrence: str) -> bool:
    """Whether an occurrence starting at ``start`` is the one ``occurrence`` names: its start, or (from an Outlook
    .msg, which says only the day) its day, read in this computer's time zone as Outlook writes it."""
    if start == occurrence:
        return True
    if len(occurrence) != 10 or "T" not in start:
        return False
    try:
        return datetime.fromisoformat(start).astimezone().date().isoformat() == occurrence
    except ValueError:
        return False


def _owner(sender: str | None, organizer: str | None) -> tuple[str, bool]:
    """The organizer's domain an invitation is about (its ORGANIZER's, else its sender's when it names none), and
    whether it is that domain's own (sent from it), not a forward of it. A file with no sender is one the user dropped
    in the drop folder: their own copy of the organizer's invitation, counted as the organizer's. At a free-mail
    domain (gmail.com), where anyone can have an address, it is the whole address: another gmail.com user is
    someone else."""
    named, sent = _party(organizer), _party(sender)
    if not named:
        return sent, True
    return named, sent == named or not sent


def _party(text: str | None) -> str:
    """Who sent or organized an invitation, as meetings are told apart: the domain of the address, or the whole
    address at a free-mail domain."""
    from controller_inbox.fraud import FREEMAIL

    domain = _address_domain(text)
    return (_address(text) or domain) if domain and domain in FREEMAIL else domain


def _meeting_of(sender: str | None, organizer: str | None) -> str:
    """Which meeting an invitation's word is about: its organizer's domain when it is that domain's own, else that
    domain and the domain that forwarded it ("vendor.com|taz.com"). A forward only updates the forwards from its own
    sending domain: someone else claiming the same organizer (a forged ORGANIZER) is a meeting of their own."""
    domain, theirs = _owner(sender, organizer)
    return domain if theirs else f"{domain}|{_party(sender)}"


def _invite_winners(conn: sqlite3.Connection, uids: list[str]) -> _Word:
    """For each meeting, the email whose invitation counts, and for each occurrence of a repeating one an update to
    that occurrence alone (a RECURRENCE-ID: one week moved or cancelled) replaces.

    A meeting is its UID and its organizer's domain (``_meeting_of``): the invitations whose ORGANIZER is in one domain
    and sent from it are one meeting, decided among themselves, and another domain's invitation with the same UID (a
    lookalike's, however dated and however many) is a meeting of its own that never moves, renames or cancels it. A
    forward (sent from another domain than its ORGANIZER's) is its organizer's meeting as that forwarding domain has it:
    another domain's "forward" of it (a forged ORGANIZER) is a meeting of its own, and all of them give way once the
    organizer's own invitation is here. Of the invitations that count, the highest SEQUENCE, then the latest, decides the series;
    likewise for each occurrence, from invitations naming that occurrence alone, when not older than the series (the
    whole series sent again since carries its weeks moved or cancelled itself). Held mail never counts."""
    rows = _in_chunks(
        conn,
        """
        SELECT m.uid, m.email_id, m.occurrence, MAX(m.sequence) AS sequence, MAX(m.received) AS received, MIN(m.first_seen) AS first_seen,
               MAX(m.sender) AS sender, MAX(m.organizer) AS organizer, 'invite' AS source,
               e.flags AS email_flags, e.category AS email_category
        FROM meetings m LEFT JOIN emails e ON e.id = m.email_id
        WHERE m.source = 'invite' AND m.uid IN ({})
        GROUP BY m.uid, m.email_id, m.occurrence
        ORDER BY m.uid, m.email_id, m.occurrence
        """,
        uids,
    )
    word = _Word()
    groups: dict[tuple[str, str], list[sqlite3.Row]] = {}
    for row in rows:
        uid, email_id = row["uid"], row["email_id"]
        if not row["occurrence"]:
            word.series_emails.setdefault(uid, set()).add(email_id)
        if _held_invite(row):
            continue
        if (uid, email_id) not in word.group:
            # One email's word is about one meeting: the one its series (or its first row) names.
            word.group[(uid, email_id)] = _meeting_of(row["sender"], row["organizer"])
        groups.setdefault((uid, word.group[(uid, email_id)]), []).append(row)
    # The organizers whose own invitation of a meeting's series is here: forwards of it no longer count. (Their word
    # on one week alone leaves a forward's series standing, with that week as they say.)
    present = {(uid, meeting) for (uid, meeting), said in groups.items() if "|" not in meeting and any(not row["occurrence"] for row in said)}
    owners: dict[tuple[str, str], sqlite3.Row] = {}
    for key, said in groups.items():
        uid = key[0]
        if "|" in key[1] and (uid, key[1].partition("|")[0]) in present:
            continue
        series = [row for row in said if not row["occurrence"]]
        owner = _latest(series) if series else None
        if owner is not None:
            word.series[key] = owner["email_id"]
            owners[key] = owner
        weeks: dict[str, list[sqlite3.Row]] = {}
        for row in said:
            if row["occurrence"] and row["email_id"] not in word.series_emails.get(uid, ()):
                # Not older than the series: at the same SEQUENCE (Outlook numbers a moved week and the cancelling
                # of the whole series alike), the later word counts.
                if owner is None or _word_order(row) >= _word_order(owner):
                    weeks.setdefault(row["occurrence"], []).append(row)
        for occurrence, about in weeks.items():
            word.occurrences[(uid, key[1], occurrence)] = _latest(about)["email_id"]
            word.replaced.setdefault(key, []).append(occurrence)
    # The organizer's own word on one week of a series known only from a forward: that week of the forward's series
    # (the first forwarding domain's) is as the organizer says.
    for (uid, meeting), said in groups.items():
        if "|" in meeting or (uid, meeting) in present:
            continue
        forwards = sorted((key for key in owners if key[0] == uid and key[1].partition("|")[0] == meeting and "|" in key[1]),
                          key=lambda key: (owners[key]["first_seen"] or "", key[1]))
        if not forwards:
            continue
        first = forwards[0]
        for (occ_uid, occ_meeting, occurrence), email_id in word.occurrences.items():
            if (occ_uid, occ_meeting) == (uid, meeting):
                sequence = max((row["sequence"] or 0) for row in said if row["email_id"] == email_id)
                if sequence >= (owners[first]["sequence"] or 0):
                    word.replaced.setdefault(first, []).append(occurrence)
    return word


def _word_order(row: sqlite3.Row) -> tuple:
    """Which of two invitations of one meeting is the later word: the higher SEQUENCE, then the later received."""
    return (row["sequence"] or 0, row["received"] or "", row["first_seen"] or "")


def _latest(rows: list[sqlite3.Row]) -> sqlite3.Row:
    """Of one organizer's invitations of a meeting, the one that counts: the highest SEQUENCE (an update or a
    cancellation), then the latest."""
    return max(rows, key=lambda row: (row["sequence"] or 0, row["received"] or "", row["first_seen"] or "", row["email_id"]))


def _held_copy(row: sqlite3.Row, held: dict[tuple[str, str], set[str]]) -> bool:
    """Whether an Outlook meeting is Outlook's own copy of a held invitation: tentative (as Outlook adds a meeting
    request it was sent), at the time the invitation gave, and organized by the name or address it gave. Another
    meeting with the same UID (a spoof naming the CEO's real board meeting) stays. (A marker kept before its time
    was, "", stands for any time.)"""
    if (row["busy"] or "") != "tentative":
        return False
    named = held.get((row["uid"], row["start"]), set()) | held.get((row["uid"], ""), set())
    return bool(_who(row["organizer"]) & named)


def _named(name: str | None, address: str | None) -> str:
    """"Dana Ortiz <dana@taz.com>" from a name and an address, either of which may be missing."""
    name, address = " ".join((name or "").split()), (address or "").strip()
    return f"{name} <{address}>" if name and address else name or address


def _hold(conn: sqlite3.Connection, email_id: str, named: list[tuple[str, str, str, bool]], sender: str) -> None:
    """Keep only which meetings a held email's invitation named: each one's UID and start, who it says organized it,
    whether it repeats, and who sent it (to tell Outlook's own tentative copy of it from another meeting with its
    UID). Nothing it says about the meeting. They stay when the email is deleted (``delete_emails``)."""
    seen: dict[tuple[str, str, str], bool] = {}
    for uid, start, organizer, recurring in named:
        key = (uid, start, organizer or "")
        seen[key] = seen.get(key, False) or bool(recurring)
    conn.executemany(
        """INSERT OR REPLACE INTO meetings (id, uid, source, start, "end", email_id, organizer, sender, recurring)
           VALUES (?, ?, 'held', ?, '', ?, ?, ?, ?)""",
        [("held-" + hashlib.sha256(f"{email_id}|{uid}|{start}".encode()).hexdigest()[:20], uid, start, email_id, organizer, sender, int(recurring))
         for (uid, start, organizer), recurring in list(seen.items())[:MAX_INVITE_ROWS]],
    )


def _who(text: str | None) -> set[str]:
    """Who "Maya Chen <maya@taz.com>", "maya@taz.com" or "Maya Chen" names, as lowercased name and address."""
    value = (text or "").strip()
    address = _address(value)
    name = " ".join(value.rpartition("<")[0].replace('"', "").split()).lower() if "<" in value else ("" if address else " ".join(value.split()).lower())
    return {part for part in (address, name) if part}


def _address(text: str | None) -> str:
    """The address in "Name <address>" or an address, lowercased; "" when there is none."""
    value = text or ""
    if "<" in value:
        value = value.rpartition("<")[2].partition(">")[0]
    value = value.strip().lower()
    value = value[7:] if value.startswith("mailto:") else value
    return value if "@" in value else ""


def _address_domain(text: str | None) -> str:
    """The domain of an address, or of "Name <address>"."""
    value = text or ""
    if "<" in value:
        value = value.rpartition("<")[2].partition(">")[0]
    return value.strip().rpartition("@")[2].lower() if "@" in value else ""


# Mail held as possible payment fraud, as fraud.attachments_locked decides it, in SQL over the emails table.
_HELD_SQL = (
    "((flags LIKE '%\"fraud_risk\"%' OR category = 'payment_instruction_change') AND flags NOT LIKE '%\"fraud_cleared\"%')"
)

# A correction to "Payment instruction change" on an email you then said is not fraud: your later word wins, so it no
# longer holds that sender's mail, and what you had taught about them before it counts again.
_TAKEN_BACK = (
    "(corrected_category = 'payment_instruction_change' AND COALESCE((SELECT f.event = 'marked_safe' AND f.at >= corrections.created_at"
    " FROM fraud_log f WHERE f.email_id = corrections.email_id AND f.event IN ('marked_safe', 'marked_fraud') ORDER BY f.id DESC LIMIT 1), 0))"
)

# The corrections that count for other mail: your latest word on each email, unless you took it back.
_TEACHES = (
    f"(COALESCE(forgotten_at, '') = '' AND NOT {_TAKEN_BACK} AND NOT EXISTS (SELECT 1 FROM corrections later WHERE later.email_id = corrections.email_id"
    f" AND later.rowid > corrections.rowid AND NOT {_TAKEN_BACK.replace('corrections.', 'later.').replace('(corrected_category', '(later.corrected_category')}))"
)

# The quick filters above the workspace's mail lists (static/ui/lists.js, ``mailFilters``), for a list too long to be
# sent whole: what each keeps, as the page decides it for the rows it has.
QUICK_FILTERS = {
    "high": "importance IN ('critical', 'high')",
    "files": "EXISTS (SELECT 1 FROM attachments a WHERE a.email_id = emails.id)",
    # Only a row with a figure somewhere is worked out in full (``_shows_amount``): the others can't show one.
    "money": "CASE WHEN json_valid(extracted) AND (json_array_length(extracted, '$.amounts') > 0 OR json_extract(extracted, '$.payable') IS NOT NULL"
    " OR json_extract(extracted, '$.taught.total.value') IS NOT NULL) THEN shows_amount(extracted, category) ELSE 0 END",
    "tasks": "EXISTS (SELECT 1 FROM action_items t WHERE t.email_id = emails.id AND t.status = 'open')",
    "flagged": f"({_HELD_SQL} OR flags LIKE '%\"payment_caution\"%')",
}

# Mail still to deal with: not marked done, and not put away until later (later.py).
_TO_DO_SQL = "COALESCE(done_at, '') = '' AND COALESCE(later_until, '') = ''"
# An invoice still to code (``e`` the emails): its email isn't marked done, and nor is every bill it brings, one by one.
_TO_CODE_SQL = (
    "(COALESCE(e.done_at, '') = '' AND (SELECT COUNT(*) FROM bill_marks b WHERE b.email_id = e.id) < "
    "MAX(1, CASE WHEN json_valid(e.extracted) THEN COALESCE(json_extract(e.extracted, '$.several'), 0) ELSE 0 END))"
)
# The tasks that ask for a phone call before a payment (actions.py): done only when the user ticks them or answers the check.
_PHONE_SOURCES = ("fraud_rule", "caution_rule")
_PHONE_CHECKS = f"({', '.join(repr(source) for source in _PHONE_SOURCES)})"
# An email you said is fraud: its check is answered, so "Don't pay or reply" is done with it as any other task is.
_SAID_FRAUD = "flags LIKE '%\"fraud_confirmed\"%'"
_GOES_WITH_DONE = (
    f"(COALESCE(source, '') NOT IN {_PHONE_CHECKS} OR "
    f"(source = 'fraud_rule' AND EXISTS (SELECT 1 FROM emails e WHERE e.id = action_items.email_id AND e.{_SAID_FRAUD})))"
)


def _goes_with_done(source: str, flags: list[str]) -> bool:
    """``_GOES_WITH_DONE`` for a task in hand."""
    return source not in _PHONE_SOURCES or (source == "fraud_rule" and "fraud_confirmed" in flags)


def _held_sql(alias: str) -> str:
    """``_HELD_SQL`` for the emails table under another name in a query (``e`` in ``FROM emails e``)."""
    return _HELD_SQL.replace("flags", f"{alias}.flags").replace("category", f"{alias}.category")


# What an email that was divided anew says as it came, NULL for any other. An account that only its other reading gives is not
# one its reader has seen before: another mail program may not have shown it.
_AS_IT_CAME = "(SELECT o.body_text || ' ' || o.files || ' ' FROM other_readings o WHERE o.email_id = e.id)"

# The SHA-256 of every file on a held email, or on one that was held when it was deleted (``held_gone``).
_HELD_FILES = f"""SELECT h.sha256 FROM attachments h JOIN emails e ON e.id = h.email_id WHERE {_held_sql("e")}
    UNION SELECT f.value FROM held_gone g, json_each(g.files) f
    UNION SELECT f.value FROM other_readings o JOIN emails e ON e.id = o.email_id, json_tree(o.files) f WHERE f.key = 'sha256' AND {_held_sql("e")}"""


def _held_invite(row: sqlite3.Row) -> bool:
    """An invitation whose email is held as possible payment fraud (as fraud.attachments_locked decides)."""
    if row["source"] != "invite" or row["email_flags"] is None:
        return False
    return _held_flags(row["email_flags"], row["email_category"])


@lru_cache(maxsize=4096)
def _held_flags(flags_text: str, category: str | None) -> bool:
    """``_held_invite`` for an email's flags as stored and its category: worked out once for each, not for each of
    the hundreds of rows a repeating invitation has."""
    flags = _loads(flags_text, [])
    if "fraud_cleared" in flags:
        return False
    return "fraud_risk" in flags or category == DocumentType.PAYMENT_INSTRUCTION_CHANGE.value


def _meeting_row(row: sqlite3.Row) -> dict[str, Any]:
    out = {key: row[key] for key in row.keys() if key not in {"email_flags", "email_category"}}
    out.update(attendees=_loads(row["attendees"], []), all_day=bool(row["all_day"]), private=bool(row["private"]), cancelled=bool(row["cancelled"]), recurring=bool(row["recurring"]))
    return out


def _coding_from_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "email_id": row["email_id"],
        "status": row["status"],
        "codes": _loads(row["codes"], []),
        "others": _loads(row["others"], []),
        "unlisted": _loads(row["unlisted"], []),
        "signature": row["signature"] or "",
        "decided_at": row["decided_at"] or "",
        "checked_at": row["checked_at"] or "",
    }


def _ids(stored: str | None) -> list[str]:
    try:
        return [str(item) for item in json.loads(stored or "[]")]
    except ValueError:
        return []


def _waits_for_a_check(flags: list[str], category: str | None) -> bool:
    """Whether an email is filed as possible payment fraud, or as passing such an email on: its other tasks wait until
    that is cleared."""
    return "fraud_risk" in flags or "carries_held_mail" in flags or category == DocumentType.PAYMENT_INSTRUCTION_CHANGE.value


def _action_from_row(row: sqlite3.Row) -> ActionItem:
    return ActionItem(
        id=row["id"],
        email_id=row["email_id"],
        title=row["title"],
        detail=row["detail"] or "",
        due_date=row["due_date"],
        priority=Importance(row["priority"]),
        status=ActionStatus(row["status"]),
        source=row["source"] or "body",
        created_at=row["created_at"] or "",
        bill=row["bill"] or "",
    )


# Ids bound in one IN (...): well under SQLite's limit on variables in a statement (999 before 3.32).
_IN_CHUNK = 500


def _chunks(items: list) -> Iterator[list]:
    for start in range(0, len(items), _IN_CHUNK):
        yield items[start : start + _IN_CHUNK]


# What a list or a count doesn't need of an email and its files: what they say, who it was sent to and what was read in
# the files. A mailbox's texts are a hundred megabytes, which Today read at every opening, for thousands of emails with
# an open task.
_NOT_BRIEF = {"emails": {"body_text", "threading"}, "attachments": {"extracted_text", "extracted_fields", "classification_reasons"}}


def _columns(conn: sqlite3.Connection, table: str, brief: bool) -> str:
    """What to read of ``table``: all of it, or with ``brief`` its ``_NOT_BRIEF`` columns empty. The others are asked of
    the table, so one added to it is never left out here."""
    if not brief:
        return "*"
    names = [row["name"] for row in conn.execute(f"PRAGMA table_info({table})")]
    return ", ".join(f"'' AS {name}" if name in _NOT_BRIEF[table] else name for name in names)


def _hydrate(conn: sqlite3.Connection, rows: list[sqlite3.Row], *, brief: bool = False) -> list[EmailRecord]:
    """The emails for these ``emails`` rows, in their order, with their files (by name), tasks (soonest due, then
    most urgent), page readings and fixes: a few queries for all of them, not a few for each. ``brief``: rows read
    without ``_NOT_BRIEF``, and the files without their text and what was read in it."""
    if not rows:
        return []
    ids = list(dict.fromkeys(row["id"] for row in rows))
    attachments: dict[str, list[sqlite3.Row]] = {}
    actions: dict[str, list[sqlite3.Row]] = {}
    of_files = _columns(conn, "attachments", brief)
    for chunk in _chunks(ids):
        marks = ", ".join("?" for _ in chunk)
        for item in conn.execute(
            f"SELECT {of_files} FROM attachments WHERE email_id IN ({marks}) ORDER BY filename, rowid", chunk
        ).fetchall():
            attachments.setdefault(item["email_id"], []).append(item)
        for item in conn.execute(
            f"SELECT * FROM action_items WHERE email_id IN ({marks})"
            # The call to make before paying comes first until it is made, also when the email asked for the money by yesterday.
            f" ORDER BY source = 'caution_rule' AND status = 'open' DESC, due_date IS NULL, due_date, {_PRIORITY_ORDER}, rowid",
            chunk,
        ).fetchall():
            actions.setdefault(item["email_id"], []).append(item)
    file_ids = [] if brief else [item["id"] for items in attachments.values() for item in items]
    readings = _readings_for(conn, file_ids)
    fixes = _fixes_for(conn, file_ids)
    return [
        _email_from_rows(row, attachments.get(row["id"], []), actions.get(row["id"], []), readings, fixes, brief=brief) for row in rows
    ]


def _readings_for(conn: sqlite3.Connection, attachment_ids: list[str]) -> dict[str, dict[int, dict]]:
    """Attachment id -> page -> its stored vision reading."""
    if not attachment_ids:
        return {}
    rows = []
    for chunk in _chunks(attachment_ids):
        marks = ", ".join("?" for _ in chunk)
        rows.extend(conn.execute(f"SELECT * FROM page_readings WHERE attachment_id IN ({marks}) ORDER BY page", chunk).fetchall())
    from controller_inbox.vision import refused

    out: dict[str, dict[int, dict]] = {}
    for row in rows:
        if not refused(row["model_text"]):  # "I can't read this image", kept as the page's text by an older version
            out.setdefault(row["attachment_id"], {})[int(row["page"])] = {key: row[key] for key in row.keys()}
    return out


def _first_readings(conn: sqlite3.Connection, email_id: str) -> dict[str, tuple[str, str, str]]:
    """Attachment id -> (sha256, its text as stored, that text as get_email shows it) for the email's files."""
    rows = conn.execute("SELECT id, sha256, extracted_text FROM attachments WHERE email_id = ?", (email_id,)).fetchall()
    ids = [row["id"] for row in rows]
    readings = _readings_for(conn, ids)
    fixes = _fixes_for(conn, ids)
    out = {}
    for row in rows:
        text, sha = row["extracted_text"] or "", row["sha256"] or ""
        out[row["id"]] = (sha, text, shown_text(text, readings.get(row["id"]), sha, fixes.get(row["id"])))
    return out


def _kept_text(att: AttachmentRecord, stored: tuple[str, str, str] | None) -> str:
    """The text to store for the file: its first reading, when the text handed back is only that reading as it was
    shown (the vision model's pages and the user's fixes laid over it). Saving the shown text would make a fix
    permanent: Undo couldn't take it back, and a vision reading read again would be laid over itself. As it was shown
    when the email was loaded, too: a fix may be made or taken back, or the file read better, before it is saved."""
    text = att.extracted_text or ""
    if stored is not None and stored[0] == (att.sha256 or "") and text in (stored[2], att.as_loaded):
        return stored[1]
    return text


def _fixes_for(conn: sqlite3.Connection, attachment_ids: list[str]) -> dict[str, list[dict]]:
    """Attachment id -> the fixes made on its pages, oldest first."""
    if not attachment_ids:
        return {}
    rows = []
    for chunk in _chunks(attachment_ids):
        marks = ", ".join("?" for _ in chunk)
        rows.extend(
            conn.execute(
                f"SELECT * FROM page_fixes WHERE attachment_id IN ({marks}) AND kind = 'text' ORDER BY created_at, rowid", chunk
            ).fetchall()
        )
    out: dict[str, list[dict]] = {}
    for row in rows:
        out.setdefault(row["attachment_id"], []).append(_fix_row(row))
    return out


def _fix_row(row: sqlite3.Row) -> dict[str, Any]:
    out = {key: row[key] for key in row.keys()}
    out["anchor"] = _loads(row["anchor"], {})
    return out


def _same_file(readings: dict[int, dict], sha256: str) -> dict[int, dict]:
    """The readings of the file with this SHA-256 (all of them when it isn't known)."""
    if not sha256:
        return readings
    return {page: row for page, row in readings.items() if not row.get("sha256") or row["sha256"] == sha256}


def shown_text(text: str, readings: dict[int, dict] | None, sha256: str = "", fixes: list[dict] | None = None) -> str:
    """The attachment's text with the pages the vision model read shown as vision.py writes them, and the boxes the
    user fixed on its pages put right (fixes.py)."""
    readings = _same_file(readings or {}, sha256)
    fixes = [fix for fix in fixes or [] if not sha256 or fix.get("sha256") in {"", sha256}]
    if readings:
        from controller_inbox import vision

        text = vision.shown_text(text, readings)
    if fixes:
        from controller_inbox import fixes as page_fixes

        text = page_fixes.apply_to_text(text, fixes)
    return text


def _email_from_rows(
    row: sqlite3.Row,
    attachment_rows: list[sqlite3.Row],
    action_rows: list[sqlite3.Row],
    readings: dict[str, dict[int, dict]] | None = None,
    fixes: dict[str, list[dict]] | None = None,
    *,
    brief: bool = False,
) -> EmailRecord:
    readings = readings or {}
    fixes = fixes or {}
    attachments = [
        AttachmentRecord(
            id=item["id"],
            email_id=item["email_id"],
            filename=item["filename"],
            content_type=item["content_type"],
            size_bytes=item["size_bytes"] or 0,
            sha256=item["sha256"],
            extracted_text=shown_text(item["extracted_text"] or "", readings.get(item["id"]), item["sha256"] or "", fixes.get(item["id"])),
            document_type=DocumentType(item["document_type"]),
            document_confidence=item["document_confidence"] or 0,
            extracted_fields=ExtractedFields.from_dict(_loads(item["extracted_fields"], {})),
            classification_reasons=_loads(item["classification_reasons"], []),
        )
        for item in attachment_rows
    ]
    for att in attachments:
        att.as_loaded = att.extracted_text
    return EmailRecord(
        id=row["id"],
        subject=row["subject"],
        sender_name=row["sender_name"] or "",
        sender_email=row["sender_email"] or "",
        received_at=row["received_at"],
        body_text=row["body_text"] or "",
        body_preview=row["body_preview"] or "",
        has_attachments=bool(row["has_attachments"]),
        outlook_importance=row["outlook_importance"] or "normal",
        is_read=bool(row["is_read"]),
        category=DocumentType(row["category"]),
        category_confidence=row["category_confidence"] or 0,
        importance=Importance(row["importance"]),
        importance_score=row["importance_score"] or 0,
        importance_reasons=plain_reasons(_loads(row["importance_reasons"], [])),
        # An older CloseDesk also tagged what the model read, beside "Read by local model".
        flags=[flag for flag in _loads(row["flags"], []) if flag != "bionic"],
        extracted=ExtractedFields.from_dict(_loads(row["extracted"], {})),
        source=row["source"] or "graph",
        conversation_id=row["conversation_id"] or "",
        internet_message_id=row["internet_message_id"] or "",
        writeback_status=row["writeback_status"] or "skipped",
        created_at=row["created_at"] or datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        folder=_col(row, "folder", ""),
        summary=plain_summary(_col(row, "summary", "") or "", any(item["status"] == "open" for item in action_rows)),
        model_status=_col(row, "model_status", "script_draft") or "script_draft",
        source_path=_col(row, "source_path", ""),
        reply_to=_col(row, "reply_to", "") or "",
        threading=_loads(_col(row, "threading", "") or "{}", {}),
        attachments=attachments,
        actions=[_action_from_row(item) for item in action_rows],
        away=bool(_col(row, "later_until", "")),
        done_with=tuple(_ids(_col(row, "done_tasks", ""))) if _col(row, "done_at", "") else (),
        # A brief one's is no email's mark: saving it, which would lose its text, raises ``Changed``.
        read_as=row["id"].encode() + b"\0brief" if brief else _filed_as(row, attachment_rows),
    )


# How a failure kept by an older version begins when it was the model's server that failed.
_SERVER_FAILED = when_used(r"Server error|\[Errno|\[WinError|Server disconnected|All connection attempts failed|peer closed", re.I)
_LIKE = "LIKE ? ESCAPE '\\'"
# Mail the fraud check let through, or that the user said wasn't fraud (for sender and domain history).
_NOT_FLAGGED = (
    # What nearly all mail has is told at once, without looking for each of the four in it.
    """(flags IN ('[]', '["needs_model"]', '["asks_you"]', '["month_end"]') OR """
    f"(COALESCE(flags, '') {_LIKE} OR (COALESCE(flags, '') NOT {_LIKE} AND COALESCE(flags, '') NOT {_LIKE}"
    f" AND COALESCE(flags, '') NOT {_LIKE})))"
)
# Most urgent first; the text values would sort alphabetically (critical, high, low, medium).
_PRIORITY_ORDER = "CASE priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END"
# Longest search word kept: SQLite refuses a LIKE pattern over 50,000 bytes (a pasted blob in the search box).
_TERM_CHARS = 200
# The files of mail held as possible payment fraud decide nothing a search finds, as in search by meaning
# (semantic._without_locked_files): what a locked file says is not told by which email a search turns up. Nor do the
# held email's files on one that passes it on: the same file, or that email attached with the files in it.
_FILES_SEARCHED = f"NOT {_held_sql('emails')}"
_FILE_SEARCHED = (
    "NOT ((emails.flags LIKE '%\"carries_held_mail\"%' OR emails.flags LIKE '%\"quotes_held_mail\"%')"
    f" AND (a.sha256 IN ({_HELD_FILES}) OR a.filename LIKE '% › %' OR a.extracted_text LIKE 'Forwarded message%'"
    " OR emails.id IN (SELECT email_id FROM other_readings)))"
)

# What the page reader read on a file's pages is that file's text too.
_PAGE_SAYS = (
    "EXISTS (SELECT 1 FROM page_readings p WHERE p.attachment_id = a.id AND (p.sha256 = '' OR COALESCE(a.sha256, '') IN ('', p.sha256))"
    f" AND fold(p.model_text) {_LIKE})"
)
_PAGE_HAS_WORD = _PAGE_SAYS.replace(f"fold(p.model_text) {_LIKE}", "has_word(p.model_text, ?)")

# Whether a word of the subject, the sender's name or address starts as typed: after a space, an address's @, a bracket,
# a quotation mark or a hyphen.
_BEFORE_A_WORD = (" ", "@", "(", '"', "-", "/")
_STARTS_WORD = "starts_word(' ' || COALESCE(subject, '') || ' ' || COALESCE(sender_name, '') || ' ' || COALESCE(sender_email, ''), ?)"


def _starts_word(text: str, word: str) -> bool:
    """Registered as starts_word()."""
    folded = _fold(text)
    return any(before + word in folded for before in _BEFORE_A_WORD)


_MATCH_ANY = (
    f"(fold(subject) {_LIKE} OR fold(sender_email) {_LIKE} OR fold(sender_name) {_LIKE} OR fold(summary) {_LIKE}"
    f" OR fold(body_text) {_LIKE}"
    f" OR {_FILES_SEARCHED} AND EXISTS (SELECT 1 FROM attachments a WHERE a.email_id = emails.id AND {_FILE_SEARCHED}"
    f" AND (fold(a.filename) {_LIKE} OR fold(a.extracted_text) {_LIKE} OR {_PAGE_SAYS}))"
    # The cost code an AP invoice was coded to, and its description, find it too.
    f" OR EXISTS (SELECT 1 FROM cost_codings c WHERE c.email_id = emails.id AND fold(c.codes) {_LIKE}))"
)


_MATCH_CODING = (
    f"(fold(c.codes) {_LIKE} OR fold(e.subject) {_LIKE} OR fold(e.sender_name) {_LIKE}"
    f" OR fold(e.sender_email) {_LIKE} OR fold(e.extracted) {_LIKE})"
)


def _one_word(term: str) -> bool:
    """Whether a search term has no space in it, so that how a text's lines end (``_fold``) can't matter to it."""
    return not any(letter.isspace() for letter in term)


@lru_cache(maxsize=64)
def _by_sqlite(match: str) -> str:
    """The same condition for a term that is one word (``_one_word``), with a text of plain letters only (as many bytes
    as characters) looked through by SQLite itself: its LIKE takes "Har" for "har" there, as fold() does. Handing every
    email and file to Python instead took most of a search, and held up each other page meanwhile. Twice the "?"."""
    return _FOLD_LIKE.sub(
        lambda m: f"CASE WHEN length({m[1]}) = length(CAST({m[1]} AS BLOB)) THEN {m[1]} {_LIKE} ELSE {m[0]} END", match
    )


_FOLD_LIKE = when_used(r"fold\(([\w.]+)\) " + re.escape(_LIKE))


def _word_in(condition: str, term: str) -> tuple[str, list[str]]:
    """``condition``, made of has_word(column, ?), with what to ask it for ``term``. A text of plain letters only that
    doesn't have a one-word term anywhere isn't handed to Python to be told so (as in ``_by_sqlite``)."""
    if not _one_word(term):
        return condition, [term] * condition.count("?")
    quick = _HAS_WORD.sub(
        lambda m: f"CASE WHEN length({m[1]}) = length(CAST({m[1]} AS BLOB)) AND {m[1]} NOT {_LIKE} THEN 0 ELSE {m[0]} END", condition
    )
    return quick, [_contains(term), term] * condition.count("?")


_HAS_WORD = when_used(r"has_word\(([\w.]+), \?\)")


def _word_clause(word: str, match: str) -> tuple[str, list[str]]:
    """The condition that finds one word of a search in an email, in any way its amount is written."""
    spellings = amount_spellings(word)
    if _one_word(word):
        match = _by_sqlite(match)
    params = []
    for spelling in spellings:
        # A phrase in quotation marks may be broken over two lines in the email.
        params.extend([_contains(spelling).replace(" ", "_")] * match.count("?"))
    return f"({' OR '.join([match] * len(spellings))})", params


# Letters whose mark isn't a separate accent, and the quotation marks and dashes Outlook types by itself.
_TYPED_AS = str.maketrans({"ł": "l", "ø": "o", "đ": "d", "ħ": "h", "ı": "i", "æ": "ae", "œ": "oe", "ß": "ss",
                           "’": "'", "‘": "'", "ʼ": "'", "“": '"', "”": '"', "–": "-", "—": "-", "‑": "-", "⁄": "/"})
_NOT_ASCII = when_used(r"[^\x00-\x7f]")


@lru_cache(maxsize=4096)
def _plain_letter(letter: str) -> str:
    parts = unicodedata.normalize("NFKD", letter).lower()
    return "".join(c for c in parts if not unicodedata.combining(c)).translate(_TYPED_AS)


def _fold(text: str | None) -> str | None:
    """Text as search compares it: without capitals, accents or curly quotes, so "muller" finds "MÜLLER" and "O'Brien"
    finds "O’Brien" (SQLite folds only A-Z). Registered as fold()."""
    if not isinstance(text, str):
        return text
    text = text.lower().replace("\r\n", "\n")
    if text.isascii():
        return text
    return _NOT_ASCII.sub(lambda m: _plain_letter(m[0]), text)


# What is often copied along with a number: a bracket or "#" before it, a full stop or a bracket after it.
_MARKS_ROUND = when_used(r"^[(\[]{1,8}|[.,;:!?)\]]{1,8}$")


def _typed_terms(typed: str) -> list[tuple[str, str]]:
    """What a search box asks for, each without the punctuation round a number ("(88231)", "88231."), which is that of the
    email it was copied from; and the same without the "#" before it. The two are the same where there is none, for a
    phrase in quotation marks, and for a word with no number of two digits."""
    found = []
    for phrase, word in re.findall(r'"([^"]+)"|([^\s"]+)', _fold(typed) or ""):
        if term := " ".join(phrase.split()) or word:
            # Not "1." or "4?": one digit is in nearly every email.
            numbered = word and sum(c.isdigit() for c in word) > 1
            term = _MARKS_ROUND.sub("", term) if numbered else term
            found.append((term[:_TERM_CHARS], (term.lstrip("#") if numbered else term)[:_TERM_CHARS]))
    return found


def search_words(typed: str) -> list[str]:
    """What a search box asks for: each word, and a phrase in quotation marks as one ("change order"). As ``_fold``
    writes them, each at most ``_TERM_CHARS`` long; static/ui/lists.js reads the filter boxes the same way."""
    return [term for term, _bare in _typed_terms(typed)]


_CODE_WEIGHT = 100


def _is_code(term: str) -> bool:
    """A word that names one thing: an invoice or PO number, an account, an amount. Not a year, nor "Q4" or "FY26"."""
    return sum(ch.isdigit() for ch in term) >= 3 and not re.fullmatch(r"(?:19|20)\d\d", term)


def _whole_word(term: str) -> str:
    """A pattern for a folded search term as a word of its own, or its plural."""
    return r"(?<![a-z0-9])" + re.escape(term) + r"(?:s|es)?(?![a-z0-9])"


def _has_word(text: str | None, term: str) -> bool:
    """Whether ``text`` has the folded ``term`` as a word. Registered as has_word()."""
    folded = _fold(text) if isinstance(text, str) else ""
    return term in folded and re.search(_whole_word(term), folded) is not None


_AMOUNT_TYPED = when_used(r"[$€£]?([1-9]\d{0,2}(?:,\d{3})+|[1-9]\d{3,11})(\.\d{1,2})?")


def amount_spellings(word: str) -> list[str]:
    """What to look for when an amount is typed: "8400", "8,400", "$8400.00" and "8,400.00" each find "$8,400.00" and
    "8400". Any other word, or an invoice number, is looked for as typed (static/ui/lists.js does the same)."""
    match = _AMOUNT_TYPED.fullmatch(word)
    if not match:
        return [word]
    whole = match[1].replace(",", "")
    cents = "" if (match[2] or "").strip(".0") == "" else match[2]
    return list(dict.fromkeys([whole + cents, f"{int(whole):,}{cents}"]))


def invoice_key(text: str | None) -> str | None:
    """An invoice number as the duplicate check compares it (``_invoice_key``), for the checks outside the store."""
    return _invoice_key(text)


def _invoice_key(text: str | None) -> str | None:
    """An invoice number as the duplicate check compares it: case, the separator after the letters and leading
    zeros don't count, so "INV-01001", "INV1001" and "inv_1001" are one invoice. Separators between digits do:
    "12-345" and "123-45" are different numbers. Registered as invoice_key()."""
    return _invoice_key_of(text) if isinstance(text, str) else text


# A page asks it of the same few thousand numbers over and over.
@lru_cache(maxsize=20_000)
def _invoice_key_of(text: str) -> str:
    key = re.sub(r"^([^\W\d_]*)[\W_]*0*(?=\d)", r"\1", text.casefold().strip())
    return re.sub(r"[\W_]+", "-", key).strip("-")


def _shows_amount(extracted: str, category: str) -> bool:
    """Whether a list shows an amount for a stored email (models.amount_on_lists). Registered as shows_amount()."""

    def work_out() -> bool:
        return amount_on_lists(DocumentType(category), ExtractedFields.from_dict(json.loads(extracted))) is not None

    # By what was read in the email itself, as a digest, so nothing of it is kept.
    return _shown_amounts.get_or(hashlib.blake2b(f"{category}\0{extracted}".encode(errors="replace"), digest_size=16).digest(), work_out)


_shown_amounts = memo.LRU(30_000)
# What a search found, and what was counted, until something changes (``Store._until_changed``).
_found, _counted = memo.LRU(8), memo.LRU(64)


def _like_escape(text: str) -> str:
    """``text`` with LIKE's wildcards (and the escape character) made literal, for ``ESCAPE '\\'``."""
    return re.sub(r"([\\%_])", r"\\\1", text)


def _contains(word: str) -> str:
    """A LIKE pattern that treats % and _ in what was typed as plain characters."""
    return "%" + _like_escape(word) + "%"


def _json_contains(value: str) -> str:
    """A LIKE pattern for ``value`` as a whole JSON string inside a stored JSON document."""
    return "%" + _like_escape(_dumps(value)) + "%"


_NOT_FLAGGED_ARGS = tuple(_json_contains(flag) for flag in ("fraud_cleared", "fraud_risk", "payment_caution", "fraud_confirmed"))


def _col(row: sqlite3.Row, name: str, default: Any) -> Any:
    if name not in row.keys() or row[name] is None:
        return default
    return row[name]


def _add_column(conn: sqlite3.Connection, sql: str) -> bool:
    """Add a column, unless another process (the dashboard and the overnight run starting together after an update)
    added it a moment ago. True when this one added it."""
    try:
        conn.execute(sql)
    except sqlite3.OperationalError as exc:
        if "duplicate column name" not in str(exc).lower():
            raise
        return False
    return True


def _add_with_what_fills_it(conn: sqlite3.Connection, sql: str) -> bool:
    """``_add_column`` for a column that is then filled from what is stored: both are saved together, or CloseDesk
    closed between them would find the column there, and never fill it."""
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    return _add_column(conn, sql)


def _schema_columns(table: str) -> list[tuple[str, str]]:
    """The columns ``SCHEMA`` gives ``table`` that a column can be added as (each with a default): (name, its
    definition)."""
    block = re.search(rf"CREATE TABLE IF NOT EXISTS {table} \((.*?)\n\);", SCHEMA, re.S)
    out = []
    for line in (block.group(1) if block else "").splitlines():
        definition = line.strip().rstrip(",")
        if not definition or definition.startswith("--") or "PRIMARY KEY" in definition or ("NOT NULL" in definition and "DEFAULT" not in definition):
            continue
        out.append((definition.split()[0].strip('"'), definition))
    return out


def _migrate(conn: sqlite3.Connection) -> None:
    cols = {row[1] for row in conn.execute("PRAGMA table_info(emails)")}
    if "folder" not in cols:
        _add_column(conn, "ALTER TABLE emails ADD COLUMN folder TEXT DEFAULT ''")
    if "summary" not in cols:
        _add_column(conn, "ALTER TABLE emails ADD COLUMN summary TEXT DEFAULT ''")
    if "model_status" not in cols:
        _add_column(conn, "ALTER TABLE emails ADD COLUMN model_status TEXT DEFAULT 'script_draft'")
    if "source_path" not in cols and _add_with_what_fills_it(conn, "ALTER TABLE emails ADD COLUMN source_path TEXT DEFAULT ''"):
        # Databases from before profiles existed were all finance boards; keep them that way.
        real = conn.execute("SELECT COUNT(*) FROM emails WHERE COALESCE(source, '') != 'demo'").fetchone()[0]
        if real:
            conn.execute("INSERT OR IGNORE INTO sync_state(key, value) VALUES ('profile', 'finance')")
    if "done_at" not in cols:
        _add_column(conn, "ALTER TABLE emails ADD COLUMN done_at TEXT DEFAULT ''")
    if "done_tasks" not in cols:  # the tasks closed when the email was marked done, for its undo
        _add_column(conn, "ALTER TABLE emails ADD COLUMN done_tasks TEXT DEFAULT ''")
    # Put away until a day (later.py), and the day it came back; what Done took out of Later, and how it was before it
    # was last put away or brought back, for their Undo.
    for name in ("later_until", "later_back", "done_later", "later_was"):
        if name not in cols:
            _add_column(conn, f"ALTER TABLE emails ADD COLUMN {name} TEXT DEFAULT ''")
    if "asked_on" not in cols:  # the day "Needs me" put it on Today (today.py)
        _add_column(conn, "ALTER TABLE emails ADD COLUMN asked_on TEXT DEFAULT ''")
    if "read_version" not in cols:  # 0: read before versions were kept
        _add_column(conn, "ALTER TABLE emails ADD COLUMN read_version INTEGER DEFAULT 0")
    if "reply_to" not in cols:
        _add_column(conn, "ALTER TABLE emails ADD COLUMN reply_to TEXT DEFAULT ''")
    if "threading" not in cols:
        _add_column(conn, "ALTER TABLE emails ADD COLUMN threading TEXT DEFAULT ''")
    if "drew_on" not in {row[1] for row in conn.execute("PRAGMA table_info(findings)")}:
        _add_column(conn, "ALTER TABLE findings ADD COLUMN drew_on TEXT")
    if "bill" not in {row[1] for row in conn.execute("PRAGMA table_info(action_items)")}:
        _add_column(conn, "ALTER TABLE action_items ADD COLUMN bill TEXT DEFAULT ''")
    if "forgotten_at" not in {row[1] for row in conn.execute("PRAGMA table_info(corrections)")}:
        _add_column(conn, "ALTER TABLE corrections ADD COLUMN forgotten_at TEXT DEFAULT ''")
    # Every column of the meetings table the schema has and an older database doesn't (a calendar build kept fewer).
    meeting_cols = {row[1] for row in conn.execute("PRAGMA table_info(meetings)")}
    for name, definition in _schema_columns("meetings"):
        if name not in meeting_cols:
            _add_column(conn, f"ALTER TABLE meetings ADD COLUMN {definition}")
    if "private" not in meeting_cols and conn.execute("SELECT 1 FROM meetings WHERE source = 'outlook' LIMIT 1").fetchone():
        # Read by a version that kept the titles of private meetings: read again with the next sync, not within the hour.
        conn.execute("INSERT OR REPLACE INTO sync_state(key, value) VALUES ('outlook_calendar_again', '1')")
    if not conn.execute("SELECT 1 FROM sync_state WHERE key = 'link_keys_version'").fetchone() and not conn.execute("SELECT 1 FROM emails LIMIT 1").fetchone():
        # A new, empty store files every email under this version's keys as it is read: nothing to file again.
        from controller_inbox.links import KEYS_VERSION
        from controller_inbox.teach import FIGURES_VERSION

        conn.execute("INSERT OR IGNORE INTO sync_state(key, value) VALUES ('link_keys_version', ?)", (KEYS_VERSION,))  # another start makes it too
        conn.execute("INSERT OR REPLACE INTO sync_state(key, value) VALUES ('figures_read', ?)", (f"{FIGURES_VERSION}:all",))
    if "sender_email" not in {row[1] for row in conn.execute("PRAGMA table_info(cost_codings)")}:
        if _add_with_what_fills_it(conn, "ALTER TABLE cost_codings ADD COLUMN sender_email TEXT DEFAULT ''"):
            conn.execute(
                "UPDATE cost_codings SET sender_email = COALESCE((SELECT lower(trim(e.sender_email)) FROM emails e WHERE e.id = cost_codings.email_id), '')"
            )
    if "vendor" not in {row[1] for row in conn.execute("PRAGMA table_info(cost_codings)")}:  # whose invoice a confirmed code was for
        _add_column(conn, "ALTER TABLE cost_codings ADD COLUMN vendor TEXT DEFAULT ''")
    if "model" not in {row[1] for row in conn.execute("PRAGMA table_info(page_failures)")}:
        _add_column(conn, "ALTER TABLE page_failures ADD COLUMN model TEXT NOT NULL DEFAULT ''")
    if not conn.execute("SELECT 1 FROM sync_state WHERE key = 'attachment_text_without_nul'").fetchone():
        # Text stored before NUL characters were dropped: summaries keyed by its length never matched.
        rows = conn.execute("SELECT id, extracted_text FROM attachments WHERE instr(extracted_text, char(0)) > 0").fetchall()
        conn.executemany("UPDATE attachments SET extracted_text = ? WHERE id = ?", [(_text(row[1]), row[0]) for row in rows])
        conn.execute("INSERT OR REPLACE INTO sync_state(key, value) VALUES ('attachment_text_without_nul', '1')")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_emails_folder ON emails(folder)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_emails_model ON emails(model_status)")
    # Lookups by email (every email read loads its files and tasks), by Message-ID, and by sender (the fraud
    # check's history and the corrections learnt): indexes, so they don't read every row of the table.
    for sql in (
        "CREATE INDEX IF NOT EXISTS idx_att_email ON attachments(email_id)",
        "CREATE INDEX IF NOT EXISTS idx_actions_email ON action_items(email_id)",
        "CREATE INDEX IF NOT EXISTS idx_emails_read_version ON emails(read_version, received_at)",
        "CREATE INDEX IF NOT EXISTS idx_emails_created ON emails(created_at)",
        "CREATE INDEX IF NOT EXISTS idx_emails_message_id ON emails(internet_message_id, source)",
        "CREATE INDEX IF NOT EXISTS idx_emails_sender ON emails(lower(sender_email))",
        # By domain, with what tells whether an email counts: who mail comes from is counted for every email read,
        # without going through what the emails say.
        "CREATE INDEX IF NOT EXISTS idx_emails_from ON emails(lower(substr(sender_email, instr(sender_email, '@') + 1)), flags, source, sender_email)",
        "DROP INDEX IF EXISTS idx_emails_domain",  # that one, without the rest
        # Who mail is from, by name, and the invoice numbers read in emails and files: asked for every email read too.
        "CREATE INDEX IF NOT EXISTS idx_emails_names ON emails(sender_name, sender_email)",
        f"CREATE INDEX IF NOT EXISTS idx_emails_numbers ON emails({_ITS_NUMBERS}) WHERE {_NAMES_ONE}",
        f"CREATE INDEX IF NOT EXISTS idx_att_numbers ON attachments({_ITS_FILE_NUMBERS}) WHERE {_FILE_NAMES_ONE}",
        "CREATE INDEX IF NOT EXISTS idx_corrections_email ON corrections(email_id)",
        "CREATE INDEX IF NOT EXISTS idx_corrections_sender ON corrections(lower(sender_email))",
        "CREATE INDEX IF NOT EXISTS idx_fraud_log_email ON fraud_log(email_id)",
        "CREATE INDEX IF NOT EXISTS idx_cost_codings_sender ON cost_codings(sender_email)",
        "CREATE INDEX IF NOT EXISTS idx_embeddings_email ON embeddings(model, email_id)",
        # Asked for every page or every email read, and mostly few: the held mail, what is put away, what is done.
        f"CREATE INDEX IF NOT EXISTS idx_emails_held ON emails(id) WHERE {_HELD_SQL}",
        "CREATE INDEX IF NOT EXISTS idx_emails_later ON emails(later_until) WHERE COALESCE(later_until, '') != ''",
        "CREATE INDEX IF NOT EXISTS idx_emails_done ON emails(done_at) WHERE COALESCE(done_at, '') != ''",
    ):
        conn.execute(sql)


# What Bills to pay doesn't go by, however it changes. Any table that isn't named here counts, one added later too: a page
# worked out once too often is only slow, and one kept for too long is wrong.
_NOT_FOR_BILLS = frozenset({
    "bills_word", "digests", "embeddings", "file_summaries", "chats", "chat_turns", "chat_files", "findings", "ai_links", "ai_link_checks", "meetings",
    "outlook_items", "outlook_dropped", "requests_gone", "month_marks", "pay_runs", "pay_run_bills",
})
# And of what is kept in sync_state: what pages and the background write for themselves while nothing changes.
_NOT_FOR_BILLS_KEYS = ("bills_on_hold", "today", "statements_checked", "last_overnight_at", "last_folder_ingest", "cost_codes_none_in", "first_setup")

# What changes with a mark (done, on hold, put away, a cost code) and leaves the mail as it was read: these tables, and
# these columns of ``emails``.
_MARKS_ONLY = frozenset({"action_items", "bill_marks", "pay_marks", "copy_answers", "cost_codings", "statement_have", "sync_state"})
_MARK_COLUMNS = frozenset({"is_read", "done_at", "done_tasks", "later_until", "later_back", "done_later", "later_was", "asked_on"})
# The columns Bills to pay shows of a table, where a row is saved again with only the others new: opening an email checks
# its cost code again and stamps it, which threw the kept page away and took half a second at 10,000 emails.
_SHOWN = {"cost_codings": ("email_id", "status", "codes")}


def _watch_bills(conn: sqlite3.Connection) -> None:
    """Have the database itself give ``bills_word`` another word with every change to what Bills to pay goes by, whoever
    makes it, so the page can be kept until then (``bills.board``). Saving a row as it was is no change."""
    conn.execute("INSERT OR IGNORE INTO bills_word (one, word, mail) VALUES (1, lower(hex(randomblob(16))), lower(hex(randomblob(16))))")
    there = {row[0]: row[1] for row in conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'bills_word_%'")}
    tables = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'") if row[0] not in _NOT_FOR_BILLS]
    wanted = {}
    for table in tables:
        columns = [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]
        for event, now in (("INSERT", "NEW"), ("DELETE", "OLD"), ("UPDATE", "NEW")):
            when = [f"({_differs(list(_SHOWN.get(table, columns)))})"] if event == "UPDATE" else []
            mail = "" if table in _MARKS_ONLY else ", mail = lower(hex(randomblob(16)))"
            if table == "emails" and event == "UPDATE":
                mail = f", mail = CASE WHEN {_differs([one for one in columns if one not in _MARK_COLUMNS])} THEN lower(hex(randomblob(16))) ELSE mail END"
            if table == "sync_state":
                when.append(f"{now}.key NOT IN ({', '.join(repr(key) for key in _NOT_FOR_BILLS_KEYS)})")
            name = f"bills_word_{table}_{event.lower()}"
            wanted[name] = (
                f"CREATE TRIGGER {name} AFTER {event} ON {table}{' WHEN ' + ' AND '.join(when) if when else ''}"
                f" BEGIN UPDATE bills_word SET word = lower(hex(randomblob(16))){mail}; END"
            )
    for name in there.keys() - wanted.keys():
        conn.execute(f"DROP TRIGGER IF EXISTS {name}")
    for name, sql in wanted.items():
        if there.get(name) != sql:
            conn.execute(f"DROP TRIGGER IF EXISTS {name}")
            conn.execute(sql.replace("CREATE TRIGGER", "CREATE TRIGGER IF NOT EXISTS", 1))


def _differs(columns: list[str]) -> str:
    return " OR ".join(f'OLD."{one}" IS NOT NEW."{one}"' for one in columns)


def _insert_back(conn, table: str, row: dict[str, Any]) -> None:
    """A row read before it was deleted, written back with the same values."""
    conn.execute(f"INSERT OR IGNORE INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))


def _drop_file_notes(conn, chat_id: str, filename: str) -> list[dict[str, Any]]:
    """Delete a conversation's notes written from ``filename``: those that name it, and those that name none of
    its other files (a note says where it came from, but not always by the file's name). Notes on the other
    files stay."""
    others = [
        row["filename"].lower()
        for row in conn.execute("SELECT filename FROM chat_files WHERE chat_id = ? AND filename != ?", (chat_id, filename)).fetchall()
    ]
    gone = []
    for row in conn.execute("SELECT * FROM findings WHERE email_id = ?", (f"chat-{chat_id}",)).fetchall():
        text = (row["text"] or "").lower()
        if filename.lower() in text or not any(name in text for name in others):
            conn.execute("DELETE FROM findings WHERE id = ?", (row["id"],))
            gone.append(dict(row))
    return gone
