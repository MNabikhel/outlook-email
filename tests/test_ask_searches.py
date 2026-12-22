"""What Ask CloseDesk finds, counts and reads: its searches say how much they leave out, its tools hand over the whole
of a file, and an email's own text is read next to its files."""

from __future__ import annotations

import io

from openpyxl import Workbook

from controller_inbox import agent, documents
from controller_inbox.models import AttachmentRecord, DocumentType, EmailRecord, ExtractedFields, Importance


def email_record(id_, subject, body, *, sender="Jo Park", address="jo@clearwater-supply.com", received="2026-09-10T15:00:00+00:00",
                 files=(), flags=(), category=DocumentType.OTHER, source="folder") -> EmailRecord:
    return EmailRecord(
        id=id_, subject=subject, sender_name=sender, sender_email=address, received_at=received, body_text=body, body_preview=body[:200],
        has_attachments=bool(files), outlook_importance="normal", is_read=False, category=category, category_confidence=0,
        importance=Importance.LOW, importance_score=0, flags=list(flags), extracted=ExtractedFields(), source=source,
        attachments=[
            AttachmentRecord(
                id=f"{id_}:{n}", email_id=id_, filename=name, content_type="", size_bytes=len(text), sha256="", extracted_text=text,
                document_type=DocumentType.OTHER, document_confidence=0, extracted_fields=ExtractedFields(),
            )
            for n, (name, text) in enumerate(files)
        ],
    )


def _workspace(store, settings, files=(), body="See attached.", **fields):
    store.upsert_email(email_record("tools-1", "Statements", body, files=files, **fields))
    return agent.Workspace(store, settings, [store.get_email("tools-1")], question="q", current_id="tools-1")


def test_find_in_file_takes_the_files_in_turn_and_says_what_else_matches(store, settings):
    """Four sections of the first file were handed over as if they were all: 35 matched, in five files."""
    files = [(f"stmt{n}.pdf", "\n".join(f"[page {page}]\nHarbor Steel invoice {n}{page} amount $1,{page}00.00" for page in range(1, 8))) for n in range(5)]
    ws = _workspace(store, settings, files)
    said = agent.run_tool(ws, "find_in_file", {"email": "1", "query": "Harbor Steel"}, limit=6000)
    assert said.startswith("35 sections match; only the closest 4 are given here. The others are in stmt4.pdf: page 1, "), said[:200]
    assert all(f"stmt{n}.pdf · [page 1]" in said for n in range(4)) and "stmt0.pdf: page 2, page 3, page 4, page 5, page 6, page 7" in said
    # The one section with every word comes first, and is all there is to read.
    one = agent.run_tool(ws, "find_in_file", {"email": "1", "query": "invoice 23"}, limit=6000)
    assert one.startswith("stmt2.pdf · [page 3]") and one.endswith("(31 more sections have fewer of these words.)"), one


LONG_LETTER = "Hi Dan,\n\n" + "\n\n".join(
    f"{n}. Following our call I have set out below the position on each of the open contracts, including changes agreed with the site team." for n in range(1, 31)
) + "\n\nThe retainage to release is $73,415.22."


def test_a_long_email_can_be_read_past_its_start(store, settings):
    ws = _workspace(store, settings, body=LONG_LETTER)
    opened = agent.run_tool(ws, "open_email", {"email": "1"}, limit=6000)
    assert "73,415.22" not in opened
    assert 'The email goes on: this is 2,500 of its 4,0' in opened and 'file "email text" and part "part 2" reads on' in opened, opened[2300:]
    found = agent.run_tool(ws, "find_in_file", {"email": "1", "query": "retainage"}, limit=6000)
    assert found.startswith("the email's text · [part 3]") and "$73,415.22" in found
    read = agent.run_tool(ws, "read_file", {"email": "1", "file": "email text", "part": "part 3"}, limit=6000)
    assert "$73,415.22" in read and read.endswith("(End of file.)")
    assert agent.step_label("read_file", {"email": "1", "file": "email text", "part": "part 3"}, ws) == "Reading the email's text · part 3"
    # A file by that name is the file.
    ws = _workspace(store, settings, [("Email text.pdf", "[page 1]\nThe scanned letter.")], body=LONG_LETTER)
    assert "The scanned letter." in agent.run_tool(ws, "read_file", {"email": "1", "file": "email text"}, limit=6000)


def test_the_rest_of_a_long_email_keeps_its_warning_and_its_hold(store, settings):
    asked = (("find_in_file", {"query": "retainage"}), ("read_file", {"file": "email text", "part": "3"}))
    cleared = _workspace(store, settings, body=LONG_LETTER, flags=("fraud_risk", "fraud_cleared"))
    for name, args in asked:
        said = agent.run_tool(cleared, name, {"email": "1", **args}, limit=6000)
        assert said.startswith("Warning: payment-detail change") and "$73,415.22" in said, said
    held = _workspace(store, settings, body=LONG_LETTER, flags=("fraud_risk",))
    for name, args in asked:
        assert agent.run_tool(held, name, {"email": "1", **args}, limit=6000) == agent.HELD


def test_a_trace_too_long_to_show_lists_every_cell_the_total_uses():
    """A net of ten subtotals of twelve lines stopped in the seventh, and the last three were missing without a word."""
    book = Workbook()
    sheet = book.active
    sheet.title = "PL"
    totals = []
    for section in range(10):
        for month in range(12):
            sheet.append([f"Line {section}.{month}", 100 + month])
        totals.append(f"B{sheet.max_row + 1}")
        sheet.append([f"Subtotal {section}", f"=SUM(B{sheet.max_row - 11}:B{sheet.max_row})"])
    sheet.append(["Net", "=" + "+".join(totals)])
    said = documents.trace_cell(_saved(book), "PL", f"B{sheet.max_row}")
    assert all(f"  PL!{cell} ← =SUM(" in said for cell in totals), said
    assert said.splitlines()[-1].startswith("[Only the cells it uses itself are listed")
    # Even those too many to list: it says it stopped.
    sheet.append(["All", "=" + "+".join(f"B{row}" for row in range(1, 101))])
    many = documents.trace_cell(_saved(book), "PL", f"B{sheet.max_row}").splitlines()
    assert len(many) == 82 - 1 and many[-1].startswith("[Stopped here: PL!B132 uses more cells than these.")


def _saved(book) -> bytes:
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
