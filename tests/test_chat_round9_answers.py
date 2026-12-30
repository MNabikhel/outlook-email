"""Ask CloseDesk with no model, where an answer went wrong: another email than the open one, a payment caution left out, a
month's bills not found, a payment run taken for the bills due. Today is Tuesday December 22, 2026."""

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
    ("REPAIR", "Marlowe Racking", "ar@marloweracking.example", 5, "Invoice MR-301", "Invoice MR-301 is attached.",
     [_pdf("MR-301.pdf", "Marlowe Racking", "INVOICE", "Invoice Number: MR-301", "Invoice Date: December 10, 2026", "Due Date: January 9, 2027", "Bill To: Wrenfield Supply", "Description: Forklift repair $1,700.00", "Description: Site visit $180.00", "Total Due: $1,880.00")]),
    ("RENT", "Corvane Estates", "billing@corvane.example", 6, "January rent", "Rent for January is $7,300.00, due January 4, 2027.", []),
    ("REAL", "Rufus Hale", f"rufus.hale@{OURS}", 2, "Board pack", "Dana, can you send me the board pack by Wednesday?\n\nRufus", []),
    ("WIRE", "Rufus Hale", "rufus.hale@wrenfield-mail.example", 0.2, "Urgent wire", "Dana, I need a wire of $23,900.00 sent today to a new supplier. I'm in a meeting, just reply here.\n\nRufus", []),
    ("HIRE", "Nell Garrow", f"nell.garrow@{OURS}", 1.5, "New hire: Otto Finch", "Dana,\n\nOtto Finch joins as staff accountant in January. Can you set up his access?\n\nNell", []),
    ("LATE", "Bevan Freight", "ar@bevanfreight.example", 9, "Reminder", "This is overdue and must be settled. We must ask you to act.", []),
    ("LETTER", "Imogen Sharpe", "imogen@sharpelaw.example", 3, "Engagement letter", "Dana, our letter is attached. Please sign and return it by January 6, 2027.",
     [_pdf("Engagement letter.pdf", "Sharpe Law", "ENGAGEMENT LETTER", "Hourly rate: $385", "Term: February 1, 2027 to January 31, 2028")]),
    ("RUN", "Una Fenn", f"una.fenn@{OURS}", 0.4, "Thursday payment run", "Dana,\n\nHere is the list for Thursday's payment run. Can you approve it by Wednesday?\n\nUna", [_csv("run_1224.csv", "Vendor,Invoice,Amount\nCorvane Estates,Rent,410.00\nBevan Freight,BF-9,95.25\nTotal,,505.25\n")]),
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


def test_a_payment_run_that_was_sent_is_not_the_bills_due_then(talk):
    talk("how much is the thursday payment run")
    assert talk.ids[:1] == ["RUN"]
