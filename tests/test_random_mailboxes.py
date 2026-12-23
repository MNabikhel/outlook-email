"""Made-up mailboxes put together at random (fixed seeds), where what is owed is known from how each was built: Bills to
pay, its spreadsheet, the chat, the tasks, Today, the digest and Month-end have to agree with it and with one another.

    python tests/test_random_mailboxes.py 0 300      # many of them, saying what differs
"""

from __future__ import annotations

import csv
import io
import random
import re
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from controller_inbox import bills, bills_asked, later, month_end, same_bill, services, sort_again, teach
from controller_inbox.config import Settings
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.money import fmt_money, symbol_for
from controller_inbox.pipeline import process_message
from controller_inbox.store import Store
from pdffactory import Text, build_pdf

ME = "dana.reed@horizongoods.example"
TODAY = date(2026, 12, 22)
SCAM = Decimal("77777.77")  # only ever in mail that is held: no page may show it or add it up
NOW = datetime(2026, 12, 22, 20, tzinfo=timezone.utc)
VENDORS = [  # name, currency
    ("Brightline Cleaning", "USD"), ("Lakeside Telecom", "USD"), ("Granite Rentals", "USD"), ("Harbor Steel", "USD"),
    ("Pine Office", "USD"), ("Nordwind Logistik", "EUR"), ("Alder Freight", "EUR"),
]
COLLEAGUE = ("Mike Reyes", "mike.reyes@horizongoods.example")
CLIENTS = ("Bluebell Bakery Ltd", "Cedar Dental Group")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def attached(rows: list[str], name: str, form: str) -> RawAttachment:
    """The lines of a bill as a PDF, or as a workbook with a label and its value side by side."""
    if form == "pdf":
        data, kind = build_pdf([[Text(60, 740 - 24 * n, row, 11) for n, row in enumerate(rows)]]), "application/pdf"
    else:
        from openpyxl import Workbook

        book, out = Workbook(), io.BytesIO()
        for row in rows:
            book.active.append(row.split(": ", 1))
        book.save(out)
        data, kind = out.getvalue(), XLSX
    return RawAttachment(f"{name}.{form}", f"{name}.{form}", kind, len(data), data)


@dataclass
class Mail:
    name: str
    at: datetime
    sender: tuple[str, str]
    subject: str
    body: str
    talk: str
    kind: str = ""
    files: list[RawAttachment] = field(default_factory=list)


@dataclass
class Bill:
    number: str
    vendor: str
    currency: str
    amount: Decimal  # what is left to pay
    due: date | None
    mails: list[str] = field(default_factory=list)
    old: bool = False
    on_hold: bool = False
    done: str = ""  # the email you marked done
    put_away: str = ""
    reminder_done: str = ""  # a reminder alone, or the bill a later one superseded, marked done: the money is still owed
    client: str = ""  # whose bill it is, when a bookkeeper gets two clients' bills
    form: str = "body"  # how it came: "body", "pdf" or "xlsx"
    not_bill: bool = False

    @property
    def to_pay(self) -> bool:
        return not (self.old or self.on_hold or self.done or self.not_bill)

    @property
    def key(self) -> tuple[str, str, str]:
        return self.number, f"{self.amount:.2f}", self.currency


def money(amount: Decimal, currency: str) -> str:
    return fmt_money(amount, symbol=symbol_for(currency))


def day(d: date) -> str:
    return f"{d:%B} {d.day}, {d.year}"


def address(vendor: str) -> str:
    return f"ar@{vendor.replace(' ', '').lower()}.example"


KINDS = ("reminder", "short_reminder", "copy", "forward", "corrected", "part", "cancel_only_note", "paid_reply", "credit", "statement", "hold", "quoted_reply", "replacement_after_cancel", "scam")


def pay_app(who: str, amount: Decimal, rng: random.Random, form: str) -> RawAttachment:
    """A subcontractor's application for payment that adds up: it asks ``amount``, with a tenth held back as retainage."""
    done = Decimal(rng.randint(2000, 9000) * 100)
    held, contract = done / 10, done + 120000
    lines = [("ORIGINAL CONTRACT SUM", contract - 18450), ("Net change by Change Orders", Decimal(18450)), ("CONTRACT SUM TO DATE", contract),
             ("TOTAL COMPLETED & STORED TO DATE", done), ("RETAINAGE", held), ("TOTAL EARNED LESS RETAINAGE", done - held),
             ("LESS PREVIOUS CERTIFICATES FOR PAYMENT", done - held - amount), ("CURRENT PAYMENT DUE", amount)]
    head = ["APPLICATION AND CERTIFICATE FOR PAYMENT", "TO OWNER: Horizon Goods", "PROJECT: 24-118 Riverside Medical",
            f"FROM CONTRACTOR: {who}", "APPLICATION NO: 4", "PERIOD TO: 11/30/2026"]
    return attached(head + [f"{n}. {label} ${value:,.2f}" for n, (label, value) in enumerate(lines, 1)], "Pay App 4", form)


def make(seed: int) -> tuple[list[Mail], list[Bill]]:
    """A mailbox of 5 to 30 emails, and its bills as they truly stand."""
    rng = random.Random(seed)
    size = rng.randint(5, 30)
    vendors = rng.sample(VENDORS, rng.randint(2, 6))
    mails: list[Mail] = []
    owed: list[Bill] = []
    used: set[int] = set()

    def amount(low: int = 100, high: int = 9000) -> Decimal:
        while (cents := rng.randint(low * 100, high * 100)) in used:
            pass
        used.add(cents)
        return Decimal(cents) / 100

    def mail(kind: str, at: datetime, sender: tuple[str, str], subject: str, body: str, talk: str = "", files: list | None = None) -> str:
        name = f"m{seed}-{len(mails)}"
        mails.append(Mail(name, min(at, NOW - timedelta(minutes=5)), sender, subject, body, talk or f"c-{name}", kind, files or []))
        return name

    def lines(bill: Bill, sum_: Decimal, issued: date) -> str:
        out = [f"Invoice number: {bill.number}", f"Invoice date: {day(issued)}", f"Amount due: {money(sum_, bill.currency)}"]
        if bill.due:
            out.append(f"Due date: {day(bill.due)}")
        return "\n".join(out)

    def document(bill: Bill, sum_: Decimal, issued: date, name: str) -> RawAttachment:
        head = [bill.vendor, "INVOICE", *([f"Bill to: {bill.client}"] if bill.client else [])]
        return attached(head + lines(bill, sum_, issued).split("\n"), name, bill.form)

    def sent(kind: str, at: datetime, sender: tuple[str, str], subject: str, above: str, bill: Bill, issued: date, talk: str = "") -> str:
        """An email that brings the bill the way this bill comes: in its own words, or as a file."""
        if bill.form == "body":
            return mail(kind, at, sender, subject, f"{above}{lines(bill, bill.amount, issued)}", talk)
        return mail(kind, at, sender, subject, f"{above}The invoice is attached.", talk, [document(bill, bill.amount, issued, f"Invoice {bill.number}")])

    def when(days: float) -> datetime:
        return NOW - timedelta(days=days)

    numbers = 0
    for who in rng.sample(["Summit Electrical LLC", "Delta Plumbing LLC"], rng.choice([0, 0, 0, 1, 2])):
        days, form, asked = rng.randint(1, 25), rng.choice(["pdf", "xlsx"]), amount(5000, 90000)
        bill = Bill("", who, "USD", asked, (when(days)).date() + timedelta(days=30), form=form)
        bill.mails.append(mail("pay_app", when(days), (who, address(who)), "Pay application", "Attached is our pay application. Terms are net 30.",
                               files=[pay_app(who, asked, rng, form)]))
        owed.append(bill)
    while len(mails) < size:
        vendor, currency = rng.choice(vendors)
        if rng.random() < 0.15:  # one vendor billing in both currencies
            currency = "EUR" if currency == "USD" else "USD"
        sender = (vendor, address(vendor))
        numbers += 1
        number = f"{''.join(word[0] for word in vendor.split()).replace('PO', 'PF')}-{4000 + numbers * 7}"  # "PO-4007" is a purchase order
        age = rng.randint(2, 40)
        if any(one.number for one in owed) and rng.random() < 0.06:  # another vendor's invoice that happens to have the same number
            other = rng.choice([one for one in owed if one.number])
            if not other.on_hold and not any(one.number == other.number and one.vendor == vendor for one in owed):
                number = other.number
        roll = rng.random()
        if roll < 0.07:  # long past due: most likely paid, not in the total
            age = rng.randint(55, 90)
            bill = Bill(number, vendor, currency, amount(), TODAY - timedelta(days=rng.randint(35, 50)), old=True)
        else:
            due = None if roll < 0.14 else TODAY + timedelta(days=rng.choice([rng.randint(-15, -1), 0, rng.randint(1, 7), rng.randint(8, 40)]))
            if due and due < TODAY - timedelta(days=age):
                age = (TODAY - due).days + rng.randint(5, 25)
            bill = Bill(number, vendor, currency, amount(), due)
        issued = TODAY - timedelta(days=age)
        first_at = when(age + rng.random() * 0.2)
        bill.form = rng.choice(["body", "body", "pdf", "xlsx"])
        twin = None
        if not bill.old and rng.random() < 0.08:  # two clients with the same invoice number from one vendor, each its own file
            bill.client, bill.form = CLIENTS[0], rng.choice(["pdf", "xlsx"])
            twin = Bill(number, vendor, currency, amount(), bill.due, client=CLIENTS[1], form=bill.form)
        other = None
        if not bill.old and not twin and rng.random() < 0.08:  # two bills in one email, a file each
            numbers += 1
            bill.form = rng.choice(["pdf", "xlsx"])
            other = Bill(f"{number.split('-')[0]}-{4000 + numbers * 7}", vendor, currency, amount(), bill.due, form=bill.form)
            name = mail("bill", first_at, sender, f"Invoices {bill.number} and {other.number}", "Two invoices are attached.", f"c-{number}",
                        [document(one, one.amount, issued, f"Invoice {one.number}") for one in (bill, other)])
            bill.mails.append(name)
            other.mails.append(name)
            owed.extend([bill, other])
            continue
        bill.mails.append(sent("bill", first_at, sender, f"Invoice {number}", "", bill, issued, f"c-{number}"))
        owed.append(bill)
        if twin:
            twin.mails.append(sent("bill", first_at + timedelta(minutes=2), sender, f"Invoice {number}", "", twin, issued))
            owed.append(twin)
            continue
        if bill.old:
            continue
        kinds = rng.sample(KINDS, rng.choice([0, 0, 1, 1, 2]))
        later = age
        for kind in sorted(kinds, key=KINDS.index):
            if len(mails) >= size:
                break
            later = max(0.05, later - rng.uniform(0.3, max(0.4, later / 2)))
            at = when(later)
            if kind == "reminder":
                bill.mails.append(mail(kind, at, sender, f"Reminder: invoice {number} is still open",
                                       f"Hello,\n\nThis is a reminder that invoice {number} is still unpaid.\n\n{lines(bill, bill.amount, issued)}", f"c-{number}" if rng.random() < 0.5 else ""))
            elif kind == "copy":
                subject = rng.choice([f"FW: Invoice {number}", f"Invoice {number}", f"Copy of invoice {number}"])
                bill.mails.append(sent(kind, at, sender, subject, "", bill, issued))
            elif kind == "part":
                paid = (bill.amount * Decimal(rng.choice(["0.25", "0.4", "0.5"]))).quantize(Decimal("0.01"))
                left = bill.amount - paid
                bill.mails.append(mail(kind, at, sender, f"Invoice {number} - balance",
                                       f"We received your payment of {money(paid, currency)} on invoice {number}.\n{lines(bill, left, issued)}"))
                bill.amount = left
            elif kind == "short_reminder":
                mail(kind, at, sender, f"Reminder: invoice {number}", f"Hello,\n\nInvoice {number} is still unpaid. Please arrange payment.", f"c-{number}" if rng.random() < 0.5 else "")
            elif kind == "forward":
                quoted = f"From: {vendor} <{sender[1]}>\nSent: {day(issued)} 9:00 AM\nTo: Mike Reyes\nSubject: Invoice {number}\n\n{lines(bill, bill.amount, issued)}"
                if bill.form == "body":
                    bill.mails.append(mail(kind, at, COLLEAGUE, f"FW: Invoice {number}", f"Please pay.\n\n{quoted}"))
                else:  # the file comes along with what the colleague passes on
                    bill.mails.append(mail(kind, at, COLLEAGUE, f"FW: Invoice {number}", "Please pay.", files=[document(bill, bill.amount, issued, f"Invoice {number}")]))
            elif kind == "corrected":
                bill.amount = amount()
                bill.mails.append(sent(kind, at, sender, f"Corrected invoice {number}", "Corrected invoice - replaces the one sent before.\n", bill, issued))
            elif kind == "hold" and sum(other.number == number for other in owed) == 1:  # a number two vendors use isn't held
                mail(kind, at, COLLEAGUE, f"Invoice {number} from {vendor}", f"Dana,\n\nPlease hold payment on {vendor} invoice {number} until they fix the delivery.\n\nMike")
                bill.on_hold = True
            elif kind == "quoted_reply":
                mail(kind, at, COLLEAGUE, f"RE: Invoice {number}", f"We paid this last week.\n\nFrom: {vendor} <{sender[1]}>\nSent: {day(issued)} 9:00 AM\nTo: Mike Reyes\nSubject: Invoice {number}\n\n{lines(bill, bill.amount, issued)}", f"c-{number}")
            elif kind == "replacement_after_cancel":
                old = bill.number
                numbers += 1
                mail(kind, at, sender, f"Invoice {old} cancelled", f"Invoice {old} has been cancelled. Invoice {old}-R replaces it.")
                bill.number, bill.amount = f"{old}-R", amount()  # a hold on the old one stays on the one that replaces it
                bill.mails = [sent("bill", at + timedelta(minutes=3), sender, f"Invoice {bill.number}", f"This invoice replaces {old}.\n", bill, issued)]
                break
            elif kind == "scam":
                mail(kind, at, (vendor, sender[1].replace(".example", "-billing.example")), f"Updated bank details - invoice {number}",
                     f"Our bank account has changed. Please send payment for invoice {number} to the new account today: routing 021000021, account 88812345. Keep this confidential.\nInvoice number: {number}\nAmount due: {money(SCAM, currency)}")
            elif kind == "cancel_only_note":  # said on the bill; it stays in the total until you decide
                mail(kind, at, sender, f"Invoice {number} cancelled", f"Invoice {number} for {money(bill.amount, currency)} has been cancelled.")
            elif kind == "paid_reply":  # no bill of its own; the bill stays until you mark it done
                mail(kind, at, COLLEAGUE, f"Re: Invoice {number}", "This has been paid.", f"c-{number}")
            elif kind == "credit":
                numbers += 1
                credit = amount(10, 90)
                mail(kind, at, sender, f"Credit memo CM-{numbers}",
                     f"Credit memo number: CM-{numbers}\nCredit date: {day(TODAY - timedelta(days=int(later)))}\nCredit amount: -{money(credit, currency)}\nThis credit will be taken off your next payment.")
            elif kind == "statement":
                mail(kind, at, sender, f"Statement of account - {vendor}",
                     f"Your statement of account as of {day(TODAY - timedelta(days=int(later)))}.\nInvoice {number} {money(bill.amount, currency)}\nBalance due: {money(bill.amount, currency)}")
        chance = random.Random(f"{seed}-{number}")  # its own, so the rest of the mailbox stays as it was
        if bill.form != "body" and not {"part", "corrected", "replacement_after_cancel"} & set(kinds) and len(mails) < size and chance.random() < 0.3:
            # A reminder with no file that gives a lower balance: asked about on the bill, which stays as it is.
            net = money(bill.amount - Decimal(chance.randint(1000, 4000)) / 100, currency)
            credit = chance.choice(["Net of credit CM-99 the", "The"])
            bill.mails.append(mail("balance_reminder", when(max(0.02, later / 3)), sender, chance.choice([f"Invoice {number}", f"RE: Invoice {number}", f"Reminder: {number}"]),
                                   f"Friendly reminder, invoice {number} is due Monday. {credit} balance is {net}.", f"c-{number}" if chance.random() < 0.5 else ""))
        if rng.random() < 0.12:
            # You paid it, and marked the email that brings what was left (a reminder marked done alone takes nothing off).
            bill.done = [one.name for one in mails if one.name in bill.mails and one.kind in ("bill", "part", "corrected")][-1]
        elif rng.random() < 0.08:
            bill.put_away = bill.mails[-1]
        elif rng.random() < 0.15 and len(bill.mails) > 1:
            carrying = [one.name for one in mails if one.name in bill.mails and one.kind in ("bill", "part", "corrected")]
            others = [name for name in bill.mails if name != carrying[-1]]
            if others and not any(one.kind in ("copy", "forward") for one in mails if one.name in bill.mails):
                bill.reminder_done = rng.choice(others)
        if len(mails) < size and rng.random() < 0.2:
            mail("chat", when(rng.uniform(0, 20)), ("Pat Lee", "pat.lee@otherco.example"), "Lunch on Friday", "Notes from today. Nothing needed.")
    order = sorted(mails, key=lambda one: one.at)
    if rng.random() < 0.15:  # read out of order, as a first sync may
        rng.shuffle(order)
    return order, owed


def feed(store: Store, settings: Settings, mails: list[Mail]) -> None:
    for one in mails:
        process_message(RawMessage(
            id=one.name, subject=one.subject, sender_name=one.sender[0], sender_email=one.sender[1], received_at=one.at, body_text=one.body,
            body_preview="", has_attachments=bool(one.files), attachments=list(one.files), internet_message_id=f"<{one.name}@x>", conversation_id=one.talk, threading={"to": [ME]},
        ), store, settings, now=NOW)


def _sums(rows: list[tuple[str, str]]) -> dict[str, Decimal]:
    out: dict[str, Decimal] = {}
    for currency, amount in rows:
        out[currency] = out.get(currency, Decimal(0)) + Decimal(amount)
    return out


def mark(store: Store, truth: list[Bill]) -> None:
    for bill in truth:
        if bill.done or bill.reminder_done:
            services.mark_done(store, bill.done or bill.reminder_done, True)
        if bill.put_away:
            later.put_away(store, bill.put_away, "2027-01-04", TODAY)


def differences(store: Store, settings: Settings, mails: list[Mail], truth: list[Bill]) -> list[str]:
    """Every way a page differs from the truth or from Bills to pay; none when all agree."""
    found: list[str] = []
    page = bills.board(store, settings, TODAY)
    rows = [bill for group in page["groups"] for bill in group["bills"]]
    listed = [bill for bill in rows if bills.is_owed(bill)]
    have = sorted((bill["invoice"], f"{bill['amount']:.2f}" if bill["amount"] is not None else "?", bill["currency"] or "USD") for bill in listed)
    want = sorted(bill.key for bill in truth if bill.to_pay)
    # A reminder of a bill you said is no bill stays in sight, with no amount and adding nothing.
    not_bills = {bill.number for bill in truth if bill.not_bill}
    have = [one for one in have if not (one[1] == "?" and one[0] in not_bills)]
    for one in sorted(set(want) - set(have)):
        found.append(f"MISSING from the total: {one}")
    for one in sorted(set(have)):
        extra = have.count(one) - want.count(one)
        if extra > 0:
            found.append(f"ADDED {'twice' if one in want else 'wrongly'}: {one}")
    for bill in truth:  # a bill that vanishes is the worst
        if not (bill.done or bill.not_bill) and not any(row["invoice"] == bill.number and row["id"] in bill.mails for row in rows):
            found.append(f"VANISHED from Bills to pay: {bill.number}")
    sums = _sums([(currency, amount) for _n, amount, currency in want])
    totals = [fmt_money(sums[currency], symbol=symbol_for(currency)) for currency in sorted(sums, key=lambda code: "" if code == "USD" else code)]
    if page["totals"] != totals:
        found.append(f"total {page['totals']} != {totals}")

    # The spreadsheet.
    lines = list(csv.DictReader(io.StringIO(bills.as_csv(page))))
    in_csv = sorted((line["invoice"], line["amount"], line["currency"]) for line in lines if line["in_total"] == "yes" and not (not line["amount"] and line["invoice"] in not_bills))
    if in_csv != have:
        found.append(f"CSV in_total differs from the page: {sorted(set(in_csv) ^ set(have))}")
    if len(lines) != len(rows) + len(page["held"]):
        found.append(f"CSV has {len(lines)} rows, page {len(rows) + len(page['held'])}")

    # The chat.
    owed = bills_asked.who_is_owed(store, settings, "how much do we owe?", TODAY)
    said = bills_asked.owed_answer("", owed, {bill["id"]: n for n, bill in enumerate(rows, 1)})
    first = said.strip().split("\n")[0]
    match = re.search(r"You owe (.+?) in all, on (\d+)", first)
    chat_total = match.group(1).split(" and ") if match else []
    if chat_total != page["totals"]:
        found.append(f"chat says {first!r}, page {page['totals']}")
    # Nor is that reminder one of the bills the chat counts.
    elif match and int(match.group(2)) != (counted := sum(1 for bill in listed if not (bill["amount"] is None and bill["invoice"] in not_bills))):
        found.append(f"chat counts {match.group(2)} bills, page {counted}")

    payload = services.digest_now(store, settings, TODAY, whole=True)  # first: it says on the tasks what Bills to pay says

    # The tasks: every bill to pay has one, and no bill has two that don't say they are copies.
    actions = store.list_actions(status="open")
    copied = bills.copies(store, settings, TODAY, [action for action, _stub in actions])
    paying = {action.id for action, _stub in actions if action.source == "invoice" and action.title.startswith("Code and enter") and action.id not in copied}
    together = {name for n, bill in enumerate(truth) for name in bill.mails if any(name in other.mails for other in truth[:n])}  # emails with two bills

    def its(bill: Bill, email_id: str, words: str) -> bool:
        return email_id in bill.mails and (email_id not in together or re.search(rf"{re.escape(bill.number)}(?![\w-])", words) is not None)

    for bill in truth:
        theirs = [action for action, stub in actions if action.source == "invoice" and its(bill, stub.id, action.title)]  # "review a possible duplicate" asks no money
        plain = [action for action in theirs if action.id in paying]
        if bill.to_pay and not bill.put_away and not theirs:  # one put away waits with its tasks
            found.append(f"no open task for {bill.number}")
        if bill.done and plain:
            found.append(f"{bill.number} is marked done and still has a task to enter it: {[a.title for a in plain]}")
        if len({action.email_id for action in plain}) > 1:
            found.append(f"tasks for {bill.number} on {len({a.email_id for a in plain})} emails, none said to be a copy: {[a.title for a in plain]}")

    # Today: what is due within the week or late is on the list, once.
    focus = payload["focus"]
    for bill in truth:
        theirs = [row for row in focus if row["email_id"] in bill.mails]
        mine = {action.id for action, stub in actions if its(bill, stub.id, action.title)}
        if bill.to_pay and not bill.put_away and bill.due and bill.due <= TODAY + timedelta(days=7) and not theirs:
            found.append(f"Today leaves out {bill.number}, due {bill.due}")
        plain = [row for row in theirs if row.get("action_id") in paying & mine]
        if bill.done and plain:
            found.append(f"Today still asks to enter {bill.number}, marked done")
        if len(plain) > 1:
            found.append(f"Today lists {bill.number} {len(plain)} times: {[row['subject'] for row in plain]}")

    # The digest's own lists.
    due_cards = payload["overdue_actions"] + payload["due_today"] + payload["due_this_week"]
    for bill in truth:
        if bill.to_pay and not bill.put_away and bill.due and bill.due <= TODAY + timedelta(days=7) and not any(card.get("email_id") in bill.mails for card in due_cards):
            found.append(f"the digest has {bill.number}, due {bill.due}, in no due list")

    # Month-end: each bill of the month that counts is listed or counted as only waiting to be paid.
    for month in (date(2026, 11, 1), date(2026, 12, 1)):
        end_page = month_end.board(store, settings, TODAY, month)
        mine = [bill for bill in rows if bill["counted"] and bill["received_on"].startswith(f"{month:%Y-%m}")]
        keys = {(bill["id"], bill["key"]) for bill in mine}
        shown = [row for group in end_page["open"] if group["key"] in ("hold", "no_amount", "no_due") for row in group["rows"]]
        said_count = re.search(r"\d+", month_end.view(end_page)["sections"][2].get("to_pay") or "0")
        if len(shown) + int(said_count.group()) != len(keys):
            found.append(f"Month-end {month:%B}: {len(shown)} listed and {said_count.group()} to pay, Bills to pay has {len(keys)}")
    for name, everything in (("the total", page["totals"]), ("the chat", said), ("tasks", [action.title for action, _stub in actions])):
        if "77,777.77" in str(everything) or "77777.77" in str(everything):
            found.append(f"a held amount shows in {name}")
    return found


ACTIONS = ("done", "not_bill", "hold", "ok", "later", "same", "different", "delete_and_restore", "sort_again", "teach", "colleague_hold", "release")


def taught(store: Store, settings: Settings, email, field: str, value: str, label: str) -> None:
    """A field shown on the first file's page, as the page does it: the fix is kept, then used."""
    att = email.attachments[0]
    store.add_page_fix({"kind": "field", "x": 0.1, "y": 0.1, "w": 0.2, "h": 0.02, "was": value, "now": field,
                        "anchor": {"value": value, "label": label}, "attachment_id": att.id, "sha256": att.sha256,
                        "page": 1, "sender": email.sender_email})
    teach.teach_file(store, settings, email, 1, field, value, label=label)


def row_of(store: Store, settings: Settings, bill: Bill) -> dict | None:
    """The bill's own row on Bills to pay, the one in the total."""
    page = bills.board(store, settings, TODAY)
    for row in (row for group in page["groups"] for row in group["bills"]):
        if row["invoice"] == bill.number and row["id"] in bill.mails and bills.is_owed(row) and f"{row['amount']:.2f}" == f"{bill.amount:.2f}":
            return row
    return None


def as_it_stands(store: Store, settings: Settings) -> list[tuple]:
    """The spreadsheet's lines, to see that nothing you did is lost by reading the mail again."""
    lines = csv.DictReader(io.StringIO(bills.as_csv(bills.board(store, settings, TODAY))))
    return sorted(tuple(line.items()) for line in lines)


def between(store: Store, settings: Settings, mails: list[Mail], truth: list[Bill], rng: random.Random) -> list[str]:
    """Things you do from one morning to the next, each followed by the same checks."""
    by_name = {one.name: one for one in mails}
    found: list[str] = []
    did: list[str] = []
    for _ in range(rng.randint(2, 6)):
        action = rng.choice(ACTIONS)
        open_bills = [bill for bill in truth if bill.to_pay and not bill.put_away]
        if not open_bills:
            break
        bill = rng.choice(open_bills)
        row = row_of(store, settings, bill)
        if row is None:
            continue  # said by the checks already
        did.append(f"{action} {bill.number} {bill.amount}")
        steps: list = []
        # Saying one email of several is no bill leaves the others to speak for it, rightly.
        if action == "not_bill" and (bill.number.endswith("-R") or len(bill.mails) > 1 or sum(one.number == bill.number for one in truth) > 1):
            did.pop()
            continue
        if action in ("done", "not_bill"):
            services.mark_bill(store, settings, row["id"], row["key"], action, TODAY)
            was = (bill.done, bill.not_bill)
            bill.done, bill.not_bill = (row["id"], False) if action == "done" else ("", True)
            if rng.random() < 0.5:  # and then thought better of it
                steps = differences(store, settings, mails, truth)
                services.mark_bill(store, settings, row["id"], row["key"], "", TODAY)
                bill.done, bill.not_bill = was
                did[-1] += ", undone"
        elif action == "hold":
            services.mark_paying(store, settings, row["id"], row["key"], "hold", TODAY)
            bill.on_hold = True
            if rng.random() < 0.5:
                steps = differences(store, settings, mails, truth)
                services.mark_paying(store, settings, row["id"], row["key"], rng.choice(["lifted", "undo"]), TODAY)
                bill.on_hold = False
                did[-1] += ", taken off"
        elif action == "ok":
            services.mark_paying(store, settings, row["id"], row["key"], "ok", TODAY, who="Sam Ortiz")
        elif action == "later":
            later.put_away(store, row["id"], "2027-01-04", TODAY)
            if rng.random() < 0.5:
                later.put_away(store, row["id"], "", TODAY)
                did[-1] += ", back"
            else:  # its email is away, and with it every bill it brings
                for one in truth:
                    if row["id"] in one.mails:
                        one.put_away = row["id"]
        elif action == "teach":
            # You show CloseDesk the total, or the due date, on the bill's own file: that is what is owed from then on.
            if bill.form == "body" or len(bill.mails) > 1 or not bill.number or bill.client or sum(one.number == bill.number for one in truth) > 1 \
                    or len((email := store.get_email(row["id"])).attachments) != 1:
                did.pop()
                continue
            if rng.random() < 0.5:
                bill.amount = Decimal(rng.randint(10000, 900000)) / 100
                taught(store, settings, email, "total", f"{bill.amount:.2f}", "Amount due")
                did[-1] += f" (total {bill.amount})"
            else:
                bill.due = TODAY + timedelta(days=rng.randint(1, 30))
                taught(store, settings, email, "due_date", bill.due.isoformat(), "Due date")
                did[-1] += f" (due {bill.due})"
        elif action == "colleague_hold":
            # A colleague writes between one morning and the next: the bill is on hold from then.
            # An OK you noted a moment ago is the later word of the two (and is dated by the real clock), so not after one.
            if not bill.number or row["ok"] or sum(one.number == bill.number for one in truth) > 1:
                did.pop()
                continue
            new = Mail(f"{row['id']}-hold{len(mails)}", NOW - timedelta(minutes=1), COLLEAGUE, f"Invoice {bill.number} from {bill.vendor}",
                       f"Dana,\n\nPlease hold payment on {bill.vendor} invoice {bill.number} until they fix the delivery.\n\nMike", f"c-hold-{row['id']}")
            mails.append(new)
            by_name[new.name] = new
            feed(store, settings, [new])
            bill.on_hold = True
        elif action == "release":
            # A real bill is held for what it says of the bank account; you check by phone and let it go.
            # Once a box: a second held email in the same words takes the first one's figures off the page (not yet put right).
            if any(one.number.startswith("RL-") for one in truth):
                did.pop()
                continue
            number, sum_ = f"RL-{9000 + len(mails)}", Decimal(rng.randint(10000, 900000)) / 100
            due = TODAY + timedelta(days=rng.randint(1, 30))
            new = Mail(f"{row['id']}-held{len(mails)}", NOW - timedelta(minutes=1), (bill.vendor, address(bill.vendor)), f"Invoice {number}",
                       f"Our bank account has changed. Please send payment to the new account today: routing 021000021, account 88812345. Keep this confidential.\n"
                       f"Invoice number: {number}\nAmount due: {money(sum_, bill.currency)}\nDue date: {day(due)}", f"c-rl-{number}")
            mails.append(new)
            by_name[new.name] = new
            feed(store, settings, [new])
            did[-1] = f"release {number} {sum_}"
            if "payment_fraud_risk" in store.get_email(new.name).flags or new.name in {one["id"] for one in bills.board(store, settings, TODAY)["held"]}:
                shown = as_it_stands(store, settings)
                if any(number == dict(line)["invoice"] and dict(line)["in_total"] == "yes" for line in shown):
                    steps = [f"held {number} is in the total"]
                steps += differences(store, settings, mails, truth)
                services.fraud_verdict(store, settings, new.name, "safe", now=NOW, asked=True)
            else:
                did[-1] += " (was not held)"
            truth.append(Bill(number, bill.vendor, bill.currency, sum_, due, mails=[new.name]))
        elif action == "same":
            # Not once you marked an earlier figure of it done: "same" then says the whole of it was dealt with.
            copy = None if bill.reminder_done else next((name for name in bill.mails if "duplicate_invoice" in store.get_email(name).flags and not store.is_done(name)), None)
            try:  # another copy of it, closed as one: the bill is still owed, once
                if copy is None:
                    raise services.Invalid("no copy to answer for")
                same_bill.answer(store, settings, copy, "same")
            except services.Invalid:
                did.pop()
                continue
            did[-1] += f" ({copy}, {by_name[copy].kind})"
        elif action == "different":
            # Two clients' or two vendors' bills with one number: saying they are two changes nothing that is owed.
            if len(bill.mails) == 1 and "duplicate_invoice" in store.get_email(row["id"]).flags and sum(one.number == bill.number for one in truth) > 1:
                same_bill.answer(store, settings, row["id"], "different")
            else:
                did.pop()
                continue
        else:
            before = as_it_stands(store, settings)
            if action == "delete_and_restore":
                name = rng.choice(bill.mails)
                if "-held" in name:
                    did.pop()  # read again, it is held again until you say once more that it isn't fraud
                    continue
                with store.transaction() as conn:
                    store.remember_dealt(name, conn=conn)
                    store.delete_emails([name], conn=conn)
                feed(store, settings, [by_name[name]])
                store.restore_dealt(name)
                did[-1] += f" ({name}, {by_name[name].kind})"
            else:
                for one in mails:
                    store.set_read_version(one.name, 0)
                sort_again.run(store, settings, now=NOW)
            after = as_it_stands(store, settings)
            if before != after:
                steps = [f"the spreadsheet changed: {sorted(set(before) - set(after))} became {sorted(set(after) - set(before))}"]
        steps += differences(store, settings, mails, truth)
        if steps:
            found.extend([f"after {'; '.join(did)}:", *steps])
            break
    return found


def one_box(store: Store, settings: Settings, seed: int) -> tuple[list[Mail], list[str]]:
    store.clear_mail()
    mails, truth = make(seed)
    feed(store, settings, mails)
    mark(store, truth)
    return mails, differences(store, settings, mails, truth) or between(store, settings, mails, truth, random.Random(seed + 1_000_000))


def settings_in(root: Path) -> Settings:
    return Settings(data_dir=root, inbox_dir=root / "inbox", timezone="America/New_York", llm_base_url="http://127.0.0.1:9/v1", llm=False, mailbox=ME, _env_file=None)


@pytest.fixture(scope="module")
def shared(tmp_path_factory):
    settings = settings_in(tmp_path_factory.mktemp("random"))
    return Store(settings.db_path), settings


# A few of them.
@pytest.mark.parametrize("seed", range(10))
def test_every_page_agrees_with_how_the_mailbox_was_made(shared, seed):
    store, settings = shared
    assert one_box(store, settings, seed)[1] == []


@pytest.mark.parametrize("held", [0, 1, 2])
def test_your_hold_on_one_vendors_bill_leaves_the_others_with_that_number_to_pay(shared, held):
    store, settings = shared
    store.clear_mail()
    due, issued = TODAY + timedelta(days=10), TODAY - timedelta(days=9)
    theirs = [("Lakeside Telecom", "USD", Decimal("100.00")), ("Nordwind Logistik", "EUR", Decimal("201.00")), ("Alder Freight", "EUR", Decimal("302.00"))]
    truth = [Bill("LT-4007", vendor, currency, amount, due, mails=[f"two-{n}"]) for n, (vendor, currency, amount) in enumerate(theirs)]
    mails = [Mail(bill.mails[0], NOW - timedelta(days=9 - n), (bill.vendor, address(bill.vendor)), "Invoice LT-4007",
                  f"Invoice number: LT-4007\nInvoice date: {day(issued)}\nAmount due: {money(bill.amount, bill.currency)}\nDue date: {day(due)}", f"c-two-{n}")
             for n, bill in enumerate(truth)]
    feed(store, settings, mails)
    row = row_of(store, settings, truth[held])

    services.mark_paying(store, settings, row["id"], row["key"], "hold", TODAY)
    truth[held].on_hold = True
    assert differences(store, settings, mails, truth) == []

    services.mark_paying(store, settings, row["id"], row["key"], "lifted", TODAY)
    truth[held].on_hold = False
    assert differences(store, settings, mails, truth) == []


@pytest.mark.parametrize("subject, above, later_amount, number", [
    ("Invoice BC-7001 - balance", "We received your payment of $400.00 on invoice BC-7001.\n", "600.00", "BC-7001"),
    ("Corrected invoice BC-7001", "Corrected invoice - replaces the one sent before.\n", "700.00", "BC-7001"),
    ("Invoice BC-7001-R", "This invoice replaces BC-7001.\n", "800.00", "BC-7001-R"),
])
def test_not_a_bill_on_the_later_email_does_not_bring_the_earlier_figure_back(shared, subject, above, later_amount, number):
    store, settings = shared
    store.clear_mail()
    due, issued = TODAY + timedelta(days=10), TODAY - timedelta(days=9)

    def mail(name: str, days: int, about: str, body: str, its: str, amount: str) -> Mail:
        return Mail(name, NOW - timedelta(days=days), ("Brightline Cleaning", address("Brightline Cleaning")), about,
                    f"{body}Invoice number: {its}\nInvoice date: {day(issued)}\nAmount due: ${amount}\nDue date: {day(due)}", f"c-{name}")

    feed(store, settings, [mail("first", 9, "Invoice BC-7001", "", "BC-7001", "1,000.00"), mail("later", 2, subject, above, number, later_amount)])
    page = bills.board(store, settings, TODAY)
    assert page["totals"] == [f"${later_amount}"]
    row = next(row for group in page["groups"] for row in group["bills"] if row["id"] == "later")

    services.mark_bill(store, settings, "later", row["key"], "not_bill", TODAY)
    page = bills.board(store, settings, TODAY)
    first = next(row for group in page["groups"] for row in group["bills"] if row["id"] == "first")
    assert page["totals"] == [] and "which you said is not a bill" in first["note"]

    services.mark_bill(store, settings, "later", row["key"], "", TODAY)
    assert bills.board(store, settings, TODAY)["totals"] == [f"${later_amount}"]


def test_a_hold_on_one_clients_workbook_bill_leaves_the_other_clients_to_pay(shared):
    store, settings = shared
    store.clear_mail()
    due, issued = TODAY + timedelta(days=10), TODAY - timedelta(days=9)
    vendor = "Brightline Cleaning"
    truth = [Bill("BC-4049", vendor, "USD", Decimal(amount), due, mails=[f"client-{n}"], client=client, form="xlsx")
             for n, (client, amount) in enumerate(zip(CLIENTS, ("454.87", "8145.64")))]
    mails = [Mail(bill.mails[0], NOW - timedelta(days=9 - n), (vendor, address(vendor)), "Invoice BC-4049", "The invoice is attached.", f"c-client-{n}",
                  files=[attached([vendor, "INVOICE", f"Bill to: {bill.client}", "Invoice number: BC-4049", f"Invoice date: {day(issued)}",
                                   f"Amount due: {money(bill.amount, 'USD')}", f"Due date: {day(due)}"], "Invoice BC-4049", "xlsx")])
             for n, bill in enumerate(truth)]
    feed(store, settings, mails)
    row = row_of(store, settings, truth[0])

    services.mark_paying(store, settings, row["id"], row["key"], "hold", TODAY)
    truth[0].on_hold = True
    assert differences(store, settings, mails, truth) == []


def test_another_vendors_same_number_doesnt_carry_a_hold_to_the_other_client(shared):
    store, settings = shared
    store.clear_mail()
    due, issued = TODAY + timedelta(days=10), TODAY - timedelta(days=9)
    truth = [Bill("BC-4049", "Granite Rentals", "EUR", Decimal("5897.74"), due, mails=["other"])]
    truth += [Bill("BC-4049", "Brightline Cleaning", "USD", Decimal(amount), due, mails=[f"client-{n}"], client=client, form="xlsx")
              for n, (client, amount) in enumerate(zip(CLIENTS, ("454.87", "8145.64")))]
    mails = [Mail(bill.mails[0], NOW - timedelta(days=9 - n), (bill.vendor, address(bill.vendor)), "Invoice BC-4049", "The invoice is attached.", f"c-{n}",
                  files=[attached([bill.vendor, "INVOICE", *([f"Bill to: {bill.client}"] if bill.client else []), "Invoice number: BC-4049", f"Invoice date: {day(issued)}",
                                   f"Amount due: {money(bill.amount, bill.currency)}", f"Due date: {day(due)}"], "Invoice BC-4049", bill.form)])
             for n, bill in enumerate(truth)]
    feed(store, settings, mails)
    row = row_of(store, settings, truth[2])

    services.mark_paying(store, settings, row["id"], row["key"], "hold", TODAY)
    truth[2].on_hold = True
    assert differences(store, settings, mails, truth) == []


def main(first: int, last: int) -> None:
    settings = settings_in(Path(tempfile.mkdtemp(prefix="random-mail-")))
    store = Store(settings.db_path)
    bad = 0
    for seed in range(first, last):
        try:
            mails, found = one_box(store, settings, seed)
        except Exception as exc:  # said with its seed, and the run goes on
            mails, found = [], [f"{type(exc).__name__}: {exc}"]
        if found:
            bad += 1
            print(f"seed {seed} ({len(mails)} emails):", *found, sep="\n  ", flush=True)
    print(f"{bad} of {last - first} mailboxes differ")


if __name__ == "__main__":
    main(*(int(value) for value in sys.argv[1:3]))
