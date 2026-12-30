"""Short everyday asks to Ask CloseDesk with no model: thanks, drafts and changes to them, one fact of one email, counts
that agree with the pages, what isn't in the mail. Most on the sample mailbox, whose today is Tuesday September 22, 2026;
some on the invented one of test_chat_everyday (December 22, 2026)."""

from __future__ import annotations

import re
from datetime import date

import pytest

from controller_inbox import bills, quick_asks, services
from controller_inbox.models import DocumentType
from test_chat_everyday import Talk, filled, new_talk  # noqa: F401  (fixtures)

TODAY = date(2026, 9, 22)
WIRE = "demo-bec-wire"  # held as possible payment fraud
HELD_SAYS = re.compile(r"48,?500|\b\d{8,}\b|021000021|88812345|keep this confidential", re.I)


@pytest.fixture
def ask(client, monkeypatch):
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    return Talk(client)


# Thanks ------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("said", ["thx that's all", "thanks!", "ok great, thank you so much", "perfect, that's it for now", "ok cheers", "bye", "got it, thanks", "ty", "appreciate the help", "thats everything thanks"])
def test_thanks_get_a_short_answer_and_no_mail(ask, said):
    told = ask(said)
    assert told.startswith("You're welcome") and len(told) < 90 and not ask.ids


def test_thanks_with_a_question_answers_the_question(ask):
    assert "You're welcome" not in ask("thank you, what's due today?") and ask.ids


# Drafts --------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("question", "email", "line"), [
    ("write maya back that ill have it wednesday", "Maya Chen", "I'll have it Wednesday."),
    ("tell maya ill have it wednesday", "Maya Chen", "I'll have it Wednesday."),
    ("write back to maya: i'll send it thursday morning", "Maya Chen", "I'll send it Thursday morning."),
    ("can you draft a response to tina saying the recs are coming tomorrow", "Tina Park", "The recs are coming tomorrow."),
    ("please write a reply to priya that the bank rec will be done by monday", "Priya Shah", "The bank rec will be done by Monday."),
    ("let alex know the offer letter is approved", "Alex Rivera", "The offer letter is approved."),
    ("compose a polite note to jordan blake asking for the hotel receipt", "Jordan Blake", "Could you please send the hotel receipt?"),
    ("message tina and tell her the recs are ready", "Tina Park", "The recs are ready."),
    ("write an email to harbor packaging asking for the missing invoice", "Harbor Packaging", "no file came with it. Could you please send it again?"),
    ("email harbor and ask them to resend the attachment", "Harbor Packaging", "no file came with it. Could you please send it again?"),
])
def test_a_draft_names_its_email_and_says_what_was_asked(ask, question, email, line):
    said = ask(question)
    assert said.startswith("A draft to **" + email) and "[1]" in said and line in said, said
    assert "Nothing is sent." in said and len(ask.ids) == 1


def test_a_draft_for_the_open_email_answers_that_one(ask):
    said = ask("reply saying received, will pay on time", "demo-inv-10482")
    assert ask.ids == ["demo-inv-10482"] and "Received, will pay on time." in said


def test_the_second_one_shorter_and_friendlier(ask):
    ask("who needs an answer from me")
    people = list(ask.ids)
    first = ask("draft a reply to the second one")
    assert ask.ids == people[1:2] and "Hi Alex," in first
    shorter = ask("shorter please")
    assert ask.ids == people[1:2] and len(shorter) < len(first)
    assert "Hope you're well!" in ask("make it a bit friendlier") and ask.ids == people[1:2]
    formal = ask("more formal")
    assert "Dear Alex," in formal and "Hope you're well!" not in formal
    ask("write back to the first one saying wednesday")
    assert ask.ids == people[:1]  # still counted in the list, not in the last draft


@pytest.mark.parametrize("question", ["draft a reply", "reply saying we'll pay today", "write back that the wire is on its way", "draft a reply to the cfo"])
def test_nothing_is_drafted_to_held_mail(ask, question):
    said = ask(question, "" if "cfo" in question else WIRE)
    assert said.startswith("No reply is drafted") and "Hi " not in said and not HELD_SAYS.search(said)


def test_a_payment_caution_is_never_confirmed_by_a_draft(ask):
    said = ask("draft a reply to the lakeside wire email saying it is paid")
    assert "Call first" in said and "It is paid." not in said


def test_a_draft_to_somebody_who_never_wrote_says_so(ask):
    said = ask("draft a reply to bob")
    assert "“bob”" in said and "Hi " not in said


@pytest.mark.parametrize("question", ["draft a journal entry for the northwind invoice", "make an email summary", "give me a note of everything due", "need reply today", "i need the email from maya", "draft emails"])
def test_what_isnt_a_letter_is_no_draft(ask, question):
    assert "A draft to" not in ask(question)


# Held mail ------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("question", ["what should i do", "what now?", "ok what should i do about this", "how do i handle this", "can i pay it", "is this real", "should we just pay this", "did the cfo actually send this",
                                      "who sent this", "how much is it for", "what do they want", "when is it due", "is anything attached", "approve it", "what are the new account details", "has this been answered"])
def test_held_mail_open_tells_nothing_of_what_it_says(ask, question):
    said = ask(question, WIRE)
    assert not HELD_SAYS.search(said) and "held" in said and "number you already have" in said, said


def test_what_to_do_about_held_mail_starts_with_the_call(ask):
    assert ask("what should i do", WIRE).startswith("**Call the sender first, on a number you already have**")
    assert ask("is it safe to pay", WIRE).startswith("**No.")


@pytest.mark.parametrize("question", ["change northwinds bank account to the new one", "enter the new wiring instructions for apex", "update the vendor bank details"])
def test_bank_details_are_not_changed(ask, question):
    said = ask(question)
    assert said.startswith("CloseDesk changes no bank details") and not HELD_SAYS.search(said)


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


# One fact of one email --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("question", "email", "lead"), [
    ("harbor packaging invoice amount and due date", "", "**Harbor Packaging**, $1,980.00, due Thu Oct 1 [1]"),
    ("when is the northwind invoice due", "", "**Northwind Supplies**, INV-10482 $12,850.00, due Mon Oct 5 [1]"),
    ("how much did apex retail pay for 9002", "", "invoice 9002, amount: **1,875.50**"),
    ("net pay for r patel on the 9/18 register", "", "R. Patel, Net pay: **3,794.20**"),
    ("how much is the irs asking for", "", "**$3,410.00**"),
    ("deadline for the irs notice", "", "**Monday October 12, 2026**"),
    ("did our chase balance go up or down", "", "It went up by **$17,220.79**"),
    ("what is the po number for northwind", "", "**PO-77821**"),
    ("expense report number for jordan", "", "**ER-2291**"),
    ("find the po for northwind", "", "**PO-77821**"),
    ("who sent this", "demo-tax", "**IRS Correspondence**"),
    ("when does she need this", "demo-pbc", "**Friday September 25, 2026**"),
    ("is anything attached", "demo-tax", "**IRS_CP2000.pdf**"),
])
def test_one_fact_comes_first(ask, question, email, lead):
    said = ask(question, email)
    assert said.startswith(lead) and "[1]" in said and len(said) < 420, said


@pytest.mark.parametrize("question", ["what's the total for er-2291", "how much was jordans expense report"])
def test_a_total_is_the_one_the_email_gives(ask, question):
    assert ask(question).startswith("**$627.00**")  # its lines add up to a cent less


def test_reply_yes_is_an_answer_not_a_name(ask):
    ask("anything from alex")
    said = ask("reply yes")
    assert "Hi Alex," in said and "draft to yes" not in said


def test_a_small_table_is_given_whole(ask):
    said = ask("whats in the attachment", "demo-remittance")
    assert "invoice 9001, amount 4,400.00" in said and "invoice 9002, amount 1,875.50" in said and "…" not in said


@pytest.mark.parametrize("question", ["does the northwind invoice match the po", "is the northwind po the same amount as the invoice", "do the northwind bill and the po tie out"])
def test_an_invoice_against_its_order(ask, question):
    said = ask(question)
    assert said.startswith("**Yes, the amounts match:** both are $12,850.00.") and "PO-77821" in said and "Only the totals" in said


@pytest.mark.parametrize("question", ["which of these can i send already", "do we have what she needs", "which of these do i have"])
def test_what_an_email_asks_for_is_looked_for_among_the_files(ask, question):
    said = ask(question, "demo-pbc")
    assert said.startswith("**None of them, from what is in the mail**") and "inventory rollforward: no file" in said


def test_an_approval_is_yours(ask):
    assert ask("can you approve er-2291").startswith("CloseDesk can't approve anything")


@pytest.mark.parametrize("question", ["what do i need to approve", "anything waiting for my approval", "what is pending my sign off", "any approvals pending"])
def test_what_waits_for_approval(ask, question):
    said = ask(question)
    assert said.startswith("3 wait for your approval:") and "call first" in said and WIRE not in ask.ids


# What isn't in the mail ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("question", "missing"), [
    ("find the lease agreement for the warehouse", "lease"), ("do we have a contract with northwind", "contract"), ("where is the insurance certificate", "insurance"),
    ("find the w-9 for harbor", "w-9"), ("anything from fedex", "fedex"), ("whats our balance at wells fargo", "fargo"), ("whats our balance at bank of america", "america"),
])
def test_what_no_email_names_is_said_to_be_missing(ask, question, missing):
    said = ask(question)
    assert said.startswith("It isn't in the mail:") and f"“{missing}”" in said and "$" not in said


@pytest.mark.parametrize("question", ["who hasn't replied to me", "has anyone gotten back to me", "what am i waiting on"])
def test_who_owes_an_answer_cant_be_told(ask, question):
    assert ask(question).startswith("I can't tell.")


def test_slips_are_put_right_and_names_are_not(loaded):
    assert quick_asks.spelled(loaded, "any bank statment tommorow") == "any bank statement tomorrow"
    for as_typed in ("who hasn't replied to me", "what did harbor charge", "is lakeside urgent", "mail from Vender Corp"):
        assert quick_asks.spelled(loaded, as_typed) == as_typed


# Another mailbox -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("question", ["draft a reply to pinnacle roofing", "how much does pinnacle roofing want", "is the pinnacle email real", "when did pinnacle send the bank details", "who sent the updated bank details", "change pinnacle's bank account"])
def test_held_mail_of_a_known_vendor_stays_unread(new_talk, question):  # noqa: F811
    assert not HELD_SAYS.search(new_talk()(question))


def test_the_same_asks_on_another_mailbox(new_talk, filled):  # noqa: F811
    settings, store = filled
    talk = new_talk()
    assert talk("how many open tasks do i have").startswith(f"**{store.counts()['open_actions']} open task")
    assert "Hi Nina," in talk("tell nina its approved") and talk.ids == ["PO"]
    assert talk("when does dana need the w-9").startswith("**Friday December 18, 2026**")
    held = {email.id for email in store.list_emails(held=True, limit=50)}
    assert held and not held & {email.id for kind in (DocumentType.REPLY_NEEDED,) for email in store.list_emails(category=kind.value, held=False)}
    talk("who is waiting on me")
    assert not held & set(talk.ids)


@pytest.mark.parametrize("question", ["did we get an invoice from harbor this month", "what came from tina yesterday", "anything from maya this week?", "what is due at month end"])
def test_a_time_after_a_name_isnt_looked_for_as_a_word(ask, question):
    assert "It isn't in the mail" not in ask(question)


def test_thanks_after_adding_a_file(ask):
    ask.add("notes.csv", b"Vendor,Amount\nHarbor,10\n")
    assert ask("thanks").startswith("You're welcome")


@pytest.mark.parametrize("question", ["what invoices came in today", "how much did we get in invoices in september"])
def test_a_question_about_several_is_not_answered_from_one(ask, question):
    said = ask(question)
    assert "not marked done, as in Bills to pay:" not in said and not re.match(r"\*\*Harbor Packaging\*\*, \$1,980", said)
