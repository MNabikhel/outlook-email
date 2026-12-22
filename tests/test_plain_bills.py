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


# --- Long mail ------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("piece", ["total ", "$1 ", "balance due by ", "1,000 ", "a b, ", "please send the ", " ", "not enrolled ", "due (", "price "])
def test_a_long_email_is_read_quickly(piece):
    text = piece * (200_000 // len(piece))
    start = time.perf_counter()
    plain_bills.in_mail("x", text, colleague=False)
    plain_bills.of_paper("x", "bill attached", "a.pdf", text)
    plain_bills.day_to_pay(text, as_of=date(2026, 9, 22))
    assert time.perf_counter() - start < 6
