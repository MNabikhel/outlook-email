import io
import zipfile
from email.message import EmailMessage
from pathlib import Path

from controller_inbox.demo import _pdf
from controller_inbox.extract import extract_text_from_bytes, explode_archives
from controller_inbox.folder_mail import ingest_folder
from controller_inbox.learn import record_correction
from controller_inbox.models import DocumentType, RawAttachment


def _eml(path: Path, *, subject: str, sender: str, body: str, attachments: list[tuple[str, bytes, str]] | None = None) -> None:
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["Date"] = "Tue, 22 Sep 2026 09:00:00 -0400"
    message.set_content(body)
    for name, payload, subtype in attachments or []:
        maintype, subtype = subtype.split("/", 1)
        message.add_attachment(payload, maintype=maintype, subtype=subtype, filename=name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(message.as_bytes())


def test_drop_folder_reads_eml_pdf_and_sidecar(store, settings):
    settings.ensure_data_dir()
    pdf = _pdf("Invoice INV-555 Amount due $2,200.00 Due date October 1, 2026 Vendor: Harbor Packaging")
    _eml(
        settings.inbox_incoming / "Harbor invoice.eml",
        subject="Invoice INV-555 from Harbor Packaging",
        sender="Harbor AP <ap@harbor.example>",
        body="Please enter invoice INV-555. Amount due $2,200.00. Due October 1, 2026.",
        attachments=[("INV-555.pdf", pdf, "application/pdf")],
    )
    side = settings.inbox_attachments / "Harbor invoice"
    side.mkdir(parents=True)
    side.joinpath("notes.txt").write_text("Vendor: Harbor Packaging invoice support", encoding="utf-8")

    records = ingest_folder(store, settings)
    assert len(records) == 1
    email = records[0]
    assert email.category == DocumentType.AP_INVOICE
    assert email.extracted.primary_invoice == "INV-555"
    names = {att.filename for att in email.attachments}
    assert names == {"INV-555.pdf", "notes.txt"}
    assert any("INV-555" in att.extracted_text for att in email.attachments)
    assert not (settings.inbox_incoming / "Harbor invoice.eml").exists()
    assert list(settings.inbox_processed.rglob("*.eml"))
    extracted = list((settings.inbox_extracted / email.id).iterdir())
    assert {path.name for path in extracted} == names


def test_correction_teaches_the_sender_but_not_fraud(store, settings):
    settings.ensure_data_dir()
    _eml(
        settings.inbox_incoming / "week1.eml",
        subject="Weekly pack",
        sender="Jordan <jordan@vendor.example>",
        body="Please review the attached file.",
        attachments=[("notes.txt", b"hello from jordan", "text/plain")],
    )
    first = ingest_folder(store, settings)[0]
    record_correction(
        store,
        settings,
        email_id=first.id,
        corrected_category="expense_report",
        reason="Jordan's weekly pack is always an expense report.",
    )
    saved = store.get_email(first.id)
    assert saved.category == DocumentType.EXPENSE_REPORT
    assert "user_trained" in saved.flags
    assert settings.training_path.read_text(encoding="utf-8").count("expense_report") == 1

    _eml(
        settings.inbox_incoming / "week2.eml",
        subject="Weekly pack 2",
        sender="Jordan <jordan@vendor.example>",
        body="Another file for you.",
        attachments=[("notes2.txt", b"more notes", "text/plain")],
    )
    _eml(
        settings.inbox_incoming / "wire.eml",
        subject="Updated banking instructions",
        sender="Jordan <jordan@vendor.example>",
        body="Our bank details have changed. Please use the following account and do not use the previous account.",
    )
    second = {item.subject: item for item in ingest_folder(store, settings)}
    assert second["Weekly pack 2"].category == DocumentType.EXPENSE_REPORT
    assert "user_trained" in second["Weekly pack 2"].flags
    assert second["Updated banking instructions"].category == DocumentType.PAYMENT_INSTRUCTION_CHANGE
    assert "fraud_risk" in second["Updated banking instructions"].flags


def test_zip_and_office_files_are_read():
    from openpyxl import Workbook
    from pptx import Presentation

    book = Workbook()
    book.active.append(["Invoice", "INV-900", "Amount due", 4400])
    buf = io.BytesIO()
    book.save(buf)
    text = extract_text_from_bytes("book.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", buf.getvalue())
    assert "INV-900" in text

    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.title.text = "Bank reconciliation outstanding checks"
    out = io.BytesIO()
    deck.save(out)
    ppt = extract_text_from_bytes("close.pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation", out.getvalue())
    assert "outstanding checks" in ppt

    zipped = io.BytesIO()
    with zipfile.ZipFile(zipped, "w") as archive:
        archive.writestr("inside.txt", "Invoice INV-42 amount due $10.00")
    exploded = explode_archives(
        [RawAttachment(id="z", filename="docs.zip", content_type="application/zip", size_bytes=10, content=zipped.getvalue())]
    )
    assert exploded[0].filename == "inside.txt"
    assert b"INV-42" in exploded[0].content


def test_a_zip_bomb_is_not_unpacked(monkeypatch):
    import os

    from controller_inbox import extract

    def explode(entries: dict[str, bytes]) -> list[str]:
        zipped = io.BytesIO()
        with zipfile.ZipFile(zipped, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, payload in entries.items():
                archive.writestr(name, payload)
        item = RawAttachment(id="z", filename="ledgers.zip", content_type="application/zip", size_bytes=1, content=zipped.getvalue())
        return [part.filename for part in explode_archives([item])]

    # Zeros shrink a thousandfold: each entry is under the 30 MB limit, but no real document packs like that.
    # The zip itself is kept beside the file that was unpacked, and its text names the ones that weren't.
    assert explode({"ledger_1.csv": b"0" * 20_000_000, "notes.txt": b"Invoice INV-42", "ledger_2.csv": b"0" * 20_000_000}) == ["notes.txt", "ledgers.zip"]
    # And what all the entries unpack to together is capped.
    monkeypatch.setattr(extract, "MAX_UNZIPPED", 2_500)
    assert explode({f"scan_{n}.bin": os.urandom(1_000) for n in range(4)}) == ["scan_0.bin", "scan_1.bin", "ledgers.zip"]


def test_attachments_read_by_an_older_reader_are_read_again_once(store, settings, mail):
    from controller_inbox.documents import READER_VERSION
    from controller_inbox.folder_mail import READER_KEY, reread_attachments

    budget = mail["Q4 budget draft"]
    sheet = next(att for att in budget.attachments if att.filename == "Q4 budget.xlsx")
    store.set_attachment_text(sheet.id, '[sheet "Budget" A1:E4]\nA2: Ads | B2: 1,000')
    store.set_state(READER_KEY, "1")
    seen = []
    assert reread_attachments(store, settings, on_progress=lambda i, n, name: seen.append(name)) == 1
    again = next(att for att in store.get_email(budget.id).attachments if att.filename == "Q4 budget.xlsx")
    assert "A2 (Line): Ads" in again.extracted_text
    assert "Q4 budget.xlsx" in seen and store.get_state(READER_KEY) == READER_VERSION
    assert reread_attachments(store, settings) == 0


def test_only_files_that_were_cut_short_are_read_again_after_version_19(store, settings, mail):
    from controller_inbox import documents
    from controller_inbox.folder_mail import READER_KEY, reread_attachments

    budget = mail["Q4 budget draft"]
    sheet = next(att for att in budget.attachments if att.filename == "Q4 budget.xlsx")
    seen = []
    # Version 20 cuts a very long file elsewhere: the rest of the mail isn't read again for that. Version 22 reads Word
    # files differently, so the one here is read again.
    store.set_state(READER_KEY, "19")
    assert reread_attachments(store, settings, on_progress=lambda i, n, name: seen.append(name)) == 0 and seen == ["Offsite memo.docx"]
    seen.clear()
    store.set_attachment_text(sheet.id, f'[sheet "Budget" A1:E4]\nA2: Ads | B2: 1,000\n{documents.STOPPED}')
    store.set_state(READER_KEY, "19")
    assert reread_attachments(store, settings, on_progress=lambda i, n, name: seen.append(name)) == 1 and "Q4 budget.xlsx" in seen
    again = next(att for att in store.get_email(budget.id).attachments if att.filename == "Q4 budget.xlsx")
    assert "A2 (Line): Ads" in again.extracted_text


def test_a_bill_whose_euro_sign_was_lost_gets_it_back(store, settings):
    from datetime import date

    from controller_inbox import bills
    from controller_inbox.folder_mail import READER_KEY, ingest_folder, reread_attachments
    from controller_inbox.teach import bills_read_again
    from msgfactory import write_msg
    from pdffactory import Text, build_pdf

    def paper(name, sign):
        return build_pdf([[Text(72, 720, "INVOICE"), Text(72, 700, f"Invoice Number: {name}"), Text(72, 680, "Bill To: Acme"), Text(72, 660, f"Total due {sign}2,100.00")]])

    settings.ensure_data_dir()
    for name, sign in (("KM-20931", "€"), ("KM-20932", "$")):
        write_msg(settings.inbox_incoming / f"{name}.msg", f"Invoice {name}", "Invoice attached.", sender_name="Kessler", sender_email="r@kessler.example",
                  attachments=[(f"{name}.pdf", paper(name, sign), "application/pdf")])
    email = next(email for email in ingest_folder(store, settings) if "20931" in email.subject)
    [att] = email.attachments
    att.extracted_text = att.extracted_text.replace("€", "")  # as version 20 read it
    att.extracted_fields.currencies, email.extracted.currencies = {}, {}
    store.upsert_email(email)
    bills_read_again(store, settings), bills_read_again(store, settings)
    store.set_state(READER_KEY, "20")
    seen = []
    assert reread_attachments(store, settings, on_progress=lambda i, n, name: seen.append(name)) == 1
    assert seen == ["KM-20931.pdf"], "only the files whose figures have no sign at all"
    bills_read_again(store, settings)
    assert store.get_email(email.id).extracted.primary_amount_text == "€2,100.00"
    assert "€2,100.00" in bills.board(store, settings, date.fromisoformat(email.received_at[:10]))["totals"]


def test_reading_again_keeps_account_numbers_masked(store, settings, mail):
    from controller_inbox.folder_mail import READER_KEY, reread_attachments

    scam = mail["Updated remittance details"]
    letter = scam.attachments[0]
    store.set_attachment_text(letter.id, "[page 1]\nold text")
    store.set_state(READER_KEY, "1")
    reread_attachments(store, settings)
    text = store.get_email(scam.id).attachments[0].extracted_text
    assert "****8899" in text and "5566778899" not in text


def test_after_version_22_only_a_file_of_tabs_is_read_again():
    from controller_inbox.folder_mail import _reads_the_same

    assert not _reads_the_same("22", "remittance.tsv", "A1: Harlan, Inc | B1: 250.00")  # it was 1,250.00, cut at its comma
    assert all(_reads_the_same("22", name, "Total $1,250.00") for name in ("invoice.pdf", "budget.xlsx", "list.csv"))
    assert not _reads_the_same("18", "invoice.pdf", "Total $1,250.00")


def test_version_25_reads_again_only_what_it_reads_differently():
    """Words an older kind of Word file hides, and a very long PDF whose bill may be on a page that was left out."""
    from controller_inbox.documents import STOPPED
    from controller_inbox.folder_mail import _reads_the_same

    for before in ("23", "24"):
        assert not any(_reads_the_same(before, name, "Total $8,000.00") for name in ("invoice.rtf", "invoice.doc", "invoice.xml"))
        assert not _reads_the_same(before, "booklet.pdf", f"[page 1]\nWelcome\n\n{STOPPED}")
        assert _reads_the_same(before, "invoice.pdf", "Total $8,000.00")
    assert _reads_the_same("24", "invoice.docx", "Total $8,000.00") and _reads_the_same("24", "invoice.xlsx", "A2: Due date | B2: 46374")


def test_version_24_reads_again_only_what_it_reads_differently():
    """Words a Word file hides, and a workbook's days that were numbers, in mail filed before the update."""
    from controller_inbox.folder_mail import _reads_the_same

    for before in ("22", "23"):
        assert not _reads_the_same(before, "invoice.docx", "Total $8,000.00\nTotal $1,500.00")
        assert not _reads_the_same(before, "invoice.xlsx", "A2: Due date | B2: 46374")
        assert not _reads_the_same(before, "invoice.xlsx", "A2: Due date | B2: 46,374")
        assert _reads_the_same(before, "invoice.xlsx", "A2: Total | B2: 46,374.50 | C2: 146,374")
        assert _reads_the_same(before, "invoice.pdf", "Customer 46374")
    assert _reads_the_same("23", "remittance.tsv", "A1: Harlan | B1: 250.00")
