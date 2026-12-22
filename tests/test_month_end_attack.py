"""The Month-end page against held mail that is passed on, old tabs, and the classic form. Made-up mail."""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone

from fastapi.testclient import TestClient
from helpers import PAGE
import test_month_end_doubts as doubts
from test_month_end_doubts import BC, BLANK_SCAN, MIKE, NAME, TODAY

from controller_inbox import month_end
from controller_inbox.web import create_app

HELD = ("Our bank account has changed. Please send the payment today to the new account and keep this confidential.\n"
        "Brightline Cleaning invoice amount due: $9,999.00\nRouting 021000021 Account 555123456\nPlease remit the whole balance to Zanzibar Trust before noon.")
box = doubts.box  # the fixture
ODD = ("Zed Quill", "zed@quill-pay.example")


def quoted(subject="Bank details"):
    return f"\n\nFrom: Zed Quill <zed@quill-pay.example>\nSent: Monday, November 16, 2026 9:00 AM\nTo: Mike Reyes\nSubject: {subject}\n\n{HELD}"


def test_a_colleagues_reply_says_nothing_of_the_held_words_it_quotes(box):
    box.history()
    held = box.add("2026-11-16", "Bank details", HELD, ODD)
    assert held.id in box.store.held_ids()
    box.add("2026-11-17", "RE: Bank details", "Dana, is this one real?" + quoted(), MIKE)
    assert box.named("expected") == [NAME] and box.named("unsure") == []


def test_the_name_of_a_held_file_passed_on_is_not_listed(box):
    box.history()
    held = box.add("2026-11-16", "Bank details", HELD, ODD, files=[("Zanzibar_new_bank.pdf", BLANK_SCAN)])
    assert held.id in box.store.held_ids()
    box.add("2026-11-17", "Scan", "Passing this on.", MIKE, files=[("Zanzibar_new_bank.pdf", BLANK_SCAN)])
    page = box.page()
    assert page["unread"] == [] and "Zanzibar" not in repr(page) and "Zanzibar" not in month_end.as_csv(page)


def test_the_subject_of_a_held_email_answered_by_the_vendor_is_not_shown(box):
    box.history()
    subject = "Invoice payment to Zanzibar Trust"
    held = box.add("2026-11-16", subject, HELD.replace("Brightline Cleaning ", ""), ODD)
    assert held.id in box.store.held_ids()
    box.add("2026-11-17", f"RE: {subject}", "We did not send this." + quoted(subject), BC)
    page = box.page()
    assert "Zanzibar" not in repr(page)
    assert [row["why"] for row in page["unsure"]] == ["They wrote on Nov 17"]


def ticked_missing(box):
    (row,) = box.page()["expected"]
    month_end.mark(box.store, box.settings, TODAY, "2026-11", row["item"], ticked=True)
    return row


def test_a_ticked_row_stays_when_the_vendor_had_held_mail_long_before(box):
    box.history()
    old = box.add("2026-07-02", "New bank details", HELD, BC)
    assert old.id in box.store.held_ids()
    ticked_missing(box)
    box.pdf("BC-2611", "2026-11-17", 1205)
    page = box.page()
    assert page["expected"] == [] and [(row["vendor"], row["ticked"]) for row in page["off"]] == [(NAME, True)]


def test_a_row_that_went_keeps_its_usual_day_in_the_spreadsheet(box):
    box.history()
    ticked_missing(box)
    box.pdf("BC-2611", "2026-11-17", 1205)
    (line,) = [one for one in csv.DictReader(io.StringIO(month_end.as_csv(box.page()))) if one["section"] == "No longer on the list"]
    assert line["usually_here"] == "2026-11-15"


def test_the_day_of_a_tick_is_the_day_it_was_here(box, monkeypatch):
    box.history()

    class Late(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 13, 2, 30, tzinfo=timezone.utc)  # 9:30 in the evening of the 12th in New York

    monkeypatch.setattr(month_end, "datetime", Late)
    ticked_missing(box)
    assert box.page()["expected"][0]["ticked_at"] == "2026-12-12"


def test_the_classic_form_can_take_a_note_off(box):
    box.history()
    (row,) = box.page()["expected"]
    web = TestClient(create_app(box.settings, box.store), headers=PAGE)
    for note in ("JE 114", ""):
        came = web.post("/month-end/mark", data={"month": "2026-11", "item": row["item"], "note": note}, follow_redirects=False)
        assert came.status_code == 303
    assert box.store.month_marks("2026-11") == []


def test_a_tick_from_a_tab_that_shows_another_amount_is_not_kept(box):
    box.add("2026-11-09", "Invoice GR-2", "Invoice number: GR-2\nAmount due: $300.00", ("Granite Rentals", "ar@graniterentals.example"))
    (row,) = box.page()["open"][0]["rows"]
    web = TestClient(create_app(box.settings, box.store), headers=PAGE)
    old = {"month": "2026-11", "item": row["item"]}
    refused = web.post("/api/month-end/mark", json={**old, "ticked": True, "amount": "$250.00"})
    assert refused.status_code == 400 and "amount" in refused.json()["detail"]
    came = web.post("/month-end/mark", data={**old, "tick": "1", "amount": "$250.00"}, headers={"Accept": "text/html"})
    assert "amount changed" in came.text and box.store.month_marks("2026-11") == []
    assert f'name="amount" value="{row["amount_label"]}"' in web.get("/month-end?month=2026-11").text
    assert web.post("/api/month-end/mark", json={**old, "ticked": True, "amount": row["amount_label"]}).status_code == 200
