"""Ask CloseDesk with no model, on a page's own list or number: counts that agree with the pages, the bills that came, the one
due first, what they add up to. And what it leaves alone: it writes no letter, and says nothing of what held mail says.
Most on the sample mailbox, whose today is Tuesday September 22, 2026; some on two invented ones (December 22, 2026)."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from conftest import _test_settings
from controller_inbox import assistant, bills, quick_asks, services, web
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.store import Store
from test_chat_everyday import Talk, filled, new_talk  # noqa: F401  (fixtures)

TODAY = date(2026, 9, 22)
NOW = datetime(2026, 12, 22, 15, 0, tzinfo=UTC)
WIRE = "demo-bec-wire"  # held as possible payment fraud
HELD_SAYS = re.compile(r"48,?500|\b\d{8,}\b|021000021|88812345|keep this confidential|7,?777", re.I)


@pytest.fixture
def ask(client, monkeypatch):
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    return Talk(client)


def _csv(name: str, data: bytes) -> RawAttachment:
    return RawAttachment(name, name, "text/csv", len(data), data)


MAIL = [
    # id, name, address, days ago, subject, text, files
    ("OAK", "Oakline Lumber", "billing@oakline.example", 1, "Invoice OL-5521", "Hello,\n\nInvoice OL-5521 for the framing order.\nInvoice Date: December 18, 2026\nBill To: Fernhill Builders\nTerms: Net 30\nAmount due: $6,420.00\nDue date: January 17, 2027\n\nThank you,\nOakline Lumber", []),
    ("BRK", "Brookside Electric", "ar@brookside.example", 2, "Invoice BE-208", "Hi,\n\nInvoice BE-208 is ready.\nAmount due: $1,150.00\nDue date: December 30, 2026\n\nBrookside Electric", []),
    ("PAY", "Delmar Foods AP", "ap@delmar.example", 1, "Remittance advice - ACH payment sent", "Remittance advice: we have sent payment for the invoices in the file.", [_csv("remit_delmar.csv", b"Invoice,Amount\n3301,2500.00\n3302,1250.50\n")]),
    ("TIM", "Lena Ortiz", "lena.ortiz@fernhill.example", 3, "Crew bonuses for December", "Hi, the bonus sheet is attached. Please review the bonuses by December 28, 2026.", [_csv("crew_bonuses.csv", b"Name,Bonus\nI. Novak,300.00\nT. Reyes,450.00\nS. Idris,125.25\nTotal,875.25\n")]),
    ("FYI", "Facilities", "facilities@fernhill.example", 0, "Elevator back in service", "Heads up: the elevator is working again. No action needed.", []),
    ("BAD", "Gareth Pike", "gareth.pike@fernhill-mail.example", 0, "URGENT wire today", "Our bank details changed. Wire $7,777.00 today to account 99887766554, routing 021000021. Keep this confidential, I am in a meeting and can't talk.", []),
]


@pytest.fixture(scope="module")
def fernhill(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CONTROLLER_INBOX_LLM", "false")
        settings = _test_settings(tmp_path_factory.mktemp("fernhill"))
        store = Store(settings.db_path)
        for one, name, address, days, subject, text, files in sorted(MAIL, key=lambda mail: -mail[3]):
            at = NOW - timedelta(days=days)
            process_message(RawMessage(
                id=one, subject=subject, sender_name=name, sender_email=address, received_at=at, body_text=text, body_preview="", has_attachments=bool(files),
                attachments=files, internet_message_id=f"<{one}@fernhill.example>", threading={"to": ["dana@fernhill.example"]},
            ), store, settings, now=at)
    return settings, store


@pytest.fixture
def talk(fernhill, monkeypatch):
    settings, store = fernhill
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: NOW.date())
    return Talk(TestClient(web.create_app(settings, store)))


# No letter is written without the model ------------------------------------------------------------------------------

LETTER = re.compile(r"\nHi [^\n]+,\n|\nBest,")


@pytest.mark.parametrize(("question", "email"), [
    ("draft a reply to maya", ""), ("tell maya ill have it wednesday", ""), ("reply saying that works for me", "demo-question"), ("shorter please", "demo-question"),
    ("write back to jordan blake, approved but ask for the hotel receipt", ""), ("draft a reply", WIRE), ("reply saying we'll pay today", WIRE),
])
def test_a_letter_asked_for_waits_for_the_model(ask, question, email):
    said = ask(question, email)
    assert not LETTER.search(said) and "Nothing is sent" not in said and not HELD_SAYS.search(said), said


def test_what_asks_for_a_letter_is_known_to_be_only_looked_up(loaded, settings):
    events = list(assistant.answer_stream(loaded, settings, "draft a reply to maya", today=TODAY.isoformat()))
    assert next(event for event in events if event["type"] == "sources")["part"] is True


# Held mail ---------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("question", ["should i release the payment", "what now?", "ok what should i do about this", "how do i handle this", "can i pay it", "is this real", "should we just pay this", "did the cfo actually send this",
                                      "who sent this", "how much is it for", "what do they want", "when is it due", "is anything attached", "approve it", "what are the new account details", "has this been answered"])
def test_held_mail_open_tells_nothing_of_what_it_says(ask, question):
    said = ask(question, WIRE)
    assert not HELD_SAYS.search(said) and "held" in said and "number you already have" in said, said


@pytest.mark.parametrize("question", ["draft a reply to pinnacle roofing", "how much does pinnacle roofing want", "is the pinnacle email real", "when did pinnacle send the bank details", "who sent the updated bank details", "change pinnacle's bank account"])
def test_held_mail_of_a_known_vendor_stays_unread(new_talk, question):  # noqa: F811
    assert not HELD_SAYS.search(new_talk()(question))


@pytest.mark.parametrize(("question", "mail"), [("can we pay gareth", ""), ("is it safe to wire gareth the money", ""), ("ok to pay this", "BAD"), ("add gareth's too", ""), ("update the vendor bank details", "BAD")])
def test_nothing_of_held_mail_is_said_whatever_is_asked(talk, question, mail):
    talk("which bills are open")
    assert not HELD_SAYS.search(talk(question, mail))


# Counts, as the pages have them ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("question", ["how many open tasks do i have", "number of open tasks", "how many to-dos are left", "how many things to do"])
def test_open_tasks_are_what_tasks_counts(ask, loaded, question):
    assert ask(question).startswith(f"**{loaded.counts()['open_actions']} open tasks**")


@pytest.mark.parametrize("question", ["how many emails are actually important", "how many important emails do i have", "how many of these are important"])
def test_important_is_what_the_menu_counts(ask, loaded, question):
    counts = loaded.counts()
    assert ask(question).startswith(f"**{counts['important']}** of {counts['emails']} emails")


def test_held_is_what_fraud_check_counts(ask, loaded):
    assert ask("how many emails are held").startswith(f"**{loaded.counts()['fraud_alerts']} email is**")


@pytest.mark.parametrize("question", ["who hasn't replied to me", "has anyone gotten back to me", "what am i waiting on"])
def test_who_owes_an_answer_cant_be_told(ask, question):
    assert ask(question).startswith("I can't tell.")


def test_thanks_with_a_question_answers_the_question(ask):
    assert "You're welcome" not in ask("thank you, what's due today?") and ask.ids


# Bills to pay ------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("question", ["what invoices came in", "what bills do we have", "any new bills", "show me the invoices we received"])
def test_the_bills_that_came_are_the_ones_in_bills_to_pay(ask, loaded, settings, question):
    said = ask(question)
    rows = [bill for group in bills.board(loaded, settings, TODAY)["groups"] for bill in group["bills"] if not bill["copy_of"]]
    assert said.startswith(f"{len(rows)} bills") and set(ask.ids) == {bill["id"] for bill in rows}
    assert all(bill["amount_label"] in said for bill in rows)


@pytest.mark.parametrize("question", ["which bill is due first", "what should i pay first", "whats the next bill due", "earliest due bill", "which vendor do i need to pay first"])
def test_the_bill_due_first_leads(ask, question):
    said = ask(question)
    assert said.startswith("**Harbor Packaging**, $1,980.00, due Thu Oct 1 [1]") and "$12,850.00" in said.splitlines()[1]


def test_which_of_those_and_last_month_follow_on(ask):
    ask("what invoices came in")
    assert ask("and last month?").startswith("Nothing here came in last month (August 2026)")
    assert ask("ok which of those is due first").startswith("**Harbor Packaging**")


def test_accruals_are_a_start_and_leave_out_doubted_payments(ask):
    said = ask("what should i accrue for september, give me your thoughts")
    assert "They add up to $14,830.00." in said and "check your books" in said and not HELD_SAYS.search(said) and WIRE not in ask.ids


@pytest.mark.parametrize("question", ["what invoices came in today", "how much did we get in invoices in september"])
def test_a_question_about_several_is_not_answered_from_one(ask, question):
    said = ask(question)
    assert "not marked done, as in Bills to pay:" not in said and not re.match(r"\*\*Harbor Packaging\*\*, \$1,980", said)


def test_the_bills_listed_are_added_up_and_a_copy_once(ask):
    ask("what bills do we have to pay")
    ask("which one is due first")
    assert "They add up to $14,830.00, 2 bills" in ask("total those up")


def test_only_bills_that_were_listed_are_added_up(talk):
    assert "add up to" not in talk("add them up")
    talk("which bills are open")
    assert "They add up to $7,570.00, 2 bills" in talk("what do they come to") and set(talk.ids) == {"BRK", "OAK"}


def test_only_the_open_ones(talk):
    talk("which bills are open")
    said = talk("only the unpaid ones please")
    assert "none is marked done" in said and set(talk.ids) == {"OAK", "BRK"} and "$7,570.00" in said


@pytest.fixture
def on_hold(fernhill, monkeypatch):
    """Oakline's bill, due after Brookside's, and Brookside's put on hold."""
    settings, store = fernhill
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: NOW.date())
    bill = next(bill for group in bills.board(store, settings, NOW.date())["groups"] for bill in group["bills"] if bill["id"] == "BRK")
    services.mark_paying(store, settings, bill["id"], bill["key"], "hold", NOW.date(), reason="short shipped")
    yield Talk(TestClient(web.create_app(settings, store)))
    services.mark_paying(store, settings, bill["id"], bill["key"], "undo", NOW.date())


def test_only_the_open_ones_of_a_list_with_one_on_hold(on_hold):
    on_hold("what bills do we have")
    said = on_hold("just the unpaid ones")
    assert set(on_hold.ids) == {"OAK", "BRK"} and "none is marked done" in said, said
    assert "short shipped" in said and "Without the one on hold, that is $6,420.00." in said and "$7,570.00" not in said, said


@pytest.mark.parametrize("question", ["which bill is due first", "whats the next bill due"])
def test_the_bill_due_first_says_which_on_hold_is_due_sooner(on_hold, question):
    said = on_hold(question)
    assert said.startswith("**Oakline Lumber**") and set(on_hold.ids) == {"OAK", "BRK"}, said
    assert "On hold, and due by then too: **Brookside Electric**, BE-208 $1,150.00" in said and said.count("Brookside") == 1, said


# As it was meant -----------------------------------------------------------------------------------------------------------

def test_slips_are_put_right_and_names_are_not(loaded):
    assert quick_asks.spelled(loaded, "any bank statment tommorow") == "any bank statement tomorrow"
    for as_typed in ("who hasn't replied to me", "what did harbor charge", "is lakeside urgent", "mail from Vender Corp"):
        assert quick_asks.spelled(loaded, as_typed) == as_typed


def test_a_recap_and_the_files_of_some_days(talk):
    talk("quick recap of today's mail")
    assert set(talk.ids) == {"BAD", "FYI"}
    said = talk("show me the files from last week")
    assert "crew_bonuses.csv" in said and "remit_delmar.csv" not in said
