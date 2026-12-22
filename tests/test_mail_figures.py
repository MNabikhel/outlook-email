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


# When it is due by its terms ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, day, said",
    [
        ("Invoice date: 12/14/2026\nTerms: Net 30", "2027-01-13", "Net 30 from Dec 14"),
        ("Invoice Date: 12/14/2026\nPayment is due within 30 days of the invoice date.", "2027-01-13", "Net 30 from Dec 14"),
        ("Document number / date | 9003318821 / 12/15/2026\nTerms of payment | Within 30 days | Due net", "2027-01-14", "Net 30 from Dec 15"),
        ("Invoice date | 12/14/2026\nTerms: Net 15 days from invoice date", "2026-12-29", "Net 15 from Dec 14"),
        ("December 14, 2026\n\nFor professional services rendered.\nTotal $2,748.70\nPayment is due within thirty (30) days.", "2027-01-13", "Net 30 from Dec 14"),
        ("Dated: Dec 1, 2026\nPayable 45 days after the date of the invoice.", "2027-01-15", "Net 45 from Dec 1"),
        ("Issued 12/01/2026\nTerms: 60 days", "2027-01-30", "Net 60 from Dec 1"),
        ("Invoice date: 12/10/2026\nTerms n/30", "2027-01-09", "Net 30 from Dec 10"),
        ("Invoice date: 12/10/2026\n2% 10, net 30", "2027-01-09", "Net 30 from Dec 10"),
        ("Invoice date: 12/10/2026\nTerms: 30 days net", "2027-01-09", "Net 30 from Dec 10"),
        ("Invoice date: 12/10/2026\nNet 30 EOM", "2027-01-30", "Net 30 from Dec 31"),
        ("Please pay within 14 days.", "2027-01-01", "Net 14 from the day it came"),  # no date of its own: the day it came
        ("Due on receipt", "2026-12-18", "Due on receipt"),
        ("Invoice date: 12/14/2026\nTerms: Net 10th prox", "2027-01-10", "Net 10th of the next month, from Dec 14"),
        ("Invoice date: 12/14/2026\nTerms | 10TH PROX", "2027-01-10", "Net 10th of the next month, from Dec 14"),
        ("Invoice date: 12/14/2026\nTerms: 2% 10th net 25th", "2027-01-25", "Net 25th of the next month, from Dec 14"),
        ("Invoice date: 12/14/2026\n2% 10th prox, net 30", "2027-01-13", "Net 30 from Dec 14"),
        ("Invoice date: 01/20/2027\nPayment is due the 31st of the following month", "2027-02-28", "Net 31st of the next month, from Jan 20"),
        ("Invoice 55120 is now 21 days past due.", "2026-11-27", "They say 21 days past due"),
        ("Terms: Net 30. This invoice is 21 days past due.", "2026-11-27", "They say 21 days past due"),
        ("Invoice date: 12/14/2026\nTerms: Net 30. This invoice is 21 days past due.", "2027-01-13", "Net 30 from Dec 14"),
        ("Terms: payable upon receipt of invoice", "2026-12-18", "Due on receipt"),
    ],
)
def test_terms_give_the_day_an_invoice_is_due(text, day, said):
    from controller_inbox.invoices import terms_due

    due, note = terms_due(text, AS_OF, "9003318821")
    assert (due.isoformat() if due else "", note) == (day, said)


@pytest.mark.parametrize(
    "text",
    [
        "Weight net 30 kg",
        "Net 118.40 after discount",
        "Net 30 or net 45 with approval",  # which one, it doesn't say
        "Report any shortage within 30 days of delivery.",
        "Disputed charges must be reported in writing within 30 days.",
        "Invoices not paid within 30 days bear interest at 1.5%.",
        "A 2% discount applies if paid within 10 days.",
        "Your account is 30 days past due.",
        "A fee is charged when an invoice is 10 days past due.",
        "1-30 days past due | 31-60 days past due",
        "Invoice 55120 is 21 days past due and 55163 is 12 days past due.",
        "Invoice date: 12/14/2026\n2% 10th prox",  # when the discount ends, not when it is due
        "We ship on the 10th of next month.",
        "We received your payment 30 days late.",
        "This quote is valid for 30 days.",
        "Returns are accepted within 30 days with a receipt.",
        "Delivery within 14 days of payment received; warranty 90 days",
        "Order 30 days before you need the parts. PO 30-4410",
        "Current 1,200.00 | 30 days 340.00 | 60 days 0.00",
    ],
)
def test_other_days_and_figures_are_no_terms(text):
    from controller_inbox.invoices import terms_due

    assert terms_due(f"Invoice date: 12/14/2026\n{text}", AS_OF) == (None, "")


@pytest.mark.parametrize(
    "text",
    [
        "Date | Description | Hours\n11/04/26 | Review of lease | 1.5\n11/09/26 | Call with counsel | 0.5\nTerms: Net 30",
        "Service date: 11/02/2026\nTerms: Net 30",
        "Ship date 11/20/2026 | Order date 11/01/2026\nTerms: Net 30",
        "Due from prior invoice dated 9/1/2025\nTerms: Net 30",
    ],
)
def test_a_date_of_the_work_is_not_the_invoices_own(text):
    from controller_inbox.invoices import terms_due

    assert terms_due(text, AS_OF)[0] == date(2027, 1, 17), "counted from the day it came"


# What an invoice comes to --------------------------------------------------------------------------------------


def _file(name: str, text: str):
    from controller_inbox.models import RawAttachment

    return RawAttachment(id=name, filename=name, content_type="text/plain", size_bytes=len(text), content=text.encode())


def _mail(store, settings, subject: str, body: str, *files, sender="ar@quill.example", name="Quill Supply", to="ap@acme.example", mid="1"):
    from datetime import datetime, timezone

    from controller_inbox.models import RawMessage
    from controller_inbox.pipeline import process_message

    now = datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc)
    raw = RawMessage(id=f"m-{mid}", subject=subject, sender_name=name, sender_email=sender, received_at=now, body_text=body, body_preview="",
                     has_attachments=bool(files), attachments=list(files), internet_message_id=f"<{mid}@x>", threading={"to": [to]})
    return process_message(raw, store, settings, now=now)


def _invoice(number: str, *lines: str, vendor: str = "Quill Supply LLC") -> str:
    head = [vendor, "INVOICE", "Bill to: Acme Builders"]
    return "\n".join([*head, *([f"Invoice number: {number}"] if number else []), "Invoice date: 12/10/2026", *lines, "Please remit payment to the address above."])


def _tasks(email):
    return [(task.title, task.due_date) for task in email.actions if task.source == "invoice"]


@pytest.mark.parametrize(
    "other",
    [
        ("Subcontract.txt", "SUBCONTRACT AGREEMENT\nThis agreement is made between Acme Builders and Quill Supply LLC.\nContract sum: $1,250,000.00"),
        ("Costs to date.csv", "Cost code,Budget,Actual\n03-300,98000.00,91250.00\nTotal,98000.00,91250.00\n"),
        ("Amendment 2.txt", "AMENDMENT TO SUBCONTRACT\nThe contract is increased by $88,000.00 to $340,000.00, signed by both parties."),
        ("Statement.txt", "STATEMENT OF ACCOUNT\nAccount: Acme Builders\nCurrent 21,800.00\n30 days 65,000.00\nTotal balance $86,800.00"),
    ],
)
@pytest.mark.parametrize(
    "total",
    [
        "Total due: $21,800.00",
        "Description | Qty | Unit price | Amount\nDescription: Steel | Qty: 2 | Unit price: $10,900.00 | Amount: $21,800.00\nDescription: not listed | Qty: not listed | Unit price: Total | Amount: $21,800.00",
        "Steel for level 2\n$21,800.00",  # no total said: its only figure
    ],
)
def test_a_larger_figure_in_another_file_is_not_the_invoices(store, settings, total, other):
    email = _mail(store, settings, "Invoice IS-9001", "Invoice attached, with the papers behind it.", _file("IS-9001.txt", _invoice("IS-9001", total)), _file(*other))
    assert email.extracted.primary_amount_text == "$21,800.00"
    assert _tasks(email)[0][0] == "Code and enter invoice IS-9001 ($21,800.00)"


@pytest.mark.parametrize(
    "lines, amount",
    [
        # No total said, and nothing to tell which figure it is.
        (["Original contract $340,000.00", "This period $21,800.00", "Retainage $1,090.00"], None),
        (["Your budget $90,000.00", "Work in December $12,500.00", "Work in November $11,000.00"], None),
        # Borne out: its only figure, the sum of its lines, a subtotal with its tax, or printed twice.
        (["Drain cleaning $275.50"], 275.5),
        (["Valve $100.00", "Labor $250.00", "$350.00"], 350.0),
        (["Goods 200.00", "Goods $400.00", "Goods before tax $600.00", "Sales tax $49.50", "$649.50"], 649.5),
        (["Please pay $410.00", "Water $300.00", "Sewer $80.00", "$410.00"], 410.0),
    ],
)
def test_the_largest_figure_is_the_amount_only_when_the_invoice_bears_it_out(store, settings, lines, amount):
    email = _mail(store, settings, "Invoice IS-9001", "Attached.", _file("IS-9001.txt", _invoice("IS-9001", *lines)))
    assert email.extracted.primary_amount == amount
    assert (_tasks(email)[0][0] == "Code and enter invoice IS-9001") is (amount is None)


def test_the_emails_own_words_give_the_amount_of_a_file_that_cannot_be_read(store, settings):
    from controller_inbox.models import DocumentType

    email = _mail(store, settings, "Invoice for December", "Our invoice is attached. It comes to $980.00.", _file("invoice.txt", "INVOICE\nBill to Acme\nRemit to Quill\nInvoice number: Q-77"))
    assert email.attachments[0].document_type == DocumentType.AP_INVOICE and email.extracted.primary_amount == 980.0


# Several invoices in one email -----------------------------------------------------------------------------------

THREE = [("LS-7701", "612.00", "January 2, 2027"), ("LS-7702", "1,044.50", "January 9, 2027"), ("LS-7703", "238.75", "January 16, 2027")]


def _of(email):
    return [(task.title, task.due_date) for task in email.actions if task.source == "invoice"]


@pytest.mark.parametrize("together", ["a file each", "a page each", "in a zip"])
def test_every_invoice_of_an_email_has_a_task_with_its_own_amount(store, settings, together):
    texts = [_invoice(number, f"Total due: ${amount}", f"Due date: {day}") for number, amount, day in THREE]
    if together == "a page each":
        files = [_file("December invoices.txt", "\n\n".join(f"[page {n}]\n{text}" for n, text in enumerate(texts, 1)))]
    elif together == "in a zip":
        import io
        import zipfile

        from controller_inbox.models import RawAttachment

        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as zipped:
            for (number, *_rest), text in zip(THREE, texts):
                zipped.writestr(f"{number}.txt", text)
        files = [RawAttachment(id="z", filename="scans.zip", content_type="application/zip", size_bytes=len(out.getvalue()), content=out.getvalue())]
    else:
        files = [_file(f"{number}.txt", text) for (number, *_rest), text in zip(THREE, texts)]
    email = _mail(store, settings, "December invoices", "Three invoices attached.", *files)
    assert _of(email) == [
        ("Code and enter invoice LS-7701 ($612.00)", "2027-01-02"),
        ("Code and enter invoice LS-7702 ($1,044.50)", "2027-01-09"),
        ("Code and enter invoice LS-7703 ($238.75)", "2027-01-16"),
    ]
    assert email.summary == "3 invoices · $1,895.25 · first due Jan 2, 2027"


def test_invoices_without_a_number_are_told_apart_by_what_they_come_to(store, settings):
    email = _mail(
        store, settings, "Water bills", "Two bills attached.",
        _file("Main St.txt", _invoice("", "Amount due: $410.00")), _file("Oak St.txt", _invoice("", "Amount due: $275.50")), _file("Main St copy.txt", _invoice("", "Amount due: $410.00") + "\nCOPY"),
    )
    assert sorted(title for title, _due in _of(email)) == ["Code and enter invoice: Main St.txt ($410.00)", "Code and enter invoice: Oak St.txt ($275.50)"]
    assert email.summary.startswith("2 invoices · $685.50")


@pytest.mark.parametrize(
    "files",
    [
        # The invoice with its backup behind it, a page or a file each: receipts, another vendor's bill it passes on.
        [("a.txt", "[page 1]\n" + _invoice("LS-7701", "Drill rental $300.00", "Saw rental $312.00", "Total due: $612.00") + "\n\n[page 2]\nReceipt\nInvoice number: HD-88120\nDrill rental\nTotal $300.00")],
        [("LS-7701.txt", _invoice("LS-7701", "Total due: $612.00")), ("LS-7701.csv", "Invoice,Item,Amount\nLS-7701,Drill,300.00\nLS-7701,Saw,312.00\n")],
        # A list of invoices is none itself.
        [("LS-7701.txt", _invoice("LS-7701", "Total due: $612.00")), ("Open invoices.csv", "Invoice,Amount\nLS-7600,90.00\nLS-7601,95.00\nLS-7701,612.00\n")],
        # Its second page names the last one.
        [("a.txt", "[page 1]\n" + _invoice("LS-7701", "Total due: $612.00") + "\n\n[page 2]\nInvoice LS-7701, continued\nThank you.")],
        # The same invoice twice.
        [("LS-7701.txt", _invoice("LS-7701", "Total due: $612.00")), ("LS-7701 signed.txt", _invoice("LS-7701", "Total due: $612.00", "Signed: M. Chen"))],
    ],
)
def test_backup_lists_and_copies_are_no_more_invoices(store, settings, files):
    email = _mail(store, settings, "Invoice LS-7701", "Our invoice is attached.", *(_file(*one) for one in files))
    assert [title for title, _due in _of(email)] == ["Code and enter invoice LS-7701 ($612.00)"]
    assert email.extracted.several == 0 and email.extracted.primary_amount == 612.0


def test_a_task_keeps_what_was_done_with_it_when_its_amount_is_read_differently():
    from controller_inbox.actions import keep_task_status
    from controller_inbox.models import ActionItem, ActionStatus, Importance

    def task(name, title, bill="", status=ActionStatus.OPEN):
        return ActionItem(id=name, email_id="e", title=title, detail="", due_date=None, priority=Importance.MEDIUM, status=status, source="invoice", created_at="", bill=bill)

    # As an older version wrote it: one task, with the largest of the three amounts.
    stored = [task("old", "Code and enter invoice LS-7702 ($9,999.00)", status=ActionStatus.DONE)]
    fresh = [task(f"n{n}", f"Code and enter invoice {number} (${amount})", bill=f"file{n}") for n, (number, amount, _day) in enumerate(THREE)]
    kept = keep_task_status(fresh, stored)
    assert [(item.id, item.status.value, item.title) for item in kept] == [
        ("n0", "open", "Code and enter invoice LS-7701 ($612.00)"), ("old", "done", "Code and enter invoice LS-7702 ($1,044.50)"), ("n2", "open", "Code and enter invoice LS-7703 ($238.75)"),
    ]
    again = keep_task_status([task("x", "Code and enter invoice LS-7702 (€12.00)", bill="file1"), task("y", "Code and enter invoice LS-7703 ($1.00)", bill="file2")], kept)
    assert [item.id for item in again if item.status == ActionStatus.OPEN] == ["n2"] and again[0].id == "old"


def test_the_models_tasks_leave_no_invoice_out(store, settings):
    from datetime import datetime

    from controller_inbox.reading import _actions_from_model, _with_user_tasks

    email = _mail(store, settings, "December invoices", "Three invoices attached.", *(_file(f"{number}.txt", _invoice(number, f"Total due: ${amount}")) for number, amount, _day in THREE))
    model = _actions_from_model(email.id, [{"title": "Pay invoice LS-7702"}, {"title": "Thank Quill"}], AS_OF, datetime(2026, 12, 18))
    titles = [item.title for item in _with_user_tasks(email.actions, model)]
    assert titles == ["Pay invoice LS-7702", "Thank Quill", "Code and enter invoice LS-7701 ($612.00)", "Code and enter invoice LS-7703 ($238.75)"]


def test_the_task_and_the_page_have_the_day_the_terms_come_to(store, settings):
    from controller_inbox import bills

    email = _mail(store, settings, "Invoice LS-7701", "Attached.", _file("LS-7701.txt", _invoice("LS-7701", "Total due: $612.00", "Terms: Net 30")))
    task = next(task for task in email.actions if task.source == "invoice")
    bill = next(bill for group in bills.board(store, settings, AS_OF)["groups"] for bill in group["bills"])
    assert task.due_date == bill["due"] == email.due_day == "2027-01-09"
    assert "Net 30 from Dec 10" in task.detail and email.summary.endswith("due Jan 9, 2027")


# Mail stored by an older version ---------------------------------------------------------------------------------


def test_stored_bills_are_read_again_once(store, settings):
    import json

    from controller_inbox import links, teach

    texts = [_file(f"{number}.txt", _invoice(number, f"Total due: ${amount}", f"Due date: {day}")) for number, amount, day in THREE]
    email = _mail(store, settings, "December invoices", "Three invoices attached.", *texts)
    other = _mail(store, settings, "Lunch on Friday?", "Are you free?", mid="2")
    fresh = store.get_email(email.id)
    with store.connect() as conn:  # as an older version stored it: the largest figure, one task, no terms
        conn.execute("DELETE FROM sync_state WHERE key = 'figures_read'")
        old = {**fresh.extracted.to_dict(), "several": 0, "payable": None, "amount_unsure": False}
        conn.execute("UPDATE emails SET extracted = ?, summary = 'AP invoice · LS-7701 · $1,044.50' WHERE id = ?", (json.dumps(old), email.id))
        conn.execute("DELETE FROM action_items WHERE email_id = ? AND title NOT LIKE '%LS-7701%'", (email.id,))
        conn.execute("UPDATE action_items SET title = 'Code and enter invoice LS-7701 ($1,044.50)', status = 'done', bill = '' WHERE email_id = ?", (email.id,))
    links.catch_up(store, settings)
    again = store.get_email(email.id)
    assert (again.extracted.several, again.extracted.primary_amount, again.summary) == (3, 1895.25, fresh.summary)
    assert sorted((task.title, task.status.value) for task in again.actions if task.source == "invoice") == [
        ("Code and enter invoice LS-7701 ($612.00)", "done"), ("Code and enter invoice LS-7702 ($1,044.50)", "open"), ("Code and enter invoice LS-7703 ($238.75)", "open"),
    ]
    assert store.get_state("figures_read") == f"{teach.FIGURES_VERSION}:all" and store.get_email(other.id).summary == other.summary


@pytest.mark.parametrize("money", ["General", "$#,##0.00"])
@pytest.mark.parametrize("last, amount", [(138999, None), (138095.5, 138095.5)])
def test_one_months_column_total_is_not_the_amount(money, last, amount):
    """A job cost sheet by month has a total for each month: only the column the others add up to is its total."""
    from io import BytesIO

    from openpyxl import Workbook

    from controller_inbox.extract import extract_fields, extract_text_from_bytes

    book, out = Workbook(), BytesIO()
    for row in (["Cost code", "Description", "Oct", "Nov", "Dec", "Q4"], ["03-300", "Concrete", 45645, 40150.5, 9300, 95095.5], ["Total", None, 65645, 62150.5, 10300, last]):
        book.active.append(row)
    for row in book.active.iter_rows(min_row=2, min_col=3):
        for cell in row:
            cell.number_format = money
    book.save(out)
    text = extract_text_from_bytes("a.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", out.getvalue())
    assert extract_fields(f"Riverside.xlsx\n{text}", as_of=date(2026, 12, 18)).primary_amount == amount
