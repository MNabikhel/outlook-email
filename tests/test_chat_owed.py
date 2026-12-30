"""What an accountant types in a hurry: "how much do we owe Summit?", "and Harbor?", "whats due tmrw", "how much are they".
The figure is worked out from Bills to pay, not left to the reader to add up."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from conftest import _test_settings
from controller_inbox import asked, assistant, bills_asked, services, web
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.store import Store
from test_chat_everyday import Talk

TODAY = date(2026, 12, 22)
NOW = datetime(2026, 12, 22, 14, 0, tzinfo=timezone.utc)


def _bill(number: str, amount: str, due: str) -> str:
    return f"Invoice number: {number}\nAmount due: {amount}\n" + (f"Due date: {due}\n" if due else "")


# (id, who, address, days ago, subject, text)
MAIL = [
    ("S1", "Summit Electrical", "billing@summitelectric.example", 30, "Invoice SE-2201", _bill("SE-2201", "$52,500.00", "December 20, 2026")),
    ("S2", "Summit Electrical", "billing@summitelectric.example", 4, "Invoice SE-2230", _bill("SE-2230", "$48,700.00", "January 19, 2027")),
    ("H1", "Harbor Steel", "ar@harborsteel.example", 9, "Invoice HS-7731", _bill("HS-7731", "$12,640.00", "December 28, 2026")),
    # Names Summit, and is not Summit's.
    ("T1", "Tri-County Concrete", "billing@tricounty.example", 8, "Invoice TC-20418", "For the slab beside the Summit switchgear room.\n\n" + _bill("TC-20418", "$18,400.00", "December 23, 2026")),
    ("L1", "Lakeside Tooling", "billing@lakeside.example", 7, "Invoice LT-5512", _bill("LT-5512", "$2,310.00", "December 23, 2026")),
    ("L2", "Lakeside Tooling", "billing@lakeside.example", 3, "FW: Invoice LT-5512", _bill("LT-5512", "$2,310.00", "December 23, 2026")),
    ("P1", "Pine Office", "billing@pineoffice.example", 1, "Invoice PO-6610", _bill("PO-6610", "$410.00", "")),
    ("HOLD", "Mike Reyes", "mike.reyes@ridgelinebuild.example", 1.2, "Harbor Steel HS-7731", "Dana,\n\nPlease hold payment on Harbor Steel invoice HS-7731 until they replace the damaged beams.\n\nMike"),
    ("STMT", "Harbor Steel", "ar@harborsteel.example", 2.5, "Statement of account - November 2026", "Your statement of account as of November 30, 2026. Balance due: $15,140.00. Invoices HS-7731 $12,640.00 and HS-7698 $2,500.00."),
    ("BANK", "Pinnacle Roofing", "billing@pinnacleroof.example", 3, "Updated bank details for Pinnacle Roofing",
     "Our bank account has changed. Please send payment for invoice PR-880 to the new account: routing 021000021, account 88812345. Please process today and keep this confidential."),
    ("ASK", "Priya Shah", "priya.shah@ridgelinebuild.example", 0.9, "December accruals", "Hi Dana,\n\nCould you send me the December accrual list by Wednesday?\n\nThanks,\nPriya"),
]
AGING = "Customer,Current,Over 90,Total\nBayview School District,22150,980,23130\nOrchard Retail,8000,0,8000\n"


@pytest.fixture(scope="module")
def filled(tmp_path_factory):
    root = tmp_path_factory.mktemp("owed")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CONTROLLER_INBOX_LLM", "false")
        settings = _test_settings(root)
        store = Store(settings.db_path)
        for one, name, address, days, subject, text in sorted(MAIL, key=lambda mail: -mail[3]):
            _take(store, settings, one, name, address, days, subject, text)
        _take(store, settings, "AR", "Owen Clark", "owen.clark@ridgelinebuild.example", 0.5, "AR aging November", "Dana,\n\nThe November AR aging is attached.\n\nOwen",
              [RawAttachment("ar", "AR aging Nov 2026.csv", "text/csv", len(AGING), AGING.encode())])
    return settings, store


def _take(store, settings, one, name, address, days, subject, text, files=()):
    at = NOW - timedelta(days=days)
    process_message(RawMessage(
        id=one, subject=subject, sender_name=name, sender_email=address, received_at=at, body_text=text, body_preview="", has_attachments=bool(files),
        attachments=list(files), internet_message_id=f"<{one}@owed.example>", threading={"to": ["dana.reed@ridgelinebuild.example"]},
    ), store, settings, now=at)


@pytest.fixture
def talk(filled, monkeypatch):
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    return Talk(TestClient(web.create_app(*filled)))


@pytest.fixture
def model(monkeypatch):
    """A model that answers with ``model.says``, and keeps what it was sent."""

    class Says:
        says = ""
        prompts: list[str] = []

    def stream(_settings, messages, **_kwargs):
        Says.prompts.append("\n".join(str(message["content"]) for message in messages))
        yield Says.says

    Says.prompts = []
    monkeypatch.setattr(assistant, "llm_active", lambda _s: True)
    monkeypatch.setattr(assistant, "stream_text", stream)
    monkeypatch.setattr(assistant, "needs_more_context", lambda _s: False)
    monkeypatch.setattr(assistant, "complete_text", lambda *_a, **_k: "SQL: NONE")
    monkeypatch.setattr(assistant, "chat_with_tools", lambda *_a, **_k: (_ for _ in ()).throw(assistant.ToolsUnsupported("no tools")))
    return Says


# One vendor --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("question", [
    "how much do we owe Summit?", "what do we owe summit electrical", "whats our balance with summit", "total owed to Summit", "what bills does Summit have open",
    "sum of summit invoices", "add up the summit bills", "Summit's unpaid invoices", "how much is outstanding with Summit?", "how much do i still owe Summit",
])
def test_what_one_vendor_is_owed_is_a_sum(talk, question):
    said = talk(question)
    assert "You owe **Summit Electrical** $101,200.00 on 2 bills" in said, said
    assert talk.ids == ["S1", "S2"] and "TC-20418" not in said, "one that only names Summit is not Summit's"


def test_the_vendor_named_next_is_asked_the_same(talk):
    talk("how much do we owe Summit?")
    said = talk("and Lakeside?")
    assert "You owe **Lakeside Tooling** $2,310.00 on 1 bill" in said and "counted once" in said, said
    assert "You owe **Tri-County Concrete** $18,400.00" in talk("what about tri county")
    assert "You owe **Summit Electrical** $52,500.00" in talk("how much do we owe on SE-2201?") and talk.ids == ["S1"]


def test_a_bill_on_hold_is_said_apart_and_the_vendors_own_statement_beside_it(talk):
    said = talk("how much do we owe Harbor?")
    assert "$12,640.00" in said and "on hold" in said and "You owe **Harbor Steel** $12,640.00" not in said, said
    assert "Their last statement, which came Dec 19, says $15,140.00" in said and "STMT" in talk.ids, said


def test_a_name_two_vendors_share_is_not_one_sum(filled, tmp_path, monkeypatch):
    from shutil import copy

    settings, store = filled
    copy(settings.db_path, tmp_path / settings.db_path.name)
    copied = Store(tmp_path / settings.db_path.name)
    _take(copied, settings, "S3", "Summit Office Supply", "ar@summitoffice.example", 2, "Invoice 9911", _bill("9911", "$100.00", "January 4, 2027"))
    owes = bills_asked.owed_to(copied, settings, "how much do we owe Summit?", TODAY)
    said = assistant.offline_answer("how much do we owe Summit?", owes.emails, about_today=False, focus=[], listed=owes, today=TODAY.isoformat())
    assert "**Summit Electrical** $101,200.00" in said and "**Summit Office Supply** $100.00" in said and "101,300" not in said, said


def test_someone_who_sent_no_bill_is_said_to_have_none(talk):
    said = talk("how much do we owe Bayview?")
    assert "Bills to pay has no bill from “Bayview”" in said and "AR" in talk.ids, said
    said = talk("total owed to harbour steele")
    assert "It has one from Harbor Steel: ask *how much do we owe Harbor Steel?*" in said, "said, not taken for it"
    assert "Bills to pay has no bill" not in talk("how much do we owe for the switchgear?"), "a bill names it"


# All of them -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("question", [
    "how much do we owe", "how much do we owe in total?", "what's our total AP right now?", "total of all open bills", "what is the total of our unpaid bills",
    "how much do we owe altogether", "total accounts payable",
])
def test_what_is_owed_in_all_is_a_sum(talk, question):
    said = talk(question)
    assert "You owe $122,320.00 in all, on 5 bills" in said, said
    assert "**Summit Electrical** · $101,200.00" in said and "HS-7731" in said, said


def test_what_is_overdue_already_is_said_with_its_sum(talk):
    said = talk("how much do we owe this week?")
    assert "$20,710.00" in said and "1 more is already overdue:" in said and "It comes to $52,500.00." in said, said


@pytest.mark.parametrize("question", ["how much cash do i need for friday", "how much money will we need by friday?"])
def test_the_cash_a_day_needs_is_the_bills_due_by_it(talk, question):
    assert "$20,710.00" in talk(question)


# A follow-up on the bills just listed ------------------------------------------------------------------------------


@pytest.mark.parametrize("question", ["how much are they", "how much is that in total?", "add them up", "total?", "what do they add up to"])
def test_the_bills_just_listed_are_added_up(talk, question):
    talk("which bills are due tomorrow?")
    said = talk(question)
    assert "They add up to $20,710.00" in said and set(talk.ids) == {"T1", "L1"}, said


def test_the_biggest_of_them_after_their_sum(talk):
    talk("which bills are due tomorrow?")
    talk("how much are they")
    said = talk("which is biggest")
    assert talk.ids == ["T1", "L1"] and "largest first" in said, said


# Typed in a hurry --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("typed, meant", [
    ("whats due tmrw", "whats due tomorrow"), ("bills due b4 friday", "bills due before friday"), ("what came in yestarday", "what came in yesterday"),
    ("anything due on xmas", "anything due on December 25"), ("bills due after new years", "bills due after January 1"), ("due next wk?", "due next week?"),
    ("any invioces due wensday", "any invoices due wednesday"),
    ("what is in cell B4", "what is in cell B4"), ("when is the xmas party", "when is the xmas party"), ("the new years party on friday", "the new years party on friday"),
])
def test_shorthand_is_read_as_the_word(typed, meant):
    assert asked.spelled_out(typed) == meant


def test_a_day_typed_short_is_that_day(talk):
    said = talk("whats due tmrw")
    assert "due on Wednesday December 23" in said or "due tomorrow" in said, said
    assert "focus list" not in said and "W-9" not in said and "T1" in talk.ids, said
    assert "arrived yesterday" in talk("what came in yestarday")


def test_a_number_typed_without_its_dash_is_found(talk):
    assert "TC-20418" in talk("tc20418") and "T1" in talk.ids
    assert "HS-7731" in talk("what is hs7731 for")


def test_bills_with_no_due_date(talk):
    said = talk("which bills dont have a due date")
    assert talk.ids == ["P1"] and "without a due date" in said, said
    assert talk.ids == ["P1"] and "PO-6610" in talk("bills with no due date?")


# What the lists know -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("question", ["what have i not replied to", "who is waiting on me", "who's waiting for a reply?", "who do i need to get back to", "who haven't I answered?"])
def test_who_waits_for_an_answer(talk, question):
    assert "ASK" in (talk(question) and talk.ids), question


@pytest.mark.parametrize("question", ["what's still open", "whats left to do", "what is still outstanding?"])
def test_what_is_open_is_the_focus_list(talk, question):
    assert "Your focus list" in talk(question)


def test_another_day_after_today(talk):
    talk("what do i need to do today")
    said = talk("and tomorrow?")
    assert "T1" in talk.ids and "ASK" in talk.ids and "focus list" not in said, said


@pytest.mark.parametrize("question", ["any scams?", "any fraudulent emails?", "anything that looks fake?"])
def test_held_mail_is_what_scams_asks_for(talk, question):
    said = talk(question)
    assert talk.ids == ["BANK"] and "88812345" not in said and "021000021" not in said, said


def test_copies_of_a_bill(talk):
    said = talk("any duplicate invoices")
    assert "LT-5512" in said and "SE-2201" not in said, said


@pytest.mark.parametrize("question", ["have we paid HS-7731?", "did we pay Lakeside?", "is TC-20418 paid", "has summit been paid"])
def test_what_was_paid_cannot_be_seen_and_is_said(talk, question):
    said = talk(question)
    assert said.count("CloseDesk can't see from the mail what has been paid") == 1 and "Bills to pay" in said, said


def test_whether_a_vendor_was_paid_is_their_mail_alone(talk):
    talk("did we pay Lakeside?")
    assert set(talk.ids) == {"L1", "L2"}
    assert talk("which bills have not been paid?").count("CloseDesk can't see from the mail what has been paid") == 1


def test_who_owes_us_is_the_aging_not_our_bills(talk):
    for question in ("who owes us money", "total AR", "how much do customers owe us?"):
        said = talk(question)
        assert talk.ids[:1] == ["AR"] and "SE-2201" not in said, (question, said)


def test_the_emails_with_files_are_the_ones_that_have_them(talk):
    said = talk("what files came in this week")
    assert talk.ids == ["AR"] and "AR aging Nov 2026.csv" in said, said


def test_help_alone_is_help(talk):
    assert talk("help").startswith("Quick help") and talk("Help me").startswith("Quick help")


@pytest.mark.parametrize("opened, question, own", [
    ("S2", "how much do we owe them?", "**Summit Electrical** $101,200.00 on 2 bills"),
    ("S1", "what do we still owe this vendor", "**Summit Electrical** $101,200.00 on 2 bills"),
    ("L2", "how much do we owe them in total?", "**Lakeside Tooling** $2,310.00 on 1 bill"),
])
def test_them_is_the_sender_of_the_open_email(talk, opened, question, own):
    assert own in talk(question, opened)


def test_the_sender_of_a_held_email_is_not_taken_for_the_vendor(talk):
    said = talk("how much do we owe them?", "BANK")
    assert "You owe" not in said and "hone" in said, said


def test_two_vendors_named_together(talk):
    said = talk("how much do we owe Lakeside and Tri-County?")
    assert "**Lakeside Tooling** $2,310.00 on 1 bill" in said and "**Tri-County Concrete** $18,400.00 on 1 bill" in said, said
    assert "$20,710.00 in all" in said and "vendors fit" not in said and "has no bill" not in said, said
    assert "$71,100.00 in all" not in said
    said = talk("how much do we owe on TC-20418 and SE-2201?")
    assert "$70,900.00 in all" in said and set(talk.ids) == {"T1", "S1"}, said
    said = talk("what do we owe Lakeside and Bayview?")
    assert "$2,310.00" in said and "no bill from “Bayview”" in said, said


@pytest.mark.parametrize("question", ["how much is overdue in total", "total overdue", "how much are we late on"])
def test_how_much_is_overdue_is_of_bills(talk, question):
    said = talk(question)
    assert talk.ids == ["S1"] and "$52,500.00" in said and "Code and enter" not in said, said


def test_what_goes_out_in_a_week(talk):
    assert "$12,640.00" in talk("how much are we paying out next week?") and "H1" in talk.ids
    assert "$122,320.00 in all" in talk("how much do we owe our subs")


def test_the_late_one_of_the_last_answer(talk):
    talk("how much do we owe Summit?")
    talk("which one is late?")
    assert talk.ids == ["S1"]


@pytest.mark.parametrize("question", ["did mike approve summit", "did Mike Reyes sign off on the Summit bills?", "has mike ok'd summit"])
def test_whether_someone_approved_a_vendor_is_whether_it_has_an_ok(talk, question):
    said = talk(question)
    assert "CloseDesk didn't find an OK in your mail" in said and set(talk.ids) == {"S1", "S2"}, said


@pytest.mark.parametrize("question", ["who is over 90 days", "which customers are past 60 days?"])
def test_who_is_late_paying_us_is_in_the_aging(talk, question):
    talk(question)
    assert talk.ids[:1] == ["AR"]


def test_the_words_around_an_ok_and_a_day(talk):
    assert "CloseDesk didn't find a bill that has an OK and is due this week" in talk("which approved bills are due this week")
    assert "CloseDesk didn't find a bill that has an OK" in talk("total approved bills")


@pytest.mark.parametrize("question, first", [("when did we last hear from Harbor?", "STMT"), ("last email from summit", "S2"), ("latest from lakeside", "L2"), ("most recent message from Harbor Steel", "STMT")])
def test_the_last_email_from_someone_is_the_newest_with_its_day(talk, question, first):
    said = talk(question)
    assert talk.ids[0] == first and ", the newest first:" in said and "arrived" not in said and "Dec" in said.splitlines()[1], said


@pytest.mark.parametrize("typed", ["mark it done", "mark the Summit bill as paid", "pay summit", "please pay SE-2201", "pay it", "pay the summit bill", "delete this email", "send an email to Summit", "can you approve the harbor bill", "forward it to Mike"])
def test_the_chat_says_it_changes_nothing(talk, model, typed):
    model.says = "Done! I have paid it."
    talk("how much do we owe Summit?")
    said = talk(typed)
    assert "nothing was changed" in said and "Done!" not in said, said


@pytest.mark.parametrize("typed", ["pay app 4", "pay run for friday", "send me the summit bills", "approved bills", "mark reyes emails", "pay date for the payroll", "pay by friday?", "pay cycle friday", "pay increase letter", "mark the date", "mark all hands meeting", "pay this week", "what do I have to pay"])
def test_a_question_that_starts_like_an_order_is_a_question(typed):
    assert not assistant.asks_to_act(typed)


# With a model ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("question, own", [
    ("how much do we owe Summit?", "**Summit Electrical** $101,200.00 on 2 bills"),
    ("how much do we owe in total?", "$122,320.00 on 5 bills"),
    ("how much do we owe this week?", "$20,710.00 on 2 bills"),
])
def test_a_model_that_gives_another_sum_has_the_right_one_under_it(talk, model, question, own):
    model.says = "You owe $52,500.00 [1]."
    said = talk(question)
    first, then = said.split("The local model adds:")
    assert first.startswith("CloseDesk's") and own.split(" on ")[0] in first and then.strip() == model.says, said
    assert own.split(" on ")[0] in model.prompts[-1], "it was told"
    assert "88812345" not in "".join(model.prompts), "nothing a held email says"


@pytest.mark.parametrize("says", ["You owe Summit $101,200.00 [1] [2].", "That is $101,200 in all [1].", "101200.00 USD [1]"])
def test_a_model_that_gives_the_right_sum_is_left_alone(talk, model, says):
    model.says = says
    assert "own sum" not in talk("how much do we owe Summit?")


def test_the_sum_is_not_added_where_none_was_asked(talk, model):
    model.says = "Two bills are due [1] [2]."
    assert "own sum" not in talk("which bills are due tomorrow?")


# What a second reader found ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("question", ["how much do we owe everyone except Summit?", "how much do we owe not counting Summit", "total AP excluding summit", "who do we owe besides Summit?"])
def test_what_is_owed_to_all_but_one_leaves_that_one_out(talk, question):
    said = talk(question)
    assert "not from" in said and "$21,120.00" in said and "$101,200.00" not in said and not {"S1", "S2"} & set(talk.ids), said


@pytest.mark.parametrize("question", ["sum of bills due this week", "add up the bills due this week"])
def test_the_word_sum_is_no_vendor(talk, question):
    said = talk(question)
    assert "They add up to $20,710.00" in said and "No sum" not in said, said


def test_what_a_vendor_is_owed_by_a_day(talk):
    said = talk("how much do we owe Summit by Friday?")
    assert "No Summit bill is due by Friday December 25" in said and "It comes to $52,500.00" in said, said
    assert "$2,310.00" in talk("how much do we owe Lakeside by Friday?") and talk.ids == ["L1"]


def test_days_named_after_what_is_owed_go_on_from_it(talk):
    talk("how much do we owe?")
    assert "HS-7731" in talk("and next week?") and talk.ids == ["H1"]
    talk("how much do we owe Lakeside?")
    said = talk("and by friday?")
    assert talk.ids == ["L1"] and "$2,310.00" in said, said


def test_two_vendors_compared_are_both_given(talk):
    for question in ("how much do we owe Lakeside vs Tri-County?", "do we owe Lakeside more than Tri-County"):
        said = talk(question)
        assert "**Lakeside Tooling** $2,310.00" in said and "**Tri-County Concrete** $18,400.00" in said, said


@pytest.mark.parametrize("question", ["how much are the Summit bills excluding SE-2201?", "how much do we owe Summit except SE-2201"])
def test_a_bill_left_out_by_its_number_is_out_of_the_sum(talk, question):
    said = talk(question)
    assert talk.ids == ["S2"] and "$101,200.00" not in said and "not SE-2201" in said, said


def test_a_pay_app_left_out_is_out():
    row = {"vendor": "Summit", "who": "", "invoice": "", "pay_app": "Pay app 3"}
    _rest, away, said = bills_asked._left_out("how much are summit's bills excluding pay app 3")
    assert said == "not pay app 3" and bills_asked._is_left_out(row, away[0]) and not bills_asked._is_left_out({**row, "pay_app": "Pay app 4"}, away[0])


def test_all_but_one_as_a_follow_up(talk):
    talk("how much do we owe?")
    said = talk("except Summit")
    assert "$21,120.00" in said and not {"S1", "S2"} & set(talk.ids), said


@pytest.mark.parametrize("question", ["how much do we owe Summit Electrical LLC?", "how much do we owe Lakeside, Inc."])
def test_the_firms_form_in_a_name_is_no_other_firm(talk, question):
    assert "You owe **" in talk(question)


def test_what_was_owed_some_time_ago_is_not_said_from_todays_list(talk):
    for question in ("how much did we owe Summit last month?", "how much did we owe Summit in November?"):
        said = talk(question)
        assert "has no bill from" not in said and "You owe" not in said, said


def test_what_a_vendor_has_to_be_paid(talk):
    assert "**Summit Electrical** $101,200.00 on 2 bills" in talk("how much do we have to pay summit")
    assert "$122,320.00 in all" in talk("how much is in bills to pay?")
    assert "$101,200.00 on 2 bills" in talk("what else do we owe them?", "S2")


def test_an_answer_owed_is_not_money_owed(talk):
    talk("who owes me a reply?")
    assert "ASK" in talk.ids and "AR" not in talk.ids


@pytest.mark.parametrize("question", ["did we pay any invoice twice?", "duplicate payment to lakeside?", "any invoices paid twice"])
def test_what_was_paid_twice_is_not_answered_from_the_copies(talk, question):
    said = talk(question)
    assert "found to be a copy" not in said and "may be a copy" not in said and "may be copies" not in said, said


@pytest.mark.parametrize("typed", [
    "email that Priya sent about accruals", "email this week from Summit", "email the summit invoice was attached to", "pay off amount for the truck loan",
    "pay attention to anything today?", "payment to summit", "pay history for summit", "approve list", "approve by friday?",
])
def test_words_that_look_for_mail_are_no_order(typed):
    assert not assistant.asks_to_act(typed)


@pytest.mark.parametrize("typed", ["email it to Mike", "email the summit bill to Mike", "e-mail them", "approve this", "pay off the summit bill"])
def test_an_order_is_still_one(typed):
    assert assistant.asks_to_act(typed)


@pytest.mark.parametrize("typed", ["what does STMT-1101 say", "open stmt.pdf", "invoice TMR-204", "PO tmr/88"])
def test_shorthand_inside_a_number_or_a_file_name_stays(typed):
    assert asked.spelled_out(typed) == typed


def test_the_largest_bill_is_not_the_sum_of_all(talk, model):
    model.says = "The largest is Tri-County's, $18,400.00 [1]."
    assert "own sum" not in talk("how much is the largest bill due tomorrow?")


def test_the_sum_by_a_day_says_what_is_overdue_already(talk, model):
    model.says = "You owe $1.00 [1]."
    first = talk("how much do we owe by friday?").split("The local model adds:")[0]
    assert "They add up to $20,710.00." in first and "already overdue" in first and "$52,500.00" in first, first


def test_an_open_payables_aging_answers_for_the_vendor_it_names(filled, tmp_path, monkeypatch):
    from shutil import copy

    settings, store = filled
    copy(settings.db_path, tmp_path / settings.db_path.name)
    copied = Store(tmp_path / settings.db_path.name)
    table = "Vendor,Current,31 - 60 Days,Total\nHarbor Steel,1000,22150,23150\n"
    _take(copied, settings, "AP", "Owen Clark", "owen.clark@ridgelinebuild.example", 0.4, "AP aging November", "Dana,\n\nThe AP aging is attached.\n\nOwen",
          [RawAttachment("ap", "AP aging Nov 2026.csv", "text/csv", len(table), table.encode())])
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    talk = Talk(TestClient(web.create_app(settings, copied)))
    assert "23150" in talk("how much do we owe Harbor Steel?", "AP")
    assert "**Summit Electrical** $101,200.00" in talk("how much do we owe Summit?", "AP"), "it has no Summit"
    assert "$12,640.00 on 1 bill" in talk("how much do we owe Harbor Steel?")
