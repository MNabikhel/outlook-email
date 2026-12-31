"""What people at the user's own company wrote about paying a bill (pay_word.py), and the holds and OKs set by hand."""

from __future__ import annotations

import csv
import html
import io
import time
from datetime import date, datetime, timedelta, timezone
from urllib.parse import unquote

import pytest

from controller_inbox import bills, fraud, memo, pay_word, services
from controller_inbox.demo import make_pdf
from controller_inbox.models import DocumentType, RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from helpers import PAGE

TODAY = date(2026, 12, 21)  # a Monday
NOW = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)
DANA = "dana@ridgeline.example"
MIKE = ("Mike Reyes", "mike@ridgeline.example")
MARCUS = ("Marcus Webb", "marcus@ridgeline.example")
CARLA = ("Carla Nguyen", "carla@ridgeline.example")
CONCRETE = ("Tri-County Concrete", "ar@tricounty.example")


def _mail(store, settings, name, subject, body, *, sender=MIKE, days=1.0, reply_to="", answers="", to=DANA, files=(), now=NOW, **more):
    raw = RawMessage(
        id=name, subject=subject, sender_name=sender[0], sender_email=sender[1], received_at=NOW - timedelta(days=days), body_text=body, body_preview="",
        has_attachments=bool(files), attachments=list(files), internet_message_id=f"<{name}@x>", reply_to=reply_to,
        threading={"to": [to], **({"in_reply_to": f"<{answers}@x>"} if answers else {})}, **more,
    )
    return process_message(raw, store, settings, now=now)


def _bill(store, settings, number="TCC-20418", amount="6,315.00", *, sender=CONCRETE, days=5.0, due="December 23, 2026", name="", files=(), **more):
    due_line = f"\nDue date: {due}" if due else ""
    return _mail(store, settings, name or f"bill-{number}", f"Invoice {number}", f"Invoice number: {number}\nAmount due: ${amount}{due_line}", sender=sender, days=days, files=files, **more)


def _page(store, settings, today=TODAY):
    found = bills.board(store, settings, today)
    return found, {bill["invoice"]: bill for group in found["groups"] for bill in group["bills"]}


def _states(store, settings):
    """{invoice: "hold", "ok", "wrote" or ""} for the bills to pay."""
    return {number: next((kind for kind in ("hold", "ok", "wrote") if bill[kind]), "") for number, bill in _page(store, settings)[1].items()}


def test_a_copy_of_a_bill_marked_done_stays_out_of_the_total(store, settings):
    _bill(store, settings)
    _bill(store, settings, days=1, name="copy")
    assert _page(store, settings)[0]["totals"] == ["$6,315.00"]
    services.mark_done(store, "bill-TCC-20418", True)
    found, rows = _page(store, settings)
    assert found["totals"] == [] and rows["TCC-20418"]["note"] == "Another copy of one you marked done: not added up"


@pytest.mark.parametrize("number", ["NO-1604", "IN-1604", "NO-77045", "TAX-3310", "PART-3310", "VOID-3310"])
def test_a_number_whose_letters_read_as_a_word_is_found(store, settings, number):
    _bill(store, settings, number)
    _mail(store, settings, "ok", "Payment run", f"OK to pay {number}.", days=3)
    assert _states(store, settings) == {number: "ok"}
    _mail(store, settings, "stop", "Payment", f"Please hold payment on {number} until they fix the delivery.", days=2)
    found, rows = _page(store, settings)
    assert rows[number]["hold"] and found["totals"] == [] and found["asks"] == []
    _mail(store, settings, "over", "Payment", f"The hold on {number} is over.", days=1)
    assert not _page(store, settings)[1][number]["hold"]


def test_such_a_number_of_two_vendors_is_asked_about(store, settings):
    _bill(store, settings, "NO-1604")
    _bill(store, settings, "NO-1604", "90.00", sender=("Nordic Tile", "ar@nordictile.example"), name="nordic")
    _mail(store, settings, "stop", "Payment", "Please hold payment on NO-1604.", days=2)
    found, _rows_ = _page(store, settings)
    assert len(found["asks"]) == 1 and found["on_hold"]["count"] == 0


def test_a_hold_on_a_vendor_goes_on_all_their_bills_with_one_answer(store, settings):
    from fastapi.testclient import TestClient

    from controller_inbox.web import create_app

    lakeside = ("Lakeside Tooling", "billing@lakeside.example")
    for number in ("55120", "55140"):
        _bill(store, settings, number, sender=lakeside)
    _bill(store, settings, "HM-3318", sender=("Harbor Steel", "ar@harbor.example"))
    _mail(store, settings, "stop", "Lakeside", "Please hold off paying Lakeside for now.")
    (ask,) = _page(store, settings)[0]["asks"]
    assert {bill["id"] for bill in ask["all"]} == {"bill-55120", "bill-55140"}
    client = TestClient(create_app(settings, store), headers=PAGE)
    assert services.mark_paying(store, settings, "stop", "all", "hold", TODAY, note_id="stop") == "bill-all-on-hold"
    found, rows = _page(store, settings)
    assert found["asks"] == [] and {number for number, bill in rows.items() if bill["hold"]} == {"55120", "55140"}
    assert "Mike Reyes" in rows["55120"]["hold"]["line"] and found["on_hold"]["count"] == 2
    refused = client.post("/api/bills/pay", json={"id": "stop", "bill": "all", "state": "hold", "note": "stop"})
    assert refused.status_code == 400


# Reading one email -----------------------------------------------------------------------------------------------

NOT_AN_OK = [
    "Is this OK to pay?", "Is this ok to pay", "OK, but wait for the waiver", "ok to pay once we get the waiver", "Need Theo's ok to pay", "Approved except 7703", "Ok.", "Good to go.", "Fine by me",
    "The pump truck was approved in the field.", "Ok to pay after you take out the $500 backcharge for the broken window.", "Yes, approved but short pay it by $500 for cleanup.", "Did Mike approve this?",
    "Has this been approved for payment?", "All approved except 7703, that one isn't mine.", "Approved for payment, 80% only. Balance when touch-up is done.", "OK to pay. Wrong job on it though, should be 2425.",
    "Theo has to approve this one, not me.", "Batch looks good, approved. Please pull Harbor out though.", "Not my job. Send to Carla for approval.", "Needs to be approved by Theo.", "Let me know when it's ok to pay.",
    "Mike has to say ok to pay first.", "I don't think this is ok to pay.", "The approved amount was $4,000.", "Per the approved schedule of values this is over.", "Has Mike said ok to pay? If so, good to go.",
    "Waiting on Theo's ok to pay.", "I'd be fine to pay half.", "Ok to pay the 19,800 line, leave the rest.", "OK to pay less 10% retainage", "Was approved by the bank.", "Approved. Please also send me the lien waiver.",
    "If Theo is good with it, ok to pay.", "Good to go on my end, check w/ Theo", "Ok to pay? I thought we agreed to wait.", "I will approve it tomorrow.", "I need to approve this one.",
    "Never got the approval, so ok to pay is not from me", "We've yet to get an ok to pay from Theo.", "Theo gave the ok to pay.", "Ask Mike for an ok to pay", "ok to pay with a deduct of 500", "Approved pending backup",
    "The PO was approved for payment terms net 45", "approved as noted", "Approved as revised by Denise", "They should be good to go now.", "ok to pay the freight", "ok to pay when funded",
    "OK to pay upon receipt of the W-9", "Approved for the amount on the PO", "Approved to $10,000", "ok to pay net of retainage", "Approved for submission to the owner", "Good to go as long as Tony signs", "approved by accident",
    "okay to pay, but hold 10%", "OK to pay, less the backcharge.", "I approve of the concept", "I approved the substitution", "Approved, 5% retained", "ok to pay job 2418 portion", "Please pay close attention to this one",
    # And fresh ones, written after the rules.
    "OK to pay Freight", "OK TO PAY THE FREIGHT", "Approved. This is a duplicate of last month's.", 'Vera wrote "ok to pay"', "'ok to pay' - Vera", "Vera: OK to pay", "OK to pay?!", "ok to pay ... I think", "OK to pay the materials",
    "Approved in error, sorry.", "OK to pay. Actually stop, they billed us double.", "Theo said it is ok to pay", "OK to pay. Any questions call me.", "Not OK to pay", "Disapproved.", "I haven't approved it.",
    "Unless Tony objects, please pay.", "OK to pay without the tax", "Looks like the wrong vendor, please pay the right one.", "Approved the PTO for Friday.", "Please pay attention: 7703 is wrong.",
]
AN_OK = [
    "OK to pay TCC-20418. Code it to 2418 03-300. The pump truck was approved in the field.", "Approved. Job 2433, code 31-200.", "Dana - OK to pay, please code to 6410 trade shows.", "Approved, thanks.",
    "ok to pay", "Yes, OK to pay. Thanks", "Okay to pay - job 2425, 05-120", "ok to pay $18,640.00 against PO 24-1187", "Yep, approved.", "Good to pay. Mike", "It is okay to pay this invoice from Harbor.", "I approve",
    "Ok to pay.\n\nTheo Marsh\nProject Manager\nBrightline Builders | 512-555-0134", "Hi Dana,\n\nApproved. Please code to 24-118 / 03-300.\n\nThanks,\nTheo", "Please release payment",
    "OK to pay TCC-20418.\n\nThis message may contain confidential information. If you are not the intended recipient, please do not process it and delete it.",
]
A_STOP = [
    "Dana, please hold Harbor invoice 55163. They billed us for the lift after we called it off rent on 11/28. Disputing $1,145.00 with Janet.", "Dan,\n\nDon't pay RC-2207 in full. Hold it until we hear back.",
    "Dan, don't release Ridgeline RC-2219 until we have their lien waiver for Job 24-131.", "Not ok to pay yet. Tony is still walking the punch list.", "I can't approve this until the change order is signed.",
    "Reject this one please, it needs a PO on it.", "Hold off on 4471 for Harbor. 4472 is fine to pay.", "7701 and 7702 approved. 7703 hold for now.", "Send it back.", "Sit on it for now.", "Stop payment on this please.",
    "Not approved.", "Can you hold this one until Monday?", "Can you put this on hold?", "Put Harbor on hold please, they double billed.", "Pls hold payment", "We can't pay this without a W-9.", "Do not pay this invoice!!",
    "Leave this one off the check run", "not cleared for payment", "Don\u2019t cut this check yet", "Please do not process.", "Hold on paying Harbor",
]
NO_STOP = [
    "Please hold Thursday 2pm for the close meeting.", "Hold on, let me check with Tony.", "Please don't hold their check.", "Don't pay the landlord twice like last year :)", "Do not hold this up, they need to be paid by Friday.",
    "I'm on hold with the bank.", "I am holding my breath", "Do we hold this?", "Hold tight, I'm checking", "The approved vendor list for 2027 is attached. Hold on to it.", "Let me know if this is not approved.",
    "OK to pay.\n\nIf you are not the intended recipient, do not process this message.",
]


def _kinds(body, subject="RE: Invoice 9"):
    return {said.kind for said in pay_word.read(subject, body)}


@pytest.mark.parametrize("body", NOT_AN_OK)
def test_nothing_is_called_an_ok_that_is_not(body):
    assert "ok" not in _kinds(body)


@pytest.mark.parametrize("body", AN_OK)
def test_a_plain_ok_is_read(body):
    assert "ok" in _kinds(body) and "hold" not in _kinds(body)


@pytest.mark.parametrize("body", A_STOP)
def test_a_stop_is_read(body):
    assert "hold" in _kinds(body)


@pytest.mark.parametrize("body", NO_STOP)
def test_not_every_hold_is_about_paying(body):
    assert "hold" not in _kinds(body)


@pytest.mark.parametrize("body", ["Please take 55163 off hold.", "You can lift the hold on this.", "You can release the hold on 55163, Janet sent the credit."])
def test_a_hold_that_is_over_is_read(body):
    assert _kinds(body) == {"lift"}
    assert _kinds("Don't release the hold yet.") == {"wrote"}


QUOTE = "\n\nFrom: Tri-County <ar@tricounty.example>\nSent: Monday, December 14, 2026\nTo: Dana\nSubject: Invoice\n\n"


def test_only_what_they_typed_counts():
    assert _kinds("See below." + QUOTE + "OK to pay TCC-20418.") == set()
    assert _kinds("Thanks!\n\n> Please hold this invoice.") == set()
    assert _kinds(QUOTE.strip() + "\n\nApproved for payment. Please do not hold it.", "FW: Invoice TCC-20418") == set(), "a bare forward is the vendor's words"
    assert "ok" not in _kinds("Approved." + QUOTE + "Can you approve holding this until January?")
    assert "ok" in _kinds("Approved, thanks." + QUOTE + "Please approve the final invoice, HM-3318")


def test_the_words_are_a_piece_of_the_email():
    for body in ("Dan,\r\n\r\nDon\u2019t pay RC-2207 in\u00a0full. They billed 110 CY.", "Hi,\nOK to pay TCC-20418.\nMike"):
        for said in pay_word.read("RE: x", body):
            assert said.words in body


def test_a_long_note_is_quick():
    for text in ("a " * 100_000, "1-" * 100_000, "hold " * 40_000, "hold-1-" * 30_000, "\n" * 200_000, "ok to pay " * 20_000, " " * 200_000, "approved, " * 20_000, ". " * 100_000):
        started = time.process_time()
        assert "ok" not in _kinds(f"x\n{text}\nok to pay")
        # About a second at the most on a fast computer, however long it is; one that grows with the square takes minutes.
        assert time.process_time() - started < 5, text[:12]


# Whose mail counts -----------------------------------------------------------------------------------------------


def test_an_ok_and_a_hold_are_shown_with_who_and_when(store, settings):
    _bill(store, settings)
    _bill(store, settings, "RC-2207", "22,750.00", sender=("Ridgeline Concrete AR", "ar@rconcrete.example"))
    _mail(store, settings, "ok", "RE: Invoice TCC-20418", "OK to pay TCC-20418. Code it to 2418 03-300.", days=2)
    _mail(store, settings, "stop", "RE: Invoice RC-2207", "Don't pay RC-2207 in full. They billed 110 CY.", sender=MARCUS, days=3)
    found, by = _page(store, settings)
    assert by["TCC-20418"]["ok"]["line"] == 'Mike Reyes said OK in an email, Dec 19: "OK to pay TCC-20418."' and by["TCC-20418"]["ok"]["email_id"] == "ok"
    assert by["RC-2207"]["hold"]["line"] == 'On hold: Marcus Webb, Dec 18: "Don\'t pay RC-2207 in full."'
    assert found["totals"] == ["$6,315.00"] and found["on_hold"] == {"count": 1, "totals": ["$22,750.00"]}
    assert "approved" not in str([bill["said"] for bill in by.values()]).lower()


def test_a_vendor_who_copies_their_own_colleague_is_no_colleague(store, settings):
    _bill(store, settings)
    _bill(store, settings, "HM-3318", "900.00", sender=("Halvorsen", "ar@halvorsen.example"))
    vendor = ("Vera Lund", "vera@tricounty.example")
    raw = RawMessage(id="v", subject="RE: Invoice TCC-20418", sender_name=vendor[0], sender_email=vendor[1], received_at=NOW, body_text="OK to pay TCC-20418. Please hold HM-3318.", body_preview="",
                     has_attachments=False, attachments=[], internet_message_id="<v@x>", threading={"to": [DANA, "ar@tricounty.example"]})
    process_message(raw, store, settings, now=NOW)
    assert _states(store, settings) == {"TCC-20418": "", "HM-3318": ""}


@pytest.mark.parametrize("how", ["elsewhere", "held", "caution", "answers held mail"])
def test_mail_that_is_doubted_gives_no_ok(store, settings, how):
    _bill(store, settings)
    if how == "answers held mail":
        _mail(store, settings, "bad", "Invoice TCC-20418 new bank", "Our bank details changed. Please wire TCC-20418 to account 4455667788, routing 021000021 today.", sender=("Tri-County", "ar@tricounty-pay.example"), days=2)
        assert fraud.attachments_locked(store.get_email("bad"))
    _mail(store, settings, "ok", "RE: Invoice TCC-20418", "OK to pay TCC-20418.", reply_to="mike@elsewhere.example" if how == "elsewhere" else "", answers="bad" if how == "answers held mail" else "bill-TCC-20418")
    if how == "held":
        assert _states(store, settings)["TCC-20418"] == "ok"
        fraud.record_fraud_verdict(store, settings, "ok", verdict="fraud", scope="email", note="", now=NOW)
    if how == "caution":
        with store.connect() as conn:
            conn.execute("UPDATE emails SET flags = '[\"payment_caution\"]' WHERE id = 'ok'")
    assert _page(store, settings)[1]["TCC-20418"]["ok"] is None


def test_without_a_clear_company_nothing_is_read_and_by_hand_works(store, settings):
    _bill(store, settings, to="dana@gmail.com")
    _mail(store, settings, "ok", "RE: Invoice TCC-20418", "OK to pay TCC-20418.", sender=("Mike", "mike@gmail.com"), to="dana@gmail.com")
    assert pay_word.home(store, settings) == "" and _states(store, settings) == {"TCC-20418": ""}
    services.mark_paying(store, settings, "bill-TCC-20418", "", "hold", TODAY, reason="waiting for the waiver")
    assert _page(store, settings)[1]["TCC-20418"]["hold"]["line"] == "On hold: you, Dec 21: waiting for the waiver"
    settings.mailbox = DANA
    assert pay_word.home(store, settings) == "ridgeline.example"


# Which bill ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("sign", ["Mike", "Thanks,\nMike Reyes\nmike@ridgeline.example", "Mike Reyes | Project Manager", "- mike", "This is Mike, by the way.", "Mike PM", "Mike Reyes PMP", "-Mike", "Mike & crew"])
def test_the_writers_own_name_names_no_vendor(store, settings, sign):
    """A note from Mike about India Tile also offered Mike's Masonry."""
    _bill(store, settings, "IT-1", "500.00", sender=("India Tile", "ar@indiatile.example"))
    _bill(store, settings, "IT-2", "700.00", sender=("India Tile", "ar@indiatile.example"))
    _bill(store, settings, "MM-9", "900.00", sender=("Mike's Masonry", "ar@mikesmasonry.example"))
    _bill(store, settings, "RS-4", "950.00", sender=("Reyes Supply", "ar@reyessupply.example"))
    _mail(store, settings, "n", "Tile", f"India Tile shorted us. Don't pay them yet.\n\n{sign}")
    asks = _page(store, settings)[0]["asks"]
    assert [sorted(bill["id"] for bill in ask["bills"]) for ask in asks] == [["bill-IT-1", "bill-IT-2"]], asks


@pytest.mark.parametrize("said, bill", [("Mike's Masonry", "MM-9"), ("Reyes Supply", "RS-4"), ("Reyes supply", "RS-4")])
def test_a_vendor_with_the_writers_name_is_still_named(store, settings, said, bill):
    _bill(store, settings, "MM-9", "900.00", sender=("Mike's Masonry", "ar@mikesmasonry.example"))
    _bill(store, settings, "RS-4", "950.00", sender=("Reyes Supply", "ar@reyessupply.example"))
    _mail(store, settings, "n", "Friday", f"{said} shorted us. Don't pay them yet.\n\nMike Reyes")
    asks = _page(store, settings)[0]["asks"]
    assert [[row["id"] for row in ask["bills"]] for ask in asks] == [[f"bill-{bill}"]], asks


def test_a_number_of_digits_needs_more_to_go_by(store, settings):
    _bill(store, settings, "77120", "6,315.00", sender=("Granite Supply", "ar@granite.example"))
    _bill(store, settings, "2433", "80.00", sender=("Bayou Rental", "ar@bayou.example"))
    _mail(store, settings, "a", "FW: Granite", "OK to pay 77120, job 2433.")
    assert _states(store, settings) == {"77120": "ok", "2433": ""}
    _mail(store, settings, "b", "Checks", "Please hold invoice 2433.")
    assert _states(store, settings)["2433"] == "hold"


def test_a_number_without_its_letters_is_that_bill_in_its_conversation_only(store, settings):
    _bill(store, settings)
    _mail(store, settings, "a", "Friday", "OK to pay 20418.")
    assert _states(store, settings) == {"TCC-20418": ""}
    _mail(store, settings, "b", "RE: your invoice", "OK to pay 20418.", answers="bill-TCC-20418")
    assert _states(store, settings) == {"TCC-20418": "ok"}


def test_each_number_in_one_note_goes_to_its_bill(store, settings):
    for number in ("7701", "7702", "7703"):
        _bill(store, settings, number, f"{number}.00", sender=("Apex Plumbing", "ar@apexplumbing.example"))
    _mail(store, settings, "n", "RE: Invoices for December - Apex Plumbing", "7701 and 7702 approved.\n7703 hold for now.")
    states = _states(store, settings)
    assert states["7703"] == "hold" and "ok" not in states.values(), "a word of doubt in the note: no OK from it"
    _mail(store, settings, "m", "RE: Invoices for December - Apex Plumbing", "OK to pay 7701 and 7702.", days=0.5)
    assert _states(store, settings) == {"7701": "ok", "7702": "ok", "7703": "hold"}


def test_an_ok_without_a_number_is_for_the_only_bill_of_its_conversation(store, settings):
    _bill(store, settings)
    _bill(store, settings, "HM-3318", "900.00", sender=("Halvorsen", "ar@halvorsen.example"))
    _mail(store, settings, "ok", "RE: your email", "OK to pay.", answers="bill-TCC-20418")
    assert _states(store, settings) == {"TCC-20418": "ok", "HM-3318": ""}
    _mail(store, settings, "loose", "Bills", "OK to pay.")
    assert _states(store, settings)["HM-3318"] == ""


@pytest.mark.parametrize("subject, body", [
    ("RE: Invoice TCC-20418", "OK to pay HM-3318."),  # another number than the conversation's
    ("RE: your email", "OK to pay both."),
    ("RE: your email", "OK to pay. Same as HM-3318 last month."),
    ("RE: Invoice HM-3318", "OK to pay."),  # its subject names another invoice than its conversation
    ("RE: Invoice TCC-20418", "Approved $900.00"),
    ("RE: Invoice TCC-20418", "OK to pay 5,000"),
    ("RE: Invoice TCC-20418", "OK to pay \u20ac6,315.00"),
    ("RE: Invoice TCC-20418 - $9,999.00", "OK to pay."),
])
def test_an_ok_that_may_be_for_something_else_is_none(store, settings, subject, body):
    _bill(store, settings)
    _mail(store, settings, "ok", subject, body, answers="bill-TCC-20418")
    assert _states(store, settings) == {"TCC-20418": "wrote"}


def test_an_ok_in_a_conversation_with_another_invoice_is_for_neither_unless_it_says_which(store, settings):
    _bill(store, settings)
    file = RawAttachment(id="f", filename="Invoice_TCC-20555.txt", content_type="text/plain", size_bytes=90, content=b"INVOICE\nInvoice number: TCC-20555\nAmount due: $700.00\nDue date: December 24, 2026\n")
    _mail(store, settings, "second", "RE: Invoice TCC-20418", "And one more.", sender=CONCRETE, days=4, answers="bill-TCC-20418", files=[file])
    _mail(store, settings, "ok", "RE: your email", "OK to pay.", answers="second")
    assert "ok" not in _states(store, settings).values()
    services.mark_done(store, "second", True)
    assert "ok" not in _states(store, settings).values(), "also when the other is dealt with already"
    _mail(store, settings, "ok2", "RE: your email", "OK to pay TCC-20418.", answers="second")
    assert _states(store, settings) == {"TCC-20418": "ok"}


def test_an_ok_that_fits_two_amounts_goes_to_neither_and_a_hold_to_both(store, settings):
    _bill(store, settings, days=6)
    _bill(store, settings, amount="7,000.00", name="again")
    _mail(store, settings, "ok", "RE: Invoice TCC-20418", "OK to pay TCC-20418.")
    rows = [bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]]
    assert [bool(bill["ok"]) for bill in rows] == [False, False] and all(bill["wrote"] for bill in rows)
    _mail(store, settings, "stop", "RE: Invoice TCC-20418", "Please hold TCC-20418.")
    assert bills.board(store, settings, TODAY)["on_hold"]["count"] == 2


def test_an_ok_older_than_the_bill_does_not_count_but_in_its_own_email(store, settings):
    _mail(store, settings, "ok", "Tri-County", "OK to pay TCC-20418.", days=9)
    _bill(store, settings)
    assert _states(store, settings) == {"TCC-20418": "wrote"}
    pdf = RawAttachment(id="f", filename="Invoice_90233.txt", content_type="text/plain", size_bytes=90, content=b"Bright Signal LLC\nINVOICE\nInvoice number: 90233\nAmount due: $1,200.00\nDue date: December 24, 2026\n")
    _mail(store, settings, "own", "FW: Bright Signal invoice 90233", "Dana - OK to pay, please code to 6410 trade shows.", files=[pdf])
    assert _states(store, settings)["90233"] == "ok"


def test_another_copy_of_a_bill_has_what_was_said_of_the_first(store, settings):
    _bill(store, settings, days=9)
    _mail(store, settings, "stop", "RE: Invoice TCC-20418", "Please hold this.", days=8, answers="bill-TCC-20418")
    _bill(store, settings, name="second", days=2)
    found, _by = _page(store, settings)
    assert found["count"] == 0 and found["on_hold"] == {"count": 1, "totals": ["$6,315.00"]}
    assert len(next(group for group in found["groups"] if group["key"] == "hold")["bills"]) == 2


# A hold that names no bill here ----------------------------------------------------------------------------------


def test_a_hold_on_a_bill_not_here_asks_and_offers_no_other_number(store, settings):
    _bill(store, settings, "55120", "400.00", sender=("Harbor Rental", "ar@harbor.example"))
    _mail(store, settings, "stop", "Harbor", "Dana, please hold Harbor invoice 55163.")
    found, by = _page(store, settings)
    assert by["55120"]["hold"] is None and [(ask["id"], ask["bills"]) for ask in found["asks"]] == [("stop", [])]
    assert found["asks"][0]["line"] == 'Mike Reyes, Dec 20: "Dana, please hold Harbor invoice 55163."'


def test_a_hold_by_vendor_and_amount_asks_which_and_goes_on_the_one_you_pick(store, settings):
    _bill(store, settings, "SC-2418-07", "41,900.00", sender=("Summit Electrical", "ar@summit.example"))
    _bill(store, settings)
    _mail(store, settings, "stop", "Lien waiver missing for Summit pay app 6", "Dan, please hold Summit's check for pay app 6 ($41,900.00) on job 2418 until we get their unconditional waiver for pay app 5.", sender=CARLA)
    found, by = _page(store, settings)
    assert by["SC-2418-07"]["hold"] is None and [bill["id"] for bill in found["asks"][0]["bills"]] == ["bill-SC-2418-07"]
    assert services.mark_paying(store, settings, "bill-SC-2418-07", found["asks"][0]["bills"][0]["key"], "hold", TODAY, note_id="stop") == "bill-on-hold"
    found, by = _page(store, settings)
    assert found["asks"] == [] and by["SC-2418-07"]["hold"]["who"] == "Carla Nguyen" and by["SC-2418-07"]["hold"]["email_id"] == "stop"
    assert by["SC-2418-07"]["hold"]["line"].startswith("On hold: Carla Nguyen, Dec 20: \"Dan, please hold Summit's check")
    _mail(store, settings, "ok", "Summit", "OK to pay SC-2418-07.", sender=CARLA, days=0.2)
    assert _states(store, settings)["SC-2418-07"] == "ok", "her own OK ends it"


def test_what_is_not_asked(store, settings):
    _bill(store, settings, "55163", "400.00", sender=("Harbor Rental", "ar@harbor.example"))
    services.mark_done(store, "bill-55163", True)
    _bill(store, settings)
    _mail(store, settings, "dealt", "Harbor", "Please hold Harbor invoice 55163.")
    _mail(store, settings, "old", "Harbor", "Please hold Harbor invoice 99887.", days=50)
    _mail(store, settings, "row", "Harbor", "Still disputing 99888 with Janet.")
    _mail(store, settings, "meet", "Thursday", "Please hold this Thursday for the close meeting.")
    assert bills.board(store, settings, TODAY)["asks"] == []
    _mail(store, settings, "check", "Tri-County", "We need to void check 10502 and stop payment on it.")
    assert bills.board(store, settings, TODAY)["asks"] == []
    _mail(store, settings, "real", "Harbor", "Please hold Harbor invoice 99889.")
    assert [ask["id"] for ask in bills.board(store, settings, TODAY)["asks"]] == ["real"]
    assert services.mark_paying(store, settings, "real", "", "not", TODAY) == "bill-none"
    assert bills.board(store, settings, TODAY)["asks"] == []
    services.mark_paying(store, settings, "real", "", "undo", TODAY)
    assert [ask["id"] for ask in bills.board(store, settings, TODAY)["asks"]] == ["real"]


# What stands, and the totals -------------------------------------------------------------------------------------


@pytest.mark.parametrize("due", ["December 23, 2026", "November 1, 2026", ""])
def test_a_bill_on_hold_leaves_the_weeks_and_has_its_own_sum(store, settings, due):
    _bill(store, settings, due=due)
    _bill(store, settings, "HM-3318", "900.00", sender=("Halvorsen", "ar@halvorsen.example"))
    services.mark_paying(store, settings, "bill-TCC-20418", "", "hold", TODAY)
    found, by = _page(store, settings)
    assert found["totals"] == ["$900.00"] and found["count"] == 1 and found["on_hold"]["totals"] == ["$6,315.00"]
    assert by["TCC-20418"]["group"] == "hold" and not bills.is_owed(by["TCC-20418"])
    services.clear_old_bills(store, settings, TODAY)
    assert _page(store, settings)[0]["on_hold"]["count"] == 1, "not marked done with the long past due"


def test_only_the_one_who_stopped_it_ends_it_by_an_ok(store, settings):
    _bill(store, settings)
    _mail(store, settings, "early", "RE: Invoice TCC-20418", "OK to pay TCC-20418.", sender=CARLA, days=4)
    _mail(store, settings, "stop", "RE: Invoice TCC-20418", "Please hold TCC-20418.", sender=MARCUS, days=3)
    assert _states(store, settings) == {"TCC-20418": "hold"}, "a hold after an OK wins"
    _mail(store, settings, "carla", "RE: Invoice TCC-20418", "OK to pay TCC-20418.", sender=CARLA, days=2)
    bill = _page(store, settings)[1]["TCC-20418"]
    assert bill["hold"] and bill["ok"] is None
    assert bill["said"][-1]["line"].endswith("That is after Marcus Webb's hold: still on hold until Marcus Webb says OK or you lift it.")
    _mail(store, settings, "marcus", "RE: Invoice TCC-20418", "OK to pay TCC-20418.", sender=MARCUS, days=1)
    assert _states(store, settings) == {"TCC-20418": "ok"}
    _mail(store, settings, "again", "RE: Invoice TCC-20418", "Do not pay TCC-20418.", sender=MARCUS, days=0.9)
    assert _states(store, settings) == {"TCC-20418": "hold"}
    _mail(store, settings, "over", "RE: Invoice TCC-20418", "You can take TCC-20418 off hold.", sender=CARLA, days=0.8)
    assert _states(store, settings) == {"TCC-20418": ""}, "the OK from before the hold doesn't come back with its end"


def test_your_lift_ends_what_you_saw_and_not_a_later_stop(store, settings):
    _bill(store, settings)
    _mail(store, settings, "stop", "RE: Invoice TCC-20418", "Please hold TCC-20418.", sender=MARCUS, days=3)
    with store.connect() as conn:
        conn.execute("UPDATE emails SET created_at = '2026-01-01T00:00:00'")  # read long before you looked
    services.mark_paying(store, settings, "bill-TCC-20418", "", "lifted", TODAY)
    assert _states(store, settings) == {"TCC-20418": ""}
    _mail(store, settings, "late", "RE: Invoice TCC-20418", "Do not pay TCC-20418.", sender=CARLA, days=2)
    with store.connect() as conn:  # sent before you lifted it, and read by CloseDesk after
        conn.execute("UPDATE emails SET created_at = '2099-01-01T00:00:00' WHERE id = 'late'")
    assert _page(store, settings)[1]["TCC-20418"]["hold"]["who"] == "Carla Nguyen"


def test_marks_by_hand(store, settings):
    _bill(store, settings)
    mark = lambda state, **more: services.mark_paying(store, settings, "bill-TCC-20418", "", state, TODAY, **more)  # noqa: E731
    mark("hold")
    assert _page(store, settings)[1]["TCC-20418"]["hold"]["line"] == "On hold: you, Dec 21"
    mark("ok", who="Mike Reyes", day="2026-12-15", reason="by phone, job 2418")
    bill = _page(store, settings)[1]["TCC-20418"]
    assert bill["ok"]["line"] == "You noted an OK from Mike Reyes, Dec 15: by phone, job 2418" and bill["hold"] is None and bill["group"] == "this_week"
    assert bill["undo"] == {"id": "bill-TCC-20418", "bill": bill["key"]}
    assert services.mark_paying(store, settings, bill["undo"]["id"], bill["undo"]["bill"], "undo", TODAY) == "bill-undone"
    assert _states(store, settings) == {"TCC-20418": "hold"}
    for bad, notice in (({"who": " "}, "bill-who"), ({"who": "Mike", "day": "2026-12-22"}, "bill-day"), ({"who": "Mike", "day": "soon"}, "bill-day")):
        with pytest.raises(services.Invalid) as refused:
            mark("ok", **bad)
        assert refused.value.notice == notice
    with pytest.raises(services.Invalid):
        mark("approved")
    with pytest.raises(services.Missing):
        services.mark_paying(store, settings, "gone", "", "hold", TODAY)
    _bill(store, settings)  # read again
    assert _states(store, settings) == {"TCC-20418": "hold"}
    store.clear_mail()
    assert store.pay_marks() == []


def test_a_held_email_shows_nothing_and_takes_no_mark(store, settings):
    email = _bill(store, settings)
    fraud.record_fraud_verdict(store, settings, email.id, verdict="fraud", scope="email", note="", now=NOW)
    _mail(store, settings, "ok", "RE: Invoice TCC-20418", "OK to pay TCC-20418.")
    held = bills.board(store, settings, TODAY)["held"][0]
    assert held["ok"] is None and held["said"] == [] and bills.paying(store, settings, store.get_email(email.id), TODAY) == []
    for state in ("hold", "ok", "lifted"):
        with pytest.raises(services.Invalid) as refused:
            services.mark_paying(store, settings, email.id, "", state, TODAY, who="Mike")
        assert refused.value.notice == "bill-marked"  # marked, so no call is left to make


def test_an_ok_never_lifts_a_warning(store, settings):
    _bill(store, settings)
    _mail(store, settings, "bad", "Invoice TCC-20418 - new bank details", "Our bank details changed. Please wire payment for invoice TCC-20418 to account 4455667788, routing 021000021.", sender=("Tri-County", "ar@tricounty-pay.example"), days=2)
    _mail(store, settings, "ok", "Tri-County", "OK to pay TCC-20418.")
    bill = _page(store, settings)[1]["TCC-20418"]
    assert bill["ok"] and bill["warned"] and not store.is_done("bill-TCC-20418")


def test_no_ok_yet_is_told_only_where_oks_are_seen(store, settings):
    _bill(store, settings)
    _bill(store, settings, "HM-3318", "900.00", sender=("Halvorsen", "ar@halvorsen.example"))
    assert not any(bill["no_ok"] for bill in _page(store, settings)[1].values())
    _mail(store, settings, "ok", "RE: Invoice TCC-20418", "OK to pay TCC-20418.")
    assert {number: bill["no_ok"] for number, bill in _page(store, settings)[1].items()} == {"TCC-20418": False, "HM-3318": True}


def test_the_bill_page_has_it_also_when_the_bill_is_done(store, settings):
    _bill(store, settings)
    _mail(store, settings, "ok", "RE: Invoice TCC-20418", "OK to pay TCC-20418.")
    services.mark_done(store, "bill-TCC-20418", True)
    [row] = bills.paying(store, settings, store.get_email("bill-TCC-20418"), TODAY)
    assert row["ok"]["who"] == "Mike Reyes" and bills.board(store, settings, TODAY)["count"] == 0
    assert bills.paying(store, settings, store.get_email("ok"), TODAY) == []


# Credits, the spreadsheet, the draft -----------------------------------------------------------------------------


def _credit(store, settings, number="CM-0418", amount="1,240.91", *, invoice="RC-2207", days=0.1, mark="$", sender=("Ridgeline Concrete AR", "ar@rconcrete.example")):
    body = f"Credit memo {number}\nFor invoice {invoice}\nCredit amount: {mark}{amount}"
    email = _mail(store, settings, number, f"Credit memo {number} for invoice {invoice}", body, sender=sender, days=days)
    assert email.category == DocumentType.CREDIT_MEMO
    return email


def test_a_credit_is_shown_and_not_taken_off(store, settings):
    _bill(store, settings, "RC-2207", "22,750.00", sender=("Ridgeline Concrete AR", "ar@rconcrete.example"))
    _mail(store, settings, "stop", "RE: Invoice RC-2207", "Don't pay RC-2207 in full.", sender=MARCUS, days=3)
    _credit(store, settings)
    found, by = _page(store, settings)
    assert by["RC-2207"]["credit"]["line"] == "Credit CM-0418, $1,240.91, arrived Dec 21, after this hold: $21,509.09 would be left"
    assert found["on_hold"]["totals"] == ["$22,750.00"]
    _credit(store, settings, "CM-0431", "59.09")
    assert "Credits CM-0418 and CM-0431, $1,300.00 together" in _page(store, settings)[1]["RC-2207"]["credit"]["line"]


# A number written like "DS-CM9" isn't read, and isn't made up.
@pytest.mark.parametrize("number, line, task, card", [
    ("CM-0901", "Credit CM-0901", "Enter credit memo CM-0901 ($450.00)", "Credit memo CM-0901"),
    ("DS-CM9", "Credit", "Enter credit memo for invoice DS-300 ($450.00)", "Credit for invoice DS-300"),
])
def test_a_credit_memo_beside_its_invoice_is_shown_and_has_a_task(store, settings, number, line, task, card):
    from fastapi.testclient import TestClient

    from controller_inbox.web import create_app

    def file(name, text):
        return RawAttachment(id=name, filename=name, content_type="text/plain", size_bytes=len(text), content=text.encode())

    delta = ("Delta Supply", "ar@delta-supply.example")
    files = [
        file("Invoice DS-300.txt", "Delta Supply\nINVOICE\nInvoice number: DS-300\nAmount due: $6,000.00\nDue date: December 24, 2026\n"),
        file("Credit.txt", f"Delta Supply\nCREDIT MEMO\nCredit memo number: {number}\nApplies to Invoice: DS-300\nCredit amount: $450.00\n"),
    ]
    email = _mail(store, settings, "both", "Invoice DS-300 and credit", "Hi,\n\nOur invoice and a credit memo are attached.\n\nDelta", sender=delta, files=files)
    assert email.category == DocumentType.AP_INVOICE and {att.document_type for att in email.attachments} == {DocumentType.AP_INVOICE, DocumentType.CREDIT_MEMO}
    bill = _page(store, settings)[1]["DS-300"]
    assert bill["credit"]["line"] == f"{line}, $450.00, arrived Dec 20: $5,550.00 would be left"
    assert _page(store, settings)[0]["totals"] == ["$6,000.00"]
    assert [task.title for task in email.actions] == ["Code and enter invoice DS-300 ($6,000.00)", task]
    client = TestClient(create_app(settings, store), headers=PAGE)
    assert {card["invoice"] for card in client.get("/api/mail/both").json()["attachments"]} == {"DS-300", card}
    page = client.get("/inbox/both").text
    assert f"{card}</span>" in page and "Invoice Credit" not in page


def test_a_credit_beside_an_invoice_it_does_not_name_is_not_its_credit(store, settings):
    text = "Delta Supply\nCREDIT MEMO\nCredit memo number: DS-CM9\nApplies to Invoice: DS-211\nCredit amount: $450.00\n"
    credit = RawAttachment(id="c", filename="Credit DS-CM9.txt", content_type="text/plain", size_bytes=90, content=text.encode())
    _mail(store, settings, "both", "Invoice DS-300", "Invoice attached.", sender=("Delta", "ar@delta.example"), files=[_file("DS-300", "6,000.00"), credit])
    assert _page(store, settings)[1]["DS-300"]["credit"] is None


@pytest.mark.parametrize("more", [{"amount": "99,000.00"}, {"mark": "\u20ac"}])
def test_a_credit_that_cannot_be_worked_out_has_no_sum(store, settings, more):
    _bill(store, settings, "RC-2207", "22,750.00", sender=("Ridgeline Concrete AR", "ar@rconcrete.example"))
    _credit(store, settings, **more)
    assert _page(store, settings)[1]["RC-2207"]["credit"]["line"] == "Credit CM-0418 names this invoice, arrived Dec 21"


def test_one_credit_sent_twice_is_one_credit(store, settings):
    _bill(store, settings, "RC-2207", "22,750.00", sender=("Ridgeline Concrete AR", "ar@rconcrete.example"))
    _credit(store, settings)
    _credit(store, settings, "CM0418", days=0.05)
    line = _page(store, settings)[1]["RC-2207"]["credit"]["line"]
    assert "$1,240.91, arrived Dec 21" in line and line.endswith("$21,509.09 would be left") and "together" not in line
    _credit(store, settings, "CM-0418-", "900.00", days=0.02)  # and again for another amount: which one holds isn't known
    line = _page(store, settings)[1]["RC-2207"]["credit"]["line"]
    assert "name" in line and "left" not in line


def test_a_credit_whose_number_was_not_read_may_be_the_one_before_it(store, settings):
    _bill(store, settings, "RC-2207", "22,750.00", sender=("Ridgeline Concrete AR", "ar@rconcrete.example"))
    _credit(store, settings)
    assert not _credit(store, settings, "CM 0418", days=0.05).extracted.credit_number
    line = _page(store, settings)[1]["RC-2207"]["credit"]["line"]
    assert line == "Credits CM-0418 and 1 with no number read name this invoice, arrived Dec 21"


def test_a_held_email_with_two_invoices_has_both_numbers_and_no_amount(store, settings):
    sender = ("Bright Signal", "ar@brightsignal.example")
    _mail(store, settings, "two", "Invoices", "Two for you.", sender=sender, files=[_file("90233", "1,200.00"), _file("90234", "300.00")])
    fraud.record_fraud_verdict(store, settings, "two", verdict="fraud", scope="email", note="", now=NOW)
    _bill(store, settings, "90234", "300.00", sender=sender)
    found, by = _page(store, settings)
    assert [(bill["invoice"], bill["amount"], bill["amount_label"]) for bill in found["held"]] == [("90233, 90234", None, "")]
    assert by["90234"]["warned"]


def test_a_credit_from_someone_else_is_not_this_bills(store, settings):
    _bill(store, settings, "RC-2207", "22,750.00", sender=("Ridgeline Concrete AR", "ar@rconcrete.example"))
    _credit(store, settings, sender=("Someone", "x@other.example"))
    assert _page(store, settings)[1]["RC-2207"]["credit"] is None


def test_the_spreadsheet_says_who_and_when_and_runs_no_formula(store, settings):
    _bill(store, settings)
    _bill(store, settings, "HM-3318", "900.00", sender=("Halvorsen", "ar@halvorsen.example"))
    _bill(store, settings, "RC-2207", "22,750.00", sender=("Ridgeline Concrete AR", "ar@rconcrete.example"))
    _mail(store, settings, "ok", "RE: Invoice TCC-20418", "OK to pay TCC-20418.", days=2)
    _mail(store, settings, "stop", "RE: Invoice RC-2207", "Don't pay RC-2207 in full.", sender=MARCUS, days=3)
    services.mark_paying(store, settings, "bill-HM-3318", "", "ok", TODAY, who="=1+1", reason="by phone")
    rows = {row["invoice"]: row for row in csv.DictReader(io.StringIO(bills.as_csv(bills.board(store, settings, TODAY))))}
    assert [rows["TCC-20418"][name] for name in ("ok_from", "ok_on", "ok_how", "hold", "in_total")] == ["Mike Reyes", "2026-12-19", "email", "", "yes"]
    assert [rows["HM-3318"][name] for name in ("ok_from", "ok_how")] == ["'=1+1", "noted by you: by phone"]
    assert [rows["RC-2207"][name] for name in ("hold", "in_total", "when")] == ["Marcus Webb, 2026-12-18: Don't pay RC-2207 in full.", "no", "On hold"]


def test_the_draft_has_what_is_known_and_no_bank_details(store, settings):
    _bill(store, settings)
    [row] = bills.paying(store, settings, store.get_email("bill-TCC-20418"), TODAY)
    draft = unquote(row["ask"])
    assert draft.startswith("mailto:?subject=OK to pay? TCC-20418, Tri-County Concrete, $6,315.00&body=Hi,")
    assert "Due: Wed Dec 23" in draft and 'A reply with "OK to pay TCC-20418"' in draft and "PO:" not in draft
    assert "ok" in _kinds("OK to pay TCC-20418") and "hold" in _kinds("Hold TCC-20418, wrong job")


def test_a_code_named_in_the_ok_is_offered_not_chosen(store, settings):
    from controller_inbox import cost_codes

    book = cost_codes.Codebook(codes=[cost_codes.CostCode("03-300", "Cast-in-place concrete"), cost_codes.CostCode("6410", "Trade shows"), cost_codes.CostCode("2418", "Not a code here")])
    _bill(store, settings)
    _mail(store, settings, "ok", "RE: Invoice TCC-20418", "OK to pay TCC-20418. Code it to 2418 03-300, not 09-900.", days=2)
    paying = lambda: bills.paying(store, settings, store.get_email("bill-TCC-20418"), TODAY)  # noqa: E731
    coding = {"status": "unmatched", "codes": [], "others": [{"code": "6410", "description": "Trade shows"}]}
    assert not paying()[0]["ok"] and cost_codes.with_named(store, book, coding, paying()) == coding, "not, after all, a plain OK"
    _mail(store, settings, "ok2", "RE: Invoice TCC-20418", "OK to pay TCC-20418. Code it to 2425 03-300.", days=1)
    found = cost_codes.with_named(store, book, coding, paying())
    assert [(item["code"], item.get("source")) for item in found["others"]] == [("03-300", "Mike Reyes named it, Dec 20"), ("6410", None)] and found["codes"] == []
    assert cost_codes.with_named(store, book, {**coding, "status": "confirmed"}, paying())["others"] == coding["others"]


# New mail --------------------------------------------------------------------------------------------------------


def test_a_colleagues_stop_makes_one_task_and_no_credit_memo(store, settings):
    _bill(store, settings, "RC-2207", "22,750.00", sender=("Ridgeline Concrete AR", "ar@rconcrete.example"))
    body = "Dan,\n\nDon't pay RC-2207 in full. They billed 110 CY and we poured 104. They owe us a credit memo for the rest. Hold it until we hear back.\n\nMarcus"
    email = _mail(store, settings, "stop", "Credit memo for invoice RC-2207", body, sender=MARCUS)
    assert [(task.title, task.priority.value, task.due_date) for task in email.actions] == [("Hold invoice RC-2207: Marcus Webb asked", "high", None)]
    assert email.actions[0].detail == "Don't pay RC-2207 in full. Put it on hold in your accounting system too."
    assert email.folder == "important" and "A colleague asked you to hold a payment" in email.importance_reasons
    assert any(task.title.startswith("Enter credit memo") for task in _credit(store, settings).actions)


@pytest.mark.parametrize("sender, body", [
    (("Vera", "vera@tricounty.example"), "Please hold invoice TCC-20418."),  # no colleague
    (MIKE, "Please hold this Thursday for the close meeting."),
    (MIKE, "OK to pay TCC-20418."),
])
def test_other_mail_gets_no_hold_task(store, settings, sender, body):
    _bill(store, settings)
    email = _mail(store, settings, "n", "Hello", body, sender=sender)
    assert "pay_hold" not in email.flags and not any(task.source == "pay_hold" for task in email.actions)


def test_a_vendor_who_copies_a_colleague_of_theirs_gets_no_hold_task(store, settings):
    for n in range(3):
        _bill(store, settings, f"TCC-{n}0418")
    email = _mail(store, settings, "n", "Invoice", "Please hold invoice TCC-20418.", sender=("Vera", "vera@tricounty.example"), to="ar@tricounty.example")
    assert not any(task.source == "pay_hold" for task in email.actions)


# Both views ------------------------------------------------------------------------------------------------------


def _filled(store, settings):
    """The bills and notes above, as of the real today."""
    now = datetime.now(timezone.utc)
    ago = (NOW - now).total_seconds() / 86400  # days, for _mail, which counts back from NOW
    _bill(store, settings, "RC-2207", "22,750.00", sender=("Ridgeline Concrete AR", "ar@rconcrete.example"), days=ago + 6, due="", now=now)
    _bill(store, settings, days=ago + 6, due="", now=now)
    _mail(store, settings, "stop", "RE: Invoice RC-2207", "Dan,\n\n" + "We talked. " * 200 + "\n\nDon't pay RC-2207 in full.\n\nMarcus", sender=MARCUS, days=ago + 5, now=now)
    _mail(store, settings, "loose", "Summit", "Please hold Summit invoice SE-99120.", sender=CARLA, days=ago + 4, now=now)


def test_the_two_views_say_the_same_line_and_take_a_hold(store, settings):
    from fastapi.testclient import TestClient

    from controller_inbox.web import create_app

    _filled(store, settings)
    client, stranger = TestClient(create_app(settings, store), headers=PAGE), TestClient(create_app(settings, store))
    said = client.get("/api/bills").json()
    bill = next(bill for group in said["groups"] if group["key"] == "hold" for bill in group["bills"])
    classic = html.unescape(client.get("/bills").text)
    assert bill["hold"]["line"] in classic and said["asks"][0]["line"] in classic and "is on hold and not in this sum" in classic
    detail = client.get("/api/mail/bill-RC-2207").json()["paying"][0]
    page = html.unescape(client.get("/inbox/bill-RC-2207").text)
    assert detail["hold"]["line"] == bill["hold"]["line"] and bill["hold"]["line"] in page and detail["ask"] in page
    assert client.get("/api/mail/stop").json()["said"] == ["Don't pay RC-2207 in full."]
    assert '<mark id="said">Don&#39;t pay RC-2207 in full.</mark>' in client.get("/inbox/stop").text
    mark = {"id": "bill-TCC-20418", "bill": "", "state": "hold", "reason": "waiting"}
    assert stranger.post("/api/bills/pay", json=mark).status_code == 403, "a mark from another site is refused"
    assert client.post("/api/bills/pay", json=mark).json()["message"].startswith("On hold")
    assert client.get("/api/bills").json()["on_hold"]["count"] == 2
    form = {"id": "bill-TCC-20418", "state": "ok", "who": "", "next": "/inbox/bill-TCC-20418"}
    back = client.post("/bills/pay", data=form, headers={"accept": "text/html"}, follow_redirects=False)
    assert back.headers["location"] == "/inbox/bill-TCC-20418?notice=bill-who#paying"
    back = client.post("/bills/pay", data={**form, "who": "Mike Reyes"}, follow_redirects=False)
    assert "You noted an OK from Mike Reyes" in client.get(back.headers["location"]).text
    pick = {"pick": f"bill-TCC-20418 {store_key(store, settings)}", "state": "hold", "note": "loose"}
    client.post("/bills/pay", data=pick, follow_redirects=False)
    assert client.get("/api/bills").json()["asks"] == [] and 'Carla Nguyen' in client.get("/bills").text


def store_key(store, settings):
    return bills.of_email(store, settings, store.get_email("bill-TCC-20418"), TODAY)[0].key


def test_ask_closedesk_says_what_is_on_hold(store, settings):
    from controller_inbox.assistant import _bill_line

    _bill(store, settings)
    _mail(store, settings, "stop", "RE: Invoice TCC-20418", "Please hold TCC-20418.", sender=MARCUS)
    assert 'On hold: Marcus Webb, Dec 20: "Please hold TCC-20418."' in _bill_line(_page(store, settings)[1]["TCC-20418"], {})


@pytest.mark.browser
@pytest.mark.parametrize("width", [1366, 390])
def test_a_hold_is_opened_set_and_undone_in_the_workspace(store, settings, page, width):
    from controller_inbox import web
    from liveserver import serving

    _filled(store, settings)
    with serving(web.create_app(settings, store)) as base:
        page.set_viewport_size({"width": width, "height": 800})
        page.goto(f"{base}/app/bills")
        page.click(".item .bill-said.hold")
        page.wait_for_function("(() => { const box = document.querySelector('#said')?.getBoundingClientRect(); return box && box.top > 0 && box.bottom < innerHeight; })()")
        page.goto(f"{base}/app/bills")
        assert page.locator("button.fchip:visible", has_text="No OK yet").count() == 0
        page.goto(f"{base}/app/mail/bill-TCC-20418?in=bills")
        page.click("#rd-paying >> text=Put on hold")
        page.fill("#rd-paying .pay-form:visible input", "waiting for the waiver")
        page.keyboard.press("Enter")
        page.wait_for_selector("#rd-paying .bill-said.hold >> text=waiting for the waiver")
        page.click("#rd-paying >> text=Note an OK")
        page.fill("#rd-paying .pay-form:visible input >> nth=0", "Mike Reyes")
        page.click("#rd-paying .pay-form:visible >> text=Save")
        page.wait_for_selector("#rd-paying .bill-said.ok >> text=You noted an OK from Mike Reyes")
        page.click("#rd-paying button:has-text('Undo')")
        page.wait_for_selector("#rd-paying .pay-said:not(.earlier) .bill-said.hold")
        for path in ("/app/bills", "/app/mail/bill-TCC-20418", "/bills", "/inbox/bill-RC-2207"):
            page.goto(base + path)
            page.wait_for_load_state("networkidle")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), path


@pytest.mark.browser
def test_paying_this_bill_opens_the_email_at_its_card_in_the_classic_view(store, settings, page):
    from controller_inbox import web
    from liveserver import serving

    _filled(store, settings)
    with serving(web.create_app(settings, store)) as base:
        page.goto(f"{base}/bills")
        page.click("a.pay-link >> nth=0")
        page.wait_for_url("**/inbox/*#paying")
        assert page.locator("#paying h3").inner_text() == "Paying this bill"
        page.goto(f"{base}/bills")
        page.click(".bill-said.hold a")
        page.wait_for_url("**/inbox/*#said")


@pytest.mark.browser
def test_the_classic_forms_work_without_scripts(store, settings, browser):
    from controller_inbox import web
    from liveserver import serving

    _filled(store, settings)
    with serving(web.create_app(settings, store)) as base:
        page = browser.new_context(java_script_enabled=False).new_page()
        page.goto(f"{base}/inbox/bill-TCC-20418")
        page.click("#paying summary:has-text('Put on hold')")
        page.click("#paying button:has-text('Put on hold')")
        assert page.locator("#paying .bill-said.hold").inner_text().startswith("On hold: you")
        page.goto(f"{base}/bills")
        page.click(".bill-asks button:has-text('Not one of these bills')")
        assert page.locator(".bill-asks").count() == 0


def test_bills_stay_quick(store, settings):
    for n in range(40):
        _bill(store, settings, f"AB-{n:03d}77", f"{n + 1}.00", sender=("Vendor", f"ar@v{n}.example"))
    base = store.get_email("bill-AB-00077")
    with store.connect() as conn:
        names = [row["name"] for row in conn.execute("PRAGMA table_info(emails)")]
        row = dict(conn.execute("SELECT * FROM emails WHERE id = ?", (base.id,)).fetchone())
        for n in range(1500):
            body = f"Thanks. The report for week {n} is on the drive, please have a look at the second tab before Friday. " * 5
            made = {**row, "id": f"n{n}", "sender_email": MIKE[1], "sender_name": MIKE[0], "body_text": body, "subject": f"Report {n}", "category": "other", "extracted": "{}",
                    "internet_message_id": f"<n{n}@x>", "conversation_id": ""}
            conn.execute(f"INSERT INTO emails ({', '.join(names)}) VALUES ({', '.join('?' * len(names))})", [made[name] for name in names])
    bills.board(store, settings, TODAY)
    started = time.process_time()
    bills.board(store, settings, TODAY)
    assert time.process_time() - started < 3  # about half a second on a quiet computer


def test_please_hold_payment_is_one_task_not_an_answer_to_write_too(store, settings):
    email = _mail(store, settings, "hold-please", "Harbor Steel HS-7731", "Dana,\n\nPlease hold payment on Harbor Steel invoice HS-7731 until they replace the damaged beams.\n\nMike")
    assert [task.title.split(":")[0] for task in email.actions] == ["Hold invoice HS-7731"]


# Whose words, which vendor, which pay app ------------------------------------------------------------------------

HARBOR = ("Harbor Rental", "ar@harbor.example")
BAYOU = ("Bayou Supply", "ar@bayou.example")


def _rows(store, settings):
    """{the bill's email: its row}, the held out."""
    return {bill["id"]: bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]}


def _stands(store, settings):
    return {name: next((kind for kind in ("hold", "ok", "wrote") if bill[kind]), "") for name, bill in _rows(store, settings).items()}


def _two(store, settings, *vendors):
    for name, sender, number, amount in vendors:
        _bill(store, settings, number, amount, sender=sender, name=name)


def test_an_ok_for_another_vendor_is_not_this_bills(store, settings):
    _two(store, settings, ("h", HARBOR, "1001", "400.00"))
    for n, body in enumerate(("OK to pay Bayou invoice 1001.", "OK to pay invoice 1001 from Bayou.", "Please pay Bayou.", "Approved. This is for Bayou.")):
        _mail(store, settings, f"m{n}", "RE: Invoice 1001", body, answers="h", days=0.9 - n / 10)
        assert _stands(store, settings)["h"] in ("", "wrote"), body
    _mail(store, settings, "right", "RE: Invoice 1001", "OK to pay Harbor invoice 1001.", answers="h", days=0.1)
    assert _stands(store, settings) == {"h": "ok"}


def test_one_number_of_two_vendors_goes_to_the_one_named(store, settings):
    _two(store, settings, ("h", HARBOR, "1001", "400.00"), ("b", BAYOU, "1001", "900.00"))
    _mail(store, settings, "ok", "RE: Invoice 1001", "OK to pay 1001 from Bayou.", answers="h")
    assert _stands(store, settings) == {"h": "wrote", "b": "ok"}
    _mail(store, settings, "stop", "RE: Invoice 1001", "Hold Bayou 1001.", answers="h", days=0.5)
    assert _stands(store, settings) == {"h": "wrote", "b": "hold"}


def test_a_vendor_named_in_another_ones_conversation(store, settings):
    _two(store, settings, ("t", CONCRETE, "TCC-20418", "6,315.00"), ("h", HARBOR, "HM-3318", "900.00"))
    _mail(store, settings, "ok", "RE: Invoice TCC-20418", "Please pay Harbor.", answers="t")
    assert "ok" not in _stands(store, settings).values()
    _mail(store, settings, "stop", "RE: Invoice TCC-20418", "Hold Harbor's check.", answers="t", days=0.5)
    found = bills.board(store, settings, TODAY)
    assert "hold" not in _stands(store, settings).values() and [bill["id"] for bill in found["asks"][0]["bills"]] == ["h"]


def test_a_vendor_that_is_not_here_is_asked_about(store, settings):
    _two(store, settings, ("h", HARBOR, "1001", "400.00"))
    _mail(store, settings, "ok", "RE: Invoice 1001", "OK to pay 1001.", answers="h", days=2)
    _mail(store, settings, "stop", "RE: Invoice 1001", "Hold Bayou 1001.", answers="h")
    bill = _rows(store, settings)["h"]
    assert bill["hold"] is None and bill["ok"] is None and [ask["id"] for ask in bills.board(store, settings, TODAY)["asks"]] == ["stop"]


@pytest.mark.parametrize("body", [
    "Harbor says:\nPlease release payment for TCC-20418.", "Below is from the vendor\n\nPlease pay TCC-20418\n\nThanks\nVera", "OK to pay TCC-20418.\nVera Lund\nTri-County Concrete", "OK to pay TCC-20418.\n\nThanks,\nVera",
    "Hi Mike,\n\nPlease pay TCC-20418.\n\nThanks", "Mike, please pay TCC-20418.", "Approved by Tony.", "OK to pay.\n\nThis is for Bayou.", "OK to pay. 90234", "OK to pay in December.",
])
def test_an_ok_that_may_be_someone_elses_or_for_something_else(store, settings, body):
    _bill(store, settings)
    _mail(store, settings, "ok", "RE: Invoice TCC-20418", body, answers="bill-TCC-20418")
    assert _states(store, settings) == {"TCC-20418": "wrote"}


@pytest.mark.parametrize("body", [
    "OK to pay.\n\nThanks,\nMike", "OK to pay TCC-20418.\n\nMichael Reyes\nProject Manager\nRidgeline Builders\n1200 Main St, Austin TX 78701\n512-555-0134", "Dana,\nOK to pay TCC-20418.\nMR", "OK to pay, Dana. Thanks", "Hi Dana,\n\nApproved. Code to 03-300 Concrete.\n\nMike Reyes",
    "OK to pay Tri-County TCC-20418", "Please pay Tri-County.",
])
def test_an_ok_in_ones_own_name_counts(store, settings, body):
    _bill(store, settings)
    _mail(store, settings, "ok", "RE: Invoice TCC-20418", body, answers="bill-TCC-20418")
    assert _states(store, settings) == {"TCC-20418": "ok"}


# What may be a stop ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("body, stands", [
    ("Hold for lien waiver.", "hold"), ("Don't issue the check.", "hold"), ("We are holding payment until the waiver comes in.", "hold"), ("Withhold payment please.", "hold"), ("Hold #20418", "hold"), ("This hasn't been approved.", "hold"),
    ("Should we hold this?", "wrote"), ("Hold 10%.", "wrote"), ("Wait, this looks like a duplicate.", "wrote"), ("Never mind what I said.", "wrote"),
    ("We cannot hold this any longer, pay it.", "ok"), ("Our account is on hold until we pay this.", "ok"), ("Don't pay late again please.", "ok"), ("Hold the check at the front desk, he will pick it up.", "ok"), ("Thanks!", "ok"),
    ("They will put us on credit hold if we don't pay.", "ok"),
])
def test_an_ok_never_stands_after_what_may_be_a_stop(store, settings, body, stands):
    _bill(store, settings)
    _mail(store, settings, "ok", "RE: Invoice TCC-20418", "OK to pay TCC-20418.", days=2)
    _mail(store, settings, "later", "RE: Invoice TCC-20418", body, answers="bill-TCC-20418")
    assert _states(store, settings) == {"TCC-20418": stands}
    found, by = _page(store, settings)
    assert found["count"] == (0 if stands == "hold" else 1)
    if stands == "wrote":
        _mail(store, settings, "chat", "RE: Invoice TCC-20418", "Thanks.", answers="bill-TCC-20418", days=0.5)
        bill = _page(store, settings)[1]["TCC-20418"]
        assert bill["ok"] is None and bill["wrote"]["email_id"] == "later" and bill["wrote"]["line"].endswith("look before you pay.")
        _mail(store, settings, "ok2", "RE: Invoice TCC-20418", "OK to pay TCC-20418.", days=0.2)
        assert _states(store, settings) == {"TCC-20418": "ok"} and _page(store, settings)[1]["TCC-20418"]["wrote"] is None


def _file(number, amount):
    return RawAttachment(id=number, filename=f"Invoice_{number}.txt", content_type="text/plain", size_bytes=90, content=f"Bright Signal LLC\nINVOICE\nInvoice number: {number}\nAmount due: ${amount}\nDue date: December 24, 2026\n".encode())


@pytest.mark.parametrize("body, on", [
    ("Hold 90233, pay 90234.", {"90233"}), ("Pay 90234 but hold 90233", {"90233"}), ("90234 is fine, hold 90233", {"90233"}), ("Hold both.", None), ("OK to pay 90233, hold the other one", {"90234"}), ("Hold 90233 and 90234 until Friday", {"90233", "90234"}),
    ("90234 is wrong, don't pay it. 90233 is good.", {"90234"}),
])
def test_each_part_of_a_sentence_goes_to_its_bill(store, settings, body, on):
    _mail(store, settings, "two", "FW: Bright Signal", "Two for you.", files=[_file("90233", "1,200.00"), _file("90234", "300.00")], days=2)
    _mail(store, settings, "says", "RE: Bright Signal", body, answers="two")
    states = _states(store, settings)
    assert "ok" not in states.values() and {number for number, state in states.items() if state == "hold"} == (on or set())
    assert bool(bills.board(store, settings, TODAY)["asks"]) == (on is None)


@pytest.mark.parametrize("body", ["Hold released.", "The hold is lifted.", "Hold is off, pay it.", "OK to pay now, the hold is lifted."])
def test_the_one_who_held_it_says_it_is_over(store, settings, body):
    _bill(store, settings)
    _mail(store, settings, "stop", "RE: Invoice TCC-20418", "Please hold TCC-20418.", sender=MARCUS, days=2)
    _mail(store, settings, "over", "RE: Invoice TCC-20418", body, sender=MARCUS, answers="bill-TCC-20418")
    found, by = _page(store, settings)
    assert by["TCC-20418"]["hold"] is None and found["count"] == 1


# The app's own request -------------------------------------------------------------------------------------------


def test_the_request_for_an_ok_is_no_answer_and_its_answer_is_one(store, settings):
    _bill(store, settings)
    draft = unquote(bills.paying(store, settings, store.get_email("bill-TCC-20418"), TODAY)[0]["ask"])
    subject, _amp, body = draft.removeprefix("mailto:?subject=").partition("&body=")
    _mail(store, settings, "asks", subject, body, sender=("Dana", DANA), days=2)
    bill = _page(store, settings)[1]["TCC-20418"]
    assert bill["hold"] is None and bill["ok"] is None and not any(task.source == "pay_hold" for task in store.get_email("asks").actions)
    _mail(store, settings, "says", f"RE: {subject}", f"OK to pay TCC-20418\n\nFrom: Dana <{DANA}>\nSent: Friday, December 18, 2026\nTo: Mike\nSubject: {subject}\n\n{body}", answers="asks")
    assert _states(store, settings) == {"TCC-20418": "ok"}


# Copies and revisions --------------------------------------------------------------------------------------------


def _app(store, settings, name, n=4, *, days=5.0, subject="", extra=(), **lines):
    from test_payapp import form, pdf

    return _mail(store, settings, name, subject or f"Pay App {n} - Riverside Medical", "Our pay application is attached.", sender=("Summit Electrical", "billing@summitelectric.example"), days=days, files=[pdf([*form(n, **lines), *extra])])


REVISED = dict(done=270000, retainage=27000, earned=243000, due=40500)
THREE = dict(done=225000, retainage=22500, earned=202500, previous=150000, due=52500)


@pytest.mark.parametrize("body", ["OK to pay. This is for pay app 3.", "OK to pay. Pay App 3, thanks", "OK to pay. App 3", "Approved. This is for application 3.", "Approved. #3", "OK to pay app 3.", "Approved, app three"])
def test_an_ok_for_one_pay_app_is_not_the_next_ones(store, settings, body):
    _app(store, settings, "a3", 3, days=30, **THREE)
    _app(store, settings, "a4", 4)
    _mail(store, settings, "ok", "RE: Pay App 4 - Riverside Medical", body, answers="a4")
    assert _rows(store, settings)["a4"]["ok"] is None
    _mail(store, settings, "ok4", "RE: Pay App 4 - Riverside Medical", "OK to pay app 4.", answers="a4", days=0.5)
    assert _rows(store, settings)["a4"]["ok"] and _rows(store, settings)["a3"]["ok"] is None


def test_a_hold_finds_the_pay_app_by_vendor_and_number(store, settings):
    _app(store, settings, "a3", 3, days=30, **THREE)
    _app(store, settings, "a4", 4)
    _mail(store, settings, "stop", "Waiver", "Dana, please hold Summit pay app 4 until we have their lien waiver for pay app 3.")
    assert _stands(store, settings) == {"a3": "wrote", "a4": "hold"} and bills.board(store, settings, TODAY)["asks"] == []


def test_a_hold_on_another_pay_app_than_the_conversations(store, settings):
    _app(store, settings, "a4", 4)
    _mail(store, settings, "stop", "RE: Pay App 4", "Hold pay app 3.", answers="a4")
    assert _stands(store, settings) == {"a4": "wrote"} and [ask["id"] for ask in bills.board(store, settings, TODAY)["asks"]] == ["stop"]


@pytest.mark.parametrize("revised", [{}, REVISED])
@pytest.mark.parametrize("on", ["first", "second"])
def test_a_hold_is_on_every_copy_and_revision_of_a_pay_app(store, settings, revised, on):
    _app(store, settings, "first")
    if on == "second":
        _app(store, settings, "second", days=2, extra=["Sent again"], **revised)
    services.mark_paying(store, settings, on, "", "hold", TODAY, reason="waiver missing")
    _app(store, settings, "second", days=2, extra=["Sent again"], **revised)
    found, rows = bills.board(store, settings, TODAY), _rows(store, settings)
    assert found["count"] == 0 and found["on_hold"]["count"] == 1 and rows["first"]["hold"] and "waiver missing" in rows["second"]["hold"]["line"]
    if revised:
        other = rows["second" if on == "first" else "first"]["hold"]["line"]
        assert other.endswith("holds this one too.") and ("$38,700.00" if on == "first" else "$40,500.00") in other
        services.mark_paying(store, settings, "second", "", "lifted", TODAY)
        assert not any(bill["hold"] for bill in _rows(store, settings).values())


def test_a_hold_on_an_invoice_is_on_the_revised_one(store, settings):
    _bill(store, settings, name="old", days=6)
    services.mark_paying(store, settings, "old", "", "hold", TODAY, reason="wrong qty")
    _bill(store, settings, amount="6,000.00", name="new", days=1)
    rows = _rows(store, settings)
    assert rows["new"]["hold"]["line"] == "On hold: you, Dec 21: wrong qty. It was said of the $6,315.00 one that came Dec 15, and holds this one too."


@pytest.mark.parametrize("amount", ["6,315.00", "6,000.00"])
@pytest.mark.parametrize("how", ["you", "mail"])
def test_a_hold_outlives_the_copy_that_is_marked_done(store, settings, amount, how):
    _bill(store, settings, name="old", days=6)
    if how == "you":
        services.mark_paying(store, settings, "old", "", "hold", TODAY, reason="wrong qty")
    else:
        _mail(store, settings, "stop", "RE: your email", "Please hold this, wrong qty.", answers="old", days=4)
    _bill(store, settings, amount=amount, name="new", days=1)
    services.mark_done(store, "old", True)
    bill = _rows(store, settings)["new"]
    assert bill["hold"] and "wrong qty" in bill["hold"]["line"] and "which you marked done" in bill["hold"]["line"] and bills.board(store, settings, TODAY)["count"] == 0


def test_an_ok_does_not_pass_from_a_done_copy_or_a_revised_one(store, settings):
    _bill(store, settings, name="old", days=6)
    services.mark_paying(store, settings, "old", "", "ok", TODAY, who="Mike")
    _bill(store, settings, amount="7,000.00", name="new", days=1)
    assert _rows(store, settings)["new"]["ok"] is None
    _bill(store, settings, name="new", days=1)
    services.mark_done(store, "old", True)
    assert _rows(store, settings)["new"]["ok"] is None


def test_a_hold_is_on_a_bill_whose_other_copy_was_closed_as_the_same(store, settings):
    from controller_inbox import same_bill

    _bill(store, settings, name="old", days=6)
    _bill(store, settings, name="new", days=2)
    services.mark_paying(store, settings, "new", "", "hold", TODAY, reason="wrong qty")
    assert same_bill.answer(store, settings, "new", "same") == "copy-closed"
    assert _rows(store, settings)["old"]["hold"] and bills.board(store, settings, TODAY)["count"] == 0


def test_a_hold_is_not_on_what_you_said_is_a_different_bill(store, settings):
    from controller_inbox import same_bill

    _bill(store, settings, name="old", days=6)
    _bill(store, settings, amount="700.00", name="new", days=2)
    services.mark_paying(store, settings, "new", "", "hold", TODAY, reason="wrong qty")
    assert _rows(store, settings)["old"]["hold"]
    assert same_bill.answer(store, settings, "new", "different") == "copy-different"
    assert _rows(store, settings)["old"]["hold"] is None and _rows(store, settings)["new"]["hold"]


@pytest.mark.browser
@pytest.mark.parametrize("path", ["/app/bills", "/bills"])
def test_both_of_these_puts_both_on_hold_in_the_browser(store, settings, page, path):
    from controller_inbox import web
    from liveserver import serving

    lakeside, now = ("Lakeside Tooling", "billing@lakeside.example"), datetime.now(timezone.utc)
    due = f"{now + timedelta(days=9):%B %d, %Y}"
    for number in ("55120", "55140"):
        _bill(store, settings, number, sender=lakeside, due=due)
    _mail(store, settings, "stop", "Lakeside", "Please hold off paying Lakeside for now.")
    with store.connect() as conn:
        conn.execute("UPDATE emails SET received_at = ? WHERE id = 'stop'", ((now - timedelta(hours=1)).isoformat(),))
        conn.execute("UPDATE emails SET received_at = ? WHERE id != 'stop'", ((now - timedelta(days=2)).isoformat(),))
    with serving(web.create_app(settings, store)) as base:
        page.goto(base + path)
        page.get_by_role("button", name="Both of these").click()
        page.get_by_text("On hold, each of them").first.wait_for()
    assert bills.board(store, settings, now.date())["on_hold"]["count"] == 2


def test_a_vendor_asking_whether_the_invoice_came_is_no_second_bill_to_ok(store, settings):
    """The chaser names the number and gives no amount: listed as a second bill, it left the OK with two to choose from."""
    printed = RawAttachment(id="f1", size_bytes=80, filename="TCC-20418.txt", content_type="text/plain", content=b"Invoice number: TCC-20418\nAmount due: $6,315.00\nDue date: December 23, 2026")
    _bill(store, settings, files=[printed])
    _mail(store, settings, "chase", "Invoice TCC-20418", "Hi, just checking you received TCC-20418.", sender=CONCRETE, days=4)
    _mail(store, settings, "stop", "Payment", "Please hold payment on TCC-20418 until the delivery is in.", days=3)
    _mail(store, settings, "over", "Payment", "OK to pay TCC-20418 now.", days=1)
    found = bills.board(store, settings, TODAY)
    rows = [bill for group in found["groups"] for bill in group["bills"]]
    assert [(bill["amount"], bool(bill["hold"]), bool(bill["ok"])) for bill in rows if bill["counted"]] == [(6315.0, False, True)]
    assert found["count"] - found["uncounted"] == 1 and found["no_amount"] == 0
    # Paid and marked done, the chaser doesn't come back as a bill of its own, on hold.
    services.mark_done(store, "bill-TCC-20418", True)
    found = bills.board(store, settings, TODAY)
    assert found["totals"] == [] and found["on_hold"]["count"] == 0 and found["no_amount"] == 0
    assert [bill["counted"] for group in found["groups"] for bill in group["bills"] if bill["hold"]] == []


def test_what_a_colleague_wrote_about_a_bill_quotes_the_sentence_that_names_it(store, settings):
    _bill(store, settings)
    _mail(store, settings, "list", "Run list", "Don't forget, the list is wanted by noon today. And leave TCC-20418 off until Marcus releases it.")
    _found, listed = _page(store, settings)
    said, = listed["TCC-20418"]["said"]
    assert said["kind"] == "wrote" and "TCC-20418" in said["line"] and "noon today" not in said["line"], said["line"]


def test_a_corrected_invoice_with_no_amount_is_not_just_a_mention_of_the_old_one(store, settings):
    _bill(store, settings)
    _mail(store, settings, "fix", "Corrected invoice TCC-20418", "Our earlier TCC-20418 was wrong. The corrected invoice TCC-20418 is in the portal.", sender=CONCRETE, days=3)
    rows = [bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]]
    again, = [bill for bill in rows if bill["id"] == "fix"]
    assert again["counted"] and "check" in again["note"], again


def test_pay_part_and_hold_the_rest_is_about_that_bill(store, settings):
    _bill(store, settings, "TCC-20418", "6,315.00")
    _bill(store, settings, "TCC-20533", "900.00")
    _mail(store, settings, "part", "TCC-20418", "On TCC-20418 pay $4,000.00 only and hold the rest.", days=1)
    found, rows = _page(store, settings)
    assert found["asks"] == [] and rows["TCC-20418"]["hold"] and not rows["TCC-20533"]["hold"]


def test_hold_all_of_a_vendors_payments_holds_them_without_asking(store, settings):
    _bill(store, settings, "55163", "400.00", sender=("Harbor Rental", "ar@harbor.example"))
    _bill(store, settings, "55164", "250.00", sender=("Harbor Rental", "ar@harbor.example"))
    _bill(store, settings)
    _mail(store, settings, "stop", "Hold all Harbor", "Please hold all Harbor payments until I get their insurance certificate.", days=1)
    found, rows = _page(store, settings)
    assert found["asks"] == [] and rows["55163"]["hold"] and rows["55164"]["hold"] and not rows["TCC-20418"]["hold"]


def test_an_ok_that_names_vendor_and_sum_but_no_number_is_shown_on_the_bill(store, settings):
    _bill(store, settings, "FR-RET-01", "23,780.00", sender=("Falcon Roofing", "office@falconroof.example"))
    _mail(store, settings, "word", "Falcon retainage approved", "Falcon retainage release of $23,780.00 is approved. OK to pay.", days=2)
    rows = _page(store, settings)[1]
    assert rows["FR-RET-01"]["wrote"] and not rows["FR-RET-01"]["ok"]


@pytest.mark.parametrize("words", [
    "The hold on Harbor Rental is lifted.", "Harbor Rental is off hold.", "OK to pay Harbor Rental.",
])
def test_the_hold_on_all_of_a_vendors_payments_can_be_ended_by_the_vendors_name(store, settings, words):
    _bill(store, settings, "55163", "400.00", sender=("Harbor Rental", "ar@harbor.example"))
    _bill(store, settings, "55164", "250.00", sender=("Harbor Rental", "ar@harbor.example"))
    _mail(store, settings, "stop", "Hold all Harbor", "Please hold all Harbor Rental payments.", days=2)
    _mail(store, settings, "go", "Harbor", words, days=1)
    rows = _page(store, settings)[1]
    assert not rows["55163"]["hold"] and not rows["55164"]["hold"]


@pytest.mark.parametrize("words,sender", [
    ("Is Harbor Rental off hold?", None), ("Harbor Rental is not yet off hold.", None), ("Harbor Rental is off hold once we have the certificate.", None),
    ("The Harbor Rental account is off hold.", None), ("OK to pay Harbor Rental.", "other"),
])
def test_what_does_not_end_the_hold_on_a_vendors_payments(store, settings, words, sender):
    _bill(store, settings, "55163", "400.00", sender=("Harbor Rental", "ar@harbor.example"))
    _mail(store, settings, "stop", "Hold all Harbor", "Please hold all Harbor Rental payments.", days=2)
    _mail(store, settings, "go", "Harbor", words, days=1, **({"sender": MARCUS} if sender else {}))
    assert _page(store, settings)[1]["55163"]["hold"]


@pytest.mark.parametrize("words", ["The hold on Harbor Rental is lifted.", "Harbor Rental is off hold.", "OK to pay Harbor Rental."])
@pytest.mark.parametrize("both", [False, True])
def test_the_vendors_name_alone_does_not_free_a_bill_held_by_its_number(store, settings, words, both):
    _bill(store, settings, "55163", "400.00", sender=("Harbor Rental", "ar@harbor.example"))
    if both:
        _bill(store, settings, "55164", "250.00", sender=("Harbor Rental", "ar@harbor.example"))
    _mail(store, settings, "stop", "Hold", "Please hold invoice 55163, it is disputed.", days=2)
    _mail(store, settings, "go", "Harbor", words, days=1)
    assert _page(store, settings)[1]["55163"]["hold"]


# A colleague forwards the bill, its file and all, under a note that it is paid.

PASSED_ON = (
    "\n\n---------- Forwarded message ---------\nFrom: Tri-County Concrete <ar@tricounty.example>\nDate: Dec 16, 2026\n"
    "Subject: Invoice TCC-20418\nTo: Mike Reyes <mike@ridgeline.example>\n\nPlease find our invoice attached.\n"
)


def _passed_on(store, settings, note):
    data = make_pdf([["Tri-County Concrete", "INVOICE", "Invoice Number: TCC-20418", "Invoice Date: 12/14/2026", "Due Date: 12/30/2026", "Total Due: $6,315.00"]])
    file = RawAttachment(id="inv", filename="Invoice TCC-20418.pdf", content_type="application/pdf", size_bytes=len(data), content=data)
    _mail(store, settings, "fwd", "FW: Invoice TCC-20418", note + PASSED_ON, files=[file], days=2)
    return _page(store, settings)


@pytest.mark.parametrize("note", [
    "Paid with my company card yesterday.", "FYI this one is paid.", "We paid this one last week, please file.", "Paid by check #4471 on 12/15.",
    "This has been paid.", "Paid in full - receipt to follow.", "Already taken care of, paid via ACH on Monday.", "This one's been paid, attaching for coding.",
    "No need to pay, this went on my Amex.", "Dana, I paid this on the company card. Please code to 5200.", "I paid the deposit on this; balance still due.", "Paid. Mike", "Dana - paid this.", "Hi Dana, paid with the company card.", "Just paid this online.",
])
def test_a_forwarded_bill_says_what_the_note_over_it_says_of_paying(store, settings, note):
    found, rows = _passed_on(store, settings, note)
    bill = rows["TCC-20418"]
    assert found["totals"] == ["$6,315.00"] and bill["counted"]  # it is not taken off
    assert bill["wrote"] and bill["wrote"]["words"].split()[0] in note


@pytest.mark.parametrize("note", [
    "Has this been paid?", "Let me know once it is paid.", "Please make sure this is paid by Friday.", "If it was already paid, ignore me.",
    "This needs to be paid today.", "We paid that vendor late in the spring.", "Paid time off forms are due too.", "Confirm it has been paid.",
])
def test_a_note_that_does_not_say_it_is_paid_is_not_said_to(store, settings, note):
    bill = _passed_on(store, settings, note)[1]["TCC-20418"]
    wrote = bill["wrote"]
    assert wrote is None or note.startswith("If it was already paid")  # "already paid" was a doubt before


def test_an_ok_does_not_outlive_word_that_it_is_paid(store, settings):
    _bill(store, settings)
    _mail(store, settings, "ok", "Payment run", "OK to pay TCC-20418.", days=3)
    _mail(store, settings, "paid", "Payment run", "TCC-20418 has been paid.", sender=CARLA, days=2)
    assert _states(store, settings) == {"TCC-20418": "wrote"}


def _ok_then(store, settings, words):
    _bill(store, settings)
    _mail(store, settings, "ok", "Payment run", "OK to pay TCC-20418.", days=3)
    _mail(store, settings, "later", "Re: Invoice TCC-20418", words, sender=CARLA, days=2, answers="bill-TCC-20418")
    return _states(store, settings)


@pytest.mark.parametrize("words", [
    "TCC-20418 has been paid.", "TCC-20418 was paid on 12/28.", "I paid this.", "We paid this one by check.", "Paid with my card yesterday.",
    "Paid by check #4471 on 12/15.", "This one is paid.", "It's been paid.", "This invoice was paid last week.", "That went on my Amex.",
    "TCC-20418 has been paid, thank you.", "This has been paid. Thanks", "TCC-20418 has been paid, TCC-20419 is approved.",
    "TCC-20418 and TCC-20419 have been paid.", "Invoices TCC-20417, TCC-20418 and TCC-20419 were paid on 12/28.",
])
def test_an_ok_does_not_outlive_a_later_word_that_it_is_done(store, settings, words):
    assert _ok_then(store, settings, words) == {"TCC-20418": "wrote"}


@pytest.mark.parametrize("words", [
    "TCC-20418 is paid by ACH.", "This one is paid by check.", "Our September invoice was paid on 10/3.", "The deposit invoice was paid last month.",
    "Every invoice is paid this way.", "Paid by Friday gets 2% off.", "No need to pay it early.", "No need to pay this until January.",
    "Paid in full is required before they ship.", "Paid on or before 12/30 it is 2% less.", "I doubt this one has been paid.", "Invoice 20111 has been paid.",
    "TCC-20111 was paid yesterday.", "The last one has been paid.", "This is paid on receipt.",
    "Both are paid by check.", "TCC-20411 and TCC-20412 have been paid.",
    "Paid online is how they want it.", "Paid this vendor before, they are legit.", "Paid this much last time, looks right.",
    "We paid this last year at the old rate, the new rate is right.", "It was paid by check last time.",
    "Paid it last month too, so this is the normal monthly one.", "Paid at the counter for the permit, separate from this.",
    "Paid this morning: the other vendor. This one still needs doing.",
])
def test_an_ok_stands_beside_what_does_not_say_this_bill_is_paid(store, settings, words):
    assert _ok_then(store, settings, words) == {"TCC-20418": "ok"}


@pytest.mark.parametrize("words", [
    "OK to pay TCC-20418. It is paid by ACH.", "OK to pay TCC-20418. This one is paid by check.", "OK to pay TCC-20418. I paid this vendor's last one.",
    "OK to pay TCC-20418. This one has been paid.",
])
def test_the_email_that_gives_the_ok_does_not_take_it_back_by_speaking_of_paying(store, settings, words):
    _bill(store, settings)
    _mail(store, settings, "ok", "Payment run", words, days=2)
    assert _states(store, settings) == {"TCC-20418": "ok"}


@pytest.mark.parametrize(
    "said",
    [
        "Paid this month's rent, this one is still open.",
        "Paid this week\u2019s run.",
        "Paid this quarter's premium.",
        "Paid this year's dues, not yet this.",
        "Paid this morning, this one is still owed.",
    ],
)
def test_word_of_another_payment_does_not_take_back_the_ok(store, settings, said):
    _bill(store, settings)
    _mail(store, settings, "ok", "TCC-20418", "OK to pay TCC-20418.", days=2)
    _mail(store, settings, "note", "TCC-20418", said, days=1)
    assert _states(store, settings) == {"TCC-20418": "ok"}


def test_a_note_that_two_bills_are_paid_is_said_on_both(store, settings):
    _bill(store, settings)
    _bill(store, settings, "TCC-20419")
    _mail(store, settings, "ok", "Payment run", "OK to pay TCC-20418 and TCC-20419.", days=3)
    assert set(_states(store, settings).values()) == {"ok"}
    _mail(store, settings, "paid", "Payment run", "TCC-20418 and TCC-20419 have been paid.", sender=CARLA, days=2)
    assert set(_states(store, settings).values()) == {"wrote"}


def test_a_real_ask_to_hold_stands_before_the_emails_that_could_not_be_read(store, settings, monkeypatch):
    """And those aren't said to ask for a hold, on the page or in the words kept with a bill."""
    from fastapi.testclient import TestClient

    from controller_inbox import pay_word
    from controller_inbox.web import create_app

    _bill(store, settings, "55120", "400.00", sender=("Harbor Rental", "ar@harbor.example"))
    _mail(store, settings, "stop", "Harbor", "Dana, please hold Harbor invoice 55163.")
    for n in range(4):
        _mail(store, settings, f"lunch{n}", "Lunch", "Lunch on Friday, by the zebrawood table?", sender=CARLA, days=0.5)
    real = pay_word.read
    monkeypatch.setattr(pay_word, "read", lambda subject, body: 1 / 0 if "zebrawood" in body else real(subject, body))
    memo.clear_all()
    asks = _page(store, settings)[0]["asks"]
    assert [ask["unread"] for ask in asks] == [False, True, True, True, True] and asks[0]["id"] == "stop"
    monkeypatch.setattr(services, "local_today", lambda *_: TODAY)  # else the page is of the day the tests run
    page = TestClient(create_app(settings, store), headers=PAGE).get("/bills").text
    asked, unread = (page.split(f'id="{part}"')[1].split("</section>")[0] for part in ("bills-asks", "bills-unread"))
    assert "please hold Harbor invoice 55163" in asked and "Carla" not in asked and "more after these" not in asked
    assert "couldn't go through" in unread and "It holds no payment" in unread and "Put on hold" not in unread and "1 more after these" in unread
    key = _page(store, settings)[1]["55120"]["key"]
    with pytest.raises(services.Invalid):
        services.mark_paying(store, settings, "bill-55120", key, "hold", TODAY, note_id="lunch0")
