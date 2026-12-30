"""What is known about the invoices an email asks to be paid for ("where is our payment?"), and the reply that starts
from it.

``known`` is for the user, and says it all: when each invoice they name came in, when it is due, whether it is on the
bills or marked done, that it never came, who at the company wrote about it, and what to be careful of. ``draft`` goes
to the one who asks. A vendor's has the number, the day it came and the day it is due, with blanks for the rest: never
an amount, a pay day, a reason, a colleague's name or another vendor's invoice. It has no facts at all when the sender
isn't one CloseDesk has mail from, isn't whom the invoice is from, or wants the answer somewhere else: asking what is
owed, and when, is how a thief starts.

CloseDesk can't see what has been paid, so nothing here says that something is. Held mail is only said to be held.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from datetime import date, timedelta
from typing import Any

from controller_inbox import asked_numbers, bills, company, fraud, links, mail_words, payapp, trouble
from controller_inbox.asked_numbers import Named, same_number
from controller_inbox.classify import AUTOMATED_SENDERS, own_words
from controller_inbox.config import Settings
from controller_inbox.later import day_label
from controller_inbox.models import DocumentType, EmailRecord
from controller_inbox.money import fmt_money
from controller_inbox.patterns import when_used
from controller_inbox.store import Store

MOST_LINES = 6
MOST_NUMBERS = 40  # of those an email names, this many are looked up
NO_NUMBER = "An invoice with no number"
MOST_EMAILS = 40  # of the emails that name one invoice, the newest this many are read
UNREAD_DAYS = 180  # a file of theirs that couldn't be read counts for this long as where an invoice may be

# What an email that asks can be filed as. One you filed as something else yourself is what you say it is.
_ASKING_KINDS = {DocumentType.REPLY_NEEDED, DocumentType.AP_INVOICE, DocumentType.VENDOR_STATEMENT, DocumentType.OTHER, DocumentType.IMAGE_SCAN}

_REMINDS = when_used(r"\b(?:past\s+due|overdue|reminder|(?:second|third|final|2nd|3rd)\s+notice)\b", re.IGNORECASE)


# Which emails ask, and about what ------------------------------------------------------------------------------------


def asks(email: EmailRecord, *, colleague: bool) -> bool:
    """Whether an email asks when something is paid, and brings no invoice itself. Not one that is held, nor a
    customer's about an invoice of ours."""
    if fraud.attachments_locked(email) or email.category not in _ASKING_KINDS:
        return False
    if "user_trained" in email.flags and email.category != DocumentType.REPLY_NEEDED:
        return False
    if any(att.document_type == DocumentType.AP_INVOICE for att in email.attachments):
        return False
    own = own_words(email.body_text or "")
    return mail_words.asks_when_paid(email.subject, own) and (colleague or not mail_words.about_our_invoice(email.subject, own))


def _colleague(email, ours: Collection[str]) -> bool:
    """Whether the sender is surely a colleague (company.py). With no company known, nobody is: other vendors' invoices
    are told to none but them."""
    return bool(company.colleague(email, ours))


def names_one_we_have(store: Store, settings: Settings, email, own: str) -> bool:
    """Whether one of the invoices an email asks about, however it lists them, has an email of its own, from the same
    company or, when a colleague asks, any."""
    from controller_inbox.pipeline import _brings_it

    numbers = asked_numbers.every_number(asked_numbers.read(f"{email.subject}\n{own}"))[:MOST_NUMBERS]
    ids = {i for found in store.mail_naming({number: number for number in numbers}).values() for i in found} - {email.id} if numbers else set()
    colleague = bool(ids) and _colleague(email, company.ours(store, settings))
    return any(_brings_it(head) and (colleague or _same_side(head, email)) for head in store.email_heads(sorted(ids)))


def named(email: EmailRecord) -> list[Named]:
    """The invoices an email's own words name, in their order (asked_numbers.py). When its own words surely name none,
    those in what it quotes too."""
    own = f"{email.subject}\n{own_words(email.body_text or '')}"
    found = asked_numbers.read(own)
    if not any(one.sure for one in found) and not fraud.left_out_held(email):
        there = {same_number(one.number) for one in found}
        found += [one for one in asked_numbers.read(email.body_text or "", loose=False) if same_number(one.number) not in there]
    return found


# What is known about each --------------------------------------------------------------------------------------------


class _Asked:
    """One email that asks, with what is looked up for it once."""

    def __init__(self, store: Store, settings: Settings, email: EmailRecord, today: date, ours: Collection[str]) -> None:
        self.store, self.settings, self.today = store, settings, today
        self.near = fraud.held_neighbours(store)
        # What it quotes of held mail is no question of its sender's.
        self.email = fraud.as_model_reads(store, email, near=self.near)
        self.passes_on_held = self.email is not email or "carries_held_mail" in email.flags
        self.ours = ours
        self.colleague = _colleague(email, ours)
        self._cards: dict[str, EmailRecord] = {}
        self._from_them: list[str] | None = None
        self._holds: dict[tuple[str, str], dict[str, Any]] | None = None
        self._pay_apps: list[payapp.PayApp] | None = None

    def cards(self, ids: list[str]) -> list[EmailRecord]:
        """These emails without what they carry of held mail, the first received first."""
        for email_id, card in self.store.get_emails([i for i in ids if i not in self._cards]).items():
            self._cards[email_id] = card if fraud.attachments_locked(card) else fraud.as_model_reads(self.store, card, near=self.near)
        return sorted((self._cards[i] for i in ids if i in self._cards), key=lambda card: card.received_at or "")

    def hold(self, bill: dict[str, Any]) -> str:
        """Whose hold a bill to pay is on, and since when, as Bills to pay has it (pay_word.py); "" for none."""
        if self._holds is None:
            groups = bills.board(self.store, self.settings, self.today)["groups"]
            self._holds = {(one["id"], one["key"]): one["hold"] for group in groups for one in group["bills"] if one["hold"]}
        said = self._holds.get((bill["id"], bill["key"]))
        if said is None:
            return ""
        whose = said["who"] if said["by"] == "mail" else "you"
        return f"{whose}, {said['day_label']}" + (f": {said['words']}" if whose == "you" and said["words"] else "")

    def pay_apps(self) -> list[payapp.PayApp]:
        """Every pay app in the mail (payapp.known), looked up once."""
        if self._pay_apps is None:
            self._pay_apps = payapp.known(self.store, self.settings, near=self.near)
        return self._pay_apps

    def replaced(self, bill: dict[str, Any]) -> bool:
        """Whether a bill is a pay app that a newer one took the place of."""
        if not bill["pay_app"]:
            return False
        mine = next((one for one in self.pay_apps() if (one.email_id, one.key) == (bill["id"], bill["key"])), None)
        return mine is not None and payapp.replaced_by(mine, self.pay_apps()) is not None

    def from_them(self) -> list[str]:
        """The other emails from their side."""
        if self._from_them is None:
            sender = (self.email.sender_email or "").strip().lower()
            domain = fraud.domain_of(sender)
            ids = self.store.email_ids_from(**({"domain": domain} if domain and domain not in fraud.FREEMAIL else {"sender": sender}))
            self._from_them = [head.id for head in self.store.email_heads(ids) if head.id != self.email.id and _same_side(head, self.email)]
        return self._from_them

    def day(self, stamp: str) -> str:
        from controller_inbox.actions import received_day

        return _day(received_day(stamp, self.settings.tz, fallback=self.today), self.today)


def _day(day: date, today: date) -> str:
    return f"{day:%b} {day.day}" + (f", {day.year}" if day.year != today.year else "")


def _side(email) -> str:
    """Whose mail it is: the sender's company (the address itself at a free mail service), or, for an invoice a service
    sent for a company (QuickBooks, Bill.com), that company's by its Reply-To."""
    return bills._place(email.reply_to) if _elsewhere(email) else bills._place(email.sender_email)


def _elsewhere(email) -> bool:
    """Whether an answer goes to another company, or another person's address, than it came from."""
    reply_to, sender = fraud.domain_of(email.reply_to or ""), fraud.domain_of(email.sender_email or "")
    if not reply_to:
        return False
    if reply_to in fraud.FREEMAIL or sender in fraud.FREEMAIL:
        return bills._place(email.reply_to) != bills._place(email.sender_email)
    return not (fraud.same_or_under(reply_to, sender) or fraud.same_or_under(sender, reply_to))


def _same_side(one, other) -> bool:
    """Whether two emails come from the same company. Domains are compared whole, so a look-alike's never match."""
    side = _side(one)
    if not side or side != _side(other):
        return False
    address = (one.sender_email or "").strip().lower()
    if address != (other.sender_email or "").strip().lower() or not any(needle in address for needle in AUTOMATED_SENDERS):
        return True
    # A service's one address for many companies: the name shown says whose it is, when neither has a Reply-To.
    names = {(email.sender_name or "").strip().casefold() for email in (one, other)}
    return _elsewhere(one) or len(names) == 1


def _brings(card: EmailRecord) -> bool:
    """Whether an email is the invoice itself: it has the file, or sets the invoice out. Not a question about it, a
    reminder that it is late, or a reply that only names it."""
    if any(att.document_type == DocumentType.AP_INVOICE for att in card.attachments):
        return True
    if card.category != DocumentType.AP_INVOICE or mail_words.REPLY_SUBJECT.match(card.subject or ""):
        return False
    own = own_words(card.body_text or "")
    return not mail_words.asks_when_paid(card.subject, own) and not _REMINDS.search(card.subject or "") and not re.search(r"\b(?:is|are|now)\s+(?:\w+\s+){0,4}(?:past\s+due|overdue)\b", own, re.IGNORECASE)


def _source_side(card: EmailRecord, bill: dict[str, Any], email: EmailRecord) -> str:
    """Whether a bill is from the side of ``email``: "theirs", "other", or "" when that can't be told (a colleague
    passed it on, or it was dropped in the folder, and it has no address)."""
    if bill["via"] or not card.sender_email or bill["_from"] != bills._place(card.sender_email):
        return "" if not bill["_from"] else "theirs" if bill["_from"] == _side(email) else "other"
    return "theirs" if _same_side(card, email) else "other"


def known(store: Store, settings: Settings, email: EmailRecord, today: date) -> dict[str, Any] | None:
    """The box "What you know" on an email that asks about a payment, or None when it asks nothing of the kind.
    ``lines`` has one for each invoice they name, ``careful`` what makes the draft say nothing."""
    ours = company.ours(store, settings)
    if not asks(email, colleague=_colleague(email, ours)):
        return None
    asked = _Asked(store, settings, email, today, ours)
    numbers = named(asked.email)[:MOST_NUMBERS]
    on_bills = set(store.unpaid_invoice_ids())
    found = _lines(asked, numbers, on_bills)
    lines, more, head = found[:MOST_LINES], max(0, len(found) - MOST_LINES), ""
    if not found and email.category == DocumentType.VENDOR_STATEMENT:
        return None  # what it lists is checked against the mail in a box of its own (statements.py)
    if not found and not asked.colleague:
        theirs = [i for i in asked.from_them() if i in on_bills]
        rows = [(card, bill) for card in asked.cards(theirs) if not fraud.attachments_locked(card) and _brings(card)
                for bill in bills.of_one(store, settings, card, today, near=asked.near) if not bill["mark"] and not asked.replaced(bill)]
        rows.sort(key=lambda row: (row[1]["due"] or "9999", row[1]["received_at"] or ""))
        lines, more = [_said(asked, card, bill, bill["invoice"] or bill["pay_app"] or NO_NUMBER, None, on_bills, "") for card, bill in rows[:MOST_LINES]], max(0, len(rows) - MOST_LINES)
        head = "They named no invoice. On your bills from them:" if lines else "They named no invoice, and none they sent is on your bills."
    foot = []
    if any(line["state"] in ("none", "named", "look") for line in lines) and (first := store.first_received()):
        foot.append(f"CloseDesk has your mail from {asked.day(first)} on.")
    return {
        "lines": lines,
        "more": f"And {more} more {'they name' if found else 'on your bills'}." if more else "",
        "head": head,
        "careful": _careful(asked, lines),
        "colleague": asked.colleague,
        "foot": " ".join([*foot, "CloseDesk can't see what has been paid."]),
    }


def to_show(store: Store, settings: Settings, email: EmailRecord, today: date) -> dict[str, Any] | None:
    """``known`` for the email's page, which opens without the box when the email's words can't be gone through: Bills to
    pay says "open it to check" of just that email."""
    try:
        return known(store, settings, email, today)
    except Exception as exc:
        trouble.in_one_email(email.id, exc)
        return None


def _lines(asked: _Asked, numbers: list[Named], on_bills: set[str]) -> list[dict[str, Any]]:
    """A line for each invoice they name. One that only may be an invoice's number has one when it is here; joined
    numbers have one each, unless they are one that is here."""
    ids = asked.store.mail_naming({same_number(number): number for number in asked_numbers.every_number(numbers)[: 2 * MOST_NUMBERS]})

    def line(one: Named) -> dict[str, Any]:
        return _line(asked, one.number, one.says, [i for i in ids.get(same_number(one.number), []) if i != asked.email.id], on_bills)

    # "Following up on VP-2051 and VP-2052": beside one that is here, a number written the same way is an invoice's too.
    wholes = {one.number: line(one) for one in numbers if not one.app}
    here_as = {asked_numbers.shape(one.number) for one in numbers if not one.app and not one.pieces and wholes[one.number]["state"] in _HERE}
    found = []
    for one in numbers:
        if one.app:
            found.append(_app_line(asked, one, on_bills))
            continue
        whole = wholes[one.number]
        here = whole["state"] in _HERE
        apart = [line(asked_numbers.alone(one, number)) for number in one.pieces] if one.pieces and not here else []
        some = any(part["state"] in _HERE for part in apart)
        if one.joined == "unsure" and some:
            found.append(_blank(one.number, "look", f"it can't be told whether this is one invoice or several: {' and '.join(one.pieces)} {'is' if len(one.pieces) == 1 else 'may be'} here. Look there first",
                                next(part["id"] for part in apart if part["state"] in _HERE)))
        elif one.joined == "list" and apart and one.sure or one.joined == "range" and some:
            between = [part for part in (line(asked_numbers.alone(one, number)) for number in one.between)]
            for part in between:
                if part["state"] not in _HERE:
                    part.update(state="look", text=f"{part['text']}. They wrote {one.number}: check whether they mean it too")
            found += [*apart[:1], *between, *apart[1:]]
        elif one.sure or here or not one.pieces and asked_numbers.shape(one.number) in here_as:
            found.append(whole)
        else:
            found += [part for part in apart if part["state"] in _HERE]
    return list({row["number"]: row for row in found}.values())


def _careful(asked: _Asked, lines: list[dict[str, Any]]) -> str:
    """Why the draft has no facts, or "": who asks can't be taken for whom the invoices are from."""
    email = asked.email
    before = "Check who they are before you say what you have or owe: the draft says neither."
    if {"payment_caution", "bank_change_caution", "reported_sender"} & set(email.flags):
        return "Worth a second look (see the fraud check). The draft says nothing about what you have or owe."
    if asked.passes_on_held:
        return "It has an email held as possible payment fraud in it. The draft says nothing about what you have or owe."
    if _elsewhere(email):
        return f"Replies to this go to another address, {email.reply_to}. {before}"
    if asked.colleague:
        return ""
    if others := [line["number"] for line in lines if line["state"] == "other"]:
        return f"{' and '.join(others)} {'is' if len(others) == 1 else 'are'} from another company, not from them. {before}"
    if not any(line["theirs"] for line in lines) and not _heard_from(asked):
        return f"First mail from {_side(email) or email.sender_name or 'this sender'}. {before}"
    return ""


def _heard_from(asked: _Asked) -> bool:
    """Whether they wrote before about anything but being paid."""
    earlier = [head for head in asked.store.email_heads(asked.from_them()) if (head.received_at or "") < (asked.email.received_at or "")]
    ids = [head.id for head in earlier if not fraud.attachments_locked(head) and "payment_caution" not in head.flags]
    return any(not mail_words.asks_when_paid(card.subject, own_words(card.body_text or "")) for card in asked.cards(ids[:MOST_EMAILS]))


# The states of a line whose invoice came, or is on held mail: enough for a number that only may be an invoice's.
_HERE = ("bill", "done", "off", "held")


def _blank(number: str, state: str, text: str, email_id: str = "") -> dict[str, Any]:
    return {"number": number, "amount": "", "state": state, "text": text, "id": email_id, "theirs": False, "came": "", "due": "", "vendor": "", "check": "", "hold": "", "notes": []}


def _line(asked: _Asked, number: str, says: tuple[str, float] | None, ids: list[str], on_bills: set[str]) -> dict[str, Any]:
    """What is known about one invoice: the first of these that holds. It is here from their side; only held mail names
    it; another company's invoice has the number; it may be in something that couldn't be read; it was only named; it
    never came."""
    store, email, key = asked.store, asked.email, same_number(number)
    heads = store.email_heads(ids)
    held = [head for head in heads if fraud.attachments_locked(head)]
    clean = [head for head in heads if not fraud.attachments_locked(head)]
    # Those that may be the invoice first: a number everyone writes about is not read a hundred times over.
    clean.sort(key=lambda head: not (head.invoice_file or head.category == DocumentType.AP_INVOICE))
    cards = asked.cards([head.id for head in clean[:MOST_EMAILS]])
    theirs, unsure, others = [], [], []
    for card in cards:
        if not _brings(card):
            continue
        for bill in bills.of_one(store, asked.settings, card, asked.today, near=asked.near):
            if same_number(bill["invoice"]) == key:
                side = "theirs" if asked.colleague else _source_side(card, bill, email)
                {"theirs": theirs, "other": others}.get(side, unsure).append((card, bill))
    marked = fraud.all_marked(store, held)
    verify = "You marked another email about it as fraud" if marked else "Another email about it is held as possible payment fraud: verify by phone"
    if theirs:
        # Not marked done before done, the first received before its copies.
        card, line = _here(asked, theirs, number, says, on_bills)
        if held:
            line["text"] += f". {verify}"
            line["check"] = "held"
        line["notes"] = _notes(asked, number, card, cards, several=len({_side(card) for card, _bill in [*theirs, *others]}) > 1)
        return line
    if held:
        text = "only an email you marked as fraud names it" if marked else "an email about it is held as possible payment fraud. Verify by phone first"
        return _blank(number, "held", text, held[-1].id)
    if unsure:
        card, bill = unsure[0]
        return _blank(number, "look", f"one came in {asked.day(card.received_at)}, {bill['vendor'][:1].lower() + bill['vendor'][1:] if bill['vendor'].startswith('Vendor not read') else 'from ' + bill['vendor']}. Check that it is theirs", card.id)
    if others:
        card, bill = others[0]
        return _blank(number, "other", f"you have one from {bill['vendor']} ({fraud.domain_of(card.sender_email) or 'another sender'}), not from them", card.id)
    say = f". They say {_sum(says)}" if says else ""
    before = [card for card in cards if (card.received_at or "") < (email.received_at or "")]
    if not asked.colleague:
        for card in reversed(asked.cards(store.mail_saying(asked.from_them(), re.findall(r"\d+", number)))):
            if card.id in ids or fraud.attachments_locked(card):
                continue
            files = "\n".join(att.extracted_text or "" for att in card.attachments)
            wanted = links.number_key(number)
            if wanted not in links._numbers_written(f"{card.subject}\n{card.body_text}\n{files}"):
                continue
            if card.category != DocumentType.VENDOR_STATEMENT and (card.category == DocumentType.AP_INVOICE and _brings(card) or wanted in links._numbers_written(files)):
                return _blank(number, "look", f"the number is in “{card.subject}” ({asked.day(card.received_at)}), which CloseDesk didn't read as this invoice. Look there first", card.id)
            if (card.received_at or "") < (email.received_at or ""):
                before.append(card)
        if unread := _unread(asked, number):
            return unread
    if before:
        card = max(before, key=lambda card: card.received_at or "")
        whose = "their" if not asked.colleague and _same_side(card, email) else f"{card.sender_name or card.sender_email}'s"
        what = "statement" if card.category == DocumentType.VENDOR_STATEMENT else "email"
        return _blank(number, "named", f"not in your mail, only named in {whose} {asked.day(card.received_at)} {what}{say}", card.id)
    return _blank(number, "none", f"not in your mail{say}", email.id)


def _unread(asked: _Asked, number: str) -> dict[str, Any] | None:
    """The line of an invoice that isn't here when a file of theirs couldn't be read: it may be in that."""
    since = (asked.today - timedelta(days=UNREAD_DAYS)).isoformat()
    for unread in asked.store.unread_files(asked.from_them(), since):
        if links._real_file(unread):
            return _blank(number, "look", f"not found, but CloseDesk couldn't read {unread.filename.rsplit(' › ', 1)[-1]} from their {asked.day(unread.received_at)} email. Look there first", unread.email_id)
    return None


def _app_line(asked: _Asked, one: Named, on_bills: set[str]) -> dict[str, Any]:
    """What is known about a pay app they name by its number: from their side, or, when a colleague asks, anybody's."""
    store, theirs, unsure = asked.store, [], []
    mine = None if asked.colleague else set(asked.from_them())
    here = [app for app in asked.pay_apps() if payapp.replaced_by(app, asked.pay_apps()) is None]
    for card in asked.cards(list(dict.fromkeys(app.email_id for app in here if app.n in (one.app, None) and (mine is None or app.email_id in mine)))[:MOST_EMAILS]):
        keys = {app.key: app.n for app in here if app.email_id == card.id}
        for bill in bills.of_one(store, asked.settings, card, asked.today, near=asked.near):
            if bill["key"] in keys and keys[bill["key"]] in (one.app, None):
                (theirs if keys[bill["key"]] else unsure).append((card, bill))
    if theirs:
        return _here(asked, theirs, one.number, one.says, on_bills)[1]
    if unsure and not asked.colleague:
        card, _bill = unsure[-1]
        return _blank(one.number, "look", f"a pay app with no number read came in {asked.day(card.received_at)}. Check whether it is this one", card.id)
    return (None if asked.colleague else _unread(asked, one.number)) or _blank(one.number, "none", "not in your mail" + (f". They say {_sum(one.says)}" if one.says else ""), asked.email.id)


def _here(asked: _Asked, rows: list[tuple[EmailRecord, dict[str, Any]]], number: str, says: tuple[str, float] | None, on_bills: set[str]) -> tuple[EmailRecord, dict[str, Any]]:
    """The email that brought an invoice, of those that did, and its line: one not marked done before a done one, the
    first received before its copies. Of two that differ (a corrected invoice, two vendors' same number) both are told,
    and which one holds isn't guessed."""
    copies = asked.store.closed_copies()  # closing another copy isn't doing the bill, and says which one holds
    card, bill = min(rows, key=lambda pair: (pair[1]["mark"] != "", pair[0].id in copies, pair[0].received_at or ""))
    rows = [pair for pair in rows if pair[1] is bill or pair[0].id not in copies]
    done = next((other["marked_at"] for _card, other in rows if other["mark"] == "done"), "")
    others = [(theirs, other) for theirs, other in rows if other is not bill and other["mark"] != "not_bill" and _differs(bill, other)]
    if says and any(other["amount"] is not None and abs(says[1] - other["amount"]) <= 0.005 for _card, other in others):
        says = None  # it is one of those told
    line = _said(asked, card, bill, number, says, on_bills, done if not bill["mark"] else "")
    if others:
        last, other = max(others, key=lambda pair: pair[0].received_at or "")
        what = ", ".join(part for part in (other["vendor"] if other["_from"] != bill["_from"] else "", other["amount_label"], f"due {_day(date.fromisoformat(other['due']), asked.today)}" if other["due"] else "") if part)
        count = "Another" if len(others) == 1 else f"{len(others)} more came, the last"
        line["text"] += f". {count}{' came' if len(others) == 1 else ''} in {asked.day(last.received_at)}: {what or 'no amount read'}. Check which one is right"
        line["check"] = "several"
    return card, line


def _differs(one: dict[str, Any], other: dict[str, Any]) -> bool:
    """Whether two bills with one number ask for different things. A day only worked out from when it came differs by itself."""
    return (one["amount"], one["currency"]) != (other["amount"], other["currency"]) or one["_from"] != other["_from"] or bool(
        one["due"] and other["due"] and one["due"] != other["due"] and not one["due_note"] and not other["due_note"])


def _said(asked: _Asked, card: EmailRecord, bill: dict[str, Any], number: str, says: tuple[str, float] | None, on_bills: set[str], copy_done: str) -> dict[str, Any]:
    """The line of an invoice that is here."""
    came = asked.day(card.received_at)
    due = _day(date.fromisoformat(bill["due"]), asked.today) if bill["due"] else ""
    parts = [f"came in {came}", f"due {due}" if due else "no due date read"]
    state = {"done": "done", "not_bill": "off"}.get(bill["mark"], "bill")
    # The time to go stands beside the day it is about, not after a hold.
    if due and (beside := "; ".join(part for part in (bill["due_note"], bill["due_in"] if state == "bill" else "") if part)):
        parts[1] += f" ({beside})"
    hold = asked.hold(bill) if state == "bill" and card.id in on_bills else ""
    if state == "bill":
        parts.append(f"on hold ({hold})" if hold else "on your bills" if card.id in on_bills else "not on your bills")
        if not bill["counted"]:
            parts.append("it says nothing is due")
        if until := asked.store.later_day(card.id):
            parts.append(f"put away until {day_label(date.fromisoformat(until), asked.today)}")
    text = ", ".join(parts)
    if state != "bill":
        text += f". You marked it {'done' if state == 'done' else 'not a bill'}{' ' + asked.day(bill['marked_at']) if bill['marked_at'] else ''}"
    elif copy_done:
        text += f". You marked another copy done {asked.day(copy_done)}"
    if says and bill["amount"] is not None and abs(says[1] - bill["amount"]) > 0.005:
        text += f". They say {_sum(says)}"
    return {**_blank(number, state, text, card.id), "amount": bill["amount_label"], "theirs": True, "came": came, "due": due, "vendor": bill["vendor"], "check": "done" if copy_done else "", "hold": hold}


def _sum(says: tuple[str, float]) -> str:
    return fmt_money(says[1], symbol=says[0])


def _notes(asked: _Asked, number: str, source: EmailRecord, cards: list[EmailRecord], *, several: bool) -> list[dict[str, str]]:
    """What came about an invoice since it did, at most two, the newest last: a colleague's own words (quoted, never
    summed up as "on hold" or "approved"), and a credit memo against it."""
    notes = []
    for card in cards:
        if card.id == source.id or (card.received_at or "") < (source.received_at or ""):
            continue
        when = asked.day(card.received_at)
        if card.category == DocumentType.CREDIT_MEMO and card.extracted.credit_number and _same_side(card, source):
            amount = card.extracted.primary_amount_text
            notes.append({"id": card.id, "who": "", "when": when, "words": f"Credit memo {card.extracted.credit_number} came in {when}{', ' + amount if amount else ''}"})
        # Two companies use the number: which of them a colleague means can't be told.
        elif _colleague(card, asked.ours) and not several and not _brings(card) and not mail_words.asks_when_paid(card.subject, own_words(card.body_text or "")):
            if words := _words(card, number):
                notes.append({"id": card.id, "who": card.sender_name or card.sender_email, "when": when, "words": words})
    return notes[-2:]


def _words(card: EmailRecord, number: str) -> str:
    """The sentence that names the invoice (or the first), and the one after it."""
    said = [part for part in mail_words.sentences(own_words(card.body_text or "")) if len(part) > 12 and part != fraud.QUOTED_HELD]
    at = next((n for n, part in enumerate(said) if number.lower() in part.lower()), 0)
    text = " ".join(" ".join(said[at : at + 2]).split())
    return text if len(text) <= 160 else text[:159].rsplit(" ", 1)[0] + "…"


# The reply -----------------------------------------------------------------------------------------------------------

NO_FACTS = "Thanks for your note. We're looking into it and will get back to you."
WHICH = "Which invoice numbers are you asking about? I'll check them and get back to you."


def draft(box: dict[str, Any], hello: str) -> tuple[str, str]:
    """The reply that starts from the box, and what to look at before it goes."""

    def letter(*sentences: str) -> str:
        return f"Hi {hello},\n\n" + "\n".join(sentences) + "\n\nBest,\n[Your name]"

    if box["careful"]:
        return letter(NO_FACTS), box["careful"]
    said, look = [], []
    for line in box["lines"]:
        number, state = line["number"], line["state"]
        number = number[:1].lower() + number[1:] if number == NO_NUMBER or number.startswith("Pay app") else number
        if state in ("held", "look", "other", "off") or line["check"] in ("held", "several"):
            said.append(f"We're checking {number} and will get back to you by [day].")
            look.append(f"Look at {number} in What you know first.")
        elif state in ("none", "named"):
            said.append(f"I can't find {number}." if box["colleague"] else f"We don't have {number}. Could you send a copy?")
        elif not box["colleague"] and state == "done":
            said.append(f"{number}: [paid on day, check or ACH number].")
        else:
            here = f"{number} from {line['vendor']}{', ' + line['amount'] if line['amount'] else ''}" if box["colleague"] else f"We have {number}"
            due = f"{', due ' + line['due'] if line['due'] else ''}"
            said.append(f"{here}. It came in {line['came']}{due}. Payment: {'[paid on day, or not yet]' if state == 'done' else '[day]'}.")
        if state == "done":
            look.append(f"You marked {number} done, which isn't the same as paid: check before you send this.")
        elif line["check"] == "done":
            look.append(f"You marked another copy of {number} done: check it isn't paid already.")
        if line["hold"]:
            look.append(f"{number} is on hold ({line['hold']}). The reply doesn't say so.")
        look += [f"{note['who']} wrote about {number}: read it before you answer." for note in line["notes"] if note["who"]]
    if not said:
        said = [WHICH]
    blanks = "From What you know. Fill in the [blanks]." if any("[" in sentence for sentence in said) else "From What you know."
    return letter(*said), " ".join(dict.fromkeys([blanks, *look]))


# What a reply may say of paying, of what is here, and of when, only when you typed it: each word by how it starts.
_CLAIMS = when_used(
    r"\b(approv|authori[sz]|sign(?=ed|ing\s+off)|ok(?:ay)?(?=ed\b|\s+to\b)|accept|agree|confirm|paid|pay|remit|remittance|settl|check(?!ing\b)|cheque|wire|ach\b|transfer|deposit|fund|money|cash|refund|credit|"
    r"mail(?=ed|ing)|in\s+the\s+mail|post(?=ed)|sent|send|went\s+out|gone\s+out|go(?:es|ing)?\s+out|on\s+(?:its|the)\s+way|en\s+route|cut\b|print|issu|process|schedul|releas|queue|clear(?=ed|s|ing)|run\b|batch|"
    r"hold|held|disput|reject|declin|short|wrong|incorrect|invoice|bill|owe|owing|balance|amount|due|overdue|late(?=\s+fee)|receiv|record|system|complet|done|finali|"
    r"soon|short(?=ly)|immediate|today|tonight|tomorrow|yesterday|already|recent|early|earlier|(?:mon|tues|wednes|thurs|fri|satur|sun)day|day|week|month|quarter|year|"
    r"jan(?:uary)?\b|feb(?:ruary)?\b|mar(?:ch)?\b|apr(?:il)?\b|may(?=\s+\d)|june?\b|july?\b|aug(?:ust)?\b|sept?(?:ember)?\b|oct(?:ober)?\b|nov(?:ember)?\b|dec(?:ember)?\b)",
    re.IGNORECASE,
)
_NOT = when_used(r"\b(?:not|no|never|nor|without|cannot|unable|nothing|until|unless|if|whether|before)\b|n't\b", re.IGNORECASE)


def _claims(text: str) -> set[tuple[str, bool]]:
    """What a text says of these, each with whether it says so or says it isn't (yet) so."""
    found = set()
    for part in re.split(r"[.!?;\n]|,\s|\b(?:and|but)\b", text):
        found |= {(match.group(1).lower(), bool(_NOT.search(part))) for match in _CLAIMS.finditer(part)}
    return found


def keeps_the_facts(text: str, plain: str, instructions: str) -> bool:
    """Whether a model's version of the reply only adds what you typed: every line of ``plain`` is in it word for word,
    blanks too, and what it adds says nothing of approval, payment, checks, figures or days that you didn't."""

    def straight(part: str) -> str:
        return " ".join(part.replace("\u2019", "'").replace("*", "").split()).lower()

    added, lines = straight(text), [straight(line) for line in plain.splitlines()[1:]]  # the first is the greeting
    for line in sorted((line for line in lines if line and line != "best," and not line.startswith("[your name")), key=len, reverse=True):
        if line not in added:
            return False
        added = added.replace(line, " . ", 1)
    typed = straight(instructions)

    def figures(part: str) -> set[str]:
        return set(re.findall(r"\d+(?:[.,]\d+)*", part.replace(",", "")))

    return figures(added) <= figures(typed) and _claims(added) <= _claims(typed)
