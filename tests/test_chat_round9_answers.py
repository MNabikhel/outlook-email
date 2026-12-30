"""Ask CloseDesk with no model, a last look at what came out wrong: a letter that said something else than was typed, the
whole of a bill for one line of it, another email than the open one, one name at two addresses. An answer that may be
wrong is worse than none, so most of these are narrower than they were. Today is Tuesday December 22, 2026."""

from __future__ import annotations

import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from conftest import _test_settings
from controller_inbox import services, web
from controller_inbox.demo import make_pdf
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.store import Store
from test_chat_everyday import NOW, Talk


def _csv(name: str, text: str) -> RawAttachment:
    return RawAttachment(name, name, "text/csv", len(text), text.encode())


def _pdf(name: str, *rows: str) -> RawAttachment:
    data = make_pdf([list(rows)])
    return RawAttachment(name, name, "application/pdf", len(data), data)


OURS = "wrenfield.example"
MAIL = [
    # id, name, address, days ago, subject, text, files
    ("POL", "Abel Norcott", "abel.norcott@coverwell.example", 3, "Policy renewal", "Hi Dana,\n\nYour liability policy is up for renewal. Would you like us to go ahead?\n\nAbel", []),
    ("PO", "Hester Quill", f"hester.quill@{OURS}", 4, "PO 8812", "Dana,\n\nPlease approve PO 8812 for $3,150.00 to Marlowe Racking.\n\nHester", []),
    ("LUNCH", "Hester Quill", f"hester.quill@{OURS}", 0.5, "Lunch?", "Are you free for lunch on Wednesday?\n\nHester", []),
    ("RETURN", "Silas Brandt", "silas@brandt-tax.example", 2, "November sales tax return", "Hi Dana,\n\nThe return is attached. The tax due is $2,204.18, due December 28, 2026. Please confirm I can file it.\n\nSilas", []),
    ("REPAIR", "Marlowe Racking", "ar@marloweracking.example", 5, "Invoice MR-301", "Invoice MR-301 is attached.",
     [_pdf("MR-301.pdf", "Marlowe Racking", "INVOICE", "Invoice Number: MR-301", "Invoice Date: December 10, 2026", "Due Date: January 9, 2027", "Bill To: Wrenfield Supply", "Description: Forklift repair $1,700.00", "Description: Site visit $180.00", "Total Due: $1,880.00")]),
    ("RENT", "Corvane Estates", "billing@corvane.example", 6, "January rent", "Rent for January is $7,300.00, due January 4, 2027.", []),
    ("DISPUTE", "Tansy Kitchens", "accounts@tansykitchens.example", 1, "Invoice WS-4410", "Hi,\n\nYour invoice WS-4410 for $920.00 is wrong: we did not receive the second case. Can you send a credit?\n\nTansy Kitchens", []),
    ("PAID", "Orla Bakes", "accounts@orlabakes.example", 1, "Payment sent", "Hi, we paid invoice WS-4402 today by ACH, $1,460.00.", []),
    ("REMIT", "Delphin Hotels AP", "ap@delphin.example", 2, "Remittance advice", "Remittance advice: payment for the invoices in the file.", [_csv("delphin_remit.csv", "Invoice,Amount\n4390,800.00\n4391,450.50\n")]),
    ("GLASS", "Copperline Glass", "ar@copperline.example", 7, "Price list", "Our new price list is attached.", []),
    ("REAL", "Rufus Hale", f"rufus.hale@{OURS}", 2, "Board pack", "Dana, can you send me the board pack by Wednesday?\n\nRufus", []),
    ("WIRE", "Rufus Hale", "rufus.hale@wrenfield-mail.example", 0.2, "Urgent wire", "Dana, I need a wire of $23,900.00 sent today to a new supplier. I'm in a meeting, just reply here.\n\nRufus", []),
    ("HIRE", "Nell Garrow", f"nell.garrow@{OURS}", 1.5, "New hire: Otto Finch", "Dana,\n\nOtto Finch joins as staff accountant in January. Can you set up his access?\n\nNell", []),
    ("OPEN", "Nell Garrow", f"nell.garrow@{OURS}", 1.2, "Benefits window", "The benefits window closes on January 8. Pick your plan on the HR page.", []),
    ("DOOR", "Nell Garrow", f"nell.garrow@{OURS}", 1.1, "Front door", "Heads up: the front door is working again. No action needed.", []),
    ("LATE", "Bevan Freight", "ar@bevanfreight.example", 9, "Reminder", "This is overdue and must be settled. We must ask you to act.", []),
    ("LETTER", "Imogen Sharpe", "imogen@sharpelaw.example", 3, "Engagement letter", "Dana, our letter is attached. Please sign and return it by January 6, 2027.",
     [_pdf("Engagement letter.pdf", "Sharpe Law", "ENGAGEMENT LETTER", "Hourly rate: $385", "Term: February 1, 2027 to January 31, 2028")]),
    ("QUOTE", "Piers Lomax", "piers@lomaxsigns.example", 3, "Quote for signs", "Our quote for the signs is $5,300.00, good until January 12, 2027. Let me know.\n\nPiers", []),
    ("RUN", "Una Fenn", f"una.fenn@{OURS}", 0.4, "Thursday payment run", "Dana,\n\nHere is the list for Thursday's payment run. Can you approve it by Wednesday?\n\nUna", [_csv("run_1224.csv", "Vendor,Invoice,Amount\nCorvane Estates,Rent,410.00\nBevan Freight,BF-9,95.25\nTotal,,505.25\n")]),
    ("BUDGET", "Hester Quill", f"hester.quill@{OURS}", 8, "Mezzanine budget", "The budget is attached.\n\nHester", [_csv("Mezzanine budget.csv", "Line,Budget,Spent,Note\nTimber,4000,3900,\nLabor,9000,8200,\n")]),
]


@pytest.fixture(scope="module")
def wrenfield(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CONTROLLER_INBOX_LLM", "false")
        settings = _test_settings(tmp_path_factory.mktemp("wrenfield"))
        store = Store(settings.db_path)
        for one, name, address, days, subject, text, files in sorted(MAIL, key=lambda mail: -mail[3]):
            at = NOW - timedelta(days=days)
            process_message(RawMessage(
                id=one, subject=subject, sender_name=name, sender_email=address, received_at=at, body_text=text, body_preview="", has_attachments=bool(files),
                attachments=files, internet_message_id=f"<{one}@wrenfield.example>", threading={"to": [f"dana@{OURS}"]},
            ), store, settings, now=at)
    return settings, store


@pytest.fixture
def talk(wrenfield, monkeypatch):
    settings, store = wrenfield
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: NOW.date())
    return Talk(TestClient(web.create_app(settings, store)))


def _letter(said: str) -> str:
    """What the draft says between the greeting and the name, on one line; "" when nothing was drafted."""
    found = re.search(r"\n\nHi [^\n]+,\n\n(.*?)\n\nBest,", said, re.S)
    return " ".join(found[1].split()) if found else ""


# A letter says what was typed, to the person it was typed for -------------------------------------------------------------------

@pytest.mark.parametrize(("question", "email", "to", "says"), [
    ("reply not approved", "PO", "Hester Quill", "Not approved."),
    ("draft a reply not approved", "PO", "Hester Quill", "Not approved."),
    ("reply rejected", "PO", "Hester Quill", "Rejected."),
    ("reply not yet", "REAL", "Rufus Hale", "Not yet."),
    ("reply no thank you, too expensive", "QUOTE", "Piers Lomax", "No thank you, too expensive."),
    ("reply go ahead", "RETURN", "Silas Brandt", "Go ahead."),
    ("reply yes", "RETURN", "Silas Brandt", "Yes."),
    ("reply to abel no thanks", "", "Abel Norcott", "No thanks."),
    ("reply to abel that we want to go ahead with the renewal", "", "Abel Norcott", "We want to go ahead with the renewal."),
    ("reply to abel that we didn't ask for a renewal", "", "Abel Norcott", "We didn't ask for a renewal."),
    ("reply to abel that we are staying with our current broker", "", "Abel Norcott", "We are staying with our current broker."),
    ("reply to abel that it's fine with me", "", "Abel Norcott", "It's fine with me."),
    ("reply to marlowe that we're cancelling", "", "Marlowe Racking", "We're cancelling."),
    ("reply to marlowe no we won't pay this", "", "Marlowe Racking", "No we won't pay this."),
    ("reply to marlowe that mr-301 is approved", "", "Marlowe Racking", "MR-301 is approved."),
    ("tell silas yes go ahead", "", "Silas Brandt", "Yes go ahead."),
    ("tell him to file it", "RETURN", "Silas Brandt", "Please file it."),
    ("tell una not to pay bevan", "", "Una Fenn", "Please don't pay bevan."),
    ("tell abel norcott the renewal is fine", "", "Abel Norcott", "The renewal is fine."),
    ("tell nell garrow i'll look into it", "", "Nell Garrow", "I'll look into it."),
])
def test_a_letter_says_what_was_typed(talk, question, email, to, says):
    said = talk(question, email)
    assert said.startswith(f"A draft to **{to}**") and _letter(said) == says, said


@pytest.mark.parametrize("question", ["reply to not approved", "write abel a polite no", "tell abel about the renewal", "let abel know whether we agree", "reply next week", "reply to the email that abel sent"])
def test_what_is_not_clear_gets_no_letter(talk, question):
    assert not _letter(talk(question))


@pytest.mark.parametrize("question", ["tell hester the po is not approved", "tell hester no to the po", "reply to hester that po 8812 is approved"])
def test_a_po_is_answered_on_its_own_email(talk, question):
    assert "about **PO 8812**" in talk(question)


@pytest.mark.parametrize("email", ["DISPUTE", "PAID"])
def test_a_customers_email_is_not_in_the_queue(talk, email):
    said = talk("reply", email)
    assert "in the queue" not in said and "[Your reply here]" in said


def test_a_bill_that_came_is_in_the_queue(talk):
    assert "in the queue" in talk("reply", "REPAIR")


@pytest.mark.parametrize("question", ["tell rufus yes", "reply to rufus", "draft a reply to rufus hale saying ok", "tell rufus i sent it"])
def test_one_name_at_two_addresses_is_two_people(talk, question):
    said = talk(question)
    assert "nothing is drafted" in said and f"rufus.hale@{OURS}" in said and "rufus.hale@wrenfield-mail.example" in said and not _letter(said), said


def test_nothing_is_drafted_to_a_payment_caution(talk):
    said = talk("reply yes", "WIRE")
    assert said.startswith("No reply is drafted") and "all first, on a number you already have" in said and not _letter(said)


# With an email open ------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("question", "email"), [("when must he start", "HIRE"), ("when must i sign", "LETTER"), ("how much of this is overdue", "RENT")])
def test_an_ordinary_word_does_not_leave_the_open_email(talk, question, email):
    talk(question, email)
    assert "LATE" not in talk.ids


@pytest.mark.parametrize("question", ["how much is it", "what does he want", "when does he need it"])
def test_a_short_answer_about_a_payment_caution_says_to_call(talk, question):
    said = talk(question, "WIRE")
    assert re.search(r"call first|call the sender", said, re.I), said


# How much, and when ------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("question", ["how much is due in january", "how much is going out in january", "how much do we need for january", "what's the total for january", "how much do we have to pay in january"])
def test_a_month_is_the_bills_due_then(talk, question):
    said = talk(question)
    assert "Corvane Estates" in said and "Marlowe Racking" in said and "add up to" in said, said


@pytest.mark.parametrize(("question", "figure"), [("how much for the forklift repair", "1,700.00"), ("how much was the site visit", "180.00")])
@pytest.mark.parametrize("email", ["REPAIR", ""])
def test_a_line_of_a_bill_is_that_line(talk, question, figure, email):
    said = talk(question if email else f"{question} from marlowe", email)
    assert figure in said and "1,880.00" not in said, said


def test_a_part_that_is_not_on_the_bill_is_not_the_whole(talk):
    assert "1,880.00, due" not in talk("how much is the delivery fee", "REPAIR")


def test_an_empty_cell_gives_its_row(talk):
    said = talk("how much is the labor", "BUDGET")
    assert "****" not in said and "9" in said and re.search(r"8,?200", said), said


def test_a_rate_is_said_with_its_line(talk):
    assert "Hourly rate" in talk("how much is this", "LETTER")


@pytest.mark.parametrize(("question", "email"), [("when do we have to pay", "QUOTE"), ("when does it start", "LETTER"), ("when does it end", "LETTER")])
def test_another_day_is_not_given_for_the_one_asked(talk, question, email):
    assert not talk(question, email).startswith("**")


def test_a_payment_run_is_the_list_that_was_sent(talk):
    said = talk("how much is the thursday payment run")
    assert "505.25" in said and talk.ids == ["RUN"]
    assert talk("how much is the monday payment run") and talk.ids != ["RUN"]


# What isn't said for certain ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("question", ["anything from coper line", "do we have anything from coperline"])
def test_a_name_nearly_right_is_asked_about(talk, question):
    said = talk(question)
    assert "isn't in the mail" not in said and "Did you mean" in said and "Copperline Glass" in said, said


def test_no_is_only_said_when_nothing_may_be_asked(talk):
    said = talk("do i need to do anything", "OPEN")
    assert not said.startswith("**No") and "closes on January 8" in said, said
    assert talk("do i need to do anything", "DOOR").startswith("**No**")


def test_a_customer_who_wrote_that_they_paid_is_told(talk):
    said = talk("who paid us")
    assert "Delphin Hotels AP" in said and "Orla Bakes" in said and "$1,460.00" in said and "may not be complete" in said, said
