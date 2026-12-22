"""A box fixed on the Page tab is put right in the file's text where that box is printed (fixes.py), not where the same
figure is first written, and what is said about it is what happens."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from controller_inbox import fixes, web
from controller_inbox.folder_mail import ingest_folder
from helpers import PAGE
from msgfactory import write_msg
from pdffactory import Text, build_pdf

LEFTS = (54, 130, 400, 480, 560)
ITEMS = [
    ["Item", "Description", "Qty", "Price", "Amount"],
    ["A-220", "Hex bolts 3/8 in, box of 100", "12", "24.75", "297.00"],
    ["B-310", "Setup", "1", "45.00", "45.00"],
    ["C-900", "Custom weldment", "3", "1,175.00", "3,525.00"],
    ["D-100", "Setup", "1", "45.00", "45.00"],
]


def _boxes(rows: list[list[str]], *, top: float = 0.3) -> list[dict]:
    """The page's boxes for rows of cells, as the Page tab has them."""
    return [
        {"x": x / 612, "y": top + 0.03 * r, "w": 0.06, "h": 0.015, "text": text, "confidence": 1.0}
        for r, row in enumerate(rows)
        for x, text in zip(LEFTS, row)
        if text
    ]


def _fixed(text: str, rows: list[list[str]], row: int, cell: int, now: str) -> str:
    boxes = _boxes(rows)
    region = boxes[sum(len([t for t in earlier if t]) for earlier in rows[:row]) + len([t for t in rows[row][:cell] if t])]
    assert region["text"] == rows[row][cell]
    return fixes.apply_to_text(text, [{**fixes.text_fix(region, now, boxes), "id": "f1", "page": 1}])


def _table(rows: list[list[str]], heads: list[str]) -> str:
    return "\n".join([" | ".join(heads), *(" | ".join(f"{head}: {cell}" for head, cell in zip(heads, row)) for row in rows)])


TEXT = "[page 1]\n[heading]\nHarbor Steel LLC, 3 Pier Road\n\n[table]\n" + _table(ITEMS[1:], ITEMS[0])


def test_a_quantity_is_put_right_on_its_own_row():
    after = _fixed(TEXT, ITEMS, 3, 2, "8")
    assert "Item: C-900 | Description: Custom weldment | Qty: 8 | Price: 1,175.00" in after
    assert "3 Pier Road" in after and "Hex bolts 3/8 in" in after


def test_a_word_is_put_right_in_every_copy_of_its_row_and_only_there():
    copy = _table([["Harbor Steel LLC", *row[1:]] if row[0] == "x" else row for row in ITEMS[1:]], ["Item", "Description", "Qty", "PO-88213 Price", "Amount"])
    after = _fixed(TEXT + "\n\n[table]\n" + copy, ITEMS, 2, 1, "Set-up fee")
    assert after.count("Item: B-310 | Description: Set-up fee") == 2 and after.count("Item: D-100 | Description: Setup") == 2


def test_the_same_figure_twice_on_one_row_is_told_apart():
    after = _fixed(TEXT, ITEMS, 2, 4, "54.00")
    assert "Item: B-310 | Description: Setup | Qty: 1 | Price: 45.00 | Amount: 54.00" in after and after.count("54.00") == 1


def test_two_rows_that_read_the_same_are_told_apart_by_their_order():
    rows = [["", "Setup", "1", "45.00", "45.00"], ["", "Delivery", "1", "20.00", "20.00"], ["", "Setup", "1", "45.00", "45.00"]]
    text = "[page 1]\n" + "\n".join(" | ".join(row[1:]) for row in rows)
    assert _fixed(text, rows, 2, 2, "2") == "[page 1]\nSetup | 1 | 45.00 | 45.00\nDelivery | 1 | 20.00 | 20.00\nSetup | 2 | 45.00 | 45.00"


def test_a_place_that_cant_be_told_apart_is_left_and_said():
    """The text has the figure three times, and none on a line with the box's neighbours."""
    rows = [["C-900", "Custom weldment", "3", "1,175.00", "3,525.00"]]
    text = "[page 1]\nPier 3\nDock 3\nBay 3"
    fix = {**fixes.text_fix(_boxes(rows)[2], "8", _boxes(rows)), "id": "f1", "page": 1}
    assert fixes.apply_to_text(text, [fix]) == text and fixes.not_placed(text, [fix]) == {"f1"}
    assert fixes.not_placed(TEXT, [fix]) == set()


def test_part_of_a_longer_figure_is_never_changed():
    rows = [["C-900", "Bolts", "3", "10/3/2026", "3.50"]]
    text = "[page 1]\nBolts 3/8 in, due 10/3/2026, 3.50 each"
    assert _fixed(text, rows, 0, 2, "8") == text


def test_a_fix_kept_by_an_older_version_still_shows():
    fix = {"id": "f1", "kind": "text", "page": 1, "was": "45.00", "now": "54.00", "anchor": {}}
    assert fixes.apply_to_text("[page 1]\nSetup 45.00 45.00", [fix]) == "[page 1]\nSetup 54.00 45.00"


@pytest.mark.parametrize("was, now", [("Net 30", "Net 45"), ("September 30", "September 20"), ("Unit A1", "Unit A2"), ("Net 30", "Net thirty")])
def test_words_with_another_number_in_them_are_not_learnt(was, now):
    assert not fixes.learnable(was, now)


@pytest.mark.parametrize("was, now", [("Harb0r Steel LLC", "Harbor Steel LLC"), ("Harb0r Unit 5", "Harbor Unit 5"), ("Bi11 to", "Bill to"), ("Net 3O days net", "Net 3O days, net")])
def test_a_letter_read_as_a_digit_is_still_learnt(was, now):
    assert fixes.learnable(was, now)


@pytest.fixture
def bill(store, settings):
    settings.trusted_domains = "harborsteel.com"
    settings.ensure_data_dir()
    drawn = [Text(54, 740, "Harbor Steel LLC", size=16, bold=True), Text(54, 716, "Invoice no. HS-2041", size=10)]
    drawn += [Text(x, 640 - 20 * r, cell, size=9, bold=r == 0) for r, row in enumerate(ITEMS) for x, cell in zip(LEFTS, row)]
    write_msg(
        settings.inbox_incoming / "a.msg", "Invoice HS-2041", "Please see the attached.", sender_name="Harbor Steel", sender_email="ar@harborsteel.com",
        attachments=[("HS-2041.pdf", build_pdf([drawn]), "application/pdf")], message_id="<a@harborsteel.com>",
    )
    ingest_folder(store, settings)
    return store.list_emails(limit=5)[0]


def test_the_message_says_what_happens(store, settings, bill):
    client = TestClient(web.create_app(settings, store))
    path = f"/api/mail/{bill.id}/files/1/pages/1"
    boxes = client.get(f"{path}/regions", headers=PAGE).json()["regions"]

    def fix(region: int, now: str) -> str:
        reply = client.post(f"{path}/fixes", headers=PAGE, json={"kind": "text", "region": region, "now": now})
        assert reply.status_code == 200, reply.text
        return reply.json()["message"]

    # A PDF with its own text: nothing is carried to the sender's other files, so nothing is said of them.
    setup = next(i for i, box in enumerate(boxes) if box["text"] == "Setup")
    said = fix(setup, "Set-up fee")
    assert said.startswith("Fixed. The file's text has it now.") and "later" not in said
    text = store.get_email(bill.id).attachments[0].extracted_text
    assert "Set-up fee" in next(line for line in text.splitlines() if "B-310" in line)
    assert "Set-up fee" not in next(line for line in text.splitlines() if "D-100" in line)

    # The file's text doesn't say where this is any more.
    store.set_attachment_text(bill.attachments[0].id, "[page 1]\nPier 3\nDock 3\nBay 3")
    three = next(i for i, box in enumerate(boxes) if box["text"] == "3")
    said = fix(three, "8")
    assert said.startswith("Fixed on this page.") and "couldn't be told" in said
    assert "3" in store.get_email(bill.id).attachments[0].extracted_text and "8" not in store.get_email(bill.id).attachments[0].extracted_text
