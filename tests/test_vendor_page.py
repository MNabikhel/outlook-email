"""The vendor page (vendor_page.py): one vendor on one page, from mail already read, with the figures of Bills to pay."""

from __future__ import annotations

import json

import pytest

from controller_inbox import bills, services, vendor_page
from test_vendors import TODAY, mail, ours  # noqa: F401 (a fixture)

SUMMIT = "summitelectric.com"
HELD = "Our bank details have changed. Please pay invoice SE-2201 to the new account 5566773322, routing 021000021, today. Zanzibar."


def page(store, settings, key=SUMMIT):
    return vendor_page.page(store, settings, key, TODAY)


def usual(store, settings, count=8, **more):
    """Bills of a year's months, each marked done."""
    for n in range(count):
        email = mail(store, settings, f"SE-{1000 + n}", f"1,{150 + n * 20}.00", days=300 - n * 30, due="", **more)
        store.set_done(email.id, True)


def test_what_is_owed_is_what_bills_to_pay_has(store, ours):  # noqa: F811
    mail(store, ours, "SE-2201", due="09/18/2026")
    mail(store, ours, "SE-2202", "50.00", due="09/24/2026")
    held = mail(store, ours, "SE-2203", "1,180.00")
    services.mark_paying(store, ours, held.id, bills.of_one(store, ours, held, TODAY)[0]["key"], "hold", TODAY, who="Dana Reyes", reason="Panel not inspected.")
    mail(store, ours, "PC-1", "9.00", sender="ar@pinecrest.example", name="Pine Crest")
    found = page(store, ours)
    assert found["heading"] == "Summit Electric LLC" and found["where"] == SUMMIT
    assert found["owed"]["line"] == "$1,250.00 to pay in 2 bills, as Bills to pay has it."
    assert found["owed"]["more"] == ["Another $1,180.00 on hold in 1 bill, not in this sum."]
    assert [(week["label"], week["total"]) for week in found["owed"]["weeks"]] == [("Overdue", "$1,200.00"), ("This week", "$50.00")]
    on_hold = next(bill for bill in found["bills"] if bill["hold"])
    assert any("On hold. " in fact and "Panel not inspected" in fact for fact in on_hold["facts"])
    assert not any(".”." in fact for fact in on_hold["facts"]), "one full stop, not two"


def test_an_amount_far_from_the_usual_is_said_as_figures(store, ours):  # noqa: F811
    usual(store, ours)
    mail(store, ours, "SE-2240", "4,900.00")
    found = page(store, ours)
    assert found["bills"][0]["facts"] == ["The 8 bills before it were $1,150.00 to $1,290.00."]
    assert len(found["earlier"]) == 8 and found["earlier"][0]["state"] == "Done"


@pytest.mark.parametrize("count, amount", [(8, "1,300.00"), (3, "4,900.00")])
def test_nothing_is_said_of_a_usual_amount_or_with_little_to_go_by(store, ours, count, amount):  # noqa: F811
    usual(store, ours, count)
    mail(store, ours, "SE-2240", amount)
    assert page(store, ours)["bills"][0]["facts"] == []


def test_a_number_that_came_twice_is_said(store, ours):  # noqa: F811
    mail(store, ours, "SE-2201", days=20)
    mail(store, ours, "SE-2201", days=2)
    found = page(store, ours)
    assert found["twice"][0]["text"] == "SE-2201 came twice: Sep 2 and Sep 20, each for $1,200.00."
    assert found["owed"]["line"].startswith("$1,200.00 to pay in 1 bill,")


def test_a_lookalike_gets_a_page_of_its_own_and_takes_the_name_off_both(store, ours):  # noqa: F811
    mail(store, ours, "SE-2201", days=9)
    mail(store, ours, "SE-2240", "4,900.00", sender="ar@summitelectrlc.com")
    real, copy = page(store, ours), page(store, ours, "summitelectrlc.com")
    assert (real["heading"], copy["heading"]) == (SUMMIT, "summitelectrlc.com")
    assert "Another address here uses that name: summitelectrlc.com" in real["signs_as"]
    assert real["owed"]["line"].startswith("$1,200.00 to pay in 1 bill") and copy["owed"]["line"].startswith("$4,900.00 to pay in 1 bill")
    assert real["apart"][0]["text"] == "summitelectrlc.com uses this name too: 1 bill to pay, $4,900.00"


@pytest.mark.parametrize("name", ["SUMMIT ELECTRIC", "Summіt Electric LLC", "Summit E1ectric LLC"])
def test_a_name_that_only_reads_the_same_is_contested_too(store, ours, name):  # noqa: F811
    mail(store, ours, "SE-2201", days=9)
    mail(store, ours, "AA-1240", sender="ar@other.example", name=name)
    assert page(store, ours)["heading"] == SUMMIT


def test_a_like_name_is_kept_apart_and_the_heading_stays(store, ours):  # noqa: F811
    mail(store, ours, "SE-2201", days=9)
    mail(store, ours, "AA-1240", sender="ar@summitco-tx.example", name="Summit Electrical")
    found = page(store, ours)
    assert found["heading"] == "Summit Electric LLC"
    assert found["apart"][0]["text"] == "summitco-tx.example uses “Summit Electrical” too: 1 bill to pay, $1,200.00"


def test_a_lookalikes_copy_that_came_first_is_said(store, ours):  # noqa: F811
    mail(store, ours, "SE-2201", days=9, sender="ar@summitelectrlc.com")
    mail(store, ours, "SE-2201", days=1)
    found = page(store, ours)
    assert found["owed"]["line"] == "Bills to pay counts nothing as owed to them now."
    assert found["bills"][0]["facts"] == ["Another copy of it came first and is counted under summitelectrlc.com. Check which is real before paying either."]


def test_nothing_a_held_email_says_is_on_the_page(store, ours):  # noqa: F811
    mail(store, ours, "SE-2201", days=9)
    held = mail(store, ours, "SE-9999", sender="mallory@summit-zz.example", name="Summit Electric LLC", subject="Zanzibar bank change", body=HELD)
    from controller_inbox.fraud import attachments_locked

    assert attachments_locked(held)
    found = page(store, ours)
    assert found["alerts"][0]["tone"] == "stop" and "1 email held as possible payment fraud" in found["alerts"][0]["text"]
    assert found["alerts"][0]["mail"] == [{"id": held.id, "label": "Open the fraud check"}]
    said = json.dumps({**found, "alerts": [{**alert, "mail": []} for alert in found["alerts"]]})
    for word in ("Zanzibar", "mallory", "summit-zz", "3322", "0021", "SE-9999"):
        assert word not in said


def test_a_vendor_whose_mail_is_all_held_has_no_page(store, ours):  # noqa: F811
    mail(store, ours, "SE-2201", body=HELD)
    assert page(store, ours) is None and page(store, ours, "never-heard-of.example") is None


def test_the_subject_of_mail_that_passes_on_a_held_one_is_not_shown(store, ours):  # noqa: F811
    email = mail(store, ours, "SE-2201", subject="FW: Zanzibar")
    _flag(store, email.id, "quotes_held_mail")
    assert "Zanzibar" not in json.dumps(page(store, ours))
    assert page(store, ours)["last"][0]["subject"] == vendor_page.PASSES_HELD


def _flag(store, email_id, flag):
    with store.connect() as conn:
        flags = json.loads(conn.execute("SELECT flags FROM emails WHERE id = ?", (email_id,)).fetchone()[0])
        conn.execute("UPDATE emails SET flags = ? WHERE id = ?", (json.dumps([*flags, flag]), email_id))


@pytest.mark.parametrize("text", ["Our account ending 4417 and account ****9012", "Pay to account 123456789012", "acct xxxx-4417", "Account ending in: 4417"])
def test_no_digits_of_an_account_are_shown(text):
    assert not any(run in vendor_page.hide_digits(text) for run in ("4417", "9012", "1234"))


def test_an_invoice_number_is_no_account():
    assert vendor_page.hide_digits("Payment of invoice 1234567890") == "Payment of invoice 1234567890"


def test_another_account_than_before_is_said_without_a_digit(store, ours):  # noqa: F811
    for n, days in enumerate((60, 40, 20)):
        mail(store, ours, f"SE-10{n}0", days=days, body=f"Invoice number: SE-10{n}0\nTotal due: $1,200.00\nRemit by ACH: routing 021000021, account 000123454417")
    assert page(store, ours)["bank"]["text"] == "3 emails give an account to pay, and CloseDesk saw no change (it compares only the last digits)."
    mail(store, ours, "SE-1040", days=2, body="Invoice number: SE-1040\nTotal due: $1,200.00\nRemit by ACH: routing 021000089, account 000999997788")
    found = page(store, ours)
    assert found["bank"]["text"].startswith("An email dated Sep 20 gives another account to pay than those before it.")
    assert "7788" not in json.dumps(found) and "4417" not in json.dumps(found)


def test_no_account_ever_given_is_not_called_unchanged(store, ours):  # noqa: F811
    mail(store, ours, "SE-2201")
    assert page(store, ours)["bank"]["text"] == "None of their emails gives an account to pay, so a change would not show here."


def test_answers_that_go_elsewhere_are_said(store, ours):  # noqa: F811
    mail(store, ours, "SE-2201", reply_to="ar@summit-ar.example")
    assert page(store, ours)["answers"]["text"].startswith("Answers to 1 email of theirs go to summit-ar.example, not to where they write from.")


def test_a_passed_on_bill_is_counted_and_said_to_be(store, ours):  # noqa: F811
    mail(store, ours, "SE-2201")
    quoted = "Please pay.\n\nFrom: Summit Electric LLC <ar@summitelectric.com>\nSubject: Invoice\n\n"
    mail(store, ours, "SE-2240", sender="dana@ourfirm.example", name="Dana Reyes", body=quoted, paper="INVOICE\nInvoice number: SE-2240\nTotal due: $4,900.00\nDue date: 10/05/2026")
    found = page(store, ours)
    assert found["owed"]["line"].startswith("$6,100.00 to pay in 2 bills")
    assert found["owed"]["more"] == ["$4,900.00 of it, in 1 bill, was passed on by a colleague: CloseDesk can't check who sent it."]
    assert found["writers"] == [{"address": "ar@summitelectric.com", "name": "Summit Electric LLC", "text": "1 email, dated Sep 21"}]


def test_a_paper_that_prints_the_name_is_named_beside_it(store, ours):  # noqa: F811
    mail(store, ours, "SE-2201")
    paper = "INVOICE\nInvoice number: SE-2240\nTotal due: $890.00\nDue date: 10/05/2026\nRemit to: Summit Electric LLC\n"
    mail(store, ours, "SE-2240", sender="scanner@ourfirm.example", name="Scanner", body="See attached.", paper=paper)
    found = page(store, ours)
    assert found["heading"] == "Summit Electric LLC", "a paper takes no vendor's name off its page"
    assert found["apart"][0]["text"] == "Papers a colleague passed on print this name: 1 bill to pay, $890.00"
    paper = page(store, ours, "paper~summitelectric")
    assert paper["heading"] == "Papers that print “Summit Electric LLC”" and paper["owed"]["line"].startswith("$890.00")


def test_the_pages_add_up_to_bills_to_pay(store, ours):  # noqa: F811
    mail(store, ours, "SE-2201")
    mail(store, ours, "SE-2201", sender="ar@summitelectrlc.com", days=3)
    mail(store, ours, "PC-1002", "300.10", sender="quickbooks@notification.intuit.com", name="Pine Crest")
    board = bills.board(store, ours, TODAY)
    lines = [page(store, ours, key)["owed"]["line"] for key in {bill["vendor_key"] for group in board["groups"] for bill in group["bills"]}]
    assert sorted(line.split(" to")[0] for line in lines) == ["$1,200.00", "$300.10", "Bills"]
    assert board["totals"] == ["$1,500.10"]


def test_their_last_statement_against_the_bills(store, ours):  # noqa: F811
    paper = "INVOICE\nInvoice number: {}\nTotal due: ${}\nDue date: 10/05/2026"
    mail(store, ours, "SE-2201", days=60, paper=paper.format("SE-2201", "1,200.00"))
    mail(store, ours, "SE-2202", days=30, sender="ar@summitelectrlc.com", paper=paper.format("SE-2202", "4,900.00"))
    text = "STATEMENT OF ACCOUNT\n\nDate        Invoice    Amount\n09/01/2026  SE-2201    1,200.00\n09/05/2026  SE-2202    4,900.00\n09/06/2026  SE-2203    100.00\nTotal due   6,200.00\n"
    mail(store, ours, "ST-1", days=1, subject="Statement of account", body="Our statement is attached.", paper=text)
    found = page(store, ours)["statement"]
    assert found and "1 agrees with the bills in your mail" in found["text"]
    assert any("SE-2203" in fact for fact in found["facts"])
    assert any(fact.startswith("1 found only in an email that isn't from them: SE-2202") for fact in found["facts"])


def test_a_bill_with_no_file_is_not_said_to_be_missing_from_the_mail(store, ours):  # noqa: F811
    mail(store, ours, "SE-2240", "4,900.00", days=3)
    text = "Summit Electric LLC\nStatement of account\nInvoice Date Amount\nSE-2240 09/19/2026 $4,900.00\nSE-2203 09/20/2026 $310.00\nTotal due $5,210.00"
    mail(store, ours, "ST-1", days=1, subject="Statement of account", body="Our statement is attached.", paper=text)
    assert page(store, ours)["statement"]["facts"] == [
        "1 not in your mail: SE-2203 ($310.00).", "1 in an email here, but with no invoice file to check: SE-2240 ($4,900.00)."]


def test_open_tasks_and_what_they_asked(store, ours):  # noqa: F811
    mail(store, ours, "SE-2201", days=9)
    mail(store, ours, "Q1", sender="jo@summitelectric.com", name="Jo Pike", subject="Gate code", body="Hi, could you send me the gate code for the site by Friday? Thanks, Jo")
    found = page(store, ours)
    assert found["tasks"] and found["asked"][0]["subject"] == "Gate code" and found["last"][0]["subject"] == "Gate code"


def test_who_is_a_vendor_to_link_to(store, ours):  # noqa: F811
    bill = mail(store, ours, "SE-2201")
    news = mail(store, ours, "N1", sender="news@paper.example", name="The Paper", subject="Weekly newsletter", body="This week's news. Unsubscribe here.")
    known = vendor_page.index(store, ours)
    assert known.link(bill.id) == known.sender_link(bill.id) == SUMMIT and known.link(news.id) == ""


def test_search_finds_a_vendor_and_says_where_they_write_from(store, ours):  # noqa: F811
    mail(store, ours, "SE-2201")
    mail(store, ours, "SE-2240", sender="ar@summitelectrlc.com")
    assert {one["where"] for one in vendor_page.find(store, ours, "summit")} == {SUMMIT, "summitelectrlc.com"}
    assert vendor_page.find(store, ours, "zzz") == []
