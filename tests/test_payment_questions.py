"""An email that asks "where is our payment?" opens with what is known about the invoices it names, and the reply starts
from that: facts to whom the invoices are from, and none to anybody else (payment_questions.py)."""

from __future__ import annotations

import re
import time
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient

from controller_inbox import assistant, bills, mail_words, payment_questions, services
from controller_inbox.assistant import draft_reply
from controller_inbox.folder_mail import ingest_folder
from controller_inbox.models import DocumentType
from helpers import PAGE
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
        ("invoices 100 units", []),
    ],
)
def test_every_number_after_invoices_is_read(text, numbers):
    assert payment_questions._listed(text) == numbers


# The box ------------------------------------------------------------------------------------------------------------


def test_each_line_says_what_is_known(drop, box, harbor):
    found = box(chase(drop))
    assert said(found) == {
        "55120": "came in Nov 6, due Dec 5, on your bills, 16 days late",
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
    lines = said(box(drop("Payment", "When will invoices RC-2219, RC-2220 and RC-2201 ($18,900.00) be paid?")))
    assert lines["RC-2219"] == "came in Dec 1, due Dec 31 (Net 30 from Dec 1), on your bills, in 10 days, put away until Mon Jan 4, 2027"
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
        assert answer["text"] == plain and "The model changed a fact" in answer["note"]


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


def test_a_long_email_is_read_quickly(store, settings, drop, box):
    begun = time.perf_counter()
    mail_words.asks_when_paid("Invoice", "when we can expect the invoice 1 and did we " * 5000)
    payment_questions._listed("invoices 5512, " * 14_000)
    email = drop("Invoices", "When will these be paid? invoices " + " and ".join(f"55{n:03}" for n in range(900)))
    assert len(box(email)["lines"]) == payment_questions.MOST_LINES and "more they name" in box(email)["more"]
    assert time.perf_counter() - begun < 20
