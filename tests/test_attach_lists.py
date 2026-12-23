"""Payment lists sent to be paid, and papers whose figures are no amount to pay. All names and figures are made up."""

from __future__ import annotations

import io
from datetime import date
from email.message import EmailMessage

import pytest
from docx import Document
from openpyxl import Workbook

from controller_inbox import bills, services
from controller_inbox.folder_mail import ingest_folder
from pdffactory import Text, build_pdf

TODAY = date(2026, 12, 22)


def _xlsx(rows) -> bytes:
    book = Workbook()
    for row in rows:
        book.active.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _docx(lines) -> bytes:
    document = Document()
    for line in lines:
        document.add_paragraph(line)
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def _pdf(lines) -> bytes:
    return build_pdf([[Text(54, 740 - 16 * n, line) for n, line in enumerate(lines)]])


def _file(kind: str, lines) -> tuple[str, bytes]:
    if kind == "pdf":
        return "paper.pdf", _pdf(lines)
    if kind == "docx":
        return "paper.docx", _docx(lines)
    return "paper.xlsx", _xlsx([line.rsplit(": ", 1) if ": " in line else [line] for line in lines])


def _mail(store, settings, name, data, body, *, subject="For you", sender="Maya Chen <maya@taz.com>"):
    settings.mailbox = "sam@taz.com"
    settings.ensure_data_dir()
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = "Sam <sam@taz.com>"
    message["Date"] = "Tue, 22 Dec 2026 09:00:00 -0500"
    message.set_content(f"Hi Sam,\n\n{body}\n\nThanks")
    message.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
    (settings.inbox_incoming / "one.eml").write_bytes(message.as_bytes())
    return ingest_folder(store, settings)[0]


def _to_pay(store, settings):
    return [one for group in bills.board(store, settings, TODAY)["groups"] for one in group["bills"]]


def _today(store, settings):
    payload = services.digest_now(store, settings, TODAY, whole=True)
    return payload["focus"], [*payload["focus"], *payload["came"]["filed"]]


LIST = [["Vendor", "Invoice", "Amount", "Due"], ["Harbor Steel", "HS-101", 4200, "12/29/2026"],
        ["Acme Supply", "A-55", 1310.5, "12/30/2026"], ["Total", None, 5510.5, None]]
CSV = b"Vendor,Invoice,Amount,Due\nHarbor Steel,HS-101,4200.00,12/29/2026\nAcme Supply,A-55,1310.50,12/30/2026\nTotal,,5510.50,\n"


@pytest.mark.parametrize("body", [
    "Please pay these.",
    "Payment run attached for Thursday.",
    "Please see the attached payment list.",
    "Attached is this week's payment list for processing.",
    "These need paying Friday.",
    "Vendors to pay are attached.",
    "Here they are. Pay when you can.",
])
@pytest.mark.parametrize("name, data", [("list.xlsx", _xlsx(LIST)), ("list.csv", CSV)])
def test_a_colleagues_payment_list_is_not_silent(store, settings, name, data, body):
    email = _mail(store, settings, name, data, body)
    assert [task for task in email.actions if "pay" in task.title.lower()], [task.title for task in email.actions]
    assert _today(store, settings)[0]


@pytest.mark.parametrize("body", [
    "Here's the June report.",
    "Here is what we paid last week.",
    "Payment list attached for your records, no action needed.",
    "Do not pay the attached payment list yet.",
    "The payment run went out yesterday, list attached.",
])
def test_a_list_that_asks_for_no_payment_gets_no_payment_task(store, settings, body):
    email = _mail(store, settings, "list.xlsx", _xlsx(LIST), body)
    assert not [task for task in email.actions if task.title.startswith("Pay what is listed")]
    assert email.extracted.primary_amount is None
    assert _to_pay(store, settings) == []


APPLICATION = ["Credit Application", "Company: Bluestone Electric LLC", "Bank balance: $12,000", "Annual sales: $400,000"]
APPLICATION_TERMS = ["Application for Credit", "Applicant: Bluestone Electric", "Bank balance: $12,000", "Amount requested: $25,000",
                     "Terms: Net 30. Invoices are due in 30 days."]
BUDGET = ["2027 Operating Budget", "Rent: $24,000", "Supplies: $6,000", "Total: $30,000"]
DEPARTMENT = ["Taz Construction", "Department Budget FY2027", "Travel: $5,000", "Total budget: $30,000", "Due date: 01/15/2027"]


@pytest.mark.parametrize("kind", ["pdf", "docx", "xlsx"])
@pytest.mark.parametrize("lines", [APPLICATION, APPLICATION_TERMS, BUDGET, DEPARTMENT])
def test_an_applications_or_budgets_figures_are_no_amount(store, settings, kind, lines):
    name, data = _file(kind, lines)
    email = _mail(store, settings, name, data, "Here is the paper we spoke about. Please review.", sender="Pat Lee <pat@harborsteel.com>")
    assert email.extracted.primary_amount is None
    assert "$" not in email.summary
    assert [row["amount_label"] for row in _today(store, settings)[1] if row["amount_label"]] == []
    assert _to_pay(store, settings) == []


@pytest.mark.parametrize("kind", ["pdf", "docx", "xlsx"])
@pytest.mark.parametrize("lines", [
    ["Harbor Steel LLC", "INVOICE", "Invoice number: INV-900", "Ref Quote Q-881", "Budget code: 6100-20", "Total due: $856.35"],
    ["Harbor Steel LLC", "INVOICE", "Invoice number: INV-900", "Budget 2027", "Total due: $856.35"],
    ["Metro Power", "Budget Billing", "Account 5521", "Amount due: $856.35", "Due date: 01/13/2027"],
])
def test_a_bill_that_names_a_budget_or_quote_keeps_its_amount(store, settings, kind, lines):
    name, data = _file(kind, lines)
    email = _mail(store, settings, name, data, "Attached is our invoice.", sender="Pat Lee <pat@harborsteel.com>")
    assert email.extracted.primary_amount == 856.35
    assert [one["amount"] for one in _to_pay(store, settings)] == [856.35]


def test_an_outsiders_payment_list_adds_no_task_to_pay_it(store, settings):
    email = _mail(store, settings, "list.xlsx", _xlsx(LIST), "Payment run attached for Thursday.", sender="Bob Roy <bob@other.com>")
    assert not [task for task in email.actions if task.title.startswith("Pay what is listed")]
