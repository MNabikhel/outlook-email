"""The other email with the same invoice number: which it is, what differs, and what the user said about the two.

Two emails with one invoice number are one bill sent twice, a corrected bill, or two vendors' own numbers. Nobody can
tell for sure but the user: this says what is known, and remembers the answer (``copy_answers``)."""

from __future__ import annotations

from datetime import date

from controller_inbox import bills, fraud
from controller_inbox.actions import received_day
from controller_inbox.clock import day_words, format_when
from controller_inbox.models import EmailRecord
from controller_inbox.money import fmt_money, symbol_for
from controller_inbox.pipeline import _one_company, repeats
from controller_inbox.services import Invalid, Missing
from controller_inbox.store import Store, invoice_key

# Others with the number, past which the rest are only counted.
MOST = 3


def _bill(store: Store, settings, email: EmailRecord, key: str, today: date) -> tuple[dict, int]:
    """The bill of ``email`` with this invoice number ({} when it isn't read as one), and how many bills it brings."""
    found = bills.of_one(store, settings, email, today)
    return next((bill for bill in found if invoice_key(bill["invoice"]) == key), found[0] if len(found) == 1 else {}), len(found)


def _differs(email: EmailRecord, mine: dict, other: EmailRecord, theirs: dict) -> tuple[list[str], bool]:
    """What isn't the same on the two, and whether the invoice came as the same file."""
    said = []
    a, b = mine.get("amount"), theirs.get("amount")
    if a is None or b is None:
        said.append("CloseDesk couldn't read the amount on " + ("either" if a is None and b is None else "this one" if a is None else "that one"))
    elif mine["currency"] != theirs["currency"]:
        said.append(f"{mine['amount_label']} here, {theirs['amount_label']} on that one")
    elif round(a - b, 2):
        said.append(f"{fmt_money(abs(round(a - b, 2)), symbol=symbol_for(mine['currency']))} {'more' if a > b else 'less'} on this one")
    if mine.get("due") and theirs.get("due") and mine["due"] != theirs["due"]:
        said.append(f"due {day_words(mine['due'])} here, {day_words(theirs['due'])} on that one")
    here, there = (email.sender_email or "").lower(), (other.sender_email or "").lower()
    if here != there:
        said.append(f"sent from {here or 'no address'}, that one from {there or 'no address'}")
    same_file = bool({att.sha256 for att in email.attachments if att.sha256} & {att.sha256 for att in other.attachments if att.sha256})
    return said, same_file


def view(store: Store, settings, email: EmailRecord, today: date) -> dict | None:
    """The box over an email flagged as a possible duplicate, for both views; None for any other. Nothing on held
    mail: it isn't to be paid or closed as a copy, it is to be checked by phone."""
    if "duplicate_invoice" not in email.flags or fraud.attachments_locked(email):
        return None
    number = email.extracted.primary_invoice or ""
    others = store.get_emails(repeats(store, email))
    others = sorted((other for other in others.values() if not fraud.attachments_locked(other)), key=lambda one: one.received_at or "")
    if not others:
        return None
    mine, count = _bill(store, settings, email, invoice_key(number), today)
    rows = []
    for other in others[:MOST]:
        theirs = _bill(store, settings, other, invoice_key(number), today)[0]
        differs, same_file = _differs(email, mine, other, theirs)
        rows.append({
            "id": other.id, "sender": other.sender_name or other.sender_email or "an unknown sender", "subject": other.titled,
            "when": format_when(other.received_at or "", settings.tz, today), "same_file": same_file, "done": store.is_done(other.id),
            "differs": "; ".join(differs)[:1].upper() + "; ".join(differs)[1:],
        })
    return {
        "invoice": number,
        "others": rows,
        "more": max(0, len(others) - MOST),
        # With another amount, "the same bill" doesn't say which of the two is to be paid: that is asked.
        "which": (which := _which_holds(store, settings, email, others, today)),
        # One you marked done has another amount: closing this one says that amount holds, so it is asked too.
        "paid_differs": not which and _paid_differs(store, settings, email, others, today),
        "closed": email.id in store.closed_copies(),
        # An email that brings other bills too isn't closed for one of them.
        "bills": count,
    }


def _which_holds(store: Store, settings, email: EmailRecord, others: list[EmailRecord], today: date) -> bool:
    """Whether closing one of them has to say which: one that is still to pay has another amount than this one."""
    key = invoice_key(email.extracted.primary_invoice or "")
    mine = _bill(store, settings, email, key, today)[0]
    theirs = [_bill(store, settings, other, key, today)[0] for other in others if not store.is_done(other.id)]
    return any((bill.get("amount"), bill.get("currency")) != (mine.get("amount"), mine.get("currency")) for bill in theirs)


def _paid_differs(store: Store, settings, email: EmailRecord, others: list[EmailRecord], today: date) -> bool:
    """Whether one you marked done has another amount than this one, where both amounts could be read."""
    key = invoice_key(email.extracted.primary_invoice or "")
    mine = _bill(store, settings, email, key, today)[0]
    if mine.get("amount") is None:
        return False
    shut = store.closed_copies()  # closed as a copy, not dealt with: its amount holds nothing
    theirs = [_bill(store, settings, other, key, today)[0] for other in others if store.is_done(other.id) and other.id not in shut]
    return any(
        bill.get("amount") is not None and bill.get("mark") != "not_bill" and (bill["amount"], bill["currency"]) != (mine["amount"], mine["currency"])
        for bill in theirs
    )


def _said_about(store: Store, settings, email: EmailRecord, found: list[EmailRecord], others: list[str], today: date) -> list[str]:
    """Which of ``others`` a "different" answer is about. This email may ask for what is left of its sender's own
    invoice: said beside another company's bill with the same number, "different" is about that one, and the invoice
    and what is left of it stay together, or both amounts would be added up."""
    rest_of = {bill["id"] for group in bills.board(store, settings, today)["groups"] for bill in group["bills"] if bill["rest_on"] == email.id}
    if not any(other.id not in rest_of and not _one_company(email, other) for other in found):
        return others
    return [other for other in others if other not in rest_of]


def answer(store: Store, settings, email_id: str, said: str, *, now=None) -> str:
    """"same": this email is another copy of a bill that is in the mail already, so it is done, without the bill being
    called done. When the amounts differ, it is "other" (the other one holds, and this one is closed) or "this" (this one
    holds, and the others are closed as copies). "different": they are two bills, so this one isn't flagged because of
    the others any more. The key of the notice that says what was done."""
    email = store.get_email(email_id)
    if email is None:
        raise Missing(email_id)
    if said not in ("same", "this", "other", "different"):
        raise Invalid("Say whether it is the same bill or a different one.")
    if fraud.attachments_locked(email):
        from controller_inbox.actions import marked_fraud

        raise Invalid(notice="copy-marked" if marked_fraud(email.flags) else "copy-held")
    found = [other for other in store.get_emails(repeats(store, email)).values() if not fraud.attachments_locked(other)]
    others = [other.id for other in found]
    # A page left open shows the question as it was: it may have been answered since, in another tab or view.
    shut = store.closed_copies()
    mine_shut = email_id in shut
    for_me = [one.id for one in store.get_emails(store.closed_for(email_id)).values() if not fraud.attachments_locked(one)]
    last_one = not mine_shut and (others or for_me) and set(others) <= shut  # every other copy is closed already
    if said == "this" and mine_shut and others or said in ("same", "other") and last_one:
        raise Invalid(notice="copy-since")
    reopen = for_me + ([email_id] if mine_shut else [])
    if said == "different":
        others = list(dict.fromkeys(others + for_me))
    if not others or "duplicate_invoice" not in email.flags and not (said == "different" and reopen):
        raise Invalid(notice="copy-none")
    today = received_day(None, settings.tz)
    if said == "same" and (_which_holds(store, settings, email, found, today) or _paid_differs(store, settings, email, found, today)):
        raise Invalid(notice="copy-which")
    if said == "this":
        left = [other for other in found if not store.is_done(other.id)]  # one marked done was dealt with: it is no copy
        if not left:
            raise Invalid(notice="copy-none")
        if any(len(bills.of_one(store, settings, other, today)) > 1 for other in left):
            raise Invalid(notice="copy-others")
        for other in left:
            store.answer_copy(other.id, [email_id], "same")
            store.set_done(other.id, True)
        fraud.refile_checked(store, settings, email, now=now, settle=False)
        return "copy-this"
    if said in ("same", "other"):
        if len(bills.of_one(store, settings, email, today)) > 1:
            raise Invalid(notice="copy-several")
        store.answer_copy(email_id, others, "same")
        store.set_done(email_id, True)
        return "copy-closed"
    others = _said_about(store, settings, email, found, others, today)
    store.answer_copy(email_id, others, "different")
    for other in others:  # both ways round, or one marked paid later would still count as a copy
        store.answer_copy(other, [email_id], "different")
    for closed in reopen:  # two bills after all: the one closed as a copy is to pay again
        store.set_done(closed, False)
    fraud.refile_checked(store, settings, email, now=now, settle=False)
    return "copy-different"
