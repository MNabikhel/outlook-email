"""The Tables tab of a file: a small block right over a list doesn't give the list its headings, a cell past the last
heading is shown, and a date or an amount is never masked as an account number."""

from __future__ import annotations

import io

import pytest
from docx import Document
from openpyxl import Workbook

from controller_inbox import table_lookup, tables
from controller_inbox.extract import extract_text_from_bytes
from controller_inbox.vision import page_text
from controller_inbox.web_api import table_json
from pdffactory import Text, build_pdf

BLOCK = [["Customer", "Statement Date", "Due Date"], ["Ridgeline Builders", "12/15/2026", "01/14/2027"]]
LINES = [
    ["Date", "Invoice", "Description", "Amount", "Balance"],
    ["11/01/2026", "55120", "Lift rental", "$12,000.00", "$12,000.00"],
    ["11/10/2026", "55163", "Forklift", "$8,000.00", "$20,000.00"],
    ["11/15/2026", "55170", "Trencher", "$6,120.00", "$26,120.00"],
]


def _sheet(rows) -> str:
    book, data = Workbook(), io.BytesIO()
    for row in rows:
        book.active.append(row)
    book.save(data)
    return extract_text_from_bytes("a.xlsx", "", data.getvalue())


def _word(rows) -> str:
    document, data = Document(), io.BytesIO()
    table = document.add_table(rows=len(rows), cols=max(map(len, rows)))
    for i, row in enumerate(rows):
        for j, cell in enumerate(row):
            table.cell(i, j).text = cell
    document.save(data)
    return extract_text_from_bytes("a.docx", "", data.getvalue())


def _pdf(rows, *, above=(), xs=(54, 150, 250, 350, 440)) -> str:
    drawn = [Text(54, 750, "Lone Star Supply LLC", size=14, bold=True), *(Text(x, 703, text) for x, text in above)]
    drawn += [Text(x, 690 - 14 * n, cell) for n, row in enumerate(rows) for x, cell in zip(xs, row) if cell]
    return extract_text_from_bytes("a.pdf", "", build_pdf([drawn]))


def _model(rows) -> str:
    lines = ["| " + " | ".join(row) + " |" for row in rows]
    return page_text("\n".join([lines[0], "|" + "---|" * len(rows[0]), *lines[1:]]))


def _read(text) -> list[dict]:
    return [table_json(table, n) for n, table in enumerate(table_lookup.tables_in(text), 1)]


@pytest.mark.parametrize("write", [_sheet, _word, _pdf, _model])
def test_the_lines_under_a_small_block_have_their_own_headings(write):
    small, lines = _read(write(BLOCK + LINES))
    assert small["labels"] == BLOCK[0] and [row["cells"] for row in small["rows"]] == BLOCK[1:]
    assert lines["labels"] == LINES[0] and [row["cells"] for row in lines["rows"]] == LINES[1:]


@pytest.mark.parametrize("write", [_word, _pdf])
def test_a_figure_stays_in_its_column_when_the_one_before_is_blank(write):
    [_small, lines] = _read(write([*BLOCK, *LINES, ["11/30/2026", "55180", "Finance charge", "", "$26,480.00"]]))
    assert lines["rows"][-1]["cells"] == ["11/30/2026", "55180", "Finance charge", "", "$26,480.00"]


def test_a_total_with_one_heading_over_it_isnt_lost():
    found = _read(_sheet([*BLOCK, *LINES, [None, None, "Total", "$26,120.00"]]))
    assert ["Total", "$26,120.00"] in [[cell for cell in row["cells"] if cell] for table in found for row in table["rows"]]


def test_a_cell_past_the_last_heading_gets_a_column_without_one():
    rows = [["Vendor", "Invoice", "Amount"], ["Acme", "A-1", "$10.00"], ["Bolt", "B-2", "$20.00", "", "disputed"], ["Cole", "C-3", "$30.00", "Net 30"]]
    [table] = _read(_sheet(rows))
    assert table["labels"] == ["Vendor", "Invoice", "Amount", "(no heading)", "(no heading)"]
    assert [row["cells"][3:] for row in table["rows"]] == [["", ""], ["", "disputed"], ["Net 30", ""]]
    assert table["rows"][1]["refs"][4] == "E3"


def test_cells_past_the_last_heading_are_written_with_their_blanks():
    assert tables.labelled_row(["A", "B"], ["1", "2", "", "9.00"]) == "A: 1 | B: 2 | (empty) | 9.00"
    assert tables.labelled_row(["A", "B", "", ""], ["1", "2", "", ""]) == "A: 1 | B: 2"


def test_a_row_of_names_is_no_heading():
    # A note beside a row of words, over a row of figures.
    text = _sheet([["Vendor", "Contact", "Open"], ["Acme", "Ann", "3"], ["Bolt", "Ben", "unknown", "on hold"], ["Cole", "Cy", "5"]])
    assert len(_read(text)) == 1


def test_facts_over_a_table_are_no_part_of_its_headings():
    text = _pdf(LINES, above=[(54, "Account No: 4471-2209"), (350, "Terms: Net 30")])
    [table] = _read(text)
    assert table["labels"] == LINES[0]
    assert "Account No: 4471-2209" in text and "Terms: Net 30" in text


def test_a_date_or_an_amount_is_never_masked_as_an_account_number():
    text = _model([["Account No Date", "Account No Balance", "Account No"], ["12/15/2026", "6,120.00", "123456789"], ["Dec 15, 2026", "$1,200", "12-3456-7890"]])
    assert "12/15/2026" in text and "6,120.00" in text and "Dec 15, 2026" in text and "$1,200" in text
    assert "123456789" not in text and "12-3456-7890" not in text and "****6789" in text and "****7890" in text
