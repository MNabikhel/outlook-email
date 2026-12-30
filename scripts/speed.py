"""How fast CloseDesk is on a full mailbox, in numbers: opening it, each page, reading new mail, memory and disk.

    python scripts/speed.py make  FOLDER --emails 5000      # an invented mailbox, with 100 new emails to read
    python scripts/speed.py time  FOLDER                    # the numbers (each the middle of several)
    python scripts/speed.py same  FOLDER --other OLD/src    # do two versions of the code show the same, to the letter?

Every person, company and sum in it is made up, and nothing is sent anywhere. FOLDER is a throwaway one: ``time`` and
``same`` work on copies of it. ``--src`` times another version's code (a git worktree's ``src``) with this script, so
that before and after are taken the same way. Take timings with nothing else running. ``--draw`` adds how long pages take until
they are drawn in a browser (the ``browser`` extra; CLOSEDESK_CHROMIUM names a Chromium that is already here).
"""

from __future__ import annotations

import argparse
import difflib
import http.client
import io
import json
import os
import random
import re
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path
from urllib.parse import quote, urlencode

SRC = Path(__file__).resolve().parent.parent / "src"
ME = ("Dana Reed", "dana.reed@horizongoods.example")
TEAM = [("Mike Reyes", "mike.reyes@horizongoods.example"), ("Priya Shah", "priya.shah@horizongoods.example"),
        ("Tom Alder", "tom.alder@horizongoods.example"), ("Lena Fox", "lena.fox@horizongoods.example")]
FIRST = "Brightline Lakeside Granite Harbor Pine Nordwind Alder Summit Delta Cedar Juniper Falcon Orchard Maple Copper Silver Ridge Meadow Prairie Canyon".split()
TRADE = "Cleaning Telecom Rentals Steel Office Freight Electrical Plumbing Packaging Staffing Print Security".split()
PEOPLE = "Alex Morgan,Sam Ortiz,Jamie Lin,Robin Hale,Casey Drew,Taylor Quinn,Jordan West,Avery Stone,Riley Marsh,Morgan Bell".split(",")
PDF, XLSX = "application/pdf", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
TALK = [
    "The delivery to the north warehouse went out on schedule and the driver has the paperwork with him.",
    "We moved the shelving in the back room so there is more space for the pallets that come in next week.",
    "The team looked at the figures for the quarter and they are in line with what was planned in the spring.",
    "Our office is closed on the public holiday and open again as usual the day after.",
    "The new coffee machine is in the kitchen on the second floor, with the instructions beside it.",
    "The project meeting went well and the notes are in the shared folder for anyone who missed it.",
    "Parking in the east lot is limited while the surface is being repaired, so use the west entrance.",
    "The price list for next year is being worked on and will be shared once it is final.",
]


def workbook(rows: list[list], sheet: str = "Sheet1") -> bytes:
    from openpyxl import Workbook

    book, out = Workbook(), io.BytesIO()
    book.active.title = sheet
    for row in rows:
        book.active.append(row)
    book.save(out)
    return out.getvalue()


def letters(count: int, *, seed: int, until: datetime, days: float, first_number: int = 0) -> list[dict]:
    """An accountant's mail over ``days``, the oldest first: bills with their PDFs and workbooks, the talk about them,
    statements, questions, newsletters, receipts, a few scams. The same ``seed`` gives the same mail."""
    from controller_inbox.demo import make_pdf

    rng = random.Random(seed)
    vendors = [(f"{first} {trade}", f"ar@{first.lower()}{trade.lower()}.example") for first in FIRST for trade in TRADE]
    random.Random(1).shuffle(vendors)
    vendors = vendors[:90]
    out: list[dict] = []
    bills: list[dict] = []

    def day(when: datetime) -> str:
        return f"{when:%B} {when.day}, {when.year}"

    def talk(lines: int) -> str:
        return "\n\n".join(" ".join(rng.choice(TALK) for _ in range(rng.randint(1, 4))) for _ in range(lines))

    def sign(who: str) -> str:
        return f"\n\nKind regards,\n{who}\nAccounts department\nPhone (555) 010-{rng.randint(1000, 9999)}\n\nThis message is meant for the person it is addressed to."

    def add(when: datetime, sender: tuple[str, str], subject: str, body: str, *, files=(), conversation="", kind="") -> dict:
        n = first_number + len(out)
        one = {"id": f"speed-{n}", "at": when, "sender": sender, "subject": subject, "body": body, "files": list(files),
               "conversation": conversation or f"c-{n}", "message_id": f"<speed-{n}@mail.example>", "kind": kind}
        out.append(one)
        return one

    times = sorted(until - timedelta(days=days) * rng.random() for _ in range(count))
    for n, when in enumerate(times):
        roll = rng.random()
        vendor = rng.choice(vendors[:25]) if rng.random() < 0.6 else rng.choice(vendors)
        who = rng.choice(PEOPLE)
        number = f"{''.join(word[0] for word in vendor[0].split())}V-{20000 + (first_number + n) * 7}"
        amount = rng.randint(9000, 2400000) / 100
        due = when + timedelta(days=rng.choice([10, 15, 30, 30, 45]))
        head = [f"Invoice number: {number}", f"Invoice date: {day(when)}", f"Amount due: ${amount:,.2f}", f"Due date: {day(due)}"]
        if roll < 0.24:  # a bill with its file
            items = [[f"Item {i}", f"Service at site {rng.randint(1, 40)}", f"{rng.randint(1, 9)}", f"${amount / 12:,.2f}"] for i in range(1, 13)]
            if rng.random() < 0.75:
                pages = [[vendor[0], "INVOICE", "Bill to: Horizon Goods LLC", *head, "", ["Line", "Description", "Qty", "Amount"], *items, f"Total due: ${amount:,.2f}"]]
                pages += [[f"Terms and conditions, page {p}", *[TALK[(p + i) % len(TALK)] for i in range(25)]] for p in range(rng.choice([0, 0, 1, 2]))]
                file = (f"{number}.pdf", make_pdf(pages), PDF)
            else:
                rows = [[vendor[0]], ["INVOICE"], *[line.split(": ", 1) for line in head], ["Line", "Description", "Qty", "Amount"], *items, ["Total due", f"${amount:,.2f}"]]
                file = (f"{number}.xlsx", workbook(rows, "Invoice"), XLSX)
            one = add(when, vendor, f"Invoice {number} from {vendor[0]}", f"Hello Dana,\n\nPlease find invoice {number} attached.\n\n{talk(1)}{sign(who)}", files=[file], kind="bill")
            bills.append({**one, "number": number, "amount": amount, "due": due, "lines": "\n".join(head), "vendor": vendor})
        elif roll < 0.30:  # a bill in the email's own words
            one = add(when, vendor, f"Invoice {number}", "\n".join(head) + sign(who), kind="bill")
            bills.append({**one, "number": number, "amount": amount, "due": due, "lines": "\n".join(head), "vendor": vendor})
        elif roll < 0.42 and bills:  # what is said about a bill
            bill = rng.choice(bills[-120:])
            colleague = rng.choice(TEAM)
            quoted = f"\n\nFrom: {bill['vendor'][0]} <{bill['vendor'][1]}>\nSent: {day(bill['at'])} 9:00 AM\nTo: Dana Reed\nSubject: {bill['subject']}\n\n{bill['lines']}"
            what = rng.randrange(6)
            if what == 0:
                add(when, bill["vendor"], f"Reminder: invoice {bill['number']} is still open", f"Hello,\n\nInvoice {bill['number']} is still unpaid.\n\n{bill['lines']}{sign(who)}", conversation=bill["conversation"])
            elif what == 1:
                add(when, colleague, f"RE: {bill['subject']}", f"Dana,\n\nPlease hold payment on invoice {bill['number']} until they fix the delivery.\n\n{colleague[0]}{quoted}", conversation=bill["conversation"])
            elif what == 2:
                add(when, colleague, f"RE: {bill['subject']}", f"OK to pay.\n\n{colleague[0]}{quoted}", conversation=bill["conversation"])
            elif what == 3:
                add(when, colleague, f"FW: {bill['subject']}", f"Please pay.{quoted}", files=bill["files"])
            elif what == 4:
                add(when, bill["vendor"], f"Where is our payment for {bill['number']}?", f"Hello Dana,\n\nCould you tell us when invoice {bill['number']} will be paid?{sign(who)}", conversation=bill["conversation"])
            else:
                add(when, colleague, f"RE: {bill['subject']}", f"This has been paid.\n\n{colleague[0]}{quoted}", conversation=bill["conversation"])
        elif roll < 0.46 and bills:  # a vendor's statement
            listed = [bill for bill in bills if bill["vendor"] == vendor][-6:]
            rows = [["Invoice", "Date", "Amount"], *[[bill["number"], day(bill["at"]), f"${bill['amount']:,.2f}"] for bill in listed], [number, day(when), f"${amount:,.2f}"]]
            total = sum(bill["amount"] for bill in listed) + amount
            page = [vendor[0], "STATEMENT OF ACCOUNT", f"Statement date: {day(when)}", "", *rows, f"Balance due: ${total:,.2f}"]
            add(when, vendor, f"Statement of account - {vendor[0]}", f"Your statement as of {day(when)} is attached.{sign(who)}", files=[(f"Statement {when:%Y-%m-%d}.pdf", make_pdf([page]), PDF)])
        elif roll < 0.52:  # a colleague's workbook
            colleague = rng.choice(TEAM)
            rows = [["Account", "Name", "Budget", "Actual", "Variance"]]
            for i in range(rng.choice([20, 60, 250])):
                budget, actual = rng.randint(100, 90000), rng.randint(100, 90000)
                rows.append([4000 + i, f"Cost centre {i}", budget, actual, budget - actual])
            add(when, colleague, f"Budget against actual, {when:%B}", f"Dana,\n\nThe workbook for {when:%B} is attached.\n\n{talk(1)}\n\n{colleague[0]}", files=[(f"Budget {when:%Y-%m-%d}.xlsx", workbook(rows, "Budget"), XLSX)])
        elif roll < 0.62:  # a colleague asks for something
            colleague = rng.choice(TEAM)
            ask = rng.choice([
                f"Can you send me the accrual list by {day(when + timedelta(days=3))}?", "Could you review the reconciliation before Friday?",
                "Please approve the expense report for the trade fair.", "Do you know which cost centre the van belongs to?",
            ])
            add(when, colleague, rng.choice(["Accruals", "Reconciliation", "Expense report", "Quick question"]) + f" {when:%d %b}", f"Hi Dana,\n\n{ask}\n\n{talk(rng.randint(0, 2))}\n\nThanks,\n{colleague[0]}")
        elif roll < 0.72:  # a receipt or a notice
            add(when, (vendor[0], vendor[1].replace("ar@", "noreply@")), rng.choice(["Payment received, thank you", "Your order has shipped", "Your monthly report is ready"]),
                f"Hello,\n\n{rng.choice(['We received your payment of', 'Your order comes to'])} ${amount:,.2f}. There is nothing you need to do.\n\n{talk(1)}")
        elif roll < 0.86:  # a newsletter
            add(when, (f"{vendor[0]} News", vendor[1].replace("ar@", "news@")), f"This week in {rng.choice(TRADE).lower()}: {rng.choice(['trends', 'offers', 'tips'])} #{n}", f"{talk(rng.randint(4, 9))}\n\nUnsubscribe | View in browser")
        elif roll < 0.99:  # for everybody's information
            colleague = rng.choice(TEAM)
            add(when, colleague, f"FYI: {rng.choice(['Parking', 'Office news', 'Warehouse', 'Project notes'])} {when:%d %b}", f"Hi all,\n\n{talk(rng.randint(1, 3))}\n\n{colleague[0]}")
        else:  # a scam
            add(when, (vendor[0], vendor[1].replace(".example", "-billing.example")), "Updated bank details",
                f"Our bank account has changed. Please send all payments to the new account today: routing 021000021, account 88{rng.randint(100000, 999999)}. Keep this confidential.\nAmount due: ${amount:,.2f}")
    return out


def other_kinds(until: datetime, *, turn: int) -> list[dict]:
    """The bills nearly nobody has, a few of each: several invoices in one email or in one file, sums in dinars, what is
    left of a bill asked for with no number, one number on two bills, and a statement that lists some of them. And what is
    written of a bill: sent twice, asked for again, every month's under one account number, corrected, replaced,
    cancelled, only said to be delayed, or missing; and a scan that can't be read. Each ``turn`` has numbers and sums of
    its own."""
    from controller_inbox.demo import make_pdf

    out: list[dict] = []

    def add(name: str, days: float, sender: tuple[str, str], subject: str, body: str, *pdf: list, kind: str = "kind") -> None:
        key = f"speed-{kind}-{turn}-{name}"
        files = [(f"{name}-{turn}.pdf", make_pdf([list(page) for page in pdf]), PDF)] if pdf else []
        out.append({"id": key, "at": until - timedelta(days=days), "sender": sender, "subject": subject, "body": body, "files": files,
                    "conversation": f"c-kind-{turn}-{name}", "message_id": f"<{key}@mail.example>", "kind": "other"})

    def day(days: float) -> str:
        when = until + timedelta(days=days)
        return f"{when:%B} {when.day}, {when.year}"

    fennel, tarn, gulf = ("Fennel Trades", "ar@fenneltrades.example"), ("Tarn Masonry", "ar@tarnmasonry.example"), ("Gulf Meridian", "ar@gulfmeridian.example")
    carthage, elm = ("Carthage Parts", "ar@carthageparts.example"), ("Elm Supply", "ar@elmsupply.example")
    oak, birch = ("Oakhurst Glass", "ar@oakhurstglass.example"), ("Birchwood Paint", "ar@birchwoodpaint.example")
    n, more = 3300 + turn * 40, turn * 10

    def bill(number: str, amount: str, due: float) -> list[str]:
        return [f"Invoice {number}", f"Amount due: {amount}", f"Due date: {day(due)}"]

    lines = [*bill(f"{n + 1}", f"$4,48{turn}.00", 9), "", *bill(f"{n + 9}", f"$2,27{turn}.00", 24)]
    add("two", 12, fennel, "Two invoices", "Hi Dana,\n\n" + "\n".join(lines) + "\n\nLou")
    add("sentence", 8, fennel, "Two open invoices", f"Invoice {n + 11} ($1,08{turn}.00) is due {day(11)} and invoice {n + 13} ($96{turn}.00) is due {day(26)}.")
    add("pages", 7, tarn, "Our invoices", "Hi Dana, please see attached.\n\nPat",
        *(["Tarn Masonry", "INVOICE", *bill(f"{n + 1 + at}", f"${at},{at}0{turn}.00", 10 * at)] for at in (1, 2, 3)))
    add("statement", 3, fennel, "Statement of account - Fennel Trades", "Your statement of account is attached.", [
        "Fennel Trades", "STATEMENT OF ACCOUNT", f"Statement date: {day(-3)}", "", ["Invoice", "Date", "Amount"], [f"{n + 1}", day(-12), f"$4,48{turn}.00"],
        [f"{n + 9}", day(-12), f"$2,27{turn}.00"], [f"{n + 19}", day(-10), "$310.00"], f"Balance due: ${4480 + turn + 2270 + turn + 310:,.2f}"])
    add("dinars", 14, gulf, f"Invoice GM-{n}", "\n".join([f"Invoice number: GM-{n}", f"Amount due: KWD {more + 10}.125", f"Due date: {day(6)}"]))
    add("dinars-page", 13, gulf, f"Invoice GM-{n + 1}", "Our invoice is attached.", ["Gulf Meridian", "INVOICE", f"Invoice number: GM-{n + 1}", f"Total due: KWD 1,2{more + 10}.500", f"Due date: {day(16)}"])
    add("dinars-came", 2, gulf, "Payment received", f"Thank you. We received your payment of KWD {more + 10}.125 for invoice GM-{n}.")
    add("either-way", 9, carthage, f"Invoice CP-{n}", "\n".join([f"Invoice number: CP-{n}", f"Amount due: TND {250 + more}.000", f"Due date: {day(12)}"]))
    add("whole", 11, elm, f"Invoice INV-{n}", "\n".join([f"Invoice number: INV-{n}", f"Amount due: $1,0{more:02}.00", f"Due date: {day(10)}"]))
    add("rest", 4, elm, "Your account", f"Hi,\n\nThank you for your payment of $400.00. The remaining balance is $6{more:02}.00. Please pay by {day(10)}.\n\nThanks,\nPat\nElm Supply")
    add("whole-done", 11, oak, f"Invoice OG-{n}", "\n".join([f"Invoice number: OG-{n}", f"Amount due: $2,0{more:02}.00", f"Due date: {day(14)}"]))
    add("rest-done", 5, oak, "Your account", f"Hi,\n\nThank you for your payment of $500.00. The remaining balance is $1,5{more:02}.00.\n\nThanks,\nPat\nOakhurst Glass")
    add("whole-unsure", 10, birch, f"Invoice BP-{n}", "\n".join([f"Invoice number: BP-{n}", f"Amount due: $1,3{more:02}.00", f"Due date: {day(9)}"]))
    add("rest-unsure", 3, birch, "Your account", f"Hi,\n\nThe remaining balance is $7{more:02}.00. Please pay soon.\n\nThanks,\nPat\nBirchwood Paint")
    add("again", 6, birch, f"Invoice BP-{n}", "\n".join([f"Invoice number: BP-{n}", f"Amount due: $1,4{more:02}.00", f"Due date: {day(9)}"]))
    hazel, larch, cobalt = ("Hazel Packaging", "ar@hazelpackaging.example"), ("Larch Water", "ar@larchwater.example"), ("Cobalt Printing", "ar@cobaltprinting.example")
    willow, aspen, rowan = ("Willow Leasing", "ar@willowleasing.example"), ("Aspen Alarm", "ar@aspenalarm.example"), ("Rowan Storage", "ar@rowanstorage.example")

    def paper(who: tuple[str, str], number: str, amount: str, dated: float, due: float) -> list[str]:
        return [who[0], "INVOICE", f"Invoice number: {number}", f"Invoice date: {day(dated)}", f"Total due: {amount}", f"Due date: {day(due)}"]

    for name, days in (("twice", 9), ("twice-again", 6)):
        add(name, days, hazel, f"Invoice HP-{n}", "Our invoice is attached.", paper(hazel, f"HP-{n}", f"$5{more:02}.00", -9, 21))
    add("asked-for", 12, hazel, f"Invoice HP-{n + 1}", "Our invoice is attached.", paper(hazel, f"HP-{n + 1}", f"$7{more:02}.00", -12, 18))
    add("reminder", 4, hazel, f"Reminder: invoice HP-{n + 1} is unpaid", f"This is a reminder that it is still unpaid.\nInvoice number: HP-{n + 1}\nAmount due: $7{more:02}.00")
    for name, days in (("account", 33), ("account-next", 3)):  # another month's bill, with the same number and sum
        add(name, days, larch, f"Invoice LW-ACCT-{n}", "Our invoice is attached.", paper(larch, f"LW-ACCT-{n}", f"$2{more:02}.00", -days, 27 - days))
    add("corrected", 14, cobalt, f"Invoice CO-{n}", "\n".join([f"Invoice number: CO-{n}", f"Amount due: $4{more:02}.00", f"Due date: {day(16)}"]))
    add("correction", 8, cobalt, f"Corrected invoice CO-{n}-A", "\n".join(["Corrected invoice", f"Invoice number: CO-{n}-A", f"Amount due: $3{more:02}.00", f"Due date: {day(16)}"]))
    add("replaced", 13, cobalt, f"Invoice CO-{n + 5}", "\n".join([f"Invoice number: CO-{n + 5}", f"Amount due: $6{more:02}.00", f"Due date: {day(17)}"]))
    add("replaces", 7, cobalt, f"Invoice CO-{n + 6}", "\n".join([f"This corrected invoice replaces invoice CO-{n + 5}.", f"Invoice number: CO-{n + 6}", f"Amount due: $5{more:02}.00", f"Due date: {day(17)}"]))
    add("cancelled", 13, cobalt, f"Invoice CO-{n + 8}", "\n".join([f"Invoice number: CO-{n + 8}", f"Amount due: $8{more:02}.00", f"Due date: {day(17)}"]))
    add("cancels", 5, cobalt, f"Invoice CO-{n + 8}", f"Invoice CO-{n + 8} has been cancelled.")
    add("scan", 2, ("Office scanner", "scan@horizongoods.example"), "Scan", "")
    out[-1]["files"] = [(f"scan-{turn}.pdf", b"%PDF-broken", PDF)]
    if not turn:
        # Three who bill every month: the last bill of one hasn't come, of one it is said to be delayed, and one's is here.
        month = until.replace(day=1)
        for back in range(5, 0, -1):
            start = until.replace(year=month.year - (month.month <= back), month=(month.month - back - 1) % 12 + 1, day=10)
            for who, short in ((willow, "WL"), (aspen, "AA"), (rowan, "RS")):
                ago = (until - start) / timedelta(days=1)
                number = f"{short}-{start:%y%m}"
                if back > 1 or who == rowan:
                    add(f"monthly-{number}", ago, who, f"Invoice {number}", "\n".join([f"Invoice number: {number}", "Amount due: $145.00", f"Due date: {day(30 - ago)}"]), kind="monthly")
                elif who == aspen:
                    add("delayed", ago - 8, who, f"Your {start:%B} invoice is delayed", f"Our billing system is down and your {start:%B} invoice will be sent later.")
        for days in range(20, 185, 5):  # some mail every few days, so that a gap in it explains nothing
            add(f"day-{days}", days, TEAM[0], "FYI: Office news", "Hi all,\n\nThe new coffee machine is in the kitchen.\n\nMike Reyes", kind="old")
    return sorted(out, key=lambda one: one["at"])


def as_eml(one: dict) -> bytes:
    mail = EmailMessage()
    mail["From"] = f"{one['sender'][0]} <{one['sender'][1]}>"
    mail["To"] = f"{ME[0]} <{ME[1]}>"
    mail["Subject"], mail["Date"], mail["Message-ID"] = one["subject"], format_datetime(one["at"]), one["message_id"]
    mail.set_content(one["body"])
    for name, data, kind in one["files"]:
        mail.add_attachment(data, maintype=kind.split("/")[0], subtype=kind.split("/")[1], filename=name)
    return mail.as_bytes()


def settings_for(folder: Path) -> dict[str, str]:
    """The settings a throwaway CloseDesk runs with: its own folders, no model, no question to GitHub."""
    keep = {key: value for key, value in os.environ.items() if not key.startswith("CONTROLLER_INBOX_")}
    return {**keep, "CONTROLLER_INBOX_DATA_DIR": str(folder / "data"), "CONTROLLER_INBOX_INBOX_DIR": str(folder / "inbox" / "incoming"),
            "CONTROLLER_INBOX_LLM": "false", "CONTROLLER_INBOX_UPDATE_CHECK": "false", "CONTROLLER_INBOX_PROFILE": "finance",
            "CONTROLLER_INBOX_EMBEDDING_MODEL": "off", "CONTROLLER_INBOX_MAILBOX": ME[1]}


def make(folder: Path, emails: int) -> None:
    """Fill ``folder`` with an invented mailbox as it stands after months of use: most of the old mail is done, some is
    put away until later, bills are on hold or paid."""
    if (folder / "data").exists():
        raise SystemExit(f"{folder} has a mailbox already: name a new folder")
    folder.mkdir(parents=True, exist_ok=True)
    os.environ.update(settings_for(folder))
    os.chdir(folder)
    from controller_inbox import later, services
    from controller_inbox.config import Settings
    from controller_inbox.folder_mail import list_rereads
    from controller_inbox.models import RawAttachment, RawMessage
    from controller_inbox.overnight import run_overnight
    from controller_inbox.pipeline import process_message
    from controller_inbox.store import Store

    class Mailbox:
        """Mail read from a mailbox keeps its files as they came, for their previews."""

        def get_attachments(self, message_id: str) -> list:
            return []

    settings = Settings()
    settings.ensure_data_dir()
    store = Store(settings.db_path)
    list_rereads(store, settings)  # nothing is here yet: no file waits to be read again by this version
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    until = now - timedelta(days=1)
    begun = time.monotonic()
    mail = letters(emails, seed=7, until=until, days=max(30.0, emails / 20))
    others = other_kinds(until, turn=0)
    with store.kept_open():
        for n, one in enumerate([*mail, *others]):
            files = [RawAttachment(name, name, kind, len(data), data) for name, data, kind in one["files"]]
            process_message(RawMessage(
                id=one["id"], subject=one["subject"], sender_name=one["sender"][0], sender_email=one["sender"][1], received_at=one["at"],
                body_text=one["body"], body_preview="", has_attachments=bool(files), attachments=files, internet_message_id=one["message_id"],
                conversation_id=one["conversation"], threading={"to": [ME[1]]},
            ), store, settings, Mailbox(), now=one["at"] + timedelta(minutes=5))
            if n % 250 == 249:
                print(f"  {n + 1} of {emails}, {time.monotonic() - begun:.0f} s", flush=True)
        rng = random.Random(3)
        today = services.board_day(store, settings)
        for one in mail:
            age = (now - one["at"]).days
            if rng.random() < (0.93 if age > 21 else 0.4 if age > 5 else 0.1):
                services.mark_done(store, one["id"], True)
            elif rng.random() < 0.03:
                later.put_away(store, one["id"], (today + timedelta(days=rng.randint(1, 9))).isoformat(), today)
        services.mark_done(store, "speed-kind-0-rest-done", True)
        run_overnight(store, settings)  # as every morning: codes, statements, holds, the digest
    # ``new-kinds`` is for ``same`` alone: what is timed is 100 ordinary emails.
    for name, new in (("new", letters(100, seed=8, until=now - timedelta(minutes=5), days=0.9, first_number=100_000)), ("new-kinds", other_kinds(until, turn=1))):
        (folder / name).mkdir()
        for one in new:
            (folder / name / f"{one['id']}.eml").write_bytes(as_eml(one))
    print(f"{store.count_emails()} emails and 100 new ones in {folder}, made in {time.monotonic() - begun:.0f} s")


# Asking a running CloseDesk ----------------------------------------------------------------------------------


class Desk:
    """A real CloseDesk, started as its launcher starts it, on a free port."""

    def __init__(self, folder: Path, src: Path) -> None:
        self.folder = folder
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        env = {**settings_for(folder), "PYTHONPATH": str(src)}
        self.begun = time.monotonic()
        self.process = subprocess.Popen(
            [sys.executable, "-m", "controller_inbox", "serve", "--port", str(self.port)], cwd=folder, env=env,
            stdout=subprocess.DEVNULL, stderr=(folder / "said.txt").open("ab"),
        )

    def ask(self, path: str, data: dict | None = None, *, form: dict | None = None) -> tuple[int, bytes, float]:
        """(status, what came back, seconds)."""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=300)
        headers = {"X-CloseDesk": "1", "Accept": "text/html,*/*"}
        body = None
        if data is not None:
            body, headers["Content-Type"] = json.dumps(data), "application/json"
        elif form is not None:
            body, headers["Content-Type"] = urlencode(form), "application/x-www-form-urlencoded"
        begun = time.perf_counter()
        try:
            conn.request("GET" if body is None else "POST", path, body=body, headers=headers)
            answer = conn.getresponse()
            said = answer.read()
        finally:
            conn.close()
        return answer.status, said, time.perf_counter() - begun

    def wait(self) -> None:
        while True:
            try:
                self.ask("/health")
                return
            except OSError:
                if self.process.poll() is not None:
                    raise SystemExit(f"CloseDesk didn't start: {(self.folder / 'said.txt').read_text()[-2000:]}") from None
                time.sleep(0.01)

    def json(self, path: str) -> dict:
        status, said, _ = self.ask(path)
        if status != 200:
            raise SystemExit(f"{path} answered {status}: {said[:300]!r}")
        return json.loads(said)

    def settle(self) -> None:
        """Until what CloseDesk works out by itself after a start is done: it takes no more of the processor."""
        time.sleep(12)
        before, quiet = -1.0, 0
        while quiet < 3:
            time.sleep(0.5)
            try:
                parts = Path(f"/proc/{self.process.pid}/stat").read_text().rsplit(")", 1)[1].split()
            except OSError:
                return  # only Linux says it here
            now = (int(parts[11]) + int(parts[12])) / os.sysconf("SC_CLK_TCK")
            quiet = quiet + 1 if now - before < 0.03 else 0
            before = now

    def megabytes(self, what: str = "VmRSS") -> float:
        try:
            text = Path(f"/proc/{self.process.pid}/status").read_text()
        except OSError:
            return 0.0  # only Linux says it here
        return int(re.search(rf"{what}:\s+(\d+)", text)[1]) / 1024

    def close(self) -> None:
        self.process.terminate()
        try:
            self.process.wait(20)
        except subprocess.TimeoutExpired:
            self.process.kill()


@contextmanager
def copy_of(folder: Path):
    """A copy to work on, removed after."""
    place = Path(tempfile.mkdtemp(prefix="closedesk-speed-", dir=folder.parent))
    try:
        for name in ("data", "inbox"):
            if (folder / name).exists():
                shutil.copytree(folder / name, place / name, dirs_exist_ok=True)
        yield place
    finally:
        shutil.rmtree(place, ignore_errors=True)


@contextmanager
def opened(folder: Path, src: Path):
    desk = Desk(folder, src)
    try:
        desk.wait()
        yield desk
    finally:
        desk.close()


def some_mail(desk: Desk) -> dict[str, str]:
    """An email of each kind to open: with a bill, with a workbook, a statement, talk about a bill, a plain one, a held one."""
    found: dict[str, str] = {}
    rows = desk.json("/api/mail?limit=500")["items"]
    for name, fits in {
        "bill": lambda row: row["subject"].startswith("Invoice ") and " from " in row["subject"],
        "talk": lambda row: row["subject"].startswith("RE: Invoice"),
        "workbook": lambda row: row["subject"].startswith("Budget"),
        "statement": lambda row: row["subject"].startswith("Statement"),
        "plain": lambda row: row["subject"].startswith("FYI"),
        "held": lambda row: row["subject"] == "Updated bank details",
    }.items():
        found[name] = next((row["id"] for row in rows if fits(row)), rows[0]["id"])
    return found


def pages(mail: dict[str, str]) -> dict[str, str]:
    """Every page that is timed: what is asked of the server for it."""
    return {
        "workspace: its page": "/app", "workspace: state": "/api/state", "workspace: Today": "/api/focus",
        "workspace: Important": "/api/mail?folder=important", "workspace: Reference": "/api/mail?folder=reference",
        "workspace: All mail": "/api/mail", "workspace: Later": "/api/later", "workspace: Tasks": "/api/tasks", "workspace: Bills to pay": "/api/bills",
        "workspace: Month-end": "/api/month-end", "workspace: AP coding": "/api/coding", "workspace: Fraud": "/api/fraud", "workspace: Digest": "/api/digest",
        "workspace: Search, one word": "/api/mail?q=statement", "workspace: Search, a sum": "/api/mail?q=" + quote("invoice $1,2"),
        "workspace: Search, in files": "/api/mail?q=" + quote("cost centre 17"),
        "workspace: Search, nothing": "/api/mail?q=zebra", "workspace: Ctrl+K": "/api/mail?q=har&order=starts&limit=8", "workspace: Settings": "/api/settings",
        **{f"workspace: an email ({kind})": f"/api/mail/{quote(key)}" for kind, key in mail.items()},
        "workspace: a file (PDF)": f"/api/mail/{quote(mail['bill'])}/files/1", "workspace: a file (workbook)": f"/api/mail/{quote(mail['workbook'])}/files/1/sheet",
        "classic: Today": "/", "classic: Important": "/folder/important", "classic: Reference": "/folder/reference", "classic: All mail": "/inbox", "classic: Search": "/inbox?q=statement",
        "classic: Bills to pay": "/bills", "classic: Month-end": "/month-end", "classic: Tasks": "/actions", "classic: AP coding": "/coding", "classic: Attachments": "/attachments",
        "classic: Fraud": "/fraud", "classic: Digest": "/digest", "classic: Settings": "/settings",
        **{f"classic: an email ({kind})": f"/inbox/{quote(key)}" for kind, key in mail.items()},
    }


QUESTIONS = ["What should I focus on today?", "What bills are due this week?", "How much do we owe Harbor Steel?", "Which invoices are on hold?", "Find the budget workbook"]
# Asked by ``same`` only.
RARER = ["How much do we owe Gulf Meridian?", "How much do we owe Fennel Trades?", "What do we owe Elm Supply?", "What did I mark done today?", "What is missing for month-end?",
         "Which bills came last month?", "Has Gulf Meridian sent their bill this month?", "What do we owe in total?", "What was filed today?"]


def middle(values: list[float]) -> float:
    return statistics.median(values)


def time_start(place: Path, src: Path, times: int, say) -> None:
    """From starting the program to a page to use."""
    with opened(place, src):
        pass
    for what, asked in (("workspace", ("/app", "/api/state", "/api/focus")), ("classic", ("/",))):
        up, shown = [], []
        for _ in range(times):
            with opened(place, src) as desk:
                up.append(time.monotonic() - desk.begun)
                for path in asked:
                    desk.ask(path)
                shown.append(time.monotonic() - desk.begun)
        if what == "workspace":
            say("start: CloseDesk answers", middle(up) * 1000, "ms")
        say(f"start: Today is here ({what})", middle(shown) * 1000, "ms")


def time_pages(desk: Desk, mail: dict[str, str], times: int, say, found: dict[str, float]) -> None:
    """Each page, at rest and after a change; questions; the memory it takes."""
    asked = pages(mail)
    # 3. Each page: at rest (asked again with nothing changed), and the first time after an email is marked done.
    rest: dict[str, float] = {}
    sizes: dict[str, int] = {}
    for name, path in asked.items():
        desk.ask(path)
        taken = [desk.ask(path) for _ in range(times)]
        if taken[0][0] != 200:
            print(f"  ({name}: {taken[0][0]})")
        rest[name], sizes[name] = middle([one[2] for one in taken]) * 1000, len(taken[0][1])
    changed: dict[str, list[float]] = {name: [] for name in asked}
    for _ in range(times):
        for turn, name in enumerate(asked):
            status, said, _ = desk.ask(f"/api/mail/{quote(mail['bill'])}/done", {"done": turn % 2 == 0})
            if status != 200:
                raise SystemExit(f"done: {status} {said[:200]!r}")
            changed[name].append(desk.ask(asked[name])[2])
    desk.ask(f"/api/mail/{quote(mail['bill'])}/done", {"done": False})
    for name in asked:
        say(name, rest[name], "ms", f"   after a change {middle(changed[name]) * 1000:>8,.1f} ms   {sizes[name] / 1024:>8,.0f} KB")
        found[f"{name}, after a change (ms)"] = round(middle(changed[name]) * 1000, 1)
        found[f"{name} (KB)"] = round(sizes[name] / 1024, 1)
    for path, data in ((f"/api/mail/{quote(mail['bill'])}/done", "done"),):
        say("press Done", middle([desk.ask(path, {data: n % 2 == 0})[2] for n in range(times * 2)]) * 1000, "ms")
    for question in QUESTIONS:
        say(f"ask: {question}", middle([desk.ask("/chat", {"message": question})[2] for _ in range(times)]) * 1000, "ms")
    say("memory after the pages", desk.megabytes(), "MB")


def time_mail(desk: Desk, folder: Path, mail: dict[str, str], say, found: dict[str, float]) -> None:
    """Reading 100 new emails, how long a page takes meanwhile, and the memory after a long day."""
    asked = pages(mail)
    # 2. Reading 100 new emails, and how long a page takes meanwhile.
    incoming = Path(desk.json("/api/state")["drop_folder"])
    incoming.mkdir(parents=True, exist_ok=True)
    for file in (folder / "new").iterdir():
        shutil.copy(file, incoming)
    waits: list[float] = []
    over = threading.Event()

    def meanwhile() -> None:
        paths = ["/api/focus", "/api/mail?folder=important", f"/api/mail/{quote(mail['bill'])}", "/api/bills"]
        while not over.is_set():
            for path in paths:
                waits.append(desk.ask(path)[2])
                over.wait(0.4)

    before = desk.json("/api/mail?limit=1")["total"]
    begun = time.monotonic()
    desk.ask("/api/process", {})
    reader = threading.Thread(target=meanwhile)
    reader.start()
    imported = 0.0
    while (job := desk.json("/api/state")["job"])["state"] == "running":
        if job["stage"] not in ("starting", "updating", "importing") and not imported:
            imported = time.monotonic() - begun
        time.sleep(0.1)
    whole = time.monotonic() - begun
    over.set()
    reader.join()
    if job["state"] != "done" or desk.json("/api/mail?limit=1")["total"] < before + 100:
        raise SystemExit(f"The new mail wasn't read: {job}")
    say("read 100 new emails: the mail is in", (imported or whole) * 1000, "ms")
    say("read 100 new emails: all of it", whole * 1000, "ms")
    say("a page meanwhile, the middle one", middle(waits) * 1000, "ms", f"   the slowest {max(waits) * 1000:,.0f} ms, of {len(waits)} asked for one after another")
    # A version that freezes answers few pages, so the middle one alone can look better than it was.
    found["pages answered meanwhile"] = len(waits)
    found["a page meanwhile, the slowest (ms)"] = round(max(waits) * 1000, 1)
    # 4. A long day: every page 20 more times, with changes between.
    say("memory after reading mail", desk.megabytes(), "MB")
    for turn in range(20):
        desk.ask(f"/api/mail/{quote(mail['bill'])}/done", {"done": turn % 2 == 0})
        for path in asked.values():
            desk.ask(path)
    say("memory after a long day", desk.megabytes(), "MB")
    say("memory, the most it had", desk.megabytes("VmHWM"), "MB")


def time_it(folder: Path, src: Path, *, times: int, only: str, draw: bool, out: Path | None) -> None:
    found: dict[str, float] = {}

    def say(name: str, value: float, unit: str, more: str = "") -> None:
        found[f"{name} ({unit})"] = round(value, 1)
        print(f"{name:<48}{value:>10,.1f} {unit}{more}", flush=True)

    with copy_of(folder) as place:
        if only in ("", "start"):
            time_start(place, src, times, say)
        if only != "start":
            with opened(place, src) as desk:
                mail = some_mail(desk)
                if only != "mail":
                    desk.settle()
                    if only != "draw":
                        time_pages(desk, mail, times, say, found)
                    if draw or only == "draw":
                        for name, value in drawn(desk, mail, times).items():
                            say(name, value, "ms")
                if only in ("", "mail"):
                    time_mail(desk, folder, mail, say, found)
        say("disk: the database", sum(file.stat().st_size for file in (place / "data").glob("closedesk.db*")) / 1048576, "MB")
    if out:
        out.write_text(json.dumps(found, indent=1), encoding="utf-8")


def drawn(desk: Desk, mail: dict[str, str], times: int) -> dict[str, float]:
    """How long from asking for a page until it stands in the browser: its last request answered and what it shows drawn."""
    from playwright.sync_api import sync_playwright

    bill = quote(mail["bill"])
    wanted = {
        "workspace": {"Today": "/app", "All mail": "/app/all", "Bills to pay": "/app/bills", "Month-end": "/app/month-end", "Search": "/app/all?q=statement", "an email": f"/app/mail/{bill}?in=all"},
        "classic": {"Today": "/", "All mail": "/inbox", "Bills to pay": "/bills", "Month-end": "/month-end", "an email": f"/inbox/{bill}"},
    }
    found = {}
    path = os.environ.get("CLOSEDESK_CHROMIUM")
    with sync_playwright() as p:
        browser = p.chromium.launch(**({"executable_path": path} if path else {}))
        for view, names in wanted.items():
            for name, url in names.items():
                taken = []
                for _ in range(times + 1):
                    page = browser.new_page(viewport={"width": 1440, "height": 900})
                    page.goto(f"http://127.0.0.1:{desk.port}{url}", wait_until="load")
                    # The last thing the page grew by: nothing is added for half a second.
                    taken.append(page.evaluate(
                        """() => new Promise((done) => {
                            let last = performance.now(), timer;
                            const settled = () => requestAnimationFrame(() => done(last));
                            const again = () => { clearTimeout(timer); timer = setTimeout(settled, 500); };
                            new MutationObserver(() => { requestAnimationFrame(() => { last = performance.now(); }); again(); })
                                .observe(document.documentElement, { childList: true, subtree: true });
                            again();
                        })"""
                    ))
                    page.close()
                found[f"drawn: {name} ({view})"] = middle(taken[1:])
        browser.close()
    return found


# Whether two versions show the same --------------------------------------------------------------------------

# What differs between any two runs of one version: random words, the clock, this run's folder, port and its files' marks.
RUNS = [
    (re.compile(rb'"(version|whose|run|token|undo|static_version|checked_at|generated_at|finished_at)": ?("[^"]*"|\{[^}]*\})'), b'"\\1":"-"'),
    (re.compile(rb"/static/ui/[0-9a-f]{8,}/"), b"/static/ui/-/"), (re.compile(rb"\?v=[0-9a-f]+"), b"?v=-"),
    (re.compile(rb"closedesk-speed-\w+"), b"-"), (re.compile(rb"127\.0\.0\.1:\d+"), b"-"),
    (re.compile(rb'"folder": ?"[^"]*"(?=, ?"shortcut")'), b"-"),
    # When a mark was made, but for its day: the two were asked a few thousandths of a second apart.
    (re.compile(rb'("marked_at": ?"\d{4}-\d\d-\d\d)T[^"]*"'), rb'\1"'),
]


def plain(said: bytes) -> bytes:
    for pattern, instead in RUNS:
        said = pattern.sub(instead, said)
    return said


MADE_ID = re.compile(rb"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])")


def alike(one: bytes, two: bytes) -> tuple[bytes, bytes]:
    """The ids either version made up on its own (a task's), written as the first, second... of its page."""
    found = [dict.fromkeys(MADE_ID.findall(said)) for said in (one, two)]
    out = []
    for said, own, others in ((one, found[0], found[1]), (two, found[1], found[0])):
        numbers = {key: b"new-%d" % n for n, key in enumerate(key for key in own if key not in others)}
        out.append(MADE_ID.sub(lambda match, numbers=numbers: numbers.get(match[0], match[0]), said))
    return out[0], out[1]


def same(folder: Path, src: Path, other: Path) -> int:
    """Start both versions on a copy each, do the same things in both, and compare every page after each of them."""
    differ = 0
    with copy_of(folder) as one, copy_of(folder) as two, opened(one, src) as new, opened(two, other) as old, ThreadPoolExecutor(2) as pool:
        both = (new, old)
        time.sleep(3)
        mail = some_mail(new)
        rows = new.json("/api/mail?limit=500")["items"]
        ids = [row["id"] for row in rows]
        paths = {**pages(mail), "day": "/api/day", "digests": "/digests", "bills.csv": "/bills.csv", "month-end.csv": "/month-end.csv", "actions.csv": "/export/actions.csv",
                 "done": "/folder/important?done=1", "tasks done": "/api/tasks?status=done", "calendar": "/api/calendar", "coding all": "/api/coding?status=all",
                 "vendors": "/api/vendors?q=har", "today, all": "/?all=1", "review": "/api/mail?flag=needs_review", "later, classic": "/later",
                 **{f"more mail {n}": f"/api/mail?limit=500&offset={n * 500}" for n in range(1, 4)},
                 **{f"{kind}'s related mail": f"/api/trace/{quote(key)}" for kind, key in mail.items()}}
        last_month = datetime.now().replace(day=1) - timedelta(days=1)
        paths |= {"last month's end": f"/api/month-end?month={last_month:%Y-%m}", "last month's end.csv": f"/month-end.csv?month={last_month:%Y-%m}"}
        # The rarer bills: their emails, and their vendors.
        every = [row["id"] for at in range(0, new.json("/api/mail?limit=1")["total"], 500) for row in new.json(f"/api/mail?limit=500&offset={at}")["items"]]
        kinds = [key for key in every if key.startswith("speed-kind-")]
        paths |= {f"email {key}": f"/api/mail/{quote(key)}" for key in kinds} | {f"classic email {key}": f"/inbox/{quote(key)}" for key in kinds}
        paths |= {f"vendor {name}": f"/api/vendor/{name}.example" for name in ("fenneltrades", "tarnmasonry", "gulfmeridian", "carthageparts", "elmsupply", "oakhurstglass", "birchwoodpaint",
                                                                               "hazelpackaging", "larchwater", "cobaltprinting", "willowleasing", "aspenalarm", "rowanstorage")}
        # A spread of emails beside the ones above.
        some = random.Random(5).sample(ids, min(25, len(ids)))
        paths |= {f"email {key}": f"/api/mail/{quote(key)}" for key in some} | {f"classic email {key}": f"/inbox/{quote(key)}" for key in some[:8]}

        def compare(after: str) -> None:
            nonlocal differ
            wrong = []
            for name, path in paths.items():
                answers = [(status, plain(said)) for status, said, _ in pool.map(lambda desk: desk.ask(path), both)]
                answers = [(status, said) for (status, _), said in zip(answers, alike(answers[0][1], answers[1][1]))]
                if answers[0] != answers[1]:
                    wrong.append(name)
                    lines = [answer[1].decode(errors="replace").replace(",", ",\n").splitlines() for answer in answers]
                    shown = [line for line in difflib.unified_diff(lines[1], lines[0], "before", "now", lineterm="", n=1)][:12]
                    print(f"  {name} ({path}): {answers[1][0]} before, {answers[0][0]} now\n    " + "\n    ".join(line[:240] for line in shown))
            differ += len(wrong)
            print(f"{after:<40}{len(paths)} pages, {len(wrong)} differ", flush=True)

        def do(what: str, path: str, data: dict | None = None, form: dict | None = None) -> None:
            answers = list(pool.map(lambda desk: desk.ask(path, data, form=form), both))
            if answers[0][0] != answers[1][0] or answers[0][0] >= 400:
                print(f"  {what} answered {answers[1][0]} before, {answers[0][0]} now: {answers[0][1][:200]!r}")
            for desk in both:
                while desk.json("/api/state")["job"]["state"] == "running":
                    time.sleep(0.1)
            compare(what)

        bill, talk, held = (quote(mail[kind]) for kind in ("bill", "talk", "held"))
        listed = [row for group in new.json("/api/bills")["groups"] for row in group["bills"]]
        tasks = new.json(f"/api/mail/{bill}")["tasks"]
        tomorrow = (datetime.now() + timedelta(days=2)).date().isoformat()
        for desk in both:  # the statements and holds are checked beside the first pages
            for path in paths.values():
                desk.ask(path)
        compare("as it opens")
        compare("asked again")
        do("marked done", f"/api/mail/{bill}/done", {"done": True})
        do("done taken back", f"/api/mail/{bill}/done", {"done": False})
        if tasks:
            do("a task ticked", f"/api/tasks/{quote(tasks[0]['id'])}", {"status": "done"})
            do("the task opened again", f"/api/tasks/{quote(tasks[0]['id'])}", {"status": "open"})
        do("put away until later", f"/api/mail/{talk}/later", {"until": tomorrow})
        do("later taken back", f"/api/mail/{talk}/later", {"undo": True})
        if listed:
            first, second = listed[0], listed[-1]
            do("a bill on hold", "/api/bills/pay", {"id": first["id"], "bill": first["key"], "state": "hold", "reason": "short delivery"})
            do("a bill OK'd", "/api/bills/pay", {"id": first["id"], "bill": first["key"], "state": "ok", "who": "Mike Reyes"})
            do("a bill paid", "/api/bills/mark", {"id": second["id"], "bill": second["key"], "mark": "done"})
            do("paid taken back", "/api/bills/mark", {"id": second["id"], "bill": second["key"], "mark": ""})
        # Bills marked done, and kept to pay or put back; one of two in an email; a sum in dinars; and what is left of a bill.
        done, kept = f"/api/mail/{bill}/done", f"/api/mail/{bill}/keep-to-pay"
        do("a bill's email done again", done, {"done": True})
        do("its bill kept to pay", kept, {})
        for name in ("two", "pages", "dinars", "whole", "rest", "again"):
            key = f"speed-kind-0-{name}"
            theirs = [row for group in new.json("/api/bills")["groups"] for row in group["bills"] if row["id"] == key]
            if len(theirs) != {"two": 2, "pages": 3}.get(name, 1):
                differ += 1
                print(f"  {key} brings {len(theirs)} bills: what it is here for isn't compared")
            if len(theirs) > 1:
                do(f"{name}: one bill done", "/api/bills/mark", {"id": key, "bill": theirs[0]["key"], "mark": "done"})
                do(f"{name}: another not a bill", "/api/bills/mark", {"id": key, "bill": theirs[1]["key"], "mark": "not_bill"})
                for row in theirs[:2]:
                    do(f"{name}: put back", "/api/bills/mark", {"id": key, "bill": row["key"], "mark": ""})
            do(f"{name}: done", f"/api/mail/{key}/done", {"done": True})
            do(f"{name}: kept to pay", f"/api/mail/{key}/keep-to-pay", {})
            do(f"{name}: done again", f"/api/mail/{key}/done", {"done": True})
            do(f"{name}: put back", "/api/bills/mark", {"id": key, "bill": theirs[0]["key"] if theirs else "", "mark": ""})
        # What came twice, or is asked for again, or comes every month under one number: done one by one, and put back whole.
        for name, more in (("twice", "twice-again"), ("reminder", "asked-for"), ("account", "account-next"), ("corrected", "correction"), ("replaced", "replaces"), ("cancelled", "cancels")):
            for one in (name, more):
                do(f"{one}: done", f"/api/mail/speed-kind-0-{one}/done", {"done": True})
            lately = [row for row in new.json("/api/bills")["lately"]["bills"] if row["id"] in (f"speed-kind-0-{name}", f"speed-kind-0-{more}")]
            # One row for the two, but where the two are two bills, or one of them no bill at all.
            if len(lately) != (1 if name in ("twice", "reminder", "cancelled") else 2):
                differ += 1
                print(f"  {name} and {more} are {len(lately)} rows of what was marked done: what they are here for isn't compared")
            for row in lately:
                do(f"{row['id'].removeprefix('speed-kind-0-')}: put back whole", "/api/bills/mark", {"id": row["id"], "bill": row["key"], "mark": "", "copies": True})
            for one in (name, more):
                if new.json(f"/api/mail/speed-kind-0-{one}")["done"]:
                    do(f"{one}: not done", f"/api/mail/speed-kind-0-{one}/done", {"done": False})
        do("dinars on hold", "/api/bills/pay", {"id": "speed-kind-0-dinars", "bill": "", "state": "hold", "reason": "wrong rate"})
        do("dinars OK'd", "/api/bills/pay", {"id": "speed-kind-0-dinars", "bill": "", "state": "ok", "who": "Mike Reyes"})
        do("said to be another bill", "/api/mail/speed-kind-0-again/copy", {"answer": "different"})
        # The others done, from a folder's list and from Today's line, and taken back.
        for folder_name in ("reference", "informational"):
            others = [row["id"] for row in new.json(f"/api/mail?folder={folder_name}&limit=500")["items"] if row["closable"]]
            if others:
                do(f"{folder_name}: the others done", "/api/today/filed/done", {"ids": others, "folder": True})
                do(f"{folder_name}: taken back", "/api/today/filed/done", {"undo": others})
        others = new.json("/api/focus")["today"]["came_in"]["closable"]
        do("Today: the others done", "/api/today/filed/done", {"ids": others})
        do("Today: taken back", "/api/today/filed/done", {"undo": True})
        page = new.json("/api/month-end")
        if rows := [row for section in page["sections"] for row in section["rows"]]:
            do("a row of Month-end ticked", "/api/month-end/mark", {"month": page["month"], "item": rows[0]["item"], "ticked": True, "note": "asked them"})
        do("said to be fraud", f"/api/mail/{bill}/fraud", {"choice": "fraud"})
        do("said to be safe", f"/api/mail/{bill}/fraud", {"choice": "safe", "release": True})
        do("a held one released", f"/api/mail/{held}/fraud", {"choice": "safe", "release": True})
        do("a sender trusted", f"/api/mail/{talk}/fraud", {"choice": "safe:sender", "release": True})
        do("filed as something else", f"/api/mail/{talk}/category", {"category": "reply_needed", "reason": "asks me"})
        do("the time zone", "/api/settings/timezone", {"zone": "Asia/Tokyo"})
        # At no hour is it the same day in these two: each page is worked out for another day than before.
        do("a day behind", "/api/settings/timezone", {"zone": "Pacific/Pago_Pago"})
        do("a day ahead", "/api/settings/timezone", {"zone": "Pacific/Kiritimati"})
        do("the time zone back", "/api/settings/timezone", {"zone": "auto"})
        do("the general profile", "/api/settings/profile", {"profile": "general"})
        do("the finance profile", "/api/settings/profile", {"profile": "finance"})
        for name, said in (("new", "100 new emails read"), ("new-kinds", "bills of the rarer kinds read")):
            for desk in both:
                incoming = Path(desk.json("/api/state")["drop_folder"])
                incoming.mkdir(parents=True, exist_ok=True)
                for file in (folder / name).iterdir():
                    shutil.copy(file, incoming)
            do(said, "/api/process", {})
        do("the digest written again", "/api/digest/rebuild", {})
        ended = f"{last_month:%B}"
        asked = [*QUESTIONS, *RARER, *(f"Has {who} billed us for {ended}?" for who in ("Willow Leasing", "Aspen Alarm", "Rowan Storage", "Larch Water")),
                 "What did Cobalt Printing bill us this month?", f"What did Cobalt Printing bill us in {ended}?", f"What is missing for {ended}?", f"Can we close {ended}?"]
        for question in asked:
            paths_said = [re.sub(rb'"(id|chat|chat_id|at|seconds|answer_id|turn)": ?("[^"]*"|[\d.]+)', b"", desk.ask("/chat", {"message": question})[1]) for desk in both]
            if paths_said[0] != paths_said[1]:
                differ += 1
                print(f"  the answer to {question!r} differs:\n    before {paths_said[1][:600]!r}\n    now    {paths_said[0][:600]!r}")
        print(f"{len(asked)} questions answered")
    print("the same, to the letter" if not differ else f"{differ} differ")
    return 1 if differ else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=["make", "time", "same"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--emails", type=int, default=5000)
    parser.add_argument("--times", type=int, default=5, help="how many times each is taken")
    parser.add_argument("--src", type=Path, default=SRC, help="the version of the code to time")
    parser.add_argument("--other", type=Path, help="the version to compare with")
    parser.add_argument("--only", choices=["start", "pages", "draw", "mail"], default="", help="one part of the timing")
    parser.add_argument("--draw", action="store_true", help="also time pages in a browser")
    parser.add_argument("--out", type=Path, help="also write the numbers to this file (JSON)")
    args = parser.parse_args()
    folder, src = args.folder.resolve(), args.src.resolve()
    if args.what == "make":
        sys.path.insert(0, str(src))
        make(folder, args.emails)
        return 0
    if args.what == "same":
        if not args.other:
            parser.error("same needs --other: the src folder of the version to compare with")
        return same(folder, src, args.other.resolve())
    time_it(folder, src, times=args.times, only=args.only, draw=args.draw, out=args.out.resolve() if args.out else None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
