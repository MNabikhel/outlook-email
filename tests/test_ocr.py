"""What a scan's words and figures become: kept as printed, on their own line, under their own heading."""

from __future__ import annotations

import pytest

from controller_inbox import ocr
from controller_inbox.ocr import _polish, _rows


@pytest.mark.parametrize("line", ["412.600", "Rate 1.085", "1.500 hrs", "$3.459", "7.792", "(1.250)", "1,204.500 gal"])
def test_a_figure_with_three_decimals_keeps_them(line):
    """One dot before three figures is how a quantity or a unit price is printed: gallons, a rate, hours."""
    assert _polish(line) == line


@pytest.mark.parametrize(("read", "said"), [("28.412,414", "28,412,414"), ("(1.097.978)", "(1,097,978)"), ("1.097,978", "1,097,978")])
def test_a_dot_among_the_thousands_marks_is_a_comma(read, said):
    assert _polish(read) == said


def _column(right: float, *texts: str) -> list[tuple]:
    return [(80 + 24 * n, right - 8 * len(text), right, text) for n, text in enumerate(texts) if text]


def test_a_dot_in_a_column_of_whole_thousands_is_a_comma():
    """A statement's column of whole figures has no decimals, so its one "7.792" is a comma read as a dot."""
    names = [(80 + 24 * n, 10, 140, name) for n, name in enumerate(("Revenue", "Cost of sales", "Gross profit", "Share of results"))]
    lines = _rows(names + _column(300, "24,544,049", "(15,421,144)", "9,122,905", "8.120") + _column(500, "28,412,414", "(17,878,208)", "10,534,206", "7.792"))
    assert lines[-1] == "Share of results | 8,120 | 7,792"


def test_a_fuel_bills_gallons_and_prices_are_read_as_printed():
    names = [(80 + 24 * n, 10, 140, name) for n, name in enumerate(("Product", "Diesel", "Unleaded", "DEF"))]
    lines = _rows(names + _column(300, "Gallons", "1,412.600", "88.250", "2.500") + _column(500, "Price", "3.459", "3.129", "4.100") + _column(700, "Amount", "4,886.18", "276.13", "10.25"))
    assert lines[1:] == [
        "Diesel | Gallons: 1,412.600 | Price: 3.459 | Amount: 4,886.18",
        "Unleaded | Gallons: 88.250 | Price: 3.129 | Amount: 276.13",
        "DEF | Gallons: 2.500 | Price: 4.100 | Amount: 10.25",
    ]


def test_whole_words_are_not_cut_in_two():
    words = """Overdue Update Updated Today Another However Without Within Overpaid Overpayment Underpaid Underpayment
    Taxation Exception Cannot Overall Afternoon Areas Database Moreover Thereafter Whereas Therein Hereof Onsite Andover Allstate
    Downpayment Nonpayment Overstated Understated Lessor Lessee Changeover Markup Markdown Anyone Someone Upper Lesson""".split()
    cut = {word: _polish(word) for given in words for word in (given, given.upper(), given.lower()) if _polish(word) != word}
    assert cut == {}


def test_words_run_together_are_still_put_apart():
    assert _polish("Paymentisoverduetoday") == "Payment is overdue today"
    assert _polish("Thisisasampledescription") == "This is a sample description"
    assert _polish("withoutfurthernotice") == "withoutfurthernotice", "an unknown word leaves the run as it was read"


def test_an_email_address_is_left_as_it_was_read():
    assert ocr._prepared((0, 0, 10, "Email billing2@acme.com or ap@Northwind.Com"))[3] == "Email billing2@acme.com or ap@Northwind.Com"


# Where RapidOCR read each phrase of a page scanned at 200 dpi: (top, left, right, text), rounded to a pixel.
_INVOICE = [
    (109, 205, 524, "Kestrel Paper Co."), (231, 203, 299, "BILL TO"), (231, 697, 802, "SHIP TO"), (228, 1168, 1296, "REMIT TO"),
    (269, 202, 428, "Northwind Traders"), (265, 697, 963, "Northwind Warehouse"), (266, 1165, 1386, "Kestrel Paper Co."),
    (342, 200, 454, "Spokane, WA 99201"), (342, 695, 947, "Spokane,WA 99202"), (343, 1166, 1364, "Boise,ID 83701"),
    (451, 199, 349, "Invoice No."), (452, 502, 560, "Date"), (450, 750, 830, "Terms"), (451, 999, 1116, "Due Date"), (454, 1278, 1454, "Customer PO"),
    (492, 201, 322, "KP-55120"), (495, 498, 636, "09/01/2026"), (492, 753, 828, "Net 45"), (495, 999, 1137, "10/16/2026"), (495, 1277, 1431, "4500018872"),
    (587, 202, 245, "Qty"), (591, 333, 483, "Description"), (588, 1156, 1217, "Price"), (591, 1435, 1501, "Total"),
    (630, 202, 226, "40"), (631, 337, 622, "Copy paper, case"), (631, 1155, 1217, "42.50"), (634, 1390, 1498, "1,700.00"),
    (675, 204, 225, "10"), (673, 338, 544, "Card stock, white"), (675, 1154, 1219, "31.20"), (675, 1412, 1498, "312.00"),
    (719, 197, 215, "2"), (713, 336, 494, "Pallet charge"), (717, 1154, 1219, "53.20"), (717, 1414, 1498, "106.40"),
    (785, 1059, 1218, "Amount due"), (784, 1374, 1498, "$2,118.40"),
]
_STATEMENT = [
    (94, 201, 572, "Kestrel Paper Co."), (94, 1231, 1499, "STATEMENT"), (160, 1033, 1218, "Statement date"), (160, 1363, 1496, "09/30/2026"),
    (192, 199, 395, "Boise,ID 83701"), (194, 1121, 1222, "Account"), (192, 1383, 1497, "NWT-118"),
    (286, 202, 260, "Date"), (283, 385, 479, "Invoice"), (284, 610, 761, "Description"), (283, 998, 1111, "Charges"), (283, 1176, 1305, "Payments"), (283, 1395, 1500, "Balance"),
    (325, 202, 335, "08/01/2026"), (324, 615, 813, "Balance forward"), (326, 1394, 1497, "1,204.55"),
    (363, 202, 335, "08/12/2026"), (363, 390, 510, "KP-54880"), (363, 607, 698, "Invoice"), (364, 1024, 1105, "640.00"), (365, 1391, 1497, "1,844.55"),
    (404, 199, 336, "08/20/2026"), (401, 614, 885, "Payment"), (401, 1196, 1301, "1,204.55"), (403, 1412, 1498, "640.00"),
    (444, 199, 336, "09/01/2026"), (440, 389, 509, "KP-55120"), (439, 608, 696, "Invoice"), (442, 1001, 1107, "2,118.40"), (442, 1390, 1496, "2,758.40"),
    (481, 199, 337, "09/22/2026"), (481, 391, 501, "CM-0093"), (480, 613, 766, "Credit"), (478, 1199, 1305, "(100.00)"), (479, 1394, 1494, "2,658.40"),
    (562, 260, 354, "Current"), (560, 490, 617, "1-30 days"), (562, 732, 872, "31-60 days"), (561, 981, 1124, "61-90 days"), (562, 1311, 1465, "Amount due"),
    (602, 250, 355, "2,018.40"), (602, 510, 598, "640.00"), (603, 774, 832, "0.00"), (603, 1030, 1080, "0.00"), (602, 1325, 1448, "$2,658.40"),
]


def test_a_scanned_invoices_columns_have_their_own_headings_not_the_letterheads():
    lines = _rows(_INVOICE)
    assert "Copy paper, case | Qty: 40 | Price: 42.50 | Total: 1,700.00" in lines
    assert "Pallet charge | Qty: 2 | Price: 53.20 | Total: 106.40" in lines
    assert "Amount due | Qty: not listed | Price: not listed | Total: $2,118.40" in lines
    # The details printed under their names above the lines are named too.
    assert "Invoice No.: KP-55120 | Date: 09/01/2026 | Terms: Net 45 | Due Date: 10/16/2026 | Customer PO: 4500018872" in lines
    # An address is not a row of details.
    assert "Northwind Traders Northwind Warehouse Kestrel Paper Co." in lines


def test_a_scanned_statements_payment_has_its_own_column():
    """Two payments are few figures, but they have a heading of their own; and the aging line has its own headings."""
    lines = _rows(_STATEMENT)
    assert "08/20/2026 Payment | Charges: not listed | Payments: 1,204.55 | Balance: 640.00" in lines
    assert "09/22/2026 CM-0093 Credit | Charges: not listed | Payments: (100.00) | Balance: 2,658.40" in lines
    assert lines[-1] == "Current: 2,018.40 | 1-30 days: 640.00 | 31-60 days: 0.00 | 61-90 days: 0.00 | Amount due: $2,658.40"


def test_headings_wrapped_onto_two_lines_still_name_a_scans_columns():
    heads = [(40, 270, 420, "Three months ended"), (40, 520, 680, "Nine months ended"), (64, 270, 400, "September 30,"), (64, 520, 660, "September 30,"), (88, 270, 320, "2026"), (88, 520, 570, "2026")]
    body = [(112 + 24 * n, 10, 140, name) for n, name in enumerate(("Revenue", "Expense", "Net income"))]
    body += [(112 + 24 * n, 260, 320, value) for n, value in enumerate(("4,522", "2,885", "1,637"))]
    body += [(112 + 24 * n, 500, 570, value) for n, value in enumerate(("13,228", "8,538", "4,690"))]
    assert _rows(heads + body)[-1] == (
        "Net income | Three months ended September 30, 2026: 1,637 | Nine months ended September 30, 2026: 4,690"
    )


def _tilted(rows: list[tuple], slope: float) -> list[tuple]:
    """The same page fed ``slope`` out of level, as RapidOCR gives its lines: four corners and the text."""
    out = []
    for top, left, right, text in rows:
        corners = [(left, top), (right, top), (right, top + 30), (left, top + 30)]
        out.append(([[x - slope * y, y + slope * x] for x, y in corners], text, 0.95))
    return out


@pytest.mark.parametrize("slope", [0.0175, -0.0175, 0.05, 0.0])
def test_a_scan_fed_a_little_crooked_reads_as_when_it_is_straight(slope):
    lines = _tilted(_INVOICE, slope)
    hits = [cell for line in lines for cell in ocr._cells(line)]
    assert _rows(ocr._level(hits, lines)) == _rows(_INVOICE)


def test_a_long_number_is_not_split_beside_a_thin_one():
    def boxes(text: str, at: dict[int, float]) -> list:
        x, made = 0.0, []
        for index, _char in enumerate(text):
            x += at.get(index, 0.0)
            made.append([[x, 0], [x + 15, 0], [x + 15, 30], [x, 30]])
            x += 15
        return made

    assert ocr._open_gaps(list("4500018872"), boxes("4500018872", {5: 4.0})) == "4500018872"
    assert ocr._open_gaps(list("12341234"), boxes("12341234", {4: 8.0})) == "1234 1234"
