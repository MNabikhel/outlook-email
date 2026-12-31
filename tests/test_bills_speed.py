"""What Bills to pay keeps from one page to the next: read once while the mail stays as it is, and never old. Work is counted
rather than timed, since test computers can stall (all mail made up)."""

from __future__ import annotations

import random
import re
from datetime import date, timedelta

import pytest
from test_pay_word import CONCRETE, MARCUS, TODAY, _bill, _mail
from test_statements import _statement

from controller_inbox import bills, discounts, extract, invoices, memo, money, month_end, on_hold, services, statements, today
from controller_inbox.models import DocumentType
from controller_inbox.pipeline import ingest_demo


def _forget():
    bills._BOARDS.clear()
    bills._SHARED.clear()
    bills._NEAR.clear()
    bills._LATELY.clear()


def _some_mail(store, settings):
    for n in range(1, 9):
        _bill(store, settings, f"TCC-20{n}00", f"{n},315.00", days=6)
    _bill(store, settings, "TCC-20100", "1,315.00", days=3, name="copy")
    _bill(store, settings, "HS-77", "90.00", sender=("Harbor Supply", "ar@harborsupply.example"), days=4)
    _mail(store, settings, "stop", "Payment", "Please hold payment on TCC-20200 until they fix it.", sender=MARCUS, days=2)
    _mail(store, settings, "ok", "Payment", "TCC-20300 is approved, go ahead and pay it.", sender=MARCUS, days=2)
    _mail(store, settings, "void", "Invoice TCC-20400", "Invoice TCC-20400 has been cancelled.", sender=CONCRETE, days=1)
    _mail(store, settings, "stmt", "December statement", "Our statement of account is attached.", sender=CONCRETE, days=1, files=[
        _statement((("TCC-20500", "11/03/2026", "5,315.00"), ("TCC-20600", "11/18/2026", "6,000.00"), ("TCC-9999", "11/26/2026", "4,310.00")))])
    _mail(store, settings, "which", "Payment", "Hold payment on 99871 please.", sender=MARCUS, days=1)


def test_a_mark_reads_none_of_the_mail_again(store, settings, monkeypatch):
    _some_mail(store, settings)
    services.digest_now(store, settings, TODAY)
    first = bills.board(store, settings, TODAY)
    asked = []
    for name in ("mail_from_domain", "bill_invoices", "named_invoices", "credit_memo_ids", "emails_speaking_of", "different_bills"):
        real = getattr(type(store), name)
        monkeypatch.setattr(type(store), name, lambda self, *args, _real=real, _name=name, **more: asked.append(_name) or _real(self, *args, **more))
    one = next(bill for group in first["groups"] for bill in group["bills"] if bill["invoice"] == "HS-77")
    services.mark_bill(store, settings, one["id"], one["key"], "done", TODAY)
    after = bills.board(store, settings, TODAY)
    assert after["count"] == first["count"] - 1
    assert set(asked) <= {"different_bills"}, asked
    assert len(asked) <= 1


def _shown(store, settings):
    found = bills.board(store, settings, TODAY)
    on_hold.refresh(store, settings, TODAY)
    tasks = sorted((task.id, task.title, task.status, task.due_date or "", task.detail) for email in store.list_emails(limit=500) for task in email.actions)
    checks = [repr(statements.check(store, settings, email, TODAY)) for email in store.list_emails(limit=500) if any(att.document_type == DocumentType.VENDOR_STATEMENT for att in email.attachments)]
    return found, tasks, checks


def test_after_any_change_the_page_is_the_one_worked_out_afresh(store, settings):
    """Done and not, marks on a bill, another email, a hold taken back: what was kept says what reading it all again says."""
    ingest_demo(store, settings)
    _some_mail(store, settings)
    assert _shown(store, settings)[2]
    say, pick = random.Random(7), []
    came = iter([
        lambda: _mail(store, settings, "over", "Payment", "The hold on TCC-20200 is over.", sender=MARCUS, days=0.5),
        lambda: _bill(store, settings, "TCC-20500", "5,315.00", days=0.4, name="late copy"),
        lambda: _mail(store, settings, "stop2", "Payment", "Please hold payment on HS-77.", sender=MARCUS, days=0.3),
    ])
    for step in range(24):
        _shown(store, settings)
        if step % 8 == 7:
            next(came)()
        elif pick and say.random() < 0.4:
            store.set_done(pick.pop(), False)
        elif say.random() < 0.4 and (listed := [bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]]):
            bill = say.choice(listed)
            services.mark_bill(store, settings, bill["id"], bill["key"], say.choice(["done", "not_bill"]), TODAY)
        else:
            pick.append(say.choice([email.id for email in store.list_emails(limit=500) if not store.is_done(email.id)]))
            store.set_done(pick[-1], True)
        kept = _shown(store, settings)
        _forget()
        assert kept == _shown(store, settings), step


def test_and_after_a_change_to_the_rarer_bills(store, settings):
    """The same of several invoices in one email, sums in dinars, what is left of a bill asked for with no number, a bill
    kept to pay or put back, filed mail marked done together, and another day."""
    lou, gulf, elm = ("Fennel Trades", "ar@fenneltrades.example"), ("Gulf Meridian", "ar@gulfmeridian.example"), ("Elm Supply", "ar@elmsupply.example")
    _mail(store, settings, "two", "Two invoices", "Invoice 3301\nAmount due: $4,480.00\nDue date: 12/30/2026\n\nInvoice 3309\nAmount due: $2,275.00\nDue date: 01/15/2027\n", sender=lou, days=9)
    _mail(store, settings, "dinars", "Invoice GM-3300", "Invoice number: GM-3300\nAmount due: KWD 10.125\nDue date: January 5, 2027", sender=gulf, days=8)
    _mail(store, settings, "whole", "Invoice INV-1001", "Invoice number: INV-1001\nAmount due: $1,000.00\nDue date: January 5, 2027", sender=elm, days=8)
    _mail(store, settings, "rest", "Your account", "Hi,\n\nThank you for your payment of $400.00. The remaining balance is $600.00. Please pay by January 5.\n\nThanks,\nPat", sender=elm, days=2)
    _mail(store, settings, "news", "FYI: the office", "Hi all,\n\nThe office is closed on the public holiday.\n\nMarcus", sender=MARCUS, days=2)

    def shown(day):
        page = bills.board(store, settings, day)
        folders = {folder: sorted(today.closable(store, store.list_emails(folder=folder, done=False, brief=True))) for folder in today.CLEARED_FOLDERS}
        return page, bills.owed_to(page), bills.lately(store, settings, day), month_end.board(store, settings, day), folders, store.counts(), store.marker()

    def bill(name, at=0):
        return bills.of_email(store, settings, store.get_email(name), TODAY)[at].key

    def mark(name, at, said):
        return lambda: services.mark_bill(store, settings, name, bill(name, at), said, TODAY)

    seen = []
    for step, (change, day) in enumerate([
        (lambda: None, TODAY), (mark("two", 0, "done"), TODAY), (mark("two", 1, "not_bill"), TODAY), (mark("two", 0, ""), TODAY), (mark("two", 1, ""), TODAY),
        (lambda: services.mark_done(store, "two", True), TODAY), (lambda: services.keep_to_pay(store, "two"), TODAY),
        (lambda: services.mark_done(store, "rest", True), TODAY), (lambda: services.keep_to_pay(store, "rest"), TODAY),
        (lambda: services.mark_done(store, "whole", True), TODAY), (mark("whole", 0, ""), TODAY),
        (lambda: _mail(store, settings, "came", "Payment received", "We received your payment of KWD 10.125 for invoice GM-3300.", sender=gulf, days=1), TODAY),
        (lambda: services.mark_done(store, "dinars", True), TODAY), (lambda: services.keep_to_pay(store, "dinars"), TODAY),
        (lambda: today.mark_filed_done(store, settings, TODAY, ["news"], folder=True), TODAY), (lambda: today.undo_filed(store, TODAY, ["news"]), TODAY),
        (lambda: None, TODAY + timedelta(days=20)), (lambda: None, TODAY),
    ]):
        shown(TODAY)
        change()
        kept = shown(day)
        _forget()
        for cache in (month_end._PAGES, month_end._FROM_MAIL, month_end._CHECKS):
            cache.clear()
        assert kept == shown(day), step
        seen.append(repr(kept[0]))
    # Each step but those that take one back shows another page than the one before: none is a change that says nothing.
    assert sum(one != other for one, other in zip(seen, seen[1:])) >= 14
    assert "they received KWD 10.125" in seen[11]


def test_and_after_a_bill_that_came_twice_was_marked_done(store, settings):
    """A bill that came twice, one with a reminder, and two months' bills under one account number: marked done one by
    one, put back whole, and told to be different ones. What was kept says each time what reading it all again says."""
    for days in (9, 6):
        _bill(store, settings, "HS-500", "500.00", days=days, name=f"twice-{days}")
    _bill(store, settings, "HS-77", "90.00", days=9, name="owed")
    _mail(store, settings, "reminder", "Reminder: invoice HS-77 is unpaid", "This is a reminder that it is still unpaid.\nInvoice number: HS-77\nAmount due: $90.00", sender=CONCRETE, days=3)
    for days, day in ((36, "November 1"), (6, "December 1")):
        _mail(store, settings, f"account-{days}", "Invoice ACCT-5521", f"INVOICE\nInvoice number: ACCT-5521\nInvoice date: {day}, 2026\nAmount due: $210.00\nDue date: December 28, 2026", sender=CONCRETE, days=days)

    def shown():
        return bills.board(store, settings, TODAY), bills.lately(store, settings, TODAY), bills.taken_off(store, settings, TODAY), month_end.board(store, settings, TODAY)

    def done(name, on=True):
        return lambda: services.mark_done(store, name, on)

    seen = []
    for step, change in enumerate([
        lambda: None, done("twice-9"), done("twice-6"), lambda: services.put_bill_back(store, settings, "twice-9", "", TODAY),
        done("reminder"), done("owed"), lambda: services.put_bill_back(store, settings, "owed", "", TODAY),
        done("account-36"), done("account-6"), lambda: services.put_bill_back(store, settings, "account-6", "", TODAY),
        done("twice-9"), lambda: store.answer_copy("twice-6", ["twice-9"], "different"),
    ]):
        shown()
        change()
        kept = shown()
        memo.clear_all()
        assert kept == shown(), step
        seen.append((kept[0]["totals"], sorted((bill["invoice"], bill["came"]) for bill in kept[1]["bills"])))
    assert seen == [
        (["$1,010.00"], []), (["$510.00"], [("HS-500", 1)]), (["$510.00"], [("HS-500", 2)]), (["$1,010.00"], []),
        (["$1,010.00"], []), (["$920.00"], [("HS-77", 2)]), (["$1,010.00"], []),  # a reminder of one still to pay took none off
        (["$800.00"], [("ACCT-5521", 1)]), (["$590.00"], [("ACCT-5521", 1), ("ACCT-5521", 1)]), (["$800.00"], [("ACCT-5521", 1)]),
        (["$300.00"], [("ACCT-5521", 1), ("HS-500", 1)]), (["$800.00"], [("ACCT-5521", 1), ("HS-500", 1)]),
    ]


def test_what_was_marked_done_lately_is_read_once(store, settings, monkeypatch):
    _some_mail(store, settings)
    services.mark_done(store, "bill-HS-77", True)
    first, read = bills.lately(store, settings, TODAY), []
    real = store.get_emails
    monkeypatch.setattr(store, "get_emails", lambda *args, **more: read.append(1) or real(*args, **more))
    first["bills"][0]["vendor"] = "changed by whoever asked"
    assert [bill["vendor"] for bill in bills.lately(store, settings, TODAY)["bills"]] == ["Harbor Supply"] and not read
    services.mark_done(store, "bill-HS-77", False)
    assert bills.lately(store, settings, TODAY)["bills"] == []


def test_no_text_that_names_a_currency_in_thousandths_is_passed_over():
    say = random.Random(5)
    pieces = ["KWD", "kwd", "IQD", "dinar", "DINARS", "D\u0130NAR", "d\u0131nars", "Omani rial", "OMANI  RIALS", "rial", "ordinary", "x", " ", "\n", "10.125", "$"]
    for _ in range(5_000):
        text = "".join(say.choice(pieces) for _ in range(say.randint(1, 6)))
        assert money._may_name_one(text) or not money._NAMES_ONE.search(text), text
    assert not money._may_name_one("Invoice 3301: the amount due is $4,480.00. " * 50)


def test_a_number_is_found_where_the_pattern_finds_it():
    say = random.Random(3)
    for _ in range(20_000):
        number = "".join(say.choice("aAkKsi1-/ \u00e9") for _ in range(say.randint(1, 3)))
        text = "".join(say.choice("aAkKsSiI11--_/ \n\u00e9\u00c9\u00b2\u00df\u0130\u0131\u017f\u212a") for _ in range(say.randint(0, 12)))
        assert invoices._where_named(text, number) == [m.span() for m in re.finditer(rf"(?<![\w-]){re.escape(number)}", text, re.I)], (text, number)


def test_every_column_label_starts_with_a_letter_that_is_looked_for():
    """A label added to the columns that starts with another letter would never be found."""
    for said in ("Invoice #", "inv no.", "Bill number", "PRO #", "P.O. number", "customer PO", "client PO", "your PO", "Account no.", "Order #", "Reference", "Ref. number",
                 "payment due date", "Net due date", "Date due", "Statement date", "Issue date", "Shipping date", "Service date", "posting date", "Tax point",
                 "Total", "Amount due", "Balance", "Grand total", "Terms", "Payment terms"):
        if any(label.fullmatch(said) for label in extract._COLUMN_LABELS):
            assert extract._ONE_HEADING.search(f"| {said} |"), said
            assert not extract._ONE_HEADING.match(f"#{said}")


@pytest.mark.parametrize("said, offered", [
    ("2% discount if paid within 10 days", True), ("2/10 net 30", True), ("Take $25.00 off if you pay by December 30", True),
    ("Two percent off if paid within 10 days", False), ("Net 30 days", False),
])
def test_an_offer_is_still_seen(said, offered):
    assert discounts.could_offer(said, date(2026, 12, 15)) is offered


def test_month_ends_bills_leave_out_what_it_never_shows_and_no_one_else_gets_those(store, settings, monkeypatch):
    """Whichever comes first, Month-end's bill has no note and no discount, and the page's has both."""
    email = _bill(store, settings, "TCC-1", "1,000.00", due="December 23, 2026\n2% discount if paid within 10 days\nTotal Due: $1,250.00")
    invoice = bills.of_email(store, settings, email, TODAY)[0]
    day = date(2026, 12, 16)

    def its(**more):
        return bills._bill(email, invoice, day, TODAY, settings, **more)

    bills._ONE_BILL.clear()
    bare, whole = its(bare=True), its()
    assert whole["discount"] and "note" in whole
    assert bare == its(bare=True) == {name: value for name, value in whole.items() if name not in ("note", "discount")}
    bills._ONE_BILL.clear()
    assert its() == whole
    monkeypatch.setattr(bills, "_work_out_bill", None)  # the whole one is here: nothing is worked out for the bare one
    assert its(bare=True) == bare


def test_a_statement_that_lists_every_bill_works_out_no_page_of_its_own(store, settings, monkeypatch):
    """What isn't on a statement is asked of the vendor's own bills alone: another sender's earlier copy, which the whole
    page counts instead, doesn't take theirs off."""
    monkeypatch.setattr(statements, "board_day", lambda *_args: TODAY)
    asked = []
    real = bills.board
    monkeypatch.setattr(bills, "board", lambda *args, **more: asked.append("only" in more) or real(*args, **more))
    _bill(store, settings, "TCC-20500", "5,315.00", days=6)
    stmt = _mail(store, settings, "stmt", "December statement", "Our statement of account is attached.", sender=CONCRETE, days=1, files=[
        _statement((("TCC-20500", "11/03/2026", "5,315.00"), ("TCC-9998", "11/18/2026", "6,000.00"), ("TCC-9999", "11/26/2026", "4,310.00")))])
    asked.clear()
    assert statements.check(store, settings, stmt, TODAY)["not_on_it"] == [] and True not in asked
    _bill(store, settings, "TCC-20700", "700.00", days=3)
    _bill(store, settings, "TCC-20700", "700.00", days=5, name="first", sender=("Dana Reyes", "dana.reyes@passes.example"))
    whole = {bill["id"]: bill["counted"] for group in real(store, settings, TODAY)["groups"] for bill in group["bills"]}
    assert whole["first"] and not whole["bill-TCC-20700"]
    assert [row["number"] for row in statements.check(store, settings, stmt, TODAY)["not_on_it"]] == ["TCC-20700"] and True in asked


def test_the_same_sum_billed_twice_has_its_receipt_on_the_bill_that_was_paid(store, settings):
    """The emails a sum is found in are looked for once for all the bills of that sum: a new bill whose own email says
    the last one's money came is that last one's receipt, whichever of the two is worked out first, and not its own."""
    rent = ("Lakeside Rentals", "ar@lakeside.example")
    _mail(store, settings, "old", "Invoice LR-7001", "Invoice number: LR-7001\nAmount due: $1,450.00\nDue date: October 9, 2026", sender=rent, days=6)
    _mail(store, settings, "new", "Invoice LR-7002", "We received your payment of $1,450.00 for invoice LR-7001. Here is the next one.\n\nInvoice number: LR-7002\nAmount due: $1,450.00\nDue date: October 2, 2026", sender=rent, days=1)
    for days in (0, 1, 60):  # the one paid comes last; each day is worked out again from the same mail
        notes = {bill["invoice"]: bill["note"] for group in bills.board(store, settings, TODAY + timedelta(days=days))["groups"] for bill in group["bills"]}
        assert "they received $1,450.00" in notes["LR-7001"] and "received" not in notes["LR-7002"], days
