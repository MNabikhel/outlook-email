"""Work a file or an email is read without: each thing is done once, and what is read is the same."""

from __future__ import annotations

from datetime import date
from email.headerregistry import HeaderRegistry

import pytest

from controller_inbox import camelot_tables, documents, extract, ocr, pdf_layout
from controller_inbox.folder_mail import _parse_eml
from pdffactory import Text, build_pdf, sheet_rows

ROWS = [["Item", "Qty", "Amount"], *([f"Supplies phase {n}", f"{n + 3}", f"{n + 1},{n}25.50"] for n in range(1, 9))]


def _bill() -> bytes:
    return build_pdf([[Text(60, 760, "Harbor Supply", size=14, bold=True), *sheet_rows([(60, "left"), (300, "right"), (450, "right")], ROWS)]])


def test_a_pages_rows_are_asked_for_their_figures_once(monkeypatch):
    asked: list[str] = []
    real = pdf_layout._amount_cell
    monkeypatch.setattr(pdf_layout, "_amount_cell", lambda cell: asked.append(cell) or real(cell))
    rows = [pdf_layout.Line(700.0 - 13 * n, 10, words=[pdf_layout.Word(f"{n},{m}25.50", 60 + 90 * m, 100 + 90 * m, False) for m in range(4)]) for n in range(1, 40)]
    pdf_layout._same_columns(rows, list(range(len(rows))))
    assert len(asked) <= sum(len(row.words) for row in rows), "once a word, however many places the table could be cut at"


def test_the_second_readers_tables_are_the_same_without_the_order_of_the_text_blocks(tmp_path):
    camelot = pytest.importorskip("camelot")
    path = tmp_path / "bill.pdf"
    path.write_bytes(_bill())
    whole = [table.df.values.tolist() for table in camelot.read_pdf(str(path), pages="1", flavor="stream")]
    assert whole and camelot_tables.read(_bill(), [1]) == {1: [grid for grid in map(camelot_tables.clean, whole) if camelot_tables.is_data(grid)]}


def test_a_page_isnt_read_back_when_the_second_reader_has_only_its_own_rows(monkeypatch):
    page = "\n".join(["[table]", *(f"Item: {name} | Qty: {qty} | Amount: {amount}" for name, qty, amount in ROWS[1:])])
    monkeypatch.setattr(camelot_tables, "_our_rows", lambda block: pytest.fail("the page's tables were read back"))
    assert camelot_tables.combine(page, [camelot_tables.clean(ROWS)]) == page


def test_an_emails_header_is_read_once_however_often_it_is_asked_for(tmp_path, monkeypatch):
    read: list[tuple[str, str]] = []
    real = HeaderRegistry.__call__

    def counted(self, name, value):
        read.append((name, str(value)))
        return real(self, name, value)

    monkeypatch.setattr(HeaderRegistry, "__call__", counted)
    mail = tmp_path / "a.eml"
    mail.write_bytes(
        b'From: "Maya Chen" <maya@harbor.example>\r\nTo: ap@northwind.example\r\nSubject: Invoice 7741\r\nDate: Mon, 21 Dec 2026 09:00:00 -0800\r\n'
        b'Message-ID: <1@harbor.example>\r\nMIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary="b"\r\n\r\n--b\r\nContent-Type: text/plain\r\n\r\n'
        b'Attached.\r\n--b\r\nContent-Type: text/csv; name="lines.csv"\r\nContent-Disposition: attachment; filename="lines.csv"\r\n\r\na,b\r\n1,2\r\n--b--\r\n'
    )
    raw = _parse_eml(mail)
    assert (raw.subject, raw.sender_email, [att.filename for att in raw.attachments]) == ("Invoice 7741", "maya@harbor.example", ["lines.csv"])
    assert read and len(read) == len(set(read))


@pytest.mark.parametrize("text", [
    "Remit to account number 0045 7781 9921, routing 021000021",
    "IBAN DE89 3704 0044 0532 0130 00",
    "Account Number | Routing\n004577819921 | 021000021",
    "Office supplies, account 6100",
    "Nothing of the kind",
])
def test_bank_accounts_are_those_of_all_the_fields(text):
    fields = extract.extract_fields(text, as_of=date(2026, 12, 22))
    assert extract.bank_accounts(text) == (fields.account_last4, fields.mentions_routing_or_account)


def test_the_scan_readers_threads_sleep_while_they_wait():
    if ocr.engine_name() != "RapidOCR":
        pytest.skip("RapidOCR not installed")
    from rapidocr_onnxruntime.utils import infer_engine

    usual = infer_engine.SessionOptions
    engine = ocr._rapid_engine()
    assert infer_engine.SessionOptions is usual, "only CloseDesk's own reader is made so"
    for part in (engine.text_det.infer, engine.text_cls.infer, engine.text_rec.session):
        assert part.session.get_session_options().get_session_config_entry("session.intra_op.allow_spinning") == "0"


def test_a_page_printed_sideways_is_turned_once(monkeypatch):
    asked = []
    real = pdf_layout.page_turn
    monkeypatch.setattr(pdf_layout, "page_turn", lambda layout: asked.append(1) or real(layout))
    documents.pdf_text(_bill())
    assert len(asked) == 1
