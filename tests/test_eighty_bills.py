"""Eighty made-up vendor bills of all trades, as an accountant gets them: words only, PDF, Excel and Word files,
deposits, credits, part payments, discounts, late fees and statements. The sum owed is worked out by hand beside each."""

from __future__ import annotations

import io
from datetime import datetime, timezone
from email.message import EmailMessage

import pytest
from openpyxl import Workbook

from controller_inbox.bills import board
from controller_inbox.demo import make_pdf
from controller_inbox.folder_mail import ingest_folder

NOW = datetime(2026, 12, 22, 14, 0, tzinfo=timezone.utc)
HI = "Hi Dana,\n\n"


def pdf(*lines):
    return ("pdf", [list(lines)])


def xlsx(*rows):
    return ("xlsx", list(rows))


def docx(paragraphs, rows=()):
    return ("docx", (paragraphs, rows))


def head(vendor, number, date="December 14, 2026"):
    return [vendor, "INVOICE", f"Invoice number: {number}", f"Invoice date: {date}", "Bill to: Harbor Point Group"]


# (vendor, subject, body, [files], owed)  -- owed is the hand sum, as money still to be paid on this mail
CASES = [
    # words only
    ("Alder Plumbing", "Invoice 4411", HI + "Invoice 4411 for the leak repair on Dec 9.\nAmount due: $486.00\nDue date: December 30, 2026\n\nThanks,\nRon", [], 486.00),
    ("Birch Electric", "Bill for panel work", HI + "We finished the panel upgrade yesterday. The total comes to $2,315.50, payable within 15 days.\n\nThanks", [], 2315.50),
    ("Cobalt Window Cleaning", "December window cleaning", HI + "Windows done on the 11th. That's $175 for December. Please pay by the 31st.\n\nSam", [], 175.00),
    ("Delta Courier", "Invoice DC-2210", HI + "Invoice DC-2210\nDeliveries: $312.00\nFuel surcharge: $18.72\nTotal due: $330.72\nTerms: Net 30", [], 330.72),
    ("Elm Catering", "Holiday lunch balance", HI + "Thank you for having us. Lunch total was $1,840.00. You paid a $500.00 deposit on Dec 1, so the balance due is $1,340.00, due December 28.", [], 1340.00),
    ("Fjord IT Support", "Invoice 0098 - monthly support", HI + "Invoice 0098\nManaged support, December: $950.00\nPlease remit $950.00 by January 5, 2027.", [], 950.00),
    ("Granite Snow Removal", "Snow plowing invoice", HI + "Two plows (Dec 5 and Dec 12) at $220 each. Amount owed: $440.00. Due on receipt.", [], 440.00),
    ("Harbor Uniforms", "Invoice HU-771", HI + "Invoice HU-771 total $618.40. We applied your credit of $58.40 from the return. Balance due: $560.00 by Jan 8, 2027.", [], 560.00),
    ("Iris Florist", "Your December flowers", HI + "Arrangements for the lobby this month: $128.00. Kindly send payment by December 29.\n\nIris", [], 128.00),
    ("Juniper Accounting Temps", "Invoice 5530 - temp hours", HI + "Invoice 5530\n32 hours x $41.00 = $1,312.00\nAmount due: $1,312.00\nDue: 01/04/2027", [], 1312.00),
    ("Kestrel Pest Control", "Past due: invoice KP-88", HI + "Invoice KP-88 for $95.00 is past due. A late fee of $15.00 has been added. Total now due: $110.00. Please pay today.", [], 110.00),
    ("Larch Painting", "Final payment - office repaint", HI + "The repaint is complete. Contract $6,400.00, less $3,200.00 paid at start. Remaining balance of $3,200.00 is now due.", [], 3200.00),
    ("Maple Water Delivery", "Invoice 12-0456", HI + "Invoice 12-0456\n8 bottles: $72.00\nCooler rental: $12.00\nTotal: $84.00\nPayment due January 10, 2027", [], 84.00),
    ("Nimbus Cloud Hosting", "Your invoice NH-2026-12", HI + "Your December hosting invoice NH-2026-12 is $429.99. It is due December 31, 2026.", [], 429.99),
    ("Oakline Legal", "Invoice 3021 for November services", HI + "Please find our fees for November: $4,750.00, plus disbursements of $86.25. Total due $4,836.25, payable within 30 days.\nInvoice 3021", [], 4836.25),
    ("Pine Landscaping", "Grounds maintenance - December", HI + "December grounds maintenance is $650. Invoice number PL-1204. Please pay by 1/15/2027.", [], 650.00),
    ("Quartz Signs", "Deposit invoice for new signage", HI + "To begin fabrication we need the 50% deposit: $1,125.00 of the $2,250.00 quote. Invoice QS-19. Due December 24.", [], 1125.00),
    ("Redwood Moving", "Invoice RM-640", HI + "Invoice RM-640\nMove labor $1,200.00\nTruck $300.00\nDiscount -$150.00\nAmount due $1,350.00\nDue December 30, 2026", [], 1350.00),
    ("Sable Security", "Guard services invoice", HI + "Invoice SS-9001 for guard services Dec 1-15: $3,080.00. Payment terms net 10.", [], 3080.00),
    ("Tamarack Fuel", "Invoice 778812", HI + "Invoice 778812: 412 gallons heating oil, $1,441.59. 2% off if paid within 10 days, otherwise the full amount is due in 30 days.", [], 1441.59),
    # PDF
    ("Umber HVAC", "Invoice UH-1001", HI + "Attached is our invoice.", [pdf(*head("Umber HVAC", "UH-1001"), ["Description", "Amount"], ["Furnace tune-up", "$189.00"], ["Filter", "$24.00"], ["Total due", "$213.00"], "Due date: January 13, 2027")], 213.00),
    ("Verdant Office Supply", "Your invoice VO-55012", "Invoice attached.", [pdf(*head("Verdant Office Supply", "VO-55012"), ["Item", "Qty", "Amount"], ["Copy paper", "10", "$459.90"], ["Toner", "2", "$178.00"], ["Subtotal", "", "$637.90"], ["Sales tax", "", "$41.46"], ["Total", "", "$679.36"], "Terms: Net 30")], 679.36),
    ("Willow Print Shop", "Brochure job 2231", HI + "See attached for the brochure run.", [pdf(*head("Willow Print Shop", "WP-2231"), ["Brochures 5,000", "$2,140.00"], ["Total", "$2,140.00"], ["Deposit received", "-$700.00"], ["Balance due", "$1,440.00"], "Due date: December 31, 2026")], 1440.00),
    ("Xenon Lighting", "Invoice XL-309", "Please see attached invoice.", [pdf(*head("Xenon Lighting", "XL-309"), ["LED fixtures", "$3,600.00"], ["Credit memo CM-12 applied", "($250.00)"], ["Amount due", "$3,350.00"], "Due date: January 8, 2027")], 3350.00),
    ("Yarrow Roofing", "Roof repair invoice", "Invoice attached. Thank you.", [pdf(*head("Yarrow Roofing", "YR-87"), ["Roof repair", "$5,800.00"], ["Invoice total", "$5,800.00"], ["Paid to date", "$2,000.00"], ["Amount now due", "$3,800.00"], "Due date: December 29, 2026")], 3800.00),
    ("Zephyr Freight", "Freight bill ZF-44120", "Freight bill attached.", [pdf("Zephyr Freight", "FREIGHT BILL", "Pro number: ZF-44120", "Date: December 10, 2026", ["Line haul", "$842.00"], ["Fuel surcharge", "$151.56"], ["Liftgate", "$65.00"], ["TOTAL CHARGES", "$1,058.56"], "Payment due within 15 days")], 1058.56),
    ("Amber Janitorial", "December cleaning invoice", "Attached.", [pdf(*head("Amber Janitorial", "AJ-1215"), ["Nightly cleaning, December", "$1,975.00"], ["Previous balance", "$0.00"], ["Total amount due", "$1,975.00"], "Due: January 1, 2027")], 1975.00),
    ("Basalt Concrete", "Invoice BC-7702", "Our invoice is attached.", [pdf(*head("Basalt Concrete", "BC-7702"), ["Concrete pour", "$12,400.00"], ["Retainage 10%", "-$1,240.00"], ["Current payment due", "$11,160.00"], "Due date: January 14, 2027")], 11160.00),
    ("Cedar Dental Lab", "Lab statement and invoice", "Invoice attached.", [pdf(*head("Cedar Dental Lab", "CD-4420"), ["Crowns (3)", "$720.00"], ["Total", "$720.00"], "Terms: 2% 10, Net 30")], 720.00),
    ("Dune Equipment Rental", "Rental invoice R-30981", "See attachment.", [pdf(*head("Dune Equipment Rental", "R-30981"), ["Scissor lift, 1 week", "$615.00"], ["Damage waiver", "$73.80"], ["Delivery", "$120.00"], ["Tax", "$50.54"], ["Invoice Total", "$859.34"], "Due upon receipt")], 859.34),
    ("Ember Kitchen Services", "Invoice EK-61", "Attached is the hood cleaning invoice.", [pdf(*head("Ember Kitchen Services", "EK-61"), ["Hood cleaning", "$540.00"], ["Late fee", "$0.00"], ["Total due", "$540.00"], "A late fee of $27.00 applies after January 4, 2027.", "Due date: January 4, 2027")], 540.00),
    ("Flint Telecom", "Your Flint Telecom bill", "Your bill is attached.", [pdf("Flint Telecom", "Account number: 88-1200", "Bill date: December 8, 2026", ["Previous balance", "$312.45"], ["Payments received - thank you", "-$312.45"], ["Current charges", "$318.90"], ["Total amount due", "$318.90"], "Due date: December 28, 2026")], 318.90),
    ("Gable Carpentry", "Invoice for reception desk", "Invoice attached, thanks.", [pdf(*head("Gable Carpentry", "GC-14"), ["Reception desk", "$4,200.00"], ["Less deposit paid 11/02/2026", "$1,400.00"], ["Balance due", "$2,800.00"], "Due date: January 6, 2027")], 2800.00),
    ("Hollis Medical Supply", "Invoice HM-99120", "Invoice attached.", [pdf(*head("Hollis Medical Supply", "HM-99120"), ["Gloves", "$230.00"], ["First aid kits", "$185.00"], ["Shipping", "$19.95"], ["Total", "$434.95"], ["Amount paid", "$0.00"], ["Balance due", "$434.95"], "Due date: January 12, 2027")], 434.95),
    ("Indigo Marketing", "Retainer invoice January", "Attached is January's retainer.", [pdf(*head("Indigo Marketing", "IM-2027-01"), ["Monthly retainer", "$5,000.00"], ["Total due", "$5,000.00"], "Due date: January 1, 2027")], 5000.00),
    ("Jasper Auto Repair", "Van repair invoice", "Invoice for the van.", [pdf(*head("Jasper Auto Repair", "JA-5021"), ["Parts", "$412.18"], ["Labor", "$360.00"], ["Shop supplies", "$22.50"], ["Grand Total", "$794.68"], "Payment due on receipt")], 794.68),
    ("Kite Software", "Invoice INV-2026-881", "Attached.", [pdf(*head("Kite Software", "INV-2026-881"), ["Annual licence, 25 seats", "USD 7,500.00"], ["Loyalty discount", "USD -750.00"], ["Total due", "USD 6,750.00"], "Due date: January 15, 2027")], 6750.00),
    ("Linden Staffing", "Weekly invoice LS-5102", "This week's invoice is attached.", [pdf(*head("Linden Staffing", "LS-5102"), ["Employee", "Hours", "Amount"], ["M. Ortiz", "40", "$1,120.00"], ["J. Park", "36", "$1,008.00"], ["Total", "76", "$2,128.00"], "Terms: Net 15")], 2128.00),
    ("Mesa Waste Services", "Invoice 0012-887", "Your invoice is attached.", [pdf(*head("Mesa Waste Services", "0012-887"), ["Dumpster service", "$286.00"], ["Environmental fee", "$14.30"], ["Past due balance", "$286.00"], ["Total amount due", "$586.30"], "Due date: December 27, 2026")], 586.30),
    ("Nova Elevator", "Maintenance invoice NE-702", "Attached.", [pdf(*head("Nova Elevator", "NE-702"), ["Quarterly maintenance", "$1,350.00"], ["Net amount", "$1,350.00"], ["Tax", "$0.00"], ["Pay this amount", "$1,350.00"], "Due date: January 9, 2027")], 1350.00),
    ("Onyx Glass", "Invoice OG-3308", "Invoice attached for the broken pane.", [pdf(*head("Onyx Glass", "OG-3308"), ["Replace pane", "$890.00"], ["Invoice total", "$890.00"], ["Deposit", "$445.00"], ["Please pay", "$445.00"], "Due date: December 30, 2026")], 445.00),
    ("Poplar Consulting", "PC-118 consulting fees", "Attached invoice.", [pdf(*head("Poplar Consulting", "PC-118"), ["Professional services", "$8,250.00"], ["Travel expenses", "$614.32"], ["Total this invoice", "$8,864.32"], "Payment terms: Net 45")], 8864.32),
    # Excel
    ("Quill Translation", "Invoice QT-208", "Invoice attached as a spreadsheet.", [xlsx(["Quill Translation"], ["INVOICE QT-208"], ["Date", "2026-12-11"], ["Description", "Amount"], ["Contract translation", 640], ["Certification", 75], ["Total due", 715], ["Due date", "2027-01-10"])], 715.00),
    ("Raven Catering Supply", "December invoice", "Attached.", [xlsx(["Raven Catering Supply"], ["Invoice number", "RC-5590"], ["Item", "Qty", "Price", "Amount"], ["Cups", 20, 14.5, 290], ["Napkins", 10, 8.25, 82.5], ["Total", None, None, 372.5], ["Terms", "Net 30"])], 372.50),
    ("Sage Bookkeeping", "Invoice SB-12", "Please see the attached invoice.", [xlsx(["Sage Bookkeeping - Invoice SB-12"], ["Hours", 14], ["Rate", 85], ["Subtotal", 1190], ["Retainer credit", -500], ["Balance due", 690], ["Due", "December 31, 2026"])], 690.00),
    ("Teal Drywall", "Invoice TD-77", "Invoice attached.", [xlsx(["Teal Drywall"], ["Invoice", "TD-77"], ["Drywall and tape", 3150], ["Total", 3150], ["Paid", 1000], ["Balance", 2150], ["Due date", "2027-01-05"])], 2150.00),
    ("Ursa Trucking", "Hauling invoice UT-4009", "Attached.", [xlsx(["Ursa Trucking"], ["Invoice UT-4009"], ["Date", "Load", "Charge"], ["12/01", "Gravel", 410], ["12/03", "Gravel", 410], ["12/08", "Sand", 385], ["", "Amount Due", 1205])], 1205.00),
    ("Vale Photography", "Invoice VP-31 event photos", "Invoice attached.", [xlsx(["Vale Photography"], ["Invoice VP-31"], ["Event coverage", "$1,500.00"], ["Booking deposit received", "-$300.00"], ["Amount due", "$1,200.00"], ["Due date", "Jan 3, 2027"])], 1200.00),
    ("Wren Music Licensing", "Licence fee invoice", "Attached.", [xlsx(["Wren Music Licensing"], ["Invoice No.", "WM-2027"], ["Annual licence fee", 468], ["Invoice total", 468], ["Pay by", "2027-01-31"])], 468.00),
    ("Yew Welding", "Invoice YW-5", "See attached.", [xlsx(["Yew Welding", "", ""], ["Invoice YW-5", "", ""], ["Labor", "6 hr", 570], ["Materials", "", 212.4], ["Subtotal", "", 782.4], ["Tax", "", 50.86], ["TOTAL", "", 833.26])], 833.26),
    ("Zinc Data Recovery", "Invoice ZD-900", "Invoice attached.", [xlsx(["Zinc Data Recovery"], ["INVOICE ZD-900"], ["Service", "Fee"], ["Drive recovery", 1100], ["Rush fee", 200], ["Courtesy discount", -130], ["Total Due", 1170], ["Due date", "2026-12-30"])], 1170.00),
    ("Acorn Daycare Services", "December childcare invoice", "Attached.", [xlsx(["Acorn Daycare Services"], ["Invoice AD-1212"], ["Child care stipend program", 2400], ["Late pickup fees", 45], ["Total due", 2445], ["Due", "2027-01-02"])], 2445.00),
    # Word
    ("Brook Interiors", "Invoice BI-20 design fees", "Invoice attached.", [docx(["Brook Interiors", "Invoice BI-20", "December 12, 2026", "Design consultation and drawings", "Amount due: $2,600.00", "Due date: January 11, 2027"])], 2600.00),
    ("Clover Tutoring", "Training invoice CT-8", "Attached.", [docx(["Clover Tutoring", "Invoice number CT-8"], [["Description", "Amount"], ["Excel training, 2 sessions", "$700.00"], ["Materials", "$45.00"], ["Total", "$745.00"]])], 745.00),
    ("Dover Locksmith", "Locksmith invoice", "Invoice attached.", [docx(["Dover Locksmith", "INVOICE DL-455", "Rekey 6 doors: $330.00", "Service call: $85.00", "Total due: $415.00", "Due on receipt"])], 415.00),
    ("Easton Architects", "Invoice EA-2026-14", "Please find attached our invoice.", [docx(["Easton Architects", "Invoice EA-2026-14", "Phase 2 drawings"], [["Fee for phase", "$18,000.00"], ["Previously billed", "$9,000.00"], ["This invoice", "$9,000.00"]])], 9000.00),
    ("Fern Aquarium Care", "December service", "Attached invoice.", [docx(["Fern Aquarium Care", "Invoice FA-12", "Monthly tank service $90.00", "Fish replacement $22.00", "Balance due $112.00 by December 31, 2026"])], 112.00),
    ("Grove Acoustics", "Invoice GA-3", "Invoice attached.", [docx(["Grove Acoustics", "Invoice GA-3"], [["Acoustic panels", "$2,250.00"], ["Installation", "$600.00"], ["Deposit received", "($1,000.00)"], ["Balance due", "$1,850.00"]])], 1850.00),
    ("Heath Courier Lockers", "Invoice HC-71", "See attached.", [docx(["Heath Courier Lockers", "Invoice HC-71", "Locker lease Q1 2027: $960.00", "Please pay $960.00 by January 1, 2027."])], 960.00),
    ("Ivy Notary", "Notary fees", "Attached is my invoice.", [docx(["Ivy Notary", "Invoice IN-9", "Notarizations: 7 x $15.00 = $105.00", "Travel: $35.00", "Total: $140.00"])], 140.00),
    # statements sent with the invoice
    ("Jade Paper Co", "Invoice JP-501 and statement", HI + "Attached are invoice JP-501 and your statement.", [pdf(*head("Jade Paper Co", "JP-501"), ["Paper stock", "$820.00"], ["Total due", "$820.00"], "Due date: January 13, 2027"), pdf("Jade Paper Co", "STATEMENT OF ACCOUNT", "Statement date: December 15, 2026", ["Invoice", "Date", "Amount"], ["JP-477", "11/12/2026", "$410.00"], ["JP-501", "12/14/2026", "$820.00"], ["Balance due", "", "$1,230.00"])], 1230.00),
    ("Knoll Beverage", "Statement + invoice KB-33", HI + "Invoice KB-33 and the December statement are attached.", [pdf(*head("Knoll Beverage", "KB-33"), ["Coffee service", "$265.00"], ["Total", "$265.00"]), pdf("Knoll Beverage", "STATEMENT", "December 15, 2026", ["KB-33", "12/14/2026", "$265.00"], ["Total outstanding", "$265.00"])], 265.00),
    ("Lotus Linen", "Your invoice and monthly statement", "Attached.", [pdf(*head("Lotus Linen", "LL-808"), ["Linen rental", "$342.00"], ["Amount due", "$342.00"], "Due date: January 7, 2027"), xlsx(["Lotus Linen - Statement of Account"], ["Invoice", "Amount", "Open"], ["LL-790", 342, 0], ["LL-808", 342, 342], ["Balance", None, 342])], 342.00),
    ("Gorse Fire Protection", "Extinguisher service invoice", HI + "Attached is invoice GF-64.", [docx(["Gorse Fire Protection", "Invoice GF-64", "Annual extinguisher service: $228.00", "Late fees of 1.5% per month apply after 30 days.", "Total due: $228.00"])], 228.00),
    # several invoices, more money matters
    ("Moss Hardware", "Two invoices", HI + "Both invoices attached.", [pdf(*head("Moss Hardware", "MH-100"), ["Fasteners", "$142.10"], ["Total due", "$142.10"]), pdf(*head("Moss Hardware", "MH-101"), ["Power tools", "$389.00"], ["Total due", "$389.00"])], 531.10),
    ("Nettle Labs", "Invoices NL-1 and NL-2", HI + "Invoice NL-1: $250.00\nInvoice NL-2: $175.00\nTotal of both: $425.00, due Jan 5, 2027.", [], 425.00),
    ("Olive Grounds Coffee", "Invoice OG-44, part paid", HI + "We received your payment of $200.00 toward invoice OG-44 ($520.00). The remaining $320.00 is due December 31.", [], 320.00),
    ("Plum Event Rentals", "Balance on your rental", HI + "Your rental total is $2,975.00. Deposit paid: $975.00. Balance due: $2,000.00 before pickup on January 6, 2027.", [], 2000.00),
    ("Rowan Physio", "Invoice RP-6 workplace assessments", HI + "Invoice RP-6 attached.", [pdf(*head("Rowan Physio", "RP-6"), ["Assessments (8)", "$960.00"], ["Total", "$960.00"], ["Less early payment discount if paid by Dec 24", "$48.00"], ["Discounted total", "$912.00"], "Full amount due January 13, 2027")], 960.00),
    ("Spruce Network Cabling", "Invoice SN-250", "Attached.", [pdf(*head("Spruce Network Cabling", "SN-250"), ["Cabling, 24 drops", "$3,120.00"], ["Total", "$3,120.00"], ["Credit for unused cable", "-$180.00"], ["Deposit", "-$1,000.00"], ["Balance due", "$1,940.00"], "Due date: January 4, 2027")], 1940.00),
    ("Thistle Tax Advisors", "Fee note TT-19", HI + "Our fee note is attached.", [pdf("Thistle Tax Advisors", "FEE NOTE", "Fee note number: TT-19", "December 9, 2026", ["Year-end tax planning", "$3,400.00"], ["Total payable", "$3,400.00"], "Payable within 30 days")], 3400.00),
    ("Ulmus Pool Service", "Reminder: invoice UP-3", HI + "Friendly reminder that invoice UP-3 for $210.00 was due December 15. Please send payment.", [], 210.00),
    ("Violet Marketing Prints", "Invoice VM-90", HI + "Invoice VM-90 attached, $1,080.00 less your $80.00 credit = $1,000.00 due.", [pdf(*head("Violet Marketing Prints", "VM-90"), ["Banners", "$1,080.00"], ["Total", "$1,080.00"], ["Credit applied", "-$80.00"], ["Amount due", "$1,000.00"])], 1000.00),
    ("Walnut Storage", "Storage invoice January", HI + "Unit 14, January rent: $189.00. Autopay is not set up, so please pay by January 1.", [], 189.00),
    ("Ash Arbor Care", "Invoice AA-17", HI + "Tree removal is done. Our invoice for $1,650.00 is attached.", [pdf(*head("Ash Arbor Care", "AA-17"), ["Tree removal", "$1,650.00"], ["Total", "$1,650.00"])], 1650.00),
    ("Bay Scale Calibration", "Calibration invoice BS-410", "Attached.", [pdf(*head("Bay Scale Calibration", "BS-410"), ["Calibration of 3 scales", "$285.00"], ["Certificate fee", "$30.00"], ["Amount Payable", "$315.00"], "Due date: January 8, 2027")], 315.00),
    ("Coral Sanitation", "Invoice CS-55 - 1.5% finance charge", HI + "Invoice CS-55 is overdue. Original $400.00 plus finance charge $6.00. Please pay $406.00 now.", [], 406.00),
    ("Dell Ridge Internet", "Your bill is ready", "Your December bill is $129.95 and is due on December 28, 2026. Account 55-102.", [], 129.95),
    ("Ebony Furniture", "Invoice EF-702", "Attached is the invoice for the chairs.", [pdf(*head("Ebony Furniture", "EF-702"), ["Chairs (12)", "$2,988.00"], ["Freight", "$240.00"], ["Order total", "$3,228.00"], ["Prepaid by card", "$3,228.00"], ["Balance due", "$0.00"])], 0.00),
    ("Fir Cloud Backup", "Receipt for your payment", "We charged your card $49.00 on December 14, 2026 for invoice FC-12. Nothing further is due.", [], 0.00),
]
assert len(CASES) == 80


def _file(kind, data) -> bytes:
    if kind == "pdf":
        return make_pdf(data)
    out = io.BytesIO()
    if kind == "xlsx":
        book = Workbook()
        for row in data:
            book.active.append(row)
        book.save(out)
    else:
        from docx import Document

        paragraphs, rows = data
        doc = Document()
        for text in paragraphs:
            doc.add_paragraph(text)
        if rows:
            table = doc.add_table(rows=len(rows), cols=len(rows[0]))
            for r, row in enumerate(rows):
                for c, value in enumerate(row):
                    table.cell(r, c).text = value
        doc.save(out)
    return out.getvalue()


def address(vendor):
    return f"{vendor} <billing@{vendor.lower().replace(' ', '')}.example>"


def write(settings, store, patch):
    settings.ensure_data_dir()
    ids = {}
    # The database stays open for all eighty: opening and closing it for each took much of the time on Windows.
    with store.kept_open():
        for count, (vendor, subject, body, files, _owed) in enumerate(CASES):
            message = EmailMessage()
            message["From"], message["To"], message["Subject"] = address(vendor), "dana@harborpointgroup.com", subject
            message["Date"] = datetime(2026, 12, 15, 9, count % 60, count // 60, tzinfo=timezone.utc)
            message["Message-ID"] = f"<b{count}@test.example>"
            message.set_content(body)
            for n, (kind, data) in enumerate(files):
                message.add_attachment(_file(kind, data), maintype="application", subtype="octet-stream", filename=f"{vendor.split()[0].lower()}-{n + 1}.{kind}")
            (settings.inbox_incoming / f"b{count}.eml").write_bytes(message.as_bytes())
            records = ingest_folder(store, settings, now=NOW)
            assert len(records) == 1, vendor
            ids[vendor] = records[0].id
    return ids


@pytest.fixture(scope="module")
def mailbox(read_once):
    return read_once(write)


@pytest.fixture
def box(mailbox, copy_of, store, settings):
    read, ids = mailbox
    copy_of(read)
    return store, settings, ids


def listed(store, settings) -> dict[str, list[dict]]:
    """The rows of Bills to pay, by email."""
    rows: dict[str, list[dict]] = {}
    for group in board(store, settings, today=NOW.date())["groups"]:
        for bill in group["bills"]:
            rows.setdefault(bill["id"], []).append(bill)
    return rows


# Listed, but not at the sum owed: with no sum and a reason, or (a statement's older invoice) at this invoice's own.
NOT_THE_HAND_SUM = {"Jade Paper Co": [820.00]}


def test_every_bill_is_listed_at_the_sum_owed_and_nothing_paid_is(box):
    store, settings, ids = box
    rows = listed(store, settings)
    wrong = {}
    for vendor, _subject, _body, _files, owed in CASES:
        got = [bill["amount"] for bill in rows.get(ids[vendor], [])]
        if vendor in NOT_THE_HAND_SUM:
            right = got == NOT_THE_HAND_SUM[vendor]
        elif owed == 0:
            right = got == []
        else:
            right = bool(got) and None not in got and round(sum(got), 2) == owed
        if not right:
            wrong[vendor] = (owed, got)
    assert not wrong
