"""Files added to a chat, and the Summarize button on an email's file: the question is about that file, with or without
a model, not about whatever mail shares a word with it. The sample's today is Tuesday September 22, 2026."""

from __future__ import annotations

import io

import pytest
from openpyxl import Workbook

from controller_inbox import assistant, chats

STATEMENT = """Prairie Freight LLC
Statement of account, September 22, 2026
Invoice 7781   $4,200.00   due September 12, 2026
Invoice 7790   $1,150.00   due October 8, 2026
Thank you for your business
"""


def _book(*rows):
    book = Workbook()
    for row in rows:
        book.active.append(list(row))
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


AGING = _book(["Vendor", "Current", "1-30", "31-60", "Total"], ["Prairie Freight", 100, 50, 25, 175], ["Harbor Steel", 0, 0, 900, 900])


@pytest.fixture
def ask(loaded, settings):
    chat_id = chats.new_id()
    loaded.create_chat(chat_id)

    def add(name, data):
        chats.add_file(loaded, settings, chat_id, name, "", data)

    def ask(question, email_id=None):
        events = list(assistant.answer_stream(
            loaded, settings, question, today="2026-09-22", email_id=email_id, uploads=chats.chat_mail(loaded, chat_id)))
        said = "".join(event["text"] for event in events if event["type"] == "delta")
        return said, next(event for event in events if event["type"] == "sources")

    ask.add = add
    return ask


@pytest.mark.parametrize("question", [
    "what is overdue on this statement?", "which invoices on the statement are late?", "what is due this month on the statement?",
    "what's past due on this statement?",
])
def test_what_is_overdue_on_an_added_statement(ask, question):
    ask.add("statement.txt", STATEMENT.encode())
    said, sources = ask(question)
    assert "Invoice 7781" in said and "due September 12, 2026" in said and "[1]" in said, said
    assert "None of the emails" not in said and "Chase" not in said and "INV-10482" not in said, said
    assert "without the local model" in said, "it doesn't claim to have worked out what is late"
    assert [card["chat"] for card in sources["sources"]] == [True] and "warning" not in sources


def test_what_is_past_due_on_an_added_aging(ask):
    ask.add("AP aging.xlsx", AGING)
    said, _sources = ask("what's past due on this aging?")
    assert "Harbor Steel" in said and "31-60: 900" in said and "Prairie Freight" in said, said
    assert "INV-10482" not in said and "A3 (" not in said, said


def test_a_question_about_all_mail_says_the_files_were_not_looked_at(ask):
    ask.add("statement.txt", STATEMENT.encode())
    said, _sources = ask("what's overdue?")
    assert "Nothing is overdue" in said and "not at the files you added" in said, said
    said, _sources = ask("which bills are over $5,000?")
    assert "INV-10482" in said and "not at the files you added" in said, said


def test_other_questions_about_the_added_file_leave_other_mail_out(ask):
    ask.add("statement.txt", STATEMENT.encode())
    said, sources = ask("how much is invoice 7790 on this statement?")
    assert "$1,150.00" in said and len(sources["sources"]) == 1, said
    said, sources = ask("does this statement match what Northwind sent?")
    assert len(sources["sources"]) > 1, "Northwind isn't in the file: its mail is looked at too"


def test_with_a_model_a_question_about_the_added_file_is_given_that_file_alone(ask, monkeypatch):
    given = []

    class Stop(Exception):
        pass

    def workspace(_store, _settings, sources, **_kwargs):
        given.append([email.id for email in sources])
        raise Stop

    monkeypatch.setattr(assistant, "llm_active", lambda _s: True)
    monkeypatch.setattr(assistant.agent, "Workspace", workspace)
    ask.add("statement.txt", STATEMENT.encode())
    with pytest.raises(Stop):
        ask("what is overdue on this statement?")
    assert len(given[0]) == 1 and given[0][0].startswith("chat-")


@pytest.mark.parametrize("email_id, filename", [
    ("demo-inv-10482", "INV-10482.pdf"), ("demo-payroll", "payroll_register_2026-09-18.xlsx"), ("demo-chase-stmt", "Chase_Stmt_Sep2026.pdf"),
])
def test_summarize_on_a_file_reads_only_the_open_email(loaded, settings, email_id, filename):
    """What the Summarize button asks (reader.js, app.js): the file's name isn't in the email's text."""
    question = f'Summarize the attachment "{filename}": what it is, the key figures, and anything I need to act on.'
    events = list(assistant.answer_stream(loaded, settings, question, email_id=email_id, today="2026-09-22"))
    sources = next(event for event in events if event["type"] == "sources")["sources"]
    assert [card["id"] for card in sources] == [email_id]
    assert not any(event["type"] == "step" and "Searched" in event["text"] for event in events)
