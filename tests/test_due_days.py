"""The day a bill is due, as its email says it: in a sentence, in a small table, or by terms that count from a day that has been."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox.extract import extract_fields, parse_due_date
from controller_inbox.invoices import invoice_date, terms_due

AS_OF = date(2026, 9, 22)  # a Tuesday


def printed(text: str) -> str | None:
    return extract_fields(text, as_of=AS_OF).primary_due


@pytest.mark.parametrize(
    ("text", "day"),
    [
        ("Invoice 7712 for $900.00 was due Friday.", "2026-09-18"),
        ("Invoice 7712 for $900.00 was due on Monday and is still open.", "2026-09-21"),
        ("Invoice 7712 for $900.00 is due Friday.", "2026-09-25"),
        ("Invoice 7712, $900.00. It came due yesterday.", "2026-09-21"),
        ("Invoice 7712, $900.00, was due last Friday.", "2026-09-18"),
        ("Invoice 7712, $900.00. It comes due tomorrow.", "2026-09-23"),
        ("Invoice 7712, $900.00. We spoke yesterday, and last Friday.", None),
        ("Invoice 7712 $900.00\nPay within 10 days (Oct 1). Thank you.", "2026-10-01"),
        ("Invoice 7712 $900.00\nDispute it within 10 days (Oct 1).", None),
        ("Invoice 7712 $900.00\nPay within 10 days (Oct 1) for a 2% discount.", None),
    ],
)
def test_a_day_that_has_been_is_read_as_one(text, day):
    assert printed(text) == day


def test_a_day_with_no_year_that_was_due_is_the_one_gone_by():
    december = date(2026, 12, 22)
    assert extract_fields("Invoice 7712, $900.00, was due August 10.", as_of=december).primary_due == "2026-08-10"
    assert parse_due_date("December 28", as_of=december, past=True) == "2026-12-28", "a few days ahead is this year's all the same"
    assert parse_due_date("August 10", as_of=december) == "2027-08-10"


@pytest.mark.parametrize(
    ("text", "day"),
    [
        ("INVOICE      INV DATE   DUE DATE   PO         AMOUNT\nS5522108.1   07/17/26   08/16/26   RB-4390    1,733.26", "2026-08-16"),
        ("| Invoice | Ship date | Due | Open |\n| --- | --- | --- | --- |\n| 77-2041 | Aug 18 | Sep 17 | $21,390.00 |", "2026-09-17"),
        ("| Invoice | Ship date | Due | Open |\n| 77-2041 | Aug 18 | Sep 17 | $100.00 |\n| 77-2042 | Aug 19 | Sep 18 | $200.00 |", None),  # a list
        ("| Invoice | Shipped | Due |\n| 77-2041 | Aug 18 | $21,390.00 |", None),  # what is due, not when
        ("| Invoice | Shipped | Past due |\n| 77-2041 | Aug 18 | Sep 17 |", None),
    ],
)
def test_a_due_column_of_a_small_table(text, day):
    assert printed(text) == day


@pytest.mark.parametrize(
    ("text", "number", "day", "note"),
    [
        ("Invoice NE-615 for the panel upgrade is still open. $7,340.00, dated 8/11, net 30.", "NE-615", "2026-09-10", "Net 30 from Aug 11"),
        ("Nolan Electric\nInvoice NE-615    8/11/2026    Net 30\nTotal   $7,340.00", "NE-615", "2026-09-10", "Net 30 from Aug 11"),
        ("Invoice BM-7716, $185.00, retest of cylinder set 14. Dated August 20, net 30.", "BM-7716", "2026-09-19", "Net 30 from Aug 20"),
        ("08/05/26  Inv 55102       246.80   terms net 30\n\nBALANCE DUE   $246.80", "55102", "2026-09-04", "Net 30 from Aug 5"),
        ("Additional Services Invoice 4, $3,712.50. It was sent on August 10 and our agreement calls for payment within 30 days.", "4", "2026-09-09", "Net 30 from Aug 10"),
        ("COBB EQUIPMENT\nTicket 4452\nRidgeline Build                         9/21/26\n\nMini excavator   1,725.00\nNet 10", "", "2026-10-01", "Net 10 from Sep 21"),
        ("Delivered    08/18/26\nTotal        $1,615.00\n\nTerms are 15 days from delivery.", "", "2026-09-02", "15 days from Aug 18"),
        ("There's $3,460 left. Net 10 if you can, we finished up yesterday.", "", "2026-10-01", "Net 10 from Sep 21, when the work was done"),
        # Look-alikes: the date is another paper's, or nothing says the terms count from it.
        ("Per our agreement dated March 3, 2026. Invoice 7712 for $900.00. Net 30.", "7712", "2026-10-22", "Net 30 from the day it came"),
        ("Invoice 7712 for $900.00 replaces the statement dated 8/11. Net 30.", "7712", "2026-10-22", "Net 30 from the day it came"),
        ("Your check was sent on August 10. Invoice 7712 for $900.00. Net 30.", "7712", "2026-10-22", "Net 30 from the day it came"),
        ("We finished the job on August 3. Invoice 7712 for $900.00 is attached. Net 30.", "7712", "2026-10-22", "Net 30 from the day it came"),
        ("Net 10 please. We finish up on Friday.", "", "2026-10-02", "Net 10 from the day it came"),
        ("Ridgeline Build, due      10/1/26\nTotal 1,725.00\nNet 10", "", "2026-10-02", "Net 10 from the day it came"),
        ("Invoice date: 09/01/2026\nDelivered 08/18/26\nTerms: Net 30", "", "2026-10-01", "Net 30 from Sep 1"),
    ],
)
def test_terms_count_from_the_day_the_email_gives(text, number, day, note):
    due, said = terms_due(text, AS_OF, number)
    assert (due and due.isoformat(), said) == (day, note)


def test_a_contracts_date_is_not_the_invoices():
    assert invoice_date("Subcontract dated March 3, 2026\nInvoice 7712", AS_OF, "7712") is None
    assert invoice_date("Invoice 7712 dated March 3, 2026", AS_OF, "7712") == date(2026, 3, 3)
