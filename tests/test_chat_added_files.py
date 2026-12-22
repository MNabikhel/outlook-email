"""Files added to a chat, and the Summarize button on an email's file: the question is about that file, with or without
a model, not about whatever mail shares a word with it. The sample's today is Tuesday September 22, 2026."""

from __future__ import annotations

import io
import re
from datetime import date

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
    ask.files = lambda: chats.chat_mail(loaded, chat_id)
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


# Every other question, with a file in the chat -------------------------------------------------------------------------
def _without_file(loaded, settings, question, focus):
    events = list(assistant.answer_stream(loaded, settings, question, today="2026-09-22", focus=focus))
    return "".join(event["text"] for event in events if event["type"] == "delta")


@pytest.mark.parametrize("question", ["what's urgent today?", "How do I set up LM Studio?", "thanks", "emails from Maya", "which bills have not been paid?"])
def test_a_question_that_isnt_about_the_added_file_is_answered_as_without_it(ask, loaded, settings, question):
    from controller_inbox import services

    focus = services.digest_now(loaded, settings, date(2026, 9, 22))["focus"]
    ask.add("AP aging.xlsx", AGING)
    events = list(assistant.answer_stream(loaded, settings, question, today="2026-09-22", focus=focus, uploads=ask.files()))
    said = "".join(event["text"] for event in events if event["type"] == "delta")
    numbers = re.compile(r" \[\d+\]")  # the file is [1]
    assert numbers.sub("", said) == numbers.sub("", _without_file(loaded, settings, question, focus)), said
    assert "Files you added" not in said


def test_a_table_question_is_answered_from_the_added_file(ask):
    ask.add("AP aging.xlsx", _book(["Vendor", "Invoice", "Amount"], ["Harbor Steel", "991", 4000], ["Ridge Paving", "14", 7250]))
    said, sources = ask("What is the total amount?")
    assert 'Total of "Amount"' in said and "11,250" in said and len(sources["sources"]) == 1, said
    assert said.splitlines()[-1] == "This looks at the file you added, not at your mail."
    # Someone named: the file has them, and the mail is searched too.
    said, _sources = ask("What do we owe Ridge Paving?")
    assert "Files you added to this chat" in said and "7,250" in said, said


def test_an_added_file_is_a_match_only_with_the_questions_words_in_it(ask):
    ask.add("AP aging.xlsx", AGING)
    said, _sources = ask("Is INV-10482 on this list?")
    assert "Files you added to this chat" not in said and "Northwind" in said, said
    assert said.splitlines()[-1] == "“INV-10482” isn't in the file you added [1].", said


# Two files with one name -----------------------------------------------------------------------------------------------
def _upload(client, chat_id, *files):
    headers = {"X-CloseDesk": "1"}
    return client.post(f"/chats/{chat_id}/files", headers=headers, files=[("files", (name, data, "text/plain")) for name, data in files]).json()


def test_two_files_of_one_name_added_together_are_both_kept(client, loaded, settings):
    chat_id = client.post("/chats", headers={"X-CloseDesk": "1"}).json()["id"]
    reply = _upload(client, chat_id, ("invoice.txt", b"Harbor Steel invoice 991 total $4,000.00"), ("Invoice.txt", b"Ridge Paving invoice 14 total $7,250.00"))
    assert [card["name"] for card in reply["files"]] == ["invoice.txt", "invoice (2).txt"] and not reply["problems"] and not reply["notes"]
    folder = chats.files_dir(settings, chat_id)
    assert (folder / "invoice.txt").read_bytes().startswith(b"Harbor") and (folder / "invoice (2).txt").read_bytes().startswith(b"Ridge")
    # The same file twice is one.
    reply = _upload(client, chat_id, ("scan.txt", b"The same"), ("scan.txt", b"The same"))
    assert [card["name"] for card in reply["files"]] == ["invoice.txt", "invoice (2).txt", "scan.txt"] and not reply["notes"]


def test_a_file_that_replaces_one_added_before_says_so(client, loaded):
    chat_id = client.post("/chats", headers={"X-CloseDesk": "1"}).json()["id"]
    _upload(client, chat_id, ("budget.txt", b"Marketing $10,000.00"))
    assert _upload(client, chat_id, ("budget.txt", b"Marketing $10,000.00"))["notes"] == [], "the same file again"
    reply = _upload(client, chat_id, ("budget.txt", b"Marketing $12,500.00"))
    assert [card["name"] for card in reply["files"]] == ["budget.txt"] and not reply["problems"]
    assert reply["notes"] == ["budget.txt replaced the file of that name you added before. To keep both, add it again under another name."]
