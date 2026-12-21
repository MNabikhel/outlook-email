"""The figures read from mail and files: invoice numbers, amounts and due dates, each in several wordings and layouts,
beside look-alikes that are none of them."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox.extract import extract_fields

AS_OF = date(2026, 12, 18)  # a Friday


def read(text: str, as_of: date = AS_OF):
    return extract_fields(text, as_of=as_of)


# Invoice numbers -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, number",
    [
        ("INVOICE\n1717 E Martin Luther King Blvd, Austin, TX 78702\nInvoice No: 30418\nInvoice Date: 12/10/2026", "30418"),
        ("GONZALES WELDING SUPPLY INVOICE\n1717 E Martin LutherKing Blvd, Austin, TX 78702\nInvoice No: 30418", "30418"),
        ("INVOICE\n\n400 Commerce St, Suite 210\nDallas TX 75202\nInvoice #: 88-1042", "88-1042"),
        ("Invoice\n12 Harbour Road, Leith\nInvoice number AB/1188", "AB/1188"),
        ("BILL\n2200 N Lamar Blvd #14\nBill number: 5519", "5519"),
        ("Vista Calibration Services | INVOICE\n9801 Metric Blvd Suite 400\nAustin, TX 78758 | INVOICE # 7734", "7734"),
    ],
)
def test_a_street_number_under_the_word_invoice_is_not_its_number(text, number):
    assert read(text).invoice_numbers == [number]


@pytest.mark.parametrize(
    "text",
    [
        "INVOICE\n1717 E Martin Luther King Blvd, Austin, TX 78702\nTotal $1,240.00",
        "Invoice\n512-555-0148\nTotal $1,240.00",
        "Invoice\n400 crates of oranges, as agreed",
        "Invoice\n12/10/2026\nTotal $1,240.00",
        "INVOICE\n2200 Westlake Dr, Suite 100",
    ],
)
def test_what_stands_under_the_word_invoice_is_not_always_a_number(text):
    assert read(text).invoice_numbers == []


@pytest.mark.parametrize("text, number", [("INVOICE\n30418\nDate 12/10/2026", "30418"), ("Invoice\nINV-20551\nTotal $80.00", "INV-20551"), ("Invoice\n#20551 for December", "20551"),
                                          ("Invoice Number\n220418\nInvoice Date\n12/17/2026", "220418"), ("INVOICE\n30418 12/10/2026\n", "30418")])
def test_a_number_alone_under_its_heading_is_read(text, number):
    assert read(text).invoice_numbers == [number]


@pytest.mark.parametrize(
    "name, number",
    [
        ("Invoice_0000214.pdf", "0000214"),
        ("Invoice_1042_from_Cedar_Creek_Landscaping_LLC.pdf", "1042"),
        ("invoice_88121.pdf", "88121"),
        ("Cedar_Creek_Invoice_7734.pdf", "7734"),
        ("Invoice_1042_2026-12-16.pdf", "1042"),
        ("Invoice_1042_20261216.pdf", "1042"),
        ("Invoice_No_5521.pdf", "5521"),
        ("INV_20551.pdf", "INV_20551"),
        ("INVOICE-4410.pdf", "4410"),
        ("Bill_Dec2026_5512098.pdf", None),
        ("Statement_0000214.pdf", None),
        ("Invoices_Dec_2026.pdf", None),
        ("invoice_2026-12-16.pdf", None),
        ("invoice_scan_3.pdf", None),
    ],
)
def test_the_number_in_a_file_name_is_read_without_the_word_before_it(name, number):
    assert read(name).invoice_numbers == ([number] if number else [])


@pytest.mark.parametrize(
    "text, number",
    [
        ("Invoice number: 8-441-20987", "8-441-20987"),
        ("Invoice # 1YX4-KKQ1-4VJN / December 15, 2026", "1YX4-KKQ1-4VJN"),
        ("Invoice Number 55-20987", "55-20987"),
        ("Invoice Number: 26-1187", "26-1187"),
        ("# Invoice #17\nElena Marsh Consulting", "17"),
        ("Invoice No. SI/26/0118", "SI/26/0118"),
        ("Invoice ID: A7F3-22", "A7F3-22"),
        ("Bill no. 9-04-771", "9-04-771"),
        ("Invoice Ref: 2026.118", "2026.118"),
        ("INVOICE NO KP-7", "KP-7"),
        ("Your invoice 8-441-20987 is ready", "8-441-20987"),
        ("PRO Number: 071-448820\nShipper: Northfield", "071-448820"),
        ("PRO # 4418822071", "4418822071"),
    ],
)
def test_a_number_in_short_groups_is_read_whole_after_its_label(text, number):
    assert read(text).invoice_numbers == [number]


@pytest.mark.parametrize(
    "text",
    [
        "Invoice No: 12/10/2026",
        "Invoice number: 10-12-2026",
        "Invoice # Dec 15, 2026",
        "Invoice number 2 of 3",
        "Invoice no. 1,250.00",
        "Invoice # 512-555-0148",
        "Invoice number to follow, call 1-800-555-0199",
        "The invoice 12-2026 run",
        "Your invoice 512-555-0148",
        "Please invoice 120 hours",
        "Pro 12 plan, 7 seats",
        "Account number: 55-20987",
        "PO 26-1187",
        "Part no. 8-441-20987",
        "Customer No: 9-04-771",
    ],
)
def test_dates_phones_amounts_and_other_numbers_are_no_invoice_number(text):
    assert read(text).invoice_numbers == []


def test_a_freight_bill_with_an_invoice_number_keeps_it_before_the_pro_number():
    assert read("Invoice No: 30418\nPRO Number: 071-448820").invoice_numbers == ["30418"]


def test_a_year_after_the_word_invoice_comes_after_the_number():
    assert read("Your invoice 2026 for December\nInvoice No. 30418").primary_invoice == "30418"


# Rows of boxes ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, number, due",
    [
        ("INVOICE NO | DATE | CUST NO | SLSMN | TERMS | DUE DATE\n220418 | 12/17/26 | 4471 | KLH | 2% 10 Net 24 | 01/10/27", "220418", "2027-01-10"),
        ("[table]\nUnit 6: Invoice No | Unit 6 (2): Tax Point | Account Ref | Sales Invoice: Due Date\n"
         "Unit 6: SI-008841 | Unit 6 (2): 14/12/2026 | NORT02 | Sales Invoice: 13/01/2027", "SI-008841", "2027-01-13"),
        ("Waste Partners | ACCOUNT NUMBER: not listed | ACCOUNT NUMBER 3-0841: PAYMENT DUE | INVOICE NUMBER 0841-005512098: AMOUNT DUE\n"
         "Waste Partners | ACCOUNT NUMBER: not listed | ACCOUNT NUMBER 3-0841: January 5, 2027 | INVOICE NUMBER 0841-005512098: $642.18", "0841-005512098", "2027-01-05"),
        ("Invoice # Customer Invoice Date Due Date Amount 20551 Northfield Manufacturing Inc. 12/14/2026 01/13/2027 $465.48 Thank you for your business.", "20551", "2027-01-13"),
        ("Route | Bill No. | Rep | Pay by | Zone\n14 | 88-1042 | JT | Jan 4, 2027 | C", "88-1042", "2027-01-04"),
        ("Customer Invoice No. Due Date Total Acme Corp 88121 12/31/2026 $90.00", "88121", "2026-12-31"),
    ],
)
def test_the_number_and_the_day_under_a_row_of_headings_are_read(text, number, due):
    fields = read(text)
    assert (fields.primary_invoice, fields.primary_due) == (number, due)


@pytest.mark.parametrize(
    "text",
    [
        # A list of invoices names no one of them.
        "INVOICE NO | DATE | REF | DUE DATE\n220418 | 12/17/26 | A | 01/10/27\n220419 | 12/18/26 | B | 01/11/27",
        "Invoice # Customer Due Date Amount 20551 Northfield 01/13/2027 $465.48 20552 Northfield 01/14/2027 $1,212.40",
        # Other headings over numbers and days that look the same.
        "PART NO | SHIP DATE | CUST NO\n220418 | 12/17/26 | 4471",
        "Account No | Route | Statement Date\n220418 | 9 | 12/17/2026",
        "Date | Description | Qty\n12/17/26 | 220418 | 4",
        "Order # | Customer | Delivery\n220418 | 88121 | 01/10/27",
        # The boxes don't line up with their headings.
        "INVOICE NO | DATE | DUE DATE\n12/17/26 | 01/10/27",
    ],
)
def test_other_tables_give_no_invoice_number_or_due_date(text):
    fields = read(text)
    assert (fields.invoice_numbers, fields.due_dates) == ([], [])


# Amounts ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, amount",
    [
        ("Merchandise Total | 4,300.00\nFreight | 207.38\nA finance charge of 1 1/2% applies to late accounts | (empty) | Invoice Total | 4,862.13", 4862.13),
        ("Item: Items total | Material: not listed | Value: 4,170.00\nItem: Freight | Material: Valve | Value: 142.50\nItem: Final amount | Material: Valve | Qty: 3 PC | Price: not listed | Value: 4,312.50", 4312.50),
        ("(empty) | Total | 4,862.13", 4862.13),
        ("Net Due 4,862.13", 4862.13),
        ("Thank you for your business! | TOTAL USD | not listed | 120.81", 120.81),
        ("Merchandise 900.00\nFreight 40.00\nTotal This Invoice 940.00", 940.00),
        ("Total invoice amount: 1,212.40", 1212.40),
        ("Please pay 88.00", 88.00),
        ("Credit Memo CM-2207\nMerchandise Total (375.00)\nSales Tax (30.94)\nCredit Total (405.94)", 405.94),
        ("Credit note 118\nTotal credit | (1,020.00)\nCredit total | $(1,101.60)", 1101.60),
    ],
)
def test_the_total_is_read_beside_its_label_without_a_currency_sign(text, amount):
    assert read(text).primary_amount == amount


@pytest.mark.parametrize(
    "text",
    [
        "Total | 14 | 40.00 | 1,200.00",  # hours, a rate and an amount: which is the total isn't said
        "Total pages: 14",
        "Total qty | 1200",
        "Net weight | 4218",
        "Invoice total to follow | see attached",
        "Tax (30.94)",
        "Part 4862.13-B | Total | (empty)",
    ],
)
def test_a_count_or_an_unclear_row_gives_no_total(text):
    assert read(text).amounts == []


@pytest.mark.parametrize(
    "text, amount",
    [
        ("Total amount € 1.210,00", 1210.00),
        ("Total amount: €12.450,00", 12450.00),
        ("Invoice total EUR 1.234.567,89", 1234567.89),
        ("Subtotal €1.210,00\nVAT 0% €0,00\nTotal amount €1.210,00", 1210.00),
        ("Amount due: 3 480,00 EUR", 3480.00),
        ("Total amount $1,210.00", 1210.00),
        ("Total amount: 12.50", 12.50),
    ],
)
def test_a_figure_written_the_european_way_is_read_whole(text, amount):
    assert read(text).primary_amount == amount


@pytest.mark.parametrize(
    "text, amount",
    [
        ("Installment 7 of 10 | $4,118.25\nInstallment fee | $12.00\nMinimum Amount Due | $4,130.25\nTotal Policy Balance | $16,484.75", 4130.25),
        ("Minimum payment due $310.00\nPolicy balance $1,240.00", 310.00),
        # A card's minimum isn't what is owed: its balance is.
        ("New Balance $18,442.10\nMinimum Payment Due $35.00", 18442.10),
        ("Statement balance: $2,204.11\nMinimum amount due: $40.00\nCredit limit $30,000.00", 2204.11),
        ("Amount due $900.00\nMinimum amount due $90.00", 900.00),
        ("Total account balance $5,120.00\nMin. payment due $120.00", 5120.00),
    ],
)
def test_an_instalments_minimum_is_what_is_due_and_a_cards_is_not(text, amount):
    assert read(text).primary_amount == amount


@pytest.mark.parametrize(
    "text, amounts",
    [
        ("Fixed asset additions over $5,000\nLegal invoices over $10,000 and the attorney contact list", []),
        ("Earn up to $750 with a new card", []),
        ("Purchases of more than $25,000 need two signatures. This one is $1,200.00.", [1200.00]),
        ("Invoice total $12,000.00. Invoices exceeding $10,000 are paid by wire.", [12000.00]),
        ("We are $300.00 over", [300.00]),
        ("Invoice 30418 for over $10,000: the total is $10,000.00", [10000.00]),
    ],
)
def test_a_limit_is_no_amount(text, amounts):
    assert read(text).amounts == amounts


def test_the_number_a_file_prints_counts_over_the_one_in_its_name():
    assert read("Invoice_SF-118.xlsx\nInvoice number: SF-11802\nTotal due 4,800.00").invoice_numbers == ["SF-11802"]
    assert read("Invoice_1042.pdf\nInvoice No. 1042").invoice_numbers == ["1042"]
    assert read("Invoice_1042.pdf\nTotal due $90.00").invoice_numbers == ["1042"]


@pytest.mark.parametrize(
    "text, amount",
    [
        # The file's own total, however large another figure on it is.
        ("Contract price: $480,000.00\nDescription | Qty | Amount\nStructural steel | 1 | $18,000.00\nWelding | 40 | $3,800.00\n(empty) | Total Due | $21,800.00", 21800.0),
        ("Contract price: $480,000.00\nDescription: Structural steel | Amount: $18,000.00\nDescription: Total | Amount: $21,800.00", 21800.0),
        ("Contract price: $480,000.00\nStructural steel $18,000.00\nTotal $21,800.00", 21800.0),
        ("Original contract sum $1,250,000.00\nBilled to date $310,000.00\nThis application $44,000.00", 44000.0),
        ("Project budget $90,000.00\nJob to date $61,000.00\nTotal: $12,400.00", 12400.0),
        ("Total hours | 40.00 | $1,200.00\nTotal 40.00 $1,200.00", 1200.0),
        ("Section A\nTotal $5,000.00\nSection B\nTotal $2,000.00\nWork done $7,000.00", 7000.0),
        ("Total: 12.500 USD", 12.50),
        ("Total weight 4,218 LB. Charges $1,118.40", 1118.40),
    ],
)
def test_an_invoices_own_total_counts_over_a_larger_figure_on_it(text, amount):
    assert read(text).primary_amount == amount


def test_a_label_and_its_value_are_no_row_of_headings():
    assert read("Invoice #: HM-3318\nInvoice Date: December 11, 2026\nProject: Compressor room\nTerms: Due December 31, 2026").invoice_numbers == ["HM-3318"]


# From a file to its email ----------------------------------------------------------------------------------


def _attached(kind, text: str, name: str = "notice.pdf"):
    from controller_inbox.models import AttachmentRecord

    return AttachmentRecord(id=name, email_id="m1", filename=name, content_type="", size_bytes=1, sha256=name, extracted_text=text,
                            document_type=kind, document_confidence=1.0, extracted_fields=read(f"{name}\n{text}"), classification_reasons=[])


@pytest.mark.parametrize(
    "kind, text, amount",
    [
        ("tax_document", "Notice CP161\nAmount due: $1,842.77\nTax you owed $41,310.02\nPayments and credits -39,520.00\nAmount due by January 4, 2027 $1,842.77", 1842.77),
        ("tax_document", "Franchise tax notice\nTotal amount due $2,250.00\nRevenue reported $4,100,000.00", 2250.00),
        ("insurance", "Minimum Amount Due | $4,130.25\nTotal Policy Balance | $16,484.75", 4130.25),
        ("credit_memo", "Credit memo CM-9\nOriginal invoice $900.00\nCredit total $120.00", 120.00),
        # What a purchase order or a contract comes to isn't what is owed.
        ("purchase_order", "PO 4500123\nLine 1 $18,960.00\nTotal due on delivery $1,000.00", 18960.00),
        ("contract", "Contract\nTotal due at signing $1,000.00\nFees $50,000.00", 50000.00),
    ],
)
def test_what_a_notice_asks_for_is_its_amount(kind, text, amount):
    from controller_inbox.models import DocumentType
    from controller_inbox.pipeline import merged_files

    file = _attached(DocumentType(kind), text)
    assert merged_files(read("See attached"), [(file, file.document_type)]).primary_amount == amount


@pytest.mark.parametrize(
    "text, numbers",
    [
        ("4118820933.pdf\nCINTEX UNIFORM CORP\nINVOICE | SOLD TO | PAYER\nNUMBER | NUMBER | NUMBER\n4118820933 | 0010884712 | 0010884700", ["4118820933"]),
        ("9003318821.pdf\nInvoice\nNumber / Date | 9003318821 / 12/15/2026 31855 / 12/01/2026", ["9003318821"]),
        ("KP-88121.pdf\nInvoice\nKP-88121\nTotal $90.00", ["KP-88121"]),
        ("88121.pdf\nTax Invoice\nOur ref 88121", ["88121"]),
        ("9003318821.pdf\nInvoice\nTotal $90.00", []),  # the file doesn't print it
        ("4500128871.pdf\nPurchase Order 4500128871\nSend the invoice to AP", []),
        ("20551234.pdf\nInvoice\nCustomer: 20551234\nTotal $90.00", []),
        ("20551234.pdf\nInvoice\nAccount no. 20551234\nTotal $90.00", []),
        ("20551234.pdf\nPacking slip 20551234", []),
        ("PO31877.pdf\nInvoice for PO31877", []),
        ("IMG_4471234.pdf\nInvoice, scanned as IMG_4471234", []),
    ],
)
def test_a_file_named_by_the_number_it_prints_says_which_invoice_it_is(text, numbers):
    assert read(text).invoice_numbers == numbers


# Days ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, day",
    [
        # An hour before the day.
        ("Please send me the approved timesheets by 5pm Monday.", "2026-12-21"),
        ("Can you send the cash forecast by noon on Tuesday?", "2026-12-22"),
        ("Please approve by 2:00 PM Tuesday so it funds.", "2026-12-22"),
        ("The form must be returned no later than 5:00 PM CST on January 15, 2027.", "2027-01-15"),
        ("Approve by 10 a.m. ET, Dec 22", "2026-12-22"),
        ("Please reply by midnight on 12/30", "2026-12-30"),
        # A day of the month.
        ("Please send me your card receipts by the 5th.", "2027-01-05"),
        ("I need the support for the bonus accrual before the 5th so I can finish the rec.", "2027-01-05"),
        ("Please get it to me by the 21st, thanks", "2026-12-21"),
        ("Payment is due on the first of the month. A 5% late fee applies after January 5.", "2027-01-01"),
        ("Rent is due the 1st of each month", "2027-01-01"),
        ("Send them by the 10th of January please", "2027-01-10"),
        ("Please pay by the 15th of next month.", "2027-01-15"),
        ("Please return it by the 31st.", "2026-12-31"),
        ("The filing was due the 15th.", "2026-12-15"),
        # The close of a day that is named is that day, not the day it was sent.
        ("Please have this back to me by COB on the 8th.", "2027-01-08"),
        ("Need it by EOD on the 29th please", "2026-12-29"),
        # A week, a month, a year.
        ("Can you send me the sales tax workpaper by next Wednesday?", "2026-12-23"),
        ("Please finish by this Friday.", "2026-12-18"),
        ("Could you send me the draft rep letter by the end of the month?", "2026-12-31"),
        ("Please send your notes by the end of next week.", "2026-12-25"),
        ("Please submit by end of week", "2026-12-18"),
        ("Please post it by EOM.", "2026-12-31"),
        ("We need the confirmations by the end of January.", "2027-01-31"),
        ("Please pay by month end.", "2026-12-31"),
        ("Total £2,316.00, due for payment on 13/01/2027.", "2027-01-13"),
        ("The balance is due in full by January 9, 2027", "2027-01-09"),
    ],
)
def test_a_day_is_read_however_it_is_named(text, day):
    assert read(text).primary_due == day


@pytest.mark.parametrize(
    "text",
    [
        "Please leave it by the 5th floor elevator.",
        "Sales grew by the 2nd quarter.",
        "Results improve by the end of the month-long trial.",
        "We were ranked by the 3rd party auditor.",
        "Please review the month-end close checklist by section.",
        "By next year's plan, rates rise.",
        "Come by 3pm, or call.",
        "Please have it back by COB on the usual day.",
        "Expected to arrive by Dec 23, 2026",
        "Your order will ship by Friday.",
        "We'll have the report to you by the 5th.",
        "The office closed before the 24th.",
        "Prices were lower before January 5.",
        "Please do not pay it before Friday.",
        "Reduce it by 5:00 minutes on each run.",
    ],
)
def test_what_names_no_day_to_do_anything_by_gives_none(text):
    assert read(text).due_dates == []


def test_a_promise_with_a_request_in_it_is_still_a_request():
    assert read("We will need it by Friday.").primary_due == "2026-12-25"
    assert read("We will release the hold if you reply by the 5th.").primary_due == "2027-01-05"


@pytest.mark.parametrize(
    "text, day",
    [
        ("Pennine Ltd\nVAT Reg No. GB 218\nInvoice Date: 10/12/2026\nDue Date: 09/01/2027\nNet £900.00", "2027-01-09"),
        ("Invoice date 14/12/2026\nDue date 05/01/2027\nTotal €300.00", "2027-01-05"),
        ("Tax point 10/12/2026\nPayment due 08/01/2027\nTotal 900.00", "2027-01-08"),
        ("Total GBP 900.00 due 02/01/2027", "2027-01-02"),
        # US mail, month first: a dollar sign, or a date that can be read no other way.
        ("Invoice Date: 12/10/2026\nDue Date: 01/09/2027\nTotal $900.00", "2027-01-09"),
        ("Invoice Date: 12/14/2026\nDue Date: 01/09/2027\nPaid in £", "2027-01-09"),
        ("Due Date: 01/09/2027\nTotal 900.00", "2027-01-09"),
        ("Import VAT and duty $90.00\nDue Date: 01/09/2027", "2027-01-09"),
        ("Hotel in London £210.00, card $280.00\nDue Date: 01/09/2027", "2027-01-09"),
    ],
)
def test_a_date_is_read_day_first_only_where_the_text_shows_it(text, day):
    assert read(text).primary_due == day


# HTML mail -------------------------------------------------------------------------------------------------


def test_a_table_and_a_list_in_an_html_mail_keep_their_lines():
    from controller_inbox.extract import html_to_text

    page = (
        "<p>Please approve these for Friday:</p><table border=1>\n<tr><th>Invoice</th><th>Vendor</th><th>Amount</th></tr>\n"
        "<tr><td>1001</td><td>Acme</td><td>$4,000.00</td></tr>\n<tr><td><p class=MsoNormal>1002<o:p></o:p></p></td><td><p>Beta<br>Supply</p></td><td><p>$310.00</p></td></tr></table>"
        "<ul><li>Send the W-9 for Beta</li><li>Hold Crane until the waiver is in</li></ul><h2>Next week</h2>We close on Friday."
    )
    lines = [line.strip() for line in html_to_text(page).split("\n") if line.strip()]
    assert [line.split("\t") for line in lines] == [
        ["Please approve these for Friday:"],
        ["Invoice ", "Vendor ", "Amount"],
        ["1001 ", "Acme ", "$4,000.00"],
        ["1002 ", "Beta Supply ", "$310.00"],
        ["Send the W-9 for Beta"],
        ["Hold Crane until the waiver is in"],
        ["Next week"],
        ["We close on Friday."],
    ]


def test_a_page_laid_out_in_a_table_reads_as_its_paragraphs():
    from controller_inbox.extract import html_to_text

    page = "<table><tr><td>&nbsp;</td><td><table><tr><td><p>Hello Dana,</p><p>" + "Your bill is ready to view online. " * 6 + "</p></td><td>Help</td></tr><tr><td>Amount due</td><td>$90.00</td></tr></table></td></tr></table>Bye"
    text = html_to_text(page)
    assert [line.strip() for line in text.split("\n") if line.strip()] == ["Hello Dana,", ("Your bill is ready to view online. " * 6).strip(), "Help", "Amount due \t$90.00", "Bye"]
    assert read(text).primary_amount == 90.0


@pytest.mark.parametrize("page", ["<table><tr><td>a<td>b<tr><td>c<td>d</table>x", "</td></tr>a \tb<table></tr>c \td</table>x"])
def test_a_table_with_tags_left_out_loses_no_word(page):
    from controller_inbox.extract import html_to_text

    assert html_to_text(page).split() == ["a", "b", "c", "d", "x"]


@pytest.mark.parametrize(
    "rows, number, due, amount",
    [
        ([["Invoice #", "Customer", "Invoice Date", "Due Date", "Amount"], ["20551", "Northfield", "12/14/2026", "01/13/2027", "$465.48"]], "20551", "2027-01-13", 465.48),
        ([["Invoice number", "8-441-20987"], ["Due date", "12/29/2026"], ["Invoice total", "366.98"], ["Credit limit", "$9,000.00"]], "8-441-20987", "2026-12-29", 366.98),
        ([["Invoice number", "A7F3-22", "Due date", "January 9, 2027"], ["", "", "Amount due", "$90.00"]], "A7F3-22", "2027-01-09", 90.0),
        ([["Description", "Qty", "Amount"], ["Welding", "4", "$3,800.00"], ["", "Total", "$3,800.00"], ["Invoice", "INV-9001"]], "INV-9001", None, 3800.0),
        # Several invoices in a table: none of them is the email's.
        ([["Invoice", "Due Date", "Amount"], ["VF100871", "11/27/2026", "$4,410.00"], ["VF100902", "12/04/2026", "$2,880.20"], ["", "Total Past Due", "$7,290.20"]], None, None, 7290.2),
    ],
)
def test_the_figures_in_a_table_of_an_html_mail_are_read(rows, number, due, amount):
    from controller_inbox.extract import html_to_text

    page = "<p>Hello,</p><table>" + "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows) + "</table><p>Thank you</p>"
    fields = read(html_to_text(page))
    assert (fields.primary_invoice, fields.primary_due, fields.primary_amount) == (number, due, amount)
