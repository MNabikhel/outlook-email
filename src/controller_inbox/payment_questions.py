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
from datetime import date, timedelta
from typing import Any

from controller_inbox import bills, fraud, links, mail_words, pay_word
from controller_inbox.classify import AUTOMATED_SENDERS, own_words
from controller_inbox.config import Settings
from controller_inbox.extract import extract_fields
from controller_inbox.later import day_label
from controller_inbox.models import DocumentType, EmailRecord
from controller_inbox.money import fmt_money
from controller_inbox.store import Store, invoice_key

MOST_LINES = 6
MOST_EMAILS = 40  # of the emails that name one invoice, the newest this many are read
UNREAD_DAYS = 180  # a file of theirs that couldn't be read counts for this long as where an invoice may be

# What an email that asks can be filed as. One you filed as something else yourself is what you say it is.
_ASKING_KINDS = {DocumentType.REPLY_NEEDED, DocumentType.AP_INVOICE, DocumentType.VENDOR_STATEMENT, DocumentType.OTHER, DocumentType.IMAGE_SCAN}

_PLAIN_PREFIX = re.compile(r"^(?:invoice|inv|in|bill|no|nr)(?=\d)")
_INVOICES_WORD = re.compile(r"(?<![^\W_])(?:invoices?|invs?\.?|bills?)(?![^\W_])", re.IGNORECASE)
# Between two numbers of a list, and before its first: "invoices nos. 55120 ($2,310.00), 55163 and 55170".
_BETWEEN = re.compile(r"(?:\s{1,9}|\([^()\n]{0,60}\)|[$€£]\s?\d[\d,]*(?:\.\d\d)?|[,;&+#:]|(?:and|or|nos?|numbers?|for)\b\.?)", re.IGNORECASE)
_NUMBER = re.compile(r"(?:[A-Z]{1,6}[-_/]?)?\d[A-Z0-9]*(?:[-_/][A-Z0-9]*\d[A-Z0-9]*)*(?![\w%]|[.,/]\d)", re.IGNORECASE)
_COUNTED = re.compile(r"\s{0,9}(?:(?:calendar\s+|business\s+)?days?|weeks?|months?|hours?|hrs|units?|pcs|pieces|pages?|copies|cy|lbs?|tons?|am|pm|x)\b", re.IGNORECASE)
_MONTH_BEFORE = re.compile(r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s*$", re.IGNORECASE)
# A number with no "invoice" before it: "Following up on RC-2212", "Harbor 55120".
_LOOSE = re.compile(r"(?<![\w$€£.,/-])(?:[A-Za-z]{1,6}[-#]?\d{2,10}(?:-\d+)*|\d{4,12}(?:-\d+)*)(?![\w%]|[.,/]\d)")
_SUM_NEXT = re.compile(r"[^\d$€£\n]{0,20}([$€£])\s?(\d[\d,]*(?:\.\d\d)?)(?![\d.,]*\d)")
_REMINDS = re.compile(r"\b(?:past\s+due|overdue|reminder|(?:second|third|final|2nd|3rd)\s+notice)\b", re.IGNORECASE)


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


def _colleague(email, home: str) -> bool:
    """Whether the sender is at the user's own company (``pay_word.home``), and nowhere else: anyone can put a colleague
    of their own beside the user in To. With no company known, nobody is."""
    return bool(home) and fraud.domain_of(email.sender_email or "") == home


def same_number(number: str | None) -> str:
    """An invoice number as two people may write it: "INV-55120" and "55120" are one."""
    return _PLAIN_PREFIX.sub("", invoice_key(number) or "")


def _listed(text: str) -> list[str]:
    """The numbers after "invoice" or "invoices": every one of "invoices 55120 ($2,310.00) and 55163". Not a year, a
    date, or what is counted ("invoices 30 days past due")."""
    found = []
    for word in _INVOICES_WORD.finditer(text):
        at, end = word.end(), min(len(text), word.end() + 400)
        while at < end:
            if between := _BETWEEN.match(text, at, end):
                at = between.end()
                continue
            number = _NUMBER.match(text, at, end)
            if number is None or _COUNTED.match(text, number.end()):
                break
            written = number.group(0)
            if sum(ch.isdigit() for ch in written) >= (2 if written[0].isalpha() else 3) and not re.fullmatch(r"(?:19|20)\d\d(?:[-/]\d\d?[-/]\d\d?)?|\d{1,2}[-/]\d{1,2}[-/]\d{2,4}", written):
                found.append(written)
            at = number.end()
    return found


def names_one_we_have(store: Store, settings: Settings, email, own: str) -> bool:
    """Whether one of several invoices an email asks about ("invoices 55120 and 55163") has an email of its own, from
    the same company or, when a colleague asks, any."""
    from controller_inbox.pipeline import _brings_it

    numbers = _listed(f"{email.subject}\n{own}")[:MOST_LINES]
    ids = {i for found in store.mail_naming({number: number for number in numbers}).values() for i in found} - {email.id} if numbers else set()
    colleague = bool(ids) and _colleague(email, pay_word.home(store, settings))
    return any(_brings_it(head) and (colleague or _same_side(head, email)) for head in store.email_heads(sorted(ids)))


def named(email: EmailRecord) -> list[tuple[str, bool, tuple[str, float] | None]]:
    """The invoices an email's own words name, in their order: the number as written, whether it surely is one (one with
    no "invoice" before it and no amount after it counts only when CloseDesk has that invoice), and the amount written
    right after it. When its own words name none, those in what it quotes."""

    def read(text: str, *, loose: bool) -> list[tuple[str, bool, tuple[str, float] | None]]:
        fields = extract_fields(text, as_of=date.today())
        credit = same_number(fields.credit_number)
        orders = {links.po_key(number) for number in fields.po_numbers}
        sure = {same_number(number): number for number in [*fields.invoice_numbers, *_listed(text)]}
        maybe: dict[str, str] = {}
        for match in _LOOSE.finditer(text) if loose else ():
            number = match.group(0)
            if links.po_key(number) in orders or _COUNTED.match(text, match.end()) or _MONTH_BEFORE.search(text[max(0, match.start() - 12) : match.start()]):
                continue
            if re.search(r"\b(?:po|p\.o\.|job|project|account|acct|order|contract|ext|phone|fax|check|ck|co)\b[\s.#:]{0,4}(?:no\.?|number)?[\s#:]{0,3}$", text[max(0, match.start() - 24) : match.start()], re.IGNORECASE):
                continue
            (sure if number[0].isalpha() and _SUM_NEXT.match(text, match.end()) else maybe).setdefault(same_number(number), number)
        out = []
        for key, number in [*sure.items(), *((key, number) for key, number in maybe.items() if key not in sure)]:
            if key and key != credit:
                says = None
                places = [match.end() for match in re.finditer(rf"(?<![A-Za-z0-9]){re.escape(number)}(?![A-Za-z0-9])", text, re.IGNORECASE)]
                for beside in (_SUM_NEXT.match(text, place) for place in places):
                    if beside:
                        says = (beside.group(1), float(beside.group(2).replace(",", "")))
                        break
                out.append((places[0] if places else len(text), number, key in sure, says))
        return [item[1:] for item in sorted(out, key=lambda item: item[0])]

    own = mail_words.unwrap(f"{email.subject}\n{own_words(email.body_text or '')}")
    found = read(own, loose=True)
    if not any(sure for _number, sure, _says in found) and not fraud.left_out_held(email):
        found += [item for item in read(email.body_text or "", loose=False) if same_number(item[0]) not in {same_number(one[0]) for one in found}]
    return found


# What is known about each --------------------------------------------------------------------------------------------


class _Asked:
    """One email that asks, with what is looked up for it once."""

    def __init__(self, store: Store, settings: Settings, email: EmailRecord, today: date, home: str) -> None:
        self.store, self.settings, self.today = store, settings, today
        self.near = fraud.held_neighbours(store)
        # What it quotes of held mail is no question of its sender's.
        self.email = fraud.as_model_reads(store, email, near=self.near)
        self.passes_on_held = self.email is not email or "carries_held_mail" in email.flags
        self.home = home
        self.colleague = _colleague(email, home)
        self._cards: dict[str, EmailRecord] = {}
        self._from_them: list[str] | None = None
        self._holds: dict[tuple[str, str], dict[str, Any]] | None = None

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
    home = pay_word.home(store, settings)
    if not asks(email, colleague=_colleague(email, home)):
        return None
    asked = _Asked(store, settings, email, today, home)
    numbers = named(asked.email)
    ids = store.mail_naming({same_number(number): number for number, _sure, _says in numbers[:40]})
    on_bills = set(store.unpaid_invoice_ids())
    found = []
    for number, sure, says in numbers[:40]:
        line = _line(asked, number, says, [i for i in ids.get(same_number(number), []) if i != email.id], on_bills)
        if sure or line["state"] in ("bill", "done", "off", "held"):
            found.append(line)
    lines, more, head = found[:MOST_LINES], max(0, len(found) - MOST_LINES), ""
    if not found and email.category == DocumentType.VENDOR_STATEMENT:
        return None  # what it lists is checked against the mail in a box of its own (statements.py)
    if not found and not asked.colleague:
        theirs = [i for i in asked.from_them() if i in on_bills]
        rows = [(card, bill) for card in asked.cards(theirs) if not fraud.attachments_locked(card) and _brings(card)
                for bill in bills.of_one(store, settings, card, today, near=asked.near) if not bill["mark"]]
        rows.sort(key=lambda row: (row[1]["due"] or "9999", row[1]["received_at"] or ""))
        lines, more = [_said(asked, card, bill, bill["invoice"] or "An invoice with no number", None, on_bills, "") for card, bill in rows[:MOST_LINES]], max(0, len(rows) - MOST_LINES)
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
    verify = "Another email about it is held as possible payment fraud: verify by phone"
    if theirs:
        # Not marked done before done, the first received before its copies.
        card, bill = min(theirs, key=lambda pair: (pair[1]["mark"] != "", pair[0].received_at or ""))
        copies = store.closed_copies()  # closing another copy isn't doing the bill
        done = next((other["marked_at"] for one, other in theirs if other["mark"] == "done" and one.id not in copies), "")
        line = _said(asked, card, bill, number, says, on_bills, done if not bill["mark"] else "")
        if held:
            line["text"] += f". {verify}"
            line["check"] = "held"
        line["notes"] = _notes(asked, number, card, cards, several=len({_side(card) for card, _bill in [*theirs, *others]}) > 1)
        return line
    if held:
        return _blank(number, "held", "an email about it is held as possible payment fraud. Verify by phone first", held[-1].id)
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
        since = (asked.today - timedelta(days=UNREAD_DAYS)).isoformat()
        for unread in store.unread_files(asked.from_them(), since):
            if links._real_file(unread):
                return _blank(number, "look", f"not found, but CloseDesk couldn't read {unread.filename.rsplit(' › ', 1)[-1]} from their {asked.day(unread.received_at)} email. Look there first", unread.email_id)
    if before:
        card = max(before, key=lambda card: card.received_at or "")
        whose = "their" if not asked.colleague and _same_side(card, email) else f"{card.sender_name or card.sender_email}'s"
        what = "statement" if card.category == DocumentType.VENDOR_STATEMENT else "email"
        return _blank(number, "named", f"not in your mail, only named in {whose} {asked.day(card.received_at)} {what}{say}", card.id)
    return _blank(number, "none", f"not in your mail{say}", email.id)


def _said(asked: _Asked, card: EmailRecord, bill: dict[str, Any], number: str, says: tuple[str, float] | None, on_bills: set[str], copy_done: str) -> dict[str, Any]:
    """The line of an invoice that is here."""
    came = asked.day(card.received_at)
    due = _day(date.fromisoformat(bill["due"]), asked.today) if bill["due"] else ""
    parts = [f"came in {came}", f"due {due}{' (' + bill['due_note'] + ')' if bill['due_note'] else ''}" if due else "no due date read"]
    state = {"done": "done", "not_bill": "off"}.get(bill["mark"], "bill")
    hold = asked.hold(bill) if state == "bill" and card.id in on_bills else ""
    if state == "bill":
        parts.append(f"on hold ({hold})" if hold else "on your bills" if card.id in on_bills else "not on your bills")
        if bill["due_in"]:
            parts.append(bill["due_in"])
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
        elif _colleague(card, asked.home) and not several and not _brings(card) and not mail_words.asks_when_paid(card.subject, own_words(card.body_text or "")):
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
        if state in ("held", "look", "other", "off") or line["check"] == "held":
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


_DAY_WORDS = re.compile(r"\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\b|\b(?:today|tomorrow|tonight)\b|\b(?:this|next)\s+(?:week|month)\b|\b(?:january|february|march|april|june|july|august|september|october|november|december)\b", re.IGNORECASE)


def keeps_the_facts(text: str, plain: str, *sources: str) -> bool:
    """Whether a model's version of the reply says no more than it was given: every figure and day in it is in
    ``plain`` or the ``sources``, and every number of the plain one is still there."""

    def figures(part: str) -> set[str]:
        return set(re.findall(r"\d+(?:[.,]\d+)*", part.replace(",", "")))

    given = "\n".join([plain, *sources])
    days = {match.group(0).lower() for match in _DAY_WORDS.finditer(given)}
    return figures(text) <= figures(given) and figures(plain) <= figures(text) and {match.group(0).lower() for match in _DAY_WORDS.finditer(text)} <= days
