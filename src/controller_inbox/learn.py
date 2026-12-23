"""Corrections the user makes become the next classification for that sender's mail like the one corrected
(``holds_for``). The email says which correction filed it, and each can be taken back (``forget``).

Rules still win when a message looks like a payment-instruction change. A saved
correction cannot silence that. Everything else the user teaches is applied on
the next similar message and written to a JSONL file for a local model.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Collection
from dataclasses import replace
from datetime import datetime, timezone

from controller_inbox import company, invoices, payapp, senders, worth_a_look
from controller_inbox.actions import extract_actions, keep_task_status, local_today, received_day, tasks_before
from controller_inbox.calendar_events import all_over, invitation_method
from controller_inbox.classify import _INVOICE_TYPES as INVOICE_TYPES, read_part
from controller_inbox.classify import Classification, score_importance
from controller_inbox.config import Settings
from controller_inbox.extract import says_an_amount_is_due
from controller_inbox.models import DOCUMENT_LABELS, ActionStatus, Changed, DocumentType, EmailRecord, Importance
from controller_inbox.patterns import when_used
from controller_inbox.profile import is_finance
from controller_inbox.store import Store


# Kinds of mail that ask for nothing: a correction to one of these must never hide mail that does.
_QUIET = {DocumentType.NEWSLETTER, DocumentType.NOTIFICATION, DocumentType.INTERNAL_FYI, DocumentType.OTHER}
_ONLY_TO_KNOW = {DocumentType.NEWSLETTER, DocumentType.INTERNAL_FYI}
_ASKS = {DocumentType.REPLY_NEEDED, DocumentType.APPROVAL_REQUEST, DocumentType.WIRE_ACH_REQUEST}
PAYS = INVOICE_TYPES | {DocumentType.WIRE_ACH_REQUEST, DocumentType.APPROVAL_REQUEST, DocumentType.VENDOR_STATEMENT}
_ANSWERS = when_used(r"^\s*(?:(?:re|fwd?|aw|wg|tr|sv|vs|rv|antw)\s*:\s*)+", re.I)
_UNSUBSCRIBE = when_used(r"\bunsubscribe\b", re.I)

_OWED = when_used(r"\b(?:past[- ]due|over-?due|(?:amount|balance|payment)\s+(?:is\s+)?due|balance\s+of|final\s+notice|please\s+(?:pay|remit))\b", re.I)


def match_correction(
    store: Store, *, sender_email: str, subject: str, email_id: str = "", read_at: str = "", fits: Callable[[dict], bool] | None = None
) -> dict | None:
    """The correction saved for this email itself, else the latest for this sender, else one for the same subject
    from the same company. An email you corrected keeps your correction when it is filed again, even after you
    corrected another email from the sender differently.

    A subject match never crosses to another company's mail (or to another person's
    free-mail address): one vendor's "Invoice" correction must not refile everyone's invoices.

    ``fits``: whether a correction of another email is about mail like this one (``holds_for``); one that isn't is
    passed over.

    ``read_at``: the email was read then, and is filed again now. A correction of another email made since is for the
    mail that came after it: you saw this one, and left it. One that holds mail (a payment-instruction change) counts
    all the same.
    """
    from controller_inbox.fraud import FREEMAIL, domain_of

    if email_id:
        own = store.email_correction(email_id)
        if own:
            return own
    sender = (sender_email or "").strip().lower()
    if not sender:
        return None
    held = DocumentType.PAYMENT_INSTRUCTION_CHANGE.value
    known = [
        row for row in store.list_corrections()
        if not read_at or _moment(row["created_at"]) <= _moment(read_at) or row["corrected_category"] == held
    ]
    normalized = _norm(subject)
    domain = domain_of(sender)
    found = [row for row in known if (row["sender_email"] or "").lower() == sender]
    if normalized and domain and domain not in FREEMAIL:
        found += [
            row for row in known
            if _norm(row["subject"]) == normalized and domain_of(row["sender_email"] or "") == domain and (row["sender_email"] or "").lower() != sender
        ]
    return next((row for row in found if fits is None or fits(row)), None)


def holds_for(store: Store, correction: dict, fresh: Classification, email, *, fraud: str, ours: Collection[str] = ()) -> bool:
    """Whether what you said of one email holds for ``email``, another one, read as ``fresh``: it does for mail like it.

    An address that passes on many companies' mail (``senders.many_senders``) is no one sender: there it must be the same
    vendor's, or mail with the same subject and nothing to enter. Mail with an invoice to enter, or something urgent, is
    never filed away as a newsletter or the like, and what you said of mail with no bill never refiles one that brings a
    bill. A payment-instruction change you found holds the sender's
    later mail; a colleague's, whose name anyone can borrow, or what a shared address sends, only when the check warns
    of it too."""
    target, previous = DocumentType(correction["corrected_category"]), correction.get("previous_category") or ""
    kind, fields = fresh.document_type, email.extracted
    has_bill = any(att.document_type in INVOICE_TYPES for att in email.attachments)
    many = senders.many_senders(email, ours)
    alike = subjects_alike(email.subject, correction.get("subject") or "")
    same_sender = not many
    if many:
        taught_on = store.get_email(correction["email_id"] or "")
        same_sender = alike and not has_bill or taught_on is not None and senders.from_one_vendor(email, taught_on, ours)
    if target == DocumentType.PAYMENT_INSTRUCTION_CHANGE:
        # One who only may be a colleague is held as any other sender is.
        unsure = many == "colleague" and company.colleague(email, ours) is None and not company.likely(email, ours)
        return not many or unsure or (fraud in ("caution", "high") and (many != "service" or same_sender))
    if kind in _ASKS and target not in _ASKS and not alike:
        # A question, an approval or a wire is taken for what it reads as, unless a machine sends it.
        if many or kind.value != previous or not _UNSUBSCRIBE.search(email.body_text or ""):
            return False
    if target in _QUIET:
        figures = kind in INVOICE_TYPES and fields.primary_invoice and fields.primary_amount is not None
        if has_bill or figures or fresh.importance == Importance.CRITICAL or (fresh.importance == Importance.HIGH and not alike):
            return False
        if kind in _QUIET:
            # A sum to pay in words alone reads as other mail: "your balance of $6,250.00 is past due".
            text = f"{email.subject}\n{email.body_text or ''}"
            owed = _OWED.search(text) or (fields.primary_amount is not None and not _UNSUBSCRIBE.search(text))
            return alike or (many != "colleague" and not owed)
        return same_sender and (kind.value == previous or (alike and kind not in _ASKS))
    if not same_sender:
        return False
    if target not in INVOICE_TYPES and previous not in {made.value for made in INVOICE_TYPES} and _brings_a_bill(email):
        # What was said of mail with nothing to enter never takes an invoice's task.
        taught_on = store.get_email(correction.get("email_id") or "")
        if taught_on is None or not _brings_a_bill(taught_on):
            return False
    if kind == target or alike:
        return True
    if target in INVOICE_TYPES and not (has_bill or fields.primary_invoice or fields.primary_amount is not None):
        return False  # nothing in it to enter
    return kind.value == previous or (kind in _QUIET and previous in {quiet.value for quiet in _QUIET})


def _brings_a_bill(email: EmailRecord) -> bool:
    """An invoice file, or one written in the mail that asks for its sum. A payment advice or an order that only names an
    invoice and its figure brings none."""
    if any(att.document_type in INVOICE_TYPES for att in email.attachments):
        return True
    fields = email.extracted
    return bool(fields.primary_invoice and fields.primary_amount is not None) and says_an_amount_is_due(email.body_text or "")


def trusted_since(store: Store, correction: dict, *, sender_email: str) -> bool:
    """Whether you marked this sender (or their domain) "Not fraud" after teaching their mail as a payment-instruction
    change. Your later word wins: their mail is no longer held for the teaching (the fraud check still runs)."""
    from controller_inbox.fraud import domain_of

    if correction.get("corrected_category") != DocumentType.PAYMENT_INSTRUCTION_CHANGE.value:
        return False
    sender = (sender_email or "").strip().lower()
    wanted = {("sender", sender), ("domain", domain_of(sender))}
    taught = correction.get("created_at") or ""
    return any(
        (row["kind"], row["value"]) in wanted and row["verdict"] == "safe" and (row.get("created_at") or "") >= taught
        for row in store.trust_entries()
        if sender
    )


# What an email says when a correction of another one from its sender decided how it is filed.
HELD_BEFORE = "You marked another email from this address as a payment-instruction change: check before paying"


def lesson_note(correction: dict) -> str:
    """What an email filed by a correction of another one says about it."""
    subject = (correction.get("subject") or "").strip()
    subject = subject if len(subject) <= 90 else subject[:89].rstrip() + "…"
    other = f"“{subject}”" if subject else "another email from this sender"
    corrected = DocumentType(correction["corrected_category"])
    if corrected == DocumentType.PAYMENT_INSTRUCTION_CHANGE:
        return f"Held because you corrected {other} to {DOCUMENT_LABELS[corrected]}"
    return f"Filed as {DOCUMENT_LABELS[corrected]} because you corrected {other}"


def lesson_of(store: Store, email: EmailRecord) -> dict | None:
    """The correction of another email that this one is filed by, or None: it isn't, or you corrected it yourself."""
    if "user_trained" not in email.flags or store.email_correction(email.id):
        return None
    first = None
    same_kind: list[dict] = []

    def look(row: dict) -> bool:
        nonlocal first
        if first is None and lesson_note(row) in email.importance_reasons:
            first = row
        if row["corrected_category"] == email.category.value:
            same_kind.append(row)
        return False

    match_correction(store, sender_email=email.sender_email, subject=email.subject, fits=look)
    # One filed by an older CloseDesk doesn't say which: the latest that files mail as this kind.
    return first or (same_kind[0] if same_kind else None)


def corrected_by_you(email: EmailRecord) -> bool:
    """Whether you corrected this very email, not another one that it is filed by."""
    return email.model_status == "corrected" and any(reason.startswith("You corrected this") for reason in email.importance_reasons)


def _filed_by(store: Store, row: dict) -> list[str]:
    """The other emails this correction files."""
    from controller_inbox.fraud import domain_of

    found = []
    for email_id in store.filed_by_lessons(domain_of(row["sender_email"] or "")):
        email = store.get_email(email_id)
        lesson = lesson_of(store, email) if email is not None else None
        if lesson is not None and lesson["id"] == row["id"]:
            found.append(email_id)
    return found


def frees(store: Store, row: dict) -> bool:
    """Whether mail this correction files is held: taking it back can let that go."""
    from controller_inbox.fraud import attachments_locked

    if row["corrected_category"] != DocumentType.PAYMENT_INSTRUCTION_CHANGE.value or row.get("forgotten_at"):
        return False
    return any(attachments_locked(email) for email in store.get_emails(_filed_by(store, row)).values())


def lesson_view(store: Store, email: EmailRecord) -> dict | None:
    """What the email's page says of the correction that filed it, and which to take back: {id, said}."""
    row = lesson_of(store, email)
    return {"id": row["id"], "said": f"{lesson_note(row)}: {row['reason']}" if row.get("reason") else lesson_note(row), "frees": frees(store, row)} if row else None


def lessons_view(store: Store, *, limit: int = 200) -> list[dict]:
    """What your corrections teach, for Settings: newest first."""
    return [
        {"id": row["id"], "subject": row["subject"] or "(no subject)", "sender": row["sender_email"] or "", "reason": row["reason"] or "",
         "category_label": DOCUMENT_LABELS[DocumentType(row["corrected_category"])], "created_at": row["created_at"] or "", "frees": frees(store, row)}
        for row in store.list_corrections()[:limit]
    ]


def forget(store: Store, settings: Settings, correction_id: str) -> int:
    """Take back what a correction teaches. The email you corrected stays as you filed it; the others it filed are filed
    again as they read. Returns how many those were."""
    from controller_inbox import cost_codes, fraud

    row = store.correction(correction_id)
    if row is None:
        raise KeyError(correction_id)
    if row.get("forgotten_at"):
        return 0
    filed = _filed_by(store, row)
    store.forget_correction(row["id"], at=datetime.now(timezone.utc).replace(microsecond=0).isoformat())
    export_training(store, settings)
    ctx = fraud.trust_context(store, settings) if filed else None

    def read_anew(email: EmailRecord) -> bool:
        if store.email_correction(email.id):
            return False  # you corrected it yourself meanwhile: it stays as you filed it
        email.model_status = "script_draft"  # the reading it had was made under the correction
        return True

    turned = []
    for email_id in filed:
        email = store.get_email(email_id)
        if email is None:
            continue
        was_held = fraud.attachments_locked(email)
        email = fraud.refile_checked(store, settings, email, ctx=ctx, change=read_anew)
        if fraud.attachments_locked(email) != was_held:
            turned.append(email_id)
    if filed:
        cost_codes.refresh(store, settings, email_ids=filed)
    if turned:
        fraud.recheck_passed_on(store, settings, turned, ctx=ctx)
    if row["corrected_category"] == DocumentType.PAYMENT_INSTRUCTION_CHANGE.value:
        _drop_held_before(store, fraud.domain_of(row["sender_email"] or ""))
    return len(filed)


def _drop_held_before(store: Store, domain: str) -> None:
    """Mail that a payment-instruction lesson was passed over for still says one was marked: once no correction teaches
    that of its sender, it no longer does."""
    held = DocumentType.PAYMENT_INSTRUCTION_CHANGE.value
    for email_id in store.email_ids_from(domain=domain) if domain else []:
        while (email := store.get_email(email_id)) is not None and HELD_BEFORE in email.importance_reasons:
            teaches = lambda row: row["corrected_category"] == held and not trusted_since(store, row, sender_email=email.sender_email)  # noqa: E731
            if match_correction(store, sender_email=email.sender_email, subject=email.subject, fits=teaches):
                break
            email.importance_reasons = [reason for reason in email.importance_reasons if reason != HELD_BEFORE]
            try:
                store.upsert_email(email)
            except Changed:  # filed again this moment: the note comes off what it is now
                continue
            break


def apply_learned(classification: Classification, correction: dict, *, own: bool = False) -> Classification:
    """``own``: the correction is of this email itself."""
    corrected = DocumentType(correction["corrected_category"])
    # Your word on what it is counts, not a guess that it may need you.
    classification.flags = [flag for flag in classification.flags if flag != worth_a_look.FLAG]
    classification.importance_reasons = [item for item in classification.importance_reasons if item != worth_a_look.REASON]
    if corrected != classification.document_type:
        # "Nothing to do" and "a W-9 to file" were said of the kind it was taken for.
        classification.flags = [flag for flag in classification.flags if flag not in {"for_information", "vendor_form"}]
    reason = (correction.get("reason") or "").strip()
    if (
        "fraud_risk" in classification.flags
        and corrected != DocumentType.PAYMENT_INSTRUCTION_CHANGE
    ):
        classification.reasons.append("Kept the payment-instruction warning. A saved correction cannot clear it.")
        return classification

    classification.document_type = corrected
    classification.confidence = 0.99
    note = f"Learned from you: {reason}" if reason else "Learned from a correction you saved"
    classification.reasons.insert(0, note)
    said = f"You corrected this to {DOCUMENT_LABELS[corrected]}: {reason}" if own else lesson_note(correction)
    if corrected == DocumentType.PAYMENT_INSTRUCTION_CHANGE:
        classification.flags = list(dict.fromkeys([*classification.flags, "fraud_risk", "do_not_process", "user_trained"]))
        classification.importance = Importance.CRITICAL
        classification.importance_score = 100
        classification.importance_reasons.insert(0, said)
        return classification

    classification.flags = [flag for flag in classification.flags if flag not in {"fraud_risk", "do_not_process"}]
    if own and corrected in _ONLY_TO_KNOW:
        # You said of this very email that there is nothing to do: nobody waits for an answer, whatever its words say.
        classification.flags = [flag for flag in classification.flags if flag not in {"asks_you", "act_by", "answers_you"}] + ["for_information"]
    classification.flags.append("user_trained")
    if classification.scoring:
        # Score it as the learned category, as ``record_correction`` does: a no-reply notice learned as an invoice
        # must not keep the notice's Low score and "Automated notification".
        classification.importance, classification.importance_score, classification.importance_reasons = score_importance(
            category=corrected, flags=classification.flags, **classification.scoring
        )
    if corrected == DocumentType.NEWSLETTER:
        classification.importance = Importance.LOW
        classification.importance_score = min(classification.importance_score, 15)
    classification.importance_reasons = [said, *classification.importance_reasons]
    return classification


# Corrections being carried out, {email id: what was said}: CloseDesk closed on the way does the rest at the next start.
PENDING_KEY = "corrections_being_made"


def _pending(store: Store) -> dict[str, dict]:
    try:
        return json.loads(store.get_state(PENDING_KEY) or "{}")
    except ValueError:
        return {}


def _note_pending(store: Store, email_id: str, said: dict | None) -> None:
    with store.transaction() as conn:
        waiting = json.loads(store.get_state(PENDING_KEY, conn=conn) or "{}")
        if said is None:
            if waiting.pop(email_id, None) is None:
                return
        else:
            waiting[email_id] = said
        store.set_state(PENDING_KEY, json.dumps(waiting) if waiting else "", conn=conn)


def finish_corrections(store: Store, settings: Settings) -> None:
    """Carry out the corrections CloseDesk was closed on, and check again the mail that passes those emails on. One that
    would let a held email go is left as it is: a hold is only let go while you watch."""
    from controller_inbox import fraud

    for email_id, said in _pending(store).items():
        email = store.get_email(email_id)
        if email is not None and (not fraud.attachments_locked(email) or said["category"] == DocumentType.PAYMENT_INSTRUCTION_CHANGE.value):
            record_correction(store, settings, email_id=email_id, corrected_category=said["category"], reason=said["reason"],
                              now=datetime.fromisoformat(said["at"]))
            fraud.recheck_passed_on(store, settings, [email_id])
        _note_pending(store, email_id, None)


def record_correction(
    store: Store,
    settings: Settings,
    *,
    email_id: str,
    corrected_category: str,
    reason: str,
    now: datetime | None = None,
) -> dict:
    """File an email under the category the user says it is, and remember that for its sender. ``now``: the board's
    moment, which in the sample mailbox is the sample's own day."""
    now = now or datetime.now(timezone.utc)
    email = store.get_email(email_id)
    if email is None:
        raise KeyError(email_id)
    corrected = DocumentType(corrected_category)
    reason = reason.strip()
    if len(reason) < 3:
        raise ValueError("Say why this category was wrong so the next message can learn from it.")
    _note_pending(store, email.id, {"category": corrected.value, "reason": reason, "at": now.isoformat()})
    try:
        row = _carry_out(store, settings, email, corrected, reason, now=now)
    except Exception:  # the person is told it didn't work: it isn't done behind their back later
        _note_pending(store, email.id, None)
        raise
    _note_pending(store, email.id, None)
    return row


def _carry_out(store: Store, settings: Settings, email: EmailRecord, corrected: DocumentType, reason: str, *, now: datetime) -> dict:
    """``record_correction``, once what was said is noted."""
    email_id = email.id
    # What CloseDesk read it as, not what an earlier correction made of it.
    earlier = store.email_correction(email.id) or lesson_of(store, email)
    row = {
        "id": str(uuid.uuid4()),
        "email_id": email.id,
        "previous_category": (earlier or {}).get("previous_category") or email.category.value,
        "corrected_category": corrected.value,
        "reason": reason[:500],
        "sender_email": (email.sender_email or "").lower(),
        "subject": email.subject,
        "created_at": now.astimezone(timezone.utc).replace(microsecond=0).isoformat(),
    }
    taught_held = (store.email_correction(email.id) or {}).get("corrected_category") == DocumentType.PAYMENT_INSTRUCTION_CHANGE.value
    store.add_correction(row)
    export_training(store, settings)
    from controller_inbox import calendar_events, cost_codes, fraud, pipeline

    logged: set[str] = set()
    held = fraud.attachments_locked(email)
    while True:
        try:
            email, recheck, was_held = _file_corrected(store, settings, email, row, now=now, logged=logged)
        except Changed:  # read or filed again by a run this moment: your correction goes on what it is now
            email = store.get_email(email_id)
            if email is None:
                raise KeyError(email_id) from None
            if corrected != DocumentType.PAYMENT_INSTRUCTION_CHANGE and fraud.attachments_locked(email) and not held:
                return row  # held since you said so: only what you say about that lets it go, and then it is filed as this
            continue
        break

    email = store.get_email(email_id) or email
    if recheck is not None and fraud.attachments_locked(email) != was_held:
        pipeline.follow_hold_change(store, settings, email, now=now)
        fraud.recheck_passed_on(store, settings, [email.id], now=now)
    calendar_events.follow_hold(store, settings, email, now=now)  # held or cleared by the correction: its meetings follow

    cost_codes.refresh(store, settings, email_ids=[email.id])
    payapp.settle(store, settings, store.get_email(email.id) or email, now=now)
    if taught_held and corrected != DocumentType.PAYMENT_INSTRUCTION_CHANGE:
        _drop_held_before(store, fraud.domain_of(row["sender_email"]))
    return row


def _file_corrected(store: Store, settings: Settings, email: EmailRecord, row: dict, *, now: datetime, logged: set[str]):
    """Save ``email`` under the correction ``row``: its flags, priority, tasks and words follow. Returns it, the fraud
    check it was given when the correction is a verdict too, and whether it was held before. ``logged``: the verdicts
    this correction has put in the fraud log already."""
    corrected, reason = DocumentType(row["corrected_category"]), row["reason"]
    learned = Classification(
        document_type=email.category,
        confidence=email.category_confidence,
        reasons=list(email.importance_reasons),
        flags=list(email.flags),
        importance=email.importance,
        importance_score=email.importance_score,
        importance_reasons=list(email.importance_reasons),
    )
    # Manual correction is explicit, including clearing a fraud flag on THIS message.
    learned.flags = [flag for flag in learned.flags if flag not in {"fraud_risk", "do_not_process"}]
    learned = apply_learned(learned, row, own=True)
    if corrected != DocumentType.PAYMENT_INSTRUCTION_CHANGE:
        learned.flags = [flag for flag in learned.flags if flag not in {"fraud_risk", "do_not_process"}]
        learned.flags.append("user_trained")

    from controller_inbox import fraud, pipeline

    was_held = fraud.attachments_locked(email)
    was_fraud = "fraud_risk" in email.flags or email.category == DocumentType.PAYMENT_INSTRUCTION_CHANGE
    recheck = None
    if was_fraud != (corrected == DocumentType.PAYMENT_INSTRUCTION_CHANGE):
        keep, drop = ("fraud_confirmed", "fraud_cleared") if not was_fraud else ("fraud_cleared", "fraud_confirmed")
        learned.flags = [flag for flag in learned.flags if flag != drop] + [keep]
        event = "marked_safe" if was_fraud else "marked_fraud"
        if event not in logged:
            logged.add(event)
            check = store.fraud_check(email.id)
            store.log_fraud(
                {
                    "at": row["created_at"],
                    "email_id": email.id,
                    "event": event,
                    "level": check["level"] if check else "",
                    "score": check["score"] if check else 0,
                    "sender_email": row["sender_email"],
                    "subject": email.subject,
                    "signals": check["signals"] if check else [],
                    "note": f"scope: email — category corrected to {DOCUMENT_LABELS[corrected]}: {reason[:200]}",
                }
            )
        # Checked again under that verdict, before it is scored and its tasks are written, as Not fraud does it: changed
        # bank details still get a caution and a phone call before anyone pays.
        recheck = fraud.assess_email(store, fraud.trust_context(store, settings), replace(email, flags=learned.flags))
        learned.flags = [flag for flag in learned.flags if flag not in fraud.CAUTION_FLAGS | {"duplicate_invoice"}] + recheck.flags
        if corrected in INVOICE_TYPES and pipeline.possible_duplicate(store, email, fraud=recheck.level):
            learned.flags.append("duplicate_invoice")

    # Text dates are read from the day it arrived; priorities are measured from today.
    today = local_today(settings.tz, now)
    received_on = received_day(email.received_at, settings.tz, fallback=today)
    if corrected != DocumentType.PAYMENT_INSTRUCTION_CHANGE:
        # Score it again as the corrected category, as a refiled email is (pipeline.rescore_stored):
        # a fraud email corrected to a wire request must not stay Critical for the fraud reason.
        importance, score, reasons = score_importance(
            category=corrected,
            flags=learned.flags,
            fields=email.extracted,
            outlook_importance=email.outlook_importance,
            sender=email.sender_email,
            as_of=today,
            high_amount=settings.high_amount,
            vip_senders=settings.vip_list,
            subject=email.subject,
            body=email.body_text,
            finance=is_finance(settings, store),
        )
        if corrected == DocumentType.NEWSLETTER:
            importance, score = Importance.LOW, min(score, 15)
        learned.importance, learned.importance_score, learned.importance_reasons = importance, score, reasons
    email.category = learned.document_type
    email.category_confidence = learned.confidence
    email.flags = list(dict.fromkeys(learned.flags))
    email.importance = learned.importance
    email.importance_score = learned.importance_score
    email.importance_reasons = [f"You corrected this to {DOCUMENT_LABELS[corrected]}: {reason}"] + [
        item for item in learned.importance_reasons if not item.startswith("You corrected")
    ]
    stored = tasks_before(email)
    meetings = store.email_meetings(email.id)  # an Outlook meeting request has no file to say what it is
    # One that passes on a held email, or quotes its words, is filed by what is its own, as when it was read.
    said, fields, files = email.body_text, email.extracted, email.attachments
    if {"carries_held_mail", "quotes_held_mail"} & set(email.flags) or email.id in fraud.quote_cut(store):
        passed = recheck or fraud.assess_email(store, fraud.trust_context(store, settings), email)
        if passed.cuts_quote:
            said, fields, files = pipeline.without_held(passed, email.subject, email.body_text, email.attachments, anchor=received_on)
    email.actions = extract_actions(
        email_id=email.id,
        subject=email.subject,
        body=said,
        category=email.category,
        importance=email.importance,
        fields=fields,
        bills=invoices.of([(att, att.document_type) for att in files], fields, read_part(said or ""), received_on),
        flags=email.flags,
        as_of=today,
        sender=email.sender_name or email.sender_email,
        has_invite=any(att.filename.lower().endswith(".ics") for att in email.attachments),
        received_on=received_on,
        invitation=invitation_method(email.attachments, meetings),
        meeting_over=all_over(meetings, now),
        entered_elsewhere=pipeline.only_asks_when_paid(email) or pipeline.entered_elsewhere(store, email),
        readers=pipeline._readers(email, company.ours(store, settings)),
        files=[att.extracted_text for att in email.attachments],
        mailbox=settings.mailbox,
    )
    # The tasks are written again for the new category; one it still asks for keeps what the user did with it.
    # A snoozed task it no longer asks for goes (it would come back when the snooze ends); a finished one stays.
    asked = {item.title.strip().lower() for item in email.actions}
    email.actions = [
        item for item in keep_task_status(email.actions, stored)
        if item.title.strip().lower() in asked or item.status == ActionStatus.DONE
    ]
    from controller_inbox.reading import assign_script_draft

    assign_script_draft(email, said)
    email.model_status = "corrected"
    with store.transaction() as conn:
        store.upsert_email(email, conn=conn)
        if recheck is not None:
            fraud.save_check(store, email, recheck, now=now, conn=conn)
    return email, recheck, was_held


def export_training(store: Store, settings: Settings) -> None:
    settings.training_path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for row in store.list_corrections():
        lines.append(
            json.dumps(
                {
                    "sender": row["sender_email"],
                    "subject": row["subject"],
                    "previous_category": row["previous_category"],
                    "category": row["corrected_category"],
                    "reason": row["reason"],
                },
                ensure_ascii=False,
            )
        )
    settings.training_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def _moment(value: str | None) -> datetime:
    try:
        at = datetime.fromisoformat(value or "")
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _norm(value: str) -> str:
    return " ".join((value or "").casefold().split())


def subjects_alike(one: str, other: str) -> bool:
    return bool(_like(one)) and _like(one) == _like(other)


def _like(subject: str) -> str:
    """A subject without its "RE:", numbers and dates: "Weekly pack 3" and "RE: Weekly pack 4" are alike."""
    return _norm(re.sub(r"(?<!\S)\S*\d\S*", " ", _ANSWERS.sub("", subject or "")))
