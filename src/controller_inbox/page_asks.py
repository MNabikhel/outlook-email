"""Questions to Ask CloseDesk about what one of its pages holds, answered from that page's own data with no model: what
was put away until later, what was marked done, what was filed, what is held as possible payment fraud and why, how
Month-end stands, and early-payment discounts when there are none. Only the whole question counts: one that names a vendor, a month or any other limit is another question,
and the whole list isn't given as its answer. Of mail held as possible payment fraud only its subject, its sender and the check's own reasons
are shown, and only when it is asked for."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from controller_inbox import bills, fraud, later, month_end, services, today
from controller_inbox.actions import marked_fraud
from controller_inbox.clock import parse_stamp
from controller_inbox.config import Settings
from controller_inbox.models import EmailRecord
from controller_inbox.patterns import when_used
from controller_inbox.store import Store

SHOWN = 10  # lines of a list; the rest are counted, and are on the page
_MONTH_END_ROWS = 5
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
    rf"(?:what|which\s+{_MAIL})\s+(?:(?:have|did)\s+{_I}|{_I}(?:\s+have|['’]ve))\s+{_PUT_OFF}",
    rf"(?:what(?:['’]s|\s+is)|which\s+{_MAIL}\s+(?:are|is))\s+(?:been\s+)?(?:{_PUT_OFF}|(?:in|on)\s+(?:the\s+)?later(?:\s+list)?|for\s+later)",
    rf"{_SHOW}(?:(?:snoozed|put[- ]off|put[- ]away|deferred)(?:\s+{_MAIL})?|later\s+list)",
)
_WHEN = r"(?:\s+(?P<when{n}>today|yesterday|this\s+week))?"
_DONE_WORDS = r"(?:mark(?:ed)?\s+(?:(?:as|off\s+as)\s+)?done|finish(?:ed)?|complete(?:d)?|get\s+done|got\s+done|done|deal(?:t)?\s+with|tick(?:ed)?\s+off|clear(?:ed)?)"
_DONE = _any_of(
    rf"(?:what|which\s+{_MAIL})\s+(?:(?:have|did)\s+{_I}|{_I}(?:\s+have|['’]ve))\s+(?:already\s+)?{_DONE_WORDS}(?:\s+so\s+far)?" + _WHEN.format(n=1),
    rf"(?:what(?:['’]s|\s+is|\s+was|\s+has\s+been)|which\s+{_MAIL}\s+(?:are|were|have\s+been))\s+(?:been\s+)?marked\s+(?:as\s+)?done" + _WHEN.format(n=2),
    rf"{_SHOW}(?:done|finished|completed)\s+{_MAIL}" + _WHEN.format(n=3),
)
_FILED_WHEN = r"(?:\s+(?:away|today|for\s+me|this\s+morning))*"
_FILED = _any_of(
    rf"(?:what|which\s+{_MAIL}|how\s+many(?:\s+{_MAIL})?)\s+(?:was|were|got|is|are|has\s+been|have\s+been)\s+filed" + _FILED_WHEN,
    r"what\s+(?:did|have)\s+(?:you|closedesk)\s+file[d]?" + _FILED_WHEN,
    rf"(?:{_SHOW}|what(?:['’]s|\s+is)\s+in\s+)?(?:the\s+)?filed(?:\s+{_MAIL}|\s+today)+",
    r"(?:is\s+there\s+)?anything\s+filed" + _FILED_WHEN,
)
_ME = r"(?:the\s+)?month[- ]?end(?:\s+close)?"
_MONTH_END = _any_of(
    rf"(?:(?:what(?:['’]s|\s+is)|{_SHOW}|how(?:['’]s|\s+is))\s+)?{_ME}(?:\s+(?:status|check(?:list)?|page|list))?(?:\s+(?:looking|going))?",
    rf"(?:what(?:['’]s|\s+is)\s+)?(?:the\s+)?status\s+(?:of|on)\s+{_ME}",
    rf"where\s+(?:are|do)\s+{_I}\s+(?:stand\s+)?(?:at\s+)?(?:(?:on|with|for)\s+)?{_ME}",
    rf"(?:what(?:['’]s|\s+is)\s+)?(?:still\s+)?(?:left|open|outstanding)\s+(?:for|at|on|before|to\s+do\s+for)\s+{_ME}",
    r"what(?:['’]s|\s+is)\s+(?:still\s+)?(?:left|needed)\s+to\s+close\s+the\s+(?:month|books)",
    rf"(?:are\s+{_I}\s+)?ready\s+(?:for\s+{_ME}|to\s+close\s+the\s+(?:month|books))",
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
    rf"(?:what(?:['’]s|\s+is)|which\s+{_MAIL}\s+(?:are|is)|is\s+anything|{_SHOW}(?:what(?:['’]s|\s+is)|(?:the\s+)?{_MAIL}))\s+(?:being\s+)?held\s+{_FRAUD}(?:\W+(?:and\s+)?why)?",
    # A held email is one held as possible fraud; a bill is on hold.
    rf"(?:what\s+(?:do|does|did)\s+|what(?:['’]s|\s+is)\s+in\s+|{_SHOW})(?:the\s+|that\s+)?held\s+{_MAIL}(?:\s+say)?",
)
_WHICH_HELD = _any_of(rf"which\s+{_MAIL}\s+(?:are|is)\s+(?:being\s+)?held")  # asked of the bills on hold as well, when there are any


@dataclass
class Told:
    """An answer and the emails it names, in the order of their numbers."""

    text: str
    emails: list[EmailRecord] = field(default_factory=list)


_MONTH = r"(?:\s+(?:for\s+)?(?P<{n}>this|last)\s+month)"
_GONE = _any_of(
    r"(?:is\s+)?(?:there\s+)?anything\s+(?:still\s+)?missing" + _MONTH.format(n="a") + "?",
    rf"(?:what(?:['’]s|\s+is)\s+(?:still\s+)?missing|(?:are|am)\s+{_I}\s+missing\s+anything)" + _MONTH.format(n="b") + "?",
)


def answer(store: Store, settings: Settings, question: str, day: date, *, open_email: bool = False) -> Told | None:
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
    if _MONTH_END.match(question):
        return _month_end(store, settings, day)
    if (gone := _GONE.match(question)) and (gone["a"] or gone["b"] or not open_email):  # with one open, it may be of that one
        month = day.replace(day=1)
        if "last" in (gone["a"], gone["b"]):
            month = (month - timedelta(days=1)).replace(day=1)
        return _month_end(store, settings, day, month, only=("expected", "statements"))
    if _DISCOUNTS.match(question):
        found_bills = bills.board(store, settings, day)["groups"]
        if not any(bill["discount"] for group in found_bills for bill in group["bills"]):
            return Told("No early-payment discount is open in Bills to pay.")
    return None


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
    if not held:
        return Told("No email is held as possible payment fraud.")
    reasons = {email.id: fraud.hold_reasons(email, store.fraud_check(email.id)) for email in held[:SHOWN]}
    lines, emails = _lines(store, [(email.id, f". Held because: {'; '.join(reasons[email.id])}." if reasons.get(email.id) else "") for email in held])
    n = len(held)
    head = f"{n} email{' is' if n == 1 else 's are'} held as possible payment fraud:"
    if all(marked_fraud(email.flags) for email in held):
        advice = "You marked that mail as fraud: don't pay or change anything because of it."
    else:
        advice = "Don't pay or change anything because of it. Call the sender on a number you already have, not one from the email. Fraud check, in the left menu, has the details."
    return Told("\n".join([head, *lines, *_more(n, "on Fraud check, in the left menu"), advice]), emails)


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


def _month_end(store: Store, settings: Settings, day: date, month: date | None = None, only: tuple[str, ...] = ()) -> Told:
    """The Month-end page as it opens, section by section; ``only`` those sections, for what is missing."""
    page = month_end.view(month_end.board(store, settings, day, month))
    out = [f"**Month-end** for {page['label']}:", *page["notes"]]
    if page["empty"]:
        return Told("\n".join([*out, "No mail has been read yet."]))
    ids: list[str] = []

    def said(row: dict) -> str:
        cite = ""
        if row["email_id"]:
            ids.append(row["email_id"])
            cite = f" [{len(ids)}]"
        amount = f" {row['amount']}" if row["amount"] else ""
        return f"  - {row['said']}{amount}{' (ticked)' if row['ticked'] else ''}{cite}"

    def rows(title: str, found: list[dict]) -> None:
        out.append(f"{title}: {len(found)}")
        out.extend(said(row) for row in found[:_MONTH_END_ROWS])
        if len(found) > _MONTH_END_ROWS:
            out.append(f"  - and {len(found) - _MONTH_END_ROWS} more")

    if only:
        out.insert(1, "CloseDesk only sees the mail: what came by post or from a website isn't known to it.")
    for section in page["sections"]:
        if only and section["key"] not in only:
            continue
        out.append(f"- **{section['title']}**: {section['count']}")
        if section["rows"]:
            out.extend(said(row) for row in section["rows"][:_MONTH_END_ROWS])
            if section["count"] > _MONTH_END_ROWS and not section["folds"]:
                out.append(f"  - and {section['count'] - _MONTH_END_ROWS} more")
        elif not section["count"] and section["empty"]:
            out.append(f"  - {section['empty']}")
        for fold in section["folds"]:
            rows(f"  {fold['title']}", fold["rows"])
        if section.get("to_pay"):
            out.append(f"  {section['to_pay']}")
    if n := page["held"]:
        out.append(f"{n} email{' is' if n == 1 else 's are'} held as possible payment fraud and left out.")
    by_id = store.get_emails(ids)
    return Told("\n".join(out), [by_id[one] for one in ids if one in by_id])
