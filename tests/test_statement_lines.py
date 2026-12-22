"""The lines of a vendor's statement (statement_lines.py): 63 layouts as CloseDesk reads their text (accounting programs,
supply houses, retainage, workbooks, a scan, lines typed in an email). A statement is read right or not at all."""

from __future__ import annotations

import json
import re
import time
from decimal import Decimal
from pathlib import Path

import pytest

from controller_inbox import statement_lines
from controller_inbox.demo import make_pdf
from controller_inbox.extract import extract_text_from_bytes
from controller_inbox.statement_lines import key_of, read

LAYOUTS = json.loads((Path(__file__).parent / "fixtures" / "statements.json").read_text(encoding="utf-8"))
# Refused, though a person can read them: a layout may go from here to read right, never to read wrong.
TOO_HARD = {"disc", "negtrail", "xero", "rental"}


def _open(text: str) -> dict[str, Decimal]:
    return {key_of(line.number): line.amount for line in read(text).invoices}


@pytest.mark.parametrize("name", LAYOUTS)
def test_each_layout_is_read_right_or_not_at_all(name):
    layout = LAYOUTS[name]
    found = _open(layout["text"])
    if layout["open"] is None:
        assert not found and read(layout["text"]).why
    elif found or name not in TOO_HARD:
        assert found == {key_of(number): Decimal(str(amount)).quantize(Decimal("0.01")) for number, amount in layout["open"].items()}


def test_a_line_lost_or_misread_gives_no_reading_never_another_one():
    tried = 0
    for name, layout in LAYOUTS.items():
        right = _open(layout["text"])
        lines = layout["text"].splitlines()
        for n, line in enumerate(lines if right else []):
            if not re.search(r"\d[.,]\d\d\b", line):
                continue
            misread = re.sub(r"(\d)([.,]\d\d)\b", lambda m: f"{(int(m[1]) + 3) % 10}{m[2]}", line, count=1)
            for changed in ([], [misread]):
                tried += 1
                found = _open("\n".join([*lines[:n], *changed, *lines[n + 1 :]]))
                assert found in ({}, right), (name, line)
    assert tried > 300


def test_a_heading_row_taken_for_data_still_gives_the_balances():
    pdf = make_pdf([["Tri-County Concrete", "STATEMENT OF ACCOUNT", ["Customer", "Ridgeline Builders Inc"], ["Statement Date", "12/18/2026"], "",
                     ["Invoice", "Date", "Due", "Balance"], ["TCC-20377", "11/05/2026", "12/05/2026", "9,420.00"],
                     ["TCC-20418", "12/08/2026", "01/07/2027", "18,640.00"], ["TCC-20431", "12/14/2026", "01/13/2027", "6,215.50"],
                     ["Total Due", "", "", "$34,275.50"]]])
    found = read(extract_text_from_bytes("statement.pdf", "application/pdf", pdf))
    assert [(line.number, str(line.amount), line.date) for line in found.lines] == [
        ("TCC-20377", "9420.00", (2026, 11, 5)), ("TCC-20418", "18640.00", (2026, 12, 8)), ("TCC-20431", "6215.50", (2026, 12, 14))]
    assert found.total == Decimal("34275.50")


def test_a_running_balance_is_not_what_is_open_nor_the_invoices_own_amount():
    line = next(line for line in read(LAYOUTS["rc"]["text"]).invoices if line.number == "RC-2207")
    assert line.amount == Decimal("22950.00") and set(line.figures) == {Decimal("22950.00")}


@pytest.mark.parametrize("name, number, billed", [("retain", "KD-2291", "64000.00"), ("retains", "SF-303", "40000.00"), ("textdates", "PF-2201", "1900.00")])
def test_what_was_billed_is_kept_beside_what_is_open(name, number, billed):
    line = next(line for line in read(LAYOUTS[name]["text"]).invoices if line.number == number)
    assert Decimal(billed) in line.figures and line.amount != Decimal(billed)


def test_only_an_invoices_own_number_is_taken():
    assert "8841100" in _open(LAYOUTS["supply"]["text"])  # beside PO 2411844
    for text in (
        "Date | Card | Location | Amount\nDate: 12/01/2026 | Card: 4471 | Location: Kyle TX store 1188 | Amount: 62.10\nDate: 12/03/2026 | Card: 4471 | Location: Buda store 2201 | Amount: 71.15\nTotal due $133.25",
        "Date | Description | Amount\nDate: 12/01/2026 | Description: Contract 71120 | Amount: 62.10\nDate: 12/03/2026 | Description: Contract 71121 | Amount: 71.15\nTotal due $133.25",
    ):
        assert read(text).why == statement_lines.UNREAD


def test_why_a_statement_is_not_read():
    lines = "12/01/2026 Invoice 5001 $100.00\n12/02/2026 Invoice 5002 $250.00\n"
    forward = read(f"12/01/2026 Balance forward $1,250.00\n{lines}Total due $1,600.00")
    assert (forward.why, forward.forward) == ("forward", Decimal("1250.00"))
    assert read(lines).why == "no_total"
    assert read(f"{lines}Total due $900.00").why == "unread"
    assert read("").why == read("Dear AP, please see attached.").why == "unread"


def test_an_invoice_paid_on_the_statement_is_named_and_not_open():
    text = "Date | Invoice | Type | Amount\n" + "\n".join(
        f"Date: {day} | Invoice: {number} | Type: {kind} | Amount: {amount}"
        for day, number, kind, amount in (("11/02/2026", "7001", "Invoice", "500.00"), ("11/20/2026", "7001", "Payment", "-500.00"), ("12/02/2026", "7014", "Invoice", "111.00"))
    ) + "\nBalance due 111.00"
    found = read(text)
    assert [line.number for line in found.lines] == ["7014"] and found.named == {"7001", "7014"}
    assert key_of("DR-10") in read(LAYOUTS["paidlisted"]["text"]).named


def test_days_first_when_the_statement_writes_them_so():
    found = read("14/12/2026 Invoice 5001 £100.00\n03/12/2026 Invoice 5002 £250.00\nTotal due £350.00")
    assert [line.date for line in found.lines] == [(2026, 12, 14), (2026, 12, 3)]


def test_numbers_written_differently_are_one():
    assert key_of("INV #10231") == key_of("10231") == key_of("0010231-IN") == key_of("Invoice 10231")
    assert key_of("301882 01") == key_of("301882-01")
    assert key_of("12-345") != key_of("123-45")


@pytest.mark.parametrize("text", [
    "invoice " + " " * 200_000 + "x", "job-" * 50_000, "1" * 200_000, "1," * 100_000, "inv " * 50_000, "(" * 200_000, ("current " * 400 + "\n") * 60,
    "\n".join(f"12/01/2026 Invoice {n} ${n}.00" for n in range(1, 6_000)),
    "\n".join(f"A{n} x: 1.00 | Date: 12/01/2026 | Invoice: {n}" for n in range(4_000)),
], ids=lambda text: text[:8])
def test_a_long_text_takes_no_long_time(text):
    started = time.perf_counter()
    read(text)
    assert time.perf_counter() - started < 5
