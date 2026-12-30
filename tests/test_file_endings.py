"""What a file is called and is, the same on every computer: Windows without Office doesn't know ".xlsx" by itself."""

from __future__ import annotations

import io
import sqlite3
import zipfile

import pytest

from controller_inbox import folder_mail

pytestmark = pytest.mark.opens_for_real  # about the database's files, or how it is opened (conftest.py)


def _office(inside: str) -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as made:
        made.writestr(inside, "x")
    return data.getvalue()


@pytest.fixture(autouse=True)
def knows_nothing(monkeypatch):
    monkeypatch.setattr(folder_mail.mimetypes, "guess_type", lambda name, *more: (None, None))


@pytest.mark.parametrize("name, data", [
    ("Q4 budget.xlsx", _office("xl/workbook.xml")), ("GL.XLSM", _office("xl/workbook.xml")), ("Offsite memo.docx", _office("word/document.xml")),
    ("Deck.pptx", _office("ppt/presentation.xml")), ("Invoice.pdf", b"%PDF-1.7"), ("scan.TIFF", b"II*\x00"), ("photo.jpeg", b"\xff\xd8\xff\xe0"),
])
def test_a_name_with_its_ending_gets_no_second_one(name, data):
    assert folder_mail.typed_name(name, "", data) == name


def test_a_name_without_one_still_gets_the_right_one():
    assert folder_mail.typed_name("Q4 budget", "", _office("xl/workbook.xml")) == "Q4 budget.xlsx"
    assert folder_mail.typed_name("Invoice", "", b"%PDF-1.7") == "Invoice.pdf"


def test_the_kind_is_known_by_the_name():
    assert folder_mail.kind_by_name("a.pdf") == "application/pdf" and folder_mail.kind_by_name("a.JPG") == "image/jpeg"
    assert "spreadsheetml" in folder_mail.kind_by_name("a.xlsx") and folder_mail.kind_by_name("a.qqq") == ""


def test_the_database_stays_open_through_a_run(store):
    journal = store.path.with_name(store.path.name + "-wal")
    with store.kept_open():
        store.set_state("a", "1")
        assert journal.exists(), "not packed away after each change"
        store.set_state("b", "2")
    assert not journal.exists() and store.get_state("a") == "1" and store.get_state("b") == "2"
    with sqlite3.connect(store.path) as other:
        assert other.execute("SELECT COUNT(*) FROM sync_state WHERE key IN ('a', 'b')").fetchone()[0] == 2
