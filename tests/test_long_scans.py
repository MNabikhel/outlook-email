"""One very large or damaged file doesn't hold up the mail behind it (long_scans.py, folder_mail._BeingRead)."""

from __future__ import annotations

import io
import json
import time
from email.message import EmailMessage

import pytest
from PIL import Image

from controller_inbox import documents, folder_mail, long_scans, ocr, services, unread_files, vision
from controller_inbox.folder_mail import ingest_folder
from controller_inbox.overnight import outlook_run, run_overnight
from controller_inbox.web import ProcessJob


def scan(pages: int, kind: str = "PDF") -> bytes:
    """A scan whose page N is a picture 100 + N wide."""
    sheets = [Image.new("L", (100 + number, 140), 255) for number in range(1, pages + 1)]
    out = io.BytesIO()
    sheets[0].save(out, kind, save_all=True, append_images=sheets[1:])
    return out.getvalue()


@pytest.fixture()
def read(monkeypatch) -> list[int]:
    """The pages OCR read, by number, instead of reading them. No file has time for more than its first page."""
    seen: list[int] = []

    def text(data: bytes) -> str:
        with Image.open(io.BytesIO(data)) as picture:
            seen.append(picture.width - 100)
        return f"Clause {seen[-1]} of the lease says what the tenant pays"

    monkeypatch.setattr(ocr, "engine_name", lambda: "RapidOCR")
    monkeypatch.setattr(ocr, "_page_text", text)
    monkeypatch.setattr(vision, "picture_turn", lambda *_: 0)
    monkeypatch.setattr(long_scans, "FILE_SECONDS", 0.0)
    return seen


def drop(settings, name: str, *files: tuple[str, bytes], body: str = "Please see attached.") -> None:
    message = EmailMessage()
    message["Subject"], message["From"], message["To"] = f"About {name}", "Dana Reyes <dana@harborlease.com>", "me@taz.com"
    message["Date"], message["Message-ID"] = "Mon, 14 Sep 2026 10:00:00 +0000", f"<{name}@harborlease.com>"
    message.set_content(body)
    for filename, data in files:
        message.add_attachment(data, maintype="application", subtype="octet-stream", filename=filename)
    settings.inbox_incoming.mkdir(parents=True, exist_ok=True)
    (settings.inbox_incoming / f"{name}.eml").write_bytes(message.as_bytes())


def stored(store, email_id: str) -> str:
    return store.get_email(email_id).attachments[0].extracted_text


def test_a_long_scan_is_read_in_part_while_mail_comes_in_and_says_so(store, settings, read):
    drop(settings, "a", ("lease.pdf", scan(5)))
    drop(settings, "b", ("one.pdf", scan(1)))
    long, short = ingest_folder(store, settings)
    assert read == [1, 1], "the first page of each"
    text = stored(store, long.id)
    assert text.startswith("[CloseDesk hasn't read scanned pages 2 to 5 yet, so what they say is missing here.")
    assert "[Scanned page 1 read with OCR" in text and "Clause 1 of" in text and "looks scanned" not in text
    assert text.count(long_scans.NOT_YET) == 4 and documents.read_in_part(text) and vision.looks_scanned(long.attachments[0])
    assert documents.opening(text, 280).startswith("[CloseDesk hasn't read"), "what the file's card shows, in both views"
    assert stored(store, short.id).startswith("[Scanned page 1 read with OCR")


def test_the_rest_is_read_once_the_mail_is_in(store, settings, read):
    drop(settings, "a", ("lease.pdf", scan(5)))
    drop(settings, "b")
    steps = []
    result = run_overnight(store, settings, sync_graph=False, on_progress=lambda stage, i, n, note: steps.append((stage, note)))
    assert read == [1, 2, 3, 4, 5] and result["scans_finished"] == 1
    assert steps.index(("importing", "b.eml")) < steps.index(("scans", "lease.pdf, page 2")) < steps.index(("scans", "lease.pdf, page 5"))
    [email] = [email for email in store.list_emails() if email.subject == "About a"]
    text = stored(store, email.id)
    assert text.startswith("[Scanned pages 1, 2, 3, 4, 5 read with OCR: check figures against the file.]\n\n[page 1]\n")
    assert long_scans.NOT_YET not in text and "[page 5]\nClause 5 of" in text and not documents.read_in_part(text)
    assert run_overnight(store, settings, sync_graph=False)["scans_finished"] == 0 and len(read) == 5


def test_the_same_text_as_when_read_at_once(store, settings, read, monkeypatch):
    drop(settings, "a", ("lease.pdf", scan(12)))
    [email] = ingest_folder(store, settings)
    long_scans.read_rest(store, settings)
    assert stored(store, email.id) == documents.pdf_text(scan(12))


@pytest.mark.parametrize("words", ["", "Page one of it\n[page 1]\nand what is under its number, in enough words to be read"])
def test_pages_with_nothing_or_a_page_number_on_them_read_as_when_read_at_once(store, settings, read, monkeypatch, words):
    monkeypatch.setattr(ocr, "_page_text", lambda data: words)
    monkeypatch.setattr(long_scans, "EMAIL_SECONDS", 0.0)
    drop(settings, "a", ("notes.pdf", scan(3)))
    [email] = ingest_folder(store, settings)
    long_scans.read_rest(store, settings)
    assert stored(store, email.id) == documents.pdf_text(scan(3))
    assert vision.looks_scanned(store.get_email(email.id).attachments[0]), "a model that sees may still read them"


def test_pages_past_the_end_of_a_text_cut_short_are_not_waited_for(store, settings, read, monkeypatch):
    monkeypatch.setattr(documents, "MAX_TEXT", 420)
    monkeypatch.setattr(ocr, "_page_text", lambda data: "Clause of the lease\n" * 9)
    drop(settings, "a", ("lease.pdf", scan(4)))
    [email] = ingest_folder(store, settings)
    long_scans.read_rest(store, settings)
    text = stored(store, email.id)
    assert "hasn't read" not in text and documents.STOPPED in text and store.scans_waiting() == []


def test_a_fax_of_many_pages_waits_too(store, settings, read):
    drop(settings, "a", ("fax.tiff", scan(3, "TIFF")))
    [email] = ingest_folder(store, settings)
    assert read == [1] and "hasn't read scanned pages 2 and 3 yet" in stored(store, email.id)
    assert long_scans.read_rest(store, settings) == 1
    assert "[page 3]\nClause 3 of" in stored(store, email.id) and "hasn't" not in stored(store, email.id)


def test_an_email_of_many_scans_has_a_limit_as_a_whole(store, settings, read, monkeypatch):
    monkeypatch.setattr(long_scans, "EMAIL_SECONDS", 0.0)
    drop(settings, "a", ("one.pdf", scan(1)), ("photo.png", scan(1, "PNG")))
    [email] = ingest_folder(store, settings)
    assert read == [] and all(long_scans.waits(att.extracted_text) for att in store.get_email(email.id).attachments)
    assert long_scans.read_rest(store, settings) == 2 and read == [1, 1]
    assert not any(long_scans.waits(att.extracted_text) for att in store.get_email(email.id).attachments)


def test_a_file_read_by_itself_is_read_whole(read):
    documents.pdf_text(scan(4))
    assert read == [1, 2, 3, 4]


def test_a_bill_on_a_page_read_later_is_a_bill(store, settings, read, monkeypatch):
    def text(data: bytes) -> str:
        with Image.open(io.BytesIO(data)) as picture:
            page = picture.width - 100
        return "Cover sheet for the enclosed" if page == 1 else "INVOICE\nInvoice number INV-20417\nInvoice date 09/10/2026\nDue date 10/10/2026\nTotal due $4,846.75"

    monkeypatch.setattr(ocr, "_page_text", text)
    drop(settings, "a", ("scan.pdf", scan(2)))
    [email] = ingest_folder(store, settings)
    assert store.get_email(email.id).extracted.payable is None
    long_scans.read_rest(store, settings)
    email = store.get_email(email.id)
    assert email.extracted.payable == 4846.75 and email.extracted.invoice_numbers == ["INV-20417"]
    assert any("INV-20417" in item.title for item in email.actions)


def test_account_numbers_on_a_page_read_later_are_masked(store, settings, read, monkeypatch):
    monkeypatch.setattr(ocr, "_page_text", lambda _data: "Bank account number 123456789012 at First Bank of Boise")
    drop(settings, "a", ("scan.pdf", scan(2)))
    [email] = ingest_folder(store, settings)
    long_scans.read_rest(store, settings)
    att = store.get_email(email.id).attachments[0]
    assert "123456789012" not in att.extracted_text and att.extracted_text.count("9012") == 2 and att.extracted_fields.account_last4 == ["9012"]


def test_the_fraud_check_sees_a_page_read_later_before_it_is_kept(store, settings, read, monkeypatch):
    from controller_inbox import fraud

    kept = []
    monkeypatch.setattr(fraud, "check_read", lambda store, settings, email, new, **_: kept.append((new, long_scans.NOT_YET in stored(store, email.id))))
    drop(settings, "a", ("scan.pdf", scan(2)))
    ingest_folder(store, settings)
    long_scans.read_rest(store, settings)
    assert kept == [([("scan.pdf", "Clause 2 of the lease says what the tenant pays")], True)]


def test_closed_on_the_way_it_goes_on_from_the_page_it_was_at(store, settings, read, monkeypatch):
    drop(settings, "a", ("lease.pdf", scan(4)))
    [email] = ingest_folder(store, settings)
    real = ocr._page_text

    def closed(data: bytes) -> str:
        if len(read) == 2:
            raise KeyboardInterrupt
        return real(data)

    monkeypatch.setattr(ocr, "_page_text", closed)
    with pytest.raises(KeyboardInterrupt):
        long_scans.read_rest(store, settings)
    assert "hasn't read scanned pages 3 and 4 yet" in stored(store, email.id)
    monkeypatch.setattr(ocr, "_page_text", real)
    assert long_scans.read_rest(store, settings) == 1 and read == [1, 2, 3, 4]


def test_a_page_closedesk_keeps_closing_on_is_left(store, settings, read, monkeypatch):
    drop(settings, "a", ("lease.pdf", scan(3)))
    [email] = ingest_folder(store, settings)
    real = documents._ocr_page

    def ends(data, number, page):
        if number == 2:
            raise KeyboardInterrupt
        return real(data, number, page)

    monkeypatch.setattr(documents, "_ocr_page", ends)
    for _start in range(long_scans.TRIES):
        with pytest.raises(KeyboardInterrupt):
            long_scans.read_rest(store, settings)
    assert long_scans.read_rest(store, settings) == 1
    text = stored(store, email.id)
    assert text.startswith("[CloseDesk didn't read scanned page 2. Open the file to see it.]") and "Clause 3 of" in text and documents.read_in_part(text)


def test_a_file_that_was_not_kept_says_its_pages_are_not_read(store, settings, read):
    drop(settings, "a", ("lease.pdf", scan(3)))
    [email] = ingest_folder(store, settings)
    (folder_mail.kept_folder(settings, email.id) / "lease.pdf").unlink()
    long_scans.read_rest(store, settings)
    assert "didn't read scanned pages 2 and 3" in stored(store, email.id) and not store.scans_waiting()


def test_pages_past_the_most_that_are_read_say_so(read, monkeypatch):
    monkeypatch.setattr(documents, "MAX_OCR_PAGES", 2)
    text = documents.pdf_text(scan(4))
    assert text.startswith("[CloseDesk didn't read scanned pages 3 and 4. Open the file to see them.]") and read == [1, 2]
    assert f"[page 4]\n{long_scans.LEFT}" in text


def test_stop_leaves_the_rest_of_the_mail_in_the_drop_folder(store, settings, read, monkeypatch):
    monkeypatch.setattr(long_scans, "FILE_SECONDS", 60.0)
    drop(settings, "a", ("lease.pdf", scan(4)))
    drop(settings, "b")
    report: dict = {}
    [email] = ingest_folder(store, settings, report=report, should_stop=lambda: len(read) >= 2)
    assert read == [1, 2] and "hasn't read scanned pages 3 and 4 yet" in stored(store, email.id)
    assert report["left"] == "1 file wasn't read and stays in the drop folder. You clicked Stop. It is read on the next run."
    assert [path.name for path in settings.inbox_incoming.glob("*.eml")] == ["b.eml"]
    assert len(ingest_folder(store, settings)) == 1


@pytest.mark.parametrize(("stage", "notice"), [("importing", "stopping-mail"), ("scans", "stopping-scans")])
def test_stop_is_offered_while_mail_is_read(stage, notice):
    from controller_inbox.web_common import NOTICES

    job = ProcessJob()
    job.state = "running"
    job.progress(stage, 1, 1707, "a-contract.eml")
    assert job.snapshot()["can_stop"] and services.stop_processing(job) == notice and "next time" in NOTICES[notice]
    assert job.stopping and not job.snapshot()["can_stop"]


def test_the_outlook_sync_reads_the_rest_too(store, settings, read, monkeypatch):
    from controller_inbox import overnight

    drop(settings, "a", ("lease.pdf", scan(2)))
    ingest_folder(store, settings)
    monkeypatch.setattr(overnight, "_sync_outlook", lambda *_a, **_k: {})
    outlook_run(store, settings)
    assert read == [1, 2] and not store.scans_waiting()


def test_the_file_closedesk_was_closed_on_is_not_the_first_it_reads(store, settings, monkeypatch):
    for name in ("a", "b", "c"):
        drop(settings, name)
    real, order = folder_mail._read_batch, []

    def hangs(path, sidecars):
        order.append(path.name)
        if path.name == "a.eml":
            raise KeyboardInterrupt
        return real(path, sidecars)

    monkeypatch.setattr(folder_mail, "_read_batch", hangs)
    for _start in range(folder_mail.CLOSED_MOST):
        with pytest.raises(KeyboardInterrupt):
            ingest_folder(store, settings)
    assert order == ["a.eml", "b.eml", "c.eml", "a.eml", "a.eml"], "the other mail comes in on the second start"
    report: dict = {}
    assert ingest_folder(store, settings, report=report) == [] and report["failed"][0]["file"] == "a.eml"
    assert (settings.inbox_failed / "a.eml").is_file()
    assert "closed 3 times while it was reading this file" in unread_files.view(store, settings)["items"][0]["text"]
    # Put back, it is tried again.
    (settings.inbox_failed / "a.eml").rename(settings.inbox_incoming / "a.eml")
    monkeypatch.setattr(folder_mail, "_read_batch", real)
    assert len(ingest_folder(store, settings)) == 1
    assert json.loads(store.get_state(folder_mail._BeingRead.KEY)) == {"now": "", "closed": {}}


def test_a_very_large_file_is_read_after_the_others(store, settings, monkeypatch):
    monkeypatch.setattr(folder_mail, "LARGE_BYTES", 50_000)
    drop(settings, "a", ("big.bin", b"\0" * 60_000))
    drop(settings, "b")
    assert [email.subject for email in ingest_folder(store, settings)] == ["About b", "About a"]


def test_a_damaged_pdf_is_given_up_on(monkeypatch):
    monkeypatch.setattr(long_scans, "OPEN_SECONDS", 0.2)
    began = time.monotonic()
    with pytest.raises(Exception):  # noqa: B017 - pypdf's own error, which the card's words stand in for
        documents.pdf_text(b"%PDF-1.4\n" + b"x" * 30_000_000)
    assert time.monotonic() - began < 10


@pytest.mark.parametrize(("numbers", "said"), [([4], "4"), ([2, 3], "2 and 3"), (list(range(4, 31)), "4 to 30"), ([1, 2, 3, 9], "1 to 3 and 9"), ([1, 3, 5], "1, 3 and 5")])
def test_pages_are_named_in_words(numbers, said):
    assert long_scans.page_ranges(numbers) == said
