"""The vendor page: what CloseDesk knows of one vendor, from mail already read and without a model. Both views show what
``page`` gives, word for word.

Who is one vendor is told in vendors.py: a place mail comes from, never a name. The money is that of Bills to pay
(``bills.board`` of the whole mailbox, then this vendor's rows), so the two can't differ. The page says what it counted and
never that a vendor is safe: a sender's address can be forged, and a mailbox broken into.

Mail held as possible payment fraud is only counted here, with the check's own fixed words for it and a link to its email,
where the warning stands. Nothing of what it says, its sender's name and address among it, reaches the page, nor does the
subject of an email that passes such mail on. No digits of an account do either."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from types import SimpleNamespace
from typing import Any

from controller_inbox import bills, company, fraud, invoices, links, memo, month_end, on_hold, pay_accounts, senders, statements, vendors
from controller_inbox.actions import marked_fraud, received_day
from controller_inbox.classify import own_words
from controller_inbox.config import Settings
from controller_inbox.later import day_label
from controller_inbox.models import DocumentType, EmailRecord
from controller_inbox.money import fmt_money, symbol_for
from controller_inbox.patterns import when_used
from controller_inbox.store import Store, _fold, invoice_key

EARLIER = 12  # bills dealt with that are listed, and that a bill to pay is compared with
ENOUGH = 4  # so many bills before it say what is usual
MOST_WRITERS, MOST_APART, MOST_TASKS, MOST_ASKED, LAST = 5, 4, 8, 5, 3
MOST_ACCOUNTS = 30  # the latest emails read for the account they give
_VENDORS_MAIL = {DocumentType.AP_INVOICE, DocumentType.CREDIT_MEMO, DocumentType.VENDOR_STATEMENT, DocumentType.PURCHASE_ORDER}
_PASSES_HELD = {"carries_held_mail", "quotes_held_mail", "follows_held_mail"}
PASSES_HELD = "An email that passes on held mail"
CALL = "Call them on a number you already have before paying anything."
MARKED = "You marked that mail as fraud: don't pay anything because of it."  # in its place once you have
NOBODY = "No mail from this vendor is here now. It may have been deleted in Outlook, or be held as possible payment fraud."

_INDEX = memo.LRU(2)
_READ = memo.LRU(64)


@dataclass
class Index:
    """Whose each email is, for the whole mailbox. ``key_of`` has every email of a vendor, ``passed`` those of them that a
    colleague passed on; ``names`` what each vendor signs its bills with, for comparing; ``title`` the name most used."""

    heads: dict[str, SimpleNamespace] = field(default_factory=dict)
    key_of: dict[str, str] = field(default_factory=dict)
    passed: set[str] = field(default_factory=set)
    of_key: dict[str, list[SimpleNamespace]] = field(default_factory=lambda: defaultdict(list))  # the latest first
    names: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    title: dict[str, str] = field(default_factory=dict)
    lookalikes: set[str] = field(default_factory=set)  # vendors whose domain the fraud check took for a copy of another
    vendors: set[str] = field(default_factory=set)  # those that sent a bill, a statement, a credit or an order
    sent: frozenset[str] = frozenset()

    def link(self, email_id: str) -> str:
        """The vendor whose page an email's sender links to; "" for a held email, a colleague's, and mail that is no vendor's."""
        key = self.key_of.get(email_id, "")
        return key if key in self.vendors else ""

    def sender_link(self, email_id: str) -> str:
        """The same for the name an email is signed with, which isn't the vendor's when a colleague passed it on."""
        return "" if email_id in self.passed else self.link(email_id)


def index(store: Store, settings: Settings) -> Index:
    """``Index``, kept for as long as the mail stays as it is."""
    word, ours = store.bills_word()[1], company.ours(store, settings)
    return _INDEX.get_or((str(store.path), word, ours), lambda: _index(store, ours)) if word else _index(store, ours)


def _index(store: Store, ours: Collection[str]) -> Index:
    found = Index(sent=vendors.sending(store))
    heads = store.vendor_heads()
    # Of a colleague's mail only what brings a bill or a statement can be a vendor's.
    theirs = {head.id for head in heads if company.colleague(head, ours)}
    bodies = store.bodies_of([head.id for head in heads if head.id in theirs and (head.brings or head.statement)])
    said: dict[str, Counter[str]] = defaultdict(Counter)
    # A colleague's copy of held mail names who sent it: a place known only by held mail gets nothing from that.
    held_only = {vendors.of_address(email.sender_email, email.sender_name, email.reply_to, found.sent) for email in store.list_emails(held=True, limit=-1, brief=True)}
    held_only -= {vendors.of_mail(head, ours, found.sent) for head in heads if head.id not in theirs}
    for head in heads:
        if head.id in theirs:
            if head.id not in bodies:
                continue
            head.body_text = bodies[head.id]
            head.quoted = vendors.passed_on(head, ours)[0]
            found.passed.add(head.id)
        key = vendors.of_mail(head, ours, found.sent)
        if not key or head.id in theirs and (key in held_only or _PASSES_HELD & set(head.flags)):
            continue
        found.heads[head.id], found.key_of[head.id] = head, key
        found.of_key[key].append(head)
        if head.brings or head.statement or head.category in _VENDORS_MAIL:
            found.vendors.add(key)
        if head.id not in theirs and head.sender_name:
            about = head.category in _VENDORS_MAIL or head.brings
            said[key][head.sender_name] += 100 if about else 1  # the name on the bills before a person's
            if about and (name := _comparable(head.sender_name)):
                found.names[key].add(name)
    found.title = {key: names.most_common(1)[0][0] for key, names in said.items()}
    found.lookalikes = {found.key_of[one] for one in store.with_signal("lookalike_domain") if one in found.key_of and one not in found.passed}
    return found


@lru_cache(maxsize=8_192)  # every name of the mail is compared with a vendor's, each time its page is opened
def _comparable(name: str) -> str:
    """A company's name for telling whether another uses it too, however it is written: "Summit E1ectric" and one with a
    Cyrillic letter read as "Summit Electric". "" for "Billing" and other names that are nobody's."""
    read = fraud.normalize_text(name or "")
    return fraud._skeleton(vendors.plain(read)) if invoices._name(read) else ""


# Money words that pay_accounts' don't have: "for payments".
_MORE_MONEY = when_used(r"\b(?:payments|accounts|wires|deposits)\b", re.IGNORECASE)


def hide_digits(text: str) -> str:
    """A text without the digits of an account: the last four that the mail is kept with ("account ****9012", "ending
    4417"), and a long number where money is spoken of."""
    text = re.sub(r"(?i)(?:[*x•]{2,12}[ -]?|\bending(?:\s+(?:in|with))?[\s:#*]*)\d{4}(?!\d)", "••••", text or "")
    if pay_accounts._SENDING.search(text) or _MORE_MONEY.search(text):
        text = pay_accounts._LONG.sub(lambda found: found.group(0) if pay_accounts._NOT_AN_ACCOUNT.search(text[: found.start()]) else "••••", text)
    return text


def subject_of(head: SimpleNamespace) -> str:
    """An email's subject as this page may show it."""
    return PASSES_HELD if _PASSES_HELD & set(head.flags) else hide_digits(head.subject) or "(no subject)"


def links_of(store: Store, settings: Settings, email_id: str, paying: list[dict[str, Any]]) -> dict[str, str]:
    """The vendor pages an open email links to: ``sender``, from the name it is signed with, and ``vendor``, from the vendor
    read in it (of the bills it brings when they are one vendor's: ``bills.paying``)."""
    known = index(store, settings)
    keys = {bill["vendor_key"] for bill in paying}
    return {"sender": known.sender_link(email_id), "vendor": keys.pop() if len(keys) == 1 else "" if keys else known.link(email_id)}


def find(store: Store, settings: Settings, words: str, limit: int = 3) -> list[dict[str, str]]:
    """The vendors whose name or address has every word typed, those with most mail first, each with where its mail is from."""
    terms = [term for term in re.split(r"\s+", _fold(words or "")) if term]
    if len("".join(terms)) < 2:
        return []
    known, out = index(store, settings), []
    for key, heads in sorted(known.of_key.items(), key=lambda one: -len(one[1])):
        if all(term in _fold(f"{known.title.get(key, '')} {key}") for term in terms) and key in known.vendors:
            out.append({"key": key, "name": hide_digits(known.title.get(key, "")) or vendors.where(key), "where": vendors.where(key)})
            if len(out) == limit:
                break
    return out


def page(store: Store, settings: Settings, key: str, today: date) -> dict[str, Any] | None:
    """Everything the page shows; None when no mail or bill of that vendor is here. A vendor is never guessed: one whose
    mail is all held is told in the same words as one never heard of (``NOBODY``)."""
    settings = settings.model_copy()  # all of it in one time zone, whatever is chosen meanwhile (``bills._kept``)
    known = index(store, settings)
    key = vendors.settled(key, known.sent)
    board = bills.board(store, settings, today)
    every = [bill for group in board["groups"] for bill in group["bills"]]
    rows = [bill for bill in every if bill["vendor_key"] == key]
    heads = known.of_key.get(key, [])
    if not key or not (rows or heads):
        return None
    names = known.names.get(key, set()) | {name for bill in rows for said in (bill["vendor"], bill["prints"]) if (name := _comparable(said))}
    direct = [head for head in heads if head.id not in known.passed]
    others = _others(known, every, key, names)
    contested = key in known.lookalikes or any(other["same"] for other in others)
    title = bills.vendor_named(rows) or known.title.get(key, "") or next((head.quoted for head in heads if head.quoted), "")
    title, where = hide_digits(title), vendors.where(key)
    paper = key.startswith(f"{vendors.PAPER}~")
    earlier, more = _earlier(store, settings, known, key, heads, {bill["id"] for bill in rows}, today)
    days = _Days(settings, today)
    heard = _heard(known, key, heads, direct, days)
    alerts = _alerts(store, known, key, names, rows, direct, days)
    bank = _bank(store, direct, key, days)
    if not bank["tone"] and any(alert["tone"] == "stop" for alert in alerts):
        bank["text"] += " Held mail isn't compared."
    return {
        "key": key,
        "name": title or where,
        # A name that another address here uses too, or that a copied domain signs with, doesn't stand over the page.
        "heading": f"Papers that print “{title}”" if paper else where if contested or not title else title,
        "where": where if not paper else "A colleague passed them on, so who sent them isn't known.",
        "signs_as": f"Signs as “{title}”. {_contested(others, key in known.lookalikes)}" if contested and title and not paper else "",
        "heard": heard,
        "alerts": alerts,
        "owed": _owed(rows, board["groups"]),
        "apart": [{name: other[name] for name in ("key", "name", "where", "text")} for other in others[:MOST_APART]],
        "apart_more": max(0, len(others) - MOST_APART),
        "bills": [_open_bill(bill, [*rows, *earlier], key) for bill in rows if bill["group"] != "old"],
        "old": [_old_bill(bill, days) for bill in rows if bill["group"] == "old"],
        "earlier": [_old_bill(bill, days) for bill in earlier],
        "earlier_more": more,
        "two_names": _two_names(rows),
        "twice": _twice([*rows, *earlier], days),
        "statement": _statement(store, settings, known, key, heads, today, days),
        "writers": _writers(direct, days)[:MOST_WRITERS],
        "writers_more": max(0, len({head.sender_email.lower() for head in direct}) - MOST_WRITERS),
        "bank": bank,
        "answers": _answers(known, direct, key, days),
        "service": "Anyone can open an account at a billing service under any name, so this doesn't show who they are." if _service(key) else "",
        **_open_matters(store, heads, today, days),
        "last": [{"id": head.id, "subject": subject_of(head), "sender": hide_digits(head.sender_name or head.sender_email), "when": days.said(head.received_at)} for head in heads[:LAST]],
        "foot": FOOT,
    }


class _Days:
    """Days as the page says them: "Sep 14", with the year when it isn't this one."""

    def __init__(self, settings: Settings, today: date):
        self.tz, self.today = settings.tz, today

    def of(self, stamp: str) -> date:
        return received_day(stamp, self.tz, fallback=self.today)

    def said(self, stamp: str) -> str:
        return statements._short(self.of(stamp), self.today)


def _so_many(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def _service(key: str) -> bool:
    return bool(senders.billing_service(key.partition("~")[0]))


def _heard(known: Index, key: str, heads: list, direct: list, days: _Days) -> str:
    """How long they have been in the mail: what the emails are dated, which their sender can make up."""
    if not direct:
        return "No email straight from them is here: only what colleagues passed on." if heads else ""
    if len(direct) == 1:
        return f"1 email here, dated {days.said(direct[0].received_at)}. There is nothing earlier to compare it with."
    return f"{len(direct)} emails here, the first dated {days.said(direct[-1].received_at)}."


# Who else ---------------------------------------------------------------------------------------------------------


def _others(known: Index, every: list[dict[str, Any]], key: str, names: set[str]) -> list[dict[str, Any]]:
    """The others who use this vendor's name or a like one, each kept apart, with what they are owed. ``same``: an address
    that uses the very name, so neither page may stand under it; not a billing service or a paper, where that is common."""
    theirs: dict[str, list[dict[str, Any]]] = defaultdict(list)
    called: dict[str, set[str]] = defaultdict(set, {other: set(found) for other, found in known.names.items()})
    for bill in every:
        if bill["vendor_key"]:
            theirs[bill["vendor_key"]].append(bill)
            called[bill["vendor_key"]] |= {name for said in (bill["vendor"], bill["prints"]) if (name := _comparable(said))}
    out = []
    for other, found in called.items():
        if other == key:
            continue
        copied = (other in known.lookalikes or key in known.lookalikes) and _alike_domains(key, other)
        same = bool(names & found) or copied
        if not same and not any(len(min(one, two, key=len)) >= 8 and (one.startswith(two) or two.startswith(one)) for one in names for two in found):
            continue
        paper, service = other.startswith(f"{vendors.PAPER}~"), _service(other)
        open_bills = [bill for bill in theirs.get(other, []) if bills.is_owed(bill)]
        name = hide_digits(bills.vendor_named(theirs.get(other, [])) or known.title.get(other, ""))
        does = "print" if paper else "uses"
        said = f"Papers a colleague passed on {does} {'this name' if same else f'“{name}”'}" if paper else f"{vendors.where(other)} {does} {'this name' if same else f'“{name}”'} too"
        if service:
            said = f"“{name}”, {vendors.where(other)}"
        sums = " + ".join(bills.totals(open_bills))
        owed = f": {_so_many(len(open_bills), 'bill')} to pay{f', {sums}' if sums else ''}" if open_bills else ": no bill to pay"
        out.append({"key": other, "name": name or vendors.where(other), "where": vendors.where(other), "text": f"{said[0].upper() if paper else said[0]}{said[1:]}{owed}",
                    "same": same and not paper and not service and not _service(key) and not key.startswith(f"{vendors.PAPER}~"), "owed": len(open_bills)})
    return sorted(out, key=lambda other: (not other["same"], -other["owed"], other["key"]))


def _alike_domains(key: str, other: str) -> bool:
    if "~" in key or "~" in other:
        return False
    return fraud.passes_for(key.rpartition("@")[2], other.rpartition("@")[2])


def _contested(others: list[dict[str, Any]], copied: bool) -> str:
    same = [other["where"] for other in others if other["same"]]
    if not same:
        return "The fraud check found that this address looks like another one here. Check who they are before paying." if copied else ""
    return f"{'Another address' if len(same) == 1 else 'Other addresses'} here {'uses' if len(same) == 1 else 'use'} that name: {', '.join(same[:3])}. CloseDesk can't tell whose it is, and has added nothing together."


# Warnings ---------------------------------------------------------------------------------------------------------


def _alerts(store: Store, known: Index, key: str, names: set[str], rows: list[dict[str, Any]], direct: list, days: _Days) -> list[dict[str, Any]]:
    numbers = {invoice_key(bill["invoice"]) for bill in rows if bill["invoice"] and not links.one_senders(bill["invoice"])}
    held = []
    for email, looks_like in _held(store):
        theirs = vendors.of_address(email.sender_email, email.sender_name, email.reply_to, known.sent) == key
        if theirs or any(detail.endswith(f" looks like {key}") for detail in looks_like) or _comparable(email.sender_name) in names - {""} or numbers & {invoice_key(number) for number in email.extracted.invoice_numbers if number}:
            held.append(email)
    out = []
    if held:
        reasons = [reason for email in held[:3] for reason in fraud.hold_reasons(email, store.fraud_check(email.id), limit=1)]
        out.append({
            "tone": "stop",
            "text": f"{_so_many(len(held), 'email')} held as possible payment fraud {'uses' if len(held) == 1 else 'use'} this vendor's name, an address that is or copies theirs, or an invoice number of theirs. {MARKED if fraud.all_marked(store, held) else CALL}",
            "why": list(dict.fromkeys(reason for reason in reasons if reason in _FIXED_WORDS)),
            "mail": [{"id": email.id, "label": "Open the fraud check" if len(held) == 1 else f"Open fraud check {at}"} for at, email in enumerate(held[:3], 1)],
        })
    warned = [head for head in direct if fraud.CAUTION_FLAGS & set(head.flags)]
    if warned:
        reasons = [reason for head in warned[:3] for reason in fraud.hold_reasons(head, store.fraud_check(head.id), limit=1)]
        out.append({
            "tone": "check",
            "text": f"Check before paying: {_so_many(len(warned), 'email')} of theirs {'has' if len(warned) == 1 else 'have'} a warning.",
            "why": list(dict.fromkeys(reason for reason in reasons if reason in _FIXED_WORDS)),
            "mail": [{"id": head.id, "label": f"Open the one of {days.said(head.received_at)}"} for head in warned[:3]],
        })
    return out


def _held(store: Store) -> list[tuple[EmailRecord, list[str]]]:
    """The held emails, without their texts, each with what the fraud check says of an address made to pass for another
    one's. Kept for as long as the mail stays as it is: read only what the mail itself says of them, no task or mark."""
    def read() -> list[tuple[EmailRecord, list[str]]]:
        return [(email, [signal["detail"] for signal in (store.fraud_check(email.id) or {}).get("signals", []) if signal["key"] == "lookalike_domain"])
                for email in store.list_emails(held=True, limit=-1, brief=True)]

    mail = store.bills_word()[1]
    return _READ.get_or((str(store.path), mail, "held"), read) if mail else read()


# What the fraud check says of a signal in its own words, never the email's.
_FIXED_WORDS = {*fraud.LABELS.values(), "You marked it as fraud", fraud.TAUGHT_HOLD}


# The second wins for an email that has both.
_ACCOUNT_SIGNALS = (("account_unseen", "asks to pay an account that no earlier email had"), ("account_changed", "gives another account to pay than those before it"))


def _bank(store: Store, direct: list, key: str, days: _Days) -> dict[str, str]:
    """Whether the account they ask to be paid to ever changed, without a digit of it."""
    word = store.bills_word()[1]
    ids = [head.id for head in direct if not _PASSES_HELD & set(head.flags)]
    # What the fraud check found, which also knows the accounts given before this mail and the bills that gave none.
    found = {email_id: said for signal, said in _ACCOUNT_SIGNALS for email_id in store.with_signal(signal)}
    if last := next((head for head in direct if head.id in found and head.id in ids), None):
        return {"text": f"An email dated {days.said(last.received_at)} {found[last.id]}. {MARKED if marked_fraud(last.flags) else CALL}", "id": last.id, "tone": "check"}
    count, other, email_id = _READ.get_or((str(store.path), word, key, "bank"), lambda: _accounts(store, ids)) if word else _accounts(store, ids)
    if other:
        said = MARKED if (one := store.get_email(email_id)) is not None and marked_fraud(one.flags) else CALL
        return {"text": f"An email dated {days.said(other)} gives another account to pay than those before it. {said}", "id": email_id, "tone": "check"}
    if not count:
        return {"text": "None of their emails gives an account to pay, so a change would not show here.", "id": "", "tone": ""}
    if count == 1:
        return {"text": "1 email gives an account to pay: there is nothing to compare it with.", "id": "", "tone": ""}
    return {"text": f"{count} emails give an account to pay, and CloseDesk saw no change (it compares only the last digits).", "id": "", "tone": ""}


def _accounts(store: Store, ids: list[str]) -> tuple[int, str, str]:
    """How many of the latest emails give an account to pay, and when the last one came that gave another than all before
    it, and which that is."""
    ids = store.naming_accounts(ids)[:MOST_ACCOUNTS]
    emails = store.get_emails(ids)
    seen: set[str] = set()
    count, changed, which = 0, "", ""
    for email in sorted(emails.values(), key=lambda email: email.received_at or ""):
        now = {last4 for one in pay_accounts.given(email, own_words(email.body_text or "")) for last4 in one}
        if not now:
            continue
        if seen and not now & seen:
            changed, which = email.received_at, email.id
        seen |= now
        count += 1
    return count, changed, which


def _answers(known: Index, direct: list, key: str, days: _Days) -> dict[str, str]:
    """Where answers to their mail go, when that is somebody else's address."""
    if _service(key):
        return {"text": "", "id": ""}  # said beside the service's name
    elsewhere = [head for head in direct if head.reply_to and (to := vendors.of_address(head.reply_to, "", "", known.sent)) and to != key]
    if not elsewhere:
        return {"text": "", "id": ""}
    last = elsewhere[0]
    to = vendors.where(vendors.of_address(last.reply_to, "", "", known.sent))
    return {"text": f"Answers to {_so_many(len(elsewhere), 'email')} of theirs go to {to}, not to where they write from. The last is dated {days.said(last.received_at)}.", "id": last.id}


def _writers(direct: list, days: _Days) -> list[dict[str, str]]:
    by: dict[str, list] = defaultdict(list)
    for head in direct:
        by[head.sender_email.lower()].append(head)
    out = []
    for address, heads in sorted(by.items(), key=lambda one: -len(one[1])):
        first, last = days.said(heads[-1].received_at), days.said(heads[0].received_at)
        out.append({"address": address, "name": hide_digits(heads[0].sender_name or ""),
                    "text": f"{_so_many(len(heads), 'email')}, dated {first}" + (f" to {last}" if last != first else "")})
    return out


# Money ------------------------------------------------------------------------------------------------------------


def _owed(rows: list[dict[str, Any]], groups: list[dict[str, Any]]) -> dict[str, Any]:
    owed = [bill for bill in rows if bills.is_owed(bill)]
    held = [bill for bill in rows if bill["group"] == "hold" and bill["counted"]]
    old = [bill for bill in rows if bill["group"] == "old" and bill["counted"]]
    unread = sum(1 for bill in owed if bill["amount"] is None)
    passed = [bill for bill in owed if bill["via"]] if any(not bill["via"] for bill in rows) else []
    said = " + ".join(bills.totals(owed))
    line = f"{said or 'No amount read'} to pay in {_so_many(len(owed), 'bill')}, as Bills to pay has it." if owed else "Bills to pay counts nothing as owed to them now."
    more = []
    if unread and said:
        more.append(f"No amount was read on {_so_many(unread, 'bill')} of these: open {'it' if unread == 1 else 'them'}.")
    if held:
        sums = " + ".join(bills.totals(held))
        blank = sum(1 for bill in held if bill["amount"] is None)
        more.append(f"{'Another ' if owed else ''}{sums or 'No amount read'} on hold in {_so_many(len(held), 'bill')}, not in this sum."
                    + (f" No amount was read on {blank} of them." if sums and blank else ""))
    if old:
        more.append(f"{_so_many(len(old), 'bill')} due more than {bills.OLD_DAYS} days ago{f', {sums}' if (sums := ' + '.join(bills.totals(old))) else ''}: most likely paid, so not in this sum.")
    if passed:
        more.append(f"{' + '.join(bills.totals(passed)) or 'No amount read'} of it, in {_so_many(len(passed), 'bill')}, was passed on by a colleague: CloseDesk can't check who sent {'it' if len(passed) == 1 else 'them'}.")
    weeks = []
    for group in groups:
        theirs = [bill for bill in owed if bill["group"] == group["key"]]
        if theirs:
            weeks.append({"label": "Due after next week" if group["key"] == "after" else group["label"], "total": " + ".join(bills.totals(theirs)) or "No amount read", "late": group["key"] == "overdue"})
    return {"line": line, "more": more, "weeks": weeks}


def _named(bill: dict[str, Any]) -> str:
    named = " · ".join(part for part in (bill["pay_app"], bill["invoice"]) if part) or "No number"
    return f"{named}, billed to {bill['billed_to']}" if bill.get("billed_to", "") else named


def _open_bill(bill: dict[str, Any], every: list[dict[str, Any]], key: str) -> dict[str, Any]:
    """A bill to pay or on hold, with what is to know of it."""
    facts = [odd] if (odd := _odd(bill, every)) else []
    if bill["warned"]:
        facts.append(bills.WARNED)
    counted = bill["copy_of"]
    if counted and counted["vendor_key"] != key:
        at = vendors.where(counted["vendor_key"]) if counted["vendor_key"] else counted["vendor"]
        facts.append(f"Another copy of it came first and is counted under {at}. Check which is real before paying either.")
    elif bill["note"]:
        facts.append(bill["note"])
    if bill["caution"]:
        facts.append("Its email has a warning: check it by phone first")
    if bill["hold"]:
        who = bill["hold"]["who"] if bill["hold"]["by"] == "mail" else "You"
        words = f": “{hide_digits(bill['hold']['words']).rstrip('.')}”" if bill["hold"]["words"] else ""
        facts.append(f"On hold. {who}, {bill['hold']['day_label']}{words}")
    if bill["credit"]:
        facts.append(hide_digits(bill["credit"]["line"]))
    return {
        "id": bill["id"], "number": _named(bill), "amount": bill["amount_label"] or "No amount read", "due": bill["due_label"] or "No due date", "due_in": bill["due_in"],
        "late": bill["group"] == "overdue", "counted": bill["counted"] and bill["group"] != "hold", "hold": bill["group"] == "hold",
        "via": f"passed on, {bill['via']}" if bill["via"] else "", "facts": [f"{fact.rstrip('.')}." for fact in facts],
    }


def _odd(bill: dict[str, Any], every: list[dict[str, Any]]) -> str:
    """What is out of the ordinary about a bill's amount, as figures alone: "The 8 bills before it were $1,150.00 to
    $1,310.00." Nothing when it is in that range, which is what a careful fraudster aims for, or when few came before."""
    if bill["amount"] is None or bill["pay_app"] or bill["via"] or not bill["counted"]:
        return ""
    before: dict[Any, float] = {}
    for other in sorted(every, key=lambda other: other["received_at"] or "", reverse=True):
        if ((other["received_at"] or "") < (bill["received_at"] or "") and other["amount"] and other["amount"] > 0 and other["currency"] == bill["currency"]
                and vendors.plain(other["prints"]) == vendors.plain(bill["prints"]) and not invoices.other_customer(other.get("billed_to", ""), bill.get("billed_to", "")) and not (other["pay_app"] or other["via"] or other["caution"] or other["replaced"])
                and other["mark"] != "not_bill" and other["copy_of"] is None and invoice_key(other["invoice"]) != (invoice_key(bill["invoice"]) or "-")):
            before.setdefault((invoice_key(other["invoice"]) or other["id"], other["amount"]), other["amount"])
    amounts = list(before.values())[:EARLIER]
    if len(amounts) < ENOUGH:
        return ""
    low, high, amount = min(amounts), max(amounts), bill["amount"]
    if not (amount > high * 1.25 and amount > high + 100 or amount < low * 0.75 and amount < low - 100):
        return ""
    symbol = symbol_for(bill["currency"])
    were = f"all {fmt_money(low, symbol=symbol)}" if low == high else f"{fmt_money(low, symbol=symbol)} to {fmt_money(high, symbol=symbol)}"
    return f"The {len(amounts)} bills before it were {were}"


def _earlier(store: Store, settings: Settings, known: Index, key: str, heads: list, open_ids: set[str], today: date) -> tuple[list[dict[str, Any]], int]:
    """Their bills dealt with already, the latest first: those of emails marked done, and those marked off one by one."""
    apart = [bill for bill in bills.taken_off(store, settings, today) if bill["vendor_key"] == key]
    ids = [head.id for head in heads if head.brings and head.id not in open_ids and head.id not in {bill["id"] for bill in apart}]
    done = store.done_ids() if ids else set()
    ids = [one for one in ids if one in done]
    emails, near, out = store.get_emails(ids[:EARLIER]), bills.held_near(store) if ids else None, []
    for email_id in ids[:EARLIER]:
        if email_id in emails:
            out += [bill for bill in bills.of_one(store, settings, emails[email_id], today, near=near) if bill["vendor_key"] == key]
    found = sorted([*out, *apart], key=lambda bill: bill["received_at"] or "", reverse=True)
    return found[:EARLIER], max(0, len(ids) - EARLIER) + max(0, len(found) - EARLIER)


def _old_bill(bill: dict[str, Any], days: _Days) -> dict[str, Any]:
    state = {"done": "Done", "not_bill": "Not a bill"}.get(bill["mark"], bill["due_in"] or "Came long ago")
    return {"id": bill["id"], "number": _named(bill), "amount": bill["amount_label"] or "No amount read", "came": days.said(bill["received_at"]), "state": state}


def _twice(rows: list[dict[str, Any]], days: _Days) -> list[dict[str, Any]]:
    """The invoice numbers that came in more than one email."""
    by: dict[str, list[dict[str, dict[str, Any]]]] = defaultdict(list)
    for bill in rows:
        if bill["invoice"] and bill["mark"] != "not_bill":
            # Two customers may have the same number: that is no bill come twice.
            groups = by[invoice_key(bill["invoice"])]
            same = next((group for group in groups if not any(invoices.other_customer(bill.get("billed_to", ""), one.get("billed_to", "")) for one in group.values())), None)
            if same is None:
                groups.append(same := {})
            same.setdefault(bill["id"], bill)
    out = []
    for same in (group for groups in by.values() for group in groups):
        if len(same) > 1:
            came = sorted(same.values(), key=lambda bill: bill["received_at"] or "")
            amounts = {bill["amount_label"] for bill in came}
            each = " and ".join(days.said(bill["received_at"]) for bill in came) if len(amounts) == 1 else " and ".join(f"{days.said(bill['received_at'])} for {bill['amount_label'] or 'an amount not read'}" for bill in came)
            what = f", each for {came[0]['amount_label']}" if len(amounts) == 1 and came[0]["amount_label"] else ""
            out.append({"text": f"{came[0]['invoice']} came {'twice' if len(came) == 2 else f'{len(came)} times'}: {each}{what}.", "id": came[-1]["id"]})
    return out[:5]


def _two_names(rows: list[dict[str, Any]]) -> str:
    """The sum for each company, when one address sends the bills of several."""
    by: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for bill in rows:
        if bills.is_owed(bill):
            by[vendors.plain(bill["prints"]) if _a_company(bill) else ""].append(bill)
    nameless = by.pop("", [])
    if len(by) < 2:
        return ""
    each = [f"{theirs[0]['prints']} {' + '.join(bills.totals(theirs)) or 'no amount read'}" for theirs in list(by.values())[:4]]
    more = f", and {len(by) - 4} more" if len(by) > 4 else ""
    rest = f", and {' + '.join(bills.totals(nameless)) or 'no amount read'} on bills with no company name" if nameless else ""
    return f"{len(by)} names on these bills: {', '.join(each)}{more}{rest}."


def _a_company(bill: dict[str, Any]) -> bool:
    """Whether the name a bill goes by is a company's: one it prints, one that ends as a company's does, or that of the
    domain it came from. A person who emails a bill is no second company."""
    return bool(bill["who"] or invoices._COMPANY.search(bill["prints"]) or invoices.goes_with(bill["prints"], fraud.domain_of(bill["vendor_email"])))


# Their statement, and what is open ----------------------------------------------------------------------------------


def _statement(store: Store, settings: Settings, known: Index, key: str, heads: list, today: date, days: _Days) -> dict[str, Any] | None:
    """Their last statement against the bills in the mail (statements.py)."""
    last = next((head for head in heads if head.statement), None)
    if last is None:
        return None
    word, mail = store.bills_word()
    looked_up = statements._Mail(store, settings)

    def check() -> dict[str, Any] | None:
        email = store.get_email(last.id)
        return statements.check(store, settings, email, today, mail=looked_up, bills_too=False) if email else None

    # Nothing below says the words beside an invoice, so what was marked done since leaves it as it is (month_end.py).
    goes_by = (last.id, month_end.check_goes_by(store, settings, today, mail, looked_up), "statement") if word else ()
    found = month_end.kept(store, _READ, goes_by, word, check)
    if found is None:
        return None
    out = {"id": last.id, "came": days.said(last.received_at), "text": found["why"], "facts": []}
    if found["why"]:
        return out
    # "Here, same amount" is said of an invoice from anyone: one that isn't from them settles nothing.
    strange = [row for row in found["rows"] if row["email_id"] and row["state"] == statements.SAME and known.key_of.get(row["email_id"]) != key
               and not _also_from_them(store, settings, known, key, row, today)]
    had = [row["number"] for row in found["rows"] if row["state"] == statements.HAVE]  # not in the mail: your word for it
    agree, facts = found["agree"] - len(strange) - len(had), []
    for state, said in ((statements.MISSING, "not in your mail"), (statements.NAMED, "in an email here, but with no invoice file to check")):
        if rows := [f"{row['number']} ({row['amount_label']})" for row in found["rows"] if row["state"] == state]:
            facts.append(f"{len(rows)} {said}: {_listed(rows)}.")
    different = [f"{row['number']} is {row['amount_label']} there and {row['theirs']} on the bill" for row in found["rows"] if row["state"] == statements.OTHER]
    if different:
        facts.append(f"{_listed(different)}.")
    if strange:
        facts.append(f"{len(strange)} found only in an email that isn't from them: {_listed([row['number'] for row in strange])}. Check who sent {'it' if len(strange) == 1 else 'them'}.")
    if had:
        facts.append(f"{len(had)} you said you have: {_listed(had)}.")
    if found["to_look_at"]:
        facts.append(f"{found['to_look_at']} to look at yourself.")
    if found["before"]:
        facts.append(f"{found['before']} from before the mail here begins.")
    return {**out, "text": f"{found['head']} {agree} agree{'s' if agree == 1 else ''} with the bills in your mail.", "facts": facts}


def _also_from_them(store: Store, settings: Settings, known: Index, key: str, row: dict[str, Any], today: date) -> bool:
    """Whether they sent an invoice of this number and amount themselves too: the statement check names the one that
    came first, which may be somebody else's copy."""
    theirs = [one for one in store.find_duplicate_invoices(row["number"], row["email_id"]) if known.key_of.get(one) == key]
    return any(invoice_key(one.number) == invoice_key(row["number"]) and one.amount_text == row["amount_label"]
               for email in store.get_emails(theirs).values() for one in bills.of_email(store, settings, email, today))


def _listed(items: list[str], most: int = 5) -> str:
    return ", ".join(items[:most]) + (f" and {len(items) - most} more" if len(items) > most else "")


def _open_matters(store: Store, heads: list, today: date, days: _Days) -> dict[str, Any]:
    by_id = {head.id: head for head in heads}
    tasks = []
    open_tasks = store.open_tasks_of(list(by_id))
    copies = on_hold.copy_tasks(store)  # the same bill entered twice is told apart, as in Tasks
    for task in open_tasks[:MOST_TASKS]:
        held = _PASSES_HELD & set(by_id[task["email_id"]].flags)
        try:
            due = date.fromisoformat(task["due_date"] or "")
        except ValueError:
            due = None
        tasks.append({"id": task["email_id"], "title": "A task on an email that passes on held mail" if held else hide_digits(on_hold.copy_title(task["title"]) if task["id"] in copies else task["title"]),
                      "due": f"due {day_label(due, today)}" if due else "", "late": bool(due and due < today)})
    done = store.done_ids()
    asked = [head for head in heads if head.id not in done and (head.category == DocumentType.REPLY_NEEDED or "asks_you" in head.flags)]
    return {
        "tasks": tasks,
        "tasks_more": max(0, len(open_tasks) - MOST_TASKS),
        "asked": [{"id": head.id, "subject": subject_of(head), "when": days.said(head.received_at)} for head in asked[:MOST_ASKED]],
        "asked_more": max(0, len(asked) - MOST_ASKED),
    }


FOOT = ("CloseDesk can't see what has been paid, nor whether you have answered. It knows only the mail it has read. A sender's address can be faked, "
        "so pay to the bank details in your own books.")
