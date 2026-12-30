"""Bills that never say "invoice" with a number (plain_bills.py): someone outside says what the reader's company owes them.
And what looks like one and is none: made up, it could be paid."""

from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage

import pytest

from controller_inbox import plain_bills, services
from controller_inbox.bills import board
from controller_inbox.folder_mail import ingest_folder
from controller_inbox.models import DocumentType
from pdffactory import Text, build_pdf

SENT = datetime(2026, 9, 22, 13, 0, tzinfo=timezone.utc)
US = "pat@quarrybend.example"


def text_pdf(*lines: str) -> bytes:
    return build_pdf([[Text(50, 740 - 15 * n, line, size=10) for n, line in enumerate(lines) if line.strip()]])


def eml(subject, body, *, sender="Lou Varga <lou@vargatrades.example>", to=US, files=(), sent=SENT, n=0) -> bytes:
    message = EmailMessage()
    message["From"], message["To"], message["Subject"], message["Date"], message["Message-ID"] = sender, to, subject, sent, f"<{n}-{abs(hash(subject + body))}@test.example>"
    message.set_content(body)
    for name, text in files:
        message.add_attachment(text_pdf(*text.split("\n")), maintype="application", subtype="pdf", filename=name)
    return message.as_bytes()


def drop(store, settings, *mails, now=SENT + timedelta(hours=2)):
    settings.ensure_data_dir()
    out = []
    for n, data in enumerate(mails):
        (settings.inbox_incoming / f"{n}.eml").write_bytes(data)
        out += ingest_folder(store, settings, now=now)
    return [store.get_email(email.id) for email in out]


def rows(store, settings, today=date(2026, 9, 22)):
    return [bill for group in board(store, settings, today=today)["groups"] for bill in group["bills"]]


# subject, body, what is owed, the day to pay (or None: none is asked for)
BILLS = {
    "stump grinding": ("Stumps", "Hi Pat,\n\nGround out the four stumps by the loading dock and hauled the chips. $640. You can drop a check at the shop or mail it to PO Box 77.\n\nLou", 640, None),
    "septic": ("Tank pumped", "Pat - pumped the 1,500 gallon tank behind the office Thursday.\n\nPump out $385\nFilter $40\nTotal $425\n\nPlease make the check out to Varga Septic. Thanks!", 425, None),
    "crane": ("Lift on the 14th", "Crane with operator, 6 hrs at $290 = $1,740. Rigging $225. Comes to $1,965.00. I need payment by October 5.\n\nLou", 1965, "2026-10-05"),
    "rent": ("November rent", "Hello,\n\nRent for Bay 6 is $2,150.00 and CAM is $180.00, so the total of $2,330.00 is due October 1, 2026.\n\nHarrow Properties", 2330, "2026-10-01"),
    "pest": ("Quarterly spray", "We treated the warehouse today. Balance $118.00. Please remit within 30 days.\n\nVarga Pest", 118, "2026-10-22"),
    "insurance": ("Policy CP-20118: second installment", "Dear policyholder,\n\nYour second installment of $1,884.50 is due on October 12, 2026. Please mail payment with your policy number.\n\nTallgrass Mutual", 1884.5, "2026-10-12"),
    "dunning": ("Your account is past due", "Our records show a past due balance of $912.40 on your account. Please send payment today to avoid a hold.\n\nCredit dept, Orrin Supply", 912.4, None),
    "freight, and an offer under it": ("Freight charges", "Linehaul and fuel\nPlease pay this amount: $813.13\nTerms: 15 days\n\nRefer a friend and you both get $50 off.", 813.13, "2026-10-07"),
    "premium, said in the subject": ("Your premium is due", "Policy CP-2281\nMinimum due: $612.00\nDue date: October 12, 2026\n\nTallgrass Mutual", 612, "2026-10-12"),
    "freight": ("Freight charges, pro 55-20913", "Line haul 780.00\nFuel surcharge 117.00\nLiftgate 65.00\nTotal due 962.00\n\nRemit to: Orrin Freight, PO Box 9", 962, None),
    "column": ("Sept mowing", "Pat, here's what I have for you this month:\n\nMain office, 4 cuts      220.00\nYard, 4 cuts             160.00\nEdging                    45.00\n                         425.00\n\nCheck or Venmo is fine.\n\nLou", 425, None),
    "bare numbers": ("two loads", "gravel 12 ton       300\ndelivery             75\ntotal 375\n\ncan you mail me a check when you get a chance\n\nlou", 375, None),
    "balance after deposit": ("Awning is up", "The awning is installed. The job was $3,200, you put down $1,000, so the balance is $2,200. Please pay when convenient.\n\nLou", 2200, None),
    "interpreter": ("Interpreting, Sept 15", "Dear Pat,\n\nMy fee for the safety class was $330. I would appreciate payment by October 9.\n\nSincerely,\nInes Coto", 330, "2026-10-09"),
    "piano": ("Tuned", "The lobby piano is tuned, $165. Please send a check to 12 Elm.\n\nBea", 165, None),
    "dues": ("2027 dues", "Annual chamber dues for Quarrybend are $450.00. Please pay by October 31, 2026 to stay on the member list.", 450, "2026-10-31"),
    "alarm": ("Alarm monitoring", "Monitoring for October through December: $267.00. Payment is due October 1.\n\nVarga Alarm", 267, "2026-10-01"),
    "locksmith": ("Rekeyed 9 doors", "Morning. 9 cylinders at $22 each plus a $75 trip charge, $273 altogether. Could you get that paid this week?\n\nLou", 273, None),
    "translation": ("Handbook in Spanish", "The handbook is done, 8,200 words at $0.12. That comes to $984.00. Net 30 please.\n\nInes", 984, "2026-10-22"),
    "still owe": ("Paint job", "Hi Pat, thanks for the check last month. You still owe $750.00 on the fence. Can you send it this week?\n\nLou", 750, None),
    "short paid": ("Your check", "We got your check for $1,400.00 against the $1,650.00 for the lift rental. That leaves $250.00 open. Please add it to your next payment.\n\nOrrin Rentals", 250, None),
    "utility": ("New bill for account 4-1180", "Your new bill is ready.\n\nAmount due: $418.77\nDue date: October 14, 2026\n\nYou are not enrolled in AutoPay. Pay online or mail a check.\n\nQuarry County Water", 418.77, "2026-10-14"),
    "storage": ("Container on your lot", "The 40 ft container is $145 a month. September is now due, so $145.00 please. Mail a check or call with a card.\n\nLou", 145, None),
    "survey": ("Boundary survey complete", "Pat,\n\nCorners are set and flagged. Total for the survey is $2,875.00, payable on receipt.\n\nD. Orrin, PLS", 2875, None),
    "permit": ("Fire permit FP-118", "The fire permit for 90 Basin Rd is approved. Fees of $312.00 are due before we can release it. Checks payable to City of Tamsin.", 312, None),
    "catering": ("Lunch for the crew", "22 box lunches at $13.50 = $297.00. Tip was on the house! Please make the check payable to Bea's Kitchen.", 297, None),
    "ad": ("Program ad", "Your half page ad runs in the fall program. The charge is $200. Please mail a check by October 2.\n\nTamsin Boosters", 200, "2026-10-02"),
    "tow": ("Truck 11", "Towed truck 11 from Route 9 to your yard Sunday. Hookup 95, 31 miles 155. $250 even. Swing by and settle up or mail it.\n\nLou", 250, None),
    "hoa": ("Fall assessment, Lots 4 and 5", "The fall assessment is $375.00 per lot. Total for both lots: $750.00, due October 15, 2026.\n\nBasin Owners Association", 750, "2026-10-15"),
    "sharpening": ("blades", "12 blades sharpened. $96. No rush, put it with the next check.\n\nLou", 96, None),
    "drone": ("Aerials of the quarry", "Photos are in the folder I shared last week. $550.00 for the shoot. Payment within 15 days would be great.\n\nInes Coto", 550, "2026-10-07"),
    "third notice": ("THIRD NOTICE", "We still have not received payment for the August rental of the light towers. Amount owed: $1,320.00. Pay now to avoid collections.\n\nOrrin Rentals", 1320, None),
    "retainage": ("Retainage, Basin Rd", "All punch list work is signed off. The retainage of $4,410.00 is now due. Please remit to the address below.\n\nVarga Drywall", 4410, None),
    "membership": ("Gym block", "Hello Pat, 10 staff passes, $390 total. Please pay by card or check before October 1.", 390, "2026-10-01"),
    "tires": ("Loader tire", "Fixed the flat on the loader. Service call $120, patch $35, total $155. I'd like to have it by the 30th.\n\nLou", 155, "2026-09-30"),
    "lab": ("Soil tests", "Results went out this morning. 5 samples @ $85.00, total $425.00. Terms: 30 days.\n\nTamsin Lab", 425, "2026-10-22"),
    "cleaning": ("Windows", "Did all the front windows inside and out. $310 for the lot. Make it out to Bea Moss.\n\nBea", 310, None),
    "legal": ("Statement for professional services", "Dear Ms. Moss:\n\nFor services rendered through August 31 the balance due is $1,725.00. Kindly remit at your earliest convenience.\n\nCoto & Lind LLP", 1725, None),
    "plow": ("Snow plan, first payment", "Pat, the season is $2,700 in three payments. The first payment of $900 is due October 15.\n\nLou", 900, "2026-10-15"),
    "propane": ("Delivery 9/21", "Delivered 210 gal @ $2.40\nTank rent $15.00\nTotal this delivery $519.00\n\nPlease pay by 10/06/26.", 519, "2026-10-06"),
    "consultant": ("August hours", "Hi Pat, August was 14 hours at $95, so $1,330 in total. Usual terms, net 15.\n\nInes", 1330, "2026-10-07"),
    "parking": ("Balance due: lot permits", "Balance due for the street closure permits: $88.00. Payment must be received by September 30, 2026.\n\nTamsin Public Works", 88, "2026-09-30"),
    "courier": ("Week of Sept 14", "Three runs to the port, $72.00 each, $216.00 total. Billed to your open account, terms 30 days.\n\nOrrin Courier", 216, "2026-10-22"),
    "no dollar sign": ("Elevator phone", "Fixed the phone in car 2. One hour 140, handset 62. 202 total, mail a check to our usual address.\n\nLou", 202, None),
    "lien": ("Final notice", "You owe $6,310.55 for materials delivered to Basin Rd in June. If it is not paid by October 2 we will file a lien.\n\nOrrin Supply", 6310.55, "2026-10-02"),
    "boosters": ("Banner for the season", "Thanks for being a sponsor again! The banner fee is $260. Please have checks in by October 1 so we can pay the printer.\n\nTamsin Boosters", 260, "2026-10-01"),
    "sign shop": ("Truck lettering", "Both trucks look sharp! We owe nothing more on it but you do :) $480.00 is due. Cash, check or card.\n\nBea", 480, None),
}


@pytest.mark.parametrize("name", BILLS)
def test_a_bill_in_plain_words_is_one_to_pay(store, settings, name):
    subject, body, amount, day = BILLS[name]
    (email,) = drop(store, settings, eml(subject, body))
    assert email.category == DocumentType.AP_INVOICE
    (bill,) = rows(store, settings)
    assert bill["amount"] == amount and bill["counted"]
    if day:
        assert bill["due"] == day
    (task,) = [item for item in email.actions if item.source == "invoice"]
    assert task.title.startswith("Code and enter the bill from Lou Varga: ") and task.title.endswith(f"({email.extracted.primary_amount_text})")
    assert email.folder == "important"


NO_BILLS = {
    "quote": ("Fence price", "Hi Pat, I can do the fence for $4,800. Good for 30 days. Let me know if you want to go ahead.\n\nLou"),
    "estimate": ("Estimate for the roof", "Total estimate: $12,400.00. Payment is due on completion.\n\nLou"),
    "would run": ("Concrete", "Another pour like that would run about $2,100. Payment due in 30 days as usual if you want it.\n\nLou"),
    "proposal": ("Proposal: camera system", "Our proposal comes to $6,950.00, half due at signing.\n\nLou"),
    "paid": ("Thank you", "We received your payment of $640.00. Your balance is $0.00.\n\nLou"),
    "receipt": ("Receipt for your payment", "Amount paid: $215.00\nDate: September 21, 2026\nThank you for your business."),
    "paid in full": ("Stumps", "Got the check, $640, we're paid in full. Thanks Pat!\n\nLou"),
    "autopay": ("Your bill is ready", "Amount due: $92.18. You're enrolled in autopay: we'll draft your bank account on October 3."),
    "direct debit": ("Phone bill", "Your bill is $188.20. It will be charged to your card ending 4410 on September 30. No action is needed."),
    "card charged": ("Renewed", "Your plan renewed. $49.00 was charged to your Visa. Total $49.00."),
    "refund": ("Refund on its way", "We're refunding $130.00 for the returned heater. Please allow 5 days for the payment."),
    "credit": ("Credit on your account", "You have a credit balance of $212.00 with us. We'll apply it to your next order."),
    "we owe you": ("Overpaid", "You overpaid us by $75.00, so we owe you $75.00. We'll mail a check Friday."),
    "customer pays": ("Payment on the way", "Hi Pat, our check for $3,150.00 goes out Friday. Payment for the August work.\n\nMoss Homes"),
    "customer asks what they owe": ("Balance?", "Hi Pat, how much do we owe you? I have $1,900.00 due on the 1st, is that right?\n\nMoss Homes"),
    "customer short": ("Your invoice 2201", "Your invoice 2201 says $800.00 but the PO is $700.00. Please correct it before we pay it.\n\nMoss Homes"),
    "remittance": ("Remittance advice", "Payment of $5,120.00 was issued to Quarrybend on September 21. Total $5,120.00."),
    "order": ("Order confirmation 7781", "Thank you for your order. Order total: $368.90. It ships Friday."),
    "shipped": ("On its way", "Your order has shipped. Total $77.10. Track it with the link above."),
    "invoice to come": ("Pump is in", "The pump is in, it came to $1,240. I'll send the bill next week. Payment due 30 days after that.\n\nLou"),
    "donation": ("Food bank drive", "Would you consider a donation of $500 again this year? Please mail a check to PO Box 5."),
    "sponsor": ("Golf outing", "Hole sponsorships are $250. Would you consider sponsoring one? Checks payable to Tamsin Boosters."),
    "price list": ("New prices", "Our price list changes October 1. Gravel goes from $22.00 to $24.00 a ton. Payment terms stay net 30."),
    "sales": ("Save this fall", "Get new tires from $129.00 each! Offer ends September 30. Buy now and pay later."),
    "budget": ("Budget", "The budget for the lobby is $15,000. The first draw is due in October.\n\nLou"),
    "do not pay": ("Hold off", "Please don't pay the $890.00 yet, we're still sorting out the hours.\n\nLou"),
    "ignore": ("Please disregard yesterday's bill", "Please disregard yesterday's bill for $410.00, it was meant for another customer. Payment is not due.\n\nLou"),
    "limit": ("Certificate", "The policy limit is $1,000,000. The certificate you asked for is due by Friday."),
    "deductible": ("Claim 8812", "Your deductible is $2,500.00. The adjuster will call before the 30th about the payment."),
    "tax": ("Sales tax return due", "Your return for August is due September 25, 2026. The return amount is $1,204.00. Log in to file."),
    "payroll": ("Payroll register", "Payroll for 9/18: total $48,210.00. Payroll taxes are due Wednesday."),
    "gift cards": ("Quick favor", "Can you buy gift cards for $500 today and send me the codes? I will pay you back."),
    "bank": ("Low balance alert", "Your checking balance is $812.40, which is under the limit you set."),
    "question": ("Fence", "Did the $750.00 for the gate get into the budget, or is that separate?\n\nLou"),
    "dispute": ("Dispute opened", "A customer has disputed a payment of $64.00. Evidence is due October 1."),
    "settled": ("Account closed", "This confirms nothing is due on your account. The last payment of $210.00 was applied."),
    "two sums": ("Fence and gate", "We talked about $900 for the fence and $400 for the gate. Please pay whichever one Dan signed for by Friday.\n\nLou"),
    "no sum": ("The trees", "Trees are down and hauled. You can mail the check to PO Box 77 like last time.\n\nLou"),
    "asks your approval": ("Extra work", "The footing needs another $1,150 of concrete. Okay to go ahead? Payment would be due with the rest.\n\nLou"),
    "lease offer": ("Bay 7", "Bay 7 is open. Rent would be $1,900.00 a month, due on the first, if you decide to take it.\n\nHarrow Properties"),
    "pro forma": ("Pro forma for the lift", "Pro forma attached for the customs form. Value $18,300.00. Payment terms net 30 once ordered."),
    "their own rent": ("Rent", "Hi, my rent check for $1,150 is late, I'll drop it off by Friday. Sorry!\n\nBea"),
    "their release": ("Lien release", "Please sign the release for $4,000.00 and mail it to PO Box 8.\n\nLou"),
    "a new fee": ("Fee increase", "Starting January our monthly fee will be $210.00. Payment stays due on the 1st.\n\nVarga Alarm"),
    "booked pay": ("Bid results", "Your bid of $88,000 was low. Bonds are due in 10 days.\n\nCounty of Tamsin"),
    "news": ("County news", "The county approved a $2,300,000 road bond. Property tax payments are due in December."),
    "colleague's receipts": ("Parts run", "My expense report for September is $86.40, receipts are in the folder. Please approve it by Friday.\n\nSam", "Sam Pell <sam@quarrybend.example>"),
    "colleague tells": ("Rent", "Heads up, the rent for the yard is $1,200 and due on the 1st.\n\nSam", "Sam Pell <sam@quarrybend.example>"),
}


@pytest.mark.parametrize("name", NO_BILLS)
def test_what_only_looks_like_a_bill_is_none(store, settings, name):
    subject, body, *sender = NO_BILLS[name]
    (email,) = drop(store, settings, eml(subject, body, sender=sender[0] if sender else "Lou Varga <lou@vargatrades.example>"))
    assert rows(store, settings) == [], email.category


@pytest.mark.parametrize("name", BILLS)
def test_the_sum_is_one_the_email_prints(name):
    subject, body, amount, _day = BILLS[name]
    assert plain_bills.in_mail(subject, body, colleague=False).amount == amount
    assert f"{amount:,.2f}".removesuffix(".00") in f"{subject}\n{body}"


# --- Its file -----------------------------------------------------------------------------------------------------------


PAPER = "VARGA HAULING\n12 Pit Road, Tamsin\n\nFor: Quarrybend\nWork: two loads of fill to Basin Rd\n\nTrucking  6 hrs @ $95.00   $570.00\nFill   30 ton @ $8.00   $240.00\nTOTAL   $810.00\n\n30 days"


@pytest.mark.parametrize("said", ["Bill's attached. Thanks!", "Here are the charges for your two loads last week.", "Please see the attached bill for the Basin Rd fill."])
def test_a_file_with_a_total_and_no_number_is_the_bill(store, settings, said):
    (email,) = drop(store, settings, eml("Basin Rd fill", said, files=[("fill basin rd.pdf", PAPER)]))
    (bill,) = rows(store, settings)
    assert (bill["amount"], bill["due"]) == (810, "2026-10-22")
    assert [item.title for item in email.actions if item.source == "invoice"] == ["Code and enter the bill from Lou Varga: Basin Rd fill ($810.00)"]


@pytest.mark.parametrize(
    "said, name, paper",
    [
        ("Here is the quote you asked for.", "fill.pdf", PAPER.replace("Work:", "QUOTE for:")),
        ("Attached is our estimate for the fill.", "estimate.pdf", PAPER),
        ("Paid receipt attached, thanks for the quick check.", "receipt.pdf", PAPER.replace("30 days", "PAID 9/20/2026")),
        ("Your delivery is on the truck.", "packing slip 118.pdf", "PACKING SLIP\n30 ton fill\nTotal 30"),
        ("Purchase order attached.", "PO 7781.pdf", "PURCHASE ORDER 7781\nVendor: Varga Hauling\nTotal $810.00\nTerms: 30 days"),
        ("Photos and the inspection report from Basin Rd.", "report.pdf", "INSPECTION REPORT\nEstimated repair total $810.00"),
    ],
)
def test_other_papers_with_a_total_are_no_bill(store, settings, said, name, paper):
    drop(store, settings, eml("Basin Rd", said, files=[(name, paper)]))
    assert rows(store, settings) == []


def test_a_paper_beside_the_invoice_is_no_second_bill(store, settings):
    invoice = "VARGA HAULING\nInvoice 4471\nDate: 09/21/2026\nTotal due   $810.00\nDue 10/21/2026"
    drop(store, settings, eml("Basin Rd fill", "Bill's attached with the day sheet. Please pay by October 21.", files=[("4471.pdf", invoice), ("day sheet.pdf", PAPER.replace("810.00", "1,410.00"))]))
    assert [(bill["invoice"], bill["amount"]) for bill in rows(store, settings)] == [("4471", 810)]


def test_a_statement_with_one_open_item_is_to_pay_and_one_with_several_is_a_statement(store, settings):
    head = "ORRIN SUPPLY\nSTATEMENT 09/21/2026\nCustomer: Quarrybend\n\nDate      Ref        Amount\n"
    one = f"{head}07/02/2026  S-881   310.00\n07/30/2026  Payment check 5510   -310.00\n08/11/2026  S-902   644.10\n\nBalance due 644.10"
    two = f"{head}08/11/2026  S-902   644.10\n08/19/2026  S-917   120.00\n\nBalance due 764.10"
    first, second = drop(
        store, settings, eml("Statement", "Your statement is attached. Please remit the balance.", files=[("statement.pdf", one)]),
        eml("Statement", "Your statement is attached. Please remit the balance.", sender="AR <ar@tamsinlab.example>", files=[("statement.pdf", two)]))
    assert (first.category, second.category) == (DocumentType.AP_INVOICE, DocumentType.VENDOR_STATEMENT)
    assert [bill["amount"] for bill in rows(store, settings)] == [644.1]


def test_an_invoice_with_the_vendors_w9_behind_it_is_an_invoice(store, settings):
    paper = "ORRIN SUPPLY\nINVOICE 88120\n09/21/2026\nQuarrybend\nAnchors   $212.00\nTotal   $212.00\nDue 10/21/2026\n\nPage 2: Form W-9 (Rev. 2024)\nRequest for Taxpayer Identification Number"
    (email,) = drop(store, settings, eml("Invoice and a new W-9", "Invoice 88120 for the anchors is attached. Our W-9 is page 2. Please update our address to 9 Pit Road.", files=[("88120.pdf", paper)]))
    assert email.category == DocumentType.AP_INVOICE
    assert [bill["amount"] for bill in rows(store, settings)] == [212]


# --- Passed on by a colleague -------------------------------------------------------------------------------------------

UNDER = "\n\n---------- Forwarded message ---------\nFrom: Lou Varga <lou@vargatrades.example>\nDate: Mon, Sep 21, 2026 at 4:10 PM\nSubject: gutters\nTo: Sam Pell\n\nSam, gutters are up on Basin Rd. Labor 600, material 310. $910 total. Please get me a check by October 6.\n\nLou"
SAM = "Sam Pell <sam@quarrybend.example>"


def test_a_colleagues_forward_of_one_names_its_vendor(store, settings):
    (email,) = drop(store, settings, eml("Fwd: gutters", f"Pat, this came to me. Can you get it paid?\n\nSam{UNDER}", sender=SAM))
    (bill,) = rows(store, settings)
    assert (bill["vendor"], bill["amount"]) == ("Lou Varga", 910)
    assert email.actions[0].title == "Code and enter the bill from Lou Varga: Gutters ($910.00)"


@pytest.mark.parametrize("said", ["Already paid this one with the job card, just so you know.", "Don't pay this, he never finished the back side."])
def test_one_a_colleague_says_not_to_pay_is_none(store, settings, said):
    drop(store, settings, eml("Fwd: gutters", f"{said}\n\nSam{UNDER}", sender=SAM))
    assert rows(store, settings) == []


# --- What else it asks ----------------------------------------------------------------------------------------------------


def test_another_question_in_the_bill_keeps_its_task(store, settings):
    (email,) = drop(store, settings, eml("September cleaning", "September was 4 visits, $420 total. Please mail a check by October 1.\n\nAlso, should we come Wednesday or Friday the week of the holiday?\n\nBea"))
    assert [item.source for item in email.actions] == ["invoice", "reply"]


def test_only_asking_for_the_money_is_one_task(store, settings):
    (email,) = drop(store, settings, eml("Past due", "Your account shows a past due balance of $318.00. Please forward payment of $318.00 by September 30, 2026."))
    assert [item.source for item in email.actions] == ["invoice"]


# --- The same bill again ------------------------------------------------------------------------------------------------------

STUMPS = "Ground out the four stumps. $640 total. Please mail a check to PO Box 77.\n\nLou"
AGAIN = "Just a reminder that we haven't received payment for the stumps. $640 is still owed. Please mail a check.\n\nLou"


def counted(store, settings, today=date(2026, 10, 20)):
    return sorted((bill["counted"], bill["note"]) for bill in rows(store, settings, today))


def test_the_same_email_twice_and_a_reminder_are_counted_once(store, settings):
    drop(store, settings, eml("Stumps", STUMPS), eml("Stumps", STUMPS, n=1, sent=SENT + timedelta(hours=1)), eml("Stumps again", AGAIN, sent=SENT + timedelta(days=24)), now=SENT + timedelta(days=25))
    assert counted(store, settings) == [(False, "Another copy, counted once")] * 2 + [(True, "")]


def test_two_jobs_for_the_same_sum_both_count_and_say_so(store, settings):
    drop(store, settings, eml("Stumps", STUMPS), eml("Hedge", "Trimmed the hedge along Route 9. $640 total. Please mail a check.\n\nLou", sent=SENT + timedelta(hours=1)))
    assert [note for ok, note in counted(store, settings) if ok] == ["", "Same sender and amount as another bill: check it isn't the same one"]


def test_next_months_rent_is_a_bill_of_its_own(store, settings):
    drop(store, settings, *(eml("Rent", f"Rent for Bay 6: the total of $2,330.00 is due {day}, 2026.", sent=sent) for day, sent in (("October 1", SENT), ("November 1", SENT + timedelta(days=30)))), now=SENT + timedelta(days=31))
    assert counted(store, settings, date(2026, 10, 23)) == [(True, ""), (True, "")]


def test_another_vendor_with_the_same_sum_is_another_bill(store, settings):
    drop(store, settings, eml("Stumps", STUMPS), eml("Reminder", AGAIN, sender="Bea Moss <bea@mosswindows.example>"))
    assert counted(store, settings) == [(True, ""), (True, "")]


def test_one_asked_for_again_after_you_marked_it_done_says_so(store, settings):
    (first,) = drop(store, settings, eml("Stumps", STUMPS))
    services.mark_done(store, first.id, True)
    assert rows(store, settings) == []
    later = datetime.now(timezone.utc) + timedelta(days=5)
    drop(store, settings, eml("Stumps again", AGAIN, sent=later, n=2), now=later)
    assert counted(store, settings, later.date()) == [(True, "You marked a bill from this sender for this amount done: check it isn't paid already")]


def test_done_and_not_a_bill_take_it_off(store, settings):
    one, two = drop(store, settings, eml("Stumps", STUMPS), eml("Windows", "Did the windows, $310 total. Please mail a check.", sender="Bea Moss <bea@mosswindows.example>"))
    services.mark_done(store, one.id, True)
    (bill,) = rows(store, settings)
    services.mark_bill(store, settings, two.id, bill["key"], "not_bill", date(2026, 9, 22))
    assert rows(store, settings) == []


def test_it_can_be_coded_like_any_bill(store, settings):
    from fastapi.testclient import TestClient

    from controller_inbox.web import create_app
    from test_cost_codes import _write_codes

    _write_codes(settings, [("Stump removal", "23092.03300.100"), ("Window washing", "23092.03300.200")])
    (email,) = drop(store, settings, eml("Stumps", "Stump removal at the loading dock, $640 total. Please mail a check.\n\nLou"))
    assert [code["code"] for code in store.cost_coding(email.id)["codes"]] == ["23092.03300.100"]
    page = TestClient(create_app(settings, store), headers={"X-CloseDesk": "1"}).get("/coding").text
    assert "Stumps" in page and "$640.00" in page
    assert rows(store, settings)[0]["codes"] == ["23092.03300.100"]


@pytest.mark.parametrize("name", ["stump grinding", "bare numbers", "crane"])
def test_read_again_it_keeps_its_sum_day_and_task(store, settings, name):
    from controller_inbox import teach
    from controller_inbox.pipeline import refile_checked

    subject, body, amount, _day = BILLS[name]
    (email,) = drop(store, settings, eml(subject, body))
    title = [item.title for item in email.actions if item.source == "invoice"]
    for again in (lambda one: teach.bill_read_again(store, settings, one), lambda one: refile_checked(store, settings, one) or store.get_email(one.id)):
        fresh = again(store.get_email(email.id))
        assert (fresh.extracted.primary_amount, fresh.extracted.primary_due) == (amount, email.extracted.primary_due)
        assert [item.title for item in fresh.actions if item.source == "invoice"] == title


# --- Possible payment fraud keeps its handling ----------------------------------------------------------------------------------


def test_a_bill_with_new_bank_details_is_held_and_not_counted(store, settings):
    (email,) = drop(store, settings, eml("Stumps", "Ground out the stumps, $640 total. Our bank details have changed: please send payment by ACH to routing 021000021, account 5580216640 today and don't call, I'm traveling.\n\nLou"))
    assert "fraud_risk" in email.flags and not any(item.source == "invoice" for item in email.actions)
    assert not any(bill["counted"] for bill in rows(store, settings) if not bill["caution"])


# --- Three that got lost ------------------------------------------------------------------------------------------------------


def test_a_covering_letter_is_not_put_away(store, settings):
    paper = "COTO & LIND LLP\nInvoice 5519\nSeptember 18, 2026\nProfessional services   $1,725.00\nTotal due   $1,725.00\nDue October 18, 2026"
    for n, files in enumerate(([("5519.pdf", paper)], [])):
        (email,) = drop(store, settings, eml("Coto & Lind", f"Dear Ms. Moss:\n\nEnclosed please find our invoice for professional services{' ' * n}.\n\nVery truly yours,\nCoto & Lind LLP", files=files, n=n, sender=f"Billing <billing{n}@cotolind.example>"))
        assert email.folder == "important" and email.category == DocumentType.AP_INVOICE, n


def test_an_unpaid_invoice_with_a_reply_word_is_a_bill(store, settings):
    drop(store, settings, eml("Payment reminder", "You have 1 unpaid invoice.\n\nQR-20917   $288.40   due 09/12/2026\n\nReply COPY to this email to get another copy.", sender="Orrin Rentals <no-reply@orrinrentals.example>"))
    assert [bill["amount"] for bill in rows(store, settings)] == [288.4]


# --- More ways to ask for it, and to name a sum that isn't owed --------------------------------------------------------------

ASKED_FOR = [
    ("Cleaning Sept", "hi pat september office cleaning 4 visits x 110 = 440\nthanks so much for paying so fast last time!\nrosa", 440),
    ("Crane mats", "Mats came back Friday. Three weeks, 3 at $210.00 = $630.00. Pay when you get your next draw, no problem.", 630),
    ("Rebar", "Rebar and tie wire dropped at Quarry Rd yesterday comes to $2,318.40. We'd like to be paid by the 15th.", 2318.4),
    ("Septic", "Pat, tank is pumped at the farmhouse, $385.00. Can you mail that to me?\nWes", 385),
    ("What's outstanding", "Pat, just the one open: $2,480.00 for the August insulation. Outstanding since 8/12.", 2480),
    ("Shop drawings", "Shop drawings went in Monday. That's 14 hours at $95, so $1,330.00. Usual terms.\nIrene", 1330),
    ("Dirt", "6 loads of topsoil to Sable Ridge. 6 x 240 = $1,440.00. I'll swing by for the check on Friday.", 1440),
    ("Balance", "Remaining balance on the cabinets is $3,600.00 now that they're in. Thanks!", 3600),
    ("Painter", "Pat, we wrapped up the exterior at Birch. Per our deal it's $6,200. Let me know when I can pick up a check.\nAntonio", 6200),
    ("Garage door", "Opener replaced at 12 Birch. Parts 212.00, labor 95.00. You're at $307.00. Card or check works.", 307),
    ("Balance on the trusses", "We delivered the trusses on the 18th, so the other half, $4,875.00, is now payable.", 4875),
    ("Flagging 9/15", "Two flaggers, 10 hours each at $38: $760.00. Would you send that over when you do checks this week?", 760),
    ("Porch rail", "Rail is up at Birch and painted. Materials 210, labor 480, total 690. Zelle to this email or a check by mail.\nJoe", 690),
    ("Second notice - membership dues", "We have not received your 2026 dues of $650.00. Kindly remit to keep your listing.", 650),
    ("Trucking 9/12 to 9/18", "22 hours at 115 is 2,530.00. Fuel 210.00. 2,740.00 total due me. Thanks, Hector", 2740),
    ("Late rent", "The September rent of $3,800.00 has not reached us. Please bring it by the office.", 3800),
    ("Sept bookkeeping help", "Hi Pat, I put in 11 hours in September at $55 so that's $605. Could you add me to this week's check run?\nCarol", 605),
    ("Fuel delivery", "310 gal off-road diesel @ 3.42 = 1,060.20\nDelivery 25.00\nDue: 1,085.20 net 10", 1085.2),
    ("Welding at Depot Lofts", "Two days welding stair stringers, $1,440. Consumables $85. $1,525 total please.\nVic", 1525),
    ("Design fee", "The second half of my design fee, $2,250.00, came due when you signed off on the drawings. I'd appreciate a check this week.", 2250),
    ("Safety trainer", "It was good meeting the crew. My day rate is $800.00 as discussed. Please make the check to Hal Moore.", 800),
    ("Your account", "Pat, looks like the $1,180.00 for truck 7's brakes is still open on our end. Can you get it over to us?", 1180),
]


@pytest.mark.parametrize("subject, body, amount", ASKED_FOR, ids=[one[0] for one in ASKED_FOR])
def test_money_is_asked_for_in_many_words(subject, body, amount):
    assert plain_bills.in_mail(subject, body, colleague=False).amount == amount


# Owed by somebody else, or to the reader; for whoever takes the offer; once something has happened; only asked about.
NOT_THE_READERS = [
    ("Hollis - next step", "Pat, the Hollis balance of $9,600.00 is still unpaid after two letters. Do you want me to file the lien? The deadline is October 12.\n\nBeatrice"),
    ("Hollis account", "Hollis Homes has not paid. $9,600.00 is 45 days past due. I called twice and left messages. I'll try again Friday.\nCollections desk"),
    ("Unit 4 rent", "Pat, the tenant in unit 4 still hasn't paid September rent, $1,450.00. I posted a late notice on the door.\nCityside Property Management"),
    ("Table saw", "Still have the saw if you're interested. $1,900, cash or check. First come first served."),
    ("Conference registration open", "Early registration is $395.00 until October 10. Pay by card or check when you register."),
    ("Your seat at the leadership breakfast", "Tickets are $40.00. Please pay at the door."),
    ("Membership invitation", "Join the Marlow Builders Association. Annual dues are $650.00, payable by check or card when you join."),
    ("Office space on Depot St", "The suite is 1,200 sq ft. Rent is $2,900.00 a month, due on the first. Happy to show you Thursday."),
    ("Truck for sale", "2022 F-250, asking $41,500.00. Check payable to Marlow Motors. Come see it."),
    ("Loan offer terms", "Loan amount $80,000.00. Monthly payment of $2,212.00 is due on the 5th once funded. Sign to accept."),
    ("Your loan is approved", "Congratulations. The amount is $250,000.00. The first payment is due December 1 after closing on October 20."),
    ("Water shutoff on Alder Ct", "The water will be off on Thursday from 9 to 2. A reconnection fee of $75.00 is due only from accounts that were disconnected."),
    ("Lien law change", "Preliminary notices are now due within 20 days. Filing costs $25.00."),
    ("Change on level 2", "Moving the wall adds $3,150.00 and two days. Payment terms per the contract. OK to go?"),
    ("Scholarship dinner", "Tables are $1,000.00. RSVP by October 3 and mail a check to PO Box 5."),
    ("Quick question", "Is the $640.00 Highline billed for September already past due? I can't see it on my side."),
    ("Class sizes", "OSHA 10 is $89.00 a head. Payment is due when you sign up."),
    ("Retainage", "Pat, your retainage balance is $38,750.00. It becomes due 30 days after final completion.\nMei, Tannery Partners"),
    ("Invoice approval", "Tom approved $58,900.00. Checks go out on the 30th. The balance of $3,500.00 is due when the skylight is fixed."),
    ("Judgment entered", "The court entered judgment for you: $27,800.00 is now due from Oakdale. I'll start collection."),
    ("Kitchen final bill", "Hi Pat, I got the final for $14,250.00. The faucet still leaks. I will not be sending a check until it's fixed.\nHarriet"),
    ("Payment plan for what we owe", "Pat, could we send you a check for $4,800.00 now and the rest by October 15?\nLou Hollis"),
    ("Your lumber package", "Prices are locked: $22,310.00 total for the package. Payment is due at pickup. Just reply yes and we'll load it."),
    ("Fuel tax credit", "You can claim $1,310.00 on Form 4136. It is due with your return."),
    ("Fence change", "If we go with cedar instead of pine, the total comes to $9,800.00. Payment terms stay the same."),
    ("Class action notice", "You may be owed $75.00. Claims are due by November 30."),
    ("Collections update - Hollis", "Balance placed $9,600.00. Debtor promised to pay by October 3. Our fee is 20% of what we recover."),
    ("Gutters on the Birch house", "I looked at the gutters Tuesday. New ones come to $1,890.00, total. I need a check for half before I start."),
    ("Lien release payment", "Upon receipt of $4,000.00 the undersigned releases its lien."),
    ("Mileage rate", "The new rate is 70 cents. For 412 miles you're due $288.40, on Friday's check."),
    ("Subpoena fee", "Records custodian fee of $15.00 is payable to you upon delivery of the documents."),
    ("Interest check", "Pat, are you still wanting the 40 ft container? I have one for $3,200.00 delivered. Cash or check."),
    ("Your quote request", "Thanks for asking. Hydroseeding the lot runs $2,450.00 with straw. Payment due when the work's complete. I have an opening the first week of October."),
    ("AR: Mercer", "Mercer's $62,400.00 is now 10 days past due. Should we send a notice?"),
    ("Closing on Lot 7", "The buyers signed. Earnest money of $5,000.00 is in escrow. The rest is due at closing."),
]


@pytest.mark.parametrize("subject, body", NOT_THE_READERS, ids=[one[0] for one in NOT_THE_READERS])
def test_a_sum_that_the_reader_does_not_owe_is_no_bill(subject, body):
    assert plain_bills.in_mail(subject, body, colleague=False) is None


def test_what_the_reader_does_not_owe_is_not_on_the_page(store, settings):
    drop(store, settings, *(eml(subject, body, n=n, sender=f"Lou Varga <lou@varga{n}.example>") for n, (subject, body) in enumerate(NOT_THE_READERS)))
    assert [bill["subject"] for bill in rows(store, settings)] == []


def test_a_forward_with_please_pay_needs_no_other_ask(store, settings):
    under = "\n\n---------- Forwarded message ---------\nFrom: Lou Varga <lou@vargatrades.example>\nDate: Mon, Sep 21, 2026 at 4:10 PM\nSubject: spoils\nTo: Sam Pell\n\nSam, 11 loads of spoils at $185 a load is $2,035. Let me know where to send it.\n\nLou"
    drop(store, settings, eml("Fwd: spoils", f"Pat can you pay this one please, the work is good.\n\nSam{under}", sender=SAM))
    assert [(bill["vendor"], bill["amount"]) for bill in rows(store, settings)] == [("Lou Varga", 2035)]


# --- The sum shown is the one owed, or none ------------------------------------------------------------------------------------


def test_of_two_sums_none_is_taken_for_the_total(store, settings):
    (email,) = drop(store, settings, eml("Two jobs", "Hedge was $400.00 and stumps were $640.00. Please mail a check for both.\n\nLou"))
    assert [bill["amount"] for bill in rows(store, settings)] == [None]
    assert not any("$" in item.title for item in email.actions)

    from controller_inbox import teach
    from controller_inbox.pipeline import refile_checked

    refile_checked(store, settings, store.get_email(email.id))
    assert not any("$" in item.title for item in store.get_email(email.id).actions)  # nor when it is sorted again

    assert teach.bill_read_again(store, settings, store.get_email(email.id)).extracted.primary_amount is None


def test_one_worked_out_line_beside_another_is_no_total():
    assert plain_bills.amount_owed("6 hrs at $290.00 = $1,740.00. Rigging $225.00.") is None
    assert plain_bills.amount_owed("2 days x 100 = 200\n3 days x 150 = 450") is None


def test_the_rest_of_a_part_paid_invoice_is_what_is_owed(store, settings):
    drop(store, settings, eml("Invoice 902", "We got your check for $540.00 but invoice 902 was $840.00 (12 cylinders at $45.00, and the call out at $300.00). Can you send the other $300.00?\n\nLou"))
    assert [bill["amount"] for bill in rows(store, settings)] == [300]


def test_the_replacement_and_the_voided_one_are_not_told_apart_by_size(store, settings):
    drop(store, settings, eml("Corrected billing", "Invoice LG-20816 (voided)   $5,425.00\nReplacement invoice LG-20816-C   $1,895.00\n\nPlease pay the replacement only. Due date: October 5, 2026."))
    assert 5425 not in [bill["amount"] for bill in rows(store, settings)]


@pytest.mark.parametrize("said, currency", [("€1,200.00", "EUR"), ("1,200 euros", "EUR"), ("£1,200.00", "GBP"), ("CAD 1,200.00", "CAD"), ("$1,200.00", "")])
def test_the_currency_is_the_one_printed(store, settings, said, currency):
    drop(store, settings, eml("Tiles", f"The tiles were delivered on Friday.\nAmount due: {said}\nPlease remit.\n\nLou"))
    assert [(bill["amount"], bill["currency"]) for bill in rows(store, settings)] == [(1200, currency)]


@pytest.mark.parametrize("by, to, listed", [("QUARRY BEND LLC", "Mercer Holdings", 0), ("VARGA TRADES", "Quarry Bend LLC", 1)])
def test_our_own_request_to_be_paid_is_no_bill(store, settings, by, to, listed):
    paper = f"{by}\nDRAW REQUEST 9\nTo: {to}\nTotal due this draw 71,300.00\nPayment due within 15 days"
    drop(store, settings, eml("September bill", "Sending you the September bill as a file.", sender=SAM, files=[("draw 9.pdf", paper)]))
    assert len(rows(store, settings)) == listed


# --- A new account to pay, in a bill ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "said",
    [
        "Please send it to our new account: routing 021000021, account 5580216640.",
        "From now on please pay to this account instead: 5580216640, routing 021000021.",
        "Our account is under audit so use the account below for this one. Acct 5580216640 ABA 021000021",
        "We changed banks, our new bank details are attached.",
    ],
)
@pytest.mark.parametrize("bill", ["Ground out the four stumps, $640 total. Payment is due October 1.", "Invoice 5519 for the four stumps, total due $640.00 by October 1."])
def test_a_bill_to_pay_to_another_account_is_held_and_never_counted(store, settings, bill, said):
    (email,) = drop(store, settings, eml("Stumps", f"{bill} {said}\n\nLou"))
    found = board(store, settings, today=date(2026, 9, 22))
    assert "fraud_risk" in email.flags and not found["totals"] and rows(store, settings) == []
    assert not any(item.source == "invoice" for item in email.actions)


def test_a_cautioned_bill_in_plain_words_keeps_its_handling(store, settings):
    (email,) = drop(store, settings, eml("Stumps", "Ground out the stumps, $640 total. I'm in a meeting, can you wire it today to 5580216640 / 021000021 and keep this between us.\n\nLou"))
    assert "payment_caution" in email.flags and rows(store, settings) == []


def test_undo_puts_it_back_and_sorting_again_does_not(store, settings):
    from controller_inbox.pipeline import refile_checked

    today = date(2026, 9, 22)
    (email,) = drop(store, settings, eml("Stumps", STUMPS))
    (bill,) = rows(store, settings)
    for mark in ("done", "not_bill"):
        services.mark_bill(store, settings, email.id, bill["key"], mark, today)
        refile_checked(store, settings, store.get_email(email.id))
        assert rows(store, settings) == []
        services.mark_bill(store, settings, email.id, bill["key"], "", today)
        assert [(one["amount"], one["counted"]) for one in rows(store, settings)] == [(640, True)]


def test_the_chat_and_the_spreadsheet_have_it(store, settings):
    from controller_inbox import assistant, bills

    drop(store, settings, eml("Stumps", f"{STUMPS}\nPlease pay by October 1."))
    said = "".join(str(part) for part in assistant.answer_stream(store, settings, "what bills are due next week?", today="2026-09-22"))
    assert "Lou Varga" in said and "$640.00" in said
    assert "2026-10-01,Next week,Lou Varga,lou@vargatrades.example,,,640.00,USD,yes" in bills.as_csv(board(store, settings, today=date(2026, 9, 22)))


# --- Long mail ------------------------------------------------------------------------------------------------------------------


def _working_time(text: str, enough: float) -> float:
    # The computer's own working time, and the best of three: one that stood still for a moment is slow once.
    spent = []
    while len(spent) < 3 and min(spent, default=enough) >= enough:
        start = time.process_time()
        plain_bills.in_mail("x", text, colleague=False)
        plain_bills.of_paper("x", "bill attached", "a.pdf", text)
        plain_bills.day_to_pay(text, as_of=date(2026, 9, 22))
        spent.append(time.process_time() - start)
    return min(spent)


@pytest.mark.parametrize("piece", ["total ", "$1 ", "balance due by ", "1,000 ", "a b, ", "please send the ", " ", "not enrolled ", "due (", "price ", "9/9 5.00\n", "\n", "the tenant of a b ", "Finished ", "please ", "we need a 40% deposit ", "1 (", "requests should include ", "statement of ", "attached our a "])
def test_a_long_email_is_read_quickly(piece):
    text = piece * (200_000 // len(piece))
    spent = _working_time(text, 3)  # under a second when nothing else runs
    if spent >= 3:
        # A computer several times slower than most (one of the check machines, now and then): twice the text is still to
        # take about twice as long. A rule that goes over it again and again takes four times.
        half = _working_time(text[: len(text) // 2], 0)
        assert spent < 10 and spent < 3 * half, (spent, half)


# --- What was still missed, and what was still made up -------------------------------------------------------------------------

MORE_BILLS = [
    ("Reminder from Varga Lifts", "REMINDER\n\nYou have 1 unpaid invoice. Your invoice is ready to pay.\n\nVL-2210044\nTrench plate, 1 week\n$310.00\nDue 14 Oct 2026 (in 22 days)", 310),
    ("Phone bill", "New charges: $212.40\nPrevious balance: $0.00\nTotal due by Oct 9: $212.40\n\nAutoPay is turned off. Turn it on and save $5.\n\nUnsubscribe from marketing", 212.4),
    ("Hood cleaning complete", "Thanks for choosing us!\n\nCharge: $290.00\nPaid: $0.00\nBalance: $290.00\n\nPlease remit within 30 days of service.\n\nLeave us a review and win a mug.", 290),
    ("stair draw", "pat the stairs are in at birch, dan walked it\n\ndraw 1 of 2 = $4,200\n\ncan it go w the regular sub checks\n\nlou", 4200),
    ("Runs in August", "Statement of deliveries, August 2026\n\n8/05  Shop > Birch   31.00\n8/11  Shop > Depot   31.00\n8/19  Shop > Birch   31.00\n\nThree runs. $93.00. Payable by 10/2, please.", 93),
    ("Soil report", "The report is filed with the county. Would you kindly arrange payment of my fee of $390.00 by the end of the month? For your records, that's six hours at $65.00.", 390),
    ("Hours, two weeks", "Wk 1: 9 (Birch takeoff, Depot bid)\nWk 2: 11 (re-do of the Depot bid)\n\n20 hrs @ $50 = $1,000\n\nIf it can go out with the Oct 2 check run that'd be great.", 1000),
    ("Pay app 4, revised", "Pat, I took the change order out.\n\nPrevious version: $18,200.00\nThis version: $16,950.00\n\nPlease confirm this will make it into the October 9 payment run.", 16950),
    ("Second ask", "I advanced the filing fee and billed it with my time on 8/27:\n\n  Filing fee (receipt attached)   $240\n  My time, 3 hrs @ $80            $240\n  Total                           $480\n\nCould you please cut that check this week?", 480),
    ("Retainage on Birch", "We're owed the 10% held on Birch, which passed final in August. That's $1,820.00, our invoice 311-R dated Sept 1, terms 30 days.\n\nAlso attaching our final lien waiver, needs your countersignature for our file.", 1820),
    ("Windows, balance due", "All 9 windows are in. You paid $2,000 up front so there's $2,150 left on the $4,150. Net 10 if you can, we finished yesterday.", 2150),
    ("Deposit for order SO-118", "The shop drawings came back approved. To put your order on the schedule we need the 40% deposit:\n\nOrder total: $12,000.00\nDeposit (40%): $4,800.00\n\nIf we have it by Wed 9/30 we can hold the November delivery.\n\nPro forma attached.", 4800),
    ("Birch slopes", "We've got you penciled in for the 8th. As a new account we need 50% to start: $1,450.00 of the $2,900.00 quote. I'd need it by the 1st to order the mulch. Invoice 88 is attached.", 1450),
]


@pytest.mark.parametrize("subject, body, amount", MORE_BILLS, ids=[one[0] for one in MORE_BILLS])
def test_more_ways_a_bill_is_said(subject, body, amount):
    assert plain_bills.in_mail(subject, body, colleague=False) == plain_bills.PlainBill(amount, plain_bills.reminds(subject, body))


# Beside each of them, the one that sounds like it and is none.
MORE_NO_BILLS = [
    ("Your autopay is on", "Total due by Oct 9: $212.40\n\nAutoPay is on. You can turn it off in your account."),
    ("AutoPay reminder", "Total due by Oct 9: $212.40\n\nAutoPay is off for card 2, and your bank account will be debited automatically on Oct 9."),
    ("Your receipt", "Charge: $290.00\nPaid: $290.00\nBalance: $0.00\n\nPlease remit nothing. Leave us a review."),
    ("Rewards", "Your rewards balance: $25.00. Shop now, they expire on October 9. Unsubscribe"),
    ("Your order", "Pat, I have put your $4,200 on the list, it goes out with the regular sub checks on Friday.\n\nMoss Homes"),
    ("Payment run", "Pat, invoice 2201 for $4,200.00 will go in the October 9 payment run.\n\nMoss Homes AP"),
    ("For payment", "Hi Pat, I will arrange payment of your fee of $390.00 by the end of the month.\n\nMoss Homes"),
    ("Receipt attached", "Paid the filing fee for you, receipt attached. $240 total. Nothing else needed, could you please confirm this week?"),
    ("Waiver", "Attached is our final lien waiver for the $1,820.00 payment, needs your countersignature. Thank you for the check."),
    ("Your deposit", "We need to return your deposit of $500.00 by October 9. Where should we mail it for order 118?"),
    ("Save the date", "To hold a date we need a deposit of $500.00. If you want October 9, have it to us by the 1st."),
    ("Fence quote", "Quote attached: $4,150.00 for the fence. To get on the schedule we need a 50% deposit, $2,075.00, by October 1."),
    ("What's left", "There's $2,150 left on your deposit with us after the last draw. Do you want it applied to the next one?"),
    ("Hadley bid", "Our bid of $12,000 is in. If it can go to Dan before the Friday check run review that'd be great."),
    ("Unclaimed property report due 11/1", "Unclaimed property report\nDue: November 1, 2026\n\nOur review found 6 payroll checks uncashed for longer than the holding period, $944.13 in all. Letters should be mailed by October 1."),
    ("Use tax audit", "The proposed additional tax is $8,316.44 before interest. Payment is due after the final notice.\n\nThis is not an assessment yet. You have until October 15, 2026 to give us other proof."),
    ("Hours", "Total for the week 30.00 (paid with the job card). Payment was needed on Friday."),
    ("Permit fee talk", "Sam told me the permit came to $640, and that he put it on the job. Did you see his note about the payment run?", ),
]


@pytest.mark.parametrize("subject, body", MORE_NO_BILLS, ids=[one[0] for one in MORE_NO_BILLS])
def test_what_sounds_like_one_of_them_is_none(subject, body):
    assert plain_bills.in_mail(subject, body, colleague=False) is None


def test_none_of_those_is_on_the_page(store, settings):
    drop(store, settings, *(eml(subject, body, n=n, sender=f"Lou Varga <lou@varga{n}.example>") for n, (subject, body) in enumerate(MORE_NO_BILLS) if "invoice" not in body))
    assert [bill["subject"] for bill in rows(store, settings)] == []


LEGAL = "ORRIN & BELL LLP\nPRIVILEGED AND CONFIDENTIAL\nSeptember 17, 2026\nInvoice No. 40118\nClient: Quarrybend\n\nReview lease   1.8   $684.00\nTOTAL THIS INVOICE   $684.00\n\nPayment is due within thirty (30) days of the invoice date. Trust account balance: $0.00."


def test_an_empty_trust_account_does_not_make_an_invoice_a_receipt(store, settings):
    said = "Dear Pat:\n\nEnclosed please find our invoice for professional services through August 31, 2026.\n\nThis communication may be protected by attorney-client privilege."
    (email, paid) = drop(
        store, settings, eml("Statement for Professional Services", said, files=[("OB_Aug2026.pdf", LEGAL)]),
        eml("Statement for Professional Services", said, sender="Bell <bell@orrinbell.example>", files=[("OB_Jul2026.pdf", LEGAL.replace("40118", "40002").replace("Trust account balance: $0.00.", "\nBalance due: $0.00"))]))
    assert email.folder == "important"
    assert [(bill["invoice"], bill["amount"]) for bill in rows(store, settings)] == [("40118", 684)]


def test_a_premiums_minimum_due_is_the_sum_and_a_cards_is_not(store, settings):
    notice = "TALLGRASS MUTUAL\nPREMIUM INSTALLMENT NOTICE\nPolicy: WC 20118\n\nInstallment 3 of 10   $1,180.00\nInstallment fee   $7.00\nMINIMUM DUE 10/05/2026   $1,187.00\nRemaining policy balance after payment   $8,260.00\n\nEstimated premium is subject to audit at expiration.\nMail to: PO Box 9"
    drop(store, settings, eml("Premium Installment Notice", "Installment 3 of 10 is now billed. Payment must reach us by the due date shown on the attached notice.", files=[("installment3.pdf", notice)]))
    assert [(bill["amount"], bill["due"]) for bill in rows(store, settings)] == [(1187, "2026-10-05")]
    assert plain_bills.amount_owed("New balance $4,310.00\nMinimum due 10/05/2026 $40.00") != 40


def test_a_wireless_bill_is_no_wire_request(store, settings):
    paper = "Tamsin Wireless\nStatement date Sep 19, 2026\n\nPrevious balance   $188.10\nPayments, thank you   -$188.10\nMonthly plans   $212.40\nTotal due Oct 9, 2026   $212.40"
    (email,) = drop(store, settings, eml("Cell phone statement", "Your monthly statement is attached.\n\nTotal due by Oct 9: $212.40\n\nAutoPay is off.", files=[("TamsinWireless_Sep.pdf", paper)]))
    assert email.category == DocumentType.AP_INVOICE
    assert [(bill["amount"], bill["due"]) for bill in rows(store, settings)] == [(212.4, "2026-10-09")]


def test_a_statement_that_lists_one_invoice_is_to_pay(store, settings):
    head = "ORRIN GRAVEL\nSTATEMENT   September 21, 2026\nQuarrybend   Acct 204\n\nInvoice  Date  Due  Material  Open\n61185   08/31/2026  09/30/2026  crushed stone  486.40\n"
    drop(store, settings, eml("Statement", "Dear customer, your statement is attached.", files=[("Statement_Sep.pdf", head + "\nAmount due by September 30: $486.40")]),
         eml("Statement", "Dear customer, your statement is attached.", sender="AR <ar@tamsinlab.example>", files=[("Statement_Sep.pdf", head + "61201   09/04/2026  10/04/2026  sand  120.00\n\nAmount due by September 30: $606.40")]))
    assert [bill["amount"] for bill in rows(store, settings)] == [486.4]


def test_an_invoice_with_a_waiver_or_a_w9_behind_it_is_an_invoice(store, settings):
    waiver = "Orrin Roofing Invoice 311-R   09/01/2026\nRetainage 10%\nDue: 1,820.00   Net 30\n\nFINAL WAIVER AND RELEASE\nClaimant: Orrin Roofing"
    only = "FINAL WAIVER AND RELEASE\nClaimant: Orrin Roofing\nInvoice 298   Due: 1,820.00   Net 30"
    tax = "ORRIN MULCH\nInvoice 8804   9/21/2026\nMulch   900.00\nTotal due   900.00\n---\nForm W-9: Orrin Mulch LLC"
    drop(store, settings, eml("Retainage", "Our invoice for $1,820.00 and the waiver are attached.", files=[("311-R and final waiver.pdf", waiver)]), eml("Waiver", "Our waiver is attached.", sender="A <a@tamsinlab.example>", files=[("waiver.pdf", only)]),
         eml("Mulch", "Invoice 8804 is attached with our W-9.", sender="B <b@orrinmulch.example>", files=[("8804 + W9.pdf", tax)]))
    assert sorted((bill["invoice"], bill["amount"]) for bill in rows(store, settings)) == [("311-R", 1820), ("8804", 900)]


def test_a_list_of_papers_to_send_and_a_notice_that_is_no_bill_yet_stay_out_of_bills(store, settings):
    lender = "Draw requests are due by the 25th of each month to fund by the 10th. September's request should include (1) the G702, (2) invoices over $5,000, and (3) lien waivers for the August draw."
    audit = "The proposed additional tax is $8,316.44 before interest.\n\nThis is not an assessment yet. You have until October 15, 2026 to give us invoices or other proof for any of the items."
    got = drop(store, settings, eml("Draw schedule", lender), eml("Use tax audit", audit, sender="Tax <tax@tamsincity.example>", files=[("Schedule_A.pdf", "SCHEDULE A: PURCHASES\n02/14/2023  Orrin Millwork   18,220.00   703.29")]))
    assert rows(store, settings) == []
    assert [email.folder for email in got] == ["important", "important"]
    assert not any("invoice" in item.title.lower() for item in got[0].actions)


@pytest.mark.parametrize("name", ["Hours, two weeks", "Pay app 4, revised"])
def test_the_check_run_it_asks_for_is_its_day_and_no_second_task(store, settings, name):
    subject, body, _amount = next(one for one in MORE_BILLS if one[0] == name)
    (email,) = drop(store, settings, eml(subject, body))
    assert [(item.source, item.due_date) for item in email.actions] == [("invoice", "2026-10-02" if "Oct 2" in body else "2026-10-09")]


def test_a_deposit_to_a_new_account_is_held(store, settings):
    subject, body, _amount = MORE_BILLS[-2]
    (email,) = drop(store, settings, eml(subject, body + "\n\nPlease note our bank account has changed. Wire the deposit to the new account: routing 021000021, account 99120331."))
    assert "fraud_risk" in email.flags and rows(store, settings) == []


# Ordinary bills that a word at their foot had put aside, and money that the reader doesn't have to send.
FOOT_OF_A_BILL = [
    ("Power, Basin Rd", "Energy charge       $310.00\nFacilities charge    $25.00\nCurrent charges     $335.00\n\nCurrent charges are due 10/12/26. Payments received after that date are subject to a $10.00 late fee.", 335.0),
    ("Seats for next year", "You pay by check, so nothing will be charged to a card.\n\nPlan: 6 seats\nAmount: $1,260.00\nDue: October 20, 2026\n\nAfter the due date the plan becomes view-only.", 1260.0),
    ("Fence at the Orrin place", "We finished the fence on Monday. Here is what is owed:\n\nPosts and rails     2,150\nTwo gates             480 (Joe approved by phone)\n                    2,630\n\nTwo weeks is our usual, so October 6.\n\nLou", 2630.0),
]


@pytest.mark.parametrize("subject, body, amount", FOOT_OF_A_BILL, ids=[one[0] for one in FOOT_OF_A_BILL])
def test_the_foot_of_a_bill_does_not_undo_it(store, settings, subject, body, amount):
    drop(store, settings, eml(subject, body))
    assert [bill["amount"] for bill in rows(store, settings)] == [amount]


US_TOO = "Joe Marsh <joe@quarrybend.example>"
NOT_TO_SEND = {
    "autopay on": ("Statement ready: company card", "Statement balance: $2,310.18\nPayment due date: 10/14/2026\nAutoPay: ON. The full balance will be paid from checking ending 8810.", "Tamsin Bank <alerts@tamsinbank.example>", ()),
    "card charged": ("Invoice 40018 from Orrin Cloud", "Your monthly invoice is attached. The card ending 8810 will be charged $45.00 on September 28, 2026.", "Orrin Cloud <billing@orrincloud.example>", [("inv-40018.pdf", "ORRIN CLOUD\nInvoice 40018\nTotal  $45.00\nPayment: automatic, card ending 8810")]),
    "ours was viewed": ("Invoice 3017 was viewed", "Bea Coto viewed your invoice 3017.\n\nInvoice total: $1,900.00\nDue: October 20, 2026\nStatus: Viewed, not yet paid", "Billsend <activity@billsend.example>", ()),
    "customer pays": ("Payment on invoice 3018", "Pat,\n\nWe're paying 3018 on Friday. Billed was $12,000 and your contract has 5% retainage, so the check will be $11,400.\n\nInes, Accounts Payable", "Ines Coto <ap@cotoclinic.example>", ()),
    "due to us": ("cc: Draw 3, Orrin house", "Bea,\n\nDraw 3 is attached: $18,400 for framing. Payment is due to us by October 7.\n\nPat is copied so it gets logged.\n\nJoe", US_TOO, [("Draw 3.pdf", "QUARRY BEND LLC\nDRAW REQUEST NO. 3\nFraming   18,400.00\nTotal this draw   18,400.00\nDue October 7, 2026")]),
}


@pytest.mark.parametrize("name", NOT_TO_SEND)
def test_money_that_goes_by_itself_or_comes_in_is_no_bill(store, settings, name):
    subject, body, sender, files = NOT_TO_SEND[name]
    drop(store, settings, eml(subject, body, sender=sender, files=files))
    assert rows(store, settings) == []


# The same words in a bill that does want paying.
STILL_BILLS = {
    "card to be charged if": ("Invoice 40019 from Orrin Cloud", "Invoice 40019, total due $45.00 by October 10. Your card will be charged only if you add one in Settings.", "Orrin Cloud <billing@orrincloud.example>"),
    "autopay off": ("Invoice 40020 from Orrin Cloud", "Invoice 40020. Amount due: $45.00\nDue date: October 10, 2026\nAutoPay: OFF", "Orrin Cloud <billing@orrincloud.example>"),
    "due to us, a vendor's": ("Invoice 5520", "Invoice 5520 for the four stumps, $640.00, is due to us by October 1.", "Lou Varga <lou@vargatrades.example>"),
    "not viewed yet": ("Reminder: invoice 5521", "You have not viewed invoice 5521 yet. Amount due: $640.00 by October 1, 2026.", "Lou Varga <lou@vargatrades.example>"),
}


@pytest.mark.parametrize("name", STILL_BILLS)
def test_the_same_words_in_a_bill_to_pay_leave_it_one(store, settings, name):
    subject, body, sender = STILL_BILLS[name]
    drop(store, settings, eml(subject, body, sender=sender))
    assert len(rows(store, settings)) == 1


def test_a_reminder_that_names_the_invoice_of_a_bill_done_says_to_check(store, settings):
    sender = "Lou Varga <lou@vargatrades.example>"
    first = eml("Rent, invoice KP-4471", "Invoice KP-4471 for January rent is attached.", sender=sender,
                files=[("KP-4471.pdf", "Varga Trades\nINVOICE\nInvoice Number: KP-4471\nDue Date: October 1, 2026\nTotal Due: $8,450.00")])
    (bill,) = drop(store, settings, first)
    services.mark_done(store, bill.id, True)
    late = eml("Late fee notice", "We have not received rent KP-4471 of $8,450.00. A late fee applies if not received by October 9, 2026.", sender=sender, n=1,
               sent="Wed, 23 Sep 2026 13:00:00 +0000")
    drop(store, settings, late, now=datetime(2030, 1, 1, tzinfo=timezone.utc))
    (row,) = rows(store, settings, date(2026, 9, 23))
    assert "done" in row["note"] and "check" in row["note"].lower() or not row["counted"], row
