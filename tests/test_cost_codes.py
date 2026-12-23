"""AP invoice cost coding against the user's own workbook of JDE codes."""

from __future__ import annotations

import re
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from controller_inbox import cost_codes, senders, services, web
from controller_inbox.demo import make_pdf
from controller_inbox.folder_mail import ingest_folder
from controller_inbox.models import AttachmentRecord, DocumentType, EmailRecord, Importance
from helpers import PAGE
from msgfactory import PDF, write_msg

CODES = [
    ("Office supplies - head office", "1100.6110.100"),
    ("Office supplies - warehouse", "1200.6110.100"),
    ("Freight and delivery", "1100.6420"),
    ("Legal fees", "00100.7250.10"),
    ("Software subscriptions", "1100.6510.200"),
]


def _write_codes(settings, rows, *, title_row: bool = False, numbers: tuple = ()) -> None:
    book = Workbook()
    sheet = book.active
    sheet.title = "Cost codes"
    if title_row:
        sheet.append(["JDE cost codes, Kingston"])
    sheet.append(["Description", "Cost Code"])
    for description, code in rows:
        sheet.append([description, code])
    for description, number in numbers:
        sheet.append([description, number])
    path = cost_codes.workbook_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    book.save(path)


def _invoice(email_id: str, *, body: str = "", text: str = "", sender: str = "billing@staples.example", category=DocumentType.AP_INVOICE) -> EmailRecord:
    attachments = []
    if text:
        attachments.append(
            AttachmentRecord(
                id=f"{email_id}-1",
                email_id=email_id,
                filename="invoice.pdf",
                content_type="application/pdf",
                size_bytes=len(text),
                sha256=email_id,
                extracted_text=text,
                document_type=category,
                document_confidence=0.9,
            )
        )
    return EmailRecord(
        id=email_id,
        subject=f"Invoice {email_id}",
        sender_name="Billing",
        sender_email=sender,
        received_at=datetime(2026, 9, 21, 9, tzinfo=timezone.utc).isoformat(),
        body_text=body,
        body_preview=body[:80],
        has_attachments=bool(attachments),
        outlook_importance="normal",
        is_read=False,
        category=category,
        category_confidence=0.9,
        importance=Importance.MEDIUM,
        importance_score=40,
        attachments=attachments,
    )


def test_a_blank_workbook_is_ready_to_fill_in(settings):
    settings.ensure_data_dir()
    path = cost_codes.workbook_path(settings)
    assert path.exists() and path.parent == settings.inbox_dir.parent / "AP cost codes"
    sheet = load_workbook(path)["Cost codes"]
    assert [cell.value for cell in sheet[1]] == ["Description", "Cost Code"]
    assert sheet["B2"].number_format == "@", "codes must stay text so 1100.6110 keeps its zero"
    assert cost_codes.load(settings).codes == []


def test_codes_are_read_under_their_headings_and_numbers_are_flagged(settings):
    _write_codes(settings, CODES, title_row=True, numbers=(("Rent", 1100.611),))
    book = cost_codes.load(settings)
    assert [code.code for code in book.codes][:5] == [code for _description, code in CODES]
    rent = book.find("1100.611")
    assert rent and rent.loose and rent.description == "Rent"
    assert any("stored as numbers" in warning for warning in book.warnings)


def test_a_code_stamped_on_a_scan_is_found_despite_reading_slips(settings, store):
    _write_codes(settings, CODES, numbers=(("Rent", 1100.611),))
    book = cost_codes.load(settings)
    # A comma for a period, O for zero, the business unit's leading zeros dropped, a code cut short by Excel.
    scan = "INVOICE 4471\nAmount due $1,240.00\nAP coding: 11OO,6110.1OO\nGL 100.7250.10\nRent 1100.6110 per lease"
    found = cost_codes.codes_on(_invoice("a", text=scan), book)
    assert [item["code"] for item in found] == ["1100.6110.100", "00100.7250.10", "1100.611"]
    assert found[0]["where"] == "invoice.pdf" and "11OO,6110.1OO" in found[0]["evidence"]


def test_numbers_that_only_look_like_codes_do_not_match(settings):
    _write_codes(settings, CODES)
    book = cost_codes.load(settings)
    text = "Total $1,100.64\nRef 1100.6110.1001\nPhone 1100.6420.55 ext\nPO 21100.6420\nVersion 1.1006420"
    assert cost_codes.codes_on(_invoice("b", text=text), book) == []


def test_split_coding_keeps_every_code_in_the_order_printed(settings, store):
    _write_codes(settings, CODES)
    email = _invoice("c", text="Coding\n1100.6420 $80.00\n1100.6110.100 $420.00")
    store.upsert_email(email)
    cost_codes.refresh(store, settings)
    coding = store.cost_coding("c")
    assert coding["status"] == "suggested"
    assert [item["code"] for item in coding["codes"]] == ["1100.6420", "1100.6110.100"]


def test_a_code_shaped_number_not_in_the_workbook_is_pointed_out(settings, store):
    _write_codes(settings, CODES)
    store.upsert_email(_invoice("d", text="Coded to 1100.6999.100 and 1100.6110.100"))
    cost_codes.refresh(store, settings)
    coding = store.cost_coding("d")
    assert [item["code"] for item in coding["codes"]] == ["1100.6110.100"]
    assert coding["unlisted"] == ["1100.6999.100"]


def test_without_a_printed_code_the_description_decides(settings, store):
    _write_codes(settings, CODES)
    store.upsert_email(_invoice("e", text="Staples\nPrinter paper, toner and other office supplies\nShip to: Warehouse, Spanish Town"))
    cost_codes.refresh(store, settings)
    coding = store.cost_coding("e")
    assert coding["codes"][0]["code"] == "1200.6110.100"
    assert coding["codes"][0]["source"] == cost_codes.DESCRIPTION
    assert [item["code"] for item in coding["others"]] == ["1100.6110.100"]


def test_the_reason_for_a_code_shows_whole_words(settings, store):
    # They are compared without their endings ("papyru", "suppli"); the page showed them that way.
    _write_codes(settings, [("Papyrus and stationery supplies", "1100.6120.100")])
    store.upsert_email(_invoice("p", text="Papyrus sheets, stationery\nOffice supply order"))
    cost_codes.refresh(store, settings)
    [code] = store.cost_coding("p")["codes"]
    assert code["evidence"] == "Matched: Papyrus, stationery, supplies"


def test_a_reason_saved_with_cut_words_is_worked_out_again(settings, store, monkeypatch):
    _write_codes(settings, CODES)
    store.upsert_email(_invoice("e", text="Staples\nPrinter paper, toner and other office supplies"))
    monkeypatch.setattr(cost_codes, "SUGGESTIONS", 1)
    cost_codes.refresh(store, settings)
    monkeypatch.undo()
    assert cost_codes.refresh(store, settings) == 1
    assert cost_codes.refresh(store, settings) == 0


def test_a_confirmed_code_follows_the_sender_and_is_never_overwritten(settings, store):
    _write_codes(settings, CODES)
    store.upsert_email(_invoice("f1", text="Monthly licence renewal"))
    store.upsert_email(_invoice("f2", text="Monthly licence renewal"))
    cost_codes.refresh(store, settings)
    assert store.cost_coding("f2")["status"] == "unmatched"

    cost_codes.revise(store, settings, "f1", ["1100.6510.200"])
    first = store.cost_coding("f1")
    assert first["status"] == "confirmed" and first["codes"][0]["source"] == cost_codes.YOU
    second = store.cost_coding("f2")
    assert second["status"] == "suggested"
    assert second["codes"][0]["code"] == "1100.6510.200" and second["codes"][0]["source"] == cost_codes.SENDER_HISTORY

    _write_codes(settings, CODES[:2])
    cost_codes.refresh_if_changed(store, settings)
    assert store.cost_coding("f1")["codes"][0]["code"] == "1100.6510.200"
    with pytest.raises(ValueError):
        cost_codes.revise(store, settings, "f2", ["9999.9999"])


def test_mail_that_stops_being_an_invoice_loses_its_suggestion(settings, store):
    _write_codes(settings, CODES)
    email = _invoice("g", text="1100.6420")
    store.upsert_email(email)
    cost_codes.refresh(store, settings)
    assert store.cost_coding("g")
    store.upsert_email(_invoice("g", text="1100.6420", category=DocumentType.NOTIFICATION))
    cost_codes.refresh(store, settings)
    assert store.cost_coding("g") is None


def test_search_finds_an_invoice_by_its_code_or_description(settings, store):
    _write_codes(settings, CODES)
    store.upsert_email(_invoice("h", text="Your order of office supplies for the warehouse"))
    store.upsert_email(_invoice("i", text="Unrelated", sender="other@vendor.example"))
    cost_codes.refresh(store, settings)
    assert [email.id for email in store.list_emails(q="1200.6110")] == ["h"]
    assert [email.id for email in store.list_emails(q="warehouse 6110")] == ["h"]
    assert [row["email_id"] for row in store.cost_codings(q="1200.6110")] == ["h"]


def test_cost_code_search_ignores_case_of_accented_letters(settings, store):
    _write_codes(settings, CODES)
    email = _invoice("m", text="Your order of office supplies for the warehouse")
    email.subject = "Rechnung MÜLLER GMBH"
    store.upsert_email(email)
    cost_codes.refresh(store, settings)
    assert [row["email_id"] for row in store.cost_codings(q="müller")] == ["m"]


def test_email_page_confirms_and_revises_the_code(settings, store):
    _write_codes(settings, CODES)
    store.upsert_email(_invoice("j", text="AP stamp: 1100.6420 approved"))
    store.upsert_email(_invoice("k", body="Lunch on Friday?", category=DocumentType.REPLY_NEEDED))
    client = TestClient(web.create_app(settings, store))

    page = client.get("/inbox/j")
    assert "AP coding" in page.text and "Suggested · check and confirm" in page.text
    assert "1100.6420" in page.text and "Freight and delivery" in page.text
    assert 'action="/inbox/j/coding/confirm"' in page.text and "Revise" in page.text
    assert "AP coding</h3>" not in client.get("/inbox/k").text
    assert "AP coding" in client.get("/inbox/j/preview?next=/coding").text

    done = client.post("/inbox/j/coding/confirm", data={"next": "/inbox/j"}, follow_redirects=False)
    assert done.status_code == 303 and done.headers["location"] == "/inbox/j?notice=coding-confirmed#coding"
    assert store.cost_coding("j")["status"] == "confirmed"

    revised = client.post("/inbox/j/coding/revise", data={"codes": ["1100.6110.100", "1100.6420"], "next": "/coding"}, follow_redirects=False)
    assert revised.headers["location"] == "/coding?notice=coding-revised#coding"
    assert [item["code"] for item in store.cost_coding("j")["codes"]] == ["1100.6110.100", "1100.6420"]
    assert client.post("/inbox/j/coding/revise", data={"codes": ["0000.0000"]}).status_code == 400

    listing = client.get("/coding?status=confirmed")
    assert "Office supplies - head office" in listing.text and "Confirmed (1)" in listing.text
    assert "AP coding" in client.get("/settings").text


def test_an_invoice_dropped_in_the_inbox_is_coded_when_processed(settings, store):
    _write_codes(settings, CODES)
    settings.ensure_data_dir()
    pdf = make_pdf([["INVOICE INV-2231", ["Item", "Amount"], ["Freight Kingston to Montego Bay", "$640.00"], ["Amount due", "$640.00"], ["Coding 1100.6420"]]])
    write_msg(
        settings.inbox_incoming / "freight.msg",
        "Invoice INV-2231 for freight",
        "Please find our invoice attached. Payment due in 30 days.",
        sender_name="Island Freight",
        sender_email="ar@islandfreight.example",
        attachments=[("INV-2231.pdf", pdf, PDF)],
    )
    [email] = ingest_folder(store, settings)
    assert store.bringing_invoices([email.id]) == {email.id}
    coding = store.cost_coding(email.id)
    assert [item["code"] for item in coding["codes"]] == ["1100.6420"]
    assert coding["codes"][0]["where"] == "INV-2231.pdf"


def test_a_scan_spacing_the_periods_finds_only_the_longer_code(settings):
    _write_codes(settings, [("Office supplies", "1100.6110"), ("Office supplies - head office", "1100.6110.100")])
    book = cost_codes.load(settings)
    for scan in ("Coded 1100.6110. 100", "Coded 1100. 6110. 100", "Coded 1100.6110 .100"):
        assert [item["code"] for item in cost_codes.codes_on(_invoice("s", text=scan), book)] == ["1100.6110.100"], scan
    # The shorter code still counts where it is written on its own, in the order printed.
    both = cost_codes.codes_on(_invoice("t", text="Coded 1100.6110. 100\nFreight 1100.6110"), book)
    assert [item["code"] for item in both] == ["1100.6110.100", "1100.6110"]


def test_a_reading_slip_of_a_listed_code_is_not_called_unlisted(settings):
    _write_codes(settings, CODES)
    book = cost_codes.load(settings)
    email = _invoice("u", text="AP coding: 1100.6110.1OO\nFreight 1100.642O\nNew code 1100.6999.100")
    assert [item["code"] for item in cost_codes.codes_on(email, book)] == ["1100.6110.100", "1100.6420"]
    assert cost_codes.unlisted_codes(email, book) == ["1100.6999.100"]


def test_a_cost_code_description_heading_is_not_taken_for_the_code_column(settings):
    # "Cost Code Description" | "Cost Code": both headings say "code", so the sheet was skipped.
    book = Workbook()
    sheet = book.active
    sheet.append(["Cost Code Description", "Cost Code"])
    sheet.append(["Office supplies - head office", "1100.6110.100"])
    path = cost_codes.workbook_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    book.save(path)
    codes = cost_codes.load(settings).codes
    assert [(c.code, c.description) for c in codes] == [("1100.6110.100", "Office supplies - head office")]


def test_quantities_and_unit_prices_are_not_unlisted_codes():
    # With a 4.4 code shape, "Qty 2.0000  Unit price 1250.0000" was reported as two unlisted codes.
    book = cost_codes.Codebook(codes=[cost_codes.CostCode("1100.6420", "Freight"), cost_codes.CostCode("1100.6110.100", "Office supplies")])
    email = _invoice("q", body="Line 1: Toner  Qty 2.0000  Unit price 1250.0000  Total 2,500.00\nCode 1100.6420")
    assert cost_codes.unlisted_codes(email, book) == []


def test_a_tax_code_column_is_not_taken_for_the_account_column():
    # "Account | Description | Tax Code": the account is the code; the tax code is not.
    assert cost_codes._header_columns(("Account", "Description", "Tax Code")) == (1, 0)


def test_every_ap_invoice_can_be_reached_and_the_page_says_how_many(settings, store):
    """462 invoices: the page lists 200 at a time and says so, and so does what the workspace asks for."""
    with store.connect() as conn:
        conn.executemany(
            "INSERT INTO emails(id, subject, sender_name, received_at, flags, category, importance)"
            " VALUES (?, ?, ?, '2026-09-01T00:00:00+00:00', '[]', 'ap_invoice', 'medium')",
            ((f"inv{i:03}", f"Bill {i:03}", "Odd Lot" if i % 2 else "Even Keel") for i in range(462)),
        )
        conn.executemany("INSERT INTO cost_codings(email_id) VALUES (?)", ((f"inv{i:03}",) for i in range(462)))
    client = TestClient(web.create_app(settings, store))

    def listed(path):
        page = client.get(path).text
        return page, re.findall(r'href="/inbox/(inv\d+)"', page)

    first, one = listed("/coding?status=all")
    second, two = listed("/coding?status=all&page=2")
    third, three = listed("/coding?status=all&page=3")
    assert [len(set(one)), len(set(two)), len(set(three))] == [200, 200, 62] and len({*one, *two, *three}) == 462
    assert "Showing 200 of 462" in first and 'href="/coding?status=all&amp;page=2"' in first and "Previous" not in first
    assert "Showing 201–400 of 462" in second and 'href="/coding?status=all"' in second
    assert "Showing 401–462 of 462" in third and "Show 200 more" not in third
    assert listed("/coding?status=all&page=99")[1] == three, "a page past the last (its invoices were filed): the last"
    assert listed(f"/coding?status=all&page={10**30}")[1] == three, "nor does a number too long for the database break it"

    filtered, odd = listed("/coding?status=review&q=odd")
    assert "Showing 200 of 231" in filtered and 'href="/coding?status=review&amp;q=odd&amp;page=2"' in filtered
    assert len(set(odd)) == 200
    assert "Showing" not in listed("/coding?q=bill+007")[0]

    def api(**params):
        return client.get("/api/coding", params=params, headers=PAGE).json()

    everything, offset = [], 0
    while offset < (sent := api(status="all", limit=200, offset=offset))["total"]:
        everything += [row["id"] for row in sent["items"]]
        offset += len(sent["items"])
    assert sent["total"] == 462 and len(everything) == len(set(everything)) == 462
    assert api(status="all", q="odd")["total"] == 231
    assert api(status="all", offset=10**30)["items"] == [], "past the end: none, whatever the number"


def test_the_invoice_panel_names_the_control_that_is_on_the_page(settings, store):
    _write_codes(settings, CODES)
    store.upsert_email(_invoice("n", text="Nothing we know"))
    page = TestClient(web.create_app(settings, store)).get("/inbox/n").text
    assert "Choose a code</summary>" in page and "Choose one with <b>Choose a code</b>" in page
    assert "<b>Revise</b>" not in page


# The job an invoice names ------------------------------------------------------------------------------------------

JOBS = [
    ("Electrical", "23092.03300.100"), ("Concrete", "23092.03100.100"),
    ("Electrical", "24118.03300.100"), ("Plumbing", "24118.02200.100"),
    ("Electrical", "24119.02600.100"), ("Office supplies", "1100.6110.100"),
]
SUB = "Summit Electrical LLC\nProgress billing\n"


def _coded_on(settings, store, first: str, then: str, code: str = "23092.03300.100", rows=JOBS) -> dict:
    """What the second invoice of a sub is suggested, its first one coded to ``code``."""
    _write_codes(settings, rows)
    store.upsert_email(_invoice("j1", text=SUB + first))
    store.upsert_email(_invoice("j2", text=SUB + then))
    cost_codes.refresh(store, settings)
    cost_codes.revise(store, settings, "j1", [code])
    return store.cost_coding("j2")


def _codes_of(items) -> list[str]:
    return [item["code"] for item in items]


@pytest.mark.parametrize("names", ["Job: 24-118 Riverside Medical", "Project no. 24118", "PROJECT: 24-118"])
def test_a_sub_on_another_job_gets_the_same_account_under_that_job(settings, store, names):
    coding = _coded_on(settings, store, "Job 23-092", names)
    assert _codes_of(coding["codes"]) == ["24118.03300.100"]
    assert coding["codes"][0]["source"] == "the account you used for this vendor on 23092, under this job"
    [last] = [item for item in coding["others"] if item["code"] == "23092.03300.100"]
    assert last["source"] == "last used on 23092" and last["named"]


def test_the_codes_used_on_the_job_before_come_first(settings, store):
    _coded_on(settings, store, "Job 24-118", "Job 23-092", code="24118.02200.100")
    cost_codes.revise(store, settings, "j2", ["23092.03300.100"])
    store.upsert_email(_invoice("j3", text=SUB + "Job 24-118"))
    cost_codes.refresh(store, settings)
    coding = store.cost_coding("j3")
    assert _codes_of(coding["codes"]) == ["24118.02200.100"] and coding["codes"][0]["source"] == cost_codes.SENDER_HISTORY


def test_no_code_of_another_job_is_suggested_when_this_one_has_none_like_it(settings, store):
    coding = _coded_on(settings, store, "Job 23-092", "Job 24-119", rows=[row for row in JOBS if row[1] != "24119.02600.100"] + [("Roofing", "24119.07500.100")])
    assert coding["codes"] == [] and coding["status"] == "unmatched"
    assert _codes_of(coding["others"]) == ["23092.03300.100"]


def test_a_job_the_workbook_lacks_doesnt_get_the_last_jobs_code(settings, store):
    coding = _coded_on(settings, store, "Job 23-092", "Job 25-300")
    assert coding["codes"] == [] and _codes_of(coding["others"])[-1] == "23092.03300.100"


def test_a_vendors_own_job_number_changes_nothing(settings, store):
    coding = _coded_on(settings, store, "Job 44713", "Job 44790", code="1100.6110.100")
    assert _codes_of(coding["codes"]) == ["1100.6110.100"] and coding["codes"][0]["source"] == cost_codes.SENDER_HISTORY


@pytest.mark.parametrize("po, job", [("24-118-031", True), ("24118-44", True), ("24-1187", False)])
def test_a_po_names_the_job_only_when_a_whole_part_of_it_does(settings, store, po, job):
    email = _invoice("po", text=f"Summit\nPO {po}")
    email.extracted.po_numbers = [po]
    assert ("24118" in cost_codes.jobs_on(email)) is job


# A code the workbook no longer has --------------------------------------------------------------------------------

SUPPLIES = "Staples\nPrinter paper and office supplies\nTotal $120.00"


def _second_bill(settings, store, before, after) -> dict:
    """A supplier's second bill, its first one confirmed under the workbook ``before``, checked against ``after``."""
    _write_codes(settings, [], numbers=before) if isinstance(before[0][1], float) else _write_codes(settings, before)
    store.upsert_email(_invoice("s1", text=SUPPLIES))
    cost_codes.refresh(store, settings)
    cost_codes.confirm(store, settings, "s1")
    _write_codes(settings, after)
    store.upsert_email(_invoice("s2", text=SUPPLIES))
    cost_codes.refresh(store, settings)
    return store.cost_coding("s2")


def test_a_code_taken_out_of_the_workbook_is_not_suggested_from_history(settings, store):
    coding = _second_bill(settings, store, [("Office supplies", "1100.6110.100")], [("Office supplies", "1100.6115.100")])
    assert _codes_of(coding["codes"]) == ["1100.6115.100"]
    assert "1100.6110.100" not in _codes_of(coding["others"])
    assert _codes_of(store.cost_coding("s1")["codes"]) == ["1100.6110.100"], "what was confirmed stays"


def test_a_code_the_workbook_no_longer_has_cannot_be_confirmed(settings, store):
    _write_codes(settings, [("Office supplies", "1100.6110.100")])
    store.upsert_email(_invoice("s1", text=SUPPLIES))
    cost_codes.refresh(store, settings)
    _write_codes(settings, [("Office supplies", "1100.6115.100")])
    for shown in (None, ["1100.6110.100"]):
        with pytest.raises(ValueError, match="1100.6110.100 is not in the cost code workbook"):
            cost_codes.confirm(store, settings, "s1", shown)
    assert store.cost_coding("s1")["status"] == "suggested"


def test_a_code_cut_short_in_a_number_cell_follows_to_the_retyped_one(settings, store):
    coding = _second_bill(settings, store, [("Office supplies", 1100.6110)], [("Office supplies", "1100.6110")])
    assert _codes_of(coding["codes"]) == ["1100.6110"] and coding["codes"][0]["source"] == cost_codes.SENDER_HISTORY


def test_history_is_kept_while_a_workbook_cannot_be_read(settings, store):
    _write_codes(settings, CODES)
    store.upsert_email(_invoice("s1", text=SUPPLIES))
    cost_codes.refresh(store, settings)
    cost_codes.revise(store, settings, "s1", ["1100.6510.200"])
    cost_codes.workbook_path(settings).write_bytes(b"half synced")
    store.upsert_email(_invoice("s2", text=SUPPLIES))
    cost_codes.refresh(store, settings)
    assert _codes_of(store.cost_coding("s2")["codes"]) == ["1100.6510.200"]
    cost_codes.confirm(store, settings, "s2")


# The workbook's own layout ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "headings, coded",
    [
        (("Job Code", "Cost Code", "Description"), 1),
        (("Vendor Code", "Description", "Cost Code"), 2),
        (("Description", "Company Code", "Cost Code"), 2),
        (("Cost Code Type", "Description", "Cost Code"), 2),
        (("Phase Code", "Description", "JDE Cost Code"), 2),
        (("Vendor Code", "Description", "Account"), 2),
    ],
)
def test_the_cost_code_column_is_taken_before_other_codes(headings, coded):
    assert cost_codes._header_columns(headings) == (headings.index("Description"), coded)


@pytest.mark.parametrize("name", ["AP cost codes.xls", "AP cost codes.csv"])
def test_a_code_list_in_another_kind_of_file_is_pointed_out(settings, store, name):
    cost_codes.ensure_workbook(settings)
    assert not cost_codes.load(settings).warnings
    (settings.cost_codes_folder / name).write_text("Description,Cost Code\nOffice supplies,1100.6110.100\n")
    [warning] = cost_codes.load(settings).warnings
    assert name in warning and ".xlsx" in warning
    assert services.coding_counts(store, settings)["waiting"], "there are still no codes to check against"


@pytest.mark.parametrize("filled_sheet_is_new", [False, True])
def test_a_code_list_under_other_headings_is_pointed_out(settings, filled_sheet_is_new):
    cost_codes.ensure_workbook(settings)
    path = cost_codes.workbook_path(settings)
    book = load_workbook(path) if filled_sheet_is_new else Workbook()
    sheet = book.create_sheet("Mine") if filled_sheet_is_new else book.active
    sheet.append(["Account Number", "What it is for"])
    sheet.append(["1100.6110.100", "Office supplies"])
    book.save(path)
    [warning] = cost_codes.load(settings).warnings
    assert path.name in warning and "Description and Cost Code" in warning


# Vendors with alike names ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "one, other, same",
    [
        ("Island Gas Ltd", "Island Gaskets Ltd", False),
        ("Metro Electric", "Metro Electrical Supply", False),
        ("Harbor Air", "Harbor Aire Freshener Co", False),
        ("Acme", "Acme Inc", True),
        ("Summit Electrical", "SummitElectrical LLC", True),
        ("Harbor Air", "Harbor Air Services", True),
    ],
)
def test_one_vendor_is_not_another_whose_name_only_starts_alike(one, other, same):
    assert senders.same_vendor(senders.Vendor(one), senders.Vendor(other)) is same
    assert senders.same_vendor(senders.Vendor(other), senders.Vendor(one)) is same


# The invoice page when the workbook can't be read -------------------------------------------------------------------


def test_the_invoice_page_is_told_the_workbook_could_not_be_read(settings, store):
    cost_codes.ensure_workbook(settings)
    cost_codes.workbook_path(settings).write_bytes(b"half synced")
    store.upsert_email(_invoice("u", text=SUPPLIES))
    cost_codes.refresh(store, settings)
    client = TestClient(web.create_app(settings, store))
    coding = client.get("/api/mail/u", headers=PAGE).json()["coding"]
    assert "couldn't be read" in coding["warnings"][0]
    page = client.get("/inbox/u").text
    assert "couldn&#39;t be read" in page and "workbook is empty" not in page


@pytest.mark.parametrize(
    "headings, coded",
    [
        (("Account", "Description", "TaxCode"), 0),
        (("Account", "Description", "SalesTaxCode"), 0),
        (("Code", "Description", "Cost Code Active"), 0),
        (("Code", "Description", "Cost Code Category"), 0),
        (("JobCode", "CostCode", "Description"), 1),
        (("Job_Code", "Cost-Code", "Description"), 1),
    ],
)
def test_headings_written_other_ways_still_give_the_cost_code_column(headings, coded):
    assert cost_codes._header_columns(headings) == (headings.index("Description"), coded)


@pytest.mark.parametrize(
    "printed, again",
    [
        ("Home Depot", "Home Depot#7001"),
        ("Grainger", "Grainger(Canada)"),
        ("Waste Management", "Waste Management,Toronto"),
        ("Bell", "Bell:Mobility"),
        ("Uline", "Uline_Canada"),
        ("Sysco", "Sysco\u2013Toronto"),
    ],
)
def test_a_branch_written_against_the_name_is_still_the_vendor(printed, again):
    assert senders.same_vendor(senders.Vendor(printed), senders.Vendor(again))
    assert senders.same_vendor(senders.Vendor(again), senders.Vendor(printed))


def test_an_old_copy_of_the_list_is_not_complained_about_once_codes_are_read(settings):
    # The .xls was saved as .xlsx, as the warning asked, and is still in the folder.
    _write_codes(settings, CODES)
    (settings.cost_codes_folder / "AP cost codes.xls").write_bytes(b"old")
    (settings.cost_codes_folder / "vendors.csv").write_text("Vendor,Phone\nStaples,555\n")
    assert cost_codes.load(settings).warnings == []


def test_why_a_workbook_could_not_be_read_comes_first(settings):
    _write_codes(settings, CODES)
    other = Workbook()
    other.active.append(["Vendor", "Phone"])
    other.active.append(["Staples", "555"])
    other.save(settings.cost_codes_folder / "A vendors.xlsx")
    (settings.cost_codes_folder / "B damaged.xlsx").write_bytes(b"half synced")
    assert "B damaged.xlsx couldn't be read" in cost_codes.load(settings).warnings[0]
