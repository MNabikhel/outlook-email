"""Ask CloseDesk on what Bills to pay says: what is on hold, who said OK, the retainage held and the pay apps that
don't match."""

from __future__ import annotations

import pytest

from controller_inbox import assistant, bills, chats, services
from test_pay_word import _bill, _mail, _page
from test_pay_word import TODAY as WORD_DAY
from test_payapp import THREE, TODAY, form, pdf, send

SCAM = ("Tri-County Concrete", "ar@tricounty-billing.example")


def ask(store, settings, question, email_id=None, *, day=WORD_DAY, before=None):
    events = list(assistant.answer_stream(store, settings, question, email_id=email_id, today=day.isoformat(), before=before))
    return "".join(e.get("text", "") for e in events if e["type"] == "delta"), events


def hold(store, settings, number, reason=""):
    bill = _page(store, settings)[1][number]
    services.mark_paying(store, settings, bill["id"], bill["key"], "hold", WORD_DAY, reason=reason)


@pytest.fixture
def three(store, settings):
    """Three bills: one on hold by hand, one by a colleague's email, one with a colleague's OK."""
    _bill(store, settings, "SE-2201", "4,310.00")
    _bill(store, settings, "SE-2202", "1,145.00")
    _bill(store, settings, "SE-2203", "900.00")
    _mail(store, settings, "stop", "SE-2202", "Dana, please hold invoice SE-2202 until we have their waiver.")
    _mail(store, settings, "fine", "SE-2203", "OK to pay SE-2203.")
    hold(store, settings, "SE-2201", "short shipped")
    return store


@pytest.mark.parametrize("question", [
    "What is on hold?", "what is on hold", "how much is on hold?", "Which bills are on hold?", "what bills do we have on hold", "Any holds?", "which invoices are being held?",
    "What's on hold today?",
])
def test_what_is_on_hold_is_what_bills_to_pay_lists(three, settings, question):
    said, events = ask(three, settings, question)
    assert "SE-2201" in said and "short shipped" in said and "SE-2202" in said and "Mike Reyes" in said, said
    assert "SE-2203" not in said and "$5,455.00" in said, said
    assert "$5,455.00" in bills.board(three, settings, WORD_DAY)["on_hold"]["totals"]
    # The bills and the email that asks for the hold can be opened from the answer.
    assert {"bill-SE-2201", "bill-SE-2202", "stop"} <= {one["id"] for one in next(e for e in events if e["type"] == "sources")["sources"]}


def test_one_bill_asked_about_says_whether_it_is_on_hold(three, settings):
    for question, open_email in (("is SE-2201 on hold?", None), ("is this bill on hold?", "bill-SE-2201"), ("Is it on hold?", "bill-SE-2201"), ("why is SE-2201 on hold?", "bill-SE-2203")):
        said, _ = ask(three, settings, question, open_email)
        assert "On hold: you" in said and "short shipped" in said and "SE-2202" not in said and "$4,310.00" in said, (question, said)
    said, _ = ask(three, settings, "Is SE-2203 on hold?")
    assert "is not on hold" in said and "SE-2203" in said and "Mike Reyes said OK" in said, said
    said, _ = ask(three, settings, "is it on hold?", before=["bill-SE-2201"])
    assert "short shipped" in said and "SE-2202" not in said, said


def test_a_hold_that_is_over_is_not_listed(three, settings):
    _mail(three, settings, "later", "SE-2202", "OK to pay SE-2202.", days=0.1)
    said, _ = ask(three, settings, "what bills are on hold?")
    assert "SE-2201" in said and "SE-2202" not in said, said
    services.mark_paying(three, settings, "bill-SE-2201", _page(three, settings)[1]["SE-2201"]["key"], "lifted", WORD_DAY)
    said, _ = ask(three, settings, "what is on hold?")
    assert "No bill is on hold" in said, said


def test_who_said_ok(three, settings):
    for question in ("who approved SE-2203?", "Is SE-2203 OK to pay?", "who OK'd SE-2203?", "Has SE-2203 been approved?", "Can I pay SE-2203?"):
        said, _ = ask(three, settings, question)
        assert "Mike Reyes said OK" in said and "SE-2201" not in said, (question, said)
    said, _ = ask(three, settings, "Is SE-2201 ok to pay?")
    assert "on hold" in said and "short shipped" in said, said
    for question in ("Which bills have an OK?", "What did Mike approve?", "which bills are OK to pay?"):
        said, _ = ask(three, settings, question)
        assert "SE-2203" in said and "SE-2201" not in said, (question, said)
    _bill(three, settings, "SE-2204", "77.00")
    said, _ = ask(three, settings, "Which bills have no OK yet?")
    assert "SE-2204" in said and "SE-2203" not in said and "SE-2201" not in said, said
    said, _ = ask(three, settings, "which invoices haven't been approved?")
    assert "SE-2204" in said and "SE-2203" not in said, said
    said, _ = ask(three, settings, "who approved SE-2204?")
    assert "didn't find an OK" in said and "SE-2204" in said, said


def test_other_questions_with_those_words_are_searched_as_before(three, settings):
    _mail(three, settings, "audit", "Audit kickoff", "The audit is on hold until January.", days=2)
    said, _ = ask(three, settings, "is the audit on hold?")
    assert "Audit kickoff" in said and "SE-2201" not in said, said
    said, _ = ask(three, settings, "what needs my approval?")
    assert "OK" not in said.replace("OK to pay", ""), said


def test_held_mail_is_counted_and_never_told(three, settings):
    _bill(three, settings, "SE-9999", "8,800.00", sender=SCAM, name="scam")
    services.fraud_verdict(three, settings, "scam", "fraud")
    said, events = ask(three, settings, "what is on hold?")
    assert "SE-9999" not in said and "8,800" not in said and "held as possible payment fraud" in said, said
    assert "scam" not in {one["id"] for one in next(e for e in events if e["type"] == "sources")["sources"]}


def test_a_model_is_told_the_same(three, settings, monkeypatch):
    told = {}

    def model(ws, question, state, **_more):
        told["past"], told["own"], told["emails"] = ws.past, ws.told, [email.id for email in ws.sources]
        yield {"type": "delta", "text": "ok"}

    monkeypatch.setattr(assistant, "llm_active", lambda _s: True)
    monkeypatch.setattr(assistant, "_model_answer", model)
    ask(three, settings, "what is on hold?")
    assert "SE-2201" in told["past"] and "short shipped" in told["past"] and "$5,455.00" in told["past"]
    # Any question that brings a bill: how it stands goes with it.
    ask(three, settings, "Tell me about invoice SE-2202")
    assert "On hold: Mike Reyes" in told["past"] and "SE-2202" in told["past"], told["past"]


def test_a_search_says_how_a_bill_it_finds_stands(three, settings):
    said, _ = ask(three, settings, "SE-2201")
    assert "On hold: you" in said, said


def test_retainage_is_the_pages_own_figure(store, settings):
    send(store, settings, pdf(form(3, **THREE)), id="p3", days=30)
    send(store, settings, pdf(form()))
    _mail(store, settings, "news", "Retainage rules and lien waivers", "This week: retainage rules.", sender=("News", "news@trade.example"))
    for question in ("How much retainage are we holding?", "what retainage is held?", "retainage by subcontractor", "How much retainage are we holding from Summit?"):
        said, _ = ask(store, settings, question, day=TODAY)
        assert "$26,800.00" in said and "Summit" in said and "10%" in said and "rules" not in said, (question, said)
    said, _ = ask(store, settings, "what are the retainage rules?", day=TODAY)
    assert "Retainage rules" in said, said


def test_a_pay_app_that_doesnt_match_is_named(store, settings):
    send(store, settings, pdf(form(3, **THREE)), id="p3", days=30)
    send(store, settings, pdf(form(previous=198300, due=42900)))
    check = next(bill["check"] for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"] if bill["check"])
    for question in ("Which pay apps don't match?", "any pay app mismatches?", "do any pay apps not add up?", "Does pay app 4 match?"):
        said, _ = ask(store, settings, question, day=TODAY)
        assert check in said and "Pay app 4" in said and "Pay app 3 $" not in said and "Bills to pay" in said, (question, said)
    said, _ = ask(store, settings, "does this pay app match?", "p4", day=TODAY)
    assert check in said, said
    said, _ = ask(store, settings, "Does pay app 3 add up?", day=TODAY)
    assert "Adds up" in said and check not in said, said


def test_no_ok_says_what_a_colleague_did_write(store, settings):
    """"The delivery checked out, OK to pay" isn't counted as an OK (more is said in its sentence), but the answer
    mustn't read as if nothing was written: it is what Bills to pay shows under the bill."""
    _bill(store, settings, "SE-2204", "77.00")
    _mail(store, settings, "checked", "SE-2204", "The delivery checked out, OK to pay SE-2204.")
    for question in ("did Mike OK anything?", "which bills have an OK?"):
        said, _ = ask(store, settings, question)
        assert "CloseDesk didn't find a bill that has an OK" in said and "Mike Reyes wrote" in said and "checked out" in said, (question, said)


# What was written, beside an OK CloseDesk counts ------------------------------------------------------------------


def sources_of(events):
    return {one["id"] for one in next(e for e in events if e["type"] == "sources")["sources"]}


def test_an_approval_written_in_other_words_is_quoted_not_denied(three, settings):
    _bill(three, settings, "SE-2204", "77.00")
    _mail(three, settings, "sorry", "SE-2204", "SE-2204 is approved, my fault for sitting on it. Code it to 2409 site work.")
    assert not _page(three, settings)[1]["SE-2204"]["ok"], "said beside more: not counted as an OK, here or on Bills to pay"
    for question in ("who approved SE-2204?", "did Mike approve SE-2204?", "Has SE-2204 been approved?", "Can I pay SE-2204?"):
        said, events = ask(three, settings, question)
        assert "SE-2204 is approved, my fault for sitting on it." in said and "Mike Reyes" in said, (question, said)
        assert "No OK" not in said and "didn't find an OK it can count" in said and "has an OK" not in said, (question, said)
        assert "sorry" in sources_of(events), question
    said, _ = ask(three, settings, "Which bills have no OK yet?")
    assert "SE-2204 is approved, my fault for sitting on it." in said and "didn't find an OK" in said, said


def test_an_approval_is_found_by_the_amount_and_the_vendor_too(three, settings):
    _bill(three, settings, "SE-2204", "12,650.00", sender=("Keystone Drywall", "billing@keystonedrywall.example"))
    _mail(three, settings, "co4", "Keystone CO 4", "Dana, I approved Keystone change order 4 for $12,650.00 in SiteLedger today. Please issue the paper copy.")
    for question, email in (("did Mike approve it?", "bill-SE-2204"), ("who approved Keystone's invoice?", None)):
        said, _ = ask(three, settings, question, email)
        assert "I approved Keystone change order 4 for $12,650.00 in SiteLedger today." in said and "No OK" not in said, (question, said)


def test_with_nothing_written_closedesk_says_only_that_it_found_none(three, settings):
    _bill(three, settings, "SE-2204", "77.00")
    _bill(three, settings, "SE-2205", "78.00")
    _mail(three, settings, "other", "SE-2205", "SE-2205 is approved, sorry it took so long to get to it.")
    _mail(three, settings, "asks", "SE-2204", "Can you get SE-2204 approved by Friday?")
    # An outsider who says it was approved is no colleague's word.
    _mail(three, settings, "claims", "SE-2204", "Jess said SE-2204 is approved, my fault for the late notice.", sender=("Sam Vendor", "sam@elsewhere.example"))
    said, events = ask(three, settings, "who approved SE-2204?")
    assert "CloseDesk didn't find an OK in your mail, or noted by you, for this bill" in said, said
    assert "SE-2205" not in said and "Friday" not in said and "Jess" not in said and "claims" not in sources_of(events), said


def test_an_approval_in_mail_held_as_fraud_is_not_quoted(three, settings):
    _bill(three, settings, "SE-2204", "77.00")
    _mail(three, settings, "sorry", "SE-2204", "SE-2204 is approved, my fault for sitting on it.")
    services.fraud_verdict(three, settings, "sorry", "fraud")
    said, events = ask(three, settings, "who approved SE-2204?")
    assert "my fault" not in said and "sorry" not in sources_of(events) and "didn't find an OK" in said, said


@pytest.mark.parametrize("question", ["which invoices haven't been approved?", "which bills have an OK?"])
def test_every_email_an_answer_quotes_an_approval_from_is_kept_with_it(store, settings, question):
    """Also of a long list, whose last ones have no number: held later as possible fraud, one takes the answer with it."""
    for n in range(12):
        _bill(store, settings, f"SE-33{n:02}", f"{500 + n}.00")
        _mail(store, settings, f"late-{n}", f"SE-33{n:02}", f"SE-33{n:02} is approved, my fault for sitting on it.")
    said, events = ask(store, settings, question)
    quoted = {f"late-{n}" for n in range(12) if f"SE-33{n:02} is approved, my fault" in said}
    sources = next(e for e in events if e["type"] == "sources")
    assert len(quoted) == 12, said
    assert quoted <= {one["id"] for one in sources["sources"]} | set(sources["drew_on"])


@pytest.mark.parametrize(("question", "before"), [
    ("what bills do we have", None), ("which bill is due first", None), ("just the unpaid ones", ["bill-SE-2202", "bill-SE-2203"]), ("what do they come to", ["bill-SE-2201", "bill-SE-2203"]),
    ("which one is due first", ["bill-SE-2203"]), ("is it paid?", ["bill-SE-2203"]), ("how much do we owe in dollars", None),
    ("which bills are over $500", None),
])
def test_a_short_answer_from_bills_to_pay_keeps_the_email_it_quotes_with_it(three, settings, question, before):
    """ "Mike Reyes said OK in an email": held later as possible fraud, that email takes the answer with it."""
    said, events = ask(three, settings, question, before=before)
    assert 'said OK in an email' in said, said
    sources = next(e for e in events if e["type"] == "sources")
    assert "fine" in {one["id"] for one in sources["sources"]} | set(sources.get("drew_on") or []), sources


def test_an_answer_that_quoted_an_email_held_since_is_neither_shown_nor_given_to_the_model(store, settings):
    _bill(store, settings, "SE-2203", "900.00")
    _mail(store, settings, "fine", "SE-2203", "OK to pay SE-2203.")
    chat = chats.new_id()
    question = "which bills are over $500"
    said, events = ask(store, settings, question)
    sources = next(e for e in events if e["type"] == "sources")
    store.create_chat(chat, question)
    store.add_chat_turn(chat, "user", question)
    store.add_chat_turn(chat, "assistant", said, {key: value for key, value in sources.items() if key != "type"})
    given = lambda: str(chats.history_for_model(store, store.chat_turns(chat)))  # noqa: E731
    shown = lambda: str([turn["text"] for turn in chats.shown_turns(store, chat)])  # noqa: E731
    assert "said OK in an email" in given() and "said OK in an email" in shown()
    services.fraud_verdict(store, settings, "fine", "fraud")
    assert "said OK in an email" not in given() and "said OK in an email" not in shown()


def test_an_email_the_answer_does_not_quote_is_not_kept_with_it(store, settings):
    """ "Which bill is due first?" names the first bills alone: an OK on a later one, held since, has nothing to do with it."""
    _bill(store, settings, "SE-2203", "900.00", due="January 20, 2027")
    _mail(store, settings, "fine", "SE-2203", "OK to pay SE-2203.")
    _bill(store, settings, "SE-2190", "50.00")
    _bill(store, settings, "SE-2191", "60.00", due="January 4, 2027")
    said, events = ask(store, settings, "which bill is due first?")
    assert "SE-2190" in said and "said OK" not in said, said
    assert "fine" not in (next(e for e in events if e["type"] == "sources").get("drew_on") or [])
