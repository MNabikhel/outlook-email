"""Ask CloseDesk on bills that are well away from what their vendor billed before (usual.py): the notes of Bills to pay,
as the page has them, with no model and with one."""

from __future__ import annotations

from datetime import timedelta

import pytest

from controller_inbox import assistant, bills, bills_asked, services
from test_chat_owed import model  # noqa: F401 (a fixture)
from test_vendor_page import HELD, usual
from test_vendors import TODAY, mail, ours  # noqa: F401 (a fixture)

HARBOR = {"sender": "ar@harborsteel.example", "name": "Harbor Steel"}
RANGE = "The last eight were between $1,150.00 and $1,290.00."


def ask(store, settings, question, email_id=None, **more):
    events = list(assistant.answer_stream(store, settings, question, email_id=email_id, today=TODAY.isoformat(), **more))
    return "".join(e.get("text", "") for e in events if e["type"] == "delta"), events


def cited(events):
    return [one["id"] for one in next(e for e in events if e["type"] == "sources")["sources"]]


@pytest.fixture
def high(store, ours):  # noqa: F811
    """Summit's bill is well above its eight before; Harbor's is as always."""
    usual(store, ours)
    for n in range(5):
        store.set_done(mail(store, ours, f"HS-{70 + n}", "800.00", days=200 - n * 30, due="", **HARBOR).id, True)
    store.high = mail(store, ours, "SE-2240", "4,900.00", due="10/05/2026", days=1)
    store.harbor = mail(store, ours, "HS-90", "805.00", days=3, **HARBOR)
    return store


ASKS = [
    "Anything unusual in the bills this week?", "is any bill higher than usual?", "Which bills are not what they usually charge?", "Any bills out of the ordinary?",
    "Did anyone bill us more than usual?", "is Summit's bill higher than normal?", "is this bill what they usually charge?", "any unusual bills?", "unusual bills", "show me the unusual invoices",
    "Are there any bills that are well above normal?", "which invoices are bigger than usual", "Which bills aren't the usual amount?", "Is anyone charging us more than they usually do?",
    "Has any vendor billed more than they normally do?", "is any bill lower than usual?", "did Summit charge us more than usual?", "Is Summit's bill normal?", "Is this the usual amount?",
    "Is this more than they usually bill?", "Do they usually charge this much?", "is SE-2240 more than Summit usually charges?", "any invoice with an unusual amount?", "are any bills unusually high?",
    "What's unusual in bills to pay?", "Which bills are different from what they usually charge?", "is that higher than usual?", "are any of those higher than usual?", "Any abnormal bills this month?",
    "which bills are outside the normal range?", "is the Summit bill out of the ordinary?", "are any bills above what we're usually charged?", "anything out of the usual in our bills?",
    "Is SE-2240 higher than normal?",
]
NOT_ASKS = [
    # whether it is real
    "does this bill look like fraud?", "is this bill a scam?", "anything suspicious in the bills?", "is Summit's unusual bill legit?", "is this unusual invoice safe to pay?", "any unusual or fraudulent bills?",
    "is the bank account on this bill the usual one?", "is this invoice asking for payment to an unusual account?", "is the remit address on Summit's bill different from the usual?",
    # mail, the calendar, tables and files
    "anything unusual in my email?", "any unusual emails this week?", "any unusual emails about bills?", "anything unusual on my calendar?", "is this meeting longer than usual?", "anything unusual in this spreadsheet?",
    "anything unusual in this table?", "is anything unusual in the attached file?", "which bills on this aging are higher than usual?", "what's unusual in the trial balance?", "are expenses higher than usual?",
    "any unusual journal entries?", "is payroll higher than normal this month?", "anything unusual?", "anything unusual today?",
    # something else of the bills
    "what does Summit usually charge?", "how much is Summit's usual bill?", "when does Summit usually bill us?", "which vendors don't usually bill us?", "did we get more bills than usual?", "is Summit's bill later than usual?",
    "what hasn't come that usually does?", "are the terms on Summit's bill the usual ones?", "who haven't we heard from that normally bills us?", "is Summit billing more often than usual?", "why is Summit's bill higher than usual?",
    "did we bill our customers more than usual?", "are any customer invoices higher than usual?", "which bills are on hold?", "which bills are due this week?", "is Summit's bill higher than Harbor's?",
    "which bills are over $5,000?", "which bills are as usual?", "which bills are not higher than usual?", "draft a reply asking why the bill is higher than usual", "did we pay more than usual on bills?",
    "anything unusual in the bills and what is overdue?", "any unusual bills and which are on hold?",
]


@pytest.mark.parametrize("question", ASKS)
def test_these_ask_what_is_unusual(question):
    assert bills_asked.kind_of(question) == "unusual"


@pytest.mark.parametrize("question", NOT_ASKS)
def test_these_go_where_they_went(question):
    assert bills_asked.kind_of(question) != "unusual"


@pytest.mark.parametrize("question", [one for one in ASKS if not bills_asked._OF_THIS.search(one) and "lower" not in one])
def test_every_way_of_asking_lists_the_bill(high, ours, question):  # noqa: F811
    said, events = ask(high, ours, question)
    assert "SE-2240 $4,900.00" in said and RANGE in said and "HS-90" not in said, said
    assert high.high.id in cited(events) and "[1]" in said, said
    assert "I didn't narrow" not in said, said
    for word in ("wrong", "suspicious", "scam"):
        assert word not in said.lower()


def test_the_figures_are_the_pages_own(high, ours):  # noqa: F811
    from controller_inbox import usual as rule

    rows = [bill for group in bills.board(high, ours, TODAY)["groups"] for bill in group["bills"]]
    rule.attach(high, ours, rows, TODAY)
    line = next(row["unusual"]["line"] for row in rows if row["unusual"])
    said, events = ask(high, ours, "any unusual bills?")
    assert line.removeprefix("$4,900.00. ") in said and "This bill is well away from what its vendor billed before:" in said, said
    # The bills it was compared with are kept with the answer: one of them held later, it isn't shown again.
    drew_on = next(e for e in events if e["type"] == "sources")["drew_on"]
    assert len(drew_on) == 8, drew_on


def test_none_is_said_plainly(store, ours):  # noqa: F811
    usual(store, ours)
    mail(store, ours, "SE-2240", "1,210.00")
    said, _ = ask(store, ours, "Anything unusual in the bills?")
    assert "found no bill to pay that is well away from what its vendor billed before" in said, said
    assert "at least four earlier bills of the same vendor" in said and "isn't a check for fraud" in said, said
    assert "SE-2240" not in said


def test_higher_and_lower(high, ours):  # noqa: F811
    low = mail(high, ours, "HS-91", "210.00", days=1, **HARBOR)
    said, events = ask(high, ours, "is any bill higher than usual?")
    assert "SE-2240" in said and "HS-91" not in said and "well above" in said and "1 more is well below" in said, said
    said, events = ask(high, ours, "which bills are lower than usual?")
    assert "HS-91" in said and "SE-2240" not in said and low.id in cited(events), said
    said, _ = ask(high, ours, "any unusual bills?")
    assert "These 2 bills are well away" in said and "HS-91" in said and "SE-2240" in said, said


def test_this_week_is_due_or_came_then(store, ours):  # noqa: F811
    usual(store, ours)
    came = mail(store, ours, "SE-2240", "4,900.00", due="11/30/2026", days=0)
    said, events = ask(store, ours, "Anything unusual in the bills this week?")
    assert "SE-2240" in said and "due or came this week" in said and came.id in cited(events) and "I didn't narrow" not in said, said
    said, _ = ask(store, ours, "any unusual bills due this week?")
    assert "SE-2240" not in said and "due this week" in said and "or came" not in said and "1 more is, at another time" in said, said


def test_one_due_this_week_that_came_before_is_in_it(store, ours):  # noqa: F811
    usual(store, ours)
    mail(store, ours, "SE-2240", "4,900.00", due=f"{TODAY + timedelta(days=1):%m/%d/%Y}", days=20)
    said, _ = ask(store, ours, "Anything unusual in the bills this week?")
    assert "SE-2240" in said, said
    said, _ = ask(store, ours, "any unusual bills that came this week?")
    assert "SE-2240 $" not in said and "came this week" in said and "1 more is, at another time" in said, said


def test_nothing_this_week_says_there_is_one_at_another_time(store, ours):  # noqa: F811
    usual(store, ours)
    mail(store, ours, "SE-2240", "4,900.00", due="11/30/2026", days=20)
    said, _ = ask(store, ours, "Anything unusual in the bills this week?")
    assert "no bill to pay that is due or came this week and is well away" in said and "1 more is, at another time" in said, said


def test_a_vendor_named(high, ours):  # noqa: F811
    said, events = ask(high, ours, "Is Summit's bill higher than normal?")
    assert "well above what its vendor billed before" in said and RANGE in said and cited(events) == [high.high.id], said
    said, events = ask(high, ours, "Is Harbor's bill higher than usual?")
    assert "not well away from what its vendor billed before" in said and "HS-90 $805.00" in said and "The last five were all $800.00" in said, said
    assert "SE-2240" not in said and cited(events) == [high.harbor.id] and "isn't a check for fraud" in said, said


def test_two_vendors_named(high, ours):  # noqa: F811
    said, events = ask(high, ours, "are Summit's or Harbor's bills higher than usual?")
    assert "SE-2240" in said and "HS-90" in said and "I didn't narrow" not in said and len(cited(events)) == 2, said


def test_a_vendor_and_days_it_has_no_bill_in(high, ours):  # noqa: F811
    said, _ = ask(high, ours, "did Summit bill us more than usual last month?")
    assert "I didn't narrow this to “last month”" in said and "SE-2240" in said, said


def test_one_below_the_usual_is_not_said_to_be_higher(store, ours):  # noqa: F811
    usual(store, ours)
    mail(store, ours, "SE-2240", "210.00")
    said, _ = ask(store, ours, "Is Summit's bill higher than normal?")
    assert "well below what its vendor billed before" in said and "well above" not in said, said


@pytest.mark.parametrize("count, words", [(0, "The mail has no earlier one like it"), (1, "only one earlier one like it: $1,150.00"), (3, "only three earlier ones like it, between $1,150.00 and $1,190.00")])
def test_too_few_to_compare_is_said(store, ours, count, words):  # noqa: F811
    usual(store, ours, count)
    mail(store, ours, "SE-2240", "4,900.00")
    said, _ = ask(store, ours, "Is Summit's bill higher than normal?")
    assert "too few earlier bills" in said and words in said and "at least four" in said and "not well away" not in said, said


def test_a_bill_that_says_itself_why_is_not_said_to_be_as_always(store, ours):  # noqa: F811
    usual(store, ours)
    mail(store, ours, "SE-2240", "4,900.00", top="Deposit for the new panel.\n")
    said, _ = ask(store, ours, "Is Summit's bill higher than normal?")
    assert "more than any of the last eight" in said and "not well away" not in said and "The last eight were between" in said, said


def test_a_bill_a_colleague_passed_on_says_that_it_is_why(store, ours):  # noqa: F811
    from test_usual import forwarded

    usual(store, ours)
    forwarded(store, ours, "SE-2250", "12,000.00", 1)
    said, _ = ask(store, ours, "Is Summit's bill higher than usual?")
    assert "can't compare" in said and "A colleague passed it on, and CloseDesk compares only bills that came straight from the vendor." in said and "a pay application" not in said, said
    said, _ = ask(store, ours, "any unusual bills?")
    assert "CloseDesk found no bill to pay" in said and "or that a colleague passed on" in said, said


def test_the_earlier_ones_are_not_the_last_once_newer_came(store, ours):  # noqa: F811
    usual(store, ours)
    old = mail(store, ours, "SE-2240", "1,310.00", days=20)
    store.set_done(mail(store, ours, "SE-2241", "1,320.00", days=2).id, True)
    said, _ = ask(store, ours, "is this bill what they usually charge?", old.id)
    assert "The eight bills before it were between $1,150.00 and $1,290.00." in said and "The last eight" not in said, said


def test_a_pay_app_or_a_copy_is_not_compared(store, ours):  # noqa: F811
    usual(store, ours)
    mail(store, ours, "SE-2240", "", body="Invoice number: SE-2240\nOur invoice is attached.\nDue date: 10/05/2026")
    said, _ = ask(store, ours, "Is Summit's bill higher than normal?")
    assert "can't compare" in said and "not well away" not in said, said


def test_the_open_bill(high, ours):  # noqa: F811
    for question in ("is this bill what they usually charge?", "Is this the usual amount?", "is it higher than usual?", "do they usually charge this much?", "is there anything unusual about this bill?", "is the invoice higher than usual?"):
        said, _ = ask(high, ours, question, high.high.id)
        assert "SE-2240" in said and RANGE in said and "HS-90" not in said, (question, said)
        said, _ = ask(high, ours, question, high.harbor.id)
        assert "HS-90" in said and "not well away" in said and "SE-2240" not in said, (question, said)
    # Of all bills, whichever email is open.
    for question in ("anything unusual in the bills this week?", "are there bills that are higher than usual?", "which bills are not what they usually charge?"):
        said, _ = ask(high, ours, question, high.harbor.id)
        assert "SE-2240" in said and "HS-90" not in said, (question, said)


def test_the_open_bill_marked_done(high, ours):  # noqa: F811
    high.set_done(high.high.id, True)
    said, _ = ask(high, ours, "is this bill what they usually charge?", high.high.id)
    assert "SE-2240" in said and RANGE in said, said
    said, _ = ask(high, ours, "any unusual bills?")
    assert "SE-2240" not in said, said


def test_this_bill_with_nothing_open_is_not_answered_with_all_of_them(high, ours):  # noqa: F811
    assert bills_asked.look(high, ours, "is this bill what they usually charge?", TODAY) is None


def test_it_goes_on_from_the_last_answer(high, ours):  # noqa: F811
    said, _ = ask(high, ours, "is that higher than usual?", before=[high.harbor.id])
    assert "HS-90" in said and "SE-2240" not in said, said
    said, _ = ask(high, ours, "are any of those higher than usual?", before=[high.harbor.id, high.high.id])
    assert "SE-2240" in said and RANGE in said, said


def test_without_a_vendor_and_over_a_sum(high, ours):  # noqa: F811
    said, _ = ask(high, ours, "any unusual bills except Summit?")
    assert "SE-2240" not in said and "not from Summit" in said, said
    said, _ = ask(high, ours, "any unusual bills over $5,000?")
    assert "SE-2240 $" not in said and "over $5,000" in said, said


def test_a_name_with_no_bill_is_looked_for_in_the_mail(high, ours):  # noqa: F811
    assert bills_asked.look(high, ours, "Is Bayview's bill higher than usual?", TODAY) is None


def test_held_mail_is_never_unusual(store, ours):  # noqa: F811
    from controller_inbox.fraud import attachments_locked

    usual(store, ours)
    held = mail(store, ours, "SE-9999", "9,900.00", sender="mallory@summit-zz.example", name="Zanzibar Power", subject="Zanzibar bank change", body=HELD)
    assert attachments_locked(held)
    said, events = ask(store, ours, "Anything unusual in the bills?")
    assert "found no bill to pay" in said and "1 email held as possible payment fraud is not among these" in said, said
    assert "Zanzibar" not in said and "SE-9999" not in said and held.id not in cited(events)
    # Named, or open: as it was answered before.
    assert bills_asked.look(store, ours, "Is Zanzibar's bill higher than usual?", TODAY) is None
    assert bills_asked.look(store, ours, "is this bill what they usually charge?", TODAY, on_screen=store.get_email(held.id)) is None
    said, events = ask(store, ours, "is this bill what they usually charge?", held.id)
    assert next(e for e in events if e["type"] == "sources").get("warning") and "held" in said and "$1,150" not in said, said


def test_a_bill_a_held_email_names_keeps_its_warning(high, ours):  # noqa: F811
    mail(high, ours, "SE-2240", sender="mallory@summit-zz.example", name="Summit Electric LLC", subject="Bank change", body=HELD.replace("SE-2201", "SE-2240"))
    said, _ = ask(high, ours, "any unusual bills?")
    assert "SE-2240" in said and "is held as possible payment fraud. Call" in said and "summit-zz" not in said, said


def test_one_on_hold_says_so(high, ours):  # noqa: F811
    services.mark_paying(high, ours, high.high.id, bills.of_one(high, ours, high.high, TODAY)[0]["key"], "hold", TODAY, reason="short shipped")
    said, _ = ask(high, ours, "any unusual bills?")
    assert "SE-2240" in said and "short shipped" in said and RANGE in said, said


def test_with_a_model_the_pages_facts_stand_first(high, ours, model):  # noqa: F811
    mail(high, ours, "SE-9999", "9,900.00", sender="mallory@summit-zz.example", name="Zanzibar Power", subject="Zanzibar bank change", body=HELD)
    model.says = "Nothing is unusual [1]."
    said, _ = ask(high, ours, "Anything unusual in the bills?")
    first, _, then = said.partition("The local model adds:")
    assert "SE-2240" in first and RANGE in first and "Nothing is unusual" in then, said
    told = "\n".join(model.prompts)
    assert RANGE in told, "the model is told what the page says"
    assert "5566773322" not in told and "9,900.00" not in told and "SE-9999" not in told
