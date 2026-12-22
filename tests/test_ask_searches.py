"""What Ask CloseDesk finds, counts and reads: its searches say how much they leave out, its tools hand over the whole
of a file, and an email's own text is read next to its files."""

from __future__ import annotations

import io

import pytest
from openpyxl import Workbook

from controller_inbox import agent, assistant, documents, local_llm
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


# How many match --------------------------------------------------------------------------------------------------------
TODAY = "2026-09-22"


def ask(store, settings, question, email_id=None, **more):
    events = list(assistant.answer_stream(store, settings, question, email_id=email_id, today=TODAY, **more))
    said = ""
    for event in events:
        said = event["text"] if event["type"] == "revise" else said + event["text"] if event["type"] == "delta" else said
    return said, events


@pytest.fixture
def busy(store, settings):
    """25 emails from Maya, one that mentions her, and 12 invoices."""
    for n in range(25):
        store.upsert_email(email_record(
            f"maya-{n}", f"Site note {n}", f"Hello, about project {n}.", sender="Maya Chen", address="maya@taz.com", received=f"2026-09-{n % 20 + 1:02d}T15:00:00+00:00"))
    store.upsert_email(email_record("tom", "Lunch", "Is Maya coming? The Mayan place.", sender="Tom Reyes", address="tom@liftco.com"))
    for n in range(12):
        store.upsert_email(email_record(
            f"inv-{n}", f"Invoice INV-{n + 100}", f"Invoice for ${1000 + n}.00", sender=f"Vendor {n}", category=DocumentType.AP_INVOICE))
    return store


def _with_model(monkeypatch, answer):
    """A model that answers ``answer`` to any prompt; the prompts it was given."""
    given = []
    monkeypatch.setattr(assistant, "llm_active", lambda _s: True)
    monkeypatch.setattr(assistant, "context_length", lambda _s: 16384)

    def stream(_settings, messages, **_kwargs):
        given.append(messages[-1]["content"])
        yield answer

    monkeypatch.setattr(assistant, "stream_text", stream)
    return given


@pytest.mark.parametrize("question, first, last", [
    ("emails from Maya", "These emails match:", "25 emails are from “Maya”; the 6 that fit best are listed."),
    ("How many emails did Maya send me?", "25 emails are from “Maya”. These emails match:", "Only the 6 that fit best are listed."),
    ("anything about Maya?", "These emails match:", "26 emails mention “Maya”; the 6 that fit best are listed."),
    ("How many invoices do I have?", "12 emails are labelled “AP invoice”. These emails match:", "Only the 6 that fit best are listed."),
    ("How many emails are from Tom?", "1 email is from “Tom”:", "- **Lunch** · Tom Reyes [1]"),
])
def test_a_list_of_the_first_matches_says_how_many_there_are(busy, settings, question, first, last):
    said, _events = ask(busy, settings, question)
    lines = said.splitlines()
    assert lines[0].endswith(f"straight lookup. {first}") and lines[-1] == last, said


def test_matches_that_all_fit_are_listed_as_before(busy, settings):
    said, _events = ask(busy, settings, "emails from Tom")
    assert said.splitlines()[1:] == ["- **Lunch** · Tom Reyes [1]"], said
    # Nobody's emails have all these words: how many come close isn't known, and that is said.
    said, _events = ask(busy, settings, "Harbor crane project invoice lease notes")
    assert said.splitlines()[-1] == "Only the 6 that fit best are listed.", said


def test_the_model_is_told_how_many_match_and_its_short_count_is_put_right(busy, settings, monkeypatch):
    given = _with_model(monkeypatch, "Maya sent you 6 emails [1][2][3][4][5][6].")
    said, events = ask(busy, settings, "How many emails did Maya send me?")
    assert "CloseDesk's own count: 25 emails are from “Maya”. Only 6 of them are given here." in given[-1]
    assert said.endswith("\n\nCloseDesk's own count: 25 emails are from “Maya”.")
    # The right count needs nothing added, and is no figure that wasn't read.
    _with_model(monkeypatch, "Maya sent you 25 emails; the latest is [1].")
    said, events = ask(busy, settings, "How many emails did Maya send me?")
    assert said == "Maya sent you 25 emails; the latest is [1]." and not [event for event in events if event["type"] == "check"]
    # Days are no emails to count.
    given = _with_model(monkeypatch, "I can't tell [1].")
    said, _events = ask(busy, settings, "How many days until project 3 is done?")
    assert said == "I can't tell [1]." and "don't give their number as how many there are" in given[-1]


def test_the_search_tool_says_how_many_match(busy, settings):
    ws = agent.Workspace(busy, settings, [], question="q")
    said = agent.run_tool(ws, "search_mail", {"query": "Maya"}, limit=4000)
    assert said.startswith("Emails matching 'Maya' (26 emails mention “Maya”; the 5 that fit best are given here):"), said
    assert agent.run_tool(ws, "search_mail", {"query": "Tom"}, limit=4000).startswith("Emails matching 'Tom':")


# Which emails match ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("question", ["which bills have not been paid?", "invoices waiting to be paid", "invoices received this month"])
def test_a_question_about_the_invoices_lists_them(loaded, settings, question):
    said, _events = ask(loaded, settings, question)
    assert "INV-10482" in said and "Harbor Packaging" in said, said
    assert "remittance" not in said.lower() and "offer letter" not in said and "Close calendar" not in said and "ER-2291" not in said, said
    if "paid" in question:
        assert said.splitlines()[-1].startswith("CloseDesk can't see from the mail what has been paid: **Bills to pay**"), said
    else:  # looked at: the mail of those days
        assert "emails with a bill arrived this month:" in said, said


def test_the_total_of_all_invoices_is_a_sum(loaded, settings):
    said, _events = ask(loaded, settings, "total of all invoices")
    assert "You owe $14,830.00 in all, on 2 bills" in said and "**Northwind Supplies** · $12,850.00" in said and "**Harbor Packaging** · $1,980.00" in said, said


def test_a_vendors_invoices_come_before_its_other_mail_and_before_other_invoices(store, settings):
    store.upsert_email(email_record("chat", "Harbor Steel site visit", "Harbor Steel comes Tuesday; harbor steel, steel.", sender="Harbor Steel"))
    store.upsert_email(email_record("bill", "Statement attached", "For Harbor Steel: please pay.", category=DocumentType.AP_INVOICE))
    store.upsert_email(email_record("other", "Invoice 14", "From Ridge Steel.", category=DocumentType.AP_INVOICE))
    said, events = ask(store, settings, "invoices from Harbor Steel")
    assert [card["id"] for card in next(event for event in events if event["type"] == "sources")["sources"]] == ["bill", "chat", "other"], said


def test_the_open_email_is_listed_as_a_match_only_when_it_is_one(loaded, settings):
    said, _events = ask(loaded, settings, "emails from Maya", "demo-expense")
    assert "ER-2291" not in said, said
    said, _events = ask(loaded, settings, "emails from Jordan", "demo-expense")
    assert "ER-2291" in said, said
    # Asked of the open email too, it is named as the one on screen.
    said, _events = ask(loaded, settings, "did Northwind send anything about this?", "demo-expense")
    assert said.splitlines()[-1].startswith("The email on screen is **Expense report ER-2291 for approval** · Jordan Blake [1]"), said


# The words searched for ------------------------------------------------------------------------------------------------
LONG = ("The controller asked whether the invoice we received from the steel supplier Tuesday for crane rental on the Ridge project "
        "matches PO-5521, can you check?")


def test_a_number_at_the_end_of_a_long_question_is_searched_for(store, settings):
    store.upsert_email(email_record("po", "Order confirmation", "Confirming purchase order PO-5521 for $18,400.00.", sender="Tom Reyes"))
    for n, subject in enumerate(("Ridge project steel delivery", "Steel supplier invoice", "Crane rental on Ridge", "Project invoice check", "Ridge budget", "Supplier list")):
        for copy in range(5):
            store.upsert_email(email_record(f"x{n}-{copy}", subject, "The steel supplier's crane rental for the Ridge project; the controller asked on Tuesday."))
    assert "po-5521" in assistant.keywords(LONG) and len(assistant.keywords(LONG)) == 10
    said, _events = ask(store, settings, LONG)
    assert said.splitlines()[1].startswith("- **Order confirmation** · Tom Reyes"), said


def test_the_question_after_a_long_text_counts_more_than_the_text():
    pasted = "Here is what they sent. " + " ".join(f"Pallet{chr(97 + n)} shipped alongside container{chr(97 + n)}." for n in range(20))
    words = assistant.keywords(pasted + "\nWhat does Tom Ortega say about the forklift?")
    assert {"tom", "ortega", "forklift"} <= set(words), words
    # A short question is searched for as it stands.
    assert assistant.keywords("Tom's crane rental invoice") == ["tom", "crane", "rental", "invoice"]


# An email's own text beside its files -----------------------------------------------------------------------------------
PARA = "Following our call I have set out the position on each of the open contracts, with the changes agreed with the site team. "
FEE = "The retainage to release on the Ridge project is $73,415.22, due October 9."


def _long_body(paragraphs):
    return "Hi Dan,\n\n" + "\n\n".join(f"{n}. {PARA}" for n in range(1, paragraphs + 1)) + f"\n\n{FEE}\n\nJo"


def _ledger(pages):
    rows = ("\n".join(f"Invoice: INV-{p}{k:02d} | Date: 0{p % 9 + 1}/12/2026 | Amount: ${p * k * 137 + 99:,}.{k:02d}" for k in range(25)) for p in range(1, pages + 1))
    return "\n".join(f"[page {p}]\n[table]\n{text}" for p, text in enumerate(rows, start=1))


def _tool_model(monkeypatch, context, answer):
    """A model with tools that calls none and answers ``answer``; the prompts it was given."""
    given = []
    monkeypatch.setattr(assistant, "llm_active", lambda _s: True)
    monkeypatch.setattr(assistant, "needs_more_context", lambda _s: False)
    monkeypatch.setattr(assistant, "context_length", lambda _s: context)
    monkeypatch.setattr(assistant, "complete_text", lambda *_a, **_k: "SQL: NONE")

    def reply(_settings, messages, *_args, **_kwargs):
        given.append(messages[-1]["content"])
        return local_llm.ToolReply(content=answer, calls=[], finish="stop")

    def stream(_settings, messages, **_kwargs):
        given.append(messages[-1]["content"])
        yield answer

    monkeypatch.setattr(assistant, "chat_with_tools", reply)
    monkeypatch.setattr(assistant, "stream_text", stream)
    return given


def _notice(events):
    return next((event["text"] for event in events if event["type"] == "context"), "")


@pytest.mark.parametrize("context", [4096, 8192, 16384])
@pytest.mark.parametrize("paragraphs, pages", [(2, 5), (2, 60), (8, 12), (20, 25)])
def test_a_long_file_leaves_room_for_the_text_of_its_email(store, settings, monkeypatch, context, paragraphs, pages):
    store.upsert_email(email_record("long", "Ridge project position", _long_body(paragraphs), files=[("Ridge ledger.pdf", _ledger(pages))]))
    given = _tool_model(monkeypatch, context, "The email doesn't give the retainage to release [1].")
    _said, events = ask(store, settings, "How much retainage is to be released on this?", "long")
    assert "Hi Dan" in given[-1] and "$73,415.22" in given[-1], given[-1]
    # Whether all of it was there is said.
    whole = f"{paragraphs}. {PARA}".strip() in given[-1] and " … " not in given[-1].split("File text")[0]
    assert ("the email “Ridge project position”" in _notice(events)) is not whole, _notice(events)


def test_emails_cut_for_room_are_named_under_the_answer(store, settings, monkeypatch):
    for n in range(6):
        body = _long_body(16).replace(FEE, f"Nothing more on item {n}.")
        store.upsert_email(email_record(f"r{n}", f"Ridge retainage note {n}", body, received=f"2026-09-0{n + 1}T10:00:00+00:00"))
    _with_model(monkeypatch, "I couldn't find the amount in the latest note [1].")
    monkeypatch.setattr(assistant, "context_length", lambda _s: 4096)
    _said, events = ask(store, settings, "How much is the Ridge retainage?")
    assert "I only read parts of the email “Ridge retainage note 5”. For whole documents" in _notice(events)
    # A context that holds them all: nothing to say.
    monkeypatch.setattr(assistant, "context_length", lambda _s: 32768)
    _said, events = ask(store, settings, "How much is the Ridge retainage?")
    assert _notice(events) == ""


def test_room_a_short_email_leaves_goes_to_the_longer_ones():
    assert assistant._shares([100, 5000, 40], [1, 1, 1], 3000) == [100, 2860, 40]
    assert assistant._shares([5000, 5000], [3, 1], 4000) == [3000, 1000]
    assert assistant._shares([10, 20], [1, 1], 0) == [0, 0]


def test_a_text_cut_for_room_keeps_what_the_question_asks_about():
    body = "Start. " + "Nothing here to see. " * 400 + "The late fee is $45.00 a day. " + "More of the same. " * 400
    shown = assistant._fitted(body, 1000, ["fee"])
    assert shown.startswith("Start.") and "The late fee is $45.00 a day." in shown and len(shown) <= 1010
    assert assistant._fitted(body, 1000, ["zebra"]) == body[:1000].rsplit(" ", 1)[0] + " …"
    assert assistant._fitted(body, 1000, ["start"]) == body[:1000].rsplit(" ", 1)[0] + " …"


def test_a_question_too_long_is_refused_or_keeps_both_its_ends(client, store, settings, monkeypatch):
    headers = {"X-CloseDesk": "1"}
    long = "Does INV-10482 match? " + "Their statement goes on. " * 300 + "Ask about PO-5521 too."
    reply = client.post("/chat", headers=headers, json={"message": long})
    assert reply.status_code == 400 and reply.json()["detail"] == f"That is {len(long):,} characters, and a question can have 4,000. Nothing was sent."
    # Asked some other way, what comes first and last is kept, and what is left out is said.
    given = _with_model(monkeypatch, "I can't tell.")
    _said, events = ask(store, settings, long)
    assert "Does INV-10482 match?" in given[-1] and "Ask about PO-5521 too." in given[-1] and "[… left out …]" in given[-1]
    assert events[0]["text"] == f"The question is too long: read its first and last 1,980 characters of {len(long):,}"
