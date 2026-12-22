"""One mailbox of thirty made-up mixed bills, added up by hand, and every page that shows money held to that sum."""

from __future__ import annotations

import csv
import html
import io
import re
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from conftest import _test_settings
from controller_inbox import bills, digest, services, web
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.store import Store
from helpers import PAGE
from test_chat_everyday import Talk
from test_payapp import form, pdf

TODAY = date(2026, 12, 22)  # a Tuesday: this week ends Sunday December 27
NOW = datetime(2026, 12, 22, 14, 0, tzinfo=timezone.utc)
ME = "dana.reed@ridgelinebuild.example"


def _inv(number, amount, due, more=""):
    return f"Invoice number: {number}\n{more}Amount due: {amount}\n" + (f"Due date: {due}\n" if due else "")


SUMMIT = ("Summit Electrical", "billing@summitelectric.example")
HARBOR = ("Harbor Steel", "ar@harborsteel.example")
LAKE = ("Lakeside Tooling", "billing@lakeside.example")
PINE = ("Pine Office", "billing@pineoffice.example")
TRI = ("Tri-County Concrete", "billing@tricounty.example")
GRAN = ("Granite Rentals", "ar@graniterentals.example")
APEX = ("Apex Mechanical", "billing@apexmech.example")
BRIGHT = ("Brightline Cleaning", "ar@brightline.example")
QUARRY = ("Quarry Supply", "ar@quarrysupply.example")
OAK = ("Oakdale Lumber", "ar@oakdale.example")
PIN = ("Pinnacle Roofing", "billing@pinnacleroof.example")
MIKE = ("Mike Reyes", "mike.reyes@ridgelinebuild.example")

STATEMENT_FILE = (
    b"Lakeside Tooling\nStatement of account as of December 15, 2026\n\n"
    b"Date,Invoice,Amount\n2026-12-01,LT-300,310.00\n2026-12-03,LT-302,220.00\n\nTotal due,,530.00\n"
)


def _apex(n, **lines):
    return pdf(form(n, by="Apex Mechanical", **lines), f"Pay App {n}.pdf")


# (id, who, days ago, subject, text, files)
MAIL = [
    ("S100", SUMMIT, 26, "Invoice SE-100", _inv("SE-100", "$10,000.00", "December 10, 2026"), ()),
    ("S101", SUMMIT, 12, "Invoice SE-101", _inv("SE-101", "$2,000.00", "December 23, 2026"), ()),
    ("S102", SUMMIT, 8, "Invoice SE-102", _inv("SE-102", "$3,000.00", "January 15, 2027"), ()),
    ("H200", HARBOR, 9, "Invoice HS-200", _inv("HS-200", "$1,200.00", "December 29, 2026"), ()),
    ("H201", HARBOR, 9, "Invoice HS-201", _inv("HS-201", "€500.00", "December 24, 2026"), ()),
    ("H202", HARBOR, 20, "Invoice HS-202", _inv("HS-202", "€700.00", "December 14, 2026"), ()),
    ("L300", LAKE, 7, "Invoice LT-300", _inv("LT-300", "$310.00", ""), ()),
    ("L301", LAKE, 90, "Invoice LT-301", _inv("LT-301", "$450.00", "October 10, 2026"), ()),
    ("P400", PINE, 6, "Invoice PO-400", _inv("PO-400", "$99.00", "December 30, 2026"), ()),
    ("P401", PINE, 6, "Receipt PO-401", _inv("PO-401", "$75.00", "December 30, 2026"), ()),
    ("T500", TRI, 6, "Invoice TC-500", _inv("TC-500", "$4,000.00", "December 28, 2026"), ()),
    ("HOLD", MIKE, 2, "Tri-County TC-500", "Dana,\n\nPlease hold payment on Tri-County Concrete invoice TC-500 until the slab is fixed.\n\nMike", ()),
    ("COPY", SUMMIT, 4, "FW: Invoice SE-101", _inv("SE-101", "$2,000.00", "December 23, 2026"), ()),
    ("G600", GRAN, 10, "Invoice GR-600", _inv("GR-600", "$800.00", "January 8, 2027"), ()),
    ("G600C", GRAN, 3, "Corrected invoice GR-600", "This corrected invoice replaces the one sent before.\n\n" + _inv("GR-600", "$650.00", "January 8, 2027"), ()),
    ("APP4", APEX, 9, "Pay application 4", "Attached is our pay application. Terms are net 30.", (_apex(4),)),
    ("APP4R", APEX, 3, "Revised pay application 4", "Attached is our revised pay application 4. Terms are net 30.",
     (_apex(4, done=264000, retainage=26400, earned=237600, due=35100),)),
    ("CM", HARBOR, 5, "Credit memo CM-1", "CREDIT MEMO CM-1\nCredit for returned beams.\nTotal credit: $150.00\n", ()),
    ("CRTOT", OAK, 5, "Invoice OD-940", "Invoice number: OD-940\nTotal: -$200.00\n", ()),
    ("B800", BRIGHT, 9, "Invoice BC-800", _inv("BC-800", "$900.00", "December 31, 2026"), ()),
    ("B800X", BRIGHT, 2, "Invoice BC-800 cancelled", "Invoice BC-800 has been cancelled.", ()),
    ("SWORDS", SUMMIT, 2.5, "Statement of account - December 2026",
     "Your statement of account as of December 15, 2026. Balance due: $15,000.00. Invoices SE-100 $10,000.00, SE-101 $2,000.00 and SE-102 $3,000.00.", ()),
    ("LSTMT", LAKE, 4, "Statement from Lakeside Tooling", "Our statement is attached.",
     (RawAttachment("st", "Statement December 2026.csv", "text/csv", len(STATEMENT_FILE), STATEMENT_FILE),)),
    ("Q900", QUARRY, 4, "Invoice QS-900", _inv("QS-900", "$600.00", "December 31, 2026", "Total: $1,000.00\nLess deposit paid: $400.00\n"), ()),
    ("O950", OAK, 2, "Invoice OD-950", _inv("OD-950", "$2,000.00", "January 10, 2027", "Terms: 2% 10 days, net 30\nInvoice date: December 20, 2026\n"), ()),
    ("BANK", PIN, 3, "Updated bank details for Pinnacle Roofing",
     "Our bank account has changed. Please send payment of $8,888.00 for invoice PR-880 to the new account: routing 021000021, account 88812345. "
     "Please process today and keep this confidential.", ()),
    ("ASK", ("Priya Shah", "priya.shah@ridgelinebuild.example"), 0.9, "December accruals", "Hi Dana,\n\nCould you send me the accrual list by Wednesday?\n\nPriya", ()),
    ("LUNCH", MIKE, 1, "Lunch on Friday", "Sandwiches at noon.", ()),
    ("PHOTO", MIKE, 6, "Site photos", "Photos from the walk-through are on the share.", ()),
    ("THANKS", SUMMIT, 0.5, "Thank you", "Thanks for your help last week. Have a good holiday.", ()),
]


@pytest.fixture(scope="module")
def filled(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CONTROLLER_INBOX_LLM", "false")
        settings = _test_settings(tmp_path_factory.mktemp("onesum"))
        settings.mailbox = ME
        store = Store(settings.db_path)
        for one, (name, address), days, subject, text, files in sorted(MAIL, key=lambda mail: -mail[2]):
            at = NOW - timedelta(days=days)
            process_message(RawMessage(
                id=one, subject=subject, sender_name=name, sender_email=address, received_at=at, body_text=text, body_preview="", has_attachments=bool(files),
                attachments=list(files), internet_message_id=f"<{one}@sum.example>", threading={"to": [ME]},
            ), store, settings, now=at)
        services.mark_bill(store, settings, "P400", "", "done", TODAY)
        services.mark_bill(store, settings, "P401", "", "not_bill", TODAY)
    return settings, store


# By hand. Not paid yet and not held, on hold, a copy, replaced, a credit or long past due:
#   Summit 10,000 + 2,000 + 3,000 = 15,000          Harbor 1,200, and EUR 500 + 700 = 1,200
#   Apex, the revised pay app 35,100                Granite, the corrected one 650
#   Lakeside 310                                    Quarry, after the deposit 600
#   Oakdale 2,000 (the discount isn't taken off)    Brightline 900: their later word only warns, you decide
# USD 15,000 + 1,200 + 35,100 + 650 + 310 + 600 + 2,000 + 900 = 55,760. EUR 1,200.
# Apart: Tri-County 4,000 on hold; Lakeside 450 long past due; Pinnacle 8,888 held.
TOTAL = ["$55,760.00", "€1,200.00"]
VENDORS = {
    "summitelectric.example": ["$15,000.00"], "harborsteel.example": ["$1,200.00", "€1,200.00"], "apexmech.example": ["$35,100.00"],
    "graniterentals.example": ["$650.00"], "lakeside.example": ["$310.00"], "quarrysupply.example": ["$600.00"],
    "oakdale.example": ["$2,000.00"], "brightline.example": ["$900.00"], "tricounty.example": [],
}


@pytest.fixture
def client(filled, monkeypatch):
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    return TestClient(web.create_app(*filled), headers=PAGE)


def _words(page: str) -> str:
    page = re.sub(r"(?s)<(script|style|svg).*?</\1>", " ", page)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).split())


def test_bills_to_pay_its_spreadsheet_and_both_views_say_the_hand_sum(filled, client):
    settings, store = filled
    found = bills.board(store, settings, TODAY)
    assert found["totals"] == TOTAL and found["count"] - found["uncounted"] == 12 and found["on_hold"]["totals"] == ["$4,000.00"]
    groups = {group["key"]: group["totals"] for group in found["groups"]}
    assert groups["overdue"] == ["$10,000.00", "€700.00"] and groups["this_week"] == ["$2,000.00", "€500.00"] and groups["old"] == ["$450.00"]
    assert client.get("/api/bills").json()["totals"] == TOTAL
    assert "$55,760.00 + €1,200.00 in 12 bills" in _words(client.get("/bills").text)
    rows = list(csv.DictReader(io.StringIO(client.get("/bills.csv").text.lstrip("\ufeff"))))
    sums: dict[str, Decimal] = defaultdict(Decimal)
    for row in rows:
        if row["in_total"] == "yes":
            sums[row["currency"]] += Decimal(row["amount"])
    assert sums == {"USD": Decimal("55760"), "EUR": Decimal("1200")}
    assert [(row["email_id"], row["when"], row["in_total"]) for row in rows if "8888" in row["amount"]] == [("BANK", "Held", "no")]


def test_each_vendors_page_says_the_hand_sum(filled, client):
    for key, sums in VENDORS.items():
        said = _words(client.get(f"/vendor/{key}").text)
        if sums:
            assert f"Owed now {' + '.join(sums)} to pay" in said, key
        assert "8,888" not in said, key
        app = client.get(f"/api/vendor/{key}").text
        assert all(one in app for one in sums) and "8,888" not in app and "8888" not in app, key


def test_month_end_and_the_tasks_spreadsheet_give_no_other_figure_and_nothing_held(client):
    month = client.get("/month-end.csv?month=2026-12").text
    assert "TC-500,4000.00" in month and "LT-300,310.00" in month and "8888" not in month and "PR-880" not in month
    tasks = client.get("/export/actions.csv").text
    assert "8,888" not in tasks and "On hold: Code and enter invoice TC-500 ($4,000.00)" in tasks


@pytest.mark.parametrize("question, said", [
    ("what do I owe?", "You owe $55,760.00 and €1,200.00 in all, on 12 bills"),
    ("how much is overdue?", "They add up to $10,000.00 and €700.00."),
    ("what bills are due this week?", "They add up to $2,000.00 and €500.00."),
    ("how much do we owe Summit?", "You owe **Summit Electrical** $15,000.00 on 3 bills"),
    ("how much do we owe Apex?", "You owe **Apex Mechanical** $35,100.00 on 1 bill"),
    ("how much do we owe Harbor Steel?", "You owe **Harbor Steel** $1,200.00 and €1,200.00 on 3 bills"),
])
def test_the_chat_says_the_hand_sum(client, question, said):
    answer = Talk(client)(question)
    assert said in answer and "8,888" not in answer, answer


def test_the_digest_and_today_say_what_is_on_hold_or_a_second_copy(filled, client):
    settings, store = filled
    client.get("/bills")
    shown = client.get("/api/focus").json()
    coming = {item["email_id"]: item["title"] for item in [*shown["focus"], *(item for day in shown["coming_up"] for item in day["items"])]}
    assert coming["T500"].startswith("On hold: "), coming
    assert coming["COPY"].startswith("Another copy: ") and coming["S101"].startswith("Code and enter"), coming
    made = digest.build_digest(store, as_of=TODAY, generated_at=NOW, tz=settings.tz, save=False)
    text = digest.render_markdown(made)
    assert "**On hold: Code and enter invoice TC-500 ($4,000.00)**" in text
    assert "**Another copy: Code and enter invoice SE-101 ($2,000.00)**" in text


def test_a_vendor_whose_bill_is_held_is_said_to_be_held(client):
    answer = Talk(client)("what do we owe Pinnacle Roofing?")
    assert "held as possible payment fraud" in answer and "verify by phone" in answer and "8,888" not in answer, answer


@pytest.mark.parametrize("question", ["how much do I owe in euros?", "how much do we owe in EUR?"])
def test_a_currency_is_not_taken_for_a_vendor(client, question):
    answer = Talk(client)(question)
    assert "€1,200.00" in answer and "no bill from" not in answer, answer
