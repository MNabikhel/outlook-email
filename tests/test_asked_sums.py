"""Bills told by the sum they ask for (asked_sums.py), who owes whom, and the look-alikes that stay as they were."""

from __future__ import annotations

import time
from datetime import date

import pytest

from controller_inbox import asked_sums, plain_bills, who_owes
from controller_inbox.classify import _names_no_bill

DAY = date(2026, 11, 10)
ROWS = "10-22  5 Elm St  $120.00  11/28/2026\n10-23  9 Oak St  $80.50  12/02/2026\n"


def _asked(text, head=""):
    found = asked_sums.asked(head, text, as_of=DAY, letter=True)
    return found and (found.amount, found.due)


def _laid_out(text, head=""):
    found = asked_sums.laid_out(head, text, as_of=DAY)
    return found and (found.amount, found.due)


def _paper(text, name="notice.pdf", ours=()):
    found = asked_sums.on_paper(name, text, as_of=DAY, ours=ours)
    return found and (found.amount, found.due)


@pytest.mark.parametrize(
    ("text", "amount", "due"),
    [
        ("A new document is ready.\nDocument type: Invoice\nDocument no.: NS-70552\nAmount: $1,240.00\nDue date: 11/30/2026\n", 1240.0, "2026-11-30"),
        ("Vendor: Acme\nInvoice number: 4471\nPurchase order: 12\nBalance due:  $88.10\nPay by:  December 3, 2026\n", 88.1, "2026-12-03"),
    ],
)
def test_fields_laid_out_one_to_a_line(text, amount, due):
    assert _laid_out(text) == (amount, due)


@pytest.mark.parametrize(
    "text",
    [
        "Estimate 4421\nTotal: $900.00\nDue by: 11/30/2026\n",
        "Acme Roofing Estimate\nTotal: $900.00\nDue date: 11/30/2026\n",
        "Purchase order PO-33\nAmount: $1,240.00\nDue date: 11/30/2026\n",
        "Cotización\nAmount: $900.00\nDue date: 11/30/2026\n",
        "Your quote is ready.\nTotal: $1,240.00\nDue date: 11/30/2026\n",
        "Invoice 12\nAmount: $1,240.00\nDue date: 11/30/2026\nA reminder was sent to your client.\n",
        "Your customer viewed it.\nAmount: $1,240.00\nDue date: 11/30/2026\n",
        "Status: Paid\nAmount: $1,240.00\nDue date: 11/30/2026\n",
        "Amount: $1,240.00\nDue date: 11/30/2026\nThis will be paid automatically from your card on file.\n",
        "Payroll summary\nTotal: $12,400.00\nPayment date: 11/30/2026\n",
        "Your deposit is on its way\nAmount: $1,240.00\nPayment date: 11/30/2026\n",
    ],
)
def test_fields_that_are_no_bill(text):
    assert _laid_out(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "Your bills\n\nAccount  Address  Amount  Due date\n" + ROWS,
        "Location | Account | Balance | Pay by\n10-22 | North yard | $120.00 | Nov 28, 2026\n10-23 | South yard | $80.50 | Dec 2, 2026\n",
    ],
)
def test_a_table_of_accounts(text):
    assert [(row.amount, row.due) for row in asked_sums.accounts("", text, as_of=DAY)] == [(120.0, "2026-11-28"), (80.5, "2026-12-02")]


@pytest.mark.parametrize(
    "above",
    ["Customers past due:\nAccount  Name  Balance  Due date\n", "Overdue receivables\nAccount  Name  Amount  Due\n", "Scheduled payments to you\nAccount  Property  Amount  Due date\n"],
)
def test_accounts_that_owe_the_reader(above):
    assert asked_sums.accounts("", above + ROWS, as_of=DAY) == ()


@pytest.mark.parametrize(
    ("text", "amount", "due"),
    [
        ("Total fee if postmarked by 12/31/2026   475.00\nTotal fee if postmarked after 12/31/2026   525.00\n", 475.0, "2026-12-31"),
        ("Your license registration renewal.\nAmount if received by December 31, 2026: $475.00\nAfter that: $525.00\n", 475.0, "2026-12-31"),
        ("To hold the date we need a $500.00 deposit by November 20.", 500.0, "2026-11-20"),
        ("A 30% advance ($444.00) of the $1,480.00 total is due by November 27.", 444.0, "2026-11-27"),
        ("Please send the retainer of $2,000.00 by December 1.", 2000.0, "2026-12-01"),
        ("The $95 comes off your first invoice. Please send it by November 20.", 95.0, "2026-11-20"),
        ("Amount owed: $1,812.40, due by December 10.", 1812.4, "2026-12-10"),
        ("The 2025 common area shortfall: balance due $1,812.40. Please make checks payable to Harbor Plaza.", 1812.4, ""),
    ],
)
def test_a_sum_asked_for(text, amount, due):
    assert _asked(text) == (amount, due)


@pytest.mark.parametrize(
    "text",
    [
        "Conference registration fee if paid by December 1, 2026: $310.00",
        "Early bird: total fee if paid by December 1, 2026: $310.00.",
        "Our quote: total if paid by December 1, 2026: $3,100.00",
        "Quote attached: $500.00 deposit required by November 20.",
        "We received your deposit of $500.00 on November 2. Please keep this by December 1.",
        "Thank you for the $500.00 deposit. The event is by November 20.",
        "Your $500.00 deposit will be refunded by November 20.",
        "We will release your $500.00 deposit back to you by November 20, please allow time.",
        "Your pay advance of $900.00 was approved and will be sent by November 20.",
        "I will send the $900.00 deposit by November 20 once you confirm.",
        "Our balance due to you is $1,812.40, we will pay by December 10.",
        "I owe you $1,812.40 and will drop a check by December 10.",
        "Your customer Bayside has an outstanding balance of $1,812.40 due December 10.",
        "Payment received. Balance due: $0.00. Amount paid $1,812.40 by check.",
        "Statement of account. Balance due $1,812.40 by December 10.",
    ],
)
def test_a_sum_that_is_not_asked_for(text):
    assert _asked(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "PRO FORMA PF-2207\nNorthfork Seed\n30% deposit $444.00 due 27 November 2026\nTotal $1,480.00\n",
        "Northfork Seed\n30% deposit $444.00 due 27 November 2026\nPlease put PF-2207 on your check.\n",
    ],
)
def test_the_number_a_payment_goes_by(text):
    assert asked_sums.on_paper("order.pdf", text, as_of=DAY).number == "PF-2207"


@pytest.mark.parametrize(
    "text",
    [
        "QUOTE 77\nAcme\n30% deposit $444.00 due 27 November 2026\n",
        "Acme Roofing\nEstimate\n30% deposit $444.00 due 27 November 2026\n",
        "PURCHASE ORDER 5\n30% deposit $444.00 due 27 November 2026\n",
        "Payroll register\nDeposit $444.00 due 27 November 2026\n",
        "Acme\nDeposit $444.00 received 2 November 2026, thank you.\n",
        "Winter Gala\nTickets and sponsorship: $500 deposit due by December 1, 2026.\n",
    ],
)
def test_a_paper_that_is_no_bill(text):
    assert _paper(text) is None


def test_a_paper_of_ours_asks_our_customer():
    assert _paper("ALDERWOOD SUPPLY\nDeposit $444.00 due 27 November 2026\n", ours={"alderwood.example"}) is None


@pytest.mark.parametrize(
    ("own", "day"),
    [("By the 5th same as always please.", "2026-12-05"), ("By Friday as usual.", "2026-11-13"), ("By Friday please send the report.", None), ("By Nov 12 please sign as always.", None)],
)
def test_a_day_said_by_itself(own, day):
    assert plain_bills._said_by_itself(own, DAY) == day


@pytest.mark.parametrize(("text", "total"), [("1450 plus 86.40 for paint so 1536.40", 1536.4), ("Labor 600, materials 250 = 850", 850.0), ("I sold 2 at 50 so 90 to you", None)])
def test_a_sum_worked_out(text, total):
    assert plain_bills.worked_out(text) == total


@pytest.mark.parametrize(("ages", "nothing"), [("0.00 | 0.00 | 0.00 | 0.00 | 0.00", True), ("0.00 | 0.00 | 0.00 | (50.00) | (50.00)", True), ("100.00 | 0.00 | 0.00 | 0.00 | 100.00", False)])
def test_nothing_open_by_age(ages, nothing):
    assert who_owes.nothing_open_by_age("Current | 1-30 | 31-60 | Over 60 | Total\n" + ages) is nothing


@pytest.mark.parametrize(("own", "checked"), [
    ("I already ticked it to AP.", True), ("It ties out.", True), ("I checked and two are missing.", False), ("Already checked, we owe all of it.", False),
    ("We have checked in.", False), ("The room is checked out.", False),
])
def test_a_statement_a_colleague_checked(own, checked):
    assert who_owes.checked_by_a_colleague(own) is checked


@pytest.mark.parametrize(("own", "theirs_to_send"), [
    ("Nunca recibimos la factura. ¿Me la puede mandar otra vez?", True), ("Pouvez-vous nous renvoyer la facture ?", True),
    ("Adjunto la factura. ¿Me puede enviar el comprobante de pago?", False), ("Veuillez trouver la facture. Pouvez-vous envoyer le règlement ?", False),
    ("Anbei die Rechnung. Können Sie uns eine Bestätigung senden?", False),
])
def test_asked_for_an_invoice_in_another_language(own, theirs_to_send):
    assert who_owes.wants_a_copy_elsewhere(own) is theirs_to_send


THREAD = "Got it.\n\nFrom: me@ours.example\nTo: {to}\nSubject: Invoice 2093\n\nInvoice 2093 is attached.\n"


@pytest.mark.parametrize(("sender", "to", "answers"), [
    ("pat@bayside.example", "Pat Lee <pat@bayside.example>", True),
    ("harbor@bayside.example", "Harbor Lee", True),
    ("accounts@vendor.example", "accounts@ours.example", False),  # a desk's name is anybody's
    ("billing@vendor.example", "billing@other.example", False),
    ("sam@vendor.example", "Pat Lee <pat@bayside.example>", False),
])
def test_an_answer_to_your_own_invoice(sender, to, answers):
    assert who_owes.answers_your_invoice(sender, THREAD.format(to=to), "Got it.") is answers


def test_their_own_email_under_theirs_is_not_yours():
    body = "Following up.\n\nFrom: ann@vendor.example\nTo: ann@vendor.example; me@ours.example\n\nInvoice 7 is attached.\n"
    assert not who_owes.answers_your_invoice("ann@vendor.example", body, "Following up.")


@pytest.mark.parametrize("own", ["Factura adjunta.", "Rechnung im Anhang.", "Your invoice is attached.", "Here is the bill."])
def test_an_invoice_that_is_here_in_any_of_these_words(own):
    assert not _names_no_bill("x", own)


# --- Time ------------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("piece", [
    "1 ", "$1.00 ", "so 5 ", "due by ", "by Friday, ", "deposit ", "deposit\n", "Amount: $1.00\n", "Due date:" + " " * 50, "Account Amount Due\n", "to:x\n", "\n", " ", "current ",
    "a", "1,", "1.000,00 ", "write A1 ", "estimate ", ".", "-", "|", "me puede ", "already checked ", "by 1st as usual ",
])
def test_200_kb_of_one_thing_is_read_quickly(piece):
    text = (piece * (200_000 // len(piece) + 1))[:200_000]
    start = time.process_time()
    asked_sums.asked("x", text, as_of=DAY, letter=True)
    asked_sums.laid_out("x", text, as_of=DAY)
    asked_sums.accounts("x", text, as_of=DAY)
    asked_sums.on_paper("x.pdf", text, as_of=DAY, ours={"alderwood.example"})
    asked_sums.leaves_it_to_you(text)
    plain_bills.worked_out(text[:20_000])
    plain_bills._said_by_itself(text, DAY)
    who_owes.nothing_open_by_age(text)
    who_owes.checked_by_a_colleague(text)
    who_owes.wants_a_copy_elsewhere(text)
    who_owes.answers_your_invoice("ann@vendor.example", "to: ann@vendor.example\n" + text, "")
    _names_no_bill("x", text)
    assert time.process_time() - start < 6


@pytest.mark.parametrize("body", [
    "Sam, the slab is poured. Bill is 6400, half now and half net 30. I'll drop the paper by Friday.",
    "Morning. Gate is hung and latched, total came to 1,850. Net 15 is fine.",
])
def test_a_sum_said_without_its_mark_keeps_the_email_a_bill(body):
    from controller_inbox.classify import _names_no_bill

    assert not _names_no_bill("gate", body)


def test_payment_terms_alone_name_no_bill():
    from controller_inbox.classify import _names_no_bill

    assert _names_no_bill("Terms", "Our invoice terms are 30/70 and the bill is in two parts.")
