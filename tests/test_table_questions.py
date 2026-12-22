"""Questions answered from a schedule's rows: lookups, filters, totals, counts, averages, extremes, differences.

Each answer is worked out from the schedules in fixtures/excel_schedules (saved as PDF from a spreadsheet)
and checked against the figures the spreadsheet itself computed.
"""

from __future__ import annotations

import io
import re
import time
from pathlib import Path

import pytest
from openpyxl import Workbook

from controller_inbox import documents, table_lookup
from controller_inbox.documents import extract_document
from controller_inbox.table_lookup import lookup, read_question

FIXTURES = Path(__file__).parent / "fixtures" / "excel_schedules"
AP = "AP Aging 9-30-26.pdf"
BUDGET = "Budget vs Actual Q3 2026.pdf"
ASSETS = "Fixed Asset Schedule 9-30-26.pdf"
LOAN = "Term Loan Amortization.pdf"
PREPAID = "Prepaid Amortization FY2026.pdf"
STAFF = "October Close Coverage.pdf"
CLOSE = "Sept Close Calendar.pdf"


@pytest.fixture(scope="module")
def texts() -> dict[str, str]:
    return {path.name: extract_document(path.name, "application/pdf", path.read_bytes()) for path in FIXTURES.glob("*.pdf")}


CASES = [
    # (file, question, must contain, must not contain)
    (AP, "How many vendors have a balance over 90 days?", ["Count (page 1): 3 rows", "Evergreen Electric", "Orion Software"], ["Acme"]),
    (AP, "What is the total of the Current column?", ['Total of "Current" (page 1) over 16 rows', "$125,637.66"], []),
    (AP, "Which vendors have a total balance over $30,000?", ["3 of the table's", "Acme Industrial Supply", "Delta Packaging Co.", "Harbor Steel LLC"], ["Grainger", "Vendor: Total |"]),
    (AP, "Which vendor has the largest total balance?", ['Largest "Total"', "Harbor Steel LLC — $70,650.00"], []),
    (AP, "What is the average total balance per vendor?", ['Average of "Total" (page 1) over 16 rows', "$16,697.46"], []),
    (AP, "How much more do we owe Harbor Steel than Acme in total?", ["Harbor Steel LLC $70,650.00 − Acme Industrial Supply $32,430.50 = $38,219.50"], []),
    (BUDGET, "Which departments were over budget in Q3?", ["Product sales", "Sales & Marketing", "General & Administrative", "Facilities"], ["Research & Development →", "Services →"]),
    (BUDGET, "What is the difference between the FY 2026 forecast and budget for Services?", ["= -290,000"], []),
    (BUDGET, "Which operating expense line has the largest Q3 actual?", ["Sales & Marketing — 1,104,220"], []),
    (BUDGET, "Which revenue line missed its Q3 budget?", ["Services", "(87,550)"], ["Product sales →"]),
    (ASSETS, "How many assets are in the Machinery & Equipment category?", ["Count (page 1): 3 rows"], []),
    (ASSETS, "What is the total NBV of all vehicles?", ["$104,572.61", 'the table\'s own "Total Vehicles" row'], []),
    (ASSETS, "Which assets have a useful life of more than 7 years?", ["4 of the table's", "B-100", "B-101", "M-210", "M-214"], ["V-305", "F-501"]),
    (ASSETS, "Which assets were placed in service in 2025?", ["V-305", "C-412"], ["V-302", "B-100"]),
    (ASSETS, "Which asset has the smallest NBV?", ['Smallest "NBV 9/30/26"', "F-501 · Office furniture HQ — $0"], []),
    (ASSETS, "What is the average cost of the vehicles?", ["$57,550.00", "over 3 rows"], []),
    (ASSETS, "What is the total cost by category?", ["Buildings (2 rows): Cost $2,636,000.00", "Vehicles (3 rows): Cost $172,650.00"], []),
    (LOAN, "How much interest will be paid in 2027?", ['Total of "Interest"', "over 12 rows", "115,515.66"], []),
    (LOAN, "How much principal is paid in total during 2026?", ["439,681.10"], []),
    (LOAN, "What is the balance after the last payment in 2028?", ["Pmt # 36", "1,094,294.42"], []),
    (LOAN, "When does the principal portion first exceed $45,000?", ["Pmt # 47", "11/15/2029", "45,212.44"], []),
    (LOAN, "How many payments are left after December 2027?", ["Count (page 1): 36 rows"], []),
    (LOAN, "What is the total interest over the life of the loan?", ["417,389.30"], []),
    (PREPAID, "Which prepaids have a balance remaining at 12/31/26?", ["Travelers", "Microsoft", "Adobe", "ZoomInfo", "Chubb", "Workday"], ["Salesforce:"]),
    (PREPAID, "Which prepaids end in 2027?", ["6 of the table's", "Travelers", "Workday"], ["Salesforce", "Gartner"]),
    (PREPAID, "How many prepaids are in GL account 1410?", ["Count (page 1): 5 rows"], []),
    (PREPAID, "What is the total amortization from Jul-26 through Sep-26?", ["Jul-26", "Aug-26", "Sep-26", "83,505.00"], []),
    (STAFF, "How many days is Priya Raman on PTO in October?", ["Count (page 1): 2 rows", "Date 10/9", "Date 10/12"], []),
    (STAFF, "Which days is Tom Becker on PTO?", ["Date 10/1", "Date 10/2"], ["Date 10/9"]),
    (STAFF, "Who works the 9-6 shift on 10/21?", ["Date 10/21", "Maya Chen: 9-6"], []),
    (CLOSE, "How many tasks are still not started?", ["Count (page 1): 7 rows"], []),
    (CLOSE, "Which tasks does Jonathan Alvarez review?", ["4 of the table's", "Accrue utilities and freight", "Inventory reserve analysis"], ["Revenue cut-off review →"]),
    (CLOSE, "What tasks are due after October 5?", ["4 of the table's", "Revenue cut-off review", "Close package to CFO"], ["Intercompany"]),
    (CLOSE, "Which tasks are in progress?", ["2 of the table's", "Accrue utilities and freight", "Bank reconciliations"], []),
    # The plain lookups keep working.
    (AP, "How much do we owe Harbor Steel in the 31-60 day bucket?", ["Harbor Steel LLC → 31 - 60 Days: $22,150.00"], []),
    (LOAN, "How much interest is in payment 37?", ["Pmt # 37 → Payment: 48,623.15 | Interest: 5,699.45"], []),
]


@pytest.mark.parametrize(("name", "question", "wanted", "unwanted"), CASES, ids=[case[1] for case in CASES])
def test_a_question_is_answered_from_the_rows(texts, name, question, wanted, unwanted):
    found = lookup(texts[name], question, limit=6000)
    for piece in wanted:
        assert piece in found, f"{piece!r} not in:\n{found}"
    for piece in unwanted:
        assert piece not in found, f"{piece!r} in:\n{found}"


def test_the_reading_says_how_the_rows_were_limited(texts):
    found = lookup(texts[LOAN], "How much interest will be paid in 2027?")
    assert re.search(r"where Payment Date in 2027", found)
    assert found.startswith("Worked out from the table")


def test_a_limit_that_is_a_column_heading_names_the_column():
    asked = read_question("Which vendors have balances over 90 days?")
    assert asked.op == "list" and [c.phrase for c in asked.conditions] == ["over 90"]
    # The table decides: with an "Over 90 Days" column, "over 90" is that column (see the cases above).


def test_a_unit_after_a_figure_is_a_whole_word():
    assert [(c.op, c.value) for c in read_question("assets with a useful life of more than 60 months").conditions] == [(">", 60)]
    assert [(c.op, c.value) for c in read_question("vendors over $30k").conditions] == [(">", 30000)]
    assert [(c.op, c.value) for c in read_question("anything under 2.5 million?").conditions] == [("<", 2500000)]


def test_a_year_says_nothing_about_dates_written_without_one(texts):
    # The coverage schedule's dates are "10/14": "in 2027" can't pick its rows, so it is not applied.
    found = lookup(texts[STAFF], "How many days is Priya Raman on PTO in 2027?")
    assert "where Date in 2027" not in found


def test_the_question_s_first_word_is_not_a_name():
    from controller_inbox.assistant import _distinctive

    assert not _distinctive("payroll", "Payroll accrual variance for March?")
    assert _distinctive("march", "Payroll accrual variance for March?")
    assert _distinctive("31-60", "how much is in 31-60?")


def test_the_last_row_by_date_is_the_latest_dated_one():
    # An undated row sorted as if dated 9999-12-31, so "the last amount" was the opening balance.
    text = (
        "Date: not listed | Description: Opening balance | Amount: 1,000.00\n"
        "Date: 10/01/2026 | Description: Payment ACH | Amount: 250.00\n"
        "Date: 10/15/2026 | Description: Payment wire | Amount: 300.00\n"
        "Date: 10/20/2026 | Description: Invoice 77 | Amount: 410.00\n"
    )
    answer = lookup(text, "what's the last amount")
    assert "Invoice 77" in answer and "410.00" in answer and "Opening balance" not in answer


def test_a_half_cent_rounds_up_as_a_spreadsheet_does():
    # The average of 1.00 and 2.01 is 1.505: a spreadsheet shows 1.51, Python's half to even 1.50.
    assert "1.51" in lookup("Item: A | Amount: 1.00\nItem: B | Amount: 2.01\n", "what is the average amount")


# read_question works out the change between comparative columns named in words ("Prior Year"/"Current Year", "Prior
# Month"/"Current Month") asked about with "between ... and ...", "year over year" or "month over month", not only
# between two period tokens.


def _sheet(title, head, rows) -> str:
    wb = Workbook()
    ws = wb.active
    ws.title = title
    ws.append(head)
    for row in rows:
        ws.append(row)
    out = io.BytesIO()
    wb.save(out)
    return documents.extract_document(f"{title.lower()}.xlsx", "", out.getvalue())


PL = ("PL", ["Line", "Prior Year", "Current Year"], [["Revenue", 1200000, 1350000], ["COGS", 700000, 760000], ["Opex", 300000, 310000]])


EXP = ("Expenses", ["Account", "Prior Month", "Current Month"], [["Rent", 10000, 10500], ["Utilities", 2200, 1900], ["Payroll", 80000, 82000]])


@pytest.mark.parametrize("sheet, question, point", [
    (PL, "What is the year over year change in revenue?", ("Revenue: change", "150,000")),
    (PL, "What was the change in opex between prior year and current year?", ("Opex: change", "10,000")),
    (EXP, "What is the change in utilities month over month?", ("Utilities: change", "-300")),
])
def test_change_between_word_named_periods_is_worked_out(sheet, question, point):
    found = table_lookup.answer(_sheet(*sheet), question)
    assert found is not None and point in found.points, found and found.points


# A sign-off block under an AP list ("Prepared by | J. Smith", "Approved by | K. Lee", "Batch | B-77"), below a
# blank row, is not folded into the table as more invoices.


def _ap() -> str:
    wb = Workbook()
    ws = wb.active
    ws.title = "AP"
    ws.append(["Vendor", "Invoice", "Amount", "Due"])
    ws.append(["Northwind", "INV-1", 1200, "2026-10-30"])
    ws.append(["Contoso", "INV-2", 800, "2026-11-02"])
    ws.append(["Fabrikam", "INV-3", 300, "2026-11-05"])
    ws.append([])
    ws.append(["Prepared by", "J. Smith"])
    ws.append(["Approved by", "K. Lee"])
    ws.append(["Batch", "B-77"])
    out = io.BytesIO()
    wb.save(out)
    return documents.extract_document("ap.xlsx", "", out.getvalue())


def test_signoff_rows_are_not_table_rows():
    tables = table_lookup.tables_in(_ap())
    main = next(t for t in tables if "Amount" in t.labels)
    assert len(main.rows) == 3, [r.cells for r in main.rows]


def test_count_of_invoices():
    found = table_lookup.answer(_ap(), "How many invoices are there?")
    assert found is not None and any(": 3 rows." in line for line in found.lines), found and found.lines


# compare_columns and three-letter headers ---------------------------------------------------
def test_compare_columns_prefers_a_header_over_column_letters():
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "P"
    for row in (["Account", "Jan", "Feb"], ["Rent", 100, 120], ["Fees", 50, 40]):
        sheet.append(row)
    buffer = io.BytesIO()
    book.save(buffer)
    out = documents.compare_columns(buffer.getvalue(), "P", "Jan", "Feb")
    assert "Rent (row 2): 100 → 120" in out
    assert "Rent (row 2): 100 → 120" in documents.compare_columns(buffer.getvalue(), "P", "B", "C")


OPEX = """[sheet "Summary" A1:F8]
A3: Department | B3: Actual Jul | C3: Actual Aug | D3: Q3 | E3: Budget
A4 (Department): Marketing | B4 (Actual Jul): 100 | C4 (Actual Aug): 200 | D4 (Q3): 300 | E4 (Budget): 320
A5 (Department): IT | B5 (Actual Jul): 10 | C5 (Actual Aug): 20 | D5 (Q3): 30 | E5 (Budget): 40
A6 (Department): Sales | B6 (Actual Jul): 50 | C6 (Actual Aug): 60 | D6 (Q3): 110 | E6 (Budget): 100
A7 (Department): Total | B7 (Actual Jul): 160 | C7 (Actual Aug): 280 | D7 (Q3): 440 | E7 (Budget): 460
[sheet "Detail" A1:D7]
A1: Dept | B1: Account name | C1: Month | D1: Amount
A2 (Dept): Sales | B2 (Account name): Travel | C2 (Month): Jul | D2 (Amount): 7
A3 (Dept): Sales | B3 (Account name): Travel | C3 (Month): Aug | D3 (Amount): 8
A4 (Dept): Sales | B4 (Account name): Rent | C4 (Month): Jul | D4 (Amount): 43
A5 (Dept): IT | B5 (Account name): Travel | C5 (Month): Jul | D5 (Amount): 9
A6 (Dept): Marketing | B6 (Account name): Rent | C6 (Month): Aug | D6 (Amount): 99
"""


def test_a_department_named_by_its_capitals_is_a_word_of_the_question():
    found = table_lookup.answer(OPEX, "How much did IT spend in Aug on the summary?")
    assert found is not None and found.points[0][1].startswith("20")


def test_the_table_naming_more_of_the_questions_rows_answers():
    # "Sales" and "travel" are both rows' names on the detail tab; only "Sales" is on the summary.
    found = table_lookup.answer(OPEX, "How much did Sales spend on travel?")
    assert found is not None and all("Travel" in name for name, _value in found.points)


def test_all_departments_names_the_rows_not_every_column():
    found = table_lookup.answer(OPEX, "What is the total Q3 actual across all departments?")
    assert found is not None and found.points == [("Total of Q3", "440")]


def test_the_summary_sheet_is_no_request_for_a_summary():
    from controller_inbox import agent

    for question in ("What is Marketing's Q3 on the summary?", "Which line of the summary tab is over budget?", "Per the summary, what's IT?"):
        assert not agent.asks_summary(question), question
    for question in ("Summarize this workbook", "Give me a summary of the attachment", "What's the gist?"):
        assert agent.asks_summary(question), question


def test_a_question_for_a_figure_is_no_request_for_a_summary():
    from controller_inbox import agent

    for question in (
        "What is the summary total of gross pay for department 520?",
        "What does the journal say is total gross pay for department 520?",
        "What does the Summary say for IT?",
        "What does the sheet say about Sales travel?",
        "What's the overview tab total?",
    ):
        assert not agent.asks_summary(question), question
    for question in ("Summarize the totals", "What does the journal say?", "Give me an overview of the journal", "What is this about?"):
        assert agent.asks_summary(question), question


def test_the_rows_of_a_long_sheet_that_are_totals_are_told_in_seconds():
    """A vendor called "Total ..." is tried against the whole sheet: with hundreds of them that took minutes."""
    many = [([f"Total dept {n // 10}" if n % 10 == 0 else f"Vendor {n}"], [n * 3 + 1, n * 7 + 2]) for n in range(8000)]
    started = time.perf_counter()
    found = table_lookup.total_rows(many)
    assert sum(found) == 800 and time.perf_counter() - started < 20
    # The figures of a workbook add up although their last digits don't, and the biggest vendor can be on the first row.
    vendors = [(["Total Wine"], [1250.1]), (["Fuel"], [700.2]), (["Lease"], [90.3])]
    assert table_lookup.total_rows([*vendors, (["Total"], [1250.1 + 700.2 + 90.3])]) == [False, False, False, True]
    # A total on top of its rows is one.
    assert table_lookup.total_rows([(["Total spend"], [790.5]), *vendors[1:]]) == [True, False, False]
