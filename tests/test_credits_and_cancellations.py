"""Made-up real credits and cancellations, in a PDF and in the email's own words: a credit is never added up as money to
pay, a vendor's cancellation is said on the bill, an email that only cancels isn't money to pay, and nobody else's word
takes a bill off the list."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from controller_inbox import bills, cancelled, statements
from controller_inbox.demo import make_pdf
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message

TODAY = date(2026, 12, 14)
VENDOR = "ar@acmesupply.example"
DUE = "Due date: January 5, 2027"


@pytest.fixture
def mail(store, settings):
    settings.mailbox = "dana.reed@horizongoods.example"
    settings.timezone = "America/New_York"

    def add(name, body, *, subject="Invoice 4410", sender=VENDOR, day=10, pdf=None):
        files = [] if pdf is None else [RawAttachment(id="a", filename="doc.pdf", content_type="application/pdf", size_bytes=9, content=make_pdf([pdf]))]
        raw = RawMessage(id=name, subject=subject, sender_name="Acme Supply", sender_email=sender, received_at=datetime(2026, 12, day, 15, tzinfo=timezone.utc),
                         body_text=body, body_preview="", has_attachments=bool(files), attachments=files, internet_message_id=f"<{name}@x>", conversation_id=f"c-{name}",
                         threading={"to": [settings.mailbox]})
        return process_message(raw, store, settings, now=datetime(2026, 12, day, 20, tzinfo=timezone.utc))

    return add


def _board(store, settings):
    found = bills.board(store, settings, TODAY)
    return found, {bill["id"]: bill for group in found["groups"] for bill in group["bills"]}


def _titles(store, name):
    return [task.title for task in store.get_email(name).actions]


# --- credits ------------------------------------------------------------------------------------------------------

CREDITS = {
    "total credit CR": ["Total credit: $450.00 CR"],
    "amount due minus": ["Amount due: -$450.00"],
    "total in brackets": ["Total (450.00)"],
    "dollar then brackets": ["Amount Due: $(450.00)"],
    "brackets round the dollar": ["Total: ($450.00)"],
    "trailing minus": ["Total $450.00-"],
    "currency then minus": ["Total USD -450.00"],
    "minus then currency after": ["Total due: -450.00 USD"],
    "credit total": ["Credit total $450.00"],
    "total credit amount": ["Total Credit Amount: $450.00"],
    "amount credited": ["Amount credited $450.00"],
    "total to be credited": ["Total to be credited: $450.00"],
    "total credit due": ["TOTAL CREDIT DUE $450.00"],
    "total credit due to you": ["Total credit due to you: $450.00"],
    "invoice total minus": ["Invoice Total: -$450.00"],
    "balance minus": ["Balance -$450.00"],
    "headed credit memo": ["CREDIT MEMO", "CM-3", "Total $450.00"],
    "headed with number label": ["Credit Memo Number: CM-3", "Total $450.00"],
    "headed credit note no": ["CREDIT NOTE No. CN-7", "Total $450.00"],
}


@pytest.mark.parametrize("lines", CREDITS.values(), ids=CREDITS.keys())
@pytest.mark.parametrize("how", ["pdf", "body"])
def test_a_credit_is_never_added_up(mail, store, settings, lines, how):
    if how == "pdf":
        mail("credit", "Please see attached.", pdf=["Acme Supply", *([] if lines[0].upper().startswith("CREDIT ") and len(lines) >= 2 else ["INVOICE 4410"]), *lines])
    else:
        mail("credit", "\n".join(["Invoice number: 4410", *lines]) if "CREDIT" not in lines[0].upper()[:6] else "\n".join(lines))
    found, rows = _board(store, settings)
    assert found["totals"] == [], rows
    assert not [title for title in _titles(store, "credit") if title.startswith("Code and enter")]


# --- an email that only cancels -----------------------------------------------------------------------------------

ONLY_CANCELS = {
    "has been cancelled": ("Your account", "Invoice 4410 for $900.00 has been cancelled."),
    "please disregard": ("Your account", "Please disregard invoice 4410 for $900.00, it was issued in error."),
    "we have voided": ("Your account", "We have voided invoice 4410 ($900.00)."),
    "no payment is due": ("Your account", "Invoice 4410 for $900.00 has been cancelled - no payment is due."),
    "no payment required": ("Your account", "Invoice 4410 ($900.00) has been voided, no payment is required."),
    "do not pay it": ("Your account", "Invoice 4410 for $900.00 was cancelled, please do not pay it."),
    "nothing to pay": ("Your account", "Invoice 4410 for $900.00 is void, nothing to pay."),
    "please cancel": ("Your account", "Please cancel invoice 4410 for $900.00. It was raised in error."),
    "please void": ("Your account", "Please void invoice 4410 ($900.00)."),
    "we are cancelling": ("Your account", "We are cancelling invoice 4410 for $900.00."),
    "cancellation of, subject": ("Cancellation of invoice 4410", "Amount: $900.00."),
    "cancelled invoice, subject": ("Cancelled invoice 4410", "Amount: $900.00."),
    "voided colon, subject": ("VOID: Invoice 4410", "Amount: $900.00."),
    "number cancelled, subject": ("Invoice 4410 cancelled", "Invoice 4410 for $900.00 has been cancelled."),
}


@pytest.mark.parametrize("subject,body", ONLY_CANCELS.values(), ids=ONLY_CANCELS.keys())
def test_an_email_that_only_cancels_is_not_money_to_pay(mail, store, settings, subject, body):
    mail("void", body, subject=subject)
    found, rows = _board(store, settings)
    assert found["totals"] == [], rows
    assert not [title for title in _titles(store, "void") if title.startswith("Code and enter")]


@pytest.mark.parametrize("subject,body", ONLY_CANCELS.values(), ids=ONLY_CANCELS.keys())
def test_the_vendors_cancellation_is_said_on_the_bill(mail, store, settings, subject, body):
    mail("bill", "Please see attached.", pdf=["Acme Supply", "INVOICE 4410", "Total due $900.00", DUE])
    mail("void", body, subject=subject, day=12)
    _found, rows = _board(store, settings)
    assert rows["bill"]["counted"] and "cancelled" in rows["bill"]["note"], rows["bill"]["note"]


# --- nobody else's word, and words that cancel nothing --------------------------------------------------------------

@pytest.mark.parametrize("sender", ["billing@otherfirm.example", "ar@acrnesupply.example", "ar@acmesupply.example.co"])
@pytest.mark.parametrize("name", ["has been cancelled", "no payment is due", "please cancel", "cancellation of, subject"])
def test_anothers_cancellation_leaves_the_bill_as_it_was(mail, store, settings, sender, name):
    mail("bill", "Please see attached.", pdf=["Acme Supply", "INVOICE 4410", "Total due $900.00", "Payment on hold", DUE])
    before = _board(store, settings)[1]["bill"]
    subject, body = ONLY_CANCELS[name]
    mail("void", body, subject=subject, sender=sender, day=12)
    bill = _board(store, settings)[1]["bill"]
    assert bill["counted"] and "cancel" not in bill["note"].lower() and bill["hold"] == before["hold"], bill["note"]


@pytest.mark.parametrize("words", [
    "If invoice 4410 is cancelled, no payment is due.",
    "Invoice 4410 has not been cancelled, please do not pay it late.",
    "Please cancel invoice 4410's old due date.",
    "Please cancel your payment on invoice 4410.",
    "Please do not cancel invoice 4410.",
    "Do not pay invoice 4410 by check, it has a new due date.",
    "To cancel invoice 4410 we need your written notice.",
    "Cancellation of invoice 4410 is not possible.",
    "We are cancelling invoice 4410's late fee.",
    "Invoice 4410 is still open, no payment is due until January.",
])
def test_words_that_cancel_nothing(words):
    number = cancelled.pattern("4410")
    assert not cancelled.takes_back("4410", "Your account", words, []), words
    assert number.search(words)


# --- the statement check ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("subject,body", ONLY_CANCELS.values(), ids=ONLY_CANCELS.keys())
def test_the_statement_check_does_not_ask_for_a_cancelled_invoice(mail, store, settings, subject, body):
    mail("hello", "Nothing of note.", subject="Hello", day=1)
    mail("void", body.replace("4410", "AC-4410"), subject=subject.replace("4410", "AC-4410"), day=8)
    statement = ["Acme Supply", "STATEMENT OF ACCOUNT", ["Invoice", "Date", "Balance"], ["AC-4410", "12/03/2026", "900.00"], ["Total Due", "", "$900.00"]]
    email = mail("stmt", "Our statement of account is attached.", subject="Statement", day=10, pdf=statement)
    (row,) = statements.check(store, settings, store.get_email(email.id), TODAY)["rows"]
    assert row["state"] == "look" and "cancelled" in row["text"], row


# --- the new wordings in a bill that is still owed ----------------------------------------------------------------

HONEST = {
    "credit amount taken off": (["Charges $1,800.00", "Total credit amount -$900.00", "Total due $900.00"], "Please see attached."),
    "credit due taken off": (["Charges $1,800.00", "Total credit due $900.00", "Amount due $900.00"], "Please see attached."),
    "do not pay it twice": (["Total due $900.00"], "Invoice 4410 for $900.00 is attached. Please do not pay it twice."),
    "cancel a payment": (["Total due $900.00"], "Please cancel your standing order. Invoice 4410 for $900.00 is attached."),
    "please cancel its discount": (["Total due $900.00"], "Please cancel invoice 4410's discount."),
    "cancelling the late fee": (["Total due $900.00"], "We are cancelling invoice 4410's late fee."),
}


@pytest.mark.parametrize("lines,body", HONEST.values(), ids=HONEST.keys())
def test_the_new_wordings_leave_an_owed_bill_owed(mail, store, settings, lines, body):
    mail("bill", body, pdf=["Acme Supply", "INVOICE 4410", *lines, DUE])
    found, rows = _board(store, settings)
    assert rows["bill"]["counted"] and "cancel" not in rows["bill"]["note"].lower(), rows["bill"]["note"]
    assert found["totals"] == ["$900.00"]


@pytest.mark.parametrize("body", [
    "Invoice HB-77 is cancelled and will be reissued.",
    "Invoice HB-77 has been cancelled and will be re-issued shortly.",
    "Please disregard our previous invoice HB-77.",
    "Please ignore the earlier invoice HB-77.",
])
def test_cancelled_and_reissued_or_a_previous_invoice_is_read(body):
    assert cancelled.takes_back("HB-77", "Invoice HB-77", body, [])


@pytest.mark.parametrize("body", [
    "Invoice HB-77 will be cancelled and will be reissued.",
    "Invoice HB-77 is cancelled and will be reissued if you agree.",
    "Is invoice HB-77 cancelled and will be reissued?",
    "Please do not disregard our previous invoice HB-77.",
])
def test_a_cancellation_that_is_not_sure_is_still_none(body):
    assert not cancelled.takes_back("HB-77", "Invoice HB-77", body, [])
