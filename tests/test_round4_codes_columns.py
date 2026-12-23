"""Cost code workbooks whose codes are spread over columns, headed another way, or kept on other sheets."""

from __future__ import annotations

import types

import pytest
from openpyxl import Workbook

from controller_inbox import cost_codes


def _load(folder, sheets, *, hidden=()):
    book = Workbook()
    book.remove(book.active)
    for title, rows in sheets.items():
        sheet = book.create_sheet(title)
        for row in rows:
            sheet.append(row)
        if title in hidden:
            sheet.sheet_state = "hidden"
    book.save(folder / "AP cost codes.xlsx")
    return cost_codes.load(types.SimpleNamespace(cost_codes_folder=folder))


def _codes(book):
    return [code.code for code in book.codes]


def test_jd_edwards_columns_are_joined(tmp_path):
    rows = [["Business Unit", "Object", "Subsidiary", "Description"], [1100, 6110, "100", "Supplies"], [1200, 6110, None, "Supplies, warehouse"]]
    book = _load(tmp_path, {"Codes": rows})
    assert _codes(book) == ["1100.6110.100", "1200.6110"]
    assert book.warnings == []


def test_a_row_without_its_business_unit_is_said(tmp_path):
    rows = [["BU", "Object Account", "Sub", "Description"], ["1100", "6110", "1", "Supplies"], [None, "6120", "1", "Fuel"]]
    book = _load(tmp_path, {"Codes": rows})
    assert _codes(book) == ["1100.6110.1"]
    [warning] = book.warnings
    assert "Business Unit" in warning


@pytest.mark.parametrize(
    "head, part, code",
    [
        (["Job", "Cost Code", "Description"], "24-118", "03300"),
        (["Cost Code", "Cost Type", "Description"], "M", "03300"),
        (["Cost Centre", "GL Code", "Description"], "410", "6110"),
    ],
)
def test_half_a_code_is_never_listed_without_a_word(tmp_path, head, part, code):
    row = [part if heading in {"Job", "Cost Type", "Cost Centre"} else code if heading != "Description" else "Concrete" for heading in head]
    book = _load(tmp_path, {"Codes": [head, row]})
    [warning] = book.warnings
    assert all(f'"{heading}"' in warning for heading in head[:2]) and "Full Code" in warning


def test_a_full_code_column_is_the_one_read(tmp_path):
    rows = [["Phase Code", "Cost Type", "Full Code", "Description"], ["03300", "M", "03300-M", "Concrete"]]
    book = _load(tmp_path, {"Codes": rows})
    assert _codes(book) == ["03300-M"] and book.warnings == []


@pytest.mark.parametrize("heading", ["GL", "GL Number", "GL No.", "Account Number", "Account No.", "Account #", "Cost Centre"])
def test_other_headings_of_a_list_of_codes(tmp_path, heading):
    assert _codes(_load(tmp_path, {"Codes": [["Description", heading], ["Rent", "6100"]]})) == ["6100"]


@pytest.mark.parametrize(
    "rows",
    [
        [["Name", "Account Number"], ["Acme Ltd", "4471"]],
        [["Description", "Account Number"], ["Operating", "000123456789"]],
        [["Description", "Bank", "Account Number"], ["Operating", "First", "4471"]],
        [["Description", "Sort Code", "Account Number"], ["Operating", "20-00-00", "4471"]],
    ],
)
def test_bank_account_numbers_are_not_cost_codes(tmp_path, rows):
    assert _codes(_load(tmp_path, {"Sheet": rows})) == []


def test_a_second_sheet_of_codes_under_other_headings_is_said(tmp_path):
    book = _load(tmp_path, {
        "Codes": [["Description", "Cost Code"], ["Rent", "1100.6110"]],
        "Overheads": [["GL Number", "Account Name"], ["6200", "Power"]],
        "Contacts": [["Name", "Phone"], ["Ann", "ext 12"]],
    })
    [warning] = book.warnings
    assert '"Overheads"' in warning and "Contacts" not in warning


def test_a_second_table_beside_the_first_is_said(tmp_path):
    rows = [["Description", "Cost Code", None, "Description", "Cost Code"], ["Rent", "1100.6110", None, "Power", "1100.6200"]]
    [warning] = _load(tmp_path, {"Codes": rows}).warnings
    assert "second table" in warning


def test_a_hidden_sheet_is_not_suggested_from(tmp_path):
    head = ["Description", "Cost Code"]
    book = _load(tmp_path, {"Old": [head, ["Rent, retired", "1000.6110"]], "Codes": [head, ["Rent", "1100.6110"]]}, hidden={"Old"})
    assert _codes(book) == ["1100.6110"]
    [warning] = book.warnings
    assert '"Old"' in warning and "hidden" in warning


def test_a_hidden_sheet_is_used_when_it_is_the_only_list(tmp_path):
    book = _load(tmp_path, {"Form": [["Notes"]], "Lists": [["Description", "Cost Code"], ["Rent", "1100.6110"]]}, hidden={"Lists"})
    assert _codes(book) == ["1100.6110"] and book.warnings == []


def test_an_object_code_list_keeps_the_rows_without_a_business_unit(tmp_path):
    # Overheads have no business unit of their own: the object is still the code.
    rows = [["Business Unit", "Object Code", "Description"], [None, "6110", "Supplies"], [None, "6120", "Fuel"], ["1100", "6130", "Tools"]]
    book = _load(tmp_path, {"Codes": rows})
    assert _codes(book) == ["6110", "6120", "1100.6130"] and book.warnings == []


def test_words_in_a_business_unit_column_are_not_part_of_the_code(tmp_path):
    rows = [["Business Unit", "Object Code", "Description"], ["Head Office", "6110", "Supplies"], ["All", "6120", "Fuel"]]
    assert _codes(_load(tmp_path, {"Codes": rows})) == ["6110", "6120"]


def test_a_business_unit_already_in_the_object_cell_is_not_written_twice(tmp_path):
    rows = [["Business Unit", "Object", "Description"], ["1100", "1100.6110", "Supplies"], ["1200", "6120.100", "Fuel"]]
    assert _codes(_load(tmp_path, {"Codes": rows})) == ["1100.6110", "1200.6120.100"]


def test_every_hidden_list_is_used_when_none_is_in_sight(tmp_path):
    head = ["Description", "Cost Code"]
    sheets = {"Notes": [["Read me"]], "Jobs": [head, ["Rent", "1100.6110"]], "Overheads": [head, ["Power", "1.6200"]]}
    book = _load(tmp_path, sheets, hidden={"Jobs", "Overheads"})
    assert _codes(book) == ["1100.6110", "1.6200"] and book.warnings == []


def test_a_phase_that_starts_each_code_is_a_grouping(tmp_path):
    rows = [["Phase", "Cost Code", "Description"], ["03", "03300", "Concrete"], ["09", "09900", "Paint"]]
    assert _load(tmp_path, {"Codes": rows}).warnings == []
