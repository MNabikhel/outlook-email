"""Questions to Ask CloseDesk about what one of its pages holds, answered from that page's own data with no model: what
was put away until later, what was marked done, what was filed, what is held as possible payment fraud and why,
early-payment discounts when there are none, and payment runs (run_asks.py). Month-end's questions are month_asks.py's.
Only the whole question counts: one that names a vendor, a month or any other limit is another question, and the whole
list isn't given as its answer. Of mail held as possible payment fraud only its subject, its sender and the check's own
reasons are shown, and only when it is asked for."""

from __future__ import annotations

import re
from datetime import date, timedelta

from controller_inbox import bills, fraud, later, run_asks, services, today
from controller_inbox.actions import marked_fraud
from controller_inbox.clock import parse_stamp
from controller_inbox.config import Settings
from controller_inbox.models import EmailRecord
from controller_inbox.month_asks import Told
from controller_inbox.patterns import when_used
from controller_inbox.store import Store

SHOWN = 10  # lines of a list; the rest are counted, and are on the page
_START = r"^\W*(?:(?:and|so|ok|okay|hey|hi|morning)\W+)?(?:(?:can|could)\s+you\s+)?"
_END = r"(?:\s+(?:pls|plz|please))?\W*$"
_I = r"(?:i|we)"
_MINE = r"(?:(?:the|my|our|all)\s+)?"
_SHOW = r"(?:show(?:\s+me)?|list)\s+" + _MINE
_MAIL = r"(?:e-?mails?|mail|items?|messages?)"


def _any_of(*patterns: str) -> re.Pattern[str]:
    return when_used(_START + "(?:" + "|".join(patterns) + ")" + _END, re.IGNORECASE)


_PUT_OFF = r"(?:put\s+(?:off|away|aside)(?:\s+(?:until|till|for)\s+later)?|set\s+aside|snoozed?|postponed?|deferred?|saved?\s+for\s+later)"
_LATER = _any_of(
    rf"(?:what|(?:which|what)\s+{_MAIL})\s+(?:(?:have|did)\s+{_I}|{_I}(?:\s+have|['’]ve))\s+{_PUT_OFF}",
    rf"(?:what(?:['’]s|\s+is)|(?:which|what)\s+{_MAIL}\s+(?:are|is))\s+(?:been\s+)?(?:{_PUT_OFF}|(?:in|on)\s+(?:the\s+)?later(?:\s+list)?|for\s+later)",
    rf"{_SHOW}(?:(?:snoozed|put[- ]off|put[- ]away|deferred)(?:\s+{_MAIL})?|later\s+list)",
)
_WHEN = r"(?:\s+(?P<when{n}>today|yesterday|this\s+week))?"
_DONE_WORDS = r"(?:mark(?:ed)?\s+(?:(?:as|off\s+as)\s+)?done|finish(?:ed)?|complete(?:d)?|get\s+done|got\s+done|done|deal(?:t)?\s+with|tick(?:ed)?\s+off|clear(?:ed)?)"
_DONE = _any_of(
    rf"(?:what|(?:which|what)\s+{_MAIL})\s+(?:(?:have|did)\s+{_I}|{_I}(?:\s+have|['’]ve))\s+(?:already\s+)?{_DONE_WORDS}(?:\s+so\s+far)?" + _WHEN.format(n=1),
    rf"(?:what(?:['’]s|\s+is|\s+was|\s+has\s+been)|(?:which|what)\s+{_MAIL}\s+(?:are|were|have\s+been))\s+(?:been\s+)?marked\s+(?:as\s+)?done" + _WHEN.format(n=2),
    rf"{_SHOW}(?:done|finished|completed)\s+{_MAIL}" + _WHEN.format(n=3),
)
_FILED_WHEN = r"(?:\s+(?:away|today|for\s+me|this\s+morning))*"
_FILED = _any_of(
    rf"(?:what|(?:which|what)\s+{_MAIL}|how\s+many(?:\s+{_MAIL})?)\s+(?:was|were|got|is|are|has\s+been|have\s+been)\s+filed" + _FILED_WHEN,
    r"what\s+(?:did|have)\s+(?:you|closedesk)\s+file[d]?" + _FILED_WHEN,
    rf"(?:{_SHOW}|what(?:['’]s|\s+is)\s+in\s+)?(?:the\s+)?filed(?:\s+{_MAIL}|\s+today)+",
    r"(?:is\s+there\s+)?anything\s+filed" + _FILED_WHEN,
)
_DISCOUNT = r"(?:(?:early[- ]?(?:pay(?:ment)?|settlement)|prompt[- ]payment)\s+)?discounts?"
_OPEN = r"(?:\s+(?:open|available|to\s+take|on\s+offer|right\s+now|today))*"
_DISCOUNTS = _any_of(
    rf"(?:(?:are\s+there|is\s+there|do\s+{_I}\s+have|have\s+{_I}\s+got|got)\s+)?(?:any|an)\s+{_DISCOUNT}{_OPEN}",
    rf"(?:what|which)\s+{_DISCOUNT}\s+(?:are|is|do\s+{_I}\s+have|can\s+{_I}\s+(?:still\s+)?(?:get|take)){_OPEN}",
    rf"{_SHOW}{_DISCOUNT}{_OPEN}",
)
# Fraud is named: "what is held?" alone is asked of the bills on hold too (bills_asked.py).
_FRAUD = r"(?:as|for|because\s+of)\s+(?:a\s+)?(?:possible\s+|suspected\s+)?(?:payment\s+)?fraud"
_HELD = _any_of(
    rf"(?:what(?:['’]s|\s+is)|(?:which|what)\s+{_MAIL}\s+(?:are|is)|(?:is|are|do\s+{_I}\s+have)\s+(?:there\s+)?any(?:thing|\s+{_MAIL})|{_SHOW}(?:what(?:['’]s|\s+is)|(?:the\s+)?{_MAIL}))\s+(?:being\s+)?held\s+{_FRAUD}(?:\W+(?:and\s+)?why)?",
    # A held email is one held as possible fraud; a bill is on hold.
    rf"(?:what\s+(?:do|does|did)\s+|what(?:['’]s|\s+is)\s+in\s+|{_SHOW})(?:the\s+|that\s+)?held\s+{_MAIL}(?:\s+say)?",
)
# Asked of the bills on hold as well, when there are any.
_WHICH_HELD = _any_of(rf"(?:(?:which|what)\s+{_MAIL}\s+(?:are|is)|(?:are\s+there\s+|do\s+{_I}\s+have\s+)?any\s+{_MAIL}(?:\s+(?:are|is))?|are\s+any\s+{_MAIL})\s+(?:being\s+)?held")


def answer(store: Store, settings: Settings, question: str, day: date) -> Told | None:
    """What the page holds for ``question``; None for any question that isn't one of these, whole."""
    if _LATER.match(question):
        return _put_away(store, day)
    if found := _DONE.match(question):
        when = next((said for said in found.groups() if said), "")
        return _done(store, settings, day, " ".join(when.lower().split()))
    if _FILED.match(question):
        return _filed(store, settings, day)
    if _HELD.match(question) or (_WHICH_HELD.match(question) and not bills.board(store, settings, day)["on_hold"]["count"]):
        return _held(store)
    if _DISCOUNTS.match(question):
        found_bills = bills.board(store, settings, day)["groups"]
        if not any(bill["discount"] for group in found_bills for bill in group["bills"]):
            return Told("No early-payment discount is open in Bills to pay.")
    return run_asks.answer(store, settings, question, day)


def _lines(store: Store, rows: list[tuple[str, str]]) -> tuple[list[str], list[EmailRecord]]:
    """A numbered line for each of the first ``SHOWN``: ``rows`` are email ids, each with what to say after it."""
    by_id = store.get_emails([one for one, _after in rows[:SHOWN]])
    lines, emails = [], []
    for one, after in rows[:SHOWN]:
        if (email := by_id.get(one)) is not None:
            emails.append(email)
            lines.append(f"- **{email.sender_name or email.sender_email}**: {email.subject or '(no subject)'}{after} [{len(emails)}]")
    return lines, emails


def _more(total: int, where: str) -> list[str]:
    return [f"And {total - SHOWN} more {where}."] if total > SHOWN else []


def _put_away(store: Store, day: date) -> Told:
    held = store.held_ids()
    away = [(one, f", back {later.day_label(date.fromisoformat(until), day)}") for one, until in store.later_days().items() if one not in held]
    if not away:
        return Told("Nothing is put away until later.")
    lines, emails = _lines(store, away)
    n = len(away)
    head = f"{n} email{' is' if n == 1 else 's are'} put away until later, the first to come back first:"
    return Told("\n".join([head, *lines, *_more(n, "under Later")]), emails)


def _done(store: Store, settings: Settings, day: date, when: str) -> Told:
    first, last = {"today": (day, day), "yesterday": (day - timedelta(days=1),) * 2,
                   "this week": (day - timedelta(days=day.weekday()), day)}.get(when, (date.min, date.max))
    held = store.held_ids()
    done = []
    for one, stamp in sorted(store.all_done_times().items(), key=lambda item: item[1], reverse=True):
        at = parse_stamp(stamp)
        if one not in held and (not when or (at is not None and first <= at.astimezone(settings.tz).date() <= last)):
            done.append((one, ""))
    said = f" {when}" if when else ""
    where = "Open a folder in the left menu and pick Done to see them."
    if not done:
        return Told((f"Nothing was marked done{said}." if when else "Nothing is marked done.") + " What you mark done is under Done in its folder, in the left menu.")
    lines, emails = _lines(store, done)
    n = len(done)
    head = f"{n} email{' was' if n == 1 else 's were'} marked done{said}, the last first:" if when else f"{n} email{' is' if n == 1 else 's are'} marked done, the last first:"
    return Told("\n".join([head, *lines, *_more(n, "marked done"), where]), emails)


def _held(store: Store) -> Told:
    """Each email held as possible payment fraud with the reasons its check gives: nothing the emails say."""
    held = store.list_emails(held=True, limit=-1, brief=True)
    yet = [fraud.NOT_ALL_CHECKED] if fraud.model_waits(store) else []
    if not held:
        return Told("\n".join(["No email is held as possible payment fraud so far.", *yet]) if yet else "No email is held as possible payment fraud.")
    reasons = {email.id: fraud.hold_reasons(email, store.fraud_check(email.id)) for email in held[:SHOWN]}
    lines, emails = _lines(store, [(email.id, f". Held because: {'; '.join(reasons[email.id])}." if reasons.get(email.id) else "") for email in held])
    n = len(held)
    head = f"{n} email{' is' if n == 1 else 's are'} held as possible payment fraud:"
    if all(marked_fraud(email.flags) for email in held):
        advice = "You marked that mail as fraud: don't pay or change anything because of it."
    else:
        advice = "Don't pay or change anything because of it. Call the sender on a number you already have, not one from the email. Fraud check, in the left menu, has the details."
    return Told("\n".join([head, *lines, *_more(n, "on Fraud check, in the left menu"), advice, *yet]), emails)


def _filed(store: Store, settings: Settings, day: date) -> Told:
    """Today's line on what came in, and the filed emails it lists under it."""
    came = today.came_in(store, services.digest_now(store, settings, day, whole=True))
    held = store.held_ids()
    rows = [(row["id"], "") for row in came["filed"] if row["id"] not in held]
    if not rows:
        return Told(f"**Today** says: {came['line']} Nothing is filed there.")
    lines, emails = _lines(store, rows)
    n = came["filed_count"]
    more = [f"And {n - len(emails)} more, on Today."] if n > len(emails) else []
    return Told("\n".join([f"**Today** says: {came['line']}", "Filed:", *lines, *more]), emails)
