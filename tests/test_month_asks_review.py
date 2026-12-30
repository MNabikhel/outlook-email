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
        days = [*range(0, (today - date.fromisoformat(starts)).days, 6), (today - date.fromisoformat(starts)).days]
        mail = [(str(date.fromisoformat(starts) + timedelta(days=n)), f"chat{n}", "Lunch on Friday", "Notes from today.", ("Pat Lee", "pat.lee@horizongoods.example")) for n in days]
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
    assert "BC-0104" in said and "BC-1203" in said and "11/30/2026" in said, said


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


# What a third reader found -----------------------------------------------------------------------------------------------

PERIOD = "Service period: 12/01/2026 - 12/31/2026"


def test_last_months_bill_that_came_after_it_is_no_no(mailbox):
    said = mailbox(JAN5, [("2026-12-03", "BC-11", "$1,210.00", BRIGHT, "Service period: 11/01/2026 - 11/30/2026"), ("2027-01-03", "BC-12", "$1,211.00", BRIGHT, PERIOD)])
    told = said("has the cleaning bill come for december?")
    assert "Yes. " in told and "BC-12" in told and "BC-11" not in told, told
    assert "BC-12" in said("and december?", ["has the cleaning bill come this month?"]) and "BC-11" not in said("and december?", ["has the cleaning bill come this month?"])


def test_last_month_with_only_a_bill_that_came_after_it(mailbox):
    told = mailbox(JAN5, [("2027-01-03", "BC-12", "$1,211.00", BRIGHT, PERIOD)])("did brightline bill us last month?")
    assert told.startswith("Yes. ") and "BC-12" in told, told


def test_a_delivery_day_says_what_month_a_bill_is_for(mailbox, store, settings):
    said = mailbox(JAN5, [("2026-12-03", "AF-1", "$900.00", ACME, "Freight, delivered 11/27/2026"), ("2027-01-03", "AF-2", "$950.00", ACME, "Freight, delivered 12/30/2026")])
    assert [row["number"] for row in month_end.board(store, settings, JAN5, date(2026, 12, 1))["late"]] == ["AF-2"]
    told = said("did acme freight bill us for december?")
    assert told.startswith("Yes. ") and "AF-2" in told and "AF-1" not in told, told


def test_what_is_ticked_is_counted_as_the_page_counts_it(mailbox, store, settings):
    today = date(2026, 12, 29)
    said = mailbox(today, [*monthly("LT", LAKE, 9, "$88.50", "Internet and phone lines"), *monthly("GR", box.WHO["GR"], 28, "$950.00", "Forklift rental")])
    row = next(row for row in month_end.board(store, settings, today, date(2026, 12, 1))["expected"])
    month_end.mark(store, settings, today, "2026-12", row["item"], ticked=True, note="accrued [2]")
    told = said("can i close december?")
    assert "1 thing on the page is not ticked yet." in told and "Everything" not in told, told
    told = said("has the internet bill come for december?")
    assert "You ticked it" in told and "Your note: accrued (2)" in told, told


def test_missing_is_answered_without_a_yes_or_no(ask):  # noqa: F811
    for question, start in (("is the internet missing for december?", "It isn't here."), ("are we missing the rent bill for december?", "It is here."), ("has the rent bill not come for december?", "It is here.")):
        said, _ids = ask(question)
        assert start in said and "Yes" not in said and "No. " not in said, said


def test_mail_that_ends_before_the_bill_is_due_is_said(mailbox, store, settings):
    said = mailbox(date(2026, 12, 3), monthly("LT", LAKE, 9, "$88.50", "Internet and phone lines"))
    del said
    for question in ("has the internet bill come for december?", "what did lakeside bill us in december?"):
        told = month_asks.answer(store, settings, question, JAN5).text
        assert "The mail here ends Dec" in told, told


def test_in_december_is_when_it_came(ask):  # noqa: F811
    said, ids = ask("did brightline bill us in december?", box.DEC29)
    assert said.startswith("Yes. ") and "11/30/2026" in said and ids == ["BC-2026-12-03"], said


def test_a_bill_that_came_very_late_is_told_both_ways(mailbox):
    summit = ("Summit Legal", "ar@summitlegal.example")
    said = mailbox(date(2027, 3, 3), [("2027-02-25", "SL-1", "$4,000.00", summit, PERIOD)])
    assert "SL-1 $4,000.00" in said("what did summit legal bill us for december?") and "SL-1 $4,000.00" in said("has summit legal billed us for december?")


def test_a_bill_that_was_replaced_is_said_to_be(mailbox):
    orion = ("Orion Supply", "ar@orionsupply.example")
    said = mailbox(JAN5, [("2026-12-20", "OR-1", "$1,000.00", orion, "Tape"), ("2027-01-04", "OR-1 ", "$900.00", orion, "CORRECTED INVOICE. This replaces the invoice sent before. Tape")])
    told = said("what did orion bill us in december?")
    assert "replaced by a later one" in told and "$1,000.00" not in told, told


def test_a_service_named_on_anothers_bill_is_not_theirs(mailbox):
    district = ("Metro Water District", "ar@metrowater.example")
    said = mailbox(JAN5, [*monthly("MP", MAPLE, 1, "$6,500.00", "Office rent, suite 200. Includes water service and parking", (8, 9, 10, 11, 12)), *monthly("MW", district, 10, "$61.00", "Usage 4,000 gallons")])
    told = said("has the water bill come for december?")
    assert "Read as **Metro Water District**" in told and "Yes" not in told, told


def test_utilities_alone_are_not_told_apart(ask):  # noqa: F811
    said, _ids = ask("which utilities havent billed for december?")
    assert "every monthly vendor" in said, said


@pytest.mark.parametrize("question, kind, months", [
    ("are all the december bills in?", "missing", ["2026-12"]), ("whats still open in december?", "close", ["2026-12"]), ("give me a note for my manager on december", "note", ["2026-12"]), ("are we still waiting on the rent for december?", "came", ["2026-12"]),
    ("has city power & light billed us for december?", "came", ["2026-12"]), ("what did acme bill us last quarter?", "billed", ["2026-12", "2026-11", "2026-10"]),
])
def test_ways_to_ask_that_were_missed(read, question, kind, months):  # noqa: F811
    assert of(read(question)) == [(kind, months)]


def test_a_credit_is_said_and_not_taken_off(mailbox, store, settings):
    delta = ("Delta Paper", "ar@deltapaper.example")
    mailbox(JAN5, [("2026-12-08", "DP-1", "$500.00", delta, "Paper")])
    at = datetime(2026, 12, 15, 15, tzinfo=timezone.utc)
    process_message(RawMessage(
        id="credit", subject="Credit memo CM-1", sender_name=delta[0], sender_email=delta[1], received_at=at, body_text="CREDIT MEMO\nCredit memo number: CM-1\nCredit against invoice DP-1\nTotal credit: ($480.00)",
        body_preview="", has_attachments=False, attachments=[], internet_message_id="<credit@box.example>", conversation_id="c-credit", threading={"to": [box.ME]}), store, settings, now=at)
    told = month_asks.answer(store, settings, "how much did delta paper bill us in december?", JAN5)
    assert "DP-1 $500.00" in told.text and "A credit from them came Dec 15 [2]" in told.text and [one.id for one in told.emails] == ["DP-1", "credit"], told.text


# What a fourth reader found ----------------------------------------------------------------------------------------

DEC31 = date(2026, 12, 31)


def test_a_bill_that_was_replaced_stays_so_when_both_are_done(mailbox, store):
    orion = ("Orion Supply", "ar@orionsupply.example")
    said = mailbox(JAN5, [("2026-12-20", "OR-1", "$1,000.00", orion, "Tape"), ("2026-12-22", "OR-1 ", "$900.00", orion, "CORRECTED INVOICE. This replaces the invoice sent before. Tape")])
    for item in store.list_actions()[0]:
        store.set_action_status(item.id, "done")
    told = said("has orion billed us for december?")
    assert "$900.00" in told and "$1,000.00" not in told, told


def test_last_months_bill_is_the_one_for_it(mailbox):
    said = mailbox(DEC31, [(f"2026-{month:02}-03", f"BC-{month}", "$1,210.00", BRIGHT, f"Service period: {month - 1:02}/01/2026 - {month - 1:02}/{28 if month - 1 != 2 else 28}/2026") for month in (9, 10, 11, 12)])
    for told in (said("has the cleaning bill come for last month?"), said("has brightline sent last month's bill?"), said("and last month's bill?", ["has the cleaning bill come for december?"])):
        assert "BC-12" in told and "BC-11" not in told, told


def test_a_bill_dated_in_another_month_is_no_plain_yes(mailbox, store, settings):
    crates = ("Eastern Crating", "ar@easterncrating.example")
    said = mailbox(JAN5, [])
    process_message(RawMessage(
        id="EC1", subject="Invoice EC1", sender_name=crates[0], sender_email=crates[1], received_at=datetime(2026, 12, 1, 15, tzinfo=timezone.utc), body_text=box._bill("EC1", "2026-11-30", "$510.00", "2026-12-30", "Crates"),
        body_preview="", has_attachments=False, attachments=[], internet_message_id="<ec1@box.example>", conversation_id="c-ec1", threading={"to": [box.ME]}), store, settings, now=datetime(2027, 1, 5, 20, tzinfo=timezone.utc))
    told = said("has the eastern crating bill come for december?")
    assert "Yes" not in told and "can't tell whether it is for December" in told and "dated Nov 30" in told, told
    assert said("has the eastern crating bill come for november?").startswith("Yes. ")


@pytest.mark.parametrize("who, what, service", [
    (("Power Washing Pros", "ar@powerwash.example"), "Washing the lot", "electric"), (("Blue Water Rentals", "ar@bluewater.example"), "Pump hire", "water"), (("Maple Property Insurance", "ar@mapleins.example"), "Policy renewal", "rent"),
    (("Acme Freight", "ar@acmefreight.example"), "Freight. Fuel surcharge. Insurance premium included.", "insurance"), (("Granite Rentals", "ar@graniterentals.example"), "Forklift, monthly rent", "rent"),
])
def test_a_word_in_a_name_or_on_a_bill_makes_no_utility(mailbox, who, what, service):
    said = mailbox(JAN5, [("2026-11-10", "ZZ-1", "$700.00", who, what), ("2026-12-10", "ZZ-2", "$700.00", who, what)])
    told = said(f"has the {service} bill come for december?")
    assert told == "" or told.startswith(f"CloseDesk can't tell whose bill is for {service}") and "Yes" not in told and "Read as" not in told, told


@pytest.mark.parametrize("real, what, other, about, service", [
    (("Parkway Leasing", "ar@parkway.example"), "Office rent, suite 200", ("Maple Property Appraisers", "ar@mapleapp.example"), "Appraisal report", "rent"),
    (("Casella Waste Systems", "ar@casella.example"), "Weekly service", ("Green Recycling Bins", "ar@greenbins.example"), "Desk bins", "waste"),
    (("North Texas Water Supply Corp", "ar@ntwater.example"), "Metered usage", ("Water Street Catering", "ar@waterstreet.example"), "Lunch", "water"),
])
def test_anothers_bill_is_no_yes_for_a_service(mailbox, real, what, other, about, service):
    said = mailbox(JAN5, [*monthly("RL", real, 1, "$610.00", what), ("2026-12-15", "MA-12", "$700.00", other, about)])
    told = said(f"has the {service} bill come for december?")
    assert "Yes" not in told and f"No. No invoice from **{real[0]}**" in told and other[0] not in told, told


@pytest.mark.parametrize("who, what, service", [
    (("Parkway Leasing", "ar@parkway.example"), "Office rent, suite 200", "rent"), (("Peoples Heating", "ar@peoples.example"), "Natural gas usage", "gas"), (("Cogent Systems", "ar@cogent.example"), "Internet service", "internet"),
    (("Crystal Clean Systems", "ar@crystal.example"), "Cleaning services", "cleaning"), (("Allied Risk Consulting", "ar@alliedrisk.example"), "Insurance premium, fourth quarter", "insurance"),
])
def test_a_vendor_whose_bills_say_the_service_is_found(mailbox, who, what, service):
    told = mailbox(JAN5, monthly("SV", who, 8, "$300.00", what, (9, 10, 11, 12)))(f"has the {service} bill come for december?")
    assert f"Read as **{who[0]}**" in told and "Yes. " in told, told


@pytest.mark.parametrize("question", [
    "did the electric bill drop in december?", "has harbor steel dropped the december bill?", "has our december invoice reached harbor steel?", "did the bill reach lakeside in december?", "did lakeside bill us on time in december?",
    "which vendors did not bill on time in december?", "gaps in our invoicing for december?", "which december bills have not gone through?", "which december invoices have not been delivered?", "has the harbor steel december bill gone through?", "who is absent in december?", "who's awol in december?",
])
def test_other_words_that_mean_another_thing(read, question):  # noqa: F811
    assert of(read(question)) == []


@pytest.mark.parametrize("question", ["electric bills oct thru jan?", "what did city power bill us from october to january?"])
def test_a_range_across_the_new_year(read, question):  # noqa: F811
    assert of(read(question, box.DEC29)) == [("billed", ["2026-12", "2026-11", "2026-10"])]


def test_back_to_a_month_is_no_range(read):  # noqa: F811
    assert of(read("which invoices from this month should be booked back to november?", box.DEC29)) == [("late", ["2026-11"])]


@pytest.mark.parametrize("question", ["what's left for the year end close?", "what's left for year end?", "can we do the year end close?"])
def test_the_year_end_is_december(question, store, settings):
    assert of(month_asks.read(question, date(2027, 2, 1), [], month_asks._Names(store, settings, date(2027, 2, 1)))) == [("close", ["2026-12"])]


def test_the_rent_sent_ahead_is_here(mailbox):
    said = mailbox(JAN5, [(f"2026-{month:02}-29", f"MP-{month}", "$6,500.00", MAPLE, f"Office rent for {name}") for month, name in ((9, "October 2026"), (10, "November 2026"), (11, "December 2026"), (12, "January 2027"))])
    for question in ("has the rent bill come?", "has this month's rent bill come?", "has the rent bill come this month?"):
        told = said(question)
        assert told.partition("Yes. ")[2] and "MP-12" in told and "MP-11" not in told, told


@pytest.mark.parametrize("question", ["what did lakeside bill us since q1 2027?", "what's missing for q1 2027?", "what did lakeside bill us in q1 2027?"])
def test_a_quarter_that_has_not_begun_is_no_other_month(mailbox, question):
    assert mailbox(DEC31, monthly("LT", LAKE, 9, "$88.50", "Internet and phone lines"))(question) == ""


@pytest.mark.parametrize("question, earlier, months", [
    ("what's missing for last january?", None, ["2026-01"]), ("what's missing for december and january?", None, ["2026-12", "2027-01"]), ("and the month before?", ["has the rent bill come for january?"], ["2026-12"]),
])
def test_january_at_the_end_of_december(read, question, earlier, months):  # noqa: F811
    asked = read(question, box.DEC29, earlier or [])
    assert [f"{month:%Y-%m}" for one in asked for month in one.months] == months and not (question.startswith("what's missing for last") and asked[0].ahead)


def test_months_across_the_new_year(ask):  # noqa: F811
    said, _ids = ask("what's missing for december and january?", box.DEC29)
    assert "Month-end: December 2026" in said and "January 2027 hasn't started yet" in said and "January 2026**" not in said, said


def test_a_question_about_a_credit_is_no_credit(mailbox, store, settings):
    delta = ("Delta Paper", "ar@deltapaper.example")
    said = mailbox(JAN5, [("2026-12-08", "DP-1", "$500.00", delta, "Paper")])
    process_message(RawMessage(
        id="about", subject="Question about your credit memo request", sender_name=delta[0], sender_email=delta[1], received_at=datetime(2026, 12, 15, 15, tzinfo=timezone.utc), body_text="We cannot issue a credit memo for this order.",
        body_preview="", has_attachments=False, attachments=[], internet_message_id="<about@box.example>", conversation_id="c-about", threading={"to": [box.ME]}), store, settings, now=datetime(2027, 1, 5, 20, tzinfo=timezone.utc))
    assert "credit" not in said("what did delta paper bill us in december?").lower()


# Said in other words -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("question, kind, months", [
    ("any holes in decembers invoices", "missing", ["2026-12"]), ("who neglected to bill us in december", "missing", ["2026-12"]), ("which regulars are no shows for december", "missing", ["2026-12"]), ("which vendors have gone quiet this month", "missing", ["2027-01"]),
    ("who should I email about december bills?", "missing", ["2026-12"]), ("which standing bills havent landed", "missing", []), ("did everyone bill us in november, or is somebody missing?", "missing", ["2026-11"]),
    ("acme freight dec??", "came", ["2026-12"]), ("lakeside december bill, got it?", "came", ["2026-12"]), ("cant find the electric bill for november", "came", ["2026-11"]), ("make sure we have the rent invoice for december", "came", ["2026-12"]),
    ("has lakeside sent december?", "came", ["2026-12"]), ("did lakeside bill us for december already?", "came", ["2026-12"]), ("brightline december invoice received y/n", "came", ["2026-12"]),
    ("late invoices for december", "late", ["2026-12"]), ("which january bills are for the prior period?", "late", ["2026-12"]), ("what came in january thats really december", "late", ["2026-12"]),
    ("can we close the year?", "close", ["2026-12"]), ("whats left for year end", "close", ["2026-12"]), ("december wrapup, whats remaining", "close", ["2026-12"]), ("will we be able to close december on time?", "close", ["2026-12"]),
    ("electric bills oct thru dec, how much each", "billed", ["2026-12", "2026-11", "2026-10"]), ("summary of where december stands for my boss", "note", ["2026-12"]),
])
def test_the_same_in_other_words(read, question, kind, months):  # noqa: F811
    assert of(read(question)) == [(kind, months)]


@pytest.mark.parametrize("question", [
    "who forgot to send me the december report", "who's gone quiet on the acme project", "gaps in the december bank rec", "year end party invite", "when is year end?", "what's due before year end?", "bills due before year end", "missing w9s for year end",
    "late fees in december", "late payments for december", "overdue invoices for december", "which of our invoices are late for december?", "email acme about the missing bill", "find the email about december bills", "need to email lakeside for the december bill",
    "make sure acme got the december payment", "confirm acme got our december invoice", "sign off on the acme invoice", "are we on track for december sales?", "2026 budget close?", "bank statement for december in?", "is it the same amount as november?",
    "who have we not billed for december?", "emails from acme in december", "did we pay the december rent already?",
])
def test_ordinary_ones_near_them_go_on(read, question):  # noqa: F811
    assert of(read(question)) == []


def test_closing_the_year_says_it_is_only_the_last_month(ask):  # noqa: F811
    said, _ids = ask("can we close the year?")
    assert "Month-end: December 2026" in said and "more to it than its last month" in said and "yours to say" in said, said


# What a fifth reader found -----------------------------------------------------------------------------------------


@pytest.fixture
def wrote(store, settings):
    """One more email in the mailbox, that isn't one of the bills."""
    def wrote(day, name, subject, body, who, today=JAN5):
        process_message(RawMessage(
            id=name, subject=subject, sender_name=who[0], sender_email=who[1], received_at=datetime.fromisoformat(f"{day}T16:00:00+00:00"), body_text=body, body_preview="", has_attachments=False, attachments=[],
            internet_message_id=f"<{name}@box.example>", conversation_id=f"c-{name}", threading={"to": [box.ME]}), store, settings, now=datetime(today.year, today.month, today.day, 20, tzinfo=timezone.utc))
    return wrote


TIBER = ("Tiber Security", "ar@tibersec.example")


def test_a_corrected_bill_with_an_ending_takes_the_first_ones_place(mailbox, store):
    said = mailbox(JAN5, [("2026-12-06", "TS-12", "$500.00", TIBER, "Alarm monitoring"), ("2026-12-10", "TS-12R", "$550.00", TIBER, "This corrected invoice replaces invoice TS-12.")])
    for _ in range(2):
        told = said("what did tiber security bill us in december?")
        assert "1 bill from" in told and "$550.00" in told and "$500.00" not in told and "1 that came then was replaced" in told, told
        store.mark_bill("TS-12", "email", "done", tasks=[])  # both dealt with: neither is on Bills to pay any more
        store.mark_bill("TS-12R", "email", "done", tasks=[])


def test_a_late_bill_that_was_corrected_is_there_once(mailbox):
    said = mailbox(date(2027, 1, 12), [
        ("2027-01-04", "TS-12", "$500.00", TIBER, "Service period: 12/01/2026 - 12/31/2026"),
        ("2027-01-08", "TS-12R", "$550.00", TIBER, "This corrected invoice replaces invoice TS-12.\nService period: 12/01/2026 - 12/31/2026")])
    told = said("which bills came late for december?")
    assert "**: 1\n" in told and "TS-12R" in told and "$500.00" not in told, told


def test_a_bill_that_another_number_replaces_says_so(mailbox):
    said = mailbox(JAN5, [("2026-12-03", "TC-100", "$900.00", TIBER, "Tools"), ("2026-12-11", "TC-131", "$950.00", TIBER, "This corrected invoice replaces invoice TC-100.")])
    for question in ("what did tiber security bill us in december?", "has tiber security billed us for december?"):
        assert "TC-131 of Dec 11 says it replaces this one" in said(question), said(question)


def test_a_word_that_the_bill_is_delayed_is_no_bill(mailbox, wrote):
    said = mailbox(JAN5, monthly("LT", LAKE, 9, "$88.50", "Internet and phone lines"))
    wrote("2026-12-29", "delay", "Your December invoice is delayed", "Our billing system is down and your December invoice will be sent on January 8.", LAKE)
    for question in ("has the lakeside bill come for december?", "did lakeside bill us in december?"):
        told = said(question)
        assert "Yes" not in told and "It is here" not in told and "no number or amount was read in it" in told, told
    assert said("what did lakeside bill us in december?").startswith("No bills from **Lakeside Telecom** arrived in December 2026")
    assert "LT-1126 $88.50" in said("has the lakeside bill come for january?")  # the last one is a bill
    for question in ("what's missing for december?", "can I close december?"):
        told = said(question)
        assert "No monthly vendor is missing" not in told and "Couldn't tell: 1\n- **Lakeside Telecom**" in told and "what they sent on Dec 29" in told, told


def test_the_bill_that_came_after_word_of_it_is_the_one(mailbox, wrote):
    said = mailbox(JAN5, monthly("LT", LAKE, 9, "$88.50", "Internet and phone lines", (8, 9, 10, 11, 12)))
    wrote("2026-12-07", "delay", "Your December invoice is delayed", "Our billing system is down and your December invoice will be sent on December 9.", LAKE)
    told = said("has the lakeside bill come for december?")
    assert "Yes. **Lakeside Telecom**'s invoice LT-1226 $88.50" in told and "Dec 7" not in told, told
    assert "No monthly vendor is missing" in said("what's missing for december?")


def test_bills_said_to_be_paid_or_credited_do_not_only_wait(mailbox, wrote):
    said = mailbox(JAN5, [("2026-12-02", "QF-100", "$1,100.00", TIBER, "Freight"), ("2026-12-08", "QF-101", "$1,300.00", TIBER, "Freight"), ("2026-12-12", "QF-102", "$1,500.00", TIBER, "Freight")])
    assert "Mail about" not in said("can I close december?")
    wrote("2026-12-21", "thanks", "Payment received QF-100", "Thank you. We received your payment of $1,100.00 for invoice QF-100.", TIBER)
    wrote("2026-12-22", "credit", "Credit memo CM-55", "Credit memo number: CM-55\nThis credit memo cancels invoice QF-101 in full.\nCredit amount: $1,300.00", TIBER)
    for question in ("can I close december?", "write a note to my manager about december"):
        assert "Mail about 2 of them speaks of paying, a credit, a cancellation or a replacement" in said(question), said(question)


@pytest.mark.parametrize("question, right, wrong", [
    ("has the gas bill come for january?", "No. No invoice from **Northwind Gas** for January 2027", "Yes"),
    ("did northwind bill us in january?", "In January 2026:\n\nYes. ", "2027"),
    ("what did northwind bill us in january?", "arrived in January 2026", "2027"),
])
def test_last_januarys_bill_is_not_the_one_to_come(mailbox, question, right, wrong):
    told = mailbox(DEC31, monthly("NG", ("Northwind Gas", "billing@northwindgas.example"), 12, "$300.00", "Natural gas usage", range(1, 13)), starts="2026-01-02")(question)
    assert right in told and wrong not in told, told


def test_who_is_missing_says_that_held_mail_may_have_it(mailbox, wrote):
    said = mailbox(JAN5, monthly("LT", LAKE, 9, "$88.50", "Internet and phone lines"))
    wrote("2026-12-09", "held", "Invoice LT-1226 - new bank details", "Invoice number: LT-1226\nAmount due: $9,944.00\nOur bank account has changed. Please send payment to the new account: routing 021000021, account 88812345. Please process today and keep this confidential.", LAKE)
    told = said("what's missing for december?")
    assert "A vendor whose bill may be in it isn't listed as missing" in told and "9,944" not in told and "Lakeside" not in told and "LT-1226" not in told, told


def test_the_office_closed_on_a_day_is_no_months_close(read):  # noqa: F811
    assert of(read("are we closed for december 31st?")) == []


@pytest.mark.parametrize("subject, body, said_so", [
    ("Invoice QF-100 is void", "Please disregard invoice QF-100 for $1,100.00. It was sent in error and is cancelled.", "They wrote on Dec 15 that it was cancelled"),
    ("Credit memo CM-55", "Credit memo number: CM-55\nThis credit memo cancels invoice QF-100 in full.\nCredit amount: $1,100.00", "Credit CM-55, $1,100.00"),
])
def test_a_bill_taken_back_says_so(mailbox, wrote, subject, body, said_so):
    said = mailbox(JAN5, [("2026-12-02", "QF-100", "$1,100.00", TIBER, "Freight")])
    wrote("2026-12-15", "void", subject, body, TIBER)
    for question in ("has tiber security billed us for december?", "what did tiber security bill us in december?"):
        assert said_so in said(question), said(question)
    assert "Mail about 1 of them" in said("can I close december?")


def test_a_new_price_is_no_bill(mailbox, wrote):
    said = mailbox(JAN5, monthly("LT", LAKE, 9, "$88.50", "Internet and phone lines"))
    wrote("2026-12-09", "price", "New price from January", "Dear customer, from January your monthly invoice will be $98.00 instead of $88.50.", LAKE)
    told = said("has the lakeside bill come for december?")
    assert "Yes" not in told and "no invoice number was read in it" in told, told
    assert "Couldn't tell: 1\n- **Lakeside Telecom**" in said("what's missing for december?")


@pytest.mark.parametrize("bill, december, january", [
    (("2027-01-02", "MX-12", "$200.00", TIBER, "Gas used in December"), "CloseDesk can't tell whether the invoice of **Tiber Security** for December is here", "One came then, but CloseDesk can't tell"),
    (("2027-01-03", "MX-12", "$200.00", TIBER, "Monthly fee"), "CloseDesk can't tell whether the invoice of **Tiber Security** for December is here", "Yes. "),
    (("2026-12-31", "MX-12", "$200.00", TIBER, "Hosting for January 2027"), "One came then, but CloseDesk can't tell", "CloseDesk can't tell whether the invoice of **Tiber Security** for January is here"),
])
def test_a_bill_on_either_side_of_new_year_that_names_the_other_month(mailbox, bill, december, january):
    said = mailbox(JAN5, [("2026-11-10", "MX-11", "$200.00", TIBER, "Monthly fee"), bill])
    for month, right in (("december", december), ("january", january)):
        told = said(f"has tiber security billed us for {month}?")
        assert told.startswith(right) and "MX-12" in told, told


def test_a_bill_a_colleague_passed_on_is_no_plain_no(mailbox, wrote):
    said = mailbox(JAN5, monthly("LT", LAKE, 9, "$88.50", "Internet and phone lines"))
    wrote("2026-12-10", "fwd", "FW: Invoice LT-1226", "Begin forwarded message\nFrom: Lakeside Telecom\n\nInvoice number: LT-1226\nInvoice date: 2026-12-10\nAmount due: $88.50\nDue date: 2027-01-20", ("Mike Reyes", "mike.reyes@horizongoods.example"))
    told = said("has the lakeside bill come for december?")
    assert not told.startswith("No.") and ("Yes. " in told or "Month-end isn't sure it is missing" in told), told
