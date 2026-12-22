"""A subcontractor's pay application (payapp.py): listed for the payment it asks for, its lines read and added up again,
compared with last month's, and said plainly when it can't be."""

from __future__ import annotations

import copy
import io
import re
import time
from datetime import date, datetime, timedelta, timezone

import pytest

from controller_inbox import bills, fraud, payapp, services, teach
from controller_inbox.models import DocumentType, RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from helpers import PAGE
from pdffactory import Text, build_pdf

TODAY = date(2026, 9, 22)
NOW = datetime(2026, 9, 22, 13, 0, tzinfo=timezone.utc)
FOUR = {"original": 412000, "changes": 18450, "contract": 430450, "done": 268000, "retainage": 26800, "earned": 241200, "previous": 202500, "due": 38700}
THREE = {**FOUR, "done": 225000, "retainage": 22500, "earned": 202500, "previous": 150000, "due": 52500}

SCAN = "[Scanned page 1 read with OCR: check figures against the file.]\n\n"
CRAMPED = """[page 1]
[heading]
APPLICATION AND CERTIFICATE FOR PAYMENT AIA DOCUMENT G702
[facts]
APPLICATION NO: 4
PERIOD TO: 11/30/2026
[table]
TO OWNER: Ridgeline Builders Inc | PROJECT: 24-118 Riverside Medical
FROM CONTRACTOR: Summit Electrical LLC | VIA ARCHITECT:
1. ORIGINAL CONTRACT SUM | $412,000.00
(empty) | (empty) | knowledge, information and belief the Work covered by this Application
2. Net change by Change Orders | $18,450.00 | for Payment has been completed in accordance with the Contract
3. CONTRACT SUM TO DATE (Line 1 ± | (empty) | for which previous Certificates for Payment were issued.
(empty) | $430,450.00
2)
4. TOTAL COMPLETED & STORED TO
(empty) | $268,000.00 | By: ____________ Date: 12/15/2026
DATE
5. RETAINAGE: ARCHITECT'S CERTIFICATE FOR PAYMENT
a. 10 % of Completed Work | (empty) | AMOUNT CERTIFIED $ ____________
(empty) | 26,800.00
b. 10 % of Stored Material | (empty) | CHANGE
(empty) | 0.00
[table]
(Column F on G703) Total Retainage (Lines 5a + 5b or Total in: $26,800.00 | ORDER SUMMARY: not listed
(Column F on G703) Total Retainage (Lines 5a + 5b or Total in: 6. TOTAL EARNED LESS RETAINAGE | ORDER SUMMARY: Total
(Column F on G703) Total Retainage (Lines 5a + 5b or Total in: $241,200.00 (Line 4 Less Line 5 Total) | ORDER SUMMARY: changes
(Column F on G703) Total Retainage (Lines 5a + 5b or Total in: 7. LESS PREVIOUS CERTIFICATES | ORDER SUMMARY: approved | $18,450.00
7. LESS PREVIOUS CERTIFICATES | FOR PAYMENT $202,500.00
(Line 6 from prior Certificate)
8. CURRENT PAYMENT DUE | $38,700.00
9. BALANCE TO FINISH, INCLUDING | (empty) | Total
RETAINAGE | $189,250.00
"""
OCR = SCAN + """[page 1]
APPLICATION AND CERTIFICATE FOR PAYMENT
TO: Ridgeline Builders Inc PROJECT: 24-118 Riverside Medical
FROM: SummitElectricalLLC APPLICATIONNO: 4 PERIOD TO: 11/30/2026
1. ORIGINALCONTRACTSUM $412,000.00
2. Net change by Change Orders $18,450.00
3. CONTRACTSUMTODATE (Line 1+2) $430,450.00
4. TOTALCOMPLETED&STOREDTODATE $268,000.00
5. RETAINAGE $26,800.00
6. TOTALEARNEDLESSRETAINAGE $241,200.00
7. LESSPREVIOUSCERTIFICATESFORPAYMENT $202,500.00
8. CURRENTPAYMENTDUE $38,700.00
9. BALANCETOFINISH, INCLUDINGRETAINAGE $189,250.00
"""
SERVICE = """[page 1]
[heading]
Subcontractor Invoice #4
[notes]
Commitment SC-24118-26 | Riverside Medical | Billing period 11/01/26 - 11/30/26 | Status: Approved
[table]
Summary | Amount
Summary: Original Contract Sum | Amount: $412,000.00
Summary: Net Change by Change Orders | Amount: $18,450.00
Summary: Contract Sum to Date | Amount: $430,450.00
Summary: Total Completed and Stored to Date | Amount: $268,000.00
Summary: Total Retainage | Amount: $26,800.00
Summary: Total Earned Less Retainage | Amount: $241,200.00
Summary: Less Previous Certificates for Payment | Amount: $202,500.00
Summary: Current Payment Due | Amount: $38,700.00
Summary: Balance to Finish Including Retainage | Amount: $189,250.00
"""
OWN = """[page 1]
[heading]
Alamo Drywall
Progress Billing No. 2
[facts]
Job: 2425 Oakhurst Period ending 12/15/2026
[table]
Contract amount | $88,000.00
Approved changes | $4,000.00
Revised contract | $92,000.00
Work completed to date (48%) | $44,000.00
Retention held (10%) | $4,400.00
Net earned | $39,600.00
Previously billed | $19,800.00
This billing | $19,800.00
"""
DUE_ONLY = """[page 1]
Delgado Concrete
APPLICATION FOR PAYMENT NO. 4
Job 2214 Maple Street
Work completed this period | $48,200.00
Less retainage 10% | $4,820.00
Total due this application | $43,380.00
"""


def _money(value) -> str:
    return f"(${abs(value):,.2f})" if value < 0 else f"${value:,.2f}"


def form(n=4, by="Summit Electrical LLC", job="24-118 Riverside Medical", period="11/30/2026", to="Ridgeline Builders Inc", **lines) -> list[str]:
    v = {**FOUR, **lines}
    return [
        "APPLICATION AND CERTIFICATE FOR PAYMENT", f"TO OWNER: {to}", f"PROJECT: {job}", f"FROM CONTRACTOR: {by}",
        *([f"APPLICATION NO: {n}"] if n else []), f"PERIOD TO: {period}",
        f"1. ORIGINAL CONTRACT SUM {_money(v['original'])}", f"2. Net change by Change Orders {_money(v['changes'])}",
        f"3. CONTRACT SUM TO DATE {_money(v['contract'])}", f"4. TOTAL COMPLETED & STORED TO DATE {_money(v['done'])}",
        f"5. RETAINAGE {_money(v['retainage'])}", f"6. TOTAL EARNED LESS RETAINAGE {_money(v['earned'])}",
        f"7. LESS PREVIOUS CERTIFICATES FOR PAYMENT {_money(v['previous'])}", f"8. CURRENT PAYMENT DUE {_money(v['due'])}",
    ]


def pdf(rows: list[str], name="Pay App 4.pdf") -> RawAttachment:
    data = build_pdf([[Text(60, 740 - 24 * n, row, 11) for n, row in enumerate(rows)]])
    return RawAttachment(name, name, "application/pdf", len(data), data)


def workbook(rows: list[tuple], name="Pay App 4.xlsx") -> RawAttachment:
    from openpyxl import Workbook

    book, out = Workbook(), io.BytesIO()
    for row in rows:
        book.active.append(row)
    book.save(out)
    return RawAttachment(name, name, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", len(out.getvalue()), out.getvalue())


def send(store, settings, *files, id="p4", days=1, sender="billing@summitelectric.example", name="Summit Electrical", subject="Pay application",
         body="Attached is our pay application. Terms are net 30.", to="ap@ridgelinebuild.example"):
    return process_message(
        RawMessage(id=id, subject=subject, sender_name=name, sender_email=sender, received_at=NOW - timedelta(days=days), body_text=body, body_preview="",
                   has_attachments=bool(files), attachments=list(files), internet_message_id=f"<{id}@x>", threading={"to": [to]}),
        store, settings, now=NOW,
    )


def drop(store, settings, n, rows, *, to="ap@ridgelinebuild.example", days=1):
    """The pay app as a saved email in the drop folder, whose file is kept to look at."""
    from email.message import EmailMessage
    from email.utils import format_datetime

    from controller_inbox.folder_mail import ingest_folder

    message = EmailMessage()
    message["Subject"], message["From"], message["To"] = f"Pay application {n}", "Summit Electrical <billing@summitelectric.example>", to
    message["Date"], message["Message-ID"] = format_datetime(datetime.now(timezone.utc) - timedelta(days=days)), f"<{n}-{days}@x>"
    message.set_content("Attached is our pay application. Terms are net 30.")
    message.add_attachment(pdf(rows).content, maintype="application", subtype="pdf", filename=f"Pay App {n}.pdf")
    settings.ensure_data_dir()
    (settings.inbox_incoming / f"{n}.eml").write_bytes(message.as_bytes())
    (email,) = ingest_folder(store, settings)
    return email


def rows_of(store, settings) -> list[dict]:
    return [bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]]


def tasks(store, id="p4") -> list[str]:
    return [item.title for item in store.get_email(id).actions if item.status == "open"]


def said(store, settings, id="p4") -> list[str]:
    (card,) = payapp.view(store, settings, store.get_email(id))
    return [check["text"] for check in card["checks"]]


# Reading --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("text, n, due, held, before, done, contract", [
    (CRAMPED, 4, 38700, 26800, 202500, 268000, 430450),
    (OCR, 4, 38700, 26800, 202500, 268000, 430450),
    (SERVICE, 4, 38700, 26800, 202500, 268000, 430450),
    (OWN, 2, 19800, 4400, 19800, 44000, 92000),
    ("\n".join(form()), 4, 38700, 26800, 202500, 268000, 430450),
    ("[page 1]\n" + "\n".join(form()) + "\n[page 2]\nCONTINUATION SHEET\nITEM | WORK\n1 | $900,000.00", 4, 38700, 26800, 202500, 268000, 430450),
])
def test_each_form_is_read_line_by_line(text, n, due, held, before, done, contract):
    found = payapp.read(text)
    assert (found["read"], found["n"]) == ("all", n)
    lines = found["lines"]
    assert [lines[key] for key in ("due", "retainage", "previous", "done", "contract")] == [due, held, before, done, contract]


@pytest.mark.parametrize("nothing", ["$ -", "", "0.00", "-"])
def test_nothing_certified_before_reads_as_zero(nothing):
    rows = form(1, done=50000, retainage=5000, earned=45000, due=45000)
    rows[-2] = f"7. LESS PREVIOUS CERTIFICATES FOR PAYMENT {nothing}"
    found = payapp.read("\n".join(rows))
    assert found["read"] == "all" and found["lines"]["previous"] == 0 and found["lines"]["due"] == 45000


def test_a_change_order_that_takes_off_and_no_retainage():
    found = payapp.read("\n".join(form(changes=-2000, contract=410000, retainage=0, earned=268000, due=65500)))
    assert found["read"] == "all" and found["lines"]["changes"] == -2000 and found["lines"]["retainage"] == 0


def test_the_payment_due_alone_is_read_and_the_rest_is_said_not_to_be():
    found = payapp.read(DUE_ONLY)
    assert found["read"] == "some" and found["lines"]["due"] == 43380


@pytest.mark.parametrize("text", [
    "CONDITIONAL WAIVER AND RELEASE ON PROGRESS PAYMENT\nPay application 4\nCurrent payment due $38,700.00\nRetainage $26,800.00",
    "APPLICATION AND CERTIFICATE FOR PAYMENT\n1. ORIGINAL CONTRACT SUM $\n5. RETAINAGE $\n7. LESS PREVIOUS CERTIFICATES\n8. CURRENT PAYMENT DUE $",
    "PURCHASE ORDER PO-1180\nTotal $21,600.00", "INVOICE 1180\nSubtotal $24,000.00\nLess retainage 10% $2,400.00\nTotal due $21,600.00",
    "Dana, any idea when pay app 4 will be paid?", "The December pay application is due by December 23.", "",
])
def test_what_is_no_pay_application(text):
    assert payapp.read(text) is None


@pytest.mark.parametrize("text", [OCR, "\n".join(form())])
def test_a_digit_misread_never_passes_with_another_payment_due(text):
    for match in re.finditer(r"\d(?=[\d,]*\.\d\d)", text):
        line = text[text.rfind("\n", 0, match.start()) + 1 : match.start()]
        if not re.match(r"[4-8]\.", line):
            continue
        changed = text[: match.start()] + str((int(match.group()) + 3) % 10) + text[match.end() :]
        found = payapp.read(changed)
        assert found is None or found["read"] != "all", changed


@pytest.mark.parametrize("text", [
    "Pay application 5 " + " " * 200_000 + "$1,000.00", "current payment due 1,000.00 retainage " * 5000,
    "application no " + "1,000.00 | " * 20_000, "period to from contractor: " * 8000 + " payapp",
])
def test_a_very_long_file_reads_in_no_time(text):
    begun = time.perf_counter()
    payapp.read(text)
    assert time.perf_counter() - begun < 2


# Bills to pay ---------------------------------------------------------------------------------------------------


def test_the_bill_is_the_payment_it_asks_for_never_the_contract(store, settings):
    email = send(store, settings, pdf(form()))
    assert email.category == DocumentType.AP_INVOICE and email.extracted.primary_amount == 38700
    (bill,) = rows_of(store, settings)
    assert (bill["amount"], bill["pay_app"], bill["retainage_label"], bill["invoice"]) == (38700, "Pay app 4", "Retainage held $26,800.00 (10%)", "")
    assert bill["due"] == "2026-10-21"  # net 30, from the email's own words
    assert any(title.startswith("Code and enter pay app 4") for title in tasks(store))


def test_a_workbook_is_one_too(store, settings):
    rows = [(label, "$", value) for label, value in (
        ("Original contract sum", 96000), ("Change orders", 0), ("Contract sum to date", 96000), ("Total completed and stored to date", 72000), ("Retainage", 7200),
        ("Total earned less retainage", 64800), ("Less previous certificates for payment", 43200), ("Current payment due", 21600))]
    email = send(store, settings, workbook([("Application for Payment",), ("Application No:", 2), ("From contractor: Apex Roofing Co",), *rows]))
    assert email.attachments[0].document_type == DocumentType.AP_INVOICE
    (bill,) = rows_of(store, settings)
    assert (bill["amount"], bill["pay_app"]) == (21600, "Pay app 2")


def test_an_amount_that_cant_be_read_is_none_not_the_contract(store, settings):
    rows = form()
    rows[-1] = "8. CURRENT PAYMENT DUE"
    send(store, settings, pdf(rows))
    (bill,) = rows_of(store, settings)
    assert bill["amount"] is None and "Couldn't read all the lines: check the amount" in bill["note"]


def test_the_form_as_a_pdf_and_a_workbook_is_one_bill(store, settings):
    labels = [(row[: row.rfind("$")], FOUR[key]) for row, key in zip(form()[6:], FOUR)]
    send(store, settings, pdf(form()), workbook([("Application for Payment",), ("Application No:", 4), *labels]))
    assert [bill["amount"] for bill in rows_of(store, settings)] == [38700]


def test_a_cover_invoice_for_the_same_amount_is_the_same_bill(store, settings):
    send(store, settings, pdf(["INVOICE", "Invoice number: AR-1180", "Total due: $38,700.00", "Due date: 10/15/2026"], "AR-1180.pdf"), pdf(form()))
    (bill,) = rows_of(store, settings)
    assert (bill["amount"], bill["invoice"], bill["pay_app"], bill["due"]) == (38700, "AR-1180", "Pay app 4", "2026-10-15")


def test_a_suppliers_invoice_sent_with_it_is_listed_and_not_added_up(store, settings):
    send(store, settings, pdf(form()), pdf(["INVOICE", "Invoice number: 55123", "Total due: $4,210.00"], "copper.pdf"))
    board = bills.board(store, settings, TODAY)
    by = {bill["amount"]: bill for group in board["groups"] for bill in group["bills"]}
    assert by[38700]["counted"] and not by[4210]["counted"]
    assert "Came with pay app 4: its backup, or a bill of its own? Not added up" in by[4210]["note"]
    assert board["totals"] == ["$38,700.00"] and "came with a pay app" in board["uncounted_said"]


def test_sent_twice_it_counts_once_and_a_revised_one_takes_its_place(store, settings):
    send(store, settings, pdf(form()), id="a", days=5)
    send(store, settings, pdf([*form(), "Sent again"]), id="b", days=4)
    assert sorted((bill["id"], bill["counted"]) for bill in rows_of(store, settings)) == [("a", True), ("b", False)]
    send(store, settings, pdf(form(done=270000, retainage=27000, earned=243000, due=40500)), id="c", days=2)
    found = {bill["id"]: bill for bill in rows_of(store, settings)}
    assert [found[id]["counted"] for id in "abc"] == [False, False, True]
    assert found["a"]["note"] == "Replaced by the pay app 4 of Sep 20: not added up"


def test_nothing_due_this_month(store, settings):
    send(store, settings, pdf(form(previous=241200, due=0)))
    (bill,) = rows_of(store, settings)
    assert not bill["counted"] and "nothing is due" in bill["note"]


def test_our_own_pay_app_is_no_bill_and_a_sub_with_a_like_name_is(store, settings):
    own = send(store, settings, pdf(form(by="Ridgeline Builders Inc", to="Riverside Medical")), sender="dana@ridgelinebuild.example", id="own")
    assert own.category == DocumentType.AR_INVOICE
    sub = send(store, settings, pdf(form()), to="ap@summitbuilders.example", id="sub")
    assert sub.category == DocumentType.AP_INVOICE
    assert [bill["id"] for bill in rows_of(store, settings)] == ["sub"]


def test_marked_done_it_closes_its_tasks_and_put_back_it_opens_them(store, settings):
    send(store, settings, pdf(form(3, **THREE)), id="p3", days=30)
    send(store, settings, pdf(form(previous=198300, due=42900)))
    assert len(tasks(store)) == 2
    services.mark_bill(store, settings, "p4", "", "done", TODAY)
    assert tasks(store) == []
    services.mark_bill(store, settings, "p4", "", "", TODAY)
    assert len(tasks(store)) == 2


# Checks ---------------------------------------------------------------------------------------------------------


def test_line_7_that_matches_makes_no_task(store, settings):
    send(store, settings, pdf(form(3, **THREE)), id="p3", days=30)
    send(store, settings, pdf(form()))
    assert said(store, settings) == ["Adds up", "Line 7 matches pay app 3 (Aug 23, 2026)"]
    assert not [title for title in tasks(store) if title.startswith("Check")]


@pytest.mark.parametrize("before, due, way", [(198300, 42900, "high"), (206700, 34500, "low")])
@pytest.mark.parametrize("last_first", [True, False])
def test_line_7_that_differs_is_said_and_goes_on_today(store, settings, before, due, way, last_first):
    both = [dict(rows=form(3, **THREE), id="p3", days=30), dict(rows=form(previous=before, due=due), id="p4", days=1)]
    for one in both if last_first else both[::-1]:
        send(store, settings, pdf(one["rows"]), id=one["id"], days=one["days"])
    assert said(store, settings)[0] == (
        f"Line 7 says ${before:,.2f} was certified before, but pay app 3 came to $202,500.00 (its line 6). This payment may be $4,200.00 too {way}.")
    (task,) = [item for item in store.get_email("p4").actions if item.source == payapp.SOURCE]
    assert task.title == "Check pay app 4 before paying: line 7 doesn't match pay app 3" and task.priority == "high"
    (bill,) = [bill for bill in rows_of(store, settings) if bill["id"] == "p4"]
    assert bill["check"] == "Line 7 doesn't match pay app 3"
    assert not [item for item in store.get_email("p3").actions if item.source == payapp.SOURCE]


def test_a_revised_pay_app_3_that_matches_takes_the_task_away(store, settings):
    send(store, settings, pdf(form(3, **THREE)), id="p3", days=30)
    send(store, settings, pdf(form(previous=198300, due=42900)))
    assert [title for title in tasks(store) if title.startswith("Check")]
    send(store, settings, pdf(form(3, **{**THREE, "done": 220333.33, "retainage": 22033.33, "earned": 198300, "due": 48300})), id="p3b", days=25)
    assert not [title for title in tasks(store) if title.startswith("Check")]


def test_what_there_is_nothing_to_compare_with_is_said(store, settings):
    send(store, settings, pdf(form(1, done=50000, retainage=5000, earned=45000, previous=0, due=45000), "a.pdf"), id="p1", days=90)
    assert said(store, settings, "p1")[-1] == "This is pay app 1, so there is none before it to compare with."
    send(store, settings, pdf(form()))
    assert said(store, settings)[-1] == "Pay app 3 for this contract wasn't found in your mail, so line 7 wasn't compared."
    send(store, settings, pdf(form(None), "form.pdf"), id="none")
    assert said(store, settings, "none")[-1] == "No number was read on this pay app, so it wasn't compared with an earlier one."


def test_two_subs_and_two_contracts_are_never_compared(store, settings):
    send(store, settings, pdf(form(3, by="Apex Roofing Co", **THREE)), id="other", days=30, sender="ar@apexroof.example", name="Apex Roofing")
    send(store, settings, pdf(form(3, **{**THREE, "original": 90000, "contract": 108450})), id="second", days=31)
    send(store, settings, pdf(form(previous=198300, due=42900)))
    assert "wasn't found in your mail" in said(store, settings)[-1]
    assert not [title for title in tasks(store) if title.startswith("Check")]


def test_worth_a_look_is_on_the_email_and_no_task(store, settings):
    send(store, settings, pdf(form(3, **{**THREE, "changes": 0, "contract": 412000})), id="p3", days=30)
    send(store, settings, pdf(form(retainage=13400, earned=254600, due=52100)))
    assert said(store, settings)[:2] == ["Retainage went from 10% to 5% since pay app 3", "Contract sum is up $18,450.00 since pay app 3"]
    assert not [title for title in tasks(store) if title.startswith("Check")]


def test_a_form_that_doesnt_add_up_is_checked_but_a_scan_is_only_doubted(store, settings):
    send(store, settings, pdf(form(due=48700)))
    assert "Doesn't add up: line 6 less line 7 comes to $38,700.00, but line 8 says $48,700.00." in said(store, settings)
    assert "Check pay app 4 before paying: it doesn't add up" in tasks(store)
    assert payapp.read(SCAN + "[page 1]\n" + "\n".join(form(due=48700)))["read"] == "scan"


def test_a_rounding_of_a_dollar_is_no_mistake():
    found = payapp.read("\n".join(form(due=38700.5)))
    assert found["read"] == "all"


GROSS = {"to": 268000, "before": 225000}


def own(n, to, before, *, gross=True, rate=" 10%", kept=None) -> list[str]:
    """A subcontractor's own form: gross billings, less the retainage of this bill alone."""
    this = to - before
    kept = this / 10 if kept is None else kept
    return [
        f"PROGRESS BILLING NO. {n}", "Job: 24118 Riverside", "Subcontractor: Kestrel Electrical LLC", "Contract amount $430,450.00", f"Work completed to date {_money(to)}",
        f"Less previously billed {_money(before)}", *([f"This billing {_money(this)}"] if gross else []), f"Less retainage{rate} {_money(kept)}", f"Total due this billing {_money(this - kept)}",
    ]


def test_retainage_of_one_bill_is_not_taken_for_all_that_is_held(store, settings):
    send(store, settings, pdf(own(3, 225000, 150000)), id="p3", days=30)
    send(store, settings, pdf(own(4, 268000, 225000)))
    (card,) = payapp.view(store, settings, store.get_email("p4"))
    assert card["said"] == "This payment $38,700.00" and "The retainage is only what this bill holds back" in card["notes"][0]
    assert [line["label"] for line in card["lines"] if line["key"] in ("retainage", "earned")] == ["Retainage on this bill"]
    assert said(store, settings) == ["Adds up", "What this form says was billed is before retainage, so line 7 wasn't compared with pay app 3."]
    assert not [title for title in tasks(store) if title.startswith("Check")]
    found = bills.board(store, settings, TODAY)
    assert found["retainage"]["title"] == "" and rows_of(store, settings)[0]["retainage_label"] == ""


@pytest.mark.parametrize("rows, kept", [
    (own(4, 268000, 225000), "month"), (own(4, 268000, 225000, gross=False), "month"), (own(4, 268000, 225000, gross=False, rate=" this period"), "month"),
    (own(4, 268000, 225000, gross=False, rate=""), ""), (own(4, 268000, 202500, gross=False, kept=26800), "all"),
    (own(4, 268000, 202500, gross=False, rate=" held to date", kept=26800), "all"), (own(1, 50000, 0, gross=False, rate=""), "all"), (form(), "all"),
])
def test_what_the_retainage_is_of_is_told_by_the_form(rows, kept):
    found = payapp.read("\n".join(rows))
    assert (found["read"], found["kept"]) == ("all", kept)


def test_change_orders_rolled_into_line_1_are_the_same_contract(store, settings):
    send(store, settings, pdf(form(3, **THREE)), id="p3", days=30)
    send(store, settings, pdf(form(original=430450, changes=0, previous=182500, due=58700)))
    assert "Line 7 says $182,500.00 was certified before, but pay app 3 came to $202,500.00" in said(store, settings)[0]
    assert "Check pay app 4 before paying: line 7 doesn't match pay app 3" in tasks(store)
    assert bills.board(store, settings, TODAY)["retainage"]["title"] == "Retainage held: $26,800.00 from 1 subcontractor"


def test_the_same_job_with_another_contract_sum_is_said(store, settings):
    send(store, settings, pdf(form(3, **{**THREE, "original": 90000, "contract": 108450})), id="p3", days=30)
    send(store, settings, pdf(form()))
    assert said(store, settings)[-1].endswith("There is a pay app 3 for the same job, with another original contract sum ($90,000.00).")
    rows = bills.board(store, settings, TODAY)["retainage"]["rows"]
    assert len(rows) == 2 and all("the same job: look whether both are one contract" in row["note"] for row in rows)


def test_lines_1_and_2_have_to_come_to_line_3(store, settings):
    send(store, settings, pdf(form(contract=440450)))
    assert said(store, settings)[:2] == ["Doesn't add up: line 1 plus line 2 comes to $430,450.00, but line 3 says $440,450.00.", "Lines 4 to 8 add up"]
    assert "Check pay app 4 before paying: it doesn't add up" in tasks(store)
    rows = form()
    rows[6] = "1. ORIGINAL CONTRACT SUM"
    send(store, settings, pdf(rows), id="gap")
    assert "Lines 4 to 8 add up" in said(store, settings, "gap") and any("Lines 1 to 3 couldn't be read for certain" in one for one in said(store, settings, "gap"))
    assert payapp.read(SCAN + "[page 1]\n" + "\n".join(form(contract=440450)))["summed"] == "unread"
    blank = form(contract=412000)
    blank[7] = "2. Net change by Change Orders $"
    assert payapp.read("\n".join(blank))["summed"] == "ok"


FINAL = dict(done=430450, retainage=0, earned=430450, previous=241200, due=189250)


def test_a_final_pay_app_without_a_number_ends_the_retainage(store, settings):
    send(store, settings, pdf(form(8)), id="p8", days=11)
    assert bills.board(store, settings, TODAY)["retainage"]["rows"]
    rows = form(None, period="12/31/2026", **FINAL)
    send(store, settings, pdf([*rows[:4], "APPLICATION NO: FINAL", *rows[4:]], "final.pdf"), id="last")
    assert not bills.board(store, settings, TODAY)["retainage"]["rows"]


def test_an_older_period_without_a_number_sent_late_is_not_the_newest(store, settings):
    send(store, settings, pdf(form(8)), id="p8", days=11)
    send(store, settings, pdf(form(None, period="09/30/2026", **THREE), "copy.pdf"), id="late")
    assert [row["id"] for row in bills.board(store, settings, TODAY)["retainage"]["rows"]] == ["p8"]


def test_a_workbooks_half_cents_are_read_as_the_sheet_shows_them(store, settings):
    rows = [("Original contract sum", 412000), ("Net change by change orders", 18450), ("Contract sum to date", 430450), ("Total completed and stored to date", 268000.55), ("Retainage", 26800.055),
            ("Total earned less retainage", 241200.495), ("Less previous certificates for payment", 202500), ("Current payment due", 38700.495)]
    send(store, settings, workbook([("Application for Payment",), ("Application No:", 4), *rows]))
    (bill,) = rows_of(store, settings)
    assert (bill["amount"], bill["retainage_label"]) == (38700.5, "Retainage held $26,800.06 (10%)")
    assert said(store, settings)[0].startswith("Adds up")


REVISED = dict(done=266000, retainage=26600, earned=239400, due=36900)


def test_a_replaced_pay_app_says_so_on_its_page_and_task(store, settings):
    send(store, settings, pdf(form()), days=3)
    before = tasks(store)
    send(store, settings, pdf(form(**REVISED)), id="new", days=1)
    assert said(store, settings)[0] == "Replaced by the pay app 4 of Sep 21, which asks for $36,900.00"
    assert tasks(store) == ["Don't enter pay app 4 ($38,700.00): replaced by the one of Sep 21"]
    assert tasks(store, "new") == ["Code and enter pay app 4 ($36,900.00)"]
    services.mark_bill(store, settings, "new", "", "not_bill", TODAY)
    assert tasks(store) == before
    services.mark_bill(store, settings, "new", "", "", TODAY)
    assert tasks(store)[0].startswith("Don't enter")
    services.fraud_verdict(store, settings, "new", "fraud")  # the one that replaced it is held: the first is the bill again
    assert tasks(store) == before


def test_the_next_one_goes_by_the_revised_pay_app(store, settings):
    send(store, settings, pdf(form(3, **THREE)), id="p3", days=30)
    send(store, settings, pdf(form(3, **{**THREE, "done": 220333.33, "retainage": 22033.33, "earned": 198300, "due": 48300})), id="p3b", days=25)
    send(store, settings, pdf(form()))
    (card,) = payapp.view(store, settings, store.get_email("p4"))
    assert "but pay app 3 came to $198,300.00" in card["checks"][0]["text"] and card["checks"][0]["note"] == "Line 7 is what pay app 3 came to before it was revised."


# Held and stored mail -------------------------------------------------------------------------------------------


def test_held_mail_is_not_shown_compared_or_listed(store, settings, monkeypatch):
    send(store, settings, pdf(form(3, **THREE)), id="p3", days=30)
    held = "Our bank details have changed. Please update our account and routing number and wire this payment to the new bank account today."
    send(store, settings, pdf(form(5, done=300000, retainage=30000, earned=270000, previous=1, due=269999)), id="p5", body=held, subject="Updated bank details")
    email = store.get_email("p5")
    assert fraud.attachments_locked(email)
    assert payapp.view(store, settings, email) == []
    assert {one.email_id for one in payapp.known(store, settings)} == {"p3"}
    assert not [title for title in tasks(store, "p5") if title.startswith("Check")]
    assert [row["id"] for row in bills.board(store, settings, TODAY)["retainage"]["rows"]] == ["p3"]


def test_a_bill_stored_before_is_put_right(store, settings):
    send(store, settings, pdf(form()))
    services.mark_done(store, "p4", True)
    email = store.get_email("p4")
    for fields in (email.extracted, email.attachments[0].extracted_fields):
        fields.pay_app, fields.payable, fields.amounts = {}, None, [430450.0]
    store.upsert_email(email)
    store.set_state("figures_read", "2:all")
    while teach.bills_read_again(store, settings):
        pass
    email = store.get_email("p4")
    assert email.extracted.primary_amount == 38700 and email.extracted.pay_app["n"] == 4
    assert store.is_done("p4")


# Pages ----------------------------------------------------------------------------------------------------------


def test_retainage_is_the_newest_of_each_contract(store, settings):
    send(store, settings, pdf(form(3, **THREE)), id="p3", days=30)
    send(store, settings, pdf(form()))
    send(store, settings, pdf(form(2, by="Apex Roofing Co", job="25-007 Depot", retainage=0, earned=268000, due=65500)), id="zero", sender="ar@apexroof.example")
    send(store, settings, pdf(form(2, by="Alamo Drywall", job="25-009 Mill")), id="old", days=400, sender="ar@alamo.example")
    found = bills.board(store, settings, TODAY)["retainage"]
    assert [(row["id"], row["amount_label"], row["percent"]) for row in found["rows"]] == [("p4", "$26,800.00", "10%")]
    assert "$26,800.00" in found["title"]


def test_both_views_say_the_same(client, store, settings):
    send(store, settings, pdf(form(3, **THREE)), id="p3", days=30)
    send(store, settings, pdf(form(previous=198300, due=42900)))
    detail = client.get("/api/mail/p4", headers=PAGE).json()
    (card,) = detail["pay_apps"]
    page = client.get("/inbox/p4").text.replace("&#39;", "'")
    plain = re.sub(r"<[^>]+>", "", page)
    for words in (card["title"], card["period"], card["said"], *(line["value"] for line in card["lines"]), *(check["text"] for check in card["checks"])):
        assert words in plain
    listed = re.sub(r"<[^>]+>", "", client.get("/bills").text.replace("&#39;", "'"))
    for bill in client.get("/api/bills", headers=PAGE).json()["groups"][0]["bills"]:
        assert bill["pay_app"] in listed and bill["check"] in listed and bill["retainage_label"] in listed


def test_the_page_says_where_each_line_is(client, store, settings):
    email = drop(store, settings, 4, form())
    state = client.get(f"/api/mail/{email.id}/files/1/pages/1/regions", headers=PAGE).json()
    lines = {field["key"]: field for field in state["fields"] if field.get("key")}
    assert lines["due"]["value"] == "$38,700.00" and set(lines) == set(FOUR)
    for key, field in lines.items():
        assert field["region"] is not None, key
    assert not [field for field in state["fields"] if field["label"] == "Total due"]


def test_the_checks_run_again_when_the_files_are_read_again(store, settings):
    email = send(store, settings, pdf(form(due=48700)))
    before = copy.deepcopy(email.actions)
    payapp.settle(store, settings, store.get_email("p4"), now=NOW)
    assert [item.title for item in store.get_email("p4").actions] == [item.title for item in before]


LOWER = {"done": 270000, "retainage": 27000, "earned": 243000, "due": 40500}


@pytest.mark.parametrize("marked", ["", "done"])
def test_a_revised_pay_app_without_a_due_date_keeps_the_earlier_one(store, settings, marked):
    day = (TODAY - timedelta(days=3)).isoformat()
    send(store, settings, pdf([*form(), f"Payment due date: {day}"]), id="a", days=8, body="Attached.")
    if marked:
        services.mark_done(store, "a", True)
    send(store, settings, pdf(form(**LOWER)), id="c", days=2, body="Revised. Attached.")
    (bill,) = [one for one in rows_of(store, settings) if one["id"] == "c"]
    assert bill["counted"] and bill["due"] == day and bill["group"] == "overdue", bill
    assert bill["due_note"] == "The date on pay app 4 of " + bill["due_note"].split(" of ", 1)[1] and "replaces" in bill["due_note"]


def test_a_revised_pay_app_keeps_its_own_due_date_and_another_contract_gives_none(store, settings):
    send(store, settings, pdf([*form(), f"Payment due date: {TODAY + timedelta(days=3)}"]), id="a", days=8, body="Attached.")
    send(store, settings, pdf([*form(**LOWER), f"Payment due date: {TODAY + timedelta(days=9)}"]), id="c", days=2, body="Attached.")
    send(store, settings, pdf(form(n=5, job="31-002 Oak School", original=90000, contract=90000, changes=0)), id="d", days=1, body="Attached.")
    found = {bill["id"]: bill for bill in rows_of(store, settings)}
    assert found["c"]["due"] == (TODAY + timedelta(days=9)).isoformat() and not found["c"]["due_note"].startswith("The date on")
    assert found["d"]["due"] == ""


def test_an_old_date_from_the_earlier_pay_app_does_not_put_the_new_one_out_of_the_total(store, settings):
    send(store, settings, pdf([*form(), f"Payment due date: {TODAY - timedelta(days=50)}"]), id="a", days=55, body="Attached.")
    send(store, settings, pdf(form(**LOWER)), id="c", days=2, body="Revised. Attached.")
    (bill,) = [one for one in rows_of(store, settings) if one["id"] == "c"]
    assert bill["group"] == "overdue" and bill["counted"]
