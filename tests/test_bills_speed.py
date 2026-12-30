"""What Bills to pay keeps from one page to the next: read once while the mail stays as it is, and never old. Work is counted
rather than timed, since test computers can stall (all mail made up)."""

from __future__ import annotations

import random
import re
from datetime import date

import pytest
from test_pay_word import CONCRETE, MARCUS, TODAY, _bill, _mail
from test_statements import _statement

from controller_inbox import bills, discounts, extract, invoices, on_hold, services, statements
from controller_inbox.models import DocumentType
from controller_inbox.pipeline import ingest_demo


def _forget():
    bills._BOARDS.clear()
    bills._SHARED.clear()
    bills._NEAR.clear()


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
    for name in ("mail_from_domain", "bill_invoices", "named_invoices", "credit_memo_ids", "different_bills"):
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
