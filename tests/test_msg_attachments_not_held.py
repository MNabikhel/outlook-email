"""An Outlook email whose attachment isn't a file CloseDesk can read (a OneDrive link, an embedded Excel object, an
item of a kind extract-msg doesn't know, one that is damaged) is still read, with its other files, and says what
it couldn't open."""

from __future__ import annotations

import io

import pytest

from controller_inbox import outlook_sync
from controller_inbox.demo import make_pdf
from controller_inbox.folder_mail import ingest_folder
from msgfactory import PDF, XLSX, build_message, without_the_file

LINK = "https://northwind-my.sharepoint.com/personal/maya/Documents/Q3%20accruals.xlsx"
TEXT = "Hi, the accruals are ready. Please approve them by Friday."


def _read(store, settings, data: bytes):
    path = settings.inbox_incoming / "mail.msg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    report: dict = {}
    records = ingest_folder(store, settings, report=report)
    assert not report["failed"], report["failed"]
    (record,) = records
    return record


def _with_a_link(**kwargs) -> bytes:
    message = build_message(
        "Q3 accruals", TEXT,
        attachments=[("Q3 accruals.xlsx", b"xx", XLSX), ("Invoice INV-7741.pdf", make_pdf([["Invoice INV-7741", "Total due $4,210.00"]]), PDF)],
        **kwargs,
    )
    return without_the_file(message, 7, LINK)


def test_an_email_with_a_onedrive_link_is_read_with_its_other_files(store, settings):
    record = _read(store, settings, _with_a_link())
    assert record.subject == "Q3 accruals" and "approve them by Friday" in record.body_text
    invoice, link = sorted(record.attachments, key=lambda att: att.filename)
    assert invoice.filename == "Invoice INV-7741.pdf" and "4,210.00" in invoice.extracted_text
    assert "Q3 accruals.xlsx" in link.filename and LINK in link.extracted_text
    assert "link" in link.extracted_text.lower()
    assert "missing_attachment" not in record.flags


@pytest.mark.parametrize("method", [0, 1, 2, 4])
def test_an_attachment_kept_somewhere_else_or_without_its_data_is_named(store, settings, method):
    message = build_message("Q3 accruals", TEXT, attachments=[("Q3 accruals.xlsx", b"xx", XLSX)])
    record = _read(store, settings, without_the_file(message, method))
    assert "approve them by Friday" in record.body_text
    (note,) = record.attachments
    assert "Q3 accruals.xlsx" in note.filename and "couldn't" in note.extracted_text


def _with_an_object(**streams: bytes):
    from aspose.email_foss.msg.mapi_message import MapiAttachment
    from aspose.email_foss.msg.writer import MsgStorage, MsgStream

    message = build_message("Budget", "See the sheet below and approve.")
    storage = MsgStorage(name="object")
    storage.add_stream(MsgStream("\x01Ole", b"\0" * 20))
    for name, data in streams.items():
        storage.add_stream(MsgStream(name, data))
    message.attachments.append(MapiAttachment(filename="Microsoft Excel Worksheet", attach_method=6, custom_storage=storage))
    return message.to_bytes()


def test_an_email_with_an_embedded_object_is_read(store, settings):
    record = _read(store, settings, _with_an_object(Workbook=b"abc"))
    assert "See the sheet below" in record.body_text
    (note,) = record.attachments
    assert "Microsoft Excel Worksheet" in note.filename and "couldn't" in note.extracted_text


def test_an_embedded_excel_sheet_is_read_when_the_email_holds_the_workbook(store, settings):
    from openpyxl import Workbook

    book, out = Workbook(), io.BytesIO()
    book.active.append(["Marketing", 1500])
    book.save(out)
    record = _read(store, settings, _with_an_object(Package=out.getvalue()))
    (sheet,) = record.attachments
    assert sheet.filename == "Microsoft Excel Worksheet.xlsx" and "Marketing" in sheet.extracted_text


@pytest.mark.parametrize("kind", ["IPM.Sharing", "IPM.Document", "IPM.InfoPathForm", "IPM.Recall.Report"])
def test_a_forwarded_item_of_a_kind_not_known_is_read_as_the_email_it_is(store, settings, kind):
    from aspose.email_foss import msg

    inner = build_message("Vendor list", "The new vendor is Harbor Hardware.", message_id="<inner@taz.com>",
                          attachments=[("vendors.pdf", make_pdf([["Harbor Hardware", "Net 30"]]), PDF)])
    inner.set_property(0x001A, msg.PropertyTypeCode.PTYP_STRING, kind)
    record = _read(store, settings, build_message("FW: Vendor list", "fyi", forwarded=[("Vendor list", inner)]).to_bytes())
    texts = {att.filename: att.extracted_text for att in record.attachments}
    assert "Harbor Hardware" in texts["Vendor list.txt"] and "Net 30" in texts["Vendor list › vendors.pdf"]


def test_a_forwarded_email_with_a_link_keeps_its_text(store, settings):
    outer = build_message("FW: accruals", "fyi", attachments=[("accruals.msg", _with_a_link(), "application/vnd.ms-outlook")])
    record = _read(store, settings, outer.to_bytes())
    texts = {att.filename: att.extracted_text for att in record.attachments}
    assert "approve them by Friday" in texts["accruals.txt"] and "4,210.00" in texts["accruals › Invoice INV-7741.pdf"]
    assert LINK in texts["accruals › Link to Q3 accruals.xlsx.txt"]


def test_the_outlook_sync_brings_in_an_email_with_a_link(store, settings):
    from test_outlook_sync import NOW, FakeOutlook

    class Outlook(FakeOutlook):
        def save_copy(self, entry_id, store_id, dest):
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(_with_a_link(message_id="<web@northwind.com>"))

    store.set_state(outlook_sync.CONSENT_KEY, "2026-09-01T00:00:00+00:00")
    outlook = Outlook()
    outlook.add("web", "Q3 accruals", minutes=5)
    report = outlook_sync.sync(store, settings, outlook, now=NOW)
    assert report["new"] == 1 and not report["failed"], report


def test_microsoft_365_names_a_file_shared_as_a_link():
    from controller_inbox.graph import GraphMailbox

    class Client:
        def _user_root(self):
            return "/me"

        def get_json(self, path, params=None):
            return {"value": [{"@odata.type": "#microsoft.graph.referenceAttachment", "id": "R1", "name": "Q3 accruals.xlsx", "size": 0}]}

    (note,) = GraphMailbox(Client()).get_attachments("m1")
    assert note.filename == "Link to Q3 accruals.xlsx.txt" and "link to a file" in note.content.decode()
