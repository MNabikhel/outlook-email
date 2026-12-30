"""The Month-end page (month_end.py): what it lists for a month, its ticks and notes, both views and the spreadsheet."""

from __future__ import annotations

import csv
import html
import io
import re
import threading
import time
from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient

from controller_inbox import month_end, monthly_bills, services
from controller_inbox.demo import make_pdf
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.web import create_app
from helpers import PAGE

ME = "dana.reed@horizongoods.example"
NOV, DEC = date(2026, 11, 1), date(2026, 12, 1)
TODAY = date(2026, 12, 7)


@pytest.fixture
def box(store, settings):
    settings.mailbox = ME
    settings.timezone = "America/New_York"

    def add(name, day, subject, body, sender=("Pat Lee", "pat.lee@otherco.example"), *, pdf=None, talk=None):
        files = [RawAttachment(id=f"a-{name}", filename=pdf[0], content_type="application/pdf", size_bytes=9, content=make_pdf([pdf[1]]) if isinstance(pdf[1], list) else pdf[1])] if pdf else []
        when = datetime.fromisoformat(f"{day}T15:00:00+00:00")
        raw = RawMessage(id=name, subject=subject, sender_name=sender[0], sender_email=sender[1], received_at=when, body_text=body, body_preview="", has_attachments=bool(files), attachments=files,
                         internet_message_id=f"<{name}@x>", conversation_id=talk or f"c-{name}", threading={"to": [ME]})
        return process_message(raw, store, settings, now=datetime(2026, 12, 7, 20, tzinfo=timezone.utc))

    return add


VENDORS = {"BC": "Brightline Cleaning", "LT": "Lakeside Telecom", "GR": "Granite Rentals"}


def bill(box, who, day, amount, *, number=None, more="", due="December 28, 2026", name=None, sender=None):
    vendor = VENDORS[who]
    number = number or f"{who}-{day[2:4]}{day[5:7]}"
    lines = [f"Invoice number: {number}", f"Invoice date: {day}", *([more] if more else []), *([f"Amount due: {amount}"] if amount else []), *([f"Due date: {due}"] if due else [])]
    return box(name or f"{who.lower()}-{day}", day, f"Invoice {number}", "\n".join(lines), sender or (vendor, f"ar@{vendor.replace(' ', '').lower()}.example"))


def every_day(box, first=(8, 1), last=(12, 7)):
    """Some mail every few days, so that a gap in the mail explains nothing."""
    day = date(2026, *first)
    while day <= date(2026, *last):
        box(f"chat-{day}", str(day), "Lunch on Friday", "Notes from today. Nothing needed.")
        day = date.fromordinal(day.toordinal() + 5)


@pytest.fixture
def filled(box, store):
    every_day(box)
    for day, amount in (("2026-08-14", "$1,210.00"), ("2026-09-15", "$1,198.00"), ("2026-10-15", "$1,240.00")):
        bill(box, "BC", day, amount)
    for month in ("08", "09", "10", "11"):
        bill(box, "LT", f"2026-{month}-08", "$88.50")
    return store


def page(store, settings, month=NOV, today=TODAY):
    return month_end.board(store, settings, today, month)


def names(rows):
    return [row["vendor"] for row in rows]


def section(found, key):
    return next(one for one in found["sections"] if one["key"] == key)


def groups(found):
    return {group["key"]: names(group["rows"]) for group in found["open"]}


def client(store, settings):
    return TestClient(create_app(settings, store), headers=PAGE)


# Which month ---------------------------------------------------------------------------------------------------


def test_the_month_it_opens_on():
    assert month_end.opens_on(date(2026, 12, 7)) == NOV
    assert month_end.opens_on(date(2026, 12, 20)) == NOV
    assert month_end.opens_on(date(2026, 12, 21)) == DEC
    assert month_end.opens_on(date(2027, 1, 4)) == DEC
    assert month_end.month_of("2026-10", TODAY) == date(2026, 10, 1)
    for wrong in ("", None, "2026-13", "abc", "2026-1", "9999-99"):
        assert month_end.month_of(wrong, TODAY) is None
    assert month_end.month_of("2027-05", TODAY) == DEC  # none to come


def test_with_mail_only_of_this_month_it_opens_on_this_month(box, store, settings):
    box("one", "2026-12-02", "Hello", "Notes.")
    assert month_end.board(store, settings, TODAY)["month"] == "2026-12"


def test_an_empty_mailbox(store, settings):
    found = page(store, settings)
    assert found["empty"] and not month_end.rows_of(found)


# Expected but not here -------------------------------------------------------------------------------------------


def test_the_vendor_who_billed_every_month_and_not_this_one(filled, settings):
    found = page(filled, settings)
    (row,) = found["expected"]
    assert row["vendor"] == "Brightline Cleaning"
    assert [(one["label"], one["email_id"]) for one in row["earlier"]] == [("$1,210.00", "bc-2026-08-14"), ("$1,198.00", "bc-2026-09-15"), ("$1,240.00", "bc-2026-10-15")]
    assert row["amount"] is None  # no amount is worked out


def test_it_is_here_marked_done_too(filled, box, settings):
    bill(box, "BC", "2026-11-17", "$1,205.00")
    services.mark_done(filled, "bc-2026-11-17", True)
    assert page(filled, settings)["expected"] == []


def test_a_forwarded_one_is_here(filled, box, settings):
    box("fw", "2026-11-18", "FW: Invoice BC-2611", "Please pay.\n\nFrom: Brightline Cleaning <ar@brightlinecleaning.example>\nSent: Tuesday, November 17, 2026 9:00 AM\nTo: Mike Reyes\nSubject: Invoice BC-2611\n\nInvoice number: BC-2611\nAmount due: $1,205.00\nDue date: December 28, 2026", ("Mike Reyes", "mike.reyes@horizongoods.example"))
    assert page(filled, settings)["expected"] == []


def test_too_little_mail_is_said(box, store, settings):
    every_day(box, first=(10, 3))
    bill(box, "BC", "2026-10-15", "$1,240.00")
    found = page(store, settings)
    assert found["expected"] == [] and "three months of mail before November" in found["too_little"] and "Oct 3" in found["too_little"]


def test_mail_that_stops_is_said(box, store, settings):
    every_day(box, last=(11, 12))
    for day in ("2026-08-14", "2026-09-15", "2026-10-15"):
        bill(box, "BC", day, "$1,210.00")
    found = page(store, settings)
    assert found["expected"] == [] and names(found["waiting"]) == ["Brightline Cleaning"] and found["stops"].startswith("The mail here ends Nov 9")


# Came later --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("more", "why"), [
    ("Service period: 11/01/2026 - 11/30/2026", "It says \u201cService period: 11/01/2026 - 11/30/2026\u201d"),
    ("Billing period: 11/15/2026 - 12/14/2026", "Partly November. It says"),
])
def test_a_later_bill_for_the_month_in_its_own_words(filled, box, settings, more, why):
    bill(box, "GR", "2026-12-03", "$700.00", more=more)
    (row,) = page(filled, settings)["late"]
    assert row["vendor"] == "Granite Rentals" and row["amount_label"] == "$700.00" and row["why"].startswith(why)
    assert names(page(filled, settings, DEC)["late"]) == []


def test_a_later_bill_for_another_time_is_not_listed(filled, box, settings):
    bill(box, "GR", "2026-12-03", "$700.00", more="Service period: 12/01/2026 - 12/31/2026")
    bill(box, "GR", "2026-12-04", "$700.00", number="GR-9")
    assert page(filled, settings)["late"] == []


def test_a_later_bill_dated_in_the_month_says_so(filled, box, settings):
    box("gr", "2026-12-02", "Invoice GR-77", "Invoice number: GR-77\nInvoice date: November 30, 2026\nAmount due: $410.00\nDue date: December 28, 2026", ("Granite Rentals", "ar@graniterentals.example"))
    (row,) = page(filled, settings)["late"]
    assert row["why"].startswith("Dated Nov 30")


def test_a_later_bill_is_not_said_to_leave_out_its_time_when_no_words_on_it_were_found(filled, box, settings):
    """The bill may say so in words CloseDesk doesn't know: only its date is a fact."""
    box("gr", "2026-12-02", "Invoice GR-77", "Invoice number: GR-77\nInvoice date: November 30, 2026\nWork through the last day of the month\nAmount due: $410.00\nDue date: December 28, 2026", ("Granite Rentals", "ar@graniterentals.example"))
    found = page(filled, settings)
    assert found["late"][0]["why"] == "Dated Nov 30"
    (section,) = [one for one in month_end.view(found)["sections"] if one["key"] == "late"]
    assert section["about"] == "Bills that came after November ended and say they are for it or are dated in it, paid or not."


@pytest.fixture
def rent(box, store):
    """Granite Rentals bills on the 27th; its November bill isn't here."""
    every_day(box)
    for month in ("08", "09", "10"):
        bill(box, "GR", f"2026-{month}-27", "$5,570.00")
    return store


def test_none_is_not_said_to_be_missing_while_one_has_not_come(rent, box, settings):
    said = lambda month, today: month_end.view(page(rent, settings, month, today))["sections"][0]["empty"]  # noqa: E731
    assert said(NOV, date(2026, 12, 2)) == "1 monthly bill isn't in your mail yet and isn't a week late: see Not due yet."
    for month in ("08", "09", "10"):
        bill(box, "BC", f"2026-{month}-28", "$1,210.00")
    assert said(NOV, date(2026, 12, 2)) == "2 monthly bills aren't in your mail yet and aren't a week late: see Not due yet."
    # The mail here ends Dec 4: weeks later nothing says that they aren't late, only that no mail was read since.
    for today in (TODAY, date(2026, 12, 20)):
        assert said(NOV, today) == "2 monthly bills aren't in your mail yet: see Not due yet. The mail here ends Dec 4. Read new mail to see whether they came."
    box("last", "2026-12-07", "Lunch", "Notes from today. Nothing needed.")
    assert names(page(rent, settings, NOV, TODAY)["expected"]) == ["Granite Rentals", "Brightline Cleaning"]  # the week's rule stays
    assert said(NOV, date(2026, 11, 28)) == "No monthly vendor is missing."  # the month isn't over


def test_both_views_say_that_a_bill_has_not_come(rent, settings, monkeypatch):
    monkeypatch.setattr(services, "local_today", lambda *_args, **_more: date(2026, 12, 2))
    client = TestClient(create_app(settings, rent))
    words = "1 monthly bill isn't in your mail yet and isn't a week late: see Not due yet."
    assert words in html.unescape(client.get("/month-end?month=2026-11").text)
    assert client.get("/api/month-end?month=2026-11", headers=PAGE).json()["sections"][0]["empty"] == words


# Still open --------------------------------------------------------------------------------------------------------


def test_what_is_still_open(filled, box, settings):
    bill(box, "GR", "2026-11-09", None, number="GR-1")
    bill(box, "GR", "2026-11-10", "$300.00", number="GR-2", due="")
    bill(box, "GR", "2026-11-11", "$400.00", number="GR-3")
    bill(box, "GR", "2026-10-11", "$500.00", number="GR-4")
    for number in ("GR-3", "GR-4"):
        box(f"hold-{number}", "2026-11-20", number, f"Dana,\n\nPlease hold payment on {number} until they fix the delivery.\n\nMike", ("Mike Reyes", "mike.reyes@horizongoods.example"))
    box("ask", "2026-11-21", "Job cost report", "Hi Dana,\n\nCan you send me the job cost report for last week?\n\nThanks,\nPat", ("Pat Lee", "pat.lee@horizongoods.example"))
    found = groups(page(filled, settings))
    assert found["hold"] == ["Granite Rentals"] and found["before"] == ["Granite Rentals"]
    assert found["no_amount"] == ["Granite Rentals"] and found["no_due"] == ["Granite Rentals"]
    assert found["questions"] == ["Pat Lee"]
    services.mark_done(filled, "ask", True)
    services.mark_done(filled, "gr-2026-11-10", True)
    found = groups(page(filled, settings))
    assert "questions" not in found and "no_due" not in found


def test_bills_that_only_wait_to_be_paid_are_said_to_be_in_bills_to_pay(filled, box, settings):
    found = month_end.view(page(filled, settings))
    still = section(found, "open")
    assert not still["count"] and still["to_pay"] == "1 bill that came in November only waits to be paid, and is not listed here."
    assert still["empty"] == "Nothing else from November is still open."
    bill(box, "GR", "2026-11-09", "$300.00", number="GR-1")
    bill(box, "GR", "2026-11-10", None, number="GR-2")  # listed: no amount
    assert section(month_end.view(page(filled, settings)), "open")["to_pay"] == "2 bills that came in November only wait to be paid, and are not listed here."
    web = client(filled, settings)
    assert re.search(r'only wait to be paid, and are not listed here\. <a href="/bills">Bills to pay</a>', web.get("/month-end?month=2026-11").text)
    assert web.get("/api/month-end?month=2026-11").json()["sections"][2]["to_pay"].startswith("2 bills")
    for email_id in ("lt-2026-11-08", "gr-2026-11-09"):
        services.mark_done(filled, email_id, True)
    still = section(month_end.view(page(filled, settings)), "open")
    assert not still["to_pay"] and "Bills to pay" not in web.get("/month-end?month=2026-11").text.split('id="month-open"')[1]


def test_an_expense_report_to_approve_is_an_approval_asked_for(filled, box, settings):
    box("exp", "2026-11-21", "Please approve the expense report", "Please review and approve my expense report of $318.40 by December 24, 2026.", ("Morgan Cole", "morgan.cole@horizongoods.example"))
    assert groups(page(filled, settings))["approvals"] == ["Morgan Cole"]
    services.mark_done(filled, "exp", True)
    assert "approvals" not in groups(page(filled, settings))


# Held mail -----------------------------------------------------------------------------------------------------------


def test_held_mail_is_only_counted(filled, box, settings):
    email = box("bad", "2026-12-03", "Invoice GR-5 new bank details",
                "Our bank account has changed. Please send the payment today to the new account and keep this confidential.\nInvoice number: GR-5\nService period: 11/01/2026 - 11/30/2026\nAmount due: $9,999.00\nRouting 021000021 Account 555123456",
                ("Granite Rentals", "ar@graniterenta1s.example"))
    assert email.id in filled.held_ids()
    found = page(filled, settings)
    assert found["held"] == 1 and "9,999" not in repr(found) and "bad" not in [row["email_id"] for _s, row in month_end.rows_of(found)]
    assert "9,999" not in month_end.as_csv(found)


# Ticks and notes ---------------------------------------------------------------------------------------------------


def test_a_tick_and_a_note_stay_for_their_month(filled, settings):
    (row,) = page(filled, settings)["expected"]
    month_end.mark(filled, settings, TODAY, "2026-11", row["item"], ticked=True)
    month_end.mark(filled, settings, TODAY, "2026-11", row["item"], note="  accrued in JE 114 ")
    found = page(filled, settings)
    (row,) = found["expected"]
    assert row["ticked"] and row["note"] == "accrued in JE 114" and found["ticked"] == 1
    month_end.mark(filled, settings, TODAY, "2026-11", row["item"], ticked=False)
    (row,) = page(filled, settings)["expected"]
    assert not row["ticked"] and row["note"] == "accrued in JE 114"
    month_end.mark(filled, settings, TODAY, "2026-11", row["item"], note="")
    assert filled.month_marks("2026-11") == []


def test_a_row_that_goes_away_stays_below_and_says_what_came(filled, box, settings):
    (row,) = page(filled, settings)["expected"]
    month_end.mark(filled, settings, TODAY, "2026-11", row["item"], ticked=True)
    bill(box, "BC", "2026-12-06", "$1,214.00", number="BC-2611", more="Service period: 11/01/2026 - 11/30/2026")
    found = page(filled, settings)
    assert found["expected"] == []
    (row,) = found["off"]
    assert row["vendor"] == "Brightline Cleaning" and row["ticked"] and row["changed"] == "Came Dec 6: $1,214.00"
    month_end.mark(filled, settings, TODAY, "2026-11", row["item"], ticked=False)
    assert page(filled, settings)["off"] == []


def test_a_row_with_another_amount_now_has_no_tick(filled, box, settings, monkeypatch):
    bill(box, "GR", "2026-11-10", "$300.00", number="GR-2", due="")
    (row,) = page(filled, settings)["open"][0]["rows"]
    month_end.mark(filled, settings, TODAY, "2026-11", row["item"], ticked=True, note="asked them")
    said = filled.month_marks("2026-11")[0]
    filled.set_month_mark("2026-11", said["kind"], said["email_id"], said["bill"], ticked_at=said["ticked_at"], note=said["note"], said={**said["said"], "amount_label": "$250.00"})
    (row,) = page(filled, settings)["open"][0]["rows"]
    assert not row["ticked"] and row["note"] == "asked them" and "$250.00" in row["changed"] and "$300.00" in row["changed"]
    month_end.mark(filled, settings, TODAY, "2026-11", row["item"], note="asked again")
    (row,) = page(filled, settings)["open"][0]["rows"]
    assert row["changed"] and row["note"] == "asked again"
    month_end.mark(filled, settings, TODAY, "2026-11", row["item"], ticked=True)
    (row,) = page(filled, settings)["open"][0]["rows"]
    assert row["ticked"] and not row["changed"]


def test_a_note_can_have_lines_and_is_never_too_long(filled, settings):
    (row,) = page(filled, settings)["expected"]
    month_end.mark(filled, settings, TODAY, "2026-11", row["item"], note="one\ntwo" + "x" * 5000)
    (row,) = page(filled, settings)["expected"]
    assert row["note"].startswith("one\ntwo") and len(row["note"]) == month_end.MOST_NOTE


def test_what_isnt_on_the_page_cant_be_ticked(filled, settings):
    for month, which in (("2026-11", "missing|nothing|x"), ("2026-11", "x"), ("nonsense", "x"), ("2027-09", "x")):
        with pytest.raises(services.Invalid):
            month_end.mark(filled, settings, TODAY, month, which, ticked=True)


def test_a_vendor_ticked_as_missing_is_found_after_its_last_bill_was_read_again(filled, settings):
    """Its row goes by its last bill; any of those it is based on finds the tick."""
    (row,) = page(filled, settings)["expected"]
    month_end.mark(filled, settings, TODAY, "2026-11", row["item"], ticked=True)
    mark = filled.month_marks("2026-11")[0]
    filled.set_month_mark("2026-11", "missing", mark["email_id"], mark["bill"], ticked_at="", note="", said={})
    filled.set_month_mark("2026-11", "missing", "bc-2026-09-15", "another key", ticked_at=mark["ticked_at"], note="", said=mark["said"])
    assert page(filled, settings)["expected"][0]["ticked"]


# The spreadsheet, and the pages ----------------------------------------------------------------------------------


def test_the_spreadsheet(filled, settings):
    (row,) = page(filled, settings)["expected"]
    month_end.mark(filled, settings, TODAY, "2026-11", row["item"], note="=HYPERLINK(1)")
    rows = list(csv.DictReader(io.StringIO(month_end.as_csv(page(filled, settings)))))
    (line,) = [row for row in rows if row["vendor"] == "Brightline Cleaning"]
    assert line["section"] == "Expected but not here" and line["amount"] == "" and "$1,240.00" in line["earlier_bills"] and "2026-10-15" in line["earlier_bills"]
    assert not line["note"].startswith("=")


def test_the_page_is_worked_out_once_until_something_changes(filled, box, settings, monkeypatch):
    times, work = [], month_end._worked_out
    monkeypatch.setattr(month_end, "_worked_out", lambda *args: times.append(1) or work(*args))
    (row,) = page(filled, settings)["expected"]
    month_end.mark(filled, settings, TODAY, "2026-11", row["item"], ticked=True)
    page(filled, settings)
    assert len(times) == 1
    bill(box, "BC", "2026-11-17", "$1,205.00")
    assert page(filled, settings)["expected"] == [] and len(times) == 2


def test_the_api(filled, settings, monkeypatch):
    web = client(filled, settings)
    found = web.get("/api/month-end?month=2026-11").json()
    (row,) = section(found, "expected")["rows"]
    assert row["said"] == "Brightline Cleaning, not here" and row["earlier_said"] == "Last three" and row["facts"].startswith("usually here around Nov 1")
    said = web.post("/api/month-end/mark", json={"month": "2026-11", "item": row["item"], "ticked": True, "note": "JE 114"}).json()
    assert said["ok"] and said["ticked"] and said["note"] == "JE 114" and said["done"] == 1
    assert web.get("/api/month-end?month=2026-11").json()["sections"][0]["rows"][0]["note"] == "JE 114"
    assert web.post("/api/month-end/mark", json={"month": "2026-11", "item": "missing|x|y", "ticked": True}).status_code == 400
    assert web.post("/api/month-end/mark", json={"month": "2026-11"}).status_code == 400


def test_the_classic_page(filled, settings):
    web = client(filled, settings)
    text = web.get("/month-end?month=2026-11").text
    assert "Month-end: November 2026" in text and "Brightline Cleaning" in text and 'href="/inbox/bc-2026-10-15"' in text
    item = page(filled, settings)["expected"][0]["item"]
    came = web.post("/month-end/mark", data={"month": "2026-11", "item": item, "tick": "1"}, follow_redirects=False)
    assert came.status_code == 303 and "month=2026-11" in came.headers["location"]
    web.post("/month-end/mark", data={"month": "2026-11", "item": item, "note": "JE 114"})
    text = web.get("/month-end?month=2026-11").text
    assert "Untick" in text and "JE 114" in text
    gone = web.post("/month-end/mark", data={"month": "2026-11", "item": "missing|x|y", "tick": "1"}, headers={"Accept": "text/html"}, follow_redirects=True)
    assert gone.status_code == 200 and "Nothing was saved" in gone.text
    download = web.get("/month-end.csv?month=2026-11")
    assert download.text.startswith("\ufeff") and "closedesk-month-end-2026-11.csv" in download.headers["content-disposition"]


def test_both_views_open_with_no_mail(store, settings):
    web = client(store, settings)
    assert "No mail read yet" in web.get("/month-end").text
    assert web.get("/api/month-end").json()["empty"]
    assert web.get("/month-end.csv").status_code == 200


def test_the_constants_go_together():
    assert month_end.LATER > monthly_bills.STILL_THIS


def test_a_tick_and_a_note_saved_at_once_both_stay(filled, settings, monkeypatch):
    (row,) = page(filled, settings)["expected"]
    write = filled.set_month_mark

    def slow(*args, **more):
        time.sleep(0.3)  # long enough for the other to read what was there before
        write(*args, **more)

    monkeypatch.setattr(filled, "set_month_mark", slow)
    both = [threading.Thread(target=month_end.mark, args=(filled, settings, TODAY, "2026-11", row["item"]), kwargs=change) for change in ({"ticked": True}, {"note": "in JE 114"})]
    for one in both:
        one.start()
    for one in both:
        one.join()
    (row,) = page(filled, settings)["expected"]
    assert row["ticked"] and row["note"] == "in JE 114"


def test_emptying_the_mail_empties_the_ticks(filled, settings):
    (row,) = page(filled, settings)["expected"]
    month_end.mark(filled, settings, TODAY, "2026-11", row["item"], ticked=True)
    filled.clear_mail()
    assert filled.month_marks("2026-11") == []


def test_a_tick_is_not_given_to_another_vendors_row(filled, settings):
    (row,) = page(filled, settings)["expected"]
    month_end.mark(filled, settings, TODAY, "2026-11", row["item"], ticked=True)
    mark = filled.month_marks("2026-11")[0]
    filled.set_month_mark("2026-11", "missing", mark["email_id"], mark["bill"], ticked_at="", note="", said={})
    filled.set_month_mark("2026-11", "missing", mark["email_id"], "another key", ticked_at=mark["ticked_at"], note="", said={**mark["said"], "vendor": "Someone Else", "names": ["someone else"]})
    found = page(filled, settings)
    assert not found["expected"][0]["ticked"] and names(found["off"]) == ["Someone Else"]


def test_a_vendor_left_out_for_held_mail_isnt_kept_below(filled, box, settings):
    (row,) = page(filled, settings)["expected"]
    month_end.mark(filled, settings, TODAY, "2026-11", row["item"], ticked=True)
    email = box("bad", "2026-11-16", "Invoice BC-2611 new bank details",
                "Our bank account has changed. Please send the payment today to the new account and keep this confidential.\nInvoice number: BC-2611\nAmount due: $9,999.00\nRouting 021000021 Account 555123456",
                ("Brightline Cleaning", "ar@brightlinecleaning.example"))
    assert email.id in filled.held_ids()
    found = page(filled, settings)
    assert found["expected"] == [] and found["off"] == []


def test_a_corrected_invoice_takes_the_place_of_the_one_before(filled, box, settings):
    period = "Service period: 11/01/2026 - 11/30/2026"
    bill(box, "GR", "2026-12-02", "$700.00", number="GR-1", more=period)
    bill(box, "GR", "2026-12-05", "$650.00", number="GR-1", more=period + "\nCorrected invoice - replaces the one sent before", name="fix")
    assert [(row["email_id"], row["amount_label"]) for row in page(filled, settings)["late"]] == [("fix", "$650.00")]


def test_a_correction_of_a_bill_that_came_in_the_month_is_listed(filled, box, settings):
    period = "Service period: 11/01/2026 - 11/30/2026"
    bill(box, "GR", "2026-11-28", "$700.00", number="GR-1", more=period)
    bill(box, "GR", "2026-12-04", "$650.00", number="GR-1", more=period + "\nCorrected invoice - replaces the one sent before", name="fix")
    assert [row["email_id"] for row in page(filled, settings)["late"]] == ["fix"]


def test_a_revised_pay_application_is_listed_once(filled, box, settings):
    def pay_app(name, day, completed, due):
        lines = ["APPLICATION AND CERTIFICATE FOR PAYMENT", "Application No: 3", "Period to: 11/30/2026", "1. Original contract sum $100,000.00", "2. Net change by change orders $0.00", "3. Contract sum to date $100,000.00", f"Total completed and stored to date: ${completed}", "Retainage: $0.00",
                 f"Total earned less retainage: ${completed}", "Less previous certificates for payment: $17,000.00", f"Current payment due: ${due}"]
        box(name, day, "Pay app 3", "Attached.", ("Stone Build", "ar@stonebuild.example"), pdf=("Pay App 3.pdf", lines))

    pay_app("first", "2026-12-02", "27,000.00", "10,000.00")
    pay_app("revised", "2026-12-04", "25,000.00", "8,000.00")
    assert [(row["email_id"], row["amount_label"]) for row in page(filled, settings)["late"]] == [("revised", "$8,000.00")]


# Time ----------------------------------------------------------------------------------------------------------------


def test_working_out_the_page_reads_an_email_once_for_all_the_statements(filled, box, settings, monkeypatch):
    """Every start and every sync works the page out. A vendor's mail, and the held mail, was read again for each statement."""
    for day in ("2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27"):
        box(f"statement-{day}", day, f"Statement of account {day}", "Attached is your statement.", ("Brightline Cleaning", "ar@brightlinecleaning.example"),
            pdf=("statement.pdf", ["Brightline Cleaning", "STATEMENT OF ACCOUNT", f"Statement date: {day}", "Invoice    Date        Amount", "BC-9001    11/02/2026  $75.00", "BC-2610    10/15/2026  $1,240.00", "Total due  $1,315.00"]))
    assert len(filled.statement_tasks()) >= 2  # several statements are looked up, or the test says nothing
    asked = []
    real = type(filled).get_emails
    monkeypatch.setattr(type(filled), "get_emails", lambda self, ids, *a, **k: asked.extend(ids := list(ids)) or real(self, ids, *a, **k))
    page(filled, settings)
    assert asked and max(asked.count(one) for one in set(asked)) <= 3


def test_a_part_paid_earlier_bill_is_not_listed_as_come_later(filled, box, settings):
    bill(box, "GR", "2026-12-02", "$1,000.00", number="GR-7", more="Service date: November 30, 2026", name="whole")
    bill(box, "GR", "2026-12-05", "$600.00", number="GR-7", more="Service date: November 30, 2026\nWe received your payment of $400.00.", name="rest")
    assert [(row["email_id"], row["amount_label"]) for row in page(filled, settings)["late"]] == [("rest", "$600.00")]


@pytest.mark.parametrize(
    "zone, came, said",
    [
        ("America/New_York", "2026-12-01T01:55:00", "Mon Nov 30"),  # 8:55pm on the 30th there
        ("Australia/Sydney", "2026-11-30T22:00:00", "Tue Dec 1"),  # 9am on the 1st there
        ("America/New_York", "2026-11-30T17:00:00", "Mon Nov 30"),
    ],
)
def test_the_day_the_mail_goes_up_to_is_the_day_it_came_here(settings, store, zone, came, said):
    settings.timezone = zone
    at = datetime.fromisoformat(came).replace(tzinfo=timezone.utc)
    body = "Please see the note about the office move."
    process_message(RawMessage(id="late", subject="Office move", sender_name="Maya Chen", sender_email="maya@taz.com", received_at=at,
                               body_text=body, body_preview=body, has_attachments=False, source="folder", attachments=[]), store, settings, now=at)
    page = month_end.board(store, settings, date(2026, 12, 1), date(2026, 11, 1))
    assert page["read_to"] == said
    assert said in page["stops"] + page["too_little"] + page["read_to"]


# The order of rows -----------------------------------------------------------------------------------------------------


def _request_list(store, settings, what):
    """An auditor's request list, every line due the same day."""
    from controller_inbox.demo import _xlsx

    data = _xlsx([["Request", "Due date", "Owner"], *[[item, "2026-12-15", "Dana"] for item in what]])
    files = [RawAttachment(id="a-pbc", filename="PBC list.xlsx", content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", size_bytes=len(data), content=data)]
    body = "Please send the items on the PBC list by the dates shown."
    raw = RawMessage(id="pbc", subject="Year end audit requests", sender_name="Pat Lee", sender_email="pat.lee@otherco.example", received_at=datetime(2026, 11, 18, 15, tzinfo=timezone.utc),
                     body_text=body, body_preview=body, has_attachments=True, attachments=files, internet_message_id="<pbc@x>", conversation_id="c-pbc", threading={"to": [ME]})
    process_message(raw, store, settings, now=datetime(2026, 12, 7, 20, tzinfo=timezone.utc))


def test_the_lines_of_a_request_list_stay_in_the_files_order(box, store, settings):
    """A task's id is made up anew each time, and the lines of one list came in another order on every run."""
    what = ["Trial balance", "Bank statements", "Fixed asset register", "Lease schedule", "Payroll reconciliation", "Inventory count", "Board minutes", "Debt agreements"]
    _request_list(store, settings, what)
    for _twice in range(2):
        said = [row["why"].split(" (")[0] for group in page(store, settings)["open"] if group["key"] == "lists" for row in group["rows"]]
        assert said == what


def test_questions_of_one_day_are_listed_as_they_came(box, store, settings):
    asked = ["legal fees", "audit fees", "utilities", "rent", "payroll tax", "insurance", "freight", "software"]
    for n, what in enumerate(asked):
        box(f"q{9 - n}", "2026-11-19", f"Accrual for {what}", f"Hi Dana,\n\nCan you confirm the accrual for {what}?\n\nPat")
    # Each came a minute after the one before: the order they were read in says nothing.
    with store.transaction() as conn:
        for n in range(len(asked)):
            conn.execute("UPDATE emails SET received_at = ? WHERE id = ?", (f"2026-11-19T15:{n:02d}:00+00:00", f"q{9 - n}"))
    said = [row["email_id"] for group in page(store, settings)["open"] if group["key"] == "questions" for row in group["rows"]]
    assert said == [f"q{9 - n}" for n in range(len(asked))]
