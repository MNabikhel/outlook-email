"""Cost codes against workbooks as people keep them: job headings, other column headings, and codes a bill names."""

from __future__ import annotations

import pytest
from openpyxl import Workbook

from controller_inbox import cost_codes
from test_cost_codes import _codes_of, _invoice

BUILDER = [
    ["Job cost codes"],
    ["Cost Code", "Description", "Cost Type"],
    ["JOB 2401 - Miller Residence, 14 Orchard Lane"],
    ["2401-06-M", "Framing lumber", "Material"],
    ["2401-15-S", "Plumbing rough and finish", "Subcontract"],
    ["JOB 2402 - Birchwood Duplex, 220 Kettle Road"],
    ["2402-06-M", "Framing lumber", "Material"],
    ["2402-15-S", "Plumbing", "Subcontract"],
    [],
    ["OVERHEAD (not billable to a job)"],
    ["OH-130", "Truck fuel"],
    ["Note: dumpsters go to the job they sit at, phase 01 equipment."],
]
LETTERS = [
    ["Code", "What it is for"],
    ["Premises"],
    ["RENT", "Studio rent"],
    ["Tech"],
    ["IT-HW", "Computers and hardware"],
    ["UTIL", "Electricity and water"],
]


def _book(settings, rows):
    book = Workbook()
    for row in rows:
        book.active.append(row)
    path = cost_codes.workbook_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    book.save(path)
    return cost_codes.load(settings)


def _coded(store, settings, body, *, confirmed=""):
    if confirmed:
        store.upsert_email(_invoice("old", body="Work done"))
        cost_codes.refresh(store, settings)
        cost_codes.revise(store, settings, "old", [confirmed])
    store.upsert_email(_invoice("new", body=body))
    cost_codes.refresh(store, settings)
    return store.cost_coding("new")


def test_headings_and_notes_are_not_codes(settings):
    book = _book(settings, BUILDER)
    assert [code.code for code in book.codes] == ["2401-06-M", "2401-15-S", "2402-06-M", "2402-15-S", "OH-130"]
    assert book.warnings == []


def test_letter_codes_under_what_it_is_for_are_read_without_the_group_headings(settings):
    assert [code.code for code in _book(settings, LETTERS).codes] == ["RENT", "IT-HW", "UTIL"]


@pytest.mark.parametrize("body", ["Plumbing rough-in at 220 Kettle Road", "Plumbing rough and finish, Birchwood Duplex"])
def test_a_bill_naming_a_job_never_gets_another_jobs_code(settings, store, body):
    _book(settings, BUILDER)
    assert _codes_of(_coded(store, settings, body)["codes"]) in (["2402-15-S"], [])


def test_the_last_code_for_a_vendor_is_only_offered_on_another_job(settings, store):
    _book(settings, BUILDER)
    coding = _coded(store, settings, "For the Miller Residence", confirmed="2402-06-M")
    assert coding["codes"] == [] and "2402-06-M" in _codes_of(coding["others"])


@pytest.mark.parametrize(
    "body,named",
    [("Porch slab. Cost code: 2403-06-M", "2403-06-M"), ("Diesel. Charge code OH-190", "OH-190"), ("Please code to 2401-26-S.", "2401-26-S")],
)
def test_a_code_the_bill_names_and_the_workbook_lacks_stops_the_last_code(settings, store, body, named):
    _book(settings, BUILDER)
    coding = _coded(store, settings, body, confirmed="OH-130")
    assert coding["codes"] == [] and named in coding["unlisted"]
    assert "OH-130" in _codes_of(coding["others"])


@pytest.mark.parametrize(
    "body",
    ["Account number: 2401-99-88", "PO 2401-99", "Phone 555-0143", "Zip code: 24011", "Promo code: SAVE20", "Customer code 100-650-22", "GL 12/15/2026"],
)
def test_other_numbers_are_not_taken_for_codes(settings, store, body):
    _book(settings, BUILDER)
    coding = _coded(store, settings, body, confirmed="OH-130")
    assert _codes_of(coding["codes"]) == ["OH-130"] and coding["unlisted"] == []


def test_an_unlisted_letter_code_is_said(settings, store):
    _book(settings, LETTERS)
    coding = _coded(store, settings, "Extra storage. Code: IT-CLD", confirmed="IT-HW")
    assert coding["codes"] == [] and coding["unlisted"] == ["IT-CLD"]


@pytest.mark.parametrize("body,code", [("Code: RENT", "RENT"), ("Please book to IT-HW.", "IT-HW")])
def test_a_short_code_written_after_the_word_code_is_found(settings, store, body, code):
    _book(settings, LETTERS)
    assert _codes_of(_coded(store, settings, body)["codes"]) == [code]


def test_a_code_written_with_spaces_after_your_code_is_found(settings, store):
    _book(settings, BUILDER)
    assert _codes_of(_coded(store, settings, "Your code: 2402 15 S")["codes"]) == ["2402-15-S"]


@pytest.mark.parametrize("label", ["PO", "PO #", "Account number:", "Acct no.", "Phone", "Customer number:"])
def test_a_po_or_account_number_that_reads_like_a_code_is_not_one(settings, store, label):
    _book(settings, [["Description", "Cost Code"], ["Elevator upkeep", "30063000"], ["Plumbing", "30061100"]])
    assert _coded(store, settings, f"Monthly visit. {label} 30061100")["codes"] == []


@pytest.mark.parametrize("body", ["GL account 30061100", "Account code: 30061100"])
def test_an_account_code_is_still_a_code(settings, store, body):
    _book(settings, [["Description", "Cost Code"], ["Elevator upkeep", "30063000"], ["Plumbing", "30061100"]])
    assert _codes_of(_coded(store, settings, body)["codes"]) == ["30061100"]


@pytest.mark.parametrize("body", ["Please charge 1200.00 today", "COST CODE QTY AMOUNT"])
def test_an_amount_or_a_column_heading_after_the_words_is_no_code(settings, store, body):
    _book(settings, [["Description", "Cost Code"], ["Rent", "6100"], ["Power", "UTIL"]])
    assert _coded(store, settings, body)["unlisted"] == []


@pytest.mark.parametrize(
    "body",
    [
        "Job code: 2402",
        "Job code 2401",
        "Please code to 2402.",
        "GL renewal. GL 2026-2027 policy",
        "GL 2026 premium",
        "GL 1000000 each occurrence",
        "Use the door code to 45210 for deliveries",
        "Entry code: 45210",
        "HS code: 847130",
        "NAICS code: 238220",
        "Alarm code: 55120",
        "Coupon code: 26OFF",
        "Item\nCode\nAB-1234 Widget",
    ],
)
def test_an_honest_bills_other_codes_and_numbers_keep_the_last_code(settings, store, body):
    _book(settings, BUILDER)
    coding = _coded(store, settings, body, confirmed="OH-130")
    assert _codes_of(coding["codes"]) == ["OH-130"] and coding["unlisted"] == []


@pytest.mark.parametrize("body", ["Cost code: TBD", "Cost code: NONE", "GL: TBA", "Cost code: SEE ABOVE", "Currency code: USD", "Entry code: GATE-A"])
def test_a_placeholder_or_another_kind_of_code_is_not_a_missing_letter_code(settings, store, body):
    _book(settings, LETTERS)
    coding = _coded(store, settings, body, confirmed="IT-HW")
    assert _codes_of(coding["codes"]) == ["IT-HW"] and coding["unlisted"] == []


@pytest.mark.parametrize("body", ["Porch slab, code: 2403-06-M", "Expense code: 2403-06-M", "Porch slab\nCode 2403-06-M"])
def test_an_unlisted_code_is_still_said_after_other_wordings(settings, store, body):
    _book(settings, BUILDER)
    assert _coded(store, settings, body, confirmed="OH-130")["unlisted"] == ["2403-06-M"]


@pytest.mark.parametrize("label", ["Charge to account", "G/L account", "Expense account", "Cost account:", "Ledger account"])
def test_an_expense_account_number_is_still_a_code(settings, store, label):
    _book(settings, [["Description", "Cost Code"], ["Elevator upkeep", "30063000"], ["Plumbing", "30061100"]])
    assert _codes_of(_coded(store, settings, f"Monthly visit. {label} 30061100")["codes"]) == ["30061100"]


@pytest.mark.parametrize(
    "rows,codes",
    [
        ([["Cost Code", "Description"], ["6100", "Rent"], ["Travel"], ["Office supplies"]], ["6100", "Travel", "Office supplies"]),
        ([["Cost Code", "Description"], ["Travel"], ["Office supplies"], ["Meals and lodging"]], ["Travel", "Office supplies", "Meals and lodging"]),
        ([["Cost Code", "Description"], ["Rent", "Studio rent"], ["Travel"], ["Software", "Licences"]], ["Rent", "Travel", "Software"]),
    ],
)
def test_codes_of_words_with_no_description_are_read(settings, rows, codes):
    assert [code.code for code in _book(settings, rows).codes] == codes


def test_a_description_alone_does_not_pick_a_job_the_bill_never_names(settings, store):
    _book(settings, BUILDER + [["JOB 2403 - Cole Barn, 8 Mill Road"], ["2403-06-L", "Framing labor", "Labor"]])
    coding = _coded(store, settings, "Framing labor, week of 12/7.")
    assert coding["codes"] == [] and "2403-06-L" in _codes_of(coding["others"])


def test_a_bill_naming_the_job_still_gets_its_description_match(settings, store):
    _book(settings, BUILDER)
    assert _codes_of(_coded(store, settings, "Framing lumber for the Miller Residence")["codes"]) == ["2401-06-M"]


POSTAGE = [["Cost Code", "Description"], ["PRO-FRL", "Freelancers"], ["ADM-POST", "Postage and courier"], ["TEL", "Telephone"]]


def test_the_last_code_is_only_offered_when_the_bill_spells_out_another(settings, store):
    _book(settings, POSTAGE)
    coding = _coded(store, settings, "Courier and postage costs passed on.", confirmed="PRO-FRL")
    assert coding["codes"] == [] and set(_codes_of(coding["others"])) >= {"PRO-FRL", "ADM-POST"}


@pytest.mark.parametrize("body", ["Work for December.", "Work for December. Telephone 555-0143", "Freelancers: courier and postage run"])
def test_the_last_code_is_kept_when_nothing_clearly_says_otherwise(settings, store, body):
    _book(settings, POSTAGE)
    assert _codes_of(_coded(store, settings, body, confirmed="PRO-FRL")["codes"]) == ["PRO-FRL"]


def test_a_code_you_picked_over_the_same_words_is_kept(settings, store):
    _book(settings, POSTAGE)
    store.upsert_email(_invoice("old", body="Courier and postage run, September"))
    cost_codes.refresh(store, settings)
    cost_codes.revise(store, settings, "old", ["PRO-FRL"])
    assert _codes_of(_coded(store, settings, "Courier and postage run, October")["codes"]) == ["PRO-FRL"]
