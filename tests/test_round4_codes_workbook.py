"""The cost code workbook as accountants keep it."""

from __future__ import annotations

import re
import types
import zipfile

from openpyxl import Workbook

from controller_inbox import cost_codes

HEAD = ["Description", "Cost Code"]


def _load(folder, rows, *, formats=None):
    book = Workbook()
    for row in rows:
        book.active.append(row)
    for cell, number_format in (formats or {}).items():
        book.active[cell].number_format = number_format
    book.save(folder / "AP cost codes.xlsx")
    return cost_codes.load(types.SimpleNamespace(cost_codes_folder=folder))


def test_number_cells_are_read_as_excel_shows_them(tmp_path):
    book = _load(tmp_path, [HEAD, ["Supplies", 1234], ["Rent", 1100.611], ["Fuel", 45]], formats={"B2": "00000", "B3": "0000.0000", "B4": r"00\-000"})
    assert [code.code for code in book.codes] == ["01234", "1100.6110", "00-045"]
    assert not any(code.loose for code in book.codes)
    assert book.warnings == []

def test_a_whole_number_has_dropped_no_zeros(tmp_path):
    book = _load(tmp_path, [HEAD, ["Rent", 610000]])
    assert not book.codes[0].loose
    assert book.warnings == []

def test_repeated_headings_and_cells_that_are_no_code_are_left_out(tmp_path):
    rows = [HEAD, ["Rent", "1100.6110"], ["Old", "#REF!"], ["New one", "TBD"], [None, "Total"], HEAD, ["Fuel", "1100.6120"]]
    assert [code.code for code in _load(tmp_path, rows).codes] == ["1100.6110", "1100.6120"]

def test_a_code_listed_twice_for_different_things_is_said(tmp_path):
    rows = [["Phase Code", "Cost Type", "Description"], ["03300", "M", "Concrete materials"], ["03300", "L", "Concrete labour"], ["03400", "M", "Steel"], ["03400", "M", "Steel"]]
    book = _load(tmp_path, rows)
    assert [code.code for code in book.codes] == ["03300", "03400"]
    half, warning = book.warnings
    assert '"Cost Type"' in half  # the phase code alone may be half of the code
    assert "03300" in warning and "03400" not in warning and "Concrete materials" in warning

def test_a_list_under_other_headings_is_not_read_without_a_word(tmp_path):
    book = _load(tmp_path, [["Account Name", "GL Number"], ["Rent", "1100.6110"]])
    assert book.codes == []
    [warning] = book.warnings
    assert "Description" in warning and "Cost Code" in warning

def test_the_blank_workbook_has_nothing_to_say(tmp_path):
    settings = types.SimpleNamespace(cost_codes_folder=tmp_path)
    cost_codes.ensure_workbook(settings)
    assert cost_codes.load(settings).warnings == []

def test_headings_under_a_long_title_block_are_found(tmp_path):
    rows = [[f"Note {n}"] for n in range(14)] + [HEAD, ["Rent", "1100.6110"]]
    assert [code.code for code in _load(tmp_path, rows).codes] == ["1100.6110"]

def test_a_workbook_that_gives_its_own_size_wrong_is_read_whole(tmp_path):
    _load(tmp_path, [HEAD, ["Rent", "1100.6110"], ["Fuel", "1100.6120"]])
    path = tmp_path / "AP cost codes.xlsx"
    with zipfile.ZipFile(path) as made:
        parts = {name: made.read(name) for name in made.namelist()}
    sheet = "xl/worksheets/sheet1.xml"
    parts[sheet] = re.sub(rb'<dimension ref="[^"]*"', b'<dimension ref="A1"', parts[sheet])
    with zipfile.ZipFile(path, "w") as made:
        for name, data in parts.items():
            made.writestr(name, data)
    book = cost_codes.load(types.SimpleNamespace(cost_codes_folder=tmp_path))
    assert [code.code for code in book.codes] == ["1100.6110", "1100.6120"]

def test_codes_made_of_letters_are_still_codes(tmp_path):
    codes = ["LEGAL", "RENT", "TRVL-AIR", "G&A", "MKT - ADS", "MARKETING-ADVERTISING", "1100.6110"]
    rows = [HEAD, *([f"Spend {n}", code] for n, code in enumerate(codes))]
    rows += [["Old", "N/A"], ["Later", "tbd"], ["Gap", "-"], [None, "Grand Total"], ["Description", "GL Code"]]
    rows += [[None, "Write the code the way it is stamped on the invoice."]]
    assert [code.code for code in _load(tmp_path, rows).codes] == codes

def test_a_format_that_writes_its_own_period_is_read_as_shown(tmp_path):
    book = _load(tmp_path, [HEAD, ["Rent", 11006110], ["Fuel", 11006120]], formats={"B2": r"0000\.0000", "B3": '0000"."0000'})
    assert [code.code for code in book.codes] == ["1100.6110", "1100.6120"]

def test_spacing_alone_does_not_make_two_descriptions(tmp_path):
    book = _load(tmp_path, [HEAD, ["Office supplies", "1100.6110"], ["Office  supplies ", "1100.6110"]])
    assert book.warnings == []

def test_a_second_workbook_that_repeats_the_first_is_not_called_unread(tmp_path):
    _load(tmp_path, [HEAD, ["Rent", "1100.6110"]])
    again = Workbook()
    for row in [HEAD, ["Rent", "1100.6110"]]:
        again.active.append(row)
    again.create_sheet("Contacts").append(["Ann", "ext 12"])
    again.save(tmp_path / "copy.xlsx")
    assert cost_codes.load(types.SimpleNamespace(cost_codes_folder=tmp_path)).warnings == []
