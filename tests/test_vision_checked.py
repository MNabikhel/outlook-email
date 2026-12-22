"""What the page reader read on a scan is checked and used like any other text of the file: it goes through the fraud
check before anybody sees it, the bill and its task say what the file does, and where the two readings differ both are
told. A page that couldn't be read is said so, in plain words, and can be asked for again."""

from __future__ import annotations

import json
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from controller_inbox import answer_check, assistant, bills, chats, fixes, folder_mail, fraud, links, ocr, overnight, page_view, teach, vision, web
from controller_inbox.folder_mail import ingest_folder
from controller_inbox.store import shown_text
from helpers import PAGE
from msgfactory import PDF, write_msg
from test_vision import _can_read, _chat_model, _scan_pdf

READER = "ovisocr2"
LETTER = """HARBOR STEEL LLC

NOTICE TO ALL CUSTOMERS

We have changed banks. Please update our remittance information and send all future payments to the new account.

Bank: First National Bank

Please process the wire today. This is urgent and confidential."""
INVOICE = """HARBOR STEEL LLC
Invoice No: INV-20417
Invoice date: 09/15/2026
Due date: 10/15/2026
Description Qty Unit price Amount
Steel beams 12 150.00 1,800.00
Bolts 200 1.25 250.00
Freight 1 425.50 425.50
Subtotal 2,475.50
Tax 198.04
Total due 2,673.54"""
ROWS = [
    ("Steel beams", "12", "150.00", "1,800.00"), ("Bolts", "200", "1.25", "250.00"), ("Freight", "1", "425.50", "425.50"),
    ("Subtotal", "", "", "2,475.50"), ("Tax", "", "", "198.04"), ("Total due", "", "", "2,673.54"),
]


def _as_table(rows=ROWS, head: str = INVOICE.split("Description")[0]) -> str:
    cells = [("Description", "Qty", "Unit price", "Amount"), *rows]
    return head.replace("\n", "\n\n") + "<table>" + "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in cells) + "</table>"


READ = _as_table()


@pytest.fixture
def arrive(store, settings, monkeypatch):
    """A scan that comes by email, with what OCR reads on it ("" when no OCR is installed)."""

    def come(ocr_text: str, *, pages: int = 1, subject: str = "Invoice attached", sender: str = "billing@harborsteel.com", data: bytes | None = None):
        monkeypatch.setattr(ocr, "engine_name", lambda: "RapidOCR" if ocr_text else "")
        monkeypatch.setattr(ocr, "image_text", lambda _data: ocr_text)
        monkeypatch.setattr(ocr, "line_boxes", lambda _data: None)
        settings.llm = None
        settings.trusted_domains = "harborsteel.com"
        settings.ensure_data_dir()
        write_msg(
            settings.inbox_incoming / f"{subject.replace(' ', '-')}.msg", subject, "Hello, please see the attached. Thanks",
            sender_name="Harbor Steel LLC", sender_email=sender, attachments=[("scan.pdf", data or _scan_pdf(pages), PDF)], message_id=f"<{subject.replace(' ', '')}@h>",
        )
        return next(email for email in ingest_folder(store, settings) if email.subject == subject)

    return come


@pytest.fixture
def read(store, settings, monkeypatch):
    """Reads the email's scan with a stand-in for the page reader: what it writes for each page, or the error it raises."""

    def go(email, *says, model: str = READER):
        answers = list(says)
        _can_read(monkeypatch, model)

        def transcribe(*_a, **_k):
            said = answers.pop(0)
            if isinstance(said, Exception):
                raise said
            return said

        monkeypatch.setattr(vision, "transcribe", transcribe)
        email = store.get_email(email.id)
        data = vision.original_bytes(settings, email, email.attachments[0])
        result = vision.read_pages(store, settings, email, email.attachments[0], data, list(range(1, len(says) + 1)))
        go.asked = len(says) - len(answers)
        return result

    return go


def _text(store, email) -> str:
    return store.get_email(email.id).attachments[0].extracted_text


def _bill(store, settings) -> dict:
    [bill] = [row for group in bills.board(store, settings, date(2026, 9, 21))["groups"] for row in group["bills"]]
    return bill


# --- The fraud check


def test_a_bank_change_only_the_page_reader_can_read_holds_the_email(arrive, read, store, settings):
    email = arrive("", pages=3, sender="billing@harborstee1.com")
    assert not fraud.attachments_locked(email)
    result = read(email, "A cover page", LETTER, "The third page")
    now = store.get_email(email.id)
    assert fraud.attachments_locked(now) and result.held, now.flags
    assert read.asked == 2, "no more of a held email's pages go to the model"
    assert "held as possible payment fraud now" in vision.result_text(result)
    client = TestClient(web.create_app(settings, store))
    shown = client.get(f"/api/mail/{email.id}/files/1", headers=PAGE)
    assert "changed banks" not in shown.text
    # Checked again later, it stays held: whichever reading is shown, both are looked at.
    assert fraud.assess_email(store, fraud.trust_context(store, settings), now).level == "high"


def test_the_chat_model_is_given_nothing_of_a_page_that_has_the_email_held(arrive, store, settings, monkeypatch):
    email = arrive("", sender="billing@harborstee1.com")
    asked = _chat_model(monkeypatch)
    _can_read(monkeypatch, READER)
    monkeypatch.setattr(vision, "transcribe", lambda *_a, **_k: LETTER)
    events = list(assistant.answer_stream(store, settings, "What does scan.pdf say?", email_id=email.id))
    assert fraud.attachments_locked(store.get_email(email.id))
    assert not asked and "changed banks" not in json.dumps(events)
    assert events[-1]["type"] == "done" and any(event.get("warning") for event in events)


def test_text_a_newer_reader_finds_in_a_stored_file_is_checked_too(arrive, store, settings, monkeypatch):
    email = arrive("Letter 1", sender="billing@harborstee1.com")
    store.set_attachment_text(email.attachments[0].id, "Letter 1")  # a file read from its own text
    assert not fraud.attachments_locked(email)
    store.set_state(folder_mail.READER_KEY, "1")
    monkeypatch.setattr(folder_mail, "attachment_text", lambda *_a, **_k: LETTER)
    folder_mail.reread_attachments(store, settings)
    assert fraud.attachments_locked(store.get_email(email.id))


def test_a_scan_read_under_an_older_version_is_checked_after_the_update(arrive, read, store, settings, monkeypatch):
    email = arrive("", sender="billing@harborstee1.com")
    with monkeypatch.context() as before:
        before.setattr(fraud, "check_read", lambda *_a, **_k: False)
        before.setattr(teach, "pages_read", lambda *_a, **_k: None)
        read(email, LETTER)
    assert not fraud.attachments_locked(store.get_email(email.id))
    links.catch_up(store, settings)
    assert fraud.attachments_locked(store.get_email(email.id))


def test_a_scan_added_to_a_conversation_is_read_too(arrive, read, store, settings, monkeypatch):
    arrive("")
    scan = _scan_pdf(1)  # made once: a PDF has the second it was made in it
    chat = chats.new_id()
    store.create_chat(chat)
    chats.add_file(store, settings, chat, "scan.pdf", PDF, scan)
    monkeypatch.setattr(vision, "transcribe", lambda *_a, **_k: READ)
    _can_read(monkeypatch, READER)
    mail = chats.chat_mail(store, chat)
    result = vision.read_pages(store, settings, mail, mail.attachments[0], scan, [1])
    assert result.pages == 1 and "2,673.54" in chats.chat_mail(store, chat).attachments[0].extracted_text


# --- The bill


def test_a_scan_only_the_page_reader_could_read_gets_its_amount_and_due_date(arrive, read, store, settings):
    email = arrive("")
    assert email.extracted.primary_amount is None
    assert "pip install" not in _text(store, email)
    read(email, READ)
    now = store.get_email(email.id)
    assert (now.extracted.primary_amount, now.extracted.primary_due) == (2673.54, "2026-10-15")
    bill = _bill(store, settings)
    assert bill["amount"] == 2673.54 and "Only OvisOCR2 could read this scan: check it against the file" in bill["check"]
    task = next(item for item in now.actions if "INV-20417" in item.title)
    assert task.due_date == "2026-10-15" and "Only OvisOCR2 could read this scan" in task.detail
    assert "OCR" not in _text(store, now).split("]")[1], "nothing more is said of a missing reader"


def test_where_ocr_and_the_page_reader_differ_the_bill_says_both(arrive, read, store, settings):
    email = arrive(INVOICE.replace("2,673.54", "2,678.54").replace("10/15/2026", "10/16/2026"))
    assert email.extracted.primary_amount == 2678.54
    read(email, READ)
    now = store.get_email(email.id)
    assert (now.extracted.primary_amount, now.extracted.primary_due) == (2673.54, "2026-10-15")
    note = _bill(store, settings)["check"]
    assert "OCR read $2,678.54 for the total and 10/16/2026 for the due date: check it against the file" in note


def test_a_total_that_doesnt_add_up_on_the_page_readers_page_doesnt_replace_ocrs(arrive, read, store, settings):
    email = arrive(INVOICE)
    read(email, READ.replace("2,673.54", "2,763.54"))
    assert store.get_email(email.id).extracted.primary_amount == 2673.54
    assert "OvisOCR2 read $2,763.54 for the total: check it against the file" in _bill(store, settings)["check"]


def test_a_day_that_disagrees_beside_such_a_total_is_told_too(arrive, read, store, settings):
    email = arrive(INVOICE)
    read(email, READ.replace("2,673.54", "2,763.54").replace("10/15/2026", "10/25/2026"))
    assert store.get_email(email.id).extracted.primary_due == "2026-10-15"
    assert "OvisOCR2 read $2,763.54 for the total and 10/25/2026 for the due date" in _bill(store, settings)["check"]


def test_a_total_ocr_couldnt_make_out_is_said_to_be_the_page_readers(arrive, read, store, settings):
    email = arrive(INVOICE.replace("Total due 2,673.54", "Total due 2 6T3 S4").replace("Subtotal 2,475.50\nTax 198.04\n", ""))
    before = email.extracted.payable
    read(email, READ)
    assert store.get_email(email.id).extracted.primary_amount == 2673.54
    assert f"OCR read {'nothing' if before is None else email.extracted.amount_text(before)} for the total" in _bill(store, settings)["check"]


def test_what_you_did_with_the_task_stays_after_a_read(arrive, read, store, settings):
    email = arrive(INVOICE)
    task = next(item for item in email.actions if "INV-20417" in item.title)
    store.set_action_status(task.id, "done")
    read(email, READ)
    assert [item.status.value for item in store.get_email(email.id).actions if "INV-20417" in item.title] == ["done"]


# --- The comparison


def test_a_date_read_differently_is_a_difference_and_never_agreement(arrive, read, store):
    model = READ.replace("10/15/2026", "10/25/2026")
    comparison = vision.compare(INVOICE, vision.page_text(model), trusted=True)
    assert comparison.differ == [("10/25/2026", "10/15/2026")]
    [region] = page_view.with_model([{"text": "Due date: 10/15/2026", "x": 0.1, "y": 0.1, "w": 0.3, "h": 0.02, "sure": 0.99}], model, [])
    assert region["model"]["agrees"] is False
    page = "[page 1]\n" + vision.merged_page(INVOICE, model, comparison, first_name="OCR", model=READER)
    checks = answer_check.review("It is due 10/25/2026 [1].", material=[], files=[("scan.pdf", page)])
    assert "OCR read 10/15/2026" in str(checks)


@pytest.mark.parametrize("mine, theirs", [("Oct 15, 2026", "10/15/2026"), ("2026-10-15", "10/15/26"), ("15 October 2026", "10/15/2026"), ("October 15th, 2026", "10-15-2026")])
def test_a_date_written_another_way_is_the_same_date(mine, theirs):
    assert vision.dates_differ(f"Due {mine}", f"Due {theirs}") == []


def test_a_printed_total_is_never_replaced_by_a_corrected_one():
    printed = "Description Amount\nSteel 1,800.00\nBolts 250.00\nFreight 425.50\nTotal 2,575.50"
    corrected = "| Description | Amount |\n|---|---|\n| Steel | 1,800.00 |\n| Bolts | 250.00 |\n| Freight | 425.50 |\n| Total | 2,475.50 |"
    comparison = vision.compare(printed, vision.page_text(corrected), ocr=False)
    assert comparison.choice == "first" and comparison.differ == [("2,475.50", "2,575.50")]
    # One kept by an older version, which showed the corrected one.
    row = {"first": printed, "model_text": corrected, "model": "qwen3.5-9b", "comparison": json.dumps({"choice": "model", "first_name": "the PDF text"})}
    shown = shown_text(f"[page 1]\n{printed}", {1: row})
    assert "Total 2,575.50" in shown and "2,475.50 / 2,575.50" in shown.replace("2,575.50 / 2,475.50", "2,475.50 / 2,575.50")


@pytest.mark.parametrize("trusted", [True, False])
def test_a_reading_that_stops_halfway_doesnt_replace_the_page(trusted):
    half = _as_table(ROWS[:2])
    assert vision.compare(INVOICE, vision.page_text(half), trusted=trusted).choice == "first"
    row = {"first": INVOICE, "model_text": half, "model": READER, "comparison": json.dumps({"choice": "model", "first_name": "OCR"})}
    assert "Total due 2,673.54" in shown_text(f"[page 1]\n{INVOICE}", {1: row})
    assert vision.compare(INVOICE, vision.page_text(READ), trusted=trusted).choice == "model"
    assert vision.compare(INVOICE.replace("2,673.54", "2,678.54"), vision.page_text(READ), trusted=True).choice == "model", "a misread total isn't a missing one"


def test_european_cents_count():
    page = "RECHNUNG 20417\nStahl 1.800,00\nFracht 425,50\nGesamt 2.673,54"
    other = page.replace("425,50", "425,90").replace("2.673,54", "2.673,45")
    assert vision.compare(page, other).differ == [("425,90", "425,50"), ("2.673,45", "2.673,54")]
    assert set(vision.figures("1,234 and 1,234.56 and 12,345,678")) == {vision.Decimal("1234"), vision.Decimal("1234.56"), vision.Decimal("12345678")}


def test_an_account_column_doesnt_mask_the_next_rows_invoice_number():
    rows = "".join(f"<tr><td>{number}</td><td>Harbor</td><td>1,200.00</td><td>{gl}</td></tr>" for number, gl in (("204178", "615020"), ("204179", "620010")))
    table = f"<table><tr><td>Invoice No.</td><td>Vendor</td><td>Amount</td><td>GL Account</td></tr>{rows}</table>"
    page = vision.page_text(vision.mask_secrets(table))
    assert "204178" in page and "615020" in page and "****" not in page
    for label in ("Bank Account", "Routing No.", "Account Number"):
        bank = vision.page_text(vision.mask_secrets(f"<table><tr><td>Payee</td><td>{label}</td></tr><tr><td>Harbor</td><td>021000021</td></tr></table>"))
        assert "021000021" not in bank and "****0021" in bank, label
    assert "123456789012" not in vision.mask_secrets("<table><tr><td>Account Number</td></tr><tr><td>123456789012</td></tr></table>")


# --- Your fixes


@pytest.mark.parametrize("fixed_first", [True, False])
def test_a_figure_you_fixed_is_in_the_text_whichever_came_first(arrive, read, store, fixed_first):
    email = arrive(INVOICE.replace("2,673.54", "2,678.54"))
    att = email.attachments[0]
    fix = {"kind": "text", "page": 1, "x": 0.1, "y": 0.1, "w": 0.3, "h": 0.02, "was": "Total due 2,678.54", "now": "Total due 2,673.54", "anchor": {}, "attachment_id": att.id, "sha256": att.sha256, "sender": email.sender_email}
    if fixed_first:
        store.add_page_fix(fix)
    read(email, READ.replace("2,673.54", "2,678.54"))
    if not fixed_first:
        store.add_page_fix(fix)
    text = _text(store, email)
    assert "Amount: 2,673.54" in text and "2,678.54" not in text


def test_a_fix_with_no_place_on_a_page_read_two_ways_is_written_under_it():
    row = {"first": INVOICE, "model_text": READ, "model": READER, "comparison": "{}"}
    text = vision.shown_text(f"[page 1]\n{INVOICE}", {1: row})
    fix = {"id": "f1", "kind": "text", "page": 1, "was": "Smudge", "now": "Paid by check", "anchor": {}}
    assert fixes.not_placed(text, [fix]) == {"f1"}
    assert fixes.apply_to_text(text, [fix]).endswith("[You put this right on the page: “Paid by check”, where “Smudge” was read]")


# --- Pages that couldn't be read


def _down() -> httpx.ConnectError:
    return httpx.ConnectError("[Errno 111] Connection refused")


def test_a_server_that_stopped_answering_is_not_held_against_the_pages(arrive, read, store, settings):
    email = arrive("", pages=4)
    for _ in range(3):
        result = read(email, READ, _down(), READ, READ)
        assert read.asked == 2 and result.down and result.left == 2
    said = vision.result_text(result)
    assert "LM Studio stopped answering, with 3 pages left. Check that it is open, then read the rest again." in said
    assert "Errno" not in said and "http" not in said
    assert [pages for *_rest, pages in vision.files_to_read(store, settings, store.get_email(email.id))] == [[2, 3, 4]]


def test_a_refusal_is_a_page_that_failed(store):
    assert vision.refused("I'm sorry, but I can't read this image. The text is too blurry to transcribe.")
    assert vision.refused("The image is too blurry to read.")
    assert not vision.refused("Dear customer,\n\nWe are unable to ship your order this week. Sorry for the delay.")
    assert not vision.refused("I am sorry I could not come to the meeting on Friday.")
    assert not vision.refused("I can't read this page's total, 2,673.54")


def test_a_refusal_kept_by_an_older_version_waits_again(arrive, read, store, settings):
    email = arrive("")
    read(email, "I'm sorry, but I can't read this image.")
    assert "sorry" not in _text(store, email)
    assert [pages for *_rest, pages in vision.files_to_read(store, settings, store.get_email(email.id))] == [[1]]


def test_the_chat_offers_the_pages_that_were_given_up_on(arrive, store, settings, monkeypatch):
    email = arrive(INVOICE)
    _chat_model(monkeypatch)
    _can_read(monkeypatch, READER)
    att = email.attachments[0]
    for _ in range(vision.TRIES):
        store.note_page_failure(att.id, 1, sha256=att.sha256, error="cut off", model=READER)
    events = list(assistant.answer_stream(store, settings, "What is the total on scan.pdf?", email_id=email.id))
    [offer] = [event for event in events if event["type"] == "vision"]
    assert offer["text"].startswith("OvisOCR2 couldn't read 1 page of scan.pdf before.")


def test_a_long_file_is_offered_and_read_twenty_pages_at_a_time():
    assert vision.offer_text(45, 600).startswith("Read the first 20 of 45 pages with the vision model as well")
    said = vision.result_text(vision.Result(pages=20, seconds=200, left=25))
    assert "25 pages are left: read again for the next ones." in said


def test_scans_are_read_without_a_chat_model(arrive, store, settings, monkeypatch):
    arrive(INVOICE)
    asked = []
    monkeypatch.setattr(overnight, "read_waiting", lambda *_a, **_k: asked.append(1) or vision.Result())
    overnight.run_overnight(store, settings)
    assert asked


# --- Search


def test_the_search_finds_what_only_the_page_reader_read(arrive, read, store):
    email = arrive("")
    read(email, READ)
    for words in ("INV-20417", "Freight", "2,673.54"):
        assert [found.id for found in store.list_emails(q=words)] == [email.id], words
        assert email.id in str(store.search_ranked([words])), words
