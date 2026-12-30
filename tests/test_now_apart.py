"""An email that brings more bills than an older version listed from it (now_apart.py): what was said of the one that was
shown stays with that one, and the others are to pay."""

from __future__ import annotations

import json
from datetime import date

import pytest

from controller_inbox import bills, pay_run, services, sort_again, teach, updates
from controller_inbox.models import DocumentType, ExtractedFields
from controller_inbox.store import invoice_key
from test_plain_bills import US, drop, eml, rows

TODAY = date(2026, 9, 22)
BOTH = "Invoice 3301\nAmount: $4,480.00\nDue: September 30, 2026\n\nInvoice 3309\nAmount: $2,270.00\nDue: October 15, 2026\n"
MAIL = {"words": (f"Hi Pat,\n\n{BOTH}\nThanks,\nLou", ()), "file": ("Please find our invoices attached.", [("bills.pdf", f"VARGA TRADES\nBill to: Quarrybend\n\n{BOTH}")])}


@pytest.fixture
def us(settings):
    settings.mailbox = US
    return settings


def _older(store, settings, kind="words", *, number="3301", amount=None, numbers=("3301", "3309")):
    """The email as the version before stored it: one bill, with its task."""
    body, files = MAIL[kind]
    [email] = drop(store, settings, eml("Two invoices", body, files=files))

    def old(fields: ExtractedFields) -> None:
        fields.several, fields.payable, fields.amount_unsure = 0, None, amount is None
        fields.invoice_numbers = [number, *(one for one in numbers if one != number)] if number else []
        fields.amounts, fields.due_dates = [amount] if amount else [4480.0, 2270.0], ["2026-09-30", "2026-10-15"]

    def was(email):
        old(email.extracted)
        key = "email"
        for att in email.attachments:
            if att.document_type == DocumentType.AP_INVOICE:
                old(att.extracted_fields)
                key = att.sha256
        task = next(item for item in email.actions if item.source == "invoice")
        task.title, task.bill = f"Code and enter invoice {number}" + (f" (${amount:,.2f})" if amount else ""), key
        email.actions = [task]

    store.change_email(email.id, was)
    store.set_state("figures_read", "13:all")
    return store.get_email(email.id)


def _mark(store, settings, email, mark):
    key = email.actions[0].bill
    if mark == "done":
        store.set_done(email.id, True)
    else:
        store.mark_bill(email.id, key, mark, tasks=[email.actions[0].id])


def _read_again(store, settings, email, how="update"):
    if how == "update":
        while teach.bills_read_again(store, settings):
            pass
    else:
        with store.connect() as conn:
            conn.execute("UPDATE emails SET read_version = 1")
        sort_again.run(store, settings)
    return store.get_email(email.id)


def _tasks(email):
    return {number: item.status.value for item in email.actions if item.source == "invoice" for number in ("3301", "3309") if number in item.title}


def _off(store, settings):
    return {bill["invoice"]: bill["mark"] for bill in bills.board(store, settings, TODAY)["off"]}


@pytest.mark.parametrize("how", ["update", "sort"])
@pytest.mark.parametrize("kind", ["words", "file"])
@pytest.mark.parametrize("mark", ["done", "not_bill"])
def test_the_one_that_was_shown_keeps_its_mark_and_the_other_is_to_pay(store, us, kind, mark, how):
    email = _older(store, us, kind)
    _mark(store, us, email, mark)
    email = _read_again(store, us, email, how)
    [bill] = rows(store, us)
    assert (bill["invoice"], bill["amount"], bill["due"]) == ("3309", 2270.0, "2026-10-15")
    assert "invoice 3301" in bill["note"] and "didn't list this one" in bill["note"]
    assert _off(store, us) == {"3301": mark} and not store.is_done(email.id)
    assert _tasks(email) == {"3301": "done", "3309": "open"}
    assert "3309" not in {one["invoice"] for one in bills.lately(store, us, TODAY)["bills"]}
    # Put back, the first is to pay again with its task; and the second done, the email is.
    services.mark_bill(store, us, email.id, next(one["key"] for one in bills.board(store, us, TODAY)["off"]), "", TODAY)
    assert sorted(one["invoice"] for one in rows(store, us)) == ["3301", "3309"] and _tasks(store.get_email(email.id)) == {"3301": "open", "3309": "open"}


@pytest.mark.parametrize("mark", ["done", "not_bill"])
@pytest.mark.parametrize("older", [{"number": ""}, {"amount": 2270.0}, {"number": "9999"}])
def test_when_it_cant_be_told_which_was_shown_none_is_done_and_each_says_so(store, us, older, mark):
    """No number; one's number beside the other's sum; a number neither has."""
    email = _older(store, us, **older)
    _mark(store, us, email, mark)
    email = _read_again(store, us, email)
    shown = rows(store, us)
    assert sorted(bill["invoice"] for bill in shown) == ["3301", "3309"] and _off(store, us) == {}
    assert all("can't be told which" in bill["note"] for bill in shown)
    assert _tasks(email) == {"3301": "open", "3309": "open"}


@pytest.mark.parametrize("older", [{"number": "", "amount": 4480.0}, {"amount": 4480.0}])
def test_the_sum_tells_which_it_was(store, us, older):
    _mark(store, us, email := _older(store, us, **older), "done")
    _read_again(store, us, email)
    assert [bill["invoice"] for bill in rows(store, us)] == ["3309"] and _off(store, us) == {"3301": "done"}


def test_the_second_is_found_also_where_the_first_was_read_as_a_bill_in_plain_words(store, us):
    """The sum of the one was kept as what the email's words say is owed, and nothing else looked for."""
    email = _older(store, us)
    store.change_email(email.id, lambda one: (setattr(one.extracted, "payable", 4480.0), setattr(one.extracted, "amount_unsure", False))[0])
    _mark(store, us, email, "done")
    _read_again(store, us, email)
    assert [bill["invoice"] for bill in rows(store, us)] == ["3309"] and _off(store, us) == {"3301": "done"}


def test_one_listed_with_the_sum_of_both_was_both(store, us):
    _mark(store, us, email := _older(store, us, amount=6750.0), "done")
    email = _read_again(store, us, email)
    assert rows(store, us) == [] and store.is_done(email.id) and _tasks(email) == {"3301": "done", "3309": "done"}


@pytest.mark.parametrize("state", ["hold", "ok"])
@pytest.mark.parametrize("kind", ["words", "file"])
def test_a_hold_or_an_ok_goes_on_covering_all_of_them(store, us, kind, state):
    email = _older(store, us, kind)
    store.add_pay_mark(email.id, email.actions[0].bill, state, who="Dana", said_on="2026-09-22")
    _read_again(store, us, email)
    assert [bool(bill[state]) for bill in rows(store, us)] == [True, True]


def test_one_put_off_until_later_stays_so_with_both(store, us):
    email = _older(store, us)
    store.set_later(email.id, "2026-09-29")
    email = _read_again(store, us, email)
    assert len(shown := rows(store, us)) == 2 and all(bill["later"] for bill in shown) and _tasks(email) == {"3301": "snoozed", "3309": "snoozed"}


def test_a_ticked_task_stays_ticked_and_the_others_is_open(store, us):
    email = _older(store, us)
    store.finish_task(email.actions[0].id)
    store.set_done(email.id, False)  # entered, and still to pay
    email = _read_again(store, us, email)
    assert len(rows(store, us)) == 2 and _tasks(email) == {"3301": "done", "3309": "open"}
    assert len([item for item in email.actions if item.source == "invoice"]) == 2


@pytest.mark.parametrize("paid", [False, True])
def test_a_payment_run_has_the_one_that_was_chosen(store, us, paid):
    email = _older(store, us)
    n = pay_run.save(store, us, TODAY, [{"id": email.id, "bill": "email", "amount_label": ""}])
    if paid:
        pay_run.mark_paid(store, us, TODAY, n, pay_run.view(store, us, TODAY, n)["seen"])
    _read_again(store, us, email)
    assert [one["bill"] for one in store.pay_run(n)["bills"]] == [f"email#{invoice_key('3301')}"]
    assert [bill["invoice"] for bill in rows(store, us)] == (["3309"] if paid else ["3301", "3309"])
    if paid:
        pay_run.undo_paid(store, us, TODAY, n)
        assert sorted(bill["invoice"] for bill in rows(store, us)) == ["3301", "3309"]


def test_held_as_possible_fraud_is_left_as_it_is(store, us):
    email = _older(store, us)
    _mark(store, us, email, "done")
    store.change_email(email.id, lambda one: one.flags.append("fraud_risk"))
    before = store.get_email(email.id)
    after = _read_again(store, us, email)
    assert after == before and store.is_done(email.id) and rows(store, us) == []


def test_two_that_were_both_shown_stay_done_and_a_third_is_to_pay(store, us):
    three = f"{BOTH}\nInvoice 3317\nAmount: $900.00\nDue: October 20, 2026\n"
    [email] = drop(store, us, eml("Three invoices", f"Hi Pat,\n\n{three}\nLou"))
    both = [one.key for one in bills.of_email(store, us, email, TODAY)][:2]

    def was(email):
        email.extracted.several, email.extracted.invoice_numbers = 2, ["3301", "3309"]
        email.actions = [item for item in email.actions if "3317" not in item.title]

    store.change_email(email.id, was)
    store.mark_bill(email.id, both[0], "done", tasks=[email.actions[0].id])
    store.set_done(email.id, True)
    store.set_state("figures_read", "13:all")
    _read_again(store, us, email)
    assert [bill["invoice"] for bill in rows(store, us)] == ["3317"] and _off(store, us) == {"3301": "done", "3309": "done"}


def test_both_shown_by_this_version_and_done_with_their_email_stay_done(store, us):
    """A file is told apart as it is listed, before it is read again: what was marked done then was seen."""
    email = _older(store, us, "file")
    store.set_state(updates.UPDATED_KEY, json.dumps({"commit": "b", "at": "2026-01-01T00:00:00+00:00"}))
    assert len(rows(store, us)) == 2
    _mark(store, us, email, "done")
    email = _read_again(store, us, email)
    assert rows(store, us) == [] and store.is_done(email.id)


def _updated(store, at):
    store.set_state(updates.UPDATED_KEY, json.dumps({"commit": "b", "at": at}))


def _key(store, us, email, number):
    return next(one.key for one in bills.of_email(store, us, store.get_email(email.id), TODAY) if one.number == number)


def test_marked_again_before_it_is_read_again_only_that_one_is_not_a_bill(store, us):
    """The mark on a file told apart as it is listed: you set it again on the first, and the other never had one."""
    email = _older(store, us, "file")
    _mark(store, us, email, "not_bill")
    services.mark_bill(store, us, email.id, _key(store, us, email, "3301"), "not_bill", TODAY)
    _read_again(store, us, email)
    assert [bill["invoice"] for bill in rows(store, us)] == ["3309"] and _off(store, us) == {"3301": "not_bill"}


def test_not_a_bill_stays_so_when_its_email_was_marked_done_after(store, us):
    email = _older(store, us)
    _mark(store, us, email, "not_bill")
    _mark(store, us, email, "done")
    _read_again(store, us, email)
    [bill] = rows(store, us)
    assert _off(store, us) == {"3301": "not_bill"} and bill["invoice"] == "3309" and "marked not a bill" in bill["note"] and "marked done" not in bill["note"]
    services.mark_bill(store, us, email.id, _key(store, us, email, "3301"), "", TODAY)
    assert _tasks(store.get_email(email.id)) == {"3301": "open", "3309": "open"}


@pytest.mark.parametrize("mark", ["done", "not_bill"])
def test_it_is_not_said_any_more_once_the_first_was_put_back(store, us, mark):
    email = _older(store, us)
    _mark(store, us, email, mark)
    _read_again(store, us, email)
    services.mark_bill(store, us, email.id, _key(store, us, email, "3301"), "", TODAY)
    assert not any("you marked" in bill["note"] for bill in rows(store, us))


def test_that_it_cant_be_told_is_not_said_any_more_once_you_marked_one(store, us):
    email = _older(store, us, number="")
    _mark(store, us, email, "done")
    _read_again(store, us, email)
    services.mark_bill(store, us, email.id, _key(store, us, email, "3301"), "done", TODAY)
    [bill] = rows(store, us)
    assert bill["invoice"] == "3309" and "can't be told" not in bill["note"]


def test_an_undo_from_before_doesnt_mark_the_new_one_done(store, us):
    email = _older(store, us)
    _mark(store, us, email, "done")
    store.reopen_task(email.actions[0].id)
    email = _read_again(store, us, email)
    for item in email.actions:
        store.undo_reopen(item.id)
    assert not store.is_done(email.id) and [bill["invoice"] for bill in rows(store, us)] == ["3301", "3309"]


def test_an_undo_of_later_from_before_doesnt_either(store, us):
    email = _older(store, us)
    _mark(store, us, email, "done")
    store.set_later(email.id, "2026-09-29")
    _read_again(store, us, email)
    assert not store.undo_later(email.id) and not store.is_done(email.id) and len(rows(store, us)) == 2


def test_the_first_put_back_before_it_is_read_again_doesnt_leave_the_other_done(store, us):
    email = _older(store, us, "file")
    _mark(store, us, email, "done")
    _updated(store, "2099-01-01T00:00:00+00:00")
    services.mark_bill(store, us, email.id, _key(store, us, email, "3301"), "", TODAY)
    email = _read_again(store, us, email)
    shown = {bill["invoice"]: bill["note"] for bill in rows(store, us)}
    assert sorted(shown) == ["3301", "3309"] and "didn't list this one" in shown["3309"]
    assert _tasks(email) == {"3301": "open", "3309": "open"}


@pytest.mark.parametrize("number", ["3301", ""])
def test_the_models_task_to_enter_it_is_open_when_its_bill_is(store, us, number):
    email = _older(store, us, number=number)

    def models(email):
        [email.actions[0].title, email.actions[0].source, email.actions[0].bill] = ["Enter invoice 3309", "bionic", ""]

    store.change_email(email.id, models)
    _mark(store, us, store.get_email(email.id), "done")
    email = _read_again(store, us, email)
    assert "3309" in [bill["invoice"] for bill in rows(store, us)]
    assert all(item.status.value == "open" for item in email.actions if "3309" in item.title)


@pytest.mark.parametrize("then", ["one", "both", "both, done since"])
def test_one_deleted_and_put_back_is_done_only_if_all_of_it_was_listed(store, us, then):
    """Marked done and deleted in Outlook under the older version, put back under this one, which finds the second."""
    email = _older(store, us) if then == "one" else drop(store, us, eml("Two invoices", MAIL["words"][0]))[0]
    if then == "both, done since":
        _updated(store, "2026-01-01T00:00:00+00:00")
    _mark(store, us, email, "done")
    with store.transaction() as conn:
        store.remember_dealt(email.id, conn=conn)
    store.delete_emails([email.id])
    if then != "both, done since":
        _updated(store, "2099-01-01T00:00:00+00:00")
    [email] = drop(store, us, eml("Two invoices", MAIL["words"][0]))
    store.restore_dealt(email.id)
    shown = rows(store, us)
    assert store.is_done(email.id) is (then != "one") and [bill["invoice"] for bill in shown] == (["3301", "3309"] if then == "one" else [])
    assert all("can't tell whether this one was listed then" in bill["note"] for bill in shown)
