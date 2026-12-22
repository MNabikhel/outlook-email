import io

import pytest
from pypdf import PdfReader

from controller_inbox import table_lookup
from controller_inbox.documents import _pdf_page, pdf_text
from pdffactory import Text, build_pdf, sheet_rows, width


def _page(*items: Text) -> str:
    text = pdf_text(build_pdf([list(items)]))
    return text.split("\n", 1)[1] if text.startswith("[page 1]") else text


ROSTER_COLUMNS = [(40, "left"), (150, "left"), (205, "left"), (290, "left"), (390, "left"), (520, "right")]
ROSTER = [
    ["Employee", "ID", "Department", "Manager", "Start date", "Salary"],
    ["Maya Chen", "E-1001", "Finance", "Priya Raman", "2021-03-01", "$98,500"],
    ["Jonathan Alvarez", "E-1002", "", "Priya Raman", "2019-07-15", "$112,000"],
    ["Sofia Rossi", "E-1003", "Operations", "", "2022-11-30", "$87,250"],
    ["Liam O'Brien", "E-1004", "Sales", "Dana Kim", "", "$91,000"],
]


def test_kerned_letters_read_as_words_not_spaced_out_letters():
    data = build_pdf([[Text(72, 740, "Jonathan Alvarez", glyphs=True, kern=150), Text(72, 700, "Account holder details follow", size=10)]])
    assert "J o n a t h a n" in _pdf_page(PdfReader(io.BytesIO(data)).pages[0])
    text = pdf_text(data)
    assert "Jonathan Alvarez" in text and "J o n" not in text


def test_letter_spaced_and_placed_text_reads_as_words():
    text = _page(
        Text(72, 740, "PAYMENT HISTORY", size=12, bold=True, spacing=3),
        Text(72, 720, "Reviewer: Priya Raman", placed=True, spacing=1.2),
        Text(72, 700, "Account 5566778899 closed on 3 March 2026", size=9, placed=True),
    )
    assert "PAYMENT HISTORY" in text and "Reviewer: Priya Raman" in text
    assert "Account 5566778899 closed on 3 March 2026" in text


def test_text_drawn_twice_for_bold_is_read_once():
    text = _page(Text(72, 740, "Remittance advice", twice=True), Text(72, 720, "Payment of $4,350.00 was sent to Northwind Traders today."))
    assert text.splitlines()[0] == "Remittance advice"


def test_a_sheet_saved_as_pdf_keeps_blank_cells_in_their_columns():
    text = _page(Text(40, 760, "Staff roster", size=14, bold=True), *sheet_rows(ROSTER_COLUMNS, ROSTER))
    lines = text.splitlines()
    assert "[heading]" in lines and "Staff roster" in lines
    assert "Employee | ID | Department | Manager | Start date | Salary" in lines
    assert (
        "Employee: Jonathan Alvarez | ID: E-1002 | Department: not listed | Manager: Priya Raman | "
        "Start date: 2019-07-15 | Salary: $112,000"
    ) in lines
    assert "Employee: Sofia Rossi | ID: E-1003 | Department: Operations | Manager: not listed | Start date: 2022-11-30 | Salary: $87,250" in lines
    assert "Employee: Liam O'Brien | ID: E-1004 | Department: Sales | Manager: Dana Kim | Start date: not listed | Salary: $91,000" in lines


def _statement(headings: list[str], lines: list[tuple], *, first: str = "") -> list[Text]:
    """A financial statement: names on the left, each figure right-aligned under its heading, a blank row before each
    section (a line of None)."""
    xs = [430, 540][-len(headings):]
    items = [Text(60, 700, first, bold=True)] if first else []
    items += [Text(x, 700, heading, bold=True, right=True) for x, heading in zip(xs, headings)]
    y = 700
    for line in lines:
        y -= 16
        if line is None:
            continue
        name, *figures = line
        items.append(Text(60, y, name, bold=not figures))
        items += [Text(x, y, figure, right=True) for x, figure in zip(xs, figures)]
    return items


_BALANCE_SHEET = [
    ("ASSETS",), ("Current Assets",), ("Checking", "412,300", "388,120"), ("Accounts Receivable", "583,924", "540,010"),
    ("TOTAL ASSETS", "996,224", "928,130"), None,
    ("LIABILITIES AND EQUITY",), ("Liabilities",), ("Current Liabilities",), ("Accounts Payable", "312,004", "298,455"),
    ("Accrued Payroll", "84,220", "79,675"), ("Total Liabilities", "396,224", "378,130"), None,
    ("Equity",), ("Retained Earnings", "600,000", "550,000"), ("TOTAL LIABILITIES AND EQUITY", "996,224", "928,130"),
]


def test_a_balance_sheet_keeps_its_years_below_liabilities_and_equity():
    # Three headings in a row after the blank row ended the table: every figure below had lost its year.
    text = _page(*_statement(["2026", "2025"], _BALANCE_SHEET))
    line = next(line for line in text.splitlines() if "Accounts Payable" in line)
    assert "2026: 312,004" in line and "2025: 298,455" in line
    said = table_lookup.lookup(text, "What were accounts payable in 2025?")
    assert "298,455" in said and "312,004" not in said.split("row:")[0]
    assert "Retained Earnings" in text and "2025: 550,000" in text


def test_a_balance_sheet_with_one_column_is_read_as_a_table():
    one = [line[:2] if line else line for line in _BALANCE_SHEET]
    text = _page(*_statement(["TOTAL"], one))
    assert "TOTAL: 312,004" in next(line for line in text.splitlines() if "Accounts Payable" in line)
    assert "312,004" in table_lookup.lookup(text, "How much is accounts payable?")
    assert "996,224" in table_lookup.lookup(text, "What are total assets?")


@pytest.mark.parametrize("bold", [True, False], ids=["bold", "plain"])
def test_the_aging_under_a_vendors_statement_is_a_table_of_its_own(bold):
    # "1-30 days" was taken for a figure, so the aging ran on as rows of the invoices above it.
    lines = [("Date", "Invoice", "Charges", "Balance"), ("08/12/2026", "KP-54880", "640.00", "1,844.55"),
             ("09/01/2026", "KP-55120", "2,118.40", "2,758.40"), ("09/22/2026", "CM-0093", "(100.00)", "2,658.40")]
    aging = [("Current", "1-30 days", "31-60 days", "61-90 days", "Amount due"), ("2,018.40", "640.00", "0.00", "0.00", "$2,658.40")]
    items = [Text(x, 700 - 16 * r, cell, bold=r == 0, right=x > 300) for r, row in enumerate(lines) for x, cell in zip((60, 180, 400, 540), row)]
    items += [Text(x, 610 - 16 * r, cell, bold=bold and r == 0, right=x > 60) for r, row in enumerate(aging) for x, cell in zip((60, 220, 330, 440, 540), row)]
    text = _page(*items)
    assert "Current: 2,018.40 | 1-30 days: 640.00 | 31-60 days: 0.00 | 61-90 days: 0.00 | Amount due: $2,658.40" in text
    assert "Charges: 2,118.40" in text
    assert "1-30 days: 640.00" in table_lookup.lookup(text, "What is the 1-30 days amount?").split("row:")[0]
    assert "$2,658.40" in table_lookup.lookup(text, "What is the amount due?")
    # The aging stops at 90 days: nothing here is over 90 days.
    assert "2,658.40" not in table_lookup.lookup(text, "How much is over 90 days?").split("row:")[0]
    # Only the charges: the credit is a line of its own.
    assert "4,762.95" not in table_lookup.lookup(text, "What is the total of the charges?")


def test_a_table_without_a_header_still_marks_blank_cells():
    rows = [["North", "", "1,200"], ["South", "Closed", "900"], ["East", "Open", ""], ["West", "Open", "450"]]
    items = [Text(x, 700 - r * 15, value) for r, row in enumerate(rows) for x, value in zip((40, 200, 360), row) if value]
    assert _page(*items).splitlines() == ["North | (empty) | 1,200", "South | Closed | 900", "East | Open", "West | Open | 450"]


def test_a_wrapped_cell_stays_with_its_row():
    items = sheet_rows([(40, "left"), (200, "left"), (420, "right")], [["Vendor", "Note", "Amount"], ["Acme Ltd", "Paid late", "$1,200"]])
    items += [Text(40, 690, "Globex Corporation"), Text(200, 690, "Bank details changed"), Text(420 - 30, 690, "$880")]
    items += [Text(200, 682, "by phone on 2 Oct")]
    items += [Text(40, 667, "Initech"), Text(200, 667, "On time"), Text(420 - 30, 667, "$450")]
    lines = _page(*items).splitlines()
    assert "Vendor: Globex Corporation | Note: Bank details changed by phone on 2 Oct | Amount: $880" in lines
    assert not any(line.startswith("by phone") or "Note: by phone" in line for line in lines)


def test_a_wide_sheet_printed_across_two_pages_names_each_row():
    first = sheet_rows(ROSTER_COLUMNS, ROSTER)
    second = sheet_rows([(40, "left"), (160, "left")], [["Phone", "Notes"], ["555-0101", "Hybrid"], ["", "On leave"], ["555-0103", ""], ["555-0104", "Remote"]])
    text = pdf_text(build_pdf([first, second]))
    page_two = text.split("[page 2]\n", 1)[1]
    assert "each row starts with its Employee" in page_two
    assert "Employee: Jonathan Alvarez | Phone: not listed | Notes: On leave" in page_two
    assert "Employee: Sofia Rossi | Phone: 555-0103 | Notes: not listed" in page_two


def test_labels_and_values_on_one_line_stay_together():
    text = _page(
        Text(72, 740, "Invoice number:"), Text(200, 740, "INV-4471"),
        Text(72, 725, "Amount due:"), Text(200, 725, "$12,480.00"),
    )
    assert text.splitlines() == ["Invoice number: INV-4471", "Amount due: $12,480.00"]


def _words_at(words: list[str], x: float, y: float, *, gap: float, size: float = 10, width_limit: float | None = None) -> list[Text]:
    """Words placed one by one, the way a justified line or a text column is drawn."""
    items = []
    at = x
    for word in words:
        if width_limit is not None and at > x and at + width(word, size) > width_limit:
            break
        items.append(Text(at, y, word, size=size))
        at += width(word, size) + gap
    return items


def test_justified_prose_stays_sentences_instead_of_fake_columns():
    words = (
        "The quarterly close requires every department to submit accruals before Friday. "
        "Finance will review the Northwind invoice and confirm the amount due is $12,480.00. "
        "Payment is due forty-five days after the invoice date of 15 March 2026."
    ).split()
    items = []
    y = 740
    chunk: list[str] = []
    for word in words:
        chunk.append(word)
        if len(chunk) == 8:
            items += _words_at(chunk, 72, y, gap=11)
            chunk = []
            y -= 14
    items += _words_at(chunk, 72, y, gap=11)
    text = _page(*items)
    assert " | " not in text
    assert "Finance will review the Northwind invoice and confirm the amount due is $12,480.00." in text.replace("\n", " ")
    assert "15 March 2026" in text


def test_a_short_two_column_page_is_read_down_each_column():
    left = "Column one discusses the audit findings for inventory. The warehouse count was short by forty units of item SKU 4412. Management response is due by October twelfth.".split()
    right = "Column two lists the cash position. The operating account ended at one million two hundred thousand. The reserve account holds four hundred thousand.".split()
    items = []
    for column, x in ((left, 72), (right, 340)):
        y = 740
        line: list[str] = []
        at = x
        for word in column:
            if line and at + width(word, 10) > x + 200:
                items += _words_at(line, x, y, gap=3)
                y -= 14
                line, at = [], x
            line.append(word)
            at += width(word, 10) + 3
        items += _words_at(line, x, y, gap=3)
    flat = " ".join(_page(*items).split())
    assert flat.index("SKU 4412") < flat.index("cash position")
    assert "Column one discusses the audit findings for inventory." in flat
    assert "The operating account ended at one million two hundred thousand." in flat
    assert " | " not in flat


def test_a_line_break_hyphen_is_joined_and_a_figure_column_stays_a_table():
    text = _page(
        Text(72, 740, "The non-"),
        Text(72, 726, "payment of the March invoice is held."),
        *sheet_rows([(40, "left"), (220, "right")], [["Vendor", "Amount"], ["Northwind", "$12,480.00"], ["Globex", "$880.00"], ["Initech", "$450.00"]], top=680),
    )
    assert "non-payment of the March invoice is held." in text
    assert "Vendor: Northwind | Amount: $12,480.00" in text


def test_a_font_without_a_text_layer_falls_back_to_the_old_reader():
    from controller_inbox import pdf_layout

    glyphs = [pdf_layout.Glyph("(cid:12)", i * 6.0, i * 6.0 + 5, 700, 10, False) for i in range(20)]
    assert pdf_layout.page_text(glyphs).unreadable


SIDE_COLUMNS = [(40, "left"), (100, "left"), (250, "left"), (380, "right"), (500, "right")]


def _side_page(rows: list[list[str]], columns=SIDE_COLUMNS) -> list[Text]:
    """A label column ("Invoice:" | INV-4471) printed beside a table, header row left-aligned."""
    return [
        Text(x, 700 - r * 15, value, right=align == "right" and r > 0)
        for r, row in enumerate(rows)
        for (x, align), value in zip(columns, row)
        if value
    ]


def test_side_fact_values_without_a_colon_label_are_kept():
    # The side facts kept only the label cell of a row without a colon, so "UPS Ground" and the
    # address line wrapped under "Bill to:" (blank label cell) were dropped.
    rows = [
        ["Invoice:", "INV-4471", "Item", "Qty", "Amount"],
        ["Bill to:", "Acme Corp", "Widget", "2", "40.00"],
        ["", "12 Main St", "Gadget", "1", "15.00"],
        ["Ship via", "UPS Ground", "Bolt", "5", "2.50"],
        ["Date:", "10/01/2026", "Nut", "10", "1.00"],
        ["Terms:", "Net 30", "Pin", "3", "0.90"],
        ["PO:", "PO-889", "Cap", "4", "1.20"],
        ["Rep:", "Dana Kim", "Hook", "6", "3.10"],
    ]
    text = pdf_text(build_pdf([_side_page(rows)]))
    assert "Item: Widget | Qty: 2 | Amount: 40.00" in text
    assert "12 Main St" in text and "Ship via UPS Ground" in text


def test_a_table_beside_side_facts_keeps_its_column_names_on_the_next_page():
    # Peeling the label column left the table one column name short of its column positions, so
    # the rows continued on page 2 were not matched back to Item / Qty / Amount.
    rows = [
        ["Invoice:", "INV-4471", "Item", "Qty", "Amount"],
        ["Date:", "10/01/2026", "Widget", "2", "40.00"],
        ["PO:", "PO-889", "Gadget", "1", "15.00"],
        ["Terms:", "Net 30", "Bolt", "5", "2.50"],
        ["Rep:", "Dana Kim", "Nut", "10", "1.00"],
    ]
    more = [["Washer", "100", "3.00"], ["Screw", "50", "4.50"], ["Hinge", "4", "12.00"]]
    page_two = [
        Text(x, 700 - r * 15, value, right=align == "right")
        for r, row in enumerate(more)
        for (x, align), value in zip(SIDE_COLUMNS[2:], row)
    ]
    text = pdf_text(build_pdf([_side_page(rows), page_two]))
    assert "Item: Widget | Qty: 2 | Amount: 40.00" in text
    assert "Item: Washer | Qty: 100 | Amount: 3.00" in text
