"""What a careful reader found wrong in the month-end answers of Ask CloseDesk: a day read as a year, our own billing
taken for theirs, a "no bills" for a month from before the mail starts, a "Yes" the Month-end page doesn't bear out."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

import month_asks_box as box
from controller_inbox import month_asks, month_end
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from test_month_asks import JAN5, ask, of, on, read  # noqa: F401  (the fixtures)

CITY, BOLT, METRO, BLUE = ("City Power & Light", "billing@citypower.example"), ("Bolt Electric", "ar@boltelectric.example"), ("Metro Utilities", "billing@metroutilities.example"), ("Blue Water Rentals", "ar@bluewater.example")
ACME, MAPLE, LAKE, BRIGHT = box.WHO["AF"], box.WHO["MP"], box.WHO["LT"], box.WHO["BC"]
FLEET, MARTIN = ("Fleet Fuel Co", "ar@fleetfuel.example"), ("Martin Paving", "ar@martinpaving.example")


@pytest.fixture
def mailbox(store, settings):
    """Fill it with bills (day, number, amount, vendor, what for) and ask it on a day."""
    settings.mailbox, settings.timezone = box.ME, "America/New_York"

    def mailbox(today, bills, starts="2026-06-02"):
        mail = [(str(date.fromisoformat(starts) + timedelta(days=4 * n)), f"chat{n}", "Lunch on Friday", "Notes from today.", ("Pat Lee", "pat.lee@horizongoods.example")) for n in range(150)]
        for day, number, amount, who, what in bills:
            due = date.fromisoformat(day) + timedelta(days=30)
            mail.append((day, number, f"Invoice {number}", box._bill(number, day, amount, str(due), what), who))
        for day, name, subject, body, (sender, address) in sorted(mail):
            if date.fromisoformat(day) <= today:
                process_message(RawMessage(
                    id=name, subject=subject, sender_name=sender, sender_email=address, received_at=datetime.fromisoformat(f"{day}T15:00:00+00:00"), body_text=body, body_preview="", has_attachments=False,
                    attachments=[], internet_message_id=f"<{name}@box.example>", conversation_id=f"c-{name}", threading={"to": [box.ME]},
                ), store, settings, now=datetime(today.year, today.month, today.day, 20, tzinfo=timezone.utc))

        def said(question, earlier=None):
            told = month_asks.answer(store, settings, question, today, earlier=earlier)
            return told.text if told else ""
        return said

    return mailbox


def monthly(prefix, who, day, amount, what, months=(8, 9, 10, 11)):
    return [(f"2026-{month:02}-{day:02}", f"{prefix}-{month:02}26", amount, who, what) for month in months]


# Which question it is ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("question", [
    # A day is no year.
    "what did acme bill us on december 24?", "who hasn't billed us as of december 29?", "did acme bill us 12/24?", "which bills came after december 25?", "can we close by january 22?", "what's missing for 12/15?",
    # What we billed, or what they got.
    "was acme billed for december?", "has acme been invoiced for december?", "how much was acme billed in december?", "has everyone been billed for december?", "who hasn't received their december invoice?",
    "did everyone get their december bill?", "what did we charge acme for december?", "did they bill acme in december?", "has acme's december invoice gone out?", "was acme's december invoice sent?", "is acme waiting for a bill?",
    # We are the late ones, or they chase us.
    "are we late on any bills?", "which vendors are we behind with?", "who is chasing us for december?", "who is waiting on december bills?",
    # Turned round, or all but one.
    "what isn't missing for december?", "which bills didn't come late in december?", "what doesn't belong to december?", "which vendors never billed us?", "what did everyone but acme bill us in december?",
    # More than the month it names.
    "who hasn't billed us since november?", "did acme freight bill us before december?", "did acme freight bill us after november?", "what's missing before december?", "which december bills came in november?", "what came in december for november and october?",
    # The email that is open.
    "should i accrue this bill?", "is this ready to close?", "is this the missing bill?", "does this belong to december?", "is this acme's december bill?", "Acme sent a bill. Is it for december?",
    # April, June and Jan are people.
    "what is April waiting for?", "is Jan missing anything?", "do i need to chase June?", "remind Jan to send the bills", "we are waiting on jan", "is April ready?", "did april send the acme invoice?",
    # Told to do it, said, or still to come.
    "send me the acme bill", "can i get the acme bill?", "acme never bills us in december", "i closed december", "december is closed", "will acme bill us in january?",
    # Something else of the bill, or of the month.
    "did the electric bill go up in december?", "what is acme's december invoice number?", "is the acme bill for december?", "who isn't coming in december?", "what should i expect in january?", "what do i need to do this month?",
    "what closed last month?", "what do i do after closing december?", "what got done in december?", "what is an accrual?", "what did we accrue in december?", "what's the cutoff date for december?", "which december bills did we post in january?",
    "is something missing on the december invoice?", "do the december bills match?", "did acme change the december invoice?", "which vendors are we writing to?",
])
def test_another_question_goes_on_as_typed(read, question):  # noqa: F811
    assert read(question) == []


@pytest.mark.parametrize("before, question", [
    ("what did acme bill us last month?", "and our invoices to harbor?"), ("what's missing for december?", "and our bill to acme?"), ("what's missing for december?", "ok i'll chase them"), ("what's missing for december?", "but lakeside sent it"),
    ("what's missing for december?", "and lakeside's phone number?"), ("what's missing for december?", "and who is not in today?"), ("what's missing for december?", "and what came in december?"), ("has the electric bill come?", "and is that for november?"),
    ("can I close december?", "ok close it"),
])
def test_what_is_said_next_may_be_of_something_else(read, before, question):  # noqa: F811
    assert read(question, earlier=[before]) == []


@pytest.mark.parametrize("question, kind, months", [
    ("what was missing the month before december?", "missing", ["2026-11"]), ("what did acme bill us the month before december?", "billed", ["2026-11"]), ("what did acme bill us last january?", "billed", ["2026-01"]),
    ("which bills came late for november and december?", "late", ["2026-11", "2026-12"]), ("what's missing for q4 2026?", "missing", ["2026-12", "2026-11", "2026-10"]), ("do we have all the bills for december?", "missing", ["2026-12"]),
    ("what did acme bill us since october?", "billed", ["2027-01", "2026-12", "2026-11", "2026-10"]), ("is lakeside missing for december?", "came", ["2026-12"]), ("which bills dated december came in january?", "late", ["2026-12"]),
    ("what's missing for dec 26?", "missing", ["2026-12"]),  ("which vendors haven't sent their december invoices yet?", "missing", ["2026-12"]), ("which bills came after december 31 for december?", "late", ["2026-12"]),
])
def test_the_month_that_is_meant(read, question, kind, months):  # noqa: F811
    assert of(read(question)) == [(kind, months)]


# Whose bill it is ------------------------------------------------------------------------------------------------------


def test_the_electric_bill_is_the_one_for_electricity(mailbox):
    said = mailbox(JAN5, [*monthly("CP", CITY, 14, "$410.00", "Electric service, 3,180 kWh"), ("2026-12-07", "BE-2", "$7,100.00", BOLT, "Wiring, second floor"),
                          *monthly("MU", METRO, 10, "$61.00", "Water service, 4,000 gallons"), ("2026-12-10", "BW-2", "$320.00", BLUE, "Pump hire")])
    for question, vendor in (("has the electric bill come for december?", "City Power & Light"), ("has the water bill come for december?", "Metro Utilities")):
        told = said(question)
        assert f"Read as **{vendor}**" in told and "No. No invoice" in told and "Month-end lists it as missing" in told and "Yes" not in told, told


def test_a_name_a_letter_off_is_said(mailbox):
    said = mailbox(JAN5, [("2026-12-08", "MT-1", "$3,000.00", MARTIN, "Paving")])
    assert "Read as **Martin Paving**" in said("did marlin bill us for december?")
    assert said("did martin bill us for december?").startswith("Yes. ")


# The page and the chat say the same ------------------------------------------------------------------------------------


def test_a_yes_also_says_what_the_page_still_waits_for(mailbox, store, settings):
    rent = [(f"2026-{month:02}-29", f"MP-{month + 1:02}", "$6,500.00", MAPLE, f"Office rent for {date(2026, month + 1, 1):%B %Y}") for month in (7, 8, 9, 10, 11)]
    today = date(2027, 1, 20)
    said = mailbox(today, rent)
    assert [row["vendor"] for row in month_end.board(store, settings, today, date(2026, 12, 1))["expected"]] == ["Maple Property Group"]
    told = said("has the rent bill come for december?")
    assert "Yes." in told and "Month-end lists another from them as missing: usually here around Dec 29." in told, told


def test_a_bill_that_comes_the_month_after_is_on_that_months_page(mailbox):
    bills = [(f"2026-{month:02}-03", f"BC-{month:02}", "$1,210.00", BRIGHT, f"Service period: {month - 1:02}/01/2026 - {month - 1:02}/28/2026") for month in (8, 9, 10, 11, 12)]
    told = mailbox(date(2027, 1, 20), bills)("has the cleaning bill come for december?")
    assert "No. No invoice" in told and "For January, Month-end lists it as missing: usually here around Jan 3." in told, told


def test_the_months_from_before_the_mail_starts_are_not_told_as_empty(mailbox):
    said = mailbox(JAN5, [("2026-12-28", "CP-1", "$400.00", CITY, "Electric service, 3,180 kWh")], starts="2026-12-24")
    for question in ("what did city power bill us in november?", "has the electric bill come for november?"):
        told = said(question)
        assert "The mail here starts Dec 24, 2026." in told and "No. No" not in told, told
    assert "for December 2025 is in your mail" in said("did city power bill us in december 2025?")
    note = said("write me a note on what's open for october")
    assert "needs three months of mail" in note and "Nothing on the page is open" not in note, note
    assert "can't tell who is missing" in said("can i close october?")


def test_a_month_further_back_than_thirteen_is_read(mailbox):
    said = mailbox(JAN5, [("2025-10-10", "AF-1", "$900.00", ACME, "Freight"), ("2025-11-10", "AF-2", "$950.00", ACME, "Freight"), ("2026-12-10", "AF-9", "$990.00", ACME, "Freight")], starts="2025-08-02")
    told = said("what did acme freight bill us in october 2025, and november 2025?")
    assert "AF-1 $900.00" in told and "AF-2 $950.00" in told and "no bills" not in told, told
    assert "AF-2 $950.00" in said("has acme freight billed us for november 2025?")


def test_the_month_to_come_asked_for_near_its_start(mailbox):
    rent = [(f"2026-{month:02}-29", f"MP-{month + 1:02}", "$6,500.00", MAPLE, f"Office rent for {date(2026 + month // 12, month % 12 + 1, 1):%B %Y}") for month in (9, 10, 11, 12)]
    said = mailbox(date(2026, 12, 30), rent)
    assert "Yes. " in said("has the january rent bill come?") and "MP-13" in said("has the january rent bill come?")
    assert "January 2027" in said("what did maple bill us for january?") and "Came before, for January: MP-13 $6,500.00" in said("what did maple bill us for january?")


def test_what_came_that_month_for_another_is_told_too(ask):  # noqa: F811
    said, _ids = ask("did brightline bill us in december?")
    assert "BC-0104" in said and "In December itself, BC-1203" in said, said


# What is left out is said ----------------------------------------------------------------------------------------------


def test_more_than_is_shown_is_counted(mailbox):
    said = mailbox(JAN5, [(f"2026-12-{10 + n}", f"FL-{n}01", f"${n + 1}00.00", FLEET, "Fuel") for n in range(5)])
    assert "and 2 more before" in said("did fleet fuel bill us in december?")
    assert "3 more months asked for are not shown" in said("what's missing for the last 6 months?")


def test_two_bills_of_one_email_have_its_number(store, settings, mailbox):
    mailbox(JAN5, [("2026-12-22", "W12C", "$33.00", METRO, "Water service")])
    files = [RawAttachment(id=number, filename=f"{number}.txt", content_type="text/plain", size_bytes=200, content=f"Metro Utilities\nINVOICE\nInvoice number: {number}\nInvoice date: 2026-12-10\nWater service\nAmount due: {amount}\nDue date: 2027-01-20".encode())
             for number, amount in (("W12A", "$51.00"), ("W12B", "$82.00"))]
    at = datetime(2026, 12, 10, 15, tzinfo=timezone.utc)
    process_message(RawMessage(
        id="two", subject="Your invoices", sender_name=METRO[0], sender_email=METRO[1], received_at=at, body_text="Two invoices attached.", body_preview="", has_attachments=True, attachments=files,
        internet_message_id="<two@box.example>", conversation_id="c-two", threading={"to": [box.ME]}), store, settings, now=at)
    told = month_asks.answer(store, settings, "has metro utilities billed us for december?", JAN5)
    assert [one.id for one in told.emails] == ["two", "W12C"] and told.text.count("[1]") == 2 and told.text.count("[2]") == 1 and "[3]" not in told.text, told.text


def test_brackets_in_a_note_open_no_email(mailbox, store, settings):
    said = mailbox(JAN5, monthly("LT", LAKE, 9, "$88.50", "Internet and phone lines"))
    row = month_end.view(month_end.board(store, settings, JAN5, date(2026, 12, 1)))["sections"][0]["rows"][0]
    month_end.mark(store, settings, JAN5, "2026-12", row["item"], note="Called **Bo** [1], see [3]")
    told = said("what's missing for december?")
    assert "Your note: Called Bo (1), see (3)" in told and told.count("[1]") == 1, told


def test_the_note_says_the_month_is_not_over(mailbox):
    note = mailbox(date(2026, 12, 29), monthly("LT", LAKE, 9, "$88.50", "Internet and phone lines"))("write me a note on what's open for december")
    assert "December isn't over yet" in note and "Lakeside Telecom" in note, note


@pytest.mark.parametrize("day", [box.DEC29, JAN5])
@pytest.mark.parametrize("question", ["What is still missing for November?", "whats missing for november", "what are we still waiting on for November?", "Which bills came in late for November?"])
def test_novembers_own_rows_are_told_and_no_bill_that_is_here(ask, question, day):  # noqa: F811
    said, ids = ask(question, day)
    if "late" in question:
        assert "**Came later, for November 2026**: 1" in said and "BC-1203" in said and ids == ["BC-2026-12-03"], said
    else:
        assert "**Month-end: November 2026**" in said and "No monthly vendor is missing." in said and not ids, said
