"""Ask CloseDesk with no model, a last look at drafts: to the right person, with everything that was asked, said to them.
And CloseDesk in other words, somebody by what they do, the bills listed added up, and what isn't there."""

# ruff: noqa: F811  (a test names the fixtures it was given)
from __future__ import annotations

import pytest

from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from test_chat_round7_answers import HELD_SAYS, NOW, ask, fernhill, talk  # noqa: F401  (fixtures)


def _letter(said: str) -> str:
    return said.partition("change it.")[2]


# Drafts ----------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("question", ["write back to jordan, approved but ask for the hotel receipt", "reply to jordan approved but ask for the hotel receipt", "reply approved and ask him for the hotel receipt",
                                      "draft a reply to jordan saying approved, but please ask for the hotel receipt"])
def test_the_open_emails_sender_gets_both_parts(ask, question):
    said = ask(question, "demo-expense")
    assert said.startswith("A draft to **Jordan Blake**") and "Approved" in _letter(said) and "Could you please send the hotel receipt?" in said, said


@pytest.mark.parametrize("question", ["write back to jordan", "draft a note to jordan saying thanks for this", "tell jordan that is fine"])
def test_a_name_that_fits_two_people_drafts_nothing(ask, question):
    said = ask(question)
    assert "Jordan Blake" in said and "Jordan Lee" in said and "nothing is drafted" in said and "Best," not in said, said


def test_the_whole_name_or_the_last_answer_settles_it(ask):
    assert ask("draft a reply to jordan lee").startswith("A draft to **Jordan Lee**")
    ask("find the expense report")
    assert ask("write back to jordan saying it looks good").startswith("A draft to **Jordan Blake**")


@pytest.mark.parametrize(("question", "line"), [
    ("draft a reply saying i'll get the figures to her by friday", "I'll get the figures to you by Friday."),
    ("reply to her that i'll send her the figures", "I'll send you the figures."),
    ("write back that she can pay the crew on monday", "You can pay the crew on Monday."),
    ("reply that i need her numbers first", "I need your numbers first."),
    ("can you draft a reply asking when she needs it?", "Could you tell me when you need it?"),
    ("draft a reply saying the bonuses are fine?", "The bonuses are fine."),
    ("could you write back saying the sheet is right and i'll post it tuesday?", "The sheet is right and I'll post it Tuesday."),
    ("write a reply saying can we talk friday?", "Can we talk Friday?"),
    ("reply asking is the total right?", "Is the total right?"),
    ("write back to lena, tell her it's all fine", "It's all fine."),
    ("reply asking for the november sheet and say the december one is fine", "The december one is fine. Could you please send the november sheet?"),
])
def test_what_was_typed_is_said_to_its_reader(talk, question, line):
    said = talk(question, "TIM")
    assert said.startswith("A draft to **Lena Ortiz**") and line in _letter(said), said


@pytest.mark.parametrize("question", ["reply that i gave the sheet to priya and she will call her", "reply that he said no", "write back that i talked to marcus and he will pay it"])
def test_a_she_or_he_who_may_be_somebody_else_is_not_guessed(talk, question):
    assert "Best," not in talk(question, "TIM")


@pytest.mark.parametrize("question", ["reply approved and cc priya", "write back that it's fine but keep it polite", "reply thanks and forward it to maya"])
def test_a_part_a_letter_cannot_do_gets_no_draft(talk, question):
    assert "Best," not in talk(question, "TIM")


def test_shorter_keeps_the_request_the_day_and_the_amount(ask):
    ask("write to harbor packaging asking them to send the invoice, it wasn't attached")
    said = ask("shorter please")
    assert "Could you please send it again?" in said and "$1,980.00" in said and "Oct 1" in said


def test_another_request_is_not_swapped_for_the_missing_file(ask):
    said = ask("write to harbor packaging asking for a W-9")
    assert "W-9" in _letter(said), said


# CloseDesk, in other words ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("question", ["do my emails ever get sent off to google or anyone else", "does any of our data get sent out on the internet", "does closedesk send my mail to openai", "so does my mail leave this laptop"])
def test_where_the_mail_goes_in_other_words(talk, question):
    assert "stays on this computer" in talk(question)


@pytest.mark.parametrize("question", ["can you delete emails or move them for me", "will you ever send or delete my messages", "could this app forward my emails and delete them"])
def test_it_sends_and_deletes_nothing(talk, question):
    said = talk(question)
    assert said.startswith("**No.**") and "never sends, deletes" in said


@pytest.mark.parametrize("question", ["did microsoft send my files", "can you send this email to lena", "did delmar send my files online"])
def test_a_question_about_the_mail_is_not_one_about_closedesk(talk, question):
    assert "stays on this computer" not in talk(question) and "never sends" not in talk(question)


# People, sums, and what isn't there ---------------------------------------------------------------------------------------------

def test_somebody_by_what_they_do(ask, talk):
    assert "Tina Park" in ask("who is our auditor") and ask.ids == ["demo-pbc"]
    assert "AP aging" in ask("what does she need") and "September 25" in ask("by when")
    assert "auditor" not in talk("who's the auditor that wrote to us")


def test_the_bills_listed_are_added_up_and_a_copy_once(ask):
    ask("what bills do we have to pay")
    ask("which one is due first")
    assert "They add up to $14,830.00, 2 bills" in ask("total those up")


def test_only_bills_that_were_listed_are_added_up(talk):
    assert "add up to" not in talk("add them up")
    talk("which bills are open")
    assert "They add up to $7,570.00, 2 bills" in talk("what do they come to") and set(talk.ids) == {"BRK", "OAK"}


@pytest.mark.parametrize(("question", "part"), [("did the verizon bill come yet", "**No verizon bill is in the mail**"), ("is there a Kestrel invoice", "**No Kestrel invoice is in the mail**"), ("what's oakline's phone number", "**No phone number for Oakline Lumber is in the mail**")])
def test_what_is_not_there_is_said(talk, question, part):
    assert talk(question).startswith(part)


@pytest.mark.parametrize("question", ["do we have the electric bill", "is there a december bill", "did we get the brookside bill", "do we have gareth's phone number", "did we get the framing invoice"])
def test_it_is_not_said_when_it_may_be_there(talk, question):
    said = talk(question)
    assert "is in the mail**" not in said and not HELD_SAYS.search(said)


def test_a_phone_number_that_is_there_is_not_denied(fernhill, talk):
    settings, store = fernhill
    process_message(RawMessage(id="TEL", subject="New office", sender_name="Quarry Stone", sender_email="desk@quarry.example", received_at=NOW, body_text="We moved. Reach the desk at (512) 555-0142.", body_preview="",
                               has_attachments=False, attachments=[], internet_message_id="<TEL@fernhill.example>", threading={"to": ["dana@fernhill.example"]}), store, settings, now=NOW)
    try:
        assert "No phone number" not in talk("quarry stone's phone number")
    finally:
        with store.connect() as conn:
            conn.execute("DELETE FROM emails WHERE id = 'TEL'")


def test_the_salary_an_offer_email_does_not_give(ask):
    said = ask("how much is the salary on the offer letter")
    assert said.startswith("**It isn't there.**") and ask.ids == ["demo-approval"]
