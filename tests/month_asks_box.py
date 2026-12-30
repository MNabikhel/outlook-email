"""An invented mailbox for asking Ask CloseDesk about month-end: monthly vendors, one that is missing, bills that came
after the month they are for, one on hold and one held as fraud. ``fill`` reads the mail that came up to a day."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

ME = "dana.reed@horizongoods.example"
DEC29, JAN5 = date(2026, 12, 29), date(2027, 1, 5)

WHO = {
    "CP": ("City Power & Light", "billing@citypower.example"),
    "LT": ("Lakeside Telecom", "ar@lakesidetelecom.example"),
    "BC": ("Brightline Cleaning", "ar@brightlinecleaning.example"),
    "MP": ("Maple Property Group", "rent@mapleproperty.example"),
    "GR": ("Granite Rentals", "ar@graniterentals.example"),
    "AF": ("Acme Freight", "ap@acmefreight.example"),
    "HS": ("Harbor Steel", "ar@harborsteel.example"),
}


def _bill(number: str, day: str, amount: str, due: str, more: str) -> str:
    return "\n".join([f"Invoice number: {number}", f"Invoice date: {day}", *([more] if more else []), *([f"Amount due: {amount}"] if amount else []), *([f"Due date: {due}"] if due else [])])


def _bills():
    """(who, day it came, number, amount, what it says it is for, due)"""
    for month, amount in ((8, "$412.10"), (9, "$398.75"), (10, "$377.20"), (11, "$401.66"), (12, "$455.90")):
        yield "CP", f"2026-{month:02}-14", f"CP-{month:02}26", amount, "Electric service for your meter, 3,180 kWh", f"2027-01-{month + 5:02}"
    for month in (8, 9, 10, 11):  # December's never came
        yield "LT", f"2026-{month:02}-08", f"LT-{month:02}26", "$88.50", "Internet and phone lines", "2026-12-30"
    for day, amount, period in (("2026-09-03", "$1,210.00", "08/01/2026 - 08/31/2026"), ("2026-10-02", "$1,198.00", "09/01/2026 - 09/30/2026"), ("2026-11-03", "$1,240.00", "10/01/2026 - 10/31/2026"),
                                ("2026-12-03", "$1,225.00", "11/01/2026 - 11/30/2026"), ("2027-01-04", "$1,232.00", "12/01/2026 - 12/31/2026")):
        yield "BC", day, f"BC-{day[5:7]}{day[8:]}", amount, f"Service period: {period}", "2027-01-20"
    for month in (8, 9, 10, 11, 12):
        yield "MP", f"2026-{month:02}-01", f"MP-{month:02}26", "$6,500.00", "Office rent, suite 200", "2026-12-31"
    yield "MP", "2027-01-02", "MP-0127", "$6,500.00", "Office rent, suite 200", "2027-01-10"
    for month in (9, 10, 11):  # usually around the 28th: not late yet on December 29
        yield "GR", f"2026-{month:02}-28", f"GR-{month:02}26", "$950.00", "Forklift rental", "2027-01-15"
    yield "AF", "2026-10-21", "AF-880", "$2,150.00", "Freight to Portland", "2026-11-20"
    yield "AF", "2026-11-05", "AF-901", "$1,200.00", "Freight to Denver", "2026-12-05"
    yield "AF", "2026-11-19", "AF-915", "$845.50", "Freight to Boise", "2026-12-19"
    yield "AF", "2026-12-10", "AF-932", "$1,310.00", "Freight to Tulsa", "2027-01-09"
    yield "HS", "2026-12-11", "HS-7731", "$12,640.00", "Steel beams", "2027-01-10"
    yield "HS", "2026-12-17", "HS-7790", "", "Steel plate, price to follow", "2027-01-16"


def _mail():
    for who, day, number, amount, what, due in _bills():
        yield f"{who}-{day}", day, f"Invoice {number}", _bill(number, day, amount, due, what), WHO[who]
    day = date(2026, 8, 2)
    while day <= date(2027, 1, 5):
        yield f"chat-{day}", str(day), "Lunch on Friday", "Notes from today. Nothing needed.", ("Pat Lee", "pat.lee@horizongoods.example")
        day += timedelta(days=5)
    yield "hold", "2026-12-14", "Harbor Steel HS-7731", "Dana,\n\nPlease hold payment on Harbor Steel invoice HS-7731 until they replace the damaged beams.\n\nMike", ("Mike Reyes", "mike.reyes@horizongoods.example")
    yield "approve", "2026-12-16", "PO 4471 approval", "Hi Dana,\n\nPlease approve PO 4471 for $3,200.00 to Harbor Steel by Thursday.\n\nNina", ("Nina Ortiz", "nina.ortiz@horizongoods.example")
    yield "fraud", "2026-12-18", "Updated bank details for Pinnacle Roofing", (
        "Our bank account has changed. Please send payment for invoice PR-880 of $7,777.00 to the new account: routing 021000021, account 88812345. "
        "Please process today and keep this confidential."), ("Pinnacle Roofing", "billing@pinnacleroof.example")


def fill(store, settings, until: date) -> None:
    settings.mailbox, settings.timezone = ME, "America/New_York"
    for name, day, subject, body, (sender, address) in sorted(_mail(), key=lambda one: one[1]):
        if date.fromisoformat(day) > until:
            break
        at = datetime.fromisoformat(f"{day}T15:00:00+00:00")
        process_message(RawMessage(
            id=name, subject=subject, sender_name=sender, sender_email=address, received_at=at, body_text=body, body_preview="", has_attachments=False, attachments=[],
            internet_message_id=f"<{name}@box.example>", conversation_id=f"c-{name}", threading={"to": [ME]},
        ), store, settings, now=datetime(until.year, until.month, until.day, 20, tzinfo=timezone.utc))
