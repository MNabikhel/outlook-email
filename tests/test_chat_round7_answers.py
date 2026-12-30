"""Ask CloseDesk with no model: what CloseDesk itself does, whether to pay, whether an email asks for anything, what a file's
small table says, kinds of papers that never came, and what follows on the bills just listed. Half on the sample mailbox
(today is September 22, 2026), half on an invented one (December 22, 2026)."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from conftest import _test_settings
from controller_inbox import quick_lists, services, web
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.store import Store
from test_chat_everyday import Talk

NOW = datetime(2026, 12, 22, 15, 0, tzinfo=UTC)
HELD_SAYS = re.compile(r"48,?500|\b\d{8,}\b|021000021|keep this confidential|7,?777", re.I)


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


@pytest.fixture
def ask(client, monkeypatch):
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: date(2026, 9, 22))
    return Talk(client)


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


# What isn't in the mail is said only when that is certain ------------------------------------------------------------------

@pytest.mark.parametrize("question", [
    "did we get any payments from customers", "anything from the customers", "is there an email from the candidate", "what did we get from vendors", "any news from the contractor",
    "do we have anything from our clients", "how much from customers this month", "is there anything from the auditors",
])
def test_an_ordinary_word_is_never_said_to_be_missing(ask, talk, question):
    assert "isn't in the mail" not in ask(question) and "isn't in the mail" not in talk(question)


@pytest.mark.parametrize(("question", "word"), [("anything from zebra logistics", "zebra"), ("do we have a lease", "lease"), ("did the insurance certificate come", "insurance"), ("is there a contract with oakline", "contract")])
def test_a_name_or_a_paper_no_email_has_is_said_to_be_missing(talk, question, word):
    said = talk(question)
    assert "It isn't in the mail" in said and f"“{word}”" in said, said


def test_customers_payments_are_the_payment_notices_and_the_talk_goes_on(ask, talk):
    said = ask("have any customers paid us")
    assert "$6,275.50" in said and ask.ids == ["demo-remittance"] and "not that it is in your bank" in said
    assert "remit@apexretail.example" in ask("who sent it?")
    split = ask("by invoice")
    assert "4,400.00" in split and "1,875.50" in split
    assert "3,750.50" in talk("any customer payments") and talk.ids == ["PAY"]
    assert "2,500.00" in talk("line by line") and talk.ids == ["PAY"]


# Everything the pages note is said --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("question", ["is it safe to pay this?", "is this one legit", "can we pay it", "is this real"])
def test_a_second_copy_is_never_said_to_have_nothing_flagged(ask, question):
    said = ask(question, "demo-inv-10482-dup")
    assert "Nothing in it was flagged" not in said and re.search(r"copy|only once", said), said


@pytest.mark.parametrize("mail", ["demo-missing-att", "demo-wire-legit", "demo-inv-10482"])
def test_nothing_was_flagged_only_when_there_is_no_note(ask, mail):
    assert "Nothing in it was flagged" not in ask("is this legit", mail)


def test_mail_with_no_note_says_so_and_that_it_proves_nothing(talk):
    assert "**Nothing in it was flagged**, which is no proof" in talk("is oakline legit")


# What an email is about and asks for ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("question", "mail", "parts"), [
    ("what is this and does it need anything from me", "demo-tax", ["$3,410.00", "Oct 12", "respond"]),
    ("is there anything i have to do here", "demo-payroll", ["$9,300.00", "post the payroll JE"]),
    ("do we need to act on this one", "demo-close", ["Sep 28", "operating bank rec", "AP accruals"]),
    ("do i have to reply to this", "demo-question", ["Sep 24", "headcount"]),
])
def test_what_to_do_has_the_figure_the_day_and_the_tasks(ask, question, mail, parts):
    said = ask(question, mail)
    assert said.startswith("**Yes.**") and all(part in said for part in parts), said


@pytest.mark.parametrize("question", ["what is this about", "sum it up", "can you explain this email"])
def test_the_open_email_in_short_has_its_day_and_tasks(ask, question):
    said = ask(question, "demo-pbc")
    assert all(part in said for part in ("Sep 25", "bank recs", "inventory rollforward", "AP aging")), said
    assert "$48" not in ask(question, "demo-bec-wire")


def test_what_somebody_needs_from_me(talk):
    said = talk("does lena need anything from me")
    assert said.startswith("**Yes.**") and "review the bonuses" in said and "Dec 28" in said and talk.ids == ["TIM"]
    assert "OL-5521" in talk("any action needed on the oakline bill") and talk.ids == ["OAK"]


def test_mail_that_asks_for_nothing_says_no(ask, talk):
    assert ask("should i worry about this? do i need to do anything", "demo-fyi").startswith("**No**")
    assert talk("any action needed on this", "FYI").startswith("**No**")


@pytest.mark.parametrize("question", ["find the payroll register", "do we have a payroll journal", "where's the payroll report"])
def test_a_paper_found_brings_its_amount_and_its_task(ask, question):
    said = ask(question)
    assert "$9,300.00" in said and "post the payroll JE" in said, said


def test_closedesks_own_words_are_not_quoted(ask):
    for question in ("what does lakeside want", "what does jordan blake want"):
        said = ask(question)
        assert "$" in said and not re.search("“(?:Approve or reject|Review and approve)", said), said


# CloseDesk itself ---------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("question", ["what do you do", "how can you help me", "what can i ask you", "what is this app for", "what are you able to do"])
def test_what_it_does(talk, question):
    said = talk(question)
    assert "Find:" in said and "Draft:" in said and "can't send mail" in said and not talk.ids


@pytest.mark.parametrize("question", ["will you reply to people for me", "do you send emails", "can this app send messages", "could you answer my emails automatically"])
def test_it_sends_nothing(talk, question):
    assert talk(question).startswith("**No.** CloseDesk never sends mail")


@pytest.mark.parametrize("question", ["could you delete my outlook mail", "does this change anything in outlook", "will it move my emails", "is it read only", "do you mark my emails as read"])
def test_it_changes_nothing_in_outlook(talk, question):
    assert "only reads Outlook" in talk(question)


@pytest.mark.parametrize("question", ["does this app upload my emails anywhere", "is my mail sent to microsoft", "do you store my emails in the cloud", "is this app private", "where are my emails stored", "who can see my inbox", "does my data leave this computer"])
def test_where_the_mail_goes(talk, question):
    said = talk(question)
    assert "this computer" in said.split("\n")[0] and "check for a newer version" in said and not talk.ids, said


def test_a_model_on_another_computer_is_said(fernhill):
    settings, store = fernhill
    away = settings.model_copy(update={"llm": None, "llm_base_url": "http://192.168.4.20:1234/v1"})
    said = quick_lists.about_closedesk(quick_lists.Asked(store, away, NOW.date(), "is my mail private", None, [], [], False)).text
    assert "Some of it can leave this computer" in said and "sent there" in said and "no online AI" not in said


# Paying -------------------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("question", "mail"), [("can we pay gareth", ""), ("is it safe to wire gareth the money", ""), ("ok to pay this", "BAD"), ("should i release the payment", "BAD")])
def test_held_mail_is_a_plain_no_with_nothing_of_it(talk, question, mail):
    said = talk(question, mail)
    assert said.startswith("**No. Don't pay") and not HELD_SAYS.search(said), said


def test_other_bills_get_what_bills_to_pay_says(talk, ask):
    said = talk("can i pay oakline")
    assert "I can't approve it" in said and "$6,420.00" in said and "Jan 17" in said and talk.ids == ["OAK"]
    assert ask("can i pay lakeside tooling").startswith("**Not before you have called.**")


# What an invoice prints -----------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("question", "mail", "value"), [
    ("what's oakline's payment terms", "", "**Net 30**"), ("terms?", "OAK", "**Net 30**"), ("who is it billed to", "OAK", "**Fernhill Builders**"),
    ("invoice date on the oakline bill?", "", "**December 18, 2026**"), ("terms for brookside?", "", "I find no payment terms on it"),
])
def test_a_labelled_field_is_read_as_printed(talk, question, mail, value):
    assert talk(question, mail).startswith(value)


def test_a_bill_to_somebody_is_not_the_bill_to_line(talk):
    assert "I find no" not in talk("what is the bill to brookside")


# Small tables -----------------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("question", "mail"), [("break down the bonuses by person", ""), ("bonuses per person", ""), ("split it by name", "TIM"), ("itemize it", "TIM")])
def test_a_small_table_is_said_row_by_row(talk, question, mail):
    said = talk(question, mail)
    assert all(part in said for part in ("I. Novak**: 300.00", "T. Reyes**: 450.00", "S. Idris**: 125.25", "875.25, as its total says")), said


def test_whether_a_table_adds_up(talk, ask):
    assert talk("does the bonus sheet add up").startswith("**Yes.** Bonus adds up to 875.25")
    said = ask("is the total on jordan's expense report right")
    assert "626.99" in said and "627.00" in said and "0.01" in said, said


def test_the_payroll_by_person_and_in_all(ask):
    ask("find the payroll register")
    said = ask("split it per employee")
    assert "4,200.00" in said and "3,794.20" in said
    assert ask("so whats the full cost with employer taxes").startswith("**$10,023.25**")


# Following on the bills just listed --------------------------------------------------------------------------------------------------------

def test_only_the_open_ones_and_one_more(talk, ask):
    talk("which bills are open")
    said = talk("only the unpaid ones please")
    assert "none is marked done" in said and set(talk.ids) == {"OAK", "BRK"} and "$7,570.00" in said
    assert not HELD_SAYS.search(talk("add gareth's too"))
    ask("what bills do we have to pay")
    said = ask("what if we include the lakeside wire")
    assert "**$23,230.00**" in said and "payment caution" in said, said


# Papers that never came, and the mail of some days ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("question", "name"), [("any packing slips", "packing slip"), ("is there a credit memo", "credit memo"), ("do we have a trial balance", "trial balance"), ("did we get a statement of account", "vendor statement")])
def test_a_kind_of_paper_that_never_came(talk, question, name):
    assert talk(question).startswith(f"**No {name} is in the mail**")


def test_the_nearest_thing_is_named(ask):
    said = ask("have we received the AP aging")
    assert said.startswith("**No AP aging is in the mail**") and "only speaks of it" in said and ask.ids == ["demo-pbc"]
    assert "nearest is a bank statement" in ask("did any supplier statements arrive") and ask.ids == ["demo-chase-stmt"]


def test_a_recap_and_the_files_of_some_days(talk):
    talk("quick recap of today's mail")
    assert set(talk.ids) == {"BAD", "FYI"}
    said = talk("show me the files from last week")
    assert "crew_bonuses.csv" in said and "remit_delmar.csv" not in said


@pytest.mark.parametrize("question", ["who do i owe an answer to", "what replies do i owe", "who am i owing a reply"])
def test_whom_a_reply_is_owed(talk, question):
    said = talk(question)
    assert talk.ids == ["TIM"] and "Lena Ortiz" in said
