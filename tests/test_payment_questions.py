"""An email that asks "where is our payment?" opens with what is known about the invoices it names, and the reply starts
from that: facts to whom the invoices are from, and none to anybody else (payment_questions.py)."""

from __future__ import annotations

import re
import time
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient

from controller_inbox import asked_numbers, assistant, bills, mail_words, payment_questions, services
from controller_inbox.assistant import draft_reply
from controller_inbox.digest import build_digest
from controller_inbox.folder_mail import ingest_folder
from controller_inbox.models import DocumentType
from helpers import PAGE, in_time
from pdffactory import Text, build_pdf

TODAY = date(2026, 12, 21)
NOW = datetime(2026, 12, 21, 20, 0, tzinfo=timezone.utc)
RIDGE = "Denise Ruiz <ar@ridgelineconcrete.example>"
HARBOR = "Janet Cole <ar@harborequipment.example>"
MARCUS = "Marcus Webb <marcus.webb@horizongoods.example>"


def pdf(*lines: str) -> bytes:
    return build_pdf([[Text(60, 740 - 18 * i, line, size=11) for i, line in enumerate(lines)]])


def invoice(number: str, total: str, *more: str) -> list[tuple[str, bytes]]:
    return [(f"{number}.pdf", pdf("INVOICE", f"Invoice Number: {number}", *more, f"Total Due: {total}"))]


@pytest.fixture
def drop(store, settings):
    """Drops one email in the folder, has it read, and returns it as stored. ``day``: of December 2026, or before."""
    settings.ensure_data_dir()
    count = 0

    def _drop(subject: str, body: str = "", *, sender=RIDGE, day=21, files=(), reply_to="", to="AP Team <ap@horizongoods.example>"):
        nonlocal count
        count += 1
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = sender, to, subject
        message["Date"] = datetime(2026, 12, 1, 9, count % 60, tzinfo=timezone.utc) + timedelta(days=day - 1)
        message["Message-ID"] = f"<{count}@test.example>"
        if reply_to:
            message["Reply-To"] = reply_to
        message.set_content(body)
        for name, data in files:
            message.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
        (settings.inbox_incoming / f"m{count}.eml").write_bytes(message.as_bytes())
        records = ingest_folder(store, settings, now=NOW)
        assert len(records) == 1
        return store.get_email(records[0].id)

    return _drop


@pytest.fixture
def box(store, settings):
    return lambda email: payment_questions.known(store, settings, store.get_email(email.id), TODAY)


@pytest.fixture
def reply(store, settings):
    return lambda email, **more: draft_reply(settings, store.get_email(email.id), store=store, today=TODAY, **more)


@pytest.fixture
def harbor(drop):
    """Harbor's invoice 55120, received Nov 6."""
    return drop("Harbor Equipment Rental - Invoice 55120", "Invoice 55120 attached.\n\nJanet", sender=HARBOR, day=-24, files=invoice("55120", "$2,310.00", "Due Date: 12/05/2026"))


CHASE = "Hi,\n\nCan you please let me know when we can expect payment on invoices 55120 ($2,310.00) and 55163 ($1,145.00)? Both are past due.\n\nJanet Cole"


def chase(drop, **more):
    return drop("Where is our payment?? Invoices 55120 and 55163", CHASE, **{"sender": HARBOR, **more})


def said(found) -> dict[str, str]:
    return {line["number"]: line["text"] for line in found["lines"]}


# Which emails ask --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "When can we expect payment on invoices 55120 and 55163?",
        "Can you let me know when we can expect payment on invoice 55120?",
        "Can you tell me when invoices RC-2207, RC-2212 ($4,310.00) and RC-2219 will be paid?",
        "Where is our payment for invoice 55120?",
        "I'm wondering where our money is for bill 55120.",
        "Please advise payment date for invoice 8841.",
        "Did we pay this one? Janet is calling me about invoice 55120.",
        "Can you find out why invoice RC-2201 hasn't been paid?",
        "status of invoice 7702 please",
        "Can you tell me when this will be paid?",
        "We have not received payment for invoice 7702. Can you check?",
        "Has VP-2051 been paid yet?",
        "Have VP-2051 and VP-2052 been paid?",
        "Can you tell me if VP-2051 has been paid?",
        "Did VP-2051 get paid?",
        "Is VP-2051 scheduled for payment?",
        "Where are we on payment for our open invoices?",
        "Where do things stand on payment?",
        "Following up on VP-2051 and VP-2052. When can we expect the check?",
        "Has a check been cut for VP-2051?",
        "When will the check for VP-2051 go out?",
        "Is there a payment date for VP-2051?",
        "What's the hold up on VP-2051? It is still unpaid.",
        "We have not received payment for invoice # VP-2051 dated 12/14/2026. Please let us know when it was mailed.",
        "We still haven't received payment for invoice 7702. Please advise.",
    ],
)
def test_a_question_about_payment_is_one_however_it_is_put(body):
    assert mail_words.asks_when_paid("Hello", body)


@pytest.mark.parametrize(
    "body",
    [
        "Your payment of $12,400.00 for invoice 1201 is scheduled for Friday.",
        "Did you receive our payment for invoice 1187?",
        "Can you confirm whether the payment for invoice 1187 was received?",
        "Past due invoices are charged 1.5%.",
        "Approved, but when the CO is signed invoice 77 will be paid.",
        "Where is the payment supposed to go for invoice 77?",
        "When this invoice is paid we will release the lien.",
        "Are you able to pay invoice 12 by credit card?",
        "VP-2051 has been paid. Thank you.",
        "If VP-2051 has been paid, please disregard this notice.",
        "Please have VP-2051 paid by Friday.",
        "We have VP-2051 marked as paid, can you confirm?",
        "Has our check for VP-2051 been received?",
        "When can we expect the check?",
        "When can we expect the background check for unit 204?",
        "Where are we on payment terms with them?",
        "Where are we on delivery of SO-4411?",
        "What is the status of PO-2210? The invoice was paid.",
        "Have the 12 days been paid out?",
        "We have not received payment for invoice 7702. Please remit.",
        "We have not received payment for invoice 7702. Let us know if you have any questions.",
    ],
)
def test_mail_that_only_speaks_of_payment_is_no_question(body):
    assert not mail_words.asks_when_paid("Hello", body)


def test_a_chase_for_two_invoices_is_a_reply_to_write_when_one_is_here(store, settings, drop, harbor):
    email = chase(drop)
    assert email.category == DocumentType.REPLY_NEEDED
    listed = [bill["id"] for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]]
    assert listed == [harbor.id], "what is owed on 55120 is counted once"


def test_a_chase_for_an_invoice_that_never_came_says_so_on_the_bills(store, settings, drop):
    email = drop("Invoice 7702", "Invoice 7702 for $900.00 is past due. When can we expect payment?")
    row, = [bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]]
    assert row["id"] == email.id and row["note"] == bills.ONLY_ASKED


@pytest.mark.parametrize("asker", [HARBOR, "Tony Vega <tony@horizongoods.example>"])
@pytest.mark.parametrize("words", ["When will invoice 55120 for $2,310.00 be paid?", "When will these invoices be paid?\n\n55120 11/06/2026 $2,310.00\n55163 11/20/2026 $1,145.00",
                                   "Invoice 55120 for $2,310.00 is past due. When can we expect payment?"])
def test_the_invoice_that_comes_after_the_question_is_the_bill(store, settings, drop, box, asker, words):
    from controller_inbox import today

    drop("Pour on Friday", "The pump truck comes at 7 on Friday.", day=2)
    email = drop("Invoice 55120", words, sender=asker, day=18)
    bill = drop("Invoice 55120", "Here is the copy.", sender=HARBOR, day=19, files=invoice("55120", "$2,310.00", "Due Date: 12/05/2026"))
    email = store.get_email(email.id)
    assert email.category == DocumentType.REPLY_NEEDED and "duplicate_invoice" not in store.get_email(bill.id).flags
    assert not any("duplicate" in task.title for task in store.get_email(bill.id).actions)
    late = next(group for group in bills.board(store, settings, TODAY)["groups"] if group["key"] == "overdue")
    assert [row["id"] for row in late["bills"]] == [bill.id] and late["owed"] == 1 and late["totals"] == ["$2,310.00"]
    assert today._what_next(store, settings, TODAY)[0] == 1
    store.set_done(email.id, True)
    assert "done" not in bills.board(store, settings, TODAY)["groups"][0]["bills"][0]["note"]


@pytest.mark.parametrize(
    ("text", "numbers"),
    [
        ("invoices 55120 ($2,310.00) and 55163 ($1,145.00)", ["55120", "55163"]),
        ("invoice nos. 7701, 7702 & 7703", ["7701", "7702", "7703"]),
        ("invoices DE-501 ($3,000.00) and DE-512", ["DE-501", "DE-512"]),
        ("invoices 2025 and 2026", []),
        ("invoices 30 days past due", []),
        ("invoices 1,200 units", []),
        ("invoice 88213 - 24118 Riverside", ["88213"]),
        ("invoices 1000 units", []),
    ],
)
def test_every_number_after_invoices_is_read(text, numbers):
    assert [one.number for one in asked_numbers.read(text) if one.sure] == numbers


@pytest.mark.parametrize(
    ("text", "numbers"),
    [
        ("When will these invoices be paid?\n\n55120 11/06/2026 $2,310.00\n55163 11/20/2026 $1,145.00\n\nJanet\n555-201-4410", {"55120": 2310.0, "55163": 1145.0}),
        ("Please advise when the invoices below will be paid:\n- 55120, $2,310.00\n- 55163, $1,145.00\n- 55170", {"55120": 2310.0, "55163": 1145.0, "55170": None}),
        ("When will these be paid?\n\nPO \tInvoice \tAmount\n4410 \t55120 \t$2,310.00\n4410 \t55163 \t$1,145.00\n", {"55120": 2310.0, "55163": 1145.0}),
        ("Open invoices:\n1. 11/06/2026 RC-2207 $900.00 $400.00\n2. 11/20/2026 RC-2212 $1,145.00", {"RC-2207": None, "RC-2212": 1145.0}),
        ("When will invoices 55120 and 55163, totaling $3,455.00, be paid?", {"55120": None, "55163": None}),
        ("When will invoices 55120, 55163 for $3,455.00 be paid?", {"55120": None, "55163": None}),
        ("Invoice 55120 has a late fee of $46.20. When will it be paid?", {"55120": None}),
        ("Invoice 55120: $46.20 late fee. When will it be paid?", {"55120": None}),
        ("When will invoice 55120 dated 11/06/2026 for $2,310.00 be paid?", {"55120": 2310.0}),
        ("When will invoices RC-2207/RC-2212 be paid?", {"RC-2207": None, "RC-2212": None}),
        ("Hi, when can we expect payment on the invoice for 1420 Riverside Drive? It is invoice 55120.", {"55120": None}),
        ("When will the invoice for 500 Oak Street be paid?", {}),
        ("When will the invoices for 500 Oak Street be paid?", {}),
        ("Invoice 55120 is on the way to being 60 days late.", {"55120": None}),
        ("When will pay apps 3 and 4 be paid?", {"Pay app 3": None, "Pay app 4": None}),
        ("When will pay application #4 for Riverside Medical be paid?", {"Pay app 4": None}),
    ],
)
def test_each_way_to_name_an_invoice_and_its_amount(text, numbers):
    assert {one.number: one.says and one.says[1] for one in asked_numbers.read(text) if one.sure} == numbers


# The box ------------------------------------------------------------------------------------------------------------


def test_each_line_says_what_is_known(drop, box, harbor):
    found = box(chase(drop))
    assert said(found) == {
        "55120": "came in Nov 6, due Dec 5 (16 days late), on your bills",
        "55163": "not in your mail. They say $1,145.00",
    }
    assert found["lines"][0]["amount"] == "$2,310.00" and found["lines"][0]["id"] == harbor.id
    assert found["careful"] == "" and found["foot"] == "CloseDesk has your mail from Nov 6 on. CloseDesk can't see what has been paid."


def test_terms_no_day_done_and_put_away(store, settings, drop, box):
    net = drop("Invoice RC-2219", "Attached.", day=1, files=invoice("RC-2219", "$6,120.00", "Invoice Date: 12/01/2026", "Terms: Net 30"))
    drop("Invoice RC-2220", "Attached.", day=2, files=invoice("RC-2220", "$50.00"))
    paid = drop("Invoice RC-2201", "Attached.", day=3, files=invoice("RC-2201", "$18,400.00", "Due Date: 12/10/2026"))
    store.set_done(paid.id, True)
    store.set_later(net.id, "2027-01-04")
    lines = said(box(drop("Payment", "When will invoices RC-2201 ($18,900.00), RC-2219 and RC-2220 be paid?")))
    assert lines["RC-2219"] == "came in Dec 1, due Dec 31 (Net 30 from Dec 1; in 10 days), on your bills, put away until Mon Jan 4, 2027"
    assert lines["RC-2220"] == "came in Dec 2, no due date read, on your bills"
    assert re.fullmatch(r"came in Dec 3, due Dec 10\. You marked it done \w{3} \d+(, \d{4})?\. They say \$18,900\.00", lines["RC-2201"])


def test_an_invoice_only_their_statement_names(drop, box):
    drop("December statement", "Our statement of account is attached.", day=18, files=[("Statement.pdf", pdf("STATEMENT OF ACCOUNT", "Invoice RC-2212  $4,310.00", "Balance due $4,310.00"))])
    line, = box(drop("RE: Invoice RC-2212", "Following up on RC-2212, $4,310.00, now past due. Can you tell me when this will be paid?"))["lines"]
    assert line["text"] == "not in your mail, only named in their Dec 18 statement. They say $4,310.00"


def test_an_earlier_chase_is_not_the_invoice(drop, box, reply):
    drop("Pour on Friday", "The pump truck comes at 7 on Friday.", day=2)
    drop("Invoice RC-2212", "Invoice RC-2212 for $4,310.00 is late. When can we expect payment?", day=10)
    email = drop("Invoice RC-2212", "Any update on invoice RC-2212? When will it be paid?")
    assert box(email)["lines"][0]["text"] == "not in your mail, only named in their Dec 10 email"
    assert "We don't have RC-2212. Could you send a copy?" in reply(email)["text"]


def test_invoices_in_lines_are_answered_and_not_billed_again(store, settings, drop, box, reply, harbor):
    email = drop("Open invoices", "When will these invoices be paid?\n\n55120 11/06/2026 $2,310.00\n55163 11/20/2026 $1,145.00\n\nJanet", sender=HARBOR)
    assert email.category == DocumentType.REPLY_NEEDED
    assert bills.board(store, settings, TODAY)["totals"] == ["$2,310.00"]
    assert said(box(email))["55163"] == "not in your mail. They say $1,145.00"
    assert "We don't have 55163. Could you send a copy?" in reply(email)["text"]


@pytest.mark.parametrize("written", ["55120/55122", "55120 / 55122", "55120-55122"])
def test_joined_numbers_are_each_looked_up(drop, box, reply, harbor, written):
    drop("Invoice 55122", "Attached.", sender=HARBOR, day=2, files=invoice("55122", "$80.00"))
    email = drop("Payment", f"When will invoices {written} be paid?", sender=HARBOR)
    assert email.category == DocumentType.REPLY_NEEDED
    lines = said(box(email))
    assert lines["55120"].startswith("came in Nov 6") and lines["55122"].startswith("came in Dec 2")
    text = reply(email)["text"]
    assert "don't have" not in text and written not in text
    if "-" in written:
        assert "check whether they mean it too" in lines["55121"] and "We're checking 55121" in text


def test_a_joined_number_that_is_one_stays_one_and_a_doubtful_one_is_looked_at(drop, box, reply, harbor):
    drop("Invoice 4410-4412", "Attached.", sender=HARBOR, day=2, files=invoice("4410-4412", "$80.00"))
    assert list(said(box(drop("Payment", "When will invoice 4410-4412 be paid?", sender=HARBOR)))) == ["4410-4412"]
    email = drop("Payment", "When will invoices 55120/63 be paid?", sender=HARBOR)
    line, = box(email)["lines"]
    assert line["state"] == "look" and "one invoice or several" in line["text"] and "don't have" not in reply(email)["text"]


def test_a_place_after_invoice_is_no_number(drop, box, reply, harbor):
    email = drop("Payment", "Hi, when can we expect payment on the invoice for 1420 Riverside Drive? It is invoice 55120.", sender=HARBOR)
    assert list(said(box(email))) == ["55120"]
    email = drop("Payment", "When will the invoice for 500 Oak Street be paid?", sender=HARBOR)
    assert box(email)["head"].startswith("They named no invoice. On") and "We have 55120" in reply(email)["text"]


def test_a_corrected_invoice_tells_both_and_the_reply_neither(drop, box, reply):
    drop("Invoice 77002", "Attached.", sender=HARBOR, day=1, files=invoice("77002", "$900.00", "Due Date: 12/05/2026"))
    drop("Revised invoice 77002", "Attached, corrected.", sender=HARBOR, day=4, files=invoice("77002", "$700.00", "Due Date: 01/15/2027"))
    email = drop("Invoice 77002", "When will invoice 77002 ($700.00) be paid?", sender=HARBOR)
    line, = box(email)["lines"]
    assert line["text"] == "came in Dec 1, due Dec 5 (16 days late), on your bills. Another came in Dec 4: $700.00, due Jan 15, 2027. Check which one is right"
    answer = reply(email)
    assert "We're checking 77002 and will get back to you by [day]." in answer["text"] and "Dec" not in answer["text"]
    assert "Look at 77002 in What you know first." in answer["note"]


def test_a_file_that_was_not_read_says_look_there(store, drop, box, reply):
    drop("November bill", "Attached.", day=1, files=[("scan.pdf", pdf("Concrete, 40 CY") + b" " * 3000)])
    with store.connect() as conn:
        conn.execute("UPDATE attachments SET extracted_text = ''")
    email = drop("Invoice RC-2212", "When will invoice RC-2212 be paid?")
    assert box(email)["lines"][0]["text"] == "not found, but CloseDesk couldn't read scan.pdf from their Dec 1 email. Look there first"
    text = reply(email)["text"]
    assert "We're checking RC-2212 and will get back to you by [day]." in text and "don't have" not in text


def test_no_number_lists_their_open_bills(drop, box, reply, harbor):
    drop("Invoice RC-2219", "Attached.", day=9, files=invoice("RC-2219", "$6,120.00", "Due Date: 01/09/2027"))
    found = box(drop("Payment", "Hi, when can we expect payment?", sender=HARBOR))
    assert found["head"] == "They named no invoice. On your bills from them:" and list(said(found)) == ["55120"]
    store_done = drop("Payment", "Hi, when can we expect payment?", sender="Joe Bell <joe@other.example>")
    assert box(store_done)["lines"] == [] and "55120" not in reply(store_done)["text"]


def test_a_colleagues_words_are_quoted_not_judged(drop, box, reply):
    drop("Invoice RC-2207", "Attached.", day=1, files=invoice("RC-2207", "$22,750.00", "Due Date: 12/20/2026"))
    drop("RE: Invoice RC-2207", "Dan,\n\nDon't pay invoice RC-2207 in full. They billed 110 CY and our tickets show 104 CY.\n\nMarcus", sender=MARCUS, day=15)
    email = drop("Invoice RC-2207", "When will invoice RC-2207 be paid?")
    note, = box(email)["lines"][0]["notes"]
    assert note["who"] == "Marcus Webb" and note["words"].startswith("Don't pay invoice RC-2207 in full. They billed 110 CY")
    answer = reply(email)
    assert "Marcus Webb wrote about RC-2207: read it before you answer." in answer["note"]
    assert not re.search(r"Marcus|110|104|full|22,750|\$|hold|dispute", answer["text"])


def test_a_bill_on_hold_is_said_to_you_and_not_to_them(store, settings, drop, box, reply):
    bill = drop("Invoice RC-2207", "Attached.", day=1, files=invoice("RC-2207", "$22,750.00", "Due Date: 12/20/2026"))
    email = drop("Invoice RC-2207", "When will invoice RC-2207 be paid?")
    assert "on hold" not in said(box(email))["RC-2207"]
    services.mark_paying(store, settings, bill.id, "", "hold", TODAY, reason="waiting for the waiver")
    assert "on hold (you, Dec 21: waiting for the waiver)" in said(box(email))["RC-2207"]
    answer = reply(email)
    assert "hold" not in answer["text"] and "waiver" not in answer["text"]
    assert "RC-2207 is on hold (you, Dec 21: waiting for the waiver). The reply doesn't say so." in answer["note"]
    drop("RE: Invoice RC-2207", "Don't pay invoice RC-2207 in full.", sender=MARCUS, day=20)
    services.mark_paying(store, settings, bill.id, bills.of_email(store, settings, bill, TODAY)[0].key, "undo", TODAY)
    assert "on hold (Marcus Webb, Dec 20)" in said(box(email))["RC-2207"]


def test_the_box_is_not_on_an_invoice_nor_on_other_mail(drop, box, harbor):
    assert box(harbor) is None
    assert box(drop("Lunch", "Are you free on Friday? The invoice 55120 crew is in town.", sender=HARBOR)) is None
    again = drop("Invoice 55120, second copy", "Attached again. When can we expect payment?", sender=HARBOR, files=invoice("55120", "$2,310.00"))
    assert box(again) is None
    assert box(drop("Invoice 1187", "Did you receive our payment for invoice 1187?", sender="AP <ap@customer.example>")) is None


def pay_app(n: int, day: int, drop, **lines):
    from test_payapp import form
    from test_payapp import pdf as printed

    paper = printed(form(n=n, **lines), name=f"Pay App {n}.pdf")
    return drop(f"Riverside Medical - Pay App {n}", "Attached.", sender=SUMMIT, day=day, files=[(paper.filename, paper.content)])


SUMMIT = "Dale Reyes <billing@summitelectric.example>"


def test_a_pay_app_is_known_by_its_number(drop, box, reply):
    pay_app(3, -12, drop)
    pay_app(4, 11, drop)
    email = drop("Payment", "When will pay app 4 for Riverside Medical be paid?", sender=SUMMIT)
    line, = box(email)["lines"]
    assert line["number"] == "Pay app 4" and line["text"].startswith("came in Dec 11")
    assert "We have pay app 4. It came in Dec 11" in reply(email)["text"] and "pay app 3" not in reply(email)["text"]
    email = drop("Payment", "When will we be paid?", sender=SUMMIT)
    assert list(said(box(email))) == ["Pay app 3", "Pay app 4"] and "no number" not in reply(email)["text"]
    email = drop("Payment", "When will pay app 5 be paid?", sender=SUMMIT)
    assert said(box(email)) == {"Pay app 5": "not in your mail"} and "We don't have pay app 5. Could you send a copy?" in reply(email)["text"]


def test_a_pay_app_that_was_replaced_is_not_the_one_told(drop, box):
    pay_app(4, 3, drop)
    from test_payapp import form
    from test_payapp import pdf as printed

    rows = [row.replace("38,700.00", "36,000.00") for row in form(n=4)]
    paper = printed(rows, name="Pay App 4 revised.pdf")
    drop("Pay App 4 revised", "Attached.", sender=SUMMIT, day=11, files=[(paper.filename, paper.content)])
    line, = box(drop("Payment", "When will pay app 4 be paid?", sender=SUMMIT))["lines"]
    assert line["text"].startswith("came in Dec 11") and line["amount"] == "$36,000.00"


def test_another_subcontractors_pay_app_is_not_theirs(drop, box, reply):
    pay_app(4, 3, drop)
    email = drop("Payment", "When will pay app 4 be paid?", sender=HARBOR)
    assert "38,700" not in str(box(email)) and "We have" not in reply(email)["text"]


# Who asks -----------------------------------------------------------------------------------------------------------


def nothing_told(text: str) -> bool:
    return payment_questions.NO_FACTS in text and not re.search(r"\d|\[day|We have|don't have", text)


@pytest.mark.parametrize(
    "sender", ["Janet Cole <ar@harborequipment-ap.example>", "Janet Cole <janet.cole@gmail.com>", "Carl Dietz <ar@newvendorsupply.example>"]
)
def test_somebody_else_asking_gets_a_caution_and_no_facts(drop, box, reply, harbor, sender):
    email = chase(drop, sender=sender)
    if (found := box(email)) is None:
        assert "fraud_risk" in email.flags  # held: today's safety reply, and no box
        assert reply(email)["mode"] == "safety"
        return
    assert found["careful"] and "on your bills" not in str(found["lines"])
    answer = reply(email)
    assert nothing_told(answer["text"]) and answer["note"] == found["careful"]


def test_a_first_time_sender_gets_no_facts(drop, box, reply):
    email = drop("Payment status", "Hi, please confirm the payment date for invoice 8841 and which account it will be sent to.", sender="Carl Dietz <ar@newvendorsupply.example>")
    assert box(email)["careful"].startswith(("First mail from newvendorsupply.example.", "Worth a second look"))
    assert nothing_told(reply(email)["text"])


def test_an_answer_that_goes_elsewhere_has_no_facts(drop, box, reply, harbor):
    email = chase(drop, reply_to="pay@other.example")
    assert box(email)["careful"]
    assert nothing_told(reply(email)["text"])


def test_a_known_vendor_naming_anothers_invoice_is_told_nothing_of_it(drop, box, reply, harbor):
    drop("Pour on Friday", "The pump truck comes at 7 on Friday.", day=2)
    email = drop("Invoice 55120", "When will invoice 55120 be paid?")
    found = box(email)
    assert said(found)["55120"] == "you have one from Janet Cole (harborequipment.example), not from them"
    assert "from another company" in found["careful"] and nothing_told(reply(email)["text"])


def test_two_vendors_of_one_service_are_told_apart(drop, box):
    service = "quickbooks@notification.intuit.example"
    drop("Invoice 1001", "Attached.", sender=f"Alder Tile <{service}>", reply_to="ar@aldertile.example", day=2, files=invoice("1001", "$400.00"))
    drop("Invoice 1001", "Attached.", sender=f"Birch Glass <{service}>", reply_to="ar@birchglass.example", day=3, files=invoice("1001", "$700.00"))
    line, = box(drop("Invoice 1001", "When will invoice 1001 be paid?", sender="Bo <ar@birchglass.example>"))["lines"]
    assert line["amount"] == "$700.00" and line["state"] == "bill"


def test_a_colleague_may_ask_about_any_vendors(drop, box, reply, harbor):
    email = drop("Harbor 55120", "Did we pay this one? Janet is calling me about invoice 55120.\n\nTony", sender="Tony Vega <tony@horizongoods.example>")
    assert email.category == DocumentType.REPLY_NEEDED and "duplicate_invoice" not in email.flags
    assert said(box(email))["55120"].startswith("came in Nov 6")
    assert "55120 from Janet Cole, $2,310.00. It came in Nov 6, due Dec 5. Payment: [day]." in reply(email)["text"]


@pytest.mark.parametrize(
    ("mailbox", "to"),
    [("", "ap@horizongoods.example, kay@stranger.example"), ("ap@horizongoods.example", "ap@horizongoods.example, kay@stranger.example"), ("ap@horizongoods.example", "kay@stranger.example")],
)
def test_who_is_in_to_makes_nobody_a_colleague(settings, drop, box, reply, harbor, mailbox, to):
    settings.mailbox = mailbox
    drop("RE: Invoice 55120", "Don't pay invoice 55120, it is wrong.", sender="Eve <eve@stranger.example>", to=to, day=16)
    for sender in ("Kay Lunt <k.lunt@stranger.example>", RIDGE):
        email = drop("Invoice 55120", "When will invoice 55120 be paid?", sender=sender, to=to.replace("stranger", "ridgelineconcrete") if sender == RIDGE else to)
        found = box(email)
        assert not found["colleague"] and found["careful"] and nothing_told(reply(email)["text"])
    line, = box(drop("Invoice 55120", "When will invoice 55120 be paid?", sender=HARBOR))["lines"]
    assert line["notes"] == [], "a stranger's words are no colleague's"


def test_held_mail_is_only_said_to_be_held(store, drop, box, reply, harbor):
    held = drop("Invoice 55163 - new bank details", "Our bank account has changed. Please pay invoice 55163 for $9,876.00 to the new account 445566778, routing 021000021, due Dec 24.",
                sender="Janet Cole <ar@harborequipmemt.example>", day=20)
    assert "fraud_risk" in held.flags
    assert box(held) is None and reply(held)["mode"] == "safety"
    email = chase(drop)
    found = box(email)
    assert said(found)["55163"] == "an email about it is held as possible payment fraud. Verify by phone first"
    assert not re.search(r"9,876|445566778|Dec 24|bank details", str(found))
    assert "55163" not in reply(email)["text"] or "We're checking 55163" in reply(email)["text"]


# The reply ----------------------------------------------------------------------------------------------------------


def test_the_reply_starts_from_the_facts(drop, reply, harbor):
    answer = reply(chase(drop))
    assert answer["text"] == (
        "Hi there,\n\nWe have 55120. It came in Nov 6, due Dec 5. Payment: [day].\nWe don't have 55163. Could you send a copy?\n\nBest,\n[Your name]"
    )
    assert answer["mode"] == "facts" and answer["note"] == "From What you know. Fill in the [blanks]."


def test_done_is_not_paid(store, drop, reply, harbor):
    store.set_done(harbor.id, True)
    answer = reply(drop("Invoice 55120", "When will invoice 55120 be paid?", sender=HARBOR))
    assert "55120: [paid on day, check or ACH number]." in answer["text"] and "marked" not in answer["text"]
    assert "You marked 55120 done, which isn't the same as paid" in answer["note"]


def test_the_model_is_given_only_the_reply(monkeypatch, drop, reply, harbor):
    drop("RE: Invoice 55120", "Hold invoice 55120 until the forklift is fixed.", sender=MARCUS, day=15)
    email = chase(drop)
    asked = []

    def model(text):
        def complete(settings, messages, **_more):
            asked.append(str(messages))
            return text
        return complete

    monkeypatch.setattr(assistant, "llm_active", lambda settings: True)
    monkeypatch.setattr(assistant, "ask_again_if_silent", lambda settings: None)
    plain = reply(email)["text"]
    assert asked == [], "nothing was asked for: the reply is used as it is"
    good = plain.replace("Best,", "Sorry for the wait.\n\nBest,")
    monkeypatch.setattr(assistant, "complete_text", model(good))
    assert reply(email, instructions="say sorry for the wait")["text"] == good
    assert "forklift" not in asked[0] and "Marcus" not in asked[0] and "on your bills" not in asked[0]
    for wrong in (plain.replace("[day]", "Friday"), plain.replace("[day]", "$2,310.00 today"), plain.replace("55163", "that one")):
        monkeypatch.setattr(assistant, "complete_text", model(wrong))
        answer = reply(email, instructions="say sorry for the wait")
        assert answer["text"] == plain and "The model changed or added a fact" in answer["note"]


PLAIN = "Hi Janet,\n\nWe have 55120. It came in Nov 6, due Dec 5. Payment: [day].\nWe don't have 55163. Could you send a copy?\n\nBest,\n[Your name]"


@pytest.mark.parametrize(
    ("typed", "added"),
    [
        ("say sorry for the wait", "Sorry for the wait, and thank you for your patience."),
        ("say the check went out Friday", "The check went out on Friday."),
        ("tell them it is not approved yet", "It isn't approved yet."),
        ("ask for their W-9", "Could I also ask you for your W-9?"),
    ],
)
def test_a_models_reply_may_add_what_was_typed(typed, added):
    assert payment_questions.keeps_the_facts(PLAIN.replace("\n\nBest", f"\n\n{added}\n\nBest"), PLAIN, typed)


@pytest.mark.parametrize(
    ("typed", "added"),
    [
        ("say sorry for the wait", "Sorry for the wait. We have approved it."),
        ("say sorry for the wait", "Sorry for the wait. The check has been mailed."),
        ("say sorry for the wait", "Sorry for the wait, your payment is on its way."),
        ("say sorry for the wait", "Sorry for the wait. You will have it by the end of the week."),
        ("say sorry for the wait", "Sorry for the wait. It is in the next batch."),
        ("tell them it is not approved yet", "It is approved."),
        ("don't say when it is paid", "It is paid."),
        ("say the check went out Friday", "The check went out Monday."),
    ],
)
def test_a_models_reply_may_state_nothing_else_of_paying(typed, added):
    assert not payment_questions.keeps_the_facts(PLAIN.replace("\n\nBest", f"\n\n{added}\n\nBest"), PLAIN, typed)


def test_a_models_reply_keeps_each_line_and_blank():
    told = "Hi Janet,\n\nSorry for the wait. We have approved 55120, which came in Nov 6 and was due Dec 5, and the check has been mailed. We don't have 55163.\n\nBest,\n[Your name]"
    assert not payment_questions.keeps_the_facts(told, PLAIN, "say sorry for the wait")
    assert not payment_questions.keeps_the_facts(PLAIN.replace(" Payment: [day].", ""), PLAIN, "say sorry for the wait")


# The pages ----------------------------------------------------------------------------------------------------------


def test_both_views_have_the_box_and_show_words_as_words(store, settings, drop, harbor):
    from controller_inbox.web import create_app

    drop("RE: Invoice 55120", "Don't pay invoice 55120 <script>alert(1)</script> until I am back.", sender=MARCUS, day=15)
    email = chase(drop)
    client = TestClient(create_app(settings, store), headers=PAGE)
    known = client.get(f"/api/mail/{email.id}").json()["known"]
    assert [line["number"] for line in known["lines"]] == ["55120", "55163"]
    for path in (f"/inbox/{email.id}", f"/inbox/{email.id}/preview"):
        page = client.get(path).text
        assert "What you know" in page and "not in your mail. They say $1,145.00" in page and "<script>alert" not in page
    assert client.get(f"/api/mail/{harbor.id}").json()["known"] is None and "What you know" not in client.get(f"/inbox/{harbor.id}").text


@pytest.mark.parametrize("body, numbers", [
    ("Has 55120 been paid yet?", ["55120"]), ("Where are we on payment for our open invoices?", ["55120"]),
    ("Following up on 55120 and 55163. When can we expect the check?", ["55120", "55163"]),
])
def test_an_invoice_named_by_its_number_alone_gets_the_box(drop, box, harbor, body, numbers):
    email = drop("Checking in", body, sender=HARBOR)
    assert [line["number"] for line in box(email)["lines"]] == numbers


def test_a_long_email_is_read_quickly(store, settings, drop, box):
    def read(times):
        mail_words.asks_when_paid("Invoice", "when we can expect the invoice 1 and did we " * (times * 5))
        mail_words.asks_when_paid("Invoice", "has the check for vp-2051 been what is the status of 5512 where are we on have 5513 " * (times * 3))
        asked_numbers.read("invoices 5512, " * (times * 14))

    in_time(read, 1000, 10)
    begun = time.process_time()
    email = drop("Invoices", "When will these be paid? invoices " + " and ".join(f"55{n:03}" for n in range(900)))
    assert len(box(email)["lines"]) == payment_questions.MOST_LINES and "more they name" in box(email)["more"]
    assert time.process_time() - begun < 20


def test_a_chaser_that_asks_to_be_told_is_no_bill_of_its_own(store, settings, drop, harbor):
    asked = drop("Payment", "We have not received payment for invoice # 55120 dated 11/06/2026. Please let us know when it was mailed.", sender=HARBOR)
    assert asked.category != DocumentType.AP_INVOICE and "duplicate_invoice" not in asked.flags
    assert not [task.title for task in asked.actions if "Code and enter" in task.title]


def test_a_question_about_two_invoices_names_both_and_shows_neither_ones_amount(store, settings, drop, harbor):
    """One amount beside two numbers was read as the first one's, and was the other's."""
    from controller_inbox.web import create_app

    asked = drop("Payment", "When can we expect payment on invoices 55120 and 55163 ($1,145.00)?", sender=HARBOR)
    title = "Reply to Janet Cole: when will invoices 55120 and 55163 be paid"
    assert [task.title for task in asked.actions] == [title]
    client = TestClient(create_app(settings, store), headers=PAGE)
    row = next(one for one in build_digest(store, as_of=TODAY, generated_at=NOW, whole=True)["focus"] if one["email_id"] == asked.id)
    assert row["title"] == title and row["amount_label"] == "" and row["amount"] is None
    card = client.get(f"/api/mail/{asked.id}").json()
    assert (card["invoice"], card["amount_label"], card["fields"]["amount"], card["fields"]["also"]) == ("55120, 55163", "", "", ["$1,145.00"])
    page = client.get(f"/inbox/{asked.id}").text
    assert "<span>Invoices</span><b>55120, 55163</b>" in page and "<span>Amount</span><b>—</b>" in page


@pytest.mark.parametrize(("body", "amount"), [
    ("We have paid $12,500.00 by ACH today for your invoices INV-7001 and INV-7002.", "$12,500.00"),
    ("We have paid INV-7001 for $500.00 and INV-7002 for $700.00 by ACH today, $1,200.00 in total.", "$1,200.00"),
    ("We paid INV-7001 ($500.00) and INV-7002 ($700.00) by ACH today.", ""),  # neither is what they paid
])
def test_what_a_customer_paid_for_two_invoices_is_still_shown(drop, body, amount):
    email = drop("Remittance advice", f"Remittance advice: {body}", sender=HARBOR)
    assert email.category == DocumentType.REMITTANCE_ADVICE
    assert (email.invoice_shown, email.amount_shown) == ("INV-7001, INV-7002", amount)
    assert amount in email.summary and ("$" in email.summary) == bool(amount)
