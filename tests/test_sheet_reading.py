"""Workbooks, CSV files, Word and PowerPoint tables read as the program that made them shows them: a zero that was
worked out, years over the columns, rows a filter hides, two lists side by side, currencies, figures in thousands,
old .xls formats, and what a Word file keeps in its page header."""

from __future__ import annotations

import datetime as dt
import io
import re
import zipfile
from pathlib import Path

import pytest
from openpyxl import Workbook
from openpyxl.styles import Font

from controller_inbox import documents, sheet_preview, table_lookup, table_query
from controller_inbox.extract import extract_fields

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FIXTURES = Path(__file__).parent / "fixtures" / "old_workbooks"


def _bytes(book) -> bytes:
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _book(rows, *, title: str = "Sheet", bold: tuple[int, ...] = (), formats: dict[str, str] | None = None) -> Workbook:
    wb = Workbook()
    ws = wb.active
    ws.title = title
    for row in rows:
        ws.append(list(row))
    for number in bold:
        for cell in ws[number]:
            cell.font = Font(bold=True)
    for ref, number_format in (formats or {}).items():
        ws[ref].number_format = number_format
    return wb


def _saved(data: bytes, results: dict[str, object], *, sheet: int = 1) -> bytes:
    """The workbook with each formula's result saved beside it, as Excel saves one; "" is a formula that gave an
    empty text."""
    source, out = zipfile.ZipFile(io.BytesIO(data)), io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            body = source.read(item.filename)
            if item.filename == f"xl/worksheets/sheet{sheet}.xml":
                text = body.decode()
                for ref, value in results.items():
                    kind = ' t="str"' if isinstance(value, str) else ""
                    text, count = re.subn(
                        rf'<c r="{ref}"([^>]*?)(?: t="\w+")?><f>(.*?)</f><v ?/?>(?:</v>)?</c>',
                        lambda m: f'<c r="{ref}"{m.group(1)}{kind}><f>{m.group(2)}</f><v>{value}</v></c>',
                        text,
                    )
                    assert count == 1, ref
                body = text.encode()
            target.writestr(item, body)
    return out.getvalue()


def _text(data, name: str = "book.xlsx") -> str:
    return documents.extract_document(name, "", data if isinstance(data, bytes) else _bytes(data))


def _cells(preview_sheet: dict, row: int) -> dict[int, str]:
    return {cell["c"]: cell["v"] for cell in next(r for r in preview_sheet["rows"] if r["n"] == row)["cells"]}


# Zeros that were worked out ---------------------------------------------------------------------


def _reconciliation() -> bytes:
    rows = [("Invoice", "Per bank", "Per books", "Difference")]
    rows += [(f"INV-{n}", 1000 + n * 37.5, 1000 + n * 37.5, f"=B{n}-C{n}") for n in range(2, 14)]
    rows.append(("Total", "=SUM(B2:B13)", "=SUM(C2:C13)", "=SUM(D2:D13)"))
    total = sum(1000 + n * 37.5 for n in range(2, 14))
    return _saved(_bytes(_book(rows)), {**{f"D{n}": 0 for n in range(2, 14)}, "B14": total, "C14": total, "D14": 0})


def test_a_reconciliation_whose_differences_are_all_zero_shows_its_zeros():
    text = _text(_reconciliation())
    assert "saved without their results" not in text
    assert "D5 (Difference): 0 (=B5-C5)" in text and "D14 (Difference): 0 (=SUM(D2:D13))" in text
    found = table_lookup.lookup(text, "What is the total difference?")
    assert re.search(r"(?m)over 12 rows: 0$", found)


def test_zeros_on_one_sheet_are_figures_when_another_sheet_s_formulas_were_worked_out():
    wb = _book([("Invoice", "Bank", "Books", "Off by")] + [(f"INV-{n}", n * 10, n * 10, f"=B{n}*1-C{n}*1") for n in range(2, 8)], title="Rec")
    summary = wb.create_sheet("Summary")
    summary.append(["Bank total", "=SUM(Rec!B2:B7)"])
    data = _saved(_saved(_bytes(wb), {f"D{n}": 0 for n in range(2, 8)}), {"B1": 270}, sheet=2)
    assert "saved without their results" not in _text(data)


def test_a_zero_its_own_two_cells_bear_out_is_a_zero_even_with_no_total():
    rows = [("Invoice", "Bank", "Books", "Off by")] + [(f"INV-{n}", n * 10, n * 10, f"=B{n}-C{n}") for n in range(2, 8)]
    data = _saved(_bytes(_book(rows)), {f"D{n}": 0 for n in range(2, 8)})
    text = _text(data)
    assert "saved without their results" not in text and "D4 (Off by): 0 (=B4-C4)" in text


def test_an_empty_text_result_is_an_empty_cell_in_the_text_and_the_preview():
    rows = [("Item", "Qty", "Price", "Amount")] + [("Bolts", 4, 2.5, "=IF(B2=\"\",\"\",B2*C2)"), ("Nuts", 10, 1.25, "=IF(B3=\"\",\"\",B3*C3)")]
    rows += [(None, None, None, f'=IF(B{n}="","",B{n}*C{n})') for n in range(4, 9)]
    rows.append(("Total due", None, None, "=SUM(D2:D8)"))
    data = _saved(_bytes(_book(rows)), {"D2": 10, "D3": 12.5, **{f"D{n}": "" for n in range(4, 9)}, "D9": 22.5})
    text = _text(data)
    assert '=IF(B5=""' not in text and "D2 (Amount): 10 (=IF(" in text
    assert "22.5" in table_lookup.lookup(text, "What is the total due?")
    sheet = sheet_preview.preview(data, "invoice.xlsx")["sheets"][0]
    assert _cells(sheet, 2)[4] == "10" and _cells(sheet, 5).get(4, "") == ""


def test_an_empty_text_result_is_an_empty_cell_in_a_large_workbook_s_preview(monkeypatch):
    monkeypatch.setattr(sheet_preview, "FULL_UNZIPPED", 0)
    data = _saved(_bytes(_book([("Item", "Amount"), ("Bolts", '=IF(C2="","",C2)'), ("Nuts", "=1+1")])), {"B2": "", "B3": 2})
    sheet = sheet_preview.preview(data, "invoice.xlsx")["sheets"][0]
    assert _cells(sheet, 2).get(2, "") == "" and _cells(sheet, 3)[2] == "2"


# Headings ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("bold", [(), (2,)])
@pytest.mark.parametrize("years", [(2024, 2025), (2025, 2024), (2023, 2024, 2025), (2025, "=B2-1")])
def test_years_typed_over_the_columns_are_headings(bold, years):
    rows = [("Income statement",), ("Account", *years), ("Revenue", *(100000 + 20000 * n for n in range(len(years)))),
            ("Rent", *(20000 + 1000 * n for n in range(len(years)))), ("Net income", *(80000 + 19000 * n for n in range(len(years))))]
    data = _bytes(_book(rows, bold=bold))
    if isinstance(years[1], str):
        data = _saved(data, {"C2": 2024})
        years = (2025, 2024)
    text = _text(data)
    assert f"B3 ({years[0]}): 100,000 | C3 ({years[1]}): 120,000" in text
    assert "2,024" not in text
    want = "100,000" if years[0] == 2025 else "140,000" if len(years) == 3 else "120,000"
    found = table_lookup.answer(text, "What was revenue in 2025?")
    assert found.points == [("Revenue: 2025", want)]


def test_months_worked_out_by_formula_over_the_columns_are_headings():
    rows = [("Account", dt.date(2026, 7, 1), "=EDATE(B1,1)", "=EDATE(C1,1)"), ("Rent", 100, 110, 120), ("Power", 40, 50, 60)]
    wb = _book(rows, formats={ref: "mmm-yy" for ref in ("B1", "C1", "D1")})
    data = _saved(_bytes(wb), {"C1": (dt.date(2026, 8, 1) - dt.date(1899, 12, 30)).days, "D1": (dt.date(2026, 9, 1) - dt.date(1899, 12, 30)).days})
    assert "B2 (Jul-26): 100 | C2 (Aug-26): 110 | D2 (Sep-26): 120" in _text(data)


def test_figures_that_look_like_years_stay_figures():
    # The first row of a list with no headings, and an amount among the rows.
    text = _text(_book([("Rent", 2000, 2050), ("Power", 1500, 1400), ("Water", 300, 310)]))
    assert "A1: Rent | B1: 2,000 | C1: 2,050" in text and "B2: 1,500" in text
    text = _text(_book([("Vendor", "Invoice", "Amount"), ("Acme", "A-1", 2024), ("Bolt", "B-1", 1950)]))
    assert "C2 (Amount): 2,024" in text


def test_headings_under_many_lines_of_notes_are_found():
    rows = [(f"Note {n}: this report was prepared by accounting",) for n in range(12)]
    rows += [("Vendor", "Current", "1-30", "31-60", "Total"), ("Acme", 100, 200, 0, 300), ("Bolt", 50, -25, 10, 35), ("Cara", 0, 0, 900, 900)]
    text = _text(_book(rows))
    assert "A16 (Vendor): Cara" in text and "D16 (31-60): 900" in text


# Rows a filter hides ----------------------------------------------------------------------------


def _filtered(total: str = "=SUBTOTAL(9,E2:E5)", result: float = 1275.75) -> bytes:
    rows = [("Vendor", "Invoice", "Due", "Status", "Amount"), ("Acme", "A-1", "10/01/2026", "Open", 1200.5), ("Bolt", "B-2", "10/05/2026", "Paid", 300),
            ("Cara", "C-3", "11/01/2026", "Paid", 5000), ("Dune", "D-4", "09/09/2026", "Open", 75.25), ("Total", None, None, None, total)]
    wb = _book(rows, title="Open AP")
    ws = wb.active
    ws.auto_filter.ref = "A1:E5"
    ws.auto_filter.add_filter_column(3, ["Open"])
    ws.row_dimensions[3].hidden = ws.row_dimensions[4].hidden = True
    return _saved(_bytes(wb), {"E6": result})


def test_rows_a_filter_hides_are_marked_and_the_printed_total_holds():
    text = _text(_filtered())
    assert "(6 rows with data, 2 of them hidden, 1 formula)" in text
    assert "E3 (Amount): 300 | (hidden row)" in text and "E2 (Amount): 1,200.5\n" in text
    (table,) = table_lookup.tables_in(text)
    assert [row.hidden for row in table.rows] == [False, True, True, False, False]
    verdict = table_lookup.verify(table)
    assert (verdict.matched, verdict.mismatched) == (1, [])


def test_the_preview_says_how_many_rows_a_sheet_hides():
    sheet = sheet_preview.preview(_filtered(), "open.xlsx")["sheets"][0]
    assert [row["n"] for row in sheet["rows"]] == [1, 2, 5, 6]
    assert sheet["hidden_rows"] == 2


# Two lists side by side -------------------------------------------------------------------------


def _two_lists(gap: bool = True, titles: bool = True, checks: int = 5) -> Workbook:
    space = [None] if gap else []
    rows = [["Deposits in transit", None, *space, "Outstanding checks", None]] if titles else []
    rows.append(["Date", "Amount", *space, "Check #", "Amount"])
    for n in range(5):
        right = [1000 + n, 10 * (n + 1)] if n < checks else [None, None]
        rows.append([dt.date(2026, 9, 20 + n), 100 * (n + 1), *space, *right])
    return _book(rows, title="Rec")


@pytest.mark.parametrize("titles", [True, False])
def test_two_lists_side_by_side_are_two_tables(titles):
    text = _text(_two_lists(titles=titles, checks=4))
    deposits, checks = table_lookup.tables_in(text)
    assert deposits.labels == ("Date", "Amount") and checks.labels == ("Check #", "Amount")
    assert (len(deposits.rows), len(checks.rows)) == (5, 4)
    assert ("D6 (Check #): 1003 | E6 (Amount): 40" if titles else "D5 (Check #): 1003 | E5 (Amount): 40") in text


def test_two_lists_side_by_side_each_give_their_own_total():
    text = _text(_two_lists())
    assert "over 5 rows: 150" in table_lookup.lookup(text, "total outstanding checks")
    assert "over 5 rows: 1,500" in table_lookup.lookup(text, "total deposits in transit")
    assert "40" in table_lookup.lookup(text, "What is the amount of check 1003?")


def test_an_empty_column_between_two_halves_of_one_table_keeps_it_whole():
    rows = [("", "September", None, None, "Year to date", None), ("Account", "Actual", "Budget", None, "Actual", "Budget"),
            ("Rent", 100, 110, None, 900, 990), ("Power", 40, 50, None, 360, 450), ("Water", 5, 6, None, 45, 54)]
    for table_rows in (rows, rows[1:]):
        text = _text(_book(table_rows, bold=(1, 2)))
        assert re.search(r"A\d \(Account\): Power .*E\d \([^)]*Actual\): 360", text), text


# Two heading rows -------------------------------------------------------------------------------


TWO_ROWS = [("Department", "Actual", "", "Budget", ""), ("", "Aug", "Sep", "Aug", "Sep"), ("IT", "1,000", "2,000", "1,500", "2,500"),
            ("HR", "400", "500", "300", "450"), ("Ops", "600", "1,500", "600", "1,350")]


def _word_table(rows, merges=(), bold=(0, 1)) -> bytes:
    from docx import Document

    document = Document()
    document.add_paragraph("Quarterly results")
    table = document.add_table(rows=len(rows), cols=len(rows[0]))
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            if value:
                table.cell(i, j).paragraphs[0].add_run(value).bold = i in bold or None
    for top, left, bottom, right in merges:
        table.cell(top, left).merge(table.cell(bottom, right))
    return _bytes(document)


def _slide_table(rows, merges=()) -> bytes:
    from pptx import Presentation
    from pptx.util import Inches

    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    table = slide.shapes.add_table(len(rows), len(rows[0]), Inches(1), Inches(1), Inches(8), Inches(3)).table
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            table.cell(i, j).text = value
    for top, left, bottom, right in merges:
        table.cell(top, left).merge(table.cell(bottom, right))
    return _bytes(deck)


def _sheet_table(rows, merges=()) -> bytes:
    wb = _book([[float(v.replace(",", "")) if v[:1].isdigit() else v or None for v in row] for row in rows], bold=(1, 2))
    for top, left, bottom, right in merges:
        wb.active.merge_cells(start_row=top + 1, start_column=left + 1, end_row=bottom + 1, end_column=right + 1)
    return _bytes(wb)


@pytest.mark.parametrize(("name", "make"), [("ab.docx", _word_table), ("ab.pptx", _slide_table), ("ab.xlsx", _sheet_table)])
@pytest.mark.parametrize("merged_down", [True, False])
def test_a_heading_over_two_months_names_both_months(name, make, merged_down):
    merges = [(0, 1, 0, 2), (0, 3, 0, 4)] + ([(0, 0, 1, 0)] if merged_down else [])
    text = _text(make(TWO_ROWS, merges), name)
    (table,) = table_lookup.tables_in(text)
    assert table.labels == ("Department", "Actual Aug", "Actual Sep", "Budget Aug", "Budget Sep")
    assert [row.name for row in table.rows] == ["IT", "HR", "Ops"]
    found = table_lookup.answer(text, "IT budget September")
    assert found.points == [("IT: Budget Sep", "2,500")]
    total = table_lookup.lookup(text, "What is the total budget?")
    assert "2,400" in total and "4,300" in total and "6,700" in total


# Currencies and thousands -----------------------------------------------------------------------


CURRENCIES = {
    '[$€-407] #,##0.00': "€1,234.50", '[$£-809]#,##0.00': "£1,234.50", '"$"#,##0.00': "$1,234.50", '$#,##0.00_);($#,##0.00)': "$1,234.50",
    '#,##0.00\\ "€"': "€1,234.50", '_($* #,##0.00_);_($* (#,##0.00);_($* "-"??_);_(@_)': "$1,234.50", '[$CHF] #,##0.00': "CHF 1,234.50",
    '#,##0.00 [$USD]': "USD 1,234.50", '[$CA$-1009]#,##0.00': "CAD 1,234.50", '#,##0.00': "1,234.50",
}


@pytest.mark.parametrize(("number_format", "shown"), CURRENCIES.items())
def test_a_cell_keeps_its_currency(number_format, shown):
    text = _text(_book([("Vendor", "Invoice", "Amount"), ("Hans", "H-1", 1234.5), ("Lee", "L-1", 1234.5)], formats={"C2": number_format, "C3": number_format}))
    assert f"C2 (Amount): {shown}\n" in text + "\n"
    assert table_lookup.tables_in(text)[0].kinds["Amount"] == "figure"


def test_a_figure_shown_in_thousands_is_read_in_thousands():
    rows = [("Line", "FY26 ($000)", "Plan"), ("Revenue", 1234567, 2000000), ("COGS", -734000, -1000000), ("Opex", -100499, 5)]
    scaled = "#,##0,_);[Red](#,##0,)"
    text = _text(_book(rows, formats={f"B{n}": scaled for n in (2, 3, 4)} | {"C2": '#,##0,"K"', "C3": "#,##0.0,,"}))
    assert "B2 (FY26 ($000)): 1,235 | C2 (Plan): 2,000,000" in text
    assert "B3 (FY26 ($000)): -734 | C3 (Plan): -1.0" in text and "B4 (FY26 ($000)): -100" in text


# Excel 97-2003 ----------------------------------------------------------------------------------


def test_an_old_workbook_reads_like_a_new_one():
    old = _text((FIXTURES / "AP list.xls").read_bytes(), "AP list.xls")
    assert "A3 (Dept): Finance | B3 (Vendor No): 00418" in old
    assert "D2 (Month): Sep-26 | E2 (Due): 2026-10-01 | F2 (Rate): 8.25% | G2 (Invoice): 100235" in old
    assert '[sheet "Old" A1:C4 hidden]' in old and '"Old" (hidden)' in old
    assert "H5 (Amount): 75.25 | (hidden row)" in old
    assert "over 2 rows" in (found := table_lookup.lookup(old, "total amount for Finance")) and "900.5" in found
    assert "8.25%" in table_lookup.lookup(old, "What is the rate for vendor 00417?")


# Large workbooks in the Preview -----------------------------------------------------------------


@pytest.mark.parametrize("dimension", ['<dimension ref="A1"/>', "", '<dimension ref="A1:C1201"/>'])
def test_a_large_workbook_s_preview_says_how_many_rows_it_leaves_out(monkeypatch, dimension):
    monkeypatch.setattr(sheet_preview, "FULL_UNZIPPED", 0)
    plain = _bytes(_book([("Date", "Account", "Amount")] + [(f"2026-09-{n % 28 + 1:02d}", 6000 + n % 9, n) for n in range(1200)]))
    source, out = zipfile.ZipFile(io.BytesIO(plain)), io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            body = source.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                body = re.sub(rb"<dimension[^>]*/>", dimension.encode(), body)
                # Rows formatted but empty under the data are not rows that are missing.
                body = body.replace(b"</sheetData>", b'<row r="1300"><c r="A1300" s="0"/></row></sheetData>')
            target.writestr(item, body)
    sheet = sheet_preview.preview(out.getvalue(), "ledger.xlsx")["sheets"][0]
    assert len(sheet["rows"]) == 1000 and sheet["more_rows"] == 201
    assert [column["n"] for column in sheet["cols"]] == [1, 2, 3] and sheet["more_cols"] == 0


# A Word file's page header and footer -----------------------------------------------------------


def _invoice_in_word() -> bytes:
    from docx import Document

    document = Document()
    section = document.sections[0]
    section.header.paragraphs[0].text = "Harbor Steel LLC\nInvoice No: HS-2201"
    section.header.add_paragraph("Due date: October 15, 2026")
    section.footer.paragraphs[0].text = "Late fee 1.5% a month. Remit to PO Box 1200, Dallas TX"
    section.footer.add_paragraph("Page 1 of 1")
    document.add_paragraph("Bill to: Taz Industries")
    table = document.add_table(rows=2, cols=3)
    for i, row in enumerate((("Item", "Qty", "Amount"), ("Steel plate", "4", "$1,850.00"))):
        for j, value in enumerate(row):
            table.cell(i, j).text = value
    # A second section with the same header, said once.
    document.add_section().header.is_linked_to_previous = False
    document.sections[1].header.paragraphs[0].text = "Harbor Steel LLC\nInvoice No: HS-2201"
    return _bytes(document)


def test_a_word_file_s_page_header_and_footer_are_read():
    text = _text(_invoice_in_word(), "Invoice.docx")
    assert text.index("Invoice No: HS-2201") < text.index("Due date: October 15, 2026") < text.index("Bill to: Taz Industries")
    assert text.index("Remit to PO Box 1200") > text.index("Steel plate")
    assert text.count("HS-2201") == 1 and "Page 1 of 1" not in text


def test_a_word_file_s_page_header_and_footer_are_in_its_preview():
    blocks = [block for block in sheet_preview.preview(_invoice_in_word(), "Invoice.docx")["blocks"]]
    said = [block.get("text", "") for block in blocks]
    assert "Invoice No: HS-2201" in said[0] and "Remit to PO Box 1200" in said[-1]
    assert sum("HS-2201" in line for line in said) == 1


def test_the_query_leaves_out_hidden_rows_and_says_so():
    tables = table_query.Tables([("open.xlsx", _text(_filtered()))], "What is the total amount?")
    assert tables.run("SELECT SUM(amount) FROM t1")[1] == [(1275.75,)]
    assert "2 rows hidden in the sheet" in tables.schema()


@pytest.mark.parametrize("number_format", ["#,##0.00", '"$"#,##0.00', "0.00", "General"])
@pytest.mark.parametrize(("total", "amount"), [(1500.5, 1500.5), (1500.25, 1500.25), (1336.4112, 1336.41)])
def test_the_total_of_an_excel_invoice_is_read_however_its_cents_end(number_format, total, amount):
    if number_format == "General" and total != 1500.25:
        pytest.skip("Excel shows 1500.5 there, and 1336.4112")
    text = _text(_book([("Sierra Signs", ""), ("Invoice Number", "SS-2"), ("Description", "Amount"), ("Total Due", total)], formats={"B4": number_format}))
    assert extract_fields(text, as_of=dt.date(2026, 12, 21)).primary_amount == amount


def test_a_small_price_keeps_its_digits():
    assert "$0.0375" in _text(_book([("Item", "Price"), ("Bolt", 0.0375)], formats={"B2": '"$"#,##0.00'}))
