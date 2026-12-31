"""A limit never drops mail, bills, warnings or tasks without a word: it isn't there, or the page says what it left out
and how to see it. The fraud check reads everything. And a page looks as much up for a large mailbox as for a small one."""

from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from controller_inbox import bills, calendar_events, digest, extract, fraud, held_text, invoices, outlook_sync, pipeline, semantic, services, to_pay, today, vision
from controller_inbox import store as store_module
from controller_inbox.models import Changed, RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.web import create_app
from helpers import PAGE
from test_outlook_sync import NOW as OUTLOOK_NOW
from test_outlook_sync import FakeOutlook
from test_semantic import _FakeEmbeddings

WIRE = "Our bank details have changed. Please send all future payments to the new account 4471882093, routing 021000021."


def got(store, settings, now, email_id, subject="Lunch", body="See you at noon.", *, sender="dana@vendor.example", files=(), minutes=0):
    raw = RawMessage(
        id=email_id, subject=subject, sender_name="Dana", sender_email=sender, received_at=now - timedelta(minutes=minutes), body_text=body,
        body_preview="", has_attachments=bool(files), conversation_id=f"c-{email_id}", internet_message_id=f"<{email_id}@x>",
        attachments=[RawAttachment(id=f"{email_id}-{n}", filename=name, content_type=kind, size_bytes=len(data), content=data)
                     for n, (name, kind, data) in enumerate(files)],
    )
    return process_message(raw, store, settings, now=now)


@pytest.fixture
def web(store, settings):
    return TestClient(create_app(settings), headers=PAGE)


# --- The fraud check reads everything -------------------------------------------------------------------------------


@pytest.mark.parametrize("where", ["body", "file"])
def test_a_payment_change_far_down_is_found_and_stays_found(store, settings, as_of_now, where):
    long = "The minutes of the meeting follow, line after line.\n" * 1_600 + WIRE  # past 80,000 characters
    if where == "body":
        got(store, settings, as_of_now, "deep", "Vendor update", long)
    else:
        got(store, settings, as_of_now, "deep", "Vendor update", "See attached.", files=[("notes.txt", "text/plain", long.encode())])
    email = store.get_email("deep")
    level = store.fraud_check("deep")["level"]
    assert level != "none" and {"bank_change", "bank_change_attachment"} & {s["key"] for s in store.fraud_check("deep")["signals"]}
    _, check = fraud.reassess_email(store, settings, email, now=as_of_now)
    assert check.level == level, "checked again from what is kept, it says the same"


def test_an_email_too_long_to_keep_whole_says_so():
    text = pipeline._kept_body("a" * (pipeline.MAX_BODY + 1))
    assert text.startswith("a" * pipeline.MAX_BODY) and "Open it in Outlook to read the rest" in text
    assert pipeline._kept_body("short") == "short"


def test_a_long_run_of_spaces_takes_no_time():
    started = time.monotonic()
    fraud.strip_notices("Hello" + " " * 200_000 + "x\n" + WIRE)
    assert time.monotonic() - started < 5, "it took minutes"


def test_a_text_file_cut_short_says_so():
    text = extract.extract_text_from_bytes("log.txt", "text/plain", b"a line of the log\n" * 40_000)
    assert "stopped reading here" in text[-200:]


# --- The digest to print or to paste ------------------------------------------------------------------------------


def _late(store, settings, now, many):
    for n in range(many):
        got(store, settings, now, f"t{n}", f"Question {n}", f"Could you please send me the lease schedule {n} by September 1, 2026?", sender=f"p{n}@taz.example", minutes=n)


def test_the_file_names_the_overdue_tasks_the_focus_list_left_out(store, settings, as_of_now):
    _late(store, settings, as_of_now, 45)
    made = digest.build_digest(store, as_of=as_of_now.date(), generated_at=as_of_now, save=True)
    overdue = made["overdue_actions"]
    left = [task for task in overdue if task["id"] not in {row.get("action_id") for row in made["focus"]}]
    assert len(left) > digest.LISTED, "more than are listed"
    for text in (made["markdown"], made["html"]):
        assert "Also overdue" in text and left[0]["title"] in text and f"…and {len(left) - digest.LISTED} more in CloseDesk" in text
    old = {key: value for key, value in made.items() if key not in ("overdue_actions", "due_today")}
    assert "Also overdue" not in digest.render_markdown(old), "a digest saved without them still opens"


# --- Bills and the fraud log --------------------------------------------------------------------------------------


def test_every_held_bill_is_named_in_bills_to_pay(store, settings, as_of_now, monkeypatch):
    asked = []
    real = store.list_emails
    monkeypatch.setattr(store, "list_emails", lambda **how: asked.append(how) or real(**how))
    bills.board(store, settings, date(2026, 9, 23))
    held = [how for how in asked if how.get("held")]
    assert held and all(how["limit"] == -1 for how in held)


def test_the_fraud_log_file_has_every_row(store):
    with store.connect() as conn:
        conn.executemany("INSERT INTO fraud_log(at, email_id, event, level, score, sender_email, subject, signals, note) VALUES ('2026-09-02', ?, 'flagged', 'high', 90, '', 'S', '[]', '')",
                         [(f"m{n}",) for n in range(5_050)])
    assert len(fraud.log_csv(store).strip().splitlines()) == 5_051


# --- Outlook --------------------------------------------------------------------------------------------------------


def _connected(store):
    outlook_sync.connect(store, calendar=False)
    return FakeOutlook()


def test_mail_that_came_while_closedesk_was_closed_longer_than_the_look_back_is_copied(store, settings):
    outlook = _connected(store)
    outlook_sync.sync(store, settings, outlook, now=OUTLOOK_NOW)
    back = OUTLOOK_NOW + timedelta(days=outlook_sync.config(store)["days"] + 20)
    # The day after CloseDesk was closed: longer ago than the look-back by the time it is opened.
    outlook.add("away", "Invoice 777", minutes=-24 * 60)
    outlook_sync.sync(store, settings, outlook, now=back)
    assert [email.subject for email in store.list_emails()] == ["Invoice 777"]


def test_a_folder_that_couldnt_be_read_goes_on_from_where_it_was(store, settings):
    outlook = _connected(store)
    outlook.add("first", "Invoice 1", minutes=60)
    outlook_sync.sync(store, settings, outlook, now=OUTLOOK_NOW)
    outlook.add("missed", "Invoice 2", minutes=-24 * 60)
    outlook.broken.add("Inbox")
    outlook_sync.sync(store, settings, outlook, now=OUTLOOK_NOW + timedelta(days=200))
    outlook.broken.clear()
    outlook_sync.sync(store, settings, outlook, now=OUTLOOK_NOW + timedelta(days=400))
    assert {email.subject for email in store.list_emails()} == {"Invoice 1", "Invoice 2"}


def test_disconnecting_forgets_how_far_it_had_read(store, settings):
    outlook = _connected(store)
    outlook_sync.sync(store, settings, outlook, now=OUTLOOK_NOW)
    assert store.get_state(outlook_sync.READ_TO_KEY)
    outlook_sync.disconnect(store)
    assert not store.get_state(outlook_sync.READ_TO_KEY)


# --- A long calendar file -------------------------------------------------------------------------------------------


def _calendar(many):
    start = datetime(2026, 10, 1)
    events = "".join(
        f"BEGIN:VEVENT\r\nUID:d{n}@x\r\nSUMMARY:Filing {n}\r\nDTSTART;VALUE=DATE:{start + timedelta(days=n % 300):%Y%m%d}\r\nEND:VEVENT\r\n" for n in range(many))
    return f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nMETHOD:PUBLISH\r\n{events}END:VCALENDAR\r\n".encode()


def test_a_year_of_filing_dates_is_all_on_the_calendar(store, settings, as_of_now, web):
    got(store, settings, as_of_now, "tax", "Deadlines", "Attached.", files=[("deadlines.ics", "text/calendar", _calendar(260))])
    assert len(store.email_meetings("tax")) == 260
    assert not web.get("/api/mail/tax").json()["attachments"][0].get("left_out")


def test_a_calendar_file_too_long_to_read_whole_says_so_in_both_views(store, settings, as_of_now, web, monkeypatch):
    monkeypatch.setattr(calendar_events, "MAX_EVENTS", 20)
    got(store, settings, as_of_now, "tax", "Deadlines", "Attached.", files=[("deadlines.ics", "text/calendar", _calendar(30))])
    assert len(store.email_meetings("tax")) == 20
    assert "not all of its dates are on the calendar" in web.get("/api/mail/tax").json()["attachments"][0]["left_out"]
    assert "not all of its dates are on the calendar" in web.get("/inbox/tax").text


# --- The whole mailbox, not the newest of it --------------------------------------------------------------------------


def test_search_by_meaning_covers_all_the_mail(store, settings, as_of_now, monkeypatch):
    settings.llm = True
    fake = _FakeEmbeddings()
    monkeypatch.setattr(semantic.httpx, "get", fake.get)
    monkeypatch.setattr(semantic.httpx, "post", fake.post)
    monkeypatch.setattr(semantic, "AT_ONCE", 3)
    for n in range(8):
        got(store, settings, as_of_now, f"m{n}", f"Trip {n}", f"Trip number {n}.", minutes=n)
    steps = []
    assert semantic.index_mail(store, settings, on_progress=lambda *step: steps.append(step[:2])) == 8
    assert {of for _, of in steps} == {8}, "the bar counts all of it"
    assert [at for at, _ in steps] == sorted(at for at, _ in steps)
    covered = semantic.coverage(store, settings, limit=5)
    assert (covered["emails"], covered["emails_done"], covered["waiting"]) == (8, 8, 0)
    got(store, settings, as_of_now, "old", "An old trip", "Lisbon.", minutes=9_000)
    assert semantic.coverage(store, settings, limit=5)["waiting"] == 1, "an old email not indexed is counted"
    assert semantic.index_mail(store, settings) == 1


def test_scans_on_old_mail_are_read_too_and_one_with_nothing_left_isnt_opened_again(store, settings, as_of_now, monkeypatch):
    pdf = b"%PDF-1.4 not a real one"
    for n in range(4):
        got(store, settings, as_of_now, f"s{n}", "Scan", "Attached.", files=[(f"scan{n}.png", "image/png", pdf)], minutes=n)
    opened = []
    monkeypatch.setattr(vision, "available", lambda _s: True)
    monkeypatch.setattr(vision, "reading_model", lambda _s: "reader")
    monkeypatch.setattr(vision, "can_render", lambda: True)
    monkeypatch.setattr(vision, "files_to_read", lambda _store, _settings, email, **_k: opened.append(email.id) or [])
    monkeypatch.setattr(store, "list_emails", lambda **_k: pytest.fail("only the newest mail was looked at"))
    vision.read_waiting(store, settings, minutes=60)
    assert opened == ["s0", "s1", "s2", "s3"]
    vision.read_waiting(store, settings, minutes=60)
    assert len(opened) == 4, "nothing was waiting in them: their files aren't read from the disk every night"
    store.save_page_reading("s2:scan2.png", 1, first="", model_text="", model="reader", seconds=1, comparison="{}", sha256="")
    got(store, settings, as_of_now, "new", "Scan", "Attached.", files=[("new.png", "image/png", pdf + b"2")])
    vision.read_waiting(store, settings, minutes=60)
    assert "new" in opened[4:]


def test_past_conversations_say_how_many_there_are(store, settings, web):
    for n in range(5):
        store.create_chat(f"chat-{n}", f"Question {n}")
        store.add_chat_turn(f"chat-{n}", "user", f"Question {n}")
    found = web.get("/chats", params={"limit": 2}).json()
    assert found["total"] == 5 and len(found["chats"]) == 2


# --- As much looked up for a large mailbox as for a small one ----------------------------------------------------------


def _lookups(store, monkeypatch):
    connect, asked = store.connect, []
    monkeypatch.setattr(store, "connect", lambda: asked.append(1) or connect())
    return asked


def test_today_reads_no_texts_and_looks_up_as_much_for_many_emails_as_for_few(store, settings, as_of_now, monkeypatch):
    asked = _lookups(store, monkeypatch)
    texts = []
    hydrate = store_module._hydrate

    def watched(conn, rows, **how):
        emails = hydrate(conn, rows, **how)
        texts.extend(email.id for email in emails if email.body_text)
        return emails

    monkeypatch.setattr(store_module, "_hydrate", watched)
    counted = []
    for upto in (8, 60):
        for n in range(upto):
            if not store.get_email(f"t{n}"):
                got(store, settings, as_of_now, f"t{n}", f"Question {n}", f"Could you please send me the lease schedule {n} by September 1, 2026?", sender=f"p{n}@taz.example", minutes=n)
        asked.clear()
        texts.clear()
        payload = services.digest_now(store, settings, as_of_now.date(), whole=True)
        assert payload["kpis"]["open_actions"] >= upto and texts == []
        counted.append(len(asked))
    assert counted[0] == counted[1]


def test_classic_today_draws_the_first_of_a_long_list_and_says_how_to_see_all(store, settings, as_of_now, web, monkeypatch):
    monkeypatch.setattr(today, "FOCUS_SHOWN", 10)
    _late(store, settings, as_of_now, 25)
    page = web.get("/").text
    assert page.count('class="focus-item') == 10 and "The first 10 of 25." in page and 'href="/?all=1#focus-rest"' in page
    whole = web.get("/", params={"all": 1}).text
    assert whole.count('class="focus-item') == 25 and "The first 10 of" not in whole
    assert len(web.get("/api/focus").json()["focus"]) == 25


def test_a_brief_email_has_what_the_lists_show(store, settings, as_of_now):
    got(store, settings, as_of_now, "b", "Invoice INV-9", "Invoice INV-9: amount due $120.00 by September 30, 2026.", files=[("a.txt", "text/plain", b"Hello")])
    for action in store.get_email("b").actions:
        store.set_action_status(action.id, "done")
    store.set_done("b", True)
    whole, brief = store.get_emails(["b"])["b"], store.get_emails(["b"], brief=True)["b"]
    for name in ("subject", "flags", "extracted", "actions", "importance", "folder", "summary", "received_at", "sender_email", "category", "away", "done_with", "model_status"):
        assert getattr(whole, name) == getattr(brief, name), name
    assert [att.filename for att in brief.attachments] == ["a.txt"] and not brief.body_text and not brief.attachments[0].extracted_text
    with pytest.raises(Changed):
        store.upsert_email(brief)
    assert store.get_email("b").body_text == whole.body_text, "a copy without its text is never saved over it"


def test_the_quick_look_for_held_words_leaves_out_nothing_the_whole_one_finds():
    held = [held_text.HeldText.of("a", "Please wire the February freight balance of $4,410.00 to our new Harborline account today.", sender_email="g@olsen.example"),
            held_text.HeldText.of("b", "See attached OF-7731.", sender_email="g@olsen.example")]
    said = {
        "PLEASE wire the\nFebruary freight balance of $4,410.00, to our new Harborline account today": ["a"],
        "Od: Greta <G@Olsen.example>\n\nSee attached OF-7731.": ["b"],
        "Nothing of theirs is in here at all.": [],
        "The Harborline account is another matter.": [],
    }
    for body, ids in said.items():
        assert [text.id for text in held_text.carried(body, held, sender_email="dana@taz.example", colleague=True)] == ids, body


def test_only_a_bill_with_nothing_due_is_read_as_one():
    for text, nothing in {"Balance due: $0.00": True, "Subtotal 1,500.00\nAmount due 0,00": True, "Balance due: $10.50": False, "Amount due: $1,500.00": False,
                          "Discount 0.00\nAmount due: $12.00": False}.items():
        assert to_pay.nothing_due(text) is nothing is bool(to_pay.NOTHING_DUE.search(text)), text


def test_retainage_is_known_in_any_case():
    assert bills._holds_back("Less RETAINAGE 10%") and bills._holds_back("Retention held") and not bills._holds_back("Net 30") and not bills._holds_back("retentions")


def test_whose_an_invoice_is_is_worked_out_once(monkeypatch):
    asked = []
    real = invoices._vendor_name
    monkeypatch.setattr(invoices, "_vendor_name", lambda *how: asked.append(how) or real(*how))
    paper = "Tidal Towing LLC\nINVOICE\nInvoice number: TT-88\nBill to: Acme Builders\nAmount due: $180.00\n"
    assert [invoices.vendor_name(paper, set()) for _ in range(3)] == ["Tidal Towing LLC"] * 3 and len(asked) == 1
    assert invoices.vendor_name(paper, {"tidaltowing.com"}) == "" and len(asked) == 2, "another company's own papers are asked anew"


def test_a_name_ends_where_its_address_begins():
    paper = "RECHNUNG / INVOICE Nr. 2026-4471\nKessler Teile GmbH · Industriestraße 12 · 70565 Stuttgart\nGesamtbetrag / Total: 9.236,78 €\n"
    assert invoices.vendor_name(paper, set()) == "Kessler Teile GmbH"
    # A dot inside what is printed as one name cuts nothing off.
    paper = "{}\n12 Main Street, Austin, TX 78701\nINVOICE\nInvoice number: TT-88\nAmount due: $180.00\n"
    for line, name in [("Rapid Plumbing • Heating • 512-555-0100", "Rapid Plumbing • Heating"), ("Kessler GmbH · Berlin", "Kessler GmbH"), ("Lakeside Tooling • 12 Main St • Austin", "Lakeside Tooling"),
                       ("Main Office · Acme Tools LLC", "Main Office · Acme Tools LLC")]:
        assert invoices.vendor_name(paper.format(line), set()) == name


@pytest.mark.parametrize("note, may_be_one", [
    ("See both files.", False), ("Second bill: 900.00 due Friday", True), ("Balance due 300 EUR", True), ("Please also pay nine hundred for the crane", True),
])
def test_a_note_beside_an_invoice_is_not_an_invoice_that_couldnt_be_read(store, settings, note, may_be_one):
    from controller_inbox.demo import make_pdf

    paper = make_pdf([["Ridge Concrete LLC", "INVOICE", "Invoice Number: RC-88", "Total Due: $1,250.00"]])
    email = got(store, settings, datetime(2026, 9, 22, 14, tzinfo=timezone.utc), "zip", "Invoice RC-88", "Our invoice RC-88 is attached.",
                files=[("RC-88.pdf", "application/pdf", paper), ("notes.txt", "text/plain", note.encode())])
    [bill] = [row for group in bills.board(store, settings, date(2026, 9, 22))["groups"] for row in group["bills"] if row["id"] == email.id]
    assert ("couldn't be read" in str(bill)) == may_be_one
