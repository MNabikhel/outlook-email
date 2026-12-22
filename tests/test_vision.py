"""Pages read two ways: OCR (or the PDF's own text) and a local model that looks at the page itself.

The model's reading is kept beside the first one, compared figure by figure, and the page is shown as the reading
that holds up best, with the differences written under it. These tests run the whole path with a stand-in for
LM Studio: noticing the model can see, the offer and its estimate, the read, what the chat and the table lookup then
read, the answer check, the routes of both dashboards, and the overnight run's time budget.
"""

from __future__ import annotations

import base64
import io
import json
import math
import re
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from controller_inbox import agent, answer_check, answers, assistant, local_llm, ocr, table_lookup, vision, web
from controller_inbox.folder_mail import ingest_folder
from controller_inbox.local_llm import check_model
from controller_inbox.store import shown_text
from helpers import PAGE
from msgfactory import PDF, write_msg

MODEL = "qwen3.5-9b"

# What a model that can see writes for the scanned balance sheet: the table whole, every figure as printed.
BALANCE = """BALANCE SHEET

| | 2026 | 2025 |
|---|---|---|
| Current Assets | | |
| Cash | 12,400 | 9,800 |
| Accounts Receivable | 30,250 | 28,000 |
| Less: Allowance for Doubtful Accounts | (1,250) | (1,000) |
| Total Current Assets | 41,400 | 36,800 |
"""
# What OCR reads from it: the words and figures, the table's shape lost, and one figure misread.
OCR_TEXT = """BALANCE SHEET 2026 2025 Current Assets
Cash 12,400 9,800
Accounts Receivable 30,256 28,000
Less: Allowance for Doubtful Accounts (1,250) (1,000)
Total Current Assets 41,400 36,800"""


def _scan_pdf(pages: int = 1) -> bytes:
    """A PDF whose pages are pictures only, as a scanner makes them: no text layer."""
    images = []
    for _ in range(pages):
        image = Image.new("RGB", (850, 1100), "white")
        draw = ImageDraw.Draw(image)
        for row, line in enumerate(OCR_TEXT.splitlines()):
            draw.text((60, 80 + 40 * row), line, fill="black")
        images.append(image)
    out = io.BytesIO()
    images[0].save(out, "PDF", resolution=100, save_all=True, append_images=images[1:])
    return out.getvalue()


class FakeVisionServer:
    """LM Studio with a model loaded that can look at pictures. A request with a picture gets ``page``; a chat
    request gets ``answer``."""

    def __init__(self, page: str = BALANCE, *, vision: bool = True, answer: str = "The receivable is 30,250 [1]."):
        self.page = page
        self.vision = vision
        self.answer = answer
        self.calls: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": MODEL}]})
        if path == "/api/v1/models":
            caps = {"vision": self.vision, "reasoning": {"allowed_options": ["off", "on"], "default": "on"}}
            model = {"type": "llm", "key": MODEL, "loaded_instances": [{"id": MODEL, "config": {"context_length": 16384}}], "capabilities": caps}
            return httpx.Response(200, json={"models": [model]})
        if path in {"/api/v0/models", "/props"}:
            return httpx.Response(404)
        payload = json.loads(request.content)
        self.calls.append(payload)
        content = payload["messages"][-1]["content"]
        sees = isinstance(content, list) and any(part.get("type") == "image_url" for part in content)
        text = self.page if sees else self.answer
        events = [{"choices": [{"delta": {"content": text[i : i + 40]}}]} for i in range(0, len(text), 40)]
        events.append({"choices": [{"delta": {}, "finish_reason": "stop"}]})
        body = "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)


def _serve(monkeypatch, server) -> None:
    client = httpx.Client(transport=httpx.MockTransport(server))
    monkeypatch.setattr(local_llm.httpx, "get", lambda url, **kw: client.get(url, headers=kw.get("headers")))
    monkeypatch.setattr(local_llm.httpx, "post", lambda url, **kw: client.post(url, json=kw.get("json"), headers=kw.get("headers")))
    monkeypatch.setattr(
        local_llm.httpx, "stream", lambda method, url, **kw: client.stream(method, url, json=kw.get("json"), headers=kw.get("headers"))
    )


@pytest.fixture
def seeing(settings, monkeypatch) -> FakeVisionServer:
    server = FakeVisionServer()
    settings.llm = None
    _serve(monkeypatch, server)
    return server


def _ingest_scan(store, settings, monkeypatch, *, ocr_text: str = OCR_TEXT, pages: int = 1, subject: str = "Scanned balance sheet"):
    monkeypatch.setattr(ocr, "engine_name", lambda: "RapidOCR" if ocr_text else "")
    monkeypatch.setattr(ocr, "image_text", lambda _data: ocr_text)
    settings.trusted_domains = "taz.com"
    settings.ensure_data_dir()
    name = subject.lower().replace(" ", "-")
    write_msg(
        settings.inbox_incoming / f"{name}.msg",
        subject,
        "The balance sheet scan is attached.",
        sender_name="Maya Chen",
        sender_email="maya@taz.com",
        attachments=[("balance sheet.pdf", _scan_pdf(pages), PDF)],
    )
    [email] = [record for record in ingest_folder(store, settings) if record.subject == subject]
    return email


@pytest.fixture
def scan(store, settings, monkeypatch):
    return _ingest_scan(store, settings, monkeypatch)


def _read(store, settings, email_id: str, pages=(1,)):
    email = store.get_email(email_id)
    att = email.attachments[0]
    data = agent.original_file(settings, email, att).read_bytes()
    return vision.read_pages(store, settings, email, att, data, list(pages))


def _stored_text(store, att_id: str) -> str:
    with store.connect() as conn:
        return conn.execute("SELECT extracted_text FROM attachments WHERE id = ?", (att_id,)).fetchone()[0]


# Noticing a model that can see -------------------------------------------------------------------------------


def test_lm_studio_says_which_loaded_model_can_see(settings, monkeypatch):
    settings.llm = None
    _serve(monkeypatch, FakeVisionServer())
    status = check_model(settings)
    assert status.model == MODEL and status.vision and status.to_dict()["vision"] is True
    local_llm._status_cache.clear()
    _serve(monkeypatch, FakeVisionServer(vision=False))
    assert not check_model(settings).vision, "a text-only model is never sent a picture"


def test_older_lm_studio_and_llama_cpp_say_so_too(settings, monkeypatch):
    settings.llm = None

    def older(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "gemma-3-12b"}]})
        if request.url.path == "/api/v0/models":
            return httpx.Response(200, json={"data": [{"id": "gemma-3-12b", "type": "vlm", "state": "loaded"}]})
        return httpx.Response(404)

    _serve(monkeypatch, older)
    assert check_model(settings).vision

    def llama_cpp(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "qwen3.5-vision", "meta": {"n_ctx": 16384}}]})
        if request.url.path == "/props":
            return httpx.Response(200, json={"modalities": {"vision": True, "audio": False}})
        return httpx.Response(404)

    local_llm._status_cache.clear()
    _serve(monkeypatch, llama_cpp)
    status = check_model(settings)
    assert status.model == "qwen3.5-vision" and status.vision and status.context_length == 16384


# The model's page as CloseDesk reads it ------------------------------------------------------------------------


def test_the_models_table_is_written_row_by_row_with_every_cell_named():
    page = vision.page_text(BALANCE)
    assert page.startswith("[notes]\nBALANCE SHEET")
    assert "Line | 2026 | 2025" in page, "the blank heading over the row names is named, so no row splits"
    assert "Group: Current Assets" in page
    assert "Line: Less: Allowance for Doubtful Accounts | 2026: (1,250) | 2025: (1,000)" in page
    [table] = table_lookup.tables_in("[page 1]\n" + page)
    verdict = table_lookup.verify(table)
    assert verdict.matched == 2 and not verdict.mismatched, "the total is checked against the rows above it"


def test_bold_headings_repeated_headers_and_thinking_are_dropped():
    markdown = "<think>Let me look.</think>\n## **Aging**\n\n| Vendor | Amount |\n|:--|--:|\n| **Acme** | 1,200.00 |\n| Vendor | Amount |\n| Beta | 300.00 |\n"
    page = vision.page_text(markdown)
    assert "Let me look" not in page and "**" not in page
    assert "[heading]\nAging" in page
    assert page.count("Vendor: ") == 2 and "Vendor: Vendor" not in page


def test_figures_are_signed_and_leave_out_dates_years_and_row_numbers():
    found = vision.figures("Paid 1,250.00 on 03/14/2026 for FY 2026, row 12; credit (2,750); fee -45.50; rate 15%")
    assert found == {
        vision.Decimal("1250.00"): ["1,250.00"],
        vision.Decimal("-2750"): ["(2,750)"],
        vision.Decimal("-45.50"): ["-45.50"],
        vision.Percent("15"): ["15%"],  # a percentage, apart from 15.00
    }


def test_the_reading_that_holds_up_is_shown_and_the_difference_written_under_it():
    comparison = vision.compare(OCR_TEXT, vision.page_text(BALANCE))
    assert (comparison.figures, comparison.confirmed) == (8, 7)
    assert comparison.differ == [("30,250", "30,256")]
    assert comparison.model_totals == (2, 0) and comparison.choice == "model"
    page = vision.merged_page(OCR_TEXT, BALANCE, comparison, first_name="OCR", model=MODEL)
    assert page.startswith(
        f"[Read two ways, by OCR and by the vision model ({MODEL}): 7 of 8 figures read the same. "
        "Shown: the vision model's reading; its printed totals add up.]"
    )
    assert page.endswith("[Where the two readings differ (the vision model / OCR): 30,250 / 30,256]")
    assert vision.unconfirmed(page) == {vision.Decimal("30250"): "OCR read 30,256"}


def test_a_reading_of_something_else_is_not_shown():
    """A model that read another page, or made one up, shares few figures with the first reading."""
    other = "| Item | Amount |\n|---|---|\n| Travel | 7,310 |\n| Meals | 2,115 |\n| Total | 9,425 |\n"
    comparison = vision.compare(OCR_TEXT, vision.page_text(other))
    assert comparison.confirmed == 0 and comparison.choice == "first"
    page = vision.merged_page(OCR_TEXT, other, comparison, first_name="OCR", model=MODEL)
    assert "Shown: OCR's reading" in page and "30,256" in page and "7,310" not in page.split("\n", 1)[1].split("[Where")[0]
    assert vision.unconfirmed(page) == {}, "figures shown as OCR read them aren't flagged as the model's"


def test_a_reading_whose_totals_dont_add_up_loses_to_one_whose_do():
    wrong = BALANCE.replace("| Cash | 12,400 |", "| Cash | 12,900 |")
    first = vision.page_text(BALANCE)  # the PDF's own text, already a table that adds up
    comparison = vision.compare(first, vision.page_text(wrong), ocr=False)
    assert comparison.model_totals == (1, 1) and comparison.first_totals == (2, 0)
    assert comparison.choice == "first"


def test_against_ocr_a_table_with_nearly_all_its_figures_is_shown_though_a_total_is_off():
    """OCR's text can't be totalled: a model table that agrees with nearly all of it puts each figure in its row and
    column, and the figure it read differently is flagged. A PDF's own text, which is exact, still wins."""
    rows = "".join(f"| Account {n} | {1000 + n * 37:,}.00 |\n" for n in range(1, 21))
    ocr_text = "\n".join(f"Account {n} {1000 + n * 37:,}.00" for n in range(1, 21)) + "\nTotal 26,770.00"
    model = "| Account | Balance |\n|---|---|\n" + rows.replace("1,037.00", "1,087.00") + "| Total | 26,770.00 |\n"
    comparison = vision.compare(ocr_text, vision.page_text(model))
    assert comparison.model_totals == (0, 1) and comparison.differ == [("1,087.00", "1,037.00")]
    assert comparison.choice == "model"
    page = vision.merged_page(ocr_text, model, comparison, first_name="OCR", model=MODEL)
    assert "its printed totals add up 0 of 1 times" in page
    assert vision.unconfirmed(page) == {vision.Decimal("1087.00"): "OCR read 1,037.00"}
    assert vision.compare(ocr_text, vision.page_text(model), ocr=False).choice == "first"


def test_without_ocr_the_models_reading_is_the_page_and_every_figure_is_unconfirmed():
    comparison = vision.compare("(no text on this page)", vision.page_text(BALANCE))
    assert comparison.choice == "model"
    page = vision.merged_page("(no text on this page)", BALANCE, comparison, first_name="OCR", model=MODEL)
    assert "OCR found no text on this page" in page and "none of its figures is confirmed" in page
    assert "Line: Cash | 2026: 12,400" in page
    flagged = vision.unconfirmed(f"[page 1]\n{page}")
    assert vision.Decimal("41400") in flagged and vision.Decimal("-1250") in flagged and len(flagged) == 8


# A scanned PDF read two ways, end to end -------------------------------------------------------------------------


def test_a_scanned_page_is_offered_read_and_shown_both_ways(scan, store, settings, seeing):
    email = store.get_email(scan.id)
    att = email.attachments[0]
    assert "30,256" in att.extracted_text and "read with OCR" in att.extracted_text

    told = vision.offer(store, settings, email, att)
    assert told["available"] and told["pages"] == [1] and told["read"] == []
    assert told["estimate"] is None, "the speed of this computer isn't known before its first page"
    assert "The first page shows how long this computer takes" in told["text"]

    result = _read(store, settings, scan.id)
    assert (result.pages, result.shown_model, result.failed) == (1, 1, [])
    [call] = seeing.calls
    picture, prompt = call["messages"][0]["content"]
    assert picture["image_url"]["url"].startswith("data:image/png;base64,")
    png = Image.open(io.BytesIO(base64.b64decode(picture["image_url"]["url"].split(",", 1)[1])))
    assert max(png.size) <= vision.MAX_SIDE and png.size[0] >= 800, "the page at about 100 DPI"
    assert "Copy every number exactly" in prompt["text"]
    assert call["temperature"] == 0.0 and call["reasoning_effort"] == "none" and call["max_tokens"] >= vision.MAX_TOKENS

    shown = store.get_email(scan.id).attachments[0].extracted_text
    assert shown.startswith("[Scanned page 1 read with OCR"), "the note before the page stays"
    assert f"[Read two ways, by OCR and by the vision model ({MODEL}): 7 of 8 figures read the same." in shown
    assert "Line: Accounts Receivable | 2026: 30,250" in shown
    assert "[Where the two readings differ (the vision model / OCR): 30,250 / 30,256]" in shown
    assert next(e for e in store.list_emails() if e.id == scan.id).attachments[0].extracted_text == shown
    assert "[Read two ways" not in _stored_text(store, att.id), "the stored text stays the first reading"
    assert shown_text(shown, store.page_readings(att.id, att.sha256), att.sha256) == shown, "showing it twice changes nothing"
    assert any(not table_lookup.verify(t).mismatched and table_lookup.verify(t).matched == 2 for t in table_lookup.tables_in(shown))

    after = vision.offer(store, settings, store.get_email(scan.id), att)
    assert after["pages"] == [] and after["read"] == [1] and after["text"] == ""
    assert vision.seconds_per_page(store, settings) is not None
    [row] = vision.side_by_side(store.page_readings(att.id, att.sha256))
    assert row["first_name"] == "OCR" and row["model"] == MODEL
    assert "<mark>30,256</mark>" in str(row["first_html"]) and "<mark>30,250</mark>" in str(row["model_html"])
    [data] = vision.readings_json(store.page_readings(att.id, att.sha256))
    assert data["marks_first"] == ["30,256"] and data["marks_model"] == ["30,250"]
    assert data["model_blocks"][1]["header"] == ["", "2026", "2025"] and data["comparison"]["choice"] == "model"


def test_a_scan_without_ocr_is_read_by_the_model_alone(store, settings, monkeypatch, seeing):
    email = _ingest_scan(store, settings, monkeypatch, ocr_text="")
    assert "(no text on this page)" in email.attachments[0].extracted_text
    assert _read(store, settings, email.id).pages == 1
    shown = store.get_email(email.id).attachments[0].extracted_text
    assert "OCR found no text on this page" in shown and "Line: Cash | 2026: 12,400" in shown


def test_a_reading_of_an_earlier_version_of_the_file_is_not_used(scan, store, settings, seeing):
    _read(store, settings, scan.id)
    att = store.get_email(scan.id).attachments[0]
    readings = store.page_readings(att.id)
    assert shown_text(att.extracted_text, readings, "another file's sha256") == att.extracted_text
    assert store.page_readings(att.id, "another file's sha256") == {}


def test_a_first_reading_that_changed_since_is_compared_again(scan, store, settings, seeing):
    _read(store, settings, scan.id)
    att = store.get_email(scan.id).attachments[0]
    rows = store.page_readings(att.id, att.sha256)
    fixed = _stored_text(store, att.id).replace("30,256", "30,250")  # a better OCR, after an update
    shown = shown_text(fixed, rows, att.sha256)
    assert "8 of 8 figures read the same" in shown and "differ" not in shown


def test_reading_again_replaces_the_pages_and_clearing_mail_forgets_them(scan, store, settings, seeing):
    _read(store, settings, scan.id)
    att = store.get_email(scan.id).attachments[0]
    seeing.page = BALANCE.replace("41,400", "41,900")
    _read(store, settings, scan.id)
    [row] = store.page_readings(att.id, att.sha256).values()
    assert "41,900" in row["model_text"] and row["first"] == _stored_text(store, att.id).split("[page 1]\n", 1)[1].strip()
    assert "Shown: OCR's reading" in store.get_email(scan.id).attachments[0].extracted_text, "a total that doesn't add up loses"
    store.clear_mail()
    assert store.page_readings(att.id) == {}


def test_a_page_that_fails_doesnt_lose_the_others(store, settings, monkeypatch, seeing):
    email = _ingest_scan(store, settings, monkeypatch, pages=2)
    calls = []

    def flaky(_settings, png, **_kw):
        calls.append(png)
        if len(calls) == 1:
            raise httpx.ReadTimeout("the model took too long")
        return BALANCE

    monkeypatch.setattr(vision, "transcribe", flaky)
    result = _read(store, settings, email.id, pages=(1, 2))
    assert result.pages == 1 and result.failed == ["page 1: the model took too long"]
    att = store.get_email(email.id).attachments[0]
    assert sorted(store.page_readings(att.id, att.sha256)) == [2]
    assert "No page could be read" not in vision.result_text(result) and "1 couldn't be read" in vision.result_text(result)


def test_files_of_a_suspected_fraud_email_are_never_sent_to_the_model(mail, store, settings, seeing):
    scam = store.get_email(mail["Updated remittance details"].id)
    assert vision.files_to_read(store, settings, scam) == []
    told = vision.offer(store, settings, scam, scam.attachments[0])
    assert not told["available"] and "payment fraud" in told["reason"]
    client = TestClient(web.create_app(settings, store))
    for path in (f"/inbox/{scam.id}/files/1/vision", f"/api/mail/{scam.id}/files/1/vision"):
        refused = client.post(path, headers=PAGE)
        assert refused.status_code == 403 and "payment fraud" in refused.json()["message"]
    assert client.get(f"/api/mail/{scam.id}/files/1", headers=PAGE).status_code == 403
    assert seeing.calls == []


def test_a_read_stops_at_the_next_page_once_its_email_is_held(store, settings, monkeypatch, seeing):
    # Marked fraud on its page while the model reads the first of three pages: the other two aren't sent.
    from controller_inbox.fraud import record_fraud_verdict

    email = _ingest_scan(store, settings, monkeypatch, pages=3)
    att = email.attachments[0]
    data = agent.original_file(settings, email, att).read_bytes()

    def held_after_one() -> bool:
        if len(store.page_readings(att.id)) >= 1 and "fraud_confirmed" not in store.get_email(email.id).flags:
            record_fraud_verdict(store, settings, email.id, verdict="fraud")
        return False

    pictures = lambda: sum(isinstance(c["messages"][-1]["content"], list) for c in seeing.calls)  # noqa: E731
    result = vision.read_pages(store, settings, email, att, data, [1, 2, 3], should_stop=held_after_one)
    assert result.pages == 1 and pictures() == 1


def test_the_offer_says_why_it_cant_read(scan, store, settings, monkeypatch):
    email = store.get_email(scan.id)
    att = email.attachments[0]
    settings.llm = None
    _serve(monkeypatch, FakeVisionServer(vision=False))
    reason = vision.offer(store, settings, email, att)["reason"]
    assert "No model in LM Studio can look at pictures" in reason and "Download OvisOCR2" in reason
    settings.vision_mode = "off"
    assert "turned off in Settings" in vision.offer(store, settings, email, att)["reason"]


# How long it takes, and asking first ---------------------------------------------------------------------------


def test_time_is_said_in_words():
    assert vision.duration(25) == "about 30 seconds"
    assert vision.duration(600) == "about 10 minutes"
    assert vision.duration(4500) == "about 1 hour 15 minutes"
    assert vision.offer_text(3, 1800) == "Read 3 pages with the vision model as well: about 30 minutes on this computer."


def _can_read(monkeypatch, model: str = "local-model") -> None:
    """As if a model that can see were loaded (one the tests don't serve)."""
    monkeypatch.setattr(vision, "available", lambda _s: True)
    monkeypatch.setattr(vision, "reading_model", lambda _s: model)


def _seconds_per_page(store, seconds: float) -> None:
    """As if this computer had read a page of another file in ``seconds``."""
    store.save_page_reading("earlier-file", 1, first="x", model_text="x", model="local-model", seconds=seconds, comparison="{}", sha256="s")


def _chat_model(monkeypatch, answer: str = "The receivable is 30,250 [1]."):
    asked = []

    def stream(_settings, messages, *, max_tokens, **_k):
        asked.append(messages[-1]["content"])
        yield answer

    monkeypatch.setattr(assistant, "llm_active", lambda _s: True)
    monkeypatch.setattr(assistant, "context_length", lambda _s: 16384)
    monkeypatch.setattr(assistant, "chat_with_tools", lambda *_a, **_k: (_ for _ in ()).throw(assistant.ToolsUnsupported("no tools")))
    monkeypatch.setattr(assistant, "stream_text", stream)
    monkeypatch.setattr(assistant, "complete_text", lambda *_a, **_k: "Plan: none.\nSQL: NONE")
    _can_read(monkeypatch)
    return asked


def test_a_long_read_is_offered_with_the_time_it_would_take(scan, store, settings, monkeypatch):
    asked = _chat_model(monkeypatch)
    monkeypatch.setattr(vision, "transcribe", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("read without asking")))
    _seconds_per_page(store, 600)
    events = list(assistant.answer_stream(store, settings, "What is the accounts receivable for 2026?", email_id=scan.id))
    [offer] = [event for event in events if event["type"] == "vision"]
    assert [event["type"] for event in events][-2:] == ["vision", "done"]
    assert offer["email_id"] == scan.id and offer["n"] == 1 and offer["pages"] == 1 and offer["estimate"] == 600
    assert offer["question"] == "What is the accounts receivable for 2026?"
    assert "balance sheet.pdf has 1 page the vision model could read too, beside OCR." in offer["text"]
    assert "about 10 minutes on this computer" in offer["text"]
    assert "30,256" in asked[-1], "meanwhile the answer comes from OCR's reading"


def test_a_quick_read_happens_while_the_question_waits(scan, store, settings, monkeypatch):
    asked = _chat_model(monkeypatch)
    monkeypatch.setattr(vision, "transcribe", lambda *_a, **_k: BALANCE)
    _seconds_per_page(store, 8)
    events = list(assistant.answer_stream(store, settings, "What is the accounts receivable for 2026?", email_id=scan.id))
    assert not [event for event in events if event["type"] == "vision"]
    assert "Reading balance sheet.pdf with local-model (about 10 seconds)" in [e["text"] for e in events if e["type"] == "step"]
    assert "[Read two ways, by OCR and by the vision model" in asked[-1] and "Line: Accounts Receivable | 2026: 30,250" in asked[-1]
    checks = [item["text"] for event in events if event["type"] == "check" for item in event["items"]]
    assert "30,250 was read from the page by the vision model only (OCR read 30,256): check it against the file." in checks


def test_in_ask_mode_even_a_quick_read_waits_for_a_click(scan, store, settings, monkeypatch):
    _chat_model(monkeypatch)
    monkeypatch.setattr(vision, "transcribe", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("read without asking")))
    settings.vision_mode = "ask"
    _seconds_per_page(store, 8)
    events = list(assistant.answer_stream(store, settings, "What is the accounts receivable for 2026?", email_id=scan.id))
    assert [event for event in events if event["type"] == "vision"]


def test_the_answer_check_flags_a_figure_only_the_model_read():
    page = vision.merged_page(OCR_TEXT, BALANCE, vision.compare(OCR_TEXT, vision.page_text(BALANCE)), first_name="OCR", model=MODEL)
    review = answer_check.review("Receivables were $30,250 and cash $12,400 [1].", material=[], files=[("balance sheet.pdf", page)])
    assert "$30,250 was read from the page by the vision model only (OCR read 30,256): check it against the file." in review.checks
    assert not [check for check in review.checks if "12,400" in check], "a figure both readings have is confirmed"


# The overnight run -----------------------------------------------------------------------------------------------


def test_the_overnight_run_reads_waiting_scans_within_its_time(scan, store, settings, monkeypatch):
    _can_read(monkeypatch)
    read = []
    monkeypatch.setattr(vision, "transcribe", lambda *_a, **_k: read.append(1) or BALANCE)
    assert vision.read_waiting(store, settings, minutes=0).pages == 0, "starting CloseDesk reads no pages"
    assert vision.read_waiting(store, settings, minutes=1).pages == 0, "a page of unknown length isn't started in a minute"
    _seconds_per_page(store, 900)
    assert vision.read_waiting(store, settings, minutes=10).pages == 0, "a 15-minute page doesn't fit in 10"
    result = vision.read_waiting(store, settings, minutes=30)
    assert result.pages == 1 and read == [1]
    assert vision.read_waiting(store, settings, minutes=30).pages == 0, "a page read once isn't read again"
    settings.vision_mode = "ask"
    other = _ingest_scan(store, settings, monkeypatch, subject="Second scan")
    assert vision.read_waiting(store, settings, minutes=30).pages == 0, "in ask mode nothing is read unasked"
    assert other.id


def test_process_new_mail_reads_only_pages_this_computer_reads_quickly(store, settings, monkeypatch):
    from controller_inbox import overnight

    given = []
    monkeypatch.setattr(overnight, "run_overnight", lambda *_a, vision_minutes=None, **_k: given.append(vision_minutes) or {})
    monkeypatch.setattr(web.ProcessJob, "start", lambda self, target, **_kw: target(lambda *_a: None) is not None)
    client = TestClient(web.create_app(settings, store))
    client.post("/process", follow_redirects=False)
    client.post("/api/process", headers=PAGE)
    assert given == [1.0, 1.0], "a minute: only a computer that reads a page in seconds reads any"


# The two dashboards ----------------------------------------------------------------------------------------------


def _wait_for_job(client: TestClient, headers=PAGE) -> dict:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        state = client.get("/process/status", headers=headers).json()
        if state["state"] != "running":
            return state
        time.sleep(0.05)
    raise AssertionError("the read didn't finish")


def test_the_file_page_offers_the_read_and_shows_both_readings(scan, store, settings, seeing):
    client = TestClient(web.create_app(settings, store))
    page = client.get(f"/inbox/{scan.id}/files/1")
    assert "Read with the vision model too" in page.text and 'data-action="vision-read"' in page.text
    assert client.get(f"/inbox/{scan.id}/files/1/vision").json()["pages"] == [1]
    assert client.post(f"/inbox/{scan.id}/files/1/vision").status_code == 403, "only CloseDesk's own page starts a read"

    started = client.post(f"/inbox/{scan.id}/files/1/vision", headers=PAGE).json()
    assert started["started"] and started["pages"] == [1]
    done = _wait_for_job(client)
    assert done["state"] == "done" and done["result"]["kind"] == "vision" and done["result"]["pages"] == 1
    assert done["result"]["href"] == f"/inbox/{scan.id}/files/1" and "Ask again" in done["result"]["message"]

    page = client.get(f"/inbox/{scan.id}/files/1")
    assert "Pages read two ways" in page.text and "<mark>30,256</mark>" in page.text and "<mark>30,250</mark>" in page.text
    assert "Every page that needed it has been read both ways" in page.text
    again = client.post(f"/inbox/{scan.id}/files/1/vision?again=1", headers=PAGE).json()
    assert again["started"] and again["pages"] == [1]
    assert _wait_for_job(client)["state"] == "done" and len(seeing.calls) == 2


def test_the_workspace_file_view_gets_the_offer_and_the_readings_as_data(scan, store, settings, seeing):
    client = TestClient(web.create_app(settings, store))
    data = client.get(f"/api/mail/{scan.id}/files/1", headers=PAGE).json()
    assert data["vision"]["offer"]["pages"] == [1] and data["vision"]["readings"] == []
    started = client.post(f"/api/mail/{scan.id}/files/1/vision", headers=PAGE).json()
    assert started["started"]
    assert client.post(f"/api/mail/{scan.id}/files/1/vision", headers=PAGE).status_code in {200, 409}
    _wait_for_job(client)
    data = client.get(f"/api/mail/{scan.id}/files/1", headers=PAGE).json()
    [reading] = data["vision"]["readings"]
    assert reading["page"] == 1 and reading["marks_model"] == ["30,250"] and reading["first_text"].startswith("BALANCE SHEET")
    assert "Line: Accounts Receivable | 2026: 30,250" in "\n".join(part["text"] for part in data["parts"])
    assert client.post(f"/api/mail/{scan.id}/files/9/vision", headers=PAGE).status_code == 404


def test_a_read_isnt_started_while_another_job_runs(scan, store, settings, seeing, monkeypatch):
    client = TestClient(web.create_app(settings, store))
    monkeypatch.setattr(web.ProcessJob, "start", lambda self, target, **_kw: False)
    for path in (f"/inbox/{scan.id}/files/1/vision", f"/api/mail/{scan.id}/files/1/vision"):
        busy = client.post(path, headers=PAGE)
        assert busy.status_code == 409 and "busy" in busy.json()["message"]


def test_setup_saves_the_choice_across_restarts(store, settings):
    client = TestClient(web.create_app(settings, store))
    page = client.get("/settings")
    assert 'name="mode" value="ask"' in page.text or "vision" in page.text
    response = client.post("/settings/vision", data={"mode": "ask"}, headers={"Origin": "http://testserver"}, follow_redirects=False)
    assert response.status_code in {303, 302}
    assert settings.vision_mode == "ask" and store.get_state("vision_mode") == "ask"
    fresh = type(settings)(data_dir=settings.data_dir, inbox_dir=settings.inbox_dir, _env_file=None)
    vision.apply_saved_mode(fresh, store)
    assert fresh.vision_mode == "ask"
    with pytest.raises(ValueError):
        vision.save_mode(settings, store, "always")


# What the review found ----------------------------------------------------------------------------------------


def test_account_and_routing_numbers_the_model_reads_are_masked(scan, store, settings, seeing):
    seeing.page = BALANCE + "\nRemit to account number 123456789, routing number 021000021.\n"
    _read(store, settings, scan.id)
    att = store.get_email(scan.id).attachments[0]
    [row] = store.page_readings(att.id, att.sha256).values()
    for text in (row["model_text"], att.extracted_text, json.dumps(vision.readings_json({1: row}))):
        assert "123456789" not in text and "021000021" not in text
    assert "6789" in row["model_text"]


def test_a_reading_that_stops_early_doesnt_hide_the_rest_of_the_page():
    first = "\n".join(f"Line {n} | Amount: {1000 + 37 * n:,}.00" for n in range(1, 31))
    part = "| Line | Amount |\n|---|---|\n| Line 1 | 1,037.00 |\n| Line 2 | 1,074.00 |\n"
    comparison = vision.compare(first, vision.page_text(part))
    assert (comparison.figures, comparison.confirmed, comparison.first_figures) == (2, 2, 30)
    assert comparison.choice == "first", "two figures of thirty is not the page"


def test_when_the_models_reading_is_shown_what_only_ocr_read_is_kept_under_it():
    extra = OCR_TEXT + "\nNote: deposit of 4,750.00 held in escrow"
    comparison = vision.compare(extra, vision.page_text(BALANCE))
    page = vision.merged_page(extra, BALANCE, comparison, first_name="OCR", model=MODEL)
    assert comparison.choice == "model" and page.endswith("[Read only by OCR: 4,750.00]")


def test_a_reading_cut_off_at_the_length_limit_is_not_kept(scan, store, settings, monkeypatch):
    settings.llm = None

    class CutShort(FakeVisionServer):
        def __call__(self, request):
            response = super().__call__(request)
            if request.url.path.endswith("/chat/completions"):
                body = response.content.decode().replace('"finish_reason": "stop"', '"finish_reason": "length"')
                return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)
            return response

    _serve(monkeypatch, CutShort())
    result = _read(store, settings, scan.id)
    assert result.pages == 0 and "limit before the end of the page" in result.failed[0]
    att = store.get_email(scan.id).attachments[0]
    assert store.page_readings(att.id) == {} and store.page_failures(att.id, att.sha256) == {1: 1}


def test_a_blank_page_is_read_as_blank_not_failed(scan, store, settings, monkeypatch):
    _can_read(monkeypatch)
    monkeypatch.setattr(vision, "transcribe", lambda *_a, **_k: (_ for _ in ()).throw(vision.Blank("nothing")))
    assert _read(store, settings, scan.id).pages == 1
    shown = store.get_email(scan.id).attachments[0].extracted_text
    assert "no figures to compare. Shown: OCR's reading" in shown and "30,256" in shown


def test_a_page_that_keeps_failing_is_left_for_the_user_and_the_night_moves_on(store, settings, monkeypatch):
    first = _ingest_scan(store, settings, monkeypatch, subject="Older scan")
    second = _ingest_scan(store, settings, monkeypatch, subject="Newer scan")
    _can_read(monkeypatch)
    bad = store.get_email(second.id).attachments[0].id
    read = []

    def flaky(store_, settings_, email, att, data, pages, **kw):
        if att.id == bad:
            store.note_page_failure(att.id, pages[0], sha256=att.sha256, error="model crashed")
            return vision.Result(failed=["page 1: model crashed"])
        read.append(att.id)
        return vision.Result(pages=1, seconds=60)

    monkeypatch.setattr(vision, "read_pages", flaky)
    _seconds_per_page(store, 60)
    vision.read_waiting(store, settings, minutes=30)
    assert read == [store.get_email(first.id).attachments[0].id], "one failing file doesn't stop the run"
    vision.read_waiting(store, settings, minutes=30)
    assert store.page_failures(bad) == {1: 2}
    att = store.get_email(second.id).attachments[0]
    data = agent.original_file(settings, store.get_email(second.id), att).read_bytes()
    assert vision.unread_pages(store, att, data) == [], "after two failures it isn't tried unasked"
    assert vision.unread_pages(store, att, data, retry_failed=True) == [1], "but the file's page still offers it"


def test_a_file_kept_under_the_same_name_but_different_isnt_read(scan, store, settings, seeing):
    email = store.get_email(scan.id)
    att = email.attachments[0]
    path = agent.original_file(settings, email, att)
    path.write_bytes(_scan_pdf(2))  # another file of that name, from a zip beside it
    assert vision.original_bytes(settings, email, att) is None
    assert vision.files_to_read(store, settings, email) == []
    assert "wasn't kept" in vision.offer(store, settings, email, att)["reason"]
    result = vision.read_pages(store, settings, email, att, path.read_bytes(), [1])
    assert result.pages == 0 and seeing.calls == []


def test_a_file_read_both_ways_is_summarized_once(scan, store, settings, seeing):
    _read(store, settings, scan.id)
    att = store.get_email(scan.id).attachments[0]
    assert (scan.id, att.id) in store.files_to_summarize(min_chars=10, limit=10)
    store.save_file_summary(att.id, agent.summary_key(att), "A balance sheet.", model=MODEL)
    assert (scan.id, att.id) not in store.files_to_summarize(min_chars=10, limit=10), "its key is the shown text's"
    assert agent.overnight_summary(store, att) == "A balance sheet." or len(att.extracted_text) < agent.SUMMARY_MIN_CHARS


def test_a_section_name_with_a_number_counts_once():
    ledger = (
        "| | Amount |\n|---|---|\n| 6100 Office Supplies | |\n| Paper | 120.50 |\n| Toner | 310.00 |\n| Pens | 45.25 |\n"
        "| Total 6100 | 475.75 |\n"
    )
    page = vision.page_text(ledger)
    assert page.count("6100 Office Supplies") == 5, "the section row, then once on each row in it"
    first = "6100 Office Supplies\nPaper 120.50\nToner 310.00\nPens 45.25\nTotal 6100 475.75"
    comparison = vision.compare(first, page)
    assert comparison.figures == comparison.confirmed == comparison.first_figures == 6
    assert comparison.only_model == []


def test_figures_read_differently_are_paired_with_the_closest_one():
    pairs, model_left, first_left = vision._pairs(
        vision.Counter({vision.Decimal("1246.00"): 1, vision.Decimal("1200.00"): 1}),
        vision.Counter({vision.Decimal("1206.00"): 1, vision.Decimal("1240.00"): 1}),
    )
    assert sorted(pairs) == [(vision.Decimal("1200.00"), vision.Decimal("1206.00")), (vision.Decimal("1246.00"), vision.Decimal("1240.00"))]
    assert model_left == first_left == []


def test_reading_again_compares_with_the_first_reading_as_stored_now(scan, store, settings, seeing):
    _read(store, settings, scan.id)
    att = store.get_email(scan.id).attachments[0]
    with store.connect() as conn:  # a reader update read the scan better
        conn.execute("UPDATE attachments SET extracted_text = replace(extracted_text, '30,256', '30,250') WHERE id = ?", (att.id,))
    _read(store, settings, scan.id)
    [row] = store.page_readings(att.id, att.sha256).values()
    assert "30,256" not in row["first"] and json.loads(row["comparison"])["confirmed"] == 8


def test_the_note_after_the_last_page_stays_after_it():
    text = f"[page 1]\n{OCR_TEXT}\n\n[CloseDesk read the first 300 of 412 pages.]"
    assert vision.page_bodies(text) == [(1, OCR_TEXT)]
    row = {"first": OCR_TEXT, "model_text": BALANCE, "model": MODEL, "comparison": "{}"}
    shown = vision.shown_text(text, {1: row})
    assert shown.endswith("\n\n[CloseDesk read the first 300 of 412 pages.]") and "Shown: the vision model's reading" in shown
    assert vision.shown_text(shown, {1: row}) == shown


def test_a_pdf_without_page_marks_gets_each_page_read_after_its_note():
    saved = json.dumps({**vision.compare("", vision.page_text(BALANCE)).to_dict(), "first_name": "OCR", "kind": "unmarked"})
    rows = {page: {"first": "", "model_text": BALANCE, "model": MODEL, "comparison": saved} for page in (1, 2)}
    shown = vision.shown_text("[extraction error: broken xref]", rows)
    assert shown.startswith("[extraction error: broken xref]\n\n[page 1]\n")
    assert "\n\n[page 2]\n" in shown and shown.count("found no text on this page") == 2
    assert vision.shown_text(shown, rows) == shown


def test_a_stored_comparison_that_cant_be_read_doesnt_break_loading_mail():
    for broken in ("null", "[]", "{not json", None):
        row = {"first": OCR_TEXT, "model_text": BALANCE, "model": MODEL, "comparison": broken}
        assert "[Read two ways" in vision.shown_text(f"[page 1]\n{OCR_TEXT}", {1: row})
        assert vision.readings_json({1: row})[0]["page"] == 1 and vision.side_by_side({1: row})[0]["page"] == 1


def test_when_ocrs_reading_is_shown_the_models_differing_figure_is_still_flagged():
    first = vision.page_text(BALANCE)
    wrong = BALANCE.replace("| Cash | 12,400 |", "| Cash | 12,900 |")
    comparison = vision.compare(first, vision.page_text(wrong), ocr=False)
    page = vision.merged_page(first, wrong, comparison, first_name="the PDF's text", model=MODEL)
    assert comparison.choice == "first" and "(the PDF's text / the vision model): 12,400 / 12,900" in page
    assert vision.unconfirmed(page) == {vision.Decimal("12900"): "the PDF's text read 12,400"}


def test_marks_never_split_a_longer_figure():
    html = vision._marked("Qty 100 at 100.25; 1,250,000; (1,250) and 1,250", {"100", "1,250", "(1,250)"})
    assert html == "Qty <mark>100</mark> at 100.25; 1,250,000; <mark>(1,250)</mark> and <mark>1,250</mark>"


def test_the_chat_offers_nothing_for_a_question_not_about_the_file(scan, store, settings, monkeypatch):
    _chat_model(monkeypatch, answer="Maya Chen is at maya@taz.com [1].")
    _seconds_per_page(store, 600)
    events = list(assistant.answer_stream(store, settings, "Who is Maya Chen and how do I reach her?", email_id=scan.id))
    assert not [event for event in events if event["type"] == "vision"]


def test_the_chat_offers_nothing_while_a_read_is_running(scan, store, settings, monkeypatch):
    _chat_model(monkeypatch)
    _seconds_per_page(store, 600)
    monkeypatch.setattr(vision, "_reading", 1)
    events = list(assistant.answer_stream(store, settings, "What is the accounts receivable for 2026?", email_id=scan.id))
    assert not [event for event in events if event["type"] == "vision"]


def test_the_offer_comes_with_an_overnight_summary_too(scan, store, settings, monkeypatch):
    _chat_model(monkeypatch)
    _seconds_per_page(store, 600)
    att = store.get_email(scan.id).attachments[0]
    monkeypatch.setattr(assistant.agent, "summary_request", lambda _ws, _q: (att, "A balance sheet as of October 31."))
    events = list(assistant.answer_stream(store, settings, "Summarize the balance sheet file", email_id=scan.id))
    assert [event["type"] for event in events][-2:] == ["vision", "done"]


def test_a_budget_too_small_for_one_page_doesnt_look_through_the_mail(scan, store, settings, monkeypatch):
    _can_read(monkeypatch)
    monkeypatch.setattr(vision, "files_to_read", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("looked")))
    assert vision.read_waiting(store, settings, minutes=0).pages == 0
    _seconds_per_page(store, 300)
    assert vision.read_waiting(store, settings, minutes=1).pages == 0


def test_a_read_can_be_stopped_between_pages(store, settings, monkeypatch, seeing):
    email = _ingest_scan(store, settings, monkeypatch, pages=3)
    asked = []
    result = _read_stopping(store, settings, email.id, asked)
    assert result.pages == 1 and result.stopped and "Stopped as asked" in vision.result_text(result)
    client = TestClient(web.create_app(settings, store))
    assert client.post("/api/process/stop", headers=PAGE).json() == {"ok": True, "stopping": False}, "nothing running"


@pytest.mark.parametrize("how", ["chat", "job"])
def test_a_page_whose_read_was_stopped_is_not_counted_as_failed(store, settings, monkeypatch, seeing, how):
    """Two failures leave a page out for good: pressing Stop twice isn't the page failing."""
    email = _ingest_scan(store, settings, monkeypatch, pages=2)
    att = email.attachments[0]
    data = agent.original_file(settings, email, att).read_bytes()
    asked = []
    for _time in range(2):
        handle, stop = local_llm.HangUp(), []

        def hung_up_on(*_args, **_kwargs):
            asked.append(1)
            handle.now() if how == "chat" else stop.append(True)
            raise RuntimeError("the connection was closed")

        monkeypatch.setattr(vision, "transcribe", hung_up_on)
        with local_llm.hanging_up(handle):
            result = vision.read_pages(store, settings, email, att, data, [1, 2], should_stop=lambda: bool(stop))  # noqa: B023 - called now
        assert result.stopped and not result.failed and not result.pages
    assert len(asked) == 2, "the next page isn't tried once stopped"
    assert vision.unread_pages(store, att, data) == [1, 2]


def _read_stopping(store, settings, email_id, asked):
    email = store.get_email(email_id)
    att = email.attachments[0]
    data = agent.original_file(settings, email, att).read_bytes()
    return vision.read_pages(
        store, settings, email, att, data, [1, 2, 3],
        on_progress=lambda i, _k, _n: asked.append(i), should_stop=lambda: len(store.page_readings(att.id)) >= 1,
    )


def test_the_job_says_what_it_is_reading_and_can_be_told_to_stop():
    job = web.ProcessJob()
    gate = __import__("threading").Event()
    assert job.start(lambda progress: gate.wait(5) and {"kind": "vision"}, about={"kind": "vision", "email_id": "e1", "n": 2})
    state = job.snapshot()
    assert state["about"] == {"kind": "vision", "email_id": "e1", "n": 2} and state["stopping"] is False
    assert job.request_stop() and job.snapshot()["stopping"] and job.stopping
    gate.set()
    deadline = time.monotonic() + 30
    while job.snapshot()["state"] == "running" and time.monotonic() < deadline:
        time.sleep(0.02)
    assert job.snapshot()["state"] == "done" and not job.request_stop()


def test_a_reading_that_loops_on_one_line_is_stopped_and_kept_without_the_loop(settings, monkeypatch):
    """Greedy decoding can fall into writing an empty table row until the token limit: on a laptop, many minutes."""
    settings.llm = None
    looping = BALANCE + "| | | |\n" * 300

    class Loops(FakeVisionServer):
        def __call__(self, request):
            response = super().__call__(request)
            if request.url.path.endswith("/chat/completions"):
                body = response.content.decode().replace('"finish_reason": "stop"', '"finish_reason": "length"')
                return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)
            return response

    _serve(monkeypatch, Loops(page=looping))
    seen = []
    text = vision.transcribe(settings, b"png", on_piece=seen.append)
    assert text == BALANCE.strip(), "the rows read stay, the loop goes"
    assert seen[-1] < len(looping) / 2, "the reading stopped soon after the loop began"
    assert vision.trim_loop("| a | 1 |\n" + "| x | 9 |\n" * 20 + "| x |") == ("| a | 1 |\n| x | 9 |", True)
    assert vision.trim_loop("| a | 1 |\n| | |\n| | |\n| b | 2 |")[1] is False, "a few blank rows are the page's"


# What the second look at the fixes found ----------------------------------------------------------------------


def test_account_numbers_in_the_models_tables_are_masked_and_the_table_keeps_its_cells():
    markdown = (
        "| Field | Value |\n|---|---|\n| Account Number | 123456789012 |\n| Routing | 021000021 |\n"
        "**Account No.** 987654321098\n| GL Account | 1200 |\n"
    )
    masked = vision.mask_secrets(markdown)
    assert "123456789012" not in masked and "021000021" not in masked and "987654321098" not in masked
    assert "| Account Number | ****9012 |" in masked and "| Routing | ****0021 |" in masked
    assert "| GL Account | 1200 |" in masked, "a four-digit GL account is not a bank account"
    page = vision.page_text(masked)
    assert "Field: Account Number | Value: ****9012" in page and "Account No. ****1098" in page


def test_an_invoice_with_empty_line_rows_is_read_to_the_end():
    invoice = (
        "| Item | Qty | Amount |\n|---|---|---|\n| Paper | 10 | 45.00 |\n| Toner | 2 | 160.00 |\n" + "| | | |\n" * 12
        + "| Subtotal | | 205.00 |\n| Tax | | 16.40 |\n| Total | | 221.40 |\n"
    )
    assert not vision._looping(invoice) and vision.trim_loop(invoice) == (invoice, False)
    assert vision._looping("| a | 1 |\n" + "| | | |\n" * 31 + "|")


def test_a_loop_with_blank_lines_between_its_repeats_is_trimmed():
    text = "| a | 1 |\n" + "| x | 9 |\n\n" * 25
    assert vision._looping(text)
    assert vision.trim_loop(text) == ("| a | 1 |\n| x | 9 |", True)


def test_a_model_that_thought_until_its_budget_ran_out_failed_the_page_and_a_blank_reply_is_a_blank_page(scan, store, settings, monkeypatch):
    settings.llm = None

    class Replies(FakeVisionServer):
        def __init__(self, delta, finish):
            super().__init__()
            self.delta, self.finish = delta, finish

        def __call__(self, request):
            if not request.url.path.endswith("/chat/completions"):
                return super().__call__(request)
            self.calls.append(json.loads(request.content))
            events = [{"choices": [{"delta": self.delta}]}, {"choices": [{"delta": {}, "finish_reason": self.finish}]}]
            body = "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    _serve(monkeypatch, Replies({"reasoning_content": "Let me look at every row. " * 50}, "length"))
    result = _read(store, settings, scan.id)
    att = store.get_email(scan.id).attachments[0]
    assert result.pages == 0 and result.failed and store.page_failures(att.id, att.sha256) == {1: 1}
    local_llm._status_cache.clear()
    _serve(monkeypatch, Replies({"content": "  "}, "stop"))
    assert _read(store, settings, scan.id).pages == 1
    assert store.page_readings(att.id, att.sha256)[1]["model_text"] == ""


def test_questions_about_a_files_contents_are_told_apart_from_others():
    about = ["What does this say?", "What's in the picture?", "What does the receipt show?", "What date is on the bill?",
             "Total for October?", "How much is owed to Acme?", "Is 4,750.00 the deposit?"]
    other = ["Draft a reply saying I'll call at 3pm", "Who is Maya Chen and how do I reach her?", "Is this urgent?"]
    assert all(assistant._ABOUT_FILES.search(question) for question in about)
    assert not any(assistant._ABOUT_FILES.search(question) for question in other)


def test_a_reading_of_a_page_with_no_mark_in_the_text_is_still_shown():
    rows = {
        1: {"first": OCR_TEXT, "model_text": BALANCE, "model": MODEL, "comparison": json.dumps({"kind": "pdf"})},
        21: {"first": "", "model_text": BALANCE, "model": MODEL, "comparison": json.dumps({"kind": "pdf"})},
    }
    shown = vision.shown_text(f"[page 1]\n{OCR_TEXT}", rows)
    assert "\n\n[page 21]\n" in shown and vision.shown_text(shown, rows) == shown


def test_a_reading_that_loops_across_one_line_is_stopped_too(settings, monkeypatch):
    """Seen on a scanned income statement: a table row begun, then empty cells for 6,000 tokens (30 minutes)."""
    settings.llm = None
    _serve(monkeypatch, FakeVisionServer(page="| Larkspur Outdoor Supply Co. |" + "  |" * 3000))
    seen = []
    with pytest.raises(vision.CutOff, match="stuck repeating itself"):  # nothing usable: a failure, tried again later
        vision.transcribe(settings, b"png", on_piece=seen.append)
    assert seen[-1] < 2500, "stopped within a few hundred tokens, not at the limit"
    assert vision.trim_loop("Total sales | 41,400\n| Region |" + " |" * 80) == ("Total sales | 41,400\n| Region |", True)
    assert not vision._looping("| a | b |\n|---|---|\n| x |" + "  |" * 30), "a wide row of blank cells is a row"


def test_a_tables_second_heading_line_names_the_columns_under_a_spanning_heading():
    """A markdown table has one heading line: the model writes "Revenue Recognized" over an empty cell and puts
    Oct-26, Nov-26 on the first row. Joined, each figure is named by its month (100% of the cells of a scanned
    depreciation schedule read right, from 46%)."""
    markdown = (
        "| Customer | Service Term | | Revenue Recognized | | |\n|---|---|---|---|---|---|\n"
        "| | Start | End | Oct-26 | Nov-26 | Dec-26 |\n| Alpine Ridge | 10/01/25 | 09/30/27 | 400.00 | 400.00 | 400.00 |\n"
    )
    page = vision.page_text(markdown)
    assert "Customer | Service Term Start | Service Term End | Revenue Recognized Oct-26 | Revenue Recognized Nov-26" in page
    assert "Customer: Alpine Ridge | Service Term Start: 10/01/25" in page and "Revenue Recognized Dec-26: 400.00" in page
    years = "| | Month of October | | Year to Date | |\n|---|---|---|---|---|\n| | 2026 | 2025 | 2026 | 2025 |\n| Net sales | 9,100 | 8,700 | 88,000 | 81,500 |\n"
    assert "Line: Net sales | Month of October 2026: 9,100 | Month of October 2025: 8,700 | Year to Date 2026: 88,000" in vision.page_text(years)
    second_table = "| Voucher | Vendor | Amount |\n|---|---|---|\n| GL Acct | Account Name | Vouchers |\n| 6200 | Utilities | 12 |\n"
    assert "Voucher | Vendor | Amount" in vision.page_text(second_table), "another table's headings fill no gap: left as a row"


def test_a_page_the_model_loops_on_is_read_once_more_with_sampling(settings, monkeypatch):
    """Greedy first (it copies figures most faithfully); a loop is read again the way Qwen recommends sampling."""
    settings.llm = None

    class LoopsWhenGreedy(FakeVisionServer):
        def __call__(self, request):
            if request.url.path.endswith("/chat/completions"):
                self.page = BALANCE if json.loads(request.content).get("presence_penalty") else "| Larkspur |" + "  |" * 3000
            return super().__call__(request)

    server = LoopsWhenGreedy()
    _serve(monkeypatch, server)
    assert vision.transcribe(settings, b"png") == BALANCE.strip()
    greedy, sampled = server.calls
    assert greedy["temperature"] == 0.0 and "presence_penalty" not in greedy
    assert {key: sampled[key] for key in vision.RETRY_SAMPLING} == vision.RETRY_SAMPLING


def test_headings_with_an_extra_blank_at_the_left_are_lined_up_with_the_figures():
    """Seen on a scanned income statement: the heading lines have one more blank cell at the left than the rows,
    so every amount sat under the heading to its right."""
    markdown = (
        "| | | Month of October | | |\n|---|---|---|---|---|\n| | | 2026 | % of Sales | 2025 |\n"
        "| 4010 Wholesale | 1,084,215.40 | 62.4% | 942,118.75 |\n| 4020 Retail | 412,880.00 | 23.8% | 401,550.00 |\n"
    )
    page = vision.page_text(markdown)
    assert "Line: 4010 Wholesale | Month of October 2026: 1,084,215.40 | Month of October % of Sales: 62.4% | Month of October 2025: 942,118.75" in page


def test_html_tables_with_merged_cells_are_read_like_markdown_ones():
    """Document models (OvisOCR2) write tables as HTML, merged headings and all; markdown can't hold them."""
    html = (
        '<table><tr><th rowspan="2">Customer</th><th colspan="2">Service Term</th><th colspan="2">Revenue Recognized</th></tr>'
        "<tr><th>Start</th><th>End</th><th>Oct-26</th><th>Nov-26</th></tr>"
        '<tr><td rowspan="2">West</td><td>10/01/25</td><td>09/30/27</td><td>400.00</td><td>400.00</td></tr>'
        "<tr><td>11/01/25</td><td>10/31/27</td><td>250.00</td><td>250.00</td></tr>"
        '<tr><td colspan="3">Total</td><td>650.00</td><td>650.00</td></tr></table>\n'
        '<img src="images/bbox_10_20_300_400.jpg" />'
    )
    page = vision.page_text("# Deferred revenue\n" + html)
    assert "Customer | Service Term Start | Service Term End | Revenue Recognized Oct-26 | Revenue Recognized Nov-26" in page
    assert page.count("Customer: West |") == 2, "a label merged down the rows names each of them"
    assert "Customer: Total | Service Term Start: not listed" in page, "a merged body cell isn't repeated across"
    assert "bbox" not in page
    [table] = table_lookup.tables_in("[page 1]\n" + page)
    assert table_lookup.verify(table).matched == 2 and not table_lookup.verify(table).mismatched
    [block] = vision.markdown_blocks(html)
    assert block["header"][3] == "Revenue Recognized Oct-26" and block["rows"][-1][:2] == ["Total", ""]
    assert vision.page_text("<table><tr><td>Cash</td><td>1,200.00</td></tr></table>").count("1,200.00") == 1


def test_a_heading_ocr_writes_on_every_row_counts_once_when_choosing_the_reading():
    """OCR's text of a ledger names the account in every cell, so its number is there three times a row; the model
    has it once, as printed. The model's reading has every other figure OCR has, so it is shown."""
    amounts = [(f"{1000 + 37 * n:,}.00", f"{5000 + 91 * n:,}.00") for n in range(10)]
    first = "\n".join(
        f"10/{n + 1:02d}/2026 Payroll | Num 6100 Salaries: not listed | Debit 6100 Salaries: {debit} | Balance 6100 Salaries: {balance}"
        for n, (debit, balance) in enumerate(amounts)
    )
    model = "| Date | Debit | Balance |\n|---|---|---|\n| 6100 Salaries | | |\n" + "\n".join(
        f"| 10/{n + 1:02d}/2026 | {debit} | {balance} |" for n, (debit, balance) in enumerate(amounts)
    )
    comparison = vision.compare(first, vision.page_text(model))
    assert comparison.first_figures == 50 and comparison.confirmed == 21, "6100 thirty times in OCR's text, once in the model's"
    assert (comparison.first_kinds, comparison.confirmed_kinds) == (21, 21) and comparison.choice == "model"
    assert vision.Comparison.from_dict(comparison.to_dict()) == comparison


def test_titles_written_into_an_html_table_come_out_above_it_and_sections_stay_out_of_the_headings():
    """As OvisOCR2 writes a report: the titles across the table, a blank row, headings in plain cells (dates among
    them), then sections."""
    html = (
        '<table border=1><tr><td colspan="4">Larkspur Outdoor Supply Co.</td></tr>'
        '<tr><td colspan="4">13-Week Cash Flow Forecast</td></tr><tr><td></td><td></td><td></td><td></td></tr>'
        '<tr><td rowspan="2">Cash Flow Item</td><td>Wk 1</td><td>Wk 2</td><td>13-Week</td></tr>'
        "<tr><td>10/09/26</td><td>10/16/26</td><td>Total</td></tr>"
        '<tr><td colspan="4">Operating Receipts</td></tr>'
        "<tr><td>Customer collections</td><td>377,897</td><td>386,220</td><td>764,117</td></tr>"
        '<tr><td>ASSETS</td><td></td><td></td><td></td></tr>'
        "<tr><td>Cash</td><td>1,000</td><td>2,000</td><td>3,000</td></tr></table>"
    )
    page = vision.page_text(html)
    assert page.startswith("[notes]\nLarkspur Outdoor Supply Co.\n13-Week Cash Flow Forecast\n\n[table]\n")
    assert "\nCash Flow Item | Wk 1 10/09/26 | Wk 2 10/16/26 | 13-Week Total\nGroup: Operating Receipts\n" in page
    assert "Cash Flow Item: Customer collections | Wk 1 10/09/26: 377,897" in page
    assert "Group: ASSETS" in page and "Cash Flow Item: Cash | Wk 1 10/09/26: 1,000" in page
    # Without a heading row under them, rows of one label are the table's own (sections), not titles.
    plain = vision.page_text('<table><tr><td colspan="2">Revenue</td></tr><tr><td>Sales</td><td>1,200.00</td></tr></table>')
    assert "[notes]" not in plain and "Revenue" in plain.split("[table]", 1)[1]


# A model made for reading pages --------------------------------------------------------------------------------

OVIS = "ath-maas_ovisocr2"
# OvisOCR2 writes tables in HTML, merged cells and all.
OVIS_PAGE = """# BALANCE SHEET

<table><tr><td rowspan="2"></td><td colspan="2">October 31</td></tr><tr><td>2026</td><td>2025</td></tr>
<tr><td>Cash</td><td>12,400</td><td>9,800</td></tr>
<tr><td>Accounts Receivable</td><td>30,250</td><td>28,000</td></tr>
<tr><td>Less: Allowance for Doubtful Accounts</td><td>(1,250)</td><td>(1,000)</td></tr>
<tr><td>Total Current Assets</td><td>41,400</td><td>36,800</td></tr></table>"""


class ReaderServer(FakeVisionServer):
    """LM Studio with a chat model loaded that can't see, and OvisOCR2 downloaded (loaded when a request names it)."""

    def __init__(self, *, jit: bool = True, **kw):
        super().__init__(OVIS_PAGE, **kw)
        self.jit = jit
        self.loads: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":  # with just-in-time loading off, only the loaded models
            return httpx.Response(200, json={"data": [{"id": MODEL}, *([{"id": OVIS}] if self.jit else [])]})
        if request.url.path == "/api/v1/models/load":
            self.loads.append(json.loads(request.content))
            return httpx.Response(200, json={"status": "loaded"})
        if request.url.path == "/api/v1/models":
            chat = {"type": "llm", "key": MODEL, "loaded_instances": [{"id": MODEL, "config": {"context_length": 16384}}],
                    "capabilities": {"vision": False, "reasoning": {"allowed_options": ["off", "on"], "default": "on"}}}
            reader = {"type": "llm", "key": OVIS, "loaded_instances": [], "capabilities": {"vision": True}}
            return httpx.Response(200, json={"models": [chat, reader]})
        return super().__call__(request)


@pytest.fixture
def reader_server(settings, monkeypatch) -> ReaderServer:
    server = ReaderServer()
    settings.llm = None
    _serve(monkeypatch, server)
    return server


def test_a_document_reader_in_lm_studio_reads_pages_its_own_way(settings, reader_server):
    status = check_model(settings)
    assert status.model == MODEL and not status.vision and status.vision_models == [OVIS]
    assert vision.reading_model(settings) == OVIS and vision.available(settings)
    reader = vision.reader_for(OVIS)
    assert reader.label.startswith("OvisOCR2") and vision.reader_for(MODEL) is vision.GENERAL
    text = vision.transcribe(settings, b"png")
    [call] = reader_server.calls
    assert call["model"] == OVIS, "the reader is named, so LM Studio loads it"
    assert call["messages"][-1]["content"][1]["text"] == vision.OVIS_PROMPT and call["max_tokens"] == reader.max_tokens
    assert "reasoning_effort" not in call, "the chat model's thinking options aren't sent to the reader"
    # Its tables are in HTML with no cell marked a heading: the title comes out above the table, and the merged
    # heading names each column it covers.
    page_text = vision.page_text(text)
    assert page_text.startswith("[heading]\nBALANCE SHEET\n\n[table]\nLine | October 31 2026 | October 31 2025\n")
    assert "Line: Accounts Receivable | October 31 2026: 30,250 | October 31 2025: 28,000" in page_text
    # It is shown the page in finer detail than a general model.
    page = _scan_pdf()
    general = Image.open(io.BytesIO(vision.render(page, "scan.pdf", 1)))
    finer = Image.open(io.BytesIO(vision.render(page, "scan.pdf", 1, reader=reader)))
    assert finer.width > general.width and max(finer.size) <= reader.max_side


def test_a_scan_is_read_by_the_document_reader_and_kept_under_its_name(scan, store, settings, reader_server):
    result = _read(store, settings, scan.id)
    assert (result.pages, result.shown_model, result.failed) == (1, 1, [])
    assert reader_server.calls[0]["model"] == OVIS
    shown = store.get_email(scan.id).attachments[0].extracted_text
    assert f"by OCR and by the vision model ({OVIS})" in shown and "Line: Accounts Receivable | October 31 2026: 30,250" in shown
    assert store.vision_seconds(OVIS), "its speed is timed under its own name"


def test_setup_shows_and_saves_the_model_that_reads_pages(store, settings, reader_server):
    client = TestClient(web.create_app(settings, store))
    page = client.get("/settings").text
    assert f"Pages are read by <b>{OVIS}</b>" in page and f'<option value="{OVIS}"' in page
    origin = {"Origin": "http://testserver"}
    client.post("/settings/vision", data={"mode": "auto", "model": OVIS}, headers=origin, follow_redirects=False)
    assert settings.vision_model == OVIS and store.get_state("vision_model") == OVIS
    fresh = type(settings)(data_dir=settings.data_dir, inbox_dir=settings.inbox_dir, _env_file=None)
    vision.apply_saved_mode(fresh, store)
    assert fresh.vision_model == OVIS
    client.post("/settings/vision", data={"mode": "auto", "model": "auto"}, headers=origin, follow_redirects=False)
    assert settings.vision_model == "" and vision.reading_model(settings) == OVIS
    # A model chosen in Setup that is gone from LM Studio reads nothing, rather than some other model; Setup says so
    # and keeps it chosen.
    settings.vision_model = "gemma-3-12b"
    assert vision.reading_model(settings) == "" and not vision.available(settings)
    page = client.get("/settings").text
    assert "The model chosen to read pages, <b>gemma-3-12b</b>, isn't in LM Studio now or can't look at pictures" in page
    assert '<option value="gemma-3-12b" selected>gemma-3-12b (can\'t read pages now)</option>' in page
    # Saving only the mode (the classic form without a model choice) keeps the model chosen.
    vision.save_mode(settings, store, "ask")
    assert settings.vision_model == "gemma-3-12b"


def test_with_vision_off_setup_still_says_which_model_would_read(store, settings, reader_server):
    vision.save_mode(settings, store, "off")
    assert vision.reading_model(settings) == ""
    page = TestClient(web.create_app(settings, store)).get("/settings").text
    assert f"When it's on, pages are read by <b>{OVIS}</b>" in page


def test_the_reader_is_loaded_with_room_for_a_page_once_and_never_taken_for_the_chat_model(scan, store, settings, reader_server, monkeypatch):
    _read(store, settings, scan.id)
    assert reader_server.loads == [{"model": OVIS, "context_length": 20480}], "loaded with room for a page and its reading"
    local_llm._status_cache.clear()

    def reader_loaded_first(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/models":
            reader = {"type": "llm", "key": OVIS, "loaded_instances": [{"id": OVIS, "config": {"context_length": 20480}}],
                      "capabilities": {"vision": True}}
            chat = {"type": "llm", "key": MODEL, "loaded_instances": [{"id": MODEL, "config": {"context_length": 16384}}],
                    "capabilities": {"vision": False}}
            return httpx.Response(200, json={"models": [reader, chat]})
        return reader_server(request)

    _serve(monkeypatch, reader_loaded_first)
    status = check_model(settings)
    assert status.model == MODEL and status.vision_models == [OVIS] and vision.reading_model(settings) == OVIS
    assert local_llm._pick_model("local-model", [OVIS], [OVIS]) == "", "a document reader alone is no chat model"


def test_lm_studio_without_just_in_time_loading_or_with_nothing_loaded(scan, store, settings, monkeypatch):
    settings.llm = None
    server = ReaderServer(jit=False)
    _serve(monkeypatch, server)
    assert vision.reading_model(settings) == OVIS, "CloseDesk has LM Studio load it"
    assert _read(store, settings, scan.id).pages == 1 and server.loads == [{"model": OVIS, "context_length": 20480}]
    # LM Studio can't load it (not enough memory): the read stops saying so, and no page is counted as failed.
    local_llm._status_cache.clear()
    local_llm._reader_failed.clear()
    refused = ReaderServer(jit=False)
    original = refused.__call__

    def no_memory(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/models/load":
            return httpx.Response(500, json={"error": "not enough memory"})
        return original(request)

    _serve(monkeypatch, no_memory)
    for _ in range(2):  # the second read isn't counted against the pages either, and LM Studio isn't asked again
        result = _read(store, settings, scan.id)
        assert result.pages == 0 and "couldn't load ath-maas_ovisocr2 with a 20,480-token context" in result.failed[0]
        assert not store.page_failures(scan.attachments[0].id)
    local_llm._status_cache.clear()

    def nothing_loaded(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": MODEL}, {"id": OVIS}]})
        if request.url.path == "/api/v1/models":
            chat = {"type": "llm", "key": MODEL, "loaded_instances": [], "capabilities": {"vision": False}}
            reader = {"type": "llm", "key": OVIS, "loaded_instances": [], "capabilities": {"vision": True}}
            return httpx.Response(200, json={"models": [chat, reader]})
        return httpx.Response(404)

    _serve(monkeypatch, nothing_loaded)
    # Until it is asked again (half an hour, or Setup saved), a reader LM Studio couldn't load isn't the one that reads.
    assert vision.reading_model(settings) == ""
    local_llm.forget_reader_failures()
    status = check_model(settings)
    assert status.model == MODEL and status.vision_models == [OVIS] and vision.reading_model(settings) == OVIS


def test_a_model_chosen_in_setup_must_see_and_one_gone_is_said_so(scan, store, settings, reader_server):
    settings.vision_model = MODEL  # loaded, but text only
    assert vision.reading_model(settings) == ""
    settings.vision_model = "gemma-3-12b"
    email = store.get_email(scan.id)
    reason = vision.offer(store, settings, email, email.attachments[0])["reason"]
    assert "The model chosen in Settings to read pages (gemma-3-12b) isn't in LM Studio now" in reason
    # Gone in the middle of a read: the read stops, and the pages aren't counted as failed.
    result = _read(store, settings, scan.id)
    assert result.pages == 0 and result.failed == ["no model that can look at pictures is answering"]
    assert not store.page_failures(email.attachments[0].id)


def test_html_tables_as_a_reader_writes_invoices_agings_and_broken_markup():
    # An invoice's list of labels and values isn't a heading over columns.
    invoice = ("<table><tr><td>Invoice No.</td><td>INV-20417</td></tr><tr><td>Invoice Date</td><td>10/14/2026</td></tr>"
               "<tr><td>PO Number</td><td>PO 45120</td></tr><tr><td>Subtotal</td><td>4,250.00</td></tr></table>")
    page = vision.page_text(invoice)
    assert "Invoice No." in page and page.count("20417") == 1 and page.count("45120") == 1
    assert "Subtotal" in page and page.count("4,250.00") == 1
    # Aging buckets and months are column labels.
    aging = ('<table><tr><td colspan="5">AR Aging as of 10/31/26</td></tr>'
             "<tr><td>Customer</td><td>Current</td><td>1-30</td><td>31-60</td><td>Oct 2026</td></tr>"
             "<tr><td>Alpine Ridge</td><td>1,200.00</td><td>300.00</td><td>-</td><td>1,500.00</td></tr></table>")
    page = vision.page_text(aging)
    assert page.startswith("[notes]\nAR Aging as of 10/31/26\n\n[table]\nCustomer | Current | 1-30 | 31-60 | Oct 2026\n")
    assert "Customer: Alpine Ridge | Current: 1,200.00 | 1-30: 300.00" in page
    # A group heading over sub-headings, with nothing merged down.
    grouped = ('<table><tr><td></td><td colspan="2">Q3 2026</td></tr><tr><td>Account</td><td>Actual</td><td>Budget</td></tr>'
               "<tr><td>Rent</td><td>1,200.00</td><td>1,000.00</td></tr></table>")
    assert "Account: Rent | Q3 2026 Actual: 1,200.00 | Q3 2026 Budget: 1,000.00" in vision.page_text(grouped)
    # Markup a reading can come out with: no closing tags, no rows, tags inside a figure, a table it stopped in.
    broken = ("<table><tr><td>Cash</td><td>1,100.00</td><td>9</td>"
              "<tr><td>Rent<td>1,200.00<td>8</tr><tr><td>Fees</td><td>1,300.00</tr>"
              "<tr><td>Total</td><td>9,999.00</td><td>8,888.00</td></table>"
              "<table><td>Note</td><td>1,234.00</td></table>"
              "<table><tr><td>Loan</td><td>5,000<sup>1</sup></td><td>7</td></tr><tr><td>Interest</td><td>77.00")
    got = vision.figures(vision.page_text(broken))
    for figure in ("1,100.00", "1,200.00", "1,300.00", "9,999.00", "8,888.00", "1,234.00", "5,000", "77.00"):
        assert vision.Decimal(figure.replace(",", "")) in got, figure
    assert "<t" not in vision.page_text(broken)


def test_account_numbers_in_a_readers_html_tables_are_masked(scan, store, settings, monkeypatch):
    _can_read(monkeypatch)
    monkeypatch.setattr(vision, "transcribe", lambda *_a, **_k: (
        "<table><tr><td>Account Number</td><td>123456789012</td></tr><tr><td>Cash</td><td>12,400</td></tr></table>"))
    _read(store, settings, scan.id)
    [row] = store.page_readings(scan.attachments[0].id, scan.attachments[0].sha256).values()
    assert "123456789012" not in row["model_text"] and "****9012" in row["model_text"]
    assert "123456789012" not in store.get_email(scan.id).attachments[0].extracted_text


def test_a_reader_looping_on_an_empty_html_row_is_stopped():
    row = "<tr><td></td><td></td><td></td></tr>"
    reading = "<table><tr><td>Cash</td><td>1,200.00</td><td>9</td></tr>" + row * 40
    assert vision._looping(reading)
    kept, looped = vision.trim_loop(reading)
    assert looped and kept.count("<tr><td></td>") == 1 and "1,200.00" in vision.page_text(kept)
    ledger = "<table>" + "".join(f"<tr><td>Row {n}</td><td>{n * 37:,}.00</td></tr>" for n in range(300)) + "</table>"
    assert not vision._looping(ledger)


class LoadingServer(ReaderServer):
    """LM Studio that keeps track of what is loaded, with just-in-time loading off and nothing loaded at first."""

    def __init__(self, *, loaded: dict[str, int] | None = None, memory: bool = True):
        super().__init__(jit=False)
        self.instances = dict(loaded or {})  # instance id -> context
        self.memory = memory
        self.unloads: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": name} for name in self.instances]})
        if path == "/api/v1/models/load":
            body = json.loads(request.content)
            self.loads.append(body)
            if not self.memory:
                return httpx.Response(500, json={"error": "not enough memory"})
            name = body["model"] if body["model"] not in self.instances else body["model"] + ":2"
            self.instances[name] = body["context_length"]
            return httpx.Response(200, json={"status": "loaded"})
        if path == "/api/v1/models/unload":
            name = json.loads(request.content)["instance_id"]
            self.unloads.append(name)
            self.instances.pop(name, None)
            return httpx.Response(200, json={})
        if path == "/api/v1/models":
            reader = {"type": "llm", "key": OVIS, "capabilities": {"vision": True},
                      "loaded_instances": [{"id": name, "config": {"context_length": size}} for name, size in self.instances.items()]}
            gemma = {"type": "vlm", "key": "gemma-3-12b", "loaded_instances": [], "capabilities": {"vision": True}}
            return httpx.Response(200, json={"models": [reader, gemma]})
        return FakeVisionServer.__call__(self, request)


def test_the_reader_is_loaded_again_when_lm_studio_unloaded_it_and_longer_when_short(scan, store, settings, monkeypatch):
    settings.llm = None
    server = LoadingServer()
    _serve(monkeypatch, server)
    assert check_model(settings).vision_models == [OVIS], "a general model LM Studio wouldn't load isn't offered"
    assert _read(store, settings, scan.id).pages == 1 and server.loads == [{"model": OVIS, "context_length": 20480}]
    _read(store, settings, scan.id)
    assert len(server.loads) == 1, "loaded with room for a page: not loaded again"
    server.instances.clear()  # LM Studio restarted, or the reader was ejected
    assert _read(store, settings, scan.id).pages == 1 and len(server.loads) == 2
    # Loaded by hand with LM Studio's short default: a longer one is loaded, then the short one unloaded.
    server.instances = {OVIS: 4096}
    assert _read(store, settings, scan.id).pages == 1
    assert server.unloads == [OVIS] and server.instances == {OVIS + ":2": 20480}
    # No memory for the longer one: the short one stays, and pages are read with it.
    short = LoadingServer(loaded={OVIS: 4096}, memory=False)
    _serve(monkeypatch, short)
    local_llm._status_cache.clear()
    assert _read(store, settings, scan.id).pages == 1 and short.instances == {OVIS: 4096} and not short.unloads
    # Saving Setup asks LM Studio again (memory may have been freed).
    vision.save_mode(settings, store, "auto")
    _read(store, settings, scan.id)
    assert len(short.loads) == 2


def test_more_markup_a_reading_can_come_out_with():
    # A table never closed before the next one, and "<table>" in a sentence: no text is lost.
    page = vision.page_text("<table><tr><td>A</td><td>1,111.00</td><td>2</td></tr>"
                            "<table><tr><td>B</td><td>3,333.00</td><td>4</td></tr></table> after 6,666.00")
    for figure in ("1,111.00", "3,333.00", "6,666.00"):
        assert figure in page
    prose = vision.page_text("A <table> is drawn below, 1,234.00 in all.\n\nThen 5,678.00.")
    assert "1,234.00" in prose and "5,678.00" in prose
    # A cell after a row's end starts a row; a span written "2.0" is two columns.
    page = vision.page_text('<table><tr><td>Item</td><td colspan="2.0">Q3</td></tr><tr><td></td><td>Actual</td><td>Budget</td></tr>'
                            "<tr><td>Rent</td><td>1,200.00</td><td>1,000.00</td></tr><td>Fees</td><td>50.00</td><td>40.00</td></table>")
    assert "Item: Rent | Q3 Actual: 1,200.00 | Q3 Budget: 1,000.00" in page and "Item: Fees | Q3 Actual: 50.00" in page
    # A row of dashes holds figures' places: it is no heading.
    dashes = vision.page_text("<table><tr><td>Opening balance</td><td>-</td><td>-</td></tr>"
                              "<tr><td>Rent</td><td>1,200.00</td><td>1,000.00</td></tr></table>")
    assert "Line: Opening balance" in dashes and "Line: Rent | Column 2: 1,200.00" in dashes


# The document reader by default -----------------------------------------------------------------------------------


def test_the_document_readers_reading_is_the_page_and_what_ocr_read_differently_is_flagged():
    # OCR misreads two figures and adds two from the page's notes; the reader's reading has a total that doesn't add
    # up as printed. A general model's reading wouldn't be shown (its totals hold up worse than OCR's, which has none),
    # a document reader's is.
    first = OCR_TEXT + "\nNote 7,710.00\nNote 3,054.00"
    reading = BALANCE.replace("41,400", "41,900")
    model_page = vision.page_text(reading)
    assert vision.compare(first, model_page).choice == "first"
    comparison = vision.compare(first, model_page, trusted=True)
    assert comparison.choice == "model"
    page = vision.merged_page(first, reading, comparison, first_name="OCR", model=OVIS)
    assert page.startswith(f"[Read two ways, by OCR and by the vision model ({OVIS}):") and "Shown: the document reader's reading" in page
    assert "[OCR read differently: 30,256 where the reader read 30,250; 41,400 where the reader read 41,900]" in page
    assert vision.unconfirmed("[page 1]\n" + page) == {vision.Decimal("30250"): "OCR read 30,256", vision.Decimal("41900"): "OCR read 41,400"}
    # OCR found nothing: the reader's reading, unflagged.
    alone = vision.compare("(no text on this page)", model_page, trusted=True)
    assert vision.unconfirmed("[page 1]\n" + vision.merged_page("(no text on this page)", BALANCE, alone, first_name="OCR", model=OVIS)) == {}
    # A reading it found nothing on leaves OCR's.
    assert vision.compare(OCR_TEXT, "", trusted=True).choice == "first"
    assert vision.trusted_reader(OVIS) and not vision.trusted_reader(MODEL)


def test_a_reading_kept_before_is_shown_as_the_document_reader_read_it():
    row = {"first": OCR_TEXT, "model_text": BALANCE, "model": OVIS,
           "comparison": json.dumps({**vision.compare(OCR_TEXT, vision.page_text(BALANCE)).to_dict(), "choice": "first", "first_name": "OCR"})}
    shown = shown_text("[page 1]\n" + OCR_TEXT, {1: row})
    assert "Shown: the document reader's reading" in shown and "Line: Accounts Receivable | 2026: 30,250" in shown


def test_a_question_about_a_scan_waits_for_the_document_reader(scan, store, settings, reader_server, monkeypatch):
    asked = _chat_model(monkeypatch)
    monkeypatch.setattr(vision, "reading_model", lambda _s: OVIS)
    events = list(assistant.answer_stream(store, settings, "What is the accounts receivable for 2026?", email_id=scan.id))
    assert not [event for event in events if event["type"] == "vision"], "read, not offered"
    steps = [event["text"] for event in events if event["type"] == "step"]
    assert "Reading balance sheet.pdf, page 1 (1 of 1), with OvisOCR2 (the first page shows how long this computer takes)" in steps
    assert "Shown: the document reader's reading" in asked[-1] and "October 31 2026: 30,250" in asked[-1]
    doubts = [item["text"] for event in events if event["type"] == "check" for item in event["items"] if "vision model only" in item["text"]]
    assert doubts == ["30,250 was read from the page by the vision model only (OCR read 30,256): check it against the file."]


def test_a_long_read_with_the_document_reader_is_still_offered(scan, store, settings, reader_server, monkeypatch):
    _chat_model(monkeypatch)
    monkeypatch.setattr(vision, "reading_model", lambda _s: OVIS)
    store.save_page_reading("earlier-file", 1, first="x", model_text="x", model=OVIS, seconds=900, comparison="{}", sha256="s")
    monkeypatch.setattr(vision, "transcribe", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("read without asking")))
    events = list(assistant.answer_stream(store, settings, "What is the accounts receivable for 2026?", email_id=scan.id))
    [offer] = [event for event in events if event["type"] == "vision"]
    assert offer["estimate"] == 900


def test_process_new_mail_reads_waiting_scans_with_the_document_reader(store, settings, reader_server, monkeypatch):
    from controller_inbox import overnight

    given = []
    monkeypatch.setattr(overnight, "run_overnight", lambda *_a, vision_minutes=None, **_k: given.append(vision_minutes) or {})
    monkeypatch.setattr(web.ProcessJob, "start", lambda self, target, **_kw: target(lambda *_a: None) is not None)
    client = TestClient(web.create_app(settings, store))
    client.post("/process", follow_redirects=False)
    client.post("/api/process", headers=PAGE)
    assert given == [settings.vision_minutes_per_run] * 2
    vision.save_mode(settings, store, "ask")
    assert vision.process_minutes(settings) == 1.0, "only when asked: nothing read by default"
    page = client.get("/settings").text
    assert "its reading is the one the chat and the table lookup use" in page


def test_a_document_reader_is_not_shown_when_it_read_little_of_the_page_or_over_a_pdfs_own_text():
    # A reading that stopped after the heading: OCR's whole page stays.
    first = OCR_TEXT
    short = vision.page_text("# BALANCE SHEET\n\n| | 2026 | 2025 |\n|---|---|---|\n| Cash | 12,400 | 9,800 |")
    assert vision.compare(first, short, trusted=True).choice == "first"
    row = {"first": first, "model_text": "# BALANCE SHEET\n\n| | 2026 | 2025 |\n|---|---|---|\n| Cash | 12,400 | 9,800 |", "model": OVIS,
           "comparison": json.dumps({**vision.compare(first, short, trusted=True).to_dict(), "first_name": "OCR"})}
    assert "Shown: OCR's reading" in shown_text("[page 1]\n" + first, {1: row})
    # A PDF's own text is no OCR: weighed as before, and the reader's differences flagged.
    pdf_text = vision.page_text(BALANCE)
    misread = BALANCE.replace("30,250", "30,256")
    comparison = vision.compare(pdf_text, vision.page_text(misread), ocr=False, trusted=True)
    page = vision.merged_page(pdf_text, misread, comparison, first_name="the PDF's text", model=OVIS)
    assert "document reader" not in page and vision.unconfirmed("[page 1]\n" + page)


def test_the_file_page_shows_what_the_chat_uses_for_a_reading_kept_before(scan, store, settings, reader_server):
    att = scan.attachments[0]
    store.save_page_reading(att.id, 1, first=OCR_TEXT, model_text=BALANCE, model=OVIS, seconds=60, sha256=att.sha256,
                            comparison=json.dumps({**vision.compare(OCR_TEXT, vision.page_text(BALANCE)).to_dict(), "choice": "first", "first_name": "OCR"}))
    rows = store.page_readings(att.id, att.sha256)
    assert vision.side_by_side(rows)[0]["comparison"].choice == "model"
    assert vision.readings_json(rows)[0]["comparison"]["choice"] == "model"


def test_reading_before_answering_stops_at_a_failure_and_offers_what_is_left(store, settings, reader_server, monkeypatch):
    email = _ingest_scan(store, settings, monkeypatch, pages=3, subject="Three page scan")
    _chat_model(monkeypatch)
    monkeypatch.setattr(vision, "reading_model", lambda _s: OVIS)
    store.save_page_reading("earlier-file", 1, first="x", model_text="x", model=OVIS, seconds=30, comparison="{}", sha256="s")
    calls = []

    def failing(*_a, **_k):
        calls.append(1)
        raise httpx.ConnectError("LM Studio stopped")

    monkeypatch.setattr(vision, "transcribe", failing)
    events = list(assistant.answer_stream(store, settings, "What is the accounts receivable for 2026?", email_id=email.id))
    steps = [event["text"] for event in events if event["type"] == "step"]
    assert len(calls) == 1, "stopped at the first page that failed"
    assert any("couldn't read balance sheet.pdf page 1" in step for step in steps)
    # The time it would take past the limit: the rest is offered, not waited for.
    monkeypatch.setattr(vision, "transcribe", lambda *_a, **_k: BALANCE)
    store.save_page_reading("earlier-file", 1, first="x", model_text="x", model=OVIS, seconds=400, comparison="{}", sha256="s")
    other = _ingest_scan(store, settings, monkeypatch, pages=3, subject="Another three page scan")
    events = list(assistant.answer_stream(store, settings, "What is the accounts receivable for 2026?", email_id=other.id))
    assert [event for event in events if event["type"] == "vision"], "a read past ten minutes is offered"


def test_process_new_mail_reading_scans_can_be_stopped(store, settings, monkeypatch):
    _ingest_scan(store, settings, monkeypatch, pages=3, subject="Scan to stop")
    _can_read(monkeypatch)
    read = []
    monkeypatch.setattr(vision, "transcribe", lambda *_a, **_k: read.append(1) or BALANCE)
    result = vision.read_waiting(store, settings, minutes=30, should_stop=lambda: len(read) >= 1)
    assert result.stopped and len(read) == 1


def test_a_reading_kept_without_the_figure_counts_is_not_taken_to_cover_the_page():
    short = "# BALANCE SHEET"
    saved = vision.compare(OCR_TEXT, vision.page_text(short)).to_dict()
    del saved["first_kinds"], saved["confirmed_kinds"]
    row = {"first": OCR_TEXT, "model_text": short, "model": OVIS, "comparison": json.dumps({**saved, "first_name": "OCR"})}
    assert "Shown: OCR's reading" in shown_text("[page 1]\n" + OCR_TEXT, {1: row})


# Which reading an answer used, and the models Setup lists ---------------------------------------------------------


def test_the_chat_shows_the_document_reader_at_work_and_that_its_reading_was_used(scan, store, settings, reader_server, monkeypatch):
    _chat_model(monkeypatch)
    monkeypatch.setattr(vision, "reading_model", lambda _s: OVIS)
    events = list(assistant.answer_stream(store, settings, "What is the accounts receivable for 2026?", email_id=scan.id))
    readings = [event for event in events if event["type"] == "reading"]
    assert [event["state"] for event in readings] == ["running", "vision"]
    now, used = readings
    assert (now["reader"], now["file"], now["page"], now["index"], now["of"]) == ("OvisOCR2", "balance sheet.pdf", 1, 1, 1)
    assert now["text"].startswith("OvisOCR2 is reading balance sheet.pdf, page 1 (1 of 1)")
    assert used["label"] == "Read by OvisOCR2" and used["text"] == "This answer uses OvisOCR2's reading of balance sheet.pdf."
    order = [event["type"] for event in events]
    assert order.index("reading") < order.index("step") and order.index("reading", order.index("reading") + 1) < order.index("delta")
    # Asked again: nothing left to read, and the answer still says whose reading it used.
    again = [event for event in assistant.answer_stream(store, settings, "What is the cash for 2026?", email_id=scan.id) if event["type"] == "reading"]
    assert [event["state"] for event in again] == ["vision"]


def test_without_a_document_reader_the_answer_says_it_used_the_older_method_and_why(scan, store, settings, seeing, monkeypatch):
    _chat_model(monkeypatch)
    monkeypatch.setattr(vision, "reading_model", lambda _s: MODEL)  # the chat model's own vision: no OvisOCR2 downloaded
    monkeypatch.setattr(vision, "transcribe", lambda *_a, **_k: BALANCE)
    store.save_page_reading("earlier-file", 1, first="x", model_text="x", model=MODEL, seconds=8, comparison="{}", sha256="s")
    events = list(assistant.answer_stream(store, settings, "What is the accounts receivable for 2026?", email_id=scan.id))
    [now, used] = [event for event in events if event["type"] == "reading"]
    assert now["state"] == "running" and now["reader"] == MODEL
    assert used["state"] == "fallback" and used["label"] == f"Older method: {MODEL} + OCR"
    assert used["text"].startswith(f"balance sheet.pdf was read with the older method ({MODEL}'s own vision, side by side with OCR).")
    assert "OvisOCR2 isn't downloaded in LM Studio" in used["text"] and used["text"].endswith("Check figures against the page.")


def test_with_no_model_that_can_see_the_answer_says_it_used_ocr_only(scan, store, settings, monkeypatch):
    _chat_model(monkeypatch)
    monkeypatch.setattr(vision, "available", lambda _s: False)
    monkeypatch.setattr(vision, "reading_model", lambda _s: "")
    events = list(assistant.answer_stream(store, settings, "What is the accounts receivable for 2026?", email_id=scan.id))
    [used] = [event for event in events if event["type"] == "reading"]
    assert used["state"] == "fallback" and used["label"] == "Older method: OCR"
    assert used["text"].startswith("balance sheet.pdf was read with the older method (OCR only).")
    settings.vision_mode = "off"
    [used] = [event for event in assistant.answer_stream(store, settings, "What is the cash for 2026?", email_id=scan.id) if event["type"] == "reading"]
    assert "Reading scans with a vision model is turned off in Settings." in used["text"]


def test_a_question_not_about_the_files_gets_no_reading_note(scan, store, settings, monkeypatch):
    # The page reader isn't asked to read for "who is Maya Chen?", and the answer says nothing of how the scan was read.
    _chat_model(monkeypatch)
    monkeypatch.setattr(vision, "available", lambda _s: False)
    monkeypatch.setattr(vision, "reading_model", lambda _s: "")
    events = list(assistant.answer_stream(store, settings, "Who is Maya Chen and how do I reach her?", email_id=scan.id))
    assert not [event for event in events if event["type"] == "reading"]


def test_the_older_methods_reading_set_aside_isnt_blamed_on_the_document_reader(scan, store, settings, reader_server, monkeypatch):
    monkeypatch.setattr(vision, "reading_model", lambda _s: OVIS)
    email = store.get_email(scan.id)
    att = email.attachments[0]
    first = dict(vision.page_bodies(att.extracted_text))[1]
    # The chat model read the page before OvisOCR2 was downloaded, and its reading wasn't shown: OvisOCR2 hasn't read it.
    store.save_page_reading(att.id, 1, first=first, model_text="Nothing legible.", model=MODEL, seconds=5, sha256=att.sha256, comparison="{}")
    [found] = vision.scan_readings(store, settings, email)
    assert (found["ocr"], found["not_shown"], found["left_out_by"]) == ([1], [], [])
    event = assistant._reading_event(store, settings, email, "what is the total", {})
    assert "OvisOCR2 hasn't read it yet" in event["text"] and "left out" not in event["text"]
    # OvisOCR2's own reading, set aside for leaving out much of the page, is named as the reason.
    store.save_page_reading(att.id, 1, first=first, model_text="Nothing legible.", model=OVIS, seconds=5, sha256=att.sha256, comparison="{}")
    [found] = vision.scan_readings(store, settings, email)
    assert (found["not_shown"], found["left_out_by"]) == ([1], ["OvisOCR2"])
    event = assistant._reading_event(store, settings, email, "what is the total", {})
    assert "OvisOCR2's reading left out much of the page, so OCR's reading is shown" in event["text"]


def test_a_page_the_reader_couldnt_read_or_that_would_take_too_long_is_named_as_the_reason(scan, store, settings, reader_server, monkeypatch):
    _chat_model(monkeypatch)
    monkeypatch.setattr(vision, "reading_model", lambda _s: OVIS)
    monkeypatch.setattr(vision, "transcribe", lambda *_a, **_k: (_ for _ in ()).throw(httpx.ConnectError("LM Studio stopped")))
    events = list(assistant.answer_stream(store, settings, "What is the accounts receivable for 2026?", email_id=scan.id))
    used = [event for event in events if event["type"] == "reading"][-1]
    assert used["state"] == "fallback" and used["label"] == "Older method: OCR"
    assert "OvisOCR2 couldn't read balance sheet.pdf page 1 (LM Studio stopped answering)." in used["text"]
    store.save_page_reading("earlier-file", 1, first="x", model_text="x", model=OVIS, seconds=900, comparison="{}", sha256="s")
    events = list(assistant.answer_stream(store, settings, "What is the cash for 2026?", email_id=scan.id))
    used = [event for event in events if event["type"] == "reading"][-1]
    assert "Reading 1 page of balance sheet.pdf with OvisOCR2 would take about 15 minutes (use Read with the vision model below)." in used["text"]


def test_a_scan_read_partly_says_which_pages_used_the_older_method(store, settings, reader_server, monkeypatch):
    email = _ingest_scan(store, settings, monkeypatch, pages=2, subject="Two page scan")
    _read(store, settings, email.id, pages=(1,))  # read before OvisOCR2 is asked for: by the stand-in reader
    monkeypatch.setattr(vision, "reading_model", lambda _s: OVIS)
    with store.connect() as conn:
        conn.execute("UPDATE page_readings SET model = ?", (OVIS,))
    store.note_page_failure(email.attachments[0].id, 2, sha256=email.attachments[0].sha256, error="x")
    store.note_page_failure(email.attachments[0].id, 2, sha256=email.attachments[0].sha256, error="x")
    [found] = vision.scan_readings(store, settings, store.get_email(email.id))
    assert (found["pages"], found["reader"], found["ocr"], found["models"]) == ([1, 2], [1], [2], ["OvisOCR2"])
    event = assistant._reading_event(store, settings, store.get_email(email.id), "what is the total", {})
    assert event["label"] == "Partly older method: OCR"
    assert event["text"].startswith("OvisOCR2 read balance sheet.pdf page 1; page 2 used the older method (OCR only).")


def test_files_with_their_own_text_need_no_reading_note(mail, store, settings):
    email = next(record for record in store.list_emails(limit=50) if record.attachments and not vision.looks_scanned(record.attachments[0]))
    assert vision.scan_readings(store, settings, email) == []
    assert assistant._reading_event(store, settings, email, "what is the total", {}) is None


def test_the_reading_an_answer_used_is_kept_with_the_conversation():
    log = answers.AnswerLog()
    log.take({"type": "reading", "state": "running", "reader": "OvisOCR2", "text": "OvisOCR2 is reading x, page 1 (1 of 1)"})
    assert "reading" not in log.data, "the indicator while it reads isn't kept"
    log.take({"type": "reading", "state": "vision", "reader": "OvisOCR2", "label": "Read by OvisOCR2", "text": "This answer uses ..."})
    assert log.data["reading"] == {"state": "vision", "reader": "OvisOCR2", "label": "Read by OvisOCR2", "text": "This answer uses ..."}


class ModelsServer(ReaderServer):
    """LM Studio with the chat model and an embedding model loaded, and OvisOCR2 downloaded."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/models":
            reply = super().__call__(request)
            models = reply.json()["models"] + [
                {"type": "embedding", "key": "text-embedding-nomic-embed-text-v1.5", "loaded_instances": [{"id": "text-embedding-nomic-embed-text-v1.5"}]}
            ]
            return httpx.Response(200, json={"models": models})
        return super().__call__(request)


def test_setup_lists_which_model_does_each_job(store, settings, monkeypatch):
    from controller_inbox import model_roles, semantic

    server = ModelsServer()
    settings.llm = None
    _serve(monkeypatch, server)
    monkeypatch.setattr(semantic.httpx, "get", local_llm.httpx.get)
    monkeypatch.setattr(ocr, "engine_name", lambda: "RapidOCR")
    rows = {row["role"]: row for row in model_roles.models_in_use(settings)}
    chat, reader = rows["Answers your questions"], rows["Reads scanned pages and pictures"]
    assert (chat["model"], chat["state"], chat["status"]) == (MODEL, "on", "Loaded with a 16,384-token context.")
    assert (reader["model"], reader["state"], reader["status"]) == ("OvisOCR2", "on", "Downloaded: LM Studio loads it when a page is read.")
    assert rows["Finds mail by meaning"]["model"] == "text-embedding-nomic-embed-text-v1.5" and rows["Finds mail by meaning"]["state"] == "on"
    assert rows["Reads scans as they arrive (OCR)"]["model"] == "RapidOCR"
    page = TestClient(web.create_app(settings, store)).get("/settings").text
    assert "Models CloseDesk uses" in page and "Reads scanned pages and pictures" in page and "<b>OvisOCR2</b>" in page
    assert f"Loaded in LM Studio now: {MODEL}</p>" in page, "OvisOCR2 is downloaded, not loaded: it isn't said to be"
    state = TestClient(web.create_app(settings, store)).get("/api/state", headers=PAGE).json()
    assert [row["role"] for row in state["models"]] == list(rows)
    # Without OvisOCR2 (only the chat model, which can see), the reader row says scans are read the older way, and why.
    _serve(monkeypatch, FakeVisionServer())
    local_llm._status_cache.clear()
    reader = {row["role"]: row for row in model_roles.models_in_use(settings)}["Reads scanned pages and pictures"]
    assert reader["state"] == "fallback" and reader["status"] == f"Scans are read with {MODEL}'s own vision, side by side with OCR."
    assert reader["note"].startswith("OvisOCR2 isn't downloaded in LM Studio")
    settings.vision_mode = "off"
    reader = {row["role"]: row for row in model_roles.models_in_use(settings)}["Reads scanned pages and pictures"]
    assert reader["state"] == "off" and "OCR only" in reader["status"]


class ReaderWontLoad(ReaderServer):
    """LM Studio with a chat model that can see, and OvisOCR2 downloaded but too big to load now."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/models/load":
            return httpx.Response(500, json={"error": "not enough memory to load ath-maas_ovisocr2"})
        if request.url.path == "/api/v1/models":
            reply = super().__call__(request).json()
            reply["models"][0]["capabilities"]["vision"] = True
            return httpx.Response(200, json=reply)
        return super().__call__(request)


def test_when_lm_studio_cant_load_the_document_reader_scans_are_read_the_older_way_and_setup_says_why(store, settings, monkeypatch):
    from controller_inbox import model_roles

    settings.llm = None
    _serve(monkeypatch, ReaderWontLoad())
    local_llm.forget_reader_failures()
    assert vision.reading_model(settings) == OVIS
    problem = local_llm.load_for_reading(settings, OVIS, vision.reader_for(OVIS).context)
    assert problem.startswith("LM Studio couldn't load ath-maas_ovisocr2")
    assert vision.reading_model(settings) == MODEL, "the chat model's own vision, beside OCR, until OvisOCR2 loads"
    why = vision.why_not_reader(settings)
    assert why.startswith("LM Studio couldn't load ath-maas_ovisocr2") and "tries OvisOCR2 again in half an hour" in why
    reader = {row["role"]: row for row in model_roles.models_in_use(settings)}["Reads scanned pages and pictures"]
    assert reader["state"] == "fallback" and reader["note"] == why
    local_llm.forget_reader_failures()  # Setup saved: asked again
    assert vision.reading_model(settings) == OVIS


def test_pages_read_the_older_way_are_read_again_once_the_document_reader_is_back(scan, store, settings, reader_server, monkeypatch):
    att = scan.attachments[0]
    store.save_page_reading(att.id, 1, first=OCR_TEXT, model_text=BALANCE, model=MODEL, seconds=30, comparison="{}", sha256=att.sha256)
    monkeypatch.setattr(vision, "reading_model", lambda _s: MODEL)
    assert vision.files_to_read(store, settings, store.get_email(scan.id)) == [], "read: nothing waits"
    monkeypatch.setattr(vision, "reading_model", lambda _s: OVIS)
    [(_position, _att, _data, pages)] = vision.files_to_read(store, settings, store.get_email(scan.id))
    assert pages == [1], "the document reader reads it again"
    assert vision.offer(store, settings, store.get_email(scan.id), att)["pages"] == [1], "and the file page offers it"
    store.save_page_reading(att.id, 1, first=OCR_TEXT, model_text=OVIS_PAGE, model=OVIS, seconds=30, comparison="{}", sha256=att.sha256)
    assert vision.files_to_read(store, settings, store.get_email(scan.id)) == []


def test_a_form_the_reader_writes_as_a_two_column_table_reads_label_by_label():
    form = """# CHECK REQUEST

<table><tr><td>Payee</td><td>Latah County Treasurer</td></tr><tr><td>Amount</td><td>$6,418.22</td></tr>
<tr><td>GL account</td><td>6420 - Property Taxes</td></tr><tr><td>Approved by:</td><td>R. Okafor, Controller</td></tr></table>"""
    text = vision.page_text(form)
    assert "Payee: Latah County Treasurer" in text and "GL account: 6420 - Property Taxes" in text
    assert "Approved by: R. Okafor, Controller" in text and "Column 2" not in text
    # Two columns of figures are still a table.
    numbers = "<table><tr><td>Subtotal</td><td>251.46</td></tr><tr><td>Tax</td><td>15.09</td></tr><tr><td>12</td><td>4.27</td></tr></table>"
    assert "Column 2" in vision.page_text(numbers)


def test_a_blank_page_the_reader_found_nothing_on_is_read_not_left_to_ocr():
    row = {"first": "(no text on this page)", "model_text": "", "model": OVIS, "comparison": json.dumps({"first_name": "OCR", "choice": "first"})}
    assert vision.shown_by(row) == "reader"
    assert vision.shown_by({**row, "model": MODEL}) == "model"


def test_the_indicator_comes_down_when_the_page_read_was_a_text_pdfs(store, settings, monkeypatch):
    # A text PDF whose table doesn't add up is read with the vision model too; no scan, so no reading note follows.
    from controller_inbox.models import AttachmentRecord

    _chat_model(monkeypatch)
    monkeypatch.setattr(vision, "reading_model", lambda _s: OVIS)
    monkeypatch.setattr(vision, "reads_by_default", lambda _s: True)
    monkeypatch.setattr(vision, "transcribe", lambda *_a, **_k: BALANCE)
    email = _ingest_scan(store, settings, monkeypatch, subject="Text pdf with a doubtful page")
    email = store.get_email(email.id)
    att = email.attachments[0]
    monkeypatch.setattr(vision, "files_to_read", lambda *_a, **_k: [(1, att, b"%PDF", [1])])
    monkeypatch.setattr(vision, "read_pages", lambda *_a, **_k: vision.Result(pages=1, seconds=1.0))
    monkeypatch.setattr(vision, "scan_readings", lambda *_a, **_k: [])
    assert isinstance(att, AttachmentRecord)
    events = list(assistant.answer_stream(store, settings, "What is the accounts receivable for 2026?", email_id=email.id))
    assert [event["state"] for event in events if event["type"] == "reading"] == ["running", "done"]


def test_a_document_reader_lost_partway_stops_the_reading_and_says_why(store, settings, reader_server, monkeypatch):
    _chat_model(monkeypatch)
    email = _ingest_scan(store, settings, monkeypatch, pages=2, subject="Two pages, reader lost after one")
    # After the first page, LM Studio can't load OvisOCR2 any more: the chat model's vision is what's left.
    read = []
    monkeypatch.setattr(vision, "reading_model", lambda _s: MODEL if read else OVIS)
    monkeypatch.setattr(assistant, "reader_load_problem", lambda _m: "LM Studio couldn't load ath-maas_ovisocr2 (not enough memory).")
    monkeypatch.setattr(vision, "read_pages", lambda *_a, **_k: read.append(1) or vision.Result(pages=1, seconds=1.0))
    events = list(assistant.answer_stream(store, settings, "What is the accounts receivable for 2026?", email_id=email.id))
    running = [event for event in events if event["type"] == "reading" and event["state"] == "running"]
    assert len(read) == 1 and len(running) == 1 and running[0]["reader"] == "OvisOCR2"
    final = [event for event in events if event["type"] == "reading"][-1]
    assert "LM Studio couldn't load ath-maas_ovisocr2 (not enough memory)" in final["text"]


def test_failures_of_the_older_method_dont_keep_the_document_reader_from_a_page(scan, store, settings, monkeypatch):
    att = scan.attachments[0]
    for _ in range(vision.TRIES):
        store.note_page_failure(att.id, 1, sha256=att.sha256, error="timed out", model=MODEL)
    monkeypatch.setattr(vision, "reading_model", lambda _s: MODEL)
    assert vision.files_to_read(store, settings, store.get_email(scan.id)) == [], "the model that failed twice leaves it"
    monkeypatch.setattr(vision, "reading_model", lambda _s: OVIS)
    [(_position, _att, _data, pages)] = vision.files_to_read(store, settings, store.get_email(scan.id))
    assert pages == [1], "another model may read it"


def test_without_the_page_renderer_setup_and_the_chat_say_so(settings, reader_server, monkeypatch):
    from controller_inbox import model_roles

    monkeypatch.setattr(vision, "can_render", lambda: False)
    assert vision.why_not_reader(settings, OVIS).startswith("The page renderer isn't installed")
    reader = {row["role"]: row for row in model_roles.models_in_use(settings)}["Reads scanned pages and pictures"]
    assert reader["state"] == "fallback" and reader["note"].startswith("The page renderer isn't installed")


def test_a_question_naming_a_file_that_isnt_a_scan_gets_no_scan_note(scan, store, settings):
    import dataclasses

    email = store.get_email(scan.id)
    email.attachments.append(dataclasses.replace(email.attachments[0], id="notes", filename="notes.docx", extracted_text="Notes"))
    assert vision.scan_readings(store, settings, email, question="what does notes.docx say?") == []
    assert [found["file"] for found in vision.scan_readings(store, settings, email, question="what does balance sheet.pdf say?")] == ["balance sheet.pdf"]
    assert [found["file"] for found in vision.scan_readings(store, settings, email, question="what is the total?")] == ["balance sheet.pdf"]


def test_masking_an_account_number_stops_at_the_number():
    """The account number's pattern ran on through the words after it and took the next amount's first digits:
    "account 987654321 for 4,750.00" read "account ****3214,750.00"."""
    masked = vision.mask_secrets("Please wire to account 987654321 for 4,750.00 by 15 October 2026.")
    assert "987654321" not in masked and "for 4,750.00" in masked and "15 October 2026" in masked
    masked = vision.mask_secrets("Bank account 12345678 Total due 2,000.00")
    assert masked == "Bank account ****5678 Total due 2,000.00"
    assert vision.mask_secrets("| Account Number | 1234 5678 9012 |") == "| Account Number | ****9012 |", "in groups too"


def test_an_invoice_with_twenty_odd_empty_rows_is_not_a_loop():
    """Twenty repeats of any line was taken for a loop before the thirty allowed empty rows were counted."""
    invoice = (
        "| Item | Qty | Amount |\n|---|---|---|\n| Paper | 10 | 45.00 |\n| Toner | 2 | 160.00 |\n" + "| | | |\n" * 22
        + "| Subtotal | | 205.00 |\n| Tax | | 16.40 |\n| Total | | 221.40 |\n"
    )
    assert not vision._looping(invoice.split("| Subtotal")[0]), "as streamed, at the 22nd empty row"
    assert vision.trim_loop(invoice) == (invoice, False)


SIGNED = (
    "PAYMENT REQUEST\n\n| Vendor | Invoice | Amount |\n|---|---|---|\n| Acme Supply | INV-20417 | 4,750.00 |\n\n"
    "Approved by: " + "_" * 64 + "\n\nTotal " + "." * 70 + " 5,990.00\n\n| Total due | | 5,990.00 |\n"
    "Pay by 15 October 2026 from the operating account."
)


def test_a_signature_line_or_dot_leader_is_not_a_loop(settings, monkeypatch):
    """Sixty underscores (a line to sign on) or dots (a leader to a total) were taken for a loop and the rest of
    the page was dropped."""
    assert not vision._looping(SIGNED.split("\n\nTotal")[0] + "\n")
    assert not vision._looping(SIGNED.split(" 5,990.00")[0] + "\n")
    assert vision.trim_loop(SIGNED) == (SIGNED, False)

    class ByLine(FakeVisionServer):  # a piece per line and per newline, as a model streams
        def __call__(self, request):
            response = super().__call__(request)
            if not request.url.path.endswith("/chat/completions"):
                return response
            pieces = [piece for line in self.page.split("\n") for piece in (line, "\n") if piece]
            events = [{"choices": [{"delta": {"content": piece}}]} for piece in pieces]
            events.append({"choices": [{"delta": {}, "finish_reason": "stop"}]})
            body = "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    settings.llm = None
    _serve(monkeypatch, ByLine(page=SIGNED))
    assert "5,990.00\n\n| Total due" in vision.transcribe(settings, b"png"), "read to the end of the page"


def test_an_account_number_under_its_column_heading_is_masked():
    """A table with "Account Number" as a column heading kept the number in its row; page_text then wrote
    "Account Number: 441700923381" into the text the chat reads."""
    markdown = "| Bank | Account Number | Routing Number |\n|---|---|---|\n| First Harbor Bank | 4417 0092 3381 | 021000021 |\n"
    html = "<table><tr><td>Bank</td><td>Account Number</td><td>Routing Number</td></tr><tr><td>First Harbor Bank</td><td>441700923381</td><td>021000021</td></tr></table>"
    for raw in (markdown, html):
        page = vision.page_text(vision.mask_secrets(raw))
        assert "441700923381" not in page and "4417 0092 3381" not in page and "021000021" not in page
        assert "****3381" in page and "First Harbor Bank" in page
        cells = [cell for block in vision.markdown_blocks(vision.mask_secrets(raw)) if block["kind"] == "table" for row in block["rows"] for cell in row]
        assert "441700923381" not in cells and "4417 0092 3381" not in cells and "021000021" not in cells
        assert "First Harbor Bank" in cells


def test_gl_codes_under_an_account_heading_are_kept():
    """A trial balance's "Account" column of GL codes was masked as if it held bank account numbers."""
    markdown = (
        "| Account | Account Name | Debit | Credit |\n|---|---|---|---|\n| 1200-000 | Accounts Receivable | 48,500.00 | |\n"
        "| 6000-10 | Salaries | 12,000.00 | |\n| 400100 | Product Revenue | | 60,500.00 |\n"
    )
    page = vision.page_text(vision.mask_secrets(markdown))
    assert "Account: 1200-000" in page and "Account: 6000-10" in page and "Account: 400100" in page
    rows = [block["rows"] for block in vision.markdown_blocks(vision.mask_secrets(markdown)) if block["kind"] == "table"][0]
    assert [row[0] for row in rows] == ["1200-000", "6000-10", "400100"]


def test_a_clean_second_reading_of_a_short_page_is_kept(settings, monkeypatch):
    """A small receipt read cleanly on the retry was still refused as a loop for being under 200 characters."""

    def stream(_settings, _messages, **kw):
        if kw.get("temperature") == 0.0:
            yield "Blue Fern Cafe\n"
            for _ in range(40):
                yield "| | |\n"
        else:
            kw["finished"].update(reason="stop", thought=False)
            yield "Blue Fern Cafe\nReceipt 2291\n\n| Item | Amount |\n|---|---|\n| Latte | 4.50 |\n| Total | 4.50 |\n"

    monkeypatch.setattr(vision, "stream_text", stream)
    monkeypatch.setattr(vision, "reading_model", lambda _s: MODEL)
    assert "| Total | 4.50 |" in vision.transcribe(settings, b"png")


def _png(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def test_a_transparent_or_sixteen_bit_picture_is_drawn_as_it_looks():
    """A PNG with a transparent background came out all black, and a 16-bit grayscale scan all white."""
    clear = Image.new("RGBA", (400, 120), (0, 0, 0, 0))
    ImageDraw.Draw(clear).rectangle((40, 40, 200, 80), fill=(0, 0, 0, 255))
    drawn = Image.open(io.BytesIO(vision.render(_png(clear), "invoice.png", 1))).convert("L")
    assert drawn.getpixel((10, 10)) == 255 and drawn.getpixel((100, 60)) == 0, "black ink on white paper"

    gray = Image.new("L", (400, 120), 235)
    ImageDraw.Draw(gray).rectangle((40, 40, 200, 80), fill=30)
    deep = Image.frombytes("I;16", gray.size, b"".join((p * 257).to_bytes(2, "little") for p in gray.tobytes()))
    drawn = Image.open(io.BytesIO(vision.render(_png(deep), "scan.png", 1))).convert("L")
    assert drawn.getpixel((10, 10)) == 235 and drawn.getpixel((100, 60)) == 30


def test_an_en_dash_or_trailing_minus_is_a_negative_figure():
    """"–1,250.00" and "3,400.00-" lost their sign, so a model's "-1,250.00" read as differing from them."""
    assert dict(vision.figures("Net loss –1,250.00")) == {vision.Decimal("-1250.00"): ["–1,250.00"]}
    assert dict(vision.figures("Adjustment 3,400.00- net")) == {vision.Decimal("-3400.00"): ["3,400.00-"]}
    first = "Net loss –1,250.00\nAdjustment 3,400.00-\nCash 12,980.40"
    model = "Net loss -1,250.00\n\nAdjustment -3,400.00\n\nCash 12,980.40"
    assert vision.compare(first, vision.page_text(model), ocr=False).differ == []


def test_a_spaced_percent_or_a_range_dash_reads_as_written():
    # "6.25 %" is the same rate as "6.25%", and the dash of "$1,000-$2,000" is no minus.
    first = "Rate 6.25 % Fixed\nMargin 1.75 % over SOFR\nPrincipal 250,000.00"
    model = "Rate 6.25% Fixed\n\nMargin 1.75% over SOFR\n\nPrincipal 250,000.00"
    assert vision.compare(first, vision.page_text(model), ocr=False).differ == []
    assert dict(vision.figures("$1,000-$2,000 per month")) == {vision.Decimal("1000"): ["$1,000"], vision.Decimal("2000"): ["$2,000"]}


def test_a_figure_glued_to_its_currency_code_is_read_whole():
    """"USD1,234.00" was read as 234.00: the match started again after the thousands comma."""
    assert list(vision.figures("USD1,234.00")) == [vision.Decimal("1234.00")]
    assert list(vision.figures("CAD12,500.00")) == [vision.Decimal("12500.00")]
    assert list(vision.figures("1,234.56CR")) == [vision.Decimal("1234.56")]
    assert list(vision.figures("1,234.56DR")) == [vision.Decimal("1234.56")]
    assert list(vision.figures("INV1042")) == [], "a code is no figure"


def test_a_percentage_is_not_the_same_figure_as_the_number():
    """"10%" and "10.00" were keyed alike, so a rate read as an amount counted as confirmed."""
    assert set(vision.figures("Rate 10%")).isdisjoint(vision.figures("Fee 10.00"))
    assert vision.compare("Rate 10%", vision.page_text("Rate 10.00"), ocr=False).confirmed == 0
    assert vision.compare("Rate 10%", vision.page_text("Rate 10%"), ocr=False).confirmed == 1


def test_a_label_word_after_account_is_not_masked():
    """"Account Balance 125000.00" read "Account **** 125000.00": the word was taken for the number."""
    assert vision.mask_secrets("Account Balance 125000.00") == "Account Balance 125000.00"
    assert vision.mask_secrets("Account total 125000.00") == "Account total 125000.00"
    assert vision.mask_secrets("Account ending 123456789") == "Account ****6789"


def test_a_huge_merged_cell_does_not_blow_up_the_table():
    """Large rowspans and colspans in the model's HTML turned 10KB into tens of millions of characters."""
    html = "<table>" + "".join(f'<tr><td colspan="50" rowspan="200">r{i}</td></tr>' for i in range(200)) + "</table>"
    page = vision.page_text(html)
    assert len(page) < 50_000 and "r0" in page and "r199" in page


# How sure the model was --------------------------------------------------------------------------------------


class SureVisionServer(FakeVisionServer):
    """llama.cpp: each piece of the reading comes with its tokens' log probabilities when asked for them. The digit
    "8" of 18,400 is a guess (a 40% chance); everything else is near certain. ``refuses`` plays an older server
    that answers 400 to ``logprobs``."""

    def __init__(self, page: str, *, refuses: bool = False):
        super().__init__(page)
        self.refuses = refuses

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path != "/v1/chat/completions":
            return super().__call__(request)
        payload = json.loads(request.content)
        self.calls.append(payload)
        if payload.get("logprobs") and self.refuses:
            return httpx.Response(400, json={"error": "unknown parameter: logprobs"})
        tokens = re.findall(r"\d|[^\d]+", self.page)
        events = []
        for token in tokens:
            chance = 0.4 if token == "8" else 0.999
            event = {"choices": [{"delta": {"content": token}}]}
            if payload.get("logprobs"):
                event["choices"][0]["logprobs"] = {"content": [{"token": token, "logprob": math.log(chance)}]}
            events.append(event)
        events.append({"choices": [{"delta": {}, "finish_reason": "stop"}]})
        body = "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)


SURE_PAGE = "# Balance sheet\n\n| Line | Amount |\n|---|---|\n| Cash | 12,500.00 |\n| Receivables | 18,400.00 |\n| Account no. | 123456789012 |\n"


def test_how_sure_the_model_was_of_each_figure_is_kept_with_its_reading(store, settings, monkeypatch, scan):
    server = SureVisionServer(SURE_PAGE)
    settings.llm = None
    _serve(monkeypatch, server)
    result = _read(store, settings, scan.id)
    assert result.pages == 1
    assert server.calls[-1]["logprobs"] is True and server.calls[-1]["top_logprobs"] == 1
    reading = store.page_readings(scan.attachments[0].id)[1]
    sure = json.loads(reading["comparison"])["sure"]
    figures = dict(sure["figures"])
    assert figures["12,500.00"] > 0.99
    assert figures["18,400.00"] == pytest.approx(0.4, abs=0.001), "a figure is as sure as its least sure digit"
    assert dict(sure["cells"])["Receivables"] > 0.99
    # The account number is masked in the reading, so how sure the model was of it isn't kept either.
    assert "123456789012" not in reading["comparison"] and "123456789012" not in reading["model_text"]


def test_a_server_that_refuses_logprobs_still_reads_the_page(store, settings, monkeypatch, scan):
    server = SureVisionServer(SURE_PAGE, refuses=True)
    settings.llm = None
    _serve(monkeypatch, server)
    local_llm._logprobs_rejected.clear()
    assert _read(store, settings, scan.id).pages == 1
    reading = store.page_readings(scan.attachments[0].id)[1]
    assert "18,400.00" in reading["model_text"] and json.loads(reading["comparison"])["sure"] == {}
    assert [call.get("logprobs") for call in server.calls if call.get("messages")][-2:] == [True, None]
    # Not asked again: the next page goes straight to the server without it.
    server.calls.clear()
    _read(store, settings, scan.id)
    assert all("logprobs" not in call for call in server.calls if call.get("messages"))
    local_llm._logprobs_rejected.clear()


def test_token_confidence_splits_html_and_markdown_tables_into_cells():
    tokens = [("<table><tr><td>", 0.0), ("Fuel", -0.01), (" surcharge", -0.02), ("</td><td>", 0.0), ("2,1", -0.01), ("9", -1.2), ("9.48", -0.01), ("</td></tr></table>", 0.0)]
    sure = vision.token_confidence(tokens)
    assert dict(sure["cells"])["Fuel surcharge"] == pytest.approx(math.exp(-0.02), abs=1e-3)
    assert dict(sure["figures"])["2,199.48"] == pytest.approx(math.exp(-1.2), abs=1e-3)


# Two scans share one RapidOCR engine ------------------------------------------------------------------------
class _OneAtATime:
    """A RapidOCR stand-in that notes when two reads overlap."""

    def __init__(self):
        self.inside = 0
        self.overlapped = False
        self.guard = threading.Lock()

    def __call__(self, _data, **_options):
        with self.guard:
            self.inside += 1
            self.overlapped |= self.inside > 1
        time.sleep(0.2)
        with self.guard:
            self.inside -= 1
        return [], 0.0


def test_a_second_scan_never_reads_with_the_engine_while_another_scan_does(monkeypatch):
    """The re-reads of a strip (missed lines, empty footnote marks) wait for the engine like the first read does."""
    from PIL import Image

    engine = _OneAtATime()
    monkeypatch.setattr(ocr, "_engine", engine)
    start = threading.Barrier(2)

    def first_read():
        start.wait()
        ocr._read(b"page")

    def strip_reread():
        start.wait()
        ocr._engine_lines(engine, Image.new("RGB", (40, 20), "white"))

    threads = [threading.Thread(target=first_read), threading.Thread(target=strip_reread)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert not engine.overlapped, "two scans read with the one RapidOCR engine at the same time"
