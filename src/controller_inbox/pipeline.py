from __future__ import annotations

import copy
import json
import logging
import re
from collections.abc import Callable, Collection
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Protocol

from controller_inbox import cancelled, company, invoices, long_scans, mail_asks, mail_parts, mail_words, payapp, plain_bills, trouble, who_owes, worth_a_look
from controller_inbox import follow_ups, money_look
from controller_inbox.actions import asks_to_pay_a_list, extract_actions, held_words, keep_task_status, received_day, tasks_before
from controller_inbox.classify import QUOTE_START_RE, Classification, asks_no_sum, classify_document, classify_email, is_data_file, normalize_text, own_words, read_part
from controller_inbox.clock import aware_utc, parse_stamp
from controller_inbox.config import Settings
from controller_inbox.documents import MAX_TEXT, cap
from controller_inbox.extract import (
    ATTACHMENT_MENTION_RE,
    bank_numbers,
    explode_archives,
    extract_fields,
    extract_text_from_bytes,
    redact_financial_secrets,
    sha256_bytes,
    without_long_blanks,
)
from controller_inbox.mail_identity import same_time, tidy
from controller_inbox.models import EVERYDAY_CATEGORIES, ActionStatus, AttachmentRecord, Changed, DocumentType, EmailRecord, ExtractedFields, Importance, OtherReading, RawAttachment, RawMessage, Reading
from controller_inbox.calendar_events import all_over, invitation_method
from controller_inbox.file_kinds import has_text
from controller_inbox.fraud import (
    FREEMAIL,
    LEVELS,
    FraudCheck,
    assess_reading,
    attachments_locked,
    domain_matches,
    domain_of,
    note_quote_cut,
    held_files,
    passes_for,
    quote_cut,
    reassess_email,
    recheck_passed_on,
    refile_checked,
    save_check,
    trust_context,
)
from controller_inbox.patterns import when_used
from controller_inbox.profile import is_finance
from controller_inbox.store import Store, invoice_key
from controller_inbox.the_day import days_said


VERDICT_FLAGS = {"fraud_cleared", "fraud_confirmed"}

# A message the model already read, or the user corrected, is not re-scored
# when the same mail is dropped or synced again.
KEEP_READINGS = {"bionic", "corrected"}

log = logging.getLogger(__name__)


class Mailbox(Protocol):
    def list_messages(self, received_after: datetime | None = None): ...

    def get_attachments(self, message_id: str): ...


def attachment_text(filename: str, content_type: str, data: bytes) -> str:
    """An attachment's text as stored: account and card numbers masked, capped in length."""
    return cap(redact_financial_secrets(extract_text_from_bytes(filename, content_type, data)))


MIDDLE_NOT_READ = "The middle of this very long email was not read for bills, dates or tasks: look through it yourself"


def process_message(
    raw: RawMessage,
    store: Store,
    settings: Settings,
    mailbox: Mailbox | None = None,
    *,
    as_of=None,
    now: datetime | None = None,
    came: datetime | None = None,
) -> EmailRecord:
    """Read a message and store it, or what another copy of it adds. ``came``: when it counts as stored, for mail that
    isn't read in the order it came (a first reading of Outlook, the newest first); ``now`` when not given."""
    with long_scans.mail_coming_in():
        while True:
            try:
                return _read_message(raw, store, settings, mailbox, as_of=as_of, now=now or datetime.now(timezone.utc), came=came)
            except Changed:  # you showed a value on one of its files while another copy was read: read with that
                continue


def _read_message(raw: RawMessage, store: Store, settings: Settings, mailbox: Mailbox | None, *, as_of, now: datetime, came: datetime | None = None) -> EmailRecord:
    existing = store.get_email(raw.id)
    if existing is not None and existing.model_status in KEEP_READINGS and not raw.brings_files:
        return existing
    if existing is not None and raw.from_file:
        raw = _as_stored(raw, existing)
    if existing is not None and existing.writeback_status == "written":
        # Versions before Outlook was read only marked the messages they flagged high importance in Outlook: read
        # again, that is CloseDesk's own mark, not the sender's. The importance the message came with is kept.
        raw = replace(raw, outlook_importance=existing.outlook_importance)
    # Two dates. "By Friday" and "October 15" in the text are read against the day the mail was
    # sent (``anchor``); how urgent or overdue it is now is judged against today (``as_of``).
    as_of = as_of or now.astimezone(settings.tz).date()
    anchor = sent_date(raw.received_at, settings, fallback=as_of)
    other = store.other_reading(raw.id) if existing is not None else None
    way, before = _as_it_reads(raw, store, mailbox, existing, other)
    if existing is not None and existing.model_status in KEEP_READINGS:
        return _add_files(store, settings, existing, way, before, anchor, other, now=now)

    ctx = trust_context(store, settings)
    verdicts = [flag for flag in (existing.flags if existing else []) if flag in VERDICT_FLAGS]
    # Deleted or reported as junk in Outlook while it was held, and back: what the user said of it still stands.
    was_gone = store.held_gone([raw.id]).get(raw.id)
    if was_gone and was_gone["marked"]:
        verdicts = ["fraud_confirmed"]
    look = _Looks(store, ctx, anchor, verdicts)
    if before is None:
        looked = look(way)
    elif existing is None or raw.before is None:
        was = look(before)
        looked = look.stricter(way, was)
        other = None if looked is was else was.as_it_came()
    elif not before.files:
        # Read as it came, this copy adds nothing to the stored email. What was found in it now does, but takes no caution away.
        looked = look(way)
        now_so = look.with_files(existing, other)
        if max(looked.level, now_so) < _stands(existing):
            return existing  # what has come since would let it go, but only a copy with something new is a reason to check it again
        if looked.level < now_so:
            return _add_files(store, settings, existing, way, before, anchor, other, now=now)
        other = other or OtherReading(existing.body_text, existing.attachments)
    else:
        was = look(before)
        if not way.files and was.level <= look.with_files(existing):
            # The files are here, but for the letters they came in, which give no more reason for doubt.
            with store.transaction() as conn:
                store.keep_other_reading(raw.id, was.as_it_came(), conn=conn)
            return existing
        looked = look.stricter(way.beside(before) if way.files else way, was)
        other = None if looked is was else was.as_it_came()
    raw, clean, files, check = looked.way.raw, looked.clean, looked.way.files, looked.check
    att_records, att_classifications = looked.records, looked.kinds
    if files and (raw.before is not None or (mailbox is not None and existing is None)):
        # Mail read from a mailbox (Microsoft 365, the sample) keeps its files as they came, as the drop folder and
        # classic Outlook keep theirs: the Preview tab, Download and the page view open them.
        from controller_inbox.folder_mail import write_extracted

        write_extracted(settings, replace(raw, attachments=files, before=None))
    came_with = files  # its files, with those a mailbox (Microsoft 365) gave: an invitation among them is read
    # A very long email is read from its top and end (``read_part``). The fraud check still reads all of it.
    raw_read = read_part(raw.body_text)
    merged_fields = extract_fields(
        f"{raw.subject}\n{raw_read}",
        as_of=anchor,
        extra_vendor=_vendor_hint(raw),
    )
    att_classifications = _beside_an_invoice(att_records, att_classifications)
    filed = [(att, c.document_type) for att, c in zip(att_records, att_classifications)]
    merged_fields = merged_files(merged_fields, filed, sent=anchor)

    body_text = clean.body_text
    # One that passes on a held email is filed by what is its own.
    body_read = read_part(body_text)
    said, fields, own_filed = raw_read, merged_fields, filed
    if check.cuts_quote:
        said, fields, own_files = without_held(check, clean.subject, body_text, att_records, anchor=anchor, vendor=_vendor_hint(raw))
        att_classifications = [kind for att, kind in zip(att_records, att_classifications, strict=True) if att in own_files]
        own_filed = [(att, kind) for att, kind in filed if att in own_files]
        whole_said, said = said, read_part(said)
        if check.quote_only_cut or check.carried.files:
            # Nothing on a page is read from the quote, nor from a held email's file it brings.
            merged_fields = fields
    owed = _said_owed(raw, clean.subject, said, fields, check, att_classifications, ctx.ours, anchor)
    if owed:
        fields = merged_fields = plain_bills.with_bill(fields, owed, own_words(said), as_of=anchor)
    from controller_inbox.links import conversation_members

    conversation = conversation_members(store, raw.id, raw.threading, raw.internet_message_id, raw.conversation_id)
    # The email being read, as the conversation checks see it (it isn't stored yet).
    me = SimpleNamespace(
        id=raw.id,
        subject=clean.subject,
        sender_name=raw.sender_name,
        sender_email=raw.sender_email,
        reply_to=raw.reply_to,
        internet_message_id=raw.internet_message_id,
        threading=dict(raw.threading),
        received_at=raw.received_at.astimezone(timezone.utc).isoformat(),
        flags=[],
        invoice_file=any(c.document_type == DocumentType.AP_INVOICE for c in att_classifications),
        invoice_key=invoice_key(fields.primary_invoice),
        amount=fields.primary_amount,
        files={att.sha256 for att in att_records if att.sha256},
        attachments=att_records,
    )
    invitation = invitation_method([*raw.attachments, *att_records], raw.meetings)
    # The meetings its invitations name, but not those of a held email's invitation that it passes on. Read before the
    # write lock is taken, so a long one keeps nobody waiting.
    theirs = {att.sha256 for att in att_records if check.carried is not None and att.id in check.carried.files}
    came_with = [att for att in came_with if not theirs or sha256_bytes(att.content or b"") not in theirs]
    found = invites(replace(raw, attachments=came_with), raw.id, now)
    holders = _holders(store, fields.primary_invoice)
    classified_email = _classify(
        store,
        settings,
        conversation=conversation,
        holders=holders,
        me=me,
        email_id=raw.id,
        subject=clean.subject,
        body=said,
        whole_body=whole_said if check.cuts_quote else body_text,
        sender_email=raw.sender_email,
        outlook_importance=raw.outlook_importance,
        attachments=att_classifications,
        fields=fields,
        as_of=as_of,
        has_attachments=bool(att_records) or raw.has_attachments,
        fraud=check.level,
        ours=ctx.ours,
        invitation=invitation,
        cleared="fraud_cleared" in verdicts,
        only_invitation=_only_invitation(att_records),
        read_at=existing.created_at if existing is not None else "",
        owed=owed,
        record=SimpleNamespace(
            id=raw.id, subject=clean.subject, body_text=said, sender_name=raw.sender_name, sender_email=raw.sender_email, reply_to=raw.reply_to,
            threading=dict(raw.threading), extracted=fields, attachments=[att for att, _kind in own_filed],
        ),
    )
    _say_what_for(classified_email, check, verdicts)
    _flag_list_to_pay(classified_email, raw, [att for att, _kind in own_filed], said, ctx.ours, check)
    if classified_email.document_type == DocumentType.AP_INVOICE and not _brings_a_bill(att_classifications):
        fields = merged_fields = invoices.of_words(fields, clean.subject, said, anchor)

    # If Graph said there were attachments but we still have none after fetch.
    has_files = bool(att_records)
    # "Please find attached" in the quoted email a reply carries is no file this one forgot.
    if (
        merged_fields.mentions_attachment
        and not has_files
        and "missing_attachment" not in classified_email.flags
        and ATTACHMENT_MENTION_RE.search(mail_asks.without_your_file(f"{raw.subject}\n{own_words(raw_read)}"))
    ):
        classified_email.flags.append("missing_attachment")
    if raw_read is not raw.body_text:  # said on the email, not left unsaid: a bill there would be missed
        classified_email.importance_reasons = [MIDDLE_NOT_READ, *classified_email.importance_reasons]

    actions = extract_actions(
        email_id=raw.id,
        subject=clean.subject,
        body=said if check.cuts_quote else body_text,
        category=classified_email.document_type,
        importance=classified_email.importance,
        fields=fields,
        bills=invoices.of(own_filed, fields, said if check.cuts_quote else body_read, anchor),
        flags=classified_email.flags,
        as_of=as_of,
        now=now,
        sender=raw.sender_name or raw.sender_email,
        has_invite=any(att.filename.lower().endswith(".ics") for att in att_records),
        invitation=invitation,
        meeting_over=all_over(found, now),
        received_on=anchor,
        entered_elsewhere=_only_talks(check, said)
        or _only_asks_when_paid(me, body_read)
        or _only_reminds(store, me, holders, body_read, as_of=anchor)
        or _entered_elsewhere(store, me, holders, conversation, own_file=me.invoice_file, fraud=check.level),
        readers=_readers(me, ctx.ours),
        files=[att.extracted_text for att in att_records],
        mailbox=settings.mailbox,
    )
    actions = money_look.line(
        actions, email_id=raw.id, subject=clean.subject, own=own_words(said), category=classified_email.document_type,
        flags=classified_email.flags, colleague=bool(company.likely(raw, ctx.ours)), created=anchor.isoformat(),
    )
    if existing is not None:
        actions = keep_task_status(actions, tasks_before(existing))

    # Nothing is written back to the mailbox: Outlook and Microsoft 365 are only read.
    writeback_status = existing.writeback_status if existing is not None and existing.writeback_status == "written" else "skipped"

    record = EmailRecord(
        id=raw.id,
        subject=clean.subject,
        sender_name=raw.sender_name,
        sender_email=raw.sender_email,
        received_at=raw.received_at.astimezone(timezone.utc).isoformat(),
        body_text=_kept_body(body_text),
        body_preview=clean.body_preview[:500],
        has_attachments=has_files,
        outlook_importance=raw.outlook_importance,
        is_read=raw.is_read,
        category=classified_email.document_type,
        category_confidence=classified_email.confidence,
        importance=classified_email.importance,
        importance_score=classified_email.importance_score,
        importance_reasons=classified_email.importance_reasons,
        flags=classified_email.flags,
        extracted=merged_fields,
        source=raw.source,
        conversation_id=raw.conversation_id,
        internet_message_id=raw.internet_message_id,
        writeback_status=writeback_status,
        created_at=(came or now).isoformat(),
        reply_to=raw.reply_to,
        attachments=att_records,
        actions=actions,
        threading=dict(raw.threading),
    )
    from controller_inbox.reading import assign_script_draft

    assign_script_draft(record, said if check.cuts_quote else None)
    # Reading the files takes a while (a scan is read with OCR), and meanwhile the user may give a fraud verdict on
    # the email, correct it, or put away or finish its tasks. That is read again with the write lock held, so it is kept rather than
    # overwritten from the copy read at the start. (Done is never written here: upsert_email leaves it alone.)
    # An invitation on mail held as possible payment fraud is no meeting: its text never reaches the calendar, only
    # which meeting it named, so Outlook's own copy of that meeting isn't shown either.
    with store.transaction() as conn:
        latest = store.get_email(raw.id, conn=conn)
        if latest is not None and existing is not None and _shown_by_you(latest) != _shown_by_you(existing):
            raise Changed(raw.id)
        verdict_changed = latest is not None and _keep_user_state(record, latest)
        # You reported or trusted someone while it was read: the check that follows that looks at stored mail only.
        verdict_changed |= store.said_by_user(conn=conn) != ctx.mark
        corrected = latest is not None and existing is not None and latest.model_status == "corrected" != existing.model_status
        store.upsert_email(record, conn=conn)
        store.keep_other_reading(record.id, other, conn=conn)
        if check.quote_only_cut:
            note_quote_cut(store, record.id, conn=conn)
        _note_unfiled(store, conn, add=record.id)  # until the steps below are done (finish_filing)
        if existing is None:
            _note_unfiled(store, conn, add=record.id, key=NEW_KEY)
        if not corrected and not verdict_changed:
            save_check(store, record, check, now=now, conn=conn)
        store.save_invites(record.id, found, sender=raw.sender_email, received=record.received_at, held=attachments_locked(record),
                           sender_name=raw.sender_name,
                           expanded=now.astimezone(timezone.utc).isoformat(timespec="seconds"), conn=conn)
        if found and not attachments_locked(record):
            # An update or a cancellation of a meeting: an earlier invitation of it no longer asks for an answer
            # (one the user snoozed or finished stays as they left it).
            for replaced in store.replaced_invitations(record.id, conn=conn):
                store.drop_open_tasks(replaced, source="meeting", conn=conn)
    from controller_inbox import cost_codes

    try:
        if corrected:
            # Filed again under the correction saved meanwhile (learn.match_correction finds it).
            refile_checked(store, settings, store.get_email(record.id) or record, now=now)
        elif verdict_changed:
            # Checked again under the verdict given meanwhile, as it would have been from the start.
            reassess_email(store, settings, store.get_email(record.id) or record, now=now)
        cost_codes.refresh(store, settings, email_ids=[record.id])
        _settle_conversation(store, settings, store.get_email(record.id) or record, conversation, now=now)
        if existing is None:  # once, when it first comes: put away again after that, it stays away
            _wake_revised(store, store.get_email(record.id) or record, conversation, said if check.cuts_quote else body_text, ctx.ours,
                          anchor=anchor, today=now.astimezone(settings.tz).date())
        _settle_questions(store, settings, store.get_email(record.id) or record, now=now)
        _settle_paid_word(store, settings, record)
        payapp.settle(store, settings, record, now=now)
        stored = store.get_email(record.id) or record
        if was_gone or attachments_locked(stored) != (existing is not None and attachments_locked(existing)):
            recheck_passed_on(store, settings, [record.id], now=now)  # who passed it on, read before it
    except Exception:
        # The email is stored and on the board: a fraud check or cost code that couldn't be saved is logged, and the
        # message isn't reported as one that couldn't be read.
        log.warning("Stored %s, but couldn't finish filing it", record.id, exc_info=True)
    with store.transaction() as conn:
        _note_unfiled(store, conn, drop=record.id)
        _note_unfiled(store, conn, drop=record.id, key=NEW_KEY)
    return store.get_email(record.id) or record


# Mail that is stored and on the board, but whose other mail hasn't been settled with it yet: CloseDesk closed on the
# way would otherwise leave an email that passes on a held one unchecked for good.
UNFILED_KEY = "mail_being_filed"


# Those of them that came for the first time: only such a one brings back a bill put away (_wake_revised).
NEW_KEY = "mail_being_filed_first"


# The same for mail that was stored already and is filed again (sort_again.py), where only what follows a change is due.
REFILED_KEY = "mail_being_refiled"

# And for mail filed again from pages of a long scan read after it came (teach.pages_read).
READ_KEY = "mail_read_from_pages"


def _note_unfiled(store: Store, conn, *, add: str = "", drop: str = "", key: str = UNFILED_KEY) -> None:
    ids = json.loads(store.get_state(key, conn=conn) or "[]")
    kept = [one for one in ids if one not in (add, drop)] + ([add] if add else [])
    if kept != ids:
        store.set_state(key, json.dumps(kept), conn=conn)


def settle_refiled(store: Store, settings: Settings, email: EmailRecord, *, now: datetime) -> None:
    """What follows when a stored email is filed differently: its pay application and cost code, and, when it is held,
    its meetings and the mail that passes it on."""
    from controller_inbox import calendar_events, cost_codes

    payapp.settle(store, settings, email, now=now)
    if store.bringing_invoices([email.id]) or store.cost_codings_for([email.id]):
        cost_codes.refresh(store, settings, email_ids=[email.id])  # to enter in AP now, or no longer
    if attachments_locked(email):
        calendar_events.follow_hold(store, settings, email, now=now)
        recheck_passed_on(store, settings, [email.id], now=now)


def finish_filing(store: Store, settings: Settings, *, now: datetime | None = None) -> None:
    """Do what was still to do for mail stored just before CloseDesk was closed: asked before mail is read, and when
    CloseDesk starts."""
    from controller_inbox import calendar_events, cost_codes, teach
    from controller_inbox.links import conversation_members

    now = now or datetime.now(timezone.utc)
    for email_id in json.loads(store.get_state(UNFILED_KEY) or "[]"):
        try:
            record = store.get_email(email_id)
            if record is not None:
                conversation = conversation_members(store, record.id, record.threading, record.internet_message_id, record.conversation_id)
                cost_codes.refresh(store, settings, email_ids=[record.id])
                _settle_conversation(store, settings, record, conversation, now=now)
                new = record.id in json.loads(store.get_state(NEW_KEY) or "[]")
                if new and "carries_held_mail" not in record.flags:  # what it passes on is not its own word
                    today = now.astimezone(settings.tz).date()
                    _wake_revised(store, store.get_email(record.id) or record, conversation, record.body_text or "",
                                  trust_context(store, settings).ours, anchor=sent_date(record.received_at, settings, fallback=today), today=today)
                _settle_questions(store, settings, store.get_email(record.id) or record, now=now)
                _settle_paid_word(store, settings, record)
                payapp.settle(store, settings, record, now=now)
                recheck_passed_on(store, settings, [record.id], now=now)
                if attachments_locked(record):
                    calendar_events.follow_hold(store, settings, record, now=now)
        except Exception as exc:
            if trouble.said(exc):
                raise
            log.warning("Couldn't finish filing %s", email_id, exc_info=True)
        with store.transaction() as conn:
            _note_unfiled(store, conn, drop=email_id)
            _note_unfiled(store, conn, drop=email_id, key=NEW_KEY)
    from controller_inbox import learn

    try:
        learn.finish_corrections(store, settings)
    except Exception as exc:
        if trouble.said(exc):
            raise
        log.warning("Couldn't finish a correction", exc_info=True)
    for email_id in json.loads(store.get_state(READ_KEY) or "[]"):
        try:
            record = store.get_email(email_id)
            if record is not None:
                teach.settle_read(store, settings, record, now=now)
        except Exception as exc:
            if trouble.said(exc):
                raise
            log.warning("Couldn't finish filing %s", email_id, exc_info=True)
        with store.transaction() as conn:
            _note_unfiled(store, conn, drop=email_id, key=READ_KEY)
    for email_id in json.loads(store.get_state(REFILED_KEY) or "[]"):
        try:
            record = store.get_email(email_id)
            if record is not None:
                settle_refiled(store, settings, record, now=now)
        except Exception as exc:
            if trouble.said(exc):
                raise
            log.warning("Couldn't finish filing %s", email_id, exc_info=True)
        with store.transaction() as conn:
            _note_unfiled(store, conn, drop=email_id, key=REFILED_KEY)


def without_held(check, subject: str, body: str, files: list[AttachmentRecord], *, anchor, vendor: str = "") -> tuple[str, ExtractedFields, list[AttachmentRecord]]:
    """What is its own in an email that passes on a held one (``check.carried``): what its sender wrote, the fields
    read in that and in its other files, and those files. The held email's figures make no task and no due date."""
    from controller_inbox.links import number_key

    passed = check.carried
    said = passed.own(body)
    if passed.under and not passed.passes_on:
        said = f"{said}\n\n{passed.under}".strip()
    kept = [att for att in files if att.id not in passed.files]
    text = said if passed.same_subject else f"{subject}\n{said}"
    fields = merged_files(extract_fields(text, as_of=anchor, extra_vendor=vendor), [(att, att.document_type) for att in kept], sent=anchor)
    fields.invoice_numbers = [number for number in fields.invoice_numbers if number_key(number) not in passed.numbers]
    return said, fields, kept


def _beside_an_invoice(files: list[AttachmentRecord], kinds: list[Classification]) -> list[Classification]:
    """What an email's files are, seen together: beside an invoice, a paper that is only a bill by its total and the email's
    words is that invoice's backup, and not a second bill."""
    plain = [kind.document_type == DocumentType.AP_INVOICE and plain_bills.REASON in kind.reasons for kind in kinds]
    if not any(plain) or all(one or kind.document_type != DocumentType.AP_INVOICE for one, kind in zip(plain, kinds)):
        return kinds
    out = []
    for att, kind, one in zip(files, kinds, plain, strict=True):
        if one:
            kind = Classification(DocumentType.OTHER, 0.3, ["a paper beside the invoice"], importance=Importance.LOW, importance_score=20)
            att.document_type = kind.document_type
            att.document_confidence, att.classification_reasons = kind.confidence, kind.reasons
        out.append(kind)
    return out


def _brings_a_bill(kinds: list[Classification]) -> bool:
    return any(kind.document_type == DocumentType.AP_INVOICE for kind in kinds)


def _flag_list_to_pay(classified, email, files: list[AttachmentRecord], said: str, ours: Collection[str], check) -> None:
    """Flag a colleague's email that asks for what is on its workbook or CSV to be paid, without saying "please pay"."""
    if (
        check.level != "high" and company.likely(email, ours) and any(is_data_file(att.filename, att.content_type) for att in files)
        and asks_to_pay_a_list(own_words(said or ""))
    ):
        classified.flags.append("pay_list")


def _said_owed(email, subject: str, said: str, fields: ExtractedFields, check, kinds: list[Classification], ours: Collection[str], sent) -> plain_bills.PlainBill | None:
    """The bill an email is in plain words (plain_bills.py), when no file of it is one. None for mail the fraud check holds or
    doubts, or that passes such mail on: that is handled as it is."""
    if check.level in {"high", "caution"} or check.passes_on or _brings_a_bill(kinds):
        return None
    if fields.invoice_numbers and (mail_words.asks_when_paid(subject, own_words(said)) or re.search(r"\bstatement\b", f"{subject}\n{said}", re.IGNORECASE)):
        return None  # it names an invoice that has, or will have, its own email: a question about that one, or a statement of it
    if mail_words.only_threatens_a_penalty(f"{email.sender_name} {email.sender_email}", own_words(said)):
        return None  # a tax office's "file or a penalty of $500.00 will be assessed": nothing is owed
    return plain_bills.in_mail(subject, said, colleague=company.likely(email, ours), as_of=sent)


def _only_talks(check, said: str) -> bool:
    """Whether an email that quotes a held one only writes about it: it brings no file to enter, and isn't a bare
    forward."""
    return check.passes_on and not check.carried.files and not check.carried.own_invoice and bool(said.strip())


def _shown_by_you(email: EmailRecord) -> list[tuple]:
    """The values you showed on the email's files."""
    return sorted((att.id, field, str(entry.get("value"))) for att in email.attachments
                  for field, entry in att.extracted_fields.taught.items() if entry.get("by") == "you")


def _keep_user_state(record: EmailRecord, latest: EmailRecord) -> bool:
    """Give ``record`` what the user did to the stored email ``latest``: its fraud verdict and what they did with
    each task. Returns whether the verdict differs from the one ``record`` was read with."""
    verdicts = [flag for flag in latest.flags if flag in VERDICT_FLAGS]
    changed = verdicts != [flag for flag in record.flags if flag in VERDICT_FLAGS]
    record.flags = [flag for flag in record.flags if flag not in VERDICT_FLAGS] + verdicts
    record.actions = keep_task_status(record.actions, tasks_before(latest))
    return changed


def _read_as_taught(store: Store, raw: RawMessage, record: AttachmentRecord, anchor) -> None:
    """Fill the fields you showed on this very file, when its email comes again after it was deleted, and those its
    sender's earlier files were taught (teach.py), read where those labels are printed."""
    from controller_inbox import teach

    for fix in store.page_fixes(record.id, record.sha256):
        shown = fix.get("anchor") or {}
        if fix["kind"] == "field" and shown.get("value"):
            record.extracted_fields = teach.with_taught(record.extracted_fields, fix["now"], str(shown["value"]), by="you", label=shown.get("label") or "")
    if not raw.sender_email:
        return
    email = SimpleNamespace(id=raw.id, sender_name=raw.sender_name, sender_email=raw.sender_email, reply_to=raw.reply_to, body_text=raw.body_text,
                            threading=dict(raw.threading), attachments=[record])
    learnt = teach.templates(store, email, not_attachment=record.id)
    if not learnt:
        return
    record.extracted_fields, _filled = teach.with_learnt(record.extracted_fields, record.extracted_text or "", learnt, as_of=anchor)


def _as_stored(raw: RawMessage, stored: EmailRecord) -> RawMessage:
    """Another copy of a stored email that has no subject or sent time of its own keeps the stored ones, so the
    email isn't renamed after the copy's file or dated the day that file was saved."""
    received = raw.received_at
    if "sent" in raw.from_file:
        received = parse_stamp(stored.received_at) or aware_utc(raw.received_at)
    subject = stored.subject if "subject" in raw.from_file and stored.subject else raw.subject
    return replace(raw, subject=subject, received_at=received)


def sent_date(received_at, settings: Settings, *, fallback):
    """The day a message was sent, in the user's time zone: what "tomorrow" in its text means. Kept for the
    modules that import it: it is ``actions.received_day``."""
    return received_day(received_at, settings.tz, fallback=fallback)


def _vendor_hint(raw: RawMessage) -> str:
    """The sender's name as a vendor to look for, when there is a sender: a file dropped on its own has none."""
    return raw.sender_name if raw.sender_email else ""


def _file_record(raw: RawMessage, raw_att, anchor, ours: Collection[str], texts: dict | None = None) -> tuple[AttachmentRecord, Classification]:
    """One attachment read, classified and its fields pulled, as stored. ``texts``: what was read of the email's files so
    far, for one that is looked at again."""
    key = (raw_att.filename, raw_att.content_type, raw_att.content)
    unmasked = (texts or {}).get(key)
    if unmasked is None:
        long_scans.next_file()
        unmasked = without_long_blanks(extract_text_from_bytes(*key))
        if texts is not None:
            texts[key] = unmasked
    text = cap(redact_financial_secrets(unmasked))
    fields = extract_fields(f"{raw_att.filename}\n{text}", as_of=anchor, extra_vendor=_vendor_hint(raw))
    # The masked text holds no bank number to read, so a bank letter's account is read before masking. Only its
    # last four are kept; every other field comes from the masked text, so no whole number is stored.
    last4, names_account = bank_numbers(unmasked[:MAX_TEXT])
    fields = replace(
        fields,
        account_last4=last4,
        mentions_routing_or_account=fields.mentions_routing_or_account or names_account,
    )
    fields = payapp.with_pay_app(fields, raw_att.filename, text)
    classified = _classify_file(raw, raw_att.filename, raw_att.content_type, text, raw_att.size_bytes or len(raw_att.content), ours)
    record = AttachmentRecord(
        id=f"{raw.id}:{raw_att.id}",
        email_id=raw.id,
        filename=raw_att.filename,
        content_type=raw_att.content_type,
        size_bytes=raw_att.size_bytes or len(raw_att.content),
        sha256=sha256_bytes(raw_att.content) if raw_att.content else "",
        extracted_text=text,
        document_type=classified.document_type,
        document_confidence=classified.confidence,
        extracted_fields=fields,
        classification_reasons=classified.reasons,
    )
    record.extracted_fields = invoices.of_file(record, anchor)
    return record, classified


# Files whose "Amount due" is what is to be paid (or taken off, on a credit memo): a tax notice and an insurance
# instalment ask for it as an invoice does. The total of a purchase order or a report is no amount to pay.
ASKS_TO_BE_PAID = frozenset({DocumentType.AP_INVOICE, DocumentType.CREDIT_MEMO, DocumentType.TAX_DOCUMENT, DocumentType.INSURANCE})
# On these the figure is what was paid, or the whole balance: also the one to show for the email.
_ONE_FIGURE = ASKS_TO_BE_PAID | {DocumentType.REMITTANCE_ADVICE, DocumentType.VENDOR_STATEMENT}


# A workbook filed as one of these asks for no money.
_NOTHING_OWED = frozenset({DocumentType.SPREADSHEET, DocumentType.OTHER, *EVERYDAY_CATEGORIES} - {DocumentType.APPROVAL_REQUEST})


def _email_fields(att: AttachmentRecord, document_type: DocumentType) -> ExtractedFields:
    """What a file adds to its email's fields. A workbook or CSV that is no invoice of its own (a close workbook,
    an AP export) lists invoice numbers that were already seen, so they don't make the email about that invoice. Nor
    does one listing several invoices, whatever it was filed as: a subledger beside an invoice is still a list."""
    fields = att.extracted_fields
    listing = document_type in {DocumentType.SPREADSHEET, DocumentType.OTHER} or len(set(fields.invoice_numbers)) > 1
    if listing and is_data_file(att.filename, att.content_type):
        fields = replace(fields, invoice_numbers=[])
    if document_type == DocumentType.VENDOR_STATEMENT:
        fields = replace(fields, due_dates=[])  # those of the invoices on it: the statement itself has none
    if document_type in _NOTHING_OWED and is_data_file(att.filename, att.content_type) and "total" not in fields.taught:
        # A report, a schedule or a list: its totals are sales, hours or balances, and no amount that is owed.
        return replace(fields, amounts=[], payable=None, not_owed=[], currencies={})
    if document_type not in ASKS_TO_BE_PAID and "total" not in fields.taught and asks_no_sum(att.extracted_text or ""):
        # A credit application's bank balance or a budget's total is no amount that is owed.
        return replace(fields, amounts=[], payable=None, not_owed=[], currencies={})
    if fields.payable is None:
        return fields
    if document_type in _ONE_FIGURE:
        return replace(fields, payable_in_file=True)
    return replace(fields, payable=None)


def merged_files(
    fields: ExtractedFields, files: invoices.Files, *, before: list[AttachmentRecord] | None = None, sent=None
) -> ExtractedFields:
    """An email's fields: what its own text says (``fields``) and what each file adds, with the number it goes by
    first. A credit memo goes by its own number, unless it came with an invoice. The amount is what its invoice files
    come to (``invoices.sum_up``); ``before`` are the files that ``fields`` hold already."""
    files = invoices.in_full(files, fields.invoice_numbers)
    every = [*((att, att.document_type) for att in before or []), *files]
    billed = any(document_type == DocumentType.AP_INVOICE for _att, document_type in every)
    for att, document_type in files:
        added = _email_fields(att, document_type)
        if billed and document_type != DocumentType.AP_INVOICE and added.payable is not None:
            added = replace(added, payable=None, payable_in_file=False)  # the credit memo beside an invoice, say
        fields = fields.merged_with(added)
    credit = fields.credit_number
    if credit and credit in fields.invoice_numbers:
        others = [number for number in fields.invoice_numbers if number != credit]
        invoice = any(document_type == DocumentType.AP_INVOICE for _att, document_type in files)
        fields.invoice_numbers = [*others, credit] if invoice else [credit, *others]
    return invoices.sum_up(fields, every, sent)


def _classify_file(raw: RawMessage, filename: str, content_type: str, text: str, size: int, ours: Collection[str]) -> Classification:
    return classify_document(
        subject=raw.subject,
        body=raw.body_text,
        filename=filename,
        sender=raw.sender_email,
        extracted_text=text,
        content_type=content_type,
        has_text=has_text(text),
        empty=not size,
        payment_rule=False,
        own_domains=company.own_mail(raw, ours),
        received_at=raw.received_at,
    )


def _unstored(attachments: list, kept: list[AttachmentRecord]) -> list:
    """The files not stored with the message yet. The same bytes under any name count as stored."""
    if not kept:
        return attachments
    hashes = {att.sha256 for att in kept if att.sha256}
    names = {att.filename for att in kept}
    return [att for att in attachments if (sha256_bytes(att.content) not in hashes if att.content else att.filename not in names)]


@dataclass
class _Way:
    """A message as it reads in one way: its files as they came, and those of them that aren't stored yet, taken out of
    their zips. ``kept``: the files stored from earlier copies of it. ``found_in``: by the id of a file that only another
    way of reading it has, the message as it reads in that way, whose words say what the file is."""

    raw: RawMessage
    files: list[RawAttachment]
    unpacked: list[RawAttachment]
    kept: list[AttachmentRecord]
    found_in: dict[str, RawMessage] = field(default_factory=dict)

    def beside(self, other: _Way, *more: RawAttachment) -> _Way:
        """This one with ``more`` and the files that only the other way of reading it has."""
        from controller_inbox.folder_mail import files_not_in, safe_filename, unique_attachments

        more = _unstored(list(more), self.kept)
        names = {safe_filename(att.filename).casefold() for att in self.kept}
        files = unique_attachments([*self.files, *files_not_in(self.files, [*more, *other.files])], taken=names)
        unpacked = _unique_ids([*self.unpacked, *files_not_in(self.unpacked, [*more, *other.unpacked])], taken=_ids(self.raw, self.kept))
        return replace(self, files=files, unpacked=unpacked, found_in={att.id: other.raw for att in unpacked[len(self.unpacked) :]})


def _ids(raw: RawMessage, kept: list[AttachmentRecord]) -> set[str]:
    return {att.id.removeprefix(f"{raw.id}:") for att in kept}


def _as_it_reads(raw: RawMessage, store: Store, mailbox: Mailbox | None, existing: EmailRecord | None, other: OtherReading | None = None) -> tuple[_Way, _Way | None]:
    """The message as it is read, and when something in it was divided anew also as it reads without that
    (``mail_parts.both_ways``). ``other``: how the stored email reads that way, which this copy of it is added to."""
    from controller_inbox.folder_mail import unique_attachments, unsealed, without_quoted

    # Another copy of a stored message: the files stored from earlier copies are kept, and this copy adds
    # only files they don't hold. A re-saved .eml often comes without the files dropped beside the first.
    stored = existing.attachments if existing is not None else []

    def read() -> _Way:
        kept = other.files if other is not None and mail_parts.as_before() else stored
        said, files = raw, list(raw.attachments)
        if raw.before is not None and mail_parts.as_before():
            text, files = raw.before.text, list(raw.before.files)
            said = replace(raw, body_text=text, body_preview=(text or raw.subject)[:240], has_attachments=bool(files), attachments=files)
        if mailbox is not None:
            if not files and (raw.has_attachments or raw.has_pictures):
                files = without_quoted(store, raw.id, list(mailbox.get_attachments(raw.id)))
            text, files = unsealed(raw.body_text, files)
            if text != raw.body_text:
                said = replace(raw, body_text=text, body_preview=text[:240])
            if existing is None:
                files = unique_attachments(files)
        said = replace(said, body_text=without_long_blanks(said.body_text))
        return _Way(said, files, _unique_ids(_unstored(explode_archives(files), kept), taken=_ids(raw, kept)), kept)

    return mail_parts.both_ways(read, always=raw.before is not None or other is not None)


@dataclass
class _Looked:
    """What the check for payment fraud found in a message as it reads in one way, and what was read of its files."""

    way: _Way
    clean: RawMessage
    records: list[AttachmentRecord]
    kinds: list[Classification]
    check: FraudCheck

    @property
    def level(self) -> int:
        return LEVELS.index(self.check.level)

    def as_it_came(self) -> OtherReading:
        return OtherReading(_kept_body(self.clean.body_text), self.records)


def _stands(email: EmailRecord) -> int:
    """How strict the last check on a stored email was, as an index of ``LEVELS``."""
    return 2 if attachments_locked(email) else 1 if "payment_caution" in email.flags else 0


class _Looks:
    """The check for payment fraud on an email about to be stored, for each way it can be read. A file is read once."""

    def __init__(self, store: Store, ctx, anchor, verdicts: Collection[str] = ()) -> None:
        self.store, self.ctx, self.anchor, self.verdicts = store, ctx, anchor, list(verdicts)
        self.texts: dict[tuple, str] = {}
        self.read: dict[tuple, tuple[AttachmentRecord, Classification]] = {}

    def _files(self, way: _Way) -> list[tuple[AttachmentRecord, Classification]]:
        out = []
        for att in way.unpacked:
            raw = way.found_in.get(att.id, way.raw)
            key = (raw.body_text, att.id, att.filename, att.content_type, att.content)
            if key not in self.read:
                self.read[key] = _file_record(raw, att, self.anchor, self.ctx.ours, self.texts)
                _read_as_taught(self.store, raw, self.read[key][0], self.anchor)
            out.append(self.read[key])
        return out

    def with_files(self, email: EmailRecord, other: OtherReading | None = None, way: _Way | None = None) -> int:
        """How strict the check is on a stored email, and on how it reads the ``other`` way, with the files of this copy of it."""
        added = [record for record, _kind in (self._files(way) if way else [])]
        found = []
        for one in (email, *([other.of(email)] if other else [])):
            one = copy.copy(one)
            one.attachments = [*one.attachments, *added]
            found.append(LEVELS.index(assess_reading(self.store, self.ctx, one).level))
        return max(found)

    def __call__(self, way: _Way) -> _Looked:
        raw = way.raw
        # The raw text is kept for field extraction (it needs the account digits to see that a bank
        # change is asked for); everything stored or shown is built from the masked text.
        clean = replace(
            raw,
            subject=redact_financial_secrets(raw.subject),
            body_text=redact_financial_secrets(raw.body_text),
            body_preview=redact_financial_secrets(raw.body_preview or raw.body_text[:240]),
        )
        files = [(att, _classify_file(raw, att.filename, att.content_type, att.extracted_text, att.size_bytes, self.ctx.ours)) for att in way.kept]
        files += self._files(way)
        records, kinds = [record for record, _kind in files], [kind for _record, kind in files]
        check = assess_reading(
            self.store,
            self.ctx,
            SimpleNamespace(
                id=raw.id, subject=clean.subject, body_text=clean.body_text, sender_name=raw.sender_name, sender_email=raw.sender_email,
                reply_to=raw.reply_to, attachments=records, flags=self.verdicts, threading=dict(raw.threading),
                internet_message_id=raw.internet_message_id, conversation_id=raw.conversation_id,
                received_at=raw.received_at.astimezone(timezone.utc).isoformat(),
            ),
        )
        return _Looked(way, clean, records, kinds, check)

    def stricter(self, way: _Way, was: _Looked) -> _Looked:
        """The email as it is read, unless the check is stricter with it as it reads undivided (``was``), as another mail
        program may show it: then that, with the text and files that were found in it beside it, where they don't make
        the check any milder."""
        from controller_inbox.folder_mail import text_beside

        try:
            looked = self(way)
            if looked.level >= was.level:
                return looked
            said = way.raw.body_text
            looked = self(was.way.beside(way, *([text_beside(said)] if said not in ("", was.way.raw.body_text) else [])))
        except Exception as exc:
            if trouble.said(exc):
                raise  # the disk is full, say: no fault of the email
            log.warning("Couldn't check an email that was divided anew: it is kept as it came", exc_info=True)
            return was
        return looked if looked.level >= was.level else was


def _add_files(
    store: Store, settings: Settings, email: EmailRecord, way: _Way, before: _Way | None, anchor, other: OtherReading | None, *, now: datetime
) -> EmailRecord:
    """Another copy of a message the model read or the user corrected: the reading stays, the files this copy
    adds are stored with it, and the fraud check runs again with them, so a bank letter among them still counts.

    Reading the files takes a while (a scan is read with OCR), and meanwhile the user may correct the email or
    give a fraud verdict on it. So the files are read first and then added to the email as it is by then."""
    if before is not None:
        look = _Looks(store, trust_context(store, settings), anchor)
        was = look.with_files(email, other, before)
        first = way.beside(before) if way.unpacked else way
        now_so = look.with_files(email, None, first)
        if not before.unpacked and max(was, now_so) < _stands(email):
            return email  # as in _read_message
        way = first if now_so >= was else before
        if other is not None or (way is not before and (way.unpacked or before.unpacked)):
            other = other or OtherReading(email.body_text, email.attachments)
            other = replace(other, files=[*other.files, *(record for record, _kind in look._files(before))])
    if not way.unpacked:
        if other is not None:
            with store.transaction() as conn:
                store.keep_other_reading(email.id, other, conn=conn)
        return email
    raw = way.raw
    ours = company.ours(store, settings)
    records = [_file_record(way.found_in.get(raw_att.id, raw), raw_att, anchor, ours)[0] for raw_att in way.unpacked]
    for record in records:
        # Read with what the sender's earlier files were taught, as a file on a new email is.
        _read_as_taught(store, raw, record, anchor)
    if raw.before is not None:
        from controller_inbox.folder_mail import write_extracted

        write_extracted(settings, replace(raw, attachments=way.files, before=None))
    # Keep dashboard edits from landing between this last read and the attachment merge.
    with store.transaction() as conn:
        email = store.get_email(email.id, conn=conn) or replace(email, read_as=b"")  # stored again when it was deleted meanwhile
        held = {att.id for att in email.attachments}
        added = [record for record in records if record.id not in held]
        earlier = list(email.attachments)
        email.attachments.extend(added)
        theirs = held_files(store, email) if added and not attachments_locked(email) else set()
        own = [(record, record.document_type) for record in added if record.id not in theirs]
        email.extracted = merged_files(email.extracted, own, before=earlier, sent=anchor)
        email.has_attachments = True
        email.flags = [flag for flag in email.flags if flag != "missing_attachment"]
        store.upsert_email(email, conn=conn)
        store.keep_other_reading(email.id, other, conn=conn)
    was_held = attachments_locked(email)
    reassess_email(store, settings, email, now=now)
    from controller_inbox import cost_codes

    cost_codes.refresh(store, settings, email_ids=[email.id])
    email = store.get_email(email.id) or email
    if attachments_locked(email) != was_held:
        recheck_passed_on(store, settings, [email.id], now=now)
    return store.get_email(email.id) or email


def _unique_ids(attachments: list, taken: set[str] = frozenset()) -> list:
    """Attachment ids must be unique within a message (they key the stored record); a repeat gets a number.
    ``taken`` are ids already stored with the message."""
    seen: set[str] = set(taken)
    out = []
    for att in attachments:
        att_id = str(att.id)
        if att_id in seen:
            number = 2
            while f"{att_id} ({number})" in seen:
                number += 1
            att = replace(att, id=f"{att_id} ({number})")
        seen.add(str(att.id))
        out.append(att)
    return out


SYNC_CURSOR = "last_sync_at"
# How many syncs in a row a message that fails (Outlook throttling, a dropped connection) holds the cursor back for.
MAX_SYNC_TRIES = 10

# The messages in Microsoft 365 that couldn't be read, named on Today (``services.not_read``) until they are, or for this long.
NOT_READ_KEY = "mailbox_not_read"
NAMED_FOR = timedelta(days=14)


def mailbox_not_read(store: Store) -> list[dict]:
    """Each message of the mailbox that couldn't be read: its ``id``, ``subject``, when it was ``received``, and when it was
    last tried (``at``). Not one that is in CloseDesk by now, under whatever id. ``scan``: another copy of it was stored
    before it failed, so it may be that email or the next scan of a copier."""
    try:
        rows = list(json.loads(store.get_state(NOT_READ_KEY) or "[]"))
    except ValueError:
        return []
    return [row for row in rows if row.get("scan") or not _is_here(store, row)]


def _is_here(store: Store, row: dict) -> bool:
    """Whether a message that couldn't be read is stored after all: under its own id, or, when it was moved in Outlook or
    filed from the drop folder since, as one with its Message-ID that came at the same moment (a copier gives every scan the
    same Message-ID)."""
    if store.has_email(row["id"]):
        return True
    ids = [one for source in ("graph", "folder", "outlook") for one in store.emails_with_message_id(row.get("message_id", ""), source)]
    return any(same_time(came, datetime.fromisoformat(row["received"])) for email in store.get_emails(ids).values() if (came := parse_stamp(email.received_at)) is not None)


def _name_not_read(store: Store, failed: list[RawMessage], read: list[RawMessage], here: set[str], now: datetime) -> None:
    """Name the messages that ``failed``, and no longer those that were ``read`` since. ``here``: the ids of those of which
    another copy is stored, and that may be another scan."""
    again = {raw.id for raw in [*failed, *read]}
    # One moved in Outlook has another id now: it is known by its Message-ID and when it came.
    moved = {(raw.internet_message_id, aware_utc(raw.received_at).isoformat()) for raw in [*failed, *read] if raw.internet_message_id}
    rows = [
        row for row in mailbox_not_read(store)
        if row["id"] not in again and (row.get("message_id"), row["received"]) not in moved and now - datetime.fromisoformat(row["at"]) < NAMED_FOR
    ]
    rows += [{"id": raw.id, "message_id": raw.internet_message_id or "", "scan": raw.id in here, "subject": redact_financial_secrets(tidy(raw.subject))[:150] or "(no subject)", "received": aware_utc(raw.received_at).isoformat(),
              "at": aware_utc(now).isoformat()} for raw in failed]
    if rows or store.get_state(NOT_READ_KEY):
        store.set_state(NOT_READ_KEY, json.dumps(rows))


def ingest_mailbox(
    mailbox: Mailbox,
    store: Store,
    settings: Settings,
    *,
    received_after: datetime | None = None,
    now: datetime | None = None,
    report: dict | None = None,
    cursor: str | None = SYNC_CURSOR,
) -> list[EmailRecord]:
    """Read every message since ``received_after``. One message that can't be read is logged in
    ``report["failed"]``, named on Today, and skipped; the rest are still read and the cursor still moves, but not past
    the earliest message that failed, so the next sync tries it again (up to ``MAX_SYNC_TRIES`` times).

    The cursor is the time the sync started, so mail that arrives while it runs is read next time.
    ``cursor=None`` leaves it alone (the sample mailbox is not a sync), and so does a sync of a window that
    starts after the cursor.
    """
    started = now or datetime.now(timezone.utc)
    finish_filing(store, settings, now=now)
    report = report if report is not None else {}
    report.setdefault("failed", [])
    processed: list[EmailRecord] = []
    retry_key = f"{cursor}_retry"
    retry = json.loads(store.get_state(retry_key) or "{}") if cursor else {}
    tries: dict[str, int] = retry.get("tries", {})
    # Resuming from a cursor held back for a failed message: the mail around it was read by the last sync.
    resumed = bool(retry) and received_after is not None and aware_utc(received_after) == datetime.fromisoformat(retry["cursor"])
    read_before = datetime.fromisoformat(retry["until"]) if resumed else None
    failed: dict[str, int] = {}
    not_read: list[RawMessage] = []
    read: list[RawMessage] = []  # those gone through without a fault, whatever id they are stored under
    here: set[str] = set()
    held: list[datetime] = []
    sample_checked = cursor is None  # the sample mailbox itself is read without a cursor
    # Read oldest first, as it came: a reply read before the email it answers would be taken for the one that
    # started their conversation (links.new_domains), and Microsoft 365 lists the newest first.
    listed = sorted(mailbox.list_messages(received_after=received_after), key=lambda raw: aware_utc(raw.received_at))
    for raw in listed:
        received = aware_utc(raw.received_at)
        if read_before and received < read_before and raw.id not in tries and store.has_email(raw.id):
            continue  # listed again only because the cursor waited for a message that failed
        filed = None if store.has_email(raw.id) else _moved_in_outlook(store, raw) or _filed_from_a_file(store, raw)
        if filed is not None and not _another_scan(filed, raw):
            read.append(raw)
            continue
        if not sample_checked:
            # The first real message from Outlook replaces the sample mailbox, as one from the drop folder does.
            sample_checked = True
            if not store.real_mail_count():
                from controller_inbox.folder_mail import remove_sample

                report["sample_cleared"] = remove_sample(store, settings)
        try:
            record = process_message(raw, store, settings, mailbox, now=now) if filed is None else _add_new_files(store, settings, mailbox, raw, filed, now=now)
            if record is not None:
                processed.append(record)
            read.append(raw)
        except Exception as exc:
            if trouble.said(exc):
                raise  # the disk is full or the database is in use: no fault of the message, so it isn't a try it had
            log.warning("Couldn't read message %s (%s)", raw.id, raw.subject, exc_info=True)
            report["failed"].append({"id": raw.id, "subject": redact_financial_secrets(raw.subject), "error": str(exc)[:300]})
            not_read.append(raw)
            if filed is not None:
                here.add(raw.id)
            failed[raw.id] = tries.get(raw.id, 0) + 1
            if failed[raw.id] < MAX_SYNC_TRIES:
                held.append(received)
    if cursor:
        _name_not_read(store, not_read, read, here, started)
    # A sync of a shorter window (``sync --hours 1``) didn't read all the mail since the cursor, or the message
    # it waits for: the cursor and the messages to try again stay as they are. With no cursor yet, the next sync
    # would look back ``lookback_hours``, so only a window reaching that far back covers it.
    previous = store.get_state(cursor) if cursor else None
    since = parse_stamp(previous) or started.astimezone(timezone.utc) - timedelta(hours=settings.lookback_hours)
    covered = received_after is None or aware_utc(received_after) <= since
    if cursor and covered:
        started = started.astimezone(timezone.utc)
        mark = min([started, *held]).isoformat()
        retry_state = json.dumps({"cursor": mark, "until": started.isoformat(), "tries": failed}) if failed else ""
        with store.transaction() as conn:
            store.set_state(cursor, mark, conn=conn)
            store.set_state(retry_key, retry_state, conn=conn)
    return processed


def _moved_in_outlook(store: Store, raw: RawMessage) -> EmailRecord | None:
    """The stored email this message is, read already under another id: Outlook gives a message a new id when it is
    moved to another folder. Only when a stored one with its Message-ID is this message (the same subject, sender and
    time): a copier gives every scan the same Message-ID, and a lookalike can copy the real vendor's."""
    from controller_inbox.mail_identity import another_message

    stored = store.get_emails(store.emails_with_message_id(raw.internet_message_id, raw.source))
    return next((email for email in stored.values() if not another_message(email, raw)), None)


def _filed_from_a_file(store: Store, raw: RawMessage) -> EmailRecord | None:
    """The stored email this message is, filed from the drop folder or classic Outlook (the same Message-ID, and
    the same subject, sender and time, as the drop folder tells a reused Message-ID apart): it isn't filed twice,
    with a second set of tasks and its own invoice flagged as a duplicate of itself."""
    from controller_inbox.mail_identity import stored_from

    return stored_from(store, raw, ("folder", "outlook"))


def _another_scan(stored: EmailRecord, raw: RawMessage) -> bool:
    """Whether a message taken for a stored email may be the next scan of a copier that gives every scan the same
    Message-ID: it came at another moment, with files. The same message has the same time wherever it is."""
    came = parse_stamp(stored.received_at)
    return raw.has_attachments and came is not None and abs(aware_utc(raw.received_at) - came) > timedelta(seconds=10)


def _add_new_files(store: Store, settings: Settings, mailbox: Mailbox, raw: RawMessage, stored: EmailRecord, *, now: datetime | None) -> EmailRecord | None:
    """Add the files of another copy of a stored message that aren't stored with it yet, as the drop folder does.
    None when it brings none."""
    from controller_inbox.folder_mail import keep_new_files, unsealed, write_extracted

    files, before = mail_parts.both_ways(lambda: unsealed(raw.body_text, list(mailbox.get_attachments(raw.id)))[1])
    copy = replace(raw, id=stored.id, source=stored.source, attachments=files, before=Reading(raw.body_text, before) if before is not None else None)
    keep_new_files(store, settings, copy, stored)
    if not copy.brings_files:
        return None
    write_extracted(settings, copy)
    return process_message(copy, store, settings, now=now)


# Characters of an email's own text that are kept, as of a file's (documents.MAX_TEXT). The fraud check reads all of it when
# the email comes, and what is kept each time it is checked again.
MAX_BODY = 400_000


_CUT_NOTE = f"\n\n[This email goes on: CloseDesk keeps its first {MAX_BODY:,} characters. Open it in Outlook to read the rest.]"


def _kept_body(text: str) -> str:
    if len(text) <= MAX_BODY:
        return text
    return f"{text[:MAX_BODY]}{_CUT_NOTE}"


def kept_in_part(text: str) -> bool:
    """Whether ``text``, a stored body, is only the start of its email: a check run on it again can't see the rest."""
    return len(text or "") > MAX_BODY and text.endswith(_CUT_NOTE)


def invites(raw: RawMessage, email_id: str, now: datetime) -> list:
    """The meetings an email's invitations name: its .ics files, and the meeting of an Outlook meeting request, at
    most ``calendar_events.MAX_ROWS``, read within ``calendar_events.ICS_SECONDS`` for them all."""
    from time import monotonic

    from controller_inbox import calendar_events

    found = [replace(meeting, email_id=email_id) for meeting in raw.meetings]
    deadline = monotonic() + calendar_events.ICS_SECONDS
    for att in raw.attachments:
        name = (att.filename or "").lower()
        # As ``invitation_method`` tells an invitation: an .ics or .vcs file, or a calendar sent as one.
        if (name.endswith((".ics", ".vcs")) or "calendar" in (att.content_type or "").lower()) and att.content:
            if len(found) >= calendar_events.MAX_ROWS:
                break
            try:
                found += calendar_events.from_ics(att.content, email_id=email_id, now=now, limit=calendar_events.MAX_ROWS - len(found), deadline=deadline)
            except Exception:  # an invitation that can't be read adds no meeting; the email is still read
                log.warning("Couldn't read the invitation %s", att.filename, exc_info=True)
    return found


def ingest_demo(store: Store, settings: Settings, *, now: datetime | None = None) -> list[EmailRecord]:
    from controller_inbox.demo import DemoMailbox

    from controller_inbox import calendar_events
    from controller_inbox.demo import demo_meetings

    mailbox = DemoMailbox(now=now)
    records = ingest_mailbox(mailbox, store, settings, now=now, cursor=None)
    anchor = now or datetime(2026, 9, 22, 8, 15, tzinfo=timezone.utc)
    store.replace_meetings(
        "demo", demo_meetings(anchor),
        start=(anchor - calendar_events.WINDOW_BACK).isoformat(), end=(anchor + calendar_events.WINDOW_AHEAD).isoformat(),
    )
    return records


def _classify(
    store: Store,
    settings: Settings,
    *,
    email_id: str,
    subject: str,
    body: str,
    sender_email: str,
    outlook_importance: str,
    attachments: list[Classification],
    fields,
    as_of,
    has_attachments: bool,
    fraud: str,
    ours: Collection[str],
    whole_body: str | None = None,
    conversation: set[str] | None = None,
    holders: list[str] | None = None,
    copies: list[str] | None = None,
    read_at: str = "",
    me=None,
    invitation: str = "",
    cleared: bool = False,
    only_invitation: bool = False,
    record=None,
    owed: plain_bills.PlainBill | None = None,
) -> Classification:
    """Script classification, then any correction the user saved for mail like it (``learn.holds_for``, judged on
    ``record``, the email itself). An email marked Not fraud
    (``cleared``) isn't held for a payment-instruction change they taught: that is their later word on it.
    ``copies``: those of ``holders`` it can be a repeat of (all of them). ``read_at``: when it was first read, for one
    sorted again (``learn.match_correction``). ``ours``: the user's own company's domains (company.py).

    The model is the parser when it is enabled. That happens after the
    script draft is built, so it can see amounts and dates. A correction
    the user already saved is kept and is not sent back to the model.
    """
    from controller_inbox.learn import HELD_BEFORE, PAYS, apply_learned, holds_for, match_correction, trusted_since
    from controller_inbox.senders import many_senders

    own_file = any(c.document_type == DocumentType.AP_INVOICE for c in attachments)
    me = me or SimpleNamespace(id=email_id, subject=subject, sender_email=sender_email, threading={}, received_at="", flags=[], invoice_file=own_file)
    holders = _holders(store, fields.primary_invoice) if holders is None else holders
    known = any(_brings_it(head) for head in store.email_heads([other for other in holders if other != email_id]))
    if not known and not own_file and mail_words.asks_when_paid(subject, own_words(body)):
        from controller_inbox.payment_questions import names_one_we_have

        known = names_one_we_have(store, settings, me, own_words(body))
    duplicate = bool(fields.primary_invoice and _repeats(store, me, holders if copies is None else copies, conversation or set(), own_file=own_file, fraud=fraud,
                                                               asks=not own_file and mail_words.asks_when_paid(subject, own_words(body)),
                                                               cancels=not own_file and _cancels(fields.primary_invoice, subject, body, []), body=body))
    classified = classify_email(
        subject=subject,
        body=body,
        whole_body=whole_body,
        sender=sender_email,
        outlook_importance=outlook_importance,
        attachments=attachments,
        fields=fields,
        as_of=as_of,
        high_amount=settings.high_amount,
        vip_senders=settings.vip_list,
        has_attachments=has_attachments,
        duplicate_invoice=duplicate,
        finance=is_finance(settings, store),
        fraud=fraud,
        invitation=invitation,
        colleague=company.likely(me, ours),
        only_invitation=only_invitation,
        pay_hold=fraud not in {"caution", "high"} and _asks_to_hold(me, subject, body, fields, ours),
        invoice_known=known,
        readers=_readers(me, ours),
        filenames=tuple(att.filename for att in getattr(record, "attachments", None) or []),
        owed=owed,
        me=_my_address(me, store, settings),
        went_to=_went_to(me),
    )
    passed_over: list[dict] = []

    def fits(lesson: dict) -> bool:
        if lesson["corrected_category"] == DocumentType.PAYMENT_INSTRUCTION_CHANGE.value:
            if cleared or trusted_since(store, lesson, sender_email=sender_email):
                return False
            passed_over.append(lesson)
        return record is None or holds_for(store, lesson, classified, record, fraud=fraud, ours=ours)

    learned = match_correction(store, sender_email=sender_email, subject=subject, email_id=email_id, read_at=read_at, fits=fits)
    own = bool(learned) and learned["email_id"] == email_id
    if learned and own and learned["corrected_category"] == DocumentType.PAYMENT_INSTRUCTION_CHANGE.value and (cleared or trusted_since(store, learned, sender_email=sender_email)):
        learned = None
    if learned:
        return apply_learned(classified, learned, own=own)
    if passed_over and record is not None and classified.document_type in PAYS and many_senders(record) != "service":
        classified.importance_reasons = [HELD_BEFORE, *classified.importance_reasons]
    if record is not None and _worth_a_look(classified, me, record, subject=subject, body=body, fields=fields, ours=ours, fraud=fraud):
        classified.flags.append(worth_a_look.FLAG)
        classified.importance_reasons.insert(0, worth_a_look.REASON)
        if classified.importance == Importance.LOW:
            classified.importance = Importance.MEDIUM
    return classified


def _worth_a_look(classified: Classification, me, record, *, fraud: str, **said) -> bool:
    """Whether an email the rules file away reads like one that needs the reader. Never one the fraud check doubts: that
    has its own warnings and its own place."""
    from controller_inbox.reading import script_folder

    if fraud in {"caution", "high"} or script_folder(classified.document_type, classified.importance, classified.flags) == "important":
        return False
    email = _weighed(classified, me, record, **said)
    return worth_a_look.brings_up(**email) and not worth_a_look.settled(
        subject=email["subject"], own=email["own"], files=email["files"], flags=classified.flags, colleague=email["colleague"]
    )


def _weighed(classified: Classification, me, record, *, subject: str, body: str, fields, ours: Collection[str]) -> dict:
    """What ``worth_a_look.signs`` is given of an email."""
    text = normalize_text(body)
    own = worth_a_look.said_in(own_words(text), [att.extracted_text or "" for att in record.attachments])
    return dict(
        subject=normalize_text(subject), own=own, files=[f"{att.filename}\n{att.extracted_text or ''}" for att in record.attachments],
        category=classified.document_type, fields=fields, sender=record.sender_email or "",
        colleague=company.likely(me, ours), quoted=bool(QUOTE_START_RE.search(text)), readers=_readers(me, ours),
    )


# "RE:" or "FW:" in any of the languages Outlook writes it (AW, WG, TR, SV, VS, RES, RV, ENC, ANTW, ODP, R, I), and
# an out-of-office's "Automatic reply:", maybe after a tag a mail server puts in front of outside mail ("[EXTERNAL]",
# "EXT:"). Microsoft 365 gives no reply headers, so for its mail the subject is all there is to go by.
_REPLY_SUBJECT = when_used(
    r"^\s*(?:(?:\[[^\]\n]{1,30}\]|[a-z]{2,12}\s*:)\s*){0,3}?"
    r"(?:re|fw|fwd|aw|wg|tr|sv|vs|res|rv|enc|antw|odp|r|i|automatic reply|auto[- ]?reply)\s*:",
    re.I,
)


def _replying(record) -> bool:
    """A reply or forward: it answers another email, or says so in its subject."""
    info = getattr(record, "threading", None) or {}
    return bool(info.get("in_reply_to") or info.get("references")) or bool(_REPLY_SUBJECT.match(getattr(record, "subject", "") or ""))


def _went_to(record) -> tuple[str, ...]:
    return tuple(address.lower() for address in (getattr(record, "threading", None) or {}).get("to") or [])


def _my_address(record, store: Store, settings: Settings) -> str:
    """The reader's own address among several the email went to: the mailbox of the settings, or the one open in Outlook.
    "" when it isn't one of them (a mailing list) or isn't known."""
    from controller_inbox.outlook_sync import ACCOUNT_KEY

    went_to = _went_to(record)
    if len(went_to) < 2:
        return ""
    mine = (settings.mailbox or store.get_state(ACCOUNT_KEY) or "").strip().lower()
    return mine if mine in went_to else ""


def _readers(record, ours: Collection[str]) -> frozenset[str]:
    """The addresses it was sent to at the user's own company, or the only one there is."""
    went_to = [address.lower() for address in (getattr(record, "threading", None) or {}).get("to") or []]
    own = company.own_mail(record, ours)
    return frozenset(went_to if len(went_to) == 1 else [address for address in went_to if domain_of(address) in own])


def _asks_to_hold(record, subject: str, body: str, fields, ours: Collection[str]) -> bool:
    """Whether a colleague asks to hold a payment. When the company can't be told, one who may be a colleague counts: a
    hold too many is only a task to look at, a missed one is a payment made."""
    from controller_inbox import pay_word

    return company.colleague(record, ours) is not False and pay_word.holds_asked(subject, body, fields.invoice_numbers)


def _talk(record) -> bool:
    """A reply (or forward) that brings no invoice file: it writes about an invoice, and is no invoice itself."""
    return _replying(record) and not _has_invoice_file(record)


def _doubtful(record, fraud: str = "") -> bool:
    """An email not to be taken at its word: held, or cautioned (``fraud`` is the level of one still being read)."""
    return fraud in {"caution", "high"} or "payment_caution" in (getattr(record, "flags", []) or []) or (
        hasattr(record, "category") and attachments_locked(record)
    )


def _has_invoice_file(record) -> bool:
    if hasattr(record, "invoice_file"):
        return bool(record.invoice_file)
    return any(att.document_type == DocumentType.AP_INVOICE for att in getattr(record, "attachments", []) or [])


def _sent_to(record, other) -> bool:
    """Whether ``other`` came from ``record``'s side of it, who answers about it: its sender, the Reply-To it asks
    answers to go to, someone it went to, or someone else at one of their companies (the vendor's own people, an AP
    clerk reached through a shared mailbox). At a free mail service only the address itself counts, as anyone can
    have one there; and when the Reply-To is at another domain, the sender is a service that sent the invoice for that
    company (QuickBooks, Bill.com), so the service's domain counts only as that one address."""
    sender = (getattr(other, "sender_email", "") or "").strip().lower()
    if not sender:
        return False
    own = (record.sender_email or "").strip().lower()
    answers = (getattr(record, "reply_to", "") or "").strip().lower()
    went_to = {address.strip().lower() for address in (record.threading or {}).get("to") or []}
    if sender in {own, answers, *went_to} - {""}:
        return True
    domain = domain_of(sender)
    if not domain or domain in FREEMAIL:
        return False
    sides = {domain_of(address) for address in went_to}
    sides.add(domain_of(answers) if answers and domain_of(answers) != domain_of(own) else domain_of(own))
    return domain in sides - {""}


def _only_invitation(attachments: list) -> bool:
    """Whether the email's files are its invitation alone (or there are none: an Outlook meeting request has no file)."""
    return all((att.filename or "").lower().endswith((".ics", ".vcs")) or "calendar" in (att.content_type or "").lower() for att in attachments)


def _only_asks_when_paid(me, body: str) -> bool:
    """A vendor asking when an invoice will be paid, without sending it again: the task is to answer, not to enter it."""
    own = own_words(read_part(body))
    return not me.invoice_file and mail_words.asks_when_paid(me.subject, own) and not mail_words.gives_the_invoice(own)


def only_asks_when_paid(email: EmailRecord) -> bool:
    """``_only_asks_when_paid`` for a stored email, whose tasks are written again."""
    return _only_asks_when_paid(SimpleNamespace(subject=email.subject, invoice_file=any(att.document_type == DocumentType.AP_INVOICE for att in email.attachments)), email.body_text)


def _asks_when_paid(email: EmailRecord) -> bool:
    """Whether a stored email asks when an invoice is paid and doesn't bring its file. It may set the invoice out: until
    the invoice comes, that is all there is of it."""
    return not _has_invoice_file(email) and mail_words.asks_when_paid(email.subject, own_words(read_part(email.body_text or "")))


# Mail that may name an invoice's number without being the invoice: a question about it, its parcel's notice, a thank-you.
ONLY_NAMES_IT = {
    DocumentType.REPLY_NEEDED, DocumentType.APPROVAL_REQUEST, DocumentType.NOTIFICATION, DocumentType.INTERNAL_FYI, DocumentType.MEETING,
    DocumentType.NEWSLETTER,
}


def _brings_it(head) -> bool:
    """Whether a stored email is an invoice itself, and is not held."""
    return (head.category == DocumentType.AP_INVOICE or head.invoice_file) and not attachments_locked(head)


def _holders(store: Store, invoice: str | None) -> list[str]:
    """Every stored email with this invoice number (``Store.find_duplicate_invoices``), looked up once per email read."""
    return store.find_duplicate_invoices(invoice, "") if invoice else []


def _as_when_first_read(me) -> None:
    """Forget how a stored email was filed: held until now, it would else count as held while it is let go, and be
    called a duplicate of the scam that names its invoice."""
    me.flags = []
    me.__dict__.pop("category", None)


def _another_vendors(me, other) -> bool:
    """Whether two emails with the same plain number ("1001", which any vendor may use) are two vendors' own invoices:
    from different companies, for different amounts, with no file in common. An amount that wasn't read, a sender who
    passes for the other, and mail from your own company (whose vendor it is can't be told from the sender) leave the
    doubt."""
    if not getattr(me, "amount", None) or not other.amount or me.amount == other.amount or me.files & other.files:
        return False
    if invoices.same_name(me.sender_name, other.sender_name) or me.sender_email.lower() == other.sender_email.lower():
        return False
    domains = domain_of(me.sender_email), domain_of(other.sender_email)
    sent_to = {domain_of(address) for one in (me, other) for address in (one.threading or {}).get("to") or []}
    return not any(domain in sent_to and domain not in FREEMAIL for domain in domains) and not passes_for(*domains)


# A reminder that adds a charge or says what happens if it waits: it wants looking at.
_MORE_THAN_A_REMINDER = when_used(
    r"\b(?:late\s+(?:fee|charge)|penalt|interest|surcharge|overdue|past\s+due|immediately|urgent|suspen|disconnect|on\s+hold|final\s+(?:notice|reminder)|this\s+week)", re.I)


def _reminds_of(store: Store, one, bill, body: str) -> bool:
    """Whether the email ``one``, with no file, only reminds of the invoice ``bill`` brought: the same company, number and
    sum, sent after it, and asking for no sooner day. ``body``: what ``one`` says."""
    if one.invoice_file or not bill.invoice_file or not one.invoice_key or one.invoice_key != bill.invoice_key:
        return False
    if (hasattr(bill, "category") and attachments_locked(bill)) or _doubtful(bill) or _doubtful(one) or not _one_company(one, bill):
        return False
    reply_to = getattr(one, "reply_to", "")
    if reply_to and domain_of(reply_to) != domain_of(one.sender_email):
        return False
    if (bill.received_at or "") > (one.received_at or "") or (getattr(one, "amount", None) and one.amount != bill.amount):
        return False
    own = own_words(read_part(body or ""))
    return plain_bills.reminds(one.subject, own) and not _MORE_THAN_A_REMINDER.search(f"{one.subject}\n{own}")


def _only_reminds(store: Store, me, holders: list[str], body: str, *, as_of: date) -> bool:
    """A reminder of an invoice whose task is still to do: that task is the one, unless it asks for a sooner day."""
    for head in store.email_heads([other for other in holders if other != me.id]):
        if not _reminds_of(store, me, head, body) or store.is_done(head.id):
            continue
        due = next((task.due_date for task in store.get_email(head.id).actions if task.source == "invoice" and task.status != ActionStatus.DONE), "")
        if due and not any(as_of.isoformat() <= said.day < due for said in days_said(own_words(read_part(body)), as_of=as_of)):
            return True
    return False


def _repeats(store: Store, me, holders: list[str], conversation: set[str], *, own_file: bool, fraud: str = "", asks: bool = False, cancels: bool = False, body: str = "") -> list[str]:
    """The other emails with ``me``'s invoice number (``holders``: all that have it), as possible duplicates.

    Each email is judged on itself, never by trusting another, and comes out the same whichever is read first. A
    reply or forward in the conversation that brings no invoice file (a colleague's "which PO is this for?", the
    vendor's answer, anyone's) is no second invoice: it never counts against the invoice, and isn't flagged unless it
    came from outside the invoice's side (``_sent_to``) and so keeps a "Code and enter" of its own. Nor is mail that only
    names it (``ONLY_NAMES_IT``), nor one that asks when it is paid, filed as a bill until the invoice came (it
    counts for another that asks, ``asks``). A reply that brings the invoice file again, sent after the invoice, is the copy: it is
    flagged (when it is read, or when the invoice is filed after it), and the invoice isn't flagged because of it.
    Nor do an invoice and the word from its sender's company that it is cancelled (``cancels``) count against each other.
    Everything else counts, as two copies of an invoice always did. Held or cautioned mail is never let off. Mail held as
    possible fraud is no duplicate of anything else: it is held, and flagged itself."""
    found = [other for other in holders if other != me.id]
    if found:  # not those you said bring another bill, or closed as copies of this one (same_bill.py)
        apart = store.different_bills(me.id) | store.closed_for(me.id)
        found = [other for other in found if other not in apart]
    if not found:
        return []
    heads = {head.id: head for head in store.email_heads(found)}
    found = [other for other in found if not (other in conversation and other in heads and _talk(heads[other]))]
    if _doubtful(me, fraud):
        return found
    # A reminder with no file is no second copy of the invoice it reminds of, whichever of the two is looked at.
    if me.invoice_file:
        found = [other for other in found if other not in heads or heads[other].invoice_file or not _reminds_of(store, heads[other], me, store.get_email(other).body_text)]
    else:
        found = [other for other in found if other not in heads or not _reminds_of(store, me, heads[other], body)]
    found = [other for other in found if other not in heads or not (attachments_locked(heads[other]) or "carries_held_mail" in heads[other].flags)]
    found = [other for other in found if other not in heads or heads[other].invoice_file or heads[other].category not in ONLY_NAMES_IT]
    own = company.own_mail(me, ())  # its own company is no customer
    if found and (mine := _made_out_to(getattr(me, "attachments", ()), own)):  # nor one made out to another customer: each has its own numbers
        apart = {
            email.id for email in store.get_emails(found).values()
            if (theirs := _made_out_to(email.attachments, own)) and all(invoices.other_customer(a, b) for a in mine for b in theirs)
        }
        found = [other for other in found if other not in apart]
    from controller_inbox.links import one_senders

    if one_senders(getattr(me, "invoice_key", "")):
        found = [other for other in found if other not in heads or not _another_vendors(me, heads[other])]
    if not asks:
        asking = {email.id for email in store.get_emails([other for other in found if other in heads and not heads[other].invoice_file]).values() if _asks_when_paid(email)}
        found = [other for other in found if other not in asking]
    if cancels:
        found = [other for other in found if other not in heads or not _one_company(me, heads[other])]
    elif found:
        theirs = [other for other in found if other in heads and not heads[other].invoice_file and _one_company(me, heads[other])]
        taken = {
            email.id for email in store.get_emails(theirs).values()
            if not attachments_locked(email) and _cancels(email.extracted.primary_invoice, email.subject, email.body_text, email.flags)
        }
        found = [other for other in found if other not in taken]
    if _talk(me) and not own_file:
        # Written about an invoice in its conversation, from its side: no copy of it. From anyone else (a lookalike
        # the fraud check didn't catch), it keeps a "Code and enter" of its own, so it is compared with the invoice.
        billed = [other for other in found if other in conversation and other in heads and not _talk(heads[other])]
        return [] if any(_sent_to(heads[other], me) for other in billed) else billed
    if me.received_at and not _replying(me):
        found = [
            other for other in found
            if not (other in conversation and other in heads and _replying(heads[other]) and (heads[other].received_at or "") > me.received_at)
        ]
    return found


def _made_out_to(attachments, own: set[str]) -> set[str]:
    """The names the files of an email are made out to."""
    return {name for att in attachments if (name := invoices.made_out_to(att.extracted_text or "", own))}


def _cancels(number: str | None, subject: str, body: str, flags: list[str]) -> bool:
    """Whether an email with no invoice file is the word that this invoice is cancelled, and asks for no money."""
    return bool(number) and cancelled.takes_back(number, subject or "", body or "", flags) and not who_owes.asks_for_money(own_words(body or ""))


def _one_company(one, other) -> bool:
    """Whether two emails are from one company: one domain, or one address at a free mail service."""
    mine, theirs = (one.sender_email or "").lower(), (other.sender_email or "").lower()
    domain = domain_of(mine)
    return mine == theirs or bool(domain) and domain not in FREEMAIL and domain == domain_of(theirs)


def _entered_elsewhere(store: Store, me, holders: list[str], conversation: set[str], *, own_file: bool, fraud: str = "") -> bool:
    """Whether a reply about an invoice needs no "Code and enter" task of its own: it brings no invoice file, and
    an email of its conversation sent no later than it, not held or cautioned, is the invoice (it brings the file, or
    isn't a reply), is about the same invoice (or the reply names none) and came from the side it is answered from
    (``_sent_to``). That email keeps its own task, always. Judged by when they were sent, not by which was read
    first, as ``_settle_conversation`` judges it, so reading the reply again changes nothing."""
    if own_file or not _talk(me) or _doubtful(me, fraud):
        return False
    about = getattr(me, "invoice_key", None)
    others = holders if about else conversation
    for head in store.email_heads([other for other in others if other != me.id and other in conversation]):
        if _talk(head) or _doubtful(head) or head.category != DocumentType.AP_INVOICE or (about and head.invoice_key != about):
            continue
        if (head.received_at or "") <= (me.received_at or "") and _sent_to(head, me):
            return True
    return False


def entered_elsewhere(store: Store, email: EmailRecord, *, head=None) -> bool:
    """``_entered_elsewhere`` for a stored email filed as it is now (the category and flags the user just corrected
    it to), with its conversation and invoice as reading it would find them. ``head`` is its ``email_heads`` row, when
    it has been looked up with others'."""
    from controller_inbox.links import conversation_members

    heads = [head] if head is not None else store.email_heads([email.id])
    if not heads:
        return False
    me = heads[0]
    if me.invoice_file or not _talk(me):
        return False
    me.category, me.flags = email.category, list(email.flags)
    conversation = conversation_members(store, email.id, email.threading, email.internet_message_id, email.conversation_id)
    # Only its conversation's emails can be the invoice: every other holder of the number needn't be looked for.
    return _entered_elsewhere(store, me, list(conversation), conversation, own_file=False)


def _settle_conversation(store: Store, settings: Settings, record: EmailRecord, conversation: set[str], *, now: datetime | None) -> None:
    """An invoice read after mail about it (the drop folder reads files by name, not by date), or cleared after being
    held: the mail of its conversation about the same invoice (or naming none) ends up as it would have had the
    invoice been read first, clean. A reply that brings no invoice file, sent no earlier than the invoice from its side
    (``_sent_to``) and not held or cautioned, loses its "Code and enter" task. A held or cautioned reply, a reply that
    brings an invoice file of its own (a lookalike's "resent as a PDF", a colleague's forward), a reply from outside
    the invoice's side, and a reply flagged when it shouldn't be are filed again, so each is or isn't a possible duplicate as when read after the invoice.
    Nothing is taken from the invoice's own email, or from any email that brings an invoice file; a task the user
    already finished or snoozed stays."""
    follow_ups.settle(store, settings, {*conversation, record.id})
    if not conversation or _talk(record) or _doubtful(record) or record.category != DocumentType.AP_INVOICE:
        return
    about = invoice_key(record.extracted.primary_invoice)
    again: list[str] = []
    for head in store.email_heads([other for other in conversation if other != record.id]):
        if head.invoice_key != about and (head.invoice_key or not _talk(head)):
            continue  # about another invoice: its own tasks stay
        flagged = "duplicate_invoice" in head.flags
        if _talk(head) and not _doubtful(head):
            ours = _sent_to(record, head)
            if not flagged and ours and (head.received_at or "") >= (record.received_at or ""):
                store.drop_open_tasks(head.id, source="invoice")
            elif flagged == ours:
                again.append(head.id)  # flagged from its side, or not flagged from outside it
        elif not flagged and (_doubtful(head) or (_replying(head) and _has_invoice_file(head))):
            again.append(head.id)
    _refile_others(store, settings, again, now=now)


# A sum in a reply that is about something else than what the bill asks ("a late fee of $50 applies", "thanks for your
# payment of ..."), unless the same words say it is the bill's new figure.
_OTHER_SUM = when_used(r"\b(?:fees?|surcharge|interest|penalt\w+|retainage|P\.?O\.?|purchase order|account balance|open invoices|received|your (?:payment|check|cheque)|paid)\b", re.I)
_NEW_FIGURE = when_used(r"\b(?:revised|corrected|amended|correct amount|new (?:total|amount)|(?:amount|balance|total) (?:is )?(?:now )?due)\b", re.I)


# "The due date is now December 24": read as "Due date: December 24".
_DAY_MOVED = when_used(r"\b(?:due date (?:is now|(?:has |was )?(?:been )?(?:changed|moved) to)|(?:changed|moved) the due date to)\s+", re.I)


def _wake_revised(store: Store, record: EmailRecord, conversation: set[str], said: str, ours: Collection[str], *, anchor: date, today: date) -> None:
    """Bring back a bill put away until later (later.py) when a reply from its side, which brings no invoice file and so
    gets no task of its own, gives another amount for it or an earlier day. A plain resend leaves it where it is, and so
    does anything held or cautioned, or a colleague's word."""
    if not _talk(record) or _doubtful(record) or domain_matches(domain_of(record.sender_email or ""), list(ours)):
        return
    away = [one for one in store.later_days() if one in conversation and one != record.id]
    if not away:
        return
    own = own_words(said or "")
    about_this = "\n".join(line for line in re.split(r"(?<=[.!?])\s+|\n", own) if _NEW_FIGURE.search(line) or not _OTHER_SUM.search(line))
    amount = extract_fields(about_this, as_of=anchor).primary_amount
    day = min(extract_fields(_DAY_MOVED.sub("due date: ", own), as_of=anchor).due_dates, default="")
    about = invoice_key(record.extracted.primary_invoice)
    for bill in store.get_emails(away).values():
        if _talk(bill) or _doubtful(bill) or bill.category != DocumentType.AP_INVOICE or not _sent_to(bill, record):
            continue
        if (about and invoice_key(bill.extracted.primary_invoice) != about) or (bill.received_at or "") > (record.received_at or ""):
            continue
        was = bill.extracted.primary_amount
        changed = amount is not None and was is not None and abs(amount - was) >= 0.005
        if changed or (day and bill.due_day and day < bill.due_day):
            store.set_later(bill.id, "", back=today.isoformat())


def _paid_word(store: Store, email: EmailRecord, ours: Collection[str]) -> bool:
    """Whether a stored email is a colleague's reply that only says an invoice is paid: Bills to pay leaves it off
    (``bills._says_paid``), so it asks nobody to enter anything."""
    from controller_inbox import bills

    return not any(att.document_type == DocumentType.AP_INVOICE for att in email.attachments) and bills._says_paid(store, email, ours)


def _settle_paid_word(store: Store, settings: Settings, record: EmailRecord) -> None:
    """An invoice read after a colleague's word that it is paid: that reply may have been filed as the bill, before it
    could be told whose company the sender is at. Its open task to enter it goes."""
    number = record.extracted.primary_invoice
    others = store.find_duplicate_invoices(number, record.id) if number else []
    replies = [head.id for head in store.email_heads(others) if (head.subject or "").lstrip().lower().startswith(("re:", "fw:", "fwd:"))]
    if replies:
        ours = company.ours(store, settings)
        for email in store.get_emails(replies).values():
            if not attachments_locked(email) and _paid_word(store, email, ours):
                store.drop_open_tasks(email.id, source="invoice")


def _settle_questions(store: Store, settings: Settings, record: EmailRecord, *, now: datetime | None) -> None:
    """An invoice read after an email that asks when it is paid: until then that email was all there was of it, and
    stood on Bills to pay. Now the invoice is the bill, and the question is filed again, as the reply to write that it is
    when it is read second."""
    from controller_inbox import asked_numbers, pay_word

    brings = record.category == DocumentType.AP_INVOICE or _has_invoice_file(record)
    numbers = {asked_numbers.same_number(number) for number in record.extracted.invoice_numbers} if brings else set()
    if not numbers or _doubtful(record) or _asks_when_paid(record):
        return
    sides = {domain_of(record.sender_email or ""), domain_of(record.reply_to or ""), pay_word.home(store, settings)} - {""}
    again = []
    for email in store.get_emails([one for one in store.bills_without_file(sides) if one != record.id]).values():
        if not attachments_locked(email) and _asks_when_paid(email):
            named = asked_numbers.read(f"{email.subject}\n{own_words(email.body_text or '')}")
            if numbers & {asked_numbers.same_number(number) for number in asked_numbers.every_number(named)}:
                again.append(email.id)
    _refile_others(store, settings, again, now=now)


def _refile_others(store: Store, settings: Settings, email_ids: list[str], *, now: datetime | None) -> None:
    """File these stored emails again under a fresh fraud check, kept as fraud.refile_checked keeps it (saved, its
    meetings following a hold), without settling their conversations again in turn."""
    ctx = trust_context(store, settings) if email_ids else None
    for email_id in email_ids:
        if (stored := store.get_email(email_id)) is not None:
            try:
                refile_checked(store, settings, stored, ctx=ctx, now=now, settle=False)
            except Exception as exc:
                trouble.in_one_email(email_id, exc)  # it stays as it was filed, and the others follow


def _say_what_for(classified: Classification, check, verdicts: list[str]) -> None:
    """Add the flags that say what the check found (``FraudCheck.flags``: a caution about changed bank details, a hold
    for gift cards or a sender you reported), and give a held email that reason instead of a payment change."""
    said = {"fraud_risk", "do_not_process", "payment_caution"}
    if getattr(check, "passes_on", False) and "carries_held_mail" in check.flags:
        # Of the one it passes on, or judged by words it shares with it.
        classified.flags = [flag for flag in classified.flags if flag not in ("duplicate_invoice", worth_a_look.FLAG)]
        classified.importance_reasons = [item for item in classified.importance_reasons if item != worth_a_look.REASON]
    classified.flags = list(dict.fromkeys([*classified.flags, *verdicts, *(flag for flag in getattr(check, "flags", []) if flag not in said)]))
    if "fraud_risk" not in classified.flags:
        another = next((signal.detail for signal in getattr(check, "signals", []) if signal.key in ("account_changed", "account_unseen")), "")
        if another:
            classified.importance_reasons = [another, *classified.importance_reasons]
    reason = held_words(classified.flags).reason if "fraud_risk" in classified.flags else ""
    if reason:
        rest = [item for item in classified.importance_reasons if not item.startswith("Possible payment-instruction")]
        classified.importance_reasons = [reason, *rest]


def rescore_stored(
    store: Store, settings: Settings, email: EmailRecord, check, *, now: datetime | None = None, settle: bool = True,
    save: Callable[[EmailRecord], None] | None = None,
) -> EmailRecord:
    """Refile a stored email after its fraud level changed (a verdict, a trusted domain, a report).

    The script draft is rebuilt from the stored text, so an overnight reading made
    under the old level is read again. Tasks keep what the user did with them (``keep_task_status``).
    As in ``process_message``, urgency is judged against today; the stored fields were
    already read against the day the mail was sent.

    The mail around it follows (``settle``), as if it had been read as it is now: when it is held now, or no longer
    held, the other emails with its invoice number are filed again (held mail is no duplicate of anything, so their
    duplicate flags change), and an invoice that is clean now settles its conversation (``_settle_conversation``).

    Raises ``Changed``, with nothing saved, when the user gave a verdict on it or corrected it since ``email`` was
    loaded: ``fraud._check_and_file``, which gives it its ``save``, files it again from what it is now.
    """
    # How it was filed until now. Not ``attachments_locked``: "Not fraud" puts its flag on the email first.
    was_held = "fraud_risk" in email.flags or email.category == DocumentType.PAYMENT_INSTRUCTION_CHANGE
    passed_on = "carries_held_mail" in email.flags
    holders, conversation = score_again(store, settings, email, check, now=now)
    (save or store.upsert_email)(email)
    if attachments_locked(email) != was_held or ("carries_held_mail" in email.flags) != passed_on:
        from controller_inbox import cost_codes

        cost_codes.refresh(store, settings, email_ids=[email.id])  # nothing to code while it waits, and again after
    if settle:
        if attachments_locked(email) != was_held:
            _refile_holders(store, settings, email, holders, conversation, now=now)
        _settle_conversation(store, settings, email, conversation, now=now)
        _settle_questions(store, settings, email, now=now)
    payapp.settle(store, settings, email, now=now)
    return store.get_email(email.id) or email


def score_again(
    store: Store, settings: Settings, email: EmailRecord, check, *, now: datetime | None = None, as_of=None,
    kinds: dict[str, Classification] | None = None, numbers=None, ours: Collection[str] | None = None,
) -> tuple[list[str], set[str]]:
    """File ``email``, a stored one, again under ``check``, without saving it (``rescore_stored`` does): its category,
    importance, flags, tasks, folder and summary. ``as_of``: the day it is urgent or overdue on (today). ``kinds``: what
    its files are, by their ids, when they were just read. ``numbers``: which emails have an invoice number, and which of
    those it can be a repeat of, known without looking through them all (``sort_again.Numbers``). Returns the emails with its invoice number, and those of its
    conversation."""
    as_of = as_of or (now or datetime.now(timezone.utc)).astimezone(settings.tz).date()
    anchor = sent_date(email.received_at, settings, fallback=as_of)
    if email.id in quote_cut(store) or {"carries_held_mail", "quotes_held_mail"} & set(email.flags):
        # While it passed on a held email's file only its own figures were kept, or its quote was left out: all of
        # them are read again, and cut down below when that still holds.
        from controller_inbox import teach

        email.extracted = teach.email_read_again(email, anchor)
    # A total you showed on one of its files counts in what it comes to.
    email.extracted = invoices.sum_up(email.extracted, [(att, att.document_type) for att in email.attachments], anchor)
    # One that passes on a held email is filed by what is its own.
    said, fields, files = email.body_text, email.extracted, email.attachments
    if check.cuts_quote:
        said, fields, files = without_held(check, email.subject, email.body_text, email.attachments, anchor=anchor,
                                           vendor=email.sender_name if email.sender_email else "")
        if check.carried.files:
            email.extracted = fields
    whole_said, said = said, read_part(said)
    ours = company.ours(store, settings) if ours is None else ours
    attachments = _beside_an_invoice(files, [(kinds or {}).get(att.id) or stored_kind(email, att, ours) for att in files])
    owed = _said_owed(email, email.subject, said or "", fields, check, attachments, ours, anchor)
    if owed:
        fields = email.extracted = plain_bills.with_bill(fields, owed, own_words(said or ""), as_of=anchor)
    from controller_inbox.links import conversation_members

    conversation = conversation_members(store, email.id, email.threading, email.internet_message_id, email.conversation_id)
    # The email as the invoice checks see it: stored, with its files' kinds as just read again.
    heads = store.email_heads([email.id])
    me = heads[0] if heads else SimpleNamespace(id=email.id, subject=email.subject, sender_email=email.sender_email, reply_to=email.reply_to,
                                                threading=email.threading, received_at=email.received_at, flags=[],
                                                invoice_key="")
    me.invoice_key = invoice_key(fields.primary_invoice)
    me.invoice_file = any(c.document_type == DocumentType.AP_INVOICE for c in attachments)
    me.attachments = email.attachments
    _as_when_first_read(me)  # judged under ``check``, the level it is filed again under
    holders = numbers.holders(fields.primary_invoice) if numbers else _holders(store, fields.primary_invoice)
    # What its invitation is: its .ics file, else the meetings saved from it (an Outlook meeting request has no file).
    meetings = store.email_meetings(email.id)
    invitation = invitation_method(email.attachments, meetings)
    classified = _classify(
        store,
        settings,
        conversation=conversation,
        holders=holders,
        copies=numbers.earlier(email, holders) if numbers else None,
        read_at=numbers.read_at(email) if numbers else email.created_at,
        record=email,
        owed=owed,
        me=me,
        email_id=email.id,
        subject=email.subject,
        body=said,
        whole_body=whole_said,
        sender_email=email.sender_email,
        outlook_importance=email.outlook_importance,
        attachments=attachments,
        fields=fields,
        as_of=as_of,
        has_attachments=email.has_attachments,
        fraud=check.level,
        ours=ours,
        invitation=invitation,
        cleared="fraud_cleared" in email.flags,
        only_invitation=_only_invitation(email.attachments),
    )
    kept = [flag for flag in email.flags if flag in VERDICT_FLAGS | {"model_said_bank_change"}]
    _say_what_for(classified, check, kept)
    _flag_list_to_pay(classified, email, files, said, ours, check)
    if classified.document_type == DocumentType.AP_INVOICE and not any(att.document_type == DocumentType.AP_INVOICE for att in email.attachments):
        email.extracted = invoices.of_words(email.extracted, email.subject, said or "", anchor)  # its files' figures stay with its own
        fields = fields if check.cuts_quote and not check.carried.files else email.extracted
    if check.quote_only_cut:
        email.extracted = fields
        note_quote_cut(store, email.id)
    email.category = classified.document_type
    email.category_confidence = classified.confidence
    email.importance = classified.importance
    email.importance_score = classified.importance_score
    email.importance_reasons = classified.importance_reasons
    email.flags = classified.flags
    fresh = extract_actions(
        email_id=email.id,
        subject=email.subject,
        body=said,
        category=email.category,
        importance=email.importance,
        fields=fields,
        bills=invoices.of([(att, att.document_type) for att in files], fields, said or "", anchor),
        flags=email.flags,
        as_of=as_of,
        now=now,
        sender=email.sender_name or email.sender_email,
        has_invite=any(att.filename.lower().endswith(".ics") for att in email.attachments),
        invitation=invitation,
        meeting_over=all_over(meetings, now or datetime.now(timezone.utc)),
        received_on=anchor,
        entered_elsewhere=_only_talks(check, said)
        or _only_asks_when_paid(me, said)
        or _only_reminds(store, me, holders, said, as_of=anchor)
        or _paid_word(store, email, ours)
        or _entered_elsewhere(store, me, holders, conversation, own_file=me.invoice_file, fraud=check.level),
        readers=_readers(me, ours),
        files=[att.extracted_text for att in email.attachments],
        mailbox=settings.mailbox,
    )
    fresh = money_look.line(
        fresh, email_id=email.id, subject=email.subject, own=own_words(said or ""), category=email.category,
        flags=email.flags, colleague=bool(company.likely(email, ours)), created=anchor.isoformat(),
    )
    # As when the email is read again: the new reading's tasks, keeping what the user did with each.
    before = tasks_before(email)
    email.actions = keep_task_status(fresh, before)
    if not attachments_locked(email):  # the task to check a pay app is made and taken away by payapp.settle
        there = {item.id for item in email.actions}
        email.actions += [item for item in before if item.source == payapp.SOURCE and item.id not in there]
    from controller_inbox.reading import assign_script_draft

    assign_script_draft(email, said if check.cuts_quote else None)
    return holders, conversation


def stored_kind(email: EmailRecord, att: AttachmentRecord, ours: Collection[str]) -> Classification:
    """What a stored email's file is, read from its text again. ``ours``: the user's own company's domains
    (company.py)."""
    return classify_document(
        subject=email.subject,
        body=email.body_text,
        filename=att.filename,
        sender=email.sender_email,
        extracted_text=att.extracted_text,
        content_type=att.content_type,
        has_text=has_text(att.extracted_text),
        empty=not att.size_bytes,
        payment_rule=False,
        own_domains=company.own_mail(email, ours),
        received_at=email.received_at,
    )


def _refile_holders(store: Store, settings: Settings, email: EmailRecord, holders: list[str], conversation: set[str], *,
                    now: datetime | None) -> None:
    """The other emails with this one's invoice number, filed again now that it is held or no longer held."""
    heads = {head.id: head for head in store.email_heads(holders)}
    _refile_others(store, settings, [other for other in holders if other != email.id and other in heads
                                     and not (other in conversation and _talk(heads[other]))], now=now)


def possible_duplicate(store: Store, email: EmailRecord, *, fraud: str) -> bool:
    """Whether a stored email's invoice number is on another email too, as ``rescore_stored`` judges it, under the
    fraud level it is about to be filed under."""
    return bool(repeats(store, email, fraud=fraud))


def repeats(store: Store, email: EmailRecord, *, fraud: str = "") -> list[str]:
    """The other emails a stored one may be a copy of (``possible_duplicate``)."""
    heads = store.email_heads([email.id])
    if not email.extracted.primary_invoice or not heads:
        return []
    from controller_inbox.links import conversation_members

    conversation = conversation_members(store, email.id, email.threading, email.internet_message_id, email.conversation_id)
    me = heads[0]
    _as_when_first_read(me)
    me.attachments = email.attachments
    return _repeats(store, me, _holders(store, email.extracted.primary_invoice), conversation, own_file=me.invoice_file, fraud=fraud, asks=_asks_when_paid(email),
                    cancels=not me.invoice_file and _cancels(email.extracted.primary_invoice, email.subject, email.body_text, []), body=email.body_text)


def follow_hold_change(store: Store, settings: Settings, email: EmailRecord, *, now: datetime | None = None) -> None:
    """The mail around a stored email that a correction holds, or lets go, follows as ``rescore_stored`` has it."""
    from controller_inbox.links import conversation_members

    conversation = conversation_members(store, email.id, email.threading, email.internet_message_id, email.conversation_id)
    _refile_holders(store, settings, email, _holders(store, email.extracted.primary_invoice), conversation, now=now)
    _settle_conversation(store, settings, email, conversation, now=now)
    _settle_questions(store, settings, email, now=now)
