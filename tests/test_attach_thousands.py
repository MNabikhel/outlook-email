"""Totals in the thousands as French, German, Swiss and English invoices print them, and quantities that look like them."""

from __future__ import annotations

from datetime import date
from email.message import EmailMessage

import pytest

from controller_inbox.extract import extract_fields
from controller_inbox.folder_mail import ingest_folder
from pdffactory import Text, build_pdf, grid, sheet_rows

TODAY = date(2026, 12, 22)
NARROW, NOBREAK = "\u202f", "\u00a0"

_QTY_TABLE_FR = "Désignation | Quantité | Prix unitaire | Montant\nConseil | 3 | 500,00 € | 1 500,00 €\n"
_QTY_TABLE_DE = "Pos | Menge | Einzelpreis | Gesamt\n1 | 3 | 500,00 € | 1.500,00 €\n"
_QTY_TABLE_EN = "Item | Qty | Price | Amount\nWork | 3 | 500.00 | 1,500.00\n"

FRENCH = [
    ("Facture F-22\nTotal TTC {} €", " "),
    ("Facture F-22\nTotal TTC {} €", NARROW),
    ("Facture F-22\nTotal TTC {} €", NOBREAK),
    ("Facture F-22\nTotal TTC | {} €", " "),
    ("Facture F-22\nTotal TTC : {}", NARROW),
    ("Facture F-22\nTotal TTC {} EUR", NOBREAK),
    ("Facture F-22\nTotal TTC € {}", " "),
    ("Facture F-22\nTotal TTC\n{} €", " "),
    ("Facture F-22\nNet à payer {} €", " "),
    ("Net à payer : {} €", NARROW),
    ("Facture F-22\nMontant TTC : {} €", " "),
    ("Montant TTC {} €", NOBREAK),
    ("Facture F-22\n" + _QTY_TABLE_FR + "Total TTC | {} €", " "),
    ("Facture F-22\nQuantité : 3\nTotal TTC {} €", " "),
    ("Facture F-22\nQuantité 3 Total TTC {} €", " "),
    ("Facture F-22\nQuantité\nTotal TTC\n{} €", " "),
    ("Facture F-22\nDescription Qté Prix Montant\nConseil 1 {0} € {0} €\nTotal TTC\n{0} €", " "),
]


@pytest.mark.parametrize("layout,space", FRENCH)
def test_a_french_total_with_spaced_thousands(layout, space):
    assert extract_fields(layout.format(f"3{space}500,00"), as_of=TODAY).payable == 3500.0


@pytest.mark.parametrize(
    "layout",
    [
        "Rechnung 22\nGesamtbetrag {} €",
        "Gesamtbetrag {} €",
        "Gesamtbetrag: {} €",
        "Gesamtbetrag | {} €",
        "Rechnung 22\nGesamtbetrag: {} EUR",
        "Rechnung 22\nGesamtbetrag EUR {}",
        "Rechnung 22\nGesamtbetrag {}",
        "Rechnung 22\nRechnungsbetrag {} €",
        "Rechnung 22\nZu zahlender Betrag: {} €",
        "Rechnung 22\nGesamtsumme {} €",
        "Gesamtsumme | {} €",
        "Rechnung 22\nBruttobetrag {} €",
        "Rechnung 22\nEndbetrag {} €",
        "Rechnung 22\n" + _QTY_TABLE_DE + "Gesamtbetrag | {} €",
        "Rechnung 22\nMenge: 3\nGesamtbetrag {} €",
        "Rechnung 22\nMenge 3 Gesamtbetrag {} €",
        "Rechnung 22\nMenge\nGesamtbetrag\n{} €",
        "Invoice 22\nAmount due {} EUR",
    ],
)
def test_a_german_total(layout):
    assert extract_fields(layout.format("3.500,00"), as_of=TODAY).payable == 3500.0


@pytest.mark.parametrize("mark", ["'", "\u2019"])
@pytest.mark.parametrize(
    "layout",
    [
        "Invoice 22\nTotal CHF {}",
        "Invoice 22\nTotal {} CHF",
        "Invoice 22\nTotal Due: CHF {}",
        "Rechnung 22\nGesamtbetrag CHF {}",
        "Rechnung 22\nGesamtbetrag | CHF {}",
        "Invoice 22\nAmount due {}",
        "Invoice 22\nDescription | Qty | Price | Amount\nWork | 3 | 500.00 | 1,500.00\nTotal | CHF {}",
        "Facture 22\nTotal TTC CHF {}",
        "Invoice 22\nBalance Due {}",
        "Total Fr. {}",
        "Rechnung 22\nGesamtbetrag SFr. {}",
    ],
)
def test_a_swiss_total(layout, mark):
    assert extract_fields(layout.format(f"3{mark}500.00"), as_of=TODAY).payable == 3500.0


@pytest.mark.parametrize("figure", ["3,500.00", "3500.00"])
@pytest.mark.parametrize(
    "layout",
    [
        "Invoice 22\nTotal ${}",
        "Invoice 22\nTotal Due: {}",
        "Invoice 22\nAmount Due | {}",
        "Invoice 22\n" + _QTY_TABLE_EN + "Total | {}",
        "Invoice 22\nQty 3\nTotal Due {}",
        "Invoice 22\nQty 3 Total Due {}",
        "Invoice 22\nQuantity\nTotal Due\n${}",
        "Invoice 22\nBalance Due ${}",
        "Invoice 22\nGrand Total: USD {}",
    ],
)
def test_a_plain_total(layout, figure):
    assert extract_fields(layout.format(figure), as_of=TODAY).payable == 3500.0


@pytest.mark.parametrize(
    "line",
    [
        "Qty 3 500,00 €",
        "Qté : 3 500,00 €",
        "Qté. 3 500,00 €",
        "Quantity 3 500,00 EUR",
        "Quantités : 3 500,00 €",
        "Qty ordered 3 500,00 €",
        "Quantité facturée : 3 500,00 €",
        "Total quantity 3 500,00 €",
        "Menge 3 500,00 €",
        "Anzahl: 3 500,00 €",
        "Stück: 3 500,00 €",
        "Heures : 3 500,00 €",
        "Qty 12 500,00 $",
        "QTY: 2 100 200,00 €",
        "Qty 3 x 500,00 €",
        "Qté 3 @ 500,00 €",
        "Qté Prix unitaire Montant\n3 500,00 € 1 500,00 €",
        "Description Qté Prix Montant\nConseil 3 500,00 € 1 500,00 €",
        "Bezeichnung Menge Preis Gesamt\nBeratung 3 500,00 € 1.500,00 €",
        "Désignation Quantité Prix Montant\nAudit 2 100 200,00 €",
    ],
)
def test_a_quantity_is_not_thousands(line):
    amounts = extract_fields("Facture F-1\n" + line, as_of=TODAY).amounts
    assert not {3500.0, 12500.0, 2100200.0} & set(amounts)


def test_a_price_after_a_count_of_pieces_is_read_whole():
    assert extract_fields("500 Stück 3 500,00 €", as_of=TODAY).amounts == [3500.0]


@pytest.mark.parametrize(
    "line",
    ["À régler : {} €", "Somme due {} €", "Total TTC\n\n{} €", "Please confirm the quantity and the price.\nWe owe you {} €"],
)
def test_a_sum_below_a_table_of_goods_is_read(line):
    text = "Facture F-1\nDescription Qté Prix Montant\nConseil 1 500,00 € 500,00 €\n" + line.format("3 500,00")
    assert 3500.0 in extract_fields(text, as_of=TODAY).amounts


def test_a_friday_is_not_francs():
    assert extract_fields("Lieferung Fr. 25.12. bis 12.00", as_of=TODAY).currencies == {}


def _payable(store, settings, pdf):
    settings.ensure_data_dir()
    message = EmailMessage()
    message["Subject"] = "Invoice 2201"
    message["From"] = "Maya Chen <billing@taz.com>"
    message["Date"] = "Tue, 22 Dec 2026 09:00:00 -0500"
    message.set_content("Please find it attached.\n")
    message.add_attachment(pdf, maintype="application", subtype="pdf", filename="bill.pdf")
    (settings.inbox_incoming / "one.eml").write_bytes(message.as_bytes())
    return ingest_folder(store, settings)[0].extracted.primary_amount


_COLUMNS = [(72, "left"), (300, "right"), (420, "right"), (540, "right")]


@pytest.mark.parametrize(
    "items",
    [
        [Text(72, 700, "Facture F-9"), Text(72, 660, "Total TTC"), Text(400, 660, "3 500,00 €")],
        [Text(72, 700, "Rechnung 9"), Text(72, 660, "Gesamtbetrag"), Text(400, 660, "3.500,00 €")],
        [Text(72, 700, "Invoice 9"), Text(72, 660, "Total CHF"), Text(400, 660, "3'500.00")],
        [Text(72, 700, "Invoice 9"), Text(72, 660, "Total Due"), Text(400, 660, "3,500.00")],
        [
            Text(72, 700, "Facture F-9"),
            *sheet_rows(_COLUMNS, [["Désignation", "Quantité", "Prix unitaire", "Montant"], ["Conseil", "7", "500,00 €", "3 500,00 €"], ["", "", "Total TTC", "3 500,00 €"]], top=660),
        ],
        [
            Text(72, 700, "Rechnung 9"),
            *grid([72, 200, 260, 380, 500], [["Bezeichnung", "Menge", "Einzelpreis", "Gesamt"], ["Beratung", "7", "500,00", "3.500,00"]], top=680),
            Text(72, 600, "Gesamtbetrag"),
            Text(400, 600, "3.500,00 €"),
        ],
    ],
    ids=["french", "german", "swiss", "plain", "french-table", "german-grid"],
)
def test_a_total_in_a_pdf(store, settings, items):
    assert _payable(store, settings, build_pdf([items])) == 3500.0
