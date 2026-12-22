"""What showing a field once does to the sender's other bills (teach.py): a label is only used where it finds the value
it was learnt for, and what one vendor's file taught doesn't change another vendor's bill sent from the same address."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from controller_inbox import teach, web
from controller_inbox.folder_mail import ingest_folder
from helpers import PAGE
from msgfactory import write_msg
from pdffactory import Text, build_pdf

AS_OF = date(2026, 10, 20)
PDF = "application/pdf"


def _bill(vendor: str, facts: list[tuple[str, str]], items: list[tuple[str, str, str, str]], sums: list[tuple[str, str]], *, last: str) -> bytes:
    """A bill whose line items' last column is headed ``last``, with its sums under that column."""
    drawn = [Text(54, 740, vendor, size=16, bold=True), Text(54, 722, "77 River Rd, Lewiston ID 83501", size=9.5)]
    for i, (label, value) in enumerate(facts):
        drawn += [Text(380, 690 - 16 * i, label, size=10, bold=True), Text(558, 690 - 16 * i, value, size=10, right=True)]
    top = 590
    drawn += [Text(54, top, "Qty", bold=True), Text(110, top, "Description", bold=True), Text(470, top, "Price", bold=True, right=True), Text(558, top, last, bold=True, right=True)]
    for n, (qty, what, price, amount) in enumerate(items, start=1):
        drawn += [Text(54, top - 18 * n, qty), Text(110, top - 18 * n, what), Text(470, top - 18 * n, price, right=True), Text(558, top - 18 * n, amount, right=True)]
    foot = top - 18 * (len(items) + 2)
    for n, (label, amount) in enumerate(sums):
        drawn += [Text(470, foot - 16 * n, label, bold=True, right=True), Text(558, foot - 16 * n, amount, right=True)]
    return build_pdf([drawn])


def _cascade(number: str, order: str, day: str, due: str, items, sums, last: str) -> bytes:
    return _bill("Cascade Print & Mail", [("Order Date", order), ("Invoice No.", number), ("Date", day), ("Pay By", due)], items, sums, last=last)


ONE = (("CP-3101", "08/20/2026", "09/02/2026", "10/02/2026"), [("500", "Tri-fold brochures", "0.84", "420.00"), ("2", "Setup", "45.00", "90.00")], ("510.00", "30.60", "540.60"))
TWO = (
    ("CP-3155", "09/01/2026", "09/16/2026", "10/16/2026"),
    [("1200", "Postcards 4x6", "0.31", "372.00"), ("1", "Bulk mailing service", "610.00", "610.00"), ("3", "Proofs", "15.00", "45.00")],
    ("1,027.00", "61.62", "1,088.62"),
)


def _mail(store, settings, sender: str, files: dict[str, bytes]) -> dict:
    settings.trusted_domains = sender.partition("@")[2]
    settings.ensure_data_dir()
    for n, (subject, pdf) in enumerate(files.items()):
        write_msg(
            settings.inbox_incoming / f"m{n}.msg", subject, "Please see the attached.", sender_name="Billing", sender_email=sender,
            attachments=[(f"{subject.split()[-1]}.pdf", pdf, PDF)], message_id=f"<{subject.replace(' ', '')}@{sender}>",
        )
    ingest_folder(store, settings)
    return {e.subject: e for e in store.list_emails(limit=50)}


def _show(client, email, field: str, text: str) -> dict:
    """Draw a box round the lowest place on the page that says ``text`` and set it as the field."""
    regions = client.get(f"/api/mail/{email.id}/files/1/pages/1/regions", headers=PAGE).json()["regions"]
    box = max((r for r in regions if r["text"] == text), key=lambda r: r["y"])
    drawn = {"x": box["x"] - 0.004, "y": box["y"] - 0.004, "w": box["w"] + 0.008, "h": box["h"] + 0.008}
    reply = client.post(f"/api/mail/{email.id}/files/1/pages/1/fixes", headers=PAGE, json={"kind": "field", "field": field, "box": drawn})
    assert reply.status_code == 200, reply.text
    return reply.json()


@pytest.mark.parametrize("last, first_sum", [("Total", "Subtotal"), ("Amount", "Sub Total")])
def test_showing_a_total_leaves_the_right_totals_of_the_other_bills(store, settings, last, first_sum):
    """"Total" also heads the line items' column, or ends "Sub Total" above it."""
    files = {f"Invoice {facts[0]}": _cascade(*facts, items, list(zip((first_sum, "Tax", "Total"), sums)), last) for facts, items, sums in (ONE, TWO)}
    mail = _mail(store, settings, "billing@cascadeprint.com", files)
    one, two = mail["Invoice CP-3101"], mail["Invoice CP-3155"]
    assert (one.extracted.primary_amount, two.extracted.primary_amount) == (540.60, 1088.62)
    client = TestClient(web.create_app(settings, store))
    _show(client, one, "total", "540.60")
    after = store.get_email(two.id)
    assert after.extracted.primary_amount == 1088.62
    assert [task.title for task in after.actions] == ["Code and enter invoice CP-3155 ($1,088.62)"]


def test_a_date_learnt_as_date_is_not_read_from_order_date(store, settings):
    files = {f"Invoice {facts[0]}": _cascade(*facts, items, list(zip(("Sub Total", "Tax", "Total"), sums)), "Amount") for facts, items, sums in (ONE, TWO)}
    mail = _mail(store, settings, "billing@cascadeprint.com", files)
    client = TestClient(web.create_app(settings, store))
    _show(client, mail["Invoice CP-3101"], "invoice_date", "09/02/2026")
    assert store.get_email(mail["Invoice CP-3155"].id).extracted.taught["invoice_date"]["value"] == "2026-09-16"


def test_a_label_that_doesnt_find_the_value_shown_isnt_learnt():
    """"Amount" is printed over three figures, and the one shown is the middle one."""
    fix = {"kind": "field", "now": "total", "anchor": {"label": "Amount", "position": "right", "value": "640.0"}}
    text = "Amount | 372.00\nAmount | 640.00\nAmount | 45.00"
    kept = teach.learnable(fix, text, as_of=AS_OF)["anchor"]
    assert (kept["label"], kept["value"], kept["unread"]) == ("", "640.0", "Amount")
    last = {**fix, "anchor": {**fix["anchor"], "value": "45.0"}}
    assert teach.learnable(last, text, as_of=AS_OF)["anchor"]["label"] == "Amount"


def test_what_one_vendors_bill_taught_doesnt_change_anothers_number(store, settings):
    """A payment portal sends several vendors' bills from one address."""
    signs = _bill("Palouse Signs", [("Ref", "88120"), ("Issued", "09/02/2026")], [("1", "Vinyl banner", "310.00", "310.00")], [("Balance", "310.00")], last="Amount")
    plumbing = _bill(
        "Moscow Plumbing", [("Ref", "4471"), ("Invoice number", "MP-20933"), ("Due date", "10/05/2026")],
        [("1", "Water heater, labor", "1,940.00", "1,940.00")], [("Total due", "1,940.00")], last="Amount",
    )
    more = _bill("Palouse Signs", [("Ref", "88207"), ("Issued", "09/20/2026")], [("2", "Yard signs", "40.00", "80.00")], [("Balance", "80.00")], last="Amount")
    mail = _mail(store, settings, "invoices@paybridge.example", {"Bill signs": signs, "Bill plumbing": plumbing, "Bill more": more})
    assert mail["Bill plumbing"].extracted.primary_invoice == "MP-20933"
    client = TestClient(web.create_app(settings, store))
    _show(client, mail["Bill signs"], "invoice_number", "88120")
    after = store.get_email(mail["Bill plumbing"].id)
    assert after.extracted.primary_invoice == "MP-20933"
    assert [task.title for task in after.actions] == ["Code and enter invoice MP-20933 ($1,940.00)"]
    assert store.get_email(mail["Bill more"].id).extracted.primary_invoice == "88207", "the same vendor's next bill is still read"


@pytest.mark.parametrize(
    "text, name",
    [
        ("[page 1]\n[heading]\nPalouse Signs\n\n[table]\nRef | 88120", "palousesigns"),
        ("[page 1]\nINVOICE INV-20417\nHarbor Steel LLC\nInvoice date: 09/14/2026", "harborsteelllc"),
        ("[page 1]\nInvoice number: 77\nDate: 09/14/2026\nBill to: Tamarack Homes", ""),
        ("", ""),
    ],
)
def test_the_name_at_the_top_of_a_file(text, name):
    assert teach.letterhead(text) == name
