"""How a message is read and filed, in the wordings an end-to-end sweep got wrong: which amount is owed, which date it
is due, which number it goes by, and what it is (an invoice, a credit memo, a statement, or only a mention of one).
Each wording comes with the look-alikes that must stay as they were."""

from __future__ import annotations

import io
import os
import time
from datetime import date, datetime, timezone
from email.message import EmailMessage

import pytest
from openpyxl import Workbook

from controller_inbox.actions import extract_actions
from controller_inbox.classify import classify_document
from controller_inbox.extract import extract_fields, redact_financial_secrets
from controller_inbox.folder_mail import ingest_folder
from controller_inbox.invoices import Invoice
from controller_inbox.models import DocumentType, Importance
from controller_inbox.overnight import run_overnight
from pdffactory import Text, build_pdf

AS_OF = date(2026, 12, 18)
NOW = datetime(2026, 12, 18, 14, 0, tzinfo=timezone.utc)


def read(text: str):
    return extract_fields(text, as_of=AS_OF)


def pdf(*lines: str) -> bytes:
    return build_pdf([[Text(60, 740 - 18 * i, line, size=11) for i, line in enumerate(lines)]])


def workbook(*rows: list) -> bytes:
    book = Workbook()
    for row in rows:
        book.active.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


@pytest.fixture
def drop(store, settings):
    """Drops one message in the folder, has it read, and returns it as stored."""
    settings.ensure_data_dir()
    count = 0

    def _drop(subject: str, body: str = "", *, sender="Harlow Staffing <ar@harlowstaffing.com>", files=(), html="", to="dana@harborpointgroup.com", day=17):
        nonlocal count
        count += 1
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = sender, to, subject
        message["Date"] = datetime(2026, 12, day, 9, count % 60, tzinfo=timezone.utc)
        message["Message-ID"] = f"<{count}@test.example>"
        message.set_content(body or "See below.")
        if html:
            message.add_alternative(html, subtype="html")
        for name, data in files:
            message.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
        (settings.inbox_incoming / f"m{count}.eml").write_bytes(message.as_bytes())
        records = ingest_folder(store, settings, now=NOW)
        assert len(records) == 1
        return store.get_email(records[0].id)

    return _drop


def tasks(email) -> list[str]:
    return [item.title for item in email.actions]


# The amount owed --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "amount"),
    [
        ("Invoice total $10,000.00\nLess deposit received -$4,000.00\nBalance due $6,000.00", 6000.0),
        ("Amount due $388.40\nYear-to-date charges $11,904.22", 388.40),
        ("Previous balance: $1,450.00\nPayment received: -$1,450.00\nTotal amount due: $725.00", 725.0),
        ("Invoice IR-2050 for $3,115.20 is due 12/30/2026. Your credit limit is $50,000.00.", 3115.20),
        ("Subtotal $8,000.00\nDiscount -$800.00\nTotal $7,200.00", 7200.0),
        # A schedule's column of amounts due keeps its total; an invoice with one figure keeps that one.
        ("Invoice: PF-101 | Amount Due: 500.00\nInvoice: PF-102 | Amount Due: 700.00\nTotal: 1,200.00", 1200.0),
        ("Invoice INV-2207 for $4,950.00 is attached.", 4950.0),
    ],
)
def test_the_amount_is_what_is_owed_not_the_largest_figure(text, amount):
    assert read(text).primary_amount == amount


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("Invoice TP-9912 for £3,480.00 inc VAT is due 8 January 2027.", "£3,480.00"),
        ("Invoice SN-2093, total due $18,400.00 MXN, due January 15, 2027.", "MX$18,400.00"),
        ("Total due: € 3 480,00. Due 14 January 2027.", "€3,480.00"),
        ("Total due: CAD 4,250.00", "CA$4,250.00"),
        ("Total (USD): 6,000.00", "$6,000.00"),
        ("Amount due $4,250.00", "$4,250.00"),
    ],
)
def test_an_amount_is_shown_in_its_own_currency(text, shown):
    assert read(text).primary_amount_text == shown


# When it is due -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "due"),
    [
        ("Can you send me the December accruals by EOD Wednesday?", "2026-12-23"),
        ("Please send me the lease accrual by COB Thursday.", "2026-12-24"),
        ("Please approve by EOD.", "2026-12-18"),
        ("Please let me know by Tuesday if the PO is right. Invoice HP-5512 for $760.00 is due January 15, 2027.", "2027-01-15"),
        ("Invoice VC-8812 for $11,200.00. Terms 2/10 net 30: pay by December 25, 2026 to take the 2% discount; the full amount is due January 14, 2027.", "2027-01-14"),
        ("The work was completed by December 4, 2026. Invoice RG-7001 for $5,000.00 is due January 20, 2027.", "2027-01-20"),
        ("Invoice KL-880 for $4,100.00 is due on or before January 5, 2027.", "2027-01-05"),
        ("Please provide the lease schedule no later than January 8, 2027.", "2027-01-08"),
        ("Invoice KS-1190 remains unpaid 62 days after its due date of October 17, 2026.", "2026-10-17"),
        ("Invoice BT-1187. Total due: EUR 1.234,56. Due date: 14.01.2027", "2027-01-14"),
        ("Payment must be received by January 5, 2027. Invoice 12345", "2027-01-05"),
    ],
)
def test_the_due_date_is_the_one_the_message_gives(text, due):
    assert read(text).primary_due == due


def test_a_fraction_is_no_due_date():
    assert read("Please cut the order by 1/2 this month.").due_dates == []


# The number it goes by ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("Invoice No. 2026/1187 for $1,340.00 is due January 8, 2027.", "2026/1187"),
        ("Invoice number 8F2C41-0007", "8F2C41-0007"),
        ("Here is your invoice INV/2026/00412 for $2,000.00.", "INV/2026/00412"),
        ("Invoice 10482/10483 are attached", "10482"),
        ("Invoice 12345-due", "12345"),
    ],
)
def test_an_invoice_number_is_read_whole(text, number):
    assert read(text).primary_invoice == number


def test_a_date_after_invoice_is_not_its_number():
    assert read("Your invoice 2026/12/18").invoice_numbers == []


def test_two_invoices_of_the_same_year_are_no_duplicates(drop):
    drop("Invoice No. 2026/1187", "Invoice No. 2026/1187 for $1,340.00 is due January 8, 2027.")
    other = drop("Invoice No. 2026/1201", "Invoice No. 2026/1201 for $990.00 is due January 15, 2027.")
    assert "duplicate_invoice" not in other.flags


# A ledger account is not a bank account ---------------------------------------------------------------------


@pytest.mark.parametrize("text", ["Please code to GL account 615020.", "Please use account 6150-20 for software from January.", "Code this to account 615020 please."])
def test_a_ledger_account_stays_readable(text):
    assert redact_financial_secrets(text) == text
    assert not read(text).mentions_routing_or_account


@pytest.mark.parametrize("text", ["Please wire to account 6150-20", "account number 1234-56", "GL account 615020, routing 021000021", "Pay into account 12345678"])
def test_a_bank_account_stays_hidden(text):
    assert redact_financial_secrets(text) != text


# Labels and values set in columns -----------------------------------------------------------------------------


def test_a_heading_row_and_its_one_row_of_values_are_read_together():
    fields = read("Here is your invoice. Invoice # Invoice Date Due Date Amount Due ES-30112 11/20/2026 01/19/2027 $2,205.00")
    assert (fields.primary_invoice, fields.primary_due, fields.primary_amount) == ("ES-30112", "2027-01-19", 2205.0)
    assert read("Your bill is ready. Bill date Due date 12/05/2026 01/04/2027 Amount due: $318.22").primary_due == "2027-01-04"


def test_an_invoice_in_excel_is_read(drop):
    sheet = workbook(["Invoice number", "SF-11802"], ["Invoice date", "2026-12-15"], ["Due date", "2027-01-08"], ["Item", "Amount"], ["Produce", 4800], ["Total due", 4800])
    email = drop("Sorrel Farms December", "Our December invoice, in Excel.", files=[("Invoice_SF-118.xlsx", sheet)])
    assert (email.extracted.primary_invoice, email.extracted.primary_due, email.extracted.primary_amount) == ("SF-11802", "2027-01-08", 4800.0)


# Credit memos ---------------------------------------------------------------------------------------------------


def test_a_credit_memo_is_filed_as_one_by_its_own_number(drop):
    drop("Invoice AF-2001", "Invoice AF-2001 for $1,500.00 is due January 10, 2027.", sender="Alder Foods <ar@alderfoods.com>")
    credit = drop("Credit memo CM-310 for invoice AF-2001", "Credit memo CM-310 for $120.00 has been issued against invoice AF-2001 for the damaged case.", sender="Alder Foods <ar@alderfoods.com>")
    assert credit.category == DocumentType.CREDIT_MEMO and "duplicate_invoice" not in credit.flags
    assert "Enter credit memo CM-310" in tasks(credit) and not any("duplicate" in title for title in tasks(credit))
    again = drop("Credit memo CM-310, resent", "Credit memo CM-310 for $120.00 has been issued against invoice AF-2001.", sender="Alder Foods <ar@alderfoods.com>")
    assert "duplicate_invoice" in again.flags, "the same credit memo twice is a duplicate"


def test_a_credit_note_file_is_known_by_its_heading(drop):
    invoice = drop("Invoice AF-2001", "Invoice AF-2001 for $1,500.00 is due January 10, 2027.", sender="Alder Foods <ar@alderfoods.com>")
    note = pdf("CREDIT NOTE", "Credit note no. 310", "Original invoice AF-2001", "Amount credited $120.00")
    credit = drop("Credit note 310", "Please find attached our credit note for the damaged case.", files=[("Alder_310.pdf", note)], sender="Alder Foods <ar@alderfoods.com>")
    assert credit.category == DocumentType.CREDIT_MEMO and "duplicate_invoice" not in credit.flags
    assert credit.extracted.primary_invoice == "310"
    assert invoice.category == DocumentType.AP_INVOICE


def test_a_credit_memo_with_no_number_names_the_invoice_it_is_for(drop):
    credit = drop("Credit note for the damaged case", "Please apply this credit note of $120.00 against your invoice AF-2001.")
    assert credit.category == DocumentType.CREDIT_MEMO and "duplicate_invoice" not in credit.flags
    assert "Enter credit memo for invoice AF-2001" in tasks(credit)


def test_an_invoice_that_mentions_credit_memos_stays_an_invoice(drop):
    email = drop("Invoice AF-2002", "Invoice AF-2002 for $900.00 is due January 10, 2027. Returns are settled by credit memo.")
    assert email.category == DocumentType.AP_INVOICE and email.extracted.primary_invoice == "AF-2002"


# "Invoice" said in passing ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("subject", "body", "sender"),
    [
        ("Payment received - thank you", "We have received your payment of $4,312.75 for invoice INV-20981. Thank you. No action is needed.", "Cascade <ar@cascade.com>"),
        ("Automatic reply: December close", "I am out of the office until January 4. For invoice questions please contact Marcus.", "Joel <joel@summittooling.com>"),
        ("Automatic reply: Invoice 8812", "I am out of the office until January 4.", "Joel <joel@summittooling.com>"),
        ("This week in accounting: new lease rules", "FASB issues new guidance. Invoice fraud on the rise: what to watch.\n\nUnsubscribe | View in browser", "Weekly <news@acctweekly.com>"),
        ("December close timeline", "Team, all invoices must be entered by December 29. Books close January 5.", "Priya Rao <priya.rao@harborpointgroup.com>"),
        ("Quick question", "Can you hold invoice 88213 until I'm back on Monday?", "Priya Rao <priya.rao@harborpointgroup.com>"),
        ("Quote Q-1182", "Our quote for the new racks is $12,000.00, valid 30 days. We will invoice on delivery.", "Racks <sales@racks.com>"),
        ("Contract renewal", "Attached is the renewal of our master services agreement. Net 30 payment terms unchanged.", "Legal <legal@vendor.com>"),
        ("Purchase order PO-7781", "Please find attached purchase order PO-7781. Invoice to: ap@harborpointgroup.com", "Buyer <buyer@customer.com>"),
    ],
)
def test_a_message_that_only_mentions_an_invoice_brings_none(drop, subject, body, sender):
    email = drop(subject, body, sender=sender)
    assert email.category != DocumentType.AP_INVOICE
    assert not any(title.startswith("Code and enter") for title in tasks(email)), tasks(email)


@pytest.mark.parametrize(
    ("subject", "body", "sender"),
    [
        # Billing systems print an unsubscribe link, a thank-you for the last payment, and "no action is needed".
        ("Your bill", "Invoice 7731 for $640.00 is due January 9, 2027. View invoice. Unsubscribe | View in browser", "Billing <billing@saasco.com>"),
        ("Invoice CH-3301", "Invoice CH-3301 for $90.00 is due December 28, 2026 and will be charged to your card. No action is needed.", "Billing <billing@saasco.com>"),
        ("Invoice UT-104", "Thank you for your payment of $1,450.00. Invoice UT-104: total amount due $725.00, due January 6, 2027.", "Utility <billing@utility.com>"),
        ("Your December invoice is ready", "Your invoice is ready. View invoice", "Billing <billing@saasco.com>"),
        ("December", "Please find our invoice attached.", "Billing <billing@saasco.com>"),
        # A colleague passes a vendor's invoice on.
        ("FW: Invoice 7731", "Please enter. Invoice 7731 for $640.00 is due January 9, 2027.", "Priya Rao <priya.rao@harborpointgroup.com>"),
    ],
)
def test_a_real_invoice_is_still_one(drop, subject, body, sender):
    assert drop(subject, body, sender=sender).category == DocumentType.AP_INVOICE


# How it can be paid ------------------------------------------------------------------------------------------------------


def test_an_invoice_that_takes_ach_or_wire_is_an_invoice(drop):
    pay = "You can pay by ACH payment or wire transfer."
    first = drop("Invoice HS-7001", f"Invoice HS-7001 for $4,900.00 is due January 15, 2027. {pay}")
    again = drop("Invoice HS-7001 (resent)", f"Resending invoice HS-7001 for $4,900.00, due January 15, 2027. {pay}")
    assert first.category == again.category == DocumentType.AP_INVOICE
    assert "duplicate_invoice" in again.flags
    paper = pdf("INVOICE", "Invoice number HS-6014", "Amount due $4,800.00", "Payment by ACH payment or wire transfer: beneficiary bank Wells Fargo")
    assert drop("Harlow Staffing HS-6014", "Please find our December bill attached.", files=[("HS-6014.pdf", paper)]).category == DocumentType.AP_INVOICE


@pytest.mark.parametrize(
    "body",
    [
        "Dana, please wire $12,500.00 to the escrow agent today.",
        "Please wire $4,900.00 for invoice HS-7001 this afternoon.",
        "The wire transfer for the closing needs two approvals.",
    ],
)
def test_asking_for_a_wire_is_still_a_wire_request(drop, body):
    assert drop("Closing payment", body, sender="Lee Tran <lee@otherco.com>").category == DocumentType.WIRE_ACH_REQUEST


# What a file is called ------------------------------------------------------------------------------------------------------

INVOICE = "INVOICE\nInvoice number V-1001\nAmount due $500.00\nBill to: HPG\nDue date January 5, 2027"


@pytest.mark.parametrize("name", ["INV-10994.pdf", "Invoice_109941.pdf", "Copper_94102.pdf", "INV-29417.pdf", "Statement 12-2026.pdf"])
def test_a_tax_forms_number_inside_another_number_is_no_tax_form(name):
    assert classify_document(filename=name, extracted_text=INVOICE, has_text=True).document_type == DocumentType.AP_INVOICE


@pytest.mark.parametrize("name", ["1099-NEC_2026.pdf", "941 Q3.pdf", "form941_q3.pdf", "Form1099.pdf"])
def test_a_tax_form_is_still_known_by_its_number(name):
    assert classify_document(filename=name, extracted_text="", has_text=False).document_type == DocumentType.TAX_DOCUMENT


def _numbered(number: str) -> str:
    return f"Summit Concrete Supply\nINVOICE\nInvoice number: {number}\nInvoice date: November 6, 2026\nDue date: December 6, 2026\nTotal due: $8,607.00"


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("SC-1099.pdf", _numbered("SC-1099")),
        ("sc_1099.pdf", _numbered("SC-1099")),
        ("1099.pdf", _numbered("1099")),
        ("Invoice 1099.pdf", _numbered("1099")),
        ("Invoice_No_941.pdf", _numbered("941")),
        ("KF-941.pdf", _numbered("KF-941")),
    ],
)
def test_a_file_named_by_its_own_invoice_number_is_no_tax_form(name, text):
    found = classify_document(filename=name, extracted_text=text, has_text=True)
    assert found.document_type == DocumentType.AP_INVOICE and "tax" not in found.flags


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("1099.pdf", ""),  # a scan nothing was read from
        ("1099.pdf", _numbered("SC-20")),  # another number than the invoice's: what it is named for stands
        ("1099 Summit.pdf", _numbered("SC-1099")),
        ("1099-4471.pdf", "Form 1099-NEC\nNonemployee Compensation 2026\nAccount number: 1099-4471\nPayer: Ridgeline Builders LLC"),
        ("1099-4471.pdf", "1099-NEC 2026\nInvoice number: 1099-4471\nDepartment of the Treasury"),
        ("941.pdf", "Form 941 Employer's Quarterly Federal Tax Return\nInternal Revenue Service"),
        ("W-9.pdf", "Request for Taxpayer Identification Number and Certification"),
    ],
)
def test_a_real_tax_form_is_filed_as_one_whatever_number_it_has(name, text):
    assert classify_document(filename=name, extracted_text=text, has_text=bool(text)).document_type == DocumentType.TAX_DOCUMENT


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("AP_Register_Nov.xlsx", "Vendor | Voucher | Amount\nCascade | V1 | 100"),
        ("Fixed_Asset_Register.xlsx", "Asset | Cost"),
        ("Income_Statement_Nov.xlsx", "Revenue | 10000"),
        ("Prepaid_Expense_Schedule.xlsx", "Prepaid | Amortization"),
        ("Billing_contacts.xlsx", "Name | Email"),
    ],
)
def test_a_close_workbook_is_not_filed_by_half_its_name(name, text):
    filed = classify_document(filename=name, extracted_text=text, has_text=True).document_type
    assert filed in {DocumentType.SPREADSHEET, DocumentType.WORKPAPER}


def test_a_payroll_register_is_still_payroll():
    for name, text in [("Register_1215.pdf", "Pay date 12/15/2026 Gross pay 41,200.00 Net pay 30,100.00"), ("Payroll_Register.xlsx", "Employee | Hours"), ("pay-register.pdf", "")]:
        assert classify_document(filename=name, extracted_text=text, has_text=bool(text)).document_type == DocumentType.PAYROLL, name


# Statements --------------------------------------------------------------------------------------------------------------------


def test_a_vendors_statement_is_checked_against_ap(drop):
    paper = pdf("STATEMENT OF ACCOUNT", "Pioneer Fasteners", "Invoice PF-101  due October 31, 2026  $4,200.00  past due", "Invoice PF-102  due January 15, 2027  $14,050.00", "Total balance due $18,250.00")
    drop("Invoice PF-101", "Invoice PF-101 for $4,200.00 is due October 31, 2026.", sender="Pioneer <ar@pioneer.com>")
    email = drop(
        "Statement of account - December 2026", "Your December statement is attached. Total balance due is $18,250.00, of which $4,200.00 is past due.",
        sender="Pioneer <ar@pioneer.com>", files=[("Statement_Dec2026.pdf", paper)],
    )
    assert email.category == DocumentType.VENDOR_STATEMENT
    assert "duplicate_invoice" not in email.flags and email.extracted.due_dates == []
    assert email.importance != Importance.CRITICAL and str(email.folder) != "reference"
    assert tasks(email) == ["Check: Statement of account - December 2026"] or any(title.startswith("Check vendor statement") for title in tasks(email)), tasks(email)


def test_a_vendors_statement_with_no_file_is_one_too(drop):
    email = drop("Your account statement", "Your account statement as of 12/15/2026: balance due $14,050.00, of which $4,200.00 is past due. Please remit.")
    assert email.category == DocumentType.VENDOR_STATEMENT


def test_an_invoice_after_its_statement_is_no_duplicate_of_it(drop):
    drop("Statement of account", "Statement of account. Open invoice PF-101 for $4,200.00 is past due.", sender="Pioneer <ar@pioneer.com>")
    assert "duplicate_invoice" not in drop("Invoice PF-101", "Invoice PF-101 for $4,200.00 is due January 31, 2027.", sender="Pioneer <ar@pioneer.com>").flags


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("Statement_Nov.pdf", "Statement period 11/01 - 11/30. Beginning balance 41,000.00. Ending balance 38,250.00"),
        ("ChaseStmt_Sep.pdf", "Business checking. Overdraft fee past due"),
        ("bank-stmt-1130.pdf", "Summary"),
    ],
)
def test_a_banks_statement_is_still_the_banks(name, text):
    assert classify_document(filename=name, extracted_text=text, has_text=True).document_type == DocumentType.BANK_STATEMENT


def test_a_phone_bill_with_a_statement_date_is_a_bill():
    text = "Statement date 12/05/2026\nAccount 4471\nInvoice number 8821004\nAmount due $318.22\nDue date 01/04/2027\nPast due amounts are charged 1%"
    assert classify_document(filename="bill_dec.pdf", extracted_text=text, has_text=True).document_type == DocumentType.AP_INVOICE


# Invoices in other languages -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("subject", "body", "number", "due", "shown"),
    [
        ("Rechnung 2026-1187", "Anbei erhalten Sie unsere Rechnung 2026-1187 über 1.234,56 €. Bitte überweisen Sie den Betrag bis zum 14.01.2027.", "2026-1187", "2027-01-14", "€1,234.56"),
        ("Facture n° 2026-0412", "Bonjour, veuillez trouver la facture n° 2026-0412 : total 845,50 €, à régler avant le 5 janvier 2027.", "2026-0412", "2027-01-05", "€845.50"),
        ("Factura F-20931", "Adjunto la factura F-20931 por un total de $18,400.00 MXN con vencimiento el 15 de enero de 2027.", "F-20931", "2027-01-15", "MX$18,400.00"),
    ],
)
def test_an_invoice_in_german_french_or_spanish_is_read(drop, subject, body, number, due, shown):
    email = drop(subject, body)
    assert email.category == DocumentType.AP_INVOICE
    assert (email.extracted.primary_invoice, email.extracted.primary_due, email.extracted.primary_amount_text) == (number, due, shown)


# Files that can't be read yet, or at all ---------------------------------------------------------------------------------------------


def _old(path, seconds: int = 3600):
    then = time.time() - seconds
    os.utime(path, (then, then))


def test_an_empty_message_is_reported_not_filed(store, settings):
    settings.ensure_data_dir()
    for name, data in [("Year-end invoice.eml", b""), ("blank.eml", b"\r\n\r\n  \r\n"), ("scan.pdf", b"")]:
        path = settings.inbox_incoming / name
        path.write_bytes(data)
        _old(path)
    (settings.inbox_incoming / "no text.eml").write_bytes(b"From: a@b.com\r\nSubject: No text\r\nMessage-ID: <n@b.com>\r\n\r\n")
    report: dict = {}
    records = ingest_folder(store, settings, report=report)
    assert [record.subject for record in records] == ["No text"], "a message with a subject and no text is still one"
    assert sorted(row["file"] for row in report["failed"]) == ["Year-end invoice.eml", "blank.eml", "scan.pdf"]
    assert all("empty" in row["error"] for row in report["failed"])
    assert (settings.inbox_failed / "Year-end invoice.eml.why.txt").exists()


def test_a_file_made_just_now_with_nothing_in_it_yet_waits(store, settings):
    settings.ensure_data_dir()
    path = settings.inbox_incoming / "Invoice 9.eml"
    path.write_bytes(b"")
    report: dict = {}
    assert ingest_folder(store, settings, report=report) == []
    assert report["waiting"] == ["Invoice 9.eml"] and report["failed"] == [] and path.exists()
    assert "Invoice 9.eml is still being copied or open in another program" in report["left"]


def test_files_waiting_for_their_message_are_said(store, settings):
    settings.ensure_data_dir()
    folder = settings.inbox_attachments / "Invoice KD-1 from Kay"
    folder.mkdir()
    (folder / "KD-1.pdf").write_bytes(b"%PDF-1.4 invoice")
    result = run_overnight(store, settings, now=NOW)
    assert result["files_left"].startswith("KD-1.pdf is waiting for its message: name its folder exactly like the message")
    assert result["files_left"] in (settings.overnight_dir / f"{result['date']}.md").read_text(encoding="utf-8")


def test_a_run_with_nothing_left_says_nothing_of_it(store, settings):
    assert run_overnight(store, settings, now=NOW)["files_left"] == ""


def test_a_vendor_statements_task_has_no_due_date():
    fields = read("Statement of account. Invoice PF-101 due October 31, 2026 $4,200.00 past due")
    made = extract_actions(
        email_id="x", subject="December statement", body="", category=DocumentType.VENDOR_STATEMENT, importance=Importance.LOW,
        fields=fields, flags=[], as_of=AS_OF, now=NOW, sender="ar@pioneer.com",
    )
    statement = next(item for item in made if item.source == "vendor_statement")
    assert statement.due_date is None and statement.priority == Importance.MEDIUM


# ---------- "Please process." is no task of its own ----------

BILL = "Invoice INV-7781 for October. Amount due $1,980.00, due January 8, 2027."


@pytest.mark.parametrize(
    "ask",
    ["Please process.", "Please process payment.", "Kindly process the attached invoice.", "Please pay this invoice at your earliest convenience.",
     "Can you please process it for payment?", "Please review and pay."],
)
def test_a_bare_please_process_adds_no_second_task(drop, ask):
    """The bill had "Code and enter invoice INV-7781 ($1,980.00)", and a task that said "Please process."."""
    # (An ask that speaks of an attachment, with none there, has the task to ask for it, as before.)
    titles = [action.title for action in drop("Invoice INV-7781", f"{BILL} {ask}").actions if action.source != "missing_attachment"]
    assert titles == ["Code and enter invoice INV-7781 ($1,980.00)"]


@pytest.mark.parametrize(
    "ask",
    ["Please code it to 6100.", "Please pay the Dayton entity's share only.", "Please pay half now.", "Please process this after January 1.",
     "Please approve the attached invoice."],
)
def test_an_ask_that_says_more_stays_a_task(drop, ask):
    # (An ask that speaks of an attachment, with none there, has the task to ask for it, as before.)
    titles = [action.title for action in drop("Invoice INV-7781", f"{BILL} {ask}").actions if action.source != "missing_attachment"]
    assert len(titles) == 2 and ask in titles


@pytest.mark.parametrize("ask, due", [("Please process by December 22.", "2026-12-22"), ("Please process by January 20.", "2027-01-08")])
def test_a_day_to_process_a_bill_by_is_the_day_of_its_one_task(drop, ask, due):
    """The sooner of the day asked for and the day the bill is due."""
    actions = [action for action in drop("Invoice INV-7781", f"{BILL} {ask}").actions if action.source != "missing_attachment"]
    assert [(action.title, action.due_date) for action in actions] == [("Code and enter invoice INV-7781 ($1,980.00)", due)]


def test_a_day_asked_for_beside_several_bills_stays_a_task():
    """It was on none of them: the ask doesn't say which one it is for."""
    fields = read("Invoice A-1")
    bills = [Invoice(key=n, file=None, fields=fields, text="", number=n, amount=100.0, due="2027-01-08") for n in ("A-1", "A-2")]
    made = extract_actions(
        email_id="x", subject="Two invoices", body="Two invoices. Please process by December 22.", category=DocumentType.AP_INVOICE,
        importance=Importance.HIGH, fields=fields, flags=[], as_of=AS_OF, bills=bills, now=NOW, sender="ar@pioneer.com",
    )
    assert [a.due_date for a in made if a.source == "invoice"] == ["2027-01-08"] * 2
    assert [(a.title, a.due_date) for a in made if a.source == "body"] == [("Please process by December 22.", "2026-12-22")]


def test_please_process_is_a_task_where_nothing_else_says_what_to_do(drop):
    email = drop("Vendor set-up form", "Hi Dana,\n\nThe vendor set-up form for Lakeside is done. Please process.\n\nThanks", sender="Maya Chen <maya@harborpointgroup.com>")
    assert any("Please process" in action.title for action in email.actions)


def test_a_date_in_a_tasks_note_is_written_as_people_write_it(drop):
    email = drop("Invoice INV-7781", BILL)
    assert "Due Jan 8, 2027." in email.actions[0].detail and "due Jan 8, 2027" in email.summary
