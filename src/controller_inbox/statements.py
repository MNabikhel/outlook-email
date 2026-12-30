"""A vendor's statement checked against the mail: which of its invoices are here, which are here for another amount,
and which aren't in the mail, with a request for those to copy.

The statement's lines come from ``statement_lines``, which gives none unless they add up to the total it prints. An
invoice is here when a file filed as an AP invoice (invoices.py) has its number: first in mail from the vendor's
domain, then from anyone, there only for the same amount too. An email that only talks about it is said to name it.
CloseDesk sees the mail and not the ledger, so nothing here says an invoice is unpaid or was never sent.

Mail held as possible payment fraud is never read here: an invoice only in held mail is said to be that, and isn't
asked for. ``check`` is the card both views show, ``refresh`` the statement tasks' titles, ``ask`` the request."""

from __future__ import annotations

import hashlib
import logging
import re
import threading
from collections import defaultdict
from collections.abc import Callable, Collection
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from functools import cached_property
from typing import Any
from urllib.parse import quote

from controller_inbox import bills, cancelled, company, fraud, invoices, links, on_hold, payapp, statement_lines
from controller_inbox.actions import received_day, statement_task
from controller_inbox.cancelled import core as _core
from controller_inbox.cancelled import pattern as _pattern
from controller_inbox.config import Settings
from controller_inbox.extract import _ANY_DATE, currencies_in, extraction_failed, on_show, parse_due_date, reads_day_first
from controller_inbox.file_kinds import not_read
from controller_inbox.later import day_label
from controller_inbox.models import AttachmentRecord, DocumentType, EmailRecord
from controller_inbox.money import fmt_money, symbol_for
from controller_inbox.patterns import when_used
from controller_inbox.senders import billing_service
from controller_inbox.services import Invalid, board_day
from controller_inbox.statement_lines import Line, key_of
from controller_inbox.store import Store

log = logging.getLogger(__name__)

_STATEMENT = DocumentType.VENDOR_STATEMENT
# The mail goes back to the first email with no longer gap than this after it: one old email dropped in doesn't make
# it look as if everything since were here.
GAP_DAYS = 31
MOST_ASKED = 20  # invoices listed in the request
MOST_BILLS = 5  # bills listed that the statement doesn't have
STATE_KEY = "statements_checked"

# How each invoice was found. Those to do something about come first, in this order.
MISSING, NAMED, OTHER, LOOK, HELD = "missing", "named", "other", "look", "held"
SAME, HAVE, BEFORE = "same", "have", "before"
_FIRST = (MISSING, NAMED, OTHER, LOOK, HELD)
_CAN_HAVE = {MISSING, NAMED, LOOK, BEFORE}
# A file that wasn't told to be anything in particular may be the invoice; an order, a remittance or a credit never is.
_MAY_BE = {DocumentType.OTHER, DocumentType.IMAGE_SCAN}
_READABLE = when_used(r"\.(?:pdf|tiff?|docx?)$", re.I)


@dataclass(frozen=True)
class _Facts:
    """What tells whether an email has anything to say of a statement, without reading it again."""

    held: bool
    numbers: frozenset[str]  # of a held email the keys of its invoices, of any other each run of digits in it
    unread: int  # its files that couldn't be read


@dataclass
class _Mail:
    """What every check looks things up in, worked out once for a run over several statements."""

    store: Store
    settings: Settings
    # Emails already read, kept for the next statement: for a run that only looks. None: read each time.
    kept: dict[str, EmailRecord] | None = None
    # What was found in each email before, by any check since the mail last changed (``_facts``).
    facts: dict[str, _Facts] = field(init=False)

    def __post_init__(self) -> None:
        self.facts = bills.of_the_mail(self.store, self.settings, board_day(self.store, self.settings)).setdefault("facts", {})

    def emails(self, ids: list[str]) -> dict[str, EmailRecord]:
        if self.kept is None:
            return self.store.get_emails(ids)
        self.kept.update(self.store.get_emails([one for one in ids if one not in self.kept]))
        return {one: self.kept[one] for one in ids if one in self.kept}

    @cached_property
    def near(self) -> fraud.HeldNear:
        return fraud.held_neighbours(self.store)

    @cached_property
    def by_number(self) -> dict[str, list[str]]:
        """The emails with an invoice file of each number, by ``key_of``."""
        found: dict[str, list[str]] = defaultdict(list)
        for email_id, number in self.store.invoice_files():
            found[key_of(number)].append(email_id)
        return found

    @cached_property
    def replaced(self) -> dict[tuple[str, str], payapp.PayApp]:
        """The pay app that takes the place of each one that was revised, by its email and file."""
        every = payapp.known(self.store, self.settings, near=self.near)
        return {(one.email_id, one.key): newer for one in every if (newer := payapp.replaced_by(one, every)) is not None}

    @cached_property
    def superseded(self) -> tuple[set[tuple[str, str]], set[str]]:
        """The invoices a corrected one replaced, by email and number (Bills to pay), and the emails you closed as
        another copy of a bill: none of them is what a statement's line is compared with."""
        found = bills.board(self.store, self.settings, board_day(self.store, self.settings))
        replaced = {(bill["id"], bill["key"]) for group in found["groups"] for bill in group["bills"] if bill["replaced"]}
        return replaced, self.store.closed_copies()

    @cached_property
    def since(self) -> date | None:
        """The first day of the mail here, going back from the last as long as no gap is over ``GAP_DAYS``."""
        first, stamp = None, ""
        for said, earliest in self.store.received_days():
            try:
                day = date.fromisoformat(said)
            except ValueError:
                continue
            if first is not None and (first - day).days > GAP_DAYS:
                break
            first, stamp = day, earliest
        return received_day(stamp, self.settings.tz, fallback=first) if first else None


@dataclass
class _Vendor:
    """Whose statement it is."""

    key: str  # what "We have it" is kept by
    name: str
    address: str  # where to ask, "" when it isn't known
    ids: list[str] = field(default_factory=list)  # the emails from it


@dataclass
class _Hit:
    """An invoice of the statement found in an email."""

    rank: float  # how good a find it is
    state: str
    text: str
    email: EmailRecord
    file_n: int = 0
    amount: Decimal | None = None
    symbol: str = "$"
    done: str = ""


# Reading the statement ---------------------------------------------------------------------------------------------


@dataclass
class _Read:
    lines: list[Line]
    named: set[str]
    why: str = ""
    forward: Decimal | None = None
    file_n: int = 0  # the file that couldn't be read
    currency: str = ""
    dated: date | None = None  # the day it says it was drawn up

    @property
    def owed(self) -> dict[str, Line]:
        return {key_of(line.number): line for line in self.lines if line.kind == "invoice"}


_DRAWN_UP = when_used(rf"\b(?:statement\s+date|statement\s+as\s+(?:of|at)|as\s+(?:of|at))\b[\s:|]{{0,20}}({_ANY_DATE})", re.I)


def _is_statement(email: EmailRecord) -> bool:
    return not fraud.attachments_locked(email) and (email.category == _STATEMENT or any(att.document_type == _STATEMENT for att in email.attachments))


def _read(email: EmailRecord) -> _Read | None:
    """The statement an email brings (``email`` as ``fraud.as_model_reads`` gives it): its files filed as one, or its
    own words when it has none. None when it brings nothing to say anything about."""
    files = [(n, att) for n, att in enumerate(email.attachments, 1) if att.document_type == _STATEMENT and att.extracted_text != fraud.HELD_FILE]
    texts = [(n, "" if extraction_failed(att.extracted_text) else on_show(att.extracted_text or "")) for n, att in files]
    if not files and email.category == _STATEMENT:
        texts = [(0, email.body_text or "")]
    read = [(n, text, statement_lines.read(text)) for n, text in texts]
    for n, _text, found in read:
        if not found.lines:
            return _Read([], set(), found.why, found.forward, n) if n else None
    if not read:
        return None
    # The same invoice, credit or payment listed in two files counts once.
    lines = {(line.kind, key_of(line.number) or (line.amount, line.date, line.words)): line for _n, _text, found in reversed(read) for line in found.lines} if len(read) > 1 else None
    everything = list(reversed(lines.values())) if lines is not None else read[0][2].lines
    marks = {mark for _n, text, _found in read for mark in currencies_in(text).values()}
    sent = date.fromisoformat((email.received_at or date.today().isoformat())[:10])
    newest = max((day for line in everything if (day := _day_of(line, sent))), default=None)
    # "New address as of January 1" is no day of the statement: it was drawn up after its newest line, and shortly before it came.
    dated = max((day for _n, text, _found in read for day in _drawn_up(text, sent) if (newest is None or day >= newest) and day >= sent - timedelta(days=45)), default=None)
    return _Read(everything, {key for _n, _text, found in read for key in found.named}, currency=marks.pop() if len(marks) == 1 else "", dated=dated)


def _drawn_up(text: str, sent: date) -> list[date]:
    """The days a statement may print as its own ("Statement Date: April 30, 2027", "as of 04/30/27")."""
    found = [parse_due_date(match.group(1), as_of=sent, day_first=reads_day_first(text, sent), past=True) for match in _DRAWN_UP.finditer(text)]
    return [date.fromisoformat(day) for day in found if day]


def listed(email: EmailRecord) -> int:
    """How many invoices the statement an email brings lists; 0 when they couldn't be read."""
    read = _read(email) if _is_statement(email) else None
    return len(read.owed) if read else 0


def _vendor(mail: _Mail, email: EmailRecord) -> _Vendor:
    """Who the statement is from: its sender, or, when a colleague passed it on or it was dropped in the folder, the
    one who sent it to them, or the name printed on it."""
    store, address, name = mail.store, (email.sender_email or "").strip().lower(), email.sender_name or ""
    domain = fraud.domain_of(address)
    ours = company.ours(store, mail.settings)
    colleague, own = company.colleague(email, ours), company.own_names(email, ours)
    passed_on = invoices.forwarded_from(email.body_text or "", own | {domain})
    # When it can't be told whether they are a colleague, it is their own statement unless an email from elsewhere is under it.
    if not address or colleague or (colleague is None and passed_on[1]):
        name, address = passed_on
        text = next((att.extracted_text or "" for att in email.attachments if att.document_type == _STATEMENT), "")
        name = invoices.vendor_name(text, own, hint=address) or name
        domain = fraud.domain_of(address)
    if not domain:
        plain = " ".join(re.findall(r"\w+", name.lower()))
        return _Vendor(f"name:{plain}" if plain else f"email:{email.id}", name, "")
    if billing_service(domain):  # many vendors' mail from one address: the vendor is the name on it, not the domain
        return _Vendor(f"{address} {name.lower()}", name, address, store.email_ids_from(sender=address, name=name))
    if domain in fraud.FREEMAIL:
        return _Vendor(address, name or address, address, store.email_ids_from(sender=address))
    return _Vendor(domain, name or address, address, store.email_ids_from(domain=domain))


# Finding each invoice -------------------------------------------------------------------------------------------


_APP = when_used(r"(?:pay\s*)?app(?:lication)?\.?\s*(?:no\.?\s*)?[#-]?\s*0*(\d{1,3})", re.IGNORECASE)


def _digits(number: str) -> str:
    return max(re.findall(r"\d+", number), key=len, default="").lstrip("0")


def _searchable(number: str) -> bool:
    """Long enough to be known in a text: "118" and "VL-31", not "31" or "NG-7"."""
    core = _core(number)
    return sum(char.isdigit() for char in core) >= 3 or (core[:2].isalpha() and sum(char.isalnum() for char in core) >= 4)


def _cents(amount: float | Decimal | None) -> Decimal | None:
    return None if amount is None else Decimal(str(amount)).quantize(Decimal("0.01"), ROUND_HALF_UP)


def _short_of_letters(one: str, other: str) -> bool:
    """Whether two numbers are the same but for the letters one of them leaves out: "1041" and "SI-1041"."""
    pair = [re.fullmatch(r"([a-z]*)[\W_]*0*(\d.*)", key_of(number)) for number in (one, other)]
    return None not in pair and pair[0][2] == pair[1][2] and bool(pair[0][1]) != bool(pair[1][1])


def _facts(email: EmailRecord) -> _Facts:
    files = email.attachments
    if fraud.attachments_locked(email):
        return _Facts(True, frozenset(key_of(number) for fields in (email.extracted, *(att.extracted_fields for att in files)) for number in fields.invoice_numbers), 0)
    unread = sum(1 for att in files if _READABLE.search(att.filename or "") and att.document_type != _STATEMENT
                 and (extraction_failed(att.extracted_text) or not_read(att.extracted_text) or not (att.extracted_text or "").strip()))
    # The digits of the numbers it has: most mail has none of a statement's, and that is quick to tell.
    texts = [email.subject or "", email.body_text or "", *email.extracted.invoice_numbers]
    for att in files:
        texts += [att.filename or "", att.extracted_text or "", *att.extracted_fields.invoice_numbers]
    return _Facts(False, frozenset(run.lstrip("0") for text in texts for run in re.findall(r"\d+", text)), unread)


class _Finder:
    """Looks each invoice of a statement up in the mail, one email at a time, and keeps the best find of each: the same
    amount, then another, then a file to look at, then an email that names it. Among equals, the first received."""

    def __init__(self, mail: _Mail, vendor: _Vendor, email: EmailRecord, wanted: dict[str, Line], currency: str, today: date):
        self.mail, self.email, self.wanted, self.currency, self.today = mail, email, wanted, currency, today
        self.own = {*vendor.ids, email.id}
        self.patterns = {key: _pattern(line.number) for key, line in wanted.items() if _searchable(line.number)}
        self.runs: dict[str, list[str]] = defaultdict(list)
        for key, line in wanted.items():
            self.runs[_digits(line.number)].append(key)
        self.found: dict[str, _Hit] = {}
        self.held: dict[str, EmailRecord] = {}
        self.other_names: set[str] = set()  # the numbers, as the invoices have them, of those the statement writes short
        self.cancelled: dict[str, EmailRecord] = {}  # what their own last word on a number says is cancelled
        self.unread = 0  # the vendor's files that couldn't be read, where an invoice may be

    def look(self) -> None:
        store = self.mail.store
        # Held mail is looked through for its numbers alone, whoever sent it: one that asks for this vendor's money names them.
        held = [head.id for head in self.mail.near.heads if not head.gone]
        ids = list(dict.fromkeys([*self.own, *held, *(email_id for key in self.wanted for email_id in self.mail.by_number.get(key, ()))]))
        when = store.received_times(ids)
        ids = sorted(when, key=lambda email_id: (when[email_id], email_id))
        for at in range(0, len(ids), 200):
            chunk = ids[at : at + 200]
            facts = self.mail.facts
            new = self.mail.emails([email_id for email_id in chunk if email_id not in facts])
            facts.update({email_id: _facts(email) for email_id, email in new.items()})
            self.unread += sum(facts[email_id].unread for email_id in chunk if email_id in facts and email_id in self.own)
            named = [email_id for email_id in chunk if email_id in facts and self._names_one(facts[email_id])]
            if not named:
                continue
            done, marks = store.done_times(named), store.bill_marks(named)
            emails = {**new, **self.mail.emails([email_id for email_id in named if email_id not in new])}
            for email_id in named:
                if email_id in emails:
                    self._in(emails[email_id], facts[email_id].numbers, done.get(email_id, ""), marks.get(email_id, {}))

    def _names_one(self, facts: _Facts) -> bool:
        return not facts.numbers.isdisjoint(self.wanted if facts.held else self.runs)

    def _in(self, other: EmailRecord, runs: Collection[str], done: str, marks: dict[str, dict[str, str]]) -> None:
        theirs = other.id in self.own
        if fraud.attachments_locked(other):
            self._in_held(other)
            return
        keys = [key for run, keys in self.runs.items() if run in runs for key in keys]
        if not keys:
            return
        other = fraud.as_model_reads(self.mail.store, other, near=self.mail.near)
        received = received_day(other.received_at, self.mail.settings.tz, fallback=self.today)
        brought = [one for one in invoices.of_email(other, received) if one.file is not None]
        for key in keys:
            if theirs and other.id != self.email.id and key in self.patterns:
                said = cancelled.says(self.patterns[key], other)
                if said:
                    self.cancelled[key] = other
                elif said is not None:
                    self.cancelled.pop(key, None)  # they write of it again since
            hit = self._numbered(key, other, brought, theirs, received, done, marks)
            if hit is None and theirs:
                hit = self._written(key, other, brought, received, done, marks)
            if hit is not None and (key not in self.found or hit.rank > self.found[key].rank):
                self.found[key] = hit

    def _in_held(self, other: EmailRecord) -> None:
        """Only its numbers, as they were read when it came: nothing of a held email's text is looked at or shown. Whoever
        sent it and whatever it says is owed: asking the vendor for a copy would pass over that it names their invoice."""
        for fields in (other.extracted, *(att.extracted_fields for att in other.attachments)):
            for number in fields.invoice_numbers:
                if (key := key_of(number)) in self.wanted:
                    self.held.setdefault(key, other)

    def _numbered(self, key, other, brought, theirs, received, done, marks) -> _Hit | None:
        """The email's invoice with this number, from the vendor, or from anyone for the same amount."""
        for one in brought:
            if key_of(one.number) == key:
                hit = self._compared(key, one, other, received, done, marks)
                replaced, copies = self.mail.superseded
                if (other.id, one.key) in replaced or other.id in copies:
                    # Below the invoice that took its place, whatever each one's amount; above an email that only names it.
                    return replace(hit, rank=1.5)
                if theirs or hit.state == SAME:
                    return hit
                if not links.one_senders(one.number):
                    who = other.sender_name or other.sender_email or "a file"
                    amount = f" for {one.amount_text}" if one.amount is not None else ""
                    return self._look(other, one.file, f"An invoice with this number{amount} came from {who} {self._day(received)}: open it and look")
        # "APP-3" on a subcontractor's statement is their pay application 3, which prints no invoice number.
        app = _APP.fullmatch(self.wanted[key].number.strip()) if theirs else None
        for one in brought if app else ():
            if not one.number and one.fields.pay_app.get("n") == int(app[1]):
                hit = self._compared(key, one, other, received, done, marks)
                if hit.state == SAME:
                    return replace(hit, rank=2)
        for one in brought if theirs and key in self.patterns else ():
            if _short_of_letters(one.number, self.wanted[key].number) and _cents(one.amount) is not None:
                hit = self._compared(key, one, other, received, done, marks)
                if hit.state == SAME:
                    self.other_names.add(key_of(one.number))
                    # Below one with the very number.
                    return replace(hit, rank=2, text=hit.text.replace("Here", f"Here as {one.number}", 1) if hit.text.startswith("Here") else f"{hit.text}, as {one.number}")
                return self._look(other, one.file, f"{one.number}, for {one.amount_text}, came {self._day(received)}: open it and look whether it is this one")
        return None

    def _written(self, key, other, brought, received, done, marks) -> _Hit | None:
        """The number printed in one of the vendor's files, or in the words of their email."""
        pattern = self.patterns.get(key)
        if pattern is None:
            return None
        best: _Hit | None = None
        words = [other.subject or "", other.body_text or ""]
        for att in other.attachments:
            text = f"{att.filename}\n{att.extracted_text or ''}"
            if (att.extracted_text or "").startswith(fraud.ATTACHED_MAIL):
                words.append(text)
                continue
            if (att.document_type not in _MAY_BE and att.document_type != DocumentType.AP_INVOICE) or not pattern.search(text):
                continue
            day = self._day(received)
            if att.document_type != DocumentType.AP_INVOICE:
                hit = self._look(other, att, f"In a file from {day} that isn't filed as an invoice: open it and look")
            else:
                parts = [one for one in brought if one.file is att] or invoices.in_file(att, received)
                if any(one.number for one in parts):
                    # Another invoice's file: it may list this one as past due, or its own number was read wrong.
                    hit = self._look(other, att, f"Named in a file from {day} that looks like another invoice: open it and look")
                else:
                    hit = self._compared(key, parts[0], other, received, done, marks)
            if best is None or hit.rank > best.rank:
                best = hit
        if best is None and other.id != self.email.id and other.category != _STATEMENT and any(pattern.search(text) for text in words):
            best = _Hit(1, NAMED, f"Named in an email from {self._day(received)}, but the invoice isn't here", other)
        return best

    def _look(self, other: EmailRecord, att: AttachmentRecord | None, text: str) -> _Hit:
        return _Hit(2, LOOK, text, other, _number_of_file(other, att))

    def _compared(self, key: str, one: invoices.Invoice, other: EmailRecord, received: date, done: str, marks: dict) -> _Hit:
        """The invoice beside what the statement says of it. For a pay app that was revised, that is the newest one."""
        if one.file is not None and (newer := self.mail.replaced.get((other.id, one.key))) is not None and newer.email_id != other.id:
            return self._revised(key, newer)
        line, amount, day = self.wanted[key], _cents(one.amount), self._day(received)
        mark = marks.get(one.key) or marks.get(invoices.WHOLE_EMAIL) or {}
        if mark.get("mark") == "not_bill":
            return self._look(other, one.file, f"In a file from {day} you marked as not a bill: open it and look")
        if amount is not None and one.fields.currency_of(one.amount) != self.currency:
            return self._look(other, one.file, f"In a file from {day}, for {one.amount_text} in another currency: open it and look")
        symbol = symbol_for(self.currency)
        done = done or (mark.get("at", "") if mark.get("mark") == "done" else "")
        was_done = f"You marked it done {self._day(received_day(done, self.mail.settings.tz, fallback=self.today))}" if done else ""
        n = _number_of_file(other, one.file)
        said = fmt_money(line.amount, symbol=symbol)
        if amount is None:
            if line.amount not in statement_lines.money_in(one.text):
                return self._look(other, one.file, f"In a file from {day}, but its amount couldn't be matched: open it and look")
            text = was_done or f"Here, and it prints {said}"
        elif amount == line.amount:
            text = was_done or "Here, same amount"
        elif amount in line.figures:
            rest = f"{said} of it is still open on the statement" if line.amount < amount else f"the statement has {said} open"
            text = f"{was_done}, for {one.amount_text}; {rest}" if done else f"Here for {one.amount_text}; {rest}"
        else:
            apart = f"{fmt_money(abs(line.amount - amount), symbol=symbol)} {'less' if amount < line.amount else 'more'}"
            text = f"{was_done}, for {one.amount_text}: {apart}" if done else f"Here, but for {one.amount_text}: {apart}"
            return _Hit(3, OTHER, text, other, n, amount, symbol, done)
        if one.due and not done:
            text += f", due {day_label(date.fromisoformat(one.due), self.today)}"
        return _Hit(4, SAME, text, other, n, amount, symbol, done)

    def _revised(self, key: str, newer: payapp.PayApp) -> _Hit:
        store, line, symbol = self.mail.store, self.wanted[key], symbol_for(newer.currency)
        amount, which = _cents(newer.lines["due"]), f"the revised {payapp.label(newer.app)}{f' of {newer.came}' if newer.came else ''}"
        email = store.get_email(newer.email_id)
        marked = store.done_times([newer.email_id]).get(newer.email_id, "") or store.bill_marks([newer.email_id]).get(newer.email_id, {}).get(newer.key, {}).get("at", "")
        done = f"You marked it done {self._day(received_day(marked, self.mail.settings.tz, fallback=self.today))}, " if marked else ""
        if newer.currency != self.currency:
            return _Hit(2, LOOK, f"In {which}, in another currency: open it and look", email, newer.file)
        if amount == line.amount:
            return _Hit(4, SAME, f"{done or 'Here, '}same amount, in {which}", email, newer.file, amount, symbol, marked)
        apart = f"{fmt_money(abs(line.amount - amount), symbol=symbol)} {'less' if amount < line.amount else 'more'}"
        return _Hit(3, OTHER, f"{done or 'Here, but '}for {fmt_money(amount, symbol=symbol)} in {which}: {apart}", email, newer.file, amount, symbol, marked)

    def _day(self, day: date) -> str:
        return _short(day, self.today)


def _number_of_file(email: EmailRecord, att: AttachmentRecord | None) -> int:
    return next((n for n, other in enumerate(email.attachments, 1) if att is not None and other.id == att.id), 0)


# The card --------------------------------------------------------------------------------------------------------


def check(store: Store, settings: Settings, email: EmailRecord, today: date, *, mail: _Mail | None = None, bills_too: bool = True) -> dict[str, Any] | None:
    """The statement check of an email, as both views show it; None when it brings no statement, or is held.

    ``why`` says why nothing was compared, and then there are no ``rows``. ``bills_too``: with the bills to pay that
    the statement doesn't list."""
    if not _is_statement(email):
        return None
    mail = mail or _Mail(store, settings)
    email = fraud.as_model_reads(store, email, near=mail.near)
    read = _read(email)
    if read is None:
        return None
    since = mail.since
    if not read.lines:
        return {"why": _why_not(read), "file_n": read.file_n, "badge": "Not compared", "tone": "faint", "rows": [], "also": [], "not_on_it": []}
    vendor = _vendor(mail, email)
    wanted = read.owed
    finder = _Finder(mail, vendor, email, wanted, read.currency, today)
    finder.look()
    haves = store.statement_haves(vendor.key)
    symbol = symbol_for(read.currency)
    sent = received_day(email.received_at, settings.tz, fallback=today)
    rows = [_row(store, key, line, finder, haves.get(key, ""), since, sent, symbol, today) for key, line in wanted.items()]
    rows.sort(key=lambda row: _FIRST.index(row["state"]) if row["state"] in _FIRST else len(_FIRST))
    counts = _counted(rows, symbol)
    for row in rows:
        del row["amount"]  # said in ``amount_label``
    not_on_it, more = _not_on_it(store, settings, email, vendor, wanted.keys() | read.named | finder.other_names, today, read.dated) if bills_too else ([], 0)
    return {
        "why": "",
        "file_n": 0,
        "rows": rows,
        "also": [_said_also(line, sent, symbol, today) for line in read.lines if line.kind != "invoice"],
        "not_on_it": not_on_it,
        "more_not_on_it": more,
        "head": f"{_contents(read.lines)} on this statement, {fmt_money(sum((line.amount for line in read.lines), Decimal(0)), symbol=symbol)} in all.",
        "since": _short(since, today) if since else "",
        "unread": finder.unread if counts["missing"] else 0,
        "vendor": vendor.name,
        **counts,
        **_badge(counts),
        "ask_label": _ask_label(counts),
    }


def _why_not(read: _Read) -> str:
    if read.why == statement_lines.FORWARD:
        return (f"This statement brings forward {fmt_money(read.forward)} without saying which invoices it is for, so nothing was compared. "
                "Ask the vendor for a statement of open invoices.")
    if read.why == statement_lines.NO_TOTAL:
        return "This statement prints no total to check its lines against, so nothing was compared."
    return "Couldn't read this statement's lines, so nothing was compared."


def _row(store: Store, key: str, line: Line, finder: _Finder, have: str, since: date | None, sent: date, symbol: str, today: date) -> dict[str, Any]:
    day = _day_of(line, sent)
    hit = finder.found.get(key)
    held = finder.held.get(key)
    if hit is not None and hit.rank > 1:
        state, text, other = hit.state, hit.text, hit.email
    elif held is not None:
        state, other = HELD, held
        text = "Only in an email you marked as fraud" if (found := store.get_email(held.id)) is not None and fraud.all_marked(store, [found]) else "Only in an email held as possible fraud: check it by phone"
    elif hit is not None:
        state, text, other = hit.state, hit.text, hit.email
    elif day and since and day < since:
        state, text, other = BEFORE, f"Dated {_short(day, today)}, before the mail here begins ({_short(since, today)})", None
    elif key not in finder.patterns:
        state, text, other = LOOK, "Not found, but its number is too short to look for in every file: look for it yourself", None
    else:
        state, text, other = MISSING, f"Not in your mail since {_short(since, today)}" if since else "Not in your mail", None
    # Cancelled by their own email: not asked for, and said to look at. Not when the invoice was sent again since.
    void = finder.cancelled.get(key)
    if void is not None and state != HELD and not (hit is not None and hit.rank > 1 and (hit.email.received_at or "") > (void.received_at or "")):
        came = received_day(void.received_at, finder.mail.settings.tz, fallback=today)
        wrote = f"They wrote {_short(came, today)} that it was cancelled: open that email"
        state, text, other = LOOK, f"{text}. {wrote}" if hit is not None and hit.rank > 1 else wrote, void
    can_have = state in _CAN_HAVE
    if have and can_have:
        state, text, other = HAVE, f"You said you have it ({_short(date.fromisoformat(have), today)})", None
    if other is not None and state != HELD and (held_line := on_hold.line_of_bill(store, other.id, line.number)):
        text = f"{text}. {held_line}"
    return {
        "number": line.number,
        "date_label": _short(day, today) if day else "",
        "date": day.isoformat() if day else "",
        "amount": line.amount,
        "amount_label": fmt_money(line.amount, symbol=symbol),
        "state": state,
        "text": text,
        "email_id": other.id if other else "",
        "file_n": hit.file_n if hit is not None and other is hit.email else 0,
        "can_have": can_have and state != HAVE,
        "have": state == HAVE,
        "theirs": fmt_money(hit.amount, symbol=hit.symbol) if state == OTHER else "",
        "ends": state in _FIRST,
    }


def _counted(rows: list[dict[str, Any]], symbol: str) -> dict[str, Any]:
    missing = [row for row in rows if row["state"] in (MISSING, NAMED)]
    return {
        "missing": len(missing),
        "missing_sum": fmt_money(sum((row["amount"] for row in missing), Decimal(0)), symbol=symbol),
        "different": sum(1 for row in rows if row["state"] == OTHER),
        "to_look_at": sum(1 for row in rows if row["state"] in (LOOK, HELD)),
        "agree": sum(1 for row in rows if row["state"] in (SAME, HAVE)),
        "before": sum(1 for row in rows if row["state"] == BEFORE),
    }


def _badge(counts: dict[str, Any]) -> dict[str, str]:
    if counts["missing"]:
        return {"badge": f"{counts['missing']} not in your mail", "tone": "warn"}
    if counts["different"]:
        return {"badge": f"{counts['different']} different", "tone": "warn"}
    if counts["to_look_at"]:
        return {"badge": f"{counts['to_look_at']} to look at", "tone": "warn"}
    if counts["before"]:
        return {"badge": f"{counts['agree']} of {counts['agree'] + counts['before']} agree", "tone": "faint"}
    return {"badge": "All agree", "tone": "ok"}


def _ask_label(counts: dict[str, Any]) -> str:
    if counts["missing"]:
        return "Ask for the missing invoice" if counts["missing"] == 1 else f"Ask for the {counts['missing']} missing invoices"
    if counts["different"]:
        return "Ask about the difference" if counts["different"] == 1 else f"Ask about the {counts['different']} differences"
    return ""


def _contents(lines: list[Line]) -> str:
    """"4 invoices and 1 payment"."""
    parts = [_so_many(n, kind) for kind in ("invoice", "credit", "payment", "charge") if (n := sum(1 for line in lines if line.kind == kind))]
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"


def _so_many(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


def _said_also(line: Line, sent: date, symbol: str, today: date) -> str:
    day = _day_of(line, sent)
    number = f" {line.number}" if line.number else ""
    return f"{line.kind}{number} {fmt_money(line.amount, symbol=symbol)}{f' ({_short(day, today)})' if day else ''}"


def _day_of(line: Line, sent: date) -> date | None:
    """The day a line is dated. One printed without its year ("12/02") is the last such day before the statement came."""
    if not line.date:
        return None
    year, month, day = line.date
    for guess in (year,) if year else (sent.year + 1, sent.year, sent.year - 1):
        try:
            found = date(guess, month, day)
        except ValueError:
            continue
        if year or found <= sent + timedelta(days=7):
            return found
    return None


def _short(day: date, today: date) -> str:
    """"Nov 3", with the year when it isn't this one."""
    return f"{day:%b} {day.day}" + ("" if day.year == today.year else f", {day.year}")


def _raised_later(store: Store, settings: Settings, bill: dict[str, Any], dated: date, today: date) -> bool:
    """Whether a bill's own date is after the day the statement was drawn up, so it couldn't be on it."""
    email = store.get_email(bill["id"])
    received = received_day(email.received_at, settings.tz, fallback=today)
    return any(one.key == bill["key"] and (day := invoices.invoice_date(one.text, received, one.number)) is not None and day > dated
               for one in bills.of_email(store, settings, email, today))


def _not_on_it(store: Store, settings: Settings, email: EmailRecord, vendor: _Vendor, listed: set[str], today: date, dated: date | None = None) -> tuple[list[dict[str, str]], int]:
    """This vendor's bills to pay, received before the statement, that it doesn't list: the first few, and how many more.
    One on hold is owed all the same. Not one dated after the statement was drawn up (``dated``).
    Not those due so long ago that Bills to pay sets them apart as most likely paid."""
    ids = set(vendor.ids)
    if not ids:
        return [], 0

    def may_be(bill: dict[str, Any]) -> bool:
        return (bill["id"] in ids and bool(bill["invoice"]) and key_of(bill["invoice"]) not in listed and (bill["received_at"] or "") < (email.received_at or "")
                and not (dated and _raised_later(store, settings, bill, dated, today)))

    # Whose bill it is, its number and when it came are the same on the whole page, which is kept: with none there that may
    # be one, there is none. Whether it is counted, and its group, are not: another sender's copy of it changes them.
    if not any(may_be(bill) for group in bills.board(store, settings, today)["groups"] for bill in group["bills"]):
        return [], 0
    found = [
        {"email_id": bill["id"], "number": bill["invoice"], "amount_label": bill["amount_label"], "due_label": bill["due_label"]}
        for group in bills.board(store, settings, today, only=ids)["groups"] for bill in group["bills"]
        if bill["counted"] and bill["group"] != "old" and may_be(bill)
    ]
    return found[:MOST_BILLS], max(0, len(found) - MOST_BILLS)


# The task's title ------------------------------------------------------------------------------------------------


def title(found: dict[str, Any] | None) -> tuple[str, str] | None:
    """What the statement's task says once it was compared: its title and detail. None when it wasn't."""
    if not found or found["why"]:
        return None
    missing, different, look, agree, before = (found[name] for name in ("missing", "different", "to_look_at", "agree", "before"))
    parts = []
    if missing:
        parts.append((missing, f"not in your mail ({found['missing_sum']})"))
    if different:
        parts.append((different, "for a different amount"))
    if look:
        parts.append((look, "to look at"))
    if parts:
        said = ", ".join(f"{_so_many(n, 'invoice') if at == 0 else n} {what}" for at, (n, what) in enumerate(parts))
    elif before:
        said = f"{before} {'is' if before == 1 else 'are'} from before the mail here begins"
        said = f"{_so_many(agree, 'invoice')} {'agrees' if agree == 1 else 'agree'}, {said}" if agree else said.replace(f"{before} ", f"{_so_many(before, 'invoice')} ", 1)
    else:
        said = "its 1 invoice agrees" if agree == 1 else f"all {agree} invoices agree"
    who = f"Statement from {found['vendor'][:80]}" if found["vendor"] else "Vendor statement"
    since = f" since {found['since']}" if found["since"] else ""
    return f"{who}: {said}", f"Checked against the mail here{since}. Open the email to see each invoice."


# One check of the statements at a time: a second would only work the same out beside it.
_CHECKING = threading.Lock()


def refresh(store: Store, settings: Settings, *, wait: bool = True, on_progress: Callable[[int, int], None] | None = None) -> None:
    """Give the task of every statement not dealt with the title of what its check finds now. Its id and status stay.
    Nothing is worked out again while no mail came, was filed or was read otherwise. ``wait``: False for a page, which
    shows the titles as they are rather than wait for a check already under way. ``on_progress(done, total)``."""
    if not _CHECKING.acquire(blocking=wait):
        return
    try:
        tasks = store.statement_tasks()
        if not tasks:
            return
        today = board_day(store, settings)

        # The mail as it was before the check: what comes in or is held while it goes on is checked the next time.
        mail_then = store.invoices_marker()

        def marker(said: str, rows) -> str:
            return hashlib.sha256(repr([said, today.year, [tuple(row) for row in rows]]).encode()).hexdigest()

        if store.get_state(STATE_KEY) == marker(mail_then, tasks):
            return
        # Each email is read once for all the statements, not again for each.
        mail = _Mail(store, settings, kept={})
        emails = store.get_emails([task["email_id"] for task in tasks])
        for at, task in enumerate(tasks):
            if on_progress and not at % 25:
                on_progress(at, len(tasks))
            email = emails.get(task["email_id"])
            if email is None:
                continue
            now = title(check(store, settings, email, today, mail=mail, bills_too=False)) or statement_task(email.subject or "")
            now = (now[0].strip()[:180], now[1])
            if now != (task["title"], task["detail"]):
                store.retitle_task(task["id"], *now)
        store.set_state(STATE_KEY, marker(mail_then, store.statement_tasks()))
    except Exception:  # the page or digest is shown either way, with the titles as they were
        log.warning("Couldn't check the vendor statements against the mail", exc_info=True)
    finally:
        _CHECKING.release()


def forget(store: Store) -> None:
    """Have the next ``refresh`` look again: what was read in a file was changed by hand."""
    store.set_state(STATE_KEY, "")


# What the user does with it --------------------------------------------------------------------------------------


def have(store: Store, settings: Settings, email: EmailRecord, number: str, on: bool, today: date) -> None:
    """Remember that the user has an invoice of this statement, or no longer (``on`` False). Raises ``Invalid`` for one
    that isn't on it."""
    mail = _Mail(store, settings)
    read = None
    if _is_statement(email):
        email = fraud.as_model_reads(store, email, near=mail.near)
        read = _read(email)
    key = key_of(number)
    if read is None or not key or key not in read.owed:
        raise Invalid("That invoice isn't on this statement, so nothing was saved.")
    store.set_statement_have(_vendor(mail, email).key, key, today.isoformat() if on else "")


def ask(store: Store, settings: Settings, email: EmailRecord, today: date) -> dict[str, Any]:
    """A request to the vendor for what the check didn't find, to copy: as ``assistant.draft_reply`` gives a reply. Never
    for an invoice in held mail."""
    from controller_inbox.assistant import _automated, _first_name, draft_reply

    if fraud.attachments_locked(email):
        return draft_reply(settings, email, store=store)  # the advice for such mail
    mail = _Mail(store, settings)
    found = check(store, settings, email, today, mail=mail, bills_too=False)
    if not found or not found["ask_label"]:
        raise Invalid("There is nothing to ask the vendor for on this statement now.")
    vendor = _vendor(mail, fraud.as_model_reads(store, email, near=mail.near))
    missing = [row for row in found["rows"] if row["state"] in (MISSING, NAMED)]
    different = [row for row in found["rows"] if row["state"] == OTHER]
    parts = []
    if missing:
        one = len(missing) == 1
        parts.append(f"Thank you for the statement. We don't have {'this invoice' if one else 'these invoices'}. Could you send us {'a copy' if one else 'copies'}?")
        listed = [f"{row['number']}{f', dated {_long(row)}' if row['date'] else ''}, {row['amount_label']}" for row in missing[:MOST_ASKED]]
        if len(missing) > MOST_ASKED:
            listed.append(f"and {len(missing) - MOST_ASKED} more on your statement")
        parts.append("\n".join(listed))
    else:
        parts.append("Thank you for the statement.")
    if different:
        listed = [f"{row['number']} is {row['amount_label']} on your statement and {row['theirs']} on the invoice we have." for row in different[:MOST_ASKED]]
        if len(different) > MOST_ASKED:
            listed.append(f"{len(different) - MOST_ASKED} more differ as well.")
        parts.append("\n".join([*listed[:-1], f"{listed[-1]} Which is right?"]))
    passed_on = vendor.address != (email.sender_email or "").strip().lower()
    greeting = _first_name(vendor.name, vendor.address) if passed_on else _first_name(email.sender_name, email.sender_email)
    text = "\n\n".join([f"Hi {greeting},", *parts, "Best,\n[Your name]"])
    subject = email.subject or "Your statement"
    subject = subject if subject.lower().startswith("re:") else f"Re: {subject}"
    note = "Written from the statement check. Read it before sending."
    if passed_on:
        note += f" It goes to {vendor.address}." if vendor.address else " This statement was passed on to you: put in the vendor's address."
    elif _automated(email):
        note += " The statement came from an automated sender, where replies usually go nowhere."
    return {"mode": "statement", "text": text, "mailto": f"mailto:{quote(vendor.address)}?subject={quote(subject)}&body={quote(text[:1500])}", "note": note}


def _long(row: dict[str, Any]) -> str:
    day = date.fromisoformat(row["date"])
    return f"{day:%b} {day.day}, {day.year}"
