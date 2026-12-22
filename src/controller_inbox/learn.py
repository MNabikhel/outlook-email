"""Corrections the user makes become the next classification for that sender.

Rules still win when a message looks like a payment-instruction change. A saved
correction cannot silence that. Everything else the user teaches is applied on
the next similar message and written to a JSONL file for a local model.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from datetime import datetime, timezone

from controller_inbox import invoices
from controller_inbox.actions import extract_actions, keep_task_status, local_today, received_day, tasks_before
from controller_inbox.calendar_events import all_over, invitation_method
from controller_inbox.classify import _INVOICE_TYPES as INVOICE_TYPES
from controller_inbox.classify import Classification, score_importance
from controller_inbox.config import Settings
from controller_inbox.models import DOCUMENT_LABELS, ActionStatus, Changed, DocumentType, EmailRecord, Importance
from controller_inbox.profile import is_finance
from controller_inbox.store import Store


def match_correction(store: Store, *, sender_email: str, subject: str, email_id: str = "", read_at: str = "") -> dict | None:
    """The correction saved for this email itself, else the latest for this sender, else one for the same subject
    from the same company. An email you corrected keeps your correction when it is filed again, even after you
    corrected another email from the sender differently.

    A subject match never crosses to another company's mail (or to another person's
    free-mail address): one vendor's "Invoice" correction must not refile everyone's invoices.

    ``read_at``: the email was read then, and is sorted again now (sort_again.py). A correction of another email made
    since is for the mail that came after it: you saw this one, and left it. One that holds mail (a payment-instruction
    change) counts all the same.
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
    known = None
    if read_at:
        known = [row for row in store.list_corrections() if (row["created_at"] or "") <= read_at or row["corrected_category"] == held]
    row = store.latest_correction(sender_email=sender) if known is None else next((row for row in known if (row["sender_email"] or "").lower() == sender), None)
    if row:
        return row
    normalized = _norm(subject)
    domain = domain_of(sender)
    if not normalized or not domain or domain in FREEMAIL:
        return None
    for row in store.list_corrections() if known is None else known:
        if _norm(row["subject"]) == normalized and domain_of(row.get("sender_email") or "") == domain:
            return row
    return None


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


def apply_learned(classification: Classification, correction: dict) -> Classification:
    corrected = DocumentType(correction["corrected_category"])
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
    if corrected == DocumentType.PAYMENT_INSTRUCTION_CHANGE:
        classification.flags = list(dict.fromkeys([*classification.flags, "fraud_risk", "do_not_process", "user_trained"]))
        classification.importance = Importance.CRITICAL
        classification.importance_score = 100
        classification.importance_reasons.insert(0, "You taught this pattern as a payment-instruction change")
        return classification

    classification.flags = [flag for flag in classification.flags if flag not in {"fraud_risk", "do_not_process"}]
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
    return classification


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
    row = {
        "id": str(uuid.uuid4()),
        "email_id": email.id,
        "previous_category": email.category.value,
        "corrected_category": corrected.value,
        "reason": reason[:500],
        "sender_email": (email.sender_email or "").lower(),
        "subject": email.subject,
        "created_at": now.astimezone(timezone.utc).replace(microsecond=0).isoformat(),
    }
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
    learned = apply_learned(learned, row)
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
    # One that passes on a held email is filed by what is its own, as when it was read.
    said, fields, files = email.body_text, email.extracted, email.attachments
    if {"carries_held_mail", "quotes_held_mail"} & set(email.flags):
        passed = recheck or fraud.assess_email(store, fraud.trust_context(store, settings), email)
        if passed.passes_on:
            said, fields, files = pipeline.without_held(passed, email.subject, email.body_text, email.attachments, anchor=received_on)
    email.actions = extract_actions(
        email_id=email.id,
        subject=email.subject,
        body=said,
        category=email.category,
        importance=email.importance,
        fields=fields,
        bills=invoices.of([(att, att.document_type) for att in files], fields, said or "", received_on),
        flags=email.flags,
        as_of=today,
        received_on=received_on,
        invitation=invitation_method(email.attachments, meetings),
        meeting_over=all_over(meetings, now),
        entered_elsewhere=pipeline.only_asks_when_paid(email) or pipeline.entered_elsewhere(store, email),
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


def _norm(value: str) -> str:
    return " ".join((value or "").casefold().split())
