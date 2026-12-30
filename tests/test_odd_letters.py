"""Letters that only look like others (the Turkish dotless i and dotted capital I, the long s, the Kelvin sign) and digits
of other scripts: a word found with them is read as the plain word, and nothing stops."""

from __future__ import annotations

import ast
import re
from datetime import date, datetime, timezone
from email.message import EmailMessage
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from controller_inbox import documents, vision
from controller_inbox.config import Settings
from controller_inbox.extract import extract_fields
from controller_inbox.folder_mail import ingest_folder
from controller_inbox.patterns import ordinary, plain_letters
from controller_inbox.store import Store
from controller_inbox.web import create_app

TODAY = date(2026, 12, 22)
NOW = datetime(2026, 12, 22, 14, tzinfo=timezone.utc)
SRC = Path(__file__).parent.parent / "src" / "controller_inbox"

DOTLESS, DOTTED, LONG = str.maketrans("i", "\u0131"), str.maketrans("i", "\u0130"), str.maketrans("s", "\u017f")
KELVIN = str.maketrans("k", "\u212a")
FORMS = pytest.mark.parametrize("form", [DOTLESS, DOTTED, LONG, KELVIN], ids=["dotless i", "dotted capital I", "long s", "Kelvin sign"])


def _put(settings: Settings, name: str, subject: str, body: str, *, sender: str = "Harbor Steel <ar@harborsteel.example>", to: str = "Dana <dana@ridgeline.example>", files: tuple = ()) -> None:
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = sender, to, subject
    message["Date"] = "Mon, 21 Dec 2026 09:00:00 +0000"
    message["Message-ID"] = f"<{name}@odd.example>"
    message.set_content(body)
    for filename, (kind, sub), data in files:
        message.add_attachment(data, maintype=kind, subtype=sub, filename=filename)
    settings.ensure_data_dir()
    (settings.inbox_incoming / f"{name}.eml").write_bytes(bytes(message))


# The letters ------------------------------------------------------------------------------------------------------


def test_the_plain_letters_of_a_word():
    assert plain_letters("\u0130NVO\u0130CE") == plain_letters("\u0131nvo\u0131ce") == "invoice"
    assert plain_letters("\u017feptember 5\u212a") == "september 5k"
    assert ordinary("B\u0130R \u015eirketi, \u00e7ok") == "BiR \u015eirketi, \u00e7ok", "other letters stay as written"


@FORMS
@pytest.mark.parametrize("text", [
    "invoice total: $5.00",
    "Invoice AB-1\nInvoice total: $500.00\nPaid: $100.00\nBalance: $400.00",
    "Rechnung Nr. 2026-0412\nGesamtbetrag: 845,50 EUR\nZahlbar bis 5. September 2027",
    "Veuillez trouver la facture 2026-0412 : total 845,50 EUR, a regler avant le 5 janvier 2027.",
    "Invoice AB-7: please pay six hundred dollars by December 28, 2026.",
    "Please send us the signed form by the twenty-first of January.",
])
def test_a_text_with_odd_letters_is_read_as_the_plain_one(text: str, form: dict):
    # Only small letters are changed, and none inside a number of an invoice.
    plain, odd = extract_fields(text, as_of=TODAY), extract_fields(text.translate(form), as_of=TODAY)
    assert (odd.payable, odd.due_dates, odd.amounts) == (plain.payable, plain.due_dates, plain.amounts)


@FORMS
def test_an_email_with_odd_letters_comes_in(store: Store, settings: Settings, form: dict):
    body = "Invoice number: AB-1\nInvoice total: $500.00\nPaid: $100.00\nBalance: $400.00\nPlease pay six hundred dollars by Friday, in six instalments, by the twenty-first of January."
    _put(settings, "odd", "Bill for December", body.translate(form))
    _put(settings, "other", "Invoice AB-2", "Invoice number: AB-2\nAmount due: $75.00\nDue date: December 30, 2026")
    assert len(ingest_folder(store, settings, now=NOW)) == 2
    assert not list(settings.inbox_failed.glob("*"))


def test_a_rent_email_with_a_long_s_does_not_stop_month_end(store: Store, settings: Settings):
    _put(settings, "rent", "Rent", "\u017feptember rent of $3,800.00 is due. Invoice AB-9. Please pay by December 28, 2026.")
    ingest_folder(store, settings, now=NOW)
    client = TestClient(create_app(settings, store), headers={"X-CloseDesk": "1"}, raise_server_exceptions=False)
    assert client.get("/month-end").status_code == 200


@FORMS
@pytest.mark.parametrize("question", ["how much do we owe in swiss francs", "which bills are in swiss francs", "show me the first one", "what is the last bill?", "and in sterling?"])
def test_a_question_with_odd_letters_is_answered(store: Store, settings: Settings, question: str, form: dict):
    _put(settings, "one", "Invoice AB-2", "Invoice number: AB-2\nAmount due: CHF 75.00\nDue date: December 30, 2026")
    ingest_folder(store, settings, now=NOW)
    client = TestClient(create_app(settings, store), headers={"X-CloseDesk": "1"})
    said = client.post("/chat", json={"message": question.translate(form), "chat_id": "", "email_id": ""}).text
    assert "Something went wrong" not in said


def test_an_email_asking_by_a_day_named_with_a_long_s_comes_in(store: Store, settings: Settings):
    _put(settings, "day", "Accruals", "Please send me the accrual list by \u017faturday.")
    assert len(ingest_folder(store, settings, now=NOW)) == 1


def test_a_table_spanning_a_raised_number_of_rows_is_read():
    # "\u00b2".isdigit() is true, and int() refuses it.
    page = "<html><body><table><tr><td rowspan='\u00b2'>Steel</td><td>Amount</td></tr><tr><td>1,200.00</td></tr></table></body></html>"
    text = documents.extract_document("list.xls", "application/vnd.ms-excel", page.encode("utf-8"))
    assert "1,200.00" in text and "[extraction error" not in text


def test_a_word_that_begins_like_a_month_is_no_day():
    # "Mar" and "Jun" begin both: one number beside such a word is no date, and reading one stopped the check.
    assert not vision.dates("Marked 55120 and Juniper 10482")
    assert vision.dates("March 4, 2026")


def _looked_up(tree: ast.AST) -> list[int]:
    """The lines where a word a pattern found is put in small letters (or capitals) right inside a look-up that stops when
    the word isn't there: ``_TABLE[found["x"].lower()]``, ``_NAMES.index(found[1].lower())``."""
    def cased(node: ast.AST) -> bool:
        return any(
            isinstance(one, ast.Call) and isinstance(one.func, ast.Attribute) and one.func.attr in ("lower", "upper", "casefold", "title", "capitalize")
            and not any(isinstance(inner, ast.Call) and isinstance(inner.func, ast.Name) and inner.func.id in ("plain_letters", "ordinary") for inner in ast.walk(one))
            and any(isinstance(inner, ast.Subscript) or (isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute) and inner.func.attr == "group") for inner in ast.walk(one.func.value))
            for one in ast.walk(node))

    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load) and isinstance(node.value, ast.Name) and re.fullmatch(r"_?[A-Z][A-Z_]+", node.value.id) and cased(node.slice):
            lines.append(node.lineno)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "index" and node.args and cased(node.args[0]):
            lines.append(node.lineno)
    return lines


def test_no_word_a_pattern_found_is_looked_up_in_other_letters():
    """A pattern that takes small and capital letters alike finds "tot\u0131l" where "total" is meant, and a table has only the
    plain one: such a look-up goes through ``patterns.plain_letters``."""
    assert _looked_up(ast.parse('_CODE_OF[found["word"].lower()]')) and not _looked_up(ast.parse('_CODE_OF[plain_letters(found["word"])]'))
    found = [f"{path.name}:{line}" for path in sorted(SRC.glob("*.py")) for line in _looked_up(ast.parse(path.read_text(encoding="utf-8")))]
    assert found == []
