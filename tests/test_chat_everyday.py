"""Everyday questions to Ask CloseDesk with no model, in the words people use: the biggest bill, what came in last week,
"and Friday?" after "which bills are due tomorrow?", one invoice open. Today is Tuesday December 22, 2026."""

from __future__ import annotations

import io
import re
import time
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from conftest import _test_settings
from controller_inbox import asked, assistant, bills, bills_asked, services, web
from controller_inbox.demo import make_pdf
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.store import Store
from helpers import PAGE, ndjson_events
from test_payapp import form, pdf

TODAY = date(2026, 12, 22)
NOW = datetime(2026, 12, 22, 14, 0, tzinfo=timezone.utc)
SHEET = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
AGING_ROWS = [
    ["Customer", "Current", "1-30", "31-60", "61-90", "Over 90", "Total"], ["Silverline Homes", 12000, 3500, 0, 0, 0, 15500],
    ["Bayview School District", 0, 22150, 4100, 0, 980, 27230], ["Orchard Retail", 8000, 0, 0, 6200, 0, 14200], ["Total", 20000, 25650, 4100, 6200, 980, 56930],
]


def _day(days: int) -> str:
    return (TODAY + timedelta(days=days)).strftime("%m/%d/%Y")


def _file(name: str, data: bytes, kind: str = "application/pdf") -> RawAttachment:
    return RawAttachment(name, name, kind, len(data), data)


def _invoice(company: str, number: str, amount: str, due: int) -> RawAttachment:
    rows = [company, "INVOICE", f"Invoice Number: {number}", f"Invoice Date: {_day(-20)}", f"Due Date: {_day(due)}", "Bill To: Ridgeline Builders Inc", f"Total Due: ${amount}"]
    return _file(f"Invoice {number}.pdf", make_pdf([rows]))


def _workbook(rows) -> bytes:
    book, out = Workbook(), io.BytesIO()
    for row in rows:
        book.active.append(row)
    book.save(out)
    return out.getvalue()


def _pay_app(number: int, **lines) -> RawAttachment:
    return pdf(form(number, **lines), f"Pay App {number}.pdf")


AGING = _workbook(AGING_ROWS)
# (id, who, address, days ago, subject, text, files)
MAIL = [
    ("GR", "Glacier Equipment Rental", "ar@glacierrental.example", 5, "Invoice GR-3307", "Invoice GR-3307 for the excavator is attached.", [_invoice("Glacier Equipment Rental", "GR-3307", "5,000.00", 1)]),
    ("PR", "Pinnacle Roofing", "billing@pinnacleroof.example", 4, "Invoice PR-880", "Invoice PR-880 attached.", [_invoice("Pinnacle Roofing", "PR-880", "27,980.50", 14)]),
    ("HELD", "Pinnacle Roofing", "billing@pinnacleroof.example", 3, "Updated bank details for Pinnacle Roofing",
     "Hi,\n\nOur bank account has changed. Please send payment for invoice PR-880 to the new account: routing 021000021, account 88812345. Please process today and keep this confidential.\n\nThanks", []),
    ("MW", "Metro Waste", "billing@metrowaste.example", 15, "Invoice MW-119", "Invoice MW-119 attached.", [_invoice("Metro Waste", "MW-119", "812.40", -5)]),
    ("AGING", "Owen Clark", "owen.clark@ridgelinebuild.example", 2.2, "AR aging November", "Dana,\n\nThe November AR aging is attached.\n\nOwen", [_file("AR aging Nov 2026.xlsx", AGING, SHEET)]),
    ("VISIT", "Tom Alvarez", "tom.alvarez@ridgelinebuild.example", 8, "Bayview site visit", "Dana,\n\nBayview moved the site visit to Thursday.\n\nTom", []),
    ("PO", "Nina Ortiz", "nina.ortiz@ridgelinebuild.example", 0.2, "PO 4471 approval", "Hi Dana,\n\nPlease approve PO 4471 for $3,200.00 to Harbor Steel by Thursday.\n\nNina", []),
    ("W9", "Dana Reed", "dana.reed@ridgelinebuild.example", 3.1, "W-9 needed", "Hi Janet,\n\nCould you send me your W-9 by December 18?\n\nThanks,\nDana", []),
    ("OLD", "Tom Alvarez", "tom.alvarez@ridgelinebuild.example", 60, "Welcome to the Riverside job", "Notes from the kickoff. Nothing needed.", []),
    ("TC", "Tri-County Concrete", "billing@tricountyconcrete.example", 33, "Invoice TC-20418", "Invoice TC-20418 is attached. Net 30.", [_invoice("Tri-County Concrete", "TC-20418", "18,400.00", -4)]),
    ("HS", "Harbor Steel", "ar@harborsteel.example", 9, "Invoice HS-7731", "Please find invoice HS-7731 attached.", [_invoice("Harbor Steel", "HS-7731", "12,640.00", 3)]),
    ("LT", "Lakeside Tooling", "billing@lakesidetooling.example", 6, "Invoice 55120", "Invoice 55120 attached.", [_invoice("Lakeside Tooling", "55120", "2,310.00", 6)]),
    ("APP3", "Summit Electrical", "billing@summitelectric.example", 32, "Pay application 3", "Attached is pay application 3. Terms net 30.",
     [_pay_app(3, done=225000, retainage=22500, earned=202500, previous=150000, due=52500, period="10/31/2026")]),
    ("APP4", "Summit Electrical", "billing@summitelectric.example", 2, "Pay application 4", "Attached is pay application 4 for November. Terms net 30.", [_pay_app(4, previous=192500, due=48700)]),
    ("HOLD", "Mike Reyes", "mike.reyes@ridgelinebuild.example", 1.2, "Harbor Steel HS-7731", "Dana,\n\nPlease hold payment on Harbor Steel invoice HS-7731 until they replace the damaged beams.\n\nMike", []),
    ("OK", "Mike Reyes", "mike.reyes@ridgelinebuild.example", 1.1, "Tri-County", "Dana,\n\nOK to pay TC-20418.\n\nMike", []),
    ("ASK", "Lakeside Tooling", "billing@lakesidetooling.example", 1, "Where is our payment?", "Hi Dana,\n\nWhen can we expect payment on invoices 55120 and 55163 ($1,145.00)?\n\nThanks,\nJanet Cole", []),
    ("ACCR", "Priya Shah", "priya.shah@ridgelinebuild.example", 0.9, "December accruals", "Hi Dana,\n\nCould you send me the December accrual list by Wednesday?\n\nThanks,\nPriya", []),
    ("NEWS", "CFO World Weekly", "news@cfoworld.example", 0.95, "This week in finance", "The five stories finance leaders read this week. Unsubscribe any time.", []),
]


@pytest.fixture(scope="module")
def filled(tmp_path_factory):
    """The mailbox, read once for these tests: they ask, and change none of it."""
    root = tmp_path_factory.mktemp("everyday")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CONTROLLER_INBOX_LLM", "false")
        settings = _test_settings(root)
        store = Store(settings.db_path)
        for one, name, address, days, subject, text, files in sorted(MAIL, key=lambda mail: -mail[3]):
            at = NOW - timedelta(days=days)
            process_message(RawMessage(
                id=one, subject=subject, sender_name=name, sender_email=address, received_at=at, body_text=text, body_preview="", has_attachments=bool(files),
                attachments=files, internet_message_id=f"<{one}@everyday.example>", threading={"to": ["dana.reed@ridgelinebuild.example"]},
            ), store, settings, now=at)
    return settings, store


class Talk:
    """A conversation: ``talk(question)`` gives the answer's words, ``talk.ids`` the emails it lists, in its order."""

    def __init__(self, client):
        self.client, self.chat, self.ids = client, "", []

    def __call__(self, question: str, email_id: str = "") -> str:
        events = ndjson_events(self.client.post("/chat", headers=PAGE, json={"message": question, "chat_id": self.chat, "email_id": email_id}))
        self.chat = events[0]["id"]
        said = "".join(event.get("text", "") for event in events if event["type"] == "delta")
        cards = {card["n"]: card["id"] for card in next(event for event in events if event["type"] == "sources")["sources"]}
        self.ids = [cards[n] for n in dict.fromkeys(int(n) for n in re.findall(r"\[(\d+)\]", said)) if n in cards]
        return said

    def add(self, name: str, data: bytes) -> dict:
        if not self.chat:
            self.chat = self.client.post("/chats", headers=PAGE).json()["id"]
        return self.client.post(f"/chats/{self.chat}/files", headers=PAGE, files={"files": (name, data)}).json()


@pytest.fixture
def new_talk(filled, monkeypatch):
    settings, store = filled
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    client = TestClient(web.create_app(settings, store))
    return lambda: Talk(client)


@pytest.fixture
def talk(new_talk):
    return new_talk()


# On hold, and not on hold ------------------------------------------------------------------------------------------

OWED = {"MW", "TC", "APP3", "GR", "LT", "PR", "APP4"}  # all but the one on hold


@pytest.mark.parametrize("question", [
    "Which bills are not on hold?", "which invoices aren't on hold?", "what bills are not held?", "bills with no hold", "list the bills without a hold",
    "all bills except those on hold", "show me invoices that aren't being held",
])
def test_the_bills_not_on_hold_are_not_the_one_that_is(talk, question):
    said = talk(question)
    assert "These 7 bills are not on hold:" in said and set(talk.ids) == OWED, said


def test_a_question_about_holds_keeps_the_answer_it_has(talk):
    assert "This bill is on hold:" in talk("which bills are on hold?") and talk.ids[0] == "HS"
    assert "This bill is on hold:" in talk("do we have any bills on hold?")
    assert "This bill is not on hold:" in talk("is TC-20418 not on hold?") and talk.ids == ["TC"]
    assert "This bill is on hold:" in talk("is HS-7731 not on hold?")
    said = talk("which bills not on hold are due this week?")
    assert "not on hold and due this week" in said and talk.ids == ["GR"]


# Which invoices haven't been entered ------------------------------------------------------------------------------


@pytest.mark.parametrize("question", [
    "Which invoices haven't been entered?", "which invoices havent been entered yet?", "which bills haven't been paid?",
    "what invoices aren’t posted?", "invoices I haven't processed", "which invoices have not been recorded?", "bills that don't have a PO",
])
def test_how_the_invoices_stand_is_no_word_to_look_for(talk, question):
    said = talk(question)
    assert len(talk.ids) == 6 and "8 emails are labelled “AP invoice”; the 6 that fit best are listed." in said, said
    assert "without the local model" in said or "Bills to pay" in said, said
    assert "haven" not in assistant.keywords(question)


@pytest.mark.parametrize("question", ["which invoices are missing?", "which bills are missing?"])
def test_what_is_missing_is_answered_from_month_end(talk, question):
    said = talk(question)
    assert "Month-end" in said and "labelled" not in said, said


def test_a_word_no_email_has_is_said_to_be_in_none(talk):
    said = talk("invoices about the zeppelin")
    assert "No email has “zeppelin”. These are only of the kind you asked for:" in said and "8 emails are labelled" in said, said
    assert "No email has" not in talk("invoices from Glacier")


# A name in a file beside a name in an email ------------------------------------------------------------------------


@pytest.mark.parametrize("question", [
    "How much does Bayview owe?", "how much does Bayview School District owe?", "what does Bayview owe us?", "Bayview over 90 days", "what's the total for Bayview?",
    "What is past due for Bayview?", "is Bayview past due?", "how late is Bayview School District?",
])
def test_the_workbook_that_has_the_customer_is_found_beside_an_email_that_names_them(talk, question):
    said = talk(question)
    assert "AGING" in talk.ids and "Bayview School District | B3 (Current): 0 | C3 (1-30): 22,150" in said, said


def test_a_file_of_a_held_email_is_not_what_a_name_finds(filled, tmp_path):
    from shutil import copy

    settings, store = filled
    copy(settings.db_path, tmp_path / settings.db_path.name)
    copied = Store(tmp_path / settings.db_path.name)
    assert [email.id for email in copied.search_ranked(["bayview"])] == ["VISIT", "AGING"]
    with copied.connect() as conn:
        conn.execute("UPDATE emails SET flags = '[\"fraud_risk\"]', category = 'payment_instruction_change' WHERE id = 'AGING'")
    assert [email.id for email in copied.search_ranked(["bayview"])] == ["VISIT"]


# A file added to the chat ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("question", [
    "what does this file say?", "what are the columns in this workbook?", "what is the total on this spreadsheet?", "explain that file", "summarize the workbook",
    "what's in aging.xlsx?",
])
def test_this_file_is_the_one_added_though_the_last_answer_had_an_email_too(talk, question):
    talk.add("aging.xlsx", AGING)
    talk("how much does Bayview owe?")
    assert "VISIT" in talk.ids
    said = talk(question)
    assert talk.ids == [f"chat-{talk.chat}".replace("chat-chat-", "chat-")] and "aging.xlsx" in said, said
    assert "Customer" in said or "56,930" in said, said


def test_a_follow_up_on_the_email_beside_an_added_file_is_still_one(talk):
    talk.add("aging.xlsx", AGING)
    talk("how much does Bayview owe?")
    assert "Bayview site visit" in talk("when did that email come?") and talk.ids[0] == "VISIT"


def test_a_damaged_file_is_not_added_and_the_other_one_is(talk, filled):
    talk("hello")
    added = talk.client.post(f"/chats/{talk.chat}/files", headers=PAGE, files=[
        ("files", ("broken.pdf", b"%PDF-1.4\n1 0 obj")), ("files", ("note.txt", b"The total is $40.00"))]).json()
    assert [card["name"] for card in added["files"]] == ["note.txt"], added
    problem, = added["problems"]
    assert problem.startswith("broken.pdf: this file couldn't be read") and "extraction error" not in problem
    # One added before CloseDesk refused them.
    filled[1].add_chat_file(talk.chat, {"filename": "old.pdf", "content_type": "", "size_bytes": 16, "sha256": "x", "text": "[extraction error: Stream has ended unexpectedly]"})
    said = talk("what is the total on old.pdf?")
    assert "couldn't be read" in said and "extraction error" not in said, said


# The biggest bill --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("question", [
    "What's the biggest bill due this month?", "what is the largest bill we have to pay this month?", "which bill due this month is the most expensive?",
    "what's our biggest bill this month?", "what's the highest payment due this month?",
])
def test_the_biggest_bill_is_the_biggest_that_is_owed(talk, question):
    said = talk(question)
    assert talk.ids == ["APP3", "TC", "GR", "LT", "MW", "HS"], "the largest first, one already overdue too, and the one on hold not counted"
    assert "These 5 bills are due this month or already overdue, the largest first:" in said and "On hold" in said
    assert "bank details" not in said, "the held email is no bill"


def test_the_smallest_and_the_top_few(talk):
    talk("what is our smallest open bill?")
    assert talk.ids[:3] == ["MW", "LT", "GR"]
    said = talk("top 3 bills due this month")
    assert "The 3 largest of the 5 bills" in said and talk.ids == ["APP3", "TC", "GR", "HS"]
    talk("show me the largest invoices")
    assert talk.ids[:3] == ["APP3", "APP4", "PR"]


def test_amounts_in_two_currencies_are_not_compared(monkeypatch, filled, talk):
    real = bills.board

    def with_euros(*args, **kwargs):
        board = real(*args, **kwargs)
        for group in board["groups"]:
            for bill in group["bills"]:
                if bill["id"] == "LT":
                    bill["currency"] = "€"
                if bill["id"] == "MW":
                    bill["amount"] = None
        return board

    monkeypatch.setattr(bills, "board", with_euros)
    said = talk("what is our biggest bill due this month?")
    assert "different currencies aren't compared" in said and "The amount of 1 of them couldn't be read, so it is last" in said


# One vendor's bills ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("question, says", [
    ("Harbor Steel bills over $5,000", "Apart from what isn't counted, no Harbor Steel bill is over $5,000."),
    ("Harbor Steel bills due by Friday", "Apart from what isn't counted, no Harbor Steel bill is due by Friday December 25."),
    ("Metro Waste bills over $5,000", "No Metro Waste bill is over $5,000."),
    ("Tri-County bills due next week", "No Tri-County bill is due next week."),
])
def test_no_bill_of_one_vendor_says_whose(talk, question, says):
    assert says in talk(question)


@pytest.mark.parametrize("question", ["Tri-County bills due by Friday", "Tri-County bills due this week", "what do we owe Tri-County this week?"])
def test_a_vendors_overdue_bill_is_told_of_when_nothing_else_is_due(talk, question):
    said = talk(question)
    assert "No Tri-County bill is due" in said and "1 is already overdue: ask *which Tri-County bills are overdue?*" in said
    talk("which Tri-County bills are overdue?")
    assert talk.ids == ["TC"]


def test_this_week_tells_of_what_is_overdue_already(talk):
    assert "3 more are already overdue" in talk("which bills are due this week?")
    assert "overdue" not in talk("which bills are due next week?")


# One invoice open --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("question", [
    "how much is due?", "how much is due and when?", "What amount is due?", "how much do we owe?", "what do we owe them?", "so how much is due now?",
])
def test_how_much_is_due_with_an_invoice_open_is_about_that_invoice(talk, question):
    said = talk(question, "HS")
    assert talk.ids == ["HS"] and "$12,640.00" in said and "Dec 25" in said and "On hold" in said, said


def test_what_is_due_is_still_about_all_mail_with_an_invoice_open(talk):
    assert "Your focus list" in talk("what's due?", "HS")
    assert "Nothing is due today" in talk("what's due today?", "HS")
    assert "GR" in [talk("how much is due this week?", "HS"), *talk.ids]
    assert "$155,702.90 in all" in talk("how much is due?", "NEWS"), "a newsletter has no amount and no day"
    assert "held as possible payment fraud" in talk("how much is due?", "HELD") and talk.ids == ["HELD"]


# Whom we owe --------------------------------------------------------------------------------------------------------

BY_VENDOR = ["**Summit Electrical** · $101,200.00 · 2 bills", "**Pinnacle Roofing** · $27,980.50 · 1 bill", "**Tri-County Concrete** · $18,400.00", "**Glacier Equipment Rental** · $5,000.00",
             "**Lakeside Tooling** · $2,310.00", "**Metro Waste** · $812.40"]


def _vendors(said: str) -> list[str]:
    counted = said.split("Not counted")[0]
    return re.findall(r"^- \*\*(.+?)\*\*", counted, re.M)


@pytest.mark.parametrize("question", [
    "who do we owe the most?", "which vendor do we owe the most?", "who do we owe money to?", "Who do we owe?", "which vendors do we owe the most money to?", "how much do we owe each vendor?",
    "who is owed the most right now?", "what suppliers do we still owe?", "who are we owing the most?",
])
@pytest.mark.parametrize("opened", ["", "NEWS", "HELD"])
def test_who_we_owe_is_each_vendor_with_what_bills_to_pay_counts(talk, filled, question, opened):
    said = talk(question, opened)
    places = [said.find(line) for line in BY_VENDOR]
    assert -1 not in places and places == sorted(places), said
    total, = bills.board(filled[1], filled[0], TODAY)["totals"]
    assert f"They add up to {total}." in said, "the page's own total"
    apart = said.split("Not counted, as in Bills to pay:")[1]
    assert "Harbor Steel" in apart and "On hold" in apart and "1 email held as possible payment fraud is left out" in apart
    assert set(talk.ids) == OWED | {"HS"} and "88812345" not in said


def test_who_we_owe_the_least_a_few_a_limit_and_a_time(talk):
    assert _vendors(talk("which vendor do we owe the least?"))[:2] == ["Metro Waste", "Lakeside Tooling"]
    said = talk("top 3 vendors we owe")
    assert "the 3 largest of 6:" in said and _vendors(said) == ["Summit Electrical", "Pinnacle Roofing", "Tri-County Concrete"]
    # Of what a vendor is owed in all, not of each bill.
    assert _vendors(talk("who do we owe more than $60,000?")) == ["Summit Electrical"]
    said = talk("who do we owe the most this month?")
    assert "on bills due this month or already overdue" in said and _vendors(said)[0] == "Summit Electrical" and "$52,500.00 · 1 bill" in said and "Pinnacle" not in said
    assert _vendors(talk("and next month?")) == ["Summit Electrical", "Pinnacle Roofing"]


@pytest.mark.parametrize("question", ["who do we owe money to by Friday?", "which vendors do we owe the most money to by Friday?", "do we owe anyone money by Friday?"])
def test_who_we_owe_by_a_day_is_not_everyone(talk, question):
    said = talk(question)
    assert "on bills due by Friday December 25 or already overdue" in said
    assert _vendors(said) == ["Summit Electrical", "Tri-County Concrete", "Glacier Equipment Rental", "Metro Waste"]


def test_and_the_least_goes_on_from_the_most(talk):
    talk("who do we owe the most?")
    assert _vendors(talk("and the least?"))[:2] == ["Metro Waste", "Lakeside Tooling"]
    assert _vendors(talk("and the most?"))[:2] == ["Summit Electrical", "Pinnacle Roofing"]


@pytest.mark.parametrize("question", ["who do we owe thanks to?", "who owes us the most?", "who do I owe a reply?", "who do I owe an email?", "who do we owe for the excavator?", "how much do we owe Summit?", "who do we owe this to?"])
def test_who_we_owe_is_not_read_into_another_question(talk, question):
    assert "What you owe" not in talk(question)


def test_who_we_owe_in_two_currencies_is_not_compared_and_one_vendor_is_one(monkeypatch, talk):
    real = bills.board

    def changed(*args, **kwargs):
        board = real(*args, **kwargs)
        for bill in (bill for group in board["groups"] for bill in group["bills"]):
            bill |= {"LT": {"currency": "EUR"}, "MW": {"amount": None}, "GR": {"vendor": "Tri-County Concrete Inc", "vendor_email": "", "vendor_key": "tricountyconcrete.example"}, "PR": {"vendor": "Vendor not read (from Nina)", "vendor_email": ""}}.get(bill["id"], {})
        return board

    monkeypatch.setattr(bills, "board", changed)
    said = talk("who do we owe the most?")
    assert "**Tri-County Concrete Inc** · $23,400.00 · 2 bills" in said  # one place, under the newest bill's name
    assert "different currencies aren't compared" in said and "**Metro Waste** · no amount could be read" in said
    assert "in no vendor's sum:" in said and _vendors(said)[:2] == ["Summit Electrical", "Tri-County Concrete Inc"]


def test_the_model_is_given_who_we_owe_and_nothing_a_held_email_says(filled, monkeypatch):
    settings, store = filled
    given = []
    monkeypatch.setattr(assistant, "llm_active", lambda _settings: True)
    monkeypatch.setattr(assistant, "_stream", lambda _settings, messages, state: (given.append("\n".join(str(m["content"]) for m in messages)), iter(()))[1])
    list(assistant.answer_stream(store, settings, "who do we owe the most?", today=TODAY.isoformat()))
    assert given and "**Summit Electrical** · $101,200.00 · 2 bills" in given[0] and "88812345" not in given[0]


# "Which of those", and "and Friday?" -------------------------------------------------------------------------------


@pytest.mark.parametrize("then, listed", [
    ("which of those are overdue?", ["TC", "APP3"]),
    ("are any of these late?", ["TC", "APP3"]),
    ("which ones are overdue?", ["TC", "APP3"]),
    ("which of the bills are overdue?", ["TC", "APP3"]),
    ("which of these are due this month?", ["TC", "APP3", "HS"]),
    ("which of those are due next month?", ["PR", "APP4"]),
    ("which of those are over $20,000?", ["APP3", "PR", "APP4"]),
    ("which of those is the biggest?", ["APP3", "APP4", "PR", "TC", "HS"]),
])
def test_which_of_those_looks_only_at_the_bills_just_listed(talk, then, listed):
    talk("bills over $10,000")
    said = talk(then)
    assert talk.ids == listed, said
    assert "in the last answer" in said


def test_none_of_those_says_so(talk):
    talk("which bills are due next month?")
    assert "None of the 2 bills in the last answer is overdue." in talk("are any of those overdue?")


@pytest.mark.parametrize("first, then, whole", [
    ("bills over $5,000", "and under $5,000?", "bills under $5,000"),
    ("bills over $5,000", "what about the ones under $1,000?", "bills under $1,000"),
    ("bills over $5,000", "only the overdue ones", "overdue bills over $5,000"),
    ("bills over $5,000", "and due by Friday?", "bills over $5,000 due by Friday"),
    ("which bills are due tomorrow?", "and Friday?", "which bills are due Friday?"),
    ("which bills are due tomorrow?", "what about next month", "which bills are due next month?"),
    ("bills due by Friday", "and Monday?", "bills due by Monday"),
    ("what's due tomorrow?", "and next week?", "what's due next week?"),
    ("what is due today?", "tomorrow?", "what is due tomorrow?"),
    ("which bills are overdue?", "and next week?", "which bills are due next week?"),
    ("which bills are due next week?", "and overdue?", "which bills are overdue?"),
    ("which bills are due this month?", "only over $4,000", "which bills over $4,000 are due this month?"),
    ("which bills are due this month?", "and the biggest?", "what is our biggest bill due this month?"),
])
def test_a_new_day_or_amount_asks_the_last_question_again(new_talk, first, then, whole):
    went_on, at_once = new_talk(), new_talk()
    went_on(first)
    said, wanted = went_on(then), at_once(whole)
    assert (said, went_on.ids) == (wanted, at_once.ids)


def test_one_goes_on_from_the_other(talk):
    talk("which bills are due tomorrow?")
    assert talk("and next week?") and talk.ids == ["LT"]
    assert talk("and next month?") and talk.ids == ["PR", "APP4"]
    talk("bills over $10,000")
    talk("which of those are overdue?")
    talk("and next month?")
    assert talk.ids == ["PR", "APP4"], "still of the bills over $10,000, not of the two overdue ones"


def test_how_a_short_question_was_read_is_shown(talk):
    talk("which bills are due tomorrow?")
    events = ndjson_events(talk.client.post("/chat", headers=PAGE, json={"message": "and Friday?", "chat_id": talk.chat}))
    assert {"type": "step", "text": "Read as: which bills are due Friday?"} in events


@pytest.mark.parametrize("first, then", [
    ("which bills are due tomorrow?", "who is Mike Reyes?"),
    ("which bills are due tomorrow?", "what does Priya need by Wednesday?"),
    ("bills over $5,000", "what is due tomorrow?"),
    ("who is Mike Reyes?", "and Friday?"),
    ("bills over $5,000", "invoices from Lakeside"),
])
def test_a_question_of_its_own_is_answered_as_it_is(new_talk, first, then):
    went_on, alone = new_talk(), new_talk()
    went_on(first)
    assert went_on(then) == alone(then)


# What came in on a day ---------------------------------------------------------------------------------------------

LAST_WEEK, YESTERDAY = ["APP4", "AGING", "HELD", "W9", "PR", "GR", "LT", "VISIT"], ["ACCR", "NEWS", "ASK", "OK", "HOLD"]


@pytest.mark.parametrize("question, says, listed", [
    ("emails from last week", "8 emails arrived last week:", LAST_WEEK),
    ("what did I get last week?", "8 emails arrived last week:", LAST_WEEK),
    ("what bills came in last week?", "4 emails with a bill arrived last week:", ["APP4", "PR", "GR", "LT"]),
    ("what came in yesterday?", "5 emails arrived yesterday:", YESTERDAY),
    ("yesterday's emails", "5 emails arrived yesterday:", YESTERDAY),
    ("emails that came in on Monday", "5 emails arrived on Monday December 21:", YESTERDAY),
    ("what came in today?", "1 email arrived today:", ["PO"]),
    ("what invoices arrived in November?", "2 emails with a bill arrived in November:", ["APP3", "TC"]),
    ("what did Lakeside send last week?", "1 email from Lakeside arrived last week:", ["LT"]),
    ("any emails from Mike this week?", "2 emails from Mike arrived this week:", ["OK", "HOLD"]),
    ("mail received in the last 2 days", "arrived in the last 2 days:", ["PO", *YESTERDAY, "APP4", "AGING"]),
    ("invoices over $20,000 that came in this month", "are over $20,000 and arrived this month:", ["APP4", "PR"]),
])
def test_what_came_in_is_the_mail_of_those_days(talk, question, says, listed):
    said = talk(question)
    assert says in said and talk.ids == listed, said


@pytest.mark.parametrize("question, says, listed", [
    ("what did I miss yesterday?", "5 emails arrived yesterday:", YESTERDAY),
    ("did I miss anything yesterday?", "5 emails arrived yesterday:", YESTERDAY),
    ("what did we miss last week?", "8 emails arrived last week:", LAST_WEEK),
    ("what did I miss while I was on vacation last week?", "8 emails arrived last week:", LAST_WEEK),
    ("which bills did I miss last week?", "4 emails with a bill arrived last week:", ["APP4", "PR", "GR", "LT"]),
    ("what did I miss while on vacation last week?", "8 emails arrived last week:", LAST_WEEK),
    ("what did we miss during last week?", "8 emails arrived last week:", LAST_WEEK),
    ("did I miss anything important yesterday?", "5 emails arrived yesterday:", YESTERDAY),
    ("did I miss any emails from Lakeside last week?", "1 email from Lakeside arrived last week:", ["LT"]),
])
def test_what_did_i_miss_is_what_came_in(talk, question, says, listed):
    said = talk(question)
    assert says in said and talk.ids == listed and "For other days" not in said, said


@pytest.mark.parametrize("question", ["what did I miss?", "What have I missed", "did I miss anything?", "what emails did I miss?", "anything I missed?", "what did I miss while I was out?",
                                      "did I miss anything important?", "what did I miss while I was away on vacation?"])
def test_what_did_i_miss_with_no_day_is_yesterday_and_says_how_to_ask_for_more(talk, question):
    said = talk(question, "HS")
    assert "5 emails arrived yesterday:" in said and talk.ids == YESTERDAY and "For other days, name them: *what did I miss since Monday?*" in said
    assert "1 email arrived on Friday December 18" in talk("and on Friday?")


@pytest.mark.parametrize("question", ["did we miss a payment last week?", "did I miss any deadlines this week?", "did we miss the discount last month?",
                                      "which deadlines did I miss last week?", "which bills did we miss paying last month?", "what discounts did we miss last month?"])
def test_a_thing_missed_is_not_mail_missed(question):
    assert asked.came(question, TODAY) is None and asked.missed(question) == question


def test_nothing_from_someone_then_says_so_and_how_much_else_came(talk):
    said = talk("did anything come in from Harbor Steel last week?")
    assert "No email from Harbor Steel arrived last week." in said and "8 other emails did" in said and talk.ids == []


def test_the_held_email_of_those_days_is_named_and_not_read(talk):
    said = talk("what came in last week?")
    line = next(line for line in said.splitlines() if "Updated bank details" in line)
    assert "held as possible payment fraud" in line and "$" not in line


def test_more_than_a_page_says_how_many_there_are(talk):
    said = talk("mail since November 1")
    assert "18 emails arrived since Sunday November 1:" in said and "The newest 12 are listed." in said


def test_what_came_in_goes_on(talk):
    talk("what came in yesterday?")
    assert "1 email arrived on Friday December 18" in talk("and on Friday?") and talk.ids == ["PR"]
    talk("bills over $5,000")
    assert "Of the 5 emails in the last answer, 2 arrived last week:" in talk("which of those came in last week?")


@pytest.mark.parametrize("question", [
    "what did we pay last week?", "how much did we receive last week?", "what is due by Friday?", "what do I need to do today?", "which bills are due this month?",
    "what meetings do I have this week?", "bank statement for November", "what's urgent this morning?", "who is out next week?", "emails I sent yesterday", "what will come in tomorrow?",
    "the email about Friday's visit",
])
def test_a_day_that_is_not_when_mail_came(question):
    assert asked.came(question, TODAY) is None


def test_the_days_are_read_quickly():
    begun = time.perf_counter()
    for text in ("emails from last week and from " * 300, "what did a send " * 600, "the past " * 1000, "who vendors " * 2000, "we owe each " * 2000, "did i miss the my " * 1000):
        asked.came(text, TODAY)
        asked.goes_on("bills over $5,000", text)
        asked.missed(text)
        bills_asked.asks_who_is_owed(text)
        asked.due(text, TODAY)
    assert time.perf_counter() - begun < 3


def test_the_model_is_given_the_mail_that_came_in_and_nothing_a_held_email_says(filled, monkeypatch):
    settings, store = filled
    seen = {}

    class Told(Exception):
        pass

    def workspace(_store, _settings, emails, **kwargs):
        seen.update(kwargs, emails=emails)
        raise Told

    monkeypatch.setattr(assistant, "llm_active", lambda _settings: True)
    monkeypatch.setattr(assistant.agent, "Workspace", workspace)
    with pytest.raises(Told):
        list(assistant.answer_stream(store, settings, "what came in last week?", today=TODAY.isoformat()))
    assert [email.id for email in seen["emails"]] == LAST_WEEK
    assert "8 emails arrived last week:" in seen["past"] and "held as possible payment fraud" in seen["past"]
    sent = str(assistant.build_messages("what came in last week?", seen["emails"], notes=seen["past"], budget=60_000))
    # Its sender picked its subject too, so the list the model reads names it only as held (docs/SECURITY.md).
    assert "**Held as possible payment fraud**" in seen["past"] and "Updated bank details" not in sent
    assert "****0021" not in sent and "keep this confidential" not in sent


@pytest.mark.parametrize("question", [
    "did we get the November AR aging?", "email from Owen about the November AR aging", "who sent the November aging?", "did anyone send the October statement?",
    "have we received the pay app for November from Summit?", "did we get the invoice dated December 13?", "did Harbor send the December 13 invoice?", "did Priya send the Monday report?",
    "did we get the Q3 report?", "emails from April Jones",
])
def test_a_month_that_names_a_paper_or_a_person_is_not_when_mail_came(question):
    assert asked.came(question, TODAY) is None


@pytest.mark.parametrize("question, said", [
    ("what invoices came in in November?", "in November"), ("invoices received in November from Harbor", "in November"), ("emails from March", "in March"),
    ("Monday's emails", "on Monday December 21"), ("what came in Friday morning?", "on Friday December 18"), ("did we get the November aging yesterday?", "yesterday"),
    ("emails dated December 14", "on Monday December 14"),
])
def test_the_days_mail_came_are_still_read(question, said):
    assert asked.came(question, TODAY).said == said


def test_the_november_aging_that_came_in_december_is_found(talk):
    assert "No email" not in talk("did we get the November AR aging?") and "AGING" in talk.ids


def test_which_of_those_are_from_someone_lists_only_theirs(talk):
    talk("bills over $5,000")
    assert "Of the 5 emails in the last answer, these 2 fit:" in talk("which of those are from Summit?") and set(talk.ids) == {"APP3", "APP4"}
    talk("what came in on Sunday?")
    talk("which of those are bills?")
    assert talk.ids == ["APP4"]


@pytest.mark.parametrize("question, listed", [
    ("which of those are not from Summit?", {"PR", "TC", "HS"}),
    ("which ones aren't from Summit?", {"PR", "TC", "HS"}),
    ("are any of those from someone other than Summit?", {"PR", "TC", "HS"}),
    ("all of those except Summit and Harbor Steel", {"PR", "TC"}),
    ("which of those are not from Pinnacle, Summit or Lakeside?", {"TC", "HS"}),
    ("which of those are not overdue?", {"PR", "APP4", "HS"}),
])
def test_which_of_those_are_not_leaves_them_out(talk, question, listed):
    talk("bills over $10,000")
    assert set(talk.ids) == {"APP3", "APP4", "PR", "TC", "HS"}
    said = talk(question)
    assert set(talk.ids) == listed, said


@pytest.mark.parametrize("question, listed", [
    ("which of those are not bills?", {"AGING", "HELD", "W9", "VISIT"}),
    ("which of those isn't a bill?", {"AGING", "HELD", "W9", "VISIT"}),
    ("which of those are bills but not from Summit?", {"PR", "GR", "LT"}),
    ("which of those are not from Summit but are bills?", {"PR", "GR", "LT"}),
    ("which of those are not overdue?", {"AGING", "PR", "GR", "LT", "VISIT"}),
])
def test_which_of_the_mail_just_listed_are_not_bills(talk, question, listed):
    talk("what came in last week?")
    said = talk(question)
    assert set(talk.ids) == listed, said


def test_when_all_or_none_of_them_are_not_it_says_so(talk):
    talk("what bills came in last week?")
    assert "None of the 4 emails in the last answer fits." in talk("which of those are not bills?")
    talk("what bills came in last week?")
    assert "All 4 emails in the last answer fit:" in talk("which of those are not from Harbor Steel?") and len(talk.ids) == 4
    # What an email doesn't say of itself: all are listed, and none is said to fit.
    talk("what bills came in last week?")
    said = talk("which of those have I not answered?")
    assert "The emails of the last answer:" in said and len(talk.ids) == 4


@pytest.mark.parametrize("question, listed", [
    ("which are not from Summit?", {"PR", "TC", "HS"}),
    ("just the ones not from Summit", {"PR", "TC", "HS"}),
    ("which of those are neither from Summit nor Harbor?", {"PR", "TC"}),
    ("which of those are not overdue and not from Summit?", {"PR", "HS"}),
    ("which of those are from Summit and not overdue?", {"APP4"}),
    ("which of those are overdue and from Summit?", {"APP3"}),
    ("which of those is the biggest and not from Summit?", {"PR", "TC", "HS"}),
])
def test_which_of_those_reads_the_day_and_whose_together(talk, question, listed):
    talk("bills over $10,000")
    said = talk(question)
    assert set(talk.ids) == listed and "fit" in said, said


@pytest.mark.parametrize("question", ["which ones do not have an attachment?", "which of those are not duplicates?", "which of those are not in English?"])
def test_what_cannot_be_told_of_them_is_not_said_to_fit(talk, question):
    talk("what came in last week?")
    said = talk(question)
    assert "The emails of the last answer:" in said and "fit" not in said, said


def test_whether_one_bill_is_not_overdue_is_told_of_that_bill(talk):
    assert "This is overdue:" in talk("is TC-20418 not overdue?") and talk.ids == ["TC"]


def test_the_order_asked_for_last_is_the_one_read(talk):
    assert asked.goes_on("which bills are overdue, the largest first?", "and the smallest?", listing=True) == "which bills are overdue, the smallest first?"
    assert asked.goes_on("bills due by Monday, the largest first?", "and over $2,000?", listing=True) == "bills due by Monday, the largest first over $2,000?"


@pytest.mark.parametrize("today, question, said", [
    (TODAY, "what came in over the weekend?", "from Saturday December 19 to Sunday December 20"), (TODAY, "emails from last weekend", "from Saturday December 19 to Sunday December 20"),
    (date(2026, 12, 20), "what came in this weekend?", "from Saturday December 19 to Sunday December 20"),
    (date(2026, 12, 19), "what bills came in last weekend?", "from Saturday December 12 to Sunday December 13"),
    (date(2023, 1, 2), "what came in over the weekend?", "from Saturday December 31 to Sunday January 1"),
    (TODAY, "what bills came in December 1 to December 10?", "from Tuesday December 1 to Thursday December 10"),
])
def test_a_weekend_and_a_run_of_days(today, question, said):
    came = asked.came(question, today)
    assert came.said == said and (came.spans[0][1] - came.spans[0][0]).days in (1, 9)


@pytest.mark.parametrize("question", ["who sent the AR aging November email?", "did we get the AR aging November?"])
def test_a_month_after_the_paper_it_names_is_not_when_mail_came(talk, question):
    assert "No email" not in talk(question) and "AGING" in talk.ids


def test_what_they_sent_with_an_email_open_is_what_its_sender_sent(talk):
    assert "1 email from Lakeside Tooling arrived last week:" in talk("did they send anything last week?", "ASK") and talk.ids == ["LT"]
    assert "No email from Harbor Steel arrived yesterday." in talk("what did they send yesterday?", "HS")


@pytest.mark.parametrize("question, listed", [
    ("bills that are approved but not on hold", {"TC"}), ("approved bills not on hold", {"TC"}),
    ("which bills have an OK and are not on hold?", {"TC"}), ("which bills have no OK and are not on hold?", OWED - {"TC"}),
])
def test_an_ok_asked_for_beside_no_hold_is_not_dropped(talk, question, listed):
    talk(question)
    assert set(talk.ids) == listed


def test_a_question_about_all_mail_is_answered_with_a_held_email_open(talk):
    said = talk("what came in last week?", "HELD")
    assert "8 emails arrived last week:" in said and "held as possible payment fraud: verify by phone" in said
    said = talk("what's our biggest bill?", "HELD")
    assert "the largest first:" in said and "HELD" not in talk.ids
    assert "I won't answer questions about what it says" in talk("how much is due?", "HELD")
    assert "I won't answer questions about what it says" in talk("is this due by Friday?", "HELD")


def test_the_model_never_has_the_held_email_that_is_open_as_the_one_on_screen(filled, monkeypatch):
    settings, store = filled
    seen = {}

    class Told(Exception):
        pass

    def workspace(_store, _settings, emails, **kwargs):
        seen.update(kwargs, emails=emails)
        raise Told

    monkeypatch.setattr(assistant, "llm_active", lambda _settings: True)
    monkeypatch.setattr(assistant.agent, "Workspace", workspace)
    for question in ("what came in last week?", "what's our biggest bill?", "bills over $5,000"):
        with pytest.raises(Told):
            list(assistant.answer_stream(store, settings, question, today=TODAY.isoformat(), email_id="HELD"))
        sent = str(assistant.build_messages(question, seen["emails"], notes=seen["past"], budget=60_000, current_id=seen["current_id"]))
        assert seen["current_id"] is None and "88812345" not in sent and "keep this confidential" not in sent


# Whose bills are left out, with no list before it ----------------------------------------------------------------------

REST = {"MW", "TC", "GR", "HS", "LT", "PR"}  # all but Summit's two


@pytest.mark.parametrize(("question", "ids"), [
    ("which bills are not from Summit?", REST),
    ("Which invoices aren't from Summit Electrical?", REST),
    ("all bills except Summit", REST),
    ("show me the bills other than Summit's", REST),
    ("list all bills except the ones from Summit and Harbor Steel", REST - {"HS"}),
    ("which bills are not from Summit, Metro Waste or Harbor Steel?", REST - {"HS", "MW"}),
    ("bills not from Summit due this week", {"GR", "HS"}),
    ("which bills are overdue and not from Summit?", {"MW", "TC"}),
    ("which bills over $5,000 are not from Summit?", {"TC", "HS", "PR"}),
])
def test_a_vendor_left_out_is_left_out(talk, question, ids):
    said = talk(question)
    assert set(talk.ids) - {"HOLD", "OK"} == ids, said
    assert "not from Summit" in said and "**Summit" not in said


@pytest.mark.parametrize("question", ["what isn't approved yet?", "What hasn't been approved?", "which are not approved?", "anything not approved?", "which bills are not approved?"])
def test_what_has_no_ok_is_not_what_has_one(talk, question):
    said = talk(question)
    assert "didn't find an OK yet" in said and "TC" not in talk.ids, said


@pytest.mark.parametrize(("question", "ids"), [
    ("what is approved?", {"TC"}), ("which bills are from Summit?", {"APP3", "APP4"}), ("which bills are not on hold?", OWED),
])
def test_the_plain_question_is_read_as_before(talk, question, ids):
    said = talk(question)
    assert set(talk.ids) - {"HOLD", "OK"} == ids, said


@pytest.mark.parametrize("question", ["how much do we owe Summit right now, and is anything overdue?", "what do we owe Summit and is any of it late?"])
def test_what_we_owe_and_whether_it_is_late_is_still_answered_with_what_we_owe(talk, question):
    said = talk(question)
    assert "$101,200.00 on 2 bills" in said and "overdue" in said, said


# "As of today" is now, not a due date --------------------------------------------------------------------------------


@pytest.mark.parametrize("question", [
    "what do we owe Harbor Steel as of today?", "What do we owe Lakeside Tooling as of now?", "what do we still owe Pinnacle as of this morning?",
])
def test_what_we_owe_as_of_today_is_not_only_what_is_due_today(talk, question):
    said = talk(question)
    assert "due today" not in said and ("12,640.00" in said or "2,310.00" in said or "27,980.50" in said), said


@pytest.mark.parametrize("question", ["did the Harbor Steel payment go out?", "Has the check to Lakeside Tooling gone out?"])
def test_asked_whether_a_payment_went_out_it_says_it_cant_see_that(talk, question):
    said = talk(question)
    assert "can't see from the mail what has been paid" in said, said
